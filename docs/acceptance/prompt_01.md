# Acceptance Receipt — Prompt 1: Artifact and Migration Foundation

- **Working Directory:** `C:\Users\Aanya Pathak\OneDrive\Desktop\projects26\Application Deployment Platform`
- **Target / Profile:** Local SQLite & ASGI reference service (`app/service.py`, `app/asgi.py`, `platform/artifacts.py`)
- **Schema / Artifact Versions:** Reference schema `v2` (`0001_initial_service_requests`, `0002_expand_request_metadata`); `requirements.lock` pinned (`fastapi==0.141.1`, `uvicorn==0.52.4`, `psycopg[binary]==3.3.9`); base image `python:3.13.18-slim-bookworm`.

## Checks & Verdicts

| Check | Command | Expected | Observed | Status |
|---|---|---|---|---|
| Baseline + Foundation tests | `python -m unittest tests.test_service tests.test_foundation -v` | All local/ASGI/migration/manifest tests pass | 14 passed, 0 failed | PASS |
| Double migration on populated DB | `FoundationTests.test_idempotent_forward_migration_on_populated_store` | Record count=1 preserved from v1->v2; 2nd migrate applies 0 steps | 1 record preserved; 2nd migrate `applied=[]`, `schema_version=2` | PASS |
| Unsupported schema readiness | `FoundationTests.test_unsupported_schema_readiness_failure` | `/ready` returns 503 with reason | Returned 503 `unsupported_schema_version` (`observed_schema_version=99`) | PASS |
| Smoke under `python -O` | `FoundationTests.test_smoke_validates_under_python_optimization_and_checks_revision` | PASS for matching digest/config; FAIL on mismatch | `status=PASS`, `synthetic=True`; mismatch raises `SmokeCheckError` | PASS |
| Manifest immutability & policy | `FoundationTests.test_manifest_rejects_mutable_tags_config_ids_and_protected_faults` | Rejects tags, config-id-as-digest, and faults in prod | All invalid manifests raised `ArtifactValidationError` | PASS |
| Docker/PostgreSQL Compose lifecycle | `python -m unittest tests.test_postgres_integration -v` | Ownership-verified DB outage & restart | Docker Desktop Linux daemon offline (`npipe` unavailable) | SKIPPED |

## Next Safe Check
Start Docker Desktop Linux engine, run `docker compose -p codex-p01-check up --build -d --wait`, then execute `$env:RUN_POSTGRES_INTEGRATION='1'; python -m unittest tests.test_postgres_integration -v`.
