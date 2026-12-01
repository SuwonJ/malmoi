"""Local room prototype. All C calls remain serial."""
import ctypes
from functools import lru_cache
import http.client
import math
from collections import deque
import json
import os
import ipaddress
import secrets
import signal
import sqlite3
import string
import time
import hashlib
import hmac
import unicodedata
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import storage
import social
from dictionary_web import Dictionary, Result
from economy import Market, credit, key as word_key, day_at
from maldalmi_web import Maldalmi

ROOT = Path(__file__).resolve().parent
BIND_HOST = os.environ.get('MALLANGI_HOST', '127.0.0.1')
ipaddress.IPv4Address(BIND_HOST)
PORT = int(os.environ.get('PORT', '8000'))
if not 1 <= PORT <= 65535:
    raise ValueError('PORT must be between 1 and 65535')
ALLOWED_ORIGINS = {f'http://localhost:{PORT}', f'http://127.0.0.1:{PORT}'}
for value in os.environ.get('MALLANGI_ORIGINS', '').split(','):
    origin = value.strip()
    if not origin:
        continue
    parsed = urlsplit(origin)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname
            or parsed.path or parsed.query or parsed.fragment
            or parsed.username or parsed.password or '*' in origin):
        raise ValueError('MALLANGI_ORIGINS must contain exact http(s) origins without paths or wildcards')
    ALLOWED_ORIGINS.add(origin)
LIBRARY = Path(os.environ.get('MALLANGI_LIBRARY', str(ROOT.parents[1] / 'build/team/libmallangi_web.so'))).resolve()
os.environ.setdefault('MALMOI_NATIVE_INDEX', str(LIBRARY.parent / 'runtime/index'))
os.environ.setdefault('MALMOI_KIWI_MODEL', str(LIBRARY.parent / 'runtime/model/models/cong/base'))
engine = ctypes.CDLL(str(LIBRARY))
dictionary = None  # Bind on the first dictionary request, independently of game startup.
maldalmi = None
MALDALMI_PATHS = {'/api/maldalmi/start': 'start', '/api/maldalmi/state': 'state', '/api/maldalmi/submit': 'submit'}
DICTIONARY_PATHS = {'/api/dictionary/search': 'search', '/api/dictionary/similar': 'similar', '/api/dictionary/bridge': 'bridge'}
engine.mallangi_create.argtypes = []
engine.mallangi_create.restype = ctypes.c_void_p
engine.mallangi_destroy.argtypes = [ctypes.c_void_p]
engine.mallangi_destroy.restype = None
engine.mallangi_request.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
engine.mallangi_request.restype = ctypes.c_char_p
engine.mallangi_join.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
engine.mallangi_join.restype = ctypes.c_char_p
engine.mallangi_saved_answer.argtypes = [ctypes.c_void_p]
engine.mallangi_saved_answer.restype = ctypes.c_char_p
engine.mallangi_restore.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
    ctypes.POINTER(ctypes.c_char_p), ctypes.POINTER(ctypes.c_float), ctypes.c_int]
engine.mallangi_restore.restype = ctypes.c_int
engine.mallangi_saved_sense_id.argtypes=[ctypes.c_void_p]
engine.mallangi_saved_sense_id.restype=ctypes.c_int64
engine.mallangi_saved_has_sense.argtypes=[ctypes.c_void_p]
engine.mallangi_saved_has_sense.restype=ctypes.c_int
engine.mallangi_restore_sense.argtypes=[ctypes.c_void_p,ctypes.c_char_p,ctypes.c_int,ctypes.c_int64,ctypes.POINTER(ctypes.c_char_p),ctypes.POINTER(ctypes.c_float),ctypes.c_int]
engine.mallangi_restore_sense.restype=ctypes.c_int
STATE_FILE = Path(os.environ.get('MALLANGI_STATE', str(ROOT / 'mallangi-state.sqlite3')))
sessions = {}
rooms = {}
TTL = float('inf')  # Persistent guest identities and weekly history survive inactivity.
MAX_SESSIONS = int(os.environ.get('MALLANGI_MAX_PLAYERS', '1024'))
if not 1 <= MAX_SESSIONS <= 10000:
    raise ValueError('MALLANGI_MAX_PLAYERS must be between 1 and 10000')
