"""Daily progress and cosmetic-only rewards, persisted in the existing snapshot."""
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
SHOP = {
    'profile-lavender': {'name': '라벤더 프로필', 'price': 80, 'kind': 'profile'},
    'theme-ocean': {'name': '바다 배경', 'price': 120, 'kind': 'theme'},
    'theme-forest': {'name': '숲 배경', 'price': 120, 'kind': 'theme'},
    'card-gold': {'name': '황금 카드', 'price': 180, 'kind': 'card'},
    'name-star': {'name': '별 닉네임 장식', 'price': 80, 'kind': 'name'},
    'title-detective': {'name': '단어 탐정', 'price': 200, 'kind': 'title'},
}


def today():
    return datetime.now(KST).date().isoformat()


def week(day):
    value = datetime.fromisoformat(day).date()
    return (value - timedelta(days=value.weekday())).isoformat()


def profile(session):
    return session.setdefault('profile', {'coins': 0, 'rewards': {}, 'owned': [], 'equipped': {}})


def reward(session, key, coins=0, item=None):
    account = profile(session)
    if key in account['rewards']:
        return False
    account['rewards'][key] = coins
    account['coins'] += coins
    if item and item not in account['owned']:
        account['owned'].append(item)
    return True


def record(session):
    day = session['day']
    row = session.setdefault('records', {}).setdefault(day, {'won': False, 'finished': False,
        'attempts': 0, 'shared': [], 'received': [], 'hints': 0})
    row.update(won=session['state']['won'], finished=session['state']['finished'],
               attempts=len(session['history']))
    # Monetary rewards and delayed prize settlement are owned by economy.Market.
    count = len(session['records'])
    streak = stats(session)['streak']
    for length in (3, 7):
        if streak >= length:
            reward(session, f'streak:{length}', item=f'{length}일 연속 탐정')
    if count >= 30:
        reward(session, 'total:30', item='30일 탐정')
    return row


def stats(session):
    records = session.get('records', {})
    day = datetime.fromisoformat(today()).date()
    if day.isoformat() not in records:
        day -= timedelta(days=1)
    streak = 0
    while day.isoformat() in records:
        streak += 1
        day -= timedelta(days=1)
    return {'streak': streak, 'totalDays': len(records),
            'wins': sum(r['won'] for r in records.values()),
            'sharedCount': sum(len({c['word'] for c in r['shared']}) for r in records.values()),
            'weekWins': sum(r['won'] for d, r in records.items() if week(d) == week(today()))}


def view(session):
    return {**profile(session), **stats(session), 'records': session.get('records', {}),
            'shop': SHOP, 'registered': bool(session.get('account'))}


def purchase(session, item):
    if not session.get('account'):
        raise ValueError('계정 연동 후 꾸미기를 구매할 수 있습니다.')
    account = profile(session)
    if item in account['owned'] and item not in SHOP:
        account['equipped']['title'] = item
        return
    if item not in SHOP:
        raise ValueError('존재하지 않는 꾸미기 상품입니다.')
    product = SHOP[item]
    if item not in account['owned']:
        if account['coins'] < product['price']:
            raise ValueError('코인이 부족합니다.')
        account['coins'] -= product['price']
        account['owned'].append(item)
    account['equipped'][product['kind']] = item


def public_name(session):
    name = session.get('name') or f"플레이어 {session.get('number', 0)}"
    equipped = profile(session)['equipped']
    if equipped.get('name'):
        name = '★ ' + name
    title = equipped.get('title')
    return f"{name} · {SHOP.get(title, {}).get('name', title)}" if title else name


def room_view(room, sessions, token):
    day = today()
    members = [sessions[t] for t in room['members']]
    current = [s for s in members if day in s.get('records', {})]
    wins = sum(r['won'] for s in members for d, r in s.get('records', {}).items() if week(d) == week(day))
    sharers = sum(any(r['shared'] for d, r in s.get('records', {}).items() if week(d) == week(day)) for s in members)
    missions = [
        {'name': '이번 주 팀 정답 15회', 'value': wins, 'target': 15},
        {'name': '오늘 4명 함께 참여', 'value': len(current), 'target': 4},
        {'name': '팀원 전원 주간 단서 공유 (최소 2명)', 'value': sharers, 'target': max(2, len(members))},
    ]
    # Cooperative missions retain cosmetic rewards, not the retired coin bonus.
    for i, mission in enumerate(missions):
        mission['complete'] = mission['value'] >= mission['target']
        if mission['complete']:
            for s in members:
                reward(s, f'mission:{week(day)}:{i}', item='협동 탐정')
    ranking = []
    for s in members:
        rows = [r for d, r in s.get('records', {}).items() if week(d) == week(day)]
        ranking.append({'name': public_name(s),
            'points': sum(100 + (5-r['attempts'])*10-r['hints']*5 for r in rows if r['won']),
            **stats(s)})
    ranking.sort(key=lambda r: -r['points'])
    shared = [{k: c[k] for k in ('name', 'word', 'score')} for c in room.get('shared', []) if c['day'] == day]
    for member in room['members']:
        s = sessions[member]
        for card in s.get('records', {}).get(day, {}).get('shared', []):
            if card['room'] == sessions[token].get('room'):
                entry = {'name': public_name(s), 'word': card['word'], 'score': card['score']}
                if entry not in shared:
                    shared.append(entry)
                if member != token and day in sessions[token].get('records', {}):
                    received = sessions[token]['records'][day]['received']
                    if card['word'] not in received:
                        received.append(card['word'])
    return {'sharedCards': shared, 'weeklyRanking': ranking, 'missions': missions}
