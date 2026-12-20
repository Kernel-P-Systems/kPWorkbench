"""Verify the kP-Lingua and SNP training data.

Every example in data/{train,val}.jsonl (kP) and data/snp/{train,val}.jsonl (SNP) is checked for:
- runs:      kP code parses and simulates in kpw; an SNP description translates with SpikingNeuralPreprocessing and
             the result simulates in kpw; generated SNP systems also end with the expected spikes in their sink neurons
- form:      roles and content present, no markdown fences, system prompt matches the dialect, requested SNP format
             matches the description, target is self-contained (no #include) and carries no provenance comment
- match:     compartment/type (kP) or neuron (SNP) names of the target are named in the request, and identifiers
             quoted in the request exist in the target
- leakage:   no request or code shared between train and val, no near-duplicate across splits, no evaluation task
             in the training data, no request mapped to two different targets
Findings go to data/verify_report.jsonl; a summary is printed.

Usage: python verify_data.py [--suite kp|snp|all] [--workers 6]
"""
import argparse
import concurrent.futures
import difflib
import hashlib
import importlib
import json
import re
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

import evaluate
import snp_collect
import snp_generate
import validate
from harvest import TEMPLATE_RE
from snp_build_dataset import FORMAT_NAMES

HERE = Path(__file__).parent
DATA = HERE / "data"
REPORT = DATA / "verify_report.jsonl"
KEYWORDS = {"max", "choice", "arbitrary", "type", "kpl", "kplt", "define", "include", "true", "false", "lambda"}
RANGE_RE = re.compile(r"\b([A-Za-z_]*?[A-Za-z_])(\d+)\s*(?:to|through|-|–|—|\.\.\.?|…)\s*(?:\1)?(\d+)\b")
SNP_SYNTAX_RE = re.compile(r"<snpSystem|<neuron|@mu\b|@marcs|@ms\(|\bMembrane\b|\bTunnel\b|neurons\s*=\s*\[|outsynapses", re.I)
FORMAT_BY_NAME = {v: k for k, v in FORMAT_NAMES.items()}
EXT = {"xml": ".xml", "pli": ".pli", "snapse": ".snapse", "up": ".txt"}


# ---------- helpers ----------

def read(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l]


def load_split(folder):
    return [dict(ex, split=s, index=i) for s in ("train", "val") for i, ex in enumerate(read(folder / f"{s}.jsonl"))]


def squash(code):
    return re.sub(r"\s+", "", re.sub(r"/\*.*?\*/|//[^\n]*", "", code, flags=re.S))


def similar(a, b, threshold):
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return sm.real_quick_ratio() > threshold and sm.quick_ratio() > threshold and sm.ratio() > threshold


def words_in(text):
    """Identifiers named in a text, including ranges such as `N0 to N27` or `li1..li5`."""
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text)) | set(re.findall(r"\b\d+\b", text))
    for m in RANGE_RE.finditer(text):
        prefix, lo, hi = m.group(1), int(m.group(2)), int(m.group(3))
        if 0 <= hi - lo <= 300:
            words.update(f"{prefix}{i}" for i in range(lo, hi + 1))
    return words


def coverage(names, request):
    if not names:
        return 1.0, []
    words = words_in(request)
    missing = [n for n in names if n not in words and not (re.fullmatch(r"c\d+", n) and n[1:] in words)]
    return 1 - len(missing) / len(names), missing


def quoted_unknown(request, code, known):
    """Identifiers in `backticks` that occur nowhere in the target (a template counts as containing its expansions)."""
    code_words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", code)) | known
    unknown = []
    for token in re.findall(r"`([^`\n]+)`", request):
        token = token.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", token) or token.lower() in KEYWORDS or token in code_words:
            continue
        stem = re.match(r"^(.*?[A-Za-z_])\d+$", token)
        if stem and re.search(re.escape(stem.group(1)) + r"\$", code):
            continue
        placeholder = re.match(r"^(.*?)_?[ijkmn]$", token)
        if placeholder and placeholder.group(1) and re.search(re.escape(placeholder.group(1)) + r"_?\$", code):
            continue
        unknown.append(token)
    return unknown


class Findings:
    def __init__(self):
        self.items = []

    def add(self, suite, ex, check, severity, detail):
        self.items.append({"suite": suite, "split": ex.get("split") if ex else None, "index": ex.get("index") if ex else None,
                           "id": (ex or {}).get("meta", {}).get("id"), "check": check, "severity": severity, "detail": detail})


