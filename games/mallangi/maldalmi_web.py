"""Single-device, two-player gameSH adapter. All calls run on the HTTP thread."""
import ctypes as c
import json
import secrets
import time
import unicodedata

BASES = ('어머니', '아버지', '저녁', '아침', '가을', '나그네', '노래', '이야기',
         '바다', '눈물', '웃음', '고양이', '밥', '강아지', '동무', '마을')


class Maldalmi:
    def __init__(self, lib, clock=time.monotonic):
        self.lib, self.clock, self.games = lib, clock, {}
        signatures = {
            'mallangi_dictionary_engine': ([], c.c_void_p),
            'maldalmi_create': ([c.c_void_p, c.c_char_p], c.c_void_p),
            'maldalmi_destroy': ([c.c_void_p], None),
            'maldalmi_submit': ([c.c_void_p, c.c_char_p], c.c_int),
            'maldalmi_timeout': ([c.c_void_p], None),
            'maldalmi_state': ([c.c_void_p], c.c_char_p),
        }
        for name, (args, result) in signatures.items():
            fn = getattr(lib, name)
            fn.argtypes, fn.restype = args, result

    def state(self, game):
        return json.loads(self.lib.maldalmi_state(game['handle']))

    def close(self):
        for game in self.games.values():
            self.lib.maldalmi_destroy(game['handle'])
        self.games.clear()

    def request(self, action, token, data):
        now = self.clock()
        for key, old in list(self.games.items()):
            if now - old['touched'] > 3600:
                self.lib.maldalmi_destroy(old['handle'])
                del self.games[key]
        if action == 'start':
            if token not in self.games and len(self.games) >= 128:
                return 503, {'error': '대전이 가득 찼습니다. 잠시 후 다시 시도해주세요.'}
            # Starting a new match replaces only the caller's previous match.
            base = secrets.choice(BASES)
            engine = self.lib.mallangi_dictionary_engine()
            handle = self.lib.maldalmi_create(engine, base.encode()) if engine else None
            if not handle:
                return 503, {'error': '기준 단어 준비에 실패했습니다.'}
            if token in self.games:
                self.lib.maldalmi_destroy(self.games.pop(token)['handle'])
            token = secrets.token_urlsafe(32)
            game = {'handle': handle, 'touched': now, 'revision': 0}
            game['deadline'] = self.clock() + self.state(game)['turnSeconds']
            self.games[token] = game
        elif token not in self.games:
            return 404, {'error': '대전이 만료되었거나 서버가 재시작되었습니다. 새 대전을 시작해주세요.'}
        game = self.games[token]
        state = self.state(game)
        status = None
        if not state['finished'] and self.clock() >= game['deadline']:
            self.lib.maldalmi_timeout(game['handle'])
            game['revision'] += 1
            state = self.state(game)
        if action == 'submit':
            if state['finished']:
                status = 'finished'
            elif type(data.get('revision')) is not int or data['revision'] != game['revision']:
                return 409, {'error': '이미 처리된 제출입니다. 현재 상태를 다시 확인해주세요.'}
            else:
                word = data.get('word')
                if not isinstance(word, str):
                    return 400, {'error': '한글 단어를 입력해주세요.'}
                word = unicodedata.normalize('NFC', word.strip())
                if not word or len(word.encode()) >= 64 or not all('가' <= ch <= '힣' for ch in word):
                    return 400, {'error': '한글 음절로 된 단어를 63바이트 이내로 입력해주세요.'}
                result = self.lib.maldalmi_submit(game['handle'], word.encode())
                status = ('pass', 'fail', 'format', 'base', 'duplicate', 'unknown', 'error')[result]
                if result in (0, 1):
                    game['revision'] += 1
                    game['deadline'] = self.clock() + state['turnSeconds']
                state = self.state(game)
        game['touched'] = self.clock()
        state.update(sessionId=token, revision=game['revision'], status=status,
                     remainingSeconds=0 if state['finished'] else max(0, game['deadline'] - self.clock()))
        return 200, state
