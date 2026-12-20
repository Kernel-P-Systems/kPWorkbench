"""Generate parametric SNP (spiking neural P system) families with requests, in all four formats, checked by kPWorkbench.

Each generated system is exported as kPWorkbench XML, P-Lingua, Snapse and UPSimulator text, translated to kP-Lingua with
SpikingNeuralPreprocessing and simulated with kpw. A format is kept only when the simulated spike counts of the sink
neurons equal the expected ones (a Python simulation for standard systems, the design value for delayed ones).

Usage: python snp_generate.py [--count 200] [--seed 1] [--workers 4]
Output: data/snp/generated_pairs.jsonl (same record layout as pairs.jsonl, origin "generated").
"""
import argparse
import concurrent.futures
import hashlib
import json
import random
import re
from dataclasses import dataclass, field
from pathlib import Path

import evaluate
import snp_collect
import validate

OUT = Path(__file__).parent / "data" / "snp" / "generated_pairs.jsonl"
FORMAT_EXT = {"xml": ".xml", "pli": ".pli", "snapse": ".snapse", "up": ".txt"}


@dataclass
class Rule:
    consumed: int
    produced: int                  # 0 = forgetting rule
    guard: str = "exact"           # exact: the neuron holds exactly `guard_spikes`; atleast1: it holds at least one spike
    guard_spikes: int = 0          # 0 = same as consumed
    delay: int = 0

    @property
    def g(self):
        return self.guard_spikes or self.consumed


@dataclass
class Neuron:
    name: str
    spikes: int = 0
    rules: list = field(default_factory=list)


@dataclass
class Snp:
    neurons: list
    synapses: list                 # (source, target)
    output: str
    family: str
    params: dict
    expected: dict = None          # sink name -> final spikes, when known by design

    @property
    def variant(self):
        return "delayed" if any(r.delay for n in self.neurons for r in n.rules) else "standard"

    def targets(self, name):
        return [t for s, t in self.synapses if s == name]

    def sinks(self):
        return [n.name for n in self.neurons if not n.rules]


# ---------- reference simulation (standard systems) ----------

def simulate(snp, limit=500):
    spikes = {n.name: n.spikes for n in snp.neurons}
    for _ in range(limit):
        fired, incoming = False, {n.name: 0 for n in snp.neurons}
        for n in snp.neurons:
            rule = next((r for r in n.rules if (spikes[n.name] == r.g if r.guard == "exact" else spikes[n.name] >= r.consumed)), None)
            if rule:
                fired = True
                spikes[n.name] -= rule.consumed
                for t in snp.targets(n.name):
                    incoming[t] += rule.produced
        if not fired:
            break
        for name, k in incoming.items():
            spikes[name] += k
    return {name: spikes[name] for name in snp.sinks()}


# ---------- exporters ----------

def regex_of(rule):
    return "a+" if rule.guard == "atleast1" else "a" * rule.g


def to_xml(snp):
    lines = [f'<snpSystem type="standard" outputNeuron="{snp.output}">', "  <alphabet>", '    <spike symbol="a" />', "  </alphabet>", "  <neurons>"]
    for n in snp.neurons:
        if not n.rules:
            lines.append(f'    <neuron id="{n.name}" initialSpikes="{n.spikes}" />')
            continue
        lines.append(f'    <neuron id="{n.name}" initialSpikes="{n.spikes}">')
        lines.append("      <rules>")
        for i, r in enumerate(n.rules, 1):
            kind = "spiking" if r.produced else "forgetting"
            lines.append(f'        <rule id="r{i}" regex="{regex_of(r)}" consumed="{r.consumed}" produced="{r.produced}" delay="{r.delay}" type="{kind}" />')
        lines += ["      </rules>", "    </neuron>"]
    lines += ["  </neurons>", "  <synapses>"]
    lines += [f'    <synapse source="{s}" target="{t}" />' for s, t in snp.synapses]
    lines += ["  </synapses>", "</snpSystem>"]
    return "\n".join(lines)


