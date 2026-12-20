"""Generate parametric kP-Lingua systems with requests, verified by simulation in kpw.

Every family builds a model from parameters, together with checks on its simulated result that follow from the design
(closed form). A model is kept only when kpw passes every check under all evaluation seeds and it is not a near-copy of
an evaluation task. Each model gets requests in five styles plus one goal-level ("vague") request.

Usage: python kp_generate.py [--count 300] [--seed 3] [--workers 6]
Output: data/kp_generated_pairs.jsonl
"""
import argparse
import concurrent.futures
import hashlib
import importlib
import json
import random
import re
from dataclasses import dataclass, field
from pathlib import Path

import evaluate
import validate

OUT = Path(__file__).parent / "data" / "kp_generated_pairs.jsonl"


@dataclass
class Rule:
    lhs: str
    rhs: str                       # "{}" consumes without products
    guard: str = ""
    rng: str = ""                  # index range, templates only


@dataclass
class Block:
    kind: str                      # plain | max | choice
    rules: list


@dataclass
class Type:
    name: str
    blocks: list = field(default_factory=list)


@dataclass
class Inst:
    name: str
    type: str
    ms: str = ""
    rng: str = ""


@dataclass
class Model:
    family: str
    params: dict
    types: list
    insts: list
    links: list                    # (text, index range)
    intro: str                     # "... that <intro>"
    vague: str
    checks: list
    steps: int
    defines: dict = field(default_factory=dict)

    @property
    def dialect(self):
        return "kplt" if self.defines or any(r.rng for t in self.types for b in t.blocks for r in b.rules) else "kpl"


# ---------- rendering ----------

def rule_code(r):
    return f"{r.guard + ' : ' if r.guard else ''}{r.lhs} -> {r.rhs} ." + (f" : {r.rng}" if r.rng else "")


def to_code(m):
    lines = []
    if m.defines:
        lines += ["#define " + ", ".join(f"{k} = {v}" for k, v in m.defines.items()), ""]
    for t in m.types:
        if not t.blocks:
            lines.append(f"type {t.name} {{ }}")
            continue
        lines.append(f"type {t.name} {{")
        for b in t.blocks:
            if b.kind == "plain":
                lines += ["    " + rule_code(r) for r in b.rules]
            else:
                lines += [f"    {b.kind} {{"] + ["        " + rule_code(r) for r in b.rules] + ["    }"]
        lines.append("}")
    lines.append("")
    lines += [f"{i.name} {{{i.ms}}} ({i.type}) ." + (f" : {i.rng}" if i.rng else "") for i in m.insts]
    lines.append("")
    lines += [f"{text} ." + (f" : {rng}" if rng else "") for text, rng in m.links]
    return "\n".join(lines).strip() + "\n"


def mult(n, obj):
    return obj if n == 1 else f"{n}{obj}"


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


# ---------- requests ----------

BLOCK_WORDS = {
    "max": ["a max block", "a maximally parallel `max` block", "a `max` block"],
    "choice": ["a choice block", "a `choice` block (one applicable rule per step)", "a `choice` block"],
    "plain": ["plain rules outside any block (each applied at most once per step, in order)",
              "plain sequential rules (no block, each at most once per step)"],
}


def rule_text(r):
    body = f"{r.guard + ' : ' if r.guard else ''}{r.lhs} -> {r.rhs}"
    return f"`{body}`" + (f" for {r.rng}" if r.rng else "")


def type_text(t, rng):
    if not t.blocks:
        return f"type {t.name} has no rules"
    parts = [f"{rng.choice(BLOCK_WORDS[b.kind])} with {', '.join(rule_text(r) for r in b.rules)}" for b in t.blocks]
    if len(parts) == 1:
        return f"type {t.name} has {parts[0]}"
    return f"type {t.name} has, in this order, " + "; then ".join(parts)


