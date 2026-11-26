# Application Deployment Platform

First working milestone: a service-request reference API with persistent storage, health/version endpoints, structured access logs, and an external business smoke test. The complete platform design is in [the project guide](docs/PROJECT_GUIDE.md); current status is in [PROGRESS.md](PROGRESS.md).

## Run locally (Python 3.13)

No packages or credentials are required for the SQLite development path. From this repository:

```powershell
python -m app.service
```

In another terminal:

```powershell
python -m app.smoke http://127.0.0.1:8080
python -m unittest discover -s tests -v
```

The API binds to loopback by default. SQLite data is saved at `data/requests.sqlite3`; stop with Ctrl+C and restart to preserve records. Each smoke run deliberately creates one synthetic record. It does not delete records.

```powershell
$created = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/requests -ContentType application/json -Body '{"title":"Repair printer","description":"Synthetic example"}'
Invoke-RestMethod ("http://127.0.0.1:8080/requests/" + $created.id)
```

Save the returned ID, restart the app, and retrieve that same ID to check persistence manually.

## API

| Endpoint | Behavior |
|---|---|
| `GET /live` | 200 if the process can serve HTTP; independent of the database |
| `GET /ready` | 200 if required database schema is accessible; otherwise 503 |
| `GET /version` | Commit, image, configuration version; no credentials |
| `POST /requests` | JSON title (1–200 chars), description (0–4000); 201 created |
| `GET /requests/{uuid}` | 200 saved record or 404 |

Optional `Idempotency-Key` on create deduplicates retries. Reusing it with different normalized fields returns 409. It has no expiry in this milestone. Request bodies are limited to 16 KiB; invalid fields/JSON produce 400 and oversized bodies 413. Every response includes a server-generated `X-Request-ID`. Access logs contain status, duration, request ID and version, without submitted text.

## Reproduce failures

Stop the running server before changing settings. Faults require explicit opt-in:

```powershell
$env:ALLOW_TEST_FAULTS='1'
$env:TEST_FAULT='business'
python -m app.service
```

In another terminal, `/live` and `/ready` still pass but `python -m app.smoke http://127.0.0.1:8080` prints FAIL and exits 1. This demonstrates why container liveness alone is insufficient for release acceptance.

Supported faults: `startup` exits before serving, `readiness` makes readiness return 503, `business` makes business endpoints return 503, and `delay` sleeps before business operations. Configure delay with `TEST_DELAY_SECONDS` (0–30, default 2). Smoke accepts `--timeout 0.1` to exercise timeout detection. A timed-out POST can still commit: retry with an idempotency key in clients; the smoke command creates a unique disposable record per run.

After the demonstration:

```powershell
Remove-Item Env:ALLOW_TEST_FAULTS,Env:TEST_FAULT -ErrorAction SilentlyContinue
Remove-Item Env:TEST_DELAY_SECONDS -ErrorAction SilentlyContinue
```

## PostgreSQL and containers

The Compose configuration supplies PostgreSQL 17 and a non-root Python app container, with a persistent named database volume. The displayed development password is a local-only fixture, not a production credential. PostgreSQL is not published to the host; API port 8080 is published on loopback.

```powershell
docker compose up --build -d
python -m app.smoke http://127.0.0.1:8080
docker compose restart api
docker compose logs api
docker compose down
```

`down` preserves the volume. Do not add `--volumes` unless intentionally deleting this development dataset. The default local acceptance tests use SQLite. PostgreSQL container validation has a separate opt-in suite described below; its execution status is recorded in PROGRESS.md.

### Opt-in PostgreSQL lifecycle tests

Use the dedicated synthetic test stack below. These three tests restart the API and stop/restart PostgreSQL, so run them only against this isolated development stack. They verify the API is configured for PostgreSQL, query PostgreSQL directly to check exactly one persisted idempotency result, verify persistence across API restart, and check liveness/readiness/business behavior during an actual database outage and recovery.

```powershell
$env:API_BIND_PORT='18081'
docker compose -p codex-p01-check up --build -d --wait --wait-timeout 120
$env:RUN_POSTGRES_INTEGRATION='1'
try {
    python -m unittest discover -s tests -p test_postgres_integration.py -v
} finally {
    Remove-Item Env:RUN_POSTGRES_INTEGRATION -ErrorAction SilentlyContinue
    docker compose -p codex-p01-check down
    Remove-Item Env:API_BIND_PORT -ErrorAction SilentlyContinue
}
```

The integration stack publishes only loopback port 18081, independently of the default development port 8080. If needed, select another free port with API_BIND_PORT. Tests create synthetic records and retain the named database volume. Default test discovery skips these three tests unless explicitly enabled; skipped tests do not count as validation of PostgreSQL behavior.

For a manually supplied PostgreSQL database, install `python -m pip install -r requirements.txt` and set `DATABASE_URL`. The requirements range and container tags still need an integration-tested lock file/image digests before release builds.

Environment: `HOST`, `PORT`, `DATABASE_URL`, `COMMIT_SHA`, `IMAGE_VERSION`, `CONFIGURATION_VERSION`. Compose additionally accepts `API_BIND_PORT` for its loopback host port. Avoid putting real credentials in shell history or Git.

## Boundaries and next milestone

This is a local reference application, using Python's development HTTP server. It has no authentication, production concurrency controls, cloud infrastructure, release controller, or rollback implementation yet. Do not expose it publicly. Schema creation is an initial idempotent migration; a versioned migration runner is future work.

The PostgreSQL container path has passed the opt-in checks; measured artifact identities and results are in [container-validation.json](docs/container-validation.json). Next: lock artifacts, introduce explicit migration versioning, then implement Terraform infrastructure and immutable release manifests. No AWS resources have been provisioned.
