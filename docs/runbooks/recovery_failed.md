# Runbook: Handling `RECOVERY_FAILED` and Incompatible Schema Rollbacks

## Symptoms
- A release finishes in `RECOVERY_FAILED`, or in `FAILED` with `rollback_reason` starting with `incompatible_schema_for_rollback` or `no_previous_known_good`.
- The environment `business_gate_status` remains `FAIL`.

## Immediate Triage Steps
1. **Do NOT force-clear the database or re-run an automated deploy blindly.**
2. Open the Release Detail view (`/releases/<release_id>`) and read the **Status & Recovery Outcome** banner above the logs:
   - Check `Version visitors see now` (`routed_digest`) to confirm which build is currently answering external requests.
   - Check `failed_gate` (`deployment_stability`, `readiness_probe`, or `business_smoke_test`).
3. **If `RECOVERY_FAILED`:**
   - The previous known-good revision failed post-rollback external verification (for example, shared dependency outage or persistent DB corruption).
   - Verify the application database health (`/ready`) and inspect database connectivity before attempting a new forward fix release.
4. **If `incompatible_schema_for_rollback`:**
   - An expand-and-contract rule blocked rolling back to an older version that cannot read the current live database schema.
   - Ship a forward-compatible hotfix build supporting the current schema version rather than attempting destructive schema down-migrations.
5. **If controller crashed mid-rollout:**
   - Restart the controller (`uvicorn platform.api:app --factory ...`) or run `POST /api/environments/<env>/reconcile`.
   - Read-only reconciliation inspects the actual externally routed digest first and clears stale leases without issuing a duplicate rollout.
