"""Milestones 2 & 4 tests: durable controller, fenced leases, recovery verification, and fault scenarios."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.smoke import run as run_smoke
from platform.adapters.base import FencingError, TargetAllowlistError
from platform.adapters.local_slots import AllowlistedRunner, LocalTwoSlotAdapter
from platform.controller import (
    IdempotencyConflictError,
    LeaseConflictError,
    ReleaseController,
    SimulatedCrashError,
    StaleReviewError,
)
from platform.store import PlatformStore

DIGEST_V1 = "sha256:" + "1" * 64
DIGEST_V2 = "sha256:" + "2" * 64
DIGEST_BAD_BIZ = "sha256:" + "3" * 64
DIGEST_BAD_READY = "sha256:" + "4" * 64
DIGEST_BAD_START = "sha256:" + "5" * 64
DIGEST_SLOW = "sha256:" + "6" * 64
DIGEST_INCOMPAT = "sha256:" + "7" * 64


class ControllerAndRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = PlatformStore("sqlite:///" + str(self.root / "ctrl.sqlite3"))
        self.store.migrate()
        self.runner = AllowlistedRunner(self.store, self.root / "runtime")
        self.adapter = LocalTwoSlotAdapter(self.store, self.runner)
        self.ctrl = ReleaseController(self.store, {"local_two_slot": self.adapter})

        self.store.ensure_environment(
            name="test-site",
            display_label="Test site",
            target_type="local_two_slot",
            disposable=True,
            requires_admin=False,
        )
        self.runner.ensure_environment_runtime("test-site")
        self.store.ensure_environment(
            name="staging",
            display_label="Staging",
            target_type="local_two_slot",
            disposable=False,
            requires_admin=False,
        )
        self.runner.ensure_environment_runtime("staging")

        for art in (
            {
                "artifact_id": "v1-good",
                "display_name": "v1 Good",
                "image_digest": DIGEST_V1,
                "digest_source": "registry_manifest",
                "configuration_version": "cfg-1",
                "schema_version": 2,
                "compatible_schema_range": [1, 2],
                "fault_mode": "none",
                "created_by": "test",
            },
            {
                "artifact_id": "v2-good",
                "display_name": "v2 Good",
                "image_digest": DIGEST_V2,
                "digest_source": "registry_manifest",
                "configuration_version": "cfg-2",
                "schema_version": 2,
                "compatible_schema_range": [1, 2],
                "fault_mode": "none",
                "created_by": "test",
            },
            {
                "artifact_id": "v3-bad-biz",
                "display_name": "v3 Business Fault",
                "image_digest": DIGEST_BAD_BIZ,
                "digest_source": "registry_manifest",
                "configuration_version": "cfg-3-biz",
                "schema_version": 2,
                "compatible_schema_range": [1, 2],
                "fault_mode": "business",
                "created_by": "test",
            },
            {
                "artifact_id": "v4-bad-ready",
                "display_name": "v4 Readiness Fault",
                "image_digest": DIGEST_BAD_READY,
                "digest_source": "registry_manifest",
                "configuration_version": "cfg-4-ready",
                "schema_version": 2,
                "compatible_schema_range": [1, 2],
                "fault_mode": "readiness",
                "created_by": "test",
            },
            {
                "artifact_id": "v5-bad-start",
                "display_name": "v5 Startup Fault",
                "image_digest": DIGEST_BAD_START,
                "digest_source": "registry_manifest",
                "configuration_version": "cfg-5-start",
                "schema_version": 2,
                "compatible_schema_range": [1, 2],
                "fault_mode": "startup",
                "created_by": "test",
            },
            {
                "artifact_id": "v6-slow",
                "display_name": "v6 Slow Delay",
                "image_digest": DIGEST_SLOW,
                "digest_source": "registry_manifest",
                "configuration_version": "cfg-6-slow",
                "schema_version": 2,
                "compatible_schema_range": [1, 2],
                "fault_mode": "delay",
                "created_by": "test",
            },
            {
                "artifact_id": "v0-old-schema",
                "display_name": "v0 Incompatible Schema",
                "image_digest": DIGEST_INCOMPAT,
                "digest_source": "registry_manifest",
                "configuration_version": "cfg-0",
                "schema_version": 1,
                "compatible_schema_range": [1, 1],
                "fault_mode": "none",
                "created_by": "test",
            },
        ):
            self.store.save_artifact(art)

    def tearDown(self):
        self.runner.shutdown_all()
        self.temp.cleanup()

    def test_two_slot_deploy_idempotency_and_data_survival(self):
        r1, replayed = self.ctrl.submit_release(
            environment="test-site",
            artifact_id="v1-good",
            actor="op1",
            idempotency_key="dep-1",
            observation_seconds=0.01,
        )
        self.assertFalse(replayed)
        self.assertEqual(r1["status"], "SUCCEEDED")
        self.assertEqual(r1["routed_slot"], "blue")
        self.assertEqual(r1["routed_digest"], DIGEST_V1)

        # Idempotent replay returns exact release without duplicate rollout
        r1_dup, replayed_dup = self.ctrl.submit_release(
            environment="test-site",
            artifact_id="v1-good",
            actor="op1",
            idempotency_key="dep-1",
        )
        self.assertTrue(replayed_dup)
        self.assertEqual(r1_dup["release_id"], r1["release_id"])

        # Conflicting idempotency key rejected
        with self.assertRaises(IdempotencyConflictError):
            self.ctrl.submit_release(
                environment="test-site",
                artifact_id="v2-good",
                actor="op1",
                idempotency_key="dep-1",
            )

        # Create durable record on blue slot, then promote green slot v2-good and verify record survives!
        ext_url = self.store.get_environment("test-site")["external_url"]
        pre = run_smoke(ext_url, expected_digest=DIGEST_V1)
        r2, _ = self.ctrl.submit_release(
            environment="test-site",
            artifact_id="v2-good",
            actor="op1",
            idempotency_key="dep-2",
            pre_existing_record_id=pre["request_id"],
            observation_seconds=0.01,
        )
        self.assertEqual(r2["status"], "SUCCEEDED")
        self.assertEqual(r2["routed_slot"], "green")
        self.assertEqual(r2["routed_digest"], DIGEST_V2)
        self.assertEqual(r2["previous_release_id"], r1["release_id"])
        post = run_smoke(ext_url, expected_digest=DIGEST_V2, pre_existing_id=pre["request_id"])
        self.assertEqual(post["pre_existing_verified"], pre["request_id"])

    def test_stale_worker_fencing_and_competing_lease(self):
        self.ctrl.submit_release(environment="test-site", artifact_id="v1-good", actor="op1", observation_seconds=0.01)
        # Acquire lease gen 2 directly (simulating a stale worker holding gen 2 after lease expires/replaced)
        stale_lease = self.store.acquire_lease("test-site", "stale-tok", "worker-a", "2020-01-01T00:00:00+00:00")
        fresh_lease = self.store.acquire_lease("test-site", "fresh-tok", "worker-b", "2099-01-01T00:00:00+00:00")
        self.assertGreater(fresh_lease["generation"], stale_lease["generation"])

        # Competing deploy while fresh lease active is rejected
        with self.assertRaises(LeaseConflictError):
            self.ctrl.submit_release(environment="test-site", artifact_id="v2-good", actor="op2")

        # Stale worker trying to mutate the external proxy at switch boundary must be fenced!
        with self.assertRaises(FencingError):
            self.runner.switch_slot("test-site", "green", stale_lease["lease_token"], stale_lease["generation"])
        self.store.release_lease("test-site", force=True)

    def test_held_worker_at_switch_boundary_is_fenced_and_previous_serves_during_validation(self):
        self.ctrl.submit_release(environment="test-site", artifact_id="v1-good", actor="op1", observation_seconds=0.01)
        ext_url = self.store.get_environment("test-site")["external_url"]
        observed_during_validation = {}

        def hold_and_supersede(lease, _candidate):
            # Confirm previous version (v1-good) is still serving externally during candidate validation
            observed_during_validation["smoke"] = run_smoke(ext_url, expected_digest=DIGEST_V1)
            # Expire worker's lease and let a newer lease take ownership before switch_route runs
            with self.store.connection() as conn:
                conn.execute(
                    self.store.sql("UPDATE environment_leases SET expires_at = ? WHERE environment = ?"),
                    ("2020-01-01T00:00:00+00:00", "test-site"),
                )
            newer = self.store.acquire_lease("test-site", "newer-tok", "worker-new", "2099-01-01T00:00:00+00:00")
            observed_during_validation["newer_gen"] = newer["generation"]

        fenced_rel, _ = self.ctrl.submit_release(
            environment="test-site",
            artifact_id="v2-good",
            actor="op-stale",
            observation_seconds=0.01,
            test_hooks={"before_switch": hold_and_supersede},
        )
        self.assertEqual(observed_during_validation["smoke"]["status"], "PASS")
        self.assertEqual(fenced_rel["status"], "FAILED")
        self.assertEqual(fenced_rel["failed_gate"], "fenced_route_switch")
        self.assertEqual(fenced_rel["routed_digest"], DIGEST_V1)
        # Newer worker's lease must still be intact and external route must still serve v1-good
        active_lease = self.store.get_lease("test-site")
        self.assertIsNone(active_lease["released_at"])
        self.assertEqual(active_lease["lease_token"], "newer-tok")
        self.assertEqual(self.adapter.read_routed_state("test-site")["routed_digest"], DIGEST_V1)
        self.store.release_lease("test-site", force=True)

    def test_crash_after_switch_and_restart_reconciliation(self):
        self.ctrl.submit_release(environment="test-site", artifact_id="v1-good", actor="op1", observation_seconds=0.01)
        with self.assertRaises(SimulatedCrashError):
            self.ctrl.submit_release(
                environment="test-site",
                artifact_id="v2-good",
                actor="op1",
                observation_seconds=0.01,
                test_hooks={"crash_after_switch": True},
            )
        # Restart controller against same store and runner: reconcile_all must verify v2 is already serving!
        restarted_ctrl = ReleaseController(self.store, {"local_two_slot": self.adapter})
        reports = restarted_ctrl.reconcile_all()
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]["reconciled_to"], "SUCCEEDED")
        self.assertEqual(reports[0]["routed_digest"], DIGEST_V2)
        self.assertEqual(self.store.get_environment("test-site")["current_digest"], DIGEST_V2)

    def test_business_failure_despite_green_liveness_recovers_and_preserves_data(self):
        r1, _ = self.ctrl.submit_release(environment="test-site", artifact_id="v1-good", actor="op1", observation_seconds=0.01)
        ext_url = self.store.get_environment("test-site")["external_url"]
        durable = run_smoke(ext_url, expected_digest=DIGEST_V1)

        r_bad, _ = self.ctrl.submit_release(
            environment="test-site",
            artifact_id="v3-bad-biz",
            actor="op1",
            pre_existing_record_id=durable["request_id"],
            observation_seconds=0.01,
        )
        self.assertEqual(r_bad["status"], "ROLLED_BACK")
        self.assertEqual(r_bad["failed_gate"], "business_smoke_test")
        self.assertTrue(r_bad["recovery_verified"])
        self.assertEqual(r_bad["recovery_target_release_id"], r1["release_id"])
        self.assertEqual(r_bad["routed_digest"], DIGEST_V1)
        self.assertIn("detection_delay_seconds", r_bad["timings"])
        self.assertIn("recovery_verification_seconds", r_bad["timings"])
        # External route confirms v1-good is serving and pre-existing record still exists
        verified = run_smoke(ext_url, expected_digest=DIGEST_V1, pre_existing_id=durable["request_id"])
        self.assertEqual(verified["status"], "PASS")

    def test_startup_readiness_slow_first_deploy_and_recovery_failed(self):
        # 1. First-ever deploy failure has no previous known-good -> FAILED (not ROLLED_BACK)
        r_first, _ = self.ctrl.submit_release(
            environment="test-site",
            artifact_id="v5-bad-start",
            actor="op1",
            observation_seconds=0.01,
        )
        self.assertEqual(r_first["status"], "FAILED")
        self.assertEqual(r_first["rollback_reason"], "no_previous_known_good")
        self.assertFalse(r_first["recovery_verified"])

        # Seed healthy v1-good
        self.ctrl.submit_release(environment="test-site", artifact_id="v1-good", actor="op1", observation_seconds=0.01)

        # 2. Readiness failure blocked before switch
        r_ready, _ = self.ctrl.submit_release(environment="test-site", artifact_id="v4-bad-ready", actor="op1", observation_seconds=0.01)
        self.assertEqual(r_ready["status"], "ROLLED_BACK")
        self.assertEqual(r_ready["failed_gate"], "readiness_probe")

        # 3. Slow delay exceeds smoke budget
        r_slow, _ = self.ctrl.submit_release(
            environment="test-site",
            artifact_id="v6-slow",
            actor="op1",
            smoke_timeout=0.05,
            observation_seconds=0.01,
        )
        self.assertEqual(r_slow["status"], "ROLLED_BACK")
        self.assertEqual(r_slow["failed_gate"], "business_smoke_test")

        # 4. Recovery itself fails -> RECOVERY_FAILED
        r_rec_fail, _ = self.ctrl.submit_release(
            environment="test-site",
            artifact_id="v3-bad-biz",
            actor="op1",
            observation_seconds=0.01,
            test_hooks={"rollback_fault_override": "business"},
        )
        self.assertEqual(r_rec_fail["status"], "RECOVERY_FAILED")
        self.assertFalse(r_rec_fail["recovery_verified"])

    def test_incompatible_schema_rollback_rejected_and_fault_disallowed_on_staging(self):
        # Fault injection must be rejected on non-disposable staging
        with self.assertRaises(Exception):
            self.ctrl.submit_release(environment="staging", artifact_id="v3-bad-biz", actor="op1")

        # Deploy v0-old-schema (compatible only with [1,1])? First ensure DB is v2 so v0 is rejected,
        # OR set last_good_artifact_id to v0-old-schema while DB is v2, then fail v3-bad-biz -> unsafe rollback rejected!
        self.ctrl.submit_release(environment="test-site", artifact_id="v1-good", actor="op1", observation_seconds=0.01)
        self.store.update_environment("test-site", last_good_artifact_id="v0-old-schema")
        r_incompat, _ = self.ctrl.submit_release(
            environment="test-site",
            artifact_id="v3-bad-biz",
            actor="op1",
            observation_seconds=0.01,
        )
        self.assertEqual(r_incompat["status"], "FAILED")
        self.assertIn("incompatible_schema_for_rollback", r_incompat["rollback_reason"])
        self.assertFalse(r_incompat["recovery_verified"])


if __name__ == "__main__":
    unittest.main()
