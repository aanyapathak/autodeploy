# Beginner Design Acceptance — "Try an app update safely"

- **Working Directory:** `C:\Users\Aanya Pathak\OneDrive\Desktop\projects26\Application Deployment Platform`
- **Verification Method:** Automated Playwright headless Microsoft Edge walkthrough (`scripts/browser_qa.py`) against live FastAPI/Uvicorn server (`http://127.0.0.1:49750`) — labeled separately from human user testing (no external human test participant was present in this session).
- **Evidence Path:** [evidence/browser_qa.json](../../evidence/browser_qa.json)

## Task Exercised
> "Find the live version, try a prepared failing update on the test site and identify the version serving visitors after recovery."

## Observations & Fix Applied
1. **Defect found on first browser run:** On Step 2 ("Review change for Test site"), the confirmation button read `Apply to undefined` because `preview_deploy()` returned `name` instead of `environment`. Fixed in `platform/controller.py` and `web/src/App.tsx`.
2. **Console 404 found:** Browser requested `/favicon.svg` / `/favicon.ico`; added `web/public/favicon.svg` so browser QA finished with `console_errors: []` and `page_errors: []`.
3. **Desktop (`1440x900`) & Mobile (`390x844`):**
   - [Desktop Overview](screenshots/01_desktop_overview.png)
   - [Desktop Side-by-Side Preview](screenshots/02_desktop_deploy_preview.png)
   - [Desktop Release Detail (Recovered)](screenshots/03_desktop_release_detail_recovered.png)
   - [Mobile Viewer Overview (390px)](screenshots/04_mobile_viewer_overview.png)
   - [Mobile Release Detail (390px)](screenshots/05_mobile_release_detail.png)

## Shortest Plain-Language Steps for a New User
1. Sign in and check **Overview** to see **Version visitors see** for **Test site**.
2. Click **Try an app update safely**, pick a proposed build, and click **Review update**.
3. Compare **Version visitors see** vs **Proposed version** and click **Apply to Test site**.
4. Read the status banner at the top of the result page to see whether the update succeeded or auto-recovered and which version visitors see now.
