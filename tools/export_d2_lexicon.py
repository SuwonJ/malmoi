"""Export D2 typography metadata from the local Urimalsaem JSON files."""

import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    files = sorted(args.source.glob("*.json"))
    if not files:
        parser.error("source must contain Urimalsaem JSON files")
    with TemporaryDirectory(dir=args.output.parent) as directory:
        database = Path(directory) / "lexicon.sqlite3"
        with sqlite3.connect(database) as db:
            db.execute("CREATE TABLE entries (sense_id INTEGER NOT NULL, definition_hash BLOB NOT NULL, word TEXT NOT NULL, pos TEXT NOT NULL, PRIMARY KEY (sense_id, definition_hash, word, pos))")
            for path in files:
                with path.open(encoding="utf-8-sig") as stream:
                    items = json.load(stream)["channel"]["item"]
                rows = []
                for item in items:
                    word = (item.get("wordinfo") or {}).get("word")
                    sense = item.get("senseinfo") or {}
                    if word and sense.get("definition"):
                        definition_hash = hashlib.sha256(sense["definition"].encode()).digest()
                        rows.append((int(item["target_code"]), definition_hash, word, sense.get("pos") or ""))
                db.executemany("INSERT OR IGNORE INTO entries VALUES (?, ?, ?, ?)", rows)
        database.replace(args.output)


if __name__ == "__main__":
    main()
