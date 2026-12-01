"""Local JSON API and static UI for the native team build."""

import argparse
import ctypes as C
import json
import http.client
import math
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
BUILD = ROOT.parent / "build" / "team"
TEXT_LIMIT = 8192
WORD_LIMIT = 63
SPAN_LIMIT = 32
SUGGESTION_LIMIT = 8
RESULT_LIMIT = 12
BODY_LIMIT = 65536

# Public MalmoiStatus values from malmoi.h.
ARGUMENT, NOT_FOUND, LIMIT = 1, 6, 10
CHAR, SIZE, ID, SCORE = C.c_char_p, C.c_size_t, C.c_int64, C.c_float
P = C.POINTER


class SenseResult(C.Structure):
    _fields_ = [("row", C.c_uint32), ("sense_id", ID), ("word", CHAR),
                ("definition", CHAR), ("word_type", CHAR), ("score", SCORE)]


class Result(C.Structure):
    _fields_ = [("word_id", C.c_uint32), ("word", CHAR), ("key", CHAR), ("score", SCORE)]


class Step(C.Structure):
    _fields_ = [("word", CHAR), ("key", CHAR), ("score", SCORE)]


class Span(C.Structure):
    _fields_ = [("start", SIZE), ("length", SIZE), ("tail", SIZE)]


class Repeat(C.Structure):
    _fields_ = [("word", C.c_char * (WORD_LIMIT + 1)), ("count", SIZE),
                ("spans", Span * SPAN_LIMIT), ("span_count", SIZE),
                ("suggestions", (C.c_char * (WORD_LIMIT + 1)) * SUGGESTION_LIMIT),
                ("scores", SCORE * SUGGESTION_LIMIT), ("suggestion_count", SIZE)]


class Meaning(C.Structure):
    _fields_ = [("sense_id", ID), ("definition", C.c_char * 160)]


class APIError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def decode(value):
    return value.decode("utf-8") if value is not None else ""


def reject_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def utf8(data, field, limit, trim=False):
    value = data.get(field)
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise APIError(400, f"{field}에 내용을 입력해 주세요.")
    try:
        encoded = (value.strip() if trim else value).encode("utf-8")
    except UnicodeEncodeError as exc:
        raise APIError(400, f"{field}에 잘못된 유니코드가 포함되어 있습니다.") from exc
    if len(encoded) > limit:
        raise APIError(400, f"{field}은 UTF-8 기준 {limit:,}바이트까지 입력할 수 있습니다.")
    return encoded


class Engine:
    def __init__(self):
        # Native paths normally resolve relative to the C executable. In this
        # process the executable is Python, so point at the team runtime explicitly.
        os.environ["MALMOI_SEARCH_BACKEND"] = "native-index"
        os.environ.pop("MALMOI_MODEL", None)
        os.environ.setdefault("MALMOI_NATIVE_INDEX", str(BUILD / "runtime/index"))
        os.environ.setdefault("MALMOI_KIWI_MODEL", str(BUILD / "runtime/model/models/cong/base"))
        suffix = ".dylib" if sys.platform == "darwin" else ".so"
        self.lib = C.CDLL(str(BUILD / f"libmalmoi_web{suffix}"))
        self.handle = C.c_void_p()
        handle = C.c_void_p
        self.open = self.bind("malmoi_open", P(handle))
        self.release = self.bind("malmoi_close", handle, returns=None)
        self.mode = self.bind("malmoi_search_mode", handle, returns=CHAR)
        self.error_string = self.bind("malmoi_error_string", C.c_int, returns=CHAR)
        self.sense_count = self.bind("malmoi_sense_count", handle, CHAR, P(SIZE))
        self.search = self.bind("malmoi_web_search", handle, CHAR, P(SenseResult), SIZE, P(SIZE))
        self.similar = self.bind("malmoi_web_similar", handle, CHAR, P(Result), SIZE, P(SIZE))
        self.bridge = self.bind("malmoi_web_bridge", handle, CHAR, CHAR, P(Step), SIZE, P(SIZE))
        self.analyze = self.bind("malmoi_web_analyze", handle, CHAR, P(Repeat), SIZE, P(SIZE))
        self.meanings = self.bind("malmoi_web_meanings", handle, CHAR, P(Meaning), SIZE, P(SIZE))
        self.suggest = self.bind("malmoi_web_suggest", handle, CHAR, CHAR, ID, P(Repeat))
        self.apply = self.bind("malmoi_web_apply", handle, CHAR, CHAR, CHAR,
                               P(SIZE), SIZE, P(C.c_char), SIZE)
        self.check(self.open(C.byref(self.handle)))
        print(f"native_backend={decode(self.mode(self.handle))}", flush=True)
        print("semantic_backend=bge-m3-dense", flush=True)

    def bind(self, name, *args, returns=C.c_int):
        function = getattr(self.lib, name)
        function.argtypes = args
        function.restype = returns
        return function

    def check(self, code, bad_input=()):
        if code:
            raise APIError(400 if code in bad_input else 500, decode(self.error_string(code)))

    def list(self, function, row_type, capacity, *args, empty=()):
        count = SIZE()
        rows = (row_type * capacity)()
        code = function(self.handle, *args, rows, capacity, C.byref(count))
        if code in empty:
            return []
        self.check(code)
        return rows[:count.value]

    def close(self):
        self.release(self.handle)


