"""Generate a spiking neural P system description from a request; every attempt is translated to kP-Lingua with
kPWorkbench's SpikingNeuralPreprocessing, simulated in kpw, reviewed against the request and repaired.

Usage: python generate_snp.py "request" [--format auto|xml|pli|snapse|up] [--k 3] [--max-rounds 4] [--no-review]
                              [--provider anthropic|openai] [--model NAME] [-o FILE]
Examples come from data/snp/pairs.jsonl and data/snp/generated_pairs.jsonl.
"""
import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

import snp_collect
import synthesize
import validate
from evaluate import parse_configs
from generate import extract_code, read_jsonl, retrieve
from harvest import TEMPLATE_RE
from snp_build_dataset import FORMAT_NAMES, SYSTEM as TRAIN_SYSTEM, user_message

HERE = Path(__file__).parent
SNP = HERE / "data" / "snp"
PRIMER = (HERE / "snp_primer.md").read_text(encoding="utf-8")
EXT = {"xml": ".xml", "pli": ".pli", "snapse": ".snapse", "up": ".txt"}

SYSTEM = f"""You write spiking neural P system descriptions that kPWorkbench translates to kP-Lingua and simulates.

Reference:
{PRIMER}

Rules:
- Reply with exactly one fenced code block holding the complete description in the requested format, and nothing else.
- Use exactly the neuron names, spike counts, rules and synapses the request gives; choose sensible ones where it leaves them open.
- Spikes are the object `a`. Every neuron that must keep spikes needs no rule that consumes them; every rule needs its consumed and produced spike counts.
- Use the kPWorkbench XML format for weighted synapses or anti-spikes when the format is not fixed by the request.
- Follow the style of the examples. Do not invent syntax that is in neither the reference nor the examples."""

REVIEW_SYSTEM = "You check simulation results of spiking neural P systems against the user's request. Be strict and literal."
REVIEW_SEEDS = (1, 2, 3)


def load_examples():
    examples = []
    for r in read_jsonl(SNP / "pairs.jsonl") + read_jsonl(SNP / "generated_pairs.jsonl"):
        prompts = [p["text"] for p in r["prompts"]]
        title = re.sub(r"_(indexed|descriptive)$", "", r["system"])
        examples.append({"id": r["id"], "title": title, "format": r["format"], "code": r["code"], "prompts": prompts,
                         "text": " ".join([title, *prompts])})
    return examples


def pick_examples(examples, request, k, fmt):
    pool = [e for e in examples if e["format"] == (fmt if fmt != "auto" else "xml")]
    return retrieve(pool, request, k, max_chars=4000)


def render_examples(examples):
    return "\n\n".join(f"Example {i} request: {ex['prompts'][0]}\nExample {i} description ({FORMAT_NAMES[ex['format']]}):\n```\n{ex['code']}\n```"
                       for i, ex in enumerate(examples, 1))


def build_prompt(request, examples, fmt="auto"):
    target = (f"Output format: {FORMAT_NAMES[fmt]}" if fmt != "auto"
              else "Output format: any format kPWorkbench reads (P-Lingua, snpSystem XML, Snapse or UPSimulator).")
    return f"{render_examples(examples)}\n\nNow write the system for this request.\nRequest: {request}\n\n{target}"


def detect(code):
    for fmt, ext in EXT.items():
        if snp_collect.detect_format(Path("x" + ext), code) == fmt:
            return fmt
    return None


def translate(code, fmt):
    with tempfile.TemporaryDirectory(prefix="gen_snp_") as t:
        path = Path(t) / f"system{EXT[fmt]}"
        path.write_text(code, encoding="utf-8")
        _, kpl, log = snp_collect.translate(path, fmt)
    return kpl, log


def check(code, wanted, kpw, timeout=60):
    """Return (format, kP-Lingua translation, error); error is None when the description translates and simulates."""
    fmt = detect(code)
    if fmt is None:
        return None, None, ("Not a description kPWorkbench can read. Use the requested format exactly as in the reference "
                            "(P-Lingua starts with @model<spiking_psystems>, XML with <snpSystem>, Snapse with neurons = [...], "
                            "UPSimulator with Environment {).")
    if wanted not in ("auto", fmt):
        return fmt, None, f"The request needs {FORMAT_NAMES[wanted]}, but this is {FORMAT_NAMES[fmt]}."
    kpl, log = translate(code, fmt)
    if not kpl:
        hint = ""
        if fmt == "pli" and re.search(r"\[\s*aa+\s*-->|-->\s*aa+\s*\]", code):
            hint = " In P-Lingua write spike counts as a*2, a*3, ...; `aa` is read as an object named aa."
        return fmt, None, f"kPWorkbench could not translate it: {validate.summarize(log) or log[-300:]}{hint}"
    dialect = "kplt" if TEMPLATE_RE.search(kpl) else "kpl"
    res = validate.validate({"id": "snp", "dialect": dialect, "code": kpl, "source": ""}, kpw, timeout)
    if res["status"] != "ok":
        return fmt, kpl, f"The translated system does not simulate: {res['message']}"
    return fmt, kpl, None


def spike_line(config):
    return ", ".join(f"{i['name'] or '#' + str(i['id'])}: {i['objects'].get('a', 0)}"
                     + (f" (+{i['objects']['A']} anti-spikes)" if i["objects"].get("A") else "") for i in config)


