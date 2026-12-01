"""Real Chromium checks against deterministic local fixtures; no lead data is used."""
import json
import io
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE))
from salon_verifier import radar_browser, radar_core as core  # noqa: E402
from salon_verifier.test_radar_api import RadarAPITests  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

OUTPUT = WORKSPACE / "build" / "radar-qa"


class Fixture(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/missing.png":
            self.send_error(404)
            return
        if self.path == "/bad":
            body = '<h1>Studio One</h1><div style="width:1200px">Overflowing content</div><p style="color:#aaa">Hard to read text</p><input name="email"><img src="/missing.png" alt="Broken"><a href="https://studio.glossgenius.com/services">Book now</a>'
        elif self.path == "/booking":
            body = '<h1>Book an appointment</h1><form><label>Date<input type="date" name="date"></label><button type="submit">Book appointment</button></form>'
        else:
            body = '<h1>Studio One</h1><p>Haircuts and styling in New York.</p><a href="/booking">Book now</a><label>Email<input name="email" type="email"></label><span id="phone-label">Phone</span><input aria-labelledby="phone-label"><button><svg width="24" height="24"><title>Open menu</title><rect width="24" height="24"/></svg></button><input disabled><input style="opacity:0"><p class="logo" style="color:#aaa">Studio logo</p><section style="position:relative;height:80px"><svg style="position:absolute;inset:0;width:100%;height:100%" aria-hidden="true"><rect width="100%" height="100%" fill="black"/></svg><p style="position:relative;color:white;margin:0">Welcome to our studio.</p></section>'
        data = ('<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width, initial-scale=1"><title>Studio One</title><style>body{font:18px Arial;color:#111;background:white;margin:16px}input{max-width:100%;box-sizing:border-box}a{color:#00502b}button{color:white;background:#00502b;font-size:18px}</style></head><body>' + body + '</body></html>').encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    results = {}
    try:
        for name in ("good", "bad"):
            audit = radar_browser.audit(base + "/" + name, OUTPUT / name, lambda url: True)
            assert audit["status"] == "complete", audit
            observed = radar_browser.observations(audit, base + "/" + name)
            assert observed["mobile"]["state"] == ("clear" if name == "good" else "issue"), observed
            assert observed["ui"]["state"] == ("clear" if name == "good" else "issue"), observed
            assert observed["ux"]["state"] == ("clear" if name == "good" else "issue"), observed
            if name == "good":
                assert audit["landing"]["appointment_form"], audit
            results[name] = {"observations": observed, "screenshots": audit["screenshots"]}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    case = RadarAPITests()
    case.setUp()
    case.stack.enter_context(patch('salon_verifier.app.Handler.log_message', lambda *args: None))
    try:
        case.scan()
        with sync_playwright() as p:
            options = {"headless": True}
            if os.environ.get("RADAR_CHROMIUM_PATH"):
                options["executable_path"] = os.environ["RADAR_CHROMIUM_PATH"]
            browser = p.chromium.launch(**options)
            try:
                context = browser.new_context(accept_downloads=True)
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page_layouts = []
                for route, title in (('/sources','Spreadsheets'),('/verification','Website verification'),('/quality','Data quality'),('/radar','Opportunity Radar')):
                    page.goto(case.url + route, wait_until="networkidle")
                    assert page.locator('h1').inner_text() == title
                    assert page.locator('nav a[aria-current=page]').get_attribute('href') == route
                    for width in (320, 768, 1024, 1440):
                        page.set_viewport_size({'width':width,'height':1000})
                        dimensions = page.evaluate('({width:innerWidth,scroll:document.documentElement.scrollWidth})')
                        assert dimensions['scroll'] <= width, (route, dimensions)
                        page_layouts.append({'route':route, **dimensions})
                    assert not errors, errors
                results['separate_pages'] = {'layouts':page_layouts,'javascript_errors':errors}
                page.locator('#radar-matches').filter(has_text='1 matching leads').wait_for()
                page.locator('#radar-dedupe').uncheck()
                page.locator('#radar-matches').filter(has_text='2 matching leads').wait_for()
                layouts = []
                for width in (320, 768, 1024, 1440):
                    page.set_viewport_size({"width": width, "height": 1000})
                    page.locator('#opportunity-radar').evaluate("el=>el.scrollIntoView({block:'start'})")
                    page.wait_for_timeout(100)
                    size = page.evaluate('({width:innerWidth,scroll:document.documentElement.scrollWidth})')
                    assert size['scroll'] <= size['width'], size
                    page.screenshot(path=str(OUTPUT / f"dashboard-{width}.png"))
                    layouts.append(size)
                page.set_viewport_size({"width": 1440, "height": 1000})
                page.locator('#radar-ready').check()
                page.locator('#radar-dedupe').check()
                page.locator('#radar-matches').filter(has_text='1 matching leads').wait_for()
                # Verify the downloaded CSV uses the exact preview filters.
                with page.expect_download() as download:
                    page.locator('#radar-export').click()
                download.value.save_as(str(OUTPUT / "campaign-fixture.csv"))
                import csv
                rows = list(csv.DictReader((OUTPUT / "campaign-fixture.csv").open(encoding="utf-8-sig")))
                assert len(rows) == 1, rows
                page.locator('.radar-lead > summary').first.click()
                assert page.locator('#opportunity-radar pre').count() == 0
                assert page.locator('#opportunity-radar').get_by_text('Reasoning and audit scope', exact=True).count() > 0
                page.get_by_text('Review an opportunity or confirm a LinkedIn match', exact=True).first.click()
                assert page.locator('.radar-review select[name=dimension] option[value=apps]').count() == 0
                page.locator('.radar-review select[name=dimension]').first.select_option('ui')
                page.locator('.radar-review select[name=state]').first.select_option('issue')
                page.locator('.radar-review input[name=url]').first.fill('https://studio.example/book')
                page.locator('.radar-review textarea[name=note]').first.fill('The booking action text has insufficient contrast.')
                page.locator('.radar-review select[name=review_rule]').first.select_option('text_contrast')
                page.locator('.radar-review textarea[name=impact]').first.fill('Customers may not be able to read the booking action.')
                page.locator('.radar-review input[name=repeat_checked]').first.check()
                page.locator('.radar-review button[type=submit]').first.click()
                page.locator('.radar-score').first.filter(has_text='40 / 100').wait_for()
                assert not errors, errors
                # Every new editable field has an accessible label.
                missing_labels = page.locator('#opportunity-radar').evaluate('el=>[...el.querySelectorAll("input,select,textarea")].filter(x=>!x.labels.length&&!x.getAttribute("aria-label")).map(x=>x.id||x.name)')
                assert not missing_labels, missing_labels
                results['dashboard'] = {"layouts": layouts, "javascript_errors": errors, "filtered_csv_rows": len(rows), "manual_review_score": 40, "strict_review_form": "PASS", "raw_code_or_json_proof": False, "missing_labels": missing_labels}
                # Exercise the actual stop/resume buttons with slow, unique email requests.
                from salon_verifier import app, radar_providers
                from salon_verifier.test_radar import reacher
                from contextlib import closing
                from collections import Counter
                entered, release = threading.Event(), threading.Event()
                calls = Counter()
                def slow_email(email, allow):
                    calls[email] += 1
                    entered.set()
                    assert release.wait(10)
                    return radar_providers.normalize_reacher(email, reacher(email))
                case.source.write_text(','.join(case.headers) + '\n' + '\n'.join(
                    f'Studio {i},lead{i}@studio.example,+12125550{i:03},https://studio.example,10001,New York,NY,USA' for i in range(6)) + '\n', encoding='utf-8')
                app.run_verification(False)
                with closing(app.connect()) as db, db:
                    db.execute("UPDATE checks SET status='public_mention',evidence='https://studio.example/contact'")
                case.email_mock.side_effect = slow_email
                page.evaluate("window.dispatchEvent(new Event('radar-refresh'))")
                page.locator('#radar-run').click()
                assert entered.wait(8)
                page.locator('#radar-stop').click()
                release.set()
                page.locator('#radar-state').filter(has_text='Scan paused').wait_for()
                assert page.request.get(case.url + '/api/summary').json()['data_ready']
                page.locator('#radar-resume').click()
                page.locator('#radar-state').filter(has_text=re.compile(r'^Completed ')).wait_for()
                assert len(calls) == 6 and all(n == 1 for n in calls.values()), calls
                results['stop_resume'] = {"buttons": "PASS", "website_download_before_email_completion": "PASS", "unique_emails": 6, "repeated_checks": 0}
                case.email_mock.side_effect = lambda email, allow: {'email':email,'status':'basic_pass','campaign_ok':False,
                    'provider':'Basic format and domain checks','syntax':{'is_valid_syntax':True},'mx':{'routing_found':True},
                    'smtp':{},'misc':{},'reason':'Address format passed and MX records found. Inbox existence was not checked; not campaign-ready.'}
                case.scan()
                page.reload(wait_until='networkidle')
                page.locator('#radar-email').select_option('basic_pass')
                page.locator('#radar-matches').filter(has_text='6 matching leads').wait_for()
                assert '0 campaign ready' in page.locator('#radar-matches').inner_text()
                page.locator('.radar-lead > summary').first.click()
                assert 'Inbox existence was not checked' in page.locator('#radar-leads').inner_text()
                with page.expect_download() as basic_download:
                    page.locator('#radar-export').click()
                basic_rows = list(csv.DictReader(io.StringIO(Path(basic_download.value.path()).read_text(encoding='utf-8-sig'))))
                assert len(basic_rows) == 6 and all(not r['verified_business_email'] and r['checked_business_email'] for r in basic_rows)
                results['basic_email_ui'] = {'filter':'PASS','csv_rows':6,'campaign_ready':0,'inbox_claimed_verified':False}
            finally:
                browser.close()
    finally:
        case.doCleanups()
    (OUTPUT / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps({"result": "PASS", "artifacts": str(OUTPUT), "checks": list(results)}))


if __name__ == "__main__":
    main()
