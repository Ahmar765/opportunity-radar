"""Real browser verification against isolated search fixtures, without lead data."""
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE))
from salon_verifier import independent_search, radar_providers  # noqa: E402
import time
from salon_verifier.test_radar_api import RadarAPITests  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402


def main():
    output = WORKSPACE / "build/search-qa"
    output.mkdir(parents=True, exist_ok=True)
    case = RadarAPITests()
    case.setUp()
    case.stack.enter_context(patch("salon_verifier.app.Handler.log_message", lambda *args: None))
    case.stack.enter_context(patch.dict("os.environ", {"RADAR_SEARCH_PROVIDER": "local"}))
    try:
        index = independent_search.Index(case.root / "search_index.sqlite3")
        index.replace_page("https://studio.example/team", "Studio One", "Our owner is Jane Smith.", [
            ("https://linkedin.com/in/jane-smith", 'Jane Smith <img src=x onerror="window.injected=true">')])
        case.scan()
        options = {"headless": True}
        chromium = os.environ.get("RADAR_CHROMIUM_PATH")
        if not chromium:
            installed = sorted((Path(os.environ["LOCALAPPDATA"]) / "ms-playwright").glob("chromium-*/chrome-win64/chrome.exe"))
            chromium = str(installed[-1]) if installed else None
        if chromium:
            options["executable_path"] = chromium
        with sync_playwright() as p:
            browser = p.chromium.launch(**options)
            try:
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(case.url + "/radar", wait_until="networkidle")
                page.locator("#independent-search > summary").click()
                assert "2 observed links" not in page.locator("#independent-search-stats").inner_text()
                assert "1 collected page" in page.locator("#independent-search-stats").inner_text()
                field = page.locator("#independent-search-query")
                field.fill("Jane")
                field.press("Tab")
                assert page.locator("#independent-search-form button").evaluate("el=>el===document.activeElement")
                page.keyboard.press("Enter")
                page.locator("#independent-search-notice").filter(has_text="2 result(s)").wait_for()
                assert page.locator("#independent-search-results").get_by_text("Observed link", exact=True).count() == 1
                assert page.locator("#independent-search-results").get_by_text("Collected page", exact=True).count() == 1
                assert not page.evaluate("Boolean(window.injected)")
                assert page.locator("#independent-search-results img").count() == 0
                layouts = []
                for width in (320, 768, 1024, 1440):
                    page.set_viewport_size({"width": width, "height": 1000})
                    dimensions = page.evaluate("({width:innerWidth,scroll:document.documentElement.scrollWidth})")
                    assert dimensions["scroll"] <= width, dimensions
                    layouts.append(dimensions)
                    page.locator("#independent-search").scroll_into_view_if_needed()
                    page.screenshot(path=str(output / f"search-{width}.png"), full_page=True)
                field.fill("NothingMatchesThisName")
                page.locator("#independent-search-form button").click()
                page.locator("#independent-search-notice").filter(has_text="wider web was not searched").wait_for()
                assert page.locator("#independent-search-results a").count() == 0
                page.route("**/api/radar/search?*", lambda route: route.fulfill(status=500, content_type="application/json", body='{"error":"Fixture search unavailable"}'))
                field.fill("Jane")
                page.locator("#independent-search-form button").click()
                page.locator("#independent-search-notice").filter(has_text="Fixture search unavailable").wait_for()
                assert page.locator("#independent-search-form button").is_enabled()
                with patch.dict('os.environ', {'RADAR_SEARCH_PROVIDER':'hybrid', 'TAVILY_API_KEY':'fixture-key'}):
                    index.set_state(radar_providers.quota_key(), {'blocked_until':time.time() + 3600})
                    page.reload(wait_until='networkidle')
                    page.locator('#radar-state').filter(has_text='Tavily credit limit reached').wait_for()
                    assert 'independent collection' in page.locator('#radar-state').inner_text()
                    index.set_state(radar_providers.quota_key(), {'blocked_until':0})
                    page.reload(wait_until='networkidle')
                    page.locator('#radar-state').filter(has_text='Active search: Tavily').wait_for()
                assert not errors, errors
                report = {"status": "PASS", "layouts": layouts, "keyboard": "PASS", "empty_state": "PASS",
                          "error_recovery": "PASS", "escaping": "PASS", "source_labels": "PASS", "hybrid_provider_status":"PASS", "javascript_errors": errors}
                (output / "browser-result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
                print(json.dumps(report))
            finally:
                browser.close()
    finally:
        case.doCleanups()


if __name__ == "__main__":
    main()
