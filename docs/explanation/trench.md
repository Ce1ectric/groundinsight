# Cables in one trench

Cables that leave a substation together usually lie side by side for the first
kilometres. A fault on one of them then induces a voltage in the shields of all
the others, almost as strongly as in its own shield, and the currents this
drives change the earth potential rise: at the fault, and at stations of
feeders the fault has nothing to do with. `groundinsight` computes this coupling
between all branches that name the same trench. A branch without that entry
couples to no other branch.

## What the coupling changes

A substation (0.15 + j0.05 Ω) has radial feeders of five stations (5 Ω each,
0.5 km apart). The first cables of all feeders lie in one trench, and a fault
at the third station of feeder 1 draws 1000 A. In the last row a station of
2 Ω is supplied by two parallel cables and is faulted itself. Every cable has a
conductor of 150 mm² and a screen of 25 mm², the frequency is 50 Hz. Each cell
gives the value without the coupling and with it
([`trench.py`](../snippets/trench.py)):

| Network, common length, distance | $U_\text{E}$ in V | highest potential on another feeder in V | $r$ | $Z_\text{E}$ in Ω |
|---|---|---|---|---|
| 2 feeders, 2 km, 0.2 m | 296.5 → 313.3 | 19.1 → 143.3 | 0.324 → 0.372 | 0.916 → 0.842 |
| 4 feeders, 2 km, 0.2 m | 297.4 → 343.0 | 17.2 → 95.0 | 0.324 → 0.432 | 0.917 → 0.794 |
| 6 feeders, 2 km, 0.2 m | 298.3 → 356.0 | 15.7 → 78.3 | 0.325 → 0.456 | 0.918 → 0.781 |
| 4 feeders, 0.5 km, 0.2 m | 230.0 → 236.3 | 17.1 → 35.3 | 0.315 → 0.349 | 0.731 → 0.678 |
| 4 feeders, 5 km, 0.2 m | 332.8 → 451.3 | 12.0 → 159.4 | 0.330 → 0.507 | 1.008 → 0.890 |
| 4 feeders, 2 km, 1 m | 297.4 → 333.9 | 17.2 → 83.5 | 0.324 → 0.401 | 0.917 → 0.832 |
| 4 feeders, 2 km, 20 m | 297.4 → 316.0 | 17.2 → 58.0 | 0.324 → 0.356 | 0.917 → 0.888 |
| double cable, 5 km, 0.2 m | 362.5 → 284.3 | – | 0.317 → 0.190 | 1.144 → 1.495 |

Three things can be read from it:

- **Neighbours that end at other stations raise the potential at the fault.**
  The screen of the faulted cable returns most of the fault current, 836 A of
  the 1000 A in the case of four feeders. The rest induces currents in the
  screens next to it, and they return a part of the fault current as well:
  61 to 76 A each, while the screen of the faulted cable now returns 756 A.
  But the neighbours collect their share at their own stations. It has to get
  there through the soil, and enters it at the faulted station. That raises
  $U_\text{E}$ there and gives the other stations a potential they would not have.
- **A neighbour that ends at the faulted station lowers it.** The two screens of
  the double cable return 905 A together instead of 849 A, and nothing of it
  has to pass through the soil.
- **The common length matters more than the distance.** The distance enters as a
  logarithm, compared with the depth of the earth return (about 930 m at 50 Hz
  and 100 Ω·m). At 1 m the mutual impedance is still 81 % of that at 0.2 m, and a
  parallel route 20 m away raises $U_\text{E}$ by 6 %.

