"""Visual and interaction checks for the shared workspace refresh."""
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE))
from salon_verifier import app, search_settings
from salon_verifier.test_radar_api import RadarAPITests
from playwright.sync_api import sync_playwright


def main():
    case = RadarAPITests()
    case.setUp()
    out = WORKSPACE / 'build/ui-refresh'
    out.mkdir(parents=True, exist_ok=True)
    try:
        case.stack.enter_context(patch.object(app.Handler, 'log_message', lambda *args: None))
        case.stack.enter_context(patch.dict(os.environ, {'TAVILY_API_KEY':'fixture-key','VERIFIER_WEB_PASSWORD':''}))
        case.scan()
        api = case.stack.enter_context(patch.object(app, 'OPENER'))
        api.open.return_value.__enter__.return_value.read.return_value = json.dumps({'key':{'usage':603,'limit':None},'account':{'current_plan':'Researcher','plan_usage':603,'plan_limit':1000,'paygo_usage':0,'paygo_limit':None}}).encode()
        search_settings.USAGE_CACHE.clear()
        chromium = sorted((Path(os.environ['LOCALAPPDATA'])/'ms-playwright').glob('chromium-*/chrome-win64/chrome.exe'))[-1]
        report = {'pages':[], 'errors':[]}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(chromium),headless=True)
            try:
                page = browser.new_page(viewport={'width':1440,'height':1100})
                page.add_init_script('window.__workspaceAnimationCount=0;const animate=Element.prototype.animate;Element.prototype.animate=function(...args){window.__workspaceAnimationCount++;return animate.apply(this,args)};')
                page.on('pageerror',lambda error: report['errors'].append(str(error)))
                for route in ('radar','settings','sources','verification','quality'):
                    page.goto(case.url+'/'+route,wait_until='networkidle')
                    page.locator('h1').wait_for()
                    assert page.locator('.app-sidebar .app-nav a[aria-current=page]').count() == 1
                    assert page.locator('h1').count() == 1
                    page.wait_for_timeout(450)
                    for width in (320,768,1024,1440):
                        page.set_viewport_size({'width':width,'height':1100})
                        size=page.evaluate('({width:innerWidth,scroll:document.documentElement.scrollWidth})')
                        assert size['scroll']<=width,(route,size)
                        page.screenshot(path=str(out/f'{route}-{width}.png'),full_page=True)
                    report['pages'].append(route)
                page.goto(case.url+'/radar',wait_until='networkidle')
                assert page.evaluate('window.__workspaceAnimationCount')>0
                page.locator('#radar-distribution [data-radar-category="booking"]').click()
                page.wait_for_function("document.querySelector('#radar-leads').getAttribute('aria-busy') === 'false'")
                assert page.locator('#radar-pain').input_value()=='booking'
                row=page.locator('.radar-lead').first
                row.locator(':scope > summary').click()
                assert row.get_attribute('open') is not None
                booking=row.locator('tbody tr').filter(has_text='Third-party booking')
                assert 'Using third-party booking' in booking.inner_text()
                assert 'Review candidate' not in booking.inner_text()
                page.screenshot(path=str(out/'radar-expanded-1440.png'),full_page=True)
                page.emulate_media(reduced_motion='reduce')
                page.goto(case.url+'/radar',wait_until='networkidle')
                assert page.evaluate('window.__workspaceAnimationCount')==0
                assert page.evaluate('document.getAnimations().filter(a=>a.playState === "running").length')==0
                page.locator('#radar-distribution [data-radar-category="booking"]').focus()
                page.keyboard.press('Enter')
                page.wait_for_function("document.querySelector('#radar-leads').getAttribute('aria-busy') === 'false'")
                assert page.locator('#radar-pain').input_value()=='booking'
                report.update(reduced_motion=True,keyboard_category_filter=True,compact_booking=True,passed=not report['errors'])
                assert not report['errors'],report['errors']
                (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
                print(json.dumps(report))
            finally:
                browser.close()
    finally:
        case.doCleanups()


if __name__=='__main__':
    main()
