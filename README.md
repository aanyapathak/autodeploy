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

`down` preserves the volume. Do not add `--volumes` unless intentionally deleting this development dataset. Docker/PostgreSQL integration is supplied but **not verified on the authoring host**, whose Linux Docker daemon was unavailable. The actual local acceptance tests use SQLite. Before accepting PostgreSQL support, run this sequence, retrieve a pre-restart record, and repeat the idempotency/failure cases against PostgreSQL.

For a manually supplied PostgreSQL database, install `python -m pip install -r requirements.txt` and set `DATABASE_URL`. The requirements range and container tags still need an integration-tested lock file/image digests before release builds.

Environment: `HOST`, `PORT`, `DATABASE_URL`, `COMMIT_SHA`, `IMAGE_VERSION`, `CONFIGURATION_VERSION`. Avoid putting real credentials in shell history or Git.

## Boundaries and next milestone

This is a local reference application, using Python's development HTTP server. It has no authentication, production concurrency controls, cloud infrastructure, release controller, or rollback implementation yet. Do not expose it publicly. Schema creation is an initial idempotent migration; a versioned migration runner is future work.

Next: validate the PostgreSQL container path, lock artifacts, introduce explicit migration versioning, then implement Terraform infrastructure and immutable release manifests. No AWS resources have been provisioned.
