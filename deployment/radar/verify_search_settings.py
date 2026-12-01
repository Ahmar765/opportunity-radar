"""Browser QA of the shared settings page using a mocked Tavily usage response."""
from pathlib import Path
import json
import os
import sys
import urllib.error
from unittest.mock import patch

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE))
from salon_verifier import app, search_settings
from salon_verifier.test_radar_api import RadarAPITests
from playwright.sync_api import sync_playwright


def main():
    case = RadarAPITests()
    case.setUp()
    output = WORKSPACE / 'build/search-settings-qa'
    output.mkdir(parents=True, exist_ok=True)
    try:
        case.stack.enter_context(patch.object(app.Handler, 'log_message', lambda *args: None))
        case.stack.enter_context(patch.dict(os.environ, {'TAVILY_API_KEY': '', 'VERIFIER_WEB_PASSWORD': 'owner-password'}))
        api = case.stack.enter_context(patch.object(app, 'OPENER'))
        usage = {'key': {'usage': 150, 'limit': 1000}, 'account': {'current_plan': 'Researcher', 'plan_usage': 250, 'plan_limit': 1000, 'paygo_usage': 0, 'paygo_limit': 0}}
        api.open.return_value.__enter__.return_value.read.return_value = json.dumps(usage).encode()
        search_settings.USAGE_CACHE.clear()
        browsers = sorted((Path(os.environ['LOCALAPPDATA']) / 'ms-playwright').glob('chromium-*/chrome-win64/chrome.exe'))
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(browsers[-1]), headless=True)
            try:
                page = browser.new_page()
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(case.url + '/settings', wait_until='networkidle')
                page.get_by_text('No Tavily API key configured.', exact=False).wait_for()
                page.locator('#tavily-key').fill('tvly-test-shared-secret')
                page.get_by_role('button', name='Show key', exact=True).click()
                assert page.locator('#tavily-key').get_attribute('type') == 'text'
                page.get_by_role('button', name='Hide key', exact=True).click()
                page.locator('#settings-owner-password').fill('owner-password')
                page.locator('#settings-owner-password').press('Tab')
                assert page.locator('#save-tavily-key').evaluate('el => el === document.activeElement')
                page.keyboard.press('Enter')
                page.locator('#settings-message').filter(has_text='shared key is saved').wait_for()
                assert page.locator('#tavily-key').input_value() == ''
                page.locator('#tavily-remaining').filter(has_text='750').wait_for()
                second = browser.new_context()
                visitor = second.new_page()
                visitor.goto(case.url + '/settings', wait_until='networkidle')
                visitor.get_by_text('Shared key saved.', exact=False).wait_for()
                assert visitor.locator('#tavily-key').input_value() == ''
                assert visitor.locator('#tavily-remaining').inner_text() == '750'
                second.close()
                dimensions = []
                for width in (320, 768, 1024, 1440):
                    page.set_viewport_size({'width': width, 'height': 1100})
                    size = page.evaluate('({width: innerWidth, scroll: document.documentElement.scrollWidth})')
                    assert size['scroll'] <= width, size
                    dimensions.append(size)
                    page.screenshot(path=str(output / f'settings-{width}.png'), full_page=True)
                api.open.side_effect = urllib.error.HTTPError('https://api.tavily.com/usage', 401, 'Rejected', {}, None)
                page.locator('#tavily-key').fill('tvly-invalid-secret')
                page.locator('#settings-owner-password').fill('owner-password')
                page.locator('#save-tavily-key').click()
                page.locator('#settings-message').filter(has_text='rejected').wait_for()
                assert search_settings.tavily_key() == 'tvly-test-shared-secret'
                page.locator('#reset-tavily-key').click()
                page.locator('#settings-message').filter(has_text='defaults restored').wait_for()
                page.locator('#tavily-usage-state').filter(has_text='Save a Tavily API key').wait_for()
                assert page.locator('#tavily-usage-details').is_hidden()
                assert not errors, errors
                report = {'pass': True, 'mocked_tavily': True, 'shared_across_browsers': True, 'invalid_key_preserved_existing': True, 'reset': True, 'layouts': dimensions, 'javascript_errors': errors}
                (output / 'browser-report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
                print(json.dumps(report))
            finally:
                browser.close()
    finally:
        case.doCleanups()


if __name__ == '__main__':
    main()