def to_pli(snp):
    names = ", ".join(n.name for n in snp.neurons)
    lines = ["@model<spiking_psystems>", "", "def main()", "{", f"    @mu = {names};", ""]
    lines += [f"    @ms({n.name}) = a*{n.spikes};" for n in snp.neurons if n.spikes]
    lines.append("")
    for i, (s, t) in enumerate(snp.synapses):
        lines.append(f"    @marcs {'=' if i == 0 else '+='} ({s}, {t});")
    lines.append("")
    for n in snp.neurons:
        for r in n.rules:
            lhs = "a" if r.consumed == 1 else f"a*{r.consumed}"
            rhs = "#" if not r.produced else ("a" if r.produced == 1 else f"a*{r.produced}")
            regex = "" if (r.guard == "exact" and r.g == r.consumed) else f' "{regex_of(r)}"'
            delay = f" :: {r.delay}" if r.delay else ""
            lines.append(f"    [{lhs} --> {rhs}] '{n.name}{regex}{delay};")
    lines.append("}")
    return "\n".join(lines)


def to_snapse(snp):
    lines = [f"neurons = [{', '.join(n.name for n in snp.neurons)}]:"]
    for n in snp.neurons:
        rules = ", ".join(f"[{regex_of(r)}/{'a' * r.consumed}->{'a' * r.produced if r.produced else '0'};{r.delay}]" for r in n.rules)
        out = n.name == snp.output
        lines += [f"{n.name}{{", f"        spikes = {n.spikes}:", f"        rules = {{{rules or '[]'}}}:",
                  f"        outsynapses = [{', '.join(snp.targets(n.name))}]:", "        delay = 0:", "        storedGive = 1:",
                  "        storedConsume = 1:", f"        outputNeuron = {out}:", "        position = (0,0,0):", "}"]
    return "\n".join(lines)


def to_up(snp):
    lines = ["Environment {"]
    for n in snp.neurons:
        lines.append(f"    Membrane {n.name} {{")
        if n.spikes:
            lines.append(f"        Object a^{n.spikes};" if n.spikes > 1 else "        Object a;")
        targets = snp.targets(n.name)
        if targets:
            lines.append(f"        Tunnel {', '.join(targets)};")
        for i, r in enumerate(n.rules, 1):
            guard = "a+" if r.guard == "atleast1" else (f"a^{r.g}" if r.g > 1 else "a")
            consumed = f"a^{r.consumed}" if r.consumed > 1 else "a"
            where = targets[0] if len(targets) == 1 else "all"
            action = f"( {'a' if r.produced else 'lambda'}, go {where} )"
            action = f"delay({action}, {r.delay})" if r.delay else action
            lines.append(f"        Rule r{i} = {guard}/ {consumed} -> {action};")
        lines.append("    }")
    lines.append("}")
    return "\n".join(lines)


EXPORTERS = {"xml": to_xml, "pli": to_pli, "snapse": to_snapse, "up": to_up}


# ---------- families ----------

def relay(consumed=1, produced=1, delay=0):
    return Rule(consumed, produced, "atleast1", delay=delay)


def names_for(scheme, roles):
    """Map role -> neuron name. 'indexed' gives N0, N1, ... with O<i> for sinks; 'descriptive' keeps the role names."""
    if scheme == "descriptive":
        return {r: r for r, _ in roles}
    out, i = {}, 0
    for role, sink in roles:
        out[role] = f"{'O' if sink else 'N'}{i}"
        i += 1
    return out


