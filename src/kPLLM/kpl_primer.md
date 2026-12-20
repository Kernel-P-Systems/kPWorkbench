# kP-Lingua primer

kP-Lingua describes a kernel P (kP) system: a set of typed compartments (membranes) holding multisets of objects, rewriting rules, and links between compartments.

## Statements

A kP-Lingua file is a sequence of three statement kinds.

1. Type definition: `type T { ...rules... }`. A type holds the rules shared by every compartment instance of that type; rules are written only inside type definitions, never on instances. `type T {}` is a type without rules.
2. Instance: `name {multiset} (T) .` creates a compartment `name` of type `T` with an initial multiset. `{}` is the empty multiset. Several instances may be comma-separated before the final `.`.
3. Link: `a - b .` connects instances (chains like `a - b - c .` are allowed). Write one link statement per connected pair or chain; there are no comma lists like `a - b, c .`. `* (T)` as an operand stands for every instance of type `T`. An operand may also declare an instance inline: `NC1 - NC3 {} (C3) .`

## Multisets

Objects are identifiers; a multiplicity prefix is an integer: `3a` means three copies of `a`. Elements are comma-separated: `a, 2b, c`. In targeted positions on a rule's right-hand side, `{a, b} (T)` or `a (T)` sends objects to a linked compartment of type `T`; without a target the objects stay in the compartment.

## Rules and execution strategies

A rule is `[guard :] lhs -> rhs .`

Right-hand sides:
- `{}` empty (objects consumed)
- `a, 2b (T), c` multisets, optionally targeted
- `[x, y] (T) [z] (T)` membrane division into several new compartments
- `#` dissolution of the compartment
- `- (T)` creates a link to type `T`, `\- (T)` destroys it

Guards are relational operators (`=`, `>=`, `<=`, `>`, `<`, `!=`) followed by a multiset, e.g. `>=3a`, `=b & <c`; `!a` means `a` is absent. Operands combine with `&` (and) and `|` (or); parentheses group.

A type's rules are grouped into execution strategy blocks, applied in order:
- plain rules (no block): sequence, applied one after another
- `choice { ... }`: one applicable rule is chosen non-deterministically
- `max { ... }`: applicable rules are applied maximally in parallel
- `arbitrary { ... }`: any number of applicable rules is applied

## Simulation semantics (kpw)

- In one step each compartment applies its blocks in the order written, and each block sees the changes made by the blocks before it. Objects sent to other compartments arrive at the end of the step.
- Plain rules (outside any block) are each applied at most once per step, in order. A plain rule that is not applicable also stops the plain rules after it, so wrap rules that must work independently in `max` or `choice` blocks.
- `max` re-checks the guard after every application: `>=3a : 3a -> c` on 7 `a` gives 2 `c` and 1 `a`. `choice` applies one applicable rule once per step.
- A rule whose target is a type picks a random linked compartment of that type each time it is applied. Use distinct types when delivery must be deterministic. `Seed=N` with N>0 makes a run reproducible; `Seed=0` is random.
- A right-hand side may mix kept and targeted objects: `done, ack (Pr)` keeps `done` and sends `ack` to type `Pr`. Link creation `- (T)`, link destruction `\- (T)`, dissolution `#` and division must be the whole right-hand side.
- Multisets are comma-separated on both sides of a rule: `a, b -> c`, never `a b -> c`.
- Dissolution removes the compartment's links and discards its remaining objects; they are not passed to a parent.
- Division `a -> [b][c] .` replaces the compartment by two new compartments of the same type, unnamed, each receiving a copy of the objects left unconsumed plus its own products. Division ends that compartment's step: only the blocks written before the division block run in that step.

## Comments

`/* ... */` and `// ...`.

## Template extension (`.kplt`)

A `.kplt` file is kP-Lingua with a preprocessing layer that expands to plain `.kpl`.
- `#define n = 10, m = 2` declares integer constants (comma or space separated).
- `$expr$` inside an identifier or multiplicity is replaced by the value of an integer expression over the constants and index variables, e.g. `a_$i+1$`, `=$k*100+1$a`.
- A trailing `: 1<=i<=n, 1<=j<=n, i<j` after a rule, instance, or link repeats it for every index combination satisfying the constraints.
- `@a_$i$:0<=i<=bits@` inside a multiset expands to the multiset `a_0, a_1, ..., a_bits`.
- Layout pitfalls: everything after a rule's `: range` to the end of the line is read as the range, so put each indexed rule on its own line and never write `max { a_$i$ -> b . : 1<=i<=n }` on one line. An instance line can contain `@...@` iterators and plain objects, but not a `$expr$` index next to an iterator; use a second iterator for those objects.
- `.kpl` is the fully expanded form: no `#define`, no `$...$`, no index constraints.
