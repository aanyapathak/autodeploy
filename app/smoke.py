"""External business smoke test: python -m app.smoke http://127.0.0.1:8080."""
import argparse
import json
import sys
import time
from urllib.request import Request, urlopen
from uuid import uuid4


def run(base_url, timeout=2):
    start = time.monotonic()
    base = base_url.rstrip("/")

    def call(path, data=None):
        request = Request(base + path, data=json.dumps(data).encode() if data else None,
                          headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)

    if call("/ready")["status"] != "ready":
        raise AssertionError("Readiness failed")
    version = call("/version")
    payload = {"title": "smoke-" + str(uuid4()), "description": "Synthetic smoke check"}
    created = call("/requests", payload)
    retrieved = call("/requests/" + created["id"])
    assert retrieved == created, "Created and retrieved records differ"
    assert all(retrieved[k] == v for k, v in payload.items()), "Payload mismatch"
    return {"status": "PASS", "request_id": created["id"], "version": version,
            "duration_ms": round((time.monotonic() - start) * 1000, 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url")
    parser.add_argument("--timeout", type=float, default=2)
    args = parser.parse_args()
    try:
        result = run(args.base_url, args.timeout)
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "failure_type": type(exc).__name__}))
        sys.exit(1)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
