"""MALANGI economy. Persist this state and all sessions in ONE SQLite snapshot.

Only the serial HTTP server may mutate this object. Never expose session tokens,
unowned card words or the current answer in trade/public views.
"""
import copy
import secrets
import time
import unicodedata
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def day_at(now):
    return datetime.fromtimestamp(now, KST).date().isoformat()


def deadline(day):
    return (datetime.fromisoformat(day).replace(tzinfo=KST) + timedelta(days=1)).timestamp()


def key(word):
    return unicodedata.normalize('NFC', word).replace('-', '').replace('^', '')


def wallet(session):
    return session.setdefault('profile', {'coins': 0, 'rewards': {}, 'owned': [], 'equipped': {}})


def credit(session, event, amount, label, now):
    p = wallet(session)
    ledger = p.setdefault('ledger', [])
    if any(row['id'] == event for row in ledger):
        return False
    if p['coins'] + amount < 0:
        raise ValueError('코인이 부족합니다.')
    p['coins'] += amount
    ledger.append({'id': event, 'amount': amount, 'label': label, 'time': now, 'balance': p['coins']})
    return True


class Market:
    def __init__(self, data=None, pool=None):
        self.data = data or {'days': {}, 'offers': {}, 'metrics': {}}
        self.pool = pool

    def metric(self, day, field):
        row = self.data['metrics'].setdefault(day, {})
        row[field] = row.get(field, 0) + 1

    def tick(self, sessions, now=None):
        now = time.time() if now is None else now
        today = day_at(now)
        changed = False
        if not self.data['days']:
            self.data['days'][today] = {'pool': 10000, 'winners': {}, 'settled': False}
            changed = True
        while max(self.data['days']) < today:
            previous = max(self.data['days'])
            row = self.data['days'][previous]
            winners = row['winners']
            if not row['settled']:
                amount = row['pool'] // len(winners) if winners else 0
                # Missing accounts are an integrity error, not discarded payouts.
                if any(token not in sessions for token in winners.values()):
                    raise ValueError('상금 지급 계정이 누락되었습니다.')
                for username, token in winners.items():
                    credit(sessions[token], 'prize:' + previous + ':' + username,
                           amount, previous + ' 정답 공동 상금', now)
                row.update(settled=True, payout=amount,
                           carry=row['pool'] - amount * len(winners), settledAt=now)
            following = (datetime.fromisoformat(previous).date() + timedelta(days=1)).isoformat()
            self.data['days'][following] = {'pool': 10000 + row['carry'], 'winners': {}, 'settled': False}
            changed = True
        for offer in self.data['offers'].values():
            if offer['status'] != 'pending':
                continue
            a, b = sessions.get(offer['from']), sessions.get(offer['to'])
            if now >= offer['expires'] or offer['day'] != today:
                offer['status'] = 'expired'
                changed = True
            elif (not a or not b or a.get('room') != offer['room'] or b.get('room') != offer['room']
                  or any(s.get('day') != today or s['state']['finished'] for s in (a, b))):
                offer['status'] = 'cancelled'
                changed = True
        return changed

    def sync(self, token, session, now=None):
        now = time.time() if now is None else now
        day = session['day']
        if day != day_at(now):
            return
        session.setdefault('playerId', secrets.token_urlsafe(12))
        p = wallet(session)
        if 'ledger' not in p:
            p['ledger'] = [{'id': 'opening', 'amount': p['coins'], 'label': '기존 잔액 보존', 'time': now, 'balance': p['coins']}]
        daily = session.setdefault('economyDays', {})
        if day not in daily:
            initial_cards = session.get('bge_cards') or session['state']['cards']
            candidates = initial_cards if session.get('bge_cards') or not self.pool else self.pool(session)
            scores = sorted((c['score'] for c in candidates), reverse=True)
            bands = [scores[len(scores)//3], scores[2*len(scores)//3]] if scores else [1, 0]
            cards = []
            for card in initial_cards:
                cards.append(self.card(card, bands))
            daily[day] = {'cards': cards, 'seen': [key(c['word']) for c in cards],
                          'trades': 0, 'bought': False, 'bands': bands}
            self.metric(day, 'players')
        if session.get('account'):
            if session['history']:
                credit(session, 'participation:' + day, 20, '첫 유효 제출', now)
            if session.get('records', {}).get(day, {}).get('shared'):
                credit(session, 'sharing:' + day, 10, '첫 카드 공유', now)
            if session['state']['won']:
                row = self.data['days'][day]
                if not row['settled']:
                    row['winners'].setdefault(session['account']['username'], token)

    @staticmethod
    def card(card, bands):
        score = card['score']
        return {'id': secrets.token_urlsafe(12), 'word': card['word'], 'score': score,
                'band': '높음' if score >= bands[0] else '중간' if score >= bands[1] else '낮음'}

    def pending(self):
        return [o for o in self.data['offers'].values() if o['status'] == 'pending']

    def locked(self, card_id, except_id=None):
        return any(o['give'] == card_id and o['id'] != except_id for o in self.pending())

    def reserved(self, token, except_id=None):
        return sum(o['coins'] for o in self.pending() if o['from'] == token and o['id'] != except_id)

    def available(self, token, session, except_id=None):
        return wallet(session)['coins'] - self.reserved(token, except_id)

    def view(self, token, sessions, now=None):
        now = time.time() if now is None else now
        session = sessions[token]
        day = day_at(now)
        row = self.data['days'][day]
        own = session.get('economyDays', {}).get(day, {})
        cards = [{**c, 'locked': self.locked(c['id'])} for c in own.get('cards', [])]
        previous = (datetime.fromisoformat(day).date() - timedelta(days=1)).isoformat()
        old = self.data['days'].get(previous)
        return {'cards': cards, 'registered': bool(session.get('account')),
                'available': self.available(token, session) if session.get('account') else 0,
                'reserved': self.reserved(token), 'trades': own.get('trades', 0), 'bought': own.get('bought', False),
                'pool': row['pool'], 'winnerCount': len(row['winners']), 'closesAt': deadline(day),
                'eligible': session.get('account', {}).get('username') in row['winners'],
                'yesterday': {'day': previous, 'pool': old['pool'], 'winnerCount': len(old['winners']),
                              'payout': old.get('payout', 0), 'carry': old.get('carry', 0)} if old else None}

    def room_view(self, token, sessions):
        current = sessions[token]
        day, room = current['day'], current.get('room')
        members = []
        for t, s in sessions.items():
            if t == token or not room or s.get('room') != room or s.get('day') != day:
                continue
            cards = s.get('economyDays', {}).get(day, {}).get('cards', [])
            members.append({'id': s.get('playerId'), 'name': s.get('name') or '플레이어',
                            'canTrade': bool(s.get('account')) and not s['state']['finished'],
                            'cards': [{'id': c['id'], 'band': c['band'], 'locked': self.locked(c['id'])} for c in cards]})
        offers = []
        for o in self.data['offers'].values():
            if token not in (o['from'], o['to']) or o['day'] != day:
                continue
            # Exact words/scores and bearer session tokens must not leak.
            other = sessions[o['to'] if o['from'] == token else o['from']]
            offers.append({k: o[k] for k in ('id', 'status', 'giveBand', 'wantBand', 'coins', 'expires')}
                          | {'incoming': o['to'] == token, 'name': other.get('name') or '플레이어'})
        return {'tradeMembers': members, 'tradeOffers': offers}

    def act(self, action, token, sessions, data, now=None):
        """Rollback logical mutations on validation/engine failure, before disk commit."""
        before = copy.deepcopy(self.data)
        saved = copy.deepcopy(sessions)
        try:
            return self._act(action, token, sessions, data, time.time() if now is None else now)
        except Exception:
            self.data = before
            sessions.clear()
            sessions.update(saved)
            raise

    def _act(self, action, token, sessions, data, now):
        s = sessions[token]
        if not s.get('account'):
            raise ValueError('계정 연동 후 지갑과 카드 교환을 사용할 수 있습니다.')
        day = day_at(now)
        own = s['economyDays'][day]
        if action in ('cancel', 'reject'):
            offer = self.data['offers'].get(data.get('offer'))
            field = 'from' if action == 'cancel' else 'to'
            if not offer or offer[field] != token or offer['status'] != 'pending':
                raise ValueError('처리할 수 없는 교환 제안입니다.')
            offer['status'] = 'cancelled' if action == 'cancel' else 'rejected'
            return
        if s['state']['finished'] or s['day'] != day:
            raise ValueError('오늘의 추리가 종료되었습니다.')
        if action == 'buy':
            if own['bought']:
                raise ValueError('추가 카드는 하루 한 장만 구매할 수 있습니다.')
            if self.available(token, s) < 30:
                raise ValueError('사용 가능한 코인이 부족합니다. 잠긴 코인도 확인해주세요.')
            candidates = [c for c in self.pool(s) if key(c['word']) not in own['seen']]
            if not candidates:
                raise ValueError('중복되지 않는 추가 카드가 없습니다.')
            card = self.card(secrets.choice(candidates), own['bands'])
            credit(s, 'extra:' + day, -30, '추가 카드 구매', now)
            own['cards'].append(card)
            own['seen'].append(key(card['word']))
            own['bought'] = True
            s['records'][day]['hints'] += 1
            self.metric(day, 'extraPurchases')
            return
        if action == 'offer':
            target = next((t for t, other in sessions.items() if other.get('playerId') == data.get('player')), None)
            if not target or target == token:
                raise ValueError('교환 상대를 선택해주세요.')
            coins = data.get('coins', 0)
            if type(coins) is not int or not 0 <= coins <= 20:
                raise ValueError('제안자가 지급할 차액은 0~20코인입니다.')
            if len([o for o in self.pending() if o['from'] == token]) >= 2:
                raise ValueError('진행 중인 제안은 최대 2개입니다.')
            offer = {'id': secrets.token_urlsafe(12), 'from': token, 'to': target, 'day': day,
                     'room': s.get('room'), 'give': data.get('give'), 'want': data.get('want'),
                     'coins': coins, 'expires': min(now + 600, deadline(day)), 'status': 'pending'}
        elif action == 'accept':
            offer = self.data['offers'].get(data.get('offer'))
            if not offer or offer['to'] != token or offer['status'] != 'pending':
                raise ValueError('수락할 수 없는 제안입니다.')
        else:
            raise ValueError('지원하지 않는 거래입니다.')
        a, b = sessions[offer['from']], sessions[offer['to']]
        if (offer['day'] != day or offer['expires'] <= now or not offer['room']
            or any(x.get('room') != offer['room'] or x['day'] != day or x['state']['finished']
                   or not x.get('account') for x in (a, b))):
            raise ValueError('같은 날짜의 추리를 진행 중인 같은 방 계정끼리만 교환할 수 있습니다.')
        da, db = a['economyDays'][day], b['economyDays'][day]
        ca = next((c for c in da['cards'] if c['id'] == offer['give']), None)
        cb = next((c for c in db['cards'] if c['id'] == offer['want']), None)
        if not ca or not cb or self.locked(ca['id'], offer['id']) or self.locked(cb['id'], offer['id']):
            raise ValueError('카드가 다른 거래에 잠겼거나 소유권이 바뀌었습니다.')
        if da['trades'] >= 2 or db['trades'] >= 2:
            raise ValueError('플레이어당 하루 2회까지만 교환할 수 있습니다.')
        if key(cb['word']) in da['seen'] or key(ca['word']) in db['seen']:
            if action == 'accept':
                offer['status'] = 'cancelled'
                return
            raise ValueError('이미 보유했거나 본 카드는 다시 받을 수 없습니다.')
        if self.available(offer['from'], a, offer['id']) < offer['coins']:
            raise ValueError('제안자의 사용 가능한 코인이 부족합니다.')
        if action == 'offer':
            offer.update(giveBand=ca['band'], wantBand=cb['band'])
            self.data['offers'][offer['id']] = offer
            self.metric(day, 'offers')
            return
        da['cards'].remove(ca); db['cards'].remove(cb)
        da['cards'].append(cb); db['cards'].append(ca)
        da['seen'].append(key(cb['word'])); db['seen'].append(key(ca['word']))
        da['trades'] += 1; db['trades'] += 1
        credit(a, 'trade:' + offer['id'], -offer['coins'], '카드 교환 차액 지급', now)
        credit(b, 'trade:' + offer['id'], offer['coins'], '카드 교환 차액 수령', now)
        offer['status'] = 'accepted'
        # Conflicting requests for either transferred card can no longer succeed.
        for other in self.pending():
            if {other['give'], other['want']} & {ca['id'], cb['id']}:
                other['status'] = 'cancelled'
        self.metric(day, 'completedTrades')
