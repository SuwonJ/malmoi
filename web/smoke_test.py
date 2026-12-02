"""Exercise the web API against the actual team runtime."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
PARAGRAPH = "사람이 많은 곳에서 사람을 찾았다. 그 사람은 창가에 서 있었다."


@contextmanager
def running_server(**settings):
    with subprocess.Popen(
        [sys.executable, str(ROOT / "server.py"), "--port", "0"],
        env={**os.environ, **settings}, stdout=subprocess.PIPE,
    ) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                deadline = time.monotonic() + 90
                output = b""
                while time.monotonic() < deadline:
                    if not selector.select(max(0, deadline - time.monotonic())):
                        break
                    chunk = os.read(process.stdout.fileno(), 4096)
                    if not chunk:
                        break
                    output += chunk
                    address = next((line for line in output.splitlines(keepends=True)
                                    if line.startswith(b"http://") and line.endswith(b"\n")), None)
                    if address:
                        yield address.decode().strip(), output.decode()
                        return
                raise RuntimeError(f"Web server did not start: {output.decode()}")
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()


def post(base, path, data):
    body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
    request = Request(base + "/api/" + path, body, {"Content-Type": "application/json"})
    try:
        response = urlopen(request, timeout=90)
    except HTTPError as error:
        response = error
    with response:
        return response.status, json.load(response)


class SmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = running_server()
        cls.url, cls.logs = cls.server.__enter__()
        cls.addClassCleanup(cls.server.__exit__, None, None, None)

    def result(self, path, data):
        code, body = post(self.url, path, data)
        self.assertEqual(code, 200, body)
        return body

    def test_default_hybrid_reverse_search(self):
        self.assertIn("native_backend=native-index", self.logs)
        self.assertIn("semantic_backend=bge-m3-dense", self.logs)
        body = self.result("search", {"text": "작은 물방울로 조용히 내리는 비"})
        self.assertTrue(body["results"])
        self.assertGreater(body["results"][0]["score"], 0)
        for item in body["results"]:
            self.assertTrue(item["definition"])
            self.assertIsInstance(item["wordType"], str)
            self.assertIsInstance(item["senseId"], int)

    def test_dictionary_automatically_routes_headwords_and_descriptions(self):
        word = self.result("search", {"text": "이슬·비", "intent": "auto", "displayMetadata": True})
        self.assertEqual(word["intent"], "word")
        keys = [item["word"].replace("-", "") for item in word["results"]]
        self.assertIn("가랑비", keys)
        self.assertNotIn("이슬비", keys)
        self.assertTrue(word["results"][0]["definition"])

        description = {"text": "작은 물방울로 조용히 내리는 비"}
        expected = self.result("search", description)["results"]
        automatic = self.result("search", {**description, "intent": "auto"})
        self.assertEqual(automatic["intent"], "description")
        self.assertEqual(automatic["results"], expected)

        explicit = self.result("search", {"text": "이슬비", "intent": "description"})
        baseline = self.result("search", {"text": "이슬비"})
        self.assertEqual(explicit["results"], baseline["results"])

    def test_search_matches_model_server(self):
        query = "지원서를 보낼지 말지 계속 고민하며 결정을 못 내리는 상태"
        actual = self.result("search", {"text": query, "mode": "bge"})["results"]
        request = Request("http://127.0.0.1:8010/search",
                          json.dumps({"query": query, "limit": 12}, ensure_ascii=False).encode(),
                          {"Content-Type": "application/json"})
        with urlopen(request, timeout=90) as response:
            expected = json.load(response)["results"]
        self.assertEqual(actual, expected)

    def test_model_unavailable_returns_503(self):
        with running_server(MALMOI_BGE_PORT="1") as (url, _):
            code, body = post(url, "search", {"text": "비"})
            self.assertEqual(code, 503)
            self.assertIn("BGE 검색 서버", body["error"])

    def test_bge_similar(self):
        body = self.result("similar", {"word": "이슬비"})
        self.assertIn("가랑비", [item["word"].replace("-", "") for item in body["results"]])
        self.assertTrue(all(0 <= item["score"] <= 1 for item in body["results"]))
        self.assertEqual(self.result("similar", {"word": "zzqqnonexistent"})["results"], [])

    def test_bridge_path_and_no_path(self):
        path = self.result("bridge", {"from": "이슬비", "to": "가랑비"})["path"]
        self.assertGreaterEqual(len(path), 2)
        self.assertEqual(path[0], {"word": "이슬비", "score": 1.0})
        self.assertEqual(path[-1]["word"].replace("-", ""), "가랑비")
        self.assertEqual(self.result("bridge", {"from": "이슬비", "to": "zzqqnonexistent"}), {"path": []})

    def test_bridge_finds_four_word_path(self):
        request = self.result("bridge", {"from": "잔비", "to": "세차하다", "async": True})
        deadline = time.monotonic() + 90
        visited = 0
        while time.monotonic() < deadline:
            result = self.result("bridge/status", request)
            progress = result["progress"]
            self.assertGreaterEqual(progress["visited"], visited)
            visited = progress["visited"]
            self.assertEqual(len(progress["words"]), min(4, visited))
            if not result.get("pending"):
                break
            time.sleep(0.25)
        else:
            self.fail("Native bridge did not finish")
        self.assertGreaterEqual(visited, 3)
        words = [step["word"].replace("-", "") for step in result["path"]]
        self.assertEqual(words, ["잔비", "세우", "세차", "세차하다"])

    def test_bridge_cancellation_releases_worker(self):
        job = self.result("bridge", {"from": "비", "to": "바다", "async": True})
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            progress = self.result("bridge/status", job)
            self.assertTrue(progress.get("pending"))
            if progress["progress"]["visited"]:
                break
            time.sleep(0.1)
        else:
            self.fail("Bridge did not start")
        self.result("bridge/cancel", job)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            stopped = self.result("bridge/status", job)
            if not stopped.get("pending"):
                break
            time.sleep(0.1)
        else:
            self.fail("Bridge did not stop")
        self.assertTrue(stopped["cancelled"])
        result = self.result("bridge", {"from": "잔비", "to": "잔비"})
        self.assertEqual(result["path"], [{"word": "잔비", "score": 1.0}])

    def test_refine_spans_meanings_suggestions_and_particle_fix(self):
        body = self.result("refine/analyze", {"text": PARAGRAPH})
        repeat = next(item for item in body["repeats"] if item["word"] == "사람")
        self.assertEqual(repeat["count"], 3)
        original = PARAGRAPH.encode()
        spans = repeat["spans"]
        words = [original[span["start"]:span["start"] + span["length"] + span["tail"]].decode()
                 for span in spans]
        self.assertEqual(words, ["사람이", "사람을", "사람은"])
        sense = next(item for item in repeat["meanings"] if "언어를 사용" in item["definition"])
        result = self.result("refine/suggest", {"text": PARAGRAPH, "word": "사람", "senseId": sense["senseId"]})
        self.assertTrue(result["results"])
        self.assertTrue(all(0 <= item["score"] <= 1 and item["word"] != "사람"
                            for item in result["results"]))
        result = self.result("refine/apply", {"text": PARAGRAPH, "word": "사람",
                                             "replacement": "친구", "selected": [1, 2]})
        self.assertEqual(result["text"], "사람이 많은 곳에서 친구를 찾았다. 그 친구는 창가에 서 있었다.")
        self.assertEqual(self.result("refine/analyze", {"text": "창가에 서 있었다."}), {"repeats": []})

    def test_bad_requests(self):
        for path, data in [
            ("search", b"{"),
            ("search", b'{"text": "rain", "extra": NaN}'),
            ("search", b'{"text": "\\ud800"}'),
            ("search", {"text": " \t"}),
            ("search", {"text": "한" * 2731}),
            ("similar", {"word": 123}),
            ("bridge", {"from": "비", "to": ""}),
            ("refine/analyze", {"text": ""}),
            ("refine/suggest", {"text": PARAGRAPH, "word": "사람", "senseId": False}),
            ("refine/apply", {"text": PARAGRAPH, "word": "사람", "replacement": "친구", "selected": [3]}),
        ]:
            with self.subTest(path=path, data=repr(data)[:100]):
                code, body = post(self.url, path, data)
                self.assertEqual(code, 400)
                self.assertTrue(body["error"])

    def test_engine_error(self):
        with running_server(MALMOI_NATIVE_INDEX=str(ROOT / "missing-test-index")) as (url, _):
            code, body = post(url, "similar", {"word": "비"})
            self.assertEqual(code, 500)
            self.assertIn("I/O", body["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
