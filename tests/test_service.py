from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from contextlib import closing
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app.service import create_server
from app.smoke import run


@contextmanager
def running(database, fault="none", delay=0):
    with patch.dict(os.environ, {"ALLOW_TEST_FAULTS": "1"}):
        server = create_server(port=0, database_url="sqlite:///" + str(database), fault=fault, delay=delay)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:" + str(server.server_port)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


def call(base, path, payload=None, headers=None):
    req = Request(base + path, data=json.dumps(payload).encode() if payload is not None else None,
                  headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urlopen(req, timeout=3) as response:
            return response.status, json.load(response), response.headers
    except HTTPError as exc:
        return exc.code, json.load(exc), exc.headers


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.db = Path(self.temp.name) / "requests.db"

    def tearDown(self):
        self.temp.cleanup()

    def test_smoke_and_restart_preserves_data(self):
        with running(self.db) as base:
            self.assertEqual(run(base)["status"], "PASS")
            status, record, headers = call(base, "/requests", {"title": "Repair printer"})
            self.assertEqual(status, 201)
            self.assertIn("X-Request-ID", headers)
            self.assertEqual(call(base, "/live")[0], 200)
            self.assertIn("commit_sha", call(base, "/version")[1])
        with running(self.db) as base:
            self.assertEqual(call(base, "/requests/" + record["id"])[1], record)

    def test_validation_and_unknown_record(self):
        with running(self.db) as base:
            for payload in [{}, {"title": " "}, {"title": 5}, {"title": "x", "unknown": 1}]:
                self.assertEqual(call(base, "/requests", payload)[0], 400)
            self.assertEqual(call(base, "/requests", {"title": "x" * 17000})[0], 413)
            self.assertEqual(call(base, "/requests/not-an-id")[0], 404)
            req = Request(base + "/requests", data=b"{bad", headers={"Content-Type": "application/json"})
            with self.assertRaises(HTTPError) as error:
                urlopen(req)
            self.assertEqual(error.exception.code, 400)

    def test_concurrent_idempotency_and_conflict(self):
        with running(self.db) as base:
            def submit(_):
                return call(base, "/requests", {"title": "One request"}, {"Idempotency-Key": "same"})
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(submit, range(4)))
            self.assertEqual(sum(r[0] == 201 for r in results), 1)
            self.assertEqual(len({r[1]["id"] for r in results}), 1)
            self.assertEqual(call(base, "/requests", {"title": "different"}, {"Idempotency-Key": "same"})[0], 409)

    def test_business_failure_is_not_liveness_failure(self):
        with running(self.db, "business") as base:
            self.assertEqual(call(base, "/live")[0], 200)
            self.assertEqual(call(base, "/ready")[0], 200)
            with self.assertRaises(HTTPError) as error:
                run(base)
            self.assertEqual(error.exception.code, 503)

    def test_readiness_failure(self):
        with running(self.db, "readiness") as base:
            self.assertEqual(call(base, "/live")[0], 200)
            self.assertEqual(call(base, "/ready")[0], 503)
            with self.assertRaises(HTTPError):
                run(base)

    def test_actual_database_failure_changes_readiness(self):
        with running(self.db) as base:
            with closing(sqlite3.connect(self.db)) as conn:
                conn.execute("DROP TABLE service_requests")
                conn.commit()
            self.assertEqual(call(base, "/live")[0], 200)
            self.assertEqual(call(base, "/ready")[0], 503)

    def test_delayed_business_request_exceeds_smoke_budget(self):
        with running(self.db, "delay", delay=0.2) as base:
            with self.assertRaises(TimeoutError):
                run(base, timeout=0.05)

    def test_faults_require_explicit_opt_in_and_startup_fails(self):
        with patch.dict(os.environ, {"ALLOW_TEST_FAULTS": "0"}):
            with self.assertRaises(ValueError):
                create_server(port=0, database_url=str(self.db), fault="business")
        with patch.dict(os.environ, {"ALLOW_TEST_FAULTS": "1"}):
            with self.assertRaises(RuntimeError):
                create_server(port=0, database_url=str(self.db), fault="startup")


if __name__ == "__main__":
    unittest.main()
