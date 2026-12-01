"""Ensure periodic website-verification updates preserve opened salon profiles."""
import json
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
    try:
        case.stack.enter_context(patch.object(app.Handler,'log_message',lambda *args:None))
        chromium=sorted((Path(os.environ['LOCALAPPDATA'])/'ms-playwright').glob('chromium-*/chrome-win64/chrome.exe'))[-1]
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(executable_path=str(chromium),headless=True)
            try:
                page=browser.new_page(viewport={'width':1024,'height':900})
                errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                page.goto(case.url+'/verification',wait_until='networkidle')
                first=page.locator('#rows details.row').nth(0)
                second=page.locator('#rows details.row').nth(1)
                first.locator(':scope > summary').click()
                second.locator(':scope > summary').click()
                page.evaluate("window.originalSalonNode=document.querySelector('#rows details.row')")
                with page.expect_response(lambda response:'/api/rows?' in response.url,timeout=15000):
                    page.wait_for_timeout(8500)
                assert first.get_attribute('open') is not None
                assert second.get_attribute('open') is not None
                assert page.evaluate("window.originalSalonNode===document.querySelector('#rows details.row')")
                # Evidence changes should update the table while keeping both profiles open.
                with app.connect() as connection:
                    connection.execute("UPDATE checks SET reason='Refreshed fixture evidence' WHERE row_id=1")
                with page.expect_response(lambda response:'/api/rows?' in response.url,timeout=15000):
                    page.wait_for_timeout(8500)
                assert first.get_attribute('open') is not None
                assert second.get_attribute('open') is not None
                assert 'Refreshed fixture evidence' in first.inner_text()
                first.locator(':scope > summary').click()
                with page.expect_response(lambda response:'/api/rows?' in response.url,timeout=15000):
                    page.wait_for_timeout(8500)
                assert first.get_attribute('open') is None
                assert second.get_attribute('open') is not None
                assert not errors,errors
                report={'passed':True,'natural_poll_cycles':3,'unchanged_dom_preserved':True,'open_profiles_preserved_during_updates':True,'manual_close_respected':True,'errors':errors}
                output=WORKSPACE/'build/ui-refresh/profile-stability-report.json'
                output.write_text(json.dumps(report,indent=2),encoding='utf-8')
                print(json.dumps(report))
            finally:browser.close()
    finally:case.doCleanups()


if __name__=='__main__':main()
