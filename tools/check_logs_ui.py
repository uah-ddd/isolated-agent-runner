"""Verify the logs dashboard with real local process output in a temporary project."""
import json
from pathlib import Path
import sys
import tempfile
import threading
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from workspace_runner.errors import RunnerError
from workspace_runner.executors import codex
from workspace_runner.service import Service, init_project
from workspace_runner.web import Dashboard, make_server


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'verification'
OUTPUT.mkdir(exist_ok=True)
CAPABILITY = {'available': True, 'version': 'Browser test adapter', 'authenticated': True,
              'authStatus': 'Test subprocess', 'error': ''}
SCRIPT = """import json,sys
sys.stdin.read()
sys.stdout.reconfigure(encoding='utf-8')
def event(text):
    print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':text}},ensure_ascii=False),flush=True)
event('FIRST_MARKER')
for i in range(2200):
    event('ROW_%04d saved output %s' % (i,'x'*80))
event('\u4e2d\u6587\u65e5\u5fd7 LAST_MARKER')
print('STDERR_MARKER',file=sys.stderr,flush=True)
print('{"type":"turn.completed"}',flush=True)
"""


def execute(service, module, script, prompt):
    with patch.object(codex, 'find_codex', return_value=[sys.executable]), \
         patch.object(codex, 'build_command', return_value=[sys.executable, '-u', '-c', script]):
        return service.run(service.request({'module': module, 'backend': 'codex-local', 'prompt': prompt, 'timeout': 15}))


def start(project):
    server = make_server(project, 0, Dashboard(project, codex_status=lambda: CAPABILITY))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f'http://127.0.0.1:{server.server_port}'


def stop(server, thread):
    server.shutdown()
    server.server_close()
    thread.join(5)


def content(page, text):
    expect(page.locator('#log-content')).to_contain_text(text)
    expect(page.locator('#log-loading')).to_be_hidden()


def choose(page, job_id):
    page.locator(f'[data-log-job="{job_id}"]').click()
    expect(page.locator(f'[data-log-job="{job_id}"]')).to_have_attribute('aria-pressed', 'true')


