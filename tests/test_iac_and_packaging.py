"""Milestone 5 & 6 contract tests: Terraform HCL invariants, CI workflow safety, and SPA serving."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import yaml
from fastapi.testclient import TestClient

from platform.api import create_platform_app

ROOT = Path(__file__).resolve().parents[1]


class IacAndPackagingTests(unittest.TestCase):
    def test_terraform_files_enforce_ownership_lockfile_and_oidc_bounds(self):
        svc_tf = (ROOT / "infra" / "modules" / "service" / "main.tf").read_text(encoding="utf-8")
        self.assertIn("ignore_changes = [task_definition]", svc_tf)
        self.assertIn("deployment_circuit_breaker", svc_tf)
        self.assertIn("rollback = true", svc_tf)

        db_tf = (ROOT / "infra" / "modules" / "database" / "main.tf").read_text(encoding="utf-8")
        self.assertIn("publicly_accessible    = false", db_tf)
        self.assertIn("storage_encrypted      = true", db_tf)

        id_tf = (ROOT / "infra" / "modules" / "identities" / "main.tf").read_text(encoding="utf-8")
        self.assertIn("aanyapathak/autodeploy", id_tf)
        self.assertIn("token.actions.githubusercontent.com:sub", id_tf)

        for env_name in ("staging", "demo"):
            main_tf = (ROOT / "infra" / "environments" / env_name / "main.tf").read_text(encoding="utf-8")
            backend_hcl = (ROOT / "infra" / "environments" / env_name / "backend.hcl").read_text(encoding="utf-8")
            self.assertIn("use_lockfile = true", main_tf)
            self.assertIn("use_lockfile = true", backend_hcl)
            self.assertNotIn("dynamodb_table", main_tf)

    def test_ci_workflow_pins_shas_and_denies_pr_deploy_authority(self):
        wf = yaml.safe_load((ROOT / ".github" / "workflows" / "ci-cd.yml").read_text(encoding="utf-8"))
        self.assertEqual(wf["permissions"]["contents"], "read")
        validate_job = wf["jobs"]["validate"]
        self.assertNotIn("permissions", validate_job)
        for step in validate_job["steps"]:
            if "uses" in step:
                ref = step["uses"].split("@", 1)[1]
                self.assertEqual(len(ref), 40, f"Action {step['uses']} must be pinned to 40-char commit SHA")
        promote_job = wf["jobs"]["build-and-promote"]
        self.assertEqual(promote_job["if"], "github.event_name == 'workflow_dispatch'")

    def test_spa_routes_404_missing_assets_and_json_api_errors(self):
        with TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dist = tmp_path / "dist"
            (dist / "assets").mkdir(parents=True)
            (dist / "index.html").write_text("<!doctype html><html><body>LaunchControl</body></html>", encoding="utf-8")
            (dist / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")

            app = create_platform_app(
                database_url="sqlite:///" + str(tmp_path / "spa.sqlite3"),
                data_dir=tmp_path / "rt",
                seed_demo=True,
                seed_accounts=True,
                web_dist_dir=dist,
            )
            with TestClient(app) as client:
                self.assertEqual(client.get("/overview").status_code, 200)
                self.assertEqual(client.get("/releases/rel-abc").status_code, 200)
                self.assertEqual(client.get("/assets/app.js").status_code, 200)
                self.assertEqual(client.get("/assets/missing.js").status_code, 404)
                api_err = client.get("/api/overview")
                self.assertEqual(api_err.status_code, 401)
                self.assertEqual(api_err.headers["content-type"], "application/json")
                self.assertEqual(json.loads(api_err.text)["error"], "unauthorized")


if __name__ == "__main__":
    unittest.main()