def inst_text(i, rng):
    content = f"{{{i.ms}}}" if i.ms else "an empty multiset"
    if i.rng:
        return f"compartments `{i.name}` of type {i.type} with {content} for {i.rng}"
    verb = rng.choice(["starting with", "holding initially", "with initial multiset"])
    return f"{i.name} of type {i.type} {verb} {content}" if i.ms else f"{i.name} of type {i.type}, initially empty"


def link_text(m):
    if not m.links:
        return "no links"
    return ", ".join(f"`{text}`" + (f" for {rng}" if rng else "") for text, rng in m.links)


def header(m):
    if m.dialect == "kplt":
        consts = " and ".join(f"{k} = {v}" for k, v in m.defines.items())
        return f"a kP-Lingua template (.kplt) with constants {consts}" if consts else "a kP-Lingua template (.kplt)"
    return "a kP-Lingua model"


def describe(m, style, rng):
    types = [type_text(t, rng) for t in m.types]
    insts = [inst_text(i, rng) for i in m.insts]
    links = link_text(m)
    if style == "terse":
        return f"Write {header(m)}: {'; '.join(types)}. Instances: {'; '.join(insts)}. Links: {links}."
    if style == "specification":
        lines = [f"Specification for {header(m)}:"]
        if m.defines:
            lines.append("- Constants: " + ", ".join(f"{k} = {v}" for k, v in m.defines.items()))
        lines += [f"- {t[0].upper()}{t[1:]}." for t in types]
        lines += [f"- Instance: {i}." for i in insts]
        lines.append(f"- Links: {links}.")
        return "\n".join(lines)
    if style == "domain":
        return (f"I want to model a system that {m.intro}. Write it as {header(m)}. "
                f"{'. '.join(t[0].upper() + t[1:] for t in types)}. The compartments are {'; '.join(insts)}, with links {links}.")
    if style == "conversational":
        return (f"Hi! I need a kP system that {m.intro}. Could you write {header(m)} for it? "
                f"I'd like these types: {'; '.join(types)}. For the compartments I have {'; '.join(insts)}. Links: {links}.")
    steps = []
    if m.defines:
        steps.append("Declare the constants " + ", ".join(f"{k} = {v}" for k, v in m.defines.items()) + ".")
    steps += [f"Define {t}." for t in types]
    steps.append("Create " + "; ".join(insts) + ".")
    steps.append(f"Add the links: {links}.")
    return f"Build {header(m)} that {m.intro}, step by step:\n" + "\n".join(f"{n}. {s}" for n, s in enumerate(steps, 1))


def vague_text(m):
    tail = ""
    if m.dialect == "kplt":
        tail = " Write it as a .kplt template with " + " and ".join(f"constant {k} = {v}" for k, v in m.defines.items()) + "."
    else:
        tail = " Write a plain .kpl model."
    return m.vague + tail


STYLES = ["terse", "specification", "domain", "conversational", "stepwise"]


# ---------- families ----------

def pick(rng, *options):
    return rng.choice(options)


def relay_chain(rng):
    h, k, rename = rng.randint(1, 4), rng.randint(1, 6), rng.random() < 0.5
    base = pick(rng, "x", "msg", "pkt", "a")
    if rng.random() < 0.5:
        comps = ["src"] + [f"relay{i}" for i in range(1, h + 1)] + ["sink"]
        types = ["Source"] + [f"Relay{i}" for i in range(1, h + 1)] + ["Sink"]
    else:
        comps = [f"c{i}" for i in range(h + 2)]
        types = [f"T{i}" for i in range(h + 2)]
    obj = [f"{base}_{i}" if rename else base for i in range(h + 2)]
    ts = [Type(types[i], [Block("max", [Rule(obj[i], f"{obj[i + 1]} ({types[i + 1]})")])]) for i in range(h + 1)] + [Type(types[-1])]
    insts = [Inst(comps[0], types[0], mult(k, obj[0]))] + [Inst(c, t) for c, t in zip(comps[1:], types[1:])]
    intro = (f"moves {plural(k, 'copy')} of `{obj[0]}` from {comps[0]} through {plural(h, 'relay compartment')} into {comps[-1]}"
             + (", renaming the object at every hop" if rename else ""))
    vague = (f"Build a relay chain: compartment {comps[0]} starts with {k} `{obj[0]}` and every object must travel hop by hop through "
             f"{', '.join(comps[1:-1])} to {comps[-1]}, which must end with all {k} objects" + (f" as `{obj[-1]}`" if rename else "")
             + ". Use one type per compartment so delivery is deterministic.")
    checks = [dict(kind="object", instance=comps[-1], name=obj[-1], op="==", count=k),
              dict(kind="object", instance=comps[0], name=obj[0], op="==", count=0), dict(kind="halts")]
    return Model("relay_chain", dict(h=h, k=k, rename=rename), ts, insts, [(" - ".join(comps), "")], intro, vague, checks, h + 3)