class API:
    def __init__(self, engine):
        self.engine = engine

    def search(self, data):
        text = utf8(data, "text", TEXT_LIMIT).decode("utf-8").strip()
        port = int(os.environ.get("MALMOI_BGE_PORT", "8010"))
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        try:
            payload = json.dumps({"query": text, "limit": RESULT_LIMIT}, ensure_ascii=False).encode("utf-8")
            connection.request("POST", "/search", payload, {"Content-Type": "application/json"})
            response = connection.getresponse()
            body = response.read(1024 * 1024 + 1)
            if response.status != 200 or len(body) > 1024 * 1024:
                raise APIError(502, "BGE 검색 서버가 요청을 처리하지 못했습니다.")
            try:
                result = json.loads(body)
                if (not isinstance(result, dict) or result.get("backend") != "bge-m3-dense"
                        or result.get("query") != text or not isinstance(result.get("results"), list)
                        or len(result["results"]) > RESULT_LIMIT):
                    raise ValueError("invalid model response")
                for item in result["results"]:
                    if (not isinstance(item, dict)
                            or not all(isinstance(item.get(k), str) for k in ("word", "definition", "wordType"))
                            or type(item.get("senseId")) is not int
                            or type(item.get("score")) not in (int, float)
                            or not math.isfinite(item["score"])):
                        raise ValueError("invalid model result")
            except (ValueError, UnicodeError, RecursionError) as exc:
                raise APIError(502, "BGE 검색 서버의 응답이 올바르지 않습니다.") from exc
            return {"results": result["results"]}
        except (OSError, http.client.HTTPException) as exc:
            raise APIError(503, "BGE 검색 서버에 연결할 수 없습니다. 서버 실행 상태를 확인해 주세요.") from exc
        finally:
            connection.close()

    def meanings_for(self, word):
        count = SIZE()
        status = self.engine.sense_count(self.engine.handle, word, C.byref(count))
        if status == NOT_FOUND:
            return []
        self.engine.check(status)
        return self.engine.list(self.engine.meanings, Meaning, count.value, word)

    def similar(self, data):
        word = utf8(data, "word", TEXT_LIMIT, trim=True)
        meanings = self.meanings_for(word)
        if not meanings:
            return {"results": []}
        rows = self.search({"text": decode(meanings[0].definition)})["results"]
        return {"results": [{"word": row["word"], "score": row["score"]}
                            for row in rows if row["word"] != decode(word)]}

    def bridge(self, data):
        start = utf8(data, "from", TEXT_LIMIT, trim=True)
        end = utf8(data, "to", TEXT_LIMIT, trim=True)
        first = self.meanings_for(start)
        last = self.meanings_for(end)
        if not first or not last:
            return {"path": []}
        start, end = decode(start), decode(end)
        path = [{"word": start, "score": 1.0}]
        if start == end:
            return {"path": path}
        left = self.similar({"word": start})["results"]
        right = self.similar({"word": end})["results"]
        left_scores = {row["word"]: row["score"] for row in left}
        right_scores = {row["word"]: row["score"] for row in right}
        if end in left_scores or start in right_scores:
            path.append({"word": end, "score": max(left_scores.get(end, -1), right_scores.get(start, -1))})
            return {"path": path}
        common = left_scores.keys() & right_scores.keys()
        if not common:
            return {"path": []}
        middle = max(common, key=lambda word: (min(left_scores[word], right_scores[word]), word))
        path.extend(({"word": middle, "score": left_scores[middle]},
                     {"word": end, "score": right_scores[middle]}))
        return {"path": path}

    def analyze(self, data):
        text = utf8(data, "text", TEXT_LIMIT)
        engine = self.engine
        rows = engine.list(engine.analyze, Repeat, len(text) // 12 + 1, text)
        repeats = []
        for row in rows:
            senses = SIZE()
            engine.check(engine.sense_count(engine.handle, row.word, C.byref(senses)))
            meanings = engine.list(engine.meanings, Meaning, senses.value, row.word)
            repeats.append({
                "word": decode(row.word),
                "count": row.count,
                "spans": [{"start": span.start, "length": span.length, "tail": span.tail}
                          for span in row.spans[:row.span_count]],
                "meanings": [{"senseId": sense.sense_id, "definition": decode(sense.definition)}
                             for sense in meanings],
            })
        return {"repeats": repeats}

    def suggest(self, data):
        text = utf8(data, "text", TEXT_LIMIT)
        word = utf8(data, "word", WORD_LIMIT, trim=True)
        sense_id = data.get("senseId")
        if type(sense_id) is not int or not -1 <= sense_id < 2**63:
            raise APIError(400, "뜻을 선택해 주세요.")
        engine = self.engine
        rows = engine.list(engine.analyze, Repeat, len(text) // 12 + 1, text)
        if not any(decode(row.word) == decode(word) for row in rows):
            raise APIError(400, "반복된 단어를 선택해 주세요.")
        count = SIZE()
        engine.check(engine.sense_count(engine.handle, word, C.byref(count)))
        meanings = engine.list(engine.meanings, Meaning, count.value, word)
        meaning = next((item for item in meanings if item.sense_id == sense_id), None)
        if meaning is None:
            raise APIError(400, "단어에 맞는 뜻을 선택해 주세요.")
        results = self.search({"text": decode(meaning.definition)})["results"]
        return {"results": [{"word": item["word"], "score": item["score"]}
                            for item in results if item["word"] != decode(word)][:SUGGESTION_LIMIT]}

    def apply(self, data):
        text = utf8(data, "text", TEXT_LIMIT)
        word = utf8(data, "word", WORD_LIMIT, trim=True)
        replacement = utf8(data, "replacement", WORD_LIMIT, trim=True)
        selected = data.get("selected")
        if (not isinstance(selected, list) or not 1 <= len(selected) <= SPAN_LIMIT
                or any(type(i) is not int or not 0 <= i < SPAN_LIMIT for i in selected)):
            raise APIError(400, "바꿀 위치를 선택해 주세요.")
        indices = (SIZE * len(selected))(*selected)
        # Reserve space for growth at every changed span, including its particle.
        output = C.create_string_buffer(len(text) + len(selected) * 2 * WORD_LIMIT + 1)
        engine = self.engine
        engine.check(engine.apply(engine.handle, text, word, replacement, indices,
                                  len(selected), output, len(output)),
                     bad_input=(ARGUMENT, NOT_FOUND))
        return {"text": decode(output.value)}


ROUTES = {"/api/search": "search", "/api/similar": "similar", "/api/bridge": "bridge",
          "/api/refine/analyze": "analyze", "/api/refine/suggest": "suggest", "/api/refine/apply": "apply"}
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/assets/IBMPlexSansKR-Regular.ttf": ("assets/IBMPlexSansKR-Regular.ttf", "font/ttf"),
    "/assets/Inter-Regular.woff2": ("assets/Inter-Regular.woff2", "font/woff2"),
    "/assets/logo-fold.svg": ("assets/logo-fold.svg", "image/svg+xml"),
    "/assets/logo-shadow.svg": ("assets/logo-shadow.svg", "image/svg+xml"),
}


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def reply(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json_reply(self, status, data):
        body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.reply(status, body, "application/json; charset=utf-8")

    def do_GET(self):
        asset = STATIC_FILES.get(self.path.split("?", 1)[0])
        if asset is None:
            self.json_reply(404, {"error": "페이지를 찾지 못했습니다."})
            return
        name, content_type = asset
        self.reply(200, (STATIC / name).read_bytes(), content_type)

    do_HEAD = do_GET

    def do_POST(self):
        route = ROUTES.get(self.path)
        if route is None:
            self.json_reply(404, {"error": "API를 찾지 못했습니다."})
            return
        try:
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= BODY_LIMIT or self.headers.get_content_type() != "application/json":
                    raise ValueError
                data = json.loads(self.rfile.read(length).decode("utf-8"),
                                  parse_constant=reject_constant)
                if not isinstance(data, dict):
                    raise ValueError
            except (ValueError, TimeoutError, RecursionError) as exc:
                raise APIError(400, "올바른 JSON 요청을 보내 주세요.") from exc
            if route != "search" and self.server.engine_error:
                raise self.server.engine_error
            result = getattr(self.server.api, route)(data)
            self.json_reply(200, result)
        except APIError as exc:
            self.json_reply(exc.status, {"error": str(exc)})
        except (ValueError, OSError):
            self.log_error("Failed to process %s", self.path)
            self.json_reply(500, {"error": "요청을 처리할 수 없습니다."})


class Server(ThreadingHTTPServer):
    # Wait for in-flight engine calls before releasing its read-only handle.
    daemon_threads = False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    engine = None
    with Server(("127.0.0.1", args.port), Handler) as server:
        try:
            server.engine_error = None
            server.api = API(None)
            try:
                engine = Engine()
                server.api = API(engine)
            except (APIError, OSError, AttributeError) as exc:
                server.engine_error = APIError(500, str(exc))
                print(f"malmoi_web: {exc}", file=sys.stderr, flush=True)
            print(f"http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    if engine is not None:
        engine.close()


if __name__ == "__main__":
    main()
