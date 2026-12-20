"""Turn data/pairs.jsonl into chat-format train/val JSONL, split by model family.

Usage: python build_dataset.py [--val-fraction 0.15]
A family is a set of near-copies (SubsetSum_n_2..20, Pi_1..4, a model and its template, the same solver
with different parameters); it never spans the split. Models are grouped by similar title or similar code.
"""
import argparse
import difflib
import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).parent
PAIRS = HERE / "data" / "pairs.jsonl"
GENERATED = HERE / "data" / "generated.jsonl"
KP_GENERATED = HERE / "data" / "kp_generated_pairs.jsonl"
EXCLUDED = HERE / "data" / "excluded_prompts.jsonl"
INCLUDE_RE = re.compile(r"(?m)^\s*#include\b")
PROVENANCE_RE = re.compile(r"^\s*/\*\s*Translated from.*?\*/\s*", re.S)


def prompt_key(text):
    return hashlib.sha256(text.strip().encode()).hexdigest()[:16]


def excluded_prompts():
    """(record id, prompt key) pairs rejected by review, see audit_data.py."""
    if not EXCLUDED.exists():
        return set()
    return {(e["id"], e["prompt"]) for e in map(json.loads, EXCLUDED.read_text(encoding="utf-8").splitlines()) if e}

SYSTEM = {
    "kpl": "You write kP-Lingua (.kpl) code for kernel P systems. Reply with the code only.",
    "kplt": ("You write kP-Lingua template (.kplt) code for kernel P systems, using #define constants, "
             "$expr$ substitutions and index constraints. Reply with the code only."),
}


def family(title: str) -> str:
    return re.sub(r"[^a-z]", "", title.lower())


def family_roots(titles):
    """Map each family to the shortest other family it extends, so 'partitionproblemchinavariant' joins 'partitionproblem'."""
    names = sorted({family(t) for t in titles}, key=len)
    return {n: next((m for m in names if len(m) >= 5 and n.startswith(m)), n) for n in names}


def clusters(records, threshold=0.85):
    """Map each record id to a cluster key: records join when their titles or their code (minus comments) are alike."""
    parent = {r["id"]: r["id"] for r in records}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        parent[find(a)] = find(b)

    roots = family_roots(r["title"] for r in records)
    first_of_family = {}
    for r in records:
        union(r["id"], first_of_family.setdefault(roots[family(r["title"])], r["id"]))

    code = {r["id"]: re.sub(r"\s+", "", re.sub(r"/\*.*?\*/|//[^\n]*", "", r["code"], flags=re.S)) for r in records}
    for i, a in enumerate(records):
        for b in records[i + 1:]:
            sm = difflib.SequenceMatcher(None, code[a["id"]], code[b["id"]], autojunk=False)
            if sm.real_quick_ratio() > threshold and sm.quick_ratio() > threshold and sm.ratio() > threshold:
                union(a["id"], b["id"])
    return {r["id"]: find(r["id"]) for r in records}


def val_clusters(records, cluster_of, fraction):
    """Pick whole clusters, in a stable hash order, until they cover `fraction` of the models."""
    sizes = {}
    for r in records:
        sizes[cluster_of[r["id"]]] = sizes.get(cluster_of[r["id"]], 0) + 1
    chosen, covered = set(), 0
    for key in sorted(sizes, key=lambda k: hashlib.sha256(k.encode()).hexdigest()):
        if covered >= fraction * len(records):
            break
        chosen.add(key)
        covered += sizes[key]
    return chosen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--val-fraction", type=float, default=0.15)
    ap.add_argument("--include-generated", action="store_true",
                    help="also use data/generated.jsonl (kpw-verified, but the instructions are unreviewed)")
    ap.add_argument("--no-kp-generated", action="store_true", help="leave out data/kp_generated_pairs.jsonl (kp_generate.py)")
    ap.add_argument("--gen-prompts", type=int, default=2, help="detailed requests kept per generated model, plus its vague one")
    ap.add_argument("--holdout-families", type=int, default=2, help="generated families kept out of training")
    args = ap.parse_args()

    files = {"train": 0, "val": 0}
    rows = {"train": [], "val": []}
    lines = PAIRS.read_text(encoding="utf-8").splitlines()
    if args.include_generated and GENERATED.exists():
        lines += GENERATED.read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines if line]
    dropped = [r["title"] for r in records if INCLUDE_RE.search(r["code"])]
    records = [r for r in records if not INCLUDE_RE.search(r["code"])]
    excluded = excluded_prompts()
    cluster_of = clusters(records)
    held_out = val_clusters(records, cluster_of, args.val_fraction)
    for rec in records:
        rec["split"] = "val" if cluster_of[rec["id"]] in held_out else "train"

    generated = [] if args.no_kp_generated or not KP_GENERATED.exists() else \
        [json.loads(l) for l in KP_GENERATED.read_text(encoding="utf-8").splitlines() if l]
    stable = lambda text: int(hashlib.sha256(text.encode()).hexdigest(), 16)
    held_families = set(sorted({r["family"] for r in generated}, key=stable)[:args.holdout_families])
    seen_vague = set()
    for rec in generated:
        rec["split"] = "val" if rec["family"] in held_families else "train"
        detailed = [p for p in rec["prompts"] if p["style"] != "vague"]
        # a goal-level request leaves names open, so two models can share one; keep only the first
        vague = [p for p in rec["prompts"] if p["style"] == "vague" and p["text"] not in seen_vague]
        seen_vague.update(p["text"] for p in vague)
        rec["prompts"] = detailed[:args.gen_prompts] + vague

    for rec in records + generated:
        split = rec["split"]
        files[split] += 1
        code = PROVENANCE_RE.sub("", rec["code"])
        for p in rec["prompts"]:
            if (rec["id"], prompt_key(p["text"])) in excluded:
                continue
            rows[split].append({
                "messages": [
                    {"role": "system", "content": SYSTEM[rec["dialect"]]},
                    {"role": "user", "content": p["text"]},
                    {"role": "assistant", "content": code},
                ],
                "meta": {"id": rec["id"], "source": rec["source"], "style": p["style"],
                         "origin": rec.get("origin", "authored"), "family": rec.get("family")},
            })
    if generated:
        print(f"generated: {len(generated)} models, held-out families {sorted(held_families)}")
    if dropped:
        print(f"dropped {len(dropped)} models that #include other files: {sorted(set(dropped))}")

    for split, items in rows.items():
        path = HERE / "data" / f"{split}.jsonl"
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in items), encoding="utf-8")
        print(f"{split}: {files[split]} files, {len(items)} examples -> {path}")


if __name__ == "__main__":
    main()
