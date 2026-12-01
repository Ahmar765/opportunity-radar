"""Browser checks for combined app points and per-platform labels, using isolated fixtures."""
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE))
from salon_verifier import app, radar_browser, radar_core as core  # noqa: E402
from salon_verifier.test_radar_api import RadarAPITests  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402


def main():
    output = WORKSPACE / 'build/app-label-qa'
    output.mkdir(parents=True, exist_ok=True)
    case = RadarAPITests()
    case.setUp()
    case.stack.enter_context(patch('salon_verifier.app.Handler.log_message', lambda *args: None))
    case.stack.enter_context(patch.dict('os.environ', {'RADAR_SEARCH_PROVIDER':'local'}))
    options = {'headless':True}
    installed = sorted((Path(os.environ['LOCALAPPDATA']) / 'ms-playwright').glob('chromium-*/chrome-win64/chrome.exe'))
    if installed:
        options['executable_path'] = str(installed[-1])
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**options)
            try:
                page = browser.new_page()
                page.goto(case.url + '/health')
                badge = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=='
                cases = [('', 'none', 30),
                         (f'<img src="{badge}" alt="Android app">', 'android_only', 0),
                         ('<a href="/download" aria-label="Download on the App Store">Download</a>', 'ios_only', 0),
                         ('<a href="https://play.google.com/store/apps/details?id=studio">Google Play</a><a href="https://apps.apple.com/app/id123">App Store</a>', 'both', 0)]
                classifications = []
                for html, expected, points in cases:
                    page.set_content('<html><head><title>Studio One</title></head><body><h1>Studio One salon</h1><p>Haircuts and styling.</p>' + html + '</body></html>')
                    measured = page.evaluate(radar_browser.MEASURE)
                    evidence = [{'url':measured['url'],'text':'Studio One salon','checked':True}]
                    evidence += [{'url':item['page'],'text':item['label']} for item in measured['app_labels']]
                    finding = core.classify_app_availability(case.url, measured['links'], evidence)
                    score = core.score({'apps':finding}, core.DEFAULT_WEIGHTS)
                    assert finding['data']['availability'] == expected, finding
                    assert score['score'] == points, score
                    classifications.append({'availability':expected,'points':points})
                site = {'pages':[{'url':'https://studio.example','text':'Studio One salon'}],
                        'links':[{'url':'https://play.google.com/store/apps/details?id=studio','label':'Google Play','page':'https://studio.example'}],
                        'contact_links':[], 'structured':[], 'error':''}
                with patch.object(app, 'fetch_website', return_value=site):
                    case.scan()
                ui = browser.new_page()
                errors = []
                ui.on('pageerror', lambda error: errors.append(str(error)))
                ui.goto(case.url + '/radar', wait_until='networkidle')
                ui.locator('.radar-lead > summary').first.click()
                first = ui.locator('.radar-table tbody tr').first
                assert first.locator('td').nth(0).inner_text() == 'Mobile app availability'
                assert first.locator('td').nth(1).inner_text() == 'Android only'
                assert first.locator('td').nth(2).inner_text() == '0 / 30'
                assert 'iOS app not listed' in first.inner_text()
                assert ui.locator('.radar-table tbody tr').count() == 5
                assert ui.locator('input[name=weight_apps]').input_value() == '30'
                assert ui.locator('input[name=weight_android],input[name=weight_ios]').count() == 0
                layouts = []
                for width in (320,768,1024,1440):
                    ui.set_viewport_size({'width':width,'height':1000})
                    dimensions = ui.evaluate('({width:innerWidth,scroll:document.documentElement.scrollWidth})')
                    assert dimensions['scroll'] <= width, dimensions
                    layouts.append(dimensions)
                    ui.screenshot(path=str(output / f'app-{width}.png'), full_page=True)
                assert not errors, errors
                result = {'status':'PASS','classifications':classifications,'combined_category':'PASS',
                          'missing_platform_message':'PASS','layouts':layouts,'javascript_errors':errors}
                (output / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
                print(json.dumps(result))
            finally:
                browser.close()
    finally:
        case.doCleanups()


if __name__ == '__main__':
    main()
