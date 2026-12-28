# Electrodes in the same soil

In the network every electrode is an impedance to remote earth. That describes
it completely as long as the electrodes stand far apart. A station and the
houses on its PEN conductor, or two stations in the same street, stand in each
other's potential funnel: the current of one raises the ground at the other.
`groundinsight` takes this into account where the network says how strongly its
electrodes influence each other. The numbers come from a field calculation, which
[groundfield](https://github.com/Ce1ectric/groundfield) makes once for all of
them. An electrode without that entry stands alone.

The network can tell whether it matters. A fault reports electrodes that stand
too close together as `ELECTRODES_CLOSE`
([how it knows](touch-and-transfer.md#what-the-network-says-itself)).

## What the coupling changes

A 20/0.4 kV station (ring electrode with four rods, 17.2 Ω) has five houses
(foundation electrodes, 10.5 Ω each) on its PEN conductor, 25 m from one to the
next. An earth fault in the station draws 1000 A, and no earth wire leads back.
The second network is a substation (mesh electrode, 2.4 Ω) with four such
stations 300 m apart on a cable with a screen of 25 mm². The fault is at the
third of them and draws 1000 A as well. The soil has 100 Ω·m down to 2 m and
500 Ω·m below. Each cell gives the value without the coupling and with it
([`soil.py`](../snippets/soil.py)):

| Network | $Z_\text{E}$ in Ω | $U_\text{E}$ in V | potential of another bus in V |
|---|---|---|---|
| station with five houses | 1.882 → 3.339 | 1881.9 → 3339.3 | H3: 1867.7 → 3325.7 |
| the same, PEN broken after the first house | 6.532 → 7.537 | 6531.8 → 7536.9 | H3: 0.0 → 1411.1 |
| feeder with five stations | 1.732 → 1.815 | 155.3 → 156.8 | S4: 154.5 → 156.0 |
| the same, last section an overhead line | 1.920 → 2.001 | 172.2 → 173.6 | S4: 0.0 → 2.4 |

- **Electrodes close together are worth less than their parallel connection.**
  The six electrodes of the station and its houses would have 1.87 Ω in
  parallel. In the ground, where each stands in the funnel of the others, they
  have 3.34 Ω, and the earthing voltage rises with it.
- **Electrodes take part that no conductor leads to.** Behind the broken PEN
  conductor the houses have no connection to the station. Their foundations
  still take the potential of the soil around them, 1411 V.
- **In a feeder with cable screens $Z_\text{E}$ changes more than $U_\text{E}$**, here
  by 4.8 % against 1.0 %. The current that the stations lead into the soil comes
  out of it again at the substation, whose electrode therefore lowers the ground
  at the stations while they raise it at each other.

## How to enter it

With groundfield in the same environment one call is enough. The world holds
the electrodes at their places in the soil, named like the buses, and without
the lines between them:

```python
# fragment: needs groundfield installed and the network `net`
import groundfield as gf
from groundinsight.integrations import groundfield as feld

world = gf.create_world(soil=gf.TwoLayerSoil(rho_1=100.0, rho_2=500.0, h_1=2.0))
feld.add_electrode(world, "ring", name="S", position=(0.0, 0.0))
for k in range(1, 6):
    feld.add_electrode(world, "foundation", name=f"H{k}", position=(25.0 * k, 15.0))

adapted = feld.adapt(net, world)
gi.run_fault(adapted, "F")
```

`adapted` is a copy of the network with an
[`ElectrodeCoupling`](../api/electrode_coupling.md), which holds the resistance
matrix of the electrodes. Nothing else in the network changes. The steps are in
the guide on [groundfield](../howto/groundfield-characteristics.md#electrodes-close-together-their-coupling-in-the-network).

A matrix from any other field program is entered as it is:

```python
--8<-- "docs/snippets/soil.py:matrix"
```

```python
--8<-- "docs/snippets/soil.py:input"
```

```text title="Output"
shape: (7, 3)
┌──────────┬─────────────┬────────────┐
│ bus_name ┆ EPR_V       ┆ I_bus_A    │
│ ---      ┆ ---         ┆ ---        │
│ str      ┆ f64         ┆ f64        │
╞══════════╪═════════════╪════════════╡
│ UW       ┆ 500.0       ┆ 1000.0     │
│ S        ┆ 3339.337738 ┆ 127.935582 │
│ H1       ┆ 3333.598147 ┆ 186.269507 │
│ H2       ┆ 3329.112599 ┆ 158.091518 │
│ H3       ┆ 3325.68254  ┆ 155.635497 │
│ H4       ┆ 3323.276526 ┆ 162.825513 │
│ H5       ┆ 3321.928644 ┆ 209.27417  │
└──────────┴─────────────┴────────────┘
```

The last house leads most of the current into the soil. It has a neighbour on one
side only.

- **One field calculation for a group.** A bus belongs to at most one coupling:
  two matrices with the same electrode would leave open what the others of one do
  to those of the other. A network can have several groups that do not influence
  each other.
- **The buses keep their own impedance**, from a formula or from a
  [characteristic](../howto/groundfield-characteristics.md). The network uses only
  the values beside the diagonal of the matrix. The diagonal shows whether both
  programs mean the same electrode: if a bus differs from it by more than 20 %,
  `gi.check_network` and `adapt` report `ELECTRODE_MISMATCH`.
- **`rho_Ohm_m` is the soil the matrix belongs to**, one value per bus. Without it
  the present `specific_earth_resistance` of the buses counts.
- **A matrix that no electrodes can have is refused**, for example one with a mutual
  resistance above that of the electrodes themselves.

The coupling is stored with the network, in the
[project file, the tables](../api/io.md) and the [database](../api/database.md).

## The model

For the currents $I_j$ that the electrodes lead into the soil, electrode $i$ has the
potential

$$
u_i = Z_i\,I_i + \sum_{j \neq i} R_{ij}\,I_j ,
$$

with its own impedance $Z_i$ and the mutual resistances $R_{ij}$ of the matrix. With
$\mathbf M$ for these, zero on the diagonal, the currents are

$$
\mathbf I = \left[\operatorname{diag}(\mathbf Z) + \mathbf M\right]^{-1} \mathbf u .
$$

This block takes the place of the admittances $1/Z_i$ in the
[nodal matrix](theory.md#nodal-admittance-formulation) and is solved together with
all shields. `I_bus_A` of a result is the current that the electrode really leads
into the soil.

**The soil is no line.** The block ties the potentials of two buses together, but no
conductor. A fault current finds no way through it: if the cable to the faulted
station is open, there is no fault current, however close the next electrode
stands. [Paths](phase-currents.md) and
[supply areas](capacitive-currents.md) follow the branches alone.

**The matrix belongs to the ground, not to the operating state.** It depends on
where the electrodes are, on their shape and on the soil. Lines, sources, faults
and what is switched off may change without a new field calculation. A bus out of
service leads no current into the soil and raises nothing.

**Another specific earth resistance.** If all layers of the soil scale by the same
factor, all resistances scale with it. If the `specific_earth_resistance` of a bus
changes, its mutual resistances follow the root of the change at both ends,

$$
R_{ij}(\rho) = R_{ij}\sqrt{\frac{\rho_i\,\rho_j}{\rho_{i,0}\,\rho_{j,0}}} ,
$$

so [sweeps](../howto/sweeps.md) and the search for the
[admissible resistivity](../howto/inverse-rho.md) need no further field
calculation. A soil whose layers change by different factors does.

## Touch voltages

A touch factor `k_touch` belongs to an electrode that
[stands alone](touch-and-transfer.md#electrodes-that-see-each-other). Among others
the ratio of touch voltage and potential depends on all their currents. In the
example, groundfield (backend `mom`) gives for the fault in the station:

| | S | H1 | H2 | H3 | H4 | H5 |
|---|---|---|---|---|---|---|
| touch voltage in V | 734 | 631 | 471 | 456 | 487 | 705 |
| `k_touch` times the potential, in V | 1027 | 936 | 935 | 934 | 933 | 933 |
| touch voltage with the PEN broken after H1, in V | 1943 | 2083 | 642 | 73 | 126 | 218 |
| `k_touch` times the potential, in V | 2317 | 2115 | 396 | 396 | 396 | 396 |

With the PEN intact the product is too high, up to twice the voltage. Behind the
break it can be too low. H2 stands closest to the houses that carry the fault
current and is bonded to H3, H4 and H5 farther away. It takes current out of the
soil, and its touch voltage is 1.6 times the product.

A bus of a coupling therefore has no touch voltage in `res_buses`: the columns are
null there, the diagnostics of the result say so (`TOUCH_FACTORS_NOT_USED`), and
`gi.check_touch_voltages` warns. The voltages come from the field, with the currents
of the solved fault:

```python
# fragment: needs groundfield installed, `adapted` and `world` from above
table = feld.touch_voltages(adapted, world, fault="F",
                            engine=gf.create_engine(backend="mom", segment_length=0.5))
```

## What is covered, and what is not

- **Covered:** every solve at network frequencies, and with it the fault at every
  bus, outage studies, sweeps, the search for the admissible soil resistivity and the
  [splitting at the fault](decomposition.md). The impedance of the electrode in the
  split is then what its neighbours leave of it, $u_i/I_i$.
- **Not possible:** the [location response](decomposition.md) of a bus whose
  electrode others influence, and the search for its $\rho$–$f$ formula
  (`gi.find_max_rho_f_scaling`). Both put another electrode in the place of the
  present one, and for that the matrix would be another. The functions refuse such a
  bus and name the coupling. Buses outside of a coupling are not affected.
- **Transient studies** include the coupling, with both solvers. An electrode of a
  group with an inductance or a capacitance beside its resistance (`L_formula`,
  `C_formula`) is refused.
- **The matrix holds resistances**, the values at direct current. Between electrodes
  25 m apart the coupling at 50, 250 and 1000 Hz differs from them by up to 0.5 %,
  2 % and 6 %, between electrodes 300 m apart by up to 3 %, 9 % and 25 %, in magnitude
  and angle together (two station rings in soils of 100 and 500 Ω·m, homogeneous and
  in two layers). The farther two electrodes are apart, the less their coupling
  counts.
- **Homogeneous soil or two layers** is what groundfield calculates such a matrix for.
- **Very many electrodes**, such as an LV network with a hundred houses, are better
  described by [one characteristic at the
  feed](../howto/groundfield-characteristics.md#electrodes-close-together-one-characteristic-at-the-feed),
  with the coupling between such networks. What a break inside one of them changes is
  left out then.

## How it was checked

- Station, houses and PEN conductor in one field calculation give the potentials of the
  adapted network to 0.03 %, with the PEN closed and with it broken.
- Random networks with electrodes in one soil, at every fault location, agree to
  $10^{-7}$ with the
  [reference solver](verification.md#an-independent-solver-in-the-test-suite), which
  writes down the equation of every electrode itself. In transient studies both
  solvers follow a reference that integrates the current of every electrode.
- A station with a house on its PEN is calculated by hand. Far apart two electrodes are
  two resistances side by side, and in one place they are one.
- The coupling never decides whether a network can be solved: a part of it without an
  electrode is refused, or floats, as it does without the coupling.

As for every part of the model, a comparison with measurements is still missing
([what is not validated](verification.md#what-is-not-validated)).

## See also

- [Electrodes in the same soil](../examples/electrodes_in_one_soil.ipynb), the example
  notebook: a station with houses step by step.
- [Earthing characteristic from groundfield](../howto/groundfield-characteristics.md)
  for the electrode of a single bus.
- [`ElectrodeCoupling`](../api/electrode_coupling.md), the element of the network.
