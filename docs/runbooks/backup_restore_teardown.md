# Runbook: Control-State Backup, Restore & Teardown

## Backup Control State
- Via API (Admin session + CSRF): `POST /api/operations/backup` returns a checksummed JSON snapshot (`schema_version`, `artifacts`, `environments`, `leases`, `releases`, `release_events`, `users`, `audit_logs`).

## Restore Control State Into a Separate Instance
1. Start the target instance against a fresh database.
2. Submit the snapshot to `POST /api/operations/restore` (Admin only).
3. `restore_backup` verifies the SHA-256 checksum, restores durable metadata, and executes **read-only reconciliation** (`reconcile_all`) to probe the externally routed revision.
4. Restoring metadata **never initiates a rollout**.

## Teardown Checklist (AWS / Local)
- **Local Docker Compose:** `docker compose -p codex-p01-check down` (omit `--volumes` to keep synthetic test data; add `--volumes` only for full reset).
- **AWS Environment Teardown:**
  1. Confirm no active release lease is held.
  2. Run `terraform -chdir=infra/environments/staging destroy` (or `demo`).
  3. Explicitly verify RDS final snapshot retention (`<prefix>-final-snapshot`) and CloudWatch log groups (`/ecs/<prefix>`).
  4. **Retain** the `infra/bootstrap` S3 state bucket (`prevent_destroy = true`) so audit trails and state history remain intact.
