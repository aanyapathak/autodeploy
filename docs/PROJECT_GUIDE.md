# 01 — Application Deployment Platform

**Focus:** cloud, DevOps, reliability engineering.  
**Build:** one Git-to-AWS deployment platform for one containerized application template.  
**Planning estimate:** 7–10 weeks at 10–15 focused hours per week. Targets below are proposed acceptance criteria, not measured results.

## 1. The problem and the finished product

A developer should be able to push a tested change, see exactly what will be released, deploy it reproducibly, and recover when the release is unhealthy. The platform must make infrastructure, application versions, configuration, release status, and recovery evidence traceable.

Use a small “service request” API as the reference application. It creates and retrieves requests in PostgreSQL and exposes health endpoints. This is more useful than a static hello-world container because database connectivity and schema compatibility create realistic release failures.

The finished demonstration shows a good version running, a successful update, a deliberately broken update, automatic or operator-triggered recovery, and a report showing how long each stage took.

## 2. Scope and measurable target

The first release supports one AWS account, one region, one repository, a staging environment, and a production-like demo environment. Choose ECS Fargate initially. Add Kubernetes only after the deployment and recovery workflow is reliable.

| Capability | First-release acceptance |
|---|---|
| Infrastructure | Recreated from Terraform in a clean test environment |
| Artifact identity | Every release references an immutable image digest and Git commit |
| Release safety | Tests, readiness, and a business smoke test gate promotion |
| Recovery | Every injected failure has an explicit terminal status |
| Speed | Initial goal: median ordinary deployment under 10 minutes |
| Recovery speed | Initial goal: verified recovery within 5 minutes of failure detection |
| Evidence | At least 10 successful releases and 5 deliberately failed releases recorded |

Exclude a multi-tenant developer portal, multi-cloud support, arbitrary application languages, and automatic reversal of destructive database migrations from the MVP.

## 3. Prerequisites and architecture

Learn basic Docker images, HTTP health checks, IAM roles, subnets, Terraform state, and GitHub Actions. Develop the application locally with Docker Compose. A laptop with approximately 16 GB RAM is a practical starting point; cloud infrastructure is needed only for the AWS phase.

```text
Git commit → GitHub Actions → tests → image build → ECR image digest
                                      |
Terraform → VPC / IAM / ALB / ECS / database / logs
                                      |
release controller → ECS service update → smoke tests → release record
                                      |
                               rollback + verification
```

Terraform owns infrastructure. The release controller owns application revision changes. Decide that ownership explicitly so a later infrastructure apply does not silently replace a newly deployed revision. Record the deployed revision in the release system and document the Terraform lifecycle treatment of the service revision.

Use an application task role for runtime access, an execution role for pulling images and logging, and a separate deployment role for CI. Restrict GitHub OIDC trust to the intended repository and environment using the actual token subject format for that repository. [GitHub’s AWS OIDC guide](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws) explains the short-lived credential flow.

## 4. Repository and contracts

```text
app/                    API, migrations, health handlers
infra/bootstrap/        state storage setup
infra/modules/          network, service, database, identities
infra/environments/     staging and demo environment inputs
platform/               deployment and rollback orchestration
tests/smoke/             externally visible behavior checks
tests/failure/           controlled broken-release scenarios
.github/workflows/       validation, build, release
docs/                    architecture, operations, decisions
evidence/                sanitized release reports
```

Application endpoints:

- `GET /live`: process is alive; avoid depending on the database here.
- `GET /ready`: this instance can serve requests, including required dependencies.
- `GET /version`: commit, image version, and configuration version; no secrets.
- `POST /requests` and `GET /requests/{id}`: business smoke-test workflow.

A release record needs `release_id, environment, commit_sha, image_digest, task_definition_arn, configuration_version, previous_release_id, started_at, finished_at, status`. Store append-only transition events separately. Suggested states:

```text
REQUESTED → VALIDATING → DEPLOYING → VERIFYING → SUCCEEDED
                              ↘ FAILED → ROLLING_BACK → ROLLED_BACK
                                                    ↘ RECOVERY_FAILED
```

Use a lock per application/environment. Duplicate release requests with the same idempotency key return the existing release. A stale worker cannot mark a newer release successful.

## 5. Detailed implementation sequence

### Phase A — Make the application observable locally

