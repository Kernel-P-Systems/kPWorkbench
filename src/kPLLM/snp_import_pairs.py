"""Prepare and import the natural-language requests for SNP systems.

  python snp_import_pairs.py prepare   write data/snp/to_describe.jsonl (authored representations that need requests)
  python snp_import_pairs.py import    read data/snp/pairs_batches/*.jsonl and write data/snp/pairs.jsonl

A batch line is {"id": "<record id>", "prompts": [{"style": "...", "text": "..."}]}. XML converted from another format shares
the neuron names, and therefore the requests, of the representation it came from.
"""
import json
import sys
from pathlib import Path

import synthesize

SNP = Path(__file__).parent / "data" / "snp"
RECORDS, TO_DESCRIBE, BATCHES, PAIRS = SNP / "records.jsonl", SNP / "to_describe.jsonl", SNP / "pairs_batches", SNP / "pairs.jsonl"


def read(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l]


def prepare():
    rows = [r for r in read(RECORDS) if r["origin"] == "authored"]
    rows.sort(key=lambda r: (r["system"], r["format"], r["id"]))
    TO_DESCRIBE.write_text("".join(json.dumps({k: r[k] for k in ("id", "system", "format", "variant", "code")}, ensure_ascii=False) + "\n"
                                   for r in rows), encoding="utf-8")
    print(f"{len(rows)} representations to describe -> {TO_DESCRIBE}")


def import_batches():
    records = {r["id"]: r for r in read(RECORDS)}
    prompts, problems = {}, []
    for path in sorted(BATCHES.glob("*.jsonl")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                if item["id"] not in records:
                    raise KeyError(f"unknown id {item['id']}")
                prompts[item["id"]] = synthesize.clean_prompts(item["prompts"])
            except (ValueError, KeyError, TypeError) as e:
                problems.append(f"{path.name}:{n}: {type(e).__name__}: {e}")
    out = []
    for r in records.values():
        source = prompts.get(r.get("names_of", r["id"]))
        if source:
            out.append({**r, "prompts": source})
    PAIRS.write_text("".join(json.dumps(o, ensure_ascii=False) + "\n" for o in out), encoding="utf-8")
    missing = [r["id"] for r in records.values() if r["origin"] == "authored" and r["id"] not in prompts]
    print(f"{len(prompts)} representations described, {len(out)} records with requests -> {PAIRS}; {len(missing)} authored ones missing")
    for p in problems:
        print(f"  rejected {p}")


if __name__ == "__main__":
    {"prepare": prepare, "import": import_batches}[sys.argv[1]]()