def main():
    report = {'checks': {}, 'pageErrors': [], 'fixtures': 'Real Python child processes replacing the Codex CLI; check-0.log, empty.log and live-fixture.log are UI fixtures. No model or agent drive calls.'}
    with tempfile.TemporaryDirectory(prefix='runner-log-ui-') as temporary:
        project = Path(temporary)/'project'
        init_project(project, ['identity', 'orders'])
        service = Service(project)
        job = execute(service, 'orders', SCRIPT, 'Inspect saved output for orders')
        service.cancel(job['id'])
        try:
            execute(service, 'identity', "import sys; print('FAILED_OUTPUT',flush=True); print('FAILURE_STDERR',file=sys.stderr,flush=True); sys.exit(3)", 'Failure history fixture')
        except RunnerError:
            pass
        failed = next(j for j in service.store.all() if j['module']=='identity')
        assert failed['state']=='failed'
        folder = service.repo.state/'jobs'/job['id']
        expected_output = (folder/'agent.log').read_bytes()
        assert len(expected_output)>128000
        (folder/'check-0.log').write_text('CHECK_SOURCE_MARKER\nValidation output fixture\n', encoding='utf-8')
        (folder/'empty.log').write_bytes(b'')
        live_file = folder/'live-fixture.log'
        live_file.write_bytes(b'')
        report['outputBytes'] = len(expected_output)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page(viewport={'width':1440, 'height':1000}, accept_downloads=True)
            page.on('pageerror', lambda error: report['pageErrors'].append(str(error)))
            server, thread, url = start(project)
            try:
                page.goto(url+'/#logs', wait_until='networkidle')
                expect(page.locator('[data-log-job]')).to_have_count(2)
                page.locator('#log-auto-refresh').set_checked(False)
                choose(page, job['id'])
                content(page, 'LAST_MARKER')
                assert 'FIRST_MARKER' not in page.locator('#log-content').inner_text()
                report['checks']['defaultTail'] = True

                page.locator('#log-start').click()
                content(page, 'FIRST_MARKER')
                expect(page.locator('#log-follow')).not_to_be_checked()
                first_range = page.locator('#log-page-range').inner_text()
                page.locator('#log-next').click()
                expect(page.locator('#log-page-range')).not_to_have_text(first_range)
                expect(page.locator('#log-loading')).to_be_hidden()
                assert 'FIRST_MARKER' not in page.locator('#log-content').inner_text()
                page.locator('#log-prev').click()
                content(page, 'FIRST_MARKER')
                page.locator('#log-tail').click()
                content(page, 'LAST_MARKER')
                report['checks']['pagination'] = True

                page.locator('#log-search').fill('LAST_MARKER')
                expect(page.locator('#log-content mark')).to_have_count(1)
                page.locator('#log-search').fill('')
                with page.expect_download() as downloaded:
                    page.locator('#log-download').click()
                assert Path(downloaded.value.path()).read_bytes()==expected_output
                report['checks']['pageSearchAndFullDownload'] = True

                page.locator('[data-log-source="runner.log"]').click()
                content(page, '[cancelled]')
                content(page, '[preparing]')
                page.locator('[data-log-source="check-0.log"]').click()
                content(page, 'CHECK_SOURCE_MARKER')
                page.locator('[data-log-source="empty.log"]').click()
                expect(page.locator('#log-empty')).to_be_visible()
                page.locator('[data-log-source="agent.log"]').click()
                content(page, 'LAST_MARKER')
                report['checks']['sourcesAndEmptyOutput'] = True

                page.locator('[data-log-source="live-fixture.log"]').click()
                expect(page.locator('#log-empty')).to_be_visible()
                page.locator('#log-auto-refresh').set_checked(True)
                live_file.write_text('LIVE_REFRESH_FIRST\n',encoding='utf-8')
                content(page,'LIVE_REFRESH_FIRST')
                page.locator('#log-auto-refresh').set_checked(False)
                with live_file.open('a',encoding='utf-8') as stream:
                    stream.write('LIVE_REFRESH_SECOND\n')
                page.wait_for_timeout(3500)
                assert 'LIVE_REFRESH_SECOND' not in page.locator('#log-content').inner_text()
                page.locator('#log-refresh').click()
                content(page,'LIVE_REFRESH_SECOND')
                page.locator('[data-log-source="agent.log"]').click()
                content(page,'LAST_MARKER')
                page.locator('#log-start').click()
                content(page,'FIRST_MARKER')
                saved_range = page.locator('#log-page-range').inner_text()
                page.locator('#log-auto-refresh').set_checked(True)
                page.wait_for_timeout(3500)
                content(page,'FIRST_MARKER')
                expect(page.locator('#log-page-range')).to_have_text(saved_range)
                page.locator('#log-auto-refresh').set_checked(False)
                page.locator('#log-tail').click()
                content(page,'LAST_MARKER')
                report['checks']['autoRefreshAndReadingPosition'] = True

                delayed = []
                def defer_source(route):
                    query = parse_qs(urlparse(route.request.url).query)
                    if query.get('source')==['agent.log']:
                        delayed.append(route)
                    else:
                        route.continue_()
                page.locator('[data-log-source="check-0.log"]').click()
                content(page,'CHECK_SOURCE_MARKER')
                page.route('**/api/log?**',defer_source)
                page.locator('[data-log-source="agent.log"]').click()
                for _ in range(20):
                    if delayed:
                        break
                    page.wait_for_timeout(100)
                assert delayed, 'No pending source request'
                page.locator('[data-log-source="runner.log"]').click()
                content(page,'[cancelled]')
                response = page.request.get(delayed[0].request.url)
                delayed[0].fulfill(status=200,content_type='application/json',body=response.body())
                page.wait_for_timeout(150)
                content(page,'[cancelled]')
                expect(page.locator('[data-log-source="runner.log"]')).to_have_attribute('aria-selected','true')
                page.unroute('**/api/log?**')
                report['checks']['lateSourceResponseIgnored'] = True

                page.locator('#logs-module').select_option('orders')
                expect(page.locator('[data-log-job]')).to_have_count(1)
                page.locator('#logs-backend').select_option('codex-local')
                page.locator('#logs-state').select_option('cancelled')
                expect(page.locator('[data-log-job]')).to_have_count(1)
                page.locator('#logs-query').fill('no-such-task')
                expect(page.locator('[data-log-job]')).to_have_count(0)
                expect(page.locator('#log-download')).to_have_attribute('aria-disabled','true')
                page.locator('#logs-query').fill('orders')
                expect(page.locator('[data-log-job]')).to_have_count(1)
                page.locator('#logs-module').select_option('')
                page.locator('#logs-state').select_option('')
                page.locator('#logs-query').fill('')
                expect(page.locator('[data-log-job]')).to_have_count(2)
                choose(page, failed['id'])
                content(page, 'FAILED_OUTPUT')
                page.locator('[data-log-source="runner.log"]').click()
                content(page, '[failed]')
                report['checks']['filtersAndFailureHistory'] = True

                delayed_lists = []
                def defer_list(route):
                    query = parse_qs(urlparse(route.request.url).query)
                    if query.get('module')==['identity']:
                        delayed_lists.append(route)
                    else:
                        route.continue_()
                page.route('**/api/logs?**',defer_list)
                page.locator('#logs-module').select_option('identity')
                for _ in range(20):
                    if delayed_lists:
                        break
                    page.wait_for_timeout(100)
                assert delayed_lists, 'No pending filter request'
                page.locator('#logs-module').select_option('orders')
                expect(page.locator('[data-log-job]')).to_have_count(1)
                expect(page.locator(f'[data-log-job="{job["id"]}"]')).to_be_visible()
                response = page.request.get(delayed_lists[0].request.url)
                delayed_lists[0].fulfill(status=200,content_type='application/json',body=response.body())
                page.wait_for_timeout(150)
                expect(page.locator('[data-log-job]')).to_have_count(1)
                expect(page.locator(f'[data-log-job="{job["id"]}"]')).to_be_visible()
                page.unroute('**/api/logs?**')
                page.locator('#logs-module').select_option('')
                expect(page.locator('[data-log-job]')).to_have_count(2)
                choose(page,failed['id'])
                content(page,'FAILED_OUTPUT')
                report['checks']['lateFilterResponseIgnored'] = True

                page.locator('#log-job-detail').click()
                expect(page.locator('#detail-dialog')).to_be_visible()
                page.locator(f'[data-open-logs="{failed["id"]}"]').click()
                expect(page.locator('#detail-dialog')).to_be_hidden()
                content(page, 'FAILED_OUTPUT')
                report['checks']['jobDetailLink'] = True

                choose(page, job['id'])
                content(page, 'LAST_MARKER')
                page.route('**/api/log?**', lambda route: route.fulfill(status=400,content_type='application/json',body=json.dumps({'error':'BROWSER_TEST_LOG_ERROR'})))
                page.locator('#log-refresh').click()
                expect(page.locator('#log-error')).to_contain_text('BROWSER_TEST_LOG_ERROR')
                page.unroute('**/api/log?**')
                page.locator('#log-refresh').click()
                expect(page.locator('#log-error')).to_be_hidden()
                report['checks']['errorRecovery'] = True

                page.screenshot(path=str(OUTPUT/'ui-logs-desktop.png'), full_page=True)
                page.set_viewport_size({'width':390,'height':844})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Mobile page overflow'
                for selector in ('#log-content','#log-source-tabs','.log-tools','.log-pagination'):
                    rectangle = page.locator(selector).bounding_box()
                    assert rectangle and rectangle['x']>=0 and rectangle['x']+rectangle['width']<=391, selector
                page.screenshot(path=str(OUTPUT/'ui-logs-mobile.png'), full_page=True)
                page.locator('#log-start').click()
                content(page,'FIRST_MARKER')
                report['checks']['mobileLayoutAndInteraction'] = True
            finally:
                stop(server, thread)

            server, thread, url = start(project)
            try:
                page.set_viewport_size({'width':1440,'height':1000})
                page.goto(url+'/#logs', wait_until='networkidle')
                choose(page, job['id'])
                content(page, 'LAST_MARKER')
                payload = page.request.get(url+f'/api/log?id={job["id"]}&source=runner.log').json()
                assert [event['state'] for event in payload['events']]==['preparing','running','collecting','ready','cancelled']
                assert page.request.get(url+f'/api/log-download?id={job["id"]}&source=agent.log').body()==expected_output
                report['checks']['serverRestartPersistence'] = True
            finally:
                stop(server, thread)
                browser.close()
    assert not report['pageErrors'], report['pageErrors']
    (OUTPUT/'log-ui-browser-results.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    print(json.dumps(report,indent=2,ensure_ascii=False))


if __name__=='__main__':
    main()
