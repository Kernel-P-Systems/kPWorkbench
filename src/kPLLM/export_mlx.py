"""Export the kP and SNP datasets as mlx-lm chat data, part of it in the `--prompt examples` format.

Usage: python export_mlx.py [--out data/mlx_v2] [--examples-fraction 0.5] [--k 2] [--max-chars 3000] [--budget 8000] [--val-size 200]
A share of the records gets the request wrapped with k retrieved examples, exactly as `evaluate.py --prompt examples`
builds it at inference. Examples come from the training split only and never show the record's own target
(for SNP: no representation of the same system).
"""
import argparse
import hashlib
import json
import random
import re
from pathlib import Path

import generate
import generate_snp

DATA = Path(__file__).parent / "data"


def read(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l]


def chosen(rec, fraction):
    key = rec["meta"]["id"] + rec["messages"][1]["content"]
    return int(hashlib.sha256(key.encode()).hexdigest(), 16) % 1000 < fraction * 1000


def squash(code):
    return re.sub(r"\s+", "", code)


def overlaps(a, b):
    """One code contains the other (pool entries keep headers that the dataset strips)."""
    return a in b or b in a


def clean_pool(pool, train_ids, val_only):
    """Training-split entries that do not contain any validation-only answer."""
    return [{**e, "squashed": squash(e["code"])} for e in pool
            if e["id"] in train_ids and not any(t in squash(e["code"]) for t in val_only)]


def fit(build, shots, target, budget):
    """Fewer examples until prompt + answer fit the character budget (about 3 characters per token)."""
    while shots and len(build(shots)) + len(target) > budget:
        shots = shots[:-1]
    return build(shots), bool(shots)


def kp_rows(split, pool, args):
    rows, wrapped = [], 0
    for rec in read(DATA / f"{split}.jsonl"):
        system, request, target = (m["content"] for m in rec["messages"])
        if chosen(rec, args.examples_fraction):
            dialect = "kplt" if "template" in system else "kpl"
            own = squash(target)
            shots = generate.retrieve([e for e in pool if not overlaps(own, e["squashed"])], request, args.k, args.max_chars)
            request, used = fit(lambda s: generate.build_prompt(request, s, dialect), shots, target, args.budget)
            wrapped += used
        rows.append({"messages": [{"role": "system", "content": system}, {"role": "user", "content": request},
                                  {"role": "assistant", "content": target}], "suite": "kp"})
    return rows, wrapped


def snp_rows(split, pool, args):
    rows, wrapped = [], 0
    for rec in read(DATA / "snp" / f"{split}.jsonl"):
        system, user, target = (m["content"] for m in rec["messages"])
        if chosen(rec, args.examples_fraction):
            request, fmt = user.rsplit("\n\nOutput format:", 1)[0], rec["meta"]["format"]
            title = re.sub(r"_(indexed|descriptive)$", "", rec["meta"]["system"])
            own = squash(target)
            candidates = [e for e in pool if e["format"] == fmt and e["title"] != title and not overlaps(own, e["squashed"])]
            shots = generate.retrieve(candidates, request, args.k, args.max_chars)
            user, used = fit(lambda s: generate_snp.build_prompt(request, s, fmt), shots, target, args.budget)
            wrapped += used
        rows.append({"messages": [{"role": "system", "content": system}, {"role": "user", "content": user},
                                  {"role": "assistant", "content": target}], "suite": "snp"})
    return rows, wrapped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=DATA / "mlx_v2")
    ap.add_argument("--examples-fraction", type=float, default=0.5)
    ap.add_argument("--k", type=int, default=2)
    ap.add_argument("--max-chars", type=int, default=3000, help="longest example code shown")
    ap.add_argument("--budget", type=int, default=8000, help="characters of prompt + answer when examples are added")
    ap.add_argument("--val-size", type=int, default=200, help="fixed validation subset (40%% kP, 60%% SNP)")
    args = ap.parse_args()

    kp_ids = {r["meta"]["id"] for r in read(DATA / "train.jsonl")}
    snp_ids = {r["meta"]["id"] for r in read(DATA / "snp" / "train.jsonl")}
    targets = lambda path: {squash(r["messages"][2]["content"]) for r in read(path)}
    # short answers (a few neurons) are too generic to count as leaks
    val_only = {t for t in (targets(DATA / "val.jsonl") | targets(DATA / "snp" / "val.jsonl"))
                - targets(DATA / "train.jsonl") - targets(DATA / "snp" / "train.jsonl") if len(t) > 80}
    kp_pool = clean_pool(generate.load_examples(), kp_ids, val_only)
    snp_pool = clean_pool(generate_snp.load_examples(), snp_ids, val_only)
    print(f"retrieval pools (training split, no validation answers): kP {len(kp_pool)}, SNP {len(snp_pool)}")

    splits = {}
    for split in ("train", "val"):
        kp, kp_wrapped = kp_rows(split, kp_pool, args)
        snp, snp_wrapped = snp_rows(split, snp_pool, args)
        print(f"{split}: kP {len(kp)} ({kp_wrapped} with examples), SNP {len(snp)} ({snp_wrapped} with examples)")
        splits[split] = (kp, snp)

    rng = random.Random(0)
    train = [r for part in splits["train"] for r in part]
    rng.shuffle(train)
    n_kp = round(args.val_size * 0.4)
    val = rng.sample(splits["val"][0], min(n_kp, len(splits["val"][0]))) + \
        rng.sample(splits["val"][1], min(args.val_size - n_kp, len(splits["val"][1])))
    args.out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("train", train), ("valid", val)):
        (args.out / f"{name}.jsonl").write_text("".join(json.dumps({"messages": r["messages"]}, ensure_ascii=False) + "\n"
                                                        for r in rows), encoding="utf-8")
    print(f"-> {args.out}: train {len(train)}, valid {len(val)}")


if __name__ == "__main__":
    main()
