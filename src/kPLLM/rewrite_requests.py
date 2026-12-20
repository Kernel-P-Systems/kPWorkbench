"""Rewrite underspecified kP requests (terse, domain, conversational) into complete ones in the same style.

  python rewrite_requests.py prepare [--chunks 9]
      writes data/rewrite/items_<n>.jsonl: one line per model with its target and the requests to rewrite
  python rewrite_requests.py import
      reads data/rewrite/rewrites_<n>.jsonl ({"id", "key", "style", "text"}), replaces the prompts in data/pairs.jsonl
      (the original is kept as data/pairs.before_rewrite.jsonl) and marks them "rewritten": true
"""
import argparse
import json
import re
import shutil
from pathlib import Path

import synthesize
from build_dataset import INCLUDE_RE, PROVENANCE_RE, prompt_key

DATA = Path(__file__).parent / "data"
PAIRS, BACKUP, FOLDER = DATA / "pairs.jsonl", DATA / "pairs.before_rewrite.jsonl", DATA / "rewrite"
STYLES = ("terse", "domain", "conversational")


def read(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l]


def prepare(args):
    source = BACKUP if BACKUP.exists() else PAIRS
    items = []
    for r in read(source):
        if INCLUDE_RE.search(r["code"]):
            continue
        prompts = [{"key": prompt_key(p["text"]), "style": p["style"], "text": p["text"]} for p in r["prompts"] if p["style"] in STYLES]
        if prompts:
            items.append({"id": r["id"], "title": r["title"], "dialect": r["dialect"], "target": PROVENANCE_RE.sub("", r["code"]),
                          "requests": prompts})
    FOLDER.mkdir(parents=True, exist_ok=True)
    for old in FOLDER.glob("items_*.jsonl"):
        old.unlink()
    # balance chunks by target size so every reviewer gets a similar amount of code to read
    chunks = [[] for _ in range(args.chunks)]
    sizes = [0] * args.chunks
    for item in sorted(items, key=lambda i: -len(i["target"])):
        n = sizes.index(min(sizes))
        chunks[n].append(item)
        sizes[n] += len(item["target"])
    for n, chunk in enumerate(chunks, 1):
        (FOLDER / f"items_{n}.jsonl").write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in chunk), encoding="utf-8")
    print(f"{len(items)} models, {sum(len(i['requests']) for i in items)} requests in {args.chunks} files; "
          f"target chars per file {min(sizes)}..{max(sizes)}")


def import_rewrites(args):
    if not BACKUP.exists():
        shutil.copy(PAIRS, BACKUP)
    expected = {(i["id"], q["key"]): q["style"] for path in FOLDER.glob("items_*.jsonl") for i in read(path) for q in i["requests"]}
    new, problems = {}, []
    for path in sorted(FOLDER.glob("rewrites_*.jsonl")):
        for n, row in enumerate(read(path), 1):
            key = (row.get("id"), row.get("key"))
            if key not in expected:
                problems.append(f"{path.name}:{n}: unknown id/key {key}")
            elif row.get("style") != expected[key]:
                problems.append(f"{path.name}:{n}: style {row.get('style')} differs from {expected[key]}")
            elif len(str(row.get("text", "")).strip()) < 20:
                problems.append(f"{path.name}:{n}: empty rewrite")
            else:
                new[key] = row["text"].strip()

    records, replaced = read(BACKUP), 0
    for r in records:
        prompts, seen = [], set()
        for p in r["prompts"]:
            text = new.get((r["id"], prompt_key(p["text"])))
            if text:
                p = {"style": p["style"], "text": text, "rewritten": True}
                replaced += 1
            norm = re.sub(r"\W+", " ", p["text"].lower())
            if norm not in seen:
                seen.add(norm)
                prompts.append(p)
        r["prompts"] = prompts
    PAIRS.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    missing = [k for k in expected if k not in new]
    print(f"replaced {replaced} of {len(expected)} requests -> {PAIRS} (original kept in {BACKUP.name}); {len(missing)} missing")
    for p in problems:
        print(f"  rejected {p}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["prepare", "import"])
    ap.add_argument("--chunks", type=int, default=9)
    args = ap.parse_args()
    {"prepare": prepare, "import": import_rewrites}[args.command](args)
