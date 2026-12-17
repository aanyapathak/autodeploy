"""Real browser (Playwright Chromium) walkthrough & desktop/mobile visual verification."""
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from platform.api import create_platform_app  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402
import uvicorn  # noqa: E402


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_browser_qa():
    screenshots_dir = ROOT / "docs" / "acceptance" / "screenshots"
    screenshots_dir.mkdir(parents=True, exist_ok=True)

    with TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        app = create_platform_app(
            database_url="sqlite:///" + str(tmp_path / "qa.sqlite3"),
            data_dir=tmp_path / "runtime",
            seed_demo=True,
            seed_accounts=True,
        )
        port = _free_port()
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        server = uvicorn.Server(config)
        thread = Thread(target=server.run, daemon=True)
        thread.start()

        deadline = time.monotonic() + 15
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.1)
        base_url = f"http://127.0.0.1:{port}"

        results = {"base_url": base_url, "console_errors": [], "page_errors": [], "steps": []}

        try:
            with sync_playwright() as pw:
                try:
                    browser = pw.chromium.launch(channel="msedge", headless=True)
                except Exception:
                    browser = pw.chromium.launch(headless=True)

                # 1. Desktop 1440x900 operator journey (Overview -> Stale review check -> Healthy deploy -> Broken deploy & verify recovery -> Refresh)
                ctx = browser.new_context(viewport={"width": 1440, "height": 900})
                page = ctx.new_page()
                allow_409_phase = False
                def on_console(msg):
                    if msg.type == "error":
                        if allow_409_phase and "409 (Conflict)" in msg.text:
                            return
                        results["console_errors"].append(msg.text)
                page.on("console", on_console)
                page.on("pageerror", lambda e: results["page_errors"].append(str(e)))

                page.goto(base_url, wait_until="networkidle")
                page.fill("#auth-user", "operator")
                page.fill("#auth-pass", "OperatorPass!2026")
                page.click("button[type='submit']")
                page.wait_for_selector("text=Overview — Which version is live?")
                page.screenshot(path=str(screenshots_dir / "01_desktop_overview.png"), full_page=True)
                results["steps"].append("Desktop overview loaded for operator")

                # Stale review test: open preview in Tab 1, advance environment in Tab 2 (admin), then submit stale Tab 1!
                page.click("text=Try an app update safely")
                page.wait_for_selector("text=Step 1 — Choose destination and build")
                page.select_option("#deploy-art-select", "app-v2-good")
                page.click("text=Review update")
                page.wait_for_selector("text=Version visitors see")

                # Second operator/admin advances test-site behind the scenes
                ctx2 = browser.new_context(viewport={"width": 1024, "height": 768})
                page2 = ctx2.new_page()
                page2.goto(base_url, wait_until="networkidle")
                page2.fill("#auth-user", "admin")
                page2.fill("#auth-pass", "AdminPass!2026")
                page2.click("button[type='submit']")
                page2.wait_for_selector("text=Overview — Which version is live?")
                page2.click("text=Try an app update safely")
                page2.select_option("#deploy-art-select", "app-v2-good")
                page2.click("text=Review update")
                page2.wait_for_selector("text=Apply to Test site")
                page2.click("text=Apply to Test site")
                page2.wait_for_selector("text=SUCCEEDED", timeout=15000)
                ctx2.close()
                results["steps"].append("Healthy deploy succeeded in second session at 1024x768")

                # Now submit stale review in Tab 1 and verify it rejects with new revision shown
                allow_409_phase = True
                page.click("text=Apply to Test site")
                page.wait_for_selector("text=Environment changed during review:")
                allow_409_phase = False
                page.screenshot(path=str(screenshots_dir / "06_desktop_stale_review_rejected.png"), full_page=True)
                page.click("text=Refresh preview")
                page.wait_for_selector("text=sha256:2222222")
                results["steps"].append("Stale deployment review rejected with 409, displayed new revision, and refreshed cleanly")

                # Now deploy broken release from refreshed preview & verify auto-recovery
                page.click("text=Back and edit")
                page.select_option("#deploy-art-select", "app-v3-broken-business")
                page.click("text=Review update")
                page.wait_for_selector("text=Version visitors see")
                page.screenshot(path=str(screenshots_dir / "02_desktop_deploy_preview.png"), full_page=True)
                results["steps"].append("Side-by-side deploy preview rendered for broken candidate")

                page.click("text=Apply to Test site")
                page.wait_for_selector("text=ROLLED_BACK", timeout=15000)
                page.wait_for_selector("text=Verified externally")
                # Confirm viewer-readable build name & live version are visible WITHOUT opening technical logs
                page.wait_for_selector("text=Service Request API v1.1 (Healthy update)")
                assert page.locator("details").last.get_attribute("open") is None
                # Verify displayed release ID against the live API record
                rel_heading = page.locator("h1.page-title").inner_text()
                rel_id = rel_heading.replace("Release ", "").strip()
                api_rel = page.evaluate(f"fetch('/api/releases/{rel_id}').then(r => r.json())")
                assert api_rel["release"]["release_id"] == rel_id
                assert api_rel["release"]["status"] == "ROLLED_BACK"
                page.screenshot(path=str(screenshots_dir / "03_desktop_release_detail_recovered.png"), full_page=True)
                results["steps"].append("Broken release auto-rolled back and verified externally; readable build name visible above closed logs and matched API record")

                # Refresh on Release Detail route to verify SPA routing works on reload
                page.reload(wait_until="networkidle")
                page.wait_for_selector("text=ROLLED_BACK")
                results["steps"].append("Page reload on deep Release Detail route preserved UI state")
                ctx.close()

                # 2. Mobile 390x844 viewer journey + menu + read-only check
                mctx = browser.new_context(viewport={"width": 390, "height": 844})
                mpage = mctx.new_page()
                mpage.on("console", lambda m: results["console_errors"].append(m.text) if m.type == "error" else None)
                mpage.on("pageerror", lambda e: results["page_errors"].append(str(e)))

                mpage.goto(base_url, wait_until="networkidle")
                mpage.fill("#auth-user", "viewer")
                mpage.fill("#auth-pass", "ViewerPass!2026")
                mpage.click("button[type='submit']")
                mpage.wait_for_selector("text=Read-only viewer account")
                mpage.screenshot(path=str(screenshots_dir / "04_mobile_viewer_overview.png"), full_page=True)
                # Open mobile menu and inspect recent release
                mpage.click("text=Menu")
                mpage.click("button.nav-btn:has-text('History')")
                mpage.wait_for_selector("text=History — Updates and recoveries")
                mpage.click("text=Inspect") if mpage.locator("text=Inspect").count() > 0 else mpage.locator("table button").first.click()
                mpage.wait_for_selector("text=Checks and gate results")
                mpage.screenshot(path=str(screenshots_dir / "05_mobile_release_detail.png"), full_page=True)
                results["steps"].append("Mobile 390px viewer journey, navigation menu, and stacked release detail verified")
                mctx.close()

                # 3. Empty-account fresh-instance bootstrap & empty overview check
                empty_app = create_platform_app(
                    database_url="sqlite:///" + str(tmp_path / "empty_qa.sqlite3"),
                    data_dir=tmp_path / "empty_runtime",
                    seed_demo=False,
                    seed_accounts=False,
                )
                empty_port = _free_port()
                empty_srv = uvicorn.Server(uvicorn.Config(empty_app, host="127.0.0.1", port=empty_port, log_level="warning"))
                empty_thr = Thread(target=empty_srv.run, daemon=True)
                empty_thr.start()
                dl = time.monotonic() + 15
                while not empty_srv.started and time.monotonic() < dl:
                    time.sleep(0.1)
                try:
                    ectx = browser.new_context(viewport={"width": 1440, "height": 900})
                    epage = ectx.new_page()
                    epage.on("console", lambda m: results["console_errors"].append(m.text) if m.type == "error" else None)
                    epage.on("pageerror", lambda e: results["page_errors"].append(str(e)))
                    epage.goto(f"http://127.0.0.1:{empty_port}", wait_until="networkidle")
                    epage.wait_for_selector("text=First-time setup: create the initial administrator account.")
                    epage.fill("#auth-user", "firstadmin")
                    epage.fill("#auth-pass", "FirstAdmin!2026")
                    epage.click("button[type='submit']")
                    epage.wait_for_selector("text=No updates recorded yet.")
                    epage.screenshot(path=str(screenshots_dir / "07_desktop_empty_account.png"), full_page=True)
                    results["steps"].append("Empty-account first-time admin bootstrap and empty overview state verified")
                    ectx.close()
                finally:
                    empty_srv.should_exit = True
                    empty_thr.join(5)

                browser.close()
        finally:
            server.should_exit = True
            thread.join(5)

    out_path = ROOT / "evidence" / "browser_qa.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))
    assert not results["console_errors"], f"Console errors: {results['console_errors']}"
    assert not results["page_errors"], f"Page errors: {results['page_errors']}"


if __name__ == "__main__":
    run_browser_qa()
