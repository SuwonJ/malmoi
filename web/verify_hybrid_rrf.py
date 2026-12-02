"""Compare production reverse search against the frozen E72 outputs."""
import argparse
import json
from pathlib import Path

from server import API, Engine

ap = argparse.ArgumentParser()
ap.add_argument("audit", type=Path)
ap.add_argument("--replay-dense", action="store_true",
                help="Use frozen S3 dense ranks with live native retrieval and production RRF")
args = ap.parse_args()

references = {
    "hybrid_rrf": "S3_B1",
    "native": "native",
    "bge": "BGE",
}
if args.replay_dense:
    import numpy as np

    del references["bge"]
    seeds = np.load(args.audit / "raw/S3_seed.npz")["rows"]

engine = Engine()
try:
    api = API(engine)
    success = True
    for mode, name in references.items():
        path = args.audit / f"results_{name}.jsonl"
        frozen = [json.loads(line) for line in path.read_text().splitlines()]
        assert len(frozen) == 72
        matches = [0, 0, 0]
        for index, row in enumerate(frozen):
            if args.replay_dense and mode == "hybrid_rrf":
                api.dense_request = lambda text, hybrid: seeds[index, :200].tolist()
            request = {"text": row["query"]}
            if mode != "hybrid_rrf":
                request["mode"] = mode
            got = api.search(request)["results"][:5]
            want = row["top5"]
            fields = ("senseId", "word", "definition", "wordType")
            actual = [tuple(item[field] for field in fields) for item in got]
            expected = [tuple(item[field] for field in fields) for item in want]
            matches[0] += actual[:1] == expected[:1]
            matches[1] += actual == expected
            matches[2] += set(actual) == set(expected)
        print(f"{mode}: Top1, ordered Top5, unordered Top5 = {matches}/72")
        success &= matches == [72, 72, 72]
finally:
    engine.close()
raise SystemExit(0 if success else 1)
