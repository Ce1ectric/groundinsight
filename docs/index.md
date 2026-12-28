# groundinsight

**Simulation of grounding systems in electrical power grids.**

`groundinsight` is an open-source Python package for analysing networked grounding
systems during single-phase-to-ground faults. It computes the earth potential rise
(EPR), branch (shield) currents, reduction factors and the resulting grounding
impedance at the fault location for arbitrary bus/branch topologies including
line, ring and mesh networks.

[![PyPI version](https://img.shields.io/pypi/v/groundinsight.svg)](https://pypi.org/project/groundinsight/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python](https://img.shields.io/pypi/pyversions/groundinsight.svg)](https://pypi.org/project/groundinsight/)

!!! warning "Scope of the results"

    groundinsight is a research and engineering tool. Its results support, but
    do not replace, an assessment according to EN 50522 / IEC 61936-1 by a
    qualified person, including the measurements the standards require. The
    software is provided under the MIT License, without warranty of any kind.
    See [Standards and scope](explanation/standards.md).

## What groundinsight does

Modern medium-voltage distribution networks are meshed through shared grounding
conductors (cable shields, overhead-line earth wires, substation grounding
grids). During a single-phase-to-ground fault, current returns to the source via
this grounding network. To assess touch-voltage safety and EMC effects, two
questions have to be answered for a given fault location:

- How much of the fault current actually flows through the local earth (as
  opposed to returning through the cable shield)? This is captured by the
  *reduction factor* $r$.
- What earth-potential rise does the grounding grid reach, and what is the
  effective grounding impedance $Z_G$ seen at the fault bus?

`groundinsight` answers both questions by assembling a nodal-admittance model
from user-defined frequency- and $\rho_E$-dependent impedance formulas and
solving it for every harmonic of interest.

## Governing equation

All computations happen per frequency $f$ in the phasor domain:

$$
Y(f)\,\underline{u}(f) = \underline{i}(f) \quad\Longrightarrow\quad
\underline{u}(f) = Y(f)^{-1}\,\underline{i}(f)
$$

where $Y$ is the nodal admittance matrix (bus grounding admittances on the
diagonal, branch self-admittances off-diagonal), $\underline{u}$ is the EPR
vector and $\underline{i}$ combines injected source currents and the Norton
equivalents of the mutual coupling between phase and shield conductors.

## Minimal example

```python
import groundinsight as gi

net = gi.create_network(name="Demo", frequencies=[50])

bus_type = gi.BusType(
    name="SubstationBus", system_type="Substation", voltage_level=20,
    impedance_formula="rho * 0.01 + j * f * 1/50 * 0.1",
)
cable_type = gi.BranchType(
    name="MSCable", grounding_conductor=True,
    self_impedance_formula="(0.25 + j * f * 0.012) * l",
    mutual_impedance_formula="(0.0  + j * f * 0.012) * l",
)

gi.create_bus(name="src", type=bus_type, network=net)
gi.create_bus(name="flt", type=bus_type, network=net)
gi.create_branch(
    name="c1", type=cable_type,
    from_bus="src", to_bus="flt", length=5.0, network=net,
)
gi.create_source(name="infeed", bus="src", values={50: 1000.0}, network=net)
gi.create_fault(name="f1", bus="flt", scalings={50: 1.0}, network=net)

gi.run_fault(network=net, fault="f1")
print(net.res_all_impedances())
```

[Your first fault calculation](getting-started/first-calculation.md) builds this
network step by step and checks every number by hand.

## Feature overview

- Bus, branch, source and fault objects modelled as Pydantic v2 classes
- Symbolic impedance formulas in $\rho_E$, $f$ and line length $l$, evaluated
  through SymPy
- Sparse LU solver for every frequency (SciPy `splu`)
- Mutual coupling treated as Norton sources along the path from source to fault
- **One reduction factor**, the one of EN 50522: $r = \lvert U_E/(Z_E I_F)\rvert$
  (`value`), the current an ideal electrode at the fault bus would take over
  the fault current, so the chain $U_E = r \cdot I_F \cdot Z_E$ holds exactly, see
  [Reduction factors and earthing impedance](explanation/reduction-factors.md)
- **Phase currents from a solve on the phase-conductor network**
  (`phase_current_mode="auto"`), so the fault current divides over rings,
  meshes and parallel cables as the conductors carry it;
  `BranchType.phase_impedance_formula` describes the faulted conductor, see
  [Phase currents in rings and meshes](explanation/phase-currents.md)
- **Cables in one trench**: branches that name the same trench couple
  inductively with each other, see
  [Cables in one trench](explanation/trench.md)
- **Electrodes in the same soil**: groundfield calculates what electrodes close
  together do to each other, and the network takes it into every solve, see
  [Electrodes in the same soil](explanation/soil-coupling.md)
- **Splitting the network at the fault** (`gi.Cut`, `gi.analyze_cuts`) —
  what each direction contributes, from source-free current division, see
  [Fault-location decomposition](api/decomposition.md)
- **A fault at every bus** (`run_fault_sweep`) in one call: earth potential
  rise, earthing impedance and reduction factor per fault location, see
  [Fault at every bus](api/fault_sweep.md)
- **Parameter sweeps** (`run_sweep`, `rho_f_points`) into long-format
  frames, with `summarize` and `classify` for statistics and
  user-supplied limit bands, see [Parameter sweeps and statistics](howto/sweeps.md)
- **Characterising a location without its electrode** (`bus_response`):
  two solves determine the response for every electrode impedance, see
  [Location response](api/response.md)
- **Closed-form reference cases** (`run_reference_cases`) — six
  configurations checked against results derived from first principles,
  see [Reference cases](api/reference.md)
- SQLite persistence and JSON export/import of networks and type libraries
- Polars DataFrames for result access; Matplotlib helpers for bar plots
- **Time-domain transient simulation** (FFT and modified-nodal-analysis
  state-space solvers) on top of the same Pydantic network, see
  [Transient simulation](transient.md)
- Import of external distribution networks from pandapower — the topology
  via `from_pandapower`, and a solved short-circuit case as IEC 60909
  quantities via `read_shortcircuit_results` /
  `apply_shortcircuit_characteristics`, see [I/O](api/io.md)
- **Conductor thermal-limit check** (`check_conductor_limits`): the
  IEC 60909 thermally equivalent current $I_{th}$ against the IEC 60949
  adiabatic limit $k\,S/\sqrt{t_k}$, per grounding branch, see
  [Analysis](api/analysis.md)

## Where to go next

- [Getting started](getting-started/index.md) — installation with a self-test, and
  two tutorials: a line and a ring, with every number checked by hand.
- [How-to guides](howto/types-from-datasheets.md) — one task each: types from
  data sheets, harmonics and DC, EN 50522 checks, sweeps, outages, imports,
  thermal and transient studies, persistence, large networks, diagnostics.
- [Understanding the model](explanation/index.md) — the physical and numerical model
  behind the code, its assumptions and their limits.
- [Transient simulation](transient.md) — FFT and state-space solver paths for
  time-domain studies on top of the stationary network.
- [Examples](examples/index.md) — notebooks, executed when the site is built:
  the minimal case, stationary and transient MV ring studies, a pandapower
  import, a fault sweep, and the analysis layer — cuts, the location
  response, phase currents in meshes, direct current and thermal limits.
- [API reference](api/index.md) — function-by-function documentation.

## Citation

If you use `groundinsight` for scientific work, please cite it using the
[`CITATION.cff`](https://github.com/Ce1ectric/groundinsight/blob/main/CITATION.cff)
metadata shipped with the repository.

## License

`groundinsight` is released under the [MIT License](https://github.com/Ce1ectric/groundinsight/blob/main/LICENSE).
