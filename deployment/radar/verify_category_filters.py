"""Verify Radar tile filtering against real server filtering and CSV export."""
import csv
import io
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE))
from salon_verifier import app, radar_core as core, radar_service as service
from salon_verifier.test_radar_api import RadarAPITests
from playwright.sync_api import sync_playwright


def main():
    case = RadarAPITests()
    case.setUp()
    output = WORKSPACE / 'build/search-settings-qa'
    output.mkdir(parents=True, exist_ok=True)
    try:
        case.stack.enter_context(patch.object(app.Handler, 'log_message', lambda *args: None))
        snapshot = case.scan()
        rows = snapshot['rows']
        rows.sort(key=lambda row: row['row_id'])
        for i, row in enumerate(rows):
            row['observations']['apps'] = core.observation('issue', 'No app listed on checked pages', ['https://studio.example'], availability='none')
            row['observations']['booking'] = core.observation('issue' if i == 1 else 'clear', 'Booking check', ['https://studio.example'])
            row['observations']['mobile'] = core.observation('issue' if i == 0 else 'clear', 'Layout check', ['https://studio.example'])
            core.finalize(row, snapshot['settings'])
        with service.connect(app) as connection:
            for row in rows:
                connection.execute('UPDATE radar_leads SET payload=? WHERE row_id=?', (json.dumps(row), row['row_id']))
        chromium = sorted((Path(os.environ['LOCALAPPDATA']) / 'ms-playwright').glob('chromium-*/chrome-win64/chrome.exe'))[-1]
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(chromium), headless=True)
            try:
                page = browser.new_page()
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(case.url + '/radar', wait_until='networkidle')
                page.locator('#radar-distribution [data-radar-category="apps"]').wait_for()
                page.locator('#radar-q').fill('Nothing matches this')
                page.locator('#radar-ready').check()
                page.locator('#radar-distribution [data-radar-category="apps"]').focus()
                page.keyboard.press('Enter')
                page.wait_for_function("document.querySelector('#radar-leads').querySelectorAll('details.radar-lead').length === 2")
                assert not page.locator('#radar-dedupe').is_checked()
                assert page.locator('#radar-q').input_value() == ''
                assert not page.locator('#radar-ready').is_checked()
                assert page.locator('#radar-distribution [data-radar-category="apps"]').get_attribute('aria-pressed') == 'true'
                with page.expect_download() as download:
                    page.locator('#radar-export').click()
                data = Path(download.value.path()).read_text(encoding='utf-8-sig')
                exported = list(csv.DictReader(io.StringIO(data)))
                assert len(exported) == 2
                expected = {'apps': ['Studio One','Studio Two'], 'booking': ['Studio Two'], 'mobile': ['Studio One'], 'ui': [], 'ux': []}
                results = {}
                for category, companies in expected.items():
                    with page.expect_response(lambda response: '/api/radar?' in response.url and ('pain=' + category) in response.url) as response:
                        page.locator(f'#radar-distribution [data-radar-category="{category}"]').click()
                    assert response.value.ok
                    page.wait_for_timeout(100)
                    visible = page.locator('#radar-leads .name').all_text_contents()
                    assert len(visible) == len(companies), (category, visible, companies)
                    for company in companies:
                        assert any(company in name for name in visible)
                    assert page.locator('#radar-pain').input_value() == category
                    results[category] = len(visible)
                page.get_by_role('button', name='Show all categories').click()
                page.wait_for_function("document.querySelector('#radar-leads').querySelectorAll('details.radar-lead').length === 2")
                assert page.locator('#radar-pain').input_value() == ''
                layouts = []
                for width in (320,768,1024,1440):
                    page.set_viewport_size({'width':width,'height':1000})
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    page.locator('#radar-distribution').scroll_into_view_if_needed()
                    page.screenshot(path=str(output / f'category-filters-{width}.png'), full_page=True)
                    layouts.append(width)
                assert not errors, errors
                report = {'passed': True, 'category_matches': results, 'exported_app_matches': len(exported), 'tested_widths': layouts, 'page_errors': errors}
                (output / 'category-filter-report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
                print(json.dumps(report))
            finally:
                browser.close()
    finally:
        case.doCleanups()


if __name__ == '__main__':
    main()
