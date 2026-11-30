"""Local smoke and warm latency check for a running model server."""
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT.parent.parent / "outputs"
URL = "http://127.0.0.1:8010"


def call(path, value=None, raw=None):
    data = raw if raw is not None else json.dumps(value, ensure_ascii=False).encode() if value is not None else None
    request = urllib.request.Request(URL + path, data, {"Content-Type": "application/json"})
    started = time.perf_counter()
    try:
        response = urllib.request.urlopen(request, timeout=180)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        body = json.load(response)
        return response.status, body, (time.perf_counter()-started)*1000


def main():
    code, health, _ = call("/health")
    assert code == 200 and health["device"] == "cuda" and health["senseCount"] == 1215000
    for body in (b"{", b'{"query": ""}', b'{"query": 5}', b'{"query": "a", "limit": true}',
                 b'{"query": "a", "limit": 21}', json.dumps({"query": "가"*2731}).encode()):
        status, _, _ = call("/search", raw=body)
        assert status == 400, (body, status)
    query = "지원서를 보낼지 말지 계속 고민하며 결정을 못 내리는 상태"
    code, _, _ = call("/search", {"query": query, "limit": 10})
    assert code == 200
    measurements = []
    sample = None
    for _ in range(20):
        code, response, elapsed = call("/search", {"query": query, "limit": 10})
        assert code == 200 and len(response["results"]) == 10
        assert all(0 <= row["score"] <= 1 for row in response["results"])
        if sample is None:
            sample = response
        else:
            assert response["results"] == sample["results"]
        measurements.append({**response["latencyMs"], "http": elapsed})
    summary = {key: {"p50": float(np.percentile([m[key] for m in measurements], 50)),
                     "p95": float(np.percentile([m[key] for m in measurements], 95))}
               for key in ("encode", "search", "total", "http")}
    report = {"health": health, "query": query, "sample": sample, "latency_ms": summary,
              "requests": len(measurements), "invalid_requests_passed": 6}
    (OUTPUT / "bge_dense_server_smoke.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
