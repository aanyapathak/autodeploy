# LaunchControl — Application Deployment Platform

An immutable-artifact deployment platform with a reference service-request API, durable release state machine, fenced local two-slot (`blue`/`green`) rollout adapter, verified automatic rollback, operator RBAC dashboard, and modular Terraform AWS ECS Fargate infrastructure.

## Quickstart (Windows PowerShell & CI)

```powershell
# 1. Run full backend tests, bytecode check, TypeScript check, and Vite build
python .\scripts\verify.py

# 2. Start LaunchControl (API + same-origin React dashboard on http://127.0.0.1:8000)
python -m platform.server
```

Demo accounts seeded in local development mode (`seed_accounts=True`):
- `admin` / `AdminPass!2026` (full access including backup/restore and admin-only targets)
- `operator` / `OperatorPass!2026` (deploy, preview, and rollback on `test-site` and `staging`)
- `viewer` / `ViewerPass!2026` (read-only access to overview, release details, and sanitized reports)

For clean production installs (`seed_accounts=False`), open the app to bootstrap the initial administrator account via `POST /api/auth/bootstrap`.

## Repository Layout

```text
app/                    Reference FastAPI/ASGI & stdlib API, versioned migrations, revision-aware smoke test
platform/               Durable controller, SQLite/PostgreSQL store, scrypt/CSRF auth, local two-slot & ECS adapters
web/                    React + TypeScript + Vite operator dashboard ("Try an app update safely")
infra/                  Terraform bootstrap (S3 use_lockfile) + VPC, private RDS PG17, IAM OIDC, ALB/ECS modules
.github/workflows/      SHA-pinned CI validation and build-once/promote workflow
scripts/                verify.py, verify.ps1, verify.sh, run_benchmarks.py, browser_qa.py
docs/                   Architecture, environment, runbooks, and prompt_01..07 acceptance receipts
evidence/               Sanitized benchmark and browser QA reports
```

## Documentation & Acceptance

- [Final Acceptance Report](FINAL_ACCEPTANCE.md)
- [Architecture & Ownership](docs/architecture.md)
- [Deployment Runbook](docs/runbooks/deployment.md)
- [Recovery Failed Runbook](docs/runbooks/recovery_failed.md)
- [Backup, Restore & Teardown Runbook](docs/runbooks/backup_restore_teardown.md)
- [Cumulative Lessons](docs/acceptance/LESSONS.md)
- [Progress Log](PROGRESS.md)
