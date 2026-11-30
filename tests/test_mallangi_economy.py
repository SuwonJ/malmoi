import copy
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / 'games/mallangi'
sys.path.insert(0, str(ROOT))
from economy import Market, KST, deadline
import storage

NOW = datetime(2026, 12, 1, 12, tzinfo=KST).timestamp()
DAY = '2026-12-01'


def player(name, guest=False):
    s = {'day': DAY, 'name': name, 'room': 'ROOM', 'history': [],
         'state': {'finished': False, 'won': False, 'cards': [
             {'word': name + str(i), 'score': .8-i*.2} for i in range(3)]},
         'records': {DAY: {'shared': [], 'hints': 0}},
         'profile': {'coins': 100, 'owned': [], 'equipped': {}, 'rewards': {}}}
    if not guest: s['account'] = {'username': name}
    return s


class EconomyTests(unittest.TestCase):
    def setUp(self):
        self.sessions = {'a': player('가'), 'b': player('나'), 'c': player('다')}
        self.m = Market(pool=lambda s: s['state']['cards'] + [{'word': '추가', 'score': .3}])
        self.m.tick(self.sessions, NOW)
        for t,s in self.sessions.items(): self.m.sync(t,s,NOW)

    def offer(self, a='a', b='b', coins=10):
        sa,sb=self.sessions[a],self.sessions[b]
        self.m.act('offer',a,self.sessions,{'player':sb['playerId'], 'give':sa['economyDays'][DAY]['cards'][0]['id'],
                   'want':sb['economyDays'][DAY]['cards'][0]['id'],'coins':coins},NOW)
        return list(self.m.data['offers'])[-1]

    def test_exchange_atomic_ownership_coins_and_privacy(self):
        offer=self.offer()
        self.assertEqual(self.m.available('a',self.sessions['a']),90)
        public=json.dumps(self.m.room_view('b',self.sessions),ensure_ascii=False)
        self.assertNotIn('가0',public); self.assertNotIn('score',public)
        self.m.act('accept','b',self.sessions,{'offer':offer},NOW+1)
        self.assertEqual(self.sessions['a']['profile']['coins'],90)
        self.assertEqual(self.sessions['b']['profile']['coins'],110)
        self.assertIn('나0',[c['word'] for c in self.sessions['a']['economyDays'][DAY]['cards']])
        self.assertEqual(self.sessions['a']['economyDays'][DAY]['trades'],1)
        before=copy.deepcopy(self.sessions)
        with self.assertRaises(ValueError): self.m.act('accept','b',self.sessions,{'offer':offer},NOW+2)
        self.assertEqual(before,self.sessions)

    def test_lock_reject_cancel_expire(self):
        o=self.offer()
        with self.assertRaises(ValueError): self.offer(a='a',b='c')
        self.m.act('reject','b',self.sessions,{'offer':o},NOW+1)
        self.assertEqual(self.m.reserved('a'),0)
        o=self.offer(); self.m.act('cancel','a',self.sessions,{'offer':o},NOW+1)
        o=self.offer(); self.m.tick(self.sessions,NOW+600)
        self.assertEqual(self.m.data['offers'][o]['status'],'expired')
        self.assertEqual(self.m.reserved('a'),0)

    def test_end_room_day_cancel(self):
        o=self.offer(); self.sessions['b']['state']['finished']=True
        self.m.tick(self.sessions,NOW+1)
        self.assertEqual(self.m.data['offers'][o]['status'],'cancelled')
        self.sessions['b']['state']['finished']=False
        o=self.offer(); self.sessions['a']['room']=None
        self.m.tick(self.sessions,NOW+1)
        self.assertEqual(self.m.reserved('a'),0)

    def test_duplicate_history_trade_limit(self):
        self.sessions['a']['economyDays'][DAY]['seen'].append('나0')
        with self.assertRaises(ValueError): self.offer()
        self.sessions['a']['economyDays'][DAY]['seen'].remove('나0')
        self.sessions['b']['economyDays'][DAY]['trades']=2
        with self.assertRaises(ValueError): self.offer()

    def test_purchase_once_and_insufficient_funds_rollback(self):
        self.m.act('buy','a',self.sessions,{},NOW)
        own=self.sessions['a']['economyDays'][DAY]
        self.assertEqual(len(own['cards']),4); self.assertEqual(len(set(own['seen'])),4)
        self.assertEqual(self.sessions['a']['profile']['coins'],70)
        with self.assertRaises(ValueError): self.m.act('buy','a',self.sessions,{},NOW)
        self.sessions['b']['profile']['coins']=5
        before=copy.deepcopy(self.sessions)
        with self.assertRaises(ValueError): self.m.act('buy','b',self.sessions,{},NOW)
        self.assertEqual(before,self.sessions)

    def test_reserved_balance_cannot_be_spent(self):
        self.sessions['a']['profile']['coins']=35
        self.offer(coins=10)
        with self.assertRaises(ValueError): self.m.act('buy','a',self.sessions,{},NOW)

    def test_guest_rewards_link_and_cutoff(self):
        g=player('게스트',True); g['profile']['coins']=0
        self.sessions['g']=g; self.m.sync('g',g,NOW)
        g['history']=[{'word':'유효'}]; g['records'][DAY]['shared']=[{'word':'공유'}]
        g['state'].update(won=True,finished=True)
        self.m.sync('g',g,NOW)
        self.assertEqual(g['profile']['coins'],0)
        self.assertEqual(len(self.m.data['days'][DAY]['winners']),0)
        with self.assertRaises(ValueError): self.m.act('buy','g',self.sessions,{},NOW)
        g=self.sessions['g']; g['account']={'username':'guest'}
        self.m.sync('g',g,deadline(DAY)-1); self.m.sync('g',g,deadline(DAY)-1)
        self.assertEqual(g['profile']['coins'],30)
        self.m.tick(self.sessions,deadline(DAY))
        self.assertEqual(g['profile']['coins'],10030)
        late=player('늦음',True); late['state']['won']=True; self.sessions['late']=late
        late['account']={'username':'late'}; self.m.sync('late',late,deadline(DAY))
        self.assertNotIn('late',self.m.data['days'][DAY]['winners'])

    def test_settlement_three_and_retry_and_carry(self):
        for t,s in self.sessions.items(): s['state']['won']=True; self.m.sync(t,s,NOW)
        self.m.tick(self.sessions,deadline(DAY))
        self.assertEqual(self.m.data['days'][DAY]['payout'],3333)
        self.assertEqual(self.m.data['days']['2026-12-02']['pool'],10001)
        before=copy.deepcopy(self.sessions)
        restored=Market(copy.deepcopy(self.m.data))
        restored.tick(self.sessions,deadline(DAY)+100)
        self.assertEqual(before,self.sessions)
        restored.tick(self.sessions,deadline('2026-12-02'))
        self.assertEqual(restored.data['days']['2026-12-03']['pool'],20001)

    def test_unauthorized_trade_and_malformed_amount(self):
        o=self.offer()
        with self.assertRaises(ValueError): self.m.act('accept','c',self.sessions,{'offer':o},NOW)
        with self.assertRaises(ValueError): self.offer(coins=True)
        with self.assertRaises(ValueError): self.offer(coins=21)

    def test_snapshot_sqlite_failure_preserves_committed_market(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'state.sqlite3'
            storage.save(path,None,{}, {}, self.m.data)
            with closing(sqlite3.connect(path)) as db:
                original=db.execute('SELECT payload FROM snapshot').fetchone()[0]
            changed=copy.deepcopy(self.m.data); changed['offers']['test']={'status':'accepted'}
            with patch.object(storage.os,'chmod',side_effect=OSError('disk unavailable')):
                with self.assertRaises(OSError): storage.save(path,None,{}, {}, changed)
            with closing(sqlite3.connect(path)) as db: self.assertEqual(db.execute('SELECT payload FROM snapshot').fetchone()[0],original)
            loaded=storage.load(path,None,100,10,6,with_market=True)
            self.assertEqual(loaded[2],self.m.data)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TRIGGER simulate_disk_error BEFORE INSERT ON snapshot BEGIN SELECT RAISE(ABORT, 'test write failure'); END")
            with self.assertRaises(sqlite3.Error): storage.save(path,None,{}, {}, changed)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute('SELECT payload FROM snapshot').fetchone()[0],original)


if __name__=='__main__': unittest.main()
