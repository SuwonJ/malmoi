"""HTTP contract tests with a deterministic engine; native engine tested separately."""
import copy
import ctypes
import importlib.util
import json
import sqlite3
from contextlib import closing
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1] / 'games/mallangi'
sys.path.insert(0, str(ROOT))


class Function:
    def __init__(self, fn): self.fn = fn
    def __call__(self, *args): return self.fn(*args)


class Engine:
    def __init__(self):
        self.games = {}
        self.next = 0
        for name in ('create', 'destroy', 'request', 'join', 'saved_answer', 'restore',
                     'saved_sense_id', 'saved_has_sense', 'restore_sense'):
            setattr(self, 'mallangi_' + name, Function(getattr(self, name)))
        self.daily_answer_kst = Function(lambda _: b'yesterday')
    def create(self):
        self.next += 1
        self.games[self.next] = {}
        return self.next
    def destroy(self, h): self.games.pop(h, None)
    def saved_answer(self, h): return b'answer'
    def saved_sense_id(self, h): return 1
    def saved_has_sense(self, h): return 1
    def restore(self, *args): return 1
    def restore_sense(self, h, answer, has_sense, sense, words, scores, count):
        self.request(h, None)
        self.games[h]['cards'] = [{'word': words[i].decode(), 'score': float(scores[i])} for i in range(count)]
        return 1
    def join(self, h, template): return self.request(h, None)
    def request(self, h, word):
        if word is None:
            self.games[h] = {'status': 'started', 'remaining': 5, 'finished': False,
                'won': False, 'score': 0, 'cards': [{'word': f'card{i}', 'score': .75-i*.25} for i in range(3)], 'used': []}
        g = self.games[h]
        if word:
            word = word.decode()
            if g['finished']: g['status'] = 'finished'
            elif word in g['used']: g['status'] = 'duplicate'
            elif word == 'unknown': g['status'] = 'unknown'
            elif word == 'answer':
                g.update(status='correct', finished=True, won=True, answer='answer')
            else:
                g['used'].append(word)
                g.update(status='wrong', score=.5, remaining=g['remaining']-1)
                if not g['remaining']: g.update(finished=True, answer='answer')
        return json.dumps({k:v for k,v in g.items() if k != 'used'}).encode()