def run_pool(fn, items, workers):
    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        return dict(zip(items, pool.map(fn, items)))


# ---------- kP-Lingua ----------

def run_kp(code):
    dialect = "kplt" if TEMPLATE_RE.search(code) else "kpl"
    res = validate.simulate({"id": "verify", "dialect": dialect, "code": code, "source": ""}, validate.DEFAULT_KPW, 90, 3, 1)
    configs = evaluate.parse_configs(res["output"]) if res["status"] == "ok" else []
    initial = configs[0] if configs else []
    return {"status": res["status"], "message": res["message"],
            "instances": sorted({i["name"] for i in initial if i["name"]}),
            "types": sorted({i["type"] for i in initial if i["type"]}),
            "objects": {k for i in initial for k in i["objects"]}}


def eval_references():
    refs = []
    for module in ("eval_tasks", "eval_domain"):
        refs += [(t["id"], t["instruction"], t["reference"]) for t in importlib.import_module(module).TASKS]
    return refs


def verify_kp(findings, workers):
    examples = load_split(DATA)
    codes = sorted({ex["messages"][2]["content"] for ex in examples})
    print(f"kP: {len(examples)} examples, {len(codes)} distinct targets; simulating ...")
    runs = run_pool(run_kp, codes, workers)
    covs = []
    for ex in examples:
        msgs = ex["messages"]
        if [m.get("role") for m in msgs] != ["system", "user", "assistant"] or not all(m.get("content", "").strip() for m in msgs):
            findings.add("kp", ex, "structure", "error", "expected non-empty system, user, assistant messages")
            continue
        system, request, code = (m["content"] for m in msgs)
        run = runs[code]
        if run["status"] != "ok":
            findings.add("kp", ex, "runs", "error", f"kpw {run['status']}: {run['message'][:160]}")
        if "```" in code:
            findings.add("kp", ex, "form", "error", "target contains a markdown fence")
        if ("kplt" in system) != bool(TEMPLATE_RE.search(code)):
            findings.add("kp", ex, "form", "error", "system prompt dialect does not match the target")
        if re.search(r"(?m)^\s*#include\b", code):
            findings.add("kp", ex, "self-contained", "error", "target uses #include of a file the model never sees")
        if re.search(r"/\*\s*Translated from", code):
            findings.add("kp", ex, "form", "warning", "target starts with a provenance comment ('Translated from ...')")
        if len(request) < 40:
            findings.add("kp", ex, "match", "warning", f"very short request ({len(request)} chars)")
        names = run["instances"] + run["types"]
        cov, missing = coverage(names, request)
        covs.append(cov)
        if names and cov < 0.5:
            findings.add("kp", ex, "match", "warning", f"request names {cov:.0%} of compartments/types; missing e.g. {missing[:6]}")
        unknown = quoted_unknown(request, code, set(names) | run["objects"])
        if unknown:
            findings.add("kp", ex, "match", "warning", f"request quotes identifiers absent from the target: {unknown[:6]}")

    by_request = defaultdict(set)
    for ex in examples:
        by_request[ex["messages"][1]["content"].strip()].add(ex["messages"][2]["content"])
    for request, targets in by_request.items():
        if len(targets) > 1:
            ex = next(e for e in examples if e["messages"][1]["content"].strip() == request)
            findings.add("kp", ex, "leakage", "error", f"one request maps to {len(targets)} different targets")
    leak_checks(findings, "kp", examples, code_threshold=0.85)

    train_codes = {squash(ex["messages"][2]["content"]) for ex in examples if ex["split"] == "train"}
    train_requests = [set(re.findall(r"\w+", ex["messages"][1]["content"].lower())) for ex in examples if ex["split"] == "train"]
    for task_id, instruction, reference in eval_references():
        if any(similar(squash(reference), c, 0.8) for c in train_codes):
            findings.add("kp", None, "leakage", "error", f"evaluation task {task_id}: reference model is near-identical to a training target")
        words = set(re.findall(r"\w+", instruction.lower()))
        best = max((len(words & r) / len(words | r) for r in train_requests), default=0)
        if best > 0.6:
            findings.add("kp", None, "leakage", "warning", f"evaluation task {task_id}: request overlaps a training request (Jaccard {best:.2f})")
    return {"examples": len(examples), "targets": len(codes), "mean name coverage": f"{sum(covs) / max(len(covs), 1):.0%}"}


