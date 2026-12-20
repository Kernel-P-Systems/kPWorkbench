"""Generate a kP-Lingua model from an instruction; every attempt is checked with kpw and repaired from its errors.

Usage: python generate.py "instruction" [--dialect auto|kpl|kplt] [--k 3] [--max-rounds 4]
                          [--provider anthropic|openai] [--model NAME] [--no-save]
Needs data/validated.jsonl (validate.py). data/pairs.jsonl (synthesize.py) makes the retrieved examples better.
Verified results are appended to data/generated.jsonl.
"""
import argparse
import hashlib
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

import synthesize
import validate
from harvest import TEMPLATE_RE, TYPE_RE
from build_dataset import SYSTEM as TRAIN_SYSTEM, family
from evaluate import parse_configs

DATA = Path(__file__).parent / "data"
GENERATED = DATA / "generated.jsonl"
INSTANCE_LINE_RE = re.compile(r"\{[^{}]*\}\s*\(\s*\w+\s*\)")

SYSTEM = f"""You write kP-Lingua models for kernel P systems from user requests.

Language reference:
{synthesize.PRIMER}

Rules:
- Reply with exactly one fenced code block holding the complete model, and nothing else.
- Write plain kP-Lingua (.kpl) unless the request asks for a parameterised template; then use the template extension (.kplt).
- Do not use #include.
- A model needs type definitions, at least one instance with an initial multiset, and links between instances that must communicate.
- Follow the style of the examples. Do not invent syntax that is in neither the reference nor the examples."""


def read_jsonl(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l] if path.exists() else []


