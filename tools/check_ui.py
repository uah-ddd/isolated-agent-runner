"""Browser smoke test against a running dashboard; uses its configured demo project."""
import json
import time
from pathlib import Path
from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "verification"
OUTPUT.mkdir(exist_ok=True)

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel='msedge', headless=True)
    page = browser.new_page(viewport={'width': 1440, 'height': 1120}, device_scale_factor=1)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto('http://127.0.0.1:8765', wait_until='networkidle')
    page.locator('#view-content:not([hidden])').wait_for()
    assert page.locator('.module-card').count() >= 2
    page.screenshot(path=str(OUTPUT / 'ui-preview.png'), full_page=True)
    before = page.request.get('http://127.0.0.1:8765/api/overview').json()
    previous = {job['id'] for job in before['jobs']}

    page.locator('#new-task').click()
    page.locator('#launch-executor').select_option('volume')
    page.locator('#launch-module').select_option('orders')
    page.locator('#launch-submit').click()
    page.locator('#launch-dialog').wait_for(state='hidden')
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        observed = page.request.get('http://127.0.0.1:8765/api/overview').json()
        if any(j['id'] not in previous and j['state'] in ['ready','failed'] for j in observed['jobs']):
            break
        page.wait_for_timeout(500)
    after = page.request.get('http://127.0.0.1:8765/api/overview').json()
    job = next(j for j in after['jobs'] if j['id'] not in previous)
    assert job['state'] == 'ready', job
    page.locator('#refresh-button').click()
    page.locator(f'tr[data-job="{job["id"]}"]').click()
    page.locator('.terminal-block').filter(has_text='WORKSPACE_READY').wait_for(timeout=10000)
    page.locator('[data-action="publish"]').click()
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        observed = page.request.get('http://127.0.0.1:8765/api/job?id='+job['id']).json()
        if observed['job']['state'] in ['completed','failed','conflict','needs_recovery']:
            break
        page.wait_for_timeout(500)
    final = page.request.get('http://127.0.0.1:8765/api/job?id='+job['id']).json()
    assert final['job']['state'] == 'completed', final
    page.locator('#close-detail').click()
    page.locator('.nav-item[data-view="modules"]').click()
    page.locator('button[data-module="orders"]').click()
    page.locator('[data-file="catalog.json"]').click()
    page.locator('#file-preview').filter(has_text='items').wait_for()
    page.locator('#close-detail').click()
    page.locator('.nav-item[data-view="interfaces"]').click()
    page.locator('[data-guide="identity"]').click()
    page.locator('#detail-content').filter(has_text='runner-interface').wait_for()
    page.locator('#close-detail').click()
    page.locator('.nav-item[data-view="overview"]').click()
    page.set_viewport_size({'width':390, 'height':844})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Mobile horizontal overflow'
    page.screenshot(path=str(OUTPUT / 'ui-preview-mobile.png'), full_page=True)
    assert not errors, errors
    result = {'browser':'Microsoft Edge', 'launchedJob':job['id'], 'finalState':final['job']['state'],
              'checks':['overview', 'launch via UI', 'real agent drive run', 'logs', 'publish via UI', 'module files', 'public guide', 'mobile viewport'], 'javascriptErrors':errors}
    (OUTPUT / 'ui-browser-results.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result, indent=2))
    browser.close()
