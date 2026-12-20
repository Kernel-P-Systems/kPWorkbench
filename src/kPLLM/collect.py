"""Filter data/harvest.jsonl (see harvest.py) into data/corpus.jsonl for prompt synthesis.

Usage: python collect.py [--min-bytes 100] [--include-low]
"""
import argparse
import json
from pathlib import Path

DATA = Path(__file__).parent / "data"
HARVEST = DATA / "harvest.jsonl"
OUT = DATA / "corpus.jsonl"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-bytes", type=int, default=100,
                    help="skip tiny files; they are include fragments, not complete models")
    ap.add_argument("--include-low", action="store_true",
                    help="keep low-confidence records mined from PDFs/HTML (validate them with kpw first)")
    args = ap.parse_args()

    records, skipped = [], []
    for line in HARVEST.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        where = r["origins"][0]["location"]
        if r["fragment"]:
            skipped.append((where, "fragment"))
        elif r["confidence"] == "low" and not args.include_low:
            skipped.append((where, "low confidence"))
        elif len(r["code"].encode()) < args.min_bytes:
            skipped.append((where, "too small"))
        else:
            records.append({**{k: r[k] for k in ("id", "dialect", "title", "folder", "code", "kind")},
                            "source": where})

    with OUT.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    print(f"kept {len(records)} of {len(records) + len(skipped)} -> {OUT}")
    for where, why in skipped:
        print(f"  skipped {where}: {why}")


if __name__ == "__main__":
    main()
