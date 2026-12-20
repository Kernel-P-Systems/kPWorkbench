"""Domain-style evaluation tasks: the request states the goal and the observable interface (instance and
object names), but not the types, rules or links. Checks only look at the observable result, so any
correct design passes. Same format as eval_tasks.py; references only prove the checks are satisfiable.
"""

TASKS = [
    dict(
        id="d01_sum_unary", difficulty="domain", dialect="kpl", steps=10,
        instruction="Design a kP system that adds two unary numbers. Compartment `in1` holds 3 copies of `a` and compartment `in2` holds 4 copies of `a`. When the system halts, a compartment named `out` must hold exactly 7 copies of `s` and no `a`. You decide the types, rules and links.",
        reference="""type In { max { a -> s (Out) . } }
type Out { }
in1 {3a} (In) .
in2 {4a} (In) .
out {} (Out) .
in1 - out .
in2 - out .
""",
        checks=[
            dict(kind="object", instance="out", name="s", op="==", count=7),
            dict(kind="object", instance="out", name="a", op="==", count=0),
            dict(kind="halts"),
        ]),
    dict(
        id="d02_double", difficulty="domain", dialect="kpl", steps=10,
        instruction="Compartment `src` holds 5 copies of `x`. Design a system that doubles that number: after halting, a compartment `dst` holds exactly 10 copies of `y`, and `src` holds no `x`.",
        reference="""type S { max { x -> 2y (D) . } }
type D { }
src {5x} (S) .
dst {} (D) .
src - dst .
""",
        checks=[
            dict(kind="object", instance="dst", name="y", op="==", count=10),
            dict(kind="object", instance="src", name="x", op="==", count=0),
            dict(kind="halts"),
        ]),
    dict(
        id="d03_minimum", difficulty="domain", dialect="kpl", steps=10,
        instruction="Compute the minimum of two unary numbers. Compartment `in1` holds 5 copies of `a` and compartment `in2` holds 3 copies of `b`. When the system halts, compartment `out` must hold exactly 3 copies of `m`, one per matched a/b pair. Other compartments may keep leftovers.",
        reference="""type In { max { a -> a (Mix) . b -> b (Mix) . } }
type Mix { max { a, b -> m (Out) . } }
type Out { }
in1 {5a} (In) .
in2 {3b} (In) .
mix {} (Mix) .
out {} (Out) .
in1 - mix .
in2 - mix .
mix - out .
""",
        checks=[
            dict(kind="object", instance="out", name="m", op="==", count=3),
            dict(kind="halts"),
        ]),
    dict(
        id="d04_divmod", difficulty="domain", dialect="kpl", steps=10,
        instruction="Division with remainder in unary. Compartment `calc` holds 17 copies of `a`. Divide by 5: when the system halts `calc` holds the quotient as 3 copies of `q`, the remainder as 2 copies of `r`, and no `a`.",
        reference="""type Calc {
  max { 5a -> q . }
  max { a -> r . }
}
calc {17a} (Calc) .
""",
        checks=[
            dict(kind="object", instance="calc", name="q", op="==", count=3),
            dict(kind="object", instance="calc", name="r", op="==", count=2),
            dict(kind="object", instance="calc", name="a", op="==", count=0),
            dict(kind="halts"),
        ]),
    dict(
        id="d05_parity", difficulty="domain", dialect="kpl", steps=10,
        instruction="Parity checker. Input compartments `in1` (11 copies of `a`) and `in2` (8 copies of `a`). Each input is linked only to its own result compartment: `r1` for in1 and `r2` for in2. When the system halts, `r1` holds exactly one `odd` and no `even`, and `r2` holds exactly one `even` and no `odd`. You may add helper objects to the inputs.",
        reference="""type In {
  max { 2a -> {} . }
  max { =a : a, t -> odd (Res) . }
  max { !a : t -> even (Res) . }
}
type Res { }
in1 {11a, t} (In) .
in2 {8a, t} (In) .
r1 {} (Res) .
r2 {} (Res) .
in1 - r1 .
in2 - r2 .
""",
        checks=[
            dict(kind="object", instance="r1", name="odd", op="==", count=1),
            dict(kind="object", instance="r1", name="even", op="==", count=0),
            dict(kind="object", instance="r2", name="even", op="==", count=1),
            dict(kind="object", instance="r2", name="odd", op="==", count=0),
            dict(kind="halts"),
        ]),
    dict(
        id="d06_publish_subscribe", difficulty="domain", dialect="kpl", steps=10,
        instruction="Publish/subscribe. Publisher `pub` holds 4 messages `m`. Subscribers `s1` and `s2` are each linked to the publisher and must each receive their own copy of every message. When the system halts, `s1` holds 4 `m`, `s2` holds 4 `m`, and `pub` holds none.",
        reference="""type Pub { max { m -> m (Sub1), m (Sub2) . } }
type Sub1 { }
type Sub2 { }
pub {4m} (Pub) .
s1 {} (Sub1) .
s2 {} (Sub2) .
pub - s1 .
pub - s2 .
""",
        checks=[
            dict(kind="object", instance="s1", name="m", op="==", count=4),
            dict(kind="object", instance="s2", name="m", op="==", count=4),
            dict(kind="object", instance="pub", name="m", op="==", count=0),
            dict(kind="halts"),
        ]),
    dict(
        id="d07_token_line", difficulty="domain", dialect="kpl", steps=10,
        instruction="Three compartments `w1`, `w2`, `w3` are connected in a line w1 - w2 - w3. A single `token` starts in `w1`. The token must move along the line, never backwards, and finish in `w3`, with no copy left anywhere else. Choose the types yourself.",
        reference="""type A { max { token -> token (B) . } }
type B { max { token -> token (C) . } }
type C { }
w1 {token} (A) .
w2 {} (B) .
w3 {} (C) .
w1 - w2 - w3 .
""",
        checks=[
            dict(kind="object", instance="w3", name="token", op="==", count=1),
            dict(kind="object", instance="w1", name="token", op="==", count=0),
            dict(kind="object", instance="w2", name="token", op="==", count=0),
            dict(kind="halts"),
        ]),
    dict(
        id="d08_convergecast", difficulty="domain", dialect="kpl", steps=12,
        instruction="Collect values up a tree. The root is `r`; its children are `a1` and `a2`; `l1` and `l2` are leaves under `a1`, and `l3` and `l4` are leaves under `a2` (links only between a parent and its children). Each leaf starts with 2 copies of `v`. Move everything upward so that when the system halts `r` holds all 8 `v` and `a1`, `a2`, `l1`, `l2`, `l3`, `l4` hold none.",
        reference="""type Leaf { max { v -> v (Mid) . } }
type Mid { max { v -> v (Root) . } }
type Root { }
r {} (Root) .
a1 {} (Mid) .
a2 {} (Mid) .
l1 {2v} (Leaf) .
l2 {2v} (Leaf) .
l3 {2v} (Leaf) .
l4 {2v} (Leaf) .
r - a1 .
r - a2 .
a1 - l1 .
a1 - l2 .
a2 - l3 .
a2 - l4 .
""",
        checks=[
            dict(kind="object", instance="r", name="v", op="==", count=8),
            dict(kind="object", instance="a1", name="v", op="==", count=0),
            dict(kind="object", instance="a2", name="v", op="==", count=0),
            dict(kind="object", instance="l1", name="v", op="==", count=0),
            dict(kind="object", instance="l4", name="v", op="==", count=0),
            dict(kind="halts"),
        ]),
    dict(
        id="d09_cell_growth", difficulty="domain", dialect="kpl", steps=3,
        instruction="Exponential growth. A single compartment `c0` of type `Cell` holds one `a`. In every step each cell divides into two cells of the same type, each holding one `a`. After exactly 3 steps there must be 8 active `Cell` compartments, holding 8 `a` in total.",
        reference="""type Cell { a -> [a][a] . }
c0 {a} (Cell) .
""",
        checks=[
            dict(kind="instances", type="Cell", count=8),
            dict(kind="object", type="Cell", name="a", op="==", count=8),
        ]),
    dict(
        id="d10_and_gate_high", difficulty="domain", dialect="kpl", steps=10,
        instruction="Logic AND gate on signals. Input compartments `in1` and `in2` each hold one `hi` (signal high). Output compartment `out` must end up holding exactly one `hi`, because both inputs are high. A gate compartment between inputs and output is up to you.",
        reference="""type In { hi -> hi (G) . }
type G { 2hi -> hi (Out) . }
type Out { }
in1 {hi} (In) .
in2 {hi} (In) .
g {} (G) .
out {} (Out) .
in1 - g .
in2 - g .
g - out .
""",
        checks=[
            dict(kind="object", instance="out", name="hi", op="==", count=1),
            dict(kind="halts"),
        ]),
    dict(
        id="d11_and_gate_low", difficulty="domain", dialect="kpl", steps=10,
        instruction="Logic AND gate on signals. Input `in1` holds one `hi` (signal high) and input `in2` is empty (signal low). Output compartment `out` must end up holding no `hi`. A gate compartment between inputs and output is up to you; the gate must still be built so it would output `hi` if both inputs were high.",
        reference="""type In { hi -> hi (G) . }
type G { 2hi -> hi (Out) . }
type Out { }
in1 {hi} (In) .
in2 {} (In) .
g {} (G) .
out {} (Out) .
in1 - g .
in2 - g .
g - out .
""",
        checks=[
            dict(kind="object", instance="out", name="hi", op="==", count=0),
            dict(kind="status", instance="in1", status="Active"),
            dict(kind="status", instance="in2", status="Active"),
            dict(kind="halts"),
        ]),
    dict(
        id="d12_filter", difficulty="domain", dialect="kpl", steps=10,
        instruction="Filter. Compartment `inp` holds 4 `a`, 6 `b` and 5 `c`. Build a filter so that when the system halts, compartment `out` holds exactly 6 `b` and 5 `c` and no `a`, and the `a` objects have been removed from the system entirely (`inp` holds no `a` either).",
        reference="""type In { max { a -> {} . b -> b (Out) . c -> c (Out) . } }
type Out { }
inp {4a, 6b, 5c} (In) .
out {} (Out) .
inp - out .
""",
        checks=[
            dict(kind="object", instance="out", name="b", op="==", count=6),
            dict(kind="object", instance="out", name="c", op="==", count=5),
            dict(kind="object", instance="out", name="a", op="==", count=0),
            dict(kind="object", instance="inp", name="a", op="==", count=0),
            dict(kind="halts"),
        ]),
    dict(
        id="d13_majority_vote", difficulty="domain", dialect="kpl", steps=12,
        instruction="Majority vote. Voters `v1`, `v2`, `v3` each hold one vote: `v1` holds `yes`, `v2` holds `no`, `v3` holds `no`. A tally compartment `t`, linked to all voters, collects the votes and decides. The verdict is `accepted` if at least two votes are `yes`, otherwise `rejected`. For these votes `t` must end holding exactly one `rejected` and no `accepted`.",
        reference="""type V { max { yes -> yes (T) . no -> no (T) . } }
type T {
  max { >=2yes : 2yes -> accepted . }
  max { <2yes & >=2no : 2no -> rejected . }
}
v1 {yes} (V) .
v2 {no} (V) .
v3 {no} (V) .
t {} (T) .
v1 - t .
v2 - t .
v3 - t .
""",
        checks=[
            dict(kind="object", instance="t", name="rejected", op="==", count=1),
            dict(kind="object", instance="t", name="accepted", op="==", count=0),
            dict(kind="halts"),
        ]),
    dict(
        id="d14_handshake", difficulty="domain", dialect="kpl", steps=10,
        instruction="Connection handshake. Client `c` starts with the objects `connect` and `hello`; server `s` is empty. They are NOT linked at the start. The client must first create a link to the server (triggered by `connect`) and then deliver `hello`. At the end `c` and `s` are linked and `s` holds exactly one `hello`.",
        reference="""type C {
  max { connect -> - (S) . }
  max { hello -> hello (S) . }
}
type S { }
c {connect, hello} (C) .
s {} (S) .
""",
        checks=[
            dict(kind="linked", a="c", b="s", when="initial", expect=False),
            dict(kind="linked", a="c", b="s", when="final", expect=True),
            dict(kind="object", instance="s", name="hello", op="==", count=1),
        ]),
    dict(
        id="d15_ticker", difficulty="domain", dialect="kpl", steps=3,
        instruction="Clock. Compartment `clk` holds 5 `go`, and `log` is a compartment linked to it. In every step the clock must emit exactly one `tick` to `log` and consume exactly one `go`. After exactly 3 steps `log` holds 3 `tick` and `clk` still holds 2 `go`.",
        reference="""type Clock { go -> tick (Log) . }
type Log { }
clk {5go} (Clock) .
log {} (Log) .
clk - log .
""",
        checks=[
            dict(kind="object", instance="log", name="tick", op="==", count=3),
            dict(kind="object", instance="clk", name="go", op="==", count=2),
        ]),
    dict(
        id="d16_allocation", difficulty="domain", dialect="kpl", steps=10,
        instruction="Resource allocation. Compartment `pool` holds 7 `tok` and is linked to workers `w1` and `w2`. The pool must hand out exactly 3 `tok` to `w1` and exactly 4 `tok` to `w2`, and then stop. When the system halts `pool` is empty.",
        reference="""type Pool {
  3tok -> 3tok (W1) .
  4tok -> 4tok (W2) .
}
type W1 { }
type W2 { }
pool {7tok} (Pool) .
w1 {} (W1) .
w2 {} (W2) .
pool - w1 .
pool - w2 .
""",
        checks=[
            dict(kind="object", instance="w1", name="tok", op="==", count=3),
            dict(kind="object", instance="w2", name="tok", op="==", count=4),
            dict(kind="object", instance="pool", name="tok", op="==", count=0),
            dict(kind="halts"),
        ]),
    dict(
        id="d17_triangular_template", difficulty="domain", dialect="kplt", steps=10,
        instruction="Write a .kplt template with `#define n = 5`. Compartment `acc` holds one each of the objects a_1, a_2, ..., a_n (use a multiset iterator); object a_i stands for the number i. When the system halts `acc` holds exactly n(n+1)/2 = 15 copies of `s` and no `a_i` objects, for any n.",
        reference="""#define n = 5
type Acc {
  max {
    a_$i$ -> $i$s . : 1<=i<=n
  }
}
acc {@a_$i$ : 1<=i<=n@} (Acc) .
""",
        checks=[
            dict(kind="object", instance="acc", name="s", op="==", count=15),
            dict(kind="object", instance="acc", name="a_3", op="==", count=0),
            dict(kind="object", instance="acc", name="a_5", op="==", count=0),
            dict(kind="halts"),
        ]),
    dict(
        id="d18_pairing_template", difficulty="domain", dialect="kplt", steps=10,
        instruction="Write a .kplt template with `#define n = 4`. Compartments k1, ..., kn all have the same type, and ki starts with i copies of `u`. Each compartment pairs up its own `u` objects: every two `u` become one `p`, and an odd one out stays as `u`. Generate the compartments by index range.",
        reference="""#define n = 4
type K { max { 2u -> p . } }
k$i$ {$i$u} (K) . : 1<=i<=n
""",
        checks=[
            dict(kind="object", instance="k1", name="u", op="==", count=1),
            dict(kind="object", instance="k2", name="p", op="==", count=1),
            dict(kind="object", instance="k3", name="p", op="==", count=1),
            dict(kind="object", instance="k3", name="u", op="==", count=1),
            dict(kind="object", instance="k4", name="p", op="==", count=2),
            dict(kind="halts"),
        ]),
]
