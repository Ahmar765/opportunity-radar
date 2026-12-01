"""Verify computer-helper status and saved mailbox results in real Chromium."""
import json
import os
from pathlib import Path
import sys
import time
from contextlib import closing
from unittest.mock import patch

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE))
from playwright.sync_api import sync_playwright
from salon_verifier import app, mailbox_personal as personal
from salon_verifier.test_radar_api import RadarAPITests
from salon_verifier.test_radar import reacher


def main():
    output = WORKSPACE / "build/mailbox-qa"
    output.mkdir(parents=True, exist_ok=True)
    case = RadarAPITests()
    case.setUp()
    case.stack.enter_context(patch.dict(os.environ, {"MAILBOX_AGENT_SECRET": "browser-fixture-secret-" * 3}))
    case.stack.enter_context(patch.object(app.Handler, "log_message", lambda *args: None))
    try:
        case.email_mock.side_effect = lambda email, allow: {"email": email, "status": "basic_pass", "campaign_ok": False}
        case.scan()
        with sync_playwright() as playwright:
            options = {"headless": True}
            if os.environ.get("RADAR_CHROMIUM_PATH"):
                options["executable_path"] = os.environ["RADAR_CHROMIUM_PATH"]
            browser = playwright.chromium.launch(**options)
            try:
                context = browser.new_context(accept_downloads=True)
                other = browser.new_context()
                page = context.new_page()
                second = other.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(case.url + "/radar", wait_until="networkidle")
                second.goto(case.url + "/radar", wait_until="networkidle")
                page.get_by_text('Check emails on your computer', exact=True).click()
                page.locator('#mailbox-pair').click()
                page.wait_for_function("document.getElementById('mailbox-code').value.length===14")
                code = page.locator('#mailbox-code').input_value()
                claimed = context.request.post(case.url + personal.PREFIX + 'claim', data={'code':code,'name':'My Windows PC'}).json()
                credential = claimed['credential']
                worker_headers = {'X-Mailbox-Agent-Secret':credential}
                second.get_by_text('Check emails on your computer', exact=True).click()
                second.locator('#mailbox-pair').click()
                second.wait_for_function("document.getElementById('mailbox-code').value.length===14")
                other_credential = other.request.post(case.url + personal.PREFIX + 'claim', data={'code':second.locator('#mailbox-code').input_value(),'name':'Other PC'}).json()['credential']
                page.evaluate("window.dispatchEvent(new Event('radar-refresh'))")
                page.wait_for_function("!document.getElementById('mailbox-start').disabled")
                page.locator('#mailbox-start').click()
                page.wait_for_function("document.getElementById('mailbox-pause').disabled===false")
                job = context.request.post(case.url + personal.PREFIX + 'device/work', data={}, headers=worker_headers).json()['job']
                assert job
                saved = context.request.post(case.url + personal.PREFIX + 'device/result', data={**job,'reacher':reacher(job['email'])},headers=worker_headers)
                assert saved.ok, saved.text()
                page.evaluate("window.dispatchEvent(new Event('radar-refresh'))")
                status = page.locator("#radar-state")
                status.filter(has_text="Computer mailbox helper: online. 1 of 1 unique emails checked").wait_for()
                assert "Inbox existence is not checked" not in status.inner_text()
                assert other.request.get(case.url + '/api/radar').json()['summary']['campaign_ready'] == 0
                assert context.request.get(case.url + '/api/radar').json()['summary']['campaign_ready'] == 2
                page.locator("#radar-email").select_option("safe")
                page.locator("#radar-matches").filter(has_text="1 matching leads").wait_for()
                layouts = []
                for width in (320, 768, 1440):
                    page.set_viewport_size({"width": width, "height": 1000})
                    size = page.evaluate("({width:innerWidth,scroll:document.documentElement.scrollWidth})")
                    assert size["scroll"] <= width, size
                    page.screenshot(path=str(output / f"helper-{width}.png"), full_page=True)
                    layouts.append(size)
                with page.expect_download() as download:
                    page.get_by_text('Download Windows helper', exact=True).click()
                assert Path(download.value.path()).stat().st_size > 1_000_000
                with closing(personal.connect(app)) as c, c:
                    c.execute("UPDATE mailbox_devices SET seen=? WHERE id=?", (time.time() - 151, credential.split('.')[0]))
                page.reload(wait_until="networkidle")
                assert "Computer mailbox helper: offline. 1 of 1 unique emails checked" in status.inner_text()
                assert "1 campaign ready" in page.locator("#radar-matches").inner_text()
                page.get_by_text('Check emails on your computer', exact=True).click()
                page.locator('#mailbox-disconnect').click()
                page.locator('#mailbox-status').filter(has_text='No computer connected').wait_for()
                assert context.request.post(case.url + personal.PREFIX + 'device/work', data={},headers=worker_headers).status == 401
                assert other.request.post(case.url + personal.PREFIX + 'device/work', data={},headers={'X-Mailbox-Agent-Secret':other_credential}).ok
                assert not errors, errors
                result = {"result": "PASS", "online_and_offline": True, "saved_result_retained": True,
                          "two_browser_isolation":True,"download":True,"scoped_disconnect":True,
                          "layouts": layouts, "javascript_errors": errors}
                (output / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
                print(json.dumps(result))
            finally:
                browser.close()
    finally:
        case.doCleanups()


if __name__ == "__main__":
    main()