So the [reduction factor](reduction-factors.md#reduction-factor) is no property
of the cable alone. It depends on what else lies in the trench, and on where
that ends.

## How to enter a trench

Five optional fields of a [branch](../api/core_models.md) say where it lies, seen
from above:

| Field | Meaning | Default |
|---|---|---|
| `trench` | name of the trench; the branches with the same name lie in it together | in no trench |
| `trench_position_m` | position of the cable axis across the trench in m, from a line all its branches share | none; needed as soon as the trench holds a second branch |
| `trench_start_km` | where the section of the branch begins, in km from the beginning of the trench | 0 |
| `trench_length_km` | length of that section in km | the length of the branch |
| `trench_start_bus` | the end of the branch that lies at the beginning of its section | the bus all branches of the trench have in common |

The distance of two cables is the difference of their positions, and their
common length is the overlap of their sections. For cables that leave a station
together and share the trench over their whole length, the first two fields are
enough:

```python
--8<-- "docs/snippets/trench.py:input"
```

In a street, cables follow one another and pass by stations. Then each branch
also says where its section begins, and which of its ends lies there:

```text
km       0              0.8                 1.8 2.0
0.0 m    A==== A-B ======B========= B-C =========C
0.2 m    A=============== D-A ===============+
                                             |
                                             +============D
```

```python
--8<-- "docs/snippets/trench.py:street"
```

`gi.trench_couplings` lists the pairs as the solver will use them, without
solving anything, and is the place to check an input:

| `branch_a` | `branch_b` | `distance_m` | `common_length_km` | `same_direction` | `Z_M_Ohm` |
|---|---|---|---|---|---|
| A-B | D-A | 0.2 | 0.8 | false | 0.426 |
| B-C | D-A | 0.2 | 1.0 | false | 0.533 |

`D-A` was entered from D to A, against the direction of the other two. The solver
takes that into account; which end of a branch is entered first changes no
result. [`gi.check_network`](../api/service.md#pre-flight-check) reports a branch
that lies in its trench on its own, which is usually a misspelt name
(`TRENCH_WITHOUT_NEIGHBOUR`), and values that are missing or contradict each
other (`TRENCH_INVALID`). `gi.run_fault` refuses the latter with the same words.

The fields are columns of the table `branches`
([tables and project file](../api/io.md)) and of the branch table in the
[user interface](../getting-started/gui.md).

## The model

### The mutual impedance { #mutual-impedance }

Two conductors with earth return that run parallel at the distance $d$ over the
length $l$ have the mutual impedance

$$
Z_M = l\,\frac{\rho}{\pi d^2}\left[1 - x\,K_1(x)\right],
\qquad x = d\,\sqrt{\frac{j\omega\mu_0}{\rho}},
$$

with the modified Bessel function $K_1$. This is Carson's integral for
conductors at the surface of the earth, solved in closed form. Close together
it is the earth-return term the types of the
[standard library](../reference/standard-types.md) are built from,
$\pi^2 10^{-4} f + j\,4\pi\,10^{-4} f\,\ln(658\sqrt{\rho/f}/d)$ Ω/km; unlike the
logarithm it also holds far apart, where it goes to zero. The specific earth
resistance is the geometric mean of the values of the two branches.

### In the solve

The same impedance acts between every conductor of one branch and every
conductor of the other: shield and shield, phase conductor and shield, phase
conductor and phase conductor. With the matrix $\mathbf M$ of the impedances
between the branches of a trench, zero on its diagonal, the voltages along
the branches are

$$
\begin{aligned}
\Delta \mathbf u &= \mathbf Z_s\,\mathbf I_s + \mathbf Z_m\,\mathbf I_p
                   + \mathbf M\,(\mathbf I_s + \mathbf I_p),\\
\Delta \mathbf V &= \mathbf Z_{pp}\,\mathbf I_p + \mathbf Z_m\,\mathbf I_s
                   + \mathbf M\,(\mathbf I_s + \mathbf I_p).
\end{aligned}
$$

Only the sum of the currents of a cable reaches its neighbours. The equations
take the place of the
[2x2 equations of the single branch](phase-currents.md#one-coupled-solve) and are
solved with all electrodes in one system, so the coupling also acts on the
split of the phase current in a ring, on the loop current of a Thévenin
source and on the earthing impedance.

The impedances of the branches have to fit. A self impedance that leaves out
the earth return, such as the resistance and reactance of the metal alone, is
smaller than the coupling to a neighbour, and such a pair of conductors could
give off power. `gi.run_fault` then raises an error that names the two
branches and their impedances. The formulas for a data sheet are in
[Bus and branch types from data sheets](../howto/types-from-datasheets.md#screenearth-loop-and-coupling).

## What is covered, and what is not

- **Covered:** every solve at network frequencies, and with it sweeps, outage
  studies, the search for the admissible soil resistivity, the
  [splitting at the fault and the location response](decomposition.md).
- **A cable out of service** still couples as long as its screen is earthed at
  both ends. Leave it active and open its phase conductor
  (`phase_impedance_formula="nan"` in its type). `active=False` takes the screen
  out as well, and with it the coupling.
- **Charging currents** couple too. That is exact for cables, whose charging
  current passes from the conductor into the screen and leaves the sum of both
  as it is. For a line without earth wire that shares only a part of its length,
  the mean of its charging current is used.
- **A cable system is one axis.** Its cores lie a few centimetres beside it; at
  a distance of 0.2 m a shift of 4 cm changes $Z_M$ by less than 3 %.
- **The burial depth is left out.** At 1.2 m it changes $Z_M$ by less than 0.2 %
  at 50 Hz and 0.6 % at 350 Hz, in soils from 10 Ω·m on.
- **The healthy phase conductors take no part**, as everywhere in the model
  ([One phase conductor](phase-currents.md#one-phase-conductor)).
- **Transient studies** include the coupling, with both solvers. The FFT solver
  evaluates it at every frequency of its grid and therefore asks for cable types
  whose earth-return resistance grows with the frequency, as in the library
  ([FFT solver](../transient.md#implementation-notes)).

## How it was checked

- The closed form agrees with a numerical evaluation of Carson's integral to
  thirteen digits, from 7 cm to 3 km.
- 40 random streets with cables in both directions, partial sections, rings and
  interrupted screens, and further networks at the limits of distance, length
  and electrodes, agree to $10^{-10}$ with the
  [reference solver](verification.md#an-independent-solver-in-the-test-suite),
  which reads the positions and evaluates the impedance itself.
- [ngspice and OpenDSS](program-comparison.md#networks-compared) solve the same
  streets with the same result.
- A cable cut into sections gives the result of the whole cable, and for a
  growing distance or a vanishing common length the result becomes that without
  a trench.

As for every part of the model, a comparison with measurements is still missing
([what is not validated](verification.md#what-is-not-validated)).

## See also

- [Cables in one trench](../examples/cables_in_one_trench.ipynb), the example
  notebook: a feeder group step by step, with the currents of every screen.
- [`trench_couplings`](../api/trench.md) and the
  [columns of its table](../reference/results.md#trench-couplings).
- [Reduction factors and earthing impedance](reduction-factors.md) for the
  quantities of the first table.
