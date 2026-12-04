"""Gateway regressions: isolated assets, fixed destinations, live cache invalidation."""
import io
import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from flask import Flask
import meeting_poll as poll


class Remote(io.BytesIO):
    status = 200
    headers = {"Content-Type": "application/json; charset=utf-8"}


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config["TESTING"] = True
        poll.register_meeting_poll(self.app)
        self.calls = []

    def send(self, req, timeout):
        self.calls.append(req)
        return Remote(json.dumps({"question": 1, "generation": 1, "open": True}).encode())

    def test_assets_are_same_origin_and_g_is_one_submission(self):
        with self.app.test_client() as c:
            page = c.get('/meeting-poll/').text
            self.assertIn('/meeting-poll/phone.js', page)
            js = c.get('/meeting-poll/phone.js').text
            self.assertIn("'/meeting-poll/api/vote'", js)
            self.assertIn("$('other-box').hidden=!show", js)
            self.assertIn("choices:[...choices],other:", js)
            self.assertEqual(len(c.get('/meeting-poll/questions.json').json), 8)
            self.assertEqual(c.get('/meeting-poll/not-an-asset').status_code, 404)
            self.assertIn('id="thanks-page" hidden', page)
            self.assertIn('感谢您的参与！', page)
            self.assertIn('if(result.ok!==true)', js)
            self.assertIn('submitWithRetry(request)', js)

    @patch('meeting_poll.build_opener')
    def test_fixed_paths_auth_and_invalidation(self, opener):
        opener.return_value.open.side_effect = self.send
        with self.app.test_client() as c:
            self.assertEqual(c.get('/meeting-poll/api/state?session=test&url=https://bad.example').status_code, 200)
            c.get('/meeting-poll/api/state?session=test')
            self.assertEqual(len(self.calls), 1)
            self.assertEqual(self.calls[0].full_url, poll.UPSTREAM+'/api/state?session=test')
            payload = {"session":"test", "participant":"gateway-test-device", "question":1,
                       "generation":1, "choices":["B","G"], "other":"补充文字"}
            c.post('/meeting-poll/api/vote', json=payload, headers={"Cookie":"private-cookie"})
            self.assertEqual(json.loads(self.calls[-1].data), payload)
            self.assertNotIn('Cookie', self.calls[-1].headers)
            c.get('/meeting-poll/api/state?session=test')
            # Voting changes results, not the active question; keep the shared
            # status cache even during the submission burst.
            self.assertEqual(len(self.calls), 2)
            c.post('/meeting-poll/api/control', json={"action":"export","session":"test"},
                   headers={"Authorization":"Bearer host-test-only"})
            self.assertEqual(self.calls[-1].headers['Authorization'], 'Bearer host-test-only')
            self.assertEqual(c.get('/meeting-poll/api/control').status_code, 405)
            self.assertEqual(c.post('/meeting-poll/api/state', json={}).status_code, 405)
            self.assertEqual(c.get('/meeting-poll/api/results?q=999').status_code, 400)
            self.assertEqual(c.get('/meeting-poll/api/admin').status_code, 404)
            c.get('/meeting-poll/api/state?session=test')
            self.assertEqual(len(self.calls), 4)

    @patch('meeting_poll.build_opener')
    def test_80_readers_share_upstream_poll(self, opener):
        def slow(req, timeout):
            time.sleep(0.03)
            return self.send(req, timeout)
        opener.return_value.open.side_effect = slow
        def get(_):
            with self.app.test_client() as c:
                return c.get('/meeting-poll/api/snapshot?session=test').status_code
        with ThreadPoolExecutor(max_workers=80) as pool:
            self.assertEqual(list(pool.map(get, range(80))), [200]*80)
        self.assertEqual(len(self.calls), 1)

    @patch('meeting_poll.build_opener')
    def test_failures_are_not_success(self, opener):
        with self.app.test_client() as c:
            opener.return_value.open.side_effect = URLError('offline')
            self.assertEqual(c.get('/meeting-poll/api/snapshot').status_code, 502)
            opener.return_value.open.side_effect = HTTPError('fixed',401,'unauthorized',
                 {'Content-Type':'application/json'},io.BytesIO(b'{"error":"unauthorized"}'))
            self.assertEqual(c.post('/meeting-poll/api/control',json={}).status_code,401)

    @patch('meeting_poll.build_opener')
    def test_80_submissions_retry_without_loss_and_with_bounded_inflight(self, opener):
        lock=threading.Lock();active=0;peak=0;accepted={};busy=0
        def submit(req, timeout):
            nonlocal active,peak
            with lock:
                active+=1;peak=max(peak,active)
            try:
                time.sleep(.025)
                ballot=json.loads(req.data)
                with lock:accepted[ballot['participant']]=ballot
                return Remote(b'{"ok":true}')
            finally:
                with lock:active-=1
        opener.return_value.open.side_effect=submit
        def send(i):
            nonlocal busy
            payload={'session':'test','participant':f'capacity-local-{i:04d}',
                     'question':1,'generation':1,'choices':['A','G'],'other':'中文补充'+str(i)}
            # Repeat the same immutable ballot, like the phone retry path.
            for _ in range(120):
                with self.app.test_client() as c:
                    response=c.post('/meeting-poll/api/vote',json=payload,
                                    environ_base={'REMOTE_ADDR':'10.1.1.1'})
                if response.status_code==200:return
                self.assertEqual(response.status_code,503)
                self.assertEqual(response.headers['Retry-After'],'1')
                with lock:busy+=1
                time.sleep(.02+(i%7)*.001)
            raise AssertionError('Ballot retry budget exceeded')
        with ThreadPoolExecutor(max_workers=80) as pool:list(pool.map(send,range(80)))
        self.assertEqual(len(accepted),80)
        self.assertLessEqual(peak,poll.MAX_VOTE_INFLIGHT)
        self.assertGreater(busy,0)
        self.assertTrue(all(row['other'].startswith('中文补充') for row in accepted.values()))

    @patch('meeting_poll.build_opener')
    def test_control_remains_available_when_vote_slots_are_full(self, opener):
        started=threading.Semaphore(0);release=threading.Event()
        def remote(req,timeout):
            if req.full_url.endswith('/api/vote'):
                started.release();release.wait(3)
            return Remote(b'{"ok":true}')
        opener.return_value.open.side_effect=remote
        def submit(_):
            with self.app.test_client() as c:return c.post('/meeting-poll/api/vote',json={}).status_code
        with ThreadPoolExecutor(max_workers=poll.MAX_VOTE_INFLIGHT) as pool:
            futures=[pool.submit(submit,i) for i in range(poll.MAX_VOTE_INFLIGHT)]
            try:
                for _ in range(poll.MAX_VOTE_INFLIGHT):self.assertTrue(started.acquire(timeout=2))
                with self.app.test_client() as c:
                    self.assertEqual(c.post('/meeting-poll/api/vote',json={}).status_code,503)
                    self.assertEqual(c.post('/meeting-poll/api/control',json={}).status_code,200)
                    self.assertEqual(c.get('/meeting-poll/api/state').status_code,200)
            finally:release.set()
            self.assertEqual([f.result() for f in futures],[200]*poll.MAX_VOTE_INFLIGHT)


if __name__ == '__main__':
    unittest.main()
