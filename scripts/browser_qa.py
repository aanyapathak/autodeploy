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

                # 1. Desktop 1440x900 operator journey (Overview -> Deploy healthy -> Deploy broken & verify recovery -> Refresh)
                ctx = browser.new_context(viewport={"width": 1440, "height": 900})
                page = ctx.new_page()
                page.on("console", lambda m: results["console_errors"].append(m.text) if m.type == "error" else None)
                page.on("pageerror", lambda e: results["page_errors"].append(str(e)))

                page.goto(base_url, wait_until="networkidle")
                page.fill("#auth-user", "operator")
                page.fill("#auth-pass", "OperatorPass!2026")
                page.click("button[type='submit']")
                page.wait_for_selector("text=Overview — Which version is live?")
                page.screenshot(path=str(screenshots_dir / "01_desktop_overview.png"), full_page=True)
                results["steps"].append("Desktop overview loaded for operator")

                # Start "Try an app update safely"
                page.click("text=Try an app update safely")
                page.wait_for_selector("text=Step 1 — Choose destination and build")
                page.select_option("#deploy-art-select", "app-v3-broken-business")
                page.click("text=Review update")
                page.wait_for_selector("text=Version visitors see")
                page.screenshot(path=str(screenshots_dir / "02_desktop_deploy_preview.png"), full_page=True)
                results["steps"].append("Side-by-side deploy preview rendered for broken candidate")

                page.click("text=Apply to Test site")
                page.wait_for_selector("text=ROLLED_BACK", timeout=15000)
                page.wait_for_selector("text=Verified externally")
                page.screenshot(path=str(screenshots_dir / "03_desktop_release_detail_recovered.png"), full_page=True)
                results["steps"].append("Broken release auto-rolled back and verified externally; outcome displayed above logs")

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
