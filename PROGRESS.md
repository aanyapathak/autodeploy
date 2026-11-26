# Progress

## Continuation — real Docker/PostgreSQL validation

Docker Desktop's Linux engine was started and the application was built and run with PostgreSQL. Three opt-in integration tests passed: direct PostgreSQL confirmation of concurrent idempotency, application-container restart persistence, and a real database outage/recovery. An external business smoke test passed after recovery. The existing eight local tests also pass; default discovery skips the three Docker-dependent checks unless explicitly enabled.

The first container startup encountered an existing listener on port 8080. Compose now accepts API_BIND_PORT, and the dedicated test stack used loopback port 18081 without disrupting that listener. Test containers and their network were stopped/removed after validation; the synthetic named volume was retained.

Observed runtime versions, PostgreSQL image digest, application image identity, non-root UID, and check results are recorded in [container-validation.json](docs/container-validation.json). These identify the tested artifacts; the Dockerfile's base tag and requirements range are still not fully release-locked. This check does not establish production readiness, AWS provisioning, controlled releases, or rollback.

Next: pin the tested dependency/base-image artifacts, add versioned schema migrations, and build the local release manifest/state machine before cloud deployment. The initial record below describes the earlier SQLite-only batch.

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
