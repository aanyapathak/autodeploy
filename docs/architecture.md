# LaunchControl Architecture & Ownership

## System Overview

LaunchControl separates **infrastructure ownership** (Terraform), **application packaging** (immutable SHA-256 digests), **release orchestration** (durable state machine + fenced leases), and **runtime execution** (allowlisted target adapters).

```text
Git commit / Build -> Immutable Image Digest (sha256:...) + Release Manifest
                              |
Terraform (infra/) -> VPC, Private RDS PG17, ALB TLS, ECS Cluster, IAM OIDC Roles
                      [lifecycle ignore_changes = task_definition]
                              |
LaunchControl Controller -> Fenced Lease -> Candidate Deploy -> Readiness + Business Smoke
                                                |                     |
                                            PASS: Switch Route    FAIL: Bounded Rollback
                                            & Verify External     & Verify Pre-Existing Data
```

## Key Invariants

1. **Immutable Artifact Identity:** Every deployment and rollback targets a `sha256:<64-hex>` registry manifest digest or OCI descriptor digest. Mutable tags (`v1.0.0`, `latest`) and image configuration IDs are never accepted as registry manifest digests.
2. **Ownership Boundary:** Terraform provisions network, security groups, ALB, private PostgreSQL, IAM roles, and the initial ECS service, ignoring `task_definition` drift. LaunchControl owns application revision transitions.
3. **Fenced Environment Leases:** Only one active worker can hold an environment lease (`generation`, `lease_token`). Both the local reverse proxy and the ECS adapter reject stale generations at the mutation boundary.
4. **Privilege Separation:** The browser/control-plane API never mounts a raw Docker socket or executes arbitrary shell commands. Target mutations pass through the allowlisted runner (`platform/adapters/local_slots.py`) or bounded ECS client (`platform/adapters/ecs.py`).
5. **Expand-and-Contract Migrations:** Database migrations (`app/service.py`) are forward-only, checksummed, and backwards-compatible across adjacent application versions. Unsafe rollbacks across incompatible schema versions are explicitly rejected.
6. **Verified Recovery Semantics:** `ROLLED_BACK` is recorded only after the external route returns the previous known-good digest AND both a pre-existing durable record read and a new synthetic create/read pass. Otherwise the terminal status is `RECOVERY_FAILED`.
7. **Network & Outbound Routing Decision (AWS):** Private ECS tasks use a single NAT gateway per environment (`enable_single_nat = true`) for cost-conscious outbound access to ECR and Secrets Manager, while keeping RDS PostgreSQL private (`publicly_accessible = false`) with ingress allowed solely from the ECS security group.
