# Splitting the network, location response

Two analyses sit on top of a fault solve and answer questions about one
location rather than about one fault: what the rest of the network contributes
at the fault bus, direction by direction (`gi.analyze_cuts`), and how the
network responds to *any* electrode at a bus (`gi.bus_response`). Both rest
on the same nodal model as the solve, described in
[Model and assumptions](theory.md).

## Characterising a location without its electrode

Adding an electrode `Y_B` at bus `b` is a rank-one change to the system that
`run_fault` solves, so by Sherman-Morrison every nodal voltage is a **Möbius
function** of it:

$$
\underline{u}(Y_B) = \underline{u}_0
    - \frac{Y_B\, \underline{z}\, u_{0,b}}{1 + Y_B Z_\text{net}}
$$

Three objects on the right, none of which needs the electrode to be known:
`u_0`, the fault solve with the electrode removed; `z`, the voltage everywhere
per ampere injected at `b`; and `Z_net = z_b`, the driving-point impedance of
everything except the local electrode — the parallel impedance the network
offers at that point.

`gi.bus_response(network, fault=..., bus=...)` builds those from two solves.
Evaluating it afterwards costs nothing, for any electrode, including the two
extremes as exact limits: `Z_B → ∞` (none installed) and `Z_B → 0` (ideal, which
the solver itself will not accept because a zero impedance cannot be inverted).
`.extremes()` returns the bracket, `.evaluate(z)` a single electrode and
`.sweep([...])` any number of them.

The driving-point impedance is exactly `Z_dp = 1/(Y_B + 1/Z_net)`. Its magnitude
falls monotonically from `|Z_net|` to zero as the electrode improves only for an
electrode whose admittance lies within 90° of `1/Z_net`: along
`Y_B = t·e^{jφ}`, `|Z_dp|` decreases for every `t` if and only if
`cos(φ − arg(1/Z_net)) ≥ 0`. A resistive electrode (real `Y_B ≥ 0`) always
qualifies, since `Re(1/Z_net) ≥ 0` in a passive network. A reactive electrode of
the opposite sign to the network's susceptance first *raises* `|Z_dp|` above
`|Z_net|`; the largest magnitude over all passive electrodes is reached at
`Y_B = -j·Im(1/Z_net)`, which cancels that susceptance and gives
`|Z_dp| = 1/Re(1/Z_net) = |Z_net|/cos(arg Z_net)`. That is 0.08 % above
`|Z_net|` where the network seen from the bus is nearly resistive
(`arg Z_net` = 2.2°), but 57 % at the far end of a four-bus cable chain
(`arg Z_net` = 50°). `.extremes()` therefore reports it as the `worst_passive`
row instead of assuming it away.

