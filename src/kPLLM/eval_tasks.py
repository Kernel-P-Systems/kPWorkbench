"""Held-out evaluation tasks for the kP-Lingua generator.

Each task has a user request, a reference solution (only used by `evaluate.py --self-test` to prove the
checks are satisfiable) and checks that are run on kpw's simulation output. Instance names appear in the
request wherever a check refers to them. None of these models appear in the training corpus.
Check kinds: object, instances, status, linked, halts (see evaluate.py).
"""

TASKS = [
    # ---------------- easy ----------------
    dict(
        id="e01_transfer", difficulty="easy", dialect="kpl", steps=6,
        instruction="Build a kP system with two linked compartments: `src` of type Source holding 5 copies of `a`, and `dst` of type Dest (no rules, initially empty). Type Source has one max-parallel rule that sends every `a` to Dest, turning it into `b`.",
        reference="""type Source { max { a -> b (Dest) . } }
type Dest { }
src {5a} (Source) .
dst {} (Dest) .
src - dst .
""",
        checks=[
            dict(kind="object", instance="dst", name="b", op="==", count=5),
            dict(kind="object", instance="src", name="a", op="==", count=0),
            dict(kind="linked", a="src", b="dst", when="initial"),
            dict(kind="halts"),
        ]),
    dict(
        id="e02_merge_pairs", difficulty="easy", dialect="kpl", steps=6,
        instruction="One compartment `m` of type Merge holding 7 copies of `a`. Merge has a single max-parallel rule that turns every two `a` into one `c`. When the system halts, `m` should hold 3 `c` and 1 `a`.",
        reference="""type Merge { max { 2a -> c . } }
m {7a} (Merge) .
""",
        checks=[
            dict(kind="object", instance="m", name="c", op="==", count=3),
            dict(kind="object", instance="m", name="a", op="==", count=1),
            dict(kind="halts"),
        ]),
    dict(
        id="e03_relay_chain", difficulty="easy", dialect="kpl", steps=8,
        instruction="Three compartments in a chain p - q - r, of types P, Q and R. `p` starts with 4 copies of `t`. Type P moves every `t` to a compartment of type Q (max-parallel). Type Q turns every `t` it holds into `u` and sends it to type R (max-parallel). R has no rules. `q` and `r` start empty.",
        reference="""type P { max { t -> t (Q) . } }
type Q { max { t -> u (R) . } }
type R { }
p {4t} (P) .
q {} (Q) .
r {} (R) .
p - q - r .
""",
        checks=[
            dict(kind="object", instance="r", name="u", op="==", count=4),
            dict(kind="object", instance="p", name="t", op="==", count=0),
            dict(kind="object", instance="q", name="t", op="==", count=0),
            dict(kind="linked", a="p", b="q", when="initial"),
            dict(kind="linked", a="q", b="r", when="initial"),
            dict(kind="halts"),
        ]),
    dict(
        id="e04_guard", difficulty="easy", dialect="kpl", steps=6,
        instruction="Type G has one max block with a single guarded rule: when at least 3 `a` are present, `3a -> c` may be applied. Create two unlinked compartments of type G: `g1` holding 2 `a` and `g2` holding 7 `a`.",
        reference="""type G { max { >=3a : 3a -> c . } }
g1 {2a} (G) .
g2 {7a} (G) .
""",
        checks=[
            dict(kind="object", instance="g1", name="a", op="==", count=2),
            dict(kind="object", instance="g1", name="c", op="==", count=0),
            dict(kind="object", instance="g2", name="c", op="==", count=2),
            dict(kind="object", instance="g2", name="a", op="==", count=1),
        ]),
    dict(
        id="e05_dissolve", difficulty="easy", dialect="kpl", steps=4,
        instruction="Compartment `d` of type D holds one `a` and is linked to an empty compartment `e` of type E (no rules). Type D has the rule `a` -> dissolve the compartment. After the run `d` must be dissolved.",
        reference="""type D { a -> # . }
type E { }
d {a} (D) .
e {} (E) .
d - e .
""",
        checks=[
            dict(kind="status", instance="d", status="Dissolved"),
            dict(kind="status", instance="e", status="Active"),
            dict(kind="halts"),
        ]),
    dict(
        id="e06_link_creation", difficulty="easy", dialect="kpl", steps=4,
        instruction="Compartment `p` of type P holds one `a`; compartment `q` of type Q is empty. They are NOT linked at the start. Type P has the rule `a` -> create a link to a compartment of type Q. Type Q has no rules. After the run `p` and `q` must be linked.",
        reference="""type P { a -> - (Q) . }
type Q { }
p {a} (P) .
q {} (Q) .
""",
        checks=[
            dict(kind="linked", a="p", b="q", when="initial", expect=False),
            dict(kind="linked", a="p", b="q", when="final", expect=True),
        ]),
    dict(
        id="e07_choice_exclusive", difficulty="easy", dialect="kpl", steps=4,
        instruction="Type K has one choice block with three rules: guard `=a` with `a -> x`, guard `=2a` with `2a -> y`, guard `=3a` with `3a -> z`. Make three unlinked compartments of type K: `k1` holding a, `k2` holding 2a and `k3` holding 3a.",
        reference="""type K {
  choice {
    =a : a -> x .
    =2a : 2a -> y .
    =3a : 3a -> z .
  }
}
k1 {a} (K) .
k2 {2a} (K) .
k3 {3a} (K) .
""",
        checks=[
            dict(kind="object", instance="k1", name="x", op="==", count=1),
            dict(kind="object", instance="k2", name="y", op="==", count=1),
            dict(kind="object", instance="k3", name="z", op="==", count=1),
            dict(kind="object", instance="k1", name="a", op="==", count=0),
            dict(kind="object", instance="k3", name="a", op="==", count=0),
        ]),
    dict(
        id="e08_division", difficulty="easy", dialect="kpl", steps=3,
        instruction="Compartment `x` of type X holds one `a`. Type X has the rule `a` -> divide the compartment into two compartments of type X, the first holding `b` and the second holding `c`. After one step the original `x` is divided and there are two new X compartments.",
        reference="""type X { a -> [b][c] . }
x {a} (X) .
""",
        checks=[
            dict(kind="status", instance="x", status="Divided"),
            dict(kind="instances", type="X", count=2),
            dict(kind="object", type="X", name="b", op="==", count=1),
            dict(kind="object", type="X", name="c", op="==", count=1),
        ]),
    dict(
        id="e09_link_destruction", difficulty="easy", dialect="kpl", steps=4,
        instruction="Compartments `p` (type P, holds one `a`) and `q` (type Q, empty, no rules) are linked at the start. Type P has the rule `a` -> destroy the link to the compartment of type Q. After the run `p` and `q` must no longer be linked.",
        reference="""type P { a -> \\- (Q) . }
type Q { }
p {a} (P) .
q {} (Q) .
p - q .
""",
        checks=[
            dict(kind="linked", a="p", b="q", when="initial", expect=True),
            dict(kind="linked", a="p", b="q", when="final", expect=False),
        ]),

    # ---------------- medium ----------------
    dict(
        id="m01_accumulator", difficulty="medium", dialect="kpl", steps=10,
        instruction="Three source compartments `s1`, `s2`, `s3` of type S hold 2, 3 and 4 copies of `a`. Each is linked to one collector `acc` of type Acc. Type S sends every `a` to type Acc (max-parallel). Type Acc turns every three `a` into one `b` (max-parallel). Once everything has moved, `acc` should hold 3 `b` and no `a`.",
        reference="""type S { max { a -> a (Acc) . } }
type Acc { max { 3a -> b . } }
s1 {2a} (S) .
s2 {3a} (S) .
s3 {4a} (S) .
acc {} (Acc) .
s1 - acc .
s2 - acc .
s3 - acc .
""",
        checks=[
            dict(kind="object", instance="acc", name="b", op="==", count=3),
            dict(kind="object", instance="acc", name="a", op="==", count=0),
            dict(kind="linked", a="s1", b="acc", when="initial"),
            dict(kind="linked", a="s3", b="acc", when="initial"),
            dict(kind="halts"),
        ]),
    dict(
        id="m02_tree_broadcast", difficulty="medium", dialect="kpl", steps=10,
        instruction="A tree of compartments, one type per level. Level 0: root `r` of type L0 holding 6 copies of `m`. Level 1: `a1` and `a2` of type L1. Level 2: leaves `l1`, `l2` (children of a1) and `l3`, `l4` (children of a2), all of type L2. Links are parent-child only. Type L0 sends every `m` down to type L1, type L1 sends every `m` down to type L2 (both max-parallel, objects keep the name `m`). L2 has no rules. Which child receives which object does not matter: in the end all 6 `m` must be in the leaves.",
        reference="""type L0 { max { m -> m (L1) . } }
type L1 { max { m -> m (L2) . } }
type L2 { }
r {6m} (L0) .
a1 {} (L1) .
a2 {} (L1) .
l1 {} (L2) .
l2 {} (L2) .
l3 {} (L2) .
l4 {} (L2) .
r - a1 .
r - a2 .
a1 - l1 .
a1 - l2 .
a2 - l3 .
a2 - l4 .
""",
        checks=[
            dict(kind="object", type="L2", name="m", op="==", count=6),
            dict(kind="object", type="L0", name="m", op="==", count=0),
            dict(kind="object", type="L1", name="m", op="==", count=0),
            dict(kind="instances", type="L2", count=4, when="initial"),
            dict(kind="linked", a="r", b="a1", when="initial"),
            dict(kind="linked", a="a2", b="l4", when="initial"),
            dict(kind="linked", a="r", b="l1", when="initial", expect=False),
            dict(kind="halts"),
        ]),
    dict(
        id="m03_parity", difficulty="medium", dialect="kpl", steps=4,
        instruction="Type P has two consecutive max blocks, applied in order within one step. First block: `2a` is removed (rule `2a -> {}`). Second block: when exactly one `a` is left (guard `=a`), the rule `a -> odd` fires. Create two unlinked compartments of type P: `p` holding 7 `a` and `q` holding 6 `a`. After one step `p` holds just `odd` and `q` is empty.",
        reference="""type P {
  max { 2a -> {} . }
  max { =a : a -> odd . }
}
p {7a} (P) .
q {6a} (P) .
""",
        checks=[
            dict(kind="object", instance="p", name="odd", op="==", count=1),
            dict(kind="object", instance="p", name="a", op="==", count=0),
            dict(kind="object", instance="q", name="a", op="==", count=0),
            dict(kind="object", instance="q", name="odd", op="==", count=0),
        ]),
    dict(
        id="m04_mixer", difficulty="medium", dialect="kpl", steps=10,
        instruction="Producers `pa` (type PA, 6 copies of `a`) and `pb` (type PB, 3 copies of `b`) are each linked to a mixer `mix` of type Mix. PA and PB send all their objects to Mix (max-parallel, names unchanged). Mix has one max-parallel rule that consumes one `a` and one `b` together and produces `c`. At the end `mix` holds 3 `c` and 3 `a` and no `b`.",
        reference="""type PA { max { a -> a (Mix) . } }
type PB { max { b -> b (Mix) . } }
type Mix { max { a, b -> c . } }
pa {6a} (PA) .
pb {3b} (PB) .
mix {} (Mix) .
pa - mix .
pb - mix .
""",
        checks=[
            dict(kind="object", instance="mix", name="c", op="==", count=3),
            dict(kind="object", instance="mix", name="a", op="==", count=3),
            dict(kind="object", instance="mix", name="b", op="==", count=0),
            dict(kind="halts"),
        ]),
    dict(
        id="m05_threshold_alarm", difficulty="medium", dialect="kpl", steps=6,
        instruction="Compartment `t` of type T holds 12 copies of `x` and is linked to a monitor `mon` of type Mon (no rules). Type T has one max block with a guarded rule: whenever at least 10 `x` are present, `10x` is consumed and one `alarm` is sent to type Mon. So `mon` ends with exactly one `alarm` and `t` keeps the 2 leftover `x`.",
        reference="""type T { max { >=10x : 10x -> alarm (Mon) . } }
type Mon { }
t {12x} (T) .
mon {} (Mon) .
t - mon .
""",
        checks=[
            dict(kind="object", instance="mon", name="alarm", op="==", count=1),
            dict(kind="object", instance="t", name="x", op="==", count=2),
            dict(kind="halts"),
        ]),

    # ---------------- hard ----------------
    dict(
        id="h01_template_chain", difficulty="hard", dialect="kplt", steps=12,
        instruction="Write a kP-Lingua template (.kplt) with a constant `#define n = 5`. One compartment `s` of type T starts with the single object `a_1`. T has one max block containing the rule family `a_i -> a_(i+1)` for every i from 1 to n-1 (objects named exactly a_1, a_2, ..., a_5). When it halts, `s` holds only `a_5`.",
        reference="""#define n = 5
type T {
  max {
    a_$i$ -> a_$i+1$ . : 1<=i<n
  }
}
s {a_1} (T) .
""",
        checks=[
            dict(kind="object", instance="s", name="a_5", op="==", count=1),
            dict(kind="object", instance="s", name="a_1", op="==", count=0),
            dict(kind="object", instance="s", name="a_3", op="==", count=0),
            dict(kind="halts"),
        ]),
    dict(
        id="h02_template_chain_cells", difficulty="hard", dialect="kplt", steps=6,
        instruction="Write a .kplt template with `#define n = 4`. Create n compartments c1..cn of type Cell, each holding one `x`, linked in a line c1 - c2 - c3 - ... - cn (consecutive pairs only, generated by index range). Type Cell has one max rule `x -> y` that keeps `y` inside the compartment.",
        reference="""#define n = 4
type Cell { max { x -> y . } }
c$i$ {x} (Cell) . : 1<=i<=n
c$i$ - c$i+1$ . : 1<=i<n
""",
        checks=[
            dict(kind="instances", type="Cell", count=4, when="initial"),
            dict(kind="linked", a="c1", b="c2", when="initial"),
            dict(kind="linked", a="c3", b="c4", when="initial"),
            dict(kind="linked", a="c1", b="c4", when="initial", expect=False),
            dict(kind="object", type="Cell", name="y", op="==", count=4),
            dict(kind="object", type="Cell", name="x", op="==", count=0),
        ]),
    dict(
        id="h03_template_transpose", difficulty="hard", dialect="kplt", steps=6,
        instruction="Write a .kplt template with `#define n = 3`. One compartment `m` of type M starts with the n*n objects x_i_j for 1<=i<=n and 1<=j<=n (use a multiset iterator). M has one max block with the rule family `x_i_j -> y_j_i` over all i and j. After one step `m` holds the transposed objects y_j_i.",
        reference="""#define n = 3
type M {
  max {
    x_$i$_$j$ -> y_$j$_$i$ . : 1<=i<=n, 1<=j<=n
  }
}
m {@x_$i$_$j$ : 1<=i<=n, 1<=j<=n@} (M) .
""",
        checks=[
            dict(kind="object", instance="m", name="y_1_3", op="==", count=1),
            dict(kind="object", instance="m", name="y_3_1", op="==", count=1),
            dict(kind="object", instance="m", name="y_2_2", op="==", count=1),
            dict(kind="object", instance="m", name="x_1_2", op="==", count=0),
        ]),
    dict(
        id="h04_template_guard_family", difficulty="hard", dialect="kplt", steps=6,
        instruction="Write a .kplt template with `#define n = 3`. Type W has one choice block with the guarded rule family: for every i from 1 to n, guard `=i a` (exactly i copies of `a`) and rule `i a -> r_i` (so r_1, r_2, r_3). Create three unlinked compartments of type W: `w1` holding a, `w2` holding 2a and `w3` holding 3a.",
        reference="""#define n = 3
type W {
  choice {
    =$i$a : $i$a -> r_$i$ . : 1<=i<=n
  }
}
w1 {a} (W) .
w2 {2a} (W) .
w3 {3a} (W) .
""",
        checks=[
            dict(kind="object", instance="w1", name="r_1", op="==", count=1),
            dict(kind="object", instance="w2", name="r_2", op="==", count=1),
            dict(kind="object", instance="w3", name="r_3", op="==", count=1),
            dict(kind="object", instance="w1", name="a", op="==", count=0),
            dict(kind="object", instance="w3", name="r_1", op="==", count=0),
        ]),
    dict(
        id="h05_template_collector", difficulty="hard", dialect="kplt", steps=10,
        instruction="Write a .kplt template with `#define n = 5`. Compartments c1..cn of type Cell each hold one `a` and are each linked to a single collector `col` of type Col (links generated by index range). Type Cell sends its `a` to type Col (max-parallel). Type Col has the rule that consumes 5 copies of `a` at once and produces `done`. In the end `col` holds exactly one `done` and no `a`.",
        reference="""#define n = 5
type Cell { max { a -> a (Col) . } }
type Col { max { 5a -> done . } }
c$i$ {a} (Cell) . : 1<=i<=n
col {} (Col) .
c$i$ - col . : 1<=i<=n
""",
        checks=[
            dict(kind="object", instance="col", name="done", op="==", count=1),
            dict(kind="object", instance="col", name="a", op="==", count=0),
            dict(kind="instances", type="Cell", count=5, when="initial"),
            dict(kind="linked", a="c3", b="col", when="initial"),
            dict(kind="halts"),
        ]),
    dict(
        id="h06_job_ack", difficulty="hard", dialect="kpl", steps=10,
        instruction="A producer `pr` (type Pr) holds 3 `job` objects and is linked to a worker `w` (type Wk). Pr sends every `job` to Wk (max-parallel). Wk has one max-parallel rule that turns each `job` into `done` (which stays in Wk) and at the same time sends an `ack` back to type Pr. Pr has no other rules. In the end `w` holds 3 `done`, `pr` holds 3 `ack`, and no `job` is left anywhere.",
        reference="""type Pr { max { job -> job (Wk) . } }
type Wk { max { job -> done, ack (Pr) . } }
pr {3job} (Pr) .
w {} (Wk) .
pr - w .
""",
        checks=[
            dict(kind="object", instance="w", name="done", op="==", count=3),
            dict(kind="object", instance="pr", name="ack", op="==", count=3),
            dict(kind="object", instance="pr", name="job", op="==", count=0),
            dict(kind="object", instance="w", name="job", op="==", count=0),
            dict(kind="halts"),
        ]),
]
