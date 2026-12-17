# Acceptance Receipt — Prompt 5: AWS ECS Adapter and Reproducible Infrastructure

- **Working Directory:** `C:\Users\Aanya Pathak\OneDrive\Desktop\projects26\Application Deployment Platform`
- **Target / Profile:** `infra/` Terraform modules + `platform/adapters/ecs.py` (`EcsFargateAdapter`)
- **Evidence Boundary:** All local adapter contract and HCL invariant tests passed; live AWS provisioning and ECS rollout checks are `BLOCKED` because `terraform`, `aws` CLI, and authorized AWS credentials are not installed on this host.

## Checks & Verdicts

| Check | Command | Expected | Observed | Status |
|---|---|---|---|---|
| ECS adapter allowlist, superseded rev & CB | `EcsAndApiTests.test_ecs_adapter_allowlist_superseded_revision_and_circuit_breaker` | Reject wrong account/region & superseded revision; pin `@sha256:...`; surface circuit breaker failure | All contract checks passed with `FakeEcsClient` | PASS |
| Terraform HCL & CI OIDC checks | `IacAndPackagingTests.test_terraform_files_enforce_ownership_lockfile_and_oidc_bounds` | `ignore_changes = [task_definition]`, S3 `use_lockfile = true`, private RDS, OIDC repo bound | All structural invariants verified | PASS |
| Live `terraform validate` / `plan` / `apply` & live ECS deploy | `terraform -chdir=infra/environments/staging validate` | Live AWS validation and Fargate rollout | `terraform` and `aws` CLIs not found on host; no AWS credentials configured | BLOCKED |

## Next Safe Check
In an authorized AWS environment with Terraform >= 1.10 and AWS CLI configured:
`terraform fmt -check -recursive infra/ && terraform -chdir=infra/environments/staging init -backend-config=backend.hcl && terraform -chdir=infra/environments/staging validate`
