# Acceptance Receipt — Prompt 6: Deploy Platform and Measure Release Behavior

- **Working Directory:** `C:\Users\Aanya Pathak\OneDrive\Desktop\projects26\Application Deployment Platform`
- **Target / Profile:** Local two-slot disposable cohort (`scripts/run_benchmarks.py`, `compose.platform.yaml`, `Dockerfile.platform`)
- **Evidence Path:** [evidence/benchmarks.json](../../evidence/benchmarks.json)

## Measured Release Matrix (10 Successful + 5 Controlled Failures)

| Metric | Measured Result (`local_two_slot_disposable_benchmark`) |
|---|---|
| Successful releases passed | **10 / 10** (`SUCCEEDED`) |
| Controlled failed releases | **5 / 5** (`4` verified `ROLLED_BACK`, `1` intentional `RECOVERY_FAILED`) |
| Deploy time (p50 / p95 / max) | **0.440s / 0.479s / 0.479s** |
| Recovery verification time (p50 / p95 / max) | **0.084s / 0.148s / 0.148s** |
| Concurrent background load (`/version`) | **216 requests, 0 errors (0.00% error rate)** |

## Checks & Verdicts

| Check | Command | Expected | Observed | Status |
|---|---|---|---|---|
| 10+5 benchmark & failure matrix | `python scripts/run_benchmarks.py` | 10 SUCCEEDED, 4 ROLLED_BACK, 1 RECOVERY_FAILED | Exact match saved to `evidence/benchmarks.json` | PASS |
| Backup & restore without duplicate rollout | `EcsAndApiTests.test_api_rbac_csrf_stale_review_and_backup_restore` | Checksummed export restores cleanly without starting rollout | Restored releases & environment digest cleanly | PASS |
| Unified CI/local build & test script | `python scripts/verify.py` | Runs Python suite, py_compile, tsc, vite build | 25 passed, 3 skipped (Docker offline), frontend built | PASS |
| Containerized PostgreSQL control-plane Compose | `docker compose -f compose.platform.yaml up --build -d` | Live Dockerized Postgres + control plane | Docker Desktop Linux engine not running on host | SKIPPED |

## Next Safe Check
`python scripts/run_benchmarks.py`
