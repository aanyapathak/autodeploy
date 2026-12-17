# Acceptance Receipt — Prompt 2: Durable Release Controller and Local Rollout Adapter

- **Working Directory:** `C:\Users\Aanya Pathak\OneDrive\Desktop\projects26\Application Deployment Platform`
- **Target / Profile:** Local control plane (`platform/store.py`, `platform/controller.py`, `platform/adapters/local_slots.py`)
- **Routes / IDs:** `PlatformStore` schema `v1`; environment leases fenced via monotonic `generation` + `lease_token`; distinct candidate slot URL vs external reverse-proxy loopback URL per environment.

## Checks & Verdicts

| Check | Command | Expected | Observed | Status |
|---|---|---|---|---|
| Two-slot deploy & idempotency | `ControllerAndRecoveryTests.test_two_slot_deploy_idempotency_and_data_survival` | `blue` -> `green` switch; idempotent replay returns same ID; durable record survives | `SUCCEEDED`, `routed_slot=green`, replay returned identical `release_id`, pre-existing record verified | PASS |
| Stale worker & lease fencing | `ControllerAndRecoveryTests.test_stale_worker_fencing_and_competing_lease` | Competing deploy returns `LeaseConflictError`; stale worker blocked at switch boundary | Both blocked (`FencingError` raised before proxy mutation) | PASS |
| Held worker fenced at switch boundary & previous serves during validation | `ControllerAndRecoveryTests.test_held_worker_at_switch_boundary_is_fenced_and_previous_serves_during_validation` | External route serves `v1-good` during candidate validation; expired/superseded worker fails cleanly at `fenced_route_switch` without touching newer lease | `v1-good` verified during validation; fenced release stopped at `FAILED` (`fenced_route_switch`), newer lease preserved, external route stayed `v1-good` | PASS |
| Crash after switch & reconciliation | `ControllerAndRecoveryTests.test_crash_after_switch_and_restart_reconciliation` | Restart reconciles routed digest to `SUCCEEDED` without duplicate rollout | `reconcile_all()` reconciled to `SUCCEEDED` on `DIGEST_V2` | PASS |
| Docker/PostgreSQL Compose lifecycle (carried open from Prompt 1) | `python -m unittest tests.test_postgres_integration -v` | Ownership-verified DB outage & restart | Docker Desktop Linux daemon offline (`npipe` unavailable) | SKIPPED |

## Next Safe Check
`python -m unittest tests.test_controller_and_recovery -v`
