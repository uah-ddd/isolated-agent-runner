import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from workspace_runner.errors import RunnerError
from workspace_runner.logs import TaskLogs
from workspace_runner.store import Store


class TaskLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.store = Store(self.state)
        self.job = {'id':'first','module':'orders','backend':'codex-local','state':'preparing','createdAt':1,
                    'command':['codex','exec'],'prompt':'Build catalog'}
        self.store.put(self.job)
        self.folder = self.state/'jobs'/'first'
        self.folder.mkdir(parents=True)
        self.logs = TaskLogs(self.state,self.store)

    def test_events_are_persistent_ordered_and_not_duplicated(self):
        self.store.put(self.job)
        self.job.update(state='running',resources=['check'])
        self.store.put(self.job)
        self.job['resources'].append('other')
        self.store.put(self.job)
        self.job.update(state='failed',error='provider failed')
        self.store.put(self.job)
        reloaded = Store(self.state)
        events = reloaded.events('first')
        self.assertEqual([e['state'] for e in events],['preparing','running','failed'])
        self.assertEqual(events[-1]['error'],'provider failed')
        self.assertEqual(reloaded.get('first')['state'],events[-1]['state'])
        content = TaskLogs(self.state,reloaded).page('first','runner.log')['content']
        self.assertIn('provider failed',content)
        self.assertIn('[preparing]',content)

    def test_full_output_can_be_paged_after_executor_cleanup(self):
        content = b'FIRST\n' + b'x'*1_200_000 + b'\nLAST\n'
        (self.folder/'agent.log').write_bytes(content)
        self.job.update(state='completed',publishedCommit='abc')
        self.store.put(self.job)
        logs = TaskLogs(self.state,Store(self.state))
        page = logs.page('first','agent.log',limit=64000)
        self.assertTrue(page['hasMore'])
        self.assertEqual(page['offset'],0)
        self.assertTrue(page['content'].startswith('FIRST'))
        tail = logs.page('first','agent.log',tail=True)
        self.assertTrue(tail['content'].endswith('LAST\n'))
        self.assertEqual(tail['nextOffset'],len(content))
        _, stream = logs.open_source('first','agent.log')
        with stream:
            self.assertEqual(stream.read(),content)

    def test_utf8_pages_preserve_characters_and_cursor(self):
        expected = '开始🙂中间内容🙂结束\n'
        (self.folder/'agent.log').write_bytes(expected.encode('utf-8'))
        result, cursor = '',0
        while True:
            page = self.logs.page('first','agent.log',offset=cursor,limit=4)
            result += page['content']
            self.assertGreater(page['nextOffset'],cursor)
            cursor = page['nextOffset']
            if not page['hasMore']:
                break
        self.assertEqual(result,expected)
        tail = self.logs.page('first','agent.log',limit=4,tail=True)
        self.assertNotIn('\ufffd',tail['content'])

    def test_filters_and_default_source(self):
        (self.folder/'agent.log').write_text('output')
        self.store.put({'id':'second','module':'identity','backend':'docker','state':'ready','command':['python']})
        for kwargs in ({'module':'orders'},{'backend':'codex-local'},{'state':'preparing'},{'query':'CATALOG'}):
            self.assertEqual([j['id'] for j in self.logs.listing(**kwargs)['jobs']],['first'])
        self.assertEqual(self.logs.page('first')['source'],'agent.log')
        self.assertEqual(self.logs.page('second')['source'],'runner.log')
        self.assertEqual(self.logs.listing(query='does-not-exist')['jobs'],[])
        self.assertEqual(self.logs.listing()['modules'],['identity','orders'])

    def test_live_utf8_character_is_not_consumed_until_complete(self):
        character = '中'.encode('utf-8')
        for state, source in (('running','agent.log'),('validating','check-0.log')):
            with self.subTest(state=state):
                self.job['state'] = state
                self.store.put(self.job)
                path = self.folder/source
                path.write_bytes(b'FIRST\n' + character[:2])
                page = self.logs.page('first',source)
                self.assertEqual(page['content'],'FIRST\n')
                self.assertEqual(page['nextOffset'],6)
                with path.open('ab') as stream:
                    stream.write(character[2:] + b'\nLAST\n')
                next_page = self.logs.page('first',source,offset=page['nextOffset'])
                self.assertEqual(next_page['content'],'中\nLAST\n')
                self.assertEqual(next_page['nextOffset'],path.stat().st_size)
        path = self.folder/'agent.log'
        path.write_bytes(character[:2])
        self.job['state'] = 'failed'
        self.store.put(self.job)
        self.assertEqual(self.logs.page('first','agent.log')['content'],'\ufffd')

    def test_invalid_sources_ranges_and_links_are_rejected(self):
        for source in ('../state.sqlite3','..\\state.sqlite3','response.txt','bad.log\r\nInjected: true'):
            with self.subTest(source=source), self.assertRaises(RunnerError):
                self.logs.page('first',source)
        with self.assertRaises(RunnerError):
            self.logs.page('unknown','agent.log')
        for kwargs in ({'offset':-1},{'limit':0},{'limit':128001}):
            with self.assertRaises(RunnerError):
                self.logs.page('first',**kwargs)
        original = self.state/'secret.txt'
        original.write_text('not log data')
        os.link(original,self.folder/'linked.log')
        with self.assertRaises(RunnerError):
            self.logs.page('first','linked.log')
        self.assertNotIn('linked.log',[s['name'] for s in self.logs.sources(self.job)])

    def test_old_jobs_do_not_get_invented_history(self):
        with self.store.connect() as db:
            db.execute('DELETE FROM job_events')
        page = self.logs.page('first','runner.log')
        self.assertEqual(len(page['events']),1)
        self.assertTrue(page['events'][0]['legacy'])
        self.assertIn('"legacy": true',page['content'])

    def test_existing_jobs_database_is_upgraded_without_losing_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            with sqlite3.connect(state/'state.sqlite3') as db:
                db.execute('CREATE TABLE jobs (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
                db.execute('INSERT INTO jobs VALUES (?,?)',('first',json.dumps(self.job)))
            db.close()
            upgraded = Store(state)
            self.assertEqual(upgraded.get('first')['module'],'orders')
            self.assertEqual(upgraded.events('first'),[])
            upgraded.put({**self.job,'state':'completed'})
            self.assertEqual(upgraded.events('first')[0]['state'],'completed')


if __name__=='__main__':
    unittest.main()
