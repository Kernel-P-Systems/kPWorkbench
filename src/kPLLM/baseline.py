"""Baseline runs where Copilot subagents play the model (no API key needed).

  python baseline.py prepare SUITE [VARIANT..] write prompt files for the variants (default all) under data/baseline/SUITE/
  python baseline.py check FILE DIALECT       run the same kpw check generate.py uses on one answer file
  python baseline.py run FILE DIALECT STEPS   simulate STEPS steps (seed 1) and print the last configurations
  python baseline.py review FILE DIALECT     print the simulation report the generator's reviewer sees (3 seeds, 30 steps)
  python baseline.py collect SUITE VARIANT    assemble data/baseline/SUITE/VARIANT/answers.jsonl for evaluate.py --answers

SUITE is guided, domain or snp (DIALECT snp for SNP answers). Variants: A = 3 retrieved examples + up to 4 check-and-repair rounds,
B = no examples, one shot, C = 3 retrieved examples, one shot, D = A plus simulate-and-review.
"""
import importlib
import json
import sys
from pathlib import Path

import generate
import validate

BASE = Path(__file__).parent / "data" / "baseline"
VARIANTS = {"A": 3, "B": 0, "C": 3, "D": 3, "E": 0}
SUITES = {"guided": "eval_tasks", "domain": "eval_domain", "snp": "eval_snp"}


def tasks_of(suite):
    return importlib.import_module(SUITES[suite]).TASKS


def prepare(suite, only=()):
    if suite == "snp":
        import generate_snp as gen
        examples = gen.load_examples()
        pick = lambda task, k: gen.pick_examples(examples, task["instruction"], k, "auto")
        prompt = lambda task, shots: f"{gen.SYSTEM}\n\n=====\n\n{gen.build_prompt(task['instruction'], shots)}\n"
    else:
        examples = generate.load_examples()
        pick = lambda task, k: generate.retrieve(examples, task["instruction"], k)
        prompt = lambda task, shots: f"{generate.SYSTEM}\n\n=====\n\n{generate.build_prompt(task['instruction'], shots, task['dialect'])}\n"
    tasks = tasks_of(suite)
    for variant, k in VARIANTS.items():
        if only and variant not in only:
            continue
        for sub in ("prompts", "answers"):
            (BASE / suite / variant / sub).mkdir(parents=True, exist_ok=True)
        for task in tasks:
            shots = pick(task, k) if k else []
            (BASE / suite / variant / "prompts" / f"{task['id']}.txt").write_text(prompt(task, shots), encoding="utf-8")
    print(f"prompts for {len(tasks)} {suite} tasks written to {BASE / suite}")


def check(path, dialect):
    code = generate.extract_code(Path(path).read_text(encoding="utf-8"))
    if dialect == "snp":
        import generate_snp
        _, _, error = generate_snp.check(code, "auto", validate.DEFAULT_KPW, 60)
    else:
        _, error = generate.check(code, dialect, validate.DEFAULT_KPW, 60)
    print("OK" if error is None else f"REJECTED: {error}")


def run(path, dialect, steps):
    code = generate.extract_code(Path(path).read_text(encoding="utf-8"))
    res = validate.simulate({"id": "run", "dialect": dialect, "code": code, "source": ""},
                            validate.DEFAULT_KPW, 60, int(steps), 1)
    print(res["status"], res["message"])
    print(res["output"][-3000:])


def review(path, dialect):
    code = generate.extract_code(Path(path).read_text(encoding="utf-8"))
    if dialect == "snp":
        import generate_snp
        _, kpl, error = generate_snp.check(code, "auto", validate.DEFAULT_KPW, 60)
        print(error or generate_snp.simulation_report(kpl, validate.DEFAULT_KPW))
        return
    print(generate.simulation_report(code, dialect, validate.DEFAULT_KPW))


def collect(suite, variant):
    rows = []
    for task in tasks_of(suite):
        path = BASE / suite / variant / "answers" / f"{task['id']}.txt"
        code = generate.extract_code(path.read_text(encoding="utf-8")) if path.exists() else ""
        rows.append({"id": task["id"], "code": code})
    out = BASE / suite / variant / "answers.jsonl"
    out.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    print(f"{sum(bool(r['code']) for r in rows)}/{len(rows)} answers -> {out}")


if __name__ == "__main__":
    {"prepare": lambda: prepare(sys.argv[2], sys.argv[3:]), "check": lambda: check(sys.argv[2], sys.argv[3]),
     "run": lambda: run(sys.argv[2], sys.argv[3], sys.argv[4]), "review": lambda: review(sys.argv[2], sys.argv[3]),
     "collect": lambda: collect(sys.argv[2], sys.argv[3])}[sys.argv[1]]()
