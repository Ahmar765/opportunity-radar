"""Check chart geometry, real summary values, keyboard filtering and missing data."""
import json
import math
import os
from pathlib import Path
import sys
from unittest.mock import patch

WORKSPACE=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(WORKSPACE))
from salon_verifier import app
from salon_verifier.test_radar_api import RadarAPITests
from playwright.sync_api import sync_playwright


def main():
    case=RadarAPITests();case.setUp()
    out=WORKSPACE/'build/radar-chart-qa/final';out.mkdir(parents=True,exist_ok=True)
    try:
        case.stack.enter_context(patch.object(app.Handler,'log_message',lambda *args:None))
        case.scan()
        chromium=sorted((Path(os.environ['LOCALAPPDATA'])/'ms-playwright').glob('chromium-*/chrome-win64/chrome.exe'))[-1]
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(executable_path=str(chromium),headless=True)
            try:
                page=browser.new_page(viewport={'width':1440,'height':1100})
                errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                page.goto(case.url+'/radar',wait_until='networkidle')
                page.locator('#radar-chart [data-radar-category="booking"]').wait_for()
                assert page.locator('#radar-chart .chart-findings-area').get_attribute('hidden') is not None
                assert page.locator('#radar-chart .chart-finding-point').count()==2
                page.locator('#radar-chart [data-radar-category="booking"]').focus();page.keyboard.press('Enter')
                page.wait_for_function("document.querySelector('#radar-leads').getAttribute('aria-busy') === 'false'")
                assert page.locator('#radar-pain').input_value()=='booking'
                assert page.locator('#radar-chart [data-radar-category="booking"]').get_attribute('aria-pressed')=='true'
                assert page.locator('#radar-distribution [data-radar-category="booking"]').get_attribute('aria-pressed')=='true'
                # Visual/geometry checks use a previously collected live summary, without network searches.
                live=json.loads((WORKSPACE/'build/ui-refresh/live-before-stability.json').read_text(encoding='utf-8'))
                page.route('**/api/radar?*',lambda route:route.fulfill(status=200,content_type='application/json',body=json.dumps(live)))
                page.reload(wait_until='networkidle');page.wait_for_timeout(600)
                expected={d['key']:d['percent'] for d in live['summary']['dimensions']}
                assert page.locator('#radar-chart .chart-findings-area').get_attribute('hidden') is None
                assert page.locator('#radar-chart-description').count()==1
                for i,axis in enumerate(live['summary']['dimensions']):
                    marker=page.locator(f'#radar-chart [data-chart-point="{i}"]')
                    x=float(marker.get_attribute('cx'));y=float(marker.get_attribute('cy'))
                    percent=math.hypot(x-280,y-230)/130*100
                    assert abs(percent-axis['percent'])<.01,(axis,percent)
                for width in (320,768,1024,1440):
                    page.set_viewport_size({'width':width,'height':1100})
                    page.locator('.radar-insights').scroll_into_view_if_needed()
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    for label in page.locator('#radar-chart button').all():
                        assert label.is_visible()
                    page.evaluate('window.scrollTo(0,0)')
                    page.screenshot(path=str(out/f'radar-chart-{width}.png'),full_page=True)
                    page.locator('.radar-chart-panel').screenshot(path=str(out/f'chart-detail-{width}.png'))
                page.emulate_media(reduced_motion='reduce')
                page.reload(wait_until='networkidle')
                first=page.locator('#radar-chart .chart-findings-area').get_attribute('points')
                page.wait_for_timeout(120)
                assert first==page.locator('#radar-chart .chart-findings-area').get_attribute('points')
                assert not errors,errors
                report={'passed':True,'chart_values':expected,'missing_categories_not_plotted_as_zero':True,'keyboard_chart_filter':True,'reduced_motion':True,'tested_widths':[320,768,1024,1440],'errors':errors}
                (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
                print(json.dumps(report))
            finally:browser.close()
    finally:case.doCleanups()


if __name__=='__main__':main()