class SocialHTTPTests(unittest.TestCase):
    def test_extra_card_snapshot_and_fail_closed(self):
        a=self.start()
        self.call('/api/register',a,username='walletuser',password='long-secret-password')
        self.server.market.pool=lambda s:s['state']['cards']+[{'word':'extra','score':.25}]
        self.server.sessions[a]['profile']['coins']=100
        code,result=self.call('/api/cards/buy',a)
        self.assertEqual(code,200)
        self.assertEqual(len(result['cards']),4)
        self.assertEqual(result['profile']['coins'],70)
        restored,rooms,market=self.server.storage.load(self.server.STATE_FILE,self.engine,float('inf'),64,6,with_market=True)
        self.assertEqual(len(restored[a]['state']['cards']),3)  # C seed cards never mutated.
        self.assertEqual(len(restored[a]['economyDays'][restored[a]['day']]['cards']),4)
        self.assertEqual(restored[a]['profile']['coins'],70)
        with closing(sqlite3.connect(self.server.STATE_FILE)) as db:
            before=db.execute('SELECT payload FROM snapshot').fetchone()[0]
        with patch.object(self.server.storage,'save',side_effect=sqlite3.OperationalError('disk full')):
            self.assertEqual(self.call('/api/guess',a,word='wrong')[0],503)
        self.assertEqual(self.call('/api/state',a)[0],503)
        with closing(sqlite3.connect(self.server.STATE_FILE)) as db:
            self.assertEqual(db.execute('SELECT payload FROM snapshot').fetchone()[0],before)

    def test_midnight_submission_not_applied_to_new_day(self):
        from economy import deadline
        a=self.start(); old=self.server.sessions[a]['day']
        with patch.object(self.server.time,'time',return_value=deadline(old)):
            self.assertEqual(self.call('/api/guess',a,word='answer')[0],409)
            _,state=self.call('/api/state',a)
            self.assertEqual(state['history'],[])
            self.assertFalse(state['won'])

    def setUp(self):
        self.engine = Engine()
        spec = importlib.util.spec_from_file_location('mallangi_social_server_test', ROOT/'server.py')
        self.server = importlib.util.module_from_spec(spec)
        with patch.object(ctypes, 'CDLL', return_value=self.engine): spec.loader.exec_module(self.server)
        self.server.market.pool = lambda session: session['state']['cards']
        self.tmp = tempfile.TemporaryDirectory()
        self.server.STATE_FILE = Path(self.tmp.name)/'state.sqlite3'
        self.server.RATE_LIMIT = 1000
        self.http = self.server.HTTPServer(('127.0.0.1', 0), self.server.Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.http.server_port}'
    def tearDown(self):
        self.http.shutdown(); self.http.server_close(); self.thread.join(); self.tmp.cleanup()
    def call(self, path, token='', **data):
        request = Request(self.url+path, json.dumps(data).encode(),
            {'Content-Type':'application/json', 'X-Mallangi-Session':token})
        try:
            with urlopen(request, timeout=5) as response: return response.status, json.load(response)
        except HTTPError as e:
            with e: return e.code, json.load(e)
    def start(self):
        code, state = self.call('/api/start')
        self.assertEqual(code, 200)
        return state['sessionId']
    def test_daily_attempts_room_share_and_rewards(self):
        a,b = self.start(),self.start()
        self.assertEqual(self.call('/api/register',a,username='rewarduser',password='long-secret-password')[0],200)
        _, first = self.call('/api/guess', a, word='wrong')
        _, resumed = self.call('/api/start', a)
        self.assertEqual(resumed['remaining'], 4)
        self.assertEqual(resumed['profile']['coins'], 20)
        _, created = self.call('/api/rooms/create', a)
        room = created['roomCode']
        self.assertEqual(created['history'], first['history'])
        self.call('/api/rooms/join', b, code=room)
        _, shared = self.call('/api/cards/share', a, index=0)
        self.assertEqual(shared['profile']['coins'], 30)
        _, shared = self.call('/api/cards/share', a, index=0)
        self.assertEqual(shared['profile']['coins'], 30)
        _, status = self.call('/api/rooms/status', b)
        self.assertEqual(len(status['sharedCards']), 1)
        self.assertNotIn('sessionId', status['players'][0])
        _, win = self.call('/api/guess', a, word='answer')
        self.assertNotIn('answer', win)
        self.assertEqual(win['profile']['coins'], 30)
        self.assertTrue(win['economy']['eligible'])
        self.call('/api/guess', a, word='answer')
        self.assertEqual(self.call('/api/shop',a,item='theme-ocean')[0],400)
        self.server.sessions[a]['profile']['coins']=150  # Fixture opening balance.
        _, shop = self.call('/api/shop', a, item='theme-ocean')
        self.assertEqual(shop['profile']['coins'], 30)
        _, shop = self.call('/api/shop', a, item='theme-ocean')
        self.assertEqual(shop['profile']['coins'], 30)
        _, leave = self.call('/api/rooms/leave', a)
        self.assertTrue(leave['finished'])
        self.assertEqual(len(leave['history']), 2)
    def test_unknown_duplicate_capacity_and_auth(self):
        a = self.start()
        _, state = self.call('/api/guess', a, word='unknown')
        self.assertEqual(state['remaining'], 5)
        self.call('/api/guess', a, word='wrong')
        _, state = self.call('/api/guess', a, word='wrong')
        self.assertEqual(state['remaining'], 4)
        self.assertEqual(self.call('/api/cards/share', a, index=0)[0],400)
        _, room = self.call('/api/rooms/create', a)
        for _ in range(5):
            self.assertEqual(self.call('/api/rooms/join', self.start(), code=room['roomCode'])[0],200)
        self.assertEqual(self.call('/api/rooms/join', self.start(), code=room['roomCode'])[0],409)
        code, registered = self.call('/api/register', a, username='tester', password='long-secret-password')
        self.assertEqual(code,200)
        self.assertTrue(registered['profile']['registered'])
        self.assertNotIn('account', registered)
        self.assertEqual(self.call('/api/login', username='tester',password='wrong-password')[0],400)
        _, logged = self.call('/api/login', username='tester',password='long-secret-password')
        self.assertEqual(logged['sessionId'], a)
    def test_day_rollover_and_snapshot_roundtrip(self):
        a = self.start()
        self.call('/api/guess', a, word='wrong')
        old = self.server.sessions[a]['day']
        from economy import deadline
        with patch.object(self.server.time, 'time', return_value=deadline(old)+1):
            _, state = self.call('/api/state', a)
            self.assertEqual(state['remaining'],5)
            self.assertEqual(state['history'],[])
            self.assertIn(old, state['profile']['records'])
            self.assertEqual(state['profile']['coins'],0)
            _, same = self.call('/api/start',a)
            self.assertEqual(same['profile']['coins'],0)
        restored, rooms = self.server.storage.load(self.server.STATE_FILE,self.engine,float('inf'),64,6)
        self.assertEqual(restored[a]['records'],self.server.sessions[a]['records'])
        self.assertEqual(restored[a]['profile'],self.server.sessions[a]['profile'])
    def test_cooperation_rewards_once_and_invite_cosmetic(self):
        people = [self.start() for _ in range(4)]
        a = people[0]
        _, created = self.call('/api/rooms/create',a)
        for b in people[1:]: self.call('/api/rooms/join', b, code=created['roomCode'])
        for b in people: self.call('/api/cards/share',b,index=0)
        self.call('/api/rooms/status',a)
        self.call('/api/rooms/status',a)
        _, state = self.call('/api/state',a)
        self.assertEqual(state['profile']['coins'],0)
        self.assertIn('협동 탐정',state['profile']['owned'])
        self.call('/api/guess', people[1],word='answer')
        _, state = self.call('/api/state',a)
        self.assertIn('친구 초대자',state['profile']['owned'])
        self.assertEqual(state['remaining'],5)


if __name__ == '__main__': unittest.main()