def describe_run(output):
    configs = parse_configs(output)
    if not configs:
        return "(no configuration was printed)"
    halted, last = "System halted" in output, len(configs) - 1
    shown = [0, *range(1, min(last, 4) + 1)] + ([last] if last > 4 else [])
    lines = []
    for k in shown:
        if k == last and last > 5:
            lines.append(f"(steps 5 to {last - 1} not shown)")
        title = "Initial spikes" if k == 0 else f"After step {k}" + ((" (system halted)" if halted else " (still running)") if k == last else "")
        lines.append(f"{title}: {spike_line(configs[k])}")
    if last == 0:
        lines.append("No neuron could fire: the system halted at step 0.")
    return "\n".join(lines)


def simulation_report(kpl, kpw, steps=60, timeout=60):
    dialect = "kplt" if TEMPLATE_RE.search(kpl) else "kpl"
    texts = []
    for seed in REVIEW_SEEDS:
        res = validate.simulate({"id": "review", "dialect": dialect, "code": kpl, "source": ""}, kpw, timeout, steps, seed)
        if res["status"] != "ok":
            return f"The simulation failed: {res['message']}"
        texts.append(describe_run(res["output"]))
    report = texts[0] if len(set(texts)) == 1 else "\n\n".join(f"Run with random seed {s}:\n{t}" for s, t in zip(REVIEW_SEEDS, texts))
    return report if len(report) <= 6000 else report[:6000] + "\n(truncated)"


def review_prompt(request, report, steps):
    return (f"Request: {request}\n\nThe system written for this request was translated by kPWorkbench and simulated for up to "
            f"{steps} steps. Spikes held by each neuron (neurons are named as in the description):\n\n{report}\n\n"
            "Check the simulated behaviour against every requirement in the request: neurons, spike counts, which neurons "
            "receive spikes, and whether the system halts. Reply with exactly `OK` if every requirement holds in every run. "
            "Otherwise reply with one or two sentences saying what is wrong and what must change, and do not write code.")


def generate(request, examples, call_llm, kpw, wanted="auto", max_rounds=4, timeout=60, review=True, review_steps=60, max_reviews=2,
             prompt="full"):
    """call_llm(system, user) -> reply text. Returns {code, format, kpl, error, attempts, review_note}.

    prompt: full = primer and examples; short = fine-tuning format; examples = fine-tuning instruction and examples.
    """
    # training always named a format; XML is what "auto" means elsewhere
    named = "xml" if wanted == "auto" else wanted
    system, base = {"full": (SYSTEM, build_prompt(request, examples, wanted)),
                    "short": (TRAIN_SYSTEM, user_message(request, named)),
                    "examples": (TRAIN_SYSTEM, build_prompt(request, examples, named))}[prompt]
    feedback, attempts, reviews, note = "", [], 0, None
    for round_no in range(1, max_rounds + 1):
        code = extract_code(call_llm(system, base + feedback))
        fmt, kpl, error = check(code, wanted, kpw, timeout)
        entry = {"round": round_no, "error": error}
        attempts.append(entry)
        print(f"round {round_no}: {'ok' if error is None else error[:200]}", file=sys.stderr)
        if error is None and review and reviews < max_reviews:
            reviews += 1
            verdict = call_llm(REVIEW_SYSTEM, review_prompt(request, simulation_report(kpl, kpw, review_steps, timeout), review_steps)).strip()
            entry["review"] = verdict[:300]
            if verdict.splitlines()[0].strip(" `.*").upper() == "OK":
                note = None
                print("  review: ok", file=sys.stderr)
                break
            note = verdict
            print(f"  review: {verdict[:200]}", file=sys.stderr)
            feedback = (f"\n\nYour previous attempt:\n```\n{code}\n```\nIt translates and simulates, but its behaviour does not "
                        f"match the request: {verdict}\nFix it and return the complete corrected description in one code block.")
            continue
        if error is None:
            break
        feedback = (f"\n\nYour previous attempt:\n```\n{code}\n```\nIt was rejected: {error}\n"
                    "Fix the problem and return the complete corrected description in one code block.")
    return {"code": code, "format": fmt, "kpl": kpl, "error": error, "attempts": attempts, "review_note": note}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("request")
    ap.add_argument("--format", choices=["auto", *EXT], default="auto")
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--max-rounds", type=int, default=4)
    ap.add_argument("--no-review", action="store_true")
    ap.add_argument("--provider", choices=synthesize.CALLERS, default="anthropic")
    ap.add_argument("--model")
    ap.add_argument("--kpw", type=Path, default=validate.DEFAULT_KPW)
    ap.add_argument("-o", "--output", type=Path, help="write the description here and the kP-Lingua translation next to it")
    args = ap.parse_args()
    if not args.kpw.exists():
        raise SystemExit(f"{args.kpw} not found; build it with: dotnet build src/kpw/kpw.csproj")
    if not snp_collect.SNP_DLL.exists():
        raise SystemExit(f"{snp_collect.SNP_DLL} not found; build SpikingNeuralPreprocessing first")

    model = args.model or synthesize.DEFAULT_MODELS[args.provider]
    shots = pick_examples(load_examples(), args.request, args.k, args.format) if args.k else []
    print(f"examples: {[e['title'] for e in shots]}", file=sys.stderr)
    result = generate(args.request, shots, synthesize.text_caller(args.provider, model),
                      args.kpw, args.format, args.max_rounds, review=not args.no_review)
    print(result["code"])
    if args.output and result["code"]:
        args.output.write_text(result["code"] + "\n", encoding="utf-8")
        if result["kpl"]:
            args.output.with_suffix(".kpl").write_text(result["kpl"], encoding="utf-8")
    if result["error"]:
        print(f"FAILED after {len(result['attempts'])} rounds: {result['error']}", file=sys.stderr)
        sys.exit(1)
    if result["review_note"]:
        print(f"warning: the last review still reported a problem: {result['review_note']}", file=sys.stderr)


if __name__ == "__main__":
    main()
