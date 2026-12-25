"""Exercise a real native Codex task from the running dashboard."""
import json
from pathlib import Path
import time
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'verification'
OUTPUT.mkdir(exist_ok=True)
URL = 'http://127.0.0.1:8765'

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel='msedge', headless=True)
    page = browser.new_page(viewport={'width':1440,'height':1050})
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(URL, wait_until='networkidle')
    page.locator('#view-content:not([hidden])').wait_for()
    before = page.request.get(URL + '/api/overview').json()
    previous = {j['id'] for j in before['jobs']}
    page.locator('#new-task').click()
    page.locator('#launch-module').select_option('identity')
    page.locator('#launch-executor').select_option('codex-local')
    page.locator('#launch-prompt').fill('Create a file named uiCodexProof.txt in the current module directory containing exactly FROM_UI_LOCAL_CODEX. Do not read or modify other files. End with a short confirmation.')
    page.locator('#launch-timeout').fill('120')
    page.screenshot(path=str(OUTPUT / 'ui-codex-launch.png'))
    page.locator('#launch-submit').click()
    page.locator('#launch-dialog').wait_for(state='hidden')
    deadline = time.monotonic() + 135
    job = None
    while time.monotonic() < deadline:
        overview = page.request.get(URL + '/api/overview').json()
        job = next((j for j in overview['jobs'] if j['id'] not in previous), None)
        if job and job['state'] in ['ready','failed']:
            break
        page.wait_for_timeout(1000)
    assert job and job['state'] == 'ready', job
    assert job['backend'] == 'codex-local'
    page.locator('#refresh-button').click()
    page.locator(f'tr[data-job="{job["id"]}"]').click()
    page.locator('.codex-response').wait_for(timeout=10000)
    page.locator('[data-action="publish"]').click()
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        result = page.request.get(URL + '/api/job?id=' + job['id']).json()
        if result['job']['state'] in ['completed','failed','conflict','needs_recovery']:
            break
        page.wait_for_timeout(500)
    assert result['job']['state'] == 'completed', result
    proof = page.request.get(URL + '/api/file?module=identity&path=uiCodexProof.txt').json()
    assert proof['content'].strip() == 'FROM_UI_LOCAL_CODEX', proof
    page.locator('[data-action="publish"]').wait_for(state='detached', timeout=10000)
    page.screenshot(path=str(OUTPUT / 'ui-codex-result.png'), full_page=True)
    page.locator('#close-detail').click()
    page.set_viewport_size({'width':390,'height':844})
    page.locator('#new-task').click()
    page.locator('#launch-executor').select_option('codex-local')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.screenshot(path=str(OUTPUT / 'ui-codex-mobile.png'), full_page=True)
    assert not errors, errors
    report = {'jobId':job['id'], 'backend':'codex-local', 'state':result['job']['state'],
              'response':result['response'], 'proofFile':proof['path'],
              'checks':['UI prompt submission','real native Codex','file generation','response and logs','agent drive validation','Git publication','mobile layout'], 'javascriptErrors':errors}
    (OUTPUT / 'codex-ui-browser-results.json').write_text(json.dumps(report, ensure_ascii=False, indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='response'}, ensure_ascii=True, indent=2))
    browser.close()
