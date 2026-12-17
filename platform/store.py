"""Durable control-plane database store (SQLite locally, optional PostgreSQL via psycopg)."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

PLATFORM_SCHEMA_VERSION = 1


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


class PlatformStore:
    """Versioned SQLite/PostgreSQL persistence for LaunchControl releases, environments, and auth."""

    def __init__(self, database_url="sqlite:///data/launchcontrol.sqlite3"):
        self.url = database_url
        self.postgres = database_url.startswith(("postgres://", "postgresql://"))
        if not self.postgres:
            self.path = Path(database_url.removeprefix("sqlite:///"))
            self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connection(self):
        if self.postgres:
            import psycopg

            conn = psycopg.connect(self.url, connect_timeout=5)
        else:
            conn = sqlite3.connect(self.path, timeout=5, check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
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
        """Create and verify control-plane schema idempotently."""
        statements = (
            """CREATE TABLE IF NOT EXISTS platform_schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS artifacts (
                artifact_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                image_digest TEXT NOT NULL,
                digest_source TEXT NOT NULL,
                image_tag_display TEXT,
                image_config_id TEXT,
                oci_descriptor_json TEXT,
                commit_sha TEXT,
                configuration_version TEXT NOT NULL,
                schema_version INTEGER NOT NULL,
                compatible_schema_range_json TEXT NOT NULL,
                fault_mode TEXT NOT NULL DEFAULT 'none',
                notes TEXT DEFAULT '',
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS environments (
                name TEXT PRIMARY KEY,
                display_label TEXT NOT NULL,
                target_type TEXT NOT NULL,
                disposable INTEGER NOT NULL DEFAULT 0,
                requires_admin INTEGER NOT NULL DEFAULT 0,
                generation INTEGER NOT NULL DEFAULT 1,
                current_release_id TEXT,
                current_artifact_id TEXT,
                current_digest TEXT,
                current_config_version TEXT,
                current_schema_version INTEGER,
                last_good_release_id TEXT,
                last_good_artifact_id TEXT,
                last_good_digest TEXT,
                last_good_config_version TEXT,
                last_good_schema_version INTEGER,
                latest_attempt_release_id TEXT,
                latest_attempt_status TEXT,
                business_gate_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
                routed_slot TEXT,
                external_url TEXT,
                target_config_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS environment_leases (
                environment TEXT PRIMARY KEY,
                lease_token TEXT NOT NULL,
                generation INTEGER NOT NULL,
                owner_id TEXT NOT NULL,
                acquired_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                released_at TEXT
            )""",
            """CREATE TABLE IF NOT EXISTS releases (
                release_id TEXT PRIMARY KEY,
                environment TEXT NOT NULL,
                action TEXT NOT NULL,
                idempotency_key TEXT,
                request_payload_hash TEXT NOT NULL,
                requested_by TEXT NOT NULL,
                artifact_id TEXT NOT NULL,
                target_digest TEXT NOT NULL,
                target_config_version TEXT NOT NULL,
                target_schema_version INTEGER NOT NULL,
                previous_release_id TEXT,
                previous_digest TEXT,
                previous_config_version TEXT,
                previous_schema_version INTEGER,
                expected_generation INTEGER,
                lease_token TEXT,
                lease_generation INTEGER,
                status TEXT NOT NULL,
                failed_gate TEXT,
                failure_reason TEXT,
                routed_digest TEXT,
                routed_slot TEXT,
                recovery_target_release_id TEXT,
                recovery_verified INTEGER NOT NULL DEFAULT 0,
                rollback_reason TEXT,
                pre_existing_record_id TEXT,
                smoke_record_id TEXT,
                timings_json TEXT NOT NULL DEFAULT '{}',
                gates_json TEXT NOT NULL DEFAULT '[]',
                logs_json TEXT NOT NULL DEFAULT '[]',
                manifest_json TEXT NOT NULL DEFAULT '{}',
                started_at TEXT NOT NULL,
                finished_at TEXT,
                updated_at TEXT NOT NULL,
                UNIQUE(environment, idempotency_key)
            )""",
            """CREATE TABLE IF NOT EXISTS release_events (
                event_id TEXT PRIMARY KEY,
                release_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                from_status TEXT,
                to_status TEXT NOT NULL,
                gate_name TEXT,
                outcome TEXT,
                reason TEXT,
                routed_digest TEXT,
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                role TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                username TEXT NOT NULL,
                role TEXT NOT NULL,
                csrf_token TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                revoked_at TEXT
            )""",
            """CREATE TABLE IF NOT EXISTS audit_logs (
                audit_id TEXT PRIMARY KEY,
                actor TEXT NOT NULL,
                role TEXT NOT NULL,
                action TEXT NOT NULL,
                environment TEXT,
                target_id TEXT,
                outcome TEXT NOT NULL,
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )""",
        )
        with self.connection() as conn:
            for stmt in statements:
                conn.execute(stmt)
            existing = conn.execute(
                "SELECT version FROM platform_schema_migrations WHERE version = 1"
            ).fetchone()
            if not existing:
                conn.execute(
                    self.sql(
                        "INSERT INTO platform_schema_migrations (version, name, applied_at) VALUES (?, ?, ?)"
                    ),
                    (1, "0001_launchcontrol_core", _utc_now()),
                )
        return {"schema_version": PLATFORM_SCHEMA_VERSION}

    # --- Artifacts ---
    def save_artifact(self, artifact):
        with self.connection() as conn:
            conn.execute(
                self.sql(
                    """INSERT INTO artifacts (
                        artifact_id, display_name, image_digest, digest_source, image_tag_display,
                        image_config_id, oci_descriptor_json, commit_sha, configuration_version,
                        schema_version, compatible_schema_range_json, fault_mode, notes, created_by, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (artifact_id) DO UPDATE SET
                        display_name = EXCLUDED.display_name,
                        image_digest = EXCLUDED.image_digest,
                        digest_source = EXCLUDED.digest_source,
                        image_tag_display = EXCLUDED.image_tag_display,
                        image_config_id = EXCLUDED.image_config_id,
                        oci_descriptor_json = EXCLUDED.oci_descriptor_json,
                        commit_sha = EXCLUDED.commit_sha,
                        configuration_version = EXCLUDED.configuration_version,
                        schema_version = EXCLUDED.schema_version,
                        compatible_schema_range_json = EXCLUDED.compatible_schema_range_json,
                        fault_mode = EXCLUDED.fault_mode,
                        notes = EXCLUDED.notes"""
                ),
                (
                    artifact["artifact_id"],
                    artifact["display_name"],
                    artifact["image_digest"],
                    artifact["digest_source"],
                    artifact.get("image_tag_display"),
                    artifact.get("image_config_id"),
                    json.dumps(artifact.get("oci_descriptor")) if artifact.get("oci_descriptor") else None,
                    artifact.get("commit_sha"),
                    artifact["configuration_version"],
                    int(artifact["schema_version"]),
                    json.dumps(artifact["compatible_schema_range"]),
                    artifact.get("fault_mode", "none"),
                    artifact.get("notes", ""),
                    artifact.get("created_by", "system"),
                    artifact.get("created_at") or _utc_now(),
                ),
            )
        return self.get_artifact(artifact["artifact_id"])

    def _row_to_artifact(self, row):
        if not row:
            return None
        return {
            "artifact_id": row[0],
            "display_name": row[1],
            "image_digest": row[2],
            "digest_source": row[3],
            "image_tag_display": row[4],
            "image_config_id": row[5],
            "oci_descriptor": json.loads(row[6]) if row[6] else None,
            "commit_sha": row[7],
            "configuration_version": row[8],
            "schema_version": int(row[9]),
            "compatible_schema_range": json.loads(row[10]),
            "fault_mode": row[11],
            "notes": row[12] or "",
            "created_by": row[13],
            "created_at": row[14],
        }

    def get_artifact(self, artifact_id):
        with self.connection() as conn:
            row = conn.execute(
                self.sql(
                    """SELECT artifact_id, display_name, image_digest, digest_source, image_tag_display,
                    image_config_id, oci_descriptor_json, commit_sha, configuration_version,
                    schema_version, compatible_schema_range_json, fault_mode, notes, created_by, created_at
                    FROM artifacts WHERE artifact_id = ?"""
                ),
                (artifact_id,),
            ).fetchone()
            return self._row_to_artifact(row)

    def list_artifacts(self):
        with self.connection() as conn:
            rows = conn.execute(
                """SELECT artifact_id, display_name, image_digest, digest_source, image_tag_display,
                image_config_id, oci_descriptor_json, commit_sha, configuration_version,
                schema_version, compatible_schema_range_json, fault_mode, notes, created_by, created_at
                FROM artifacts ORDER BY created_at DESC"""
            ).fetchall()
            return [self._row_to_artifact(r) for r in rows]

    # --- Environments ---
    def ensure_environment(
        self,
        *,
        name,
        display_label,
        target_type,
        disposable=False,
        requires_admin=False,
        external_url=None,
        target_config=None,
    ):
        now = _utc_now()
        with self.connection() as conn:
            existing = conn.execute(
                self.sql("SELECT name FROM environments WHERE name = ?"),
                (name,),
            ).fetchone()
            if not existing:
                conn.execute(
                    self.sql(
                        """INSERT INTO environments (
                            name, display_label, target_type, disposable, requires_admin, generation,
                            business_gate_status, external_url, target_config_json, updated_at
                        ) VALUES (?, ?, ?, ?, ?, 1, 'UNVERIFIED', ?, ?, ?)"""
                    ),
                    (
                        name,
                        display_label,
                        target_type,
                        1 if disposable else 0,
                        1 if requires_admin else 0,
                        external_url,
                        json.dumps(target_config or {}),
                        now,
                    ),
                )
            elif external_url is not None or target_config is not None:
                conn.execute(
                    self.sql(
                        """UPDATE environments SET
                            display_label = ?,
                            external_url = COALESCE(?, external_url),
                            target_config_json = COALESCE(?, target_config_json),
                            updated_at = ?
                        WHERE name = ?"""
                    ),
                    (
                        display_label,
                        external_url,
                        json.dumps(target_config) if target_config is not None else None,
                        now,
                        name,
                    ),
                )
        return self.get_environment(name)

    def _row_to_env(self, row):
        if not row:
            return None
        return {
            "name": row[0],
            "display_label": row[1],
            "target_type": row[2],
            "disposable": bool(row[3]),
            "requires_admin": bool(row[4]),
            "generation": int(row[5]),
            "current_release_id": row[6],
            "current_artifact_id": row[7],
            "current_digest": row[8],
            "current_config_version": row[9],
            "current_schema_version": int(row[10]) if row[10] is not None else None,
            "last_good_release_id": row[11],
            "last_good_artifact_id": row[12],
            "last_good_digest": row[13],
            "last_good_config_version": row[14],
            "last_good_schema_version": int(row[15]) if row[15] is not None else None,
            "latest_attempt_release_id": row[16],
            "latest_attempt_status": row[17],
            "business_gate_status": row[18],
            "routed_slot": row[19],
            "external_url": row[20],
            "target_config": json.loads(row[21] or "{}"),
            "updated_at": row[22],
        }

    def get_environment(self, name):
        with self.connection() as conn:
            row = conn.execute(
                self.sql(
                    """SELECT name, display_label, target_type, disposable, requires_admin, generation,
                    current_release_id, current_artifact_id, current_digest, current_config_version,
                    current_schema_version, last_good_release_id, last_good_artifact_id, last_good_digest,
                    last_good_config_version, last_good_schema_version, latest_attempt_release_id,
                    latest_attempt_status, business_gate_status, routed_slot, external_url,
                    target_config_json, updated_at
                    FROM environments WHERE name = ?"""
                ),
                (name,),
            ).fetchone()
            return self._row_to_env(row)

    def list_environments(self):
        with self.connection() as conn:
            rows = conn.execute(
                """SELECT name, display_label, target_type, disposable, requires_admin, generation,
                current_release_id, current_artifact_id, current_digest, current_config_version,
                current_schema_version, last_good_release_id, last_good_artifact_id, last_good_digest,
                last_good_config_version, last_good_schema_version, latest_attempt_release_id,
                latest_attempt_status, business_gate_status, routed_slot, external_url,
                target_config_json, updated_at
                FROM environments ORDER BY disposable DESC, name ASC"""
            ).fetchall()
            return [self._row_to_env(r) for r in rows]

    def update_environment(self, name, **fields):
        allowed = {
            "generation",
            "current_release_id",
            "current_artifact_id",
            "current_digest",
            "current_config_version",
            "current_schema_version",
            "last_good_release_id",
            "last_good_artifact_id",
            "last_good_digest",
            "last_good_config_version",
            "last_good_schema_version",
            "latest_attempt_release_id",
            "latest_attempt_status",
            "business_gate_status",
            "routed_slot",
            "external_url",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return self.get_environment(name)
        updates["updated_at"] = _utc_now()
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        params = list(updates.values()) + [name]
        with self.connection() as conn:
            conn.execute(self.sql(f"UPDATE environments SET {set_clause} WHERE name = ?"), params)
        return self.get_environment(name)

    # --- Fenced Leases ---
    def acquire_lease(self, environment, lease_token, owner_id, expires_at):
        now = _utc_now()
        with self.connection() as conn:
            row = conn.execute(
                self.sql(
                    "SELECT lease_token, generation, owner_id, expires_at, released_at FROM environment_leases WHERE environment = ?"
                ),
                (environment,),
            ).fetchone()
            if row:
                _, gen, _, old_exp, released_at = row
                if released_at is None and old_exp > now:
                    return None
                new_gen = int(gen) + 1
                conn.execute(
                    self.sql(
                        """UPDATE environment_leases SET
                            lease_token = ?, generation = ?, owner_id = ?,
                            acquired_at = ?, expires_at = ?, released_at = NULL
                        WHERE environment = ? AND generation = ?"""
                    ),
                    (lease_token, new_gen, owner_id, now, expires_at, environment, gen),
                )
            else:
                new_gen = 1
                conn.execute(
                    self.sql(
                        """INSERT INTO environment_leases
                        (environment, lease_token, generation, owner_id, acquired_at, expires_at, released_at)
                        VALUES (?, ?, ?, ?, ?, ?, NULL)"""
                    ),
                    (environment, lease_token, new_gen, owner_id, now, expires_at),
                )
        return {"environment": environment, "lease_token": lease_token, "generation": new_gen, "owner_id": owner_id}

    def get_lease(self, environment):
        with self.connection() as conn:
            row = conn.execute(
                self.sql(
                    "SELECT environment, lease_token, generation, owner_id, acquired_at, expires_at, released_at FROM environment_leases WHERE environment = ?"
                ),
                (environment,),
            ).fetchone()
            if not row:
                return None
            return {
                "environment": row[0],
                "lease_token": row[1],
                "generation": int(row[2]),
                "owner_id": row[3],
                "acquired_at": row[4],
                "expires_at": row[5],
                "released_at": row[6],
            }

    def verify_lease(self, environment, lease_token, generation):
        lease = self.get_lease(environment)
        if not lease:
            return False
        if lease["released_at"] is not None:
            return False
        if lease["lease_token"] != lease_token or int(lease["generation"]) != int(generation):
            return False
        if lease["expires_at"] <= _utc_now():
            return False
        return True

    def release_lease(self, environment, lease_token=None, force=False):
        now = _utc_now()
        with self.connection() as conn:
            if force or lease_token is None:
                conn.execute(
                    self.sql("UPDATE environment_leases SET released_at = ? WHERE environment = ?"),
                    (now, environment),
                )
            else:
                conn.execute(
                    self.sql(
                        "UPDATE environment_leases SET released_at = ? WHERE environment = ? AND lease_token = ?"
                    ),
                    (now, environment, lease_token),
                )

    def list_leases(self):
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT environment, lease_token, generation, owner_id, acquired_at, expires_at, released_at FROM environment_leases ORDER BY environment"
            ).fetchall()
            return [
                {
                    "environment": r[0],
                    "lease_token": r[1],
                    "generation": int(r[2]),
                    "owner_id": r[3],
                    "acquired_at": r[4],
                    "expires_at": r[5],
                    "released_at": r[6],
                }
                for r in rows
            ]

    # --- Releases & Append-only Events ---
    def create_release(self, release):
        now = _utc_now()
        with self.connection() as conn:
            conn.execute(
                self.sql(
                    """INSERT INTO releases (
                        release_id, environment, action, idempotency_key, request_payload_hash,
                        requested_by, artifact_id, target_digest, target_config_version, target_schema_version,
                        previous_release_id, previous_digest, previous_config_version, previous_schema_version,
                        expected_generation, lease_token, lease_generation, status,
                        pre_existing_record_id, timings_json, gates_json, logs_json, manifest_json,
                        started_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""
                ),
                (
                    release["release_id"],
                    release["environment"],
                    release["action"],
                    release.get("idempotency_key"),
                    release["request_payload_hash"],
                    release["requested_by"],
                    release["artifact_id"],
                    release["target_digest"],
                    release["target_config_version"],
                    int(release["target_schema_version"]),
                    release.get("previous_release_id"),
                    release.get("previous_digest"),
                    release.get("previous_config_version"),
                    release.get("previous_schema_version"),
                    release.get("expected_generation"),
                    release.get("lease_token"),
                    release.get("lease_generation"),
                    release["status"],
                    release.get("pre_existing_record_id"),
                    json.dumps(release.get("timings") or {}),
                    json.dumps(release.get("gates") or []),
                    json.dumps(release.get("logs") or []),
                    json.dumps(release.get("manifest") or {}),
                    release.get("started_at") or now,
                    now,
                ),
            )
        return self.get_release(release["release_id"])

    def update_release(self, release_id, **fields):
        allowed = {
            "status",
            "failed_gate",
            "failure_reason",
            "routed_digest",
            "routed_slot",
            "recovery_target_release_id",
            "recovery_verified",
            "rollback_reason",
            "pre_existing_record_id",
            "smoke_record_id",
            "timings",
            "gates",
            "logs",
            "finished_at",
            "lease_token",
            "lease_generation",
        }
        col_map = {"timings": "timings_json", "gates": "gates_json", "logs": "logs_json"}
        updates = {}
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k in col_map:
                updates[col_map[k]] = json.dumps(v)
            elif k == "recovery_verified":
                updates[k] = 1 if v else 0
            else:
                updates[k] = v
        if not updates:
            return self.get_release(release_id)
        updates["updated_at"] = _utc_now()
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        params = list(updates.values()) + [release_id]
        with self.connection() as conn:
            conn.execute(self.sql(f"UPDATE releases SET {set_clause} WHERE release_id = ?"), params)
        return self.get_release(release_id)

    def _row_to_release(self, row):
        if not row:
            return None
        return {
            "release_id": row[0],
            "environment": row[1],
            "action": row[2],
            "idempotency_key": row[3],
            "request_payload_hash": row[4],
            "requested_by": row[5],
            "artifact_id": row[6],
            "target_digest": row[7],
            "target_config_version": row[8],
            "target_schema_version": int(row[9]),
            "previous_release_id": row[10],
            "previous_digest": row[11],
            "previous_config_version": row[12],
            "previous_schema_version": int(row[13]) if row[13] is not None else None,
            "expected_generation": int(row[14]) if row[14] is not None else None,
            "lease_token": row[15],
            "lease_generation": int(row[16]) if row[16] is not None else None,
            "status": row[17],
            "failed_gate": row[18],
            "failure_reason": row[19],
            "routed_digest": row[20],
            "routed_slot": row[21],
            "recovery_target_release_id": row[22],
            "recovery_verified": bool(row[23]),
            "rollback_reason": row[24],
            "pre_existing_record_id": row[25],
            "smoke_record_id": row[26],
            "timings": json.loads(row[27] or "{}"),
            "gates": json.loads(row[28] or "[]"),
            "logs": json.loads(row[29] or "[]"),
            "manifest": json.loads(row[30] or "{}"),
            "started_at": row[31],
            "finished_at": row[32],
            "updated_at": row[33],
        }

    _RELEASE_COLS = """release_id, environment, action, idempotency_key, request_payload_hash,
        requested_by, artifact_id, target_digest, target_config_version, target_schema_version,
        previous_release_id, previous_digest, previous_config_version, previous_schema_version,
        expected_generation, lease_token, lease_generation, status, failed_gate, failure_reason,
        routed_digest, routed_slot, recovery_target_release_id, recovery_verified, rollback_reason,
        pre_existing_record_id, smoke_record_id, timings_json, gates_json, logs_json, manifest_json,
        started_at, finished_at, updated_at"""

    def get_release(self, release_id):
        with self.connection() as conn:
            row = conn.execute(
                self.sql(f"SELECT {self._RELEASE_COLS} FROM releases WHERE release_id = ?"),
                (release_id,),
            ).fetchone()
            return self._row_to_release(row)

    def get_release_by_idempotency(self, environment, idempotency_key):
        with self.connection() as conn:
            row = conn.execute(
                self.sql(
                    f"SELECT {self._RELEASE_COLS} FROM releases WHERE environment = ? AND idempotency_key = ?"
                ),
                (environment, idempotency_key),
            ).fetchone()
            return self._row_to_release(row)

    def list_releases(self, environment=None, status=None, limit=20, offset=0):
        clauses = []
        params = []
        if environment:
            clauses.append("environment = ?")
            params.append(environment)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self.connection() as conn:
            total = conn.execute(self.sql(f"SELECT COUNT(*) FROM releases {where}"), params).fetchone()[0]
            rows = conn.execute(
                self.sql(
                    f"SELECT {self._RELEASE_COLS} FROM releases {where} ORDER BY started_at DESC LIMIT ? OFFSET ?"
                ),
                params + [int(limit), int(offset)],
            ).fetchall()
            return {"items": [self._row_to_release(r) for r in rows], "total": int(total)}

    def list_inflight_releases(self, environment=None):
        active = ("REQUESTED", "VALIDATING", "DEPLOYING", "VERIFYING", "ROLLING_BACK")
        placeholders = ", ".join("?" for _ in active)
        params = list(active)
        env_clause = ""
        if environment:
            env_clause = " AND environment = ?"
            params.append(environment)
        with self.connection() as conn:
            rows = conn.execute(
                self.sql(
                    f"SELECT {self._RELEASE_COLS} FROM releases WHERE status IN ({placeholders}){env_clause} ORDER BY started_at ASC"
                ),
                params,
            ).fetchall()
            return [self._row_to_release(r) for r in rows]

    def append_event(
        self,
        *,
        event_id,
        release_id,
        from_status,
        to_status,
        gate_name=None,
        outcome=None,
        reason=None,
        routed_digest=None,
        details=None,
    ):
        now = _utc_now()
        with self.connection() as conn:
            row = conn.execute(
                self.sql("SELECT COALESCE(MAX(seq), 0) FROM release_events WHERE release_id = ?"),
                (release_id,),
            ).fetchone()
            seq = int(row[0]) + 1
            conn.execute(
                self.sql(
                    """INSERT INTO release_events
                    (event_id, release_id, seq, from_status, to_status, gate_name, outcome, reason, routed_digest, details_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""
                ),
                (
                    event_id,
                    release_id,
                    seq,
                    from_status,
                    to_status,
                    gate_name,
                    outcome,
                    reason,
                    routed_digest,
                    json.dumps(details or {}),
                    now,
                ),
            )
        return seq

    def list_events(self, release_id):
        with self.connection() as conn:
            rows = conn.execute(
                self.sql(
                    """SELECT event_id, release_id, seq, from_status, to_status, gate_name,
                    outcome, reason, routed_digest, details_json, created_at
                    FROM release_events WHERE release_id = ? ORDER BY seq ASC"""
                ),
                (release_id,),
            ).fetchall()
            return [
                {
                    "event_id": r[0],
                    "release_id": r[1],
                    "seq": int(r[2]),
                    "from_status": r[3],
                    "to_status": r[4],
                    "gate_name": r[5],
                    "outcome": r[6],
                    "reason": r[7],
                    "routed_digest": r[8],
                    "details": json.loads(r[9] or "{}"),
                    "created_at": r[10],
                }
                for r in rows
            ]

    # --- Users, Sessions, Audit ---
    def count_users(self):
        with self.connection() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])

    def create_user(self, *, user_id, username, role, password_hash, salt):
        now = _utc_now()
        with self.connection() as conn:
            conn.execute(
                self.sql(
                    "INSERT INTO users (user_id, username, role, password_hash, salt, active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)"
                ),
                (user_id, username, role, password_hash, salt, now),
            )
        return self.get_user_by_username(username)

    def get_user_by_username(self, username):
        with self.connection() as conn:
            row = conn.execute(
                self.sql(
                    "SELECT user_id, username, role, password_hash, salt, active, created_at FROM users WHERE username = ?"
                ),
                (username,),
            ).fetchone()
            if not row:
                return None
            return {
                "user_id": row[0],
                "username": row[1],
                "role": row[2],
                "password_hash": row[3],
                "salt": row[4],
                "active": bool(row[5]),
                "created_at": row[6],
            }

    def list_users_public(self):
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT user_id, username, role, active, created_at FROM users ORDER BY username ASC"
            ).fetchall()
            return [
                {"user_id": r[0], "username": r[1], "role": r[2], "active": bool(r[3]), "created_at": r[4]}
                for r in rows
            ]

    def create_session(self, *, session_id, user_id, username, role, csrf_token, expires_at):
        now = _utc_now()
        with self.connection() as conn:
            conn.execute(
                self.sql(
                    """INSERT INTO sessions
                    (session_id, user_id, username, role, csrf_token, created_at, expires_at, revoked_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, NULL)"""
                ),
                (session_id, user_id, username, role, csrf_token, now, expires_at),
            )
        return self.get_session(session_id)

    def get_session(self, session_id):
        with self.connection() as conn:
            row = conn.execute(
                self.sql(
                    "SELECT session_id, user_id, username, role, csrf_token, created_at, expires_at, revoked_at FROM sessions WHERE session_id = ?"
                ),
                (session_id,),
            ).fetchone()
            if not row:
                return None
            return {
                "session_id": row[0],
                "user_id": row[1],
                "username": row[2],
                "role": row[3],
                "csrf_token": row[4],
                "created_at": row[5],
                "expires_at": row[6],
                "revoked_at": row[7],
            }

    def revoke_session(self, session_id):
        with self.connection() as conn:
            conn.execute(
                self.sql("UPDATE sessions SET revoked_at = ? WHERE session_id = ?"),
                (_utc_now(), session_id),
            )

    def record_audit(self, *, audit_id, actor, role, action, outcome, environment=None, target_id=None, details=None):
        with self.connection() as conn:
            conn.execute(
                self.sql(
                    """INSERT INTO audit_logs
                    (audit_id, actor, role, action, environment, target_id, outcome, details_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"""
                ),
                (
                    audit_id,
                    actor,
                    role,
                    action,
                    environment,
                    target_id,
                    outcome,
                    json.dumps(details or {}),
                    _utc_now(),
                ),
            )

    def list_audit_logs(self, limit=50):
        with self.connection() as conn:
            rows = conn.execute(
                self.sql(
                    "SELECT audit_id, actor, role, action, environment, target_id, outcome, details_json, created_at FROM audit_logs ORDER BY created_at DESC LIMIT ?"
                ),
                (int(limit),),
            ).fetchall()
            return [
                {
                    "audit_id": r[0],
                    "actor": r[1],
                    "role": r[2],
                    "action": r[3],
                    "environment": r[4],
                    "target_id": r[5],
                    "outcome": r[6],
                    "details": json.loads(r[7] or "{}"),
                    "created_at": r[8],
                }
                for r in rows
            ]

    # --- Backup & Restore (Control State) ---
    def export_backup(self):
        """Export sanitized control-plane state (excluding active session tokens)."""
        with self.connection() as conn:
            artifacts = self.list_artifacts()
            environments = self.list_environments()
            leases = self.list_leases()
            releases = [
                self._row_to_release(r)
                for r in conn.execute(f"SELECT {self._RELEASE_COLS} FROM releases ORDER BY started_at ASC").fetchall()
            ]
            events = [
                {
                    "event_id": r[0],
                    "release_id": r[1],
                    "seq": int(r[2]),
                    "from_status": r[3],
                    "to_status": r[4],
                    "gate_name": r[5],
                    "outcome": r[6],
                    "reason": r[7],
                    "routed_digest": r[8],
                    "details": json.loads(r[9] or "{}"),
                    "created_at": r[10],
                }
                for r in conn.execute(
                    "SELECT event_id, release_id, seq, from_status, to_status, gate_name, outcome, reason, routed_digest, details_json, created_at FROM release_events ORDER BY created_at ASC, seq ASC"
                ).fetchall()
            ]
            users = [
                {
                    "user_id": r[0],
                    "username": r[1],
                    "role": r[2],
                    "password_hash": r[3],
                    "salt": r[4],
                    "active": bool(r[5]),
                    "created_at": r[6],
                }
                for r in conn.execute(
                    "SELECT user_id, username, role, password_hash, salt, active, created_at FROM users"
                ).fetchall()
            ]
            audits = self.list_audit_logs(limit=500)
        payload = {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "exported_at": _utc_now(),
            "artifacts": artifacts,
            "environments": environments,
            "leases": leases,
            "releases": releases,
            "release_events": events,
            "users": users,
            "audit_logs": audits,
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        payload["checksum"] = "sha256:" + hashlib.sha256(canonical).hexdigest()
        return payload

    def restore_backup(self, snapshot):
        """Restore control state into this store without initiating any rollout."""
        if not isinstance(snapshot, dict) or "checksum" not in snapshot:
            raise ValueError("Invalid backup snapshot")
        check_copy = {k: v for k, v in snapshot.items() if k != "checksum"}
        canonical = json.dumps(check_copy, sort_keys=True, separators=(",", ":")).encode("utf-8")
        expected = "sha256:" + hashlib.sha256(canonical).hexdigest()
        if snapshot["checksum"] != expected:
            raise ValueError("Backup checksum verification failed")

        self.migrate()
        with self.connection() as conn:
            for tbl in ("release_events", "releases", "environment_leases", "environments", "artifacts", "audit_logs", "sessions", "users"):
                conn.execute(f"DELETE FROM {tbl}")

            for art in snapshot.get("artifacts", []):
                conn.execute(
                    self.sql(
                        """INSERT INTO artifacts (
                            artifact_id, display_name, image_digest, digest_source, image_tag_display,
                            image_config_id, oci_descriptor_json, commit_sha, configuration_version,
                            schema_version, compatible_schema_range_json, fault_mode, notes, created_by, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""
                    ),
                    (
                        art["artifact_id"],
                        art["display_name"],
                        art["image_digest"],
                        art["digest_source"],
                        art.get("image_tag_display"),
                        art.get("image_config_id"),
                        json.dumps(art.get("oci_descriptor")) if art.get("oci_descriptor") else None,
                        art.get("commit_sha"),
                        art["configuration_version"],
                        int(art["schema_version"]),
                        json.dumps(art["compatible_schema_range"]),
                        art.get("fault_mode", "none"),
                        art.get("notes", ""),
                        art.get("created_by", "system"),
                        art["created_at"],
                    ),
                )

            for env in snapshot.get("environments", []):
                conn.execute(
                    self.sql(
                        """INSERT INTO environments (
                            name, display_label, target_type, disposable, requires_admin, generation,
                            current_release_id, current_artifact_id, current_digest, current_config_version,
                            current_schema_version, last_good_release_id, last_good_artifact_id, last_good_digest,
                            last_good_config_version, last_good_schema_version, latest_attempt_release_id,
                            latest_attempt_status, business_gate_status, routed_slot, external_url,
                            target_config_json, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""
                    ),
                    (
                        env["name"],
                        env["display_label"],
                        env["target_type"],
                        1 if env.get("disposable") else 0,
                        1 if env.get("requires_admin") else 0,
                        int(env.get("generation", 1)),
                        env.get("current_release_id"),
                        env.get("current_artifact_id"),
                        env.get("current_digest"),
                        env.get("current_config_version"),
                        env.get("current_schema_version"),
                        env.get("last_good_release_id"),
                        env.get("last_good_artifact_id"),
                        env.get("last_good_digest"),
                        env.get("last_good_config_version"),
                        env.get("last_good_schema_version"),
                        env.get("latest_attempt_release_id"),
                        env.get("latest_attempt_status"),
                        env.get("business_gate_status", "UNVERIFIED"),
                        env.get("routed_slot"),
                        env.get("external_url"),
                        json.dumps(env.get("target_config") or {}),
                        env["updated_at"],
                    ),
                )

            for lease in snapshot.get("leases", []):
                conn.execute(
                    self.sql(
                        """INSERT INTO environment_leases
                        (environment, lease_token, generation, owner_id, acquired_at, expires_at, released_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)"""
                    ),
                    (
                        lease["environment"],
                        lease["lease_token"],
                        int(lease["generation"]),
                        lease["owner_id"],
                        lease["acquired_at"],
                        lease["expires_at"],
                        lease.get("released_at"),
                    ),
                )

            for rel in snapshot.get("releases", []):
                conn.execute(
                    self.sql(
                        """INSERT INTO releases (
                            release_id, environment, action, idempotency_key, request_payload_hash,
                            requested_by, artifact_id, target_digest, target_config_version, target_schema_version,
                            previous_release_id, previous_digest, previous_config_version, previous_schema_version,
                            expected_generation, lease_token, lease_generation, status, failed_gate, failure_reason,
                            routed_digest, routed_slot, recovery_target_release_id, recovery_verified, rollback_reason,
                            pre_existing_record_id, smoke_record_id, timings_json, gates_json, logs_json, manifest_json,
                            started_at, finished_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""
                    ),
                    (
                        rel["release_id"],
                        rel["environment"],
                        rel["action"],
                        rel.get("idempotency_key"),
                        rel["request_payload_hash"],
                        rel["requested_by"],
                        rel["artifact_id"],
                        rel["target_digest"],
                        rel["target_config_version"],
                        int(rel["target_schema_version"]),
                        rel.get("previous_release_id"),
                        rel.get("previous_digest"),
                        rel.get("previous_config_version"),
                        rel.get("previous_schema_version"),
                        rel.get("expected_generation"),
                        rel.get("lease_token"),
                        rel.get("lease_generation"),
                        rel["status"],
                        rel.get("failed_gate"),
                        rel.get("failure_reason"),
                        rel.get("routed_digest"),
                        rel.get("routed_slot"),
                        rel.get("recovery_target_release_id"),
                        1 if rel.get("recovery_verified") else 0,
                        rel.get("rollback_reason"),
                        rel.get("pre_existing_record_id"),
                        rel.get("smoke_record_id"),
                        json.dumps(rel.get("timings") or {}),
                        json.dumps(rel.get("gates") or []),
                        json.dumps(rel.get("logs") or []),
                        json.dumps(rel.get("manifest") or {}),
                        rel["started_at"],
                        rel.get("finished_at"),
                        rel["updated_at"],
                    ),
                )

            for ev in snapshot.get("release_events", []):
                conn.execute(
                    self.sql(
                        """INSERT INTO release_events
                        (event_id, release_id, seq, from_status, to_status, gate_name, outcome, reason, routed_digest, details_json, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""
                    ),
                    (
                        ev["event_id"],
                        ev["release_id"],
                        int(ev["seq"]),
                        ev.get("from_status"),
                        ev["to_status"],
                        ev.get("gate_name"),
                        ev.get("outcome"),
                        ev.get("reason"),
                        ev.get("routed_digest"),
                        json.dumps(ev.get("details") or {}),
                        ev["created_at"],
                    ),
                )

            for usr in snapshot.get("users", []):
                conn.execute(
                    self.sql(
                        "INSERT INTO users (user_id, username, role, password_hash, salt, active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
                    ),
                    (
                        usr["user_id"],
                        usr["username"],
                        usr["role"],
                        usr["password_hash"],
                        usr["salt"],
                        1 if usr.get("active", True) else 0,
                        usr["created_at"],
                    ),
                )

            for aud in snapshot.get("audit_logs", []):
                conn.execute(
                    self.sql(
                        """INSERT INTO audit_logs
                        (audit_id, actor, role, action, environment, target_id, outcome, details_json, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"""
                    ),
                    (
                        aud["audit_id"],
                        aud["actor"],
                        aud["role"],
                        aud["action"],
                        aud.get("environment"),
                        aud.get("target_id"),
                        aud["outcome"],
                        json.dumps(aud.get("details") or {}),
                        aud["created_at"],
                    ),
                )
        return {"restored_releases": len(snapshot.get("releases", [])), "restored_environments": len(snapshot.get("environments", []))}