The closed form also *derives* why the reduction factor does not depend on the
electrode of the fault bus where the phase currents are given: there
`u_b(Y_B) = u_{0,b}/(1 + Y_B Z_net)` and the earthing impedance
`Z_E(Y_B) = Z_net/(1 + Y_B Z_net)` carry the same factor, so it cancels out of
`r = |u_b| / (|Z_E| |I_F|)` exactly. It is algebra, not a numerical accident:
`r` is the current into an ideal electrode there — see
[Reduction factors and earthing impedance](reduction-factors.md#reduction-factor).

An electrode that influences others through the soil is more than one term `Y_B`:
in its place another electrode would raise the others differently.
`gi.bus_response` refuses a bus with such a [coupling](soil-coupling.md). The other
buses of the network are not affected, and their response contains the coupling.

### Where the phase currents follow the electrode

With current sources on a radial network the phase currents are given, and the
electrode changes the potentials only. In two cases it changes the phase
currents as well:

- the current of a **voltage source** closes through the earthing network, so
  it depends on every electrode in its loop;
- in a **mesh of different cables** the shield currents act back on
  [the division of the phase current](phase-currents.md#why-the-shields-belong-in-the-split).

The electrode is then a shunt in the coupled system of phase conductors,
shields and electrodes, and the three objects above are solutions of that
system. `Z_net` includes the way through phase conductors and sources; the
driving-point impedance of the earthing network alone, without the electrode,
is `BusResponse.z_bus_open`, and `.fault_driving_point(z)` gives `Z_E` at the
fault bus for every electrode. The fault current follows from the current
`I_B` through the electrode, like the potentials:

$$
I_F(Y_B) = I_{F,0} - i_F\,I_B,
\qquad I_B = \frac{Y_B\,u_{0,b}}{1 + Y_B Z_\text{net}},
$$

with `I_F,0` the fault current without the electrode and `i_F` the one per
ampere injected at `b`. `.fault_current(z)` evaluates it.

One voltage source on a radial network still leaves `r` at the fault bus
constant, because the electrode scales every phase current and `I_F` alike. In
a mesh of different cables, or with several voltage sources, it shifts the
division and `r` with it: in a 20 kV ring of three cable sections and an
overhead line without earth wire, `r` falls from 0.469 to 0.410 while the
electrode of the fault bus goes from 0.1 Ω to 100 Ω
(`tests/test_bus_response_coupled.py`). `.evaluate(z)` reports `r` for the
electrode in hand.

## Splitting the network at the fault

A **cut** is a named set of branches, all incident to the fault bus. Cuts turn
the question "how much grounding does each direction contribute" into numbers:

```text
parallel impedance left --- fault location --- parallel impedance right
```

`gi.analyze_cuts(network, fault=..., cuts=[...])` reports two families of
quantity per direction.

**Impedances — a property of the network, not of the fault.** One ampere is
injected at the fault bus with all sources and all mutual injections removed;
the share leaving through each cut is read off, and `Z_side = u_fault / i_cut`.
Because the shares and the local electrode current add up to the injected
ampere, the decomposition closes by construction,

$$
\frac{1}{Z_\text{driving point}} = \frac{1}{Z_\text{local}}
    + \sum_\text{sides} \frac{1}{Z_\text{side}},
$$

and the residual of that identity is reported next to the values. Being
source-free, `Z_side` does not change when the fault bus's own characteristic is
varied — which is the useful statement: the network's parallel contribution is a
fixed property, the local electrode is the variable, and the total is their
parallel combination.

Isolating each side into its own sub-network would be equivalent wherever the
sides are galvanically separate, and wrong in a ring: removing one branch of a
ring separates nothing, so the far side comes out empty and the impedance
infinite. Current division has no such blind spot.

**Currents — how the fault current actually divides.** From a solved fault:
`i_shield` per direction, and `current_share = |i_shield| / |i_inj|`. KCL at the
fault bus closes, `i_inj = i_local + Σ i_shield`, and the residual is reported.
It is not zero where the fault current of the result is not the one that flows:
for a voltage source in the deprecated `phase_current_mode="paths"`, which
reports its Norton current (`THEVENIN_COUPLING`).
Where the directions are disjoint — no ring — the far-side sums also give
`i_earth`, `i_total` and the side reduction factor `r = |i_earth| / |i_total|`.
Where they overlap, those three are `None` and `current_share` carries the
meaning; `sides_are_disjoint` says which case you are in.

Where cables of two directions share a [trench](trench.md), the current in one
induces a voltage in the other. The shares are read from the solved network, so
they contain that effect, and the identity above still closes. `Z_side` of one
direction is then no property of that direction alone: it holds for the network
as it is laid, together with the other side.

The same holds for [electrodes in the same soil](soil-coupling.md). `Z_local` is
then what the neighbours leave of the electrode, its potential over its current,
and not its own impedance: the more the neighbours raise the ground, the less
current it takes. `Z_side` contains what the electrode of the fault bus does to
those on that side, so it changes with that electrode.

Every cut branch has to be incident to the fault bus. A cut placed further out
still separates the network, but its far side is no longer a parallel element of
the fault location and the impedances would not sum. Incident branches that no
cut claims form the implicit side `"rest"`, so the decomposition always covers
the whole network.

The driving-point impedance that the cuts decompose is the earthing impedance
$Z_E$ of the fault bus, the number
[Reduction factors and earthing impedance](reduction-factors.md#grounding-impedance)
defines. It is a property of the electrodes and shields: neither the sources nor
an earlier `run_fault` change it, and the analysis gives the same impedances
before and after a solve. A voltage source closes its loop through the phase
conductor, which is no way out of the earthing system and no direction of its
own.

## See also

- [Location response bracket](../examples/bus_response_extremes.ipynb) — the
  response of a station to every electrode from two solves, checked against
  solved networks, and what the bracket of the extremes does not cover.
- [Electrode at the fault location](../examples/cuts_and_rho_f_sweep.ipynb) —
  the cuts on a feeder with harmonics against the closed forms of the ladder,
  a catalogue of electrodes in the $\rho$–$f$ form, and a closed ring.