def build(family, p, scheme):
    """Return an Snp for a family and its parameters."""
    if family == "chain":
        roles = [("src", False)] + [(f"relay{i}", False) for i in range(1, p["relays"] + 1)] + [("out", True)]
        nm = names_for(scheme, roles)
        order = [r for r, _ in roles]
        neurons = [Neuron(nm["src"], p["k"], [relay()])] + [Neuron(nm[r], 0, [relay()]) for r in order[1:-1]] + [Neuron(nm["out"])]
        syn = [(nm[a], nm[b]) for a, b in zip(order, order[1:])]
        return Snp(neurons, syn, nm["out"], family, p)
    if family == "fanout":
        roles = [("src", False)] + [(f"out{i}", True) for i in range(1, p["m"] + 1)]
        nm = names_for(scheme, roles)
        neurons = [Neuron(nm["src"], p["k"], [relay()])] + [Neuron(nm[f"out{i}"]) for i in range(1, p["m"] + 1)]
        return Snp(neurons, [(nm["src"], nm[f"out{i}"]) for i in range(1, p["m"] + 1)], nm["out1"], family, p)
    if family == "adder":
        nm = names_for(scheme, [("in1", False), ("in2", False), ("sum", False), ("out", True)])
        neurons = [Neuron(nm["in1"], p["k1"], [relay()]), Neuron(nm["in2"], p["k2"], [relay()]), Neuron(nm["sum"], 0, [relay()]), Neuron(nm["out"])]
        return Snp(neurons, [(nm["in1"], nm["sum"]), (nm["in2"], nm["sum"]), (nm["sum"], nm["out"])], nm["out"], family, p)
    if family == "minmax":
        nm = names_for(scheme, [("in1", False), ("in2", False), ("min_gate", False), ("diff_gate", False), ("out_min", True), ("out_max", True)])
        neurons = [Neuron(nm["in1"], p["n1"], [relay()]), Neuron(nm["in2"], p["n2"], [relay()]),
                   Neuron(nm["min_gate"], 0, [Rule(2, 1), Rule(1, 0)]), Neuron(nm["diff_gate"], 0, [Rule(2, 0), Rule(1, 1)]),
                   Neuron(nm["out_min"]), Neuron(nm["out_max"])]
        syn = [(nm["in1"], nm["min_gate"]), (nm["in1"], nm["diff_gate"]), (nm["in2"], nm["min_gate"]), (nm["in2"], nm["diff_gate"]),
               (nm["min_gate"], nm["out_min"]), (nm["min_gate"], nm["out_max"]), (nm["diff_gate"], nm["out_max"])]
        return Snp(neurons, syn, nm["out_max"], family, p)
    if family == "gate":
        nm = names_for(scheme, [("in1", False), ("in2", False), ("gate", False), ("out", True)])
        rules = {"AND": [Rule(2, 1), Rule(1, 0)], "OR": [Rule(2, 1), Rule(1, 1)], "XOR": [Rule(1, 1), Rule(2, 0)]}[p["kind"]]
        neurons = [Neuron(nm["in1"], p["x"], [Rule(1, 1)]), Neuron(nm["in2"], p["y"], [Rule(1, 1)]), Neuron(nm["gate"], 0, rules), Neuron(nm["out"])]
        return Snp(neurons, [(nm["in1"], nm["gate"]), (nm["in2"], nm["gate"]), (nm["gate"], nm["out"])], nm["out"], family, p)
    if family == "divider":
        nm = names_for(scheme, [("src", False), ("counter", False), ("out", True)])
        neurons = [Neuron(nm["src"], p["n"], [relay()]), Neuron(nm["counter"], 0, [Rule(p["k"], 1)]), Neuron(nm["out"])]
        return Snp(neurons, [(nm["src"], nm["counter"]), (nm["counter"], nm["out"])], nm["out"], family, p)
    if family == "tree":
        levels, idx = [[("root", False)]], 0
        for d in range(1, p["depth"] + 1):
            levels.append([(f"n{d}_{i}", d == p["depth"]) for i in range(1, p["fanout"] ** d + 1)])
        roles = [r for level in levels for r in level]
        nm = names_for(scheme, roles)
        neurons, syn = [], []
        for d, level in enumerate(levels):
            for i, (role, sink) in enumerate(level):
                neurons.append(Neuron(nm[role], p["k"] if d == 0 else 0, [] if sink else [relay()]))
                if d:
                    syn.append((nm[levels[d - 1][i // p["fanout"]][0]], nm[role]))
        return Snp(neurons, syn, nm[levels[-1][0][0]], family, p)
    if family == "delay_line":
        roles = [("src", False)] + [(f"relay{i}", False) for i in range(1, p["relays"] + 1)] + [("out", True)]
        nm = names_for(scheme, roles)
        order = [r for r, _ in roles]
        neurons = [Neuron(nm["src"], 1, [Rule(1, 1, delay=p["delays"][0])])]
        neurons += [Neuron(nm[r], 0, [Rule(1, 1, delay=p["delays"][i + 1])]) for i, r in enumerate(order[1:-1])] + [Neuron(nm["out"])]
        snp = Snp(neurons, [(nm[a], nm[b]) for a, b in zip(order, order[1:])], nm["out"], family, p)
        snp.expected = {nm["out"]: 1}
        return snp
    raise ValueError(family)


def random_params(family, rng):
    if family == "chain":
        return {"relays": rng.randint(1, 5), "k": rng.randint(1, 6)}
    if family == "fanout":
        return {"m": rng.randint(2, 5), "k": rng.randint(1, 4)}
    if family == "adder":
        while True:
            k1, k2 = rng.randint(0, 6), rng.randint(0, 6)
            if k1 + k2:
                return {"k1": k1, "k2": k2}
    if family == "minmax":
        return {"n1": rng.randint(1, 6), "n2": rng.randint(1, 6)}
    if family == "gate":
        return {"kind": rng.choice(["AND", "OR", "XOR"]), "x": rng.randint(0, 1), "y": rng.randint(0, 1)}
    if family == "divider":
        return {"n": rng.randint(2, 12), "k": rng.randint(2, 4)}
    if family == "tree":
        depth, fanout = rng.choice([(2, 2), (2, 3), (3, 2)])
        return {"depth": depth, "fanout": fanout, "k": rng.randint(1, 3)}
    if family == "delay_line":
        relays = rng.randint(1, 3)
        return {"relays": relays, "delays": [rng.randint(1, 3) for _ in range(relays + 1)]}


FAMILIES = ["chain", "fanout", "adder", "minmax", "gate", "divider", "tree", "delay_line"]

INTRO = {
    "chain": "a relay chain that carries {k} spike(s) from the first neuron through {relays} intermediate neuron(s) to the last one",
    "fanout": "a broadcaster: one source neuron with {k} spike(s) that copies every spike to {m} output neurons",
    "adder": "a unary adder: it adds {k1} and {k2}, so the output neuron should collect {total} spikes",
    "minmax": "a unary minimum/maximum unit for the numbers {n1} and {n2}: out of it come the smaller and the larger number as spike counts",
    "gate": "a logic {kind} gate on single-spike signals (input signals {x} and {y}, where 1 means a spike is present)",
    "divider": "a unary divider: {n} spikes are counted in groups of {k}, one output spike per complete group",
    "tree": "a broadcast tree of depth {depth} with fan-out {fanout} that delivers {k} spike(s) to every leaf",
    "delay_line": "a delay line: one spike travels through {relays} relay neuron(s) with delays {delays}",
}


# ---------- requests ----------

def plural(n, word="spike"):
    return f"{n} {word}{'' if n == 1 else 's'}"


def rule_text(r, rng):
    emit = "send nothing" if not r.produced else f"send {plural(r.produced)} to every target neuron"
    after = f", with a delay of {plural(r.delay, 'step')}" if r.delay else ""
    if r.guard == "atleast1":
        lead = rng.choice(["whenever it holds at least one spike", "as long as it has at least one spike"])
        return f"{lead}, consume {plural(r.consumed)} and {emit}{after}"
    lead = rng.choice([f"when it holds exactly {plural(r.g)}", f"if its spike count is exactly {r.g}"])
    if not r.produced:
        return f"{lead}, forget {plural(r.consumed)} (forgetting rule){after}"
    return f"{lead}, consume {plural(r.consumed)} and {emit}{after}"


def groups(snp):
    """Neurons with identical initial spikes and rules are described together."""
    by = {}
    for n in snp.neurons:
        by.setdefault((n.spikes, tuple((r.consumed, r.produced, r.guard, r.g, r.delay) for r in n.rules)), []).append(n)
    return list(by.values())


def describe(snp, style, rng):
    params = {**snp.params, **({"delays": ", ".join(map(str, snp.params["delays"]))} if "delays" in snp.params else {})}
    intro = INTRO[snp.family].format(total=snp.params.get("k1", 0) + snp.params.get("k2", 0), **params)
    body = []
    for grp in groups(snp):
        who = ", ".join(n.name for n in grp)
        many = len(grp) > 1
        if grp[0].spikes:
            head = f"{who} {'start' if many else 'starts'} with {plural(grp[0].spikes)}"
        else:
            head = f"{who} {'start' if many else 'starts'} empty"
        rules = [rule_text(r, rng) for r in grp[0].rules]
        body.append((head, rules if rules else [f"{'have' if many else 'has'} no rules and {'only collect' if many else 'only collects'} spikes"]))
    syn = {}
    for s, t in snp.synapses:
        syn.setdefault(s, []).append(t)
    syn_text = "; ".join(f"{s} -> {', '.join(ts)}" for s, ts in syn.items())
    tail = f"Synapses: {syn_text}. The output neuron is {snp.output}."
    if style == "terse":
        facts = "; ".join(f"{h} ({'; '.join(rs)})" for h, rs in body)
        return f"Make a spiking neural P system: {facts}. Synapses: {syn_text}. Output neuron: {snp.output}."
    if style == "specification":
        lines = ["Neurons and rules:"] + [f"- {h}; " + "; ".join(rs) + "." for h, rs in body]
        return "\n".join(lines) + f"\n{tail}"
    if style == "domain":
        lines = [f"Model {intro}."] + [f"{h}; " + "; ".join(rs) + "." for h, rs in body]
        return " ".join(lines) + f" {tail}"
    if style == "conversational":
        flat = " ".join(f"{h}, and then: {'; '.join(rs)}." for h, rs in body)
        return f"I need an SNP for {intro}. {flat} {tail}"
    steps = [f"{i}. {h}: " + "; ".join(rs) + "." for i, (h, rs) in enumerate(body, 1)]
    steps.append(f"{len(steps) + 1}. Connect the neurons: {syn_text}.")
    steps.append(f"{len(steps) + 1}. Mark {snp.output} as the output neuron.")
    return f"Build {intro} in these steps:\n" + "\n".join(steps)


STYLES = ["terse", "specification", "domain", "conversational", "stepwise"]


def goal_text(snp, expected, rng):
    """Behaviour-only request: neuron names, initial spikes, connections in words and the final spike counts, but no rules."""
    n, p = [x.name for x in snp.neurons], snp.params
    names = lambda xs: ", ".join(xs)
    lead = rng.choice(["Design an SNP system", "Write a spiking neural P system", "I need a spiking neural P system"])
    if snp.family in ("chain", "delay_line"):
        start = p.get("k", 1)
        body = (f"{lead} that moves {plural(start)} from neuron {n[0]} to the output neuron {n[-1]}, "
                f"passing through {names(n[1:-1])} in this order.")
        if snp.family == "delay_line":
            body += f" The firing delays are {', '.join(map(str, p['delays']))} steps for {names(n[:-1])} respectively."
    elif snp.family == "fanout":
        body = f"{lead} in which {n[0]} starts with {plural(p['k'])} and every output neuron ({names(n[1:])}) gets a copy of each spike."
    elif snp.family == "adder":
        body = (f"{lead} that adds {p['k1']} and {p['k2']} in unary: {n[0]} starts with {plural(p['k1'])}, {n[1]} with {plural(p['k2'])}, "
                f"both send their spikes to {n[2]}, which forwards them to the output neuron {n[3]}.")
    elif snp.family == "minmax":
        body = (f"{lead} that computes the minimum and maximum of {p['n1']} and {p['n2']} in unary. {n[0]} starts with "
                f"{plural(p['n1'])} and {n[1]} with {plural(p['n2'])}; both feed the helper neurons {n[2]} and {n[3]}, "
                f"and the results collect in {n[4]} (minimum) and {n[5]} (maximum).")
    elif snp.family == "gate":
        body = (f"{lead} that works as a logic {p['kind']} gate: {n[0]} starts with {plural(p['x'])} and {n[1]} with {plural(p['y'])} "
                f"(one spike means true). Both fire into {n[2]} in the same step, and {n[2]} reports the result to {n[3]}.")
    elif snp.family == "divider":
        body = (f"{lead} that divides {p['n']} by {p['k']} in unary: {n[0]} starts with {plural(p['n'])} and passes them one per step "
                f"to {n[1]}, which sends one spike to the output neuron {n[2]} for every complete group of {p['k']}.")
    elif snp.family == "tree":
        children = {}
        for s, t in snp.synapses:
            children.setdefault(s, []).append(t)
        links = "; ".join(f"{s} feeds {names(ts)}" for s, ts in children.items())
        body = f"{lead} shaped as a broadcast tree: {n[0]} starts with {plural(p['k'])}; {links}."
    else:
        raise ValueError(snp.family)
    by_count = {}
    for s, c in expected.items():
        by_count.setdefault(c, []).append(s)
    want = ", ".join(f"{ss[0]} must hold {plural(c)}" if len(ss) == 1 else f"{names(ss)} must each hold {plural(c)}"
                     for c, ss in by_count.items())
    return f"{body} When the system halts, {want}."


# ---------- validation ----------

def sink_counts(output):
    configs = evaluate.parse_configs(output)
    final = configs[-1] if configs else []
    halted = "System halted" in output
    return {i["name"]: i["objects"].get("a", 0) for i in final}, halted


def check_format(snp, fmt, code, expected):
    ext = FORMAT_EXT[fmt]
    with __import__("tempfile").TemporaryDirectory(prefix="snpgen_") as t:
        path = Path(t) / f"system{ext}"
        path.write_text(code, encoding="utf-8")
        xml, kpl, log = snp_collect.translate(path, fmt)
    if not kpl:
        return False, f"translate: {log[-120:]}"
    dialect = "kplt" if snp_collect.TEMPLATE_RE.search(kpl) else "kpl"
    res = validate.simulate({"id": "g", "dialect": dialect, "code": kpl, "source": ""}, validate.DEFAULT_KPW, 90, 300, 1)
    if res["status"] != "ok":
        return False, f"kpw {res['status']}: {res['message'][:100]}"
    counts, halted = sink_counts(res["output"])
    got = {name: counts.get(name, 0) for name in expected}
    if not halted:
        return False, "did not halt"
    return got == expected, f"sinks {got}, expected {expected}"


def process(spec):
    family, params, scheme, seed = spec
    snp = build(family, params, scheme)
    expected = snp.expected or simulate(snp)
    rng = random.Random(seed)
    results = {fmt: check_format(snp, fmt, EXPORTERS[fmt](snp), expected) for fmt in EXPORTERS}
    prompts = [{"style": s, "text": describe(snp, s, random.Random(f"{seed}{s}"))} for s in rng.sample(STYLES, rng.randint(3, 5))]
    prompts.append({"style": "goal", "text": goal_text(snp, expected, random.Random(f"{seed}goal"))})
    return snp, expected, results, prompts


def signature(xml_text):
    """Structure of an snpSystem XML with neuron names abstracted away: neuron (spikes, rules) and synapse endpoints."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml_text.encode("utf-8").lstrip(b"\xef\xbb\xbf"))
    node = {n.get("id"): (int(n.get("initialSpikes") or 0),
                           tuple(sorted((r.get("regex"), r.get("consumed"), r.get("produced"), r.get("delay") or "0") for r in n.iter("rule"))))
            for n in root.iter("neuron")}
    edges = sorted((node.get(s.get("source")), node.get(s.get("target")), s.get("weight") or "1") for s in root.iter("synapse"))
    return repr((root.get("type") or "standard", sorted(node.values()), edges))


def eval_signatures():
    import eval_snp
    return {signature(t["reference"]) for t in eval_snp.TASKS}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=200)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    rng = random.Random(args.seed)
    evals, skipped_eval = eval_signatures(), 0
    specs, seen, active, misses = [], set(), list(FAMILIES), {f: 0 for f in FAMILIES}
    while len(specs) < args.count and active:
        family = active[len(specs) % len(active)]
        params, scheme = random_params(family, rng), rng.choice(["indexed", "descriptive"])
        key = (family, json.dumps(params, sort_keys=True), scheme)
        if key in seen or signature(to_xml(build(family, params, scheme))) in evals:
            skipped_eval += key not in seen
            seen.add(key)
            misses[family] += 1
            if misses[family] > 300:  # the family has run out of distinct parameter combinations
                active.remove(family)
            continue
        misses[family] = 0
        seen.add(key)
        specs.append((family, params, scheme, rng.randint(0, 10**9)))

    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        done = list(pool.map(process, specs))

    records, failures = [], {}
    for (family, params, scheme, _), (snp, expected, results, prompts) in zip(specs, done):
        name = f"{family}_" + "_".join("-".join(map(str, v)) if isinstance(v, list) else str(v) for v in params.values()) + f"_{scheme}"
        for fmt, (ok, detail) in results.items():
            if not ok:
                failures.setdefault((family, fmt), []).append(detail)
                continue
            code = EXPORTERS[fmt](snp)
            records.append({"id": hashlib.sha256((name + fmt + code).encode()).hexdigest()[:12], "system": name, "system_id": f"gen:{family}",
                            "format": fmt, "variant": snp.variant, "path": "generated", "code": code, "origin": "generated", "prompts": prompts})
    OUT.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    print(f"{len(specs)} systems -> {len(records)} verified representations -> {OUT}")
    for (family, fmt), details in sorted(failures.items()):
        print(f"  {family:11} {fmt:7} failed {len(details):3}x  e.g. {details[0][:110]}")


if __name__ == "__main__":
    main()
