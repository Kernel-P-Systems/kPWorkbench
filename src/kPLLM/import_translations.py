"""Add the translations in data/translated/ to data/harvest.jsonl after re-validating them with kpw.

Each translation is <slug>.kpl or <slug>.kplt plus <slug>.json (source, license, fidelity, notes).
Usage: python import_translations.py [--steps 20]
Then run collect.py, validate.py and synthesize.py (or import_pairs.py) as usual.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path

import validate
from harvest import OUT as HARVEST

TRANSLATED = Path(__file__).parent / "data" / "translated"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=20)
    args = ap.parse_args()

    records = {}
    if HARVEST.exists():
        for line in HARVEST.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            records[r["id"]] = r

    added, problems = 0, []
    for meta_path in sorted(TRANSLATED.glob("*.json")):
        slug, meta = meta_path.stem, json.loads(meta_path.read_text(encoding="utf-8"))
        code_path = next((p for ext in (".kpl", ".kplt") if (p := TRANSLATED / f"{slug}{ext}").exists()), None)
        if meta.get("fidelity") == "skipped" or code_path is None:
            problems.append(f"{slug}: no translation ({meta.get('fidelity')}: {meta.get('notes', '')[:80]})")
            continue
        code = code_path.read_text(encoding="utf-8").strip()
        rec = {"id": "x", "dialect": code_path.suffix[1:], "code": code, "source": ""}
        res = validate.simulate(rec, validate.DEFAULT_KPW, 60, args.steps, 1)
        if res["status"] != "ok":
            problems.append(f"{slug}: kpw {res['status']}: {res['message'][:120]}")
            continue
        key = hashlib.sha256(re.sub(r"\s+", "", code).encode()).hexdigest()[:12]
        records[key] = {
            "id": key, "dialect": rec["dialect"], "title": slug, "folder": "translated", "code": code,
            "kind": "translation", "fragment": False, "confidence": "high",
            "origins": [{"origin": "translation", "location": meta["source"], "license": meta.get("license"),
                         "fidelity": meta.get("fidelity"), "notes": meta.get("notes")}]}
        added += 1

    HARVEST.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records.values()), encoding="utf-8")
    print(f"imported {added} translations; {len(records)} records in {HARVEST.name}")
    for p in problems:
        print(f"  not imported: {p}")


if __name__ == "__main__":
    main()
