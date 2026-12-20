"""Score kP-Lingua models against eval_tasks.py by simulating them with kpw.

Usage:
  python evaluate.py --self-test                    # reference solutions must satisfy their own checks
  python evaluate.py --answers answers.jsonl        # {"id": ..., "code": ...} per line, produced elsewhere
  python evaluate.py --generate [--provider P --model M --k 3 --max-rounds 4]
  python evaluate.py --generate --prompt short ...     # fine-tuned models: training prompt format, no primer or examples
  python evaluate.py --generate --prompt examples ...  # fine-tuned models: training instruction plus retrieved examples
Options: --label NAME (results go to data/eval_<label>.jsonl), --tasks id1,id2
Per task: parse ok, fraction of checks passed, all checks passed (and right dialect).
"""
import argparse
import importlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import validate
from harvest import TEMPLATE_RE

SUITES = {"guided": "eval_tasks", "domain": "eval_domain", "snp": "eval_snp"}
SEEDS = (1, 2, 3, 4, 5)
DATA = Path(__file__).parent / "data"
HEADER_RE = re.compile(r"^(Initial Configuration|Configuration #\d+)\s*$")
INSTANCE_RE = re.compile(r"^#(\d+)\s+(?:([^\s\[]+)\s+)?\[([^\]]*)\]\s+\{([^}]*)\}\s+Links to #:\s*(.*)$")


def parse_multiset(text):
    counts = {}
    for item in filter(None, (s.strip() for s in text.split(","))):
        m = re.match(r"^(\d*)([A-Za-z].*)$", item)
        if m:
            counts[m.group(2)] = counts.get(m.group(2), 0) + int(m.group(1) or 1)
    return counts


def parse_configs(output):
    """Return every configuration in kpw's output (initial first); a config is a list of instance dicts."""
    configs, current, type_name = [], None, None
    for line in output.splitlines():
        line = line.strip()
        if HEADER_RE.match(line):
            current = []
            configs.append(current)
        elif current is not None and line.startswith("TYPE "):
            type_name = line[5:].strip()
        elif current is not None:
            m = INSTANCE_RE.match(line)
            if m:
                links = [int(i) for i in re.findall(r"\d+", m.group(5))]
                current.append({"id": int(m.group(1)), "name": m.group(2), "type": type_name,
                                "status": m.group(3), "objects": parse_multiset(m.group(4)), "links": links})
    return configs


def parse_output(output):
    """Return (initial config, final config, halted)."""
    configs = parse_configs(output)
    if not configs:
        return [], [], False
    return configs[0], configs[-1], "System halted" in output


def select(config, check):
    if "instance" in check:
        return [i for i in config if i["name"] == check["instance"]]
    wanted = check.get("status", "Active")
    return [i for i in config if i["type"] == check["type"] and wanted in i["status"]]


def run_check(check, initial, final, halted):
    kind = check["kind"]
    if kind == "halts":
        return halted == check.get("expect", True), f"halted={halted}"
    config = initial if check.get("when") == "initial" else final
    if kind == "object":
        chosen = select(config, check)
        total = sum(i["objects"].get(check["name"], 0) for i in chosen)
        ok = {"==": total == check["count"], ">=": total >= check["count"], "<=": total <= check["count"]}[check["op"]]
        ok = ok and (bool(chosen) or "type" in check)  # a missing named instance never passes
        return ok, f"{check['name']} in {check.get('instance') or check['type']}: {total} (want {check['op']} {check['count']})" + ("" if chosen else " [instance missing]")
    if kind == "instances":
        n = len(select(config, check))
        return n == check["count"], f"{n} active {check['type']} instances (want {check['count']})"
    if kind == "status":
        found = select(config, {"instance": check["instance"]})
        ok = bool(found) and all(check["status"] in i["status"] for i in found)
        return ok, f"{check['instance']}: {[i['status'] for i in found] or 'missing'} (want {check['status']})"
    if kind == "linked":
        a = next((i for i in config if i["name"] == check["a"]), None)
        b = next((i for i in config if i["name"] == check["b"]), None)
        linked = bool(a and b and b["id"] in a["links"])
        return linked == check.get("expect", True), f"{check['a']}-{check['b']} linked={linked}"
    raise ValueError(f"unknown check kind {kind}")


def snp_to_kpl(code):
    """Translate an SNP description in any supported format; returns (format, kP-Lingua or None, log)."""
    import tempfile
    import snp_collect
    for fmt, ext in (("xml", ".xml"), ("pli", ".pli"), ("snapse", ".snapse"), ("up", ".txt")):
        if snp_collect.detect_format(Path("x" + ext), code) == fmt:
            with tempfile.TemporaryDirectory(prefix="eval_snp_") as t:
                path = Path(t) / f"answer{ext}"
                path.write_text(code, encoding="utf-8")
                _, kpl, log = snp_collect.translate(path, fmt)
            return fmt, kpl, log
    return None, None, "not an SNP description in a supported format"


