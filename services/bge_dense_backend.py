"""Persistent, original BGE-M3 dense search over the S7 corpus."""
from functools import lru_cache
import hashlib
import json
import mmap
import os
import struct
import time
from pathlib import Path

import numpy as np
import torch
from transformers import AutoModel, AutoTokenizer

REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
EXPERIMENTS = Path.home() / "Documents/malmoi/experiments"
BASE = EXPERIMENTS / "embedding_baselines_20261122"
DEFAULT_MODEL = BASE / "huggingface/hub/models--BAAI--bge-m3/snapshots" / REVISION
DEFAULT_DENSE = BASE / "bge"
DEFAULT_METADATA = Path.home() / "Documents/malmoi/build/team/runtime/index"


class DenseBackend:
    def __init__(self, model_path=None, dense_path=None, metadata_path=None):
        self.model_path = Path(model_path or os.environ.get("MALMOI_BGE_MODEL", DEFAULT_MODEL))
        self.dense_path = Path(dense_path or os.environ.get("MALMOI_BGE_DENSE_INDEX", DEFAULT_DENSE))
        self.metadata_path = Path(metadata_path or os.environ.get("MALMOI_BGE_METADATA", DEFAULT_METADATA))
        self.hybrid_encoder = None
        self.device = torch.device("cuda")
        self.model = None
        self.corpus = None
        self.metadata_file = None
        self.metadata_map = None

    def load(self):
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA is unavailable")
        manifest = json.loads((self.dense_path / "manifest.json").read_text())
        if (manifest["model"] != "BAAI/bge-m3" or manifest["revision"] != REVISION
                or manifest["dimension"] != 1024 or manifest["dtype"] != "float16"):
            raise ValueError("dense corpus manifest does not match BGE-M3")
        data = self.metadata_path / "senses.bin"
        with data.open("rb") as source:
            actual_hash = hashlib.file_digest(source, "sha256").hexdigest()
        if actual_hash != manifest["index_sha256"]:
            raise ValueError("dense corpus metadata checksum mismatch")
        self.index_hash = actual_hash
        self.metadata_file = data.open("rb")
        self.metadata_map = mmap.mmap(self.metadata_file.fileno(), 0, access=mmap.ACCESS_READ)
        if self.metadata_map[:8] != b"MLMIDX01":
            raise ValueError("invalid sense metadata")
        self.sense_count = struct.unpack_from("<Q", self.metadata_map, 16)[0]
        self.dimension = manifest["dimension"]
        if self.sense_count != manifest["rows"]:
            raise ValueError("sense count does not match dense corpus")
        self.metadata_base = 56 + 8 * (self.sense_count + 1)
        self.tokenizer = AutoTokenizer.from_pretrained(self.model_path, local_files_only=True)
        self.model = AutoModel.from_pretrained(self.model_path, local_files_only=True).eval().to(self.device)
        self.corpus = torch.empty((self.sense_count, self.dimension), dtype=torch.float16, device=self.device)
        next_row = 0
        for path in sorted((self.dense_path / "chunks").glob("*.npy")):
            start, end = map(int, path.stem.split("_"))
            values = np.load(path, mmap_mode="r")
            if start != next_row or end <= start or values.shape != (end-start, self.dimension) or values.dtype != np.float16:
                raise ValueError(f"invalid dense chunk {path.name}")
            self.corpus[start:end] = torch.from_numpy(np.array(values)).to(self.device)
            next_row = end
        if next_row != self.sense_count:
            raise ValueError("dense corpus chunks do not cover metadata")
        torch.cuda.synchronize()
        print(f"model=BAAI/bge-m3 revision={REVISION[:7]} adapter=none device=cuda senseCount={self.sense_count}", flush=True)

    def metadata(self, row):
        if row < 0 or row >= self.sense_count:
            raise IndexError(row)
        offset = self.metadata_base + struct.unpack_from("<Q", self.metadata_map, 56 + 8 * row)[0]
        sense_id, *lengths = struct.unpack_from("<qIIII", self.metadata_map, offset)
        position = offset + 24
        strings = []
        for length in lengths:
            strings.append(self.metadata_map[position:position+length].decode("utf-8"))
            position += length
        return {"senseId": sense_id, "word": strings[0], "definition": strings[2], "wordType": strings[3]}

    def encode(self, query):
        inputs = self.tokenizer(query, return_tensors="pt", truncation=True, max_length=512)
        inputs = {key: value.to(self.device) for key, value in inputs.items()}
        with torch.inference_mode():
            return torch.nn.functional.normalize(self.model(**inputs).last_hidden_state[:, 0], dim=1)

    def search_senses(self, query):
        started = time.perf_counter()
        vector = self.encode(query)
        torch.cuda.synchronize()
        encoded = time.perf_counter()
        # S7 evaluated a 426-query GEMM, 1,000-sense chunks and a
        # top-4,000 merge. Repeat the current query to preserve its GPU
        # arithmetic and tie behavior without loading other query data.
        batch = vector.repeat(426, 1)
        best = torch.full((4000,), -float("inf"), device=self.device)
        ids = torch.zeros(4000, dtype=torch.int32, device=self.device)
        with torch.inference_mode():
            for start in range(0, self.sense_count, 1000):
                values = torch.nn.functional.normalize(self.corpus[start:start+1000].float(), dim=1)
                scores = batch @ values.T
                score, index = torch.topk(scores[0], min(1000, len(values)))
                combined = torch.cat((best, score))
                rows = torch.cat((ids, index.to(torch.int32) + start))
                best, order = torch.topk(combined, 4000)
                ids = rows[order]
        rows = ids.cpu().numpy()
        scores = best.cpu().numpy()
        searched = time.perf_counter()
        return rows, scores, {"encode": (encoded-started)*1000, "search": (searched-encoded)*1000}

    def hybrid_dense_rows(self, query):
        """Frozen S3 dense ranking with CPU CLS and the original GEMM shape."""
        if self.hybrid_encoder is None:
            torch.set_num_threads(4)
            self.hybrid_encoder = AutoModel.from_pretrained(
                self.model_path, local_files_only=True
            ).eval()
        inputs = self.tokenizer(query, return_tensors="pt", padding=True,
                                truncation=True, max_length=512)
        with torch.inference_mode():
            cls = self.hybrid_encoder(**inputs).last_hidden_state[:, 0]
            batch = torch.nn.functional.normalize(cls, dim=1).to(self.device).repeat(90, 1)
            best = torch.full((90, 1000), -float("inf"), device=self.device)
            ids = torch.zeros((90, 1000), dtype=torch.long, device=self.device)
            for start in range(0, self.sense_count, 1000):
                chunk = self.corpus[start:start + 1000].float()
                values = torch.nn.functional.normalize(chunk, dim=1)
                scores, rows = torch.topk(batch @ values.T, min(len(chunk), 1000), dim=1)
                candidates = torch.cat((ids, rows + start), dim=1)
                best, order = torch.topk(torch.cat((best, scores), dim=1), 1000, dim=1)
                ids = torch.gather(candidates, 1, order)
        return {"indexSha256": self.index_hash, "rows": ids[0, :200].tolist()}

    def search(self, query, limit=10):
        started = time.perf_counter()
        rows, scores, latency = self.search_senses(query)
        seen = set()
        results = []
        for row, score in zip(rows, scores):
            item = self.metadata(int(row))
            if item["word"] in seen:
                continue
            seen.add(item["word"])
            item.update(rank=len(results)+1, score=float(score))
            results.append(item)
            if len(results) == limit:
                break
        latency["total"] = (time.perf_counter()-started)*1000
        return {"backend": "bge-m3-dense", "query": query, "results": results, "latencyMs": latency}

    @lru_cache(maxsize=256)
    def hints(self, answer, sense_id):
        if not hasattr(self, "sense_rows"):
            offsets = np.frombuffer(self.metadata_map, dtype="<u8", count=self.sense_count, offset=56)
            positions = offsets.astype(np.intp) + self.metadata_base
            raw = np.frombuffer(self.metadata_map, dtype=np.uint8)
            ids = raw[positions[:, None] + np.arange(8)].copy().view("<i8").ravel()
            self.sense_rows = {int(value): row for row, value in enumerate(ids)}
        row = self.sense_rows.get(sense_id)
        meaning = self.metadata(row) if row is not None else None
        query = meaning["definition"] if meaning else answer
        def key(word):
            return "".join(char for char in word.casefold() if char.isalnum())
        seen = {key(answer), key(meaning["word"]) if meaning else key(answer)}
        candidates = []
        for item in self.search(query, 20)["results"]:
            word = item["word"]
            canonical = key(word)
            if not canonical or canonical in seen or len(word.encode("utf-8")) > 63:
                continue
            seen.add(canonical)
            candidates.append({"word": word, "score": self.similarity(answer, word)})
        candidates.sort(key=lambda item: item["score"], reverse=True)
        if len(candidates) < 3:
            return []
        return [candidates[0], candidates[len(candidates) // 2], candidates[-1]]

    @lru_cache(maxsize=1024)
    def word_vector(self, text):
        return self.encode(text).cpu()

    def similarity(self, left, right):
        score = float((self.word_vector(left) * self.word_vector(right)).sum())
        return max(-1.0, min(1.0, score))

    def close(self):
        if self.metadata_map is not None: self.metadata_map.close()
        if self.metadata_file is not None: self.metadata_file.close()
