# Comparison with ngspice and OpenDSS

`groundinsight` solves a linear network, and so do many programs that were
written for other purposes. This page sets its results against three of them:

- [ngspice](https://ngspice.sourceforge.io/), a circuit simulator of the SPICE
  family;
- [OpenDSS](https://opendss.epri.com/), a simulator of electric
  distribution networks, used through
  [OpenDSSDirect.py](https://github.com/dss-extensions/OpenDSSDirect.py);
- [pandapower](https://www.pandapower.org/), a network calculation program,
  here with its short-circuit calculation.

None of them knows what an earthing system is. They get coupled coils,
controlled sources, lines and reactors, and return voltages and currents. The
comparison has two levels, and they answer different questions:

1. **The same equations.** ngspice and OpenDSS solve the circuit of the
   [model](phase-currents.md#one-coupled-solve) with the impedances of
   `groundinsight`. This checks the assembly of the equations, their signs and
   their solution. The results agree to better than $10^{-8}$.
2. **A larger model.** OpenDSS solves the full three-phase network, with every
   conductor and screen, distributed capacitances and the neutral-point
   elements as components. This checks assumptions of the model. The results
   differ, and [the table](#the-full-three-phase-network) shows by how much.

## The model in the terms of the two programs

Every bus of a network becomes two nodes, the phase conductor and the earthing
of the station; the reference node of the program is remote earth.

| `groundinsight` | ngspice | OpenDSS |
|---|---|---|
| electrode $Z_\text{B}$ of a bus | resistor and inductor from the earthing node to node 0 | `Reactor` from the earthing node to node 0 |
| branch with $Z_{pp}$, $Z_s$, $Z_m = R_m + jX_m$ | two loops of resistor and inductor; $X_m$ is the coupling `K` of the inductors, $R_m$ a current-controlled voltage source `H` in each loop | `Line` with two conductors, given by `rmatrix` and `xmatrix`, without capacitance |
| two branches in one [trench](trench.md) | the same pair of `K` and `H` between every conductor of one branch and every conductor of the other | one `Line` for all branches of the section, with the coupling in `rmatrix` and `xmatrix` |
| current source | `I` from the earthing node to the phase node of its bus | `Isource` between the same nodes |
| Thévenin source | `V` in series with its impedance | `Vsource` |
| earth fault | a 0 V source between phase node and earthing node | both conductors end on the earthing node |

The earthing impedance is found in the way it is measured: a second run feeds
1 A from a remote electrode into the earthing of the faulted station, with the
phase conductors open, and reads the potential. The reduction factor of a
program is $r = U_\text{E} / (Z_\text{E} I_\text{F})$ from its own three
numbers.

## An example to repeat

Station A (0.5 Ω) feeds an earth fault of 1000 A at station B (2 Ω) through
5 km of a 150 mm² cable with a screen of 25 mm², the arrangement of
[Capacitive currents](capacitive-currents.md):

```python
--8<-- "docs/snippets/program_comparison.py:network"
```

The two programs need the impedances of the cable as numbers:

```python
--8<-- "docs/snippets/program_comparison.py:numbers"
```

```text
Z_pp = 1.276740 + j3.789393 Ohm
Z_s  = 1.458407 + j3.295099 Ohm
Z_m  = 0.246740 + j3.295099 Ohm
U_A = 117.63 V, U_B = 470.51 V, I_s = 832.90 A
r = 0.3161
```

The same network for ngspice, [`program_comparison.cir`](../snippets/program_comparison.cir):

```text
--8<-- "docs/snippets/program_comparison.cir"
```

and for OpenDSS, [`program_comparison.dss`](../snippets/program_comparison.dss):

```text
--8<-- "docs/snippets/program_comparison.dss"
```

| | `groundinsight` | ngspice | OpenDSS |
|---|---|---|---|
| $U_\text{A}$ | 117.63 V | 117.63 V | 117.63 V |
| $U_\text{E}$ at B | 470.51 V | 470.51 V | 470.51 V |
| screen current | 832.90 A | 832.90 A | 832.90 A |

## Networks compared

The test suite writes these files itself, for 104 networks, and compares the
earth potential of every bus, the current of every shield and of every phase
conductor, the fault current, the earthing impedance and the reduction factor:

- the 17 structural networks of the [solver tests](verification.md#an-independent-solver-in-the-test-suite):
  chains, rings, meshes, parallel cables, open ends, two sources, a source on
  the fault bus, inactive elements, 0 to 250 Hz;
- 40 random networks of three to ten stations from the types of the library:
  cables with screens of 16, 25 and 35 mm², joints between different cables,
  overhead lines with and without earth wire (the latter interrupt the
  shields), rings and parallel cables, current and Thévenin sources, at 50,
  150, 250 and 350 Hz;
- a ring of three cables at its limits: electrodes that are ideal or missing,
  stations side by side (0.1 m) and 200 km apart;
- 40 random networks along one [trench](trench.md) with two to nine branches in
  it: cables that follow one another, pass by stations or run in parallel, in both
  directions, at 0, 50, 150 and 350 Hz. Their mutual impedances do not come
  from the package but from the reference solver of the tests, which reads the
  positions itself.

All quantities agree to $10^{-9}$ with ngspice and to $10^{-8}$ with OpenDSS.
What is left is rounding: OpenDSS converts the angle of a source from degrees
with ten digits of $180/\pi$. A change of 1 % on the mutual impedance of one
cable exceeds these limits by at least five orders of magnitude, so a wrong sign
or factor would show.

The earthing impedance has a third counterpart. An IEC 60909 short-circuit
calculation looks from a bus into a network behind which all infeeds are
shorted; $Z_\text{E}$ looks from a bus into the network of shields that ends at
remote earth through the electrodes. With the electrodes entered as external
grids and the shields as lines, the short-circuit impedance that pandapower
reports at the faulted station is $Z_\text{E}$, to $10^{-10}$ on 27 of these
networks.

### In the time domain

ngspice also integrates the circuit in time, and the two
[transient solvers](../transient.md) can be held against it. The test compares
the potential of every station every 20 µs, on a feeder of three cables, a ring
of two cable types and a ring with an overhead section, for three infeeds:

- 1000 A with a full DC offset that decays with 45 ms, over 200 ms, with the
  state-space solver. The shares of a ring in the DC offset are not those in
  the 50 Hz current;
- a voltage source of 11.5 kV behind (0.5 + j2) Ω, switched on at a zero
  crossing, over 200 ms, with the state-space solver. How the fault current
  rises, settles and divides follows from the impedances of the whole loop;
- a 50 Hz pulse of 1000 A that decays with 20 ms, over 400 ms, with the FFT
  solver.

The state-space solver agrees with ngspice to $10^{-5}$ of the peak in all six
cases, the FFT solver to $2 \cdot 10^{-4}$. The pulse begins with a bend and
therefore holds a few parts in ten thousand above 25 kHz, the highest frequency
that samples every 20 µs can show; half the spacing leaves a quarter of the
difference.

## The full three-phase network

For the second level the test suite describes a 20 kV network to OpenDSS
conductor by conductor from the data-sheet rows of the library: three phase
conductors and three screens per cable, coupled with each other, bonded at the
stations, with the capacitance of each core spread along the cable in ten
pieces; a balanced three-phase infeed; and coil or resistor as elements between
its neutral and the earthing of the substation. Nothing about the earth fault
is prescribed. The charging currents, the current of the coil, the fault
current and what the healthy phases do come out of the solution.

The feeder is the one of
[Capacitive currents](capacitive-currents.md#feeder): 3, 3
and 4 km of 150/25 mm² cable, substation 0.5 Ω, stations 2 Ω, fault at the
last one. The ring has cables with screens of 16, 25 and 35 mm² and four
stations of 1.5 to 4 Ω. In the variants with an overhead section one cable is
replaced by a 20 kV line without earth wire. Values are OpenDSS /
`groundinsight`; the last column is the largest difference of a station
potential, relative to the highest potential in the network.

| Network | Neutral | $I_\text{F}$ in A | $U_\text{E}$ in V | $r$ | Potentials |
|---|---|---|---|---|---|
| feeder | isolated | 27.28 / 27.21 | 9.17 / 9.14 | 0.231 / 0.231 | 0.7 % |
| feeder | resonant | 1.60 / 1.59 | 5.11 / 5.12 | 2.192 / 2.218 | 0.6 % |
| feeder | low impedance | 762.58 / 760.54 | 376.60 / 375.65 | 0.339 / 0.339 | 0.5 % |
| feeder with overhead section | isolated | 19.28 / 19.21 | 10.39 / 10.34 | 0.379 / 0.379 | 0.7 % |
| feeder with overhead section | resonant | 1.10 / 1.12 | 10.28 / 10.32 | 6.554 / 6.487 | 0.4 % |
| feeder with overhead section | low impedance | 684.19 / 681.10 | 702.17 / 699.76 | 0.722 / 0.723 | 0.5 % |
| ring | isolated | 34.91 / 34.88 | 6.06 / 6.00 | 0.202 / 0.200 | 1.2 % |
| ring | resonant | 2.04 / 2.03 | 4.50 / 4.43 | 2.565 / 2.536 | 1.9 % |
| ring | low impedance | 968.62 / 967.92 | 277.60 / 274.38 | 0.333 / 0.330 | 1.5 % |
| ring with overhead section | isolated | 30.91 / 30.88 | 13.19 / 13.70 | 0.286 / 0.298 | 10.3 % |
| ring with overhead section | resonant | 1.81 / 1.80 | 7.66 / 7.60 | 2.849 / 2.833 | 11.4 % |
| ring with overhead section | low impedance | 934.71 / 933.81 | 600.17 / 612.90 | 0.431 / 0.441 | 10.5 % |

The coil carries 105 % of the charging current with 3 % losses. The resistor
has 11 Ω; its current is an input of `groundinsight` and is taken from
OpenDSS.

Two results stand out:

- **Reduction factors above 1 are confirmed.** In the resonant-earthed feeder
  the full network gives $r = 2.19$, the model 2.22. The factor exceeds 1
  because the currents that feed the fault cancel in $I_\text{F}$ but return to
  different stations
  ([why](capacitive-currents.md#above-one)), and that is
  no artefact of the model.
- **On a feeder the model matches the full network to about 1 %. In a ring that
  depends on the construction**, for the reason the next section gives.

### The healthy phases in a ring { #healthy-phases }

The model contains the faulted phase conductor only. In a ring the two healthy
conductors form closed loops as well. The fault induces a voltage in them, and
a current $I_h$ circulates that has the same value in every section. Into the
shield of a section it induces $k\,I_h$ with $k = Z_m/Z_s$. Where $k$ is the
same in all sections, what one section hands to the earthing of a station the
next one takes away, and the earthing network notices nothing. Where $k$
differs, because the screens have different cross-sections or because an
overhead line has no shield at all ($k = 0$), the difference flows into the
earthing of the stations.

100 random rings of each kind show the size of the effect: three to eight
stations of 0.5 to 10 Ω, sections of 0.5 to 5 km, low-impedance neutral. The
first three columns compare the model with the full network. For the last one
the healthy conductors are interrupted at one place and the capacitances left
out, so that they carry no current.

| Ring | $r$, 90 % of the rings | $r$, extremes | Potentials, extreme | $r$, healthy conductors open |
|---|---|---|---|---|
| one cable, 150/25 mm² | 0.0 to 0.0 % | 0.0 to 0.0 % | 1.0 % | 0.0 to 0.0 % |
| conductors of 95 to 240 mm², screens of 25 mm² | 0.0 to 0.1 % | 0.0 to 0.1 % | 1.0 % | 0.0 to 0.0 % |
| screens of 16, 25 and 35 mm² | −1.7 to 0.2 % | −2.8 to 0.4 % | 3.8 % | −0.2 to 0.0 % |
| cables and lines without earth wire | −2.5 to 7.1 % | −5.1 to 11.6 % | 24.8 % | −0.6 to 0.0 % |

A positive deviation means that `groundinsight` gives the higher reduction
factor and earth potential rise. The last column confirms the explanation:
without the currents of the healthy phases the full network returns the values
of the model. The remaining 0.6 % are the currents that circulate between the
three screens of a cable, which the model lumps into one shield.

So in a ring of cables the reduction factor of the model stays within 3 % of
the full network, and within 0.1 % if all screens have the same cross-section.
A ring that closes over a line without earth wire can be off by more than 10 %
at the fault, and the potentials of stations away from it by up to a quarter of
the highest potential.

### A cross-country fault { #cross-country-fault }

Two conductors have an earth fault at the same time, at two different stations (in
EN 50522 a double earth fault). The [how-to](../howto/cross-country-fault.md) replaces
them by one voltage source and one fault on a single conductor. OpenDSS gets both
faults, in the full three-phase network of the how-to with an isolated neutral and a
charging current of 23 A.
Values are OpenDSS / `groundinsight`.

| Faults at | $I''_{kEE}$ in A | $U_\text{E}$ at the first in V | $U_\text{E}$ at the second in V |
|---|---|---|---|
| A3 and B2 | 5242 / 5252 | 3518 / 3527 | 3189 / 3200 |
| A2 and A3 | 6405 / 6404 | 490 / 486 | 1734 / 1737 |
| A3 and B3 | 2066 / 2060 | 1698 / 1698 | 12143 / 12156 |
| B3 and UW | 2453 / 2451 | 14473 / 14460 | 883 / 883 |

Over all 42 pairs of stations the current differs by up to 0.3 % and
$U_\text{E}$ at the two locations by up to 0.7 %. What the model leaves out causes
this: the charging currents, and the currents that circulate between the three
screens of a cable. The replacement itself is exact. Without charging currents, and
with the current of OpenDSS as a given current, the potentials of all stations agree
to $10^{-6}$ in 40 random radial networks with screens of 16, 25 and 35 mm² and
lines without earth wire.

## What the comparison does not show

- **The impedances are shared.** The programs get the impedances of
  `groundinsight`, and the three-phase network uses the same formula for the
  earth return. How well that formula describes a cable in the ground is a
  separate question; [Bus and branch types from data sheets](../howto/types-from-datasheets.md)
  compares it with Pollaczek's integral.
- **It is no validation.** Whether a real installation behaves like the model
  only a measurement can tell; see
  [what is not validated](verification.md#what-is-not-validated).
- **What the model leaves out is left out here too**: layered soil, soil
  ionisation, and in these networks the influence of
  [neighbouring electrodes](soil-coupling.md) on each other.

## Run it yourself

ngspice is a system package (`apt install ngspice`, `brew install ngspice`),
OpenDSS comes with the optional group `programs` of a source checkout:

```bash
poetry install --with dev,programs
poetry run pytest tests/test_program_comparison.py
```

Without a program its tests are skipped; the CI job *Comparison with ngspice
and OpenDSS* installs both and fails if one is missing. The translation of a
network into a netlist and into OpenDSS commands is in
`tests/_external_solvers.py`, the networks and tolerances in
`tests/test_program_comparison.py`.
