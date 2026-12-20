# SNP (spiking neural P system) formats supported by kPWorkbench

A spiking neural P system is a directed graph of neurons. Each neuron holds spikes (the object `a`) and has rules `E/a^c -> a^p ; d`: if the neuron's spike count matches the regular expression `E`, it consumes `c` spikes and sends `p` spikes along every outgoing synapse after a delay of `d` steps (default 0). A rule with `p = 0` is a forgetting rule: it only removes spikes. Rules in one neuron are chosen non-deterministically when several apply. Variants: delays, weighted synapses (a spike sent over a synapse counts `weight` times, negative weights inhibit), anti-spikes (`A`, an `a` and an `A` annihilate), and one output neuron whose spike train is the result.

kPWorkbench reads an SNP system in any of four formats, converts it to the intermediate `snpSystem` XML and translates that to kP-Lingua.

## Semantics in kPWorkbench

- A rule without a regular expression fires only when the neuron holds exactly the number of spikes it consumes (`E = a^c`): `[a --> a]` needs exactly one spike. To fire whenever spikes are present, give the expression `a+` (one spike consumed per step while any remain).
- An exact expression such as `aaa` (or `a{3}`) fires only at exactly that count; spikes below it simply accumulate.
- Fired spikes go along every outgoing synapse of the neuron. A neuron with rules but no outgoing synapse destroys what it fires, so neurons that must keep their spikes (outputs, collectors) have no rules.
- Spikes sent in a step arrive at the end of that step; a neuron fires at most one rule per step.
- Weighted synapses exist only in the XML format with `type="weighted"` and a `weight` attribute on each synapse; anti-spikes only in the XML format with `type="antispike"`.

## P-Lingua (`.pli`)

```
@model<spiking_psystems>

def main()
{
    @mu = N0, N1, N2, O3;             /* neurons */
    @ms(N0) = a*2;                    /* initial spikes */
    @ms(N1) = a*3;
    @marcs = (N0, N2);                /* synapses */
    @marcs += (N1, N2);
    @marcs += (N2, O3);

    [a*2 --> a] 'N0 "aa" :: 1;        /* consume 2, send 1, regex "aa", delay 1 */
    [a --> a] 'N1 "a" :: 0;
    [a --> #] 'N2 "aa" :: 0;          /* # = forgetting rule */
}
```
Rules are `[a*c --> a*p]'neuron "regex" :: delay;`; regex and delay are optional. Neuron ranges use indexing: `@mu += {i} : 0 <= i <= 27;` and `@marcs += ({i}, {j}) : 0 <= i <= 1, 4 <= j <= 5;`.

## kPWorkbench XML (`.xml`)

```
<snpSystem type="standard" outputNeuron="O3">      <!-- standard | weighted | antispike -->
  <alphabet><spike symbol="a" /></alphabet>        <!-- antispike: also <antispike symbol="A" /> -->
  <neurons>
    <neuron id="N0" initialSpikes="2">
      <rules>
        <rule id="r1" regex="aa" consumed="2" produced="1" delay="1" type="spiking" />
        <rule id="r2" regex="aa" consumed="1" produced="0" delay="0" type="forgetting" />
      </rules>
    </neuron>
    <neuron id="O3" initialSpikes="0" />
  </neurons>
  <synapses><synapse source="N0" target="O3" /></synapses>   <!-- weighted: weight="2" -->
</snpSystem>
```
Neurons that share rules may use `<neuronTypes><neuronType id="t" threshold="1"><rules>...</rules></neuronType></neuronTypes>` and `type="t"` on each neuron. Anti-spike rules add `producedSymbol="a"` or `"A"`. Indexed neurons and synapses use a `loop="0<=i<=27"` attribute with `{i}` in ids.

## Snapse (`.snapse`)

```
neurons = [N0, N1, N2, O3]:
N0{
    spikes = 2:
    rules = {[aa/aa->a;1]}:      # regex/consumed->produced;delay, a forgetting rule is [aa/a->0;0]
    outsynapses = [N2]:
    outputNeuron = False:
}
```

## UPSimulator (`.txt`)

```
Environment {
    Membrane N0 {
        Object a^2;
        Tunnel N2;
        Rule r1 = a^2/ a^2 -> delay(( a, go N2 ), 1);
    }
    Membrane N2 { Tunnel N3; Rule r1 = a^2/ a -> ( lambda, go all ); }
}
```
`Object a^k` is the initial spike count, `Tunnel` lists the neurons it sends to, `lambda` marks a forgetting rule.
