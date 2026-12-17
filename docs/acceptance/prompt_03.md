# Acceptance Receipt — Prompt 3: Operator Accounts and Working Release Dashboard

- **Working Directory:** `C:\Users\Aanya Pathak\OneDrive\Desktop\projects26\Application Deployment Platform`
- **Target / Profile:** FastAPI control-plane API (`platform/api.py`, `platform/auth.py`) + React/TypeScript/Vite SPA (`web/dist/`)
- **Routes:** `/overview`, `/deploy`, `/releases`, `/releases/:id`, `/environments`, `/artifacts`, `/operations`, `/settings`; API `/api/*`.

## Checks & Verdicts

| Check | Command | Expected | Observed | Status |
|---|---|---|---|---|
| Prompt 2 prerequisite recheck | `python -m unittest tests.test_controller_and_recovery -v` | All controller/fencing/recovery tests pass | 7 passed, 0 failed | PASS |
| RBAC, CSRF & stale review (API) | `EcsAndApiTests.test_api_rbac_csrf_stale_review_and_backup_restore` | Viewer blocked (`403`); missing CSRF blocked (`403`); stale generation blocked (`409`); sanitized report downloadable | All assertions passed (`stale_deployment_review` 409 verified) | PASS |
| Browser deploy, stale review rejection & mobile viewer | `python .\scripts\browser_qa.py` | Healthy deploy at `1024×768`; stale Tab 1 review rejects `409`, displays new release ID & digest, refreshes cleanly; mobile `390×844` viewer read-only & deep reload pass | All 7 Playwright Edge steps passed; `console_errors: []`, `page_errors: []` (`evidence/browser_qa.json`, `docs/acceptance/screenshots/06_desktop_stale_review_rejected.png`) | PASS |
| SPA routing, 404 assets & JSON errors | `IacAndPackagingTests.test_spa_routes_404_missing_assets_and_json_api_errors` | Deep routes return 200 HTML; missing `/assets/*` returns 404; `/api/*` errors return JSON | Passed | PASS |
| Unified verification & Vite build | `python .\scripts\verify.py` | 26 passed, 3 skipped (Docker offline); `tsc --noEmit` & `vite build` pass | 26 passed, 3 skipped; built in 1.90s | PASS |

## Next Safe Check
`python .\scripts\browser_qa.py`
