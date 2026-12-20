"""Turn data/snp/pairs.jsonl (authored) and generated_pairs.jsonl (snp_generate.py) into chat-format train/val JSONL.

Usage: python snp_build_dataset.py [--val-fraction 0.2] [--gen-prompts 2] [--holdout-families 1] [--no-generated]
Authored systems are split by system. Generated ones hold out whole families (the model never sees them in training)
plus 10% of the remaining systems. Every representation of a system stays on the same side.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path

from build_dataset import prompt_key


def excluded_prompts(path):
    if not path.exists():
        return set()
    return {(e["id"], e["prompt"]) for e in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if e}

SNP = Path(__file__).parent / "data" / "snp"

FORMAT_NAMES = {
    "pli": "P-Lingua (.pli, @model<spiking_psystems>)",
    "xml": "kPWorkbench SNP XML (<snpSystem>)",
    "snapse": "Snapse (.snapse)",
    "up": "UPSimulator (.txt)",
}
SYSTEM = ("You write spiking neural P system descriptions that kPWorkbench translates to kP-Lingua. "
          "Reply with the description only, in the requested output format.")


def user_message(request, fmt):
    return f"{request}\n\nOutput format: {FORMAT_NAMES[fmt]}"


def val_systems(records, fraction):
    """Whole systems in a stable hash order until they cover `fraction` of the records."""
    sizes = {}
    for r in records:
        sizes[r["system_id"]] = sizes.get(r["system_id"], 0) + 1
    chosen, covered = set(), 0
    for key in sorted(sizes, key=lambda k: hashlib.sha256(k.encode()).hexdigest()):
        if covered >= fraction * len(records):
            break
        chosen.add(key)
        covered += sizes[key]
    return chosen


def stable(text):
    return int(hashlib.sha256(text.encode()).hexdigest(), 16)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--val-fraction", type=float, default=0.2, help="share of authored records held out")
    ap.add_argument("--gen-prompts", type=int, default=2, help="detailed requests kept per generated representation, plus its goal one")
    ap.add_argument("--holdout-families", type=int, default=1, help="generated families kept out of training")
    ap.add_argument("--no-generated", action="store_true")
    args = ap.parse_args()

    read = lambda name: [json.loads(l) for l in (SNP / name).read_text(encoding="utf-8").splitlines() if l]
    authored = read("pairs.jsonl")
    generated = [] if args.no_generated or not (SNP / "generated_pairs.jsonl").exists() else read("generated_pairs.jsonl")
    held_out = val_systems(authored, args.val_fraction)
    families = sorted({r["system_id"] for r in generated}, key=stable)
    held_families = set(families[:args.holdout_families])
    excluded = excluded_prompts(SNP / "excluded_prompts.jsonl")

    rows = {"train": [], "val": []}
    systems = {"train": set(), "val": set()}
    for r in authored + generated:
        if r["origin"] == "generated":
            structure = re.sub(r"_(indexed|descriptive)$", "", r["system"])
            split = "val" if r["system_id"] in held_families or stable(structure) % 100 < 10 else "train"
            detailed = [p for p in r["prompts"] if p["style"] != "goal"]
            goal = [p for p in r["prompts"] if p["style"] == "goal"]
            prompts = sorted(detailed, key=lambda p: stable(r["id"] + p["style"]))[:args.gen_prompts] + goal
        else:
            split = "val" if r["system_id"] in held_out else "train"
            prompts = r["prompts"]
        prompts = [p for p in prompts if (r.get("names_of", r["id"]), prompt_key(p["text"])) not in excluded]
        systems[split].add(r["system"])
        for p in prompts:
            rows[split].append({
                "messages": [{"role": "system", "content": SYSTEM},
                             {"role": "user", "content": user_message(p["text"], r["format"])},
                             {"role": "assistant", "content": r["code"]}],
                "meta": {"id": r["id"], "system": r["system"], "format": r["format"], "origin": r["origin"],
                         "variant": r.get("variant"), "style": p["style"]}})
    for split, items in rows.items():
        (SNP / f"{split}.jsonl").write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items), encoding="utf-8")
        origins = {o: sum(i["meta"]["origin"] == o for i in items) for o in ("generated", "authored")}
        print(f"{split}: {len(systems[split])} systems, {len(items)} examples (authored {origins['authored']}, generated {origins['generated']})")
    print(f"held-out generated families: {sorted(held_families)}")


if __name__ == "__main__":
    main()