def leak_checks(findings, suite, examples, code_threshold=None, group_key=None):
    split_of = defaultdict(set)
    for ex in examples:
        split_of[("request", ex["messages"][1]["content"].strip())].add(ex["split"])
        split_of[("target", ex["messages"][2]["content"].strip())].add(ex["split"])
        if group_key:
            split_of[("system", group_key(ex))].add(ex["split"])
    for (kind, key), splits in split_of.items():
        if len(splits) > 1:
            findings.add(suite, None, "leakage", "error", f"same {kind} in train and val: {key[:90]!r}")
    if code_threshold:
        train = {squash(ex["messages"][2]["content"]) for ex in examples if ex["split"] == "train"}
        val = {squash(ex["messages"][2]["content"]): ex for ex in examples if ex["split"] == "val"}
        for code, ex in val.items():
            if code not in train and any(similar(code, t, code_threshold) for t in train):
                findings.add(suite, ex, "leakage", "error", f"validation target is a near-copy (>{code_threshold:.0%}) of a training target")


# ---------- SNP ----------

def run_snp(key):
    fmt, code = key
    with tempfile.TemporaryDirectory(prefix="verify_snp_") as t:
        path = Path(t) / f"system{EXT[fmt]}"
        path.write_text(code, encoding="utf-8")
        detected = snp_collect.detect_format(path, code)
        _, kpl, log = snp_collect.translate(path, fmt)
    if not kpl:
        return {"status": "translate_failed", "message": log[-160:], "detected": detected}
    dialect = "kplt" if TEMPLATE_RE.search(kpl) else "kpl"
    res = validate.simulate({"id": "verify", "dialect": dialect, "code": kpl, "source": ""}, validate.DEFAULT_KPW, 120, 300, 1)
    configs = evaluate.parse_configs(res["output"]) if res["status"] == "ok" else []
    return {"status": res["status"], "message": res["message"], "detected": detected,
            "neurons": sorted({i["name"] for i in configs[0] if i["name"]}) if configs else [],
            "final": {i["name"]: i["objects"].get("a", 0) for i in configs[-1]} if configs else {},
            "halted": "System halted" in res["output"]}


def snp_from_xml(xml_text):
    root = ET.fromstring(xml_text.encode("utf-8").lstrip(b"\xef\xbb\xbf"))
    neurons = []
    for n in root.iter("neuron"):
        rules = []
        for r in n.iter("rule"):
            regex = r.get("regex", "")
            exact = not regex.endswith("+")
            rules.append(snp_generate.Rule(int(r.get("consumed")), int(r.get("produced")), "exact" if exact else "atleast1",
                                           len(regex) if exact else 0, int(r.get("delay") or 0)))
        neurons.append(snp_generate.Neuron(n.get("id"), int(n.get("initialSpikes") or 0), rules))
    synapses = [(s.get("source"), s.get("target")) for s in root.iter("synapse")]
    return snp_generate.Snp(neurons, synapses, root.get("outputNeuron"), "", {})


def source_sanity(fmt, code):
    if fmt == "snapse":
        header = re.search(r"neurons\s*=\s*\[([^\]]*)\]", code)
        declared = {s.strip() for s in header.group(1).split(",")} if header else set()
        blocks = set(re.findall(r"(?m)^([A-Za-z0-9_]+)\s*\{", code))
        if declared - blocks:
            return f"neurons listed without a definition block: {sorted(declared - blocks)}"
    if fmt == "xml":
        out = re.search(r'outputNeuron="([^"]+)"', code)
        ids = set(re.findall(r'<neuron id="([^"]+)"', code))
        if out and ids and out.group(1) not in ids and "loop=" not in code:
            return f"outputNeuron {out.group(1)!r} is not a declared neuron"
    return None


def split_format(user):
    request, _, line = user.rpartition("\n\nOutput format: ")
    return request, FORMAT_BY_NAME.get(line.strip())


