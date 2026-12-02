"""Local JSON API and static UI for the native team build."""

import argparse
import ctypes as C
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from functools import cache, cached_property
import hashlib
import mmap
import struct
import sqlite3
from contextlib import closing
import unicodedata
import json
import http.client
import math
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
from threading import Event, Lock
from uuid import uuid4

ROOT = Path(__file__).resolve().parent
GAME_WEB = ROOT.parent / "games" / "mallangi" / "web"
GAME_PORT = int(os.environ.get("MALMOI_GAME_PORT", "8002"))
PUBLIC_ORIGIN = os.environ.get("MALMOI_PUBLIC_ORIGIN", "").rstrip("/")
STATIC = ROOT / "static"
BUILD = ROOT.parent / "build" / "team"
TEXT_LIMIT = 8192
WORD_LIMIT = 63
SPAN_LIMIT = 32
SUGGESTION_LIMIT = 8
RESULT_LIMIT = 12
DEFAULT_SEARCH_MODE = "hybrid_rrf"
RRF_DEPTH = 200
RRF_K = 60
BODY_LIMIT = 65536
BRIDGE_PATH_CAPACITY = 16
BRIDGE_JOB_HISTORY = 32

# Public MalmoiStatus values from malmoi.h.
ARGUMENT, NOT_FOUND, ZERO_VECTOR, LIMIT, CANCELLED = 1, 6, 9, 10, 13
CHAR, SIZE, ID, SCORE = C.c_char_p, C.c_size_t, C.c_int64, C.c_float
P = C.POINTER
BridgeObserver = C.CFUNCTYPE(C.c_int, CHAR)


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


@cache
def old_hangul_mapping():
    """KTUG Hanyang PUA to Unicode conjoining jamo."""
    mapping = {}
    for line in (ROOT / "hypua2jamocomposed.txt").read_text(encoding="utf-8").splitlines():
        if not line.startswith("U+"):
            continue
        source, _, targets = line.partition("%")[0].partition("=>")
        if targets.strip():
            mapping[int(source[2:].strip(), 16)] = "".join(
                chr(int(target[2:], 16)) for target in targets.split()
            )
    return mapping


def fuse_reverse_rows(dense_rows, native_rows, metadata, limit, explain=False):
    scores = defaultdict(float)
    signals = defaultdict(dict) if explain else None
    for source, rows in (("dense", dense_rows), ("native", native_rows)):
        for rank, row in enumerate(rows[:RRF_DEPTH], 1):
            contribution = 1 / (RRF_K + rank)
            scores[row] += contribution
            if signals is not None:
                signals[row][source] = {"rank": rank, "contribution": contribution}
    results = []
    seen = set()
    for row in sorted(scores, key=lambda row: (-scores[row], row)):
        item = metadata(row)
        word = unicodedata.normalize("NFC", item["word"]).replace("-", "").replace("^", "")
        if word in seen:
            continue
        seen.add(word)
        result = dict(item, rank=len(results) + 1, score=scores[row])
        if signals is not None:
            result["ranking"] = signals[row]
        results.append(result)
        if len(results) == limit:
            break
    return results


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
        self.search_rows = self.bind("malmoi_search_sense_rows", handle, CHAR, P(SenseResult), SIZE, P(SIZE))
        self.similar = self.bind("malmoi_web_similar", handle, CHAR, P(Result), SIZE, P(SIZE))
        self.bridge = self.bind("malmoi_web_bridge", handle, CHAR, CHAR, P(Step), SIZE, P(SIZE))
        self.bridge_observe = self.bind("malmoi_web_bridge_observe", handle, CHAR, CHAR,
                                        P(Step), SIZE, P(SIZE), BridgeObserver)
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


class BridgeProgress:
    def __init__(self):
        self.lock = Lock()
        self.visited = 0
        self.words = deque(maxlen=4)
        self.cancelled = Event()

    def visit(self, word):
        if self.cancelled.is_set():
            return 1
        with self.lock:
            self.visited += 1
            self.words.append(decode(word))
        return 0

    def snapshot(self):
        with self.lock:
            return {"visited": self.visited, "words": list(self.words)}


