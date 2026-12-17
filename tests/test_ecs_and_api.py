"""Milestones 3 & 5 tests: Operator RBAC/CSRF/stale review, backup/restore, and AWS ECS adapter."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient

from platform.adapters.base import FencingError, TargetAllowlistError
from platform.adapters.ecs import EcsFargateAdapter
from platform.api import create_platform_app
from platform.store import PlatformStore

DIGEST_1 = "sha256:" + "1" * 64
DIGEST_2 = "sha256:" + "2" * 64


class FakeEcsClient:
    def __init__(self, account="123456789012", region="us-east-1", active_rev=4, circuit_fail=False):
        self.account = account
        self.region = region
        self.active_rev = active_rev
        self.next_rev = active_rev
        self.circuit_fail = circuit_fail
        self.registered = []
        self.updated = []
        self.service_task_def = f"arn:aws:ecs:{region}:{account}:task-definition/launchcontrol-api-demo:{active_rev}"
        self.td_digests = {self.service_task_def: DIGEST_1}

    def get_caller_identity(self):
        return {"Account": self.account, "Region": self.region, "Arn": f"arn:aws:sts::{self.account}:assumed-role/ci/run"}

    def describe_services(self, cluster, services):
        return {
            "services": [
                {
                    "serviceName": services[0],
                    "status": "ACTIVE",
                    "taskDefinition": self.service_task_def,
                    "deployments": [{"status": "PRIMARY", "rolloutState": "COMPLETED"}],
                }
            ]
        }

    def describe_task_definition(self, task_definition):
        digest = self.td_digests.get(task_definition, DIGEST_1)
        return {
            "taskDefinition": {
                "taskDefinitionArn": task_definition,
                "containerDefinitions": [
                    {"name": "app", "image": f"{self.account}.dkr.ecr.{self.region}.amazonaws.com/launchcontrol-api@{digest}"}
                ],
            }
        }

    def register_task_definition(self, **kwargs):
        self.next_rev += 1
        arn = f"arn:aws:ecs:{self.region}:{self.account}:task-definition/{kwargs['family']}:{self.next_rev}"
        img = kwargs["containerDefinitions"][0]["image"]
        if "@" in img:
            self.td_digests[arn] = img.split("@", 1)[1]
        self.registered.append({"arn": arn, **kwargs})
        return {"taskDefinition": {"taskDefinitionArn": arn}}

    def update_service(self, **kwargs):
        self.updated.append(kwargs)
        state = "FAILED" if self.circuit_fail else "COMPLETED"
        if not self.circuit_fail:
            self.service_task_def = kwargs["taskDefinition"]
        return {
            "service": {
                "serviceName": kwargs["service"],
                "taskDefinition": self.service_task_def,
                "deployments": [
                    {
                        "status": "PRIMARY",
                        "rolloutState": state,
                        "rolloutStateReason": "ECS deployment circuit breaker triggered" if self.circuit_fail else "completed",
                    }
                ],
            }
        }


class EcsAndApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_url = "sqlite:///" + str(self.root / "platform.sqlite3")

    def tearDown(self):
        self.temp.cleanup()

    def _login(self, client, username, password):
        res = client.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(res.status_code, 200)
        return res.json()["csrf_token"]

    def test_api_rbac_csrf_stale_review_and_backup_restore(self):
        app = create_platform_app(
            database_url=self.db_url,
            data_dir=self.root / "runtime",
            seed_demo=True,
            seed_accounts=True,
        )
        with TestClient(app) as client:
            # 1. Viewer cannot deploy or mutate, can read releases and sanitized report
            viewer_csrf = self._login(client, "viewer", "ViewerPass!2026")
            ov = client.get("/api/overview").json()
            self.assertGreaterEqual(len(ov["environments"]), 2)
            rel_id = ov["recent_releases"][0]["release_id"]
            rep = client.get(f"/api/releases/{rel_id}/report")
            self.assertEqual(rep.status_code, 200)
            self.assertNotIn("password", rep.text.lower())

            denied = client.post(
                "/api/deploy",
                json={"environment": "test-site", "artifact_id": "app-v2-good"},
                headers={"X-CSRF-Token": viewer_csrf},
            )
            self.assertEqual(denied.status_code, 403)

            # 2. Operator deploys to test-site, checks stale review conflict, cannot deploy admin-only demo-ecs
            op_csrf = self._login(client, "operator", "OperatorPass!2026")
            preview = client.post(
                "/api/deploy/preview",
                json={"environment": "test-site", "artifact_id": "app-v2-good"},
                headers={"X-CSRF-Token": op_csrf},
            ).json()
            stale_gen = preview["expected_generation"]

            # Operator cannot deploy to requires_admin demo-ecs
            denied_ecs = client.post(
                "/api/deploy",
                json={"environment": "demo-ecs", "artifact_id": "app-v2-good"},
                headers={"X-CSRF-Token": op_csrf},
            )
            self.assertEqual(denied_ecs.status_code, 403)

            # CSRF missing must fail 403
            no_csrf = client.post("/api/deploy", json={"environment": "test-site", "artifact_id": "app-v2-good"})
            self.assertEqual(no_csrf.status_code, 403)

            # Deploy v2-good with fresh generation
            dep_ok = client.post(
                "/api/deploy",
                json={
                    "environment": "test-site",
                    "artifact_id": "app-v2-good",
                    "expected_generation": stale_gen,
                    "idempotency_key": "ui-dep-1",
                },
                headers={"X-CSRF-Token": op_csrf},
            )
            self.assertEqual(dep_ok.status_code, 201)
            self.assertEqual(dep_ok.json()["release"]["status"], "SUCCEEDED")

            # Stale review using old generation must be rejected with 409!
            stale_attempt = client.post(
                "/api/deploy",
                json={
                    "environment": "test-site",
                    "artifact_id": "app-v1-good",
                    "expected_generation": stale_gen,
                },
                headers={"X-CSRF-Token": op_csrf},
            )
            self.assertEqual(stale_attempt.status_code, 409)
            self.assertEqual(stale_attempt.json()["error"], "stale_deployment_review")

            # Rollback preview freshness + stale rollback rejected + custom reason persisted
            rb_prev = client.post(
                "/api/rollback/preview",
                json={"environment": "test-site"},
                headers={"X-CSRF-Token": op_csrf},
            ).json()
            self.assertIn("checked_at", rb_prev)
            self.assertTrue(rb_prev["already_at_target"])
            stale_rb = client.post(
                "/api/rollback",
                json={"environment": "test-site", "expected_generation": stale_gen, "reason": "stale"},
                headers={"X-CSRF-Token": op_csrf},
            )
            self.assertEqual(stale_rb.status_code, 409)
            self.assertEqual(stale_rb.json()["error"], "stale_rollback_review")
            ok_rb = client.post(
                "/api/rollback",
                json={
                    "environment": "test-site",
                    "expected_generation": rb_prev["expected_generation"],
                    "reason": "Prompt 4 verified rollback check",
                },
                headers={"X-CSRF-Token": op_csrf},
            )
            self.assertEqual(ok_rb.status_code, 201)
            self.assertEqual(ok_rb.json()["release"]["status"], "ROLLED_BACK")
            self.assertEqual(ok_rb.json()["release"]["rollback_reason"], "Prompt 4 verified rollback check")
            # Re-promote v2-good so restore check sees DIGEST_2
            client.post(
                "/api/deploy",
                json={"environment": "test-site", "artifact_id": "app-v2-good", "expected_generation": rb_prev["expected_generation"] + 1},
                headers={"X-CSRF-Token": op_csrf},
            )

            # 3. Admin exports backup and restores into a separate DB without triggering a rollout
            adm_csrf = self._login(client, "admin", "AdminPass!2026")
            snap = client.post("/api/operations/backup", headers={"X-CSRF-Token": adm_csrf}).json()
            self.assertIn("checksum", snap)

            # Missing API route returns 404 JSON
            missing_api = client.get("/api/does-not-exist")
            self.assertEqual(missing_api.status_code, 404)
            self.assertEqual(missing_api.headers["content-type"], "application/json")

        # Separate instance restore
        restore_store = PlatformStore("sqlite:///" + str(self.root / "restored.sqlite3"))
        res = restore_store.restore_backup(snap)
        self.assertGreaterEqual(res["restored_releases"], 3)
        self.assertEqual(restore_store.get_environment("test-site")["current_digest"], DIGEST_2)

    def test_ecs_adapter_allowlist_superseded_revision_and_circuit_breaker(self):
        store = PlatformStore("sqlite:///" + str(self.root / "ecs.sqlite3"))
        store.migrate()
        store.ensure_environment(
            name="demo-ecs",
            display_label="Demo ECS",
            target_type="ecs_fargate",
            requires_admin=True,
            target_config={
                "account_id": "123456789012",
                "region": "us-east-1",
                "cluster": "launchcontrol-demo",
                "service": "reference-api",
                "ecr_repository": "123456789012.dkr.ecr.us-east-1.amazonaws.com/launchcontrol-api",
                "task_family": "launchcontrol-api-demo",
                "execution_role_arn": "arn:aws:iam::123456789012:role/exec",
                "task_role_arn": "arn:aws:iam::123456789012:role/task",
                "alb_url": "https://demo-ecs.example.invalid",
            },
        )
        art = {
            "artifact_id": "v2-good",
            "image_digest": DIGEST_2,
            "configuration_version": "cfg-2",
        }
        lease = store.acquire_lease("demo-ecs", "ecs-tok", "admin", "2099-01-01T00:00:00+00:00")

        # Wrong account rejected before update
        bad_acct = EcsFargateAdapter(store, client=FakeEcsClient(account="999999999999"))
        with self.assertRaises(TargetAllowlistError):
            bad_acct.deploy_candidate("demo-ecs", art, lease["lease_token"], lease["generation"])

        # Wrong region rejected before update
        bad_reg = EcsFargateAdapter(store, client=FakeEcsClient(region="eu-west-1"))
        with self.assertRaises(TargetAllowlistError):
            bad_reg.deploy_candidate("demo-ecs", art, lease["lease_token"], lease["generation"])

        # Superseded task revision rejected
        ecs_ok = FakeEcsClient(active_rev=5)
        adapter = EcsFargateAdapter(store, client=ecs_ok)
        with self.assertRaises(FencingError):
            adapter.deploy_candidate("demo-ecs", art, lease["lease_token"], lease["generation"], expected_task_revision=4)

        # Valid digest-pinned task registration & update
        handle = adapter.deploy_candidate("demo-ecs", art, lease["lease_token"], lease["generation"], expected_task_revision=5)
        self.assertIn("@" + DIGEST_2, handle["pinned_image"])
        switched = adapter.switch_route("demo-ecs", handle, lease["lease_token"], lease["generation"])
        self.assertEqual(switched["rollout_state"], "COMPLETED")
        self.assertEqual(switched["planned_digest"], DIGEST_2)
        self.assertEqual(switched["observed_digest"], DIGEST_2)

        # Circuit-breaker failure surfaced truthfully, and rollback reconciles if ECS already reverted to DIGEST_1
        cb_client = FakeEcsClient(circuit_fail=True)
        cb_adapter = EcsFargateAdapter(store, client=cb_client)
        cb_handle = cb_adapter.deploy_candidate("demo-ecs", art, lease["lease_token"], lease["generation"])
        with self.assertRaises(Exception):
            cb_adapter.switch_route("demo-ecs", cb_handle, lease["lease_token"], lease["generation"])
        prev_art = {"artifact_id": "v1-good", "image_digest": DIGEST_1, "configuration_version": "cfg-1"}
        updates_before = len(cb_client.updated)
        reconciled_rb = cb_adapter.rollback_to_previous("demo-ecs", prev_art, lease["lease_token"], lease["generation"])
        self.assertTrue(reconciled_rb["reconciled_circuit_breaker"])
        self.assertEqual(reconciled_rb["observed_digest"], DIGEST_1)
        self.assertEqual(len(cb_client.updated), updates_before)


if __name__ == "__main__":
    unittest.main()
