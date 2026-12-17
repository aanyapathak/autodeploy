"""Milestone 1 acceptance tests: versioned migrations, ASGI parity, smoke revision checks, and immutable manifests."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.asgi import create_asgi_app
from app.service import EXPECTED_SCHEMA_VERSION, Store, sanitize_log_value
from app.smoke import SmokeCheckError, run as run_smoke
from platform.artifacts import (
    ArtifactValidationError,
    build_release_manifest,
    check_schema_compatibility,
)
from tests.test_service import running

DIGEST_A = "sha256:" + "a" * 64
DIGEST_B = "sha256:" + "b" * 64
CONFIG_ID_C = "sha256:" + "c" * 64


class FoundationTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "foundation.sqlite3"
        self.db_url = "sqlite:///" + str(self.db_path)

    def tearDown(self):
        self.temp.cleanup()

    def test_idempotent_forward_migration_on_populated_store(self):
        store = Store(self.db_url)
        first = store.migrate(target_version=1)
        self.assertEqual(first["schema_version"], 1)
        created, is_new = store.create("Existing ticket", "Created under v1", "mig-v1-key")
        self.assertTrue(is_new)

        second = store.migrate()
        self.assertEqual(second["applied"], [2])
        self.assertEqual(second["schema_version"], EXPECTED_SCHEMA_VERSION)
        self.assertEqual(store.count_requests(), 1)
        self.assertEqual(store.get(created["id"]), created)

        # Running migration a second time at target schema must be a strict no-op.
        third = store.migrate()
        self.assertEqual(third["applied"], [])
        self.assertEqual(third["schema_version"], EXPECTED_SCHEMA_VERSION)
        self.assertEqual(store.count_requests(), 1)
        self.assertEqual(len(store.migration_history()), 2)

    def test_unsupported_schema_readiness_failure(self):
        store = Store(self.db_url)
        store.migrate()
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                "INSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES (99, 'future', 'x', '2026-12-17T00:00:00Z')"
            )
            conn.commit()
        client = TestClient(create_asgi_app(database_url=self.db_url))
        res = client.get("/ready")
        self.assertEqual(res.status_code, 503)
        body = res.json()
        self.assertEqual(body["status"], "not_ready")
        self.assertEqual(body["reason"], "unsupported_schema_version")
        self.assertEqual(body["observed_schema_version"], 99)

    def test_asgi_app_parity_and_no_secret_version(self):
        with patch.dict(
            os.environ,
            {
                "IMAGE_DIGEST": DIGEST_A,
                "IMAGE_VERSION": "v1.0.0",
                "CONFIGURATION_VERSION": "cfg-1",
                "COMMIT_SHA": "abc1234",
                "DATABASE_URL": self.db_url,
            },
        ):
            client = TestClient(create_asgi_app(database_url=self.db_url))
            self.assertEqual(client.get("/live").status_code, 200)
            self.assertEqual(client.get("/ready").json()["schema_version"], EXPECTED_SCHEMA_VERSION)
            ver = client.get("/version").json()
            self.assertEqual(ver["image_digest"], DIGEST_A)
            self.assertNotIn("DATABASE_URL", json.dumps(ver))
            created = client.post("/requests", json={"title": "ASGI check", "description": "desc"}, headers={"Idempotency-Key": "k1"})
            self.assertEqual(created.status_code, 201)
            rid = created.json()["id"]
            self.assertEqual(client.get(f"/requests/{rid}").json()["title"], "ASGI check")

    def test_smoke_validates_under_python_optimization_and_checks_revision(self):
        with patch.dict(os.environ, {"IMAGE_DIGEST": DIGEST_A, "CONFIGURATION_VERSION": "cfg-a"}):
            with running(self.db_path) as base:
                # Run under python -O to verify assertions are not stripped
                proc = subprocess.run(
                    [
                        sys.executable,
                        "-O",
                        "-m",
                        "app.smoke",
                        base,
                        "--expected-digest",
                        DIGEST_A,
                        "--expected-config",
                        "cfg-a",
                    ],
                    cwd=Path(__file__).resolve().parents[1],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                out = json.loads(proc.stdout)
                self.assertEqual(out["status"], "PASS")
                self.assertTrue(out["synthetic"])
                with self.assertRaises(SmokeCheckError):
                    run_smoke(base, expected_digest=DIGEST_B)

    def test_manifest_rejects_mutable_tags_config_ids_and_protected_faults(self):
        manifest = build_release_manifest(
            artifact_id="app-v1",
            image_digest=DIGEST_A,
            digest_source="oci_layout_descriptor",
            oci_descriptor={"digest": DIGEST_A, "mediaType": "application/vnd.oci.image.manifest.v1+json", "size": 1024},
            image_config_id=CONFIG_ID_C,
            image_tag_display="v1.0.0-display",
            configuration_version="cfg-1",
            schema_version=2,
            environment="staging",
            commit_sha=None,
        )
        self.assertIsNone(manifest["source_provenance"]["commit_sha"])
        self.assertEqual(manifest["image_digest"], DIGEST_A)
        self.assertEqual(manifest["image_config_id"], CONFIG_ID_C)

        with self.assertRaises(ArtifactValidationError):
            build_release_manifest(
                artifact_id="bad-tag",
                image_digest="launchcontrol:latest",
                digest_source="registry_manifest",
                configuration_version="cfg-1",
                schema_version=2,
                environment="staging",
            )
        with self.assertRaises(ArtifactValidationError):
            build_release_manifest(
                artifact_id="config-id-as-digest",
                image_digest=CONFIG_ID_C,
                digest_source="registry_manifest",
                image_config_id=CONFIG_ID_C,
                configuration_version="cfg-1",
                schema_version=2,
                environment="staging",
            )
        with self.assertRaises(ArtifactValidationError):
            build_release_manifest(
                artifact_id="fault-in-prod",
                image_digest=DIGEST_A,
                digest_source="registry_manifest",
                configuration_version="cfg-1",
                schema_version=2,
                environment="production",
                fault_mode="business",
                disposable_target=False,
            )

        ok, reason = check_schema_compatibility([1, 1], 2)
        self.assertFalse(ok)
        self.assertIn("incompatible", reason)

    def test_log_sanitization_redacts_secrets(self):
        redacted = sanitize_log_value("postgresql://user:supersecret@db:5432/requests")
        self.assertNotIn("supersecret", redacted)
        self.assertIn("[REDACTED]", redacted)


if __name__ == "__main__":
    unittest.main()