class API:
    def __init__(self, engine):
        self.engine = engine
        self.bridge_worker = ThreadPoolExecutor(max_workers=1)
        self.bridge_slot = Lock()
        self.bridge_jobs_lock = Lock()
        self.bridge_jobs = {}

    def close(self):
        self.bridge_worker.shutdown()

    def search(self, data):
        query = utf8(data, "text", TEXT_LIMIT, trim=True)
        auto = data.get("intent") == "auto"
        if auto and self.engine is not None:
            word = self.headword_key(decode(query))
            meanings = self.meanings_for(word.encode()) if word else []
            if meanings:
                results = self.similar_results(word, meanings, data.get("displayMetadata") is True)
                return {"intent": "word", "results": results}
        mode = data.get("mode", DEFAULT_SEARCH_MODE)
        if mode == "native":
            rows = self.engine.list(self.engine.search, SenseResult, RESULT_LIMIT, query)
            return {"results": [
                dict(rank=rank, word=decode(row.word), senseId=row.sense_id,
                     definition=decode(row.definition), wordType=decode(row.word_type), score=row.score)
                for rank, row in enumerate(rows, 1)
            ]}
        if mode == "bge":
            return self.dense_request(query.decode())
        if mode != "hybrid_rrf":
            raise APIError(400, "지원하지 않는 검색 모드입니다.")
        native = self.engine.list(self.engine.search_rows, SenseResult, RRF_DEPTH, query)
        dense = self.dense_request(query.decode(), hybrid=True)
        results = fuse_reverse_rows(
            dense, [row.row for row in native], self.sense_metadata, RESULT_LIMIT,
            explain=data.get("displayMetadata") is True,
        )
        if data.get("displayMetadata") is True:
            self.add_display_metadata(results)
            mapping = old_hangul_mapping()
            for item in results:
                item["displayWord"] = item.get("displayWord", item["word"]).translate(mapping)
                definition = item["definition"].translate(mapping)
                if definition != item["definition"]:
                    item["displayDefinition"] = definition
        return {"intent": "description", "results": results} if auto else {"results": results}

    @staticmethod
    def add_display_metadata(results):
        database = Path(os.environ.get(
            "MALMOI_D2_LEXICON", str(BUILD / "runtime/d2-lexicon.sqlite3")
        ))
        if not results or not database.is_file():
            return
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            ids = [item["senseId"] for item in results]
            placeholders = ",".join("?" for _ in ids)
            entries = {
                (sense_id, fingerprint): (word, pos)
                for sense_id, fingerprint, word, pos in db.execute(
                    f"SELECT sense_id, definition_hash, word, pos FROM entries WHERE sense_id IN ({placeholders})",
                    ids,
                )
            }
        for item in results:
            fingerprint = hashlib.sha256(item["definition"].encode()).digest()
            word, pos = entries.get((item["senseId"], fingerprint), ("", ""))
            normalized = unicodedata.normalize("NFC", word)
            if normalized.replace("-", "").replace("^", "") == item["word"]:
                item["displayWord"] = normalized.replace("-", "·").replace("^", " ")
                if pos:
                    item["partOfSpeech"] = pos

    def dense_request(self, text, hybrid=False):
        port = int(os.environ.get("MALMOI_BGE_PORT", "8010"))
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        try:
            payload = json.dumps({"query": text, "limit": RESULT_LIMIT}, ensure_ascii=False).encode("utf-8")
            connection.request("POST", "/hybrid-dense-rows" if hybrid else "/search", payload, {"Content-Type": "application/json"})
            response = connection.getresponse()
            body = response.read(1024 * 1024 + 1)
            if response.status != 200 or len(body) > 1024 * 1024:
                raise APIError(502, "BGE 검색 서버가 요청을 처리하지 못했습니다.")
            try:
                result = json.loads(body)
                if hybrid:
                    checksum, _, count = self.sense_index
                    if (not isinstance(result, dict) or result.get("indexSha256") != checksum
                            or not isinstance(result.get("rows"), list)
                            or len(result["rows"]) != RRF_DEPTH
                            or any(type(row) is not int or not 0 <= row < count for row in result["rows"])
                            or len(set(result["rows"])) != RRF_DEPTH):
                        raise ValueError("incompatible dense sense rows")
                    return result["rows"]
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

    @cached_property
    def sense_index(self):
        with (Path(os.environ["MALMOI_NATIVE_INDEX"]) / "senses.bin").open("rb") as source:
            checksum = hashlib.file_digest(source, "sha256").hexdigest()
            source.seek(0)
            index = mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ)
        count = struct.unpack_from("<Q", index, 16)[0]
        return checksum, index, count

    def sense_metadata(self, row):
        _, index, count = self.sense_index
        offset = 56 + 8 * (count + 1) + struct.unpack_from("<Q", index, 56 + 8 * row)[0]
        sense_id, *lengths = struct.unpack_from("<qIIII", index, offset)
        pos = offset + 24
        fields = []
        for length in lengths:
            fields.append(index[pos:pos + length].decode("utf-8"))
            pos += length
        return dict(word=fields[0], senseId=sense_id, definition=fields[2], wordType=fields[3])

    def meanings_for(self, word):
        count = SIZE()
        status = self.engine.sense_count(self.engine.handle, word, C.byref(count))
        if status == NOT_FOUND:
            return []
        self.engine.check(status)
        return self.engine.list(self.engine.meanings, Meaning, count.value, word)

    @staticmethod
    def headword_key(word):
        return unicodedata.normalize("NFC", word).replace("-", "").replace("^", "").replace("·", "")

    def similar_results(self, word, meanings, display_metadata=False):
        if not meanings:
            return []
        definition = decode(meanings[0].definition).strip()
        if not definition:
            return []
        rows = self.search({"text": definition, "displayMetadata": display_metadata})["results"]
        neighbors = [row for row in rows if self.headword_key(row["word"]) != word]
        return [dict(row, rank=rank) for rank, row in enumerate(neighbors, 1)]

    def similar(self, data):
        raw_word = utf8(data, "word", TEXT_LIMIT, trim=True)
        word = self.headword_key(decode(raw_word))
        meanings = self.meanings_for(word.encode()) if word else []
        rows = self.similar_results(word, meanings)
        return {"results": [{"word": row["word"], "score": row["score"]} for row in rows]}

    def bridge(self, data):
        start = utf8(data, "from", TEXT_LIMIT, trim=True)
        end = utf8(data, "to", TEXT_LIMIT, trim=True)
        if not self.bridge_slot.acquire(blocking=False):
            raise APIError(429, "다른 경로를 찾고 있습니다. 잠시 뒤 다시 시도해 주세요.")
        if data.get("async") is not True:
            return self.find_bridge(start, end)
        with self.bridge_jobs_lock:
            job_id = uuid4().hex
            progress = BridgeProgress()
            try:
                job = self.bridge_worker.submit(self.find_bridge, start, end, progress)
                self.bridge_jobs[job_id] = (job, progress)
            except RuntimeError:
                self.bridge_slot.release()
                raise APIError(503, "단어 다리 서버가 종료 중입니다.") from None
            if len(self.bridge_jobs) > BRIDGE_JOB_HISTORY:
                del self.bridge_jobs[next(iter(self.bridge_jobs))]
        return {"jobId": job_id}

    def bridge_job(self, data):
        job_id = data.get("jobId")
        if not isinstance(job_id, str) or len(job_id) != 32:
            raise APIError(400, "올바른 경로 요청 번호를 보내 주세요.")
        with self.bridge_jobs_lock:
            entry = self.bridge_jobs.get(job_id)
        if entry is None:
            raise APIError(404, "경로 요청이 만료되었습니다. 다시 검색해 주세요.")
        return entry

    def bridge_cancel(self, data):
        job, progress = self.bridge_job(data)
        progress.cancelled.set()
        return {"pending": not job.done()}

    def bridge_status(self, data):
        job, progress = self.bridge_job(data)
        if progress.cancelled.is_set() and job.done():
            return {"cancelled": True, "progress": progress.snapshot()}
        result = job.result() if job.done() else {"pending": True}
        return dict(result, progress=progress.snapshot())

    def find_bridge(self, start, end, progress=None):
        try:
            engine = self.engine
            count = SIZE()
            steps = (Step * BRIDGE_PATH_CAPACITY)()
            args = (engine.handle, start, end, steps, len(steps), C.byref(count))
            if progress is None:
                code = engine.bridge(*args)
            else:
                if progress.cancelled.is_set():
                    return {"cancelled": True}
                code = engine.bridge_observe(*args, BridgeObserver(progress.visit))
                if code == CANCELLED or progress.cancelled.is_set():
                    return {"cancelled": True}
            if code in (NOT_FOUND, ZERO_VECTOR):
                return {"path": []}
            if code == LIMIT:
                return {"path": [], "limited": True}
            engine.check(code, bad_input=(ARGUMENT,))
            return {"path": [{"word": decode(step.word), "score": step.score}
                             for step in steps[:count.value]]}
        finally:
            self.bridge_slot.release()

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
          "/api/bridge/status": "bridge_status", "/api/bridge/cancel": "bridge_cancel", "/api/refine/analyze": "analyze", "/api/refine/suggest": "suggest", "/api/refine/apply": "apply"}
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/assets/IBMPlexSansKR-Regular.ttf": ("assets/IBMPlexSansKR-Regular.ttf", "font/ttf"),
    "/assets/Inter-Regular.woff2": ("assets/Inter-Regular.woff2", "font/woff2"),
    "/assets/NotoSerifCJKkr-Jamo.woff2": ("assets/NotoSerifCJKkr-Jamo.woff2", "font/woff2"),
    "/assets/logo-fold.svg": ("assets/logo-fold.svg", "image/svg+xml"),
    "/assets/logo-shadow.svg": ("assets/logo-shadow.svg", "image/svg+xml"),
}