MAX_PLAYERS = 6
MAX_ATTEMPTS = 5
RATE_LIMIT = int(os.environ.get('MALLANGI_RATE_LIMIT', '60'))
if not 1 <= RATE_LIMIT <= 10000:
    raise ValueError('MALLANGI_RATE_LIMIT must be between 1 and 10000')
RATE_WINDOW = 60
MAX_RATE_CLIENTS = 1024
request_times = {}
STORAGE_FAILED = False
REQUEST_TIME = None
ECONOMY_PATHS = {'/api/cards/buy': 'buy', '/api/trades/offer': 'offer', '/api/trades/accept': 'accept', '/api/trades/reject': 'reject', '/api/trades/cancel': 'cancel'}


def card_pool(session):
    engine.mallangi_dictionary_engine.argtypes = []
    engine.mallangi_dictionary_engine.restype = ctypes.c_void_p
    handle = engine.mallangi_dictionary_engine()
    answer = engine.mallangi_saved_answer(session['handle'])
    rows = (Result * 32)()
    count = ctypes.c_size_t()
    if engine.mallangi_saved_has_sense(session['handle']):
        fn = engine.malmoi_similar_sense
        fn.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int64, ctypes.POINTER(Result), ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        fn.restype = ctypes.c_int
        status = fn(handle, answer, engine.mallangi_saved_sense_id(session['handle']), rows, 32, ctypes.byref(count))
    else:
        fn = engine.malmoi_similar
        fn.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(Result), ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        fn.restype = ctypes.c_int
        status = fn(handle, answer, rows, 32, ctypes.byref(count))
    if status:
        raise ValueError('카드 후보 조회에 실패했습니다.')
    seen = {word_key(answer.decode())}
    output = []
    for row in rows[:count.value]:
        word = row.word.decode()
        if word_key(word) not in seen and len(word.encode()) < 64:
            output.append({'word': word, 'score': float(row.score)})
            seen.add(word_key(word))
    return output


market = Market(pool=card_pool)


def rate_limited(address):
    now = time.monotonic()
    for client, times in list(request_times.items()):
        while times and now - times[0] >= RATE_WINDOW:
            times.popleft()
        if not times:
            request_times.pop(client, None)
    if address not in request_times and len(request_times) >= MAX_RATE_CLIENTS:
        return True
    times = request_times.setdefault(address, deque())
    if len(times) >= RATE_LIMIT:
        return True
    times.append(now)
    return False


def stop_server(_signum, _frame):
    raise KeyboardInterrupt


def rank_players(players):
    """Fewest valid submissions wins; equal counts share competition rank."""
    players.sort(key=lambda p: (
        0 if p['won'] else 1 if not p['finished'] else 2,
        p['attemptsUsed'] if p['won'] else 0,
        p['number'],
    ))
    previous_attempts = None
    previous_rank = None
    for position, player in enumerate(players, 1):
        player['rank'] = None
        if player['won']:
            if player['attemptsUsed'] != previous_attempts:
                previous_rank = position
                previous_attempts = player['attemptsUsed']
            player['rank'] = previous_rank
    return players


def leave_room(token):
    session = sessions[token]
    code = session.pop('room', None)
    if code in rooms:
        rooms[code]['members'].discard(token)
        if not rooms[code]['members']:
            engine.mallangi_destroy(rooms.pop(code)['handle'])


def expire_sessions():
    now = time.time()
    for token, session in list(sessions.items()):
        if now - session['touched'] > TTL:
            leave_room(token)
            engine.mallangi_destroy(sessions.pop(token)['handle'])


class ModelUnavailable(Exception):
    pass


