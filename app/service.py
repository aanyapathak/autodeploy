"""Small reference API; stdlib-only locally, PostgreSQL through optional psycopg."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import sqlite3
import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4

LOG = logging.getLogger("reference-api")
MAX_BODY = 16_384


class Store:
    def __init__(self, database_url):
        self.url = database_url
        self.postgres = database_url.startswith(("postgres://", "postgresql://"))
        if not self.postgres:
            self.path = Path(database_url.removeprefix("sqlite:///"))
            self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connection(self):
        if self.postgres:
            import psycopg
            conn = psycopg.connect(self.url, connect_timeout=3)
        else:
            conn = sqlite3.connect(self.path, timeout=3)
            conn.execute("PRAGMA journal_mode=WAL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def sql(self, text):
        return text.replace("?", "%s") if self.postgres else text

    def migrate(self):
        with self.connection() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS service_requests (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL,
                created_at TEXT NOT NULL, idempotency_key TEXT UNIQUE)""")

    def ready(self):
        with self.connection() as conn:
            conn.execute("SELECT id FROM service_requests LIMIT 1").fetchone()

    @staticmethod
    def record(row):
        return dict(zip(("id", "title", "description", "created_at"), row)) if row else None

    def get(self, request_id):
        with self.connection() as conn:
            row = conn.execute(self.sql(
                "SELECT id, title, description, created_at FROM service_requests WHERE id = ?"
            ), (request_id,)).fetchone()
            return self.record(row)

    def create(self, title, description, key):
        request_id = str(uuid4())
        created_at = datetime.now(timezone.utc).isoformat()
        with self.connection() as conn:
            row = conn.execute(self.sql("""INSERT INTO service_requests
                (id, title, description, created_at, idempotency_key) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING id, title, description, created_at"""),
                (request_id, title, description, created_at, key)).fetchone()
            if row:
                return self.record(row), True
            existing = conn.execute(self.sql("""SELECT id, title, description, created_at
                FROM service_requests WHERE idempotency_key = ?"""), (key,)).fetchone()
            if existing[1:3] != (title, description):
                raise ValueError("Idempotency key already used for a different payload")
            return self.record(existing), False


def create_server(host="127.0.0.1", port=8080, database_url=None, fault="none", delay=0.0):
    if fault != "none" and os.getenv("ALLOW_TEST_FAULTS") != "1":
        raise ValueError("Fault injection requires ALLOW_TEST_FAULTS=1")
    if fault not in {"none", "startup", "readiness", "business", "delay"}:
        raise ValueError("Unknown fault")
    if not 0 <= delay <= 30:
        raise ValueError("Delay must be between 0 and 30 seconds")
    if fault == "startup":
        raise RuntimeError("Injected startup failure")
    store = Store(database_url or os.getenv("DATABASE_URL", "sqlite:///data/requests.sqlite3"))
    store.migrate()
    version = {
        "commit_sha": os.getenv("COMMIT_SHA", "local"),
        "image_version": os.getenv("IMAGE_VERSION", "development"),
        "configuration_version": os.getenv("CONFIGURATION_VERSION", "local-1"),
    }

    class Handler(BaseHTTPRequestHandler):
        server_version = "ReferenceAPI/0.1"

        def log_message(self, *args):
            pass  # Structured access record emitted by dispatch; no bodies or credentials.

        def respond(self, status, payload):
            self.status = status
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("X-Request-ID", self.request_id)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
            self.status = status

        def dispatch(self):
            start = time.monotonic()
            self.request_id = str(uuid4())
            self.status = 500
            self.connection.settimeout(5)
            self.close_connection = True
            path = urlsplit(self.path).path
            try:
                if self.command == "GET" and path == "/live":
                    self.respond(200, {"status": "alive"})
                elif self.command == "GET" and path == "/ready":
                    if fault == "readiness":
                        self.respond(503, {"status": "not_ready", "reason": "injected_readiness_failure"})
                    else:
                        try:
                            store.ready()
                        except Exception:
                            self.respond(503, {"status": "not_ready", "reason": "database_unavailable"})
                        else:
                            self.respond(200, {"status": "ready"})
                elif self.command == "GET" and path == "/version":
                    self.respond(200, version)
                elif (self.command == "POST" and path == "/requests") or (
                    self.command == "GET" and path.startswith("/requests/")):
                    if fault == "business":
                        self.respond(503, {"error": "injected_business_failure"})
                        return
                    if fault == "delay":
                        time.sleep(delay)
                    if self.command == "GET":
                        request_id = path.removeprefix("/requests/")
                        try:
                            UUID(request_id)
                        except ValueError:
                            self.respond(404, {"error": "not_found"})
                            return
                        record = store.get(request_id)
                        self.respond(200 if record else 404, record or {"error": "not_found"})
                    else:
                        self.create_request()
                else:
                    self.respond(404, {"error": "not_found"})
            except (ConnectionError, TimeoutError):
                pass
            except Exception:
                # Do not return/log DB URLs, request bodies, or exception details.
                self.respond(503, {"error": "dependency_unavailable"})
            finally:
                LOG.info(json.dumps({"event": "http_request", "request_id": self.request_id,
                    "method": self.command, "route": "requests" if path.startswith("/requests") else "health_or_other",
                    "status": self.status, "duration_ms": round((time.monotonic() - start) * 1000, 3),
                    **version}))

        def create_request(self):
            if self.headers.get("Transfer-Encoding"):
                self.respond(400, {"error": "transfer_encoding_not_supported"})
                return
            if self.headers.get_content_type() != "application/json":
                self.respond(415, {"error": "application_json_required"})
                return
            try:
                length = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                length = -1
            if length < 0:
                self.respond(411, {"error": "content_length_required"})
                return
            if length > MAX_BODY:
                self.respond(413, {"error": "body_too_large"})
                return
            try:
                data = json.loads(self.rfile.read(length))
            except (ValueError, UnicodeDecodeError):
                self.respond(400, {"error": "invalid_json"})
                return
            if not isinstance(data, dict) or set(data) - {"title", "description"}:
                self.respond(400, {"error": "invalid_fields"})
                return
            title, description = data.get("title"), data.get("description", "")
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200:
                self.respond(400, {"error": "title_must_have_1_to_200_characters"})
                return
            if not isinstance(description, str) or len(description) > 4000:
                self.respond(400, {"error": "description_must_have_at_most_4000_characters"})
                return
            key = self.headers.get("Idempotency-Key")
            if key is not None and not 1 <= len(key) <= 128:
                self.respond(400, {"error": "invalid_idempotency_key"})
                return
            try:
                record, created = store.create(title.strip(), description, key)
            except ValueError:
                self.respond(409, {"error": "idempotency_payload_conflict"})
                return
            self.respond(201 if created else 200, record)

        do_GET = dispatch
        do_POST = dispatch

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8080")))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    server = create_server(args.host, args.port, fault=os.getenv("TEST_FAULT", "none"),
                           delay=float(os.getenv("TEST_DELAY_SECONDS", "2")))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
