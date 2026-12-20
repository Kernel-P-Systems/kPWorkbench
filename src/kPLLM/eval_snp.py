"""SNP (spiking neural P system) evaluation tasks.

Requests state the goal and the neurons whose spikes are checked, not the rules. An answer may be written in any format
kPWorkbench reads (P-Lingua, snpSystem XML, Snapse, UPSimulator); evaluate.py translates it to kP-Lingua with
SpikingNeuralPreprocessing and checks the spikes (`a`) left in the named neurons after simulation in kpw.
References only prove that the checks are satisfiable.
"""


def xml(neurons, synapses, output, kind="standard", weights=None):
    """neurons: (id, initial spikes, [(regex, consumed, produced, delay), ...]); weights: {(source, target): w}."""
    lines = [f'<snpSystem type="{kind}" outputNeuron="{output}">', "  <alphabet>", '    <spike symbol="a" />', "  </alphabet>", "  <neurons>"]
    for nid, spikes, rules in neurons:
        if not rules:
            lines.append(f'    <neuron id="{nid}" initialSpikes="{spikes}" />')
            continue
        lines += [f'    <neuron id="{nid}" initialSpikes="{spikes}">', "      <rules>"]
        for i, (regex, consumed, produced, delay) in enumerate(rules, 1):
            kind_ = "spiking" if produced else "forgetting"
            lines.append(f'        <rule id="r{i}" regex="{regex}" consumed="{consumed}" produced="{produced}" delay="{delay}" type="{kind_}" />')
        lines += ["      </rules>", "    </neuron>"]
    lines += ["  </neurons>", "  <synapses>"]
    for s, t in synapses:
        w = (weights or {}).get((s, t))
        lines.append(f'    <synapse source="{s}" target="{t}"' + (f' weight="{w}"' if w else "") + " />")
    lines += ["  </synapses>", "</snpSystem>"]
    return "\n".join(lines)


RELAY = [("a+", 1, 1, 0)]


def spikes(neuron, count):
    return dict(kind="object", instance=neuron, name="a", op="==", count=count)


HALTS = dict(kind="halts")

