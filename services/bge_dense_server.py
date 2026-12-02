"""Serial localhost HTTP interface for the original BGE-M3 dense model."""
import json
import logging
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

from bge_dense_backend import DenseBackend, REVISION

MAX_BODY = 65536


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def reply(self, status, value):
        payload = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == "/health":
            backend = self.server.backend
            self.reply(200, {"status": "ok", "backend": "bge-m3-dense", "device": "cuda",
                             "senseCount": backend.sense_count, "dimension": backend.dimension,
                             "model": "BAAI/bge-m3", "revision": REVISION[:7]})
        else:
            self.reply(404, {"error": "not found"})

    def do_POST(self):
        if self.path not in ("/search", "/similarity", "/hints", "/hybrid-dense-rows"):
            self.reply(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY or self.headers.get_content_type() != "application/json":
                raise ValueError("invalid request")
            data = json.loads(self.rfile.read(length).decode("utf-8"),
                              parse_constant=lambda _: (_ for _ in ()).throw(ValueError("invalid JSON")))
            if not isinstance(data, dict):
                raise ValueError("expected object")
            if self.path == "/hints":
                answer, sense_id = data.get("answer"), data.get("senseId")
                if (not isinstance(answer, str) or not answer.strip() or "\0" in answer
                        or len(answer.encode("utf-8")) > 63
                        or (sense_id is not None and type(sense_id) is not int)):
                    raise ValueError("invalid hint input")
                self.reply(200, {"cards": self.server.backend.hints(answer, sense_id)})
                return
            if self.path == "/similarity":
                words = data.get("words")
                if (not isinstance(words, list) or len(words) != 2
                        or any(not isinstance(word, str) or not word.strip()
                               or "\0" in word or len(word.encode("utf-8")) > 8192 for word in words)):
                    raise ValueError("invalid similarity input")
                self.reply(200, {"score": self.server.backend.similarity(*words)})
                return
            query = data.get("query")
            if not isinstance(query, str) or not query.strip() or "\0" in query:
                raise ValueError("query must be a non-empty string")
            query = query.strip()
            if len(query.encode("utf-8")) > 8192:
                raise ValueError("query exceeds 8192 UTF-8 bytes")
            limit = data.get("limit", 10)
            if type(limit) is not int or not 1 <= limit <= 20:
                raise ValueError("limit must be an integer from 1 to 20")
        except (ValueError, UnicodeError, TimeoutError, RecursionError):
            self.reply(400, {"error": "invalid request"})
            return
        except Exception:
            logging.exception("similarity failed")
            self.reply(500, {"error": "similarity failed"})
            return
        try:
            if self.path == "/hybrid-dense-rows":
                self.reply(200, self.server.backend.hybrid_dense_rows(query))
            else:
                self.reply(200, self.server.backend.search(query, limit))
        except Exception:
            logging.exception("dense search failed")
            self.reply(500, {"error": "search failed"})


def main():
    host = os.environ.get("MALMOI_BGE_HOST", "127.0.0.1")
    if host != "127.0.0.1":
        raise ValueError("server binds only to 127.0.0.1")
    port = int(os.environ.get("MALMOI_BGE_PORT", "8010"))
    backend = DenseBackend()
    try:
        backend.load()
        if os.environ.get("MALMOI_BGE_VERIFY"):
            from verify_bge import verify
            verify(backend, int(os.environ["MALMOI_BGE_VERIFY"]))
        with HTTPServer((host, port), Handler) as server:
            server.backend = backend
            print(f"listening http://{host}:{server.server_port}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    finally:
        backend.close()


if __name__ == "__main__":
    main()
