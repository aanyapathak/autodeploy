# Progress

## 2026-11-27 — first local implementation milestone

Implemented:

- Runnable service-request HTTP API with SQLite persistence and an optional PostgreSQL adapter.
- Separate liveness/readiness, safe version metadata, structured access logs.
- Input limits, persisted idempotency keys and payload-conflict detection.
- External smoke test that creates and retrieves a record, emitting PASS/FAIL and an exit status.
- Explicit opt-in startup, readiness, business and delayed-response faults.
- Non-root Dockerfile and PostgreSQL Compose recipe.
- Eight HTTP integration tests for restart persistence, validation, concurrent idempotency, real DB failure, business/readiness faults, delay budget, and fault opt-in.

Validation: run `python -m unittest discover -s tests -v` using Python 3.13. Tests start temporary loopback HTTP servers and temporary SQLite databases. Sandbox socket restrictions on the authoring host required an elevated test run. Docker Linux daemon was unavailable, so PostgreSQL/container execution is pending and no cloud behavior is claimed.

Remaining before the guide's full M1 acceptance: execute PostgreSQL Compose startup/restart/failure tests and lock the tested container/dependency artifacts. SQLite persistence and failure checks are the completed local subset.

Next milestones: versioned migrations and verified PostgreSQL integration; Terraform AWS environment; CI artifact/release pipeline; release state machine and verified rollback; timed failure experiments. No paid resources or external services have been provisioned.
