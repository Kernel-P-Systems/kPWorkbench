"""Review a sample of request/target pairs for faithfulness (does the request fully and correctly specify the target?).

  python audit_data.py prepare [--kp 45] [--snp 30] [--generated 10]
      writes data/audit/{kp,snp}_items_<n>.jsonl: every example flagged by verify_data.py plus a random sample
  python audit_data.py import
      reads data/audit/verdicts_*.jsonl ({"key", "verdict": ok|incomplete|wrong, "problem"}), prints the estimated
      error rates and writes the rejected prompts to data/excluded_prompts.jsonl and data/snp/excluded_prompts.jsonl,
      which build_dataset.py and snp_build_dataset.py skip
"""
import argparse
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from build_dataset import prompt_key

DATA = Path(__file__).parent / "data"
AUDIT = DATA / "audit"
CHUNK = 15


def read(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l] if path.exists() else []


def flagged(suite):
    return {(f["split"], f["index"]) for f in read(DATA / "verify_report.jsonl") if f["suite"] == suite and f["check"] == "match"}


def write_chunks(name, items):
    for old in AUDIT.glob(f"{name}_items_*.jsonl"):
        old.unlink()
    for n in range(0, len(items), CHUNK):
        (AUDIT / f"{name}_items_{n // CHUNK + 1}.jsonl").write_text(
            "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items[n:n + CHUNK]), encoding="utf-8")
    print(f"{name}: {len(items)} items in {(len(items) + CHUNK - 1) // CHUNK} files")


def prepare_rewritten(args, rng):
    """Round 2: a fresh sample of rewritten kP requests, the same number per style."""
    rewritten = {(r["id"], prompt_key(p["text"])) for r in read(DATA / "pairs.jsonl") for p in r["prompts"] if p.get("rewritten")}
    kp = [ex for s in ("train", "val") for ex in read(DATA / f"{s}.jsonl")
          if (ex["meta"]["id"], prompt_key(ex["messages"][1]["content"])) in rewritten]
    by_style = defaultdict(list)
    for ex in kp:
        by_style[ex["meta"]["style"]].append(ex)
    chosen = [ex for style in sorted(by_style) for ex in rng.sample(by_style[style], min(len(by_style[style]), args.kp // len(by_style)))]
    write_chunks("kp_r2", [{"key": f"kp|{ex['meta']['id']}|{prompt_key(ex['messages'][1]['content'])}", "style": ex["meta"]["style"],
                            "flagged": False, "round": 2, "dialect": "kplt" if "kplt" in ex["messages"][0]["content"] else "kpl",
                            "request": ex["messages"][1]["content"], "target": ex["messages"][2]["content"]} for ex in chosen])


def prepare(args):
    AUDIT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)
    if args.rewritten:
        return prepare_rewritten(args, rng)

    kp = [dict(ex, split=s, index=i) for s in ("train", "val") for i, ex in enumerate(read(DATA / f"{s}.jsonl"))]
    marked = flagged("kp")
    chosen = [ex for ex in kp if (ex["split"], ex["index"]) in marked]
    rest = [ex for ex in kp if (ex["split"], ex["index"]) not in marked]
    chosen += rng.sample(rest, max(0, min(len(rest), args.kp - len(chosen))))
    write_chunks("kp", [{"key": f"kp|{ex['meta']['id']}|{prompt_key(ex['messages'][1]['content'])}", "style": ex["meta"]["style"],
                         "flagged": (ex["split"], ex["index"]) in marked, "dialect": "kplt" if "kplt" in ex["messages"][0]["content"] else "kpl",
                         "request": ex["messages"][1]["content"], "target": ex["messages"][2]["content"]} for ex in chosen])

    authored = read(DATA / "snp" / "pairs.jsonl")
    by_id = {r["id"]: r for r in authored}
    marked_snp = flagged("snp")
    snp_examples = [dict(ex, split=s, index=i) for s in ("train", "val") for i, ex in enumerate(read(DATA / "snp" / f"{s}.jsonl"))]
    flagged_ids = {ex["meta"]["id"] for ex in snp_examples if (ex["split"], ex["index"]) in marked_snp}
    units = []
    for r in authored:
        if r["origin"] != "authored":
            continue
        for p in r["prompts"]:
            units.append({"key": f"snp|{r['id']}|{prompt_key(p['text'])}", "style": p["style"], "origin": "authored",
                          "flagged": any(by_id.get(i, {}).get("names_of", i) == r["id"] for i in flagged_ids),
                          "format": r["format"], "request": p["text"], "target": r["code"]})
    picked = [u for u in units if u["flagged"]]
    picked += rng.sample([u for u in units if not u["flagged"]], max(0, args.snp - len(picked)))
    generated = read(DATA / "snp" / "generated_pairs.jsonl")
    for r in rng.sample(generated, args.generated):
        p = rng.choice(r["prompts"])
        picked.append({"key": f"snp|{r['id']}|{prompt_key(p['text'])}", "style": p["style"], "origin": "generated",
                       "flagged": False, "format": r["format"], "request": p["text"], "target": r["code"]})
    write_chunks("snp", picked)


def import_verdicts(args):
    items = {i["key"]: i for path in AUDIT.glob("*_items_*.jsonl") for i in read(path)}
    verdicts = {v["key"]: v for path in sorted(AUDIT.glob("verdicts_*.jsonl")) for v in read(path)}
    missing = [k for k in items if k not in verdicts]
    excluded = defaultdict(list)
    stats = defaultdict(Counter)
    for key, v in verdicts.items():
        item = items.get(key)
        if item is None:
            print(f"  unknown key in verdicts: {key}")
            continue
        suite, record_id, prompt = key.split("|")
        group = f"{suite} {item.get('origin', 'kp')} {'flagged' if item['flagged'] else 'random'} round {item.get('round', 1)}"
        stats[group][v["verdict"]] += 1
        stats[f"{suite} round {item.get('round', 1)} style={item['style']}"][v["verdict"]] += 1
        if v["verdict"] != "ok":
            excluded[suite].append({"id": record_id, "prompt": prompt, "verdict": v["verdict"], "problem": v.get("problem", "")})
    for group in sorted(stats):
        c = stats[group]
        total = sum(c.values())
        print(f"  {group:40} n={total:3}  ok {c['ok'] / total:4.0%}  incomplete {c['incomplete']:3}  wrong {c['wrong']:3}")
    for suite, path in (("kp", DATA / "excluded_prompts.jsonl"), ("snp", DATA / "snp" / "excluded_prompts.jsonl")):
        path.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in excluded[suite]), encoding="utf-8")
        print(f"{len(excluded[suite])} {suite} prompts excluded -> {path}")
    if missing:
        print(f"{len(missing)} items have no verdict yet")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["prepare", "import"])
    ap.add_argument("--kp", type=int, default=45)
    ap.add_argument("--snp", type=int, default=30)
    ap.add_argument("--generated", type=int, default=10)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--rewritten", action="store_true", help="prepare: round 2, sample only rewritten kP requests")
    args = ap.parse_args()
    {"prepare": prepare, "import": import_verdicts}[args.command](args)
