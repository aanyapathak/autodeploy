# Progress

## 2026-12-17 — Full LaunchControl Implementation & Acceptance (Milestones 1–7 + Beginner Design)

Completed:
- **Milestone 1 (Artifact & Migration Foundation):** Versioned forward migrations (`v1 -> v2`), schema-compatibility `/ready` 503 diagnostics, FastAPI/Uvicorn ASGI path (`app/asgi.py`), `-O`-safe revision-checking smoke (`app/smoke.py`), immutable SHA-256 release manifest validator (`platform/artifacts.py`), pinned `requirements.lock`, and ownership-verified `tests/test_postgres_integration.py`.
- **Milestone 2 & 4 (Durable Controller, Local Two-Slot Adapter & Verified Recovery):** Dual SQLite/PostgreSQL control-plane store (`platform/store.py`), fenced environment leases, `AllowlistedRunner` + reverse proxy (`platform/adapters/local_slots.py`), startup read-only reconciliation, verified recovery (`ROLLED_BACK` only after external `/version`, pre-existing record read, and new transaction pass), and controlled fault suite (`startup`, `readiness`, `business`, `delay`, `crash_after_switch`, `recovery_failed`, incompatible schema rejection).
- **Milestone 3 & Beginner Design (Operator Auth & React Dashboard):** `admin`/`operator`/`viewer` RBAC, scrypt password hashing, expiring/revocable sessions, CSRF & Origin checks (`platform/auth.py`, `platform/api.py`), and React/TypeScript/Vite dashboard (`web/`) featuring "Try an app update safely", side-by-side deploy preview, stale-review conflict handling, and verified recovery summary above technical logs. Verified in headless Microsoft Edge at `1440x900` and `390x844` with 0 console/page errors.
- **Milestone 5 (AWS ECS Adapter & Terraform IaC):** `EcsFargateAdapter` (`platform/adapters/ecs.py`) enforcing account/region allowlists, superseded revision rejection, `@sha256:...` pinning, and circuit-breaker reconciliation; modular Terraform (`infra/`) with S3 `use_lockfile`, private RDS PG17, GitHub OIDC IAM, and `lifecycle { ignore_changes = [task_definition] }`.
- **Milestone 6 & 7 (Packaging, Benchmarks & Acceptance):** Cross-platform `scripts/verify.py`, `Dockerfile.platform`, `compose.platform.yaml`, SHA-pinned `.github/workflows/ci-cd.yml`, `10+5` benchmark run (`evidence/benchmarks.json`), operational runbooks, and `FINAL_ACCEPTANCE.md`.

Open external items (recorded honestly):
- **Docker/PostgreSQL integration:** Docker Desktop Linux engine is not running on this host (3 integration tests skipped).
- **Live AWS provisioning:** `terraform` and `aws` CLIs and authorized AWS credentials are unavailable on this host (live AWS `validate`/`apply`/ECS run marked `BLOCKED`; local adapter & HCL contracts verified).