def bge_request(path, data):
    port = int(os.environ.get("MALMOI_BGE_PORT", "8010"))
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        payload = json.dumps(data).encode()
        connection.request("POST", path, payload, {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise ModelUnavailable()
        return json.loads(response.read(4097))
    except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError) as error:
        raise ModelUnavailable() from error
    finally:
        connection.close()


@lru_cache(maxsize=4096)
def bge_score(answer, word):
    score = bge_request("/similarity", {"words": [answer, word]}).get("score")
    if type(score) not in (float, int) or not math.isfinite(score) or not -1 <= score <= 1:
        raise ModelUnavailable()
    return score


def bge_cards(handle):
    answer = engine.mallangi_saved_answer(handle).decode("utf-8")
    sense = engine.mallangi_saved_sense_id(handle) if engine.mallangi_saved_has_sense(handle) else None
    cards = bge_request("/hints", {"answer": answer, "senseId": sense}).get("cards")
    if not isinstance(cards, list) or len(cards) != 3:
        raise ModelUnavailable()
    return cards


def session_view(token, status=None):
    session = sessions[token]
    state = dict(session['state'])
    state.pop('answer', None)
    state.pop('answerSenseId', None)
    history = list(session["history"])
    if session.get("bge_cards"):
        answer = engine.mallangi_saved_answer(session["handle"]).decode("utf-8")
        history = [{**item, "score": bge_score(answer, item["word"])}
                   if item["status"] == "wrong" else item for item in history]
        if state["status"] == "wrong":
            state["score"] = history[-1]["score"]
    state.update(sessionId=token, roomCode=session.get('room'),
                 name=session.get('name', ''), history=history)
    if status is not None:
        state['status'] = status
    state.update(day=session['day'], dayNumber=(datetime.fromisoformat(session['day']).date()
        - datetime(2026, 1, 1).date()).days + 1, profile=social.view(session))
    economics = market.view(token, sessions, REQUEST_TIME)
    state.update(economy=economics, cards=economics['cards'])
    yesterday = (datetime.fromisoformat(social.today()).date() - timedelta(days=1)).isoformat()
    state['yesterdayAnswer'] = session.get('answers', {}).get(yesterday)
    if not state['yesterdayAnswer']:
        engine.daily_answer_kst.argtypes = [ctypes.c_long]
        engine.daily_answer_kst.restype = ctypes.c_char_p
        answer = engine.daily_answer_kst(int(time.time()) - 86400)
        state['yesterdayAnswer'] = answer.decode('utf-8') if answer else None
    return state


def ensure_day(session):
    day = day_at(REQUEST_TIME if REQUEST_TIME is not None else time.time())
    if 'day' not in session and 'state' in session:
        session['day'] = datetime.fromtimestamp(session['touched'], social.KST).date().isoformat()
    if session.get('day') != day or 'state' not in session:
        if 'state' in session:
            session.setdefault('answers', {})[session['day']] = engine.mallangi_saved_answer(session['handle']).decode('utf-8')
            social.record(session)
        fixed = os.environ.get('MALLANGI_ANSWER')
        if not fixed:
            engine.daily_answer_kst.argtypes = [ctypes.c_long]
            engine.daily_answer_kst.restype = ctypes.c_char_p
            os.environ['MALLANGI_ANSWER'] = engine.daily_answer_kst(int(REQUEST_TIME if REQUEST_TIME is not None else time.time())).decode()
        try:
            result = json.loads(engine.mallangi_request(session['handle'], None))
        finally:
            if not fixed:
                os.environ.pop('MALLANGI_ANSWER', None)
        if 'error' in result:
            raise ValueError(result['error'])
        session.update(day=day, state=result, history=[])
        session.pop("bge_cards", None)
        if os.environ.get("MALLANGI_BGE_HINTS") == "1":
            try:
                session["bge_cards"] = bge_cards(session["handle"])
            except ModelUnavailable:
                pass
    social.record(session)
    result = session['state']
    session['public'] = {'remaining': result['remaining'], 'finished': result['finished'],
        'won': result['won'], 'attemptsUsed': len(session['history'])}


def sync_economy(now=None):
    now = (REQUEST_TIME if REQUEST_TIME is not None else time.time()) if now is None else now
    market.tick(sessions, now)
    for token, session in sessions.items():
        if 'state' in session:
            market.sync(token, session, now)
    market.tick(sessions, now)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def reply(self, code, body, kind='application/json; charset=utf-8'):
        global STORAGE_FAILED
        if not STORAGE_FAILED and self.command == 'POST' and self.path not in DICTIONARY_PATHS and self.path not in MALDALMI_PATHS and code < 500:
            try:
                storage.save(STATE_FILE, engine, sessions, rooms, market.data)
            except (OSError, sqlite3.Error, ValueError) as error:
                self.log_error('Game save failed: %s', error)
                STORAGE_FAILED = True  # Fail closed: never expose/overwrite uncommitted balances.
                code = 503
                body = {'error': '게임 저장에 실패했습니다. 서버의 저장 공간을 확인한 뒤 다시 불러오세요.'}
        if isinstance(body, dict):
            body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        try:
            self.send_response(code)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/health':
            self.reply(503 if STORAGE_FAILED else 200, {'status': 'storage-error' if STORAGE_FAILED else 'ok'})
            return
        if path not in ('/', '/index.html', '/app.js', '/maldalmi.js', '/economy.js'):
            self.reply(404, {})
            return
        name = path[1:] if path.endswith('.js') else 'index.html'
        kind = 'text/javascript' if name.endswith('.js') else 'text/html'
        self.reply(200, (ROOT / 'web' / name).read_bytes(), kind + '; charset=utf-8')

    def do_POST(self):
        global dictionary, maldalmi, REQUEST_TIME
        if STORAGE_FAILED:
            self.reply(503, {'error': '저장 장애로 거래와 게임을 중지했습니다. 운영자가 저장 공간 확인 후 서버를 재시작해야 합니다.'})
            return
        if rate_limited(self.client_address[0]):
            self.reply(429, {'error': '요청이 너무 많습니다. 잠시 후 다시 시도해주세요.'})
            return
        origin = self.headers.get('Origin')
        if origin and origin not in ALLOWED_ORIGINS:
            self.reply(403, {'error': '허용되지 않은 출처입니다.'})
            return
        paths = ('/api/start', '/api/state', '/api/guess', '/api/rooms/create', '/api/rooms/join', '/api/rooms/status', '/api/profile', '/api/cards/share', '/api/shop', '/api/rooms/leave', '/api/register', '/api/login')
        if self.path not in paths and self.path not in DICTIONARY_PATHS and self.path not in MALDALMI_PATHS and self.path not in ECONOMY_PATHS:
            self.reply(404, {})
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= (65536 if self.path in DICTIONARY_PATHS else 1024):
                raise ValueError('요청 크기가 잘못되었습니다.')
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError('JSON 객체가 필요합니다.')
            if self.path in MALDALMI_PATHS:
                if maldalmi is None:
                    maldalmi = Maldalmi(engine)
                code, body = maldalmi.request(MALDALMI_PATHS[self.path], self.headers.get('X-Maldalmi-Session', ''), data)
                self.reply(code, body)
                return
            if self.path in DICTIONARY_PATHS:
                if dictionary is None:
                    dictionary = Dictionary(engine)
                self.reply(200, dictionary.request(DICTIONARY_PATHS[self.path], data))
                return
            received_at = time.time()  # Complete request body received; authoritative deadline.
            REQUEST_TIME = received_at
            sync_economy(received_at)
            name = None
            if 'name' in data:
                if not isinstance(data['name'], str):
                    raise ValueError('닉네임은 문자열이어야 합니다.')
                name = data['name'].strip()
                if not 1 <= len(name) <= 12 or any(not c.isprintable() for c in name):
                    raise ValueError('닉네임은 표시 가능한 문자 1~12자로 입력해주세요.')
            guess = None
            code = None
            if self.path == '/api/guess':
                word = data.get('word')
                if not isinstance(word, str):
                    raise ValueError('단어를 입력해주세요.')
                guess = unicodedata.normalize('NFC', word.strip()).encode('utf-8')
                if not guess or len(guess) >= 64 or b'\x00' in guess:
                    raise ValueError('단어는 UTF-8 기준 1~63바이트여야 합니다.')
            if self.path == '/api/rooms/join':
                code = data.get('code')
                if not isinstance(code, str):
                    raise ValueError('방 코드를 입력해주세요.')
                code = code.strip().upper()
                if len(code) != 6 or any(c not in string.ascii_uppercase + string.digits for c in code):
                    raise ValueError('방 코드는 영문과 숫자 6자리입니다.')
            expire_sessions()
            token = self.headers.get('X-Mallangi-Session', '')
            if self.path in ('/api/register', '/api/login'):
                username, password = data.get('username'), data.get('password')
                if not isinstance(username, str) or not isinstance(password, str) or not 3 <= len(username) <= 32 or not username.isascii() or not username.replace('_', '').isalnum() or not 10 <= len(password) <= 128:
                    raise ValueError('아이디는 영문·숫자·밑줄 3~32자, 비밀번호는 10~128자입니다.')
                username = username.lower()
                existing = next((t for t,s in sessions.items() if s.get('account', {}).get('username') == username), None)
                if self.path == '/api/register':
                    if token not in sessions or sessions[token].get('account') or existing:
                        raise ValueError('현재 게스트 게임이 없거나 이미 사용 중인 아이디입니다.')
                    salt = secrets.token_hex(16)
                    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
                    sessions[token]['account'] = {'username': username, 'salt': salt, 'hash': digest, 'createdAt': time.time()}
                else:
                    account = sessions[existing]['account'] if existing else {'salt': '00'*16, 'hash': ''}
                    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(account['salt']), n=16384, r=8, p=1).hex()
                    if not existing or not hmac.compare_digest(digest, account['hash']):
                        raise ValueError('아이디 또는 비밀번호가 올바르지 않습니다.')
                    token = existing
                ensure_day(sessions[token])
                sync_economy()
                self.reply(200, session_view(token))
                return
            if token in sessions:
                if self.path == '/api/guess' and sessions[token].get('day') != day_at(received_at):
                    ensure_day(sessions[token])
                    sync_economy()
                    self.reply(409, {'error': '일일 마감이 지났습니다. 새 문제를 불러온 후 제출해주세요.'})
                    return
                ensure_day(sessions[token])
                sync_economy()
            if self.path in ECONOMY_PATHS:
                if token not in sessions:
                    raise ValueError('먼저 게임을 시작해주세요.')
                market.act(ECONOMY_PATHS[self.path], token, sessions, data, received_at)
                self.reply(200, session_view(token))
                return
            if self.path in ('/api/cards/share', '/api/shop', '/api/rooms/leave'):
                if token not in sessions:
                    raise ValueError('먼저 게임을 시작해주세요.')
                session = sessions[token]
                if self.path == '/api/cards/share':
                    index = data.get('index')
                    cards = session['economyDays'][session['day']]['cards']
                    card_id = data.get('cardId')
                    if card_id is not None:
                        index = next((i for i, c in enumerate(cards) if c['id'] == card_id), None)
                    if session.get('room') not in rooms or type(index) is not int or not 0 <= index < len(cards):
                        raise ValueError('친구방에서 내 카드만 공유할 수 있습니다.')
                    card = cards[index]
                    row = social.record(session)
                    if not any(c['word'] == card['word'] and c['room'] == session['room'] for c in row['shared']):
                        row['shared'].append({**card, 'room': session['room']})
                        rooms[session['room']].setdefault('shared', []).append({'name': social.public_name(session), 'day': session['day'], 'word': card['word'], 'score': card['score']})
                        market.metric(session['day'], 'shares')
                    sync_economy()
                elif self.path == '/api/shop':
                    item = data.get('item')
                    if not isinstance(item, str):
                        raise ValueError('상품을 선택해주세요.')
                    price = social.SHOP.get(item, {}).get('price', 0) if item not in social.profile(session)['owned'] else 0
                    if market.available(token, session) < price:
                        raise ValueError('교환에 잠긴 코인을 제외한 잔액이 부족합니다.')
                    before = social.profile(session)['coins']
                    social.purchase(session, item)
                    paid = before - social.profile(session)['coins']
                    if paid:
                        social.profile(session)['coins'] = before
                        credit(session, 'shop:' + item, -paid, '꾸미기 구매: ' + item, time.time())
                else:
                    leave_room(token)
                    market.tick(sessions, received_at)
                self.reply(200, session_view(token))
                return
            if self.path == '/api/state':
                if token not in sessions or 'state' not in sessions[token]:
                    self.reply(409, {'error': '저장된 게임이 없거나 만료되었습니다.'})
                    return
                sessions[token]['touched'] = time.time()
                self.reply(200, session_view(token, 'resumed'))
                return
            if self.path == '/api/profile':
                if token not in sessions:
                    self.reply(409, {'error': '게임이 만료되었습니다. 다시 시작해주세요.'})
                    return
                if name is None:
                    raise ValueError('닉네임을 입력해주세요.')
                sessions[token]['name'] = name
                sessions[token]['touched'] = time.time()
                self.reply(200, {'sessionId': token, 'name': name})
                return
            if self.path == '/api/rooms/status':
                session = sessions.get(token)
                if session is None:
                    self.reply(409, {'error': '게임이 만료되었습니다. 다시 시작해주세요.'})
                    return
                room_code = session.get('room')
                if room_code not in rooms:
                    self.reply(409, {'error': '현재 참가 중인 방이 없습니다.'})
                    return
                session['touched'] = time.time()
                players = []
                for member in rooms[room_code]['members']:
                    player = sessions[member]
                    public = player['public'] if player.get('day') == social.today() else {
                        'remaining': 5, 'finished': False, 'won': False, 'attemptsUsed': 0}
                    players.append({
                        'number': player['number'],
                        'name': social.public_name(player),
                        'isMe': member == token,
                        **public,
                    })
                rank_players(players)
                details = social.room_view(rooms[room_code], sessions, token)
                details.update(market.room_view(token, sessions))
                self.reply(200, {
                    'sessionId': token, 'roomCode': room_code,
                    'players': players, 'maxPlayers': MAX_PLAYERS,
                    'allFinished': all(player['finished'] for player in players),
                    **details, 'profile': social.view(session), 'economy': market.view(token, sessions, received_at),
                })
                return
            if code is not None:
                if code not in rooms:
                    self.reply(404, {'error': '방이 없거나 만료되었습니다.'})
                    return
                if token in rooms[code]['members']:
                    self.reply(409, {'error': '이미 참가 중인 방입니다.'})
                    return
                if len(rooms[code]['members']) >= MAX_PLAYERS:
                    self.reply(409, {'error': '방 인원이 가득 찼습니다. 최대 6명입니다.'})
                    return
            if token not in sessions:
                if guess is not None:
                    self.reply(409, {'error': '게임이 만료되었습니다. 다시 시작해주세요.'})
                    return
                if len(sessions) >= MAX_SESSIONS:
                    self.reply(503, {'error': '진행 중인 게임이 많습니다. 잠시 후 시도해주세요.'})
                    return
                handle = engine.mallangi_create()
                if not handle:
                    self.reply(500, {'error': '게임 생성에 실패했습니다.'})
                    return
                token = secrets.token_urlsafe(32)
                sessions[token] = {'handle': handle, 'touched': time.time()}
            session = sessions[token]
            ensure_day(session)
            sync_economy()
            if self.path == '/api/start':
                self.reply(200, session_view(token))
                return
            if guess is not None and session.get("bge_cards"):
                answer = engine.mallangi_saved_answer(session["handle"]).decode("utf-8")
                bge_score(answer, guess.decode("utf-8"))
            new_room = None
            if self.path == '/api/rooms/create':
                template = engine.mallangi_create()
                if not template:
                    self.reply(500, {'error': '방 생성에 실패했습니다.'})
                    return
                initial = json.loads(engine.mallangi_request(template, None))
                if 'error' in initial:
                    engine.mallangi_destroy(template)
                    self.reply(500, initial)
                    return
                code = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))
                while code in rooms:
                    code = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))
                new_room = {'handle': template, 'members': set(), 'nextNumber': 1, 'owner': token}
            if code is not None:
                room = new_room if new_room is not None else rooms[code]
                result = session['state']  # Moving rooms must never reset daily attempts/cards.
            else:
                result = json.loads(engine.mallangi_request(session["handle"], guess))
            if 'error' in result:
                if new_room is not None:
                    engine.mallangi_destroy(new_room['handle'])
                self.reply(500, result)
                return
            if guess is None:
                leave_room(token)
                if code is not None:
                    if new_room is not None:
                        rooms[code] = new_room
                    rooms[code]['members'].add(token)
                    session['room'] = code
                    session['number'] = rooms[code]['nextNumber']
                    rooms[code]['nextNumber'] += 1
                    if not session.get('inviter') and len(session.get('records', {})) == 1 and not session['state']['finished']:
                        owner = rooms[code].get('owner')
                        if owner and owner != token:
                            session['inviter'] = owner
            session['touched'] = time.time()
            if name is not None:
                session['name'] = name
            if guess is not None and result['status'] in ('wrong', 'correct'):
                session['history'].append({
                    'word': guess.decode('utf-8'),
                    'score': 1.0 if result['status'] == 'correct' else result['score'],
                    'status': result['status'],
                })
            session['state'] = result
            social.record(session)
            sync_economy()
            if result['finished'] and session.get('inviter') in sessions:
                social.reward(sessions[session['inviter']], 'invite:' + token, item='친구 초대자')
            # Explicit public fields only: never publish another player's answer,
            # cards, submitted words, or session token through the room API.
            session['public'] = {
                'remaining': result['remaining'],
                'finished': result['finished'],
                'won': result['won'],
                # C consumes an attempt only for wrong answers. Include the
                # winning submission once; duplicates/unknowns never count.
                'attemptsUsed': MAX_ATTEMPTS - result['remaining'] + int(result['won']),
            }
            self.reply(200, session_view(token))
        except ModelUnavailable:
            self.reply(503, {'error': 'BGE 유사도 서버에 연결할 수 없습니다. 잠시 후 다시 시도해주세요.'})
        except (ValueError, UnicodeError) as error:
            self.reply(400, {'error': str(error)})
        except RuntimeError:
            self.log_error('Dictionary engine unavailable')
            self.reply(503, {'error': '사전을 준비하지 못했습니다. 잠시 후 다시 시도해주세요.'})


