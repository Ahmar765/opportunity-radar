"""Render captured authenticated live assets/data without exposing owner credentials."""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]


def main():
    snapshots = {
        '/': (ROOT / 'deployment/railway/radar-live.private.html', 'text/html'),
        '/radar.js': (ROOT / '.runtime/radar-live.js', 'text/javascript'),
        '/radar.css': (ROOT / '.runtime/radar-live.css', 'text/css'),
        '/api/files': (ROOT / '.runtime/radar-live-files.private.json', 'application/json'),
        '/api/summary': (ROOT / '.runtime/radar-live-summary.private.json', 'application/json'),
        '/api/rows': (ROOT / '.runtime/radar-live-rows.private.json', 'application/json'),
        '/api/radar': (ROOT / 'deployment/railway/radar-live.private.json', 'application/json'),
    }
    output = ROOT / 'build/radar-qa'
    report = {'method': 'Captured authenticated production responses, rendered locally', 'layouts': []}
    with sync_playwright() as p:
        options = {'headless': True}
        if os.environ.get('RADAR_CHROMIUM_PATH'):
            options['executable_path'] = os.environ['RADAR_CHROMIUM_PATH']
        browser = p.chromium.launch(**options)
        try:
            context = browser.new_context()
            def fulfill(route):
                path = urlsplit(route.request.url).path
                if path in snapshots:
                    file, mime = snapshots[path]
                    route.fulfill(status=200, content_type=mime, body=file.read_bytes())
                else:
                    route.fulfill(status=204, body='')
            context.route('**/*', fulfill)
            page = context.new_page()
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto('https://spreadsheet-verifier-production.up.railway.app/', wait_until='networkidle')
            page.locator('#radar-stats strong').first.wait_for()
            assert page.locator('#stop-scan').count() == 1
            assert page.locator('#resume-scan').count() == 1
            assert page.locator('#radar-stop').count() == 1
            assert page.locator('#radar-resume').count() == 1
            for width in (390, 1440):
                page.set_viewport_size({'width': width, 'height': 1000})
                page.locator('#opportunity-radar').evaluate("el=>el.scrollIntoView({block:'start'})")
                page.wait_for_timeout(200)
                layout = page.evaluate('({width:innerWidth,scrollWidth:document.documentElement.scrollWidth})')
                assert layout['scrollWidth'] <= width, layout
                page.screenshot(path=str(output / f'live-{width}.private.png'))
                report['layouts'].append(layout)
            assert not errors, errors
            report.update(javascript_errors=errors, stop_resume_controls='PASS', result='PASS')
        finally:
            browser.close()
    (output / 'live-render.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
