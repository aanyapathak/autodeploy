# Acceptance Receipt — Prompt 4: Verified Recovery and Controlled Fault Experiments

- **Working Directory:** `C:\Users\Aanya Pathak\OneDrive\Desktop\projects26\Application Deployment Platform`
- **Target / Profile:** Disposable local two-slot `test-site` target (`AllowlistedRunner` + `ReleaseController`)

## Checks & Verdicts

| Check | Command | Expected | Observed | Status |
|---|---|---|---|---|
| Business failure despite green liveness | `ControllerAndRecoveryTests.test_business_failure_despite_green_liveness_recovers_and_preserves_data` | `ROLLED_BACK` only after external `/version`, pre-existing read, and new save pass | `status=ROLLED_BACK`, `failed_gate=business_smoke_test`, `recovery_verified=True`, pre-existing record verified | PASS |
| Startup, readiness, slow, recovery_failed | `ControllerAndRecoveryTests.test_startup_readiness_slow_first_deploy_and_recovery_failed` | Honest terminal states for first deploy (`FAILED`), `readiness_probe`, `delay` timeout, and broken rollback (`RECOVERY_FAILED`) | All 4 scenarios reached expected terminal status | PASS |
| Incompatible schema & staging fault guard | `ControllerAndRecoveryTests.test_incompatible_schema_rollback_rejected_and_fault_disallowed_on_staging` | Reject fault on non-disposable `staging`; reject unsafe schema rollback | Staging fault rejected; rollback rejected with `incompatible_schema_for_rollback` | PASS |

## Next Safe Check
`python -m unittest tests.test_controller_and_recovery -v`
