"""Compare the server search's actual sense rows against frozen S7 ranks."""
import json
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parents[1]
OUTPUT = HERE.parent.parent / "outputs/experiments"
EXPERIMENTS = Path.home() / "Documents/malmoi/experiments"


def verify(backend, count=10):
    data = [json.loads(s) for s in (EXPERIMENTS / "reverse_pilot_20261118/dataset.jsonl").open()]
    data += [json.loads(s) for s in (OUTPUT / "s4_protected_graph_recall_20261130/dataset_new_targets.jsonl").open()]
    data += [json.loads(s) for s in (OUTPUT / "s5b_blind_validation/dataset_blind.jsonl").open()]
    expected = np.load(OUTPUT / "s7_bge_hybrid_20261130/data/pure_base_dense_ranks.npz")["rows"]
    assert len(data) == len(expected) == 213
    results = []
    for index, item in enumerate(data[:count]):
        rows, _, _ = backend.search_senses(item["query"])
        equal = np.array_equal(rows[:500], expected[index, :500])
        positions = np.flatnonzero(rows[:500] != expected[index, :500])
        if (index + 1) % 25 == 0: print("verified", index + 1, "/", count, flush=True)
        results.append({"index": index, "query": item["query"], "exact": bool(equal),
                        "first_mismatch_rank": int(positions[0] + 1) if len(positions) else None,
                        "same_row_set": bool(set(rows[:500]) == set(expected[index, :500]))})
    report = {"count": len(results), "exact": sum(x["exact"] for x in results), "queries": results}
    output = HERE.parent.parent / "outputs/bge_dense_server_verification.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print("S7 B0 top500 exact", report["exact"], "/", report["count"], flush=True)
    return report