def pair_merge(rng):
    n, p = rng.randint(2, 15), rng.randint(2, 4)
    a, b = pick(rng, ("a", "b"), ("h", "h2"), ("unit", "pair"), ("x", "y"))
    comp, typ = pick(rng, ("pot", "Pot"), ("box", "Merge"), ("vat", "Combiner"))
    ts = [Type(typ, [Block("max", [Rule(mult(p, a), b)])])]
    checks = [dict(kind="object", instance=comp, name=b, op="==", count=n // p),
              dict(kind="object", instance=comp, name=a, op="==", count=n % p), dict(kind="halts")]
    return Model("pair_merge", dict(n=n, p=p), ts, [Inst(comp, typ, mult(n, a))], [],
                 f"merges every {p} copies of `{a}` into one `{b}`, starting from {n} copies", 
                 f"Compartment {comp} holds {n} `{a}`. Merge every group of {p} `{a}` into one `{b}` in one maximally parallel step, "
                 f"so that {comp} ends with {n // p} `{b}` and {n % p} leftover `{a}`.", checks, 4)


def threshold_alarm(rng):
    n, t = rng.randint(5, 30), rng.randint(3, 10)
    x, alarm = pick(rng, ("e", "alert"), ("sig", "flag"), ("hit", "alarm"))
    src, mon, S, M = pick(rng, ("sensor", "hub", "Sensor", "Hub"), ("probe", "panel", "Probe", "Panel"), ("meter", "desk", "Meter", "Desk"))
    ts = [Type(S, [Block("max", [Rule(mult(t, x), f"{alarm} ({M})", guard=f">={t}{x}")])]), Type(M)]
    checks = [dict(kind="object", instance=mon, name=alarm, op="==", count=n // t),
              dict(kind="object", instance=src, name=x, op="==", count=n % t), dict(kind="halts")]
    return Model("threshold_alarm", dict(n=n, t=t), ts, [Inst(src, S, mult(n, x)), Inst(mon, M)], [(f"{src} - {mon}", "")],
                 f"raises one `{alarm}` in {mon} for every complete group of {t} `{x}` events collected by {src}",
                 f"Compartment {src} has collected {n} `{x}` events. For every full group of {t} events it must send one `{alarm}` "
                 f"to the linked compartment {mon}, keeping the rest; {mon} ends with {n // t} `{alarm}` and {src} with {n % t} `{x}`.",
                 checks, 4)


def lookup(rng):
    m = rng.randint(2, 4)
    has = [rng.random() < 0.5 for _ in range(m)]
    has[rng.randrange(m)] = True
    has[rng.randrange(m)] = has[0] if m > 2 else not has[0]
    key, found, none = pick(rng, ("key", "hit", "miss"), ("tok", "found", "none"), ("x", "yes", "no"))
    Q, O = pick(rng, ("Query", "Out"), ("Probe", "Result"))
    q = [f"q{i}" for i in range(1, m + 1)]
    o = [f"out{i}" for i in range(1, m + 1)]
    ts = [Type(Q, [Block("max", [Rule("req", f"{found} ({O})", guard=f">={key} & =req")]),
                   Block("max", [Rule("req", f"{none} ({O})", guard=f"!{key} & =req")])]), Type(O)]
    insts = [Inst(q[i], Q, f"req, {key}" if has[i] else "req") for i in range(m)] + [Inst(o[i], O) for i in range(m)]
    checks = []
    for i in range(m):
        checks += [dict(kind="object", instance=o[i], name=found, op="==", count=int(has[i])),
                   dict(kind="object", instance=o[i], name=none, op="==", count=int(not has[i]))]
    checks.append(dict(kind="halts"))
    with_key = [q[i] for i in range(m) if has[i]]
    return Model("lookup", dict(has=has), ts, insts, [(f"{q[i]} - {o[i]}", "") for i in range(m)],
                 f"answers a lookup in each query compartment: `{found}` when the `{key}` object is present, `{none}` when it is absent",
                 f"Each of the query compartments {', '.join(q)} holds one `req`; only {', '.join(with_key)} also hold `{key}`. "
                 f"Each query must answer its own result compartment ({', '.join(f'{a}->{b}' for a, b in zip(q, o))}) with `{found}` "
                 f"if it has `{key}` and with `{none}` if `{key}` is absent (use a guard on absence).", checks, 3)


def splitter(rng):
    n, p, qn = rng.randint(1, 6), rng.randint(1, 3), rng.randint(1, 3)
    job, l, r = pick(rng, ("job", "l", "r"), ("item", "head", "tail"), ("w", "a", "b"))
    src, left, right, S, L, R = pick(rng, ("src", "left", "right", "Src", "L", "R"), ("split", "east", "west", "Splitter", "East", "West"))
    ts = [Type(S, [Block("max", [Rule(job, f"{mult(p, l)} ({L}), {mult(qn, r)} ({R})")])]), Type(L), Type(R)]
    checks = [dict(kind="object", instance=left, name=l, op="==", count=n * p),
              dict(kind="object", instance=right, name=r, op="==", count=n * qn),
              dict(kind="object", instance=src, name=job, op="==", count=0), dict(kind="halts")]
    return Model("splitter", dict(n=n, p=p, q=qn), ts, [Inst(src, S, mult(n, job)), Inst(left, L), Inst(right, R)],
                 [(f"{src} - {left}", ""), (f"{src} - {right}", "")],
                 f"splits each `{job}` into {p} `{l}` for {left} and {qn} `{r}` for {right}",
                 f"Compartment {src} holds {n} `{job}` and is linked to {left} and {right}. One rule must turn each `{job}` into "
                 f"{p} `{l}` sent to {left} and {qn} `{r}` sent to {right}; at the end {left} has {n * p} `{l}`, {right} has {n * qn} `{r}`.",
                 checks, 3)


def dispenser(rng):
    n, s, c = rng.randint(4, 14), rng.randint(2, 5), rng.randint(1, 3)
    w, drop, tap, tank, T, K = pick(rng, ("w", "drop", "tap", "tank", "Tap", "Tank"), ("grain", "dose", "feeder", "bowl", "Feeder", "Bowl"))
    drops = min(s, n // c)
    ts = [Type(T, [Block("plain", [Rule(mult(c, w), f"{drop} ({K})")])]), Type(K)]
    checks = [dict(kind="object", instance=tank, name=drop, op="==", count=drops),
              dict(kind="object", instance=tap, name=w, op="==", count=n - c * drops)]
    return Model("dispenser", dict(n=n, s=s, c=c), ts, [Inst(tap, T, mult(n, w)), Inst(tank, K)], [(f"{tap} - {tank}", "")],
                 f"releases exactly one `{drop}` per step into {tank}, using {c} `{w}` each time, while {tap}'s {n} `{w}` last",
                 f"Compartment {tap} holds {n} `{w}`. In every step it must use {c} `{w}` to send exactly one `{drop}` to {tank} "
                 f"(never more than one per step), until it runs out; after {s} steps {tank} holds {drops} `{drop}`.", checks, s)


def division_tree(rng):
    d = rng.randint(1, 5)
    g, l, r = pick(rng, ("g", "l", "r"), ("s", "left", "right"), ("gen", "u", "v"))
    typ, root = pick(rng, ("Cell", "root"), ("Node", "c0"), ("Bud", "seed"))
    rules = [Rule(f"{g}_{i}", f"[{g}_{i + 1}, {l}][{g}_{i + 1}, {r}]") for i in range(d)]
    checks = [dict(kind="instances", type=typ, count=2 ** d),
              dict(kind="object", type=typ, name=l, op="==", count=d * 2 ** (d - 1)),
              dict(kind="object", type=typ, name=r, op="==", count=d * 2 ** (d - 1)), dict(kind="halts")]
    return Model("division_tree", dict(d=d), [Type(typ, [Block("choice", rules)])], [Inst(root, typ, f"{g}_0")], [],
                 f"grows a binary tree of {typ} compartments by division for {d} generations, marking the two daughters with `{l}` and `{r}`",
                 f"Start from one {typ} compartment {root} holding `{g}_0`. For {d} generations every compartment divides into two of the "
                 f"same type, the first daughter getting `{l}` and the second `{r}` (daughters keep their parent's marks); "
                 f"generation counters `{g}_0` to `{g}_{d}` stop the growth, leaving {2 ** d} compartments.", checks, d + 2)


def timer_dissolve(rng):
    k = rng.randint(1, 5)
    t, done = pick(rng, ("t", "done"), ("tick", "fin"), ("c", "ok"))
    w, mon, W, M = pick(rng, ("w", "mon", "Worker", "Monitor"), ("job", "log", "Job", "Log"), ("cell", "watch", "Timer", "Watch"))
    rules = [Rule(f"{t}_{i}", f"{t}_{i + 1}") for i in range(k - 1)]
    rules += [Rule(f"{t}_{k - 1}", f"{t}_{k}, {done} ({M})"), Rule(f"{t}_{k}", "#")]
    checks = [dict(kind="status", instance=w, status="Dissolved"),
              dict(kind="object", instance=mon, name=done, op="==", count=1), dict(kind="halts")]
    return Model("timer_dissolve", dict(k=k), [Type(W, [Block("choice", rules)]), Type(M)], [Inst(w, W, f"{t}_0"), Inst(mon, M)],
                 [(f"{w} - {mon}", "")],
                 f"counts {k} steps in {w}, reports `{done}` to {mon} and then dissolves {w}",
                 f"Compartment {w} starts with the timer `{t}_0` and is linked to {mon}. It must count up step by step to `{t}_{k}`; "
                 f"on reaching it, it sends one `{done}` to {mon} and in the next step dissolves itself.", checks, k + 3)


def rewire(rng):
    variant = pick(rng, "both", "create", "cut")
    h, a, b, H, A, B = pick(rng, ("hub", "a", "b", "Hub", "A", "B"), ("sw", "old", "new", "Switch", "Old", "New"),
                            ("node", "left", "right", "Node", "Left", "Right"))
    cut, conn = pick(rng, ("cut", "link"), ("drop", "join"), ("off", "on"))
    rules, ms = [], []
    if variant in ("both", "cut"):
        rules.append(Rule(cut, f"\\- ({A})"))
        ms.append(cut)
    if variant in ("both", "create"):
        rules.append(Rule(conn, f"- ({B})"))
        ms.append(conn)
    insts = [Inst(h, H, ", ".join(ms)), Inst(a, A), Inst(b, B)]
    links = [(f"{h} - {a}", "")]
    checks = [dict(kind="linked", a=h, b=a, when="initial", expect=True)]
    if variant in ("both", "cut"):
        checks.append(dict(kind="linked", a=h, b=a, when="final", expect=False))
    if variant in ("both", "create"):
        checks += [dict(kind="linked", a=h, b=b, when="initial", expect=False), dict(kind="linked", a=h, b=b, when="final", expect=True)]
    what = {"both": f"drops its link to {a} and creates a link to {b}", "create": f"creates a new link to {b}",
            "cut": f"removes its link to {a}"}[variant]
    return Model("rewire", dict(variant=variant), [Type(H, [Block("plain", rules)]), Type(A), Type(B)], insts, links,
                 f"rewires a network: {h}, initially linked to {a}, {what}",
                 f"Compartment {h} is linked to {a} and not to {b}. Using the objects {' and '.join(f'`{x}`' for x in ms)} in {h}, "
                 f"it must {what} in one step.", checks, 3)


def template_counter(rng):
    n = rng.randint(3, 9)
    down = rng.random() < 0.5
    a, tick = pick(rng, ("a", "tick"), ("s", "step"), ("p", "beat"))
    comp, T = pick(rng, ("ctr", "Counter"), ("clock", "Clock"), ("c", "T"))
    rule = Rule(f"{a}_$i$", f"{a}_$i-1$, {tick}", rng="2<=i<=n") if down else Rule(f"{a}_$i$", f"{a}_$i+1$, {tick}", rng="1<=i<n")
    start, end = (f"{a}_$n$", f"{a}_1") if down else (f"{a}_1", f"{a}_{n}")
    checks = [dict(kind="object", instance=comp, name=end, op="==", count=1),
              dict(kind="object", instance=comp, name=tick, op="==", count=n - 1), dict(kind="halts")]
    return Model("template_counter", dict(n=n, down=down), [Type(T, [Block("max", [rule])])], [Inst(comp, T, start)], [],
                 f"counts {'down from' if down else 'up to'} n with indexed objects `{a}_i`, emitting one `{tick}` per step",
                 f"Compartment {comp} holds `{start.replace('$n$', 'n')}`. It must count {'down to' if down else 'up to'} "
                 f"`{end if not down else a + '_1'}` one index per step, producing one `{tick}` each step, so it ends with "
                 f"`{end}` and n-1 `{tick}`.", checks, n + 2, defines={"n": n})


def template_weighted_sum(rng):
    n, d = rng.randint(2, 6), rng.randint(2, 5)
    c, col, v, w = pick(rng, ("c", "col", "v", "w"), ("k", "sum", "u", "g"), ("cell", "acc", "p", "z"))
    total = n * (n + 1) // 2
    ts = [Type("Cell", [Block("max", [Rule(v, f"{v} (Col)")])]), Type("Col", [Block("max", [Rule(f"$d${v}", w)])])]
    insts = [Inst(f"{c}$i$", "Cell", f"$i${v}", "1<=i<=n"), Inst(col, "Col")]
    checks = [dict(kind="object", instance=col, name=w, op="==", count=total // d),
              dict(kind="object", instance=col, name=v, op="==", count=total % d),
              dict(kind="object", instance=f"{c}1", name=v, op="==", count=0), dict(kind="halts")]
    return Model("template_weighted_sum", dict(n=n, d=d), ts, insts, [(f"{c}$i$ - {col}", "1<=i<=n")],
                 f"sums 1+2+...+n tokens from n cells in a collector and packs them in groups of d",
                 f"There are n cells {c}1..{c}n, cell i holding i copies of `{v}`, all linked to a collector {col}. The cells "
                 f"send everything to {col}, which packs every {d} `{v}` into one `{w}`; {col} ends with {total // d} `{w}` "
                 f"and {total % d} `{v}`.", checks, 5, defines={"n": n, "d": d})


def template_row_sums(rng):
    n, m = rng.randint(2, 4), rng.randint(2, 4)
    cols = rng.random() < 0.5
    x = pick(rng, "x", "e", "q")
    comp, T = pick(rng, ("mat", "M"), ("grid", "Grid"), ("table", "Matrix"))
    out = "c_$j$" if cols else "r_$i$"
    checks = ([dict(kind="object", instance=comp, name="c_1", op="==", count=n), dict(kind="object", instance=comp, name=f"c_{m}", op="==", count=n)]
              if cols else [dict(kind="object", instance=comp, name="r_1", op="==", count=m),
                            dict(kind="object", instance=comp, name=f"r_{n}", op="==", count=m)])
    checks += [dict(kind="object", instance=comp, name=f"{x}_1_1", op="==", count=0), dict(kind="halts")]
    ts = [Type(T, [Block("max", [Rule(f"{x}_$i$_$j$", out, rng="1<=i<=n, 1<=j<=m")])])]
    return Model("template_row_sums", dict(n=n, m=m, cols=cols), ts, [Inst(comp, T, f"@{x}_$i$_$j$ : 1<=i<=n, 1<=j<=m@")], [],
                 f"computes the {'column' if cols else 'row'} counts of an n by m grid of objects `{x}_i_j`",
                 f"Compartment {comp} holds one object `{x}_i_j` for every cell of an n x m grid. Turn each of them into a "
                 f"{'column' if cols else 'row'} marker (`c_j` for column j or `r_i` for row i) so that {comp} ends with "
                 f"{'n copies of each c_j' if cols else 'm copies of each r_i'}.", checks, 3, defines={"n": n, "m": m})


def classifier(rng):
    big_t, mid_t = rng.randint(4, 6), rng.randint(2, 3)
    a, big, mid, small = pick(rng, ("a", "big", "mid", "small"), ("coin", "note", "coin5", "cent"), ("u", "hi", "med", "lo"))
    k = rng.randint(2, 3)
    names = [f"k{i}" for i in range(1, k + 1)]
    counts = [rng.randint(1, 20) for _ in range(k)]
    rules = [Rule(mult(big_t, a), big, guard=f">={big_t}{a}"),
             Rule(mult(mid_t, a), mid, guard=f"<{big_t}{a} & >={mid_t}{a}"),
             Rule(a, small, guard=f"<{mid_t}{a} & >={a}")]
    checks, longest = [], 0
    for nm, n in zip(names, counts):
        b, rest = divmod(n, big_t)
        md, sm = divmod(rest, mid_t)
        longest = max(longest, b + md + sm)
        checks += [dict(kind="object", instance=nm, name=big, op="==", count=b), dict(kind="object", instance=nm, name=mid, op="==", count=md),
                   dict(kind="object", instance=nm, name=small, op="==", count=sm), dict(kind="object", instance=nm, name=a, op="==", count=0)]
    checks.append(dict(kind="halts"))
    return Model("classifier", dict(counts=counts, big=big_t, mid=mid_t), [Type("K", [Block("choice", rules)])],
                 [Inst(nm, "K", mult(n, a)) for nm, n in zip(names, counts)], [],
                 f"changes a pile of `{a}` greedily into `{big}` (groups of {big_t}), `{mid}` (groups of {mid_t}) and single `{small}`, one exchange per step",
                 f"Unlinked compartments {', '.join(f'{nm} with {n} `{a}`' for nm, n in zip(names, counts))} each exchange their `{a}` "
                 f"greedily, one exchange per step: {big_t} `{a}` for a `{big}` while possible, then {mid_t} for a `{mid}`, then single ones "
                 f"for `{small}`. Make the rules mutually exclusive with guards.", checks, longest + 2)


def reactor(rng):
    nh, no, ca, cb = rng.randint(2, 12), rng.randint(1, 8), rng.randint(1, 3), rng.randint(1, 2)
    h, o, w = pick(rng, ("h", "o", "w"), ("fuel", "ox", "heat"), ("a", "b", "c"))
    comp, R = pick(rng, ("r", "R"), ("reactor", "Reactor"), ("cell", "Chamber"))
    made = min(nh // ca, no // cb)
    checks = [dict(kind="object", instance=comp, name=w, op="==", count=made),
              dict(kind="object", instance=comp, name=h, op="==", count=nh - ca * made),
              dict(kind="object", instance=comp, name=o, op="==", count=no - cb * made), dict(kind="halts")]
    return Model("reactor", dict(nh=nh, no=no, a=ca, b=cb), [Type(R, [Block("max", [Rule(f"{mult(ca, h)}, {mult(cb, o)}", w)])])],
                 [Inst(comp, R, f"{mult(nh, h)}, {mult(no, o)}")], [],
                 f"reacts {ca} `{h}` with {cb} `{o}` into one `{w}` as often as possible in one step",
                 f"Compartment {comp} holds {nh} `{h}` and {no} `{o}`. In one maximally parallel step, every {ca} `{h}` together with "
                 f"{cb} `{o}` must react into one `{w}`, leaving the rest unreacted ({made} `{w}` in total).", checks, 3)


FAMILIES = {f.__name__: f for f in (relay_chain, pair_merge, threshold_alarm, lookup, splitter, dispenser, division_tree, timer_dissolve,
                                     rewire, template_counter, template_weighted_sum, template_row_sums, classifier, reactor)}


# ---------- verification ----------

def squash(code):
    return re.sub(r"\s+", "", code)


def eval_references():
    return [squash(t["reference"]) for module in ("eval_tasks", "eval_domain") for t in importlib.import_module(module).TASKS]


def verify(model):
    code = to_code(model)
    task = {"id": model.family, "difficulty": "generated", "dialect": model.dialect, "steps": model.steps, "checks": model.checks}
    res = evaluate.score(task, code, validate.DEFAULT_KPW, 90)
    ok = res["status"] == "ok" and res["passed"] == res["total"] and res["dialect_ok"] and not res["flaky"]
    return ok, "; ".join(res["failures"])[:200] or res["status"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=300)
    ap.add_argument("--seed", type=int, default=3)
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()
    rng = random.Random(args.seed)
    refs = eval_references()
    import difflib

    models, seen, misses, active, near_eval = [], set(), {f: 0 for f in FAMILIES}, list(FAMILIES), 0
    while len(models) < args.count and active:
        family = active[len(models) % len(active)]
        model = FAMILIES[family](random.Random(rng.randint(0, 10 ** 9)))
        code = squash(to_code(model))
        if code in seen or any(difflib.SequenceMatcher(None, code, r, autojunk=False).ratio() > 0.8 for r in refs):
            near_eval += code not in seen
            seen.add(code)
            misses[family] += 1
            if misses[family] > 200:  # the family has run out of distinct parameter combinations
                active.remove(family)
            continue
        misses[family] = 0
        seen.add(code)
        models.append(model)

    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        results = list(pool.map(verify, models))

    records, failures = [], {}
    for model, (ok, detail) in zip(models, results):
        if not ok:
            failures.setdefault(model.family, []).append(detail)
            continue
        code = to_code(model)
        key = hashlib.sha256(squash(code).encode()).hexdigest()[:12]
        prng = random.Random(key)
        prompts = [{"style": s, "text": describe(model, s, prng)} for s in prng.sample(STYLES, 3)]
        prompts.append({"style": "vague", "text": vague_text(model)})
        records.append({"id": key, "title": f"{model.family}_{key[:6]}", "system_id": f"gen:{model.family}", "dialect": model.dialect,
                        "folder": "generated", "source": "generated", "origin": "generated", "family": model.family,
                        "params": model.params, "code": code, "prompts": prompts})
    OUT.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    by_family = {}
    for r in records:
        by_family[r["family"]] = by_family.get(r["family"], 0) + 1
    print(f"{len(models)} models -> {len(records)} verified -> {OUT}; skipped {near_eval} near-copies of evaluation tasks")
    print("  per family:", by_family)
    for family, details in failures.items():
        print(f"  FAILED {family}: {len(details)}x, e.g. {details[0]}")


if __name__ == "__main__":
    main()
