# Acceptance Receipt — Prompt 5: AWS ECS Adapter and Reproducible Infrastructure

- **Working Directory:** `C:\Users\Aanya Pathak\OneDrive\Desktop\projects26\Application Deployment Platform`
- **Target / Profile:** `infra/` Terraform modules + `platform/adapters/ecs.py` (`EcsFargateAdapter`) + `.github/workflows/ci-cd.yml`
- **Evidence Boundary:** Local ECS adapter contract tests and Terraform/CI structural invariant tests passed; live AWS provisioning and live ECS rollout checks remain `BLOCKED` because `terraform`, `aws` CLI, and authorized AWS account credentials are not present on this host.

## Checks & Verdicts

| Check | Command | Expected | Observed | Status |
|---|---|---|---|---|
| Prompt 4 prerequisite recheck | `python -m unittest tests.test_controller_and_recovery -v` | All controller/recovery/fencing tests pass | 7 passed, 0 failed | PASS |
| ECS adapter allowlist, planned-vs-observed digest, superseded rev & CB reconciliation | `EcsAndApiTests.test_ecs_adapter_allowlist_superseded_revision_and_circuit_breaker` | Reject wrong account/region & superseded revision; verify `planned_digest == observed_digest`; reconcile ECS circuit-breaker reversion without issuing duplicate `update_service` | All contract assertions passed (`reconciled_circuit_breaker=True`, `observed_digest=DIGEST_1`) | PASS |
| Terraform HCL & CI OIDC checks | `IacAndPackagingTests.test_terraform_files_enforce_ownership_lockfile_and_oidc_bounds` | `ignore_changes = [task_definition]`, S3 `use_lockfile = true`, private RDS, OIDC repo `aanyapathak/autodeploy`, SHA-pinned CI actions | All structural invariants verified | PASS |
| Full local verification (`RUN_POSTGRES_INTEGRATION=0`) | `python .\scripts\verify.py` | 26 passed, 3 skipped (Docker offline); `py_compile`, `tsc`, `vite build` pass | 26 passed, 3 skipped, `vite build` passed in 2.01s | PASS |
| Live `terraform validate` / `plan` / `apply` & live ECS deploy | `terraform -chdir=infra/environments/staging validate` | Live AWS validation and Fargate rollout | `terraform` and `aws` CLIs not found on host; no AWS credentials configured | BLOCKED |

## Next Safe Check
In an authorized AWS environment with Terraform >= 1.10 and AWS CLI configured:
`terraform fmt -check -recursive infra/ && terraform -chdir=infra/environments/staging init -backend-config=backend.hcl && terraform -chdir=infra/environments/staging validate`