def score(task, code, kpw, timeout):
    """kpw picks random targets for seed 0, so a model must pass under every seed in SEEDS; the worst run counts."""
    if task.get("snp"):
        fmt, kpl, log = snp_to_kpl(code)
        out = {"id": task["id"], "difficulty": task["difficulty"], "status": "ok", "dialect_ok": fmt is not None, "format": fmt,
               "passed": 0, "total": len(task["checks"]), "failures": [], "flaky": False, "code": code}
        if not kpl:
            out.update(status="translate_failed", failures=[log[-300:]])
            return out
        run_code = kpl
    else:
        out = None
        run_code = code
    dialect = "kplt" if TEMPLATE_RE.search(run_code) else "kpl"
    out = out or {"id": task["id"], "difficulty": task["difficulty"], "status": "ok",
                  "dialect_ok": dialect == task["dialect"], "passed": 0,
                  "total": len(task["checks"]), "failures": [], "flaky": False, "code": code}
    runs = []
    for seed in SEEDS:
        res = validate.simulate({"id": task["id"], "dialect": dialect, "code": run_code, "source": ""},
                                kpw, timeout, task["steps"], seed)
        if res["status"] != "ok":
            out.update(status=res["status"], failures=[res["message"][:300]])
            return out
        initial, final, halted = parse_output(res["output"])
        results = [run_check(check, initial, final, halted) for check in task["checks"]]
        runs.append((sum(ok for ok, _ in results), [detail for ok, detail in results if not ok]))
    worst = min(runs, key=lambda r: r[0])
    out.update(passed=worst[0], failures=worst[1], flaky=len({r[0] for r in runs}) > 1)
    return out


def summarize(results):
    groups = defaultdict(list)
    for r in results:
        groups[r["difficulty"]].append(r)
        groups["all"].append(r)
    print(f"{'':8}{'n':>4}{'parse':>8}{'checks':>8}{'all pass':>10}")
    for name in ("easy", "medium", "hard", "domain", "snp", "all"):
        rs = groups.get(name)
        if rs:
            parse = sum(r["status"] == "ok" for r in rs) / len(rs)
            checks = sum(r["passed"] / r["total"] for r in rs) / len(rs)
            full = sum(r["passed"] == r["total"] and r["dialect_ok"] for r in rs) / len(rs)
            print(f"{name:8}{len(rs):>4}{parse:>8.0%}{checks:>8.0%}{full:>10.0%}")


def main():
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--self-test", action="store_true")
    mode.add_argument("--answers", type=Path)
    mode.add_argument("--generate", action="store_true")
    ap.add_argument("--label", default=None)
    ap.add_argument("--suite", choices=SUITES, default="guided")
    ap.add_argument("--tasks", help="comma-separated task ids")
    ap.add_argument("--kpw", type=Path, default=validate.DEFAULT_KPW)
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--provider", default="anthropic")
    ap.add_argument("--model")
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--max-rounds", type=int, default=4)
    ap.add_argument("--no-review", action="store_true", help="with --generate: skip the simulate-and-review step")
    ap.add_argument("--snp-format", choices=["auto", "xml", "pli", "snapse", "up"], default="auto",
                    help="with --generate --suite snp: description format to ask for")
    ap.add_argument("--prompt", choices=["full", "short", "examples"], default="full",
                    help="with --generate: full = primer + retrieved examples; short = the fine-tuning format (ignores --k); "
                         "examples = fine-tuning instruction + retrieved examples")
    args = ap.parse_args()
    short = args.prompt == "short"

    tasks = [t for t in importlib.import_module(SUITES[args.suite]).TASKS if not args.tasks or t["id"] in args.tasks.split(",")]
    if args.self_test:
        solve = lambda t: t["reference"]
        label = args.label or "selftest"
    elif args.answers:
        answers = {json.loads(l)["id"]: json.loads(l)["code"] for l in args.answers.read_text(encoding="utf-8").splitlines() if l}
        solve = lambda t: answers.get(t["id"], "")
        label = args.label or args.answers.stem
    else:
        import synthesize
        model = args.model or synthesize.DEFAULT_MODELS[args.provider]
        llm = synthesize.text_caller(args.provider, model)
        if args.suite == "snp":
            import generate_snp as gen
            examples = gen.load_examples() if args.k and not short else []
            pick = lambda t: gen.pick_examples(examples, t["instruction"], args.k, args.snp_format)
            wanted = lambda t: args.snp_format
        else:
            import generate as gen
            examples = gen.load_examples() if args.k and not short else []
            pick = lambda t: gen.retrieve(examples, t["instruction"], args.k)
            wanted = lambda t: t["dialect"]

        def solve(t):
            print(f"[{t['id']}]", file=sys.stderr)
            shots = pick(t) if args.k and not short else []
            return gen.generate(t["instruction"], shots, llm, args.kpw, wanted(t), args.max_rounds, args.timeout,
                                review=not args.no_review, prompt=args.prompt)["code"]
        shots_tag = {"full": f"k{args.k}", "short": "short", "examples": f"ex{args.k}"}[args.prompt]
        label = args.label or f"{args.provider}_{model.replace('/', '-')}_{shots_tag}_r{args.max_rounds}{'_noreview' if args.no_review else ''}"

    results = [score(t, solve(t), args.kpw, args.timeout) for t in tasks]
    out = DATA / f"eval_{args.suite}_{label}.jsonl"
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in results), encoding="utf-8")
    for r in results:
        if r["passed"] != r["total"] or r["status"] != "ok" or not r["dialect_ok"]:
            print(f"  FAIL {r['id']} ({r['status']}, dialect_ok={r['dialect_ok']}, {r['passed']}/{r['total']}): {'; '.join(r['failures'])[:300]}")
    summarize(results)
    print(f"-> {out}")


if __name__ == "__main__":
    main()
