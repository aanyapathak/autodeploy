# Beginner Design Acceptance — "Try an app update safely"

- **Working Directory:** `C:\Users\Aanya Pathak\OneDrive\Desktop\projects26\Application Deployment Platform`
- **Verification Method:** Automated Playwright headless Microsoft Edge walkthrough (`scripts/browser_qa.py`) against live FastAPI/Uvicorn server (`http://127.0.0.1:58306`) — labeled separately from human user testing (no external human test participant was present in this session).
- **Evidence Path:** [evidence/browser_qa.json](../../evidence/browser_qa.json)

## Task Exercised
> "Find the live version, try a prepared failing update on the test site and identify the version serving visitors after recovery."

## Observations & Improvements Applied
1. **Deploy preview confirmation label (`LC-05`):** Fixed `preview_deploy()` returning `name` instead of `environment` so confirmation shows `Apply to Test site`.
2. **Readable build names on live version (`LC-13`):** Added `display_name` to `preview_deploy().current` (`platform/controller.py`) and rendered the human-readable build name (`Service Request API v1.1 (Healthy update)`) on both **Version visitors see** (Step 2 preview) and **Version visitors see now** (Release Detail status banner above closed `<details>` technical logs).
3. **Empty-account & API parity verification:** Verified fresh-instance admin bootstrap (`07_desktop_empty_account.png`), `1024×768` / `1440×900` / `390×844` responsive layouts, `409` stale review rejection, deep-link refresh, and exact match between Release Detail UI and `GET /api/releases/{id}` with `console_errors: []` and `page_errors: []`.
4. **Screenshots:**
   - [Desktop Overview](screenshots/01_desktop_overview.png)
   - [Desktop Side-by-Side Preview](screenshots/02_desktop_deploy_preview.png)
   - [Desktop Release Detail (Recovered)](screenshots/03_desktop_release_detail_recovered.png)
   - [Mobile Viewer Overview (390px)](screenshots/04_mobile_viewer_overview.png)
   - [Mobile Release Detail (390px)](screenshots/05_mobile_release_detail.png)
   - [Desktop Stale Review Rejected](screenshots/06_desktop_stale_review_rejected.png)
   - [Desktop Empty-Account Overview](screenshots/07_desktop_empty_account.png)

## Shortest Plain-Language Steps for a New User
1. Sign in and check **Overview** to see **Version visitors see** for **Test site**.
2. Click **Try an app update safely**, pick a proposed build, and click **Review update**.
3. Compare **Version visitors see** vs **Proposed version** and click **Apply to Test site**.
4. Read the status banner at the top of the result page (without opening technical logs) to see whether the update succeeded or auto-recovered and which version visitors see now.
