# Verification and validation

Two different questions decide whether a result can be trusted:

- **Verification** — does the code solve its model correctly? This page lists
  the evidence the package carries for that.
- **Validation** — does the model describe a real installation? That needs
  comparisons with measurements, and for those the answer is plain:
  **groundinsight is not yet validated against field measurements.** The
  [comparison with other programs](#programs-of-other-origin) does not replace
  them: it works with calculated impedances throughout.

## Closed-form reference cases

`gi.run_reference_cases()` runs six configurations whose answer is known in
closed form through the ordinary public API and compares. Each case names the
boundary conditions under which its closed form holds, and its docstring
derives the closed form, so it can be checked line by line against the
literature (see [Reference cases](../api/reference.md)). A deviation beyond the
tolerance means that either the model is wrong or a condition was not met.

The table below is produced when this site is built, from the cases in
`REFERENCE_CASES` and one run of `gi.run_reference_cases()`:

<!-- reference-cases-table -->

The same call is a quick self-test of an installation (about 0.2 s):

```python
import groundinsight as gi

table = gi.run_reference_cases()
print(table.select("case", "rel_deviation", "tolerance", "agrees"))
assert table["agrees"].all()
```

## An independent solver in the test suite

The test suite carries a second solver for the stationary model,
`tests/_reference_mna.py`, written from the model description rather than from
the package code: modified nodal analysis with the branch currents as
unknowns, in the physical sign frame (the package eliminates the shield
currents and uses the reversed earth-side frame, see
[Conventions](../reference/conventions.md#signs-and-phase-angles)). Against it,
`run_fault` is checked to 1e-12 on 17 structural networks — chains, rings,
meshes, parallel cables, mixed construction, open ends, two sources, a source
on the fault bus, 0/50/150/250 Hz, inactive elements. On 40 random networks
with [cables in one trench](trench.md), and on further ones at the limits of
distance, length and electrodes, it agrees to 1e-10; the reference solver reads
the positions of the cables and evaluates their mutual impedance itself. On random
networks with [electrodes in the same soil](soil-coupling.md), some of them with
trenches as well, it agrees to 1e-7 at every fault location.

On seeded random meshes the suite checks properties that any correct solution
of the model must have, independent of a second implementation:

- Kirchhoff's current law at every bus and over the whole network;
- reciprocity without coupling: the voltage at one pair of buses per ampere
  injected at another pair equals the reverse;
- passivity and Tellegen's theorem without coupling: the real power the
  sources inject is positive and equals the losses in electrodes and shields.

On a long homogeneous cable run (64 sections) the fault-bus earth potential
rise and the earthing impedance meet the closed forms of the ladder network,
$\lvert u_F\rvert = \lvert 1 - k\rvert\, I\,\lvert Z_\infty\rvert$ and
$Z_\infty = -Z'/2 + \sqrt{Z'^2/4 + Z_e Z'}$, to 1e-5.

## Programs of other origin

The reference solver above was written in this repository, from this
repository's description of the model. A misunderstanding in both would not
show. The test suite therefore also hands networks to programs that others
wrote for other purposes:

- ngspice and OpenDSS solve the same circuit on 104 networks, from 0 to 350 Hz
  and up to the limits of electrodes and lengths, with the same result to
  1e-9 and 1e-8;
- the short-circuit calculation of pandapower returns the earthing impedance
  to 1e-10;
- OpenDSS solves the full three-phase network, with healthy phases,
  distributed capacitances and neutral-point elements. On feeders the model
  meets it to about 1 %, for one earth fault and for a
  [cross-country fault](../howto/cross-country-fault.md); in rings the healthy phases
  shift the reduction factor.

[Comparison with ngspice and OpenDSS](program-comparison.md) shows the
translation, the numbers and an example to repeat.

## Transient solvers

The FFT solver evaluates the stationary formulas per frequency bin, the
state-space solver integrates lumped R/L/C fields in time
([Transient simulation](../transient.md)). A third solver in the test suite,
`tests/_transient_reference.py`, keeps the current of every shield, phase
conductor, source and electrode as an unknown of its own and integrates with the
trapezoidal rule. Both solvers are held against it on a feeder, on rings and on
a mesh with a parallel cable, the state-space solver also for voltage sources and
with cables in a trench, and against
[ngspice](program-comparison.md#in-the-time-domain). On random networks, half of
them with trenches, a sinusoid in steady state gives the phasors of `run_fault`
to ten digits with either solver.

## The examples in this documentation

The worked examples of the how-to pages are scripts in `docs/snippets/` that
the test suite runs. The cable example of
[Bus and branch types from data sheets](../howto/types-from-datasheets.md) is
computed three ways — closed form, Pollaczek's integral, `run_fault` — and the
[EN 50522 example](../howto/en50522-check.md#worked-example) is checked against
an independent nodal solve.

## What is not validated

One measured cross-country fault (in EN 50522 a double earth fault) has been
compared with a calculation of its network: earth potential rise, shield current,
PEN current and earthing impedance agree in magnitude within the range that the
unmeasured inputs, such as the earthing of the other stations, leave open; the
angle of the earthing impedance does not. The data is not public.

No comparison with measured earthing impedances, earth potential rises or
shield currents, and no comparison with another program for earthing systems,
is part of the package or its documentation. The model assumptions that such a
comparison would test — and that bound what to expect from it — are:

- phase conductor and shield of a branch are coupled through one 2x2
  impedance matrix and solved together with the electrodes
  ([Phase currents](phase-currents.md#why-the-shields-belong-in-the-split));
- different branches couple where the input names a common trench, as parallel
  straight conductors at the surface of the earth
  ([Cables in one trench](trench.md#what-is-covered-and-what-is-not));
- only the faulted phase conductor is modelled, not the healthy phases; what
  they change in a ring is [quantified](program-comparison.md#healthy-phases);
- electrodes are lumped impedances to remote earth. They influence each other where
  the input gives their resistance matrix, with its values at direct current
  ([Electrodes in the same soil](soil-coupling.md#what-is-covered-and-what-is-not));
  what is left out without it is
  [estimated and reported](touch-and-transfer.md#what-the-network-says-itself);
- the soil is homogeneous per element (one `rho` per bus and per branch);
- the stationary solve is quasi-stationary: no travelling waves, no soil
  ionisation;
- the impedances are the formulas the user supplies; the package checks their
  syntax and passivity, not their physics.

## References

- Reference cases: [`groundinsight.analysis.reference`](../api/reference.md).
- Test oracles: `tests/_reference_mna.py`, `tests/_external_solvers.py`,
  `tests/_transient_reference.py`;
  physics regressions `tests/test_audit_pass19_physics.py`,
  `tests/test_audit_pass19_transient.py` in the
  [repository](https://github.com/Ce1ectric/groundinsight).