def tokens(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def load_examples():
    pairs = {r["id"]: r for r in read_jsonl(synthesize.PAIRS) + read_jsonl(GENERATED)}
    examples = []
    for rec in read_jsonl(synthesize.CORPUS) + [r for r in pairs.values() if r["source"] == "generated"]:
        prompts = [p["text"] for p in pairs.get(rec["id"], {}).get("prompts", [])]
        examples.append({**rec, "prompts": prompts, "text": " ".join([rec["title"], rec["folder"], *prompts, rec["code"]])})
    return examples


def retrieve(examples, query, k, max_chars=6000):
    """BM25 over title, folder, prompts and code; at most one example per model family."""
    docs = [Counter(tokens(e["text"])) for e in examples]
    df = Counter(t for d in docs for t in d)
    avg = sum(sum(d.values()) for d in docs) / max(len(docs), 1)

    def score(d):
        length = sum(d.values())
        return sum(math.log(1 + (len(docs) - df[t] + 0.5) / (df[t] + 0.5)) * d[t] * 2.2 / (d[t] + 1.2 * (0.25 + 0.75 * length / avg))
                   for t in set(tokens(query)) if t in d)

    chosen, seen = [], set()
    for score_, ex in sorted(zip(map(score, docs), examples), key=lambda p: -p[0]):
        if score_ <= 0 or len(chosen) == k:
            break
        if len(ex["code"]) <= max_chars and family(ex["title"]) not in seen:
            seen.add(family(ex["title"]))
            chosen.append(ex)
    return chosen


def render_examples(examples):
    parts = []
    for i, ex in enumerate(examples, 1):
        request = ex["prompts"][0] if ex["prompts"] else f"A model named {ex['title']} ({ex['folder']})."
        parts.append(f"Example {i} request: {request}\nExample {i} model ({ex['dialect']}):\n```\n{ex['code']}\n```")
    return "\n\n".join(parts)


def extract_code(reply):
    blocks = re.findall(r"```[\w-]*\n(.*?)```", reply, re.S)
    return max(blocks, key=len).strip() if blocks else reply.strip()


def check(code, wanted, kpw, timeout):
    """Return (dialect, error); error is None when kpw accepts the model."""
    dialect = "kplt" if TEMPLATE_RE.search(code) else "kpl"
    if wanted == "kpl" and dialect == "kplt":
        return dialect, "The request needs a plain .kpl model, but this uses template syntax (#define, $...$ or index ranges). Expand it."
    if wanted == "kplt" and dialect == "kpl":
        return dialect, "The request needs a .kplt template, but this has no #define, $...$ expression or index range."
    if not TYPE_RE.search(code):
        return dialect, "No type definition found."
    if not any("->" not in line and INSTANCE_LINE_RE.search(line) for line in code.splitlines()):
        return dialect, "No instance found; add lines like `name {multiset} (Type) .`"
    res = validate.validate({"id": "generated", "dialect": dialect, "code": code, "source": ""}, kpw, timeout)
    return dialect, None if res["status"] == "ok" else f"kpw {res['status']}: {res['message']}"


def build_prompt(instruction, examples, wanted="auto"):
    base = f"{render_examples(examples)}\n\nNow write the model for this request.\nRequest: {instruction}"
    return base if wanted == "auto" else base + f"\nOutput dialect: {wanted}"


REVIEW_SEEDS = (1, 2, 3)
REVIEW_SYSTEM = "You check simulation results of kP-Lingua models against the user's request. Be strict and literal."


def fmt_objects(objects):
    return ", ".join(f"{n}{k}" if n > 1 else k for k, n in sorted(objects.items())) or "-"


def describe_config(config, limit=12):
    """One line per compartment for small systems, one line per type for large ones."""
    names = {i["id"]: i["name"] or f"#{i['id']}" for i in config}
    if len(config) <= limit:
        lines = []
        for i in config:
            status = "" if i["status"] == "Active" else f" [{i['status']}]"
            links = f" links: {', '.join(names.get(n, f'#{n}') for n in i['links'])}" if i["links"] else ""
            lines.append(f"{names[i['id']]} ({i['type']}){status} {{{fmt_objects(i['objects'])}}}{links}")
        return "\n".join(lines)
    by_type = {}
    for i in config:
        if "Active" in i["status"]:
            count, total = by_type.setdefault(i["type"], [0, {}])
            by_type[i["type"]][0] += 1
            for k, n in i["objects"].items():
                total[k] = total.get(k, 0) + n
    return "\n".join(f"{t}: {c} active compartments, objects in total {{{fmt_objects(o)}}}" for t, (c, o) in by_type.items())


def describe_run(output):
    configs = parse_configs(output)
    if not configs:
        return "(no configuration was printed)"
    halted, last = "System halted" in output, len(configs) - 1
    shown = [0, *range(1, min(last, 4) + 1)] + ([last] if last > 4 else [])
    blocks = []
    for k in shown:
        title = "Initial configuration" if k == 0 else f"After step {k}"
        if k == last and k > 0:
            title += " (system halted)" if halted else " (still running)"
        if k == last and last > 5:
            blocks.append(f"(steps 5 to {last - 1} not shown)")
        blocks.append(f"{title}:\n" + "\n".join("  " + line for line in describe_config(configs[k]).splitlines()))
    if last == 0:
        blocks.append("No rule was applicable: the system halted at step 0 and nothing happened.")
    return "\n".join(blocks)


def simulation_report(code, dialect, kpw, steps=30, timeout=60):
    """What the reviewer sees: the model simulated under several seeds, because target choice is random."""
    texts = []
    for seed in REVIEW_SEEDS:
        res = validate.simulate({"id": "review", "dialect": dialect, "code": code, "source": ""}, kpw, timeout, steps, seed)
        if res["status"] != "ok":
            return f"The simulation failed: {res['message']}"
        texts.append(describe_run(res["output"]))
    report = texts[0] if len(set(texts)) == 1 else "\n\n".join(
        f"Run with random seed {s}:\n{t}" for s, t in zip(REVIEW_SEEDS, texts))
    return report if len(report) <= 6000 else report[:6000] + "\n(truncated)"


def review_prompt(instruction, report, steps):
    return (f"Request: {instruction}\n\nA model for this request was simulated for up to {steps} steps. Result:\n\n{report}\n\n"
            "Check the simulated behaviour against every requirement in the request: compartments, objects, counts, links, "
            "and any stated number of steps (if the request names a number of steps, judge the configuration after that many steps). "
            "Reply with exactly `OK` if every requirement holds in every run. Otherwise reply with one or two sentences saying "
            "what is wrong and what must change, and do not write code.")


def generate(instruction, examples, call_llm, kpw, wanted="auto", max_rounds=4, timeout=60,
             review=True, review_steps=30, max_reviews=2, prompt="full"):
    """call_llm(system, user) -> reply text. Returns the result dict; result['error'] is None on success.

    A model that parses is simulated and the reply of a second call, which compares the final configuration
    with the request, decides whether it is accepted or sent back for repair.
    prompt: full = primer and examples; short = fine-tuning format; examples = fine-tuning instruction and examples.
    """
    train_system = TRAIN_SYSTEM["kplt" if wanted == "kplt" else "kpl"]
    system, base = {"full": (SYSTEM, build_prompt(instruction, examples, wanted)),
                    "short": (train_system, instruction),
                    "examples": (train_system, build_prompt(instruction, examples, wanted))}[prompt]
    feedback, attempts, reviews, note = "", [], 0, None
    for round_no in range(1, max_rounds + 1):
        code = extract_code(call_llm(system, base + feedback))
        dialect, error = check(code, wanted, kpw, timeout)
        entry = {"round": round_no, "error": error}
        attempts.append(entry)
        print(f"round {round_no}: {'ok' if error is None else error[:200]}", file=sys.stderr)
        if error is None and review and reviews < max_reviews:
            reviews += 1
            report = simulation_report(code, dialect, kpw, review_steps, timeout)
            verdict = call_llm(REVIEW_SYSTEM, review_prompt(instruction, report, review_steps)).strip()
            entry["review"] = verdict[:300]
            if verdict.splitlines()[0].strip(" `.*").upper() == "OK":
                note = None
                print("  review: ok", file=sys.stderr)
                break
            note = verdict
            print(f"  review: {verdict[:200]}", file=sys.stderr)
            feedback = (f"\n\nYour previous attempt:\n```\n{code}\n```\nIt parses, but its simulation does not match the request: "
                        f"{verdict}\nFix the model and return the complete corrected model in one code block.")
            continue
        if error is None:
            break
        feedback = (f"\n\nYour previous attempt:\n```\n{code}\n```\nIt was rejected: {error}\n"
                    "Line numbers refer to the file after template expansion. "
                    "Fix the problem and return the complete corrected model in one code block.")
    return {"code": code, "dialect": dialect, "error": error, "attempts": attempts, "review_note": note}


def save(instruction, result, generator):
    key = hashlib.sha256(re.sub(r"\s+", "", result["code"]).encode()).hexdigest()[:12]
    record = {"id": key, "source": "generated", "dialect": result["dialect"], "title": instruction[:60],
              "folder": "generated", "code": result["code"], "generator": generator,
              "rounds": len(result["attempts"]), "prompts": [{"style": "user", "text": instruction}]}
    with GENERATED.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("instruction")
    ap.add_argument("--dialect", choices=["auto", "kpl", "kplt"], default="auto")
    ap.add_argument("--k", type=int, default=3, help="number of retrieved examples")
    ap.add_argument("--max-rounds", type=int, default=4)
    ap.add_argument("--provider", choices=synthesize.CALLERS, default="anthropic")
    ap.add_argument("--model")
    ap.add_argument("--kpw", type=Path, default=validate.DEFAULT_KPW)
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--no-review", action="store_true", help="skip the simulate-and-review step")
    ap.add_argument("--review-steps", type=int, default=30)
    ap.add_argument("--no-save", action="store_true")
    args = ap.parse_args()
    if not args.kpw.exists():
        raise SystemExit(f"{args.kpw} not found; build it with: dotnet build src/kpw/kpw.csproj")

    model = args.model or synthesize.DEFAULT_MODELS[args.provider]
    examples = retrieve(load_examples(), args.instruction, args.k)
    print(f"examples: {[e['title'] for e in examples]}", file=sys.stderr)

    result = generate(args.instruction, examples, synthesize.text_caller(args.provider, model),
                      args.kpw, args.dialect, args.max_rounds, args.timeout,
                      review=not args.no_review, review_steps=args.review_steps)
    print(result["code"])
    if result["error"]:
        print(f"FAILED after {len(result['attempts'])} rounds: {result['error']}", file=sys.stderr)
        sys.exit(1)
    if result["review_note"]:
        print(f"warning: the last review still reported a problem: {result['review_note']}", file=sys.stderr)
    if not args.no_save:
        save(args.instruction, result, f"{args.provider}:{model}")


if __name__ == "__main__":
    main()
