"""Small reference API; stdlib-only locally, PostgreSQL through optional psycopg."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4

LOG = logging.getLogger("reference-api")
MAX_BODY = 16_384
MAX_LOG_FIELD_LEN = 256

EXPECTED_SCHEMA_VERSION = 2
MIN_COMPATIBLE_SCHEMA_VERSION = 1
MAX_COMPATIBLE_SCHEMA_VERSION = 2

PROTECTED_ENVIRONMENTS = frozenset({"production", "prod", "staging", "demo"})
SECRET_PATTERN = re.compile(
    r"(postgres(?:ql)?://[^\s]+|bearer\s+[a-z0-9._\-]+|password\s*=\s*[^\s]+|secret\s*=\s*[^\s]+)",
    re.IGNORECASE,
)


def sanitize_log_value(value):
    """Redact credential-like patterns and bound log field length."""
    text = str(value)
    text = SECRET_PATTERN.sub("[REDACTED]", text)
    if len(text) > MAX_LOG_FIELD_LEN:
        return text[: MAX_LOG_FIELD_LEN - 3] + "..."
    return text


def validate_fault_policy(fault, delay=0.0):
    """Reject fault injection in normal/protected environments or without explicit opt-in."""
    if fault not in {"none", "startup", "readiness", "business", "delay"}:
        raise ValueError("Unknown fault")
    if not 0 <= delay <= 30:
        raise ValueError("Delay must be between 0 and 30 seconds")
    if fault != "none":
        if os.getenv("ALLOW_TEST_FAULTS") != "1":
            raise ValueError("Fault injection requires ALLOW_TEST_FAULTS=1")
        env_name = os.getenv("APP_ENV", "local").strip().lower()
        if env_name in PROTECTED_ENVIRONMENTS and os.getenv("ALLOW_DISPOSABLE_FAULTS") != "1":
            raise ValueError(f"Fault injection is rejected in {env_name} deployments")


def version_metadata(schema_version=None):
    """Return safe runtime identity metadata without secrets."""
    return {
        "commit_sha": os.getenv("COMMIT_SHA", "local"),
        "image_version": os.getenv("IMAGE_VERSION", "development"),
        "image_digest": os.getenv("IMAGE_DIGEST", "unpinned-local"),
        "configuration_version": os.getenv("CONFIGURATION_VERSION", "local-1"),
        "schema_version": schema_version if schema_version is not None else EXPECTED_SCHEMA_VERSION,
        "environment": os.getenv("APP_ENV", "local"),
    }


def _migration_checksum(version, name, statements):
    payload = json.dumps({"version": version, "name": name, "statements": statements}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


MIGRATIONS = (
    {
        "version": 1,
        "name": "0001_initial_service_requests",
        "statements": (
            """CREATE TABLE IF NOT EXISTS service_requests (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                created_at TEXT NOT NULL,
                idempotency_key TEXT UNIQUE
            )""",
        ),
    },
    {
        "version": 2,
        "name": "0002_expand_request_metadata",
        "statements": (
            "ALTER TABLE service_requests ADD COLUMN category TEXT DEFAULT NULL",
            "ALTER TABLE service_requests ADD COLUMN synthetic INTEGER NOT NULL DEFAULT 0",
        ),
    },
)


class SchemaCompatibilityError(RuntimeError):
    """Raised when the database schema version is outside the supported range."""

    def __init__(self, reason, observed_version=None):
        super().__init__(reason)
        self.reason = reason
        self.observed_version = observed_version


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

    def _table_columns(self, conn, table_name):
        if self.postgres:
            rows = conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
                (table_name,),
            ).fetchall()
            return {r[0] for r in rows}
        rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        return {r[1] for r in rows}

    def _table_exists(self, conn, table_name):
        if self.postgres:
            row = conn.execute(
                "SELECT 1 FROM information_schema.tables WHERE table_name = %s",
                (table_name,),
            ).fetchone()
            return row is not None
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?",
            (table_name,),
        ).fetchone()
        return row is not None

    def current_schema_version(self, conn=None):
        def _read(c):
            if not self._table_exists(c, "schema_migrations"):
                if self._table_exists(c, "service_requests"):
                    return 1
                return 0
            row = c.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
            return int(row[0]) if row and row[0] is not None else 0

        if conn is not None:
            return _read(conn)
        with self.connection() as c:
            return _read(c)

    def migration_history(self):
        with self.connection() as conn:
            if not self._table_exists(conn, "schema_migrations"):
                return []
            rows = conn.execute(
                "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version ASC"
            ).fetchall()
            return [
                {"version": int(r[0]), "name": r[1], "checksum": r[2], "applied_at": r[3]}
                for r in rows
            ]

    def migrate(self, target_version=None):
        """Apply ordered expand-and-contract forward migrations idempotently."""
        goal = EXPECTED_SCHEMA_VERSION if target_version is None else int(target_version)
        if goal < 1 or goal > EXPECTED_SCHEMA_VERSION:
            raise ValueError(f"Unsupported migration target version: {goal}")

        applied = []
        with self.connection() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    checksum TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                )"""
            )
            current = self.current_schema_version(conn)
            if current > MAX_COMPATIBLE_SCHEMA_VERSION:
                raise SchemaCompatibilityError("unsupported_schema_version", current)

            existing_rows = conn.execute(
                "SELECT version, checksum FROM schema_migrations"
            ).fetchall()
            existing = {int(v): csum for v, csum in existing_rows}

            for mig in MIGRATIONS:
                ver = mig["version"]
                if ver > goal:
                    continue
                csum = _migration_checksum(ver, mig["name"], mig["statements"])
                if ver in existing:
                    if existing[ver] != csum:
                        raise SchemaCompatibilityError("migration_checksum_mismatch", ver)
                    continue
                for stmt in mig["statements"]:
                    if ver == 2:
                        cols = self._table_columns(conn, "service_requests")
                        if "category" in stmt and "category" in cols:
                            continue
                        if "synthetic" in stmt and "synthetic" in cols:
                            continue
                    conn.execute(stmt)
                now = datetime.now(timezone.utc).isoformat()
                conn.execute(
                    self.sql(
                        "INSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)"
                    ),
                    (ver, mig["name"], csum, now),
                )
                applied.append(ver)
            final_version = self.current_schema_version(conn)
        return {"applied": applied, "schema_version": final_version}

    def check_readiness(self):
        """Verify DB connectivity, schema version compatibility, and required tables."""
        with self.connection() as conn:
            if not self._table_exists(conn, "service_requests"):
                raise SchemaCompatibilityError("missing_service_requests_table", None)
            if self._table_exists(conn, "schema_migrations"):
                version = self.current_schema_version(conn)
                if version < MIN_COMPATIBLE_SCHEMA_VERSION or version > MAX_COMPATIBLE_SCHEMA_VERSION:
                    raise SchemaCompatibilityError("unsupported_schema_version", version)
            else:
                version = 1
            conn.execute("SELECT id FROM service_requests LIMIT 1").fetchone()
            return {"status": "ready", "schema_version": version}

    def ready(self):
        return self.check_readiness()

    def count_requests(self):
        with self.connection() as conn:
            row = conn.execute("SELECT COUNT(*) FROM service_requests").fetchone()
            return int(row[0]) if row else 0

    @staticmethod
    def record(row):
        if not row:
            return None
        base = dict(zip(("id", "title", "description", "created_at"), row[:4]))
        return base

    def get(self, request_id):
        with self.connection() as conn:
            row = conn.execute(
                self.sql(
                    "SELECT id, title, description, created_at FROM service_requests WHERE id = ?"
                ),
                (request_id,),
            ).fetchone()
            return self.record(row)

    def create(self, title, description, key, synthetic=False):
        request_id = str(uuid4())
        created_at = datetime.now(timezone.utc).isoformat()
        with self.connection() as conn:
            cols = self._table_columns(conn, "service_requests")
            if "synthetic" in cols:
                row = conn.execute(
                    self.sql(
                        """INSERT INTO service_requests
                        (id, title, description, created_at, idempotency_key, synthetic)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT (idempotency_key) DO NOTHING
                        RETURNING id, title, description, created_at"""
                    ),
                    (request_id, title, description, created_at, key, 1 if synthetic else 0),
                ).fetchone()
            else:
                row = conn.execute(
                    self.sql(
                        """INSERT INTO service_requests
                        (id, title, description, created_at, idempotency_key)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT (idempotency_key) DO NOTHING
                        RETURNING id, title, description, created_at"""
                    ),
                    (request_id, title, description, created_at, key),
                ).fetchone()
            if row:
                return self.record(row), True
            existing = conn.execute(
                self.sql(
                    """SELECT id, title, description, created_at
                    FROM service_requests WHERE idempotency_key = ?"""
                ),
                (key,),
            ).fetchone()
            if existing[1:3] != (title, description):
                raise ValueError("Idempotency key already used for a different payload")
            return self.record(existing), False