class PersistentHTTPServer(HTTPServer):
    def service_actions(self):
        global STORAGE_FAILED
        if STORAGE_FAILED:
            return
        try:
            if market.tick(sessions):
                storage.save(STATE_FILE, engine, sessions, rooms, market.data)
        except (OSError, sqlite3.Error, ValueError):
            STORAGE_FAILED = True


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, stop_server)
    # Do not silently replace corrupt/incompatible saves with an empty game.
    print('저장된 게임을 확인하고 있습니다...', flush=True)
    sessions, rooms, saved_market = storage.load(STATE_FILE, engine, TTL, MAX_SESSIONS, MAX_PLAYERS, with_market=True)
    market = Market(saved_market, pool=card_pool)
    sync_economy()
    storage.save(STATE_FILE, engine, sessions, rooms, market.data)
    with PersistentHTTPServer((BIND_HOST, PORT), Handler) as server:
        print(f'MALLANGI listening on {BIND_HOST}:{PORT} (Ctrl+C to stop)', flush=True)
        print('Allowed browser addresses: ' + ', '.join(sorted(ALLOWED_ORIGINS)), flush=True)
        print(f'Restored {len(sessions)} games and {len(rooms)} rooms. Save: {STATE_FILE}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print('\nMALLANGI 서버를 종료했습니다.')
        finally:
            if maldalmi is not None:
                maldalmi.close()
            if not STORAGE_FAILED and (sessions or rooms):
                storage.save(STATE_FILE, engine, sessions, rooms, market.data)
            for session in sessions.values():
                engine.mallangi_destroy(session['handle'])
            for room in rooms.values():
                engine.mallangi_destroy(room['handle'])
