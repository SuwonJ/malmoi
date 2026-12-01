"""Read-only web adapter for the existing C dictionary, on the server thread."""
import ctypes as c
import unicodedata


class Result(c.Structure):
    _fields_ = [('word_id', c.c_uint32), ('word', c.c_char_p),
                ('key', c.c_char_p), ('score', c.c_float)]


class SenseResult(c.Structure):
    _fields_ = [('row', c.c_uint32), ('sense_id', c.c_int64),
                ('word', c.c_char_p), ('definition', c.c_char_p),
                ('word_type', c.c_char_p), ('score', c.c_float)]


class Step(c.Structure):
    _fields_ = [('word', c.c_char_p), ('key', c.c_char_p), ('score', c.c_float)]


def text_input(data, name, limit):
    value = data.get(name)
    if not isinstance(value, str):
        raise ValueError('검색 내용을 문자열로 입력해주세요.')
    value = unicodedata.normalize('NFC', value.strip())
    encoded = value.encode('utf-8')
    if not encoded or len(encoded) > limit or any(ord(ch) < 32 and ch not in '\n\t' for ch in value):
        raise ValueError(f'입력은 UTF-8 기준 1~{limit}바이트로 작성해주세요.')
    return encoded


def decode(value):
    return value.decode('utf-8') if value else ''


class Dictionary:
    def __init__(self, lib):
        self.lib = lib
        lib.mallangi_dictionary_engine.argtypes = []
        lib.mallangi_dictionary_engine.restype = c.c_void_p
        for name, result in [('malmoi_search_senses', SenseResult), ('malmoi_similar', Result)]:
            fn = getattr(lib, name)
            fn.argtypes = [c.c_void_p, c.c_char_p, c.POINTER(result), c.c_size_t, c.POINTER(c.c_size_t)]
            fn.restype = c.c_int
        lib.mallangi_word_bridge.argtypes = [c.c_char_p, c.c_char_p, c.POINTER(Step), c.c_size_t, c.POINTER(c.c_size_t)]
        lib.mallangi_word_bridge.restype = c.c_int

    def request(self, action, data):
        query = text_input(data, 'query', 8192 if action == 'search' else 255)
        target = text_input(data, 'target', 255) if action == 'bridge' else None
        handle = self.lib.mallangi_dictionary_engine()
        if not handle:
            raise RuntimeError('사전을 불러오지 못했습니다.')
        count = c.c_size_t()
        if action == 'search':
            rows = (SenseResult * 10)()
            status = self.lib.malmoi_search_senses(handle, query, rows, 10, c.byref(count))
        elif action == 'similar':
            rows = (Result * 10)()
            status = self.lib.malmoi_similar(handle, query, rows, 10, c.byref(count))
        elif action == 'bridge':
            rows = (Step * 16)()
            status = self.lib.mallangi_word_bridge(query, target, rows, 16, c.byref(count))
        else:
            raise ValueError('지원하지 않는 사전 기능입니다.')
        if status == 10 and action == 'bridge':
            return {'results': [], 'limited': True, 'message': '탐색 한도 안에서 경로를 찾지 못했습니다. 다른 단어로 시도해주세요.'}
        if status:
            messages = {6: '사전에 없는 단어입니다.', 7: '여러 뜻을 가진 단어입니다. 다른 단어로 시도해주세요.',
                        9: '이 단어는 비교할 수 있는 벡터가 없습니다.', 11: '현재 사전에서는 지원하지 않는 기능입니다.'}
            raise ValueError(messages.get(status, f'사전 검색에 실패했습니다. 오류 코드: {status}'))
        results = []
        for row in rows[:count.value]:
            item = {'word': decode(row.word), 'score': float(row.score)}
            if action == 'search':
                item.update(definition=decode(row.definition), wordType=decode(row.word_type), senseId=str(row.sense_id))
            results.append(item)
        return {'results': results, 'limited': False,
                'message': '' if results else '검색 결과가 없습니다.',
                'scoring': 'TF-IDF + Kiwi BM25 순위 결합' if action == 'search' else '뜻풀이 기반 단어 유사도'}