GAME_ASSETS = {
    **{f"/game/{name}.js": (f"{name}.js", "text/javascript; charset=utf-8")
       for name in ("app", "maldalmi", "economy")},
    "/game/d2.css": ("d2.css", "text/css; charset=utf-8"),
}


def render_web_index():
    shell = (STATIC / "index.html").read_text(encoding="utf-8")
    if os.environ.get("MALMOI_DEFAULT_CONCEPT") == "d2":
        shell = shell.replace("<body>", '<body data-default-concept="d2">', 1)
    game = (GAME_WEB / "index.html").read_text(encoding="utf-8")
    styles = game.split("<style>", 1)[1].split("</style>", 1)[0]
    content = game.split("<!-- MALMOI_GAME_MAIN_START -->", 1)[1].split("<!-- MALMOI_GAME_MAIN_END -->", 1)[0]
    return (shell.replace("<!-- MALMOI_GAME_CONTENT -->", content)
            .replace("<!-- MALMOI_GAME_STYLES -->",
                     '<style>@scope (.malmoi-game) {' + styles + '}</style>\n'
                     '<link rel="stylesheet" href="/game/d2.css">')).encode("utf-8")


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
        path = self.path.split("?", 1)[0]
        if path in GAME_ASSETS:
            name, content_type = GAME_ASSETS[path]
            self.reply(200, (GAME_WEB / name).read_bytes(), content_type)
            return
        asset = STATIC_FILES.get(path)
        if asset is None:
            self.json_reply(404, {"error": "페이지를 찾지 못했습니다."})
            return
        name, content_type = asset
        body = render_web_index() if path == "/" else (STATIC / name).read_bytes()
        self.reply(200, body, content_type)

    do_HEAD = do_GET

    def post_game(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not 0 < length <= BODY_LIMIT or self.headers.get_content_type() != "application/json":
            self.json_reply(400, {"error": "올바른 JSON 요청을 보내 주세요."})
            return
        connection = http.client.HTTPConnection("127.0.0.1", GAME_PORT, timeout=30)
        try:
            headers = {"Content-Type": "application/json"}
            for name in ("X-Mallangi-Session", "X-Maldalmi-Session"):
                if name in self.headers:
                    headers[name] = self.headers[name]
            # Both origin validation and destination selection happen at this boundary.
            connection.request("POST", self.path.removeprefix("/game"), self.rfile.read(length), headers)
            response = connection.getresponse()
            body = response.read(2 * 1024 * 1024 + 1)
        except (OSError, http.client.HTTPException):
            self.json_reply(503, {"error": "게임 서버에 연결할 수 없습니다."})
            return
        finally:
            connection.close()
        if len(body) > 2 * 1024 * 1024:
            self.json_reply(502, {"error": "게임 서버의 응답이 너무 큽니다."})
            return
        self.reply(response.status, body, "application/json; charset=utf-8")

    def do_POST(self):
        origin = self.headers.get("Origin")
        allowed = {f"http://{host}:{self.server.server_port}" for host in ("127.0.0.1", "localhost")}
        if PUBLIC_ORIGIN:
            allowed.add(PUBLIC_ORIGIN)
        if origin and origin not in allowed:
            self.json_reply(403, {"error": "허용되지 않은 출처입니다."})
            return
        if self.path.startswith("/game/api/"):
            self.post_game()
            return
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
    api = None
    with Server(("127.0.0.1", args.port), Handler) as server:
        try:
            server.engine_error = None
            try:
                engine = Engine()
            except (APIError, OSError, AttributeError) as exc:
                server.engine_error = APIError(500, str(exc))
                print(f"malmoi_web: {exc}", file=sys.stderr, flush=True)
            api = server.api = API(engine)
            print(f"http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    if api is not None:
        api.close()
    if engine is not None:
        engine.close()


if __name__ == "__main__":
    main()
