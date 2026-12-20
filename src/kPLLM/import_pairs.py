"""Import prompts written outside synthesize.py (for example by Copilot) into data/pairs.jsonl.

Input: data/pairs_batches/*.jsonl, one object per line: {"id": "<validated id>", "prompts": [{"style": "...", "text": "..."}]}
Usage: python import_pairs.py [--generator copilot]
"""
import argparse
import json

import synthesize

BATCHES = synthesize.HERE / "data" / "pairs_batches"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--generator", default="copilot")
    args = ap.parse_args()

    records = {}
    for line in synthesize.CORPUS.read_text(encoding="utf-8").splitlines():
        if line:
            r = json.loads(line)
            records[r["id"]] = r
    done = {json.loads(l)["id"] for l in synthesize.PAIRS.read_text(encoding="utf-8").splitlines() if l} \
        if synthesize.PAIRS.exists() else set()

    added, problems = 0, []
    with synthesize.PAIRS.open("a", encoding="utf-8") as out:
        for path in sorted(BATCHES.glob("*.jsonl")):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if not line.strip():
                    continue
                where = f"{path.name}:{n}"
                try:
                    item = json.loads(line)
                    rec = records[item["id"]]
                    prompts = synthesize.clean_prompts(item["prompts"])
                except (ValueError, KeyError, TypeError) as e:
                    problems.append(f"{where}: {type(e).__name__}: {e}")
                    continue
                if rec["id"] in done:
                    continue
                done.add(rec["id"])
                out.write(json.dumps({**rec, "prompts": prompts, "generator": args.generator}, ensure_ascii=False) + "\n")
                added += 1

    missing = len(records) - len(done)
    print(f"added {added}, {len(done)} of {len(records)} models have prompts, {missing} missing")
    for p in problems:
        print(f"  rejected {p}")


if __name__ == "__main__":
    main()
