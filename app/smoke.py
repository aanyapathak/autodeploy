"""External business smoke test: python -m app.smoke http://127.0.0.1:8080."""
import argparse
import json
import sys
import time
from urllib.request import Request, urlopen
from uuid import uuid4


class SmokeCheckError(RuntimeError):
    """Raised when readiness, expected revision, or business workflow fails."""


def _require(condition, message):
    if not condition:
        raise SmokeCheckError(message)


def run(
    base_url,
    timeout=2,
    expected_digest=None,
    expected_config=None,
    expected_commit=None,
    pre_existing_id=None,
):
    """Execute readiness, revision verification, optional pre-existing read, and create/read smoke."""
    start = time.monotonic()
    base = base_url.rstrip("/")

    def call(path, data=None):
        headers = {"Content-Type": "application/json", "X-Synthetic-Check": "1"}
        request = Request(
            base + path,
            data=json.dumps(data).encode("utf-8") if data is not None else None,
            headers=headers,
        )
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)

    ready = call("/ready")
    _require(ready.get("status") == "ready", "Readiness failed")

    version = call("/version")
    if expected_digest is not None:
        _require(
            version.get("image_digest") == expected_digest,
            f"Expected digest {expected_digest!r}, got {version.get('image_digest')!r}",
        )
    if expected_config is not None:
        _require(
            version.get("configuration_version") == expected_config,
            f"Expected configuration_version {expected_config!r}, got {version.get('configuration_version')!r}",
        )
    if expected_commit is not None:
        _require(
            version.get("commit_sha") == expected_commit,
            f"Expected commit_sha {expected_commit!r}, got {version.get('commit_sha')!r}",
        )

    pre_existing_verified = None
    if pre_existing_id:
        existing = call("/requests/" + pre_existing_id)
        _require(existing.get("id") == pre_existing_id, "Pre-existing durable record mismatch")
        pre_existing_verified = pre_existing_id

    payload = {"title": "smoke-" + str(uuid4()), "description": "Synthetic smoke check"}
    created = call("/requests", payload)
    _require(isinstance(created.get("id"), str) and len(created["id"]) > 0, "Missing created record ID")
    retrieved = call("/requests/" + created["id"])
    _require(retrieved == created, "Created and retrieved records differ")
    _require(
        all(retrieved.get(k) == v for k, v in payload.items()),
        "Payload mismatch between created and retrieved record",
    )

    return {
        "status": "PASS",
        "synthetic": True,
        "request_id": created["id"],
        "pre_existing_verified": pre_existing_verified,
        "version": version,
        "duration_ms": round((time.monotonic() - start) * 1000, 3),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url")
    parser.add_argument("--timeout", type=float, default=2)
    parser.add_argument("--expected-digest", default=None)
    parser.add_argument("--expected-config", default=None)
    parser.add_argument("--expected-commit", default=None)
    parser.add_argument("--pre-existing-id", default=None)
    args = parser.parse_args()
    try:
        result = run(
            args.base_url,
            timeout=args.timeout,
            expected_digest=args.expected_digest,
            expected_config=args.expected_config,
            expected_commit=args.expected_commit,
            pre_existing_id=args.pre_existing_id,
        )
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "failure_type": type(exc).__name__, "detail": str(exc)}))
        sys.exit(1)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
