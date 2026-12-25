"""Create and run a new module through the running dashboard (requires Edge)."""
import argparse
import hashlib
import json
from pathlib import Path
import time

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'verification'
OUTPUT.mkdir(exist_ok=True)
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--url', default='http://127.0.0.1:8765')
parser.add_argument('--module', default='payments')
args = parser.parse_args()
URL, MODULE = args.url.rstrip('/'), args.module


def wait_operation(page, operation_id, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        overview = page.request.get(URL + '/api/overview').json()
        operation = next(o for o in overview['operations'] if o['id'] == operation_id)
        if operation['state'] != 'running':
            return overview, operation
        page.wait_for_timeout(250)
    raise AssertionError('Operation timed out: ' + operation_id)


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel='msedge', headless=True)
    page = browser.new_page(viewport={'width':1440, 'height':1120})
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(URL, wait_until='networkidle')
    page.locator('#view-content:not([hidden])').wait_for()
    before = page.request.get(URL + '/api/overview').json()
    assert MODULE not in [m['name'] for m in before['modules']], 'Use a new --module name'
    project = Path(before['path'])
    preserved = {p.relative_to(project).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
                 for m in before['modules'] for p in (project/m['name']).rglob('*') if p.is_file()}
    previous_operations = {o['id'] for o in before['operations']}
    page.locator('#new-module').click()
    page.locator('#create-module-name').fill(MODULE)
    page.locator('#create-module-description').fill('负责支付订单、支付状态查询和退款。')
    page.locator('#create-module-image').fill('module-runner-python:3.14')
    for checkbox in page.locator('#create-module-readable input').all():
        checkbox.set_checked(checkbox.input_value() == 'identity')
    assert page.locator('#create-module-expose').is_checked()
    page.screenshot(path=str(OUTPUT/'ui-module-create.png'), full_page=True)
    page.set_viewport_size({'width':390, 'height':844})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Mobile overflow'
    page.locator('#create-module-submit').scroll_into_view_if_needed()
    assert page.locator('#create-module-submit').evaluate('(el) => el.getBoundingClientRect().bottom <= innerHeight')
    page.screenshot(path=str(OUTPUT/'ui-module-create-mobile.png'), full_page=True)
    page.set_viewport_size({'width':1440, 'height':1120})
    page.locator('#create-module-submit').click()
    page.locator('#create-module-dialog').wait_for(state='hidden')
    submitted = page.request.get(URL + '/api/overview').json()
    operation = next(o for o in submitted['operations'] if o['id'] not in previous_operations)
    created, operation = wait_operation(page, operation['id'])
    assert operation['state'] == 'completed', operation
    module = next(m for m in created['modules'] if m['name'] == MODULE)
    assert module['dependencies'] == ['identity'], module
    for m in created['modules']:
        if m['name'] != MODULE:
            assert MODULE in m['dependencies'], m
    assert (project/MODULE/'interface.inquiry.md').read_bytes() == (project/f'{MODULE}.inquiry.md').read_bytes()
    assert '负责支付订单' in (project/f'{MODULE}.inquiry.md').read_text(encoding='utf-8')
    assert json.loads((project/MODULE/'catalog.json').read_text()) == {'module':MODULE,'items':[]}
    assert not (project/MODULE/'private.txt').exists()
    for path, expected in preserved.items():
        assert hashlib.sha256((project/path).read_bytes()).hexdigest() == expected, path
    page.locator(f'[data-launch="{MODULE}"]').wait_for(timeout=10000)

    # Both execution backends offer the new module immediately.
    previous_jobs = {j['id'] for j in created['jobs']}
    page.locator(f'[data-launch="{MODULE}"]').click()
    assert page.locator('#launch-module').input_value() == MODULE
    page.locator('#launch-executor').select_option('codex-local')
    assert page.locator('#launch-prompt').is_visible()
    page.locator('#launch-executor').select_option('docker')
    page.locator('[data-preset="update"]').click()
    page.locator('#launch-submit').click()
    page.locator('#launch-dialog').wait_for(state='hidden')
    deadline = time.monotonic()+60
    job = None
    while time.monotonic() < deadline:
        observed = page.request.get(URL+'/api/overview').json()
        job = next((j for j in observed['jobs'] if j['id'] not in previous_jobs), None)
        if job and job['state'] in ['ready','failed']:
            break
        page.wait_for_timeout(500)
    assert job and job['state']=='ready', job
    page.locator(f'tr[data-job="{job["id"]}"]').wait_for(timeout=10000)
    page.locator(f'tr[data-job="{job["id"]}"]').click()
    page.locator('[data-action="publish"]').click()
    deadline = time.monotonic()+60
    while time.monotonic() < deadline:
        final = page.request.get(URL+'/api/job?id='+job['id']).json()
        if final['job']['state'] in ['completed','failed','conflict','needs_recovery']:
            break
        page.wait_for_timeout(500)
    assert final['job']['state']=='completed', final
    catalog = json.loads((project/MODULE/'catalog.json').read_text())
    assert len(catalog['items']) == 1, catalog
    page.locator('[data-action="publish"]').wait_for(state='detached', timeout=10000)
    page.screenshot(path=str(OUTPUT/'ui-module-result.png'), full_page=True)
    page.locator('#close-detail').click()

    # A duplicate is visible to users and leaves the project untouched.
    page.locator('#new-module').click()
    page.locator('#create-module-name').fill(MODULE)
    page.locator('#create-module-submit').click()
    page.locator('#create-module-error:not([hidden])').wait_for()
    assert '已存在' in page.locator('#create-module-error').inner_text()
    page.locator('.close-create-module').last.click()
    head_before_duplicate = page.request.get(URL+'/api/overview').json()['head']
    response = page.request.post(URL+'/api/actions', headers={'X-Runner-Token':created['token']},
                                 data={'action':'create-module','module':MODULE})
    assert response.status == 202
    duplicated, rejected = wait_operation(page,response.json()['operationId'])
    assert rejected['state']=='failed' and '已存在' in rejected['error'], rejected
    assert duplicated['head']==head_before_duplicate

    page.locator('.nav-item[data-view="overview"]').click()
    page.set_viewport_size({'width':390,'height':844})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Mobile overview overflow'
    scroller = page.locator('.graph-scroll')
    assert scroller.locator('.graph-node').first.evaluate('(el) => el.getBoundingClientRect().left >= el.parentElement.parentElement.getBoundingClientRect().left')
    scroller.evaluate('(el) => el.scrollLeft = el.scrollWidth')
    assert scroller.locator('.graph-node').last.evaluate('(el) => el.getBoundingClientRect().right <= el.parentElement.parentElement.getBoundingClientRect().right + 1')
    page.screenshot(path=str(OUTPUT/'ui-module-mobile.png'), full_page=True)
    assert not errors, errors
    report = {'module':MODULE,'creationJob':operation['jobId'],'runJob':job['id'],
              'state':final['job']['state'],'publishedCommit':final['job']['publishedCommit'],
              'checks':['create in UI','guide synchronization','dependency selection','visibility expansion',
                        'existing files preserved','Codex launch option','real Docker run','Git publish',
                        'duplicate rejection','mobile layout','scroll to all module graph nodes',
                        'mobile creation submit reachable'], 'javascriptErrors':errors}
    (OUTPUT/'module-ui-browser-results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True,indent=2))
    browser.close()
