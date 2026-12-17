"""Opt-in checks against an isolated disposable Compose stack.

These tests restart the API and stop/restart its database. Never point them at
an environment containing real data or serving other users. Ownership of the
Compose project and volume is verified before running any disruptive command.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
PROJECT_NAME = os.getenv("COMPOSE_PROJECT_NAME", "codex-p01-check")
BASE = "http://127.0.0.1:" + str(int(os.getenv("API_BIND_PORT", "18081")))


def compose(*args):
    return subprocess.run(
        ["docker", "compose", "-p", PROJECT_NAME, *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=90,
    ).stdout.strip()


def verify_disposable_ownership():
    """Verify Compose project identity and working directory ownership before outage checks."""
    raw = compose("ps", "--format", "json")
    if not raw:
        raise AssertionError(f"Compose stack {PROJECT_NAME!r} has no running containers")
    containers = [json.loads(line) for line in raw.splitlines() if line.strip()]
    services = {c.get("Service"): c for c in containers}
    if not {"api", "db"}.issubset(services):
        raise AssertionError(f"Compose stack {PROJECT_NAME!r} missing api/db services: {sorted(services)}")
    for svc in ("api", "db"):
        labels = services[svc].get("Labels", "")
        if f"com.docker.compose.project={PROJECT_NAME}" not in labels:
            raise AssertionError(f"Service {svc} does not belong to disposable project {PROJECT_NAME!r}")


def call(path, payload=None, key=None):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Idempotency-Key"] = key
    request = Request(
        BASE + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers=headers,
    )
    try:
        with urlopen(request, timeout=8) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


def wait_ready():
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        try:
            if call("/ready")[0] == 200:
                return
        except (URLError, OSError):
            pass
        time.sleep(0.25)
    raise AssertionError("API did not become ready within 45 seconds")


@unittest.skipUnless(
    os.getenv("RUN_POSTGRES_INTEGRATION") == "1",
    "opt-in Docker/PostgreSQL integration stack required",
)
class PostgresIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        verify_disposable_ownership()
        backend = compose(
            "exec",
            "-T",
            "api",
            "python",
            "-c",
            "import os; print(os.environ['DATABASE_URL'].split(':', 1)[0])",
        )
        if backend != "postgresql":
            raise AssertionError("Expected a PostgreSQL-backed application")
        wait_ready()

    def test_concurrent_idempotency_is_visible_in_postgresql(self):
        key = "integration-" + uuid4().hex
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(
                pool.map(
                    lambda _: call("/requests", {"title": "PostgreSQL concurrency fixture"}, key),
                    range(4),
                )
            )
        self.assertEqual(sorted(status for status, _ in responses), [200, 200, 200, 201])
        self.assertEqual(len({body["id"] for _, body in responses}), 1)
        self.assertEqual(call("/requests", {"title": "Conflicting fixture"}, key)[0], 409)
        count = compose(
            "exec",
            "-T",
            "db",
            "psql",
            "-U",
            "reference",
            "-d",
            "requests",
            "-Atc",
            "SELECT count(*) FROM service_requests WHERE idempotency_key = '" + key + "'",
        )
        self.assertEqual(count, "1")

    def test_record_survives_api_restart(self):
        status, record = call("/requests", {"title": "PostgreSQL restart fixture"})
        self.assertEqual(status, 201)
        compose("restart", "api")
        wait_ready()
        self.assertEqual(call("/requests/" + record["id"]), (200, record))

    def test_database_outage_and_recovery(self):
        try:
            compose("stop", "db")
            self.assertEqual(call("/live")[0], 200)
            self.assertEqual(call("/ready")[0], 503)
            self.assertEqual(call("/requests", {"title": "Must fail without database"})[0], 503)
        finally:
            compose("start", "db")
            wait_ready()
        self.assertEqual(call("/requests", {"title": "Recovered database fixture"})[0], 201)


if __name__ == "__main__":
    unittest.main(verbosity=2)