def verify_snp(findings, workers):
    examples = load_split(DATA / "snp")
    keys = sorted({(ex["meta"]["format"], ex["messages"][2]["content"]) for ex in examples})
    print(f"SNP: {len(examples)} examples, {len(keys)} distinct targets; translating and simulating ...")
    runs = run_pool(run_snp, keys, workers)

    generated = [r for r in read(DATA / "snp" / "generated_pairs.jsonl")]
    xml_of = {(r["system"], r["prompts"][0]["text"]): r["code"] for r in generated if r["format"] == "xml"}
    expected_of = {}
    for r in generated:
        xml = xml_of.get((r["system"], r["prompts"][0]["text"]))
        if xml:
            expected_of[r["code"]] = snp_generate.simulate(snp_from_xml(xml))

    covs, behaviour = [], Counter()
    for ex in examples:
        msgs = ex["messages"]
        if [m.get("role") for m in msgs] != ["system", "user", "assistant"] or not all(m.get("content", "").strip() for m in msgs):
            findings.add("snp", ex, "structure", "error", "expected non-empty system, user, assistant messages")
            continue
        request, fmt = split_format(msgs[1]["content"])
        code = msgs[2]["content"]
        run = runs[(ex["meta"]["format"], code)]
        if fmt != ex["meta"]["format"]:
            findings.add("snp", ex, "form", "error", f"requested format {fmt} differs from the record's format {ex['meta']['format']}")
        if run["detected"] != ex["meta"]["format"]:
            findings.add("snp", ex, "form", "error", f"description looks like {run['detected']}, not {ex['meta']['format']}")
        if "```" in code:
            findings.add("snp", ex, "form", "error", "target contains a markdown fence")
        if run["status"] != "ok":
            findings.add("snp", ex, "runs", "error", f"{run['status']}: {run['message'][:160]}")
        elif code in expected_of:
            want = expected_of[code]
            got = {k: run["final"].get(k, 0) for k in want}
            ok = run["halted"] and got == want
            behaviour[ok] += 1
            if not ok:
                findings.add("snp", ex, "runs", "error", f"sink spikes {got}, expected {want}, halted={run['halted']}")
        problem = source_sanity(ex["meta"]["format"], code)
        if problem:
            findings.add("snp", ex, "form", "warning", f"source inconsistency: {problem}")
        if SNP_SYNTAX_RE.search(request):
            findings.add("snp", ex, "match", "warning", f"request uses format syntax: {SNP_SYNTAX_RE.search(request).group(0)!r}")
        cov, missing = coverage(run.get("neurons", []), request)
        covs.append(cov)
        if run.get("neurons") and cov < 0.8:
            findings.add("snp", ex, "match", "warning", f"request names {cov:.0%} of the neurons; missing e.g. {missing[:6]}")

    leak_checks(findings, "snp", examples, group_key=lambda ex: re.sub(r"_(indexed|descriptive)$", "", ex["meta"]["system"]))
    train_xml = {snp_generate.signature(ex["messages"][2]["content"]) for ex in examples
                 if ex["split"] == "train" and ex["meta"]["format"] == "xml" and "<snpSystem" in ex["messages"][2]["content"]}
    for task in importlib.import_module("eval_snp").TASKS:
        if snp_generate.signature(task["reference"]) in train_xml:
            findings.add("snp", None, "leakage", "error", f"evaluation task {task['id']}: reference equals a training system up to neuron names")
    return {"examples": len(examples), "targets": len(keys), "mean neuron coverage": f"{sum(covs) / max(len(covs), 1):.0%}",
            "generated behaviour checks passed": f"{behaviour[True]}/{behaviour[True] + behaviour[False]}"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", choices=["kp", "snp", "all"], default="all")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()
    findings, stats = Findings(), {}
    if args.suite in ("kp", "all"):
        stats["kp"] = verify_kp(findings, args.workers)
    if args.suite in ("snp", "all"):
        stats["snp"] = verify_snp(findings, args.workers)

    REPORT.write_text("".join(json.dumps(f, ensure_ascii=False) + "\n" for f in findings.items), encoding="utf-8")
    for suite, s in stats.items():
        print(f"\n[{suite}] " + ", ".join(f"{k}: {v}" for k, v in s.items()))
        counts = Counter((f["check"], f["severity"]) for f in findings.items if f["suite"] == suite)
        for (check, severity), n in sorted(counts.items()):
            sample = next(f for f in findings.items if f["suite"] == suite and f["check"] == check and f["severity"] == severity)
            where = f"{sample['split']}#{sample['index']}" if sample["split"] else "-"
            print(f"  {severity:7} {check:15} {n:5}  e.g. {where}: {sample['detail'][:120]}")
    print(f"\n{len(findings.items)} findings -> {REPORT}")


if __name__ == "__main__":
    main()
