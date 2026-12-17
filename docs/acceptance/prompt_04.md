# Acceptance Receipt — Prompt 4: Verified Recovery and Controlled Fault Experiments

- **Working Directory:** `C:\Users\Aanya Pathak\OneDrive\Desktop\projects26\Application Deployment Platform`
- **Target / Profile:** Disposable local two-slot `test-site` target (`AllowlistedRunner` + `ReleaseController`) + Release Detail UI (`web/src/App.tsx`)

## Checks & Verdicts

| Check | Command | Expected | Observed | Status |
|---|---|---|---|---|
| Prompt 3 prerequisite recheck | `python .\scripts\browser_qa.py` | 7 Playwright steps pass with 0 console/page errors | All 7 steps passed (`evidence/browser_qa.json`) | PASS |
| Business failure despite green liveness | `ControllerAndRecoveryTests.test_business_failure_despite_green_liveness_recovers_and_preserves_data` | `ROLLED_BACK` only after external `/version`, pre-existing read, and new save pass; `detection_delay_seconds` & `recovery_verification_seconds` separated | `status=ROLLED_BACK`, `failed_gate=business_smoke_test`, `recovery_verified=True`, separated timings persisted | PASS |
| Startup, readiness, slow, recovery_failed | `ControllerAndRecoveryTests.test_startup_readiness_slow_first_deploy_and_recovery_failed` | Honest terminal states for first deploy (`FAILED`), `readiness_probe`, `delay` timeout, and broken rollback (`RECOVERY_FAILED`) | All 4 scenarios reached expected terminal status | PASS |
| Incompatible schema & staging fault guard | `ControllerAndRecoveryTests.test_incompatible_schema_rollback_rejected_and_fault_disallowed_on_staging` | Reject fault on non-disposable `staging`; reject unsafe schema rollback | Staging fault rejected; rollback rejected with `incompatible_schema_for_rollback` | PASS |
| Rollback preview freshness, stale `409` & custom reason | `EcsAndApiTests.test_api_rbac_csrf_stale_review_and_backup_restore` | `checked_at` & `already_at_target` returned; stale generation returns `409 stale_rollback_review`; custom `reason` persisted | All assertions passed (`rollback_reason` preserved; UI disables already-serving rollback target) | PASS |
| Full local suite (`RUN_POSTGRES_INTEGRATION=0`) | `python .\scripts\verify.py` | All runnable tests, typecheck, and build pass | 26 passed, 3 skipped (Docker daemon offline), 0 failed | PASS |

## Next Safe Check
`python -m unittest tests.test_controller_and_recovery -v`