1. Implement the four endpoint groups above with structured request logs.
2. Add a request identifier and a version field to each log entry.
3. Create a database migration and seed script. Use synthetic records.
4. Build a container that runs as a non-root user and receives configuration at runtime.
5. Write a smoke test that creates a request, retrieves it, and checks its fields.
6. Add controlled failure switches in a test-only build: startup failure, readiness failure, delayed response, and business endpoint error.
7. Start the Compose application, run the smoke test, restart the container, and verify the database record still exists.

**Deliverable:** a local application whose healthy and broken behavior can be reproduced. **Exit check:** the smoke test fails for the intended reason for each injected fault.

### Phase B — Provision infrastructure

1. Write down the region, naming scheme, resource tags, and allowed ingress.
2. Bootstrap an encrypted, versioned state bucket and restrict its IAM access.
3. Configure remote state locking. Terraform’s S3 backend supports `use_lockfile`; the older DynamoDB locking option is deprecated in the current documentation. Match the configuration to your pinned Terraform version. [S3 backend reference](https://developer.hashicorp.com/terraform/language/backend/s3).
4. Create network, security groups, registry, ECS service, load balancer, database, logs, and secret references.
5. Keep the database private. Allow access only from the application security group.
6. Decide how tasks reach the registry and secret service: NAT and private endpoints have different cost and routing consequences. Record the chosen design.
7. Expose only the load balancer publicly. Add TLS for any internet-accessible demo.
8. Run these standard commands from the appropriate Terraform directory:

```bash
terraform fmt -check -recursive
terraform init
terraform validate
terraform plan -out=reviewed.tfplan
terraform apply reviewed.tfplan
```

Review the plan before applying. Preserve the state backend during routine teardown so recovery and audit remain possible.

**Exit check:** a fresh environment runs the known-good image and passes the external smoke test.

### Phase C — Build the CI pipeline

1. On pull requests, run application tests, dependency checks, image build validation, and Terraform checks.
2. Give pull-request validation no deployment authority.
3. On an approved release commit, build the image once and push it to ECR.
4. Resolve and save the image digest. Promote the same digest between environments.
5. Pin workflow actions to reviewed commit SHAs and keep dependency updates explicit.
6. Authenticate to AWS through OIDC. Do not store permanent cloud access keys in the repository.
7. Generate a release manifest with commit, digest, configuration version, migration status, and test summary.
8. Retain the previous successful release manifest before modifying the service.

**Exit check:** two executions of the same release request cannot create two conflicting deployments.

### Phase D — Implement deployment and health gates

1. Acquire the environment lock and create the release record.
2. Validate the manifest and ensure the image exists.
3. Register the task definition with the immutable digest and secret references.
4. Update ECS using a bounded rolling deployment configuration.
5. Wait for service stability with an overall timeout.
6. Run readiness and business smoke checks through the load balancer.
7. Observe error rate and latency for a defined warm-up and verification window.
8. Mark success only when infrastructure and business checks pass.
9. Publish a sanitized report and release the lock.

Configure ECS deployment failure detection. Automatic rollback needs a previous completed deployment; the first-ever deployment needs a separately documented failure path. [ECS deployment failure detection](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/deployment-failure-detection.html).

### Phase E — Make rollback correct

1. On failure, stop further promotion and record the failing check.
2. Recover to the previous successful image and compatible configuration.
3. Wait for healthy capacity, then repeat the same external business checks.
4. Report `ROLLED_BACK` only after those checks pass. Otherwise report `RECOVERY_FAILED`.
5. Preserve logs from both the failed and recovery revisions.
6. Test expand-and-contract migrations: add compatible schema first, deploy code, and remove obsolete schema only in a later release.
7. Reject a rollback plan that assumes an irreversible database change will undo itself.

**Exit check:** a healthy container with a broken business endpoint is detected even when basic liveness remains green.

### Phase F — Package operator controls

Implement a small CLI or API for `deploy`, `status`, `history`, and `rollback`. These are project interfaces you build, not existing ECS commands. An operator must be able to identify who requested a release, what changed, which gate failed, and whether recovery was verified.

## 6. Evaluation and failure experiments

Run a fixed load during each deployment. Capture commit-to-start, image build, service stabilization, smoke-test duration, and total recovery time separately.

| Injected problem | Expected behavior |
|---|---|
| Application exits on startup | Deployment fails; previous healthy capacity remains available |
| Wrong secret reference | Clear deployment error; secret values never appear in logs |
| API returns errors while ready | Business checks reject the release |
| Old and new code overlap | Both versions work with the transitional database schema |
| CI worker disappears | Reconciliation determines actual deployment state before retrying |
| Two release requests arrive | Environment locking prevents conflicting updates |
| Previous version also fails | Recovery is marked failed and the operator receives evidence |

Report request error rate during releases, p50/p95 deployment time, recovery time, and failed-release recovery success rate. State request volume and sample count. Do not report an availability percentage from a tiny demonstration as a production guarantee.

## 7. Expected output and demonstration

Example report structure:

```json
{
  "release_id": "release-demo-004",
  "image_digest": "sha256:EXAMPLE",
  "status": "ROLLED_BACK",
  "failed_gate": "business_smoke_test",
  "recovered_release": "release-demo-003",
  "recovery_verified": true,
  "timings_seconds": {"deploy": 120, "recovery": 95}
}
```

The numbers are illustrative. Your output should also include a release timeline, infrastructure diagram, CI link, smoke-test evidence, and a measured comparison against manual deployment.

For the demo, deploy a healthy change, introduce the business failure, show the failed gate, watch recovery, retrieve a pre-existing record, and display the version endpoint proving which release is serving.

## 8. Milestones and the next action

| Milestone | Estimated effort | Exit evidence |
|---|---|---|
| M1: local app | 8–12 hours | Repeatable smoke test and deliberate failure |
| M2: infrastructure | 15–25 hours | Fresh Terraform deployment |
| M3: CI release | 12–20 hours | Immutable artifact released from Git |
| M4: recovery | 15–25 hours | Verified rollback for multiple faults |
| M5: measurement | 10–15 hours | Benchmark report and operator runbook |

**Next milestone:** M1. In the first session create the repository, implement the version and health endpoints, add one database-backed request workflow, and write the smoke test. The milestone is complete when another person can start the app and reproduce one success and one failure.

After M5, add a Kubernetes deployment adapter, a true traffic-split canary, policy checks, or a developer portal one at a time. Keep the release contract independent of ECS so those extensions do not require rewriting the application.

## 9. Operations, cost, and portfolio evidence

Track load balancer, database, task, NAT/endpoint, log, image, and storage costs. Keep a teardown checklist for resources Terraform intentionally retains. Restrict release authority by environment and keep runtime secrets out of build artifacts.

Your final portfolio should include the source repository, reproducible infrastructure, release manifests, a recovery recording, benchmark raw data, and a runbook for `RECOVERY_FAILED`. A credible resume statement reports the number of releases tested and your actual deployment/recovery measurements.

## 10. First five work sessions and troubleshooting

Before starting, install Git, Docker with Linux containers, a supported application runtime, Terraform, and the AWS CLI. Verify each tool reports its version and save the versions in `docs/environment.md`. Use a sandbox AWS account or tightly scoped project environment. Set a budget notification and write a resource teardown checklist.

| Session | Concrete work | Evidence to save |
|---|---|---|
| 1 | Create the API, version endpoint, and one request handler | HTTP response and first commit |
| 2 | Add PostgreSQL, migration, and Compose configuration | Record survives an application restart |
| 3 | Add smoke tests and controlled failure switches | Passing and failing test logs |
| 4 | Draw the AWS network and define Terraform inputs | Reviewed diagram and variable file |
| 5 | Implement state bootstrap and smallest ECS environment | Terraform plan and healthy endpoint |

Work through a release with a concrete story: version A creates request 101; version B adds a response field; version C returns an error for request creation. Version B should deploy without losing request 101. Version C should fail its business gate, restore B, and still retrieve request 101. This one story checks artifact identity, compatibility, persistence, release validation, and recovery.

When the load balancer reports unhealthy targets, inspect application listening address/port, security-group paths, readiness handler, and health-check grace period in that order. When CI can assume no AWS role, inspect the actual OIDC subject and audience against the trust policy without printing the token. When Terraform proposes replacing a live revision unexpectedly, revisit infrastructure-versus-release ownership.

Before calling the project complete, have a second person follow the README from a clean checkout. Their run should require only documented credentials and variables. Save the exact commands they used, remove hidden manual console steps, and rerun the final release/recovery demonstration after any fix.