TASKS = [
    dict(id="s01_relay", difficulty="snp", snp=True, dialect="snp", steps=30,
         instruction="Build a spiking neural P system in which neuron `src` starts with 3 spikes and every spike travels through one intermediate neuron to the output neuron `out`. When the system halts, `out` must hold all 3 spikes.",
         reference=xml([("src", 3, RELAY), ("mid", 0, RELAY), ("out", 0, [])], [("src", "mid"), ("mid", "out")], "out"),
         checks=[spikes("out", 3), spikes("src", 0), HALTS]),
    dict(id="s02_adder", difficulty="snp", snp=True, dialect="snp", steps=30,
         instruction="Design an SNP system that adds two numbers in unary: input neuron `in1` holds 3 spikes and `in2` holds 4 spikes. The output neuron `out` must end with 7 spikes.",
         reference=xml([("in1", 3, RELAY), ("in2", 4, RELAY), ("out", 0, [])], [("in1", "out"), ("in2", "out")], "out"),
         checks=[spikes("out", 7), HALTS]),
    dict(id="s03_doubler", difficulty="snp", snp=True, dialect="snp", steps=30,
         instruction="Neuron `src` holds 4 spikes. Build an SNP system with output neuron `out` that doubles the number: `out` must end with 8 spikes, and `src` with none.",
         reference=xml([("src", 4, [("a+", 1, 2, 0)]), ("out", 0, [])], [("src", "out")], "out"),
         checks=[spikes("out", 8), spikes("src", 0), HALTS]),
    dict(id="s04_broadcast", difficulty="snp", snp=True, dialect="snp", steps=30,
         instruction="Neuron `src` holds 2 spikes and must broadcast them: each of the three output neurons `o1`, `o2` and `o3` must end with 2 spikes.",
         reference=xml([("src", 2, RELAY), ("o1", 0, []), ("o2", 0, []), ("o3", 0, [])], [("src", "o1"), ("src", "o2"), ("src", "o3")], "o1"),
         checks=[spikes("o1", 2), spikes("o2", 2), spikes("o3", 2), HALTS]),
    dict(id="s05_divider", difficulty="snp", snp=True, dialect="snp", steps=40,
         instruction="Divide 9 by 3 in unary with an SNP system: neuron `src` starts with 9 spikes, and the output neuron `out` must receive one spike for every complete group of 3 spikes, ending with 3 spikes.",
         reference=xml([("src", 9, RELAY), ("cnt", 0, [("aaa", 3, 1, 0)]), ("out", 0, [])], [("src", "cnt"), ("cnt", "out")], "out"),
         checks=[spikes("out", 3), HALTS]),
    dict(id="s06_two_paths", difficulty="snp", snp=True, dialect="snp", steps=30,
         instruction="Neuron `src` holds 2 spikes and is connected to the output neuron `out` through two parallel relay neurons `r1` and `r2` (src -> r1 -> out and src -> r2 -> out). Every spike of `src` goes along both paths, so `out` ends with 4 spikes.",
         reference=xml([("src", 2, RELAY), ("r1", 0, RELAY), ("r2", 0, RELAY), ("out", 0, [])],
                       [("src", "r1"), ("src", "r2"), ("r1", "out"), ("r2", "out")], "out"),
         checks=[spikes("out", 4), spikes("r1", 0), spikes("r2", 0), HALTS]),
    dict(id="s07_gather_tree", difficulty="snp", snp=True, dialect="snp", steps=30,
         instruction="Leaf neurons `l1`, `l2`, `l3`, `l4` hold 1, 2, 3 and 4 spikes. Collect everything in a two-level tree: `l1` and `l2` feed neuron `p1`, `l3` and `l4` feed `p2`, and `p1` and `p2` feed the root `root`, which must end with all 10 spikes.",
         reference=xml([("l1", 1, RELAY), ("l2", 2, RELAY), ("l3", 3, RELAY), ("l4", 4, RELAY), ("p1", 0, RELAY), ("p2", 0, RELAY), ("root", 0, [])],
                       [("l1", "p1"), ("l2", "p1"), ("l3", "p2"), ("l4", "p2"), ("p1", "root"), ("p2", "root")], "root"),
         checks=[spikes("root", 10), spikes("p1", 0), spikes("p2", 0), HALTS]),
    dict(id="s08_and_high", difficulty="snp", snp=True, dialect="snp", steps=20,
         instruction="Build a logical AND gate as an SNP system. Inputs `in1` and `in2` each hold one spike (both true). The output neuron `out` must end with exactly one spike. The gate must also give no spike when only one input fires.",
         reference=xml([("in1", 1, [("a", 1, 1, 0)]), ("in2", 1, [("a", 1, 1, 0)]), ("gate", 0, [("aa", 2, 1, 0), ("a", 1, 0, 0)]), ("out", 0, [])],
                       [("in1", "gate"), ("in2", "gate"), ("gate", "out")], "out"),
         checks=[spikes("out", 1), HALTS]),
    dict(id="s09_and_low", difficulty="snp", snp=True, dialect="snp", steps=20,
         instruction="Build a logical AND gate as an SNP system. Input `in1` holds one spike (true) and input `in2` holds none (false). The output neuron `out` must end with no spike, and every spike must be consumed or forgotten so the system halts.",
         reference=xml([("in1", 1, [("a", 1, 1, 0)]), ("in2", 0, [("a", 1, 1, 0)]), ("gate", 0, [("aa", 2, 1, 0), ("a", 1, 0, 0)]), ("out", 0, [])],
                       [("in1", "gate"), ("in2", "gate"), ("gate", "out")], "out"),
         checks=[spikes("out", 0), spikes("gate", 0), HALTS]),
    dict(id="s10_or", difficulty="snp", snp=True, dialect="snp", steps=20,
         instruction="Build a logical OR gate as an SNP system with inputs `in1` (no spike, false) and `in2` (one spike, true). The output neuron `out` must end with exactly one spike; with two true inputs it should also emit only one spike.",
         reference=xml([("in1", 0, [("a", 1, 1, 0)]), ("in2", 1, [("a", 1, 1, 0)]), ("gate", 0, [("a", 1, 1, 0), ("aa", 2, 1, 0)]), ("out", 0, [])],
                       [("in1", "gate"), ("in2", "gate"), ("gate", "out")], "out"),
         checks=[spikes("out", 1), HALTS]),
    dict(id="s11_xor", difficulty="snp", snp=True, dialect="snp", steps=20,
         instruction="Build a logical XOR gate as an SNP system. Both inputs `in1` and `in2` hold one spike (both true), so the output neuron `out` must end with no spike, and the gate must not keep any spike.",
         reference=xml([("in1", 1, [("a", 1, 1, 0)]), ("in2", 1, [("a", 1, 1, 0)]), ("gate", 0, [("a", 1, 1, 0), ("aa", 2, 0, 0)]), ("out", 0, [])],
                       [("in1", "gate"), ("in2", "gate"), ("gate", "out")], "out"),
         checks=[spikes("out", 0), spikes("gate", 0), HALTS]),
    dict(id="s12_minimum", difficulty="snp", snp=True, dialect="snp", steps=40,
         instruction="Compute the minimum of two unary numbers: neuron `in1` holds 4 spikes and `in2` holds 6 spikes, both sending one spike per step. The output neuron `out_min` must end with 4 spikes.",
         reference=xml([("in1", 4, RELAY), ("in2", 6, RELAY), ("gate", 0, [("aa", 2, 1, 0), ("a", 1, 0, 0)]), ("out_min", 0, [])],
                       [("in1", "gate"), ("in2", "gate"), ("gate", "out_min")], "out_min"),
         checks=[spikes("out_min", 4), HALTS]),
    dict(id="s13_delay", difficulty="snp", snp=True, dialect="snp", steps=30,
         instruction="Neuron `src` holds one spike and sends it to neuron `wait`, which forwards it to the output neuron `out` only after a delay of 2 steps. `out` must end with exactly one spike.",
         reference=xml([("src", 1, [("a", 1, 1, 0)]), ("wait", 0, [("a", 1, 1, 2)]), ("out", 0, [])], [("src", "wait"), ("wait", "out")], "out"),
         checks=[spikes("out", 1), HALTS]),
    dict(id="s14_threshold", difficulty="snp", snp=True, dialect="snp", steps=40,
         instruction="Neuron `src` holds 5 spikes and sends them one per step to neuron `acc`. `acc` must stay silent while it collects them and fire a single spike to the output neuron `out` once it holds exactly 5 spikes. `out` ends with one spike.",
         reference=xml([("src", 5, RELAY), ("acc", 0, [("aaaaa", 5, 1, 0)]), ("out", 0, [])], [("src", "acc"), ("acc", "out")], "out"),
         checks=[spikes("out", 1), spikes("acc", 0), HALTS]),
    dict(id="s15_weighted", difficulty="snp", snp=True, dialect="snp", steps=30,
         instruction="Build an SNP system with weighted synapses: neuron `src` holds 2 spikes and is connected to the output neuron `out` by a synapse of weight 3, so every spike sent counts three times. `out` must end with 6 spikes.",
         reference=xml([("src", 2, RELAY), ("out", 0, [])], [("src", "out")], "out", kind="weighted", weights={("src", "out"): 3}),
         checks=[spikes("out", 6), HALTS]),
]