def validate_request_payload(data):
    """Validate POST /requests JSON body against the reference contract."""
    if not isinstance(data, dict) or set(data) - {"title", "description"}:
        return None, (400, {"error": "invalid_fields"})
    title, description = data.get("title"), data.get("description", "")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200:
        return None, (400, {"error": "title_must_have_1_to_200_characters"})
    if not isinstance(description, str) or len(description) > 4000:
        return None, (400, {"error": "description_must_have_at_most_4000_characters"})
    return (title.strip(), description), None


def create_server(host="127.0.0.1", port=8080, database_url=None, fault="none", delay=0.0):
    validate_fault_policy(fault, delay)
    if fault == "startup":
        raise RuntimeError("Injected startup failure")
    store = Store(database_url or os.getenv("DATABASE_URL", "sqlite:///data/requests.sqlite3"))
    try:
        mig_result = store.migrate()
        schema_ver = mig_result["schema_version"]
    except SchemaCompatibilityError as exc:
        schema_ver = exc.observed_version
    version = version_metadata(schema_version=schema_ver)

    class Handler(BaseHTTPRequestHandler):
        server_version = "ReferenceAPI/0.2"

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
                            ready_info = store.check_readiness()
                        except SchemaCompatibilityError as exc:
                            self.respond(
                                503,
                                {
                                    "status": "not_ready",
                                    "reason": exc.reason,
                                    "observed_schema_version": exc.observed_version,
                                    "supported_schema_range": [
                                        MIN_COMPATIBLE_SCHEMA_VERSION,
                                        MAX_COMPATIBLE_SCHEMA_VERSION,
                                    ],
                                },
                            )
                        except Exception:
                            self.respond(503, {"status": "not_ready", "reason": "database_unavailable"})
                        else:
                            self.respond(200, ready_info)
                elif self.command == "GET" and path == "/version":
                    try:
                        current_ver = store.current_schema_version()
                    except Exception:
                        current_ver = version["schema_version"]
                    self.respond(200, {**version, "schema_version": current_ver})
                elif (self.command == "POST" and path == "/requests") or (
                    self.command == "GET" and path.startswith("/requests/")
                ):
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
                LOG.info(
                    json.dumps(
                        {
                            "event": "http_request",
                            "request_id": self.request_id,
                            "method": self.command,
                            "route": sanitize_log_value(
                                "requests" if path.startswith("/requests") else path
                            ),
                            "status": self.status,
                            "duration_ms": round((time.monotonic() - start) * 1000, 3),
                            "commit_sha": sanitize_log_value(version["commit_sha"]),
                            "image_version": sanitize_log_value(version["image_version"]),
                            "image_digest": sanitize_log_value(version["image_digest"]),
                            "configuration_version": sanitize_log_value(
                                version["configuration_version"]
                            ),
                            "schema_version": version["schema_version"],
                        }
                    )
                )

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
            parsed, err = validate_request_payload(data)
            if err:
                self.respond(err[0], err[1])
                return
            title, description = parsed
            key = self.headers.get("Idempotency-Key")
            if key is not None and not 1 <= len(key) <= 128:
                self.respond(400, {"error": "invalid_idempotency_key"})
                return
            synthetic = self.headers.get("X-Synthetic-Check") == "1" or title.startswith("smoke-")
            try:
                record, created = store.create(title, description, key, synthetic=synthetic)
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
    server = create_server(
        args.host,
        args.port,
        fault=os.getenv("TEST_FAULT", "none"),
        delay=float(os.getenv("TEST_DELAY_SECONDS", "2")),
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
