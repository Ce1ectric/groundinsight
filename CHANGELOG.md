# Changelog

All notable changes to `groundinsight` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Releases up to 0.6.0 followed [Semantic Versioning](https://semver.org/spec/v2.0.0.html);
from the first release after 0.6.0 on, the project uses
[calendar versioning](https://calver.org/) in the form `YYYY.M.MICRO` — the
year, the month without a leading zero, and a counter that restarts at 0 in
every month (`2026.11.0`, `2026.11.1`, `2026.12.0`, `2027.1.0`). The month
carries no leading zero because PEP 440 normalises `2026.01.0` to
`2026.1.0`, and a padded tag would never match the version on PyPI.

A calendar version says *when* a release was cut, not whether it is
compatible with the previous one. Two rules carry that promise instead:

- Every change that can break working user code is listed under
  **Breaking** with a migration note, in addition to its regular entry.
- A deprecated feature keeps working and emits a `DeprecationWarning` for at
  least **two releases and six months** before it is removed.

Change categories follow the Keep-a-Changelog vocabulary, plus *Breaking*:

- **Breaking** — changes that can break working user code, each with a
  migration note (also listed under their regular category).
- **Added** — new features and public API.
- **Changed** — behaviour changes to existing public API.
- **Deprecated** — features that still work but will be removed.
- **Removed** — features taken out of the public API.
- **Fixed** — bug fixes.
- **Security** — vulnerability fixes.
- **Docs** — documentation-only changes.
- **Internal** — refactors, tests, packaging, CI; no observable behaviour change.

The backlog of ideas that are not yet scheduled is kept at the end of this
file under **Roadmap**. During regular work, add your entry under the
matching category in `[Unreleased]`; the release script
(`scripts/release.py`) moves the whole `[Unreleased]` block into a new
version section when a release is cut.

---

## [Unreleased]

### Docs

- **Cross-country fault.** The pages that said *double earth fault* now use the term
  common in network protection and in the literature, and name the one of EN 50522
  next to it. The how-to and the example notebook have new addresses; the old ones
  forward.
- **Usual English terms.** The documentation, the docstrings, the messages and the
  English GUI say *earth potential rise*, *soil resistivity*, *active residual
  current*, *axial spacing* and *formation* where they said *earthing voltage*,
  *specific earth resistance*, *watt residual current*, *axis distance* and
  *laying*. Names in the API do not change: the parameter is still
  `specific_earth_resistance`.
- **One measured cross-country fault compared.** The page on verification and
  validation says what agrees with a calculation of the network and what does not.
  The data is not public, and `groundinsight` is still not validated against field
  measurements.

---

## [2026.12.4] — 2026-12-28

### Added

- **Electrodes that stand too close together are reported.** Every bus is tied to
  remote earth by an impedance of its own. That is right as long as the electrodes
  stand far apart; closer together the current of each raises the potential at the
  others, and `Z_E` is higher than the network says. `run_fault` and
  `run_fault_sweep` now estimate by how much, from the electrode currents, the
  distances along the lines and the specific earth resistance, without a field
  calculation. From 2 % on the diagnostics have a record `ELECTRODES_CLOSE` with the
  electrodes concerned and the change of `Z_E` and `U_E`, from 5 % on it is a
  warning. `run_sweep` and `run_outage_study` warn once, for their most affected
  case. No result changes. Let a field program such as groundfield calculate these
  electrodes together: a station and five houses 25 m apart have 3.3 Ω in the field
  and 1.9 Ω in the network. A run with warnings turned into errors
  (`-W error::groundinsight.ModelAssumptionWarning`) now stops at such a network.
- **Electrodes in the same soil influence each other in the network.** The new
  element `ElectrodeCoupling` holds the resistance matrix of electrodes that stand
  close together, as a field program calculates it for all of them;
  `gi.create_electrode_coupling` and `Network.add_electrode_coupling` enter it. The
  solver takes the mutual resistances into account at the electrodes. Every bus
  keeps its own earthing impedance, and lines, faults and what is out of service
  may change without another field calculation. The soil is no line: a fault current
  finds no way through it. A station and five houses 25 m apart have 3.34 Ω then, as
  in the field, and 1.88 Ω without the coupling, and the houses behind a broken PEN
  conductor are raised to 1411 V instead of 0 V. Sweeps, outage studies,
  `gi.analyze_cuts`, the search for the admissible soil resistivity and both
  transient solvers include the coupling. `gi.bus_response` and
  `gi.find_max_rho_f_scaling` refuse a bus whose electrode others influence, because
  they would put another electrode in its place. Networks without the new element are
  computed as before. New page *Electrodes in the same soil* and an example notebook
  of the same name.
- **groundfield calculates the coupling in one call.**
  `groundinsight.integrations.groundfield.adapt(net, world)` returns a copy of the
  network with the coupling of the electrodes in a groundfield world;
  `electrode_coupling` returns the coupling alone. The electrodes of a whole
  low-voltage network can count as one. Against the calculation of station, houses
  and PEN conductor in one field the potentials differ by 0.03 %, with the PEN
  conductor closed and broken.
- **Touch voltages where electrodes influence each other** come from the field:
  `groundinsight.integrations.groundfield.touch_voltages(net, world, fault="F")`
  calculates them with the electrode currents of the solved fault. The touch factor
  of an electrode that stands alone does not hold there. At a house behind a broken
  PEN conductor it gives 396 V where the field has 642 V. `U_vT` and `U_transfer` of
  such buses therefore stay empty in the results, with the record
  `TOUCH_FACTORS_NOT_USED`, and `gi.check_touch_voltages` warns.
- **`gi.check_network` reads the couplings.** `ELECTRODE_COUPLING_INVALID` reports
  what `gi.run_fault` would refuse, `ELECTRODE_MISMATCH` a bus whose earthing
  impedance differs by more than 20 % from the electrode of the field calculation.

### Changed

- **Project files are written in schema version 4.** The layout is that of
  version 2. The number is new because 2026.12.3 would drop the electrode couplings
  and compute without them; it refuses the file instead. Older files load unchanged,
  and `gi.Database` adds the new column to an existing database when it opens it,
  after a backup. `Network.to_tables` has a thirteenth table, `electrode_couplings`.
- **The DTOs of the service layer have version 4.** New are the commands
  `add_electrode_coupling` and `remove_electrode_coupling` and the table. Requests of
  versions 1 to 3 still parse.

### Fixed

- **A bus with a neutral-point element can be renamed.** `RenameBus`, which the
  GUI uses too, took branches, sources and faults along but not the neutral-point
  elements. The command always failed with "neutral 'N' still refers to it" and
  changed nothing.

### Security

- **The GUI needs NiceGUI 4.2.** NiceGUI 4.0 and 4.1 use orjson for the messages
  between browser and server. orjson has four known vulnerabilities and no repaired
  release. NiceGUI 4.2 replaced it by meteorjson, a fork that repairs them. The
  server of the GUI answers only the computer it runs on, unless `--host` says
  otherwise. The install command in `gui/README.md` updates an existing installation;
  `pip uninstall orjson` then removes the old package.

### Docs

- **One electrode per station after an import.** The buses at both ends of a closed
  bus-to-bus switch get the default bus type from `from_pandapower` and with it an
  electrode each, also where they are two sections of one busbar. The pandapower
  guide says so, and its example takes the second one out.
- **Double earth fault.** A new how-to computes the current between two earth
  faults of different conductors, `I''_kEE`, in networks with an isolated or
  resonant-earthed neutral: with a voltage source at one location and the fault at
  the other. It covers the earth potential rise at both locations, all pairs of
  stations, the formula of IEC 60909-3 and the thermal load on the screens. An
  example notebook follows the current through the network. OpenDSS solves the same
  faults in the full three-phase network, and the current agrees within 0.3 %.
  The solver is unchanged.

### Internal

- **The suite on macOS is started by hand.** Its two jobs no longer run with every
  pull request and push. GitHub often has no free macOS machine and cancels a job
  that waited 15 minutes for one; from 25 to 27 December 2026 that happened to 22
  of 89, and pull requests stayed open or red without a test having run. The jobs
  are now the workflow *Tests on macOS* (`.github/workflows/macos.yml`), started on
  the Actions page or with `gh workflow run macos.yml`. Linux and Windows run as
  before.
- **CI tests the lowest versions the package allows.** A new job runs the suite on
  Python 3.12 with every runtime dependency at its lower bound in
  `pyproject.toml`; `scripts/lowest_versions.py` lists them. The other jobs install
  the recent versions of `poetry.lock`, where the two bounds that 2026.12.3 raised
  had gone unnoticed. The lower bound of the `pandapower` extra is now 3.1.1:
  pandapower 3.0 needs scipy below 1.14 and could not be installed next to
  groundinsight.
- **CI installs Poetry from PyPI.** The workflows used an action that fetches
  Poetry's installer script from `raw.githubusercontent.com` in a single attempt.
  Between 26 and 28 December 2026 that server answered five of about 450 jobs with
  HTTP 503, and they failed before a test had run. Every job now installs Poetry
  with `pip`, which repeats a failed request, from the server that all other
  packages come from. The version is pinned in `.github/poetry/requirements.txt`;
  Dependabot proposes a new one together with `pip-audit`.
- **The dependency audit covers the GUI.** It looked up the packages of
  `poetry.lock`. The GUI has ranges and no lock file, so the vulnerabilities of
  orjson went unnoticed. A second step now asks `pip` what it would install for the
  GUI today, and looks those packages up as well.

---

## [2026.12.3] — 2026-12-27

### Added

- **`gi.run_fault_sweep(network)` puts a fault at every bus, in one call.** The
  result is a table with the key figures of `res_fault` for each location:
  fault current, earthing voltage `U_E`, earthing impedance `Z_E`, reduction
  factor, earth current, and the highest earth potential rise, touch voltage
  and transferred potential in the network. The numbers are those of one
  `run_fault` per bus, with voltage sources, meshes, trenches, neutral-point
  elements and several supply areas as well. The equations are factorised once
  per frequency for all locations instead of once for each, and that makes the
  difference on large networks: 119 → 0.91 s for a ring of 1000 buses and
  529 → 4.9 s for one of 2000, 422 → 3.7 s for a radial network of 2000 buses
  with three sources, 803 → 4.9 s for a 40 × 40 mesh with four (CPU time, seven
  frequencies), and 335 → 1.8 s for 2000 stations in open rings at one
  substation (three frequencies). No fault has to be defined, and the network is
  left as it is. `buses=` limits the study to some locations, `scalings=` and
  `voltage_level=` mean what they mean on a `Fault`, and `progress=` and
  `should_cancel=` work as in the other studies. A bus where `run_fault` would
  refuse the fault is missing from the table; `FaultSweepResult.failures` has the
  reason, and the new warning `FAULT_LOCATIONS_FAILED` names it.

### Fixed

- **The fault current of a voltage source whose phase conductor is open.** Where
  only shields and soil join the source to the fault
  (`SOURCE_WITHOUT_PHASE_PATH`), the fault current was reported as `E / Z_src`,
  although it flows through soil and shields as well and the potentials were
  solved that way. For 2 km of cable between a substation (11.5 kV behind
  0.5 + j2 Ω, earthed with 0.5 Ω) and a fault at a station of 5 Ω that was 5601 A
  instead of 3524 A, and the reduction factor, which divides by it, was 0.53
  instead of 0.84. The potentials, `Z_E`, `I_E` and the shield currents were
  right and stay as they are. `ResultBus.i_inj` at the source and at the fault bus
  had the same wrong value, and with it `gi.check_node_limits` for the earthing
  conductors there, `gi.bus_response` and the split of `gi.analyze_cuts`. Current
  sources, and voltage sources with a phase conductor to the fault, are not
  affected.
- **`r` where no fault current can flow.** Without an electrode at the station of
  a voltage source and without a shield from there to the fault, nothing closes
  the loop. With some impedances rounding left 1e-16 A of the current, and the
  reduction factor was the ratio of two such remainders, 5.2 in one case. The
  fault current is now 0 there and `r` is `None`.
- **Edits on a copy of a network with a pydantic older than 2.14.2.** After
  `network.model_copy(deep=True)` or `copy.deepcopy(network)` a new soil
  resistivity, length or type on the copy left the impedances as they were, and
  `run_fault` returned the results of the unchanged network without a message:
  such a pydantic does not tell the copied elements which network they belong to.
  groundinsight now requires pydantic 2.14.2, and an update brings it along. New
  installations since 2026.11.0, the first version affected, had it already.
- **`Max` and `Min` of the frequency in a formula** raised a `ValueError` with
  sympy 1.13. groundinsight now requires sympy 1.14.
- **The note `EARTH_CURRENT_EXCEEDS_FAULT_CURRENT` at `r` = 1.** With
  neutral-point elements and a line without an earth wire in front of the fault
  the whole fault current returns through the soil, and `r` is 1. In 20 of 68
  simple networks of this kind rounding made it 1.0000000000000002, and
  `Result.diagnostics` said that the earth current exceeds the fault current.
  The note now takes a factor that is higher by more than 1e-9.

### Docs

- **The example notebook *Fault sweep*** is rewritten around the new call: a fault
  at every station of a cable line, the model equation that lets one matrix serve
  all of them with a check in NumPy, a section without a shield, where the highest
  potential is not at the fault, and the electrodes between their two limits. The
  how-to on parameter sweeps, the page on large networks and the model page
  describe the call.

### Internal

- **Random networks for the test suite.** `tests/_random_networks.py` mixes cables
  with screens of 16, 25 and 35 mm², lines without an earth wire, broken screens,
  open phase conductors, voltage sources, neutral-point elements and two voltage
  levels. The new call is compared with `run_fault` at every bus of 120 of them
  and with the reference solver at every bus of 48.
- **The reference solver of the tests** (`tests/_reference_mna.py`) takes in sources
  without a phase conductor to the fault. It had left them out, which is why the
  tests did not notice their wrong fault current.

---

## [2026.12.2] — 2026-12-26

### Breaking

- **`gi.analyze_cuts` has no direction `source_loop` any more.** In a network
  with voltage sources it appeared next to the cuts, in the dictionaries of
  `CutAnalysis` and as a row of `to_polars()`. The impedances of such a network
  change with it, see *Fixed*. *Migration:* drop code that expects or filters
  the direction. `Z_driving_point_Ohm` is the earthing impedance `Z_E` of the
  fault bus, with voltage sources as with current sources. The name is free for
  a cut of your own.
- **The transient solvers count the phase conductors themselves**, see *Fixed*.
  *Migration:* declare `phase_impedance_formula` on the branch types of a ring
  or mesh, and wherever a voltage source feeds the fault, as for `run_fault`. If
  you added the impedance of the phase conductors to `source_impedance` by hand,
  take it out again; it would count twice.
- **The state-space solver refuses input with which currents would grow without
  a source**: a `phase_impedance_formula` that is too small for the shield next to
  it, and a capacitive `source_impedance`. It also refuses an infinite `C` of a
  station, which it took for a short circuit. *Migration:* the formula describes
  the loop with earth return and the shield bonded at both ends; a
  positive-sequence impedance from a data sheet can be too small. Leave
  `C_formula` out where there is no capacitance, instead of `"nan"`.
- **Warnings of the transient solvers.** `TRANSIENT_COUPLING_SKIPPED`,
  `TRANSIENT_PHASE_SPLIT`, `TRANSIENT_WITHOUT_TRENCH` and the `TRANSIENT_MODEL` of
  the FFT solver about mutual coupling are gone. `PHASE_PROXY` and
  `SOURCE_WITHOUT_PHASE_PATH` come from a transient study as from `run_fault`,
  and `TRANSIENT_SOURCE_NOT_CONNECTED` from both solvers. *Migration:* drop filters
  for the codes that are gone.
- **`run_fault` refuses stations without a path to earth** that only a voltage
  source without connection to the fault seemed to earth, and the FFT solver
  refuses all stations without one, see *Fixed*. *Migration:* give them an
  electrode, or set them inactive.

### Changed

- **polars 2 is allowed.** The range was `^1.5` and is now `>=1.5,<3.0`, so a
  new installation gets polars 2. The tests, the notebooks and the comparison
  with ngspice and OpenDSS run on 2.2.0 from now on; 2026.12.1 passed the same
  tests with 1.44.2, and the numbers do not change. groundinsight returns its
  tables as polars frames: a script that relies on something polars 2 changed
  ([upgrade guide](https://docs.pola.rs/releases/upgrade/2/)) keeps the old
  behaviour with `pip install "polars<2"`.

### Fixed

- **`gi.analyze_cuts` with voltage sources.** `run_fault` closes the loop of a
  voltage source with `1/Z_src` between its bus and the fault bus. That
  admittance stands for the source and the phase conductor; the analysis took it
  for a way out of the earthing system. The driving point and every direction
  with a voltage source behind it got a wrong impedance; the currents were
  right. Behind a 20 kV infeed of 2 Ω, on a chain of 2 km cables, the driving
  point at the fault was 0.92 Ω instead of 1.47 Ω. Without an earlier
  `run_fault`, or after one for another fault, the directions did not even add up
  to it (`identity_residual` up to 0.45). The impedances are now those of
  electrodes and shields alone: the driving point equals `Z_E`, and nothing
  depends on the sources or on an earlier solve. The direction dates from
  2026.11.0, when the fault current of a voltage source was its Norton current;
  since 2026.12.0 `run_fault` reports the current of the loop, and electrode and
  shields carry all of it. Networks with current sources give the numbers they
  gave.
- **A voltage source without `phase_impedance_formula` on the way to the fault
  is announced.** Its current follows from the impedance of the loop, phase
  conductors included. Where the branch type declares none, `run_fault` puts the
  self impedance of the shield in its place, or 1 Ω per km, and in a network
  without a ring it did so without a word. 5 km of 20 kV cable behind 0.5 + 2j Ω
  carry 3130 A; without the formula the result was 2113 A, a third too low. The
  numbers stay, but the result now says that they are an estimate: `PHASE_PROXY`
  names the branches between source and fault that lack the formula, and the
  source, which joins its `elements` in a ring as well. With current sources a
  network without a ring needs no formula and stays silent.
- **A voltage source that no active branch joins to the fault** changed the
  result of `run_fault` all the same, since 0.4.0. The solver closed its loop
  between its bus and the fault, and part of the fault current returned through
  an earthing system it cannot reach. With two substations and the section
  between their feeders switched off, the potential at the fault came out at
  1344 V instead of 1822 V, 26 % too low, and the substation beyond that section
  rose to 149 V. Such a source takes no part now, as a current source in its
  place never did. Outage studies, `bus_response` and `analyze_cuts` follow.
- **Both transient solvers calculate the network of `run_fault`**, with the phase
  conductors, their coupling to the shields and the coupling between the cables
  of a trench. The FFT solver had left the coupling out; on the networks compared
  its peaks were 1.5 to 3.0 times the right value. The state-space solver had it
  for current sources, but divided the current of a ring at every instant as at
  50 Hz, with an error of up to 7 % of the peak. For a voltage source it left out
  the coupling and the phase conductors in the loop, and the peaks were 1.5 to 3.7
  times the right value. With a current source the potential at a station whose
  cable shares the trench with the faulted one was too low in both solvers: behind
  2 km of trench 64 V instead of 229 V with the state-space solver. The currents
  of the phase conductors are now part of the equations. They follow the current
  of a source to the fault, divide in a mesh as the impedances have it, at every
  frequency or every instant anew, and for a voltage source they result from its
  whole loop. In steady state a sinusoid gives the phasors of `run_fault`; against
  ngspice the state-space solver agrees to 1e-5 of the peak and the FFT solver to
  2e-4. The FFT solver takes longer for it: 0.19 s instead of 0.15 s for 25
  stations in a line and 20 000 samples, 0.24 s in a ring.
- **Direct current next to an electrode with an inductance.** At 0 Hz an electrode
  `R` parallel to `L` is a short circuit to earth, and its formula leaves about
  1e-19 Ω. The stand-in for another short circuit, a shield or a phase conductor
  without resistance, was scaled to that residue and lost in rounding.
  `run_fault` at 0 Hz returned 0 V at every station where one was at -75 V, or
  refused the network as one without a path to earth, and the constant component
  of the FFT solver was wrong for the same reason. The residue is no scale any
  more.
- **Open elements in the transient solvers.** With a shield declared open as
  `R_self_formula="nan"` the state-space solver returned NaN for every station;
  such a line now counts as one without an earth wire. With a station that has
  neither an electrode nor a closed shield the FFT solver returned 0 V for every
  station; it refuses the network now, in the words of `run_fault`. Where all
  electrodes are open at 0 Hz only, because they are capacitive, rounding decided
  whether the constant component was missing without a word or came out as 1e18 V;
  it is left out now, with a `TRANSIENT_MODEL` warning. Four of the
  warnings, about fault scalings, a window that is too short, a source that does
  not feed the fault and a short circuit at 0 Hz, name the line that called
  `solve` and no longer one of the package.
- **`gi.check_network` refuses the stations without a path to earth that
  `run_fault` refuses** (`FLOATING_ISLAND`). It passed over every group of
  stations with a voltage source, whether or not that source feeds the fault, and
  reported a group although such a source ties it to earth through the fault. On
  2242 random cases the two disagreed in 271 and now in none. Where a group
  floats for some of the faults only, the message names them.

### Docs

- **Two example notebooks with a voltage source** were wrong since 2026.12.0,
  when the phase conductors became part of its loop. *Direct-current studies*
  left them out of the check by hand and showed a difference of 64 % where the
  text promises agreement; *MV ring (transient)* compared a transient without
  them with a stationary solve that has them (539 V against 505 V). Both declare
  the impedance now and agree.
- **The page on transient simulation** derives both solvers with the phase
  conductors, and *MV ring (transient)* shows them on the coupled ring, with a
  voltage source as well.

### Internal

- **Newer versions in the lock file:** pydantic 2.14.4, SQLAlchemy 2.1.10,
  PyYAML 6.0.5, hypothesis 6.179.0, ruff 0.17.8, ipykernel 7.4.0,
  mkdocs-material 9.8.3, pymdown-extensions 14.0.1 and mkdocs-jupyter 0.27.0.
  The last one wraps the formulas of a notebook in the same elements as those
  of a page. MathJax was given these elements and the notebook cell around
  them, found each formula twice and stopped; `docs/javascripts/mathjax.js`
  now names the formulas only.
- **Dependabot proposes what can be merged as it comes.** Its pull requests had
  stayed open for weeks. The lint job of the CI now reads the versions of ruff
  and numpydoc from `pyproject.toml`; the second copy in the workflow turned
  every proposal for ruff red. mkdocs-redirects, held at 1.2.2 on purpose, is
  left out, and in `gui/` a range that already allows a new release no longer
  leads to a pull request.
- **A stricter second opinion for the transient solvers.** The reference solver
  of the test suite keeps the current of every single conductor as an unknown and
  reduces nothing; the comparison with ngspice covers both solvers and voltage
  sources. `ElectricalNetwork.compute_phase_currents`, internal API without a user
  outside its module any more, is private.

---

## [2026.12.1] — 2026-12-26

### Added

- **`BusResponse.fault_current(z_bus, frequency)`** gives the fault current for
  any electrode at the studied bus, from the new fields `i_fault_open` (without
  the electrode) and `i_fault_column` (per ampere injected at the bus). Only the
  current of a voltage source depends on the electrode; with current sources it
  is `i_fault`.
- **Cables in one trench couple inductively.** The current of a cable induces a
  voltage in the screens of the cables beside it, almost as strongly as in its
  own; until now every branch was computed as if it lay on its own. A branch
  can name its trench (`Branch.trench`) and its position across it
  (`trench_position_m`); `trench_start_km`, `trench_length_km` and
  `trench_start_bus` place a cable that shares only a part of the way. The
  mutual impedances, Carson's integral in closed form, enter the solve of
  phase conductors, shields and electrodes. With four feeders side by side
  over 2 km the earth potential rise at the fault is 15 % higher than without
  the coupling (343 V instead of 297 V), over 5 km 36 %, and a station on a
  feeder without a fault reaches 95 V instead of 17 V. Two cables to the same
  station lower it, from 363 V to 284 V. Sweeps, outage studies,
  `gi.bus_response`, `gi.analyze_cuts` and the search for the admissible soil
  resistivity include the coupling; the transient solvers leave it out and say
  so (`TRANSIENT_WITHOUT_TRENCH`). A branch that names no trench is computed as
  before. New page *Cables in one trench* and an example notebook of the same
  name.
- **`gi.trench_couplings(network)`** lists the coupled pairs of branches with
  distance, common length, direction and mutual impedance, without solving
  anything.
- **`gi.check_network` reads the trenches.** `TRENCH_INVALID` reports missing
  or contradictory values, which `gi.run_fault` refuses with the same words,
  `TRENCH_WITHOUT_NEIGHBOUR` a branch that lies in its trench on its own,
  usually because of a misspelt name.
- **GUI: the place in a trench** is entered in five columns of the branch
  table and shown in the properties of a branch.

### Changed

- **Project files are written in schema version 3.** The layout is that of
  version 2. The number is new because 2026.12.0 would drop the place of a
  branch in a trench and compute without the coupling; it refuses the file
  instead. Older files load unchanged, and `gi.Database` adds the five columns
  to an existing database when it opens it, after a backup.
- **The DTOs of the service layer have version 3.** `AddBranch` takes the five
  trench fields, all with a default, so requests of versions 1 and 2 still
  parse.

### Fixed

- **`bus_response` where the phase currents follow the electrode.** The closed
  form kept the phase currents, and the loop currents of voltage sources, as
  they were for the electrode that was installed when the response was built.
  Every *other* electrode came out wrong with a voltage source, and with current
  sources in a mesh of different cables. A feeder of 2 km cable sections behind a
  20 kV infeed, built with 5 Ω at the fault, gave 330 V instead of 207 V for
  0.2 Ω and 1931 V instead of 2197 V for 50 Ω; a ring with current sources was
  off by up to 0.4 % with 16, 25 and 35 mm² screens and by up to 44 % with an
  overhead section. The electrode is now a shunt in the coupled system
  `run_fault` solves, and the response equals a new solve with that electrode.
  In these networks `z_network`, `u_open` and `z_column` change, and with them
  `Z_network_Ohm`, `Z_driving_point_Ohm` and the EPR columns: they include the
  way through phase conductors and sources. The earthing network alone is
  `z_bus_open`, and `Z_G_Ohm` keeps its meaning. `r` at the fault bus is evaluated
  for the electrode in hand; it is constant only where the electrode does not
  shift the division of the phase currents. Radial networks with current sources
  and meshes of one cable type give the numbers they gave.
- **`bus_response` for an infeed whose electrode is its only earth return**, for
  example behind a line without earth wire. `r` was missing and `Z_G_Ohm` not a
  number, although that electrode does not enter the earthing impedance of the
  fault bus.
- **Several voltage sources on one bus.** Taken out of the nodal matrix one by
  one, their loop closures left a rounding residue of 1e-17 S between the source
  bus and the fault bus for about three of four pairs of source impedances, and
  that counted as a shield. `run_fault` then reported `Z_E` = 1e17 Ω and a
  meaningless `r` for a fault side without electrode instead of `None` with
  `EARTHING_IMPEDANCE_UNDEFINED`, and `Z_G_Ohm` of `bus_response` was wrong behind
  a line without earth wire.
- **The warning `TRANSIENT_PHASE_SPLIT` names a size that holds.** It said that
  the 50 Hz split of a DC offset moves the earth potential rise of a ring with
  an overhead section by less than 1 % of its peak. ngspice, which integrates
  the phase conductors as well, gives 1.5 %; the message and the pages that
  quote it now say so.

### Docs

- Where the phase currents follow the electrode, and what that means for `Z_net`,
  the fault current and `r`: new section of the page on the location response,
  with a voltage source in its example notebook.
- **New page *Comparison with ngspice and OpenDSS*.** It shows how a network
  translates into the terms of the two programs, with an example to repeat,
  and what the comparison found: 104 networks agree in every potential,
  current, earthing impedance and reduction factor to 1e-9 (ngspice) and 1e-8
  (OpenDSS), and an IEC 60909 calculation of pandapower returns the earthing
  impedance to 1e-10. The full three-phase network confirms reduction factors
  above 1 under resonant earthing (2.19 against 2.22).
- **The effect of the healthy phases is quantified.** The model page and the
  page on phase currents called its size unknown. In 100 random rings each,
  the reduction factor is off by up to 0.1 % with equal screens, by up to 3 %
  with screens of 16, 25 and 35 mm², and by up to 12 % where a ring closes over
  a line without earth wire. The page explains why: what counts is whether
  Z_m/Z_s is the same in every section.
- **Statements about earlier releases corrected.** A Thévenin source takes part
  in the coupled solve with its loop current; the model page still described
  the Norton current of the deprecated mode `"paths"`, and did not say that the
  loop current needs `phase_impedance_formula` in a network without a ring
  too. The transient state-space solver does not enumerate paths. The phase
  currents come from one solve of phase conductors, shields and electrodes.

### Internal

- **The lock file holds docutils 0.23.2 only.** Versions before 0.23.1 carry
  CVE-2026-144963 and CVE-2026-144966 (the LaTeX and the HTML writer, fed with
  reStructuredText from somebody else), which turned the dependency audit red.
  It is a development tool there: numpydoc brings it through sphinx, and the
  library never depended on it. (The GUI gets docutils through NiceGUI, which
  accepts the repaired release.) The last sphinx for Python 3.12 does not, so
  the dev group installs numpydoc from Python 3.13 on, and the lint job runs on
  3.13. The two docstring checks that used numpydoc's parser now read the
  sections themselves and keep running on every supported version; from 3.13 on
  a test holds their reading against numpydoc's.
- **One dated exception in the dependency audit.** CVE-2026-137940 is a crash
  in Pillow's `ImageMath`, which neither groundinsight nor a package in the
  lock file uses. The repaired Pillow 13.1.0 is not released yet, so
  `.github/pip-audit-ignore.txt` leaves the advisory out until 16 January 2027;
  after that day the audit fails again. The tests of the audit script no longer
  read the shipped list, so an expired entry fails the audit and not the test
  suite.
- **The solver is tested against ngspice, OpenDSS and pandapower**
  (`tests/test_program_comparison.py`): the structural networks of the solver
  tests, 40 random networks from the types of the library and 40 along one
  trench, a ring at the limits of its electrodes and lengths, the state-space
  solver in the time domain and full three-phase networks. ngspice is a system
  package, OpenDSS comes with the new optional Poetry group `programs`; without
  them the tests skip. The CI job `programs` installs both and fails if one is
  missing.

---

## [2026.12.0] — 2026-12-12

### Breaking

- **Project files are written in schema version 2, an envelope.** The
  network now sits in a `network` section next to `diagram`, `views` and `types`
  instead of at the top level, so `gi.Network.model_validate_json(text)` no
  longer reads a project file written by this release (it fails on the
  missing network fields), and neither does groundinsight 0.6.0; 2026.11.x
  refuses the newer schema version. This is deliberate: version 2 carries
  earthing characteristics, which change the bus impedances, and a reader
  that dropped them would compute other numbers without a word.
  *Migration:* read project files with `gi.load_network_from_json(path)` or
  `gi.load_project(path)`, which read every version; for a network embedded
  in your own JSON keep using `Network.model_dump_json` /
  `model_validate_json`. Files of version 1 and without a version still
  load unchanged.

- **One reduction factor: `r = |U_E / (Z_E · I_F)|`.** `ResultReductionFactor.value`
  is now the reduction factor of EN 50522 in the form of the norm's chain
  `U_E = r · Z_E · I_F`, with `U_E` the EPR and `Z_E` the driving-point
  impedance of the earthing network at the fault bus. By Norton's theorem
  `I_E = U_E / Z_E` (`i_earth`) is the current into an ideal electrode at the
  fault bus: the part of the fault current that does not return through
  shields and conductors to the sources, induced or galvanic. The chain holds
  exactly, needs no balanced state far from the fault, and `r` does not depend
  on the fault-bus electrode; on a long line it is `|1 − Z_m/Z_s|`, for one
  cable from a source earthed with `Z_A` it is `|(Z_s − Z_m)/(Z_s + Z_A)|`.
  Before, `value` was the ratio of the fault-bus EPR with and without the
  coupling (which counted the galvanic return to a source station bonded
  through the shields as earth current) and `value_current` / `i_earth` a sum
  of electrode currents over a group of buses (a modelling choice that moved
  with the fault location). On a meshed 20 kV network with both infeeds bonded
  through the shields the EPR ratio gave 0.34, the group sum 0.10 and the new
  `r` 0.23 — the value that reproduces `U_E` with the measured `Z_E`.
  *Migration:* read `value` (or the column `r`); `value_current` still works
  as a deprecated alias of `value`. In `res_fault` the columns `r_epr` and
  `r_current` are replaced by `r` (`RES_FAULT_SCHEMA_VERSION` 2), in
  `res_all_impedances` `reduction_factor` is `r` and
  `reduction_factor_current` is gone, in `bus_response` frames `r_epr` and
  `r_current` are replaced by `r` and `BusResponse.r_epr` by `BusResponse.r`,
  and the key-figure DTO and the command line carry `r`. Stored results of
  2026.11 are read with `r` and `I_E` recomputed exactly from their `U_E`,
  `Z_E` and `I_F` (info diagnostic `LEGACY_REDUCTION_FACTOR`).

- **A branch from a bus to itself is refused.** `create_branch`,
  `Network.add_branch`, `update_branch`, the table import and the commands of
  `groundinsight.api` raise a `ValueError`: such a branch carries nothing and
  is a slip of the input. *Migration:* leave it out, or give it the second
  bus it was meant for. A stored network that holds one still loads, and
  `check_network` reports it as `BRANCH_SELF_LOOP`.

### Added

- **Type designer: a branch type from a few accessible values.**
  `gi.design_branch_type(design)` makes the type of a cable system or an
  overhead line that has no data sheet at hand. A `gi.CableDesign` states
  conductor and screen (material, cross-section), the voltage level, the
  construction (three single-core cables or a three-core cable with a common
  screen), the laying (trefoil or flat, with the axis distance), the bonding
  of the screens (both ends or one end) and the temperature; a
  `gi.OverheadLineDesign` names the conductors of the library, the voltage
  level, one or two earth wires or a PEN, and any distance that differs from
  the typical geometry. Resistances come from EN 60228 or from the
  resistivity, missing diameters are estimated from cross-section and voltage
  level (10, 20 and 30 kV; over the 20 kV cables of the library the estimate
  moves the reduction factor by at most 0.22 %), and every data-sheet value
  that is known replaces its estimate -- with all of them the designer writes
  the type of `gi.cable_system_type` character for character. The result
  (`gi.BranchTypeDesign`) carries the type, its per-km figures (impedances,
  reduction factor; for a flat formation also the exact reduction of the
  three screens, mean and least favourable core) and one sentence per
  assumption; `gi.branch_design_options()` lists the choices for a form.
  The formulas are those of the library: Carson's earth-return term in the
  form of IEC 60909-3, the three screens as one conductor of the radius
  `(r_S d_m²)^(1/3)`, two earth wires as one conductor of half the resistance
  and the radius `sqrt(GMR d)`. How-to "Bus and branch types from data
  sheets", section "Without a data sheet: the type designer".
- **GUI: dialog "Design a type".** *Design …* under the table of branch types
  and *Design from key data …* in the dialog of the standard library open a
  form for the type designer: cable or overhead line, the fields of the
  design, and next to them the name, the figures and the assumptions, which
  follow every keystroke. A value the library refuses is reported at its
  field and blocks *Apply*; adding the type is one undo step.
- **Standard library: overhead lines from 0.4 to 380 kV.**
  `gi.standard_branch_types()` has 25 more types, 91 in all, built from the
  aluminium-steel conductors of EN 50182 and the mean distances of typical
  lines:
  - **10 and 20 kV without an earth wire** (`"94-AL1/15-ST1A 20 kV overhead
    line, no earth wire"`, 14 types). No earthing conductor joins the ends of
    such a line (`grounding_conductor=False`, open self impedance `"nan"`,
    no coupling): the fault current it carries enters the soil through the
    electrodes at the fault, and the reduction factor of the line is 1. The
    types carry the loop of a phase conductor with earth return as phase
    impedance (for rings of lines and cables) and the capacitance of a
    conductor to earth, `c_earth_nf_per_km` (4.5 to 5.3 nF/km). The 20 kV
    geometry is the worked example of Oeding and Oswald, *Elektrische
    Kraftwerke und Netze* (5 m, 1.6 m: 4.92 nF/km for Al/St 50/8); the phase
    distance at 10 kV is that of the reactance of the pandapower standard
    types.
  - **0.4 kV with a PEN** (`"94-AL1/15-ST1A 0.4 kV overhead line, PEN"`,
    4 types): the fourth conductor is the earthing conductor.
  - **110, 220 and 380 kV with an earth wire** (`"243-AL1/39-ST1A 110 kV
    overhead line, earth wire St 50"`, 7 types): the single circuits of
    Oeding and Oswald, Table 9.7 -- Donau tower, conductors Al/St 240/40,
    single or in bundles of two and four, earth wires of steel, Al/St 44/32
    and Al/St 240/40. Their positive- and zero-sequence impedances are those
    of the table within 0.002 Ohm/km. These types carry no capacitance.

  `gi.overhead_line_type(...)` with `groundinsight.library.OverheadLineData`
  (conductor, `LineGeometry`, earth wire or PEN, bundle) makes the type of
  another line; `CONDUCTORS` and `LINE_GEOMETRIES` hold the library's.
  Reference page "Standard types".

- **Capacitive currents: neutral-point elements, charging currents of cables
  and lines, voltage levels.** A system with an isolated, resonant-earthed or
  low-impedance-earthed neutral is described by the capacitance per kilometre
  of its branches (`BranchType.c_shield_nf_per_km` to the earthing conductor
  of the branch, `c_earth_nf_per_km` to earth) and a neutral-point element at
  the bus of the neutral: `gi.IsolatedNeutral`, `gi.ResonantNeutral` (coil
  current, watt residual), `gi.LowImpedanceNeutral` (current through the
  neutral), created with `gi.create_isolated_neutral`,
  `gi.create_resonant_neutral`, `gi.create_low_impedance_neutral` and kept in
  `Network.neutrals`. Each carries the voltage of its system, the capacitive
  current of the part that is not modelled and a current spectrum in A for
  the other frequencies (`harmonic_currents`). `run_fault` derives the
  charging current of every branch, `j*sqrt(3)*omega*C'*l*U_n`, puts half of
  it at each end as a current that the phase conductors carry to the fault
  (exact for a uniform charging current; from remote earth for
  `c_earth_nf_per_km`), and adds what flows through the neutral. A fault
  needs no `Source` when an element feeds it. The capacitive part is the same
  for every neutral treatment. The scaling of a fault applies to sources and
  to the current of a low-impedance neutral, not to charging and coil
  currents.

  Several voltage levels on one earthing network: `BranchType.voltage_level`,
  `Source.voltage_level` and `Fault.voltage_level`. A fault belongs to one
  level; only the branches of that level carry its phase current and are
  charged, the others are earthing conductors. `gi.supply_areas(network)`
  lists which feeding element reaches which branches, with the capacitive
  earth-fault current, the sum of the coil currents and the detuning. Levels
  come into play only when a feeding element carries one: a network without
  neutral-point elements and without a source with a voltage level solves
  bit for bit as before and keeps the digest of its results.

  `gi.earth_current_contributions(network, fault)` breaks the earth current
  down by the buses the current returns to: every such bus has a reduction
  factor of its own, `I_E = sum r_S I_S`. In a resonant-earthed system the
  factor of the fault exceeds 1, because coil current and charging currents
  cancel in the fault current but return to different buses; the result then
  carries the info diagnostic `EARTH_CURRENT_EXCEEDS_FAULT_CURRENT`. The
  derivation, step by step and checked three ways, is on the new page
  "Capacitive currents and the reduction factor".

  Persistence and service layer: tables `neutrals` and `neutral_harmonics`
  and the new columns of `branch_types`, `sources` and `faults`; SQLite
  columns added in place by the migration; the commands `AddNeutral`,
  `UpdateNeutral`, `RenameNeutral`, `RemoveNeutral` and `voltage_level` on
  `AddSource` and `AddFault`. `check_network` reports
  `FAULT_VOLTAGE_LEVEL_AMBIGUOUS`, `NEUTRAL_FREQUENCY_MISMATCH`,
  `NEUTRAL_FREQUENCY_NOT_SOLVED` and `NEUTRAL_UNKNOWN_BUS`. The path-based
  phase-current mode refuses a network with neutral-point elements or
  voltage levels, and a transient study says that it leaves the elements
  out (`TRANSIENT_WITHOUT_NEUTRALS`).

- **Standard library: every cable of three NKT data sheets, with capacitance
  and voltage level.** `gi.standard_branch_types()` has 66 types instead of
  16: all cross-sections of "NA2XS(F)2Y 12/20 kV" (50 to 1000 mm²) and
  "N2XS(F)2Y 12/20" (35 to 500 mm²), and of "NAYY 1 kV" the four-core cables,
  the cables with a reduced PEN (3x150+70) and the five-core cables, whose
  protective conductor is the earthing conductor. The 20 kV types carry the
  capacitance of the data sheet and the level 20 kV, the LV types 0.4 kV. The
  sixteen types of the first library keep their formulas; results with them
  do not move.

- **Standard library: six more earth electrodes.** `gi.standard_bus_types()`
  has ten presets instead of four, each with its groundfield characteristic:
  a house ring electrode 15 m x 5 m, a cable distribution cabinet with a rod
  of 3 m, a transformer station with a ring 5 m x 5 m and a rod of 6 m, the
  same ring with two rods of 12 m at 5 m joined by bare earth conductors,
  and substation meshes of 50 m x 100 m and 200 m x 200 m with meshes of
  10 m x 10 m. The integration builds them with a new electrode kind
  `"mesh"` (`add_electrode`, `electrode_world`, the characteristic job of the
  service layer); `scripts/build_standard_bus_types.py` keeps the presets that
  exist and computes only the missing ones.

- **GUI: neutral points, supply areas, earth current by source location.**
  The bus dialog has a tab *Neutral point*: isolated, resonant (coil current,
  watt residual) or low impedance (current through the neutral), with the
  voltage of the system, the charging current of the part that is not drawn
  and a current spectrum for the other frequencies. The plan writes the
  treatment at the bus; the properties of the bus and the dialog show the
  supply area with its capacitive earth-fault current, the sum of the coil
  currents, the detuning and the residual current. The *Network* tab lists
  the neutral points (editable) and the supply areas; the plan colours by
  supply area. The results show the earth current by source location. Sources and faults take
  a voltage level, the type dialog the capacitances and the voltage level of
  a branch type.

- **Service layer: edits of several elements, and the derived tables.**
  `groundinsight.api.removal(session, items)` and
  `duplication(session, items, at=None)` build the one command that deletes
  a selection with everything that refers to it, or copies it;
  `ProjectSession.remove_elements` and `duplicate_elements` apply them. The
  GUI built these sequences itself until now; a script and the GUI now do the
  same thing. `ProjectSession.supply_areas()` and `earth_current(fault)` give
  the two tables as DTOs.

- **pandapower import: capacitance and voltage level.**
  `ImportDefaults(derive_capacitance=True)` gives every imported line the
  capacitance of a phase to earth (`c0_nf_per_km`; for a cable the operating
  capacitance otherwise; nothing for an overhead line without `c0`) and the
  imported voltage level.

- **GUI: a file manager for opening and saving.** *Open* and *Save as* show
  the folders and project files (`*.json`) of a folder, walk into a folder
  on a click and up with the breadcrumb or the *up* button, open the file
  clicked or save under the name typed (`.json` added, a file to be replaced
  is pointed out); the dialog opens in the project's folder or the last one
  used, and a pasted path still works. The start page has *Browse …* next
  to the path field.

- **Statistics of transient signals over a window.**
  `ResultTransient.statistics(t_start=None, t_end=None)` gives per signal the
  minimum, maximum, peak magnitude and RMS over the window (both ends
  included). The transient request of the service layer can return the
  shield currents of chosen branches (`TransientRequestDTO.observe_branches`),
  `api.table_dto` turns a frame into a table DTO, `api.series_statistics`
  gives the window statistics of a transient table, and the GUI's transient
  result lets the user choose the signals of the chart (potentials on the V
  axis, currents on the A axis) and shows the statistics of a window.

- **GUI: assessment criteria.** *Assessment criteria …* on the network tab
  sets the limits of the project; the results tab shows the utilisation of
  the last result in percent of its limit in the assessment tables -- EPR
  against `U_E`, `U_vT` against `U_T`, and the thermally equivalent short-time
  current of shields, earthing conductors and electrodes against the
  admissible one. The type dialog edits the initial and final conductor
  temperature of a branch type (20 °C by default).

- **Assessment criteria of a project, and the utilisation of a fault.**
  `api.CriteriaDTO` holds the user's limits -- earth potential rise `U_E`,
  touch voltage (a value or the curve `t_F : U` of the standard, with a
  fallback `t_F`), R/X for the thermal check, and an admissible short-time
  current per branch type that replaces the adiabatic limit computed from
  material and cross-section. `api.SetCriteria` sets them (undoable), the
  project file keeps them in a new optional section `criteria`, and
  `ProjectSession.assessment(fault)` holds the stored result to them in
  percent per bus and branch (`api.AssessmentDTO`), from the library's own
  touch-voltage and thermal checks; what cannot be assessed is named in
  `notes`, never guessed.

- **Earthing characteristics (`gi.EarthingCharacteristic`).** A table of the
  earthing impedance over a grid of specific earth resistances and
  frequencies -- what a field solver such as groundfield computes for a
  station -- together with the touch factor `k_touch = U_vT / U_E` and the
  transfer factor `k_transfer = U_transfer / U_E`, an optional formula and
  its provenance (`gi.CharacteristicProvenance`). It hangs at
  `BusType.characteristic` or, overriding the type, at `Bus.characteristic`;
  `Bus.resolved_characteristic()` names the one that applies. With
  `impedance_source="table"` the bus impedance is interpolated from the
  table (log-log for `|Z|`, linear in `ln rho`, `ln f` for the angle and the
  factors; the stored value at a grid point), with `"formula"` it comes from
  the characteristic's formula or the type's. Outside the grid the edge cell
  is continued, and `run_fault` and `check_network` record
  `CHARACTERISTIC_EXTRAPOLATED` for the bus. The evaluated factors are the
  new derived bus fields `k_touch` and `k_transfer`. A network without
  characteristics computes exactly what 2026.11.1 computed and keeps the
  input digest of its stored results (both tested against frozen results of
  that release). Characteristics survive JSON, the SQLite store (new JSON
  columns, added to existing files by the migration on open) and the tables
  of `network_to_tables` (a `characteristic` column with the JSON).
- **Touch voltage and transferred potential in the results.** `res_buses`
  gains `U_vT_V = k_touch · |EPR|` and `U_transfer_V = k_transfer · |EPR|`
  per bus and frequency, with the RMS on the RMS row (new `ResultBus` fields
  `u_touch`, `u_touch_freq`, `u_transfer`, `u_transfer_freq`); `res_fault`
  gains the largest of each with its bus (`U_vT_max_V`, `U_vT_max_bus`,
  `U_transfer_max_V`, `U_transfer_max_bus`), appended to the pinned schema,
  whose version is now `gi.RES_FAULT_SCHEMA_VERSION = 2`. The key-figure
  DTO of the service layer carries the four columns. The factors describe
  each electrode on its own; overlapping potential funnels of neighbouring
  electrodes are not superposed.
- **`gi.check_touch_voltages(network, fault, u_limit, t_k_s=None)`**, the
  touch-voltage assessment of EN 50522 per bus: the RMS `U_vT` of the stored
  result against a limit, with utilisation and verdict
  (`gi.TOUCH_VOLTAGE_SCHEMA`). The library carries no table of admissible
  values; the caller passes the limit as one value or as the curve
  `[(t_F, U), ...]`, read at the fault duration (default `Fault.t_k_s`) on
  log-log axes and never extrapolated. Without any touch factor the frame is
  all null and the warning `TOUCH_FACTORS_MISSING` says so.
- **Network diagrams and project files with diagram and views.**
  `gi.Diagram` places buses (`gi.DiagramNode`: position, symbol `bus`,
  `source_bus` or `busbar`, label offset), routes branches
  (`gi.DiagramEdge`: waypoints) and attaches fault and source symbols
  (`gi.DiagramMarker`), by element name and apart from the network, so a
  moved bus does not change the network or its input digest.
  `Diagram.renamed` / `Diagram.without` follow a rename or a removal;
  `Diagram.check(network)` reports `DIAGRAM_UNKNOWN_ELEMENT` and
  `DIAGRAM_ELEMENT_NOT_PLACED`. `gi.save_project(path, network, diagram,
  views)` and `gi.load_project(path)` (a `gi.Project`) write and read the
  network together with its diagram and the evaluation tabs of a front end,
  atomically and as UTF-8 like `save_network_to_json`.
  `gi.project_to_json` / `gi.project_from_json` give and read the same text
  without a file. `Diagram.with_layout(network)` lays a network out
  automatically -- columns by graph distance from the infeed, deterministic
  and on the raster -- either completely or only the elements without an
  entry (`only_unplaced=True`).
- **Editing network and diagram through the service layer
  (`groundinsight.api`).** Rename commands for every element and both type
  catalogues (`RenameBus`, `RenameBranch`, `RenameSource`, `RenameFault`,
  `RenameBusType`, `RenameBranchType`) rewire every reference through the
  library and move the diagram entry with the element; stored results go
  stale and are current again after undo. Diagram commands -- `PlaceBus`
  (a bus with its symbol), `MoveNodes` (several symbols, one undo step),
  `RouteBranch`, `UpdateDiagramNode`, `AutoLayout` (the library's layout, or
  the positions a front end computed) -- change no input of a result.
  `SetCharacteristic`, `ClearCharacteristic` and `ImportCharacteristic`
  attach earthing characteristics to a bus or a bus type. Removing an
  element removes its diagram entry. `ProjectSession` keeps the diagram and
  the evaluation tabs (`diagram()`, `diagram_model`, `views`), saves them
  in the project file, lays out a network opened without a diagram, and
  shows a characteristic with `characteristic("bus" | "bus_type", name)`.
  New DTOs: `DiagramDTO` (with `DiagramNodeDTO`, `DiagramEdgeDTO`,
  `DiagramMarkerDTO`) and `CharacteristicDTO`.
- **groundfield BusType documents as earthing characteristics
  (`groundinsight.integrations.groundfield`).**
  `characteristic_from_bustype_spec(document)` and `read_bustype_json(path)`
  read the JSON that groundfield's `save_bustype_json` writes (schema
  `groundfield.bustype`, version 1) without groundfield installed: the
  samples become the table (they must form a full `rho x f` grid), the
  formula and the provenance -- groundfield version, date, resistivity
  preset, electrode, soil, a SHA-256 of the document -- are kept.
- **Earthing characteristics computed with groundfield
  (`groundinsight.integrations.groundfield.characterize`).** For an
  electrode built by a function of the soil, one field solution per soil --
  a resistivity for homogeneous soil, or layered soils with every layer
  scaled (`scaled_soils`) -- fills the table at the soil's effective
  resistivity: the cluster impedance, `k_touch` as the largest touch
  voltage of groundfield's envelope (1 m, optionally inside the meshes)
  over the electrode potential, and `k_transfer` as the largest
  `|U_E - phi(P)| / |U_E|` over target points such as house connections.
  groundfield's k0..k5 standard form is kept as the formula, and the
  provenance records the groundfield version, backend, soils, preset and a
  SHA-256 of the input. `bustype_document` / `write_bustype_json` write a
  characteristic as a groundfield BusType document, which groundfield reads
  and groundinsight reads back without loss (the factors travel in the
  metadata). groundfield is imported only by `characterize` and is not a
  dependency; its tests carry the marker `groundfield` and are skipped
  without it.
- **`groundinsight.api.Batch`: several commands as one undo step.** The
  commands are applied in order; when one is rejected the ones before it are
  reverted and nothing has changed. Front ends use it for gestures that are
  more than one edit (a bus with its infeed, a bus deleted with its branches,
  an element dialog).
- **GUI: the network plan.** A drawing canvas (Vue Flow, served from the
  package) becomes the first tab of `groundinsight-gui`: a palette (select,
  bus, source bus, branch, fault), symbols on a raster, minimap and zoom, an
  element dialog on double-click with tabs for the general fields, the
  source, the fault and the earthing characteristic (import of a groundfield
  BusType JSON) or, for a branch, the type parameters and the switch state,
  a properties panel, and a selection shared with the tables. The toolbar
  gains *Open*, *Colouring* (with a legend) and *Auto layout* (groundinsight's
  layout, or elkjs in the browser). The colouring offers what an earthing
  engineer reads off a plan and no more: the types, the topology (earthing
  groups, supply areas), the EPR, and the currents -- the current into the
  earth electrode of every bus and the shield current of every branch on one
  scale, so the fault current is seen dividing. Every gesture is a command of the service
  layer; the browser decides nothing about the network.
- **GUI: the plan is edited like a drawing.** Several elements are selected
  with Shift, Ctrl or Cmd and a click or with Shift and a dragged frame, and
  moved or deleted as one undo step; Ctrl/Cmd+C and +V (or +D) copy buses
  with their fields, their own characteristic and their infeed, and
  branches (a branch copied alone is a parallel branch); a right click opens
  a context menu on a bus, a branch, a selection and the pane; Ctrl/Cmd+Z,
  Shift+Ctrl/Cmd+Z, Ctrl/Cmd+S, Escape and Ctrl/Cmd+A work as expected.
  Parallel branches are drawn side by side.
- **GUI: results on the plan.** A numerical colouring writes its value
  after the name of each bus or branch, greyed and marked *stale* in the
  legend once an input has changed; fault marks carry the fault's name and
  tooltips name type, value, faults and sources. The fault is chosen and
  solved from the plan, which then shows the EPR without a change of tab.
  Names keep their size on screen while the plan is zoomed out and are
  hidden only where they would overlap; the fit leaves room for them.
- **GUI: the plan is the main view.** A flat toolbar and tab row, and a
  page as high as the window: the plan starts at 150 px instead of 264 and
  ends at the bottom edge, at 1280 x 800 too. The title names the project
  file, its tooltip the path.
- **GUI: finding an element.** *Show in the plan* under the tables (the
  element selected and moved into the middle), *Show in the table* in the
  properties and the context menu, a search field over the tables and one
  in the plan.
- **GUI: dialogs.** The name has the focus, Enter applies; a wrong number,
  a missing name and a name that is taken are reported at their field in
  the language of the page. The fault and the infeed of a bus are named and
  renamed in the bus dialog; evaluation tabs are renamed; every dialog has
  *Cancel*. Properties and type parameters carry their units.
- **GUI: unsaved changes.** A template, *Open* and an import ask before
  they replace a project with unsaved changes (cancel, discard, save and go
  on); the browser asks before the page is left or reloaded.
- **More study jobs in the service layer.** `CutsRequestDTO`
  (`analyze_cuts`), `BusResponseRequestDTO` (`bus_response`, with an
  electrode sweep), `ThermalRequestDTO` (`check_conductor_limits` /
  `check_node_limits`), `TouchCheckRequestDTO` (`check_touch_voltages`),
  `TransientRequestDTO` (`TransientStudy`: a current step or a sine with a
  decaying DC offset, optionally switched off) and
  `ReferenceCasesRequestDTO` (`run_reference_cases`); the analyses that read
  a solved fault solve it on the job's copy first. A sweep also returns the
  statistics of `summary_value` per bus (`summarize`).
- **Evaluation tabs and the colouring in the project.** `AddView`,
  `UpdateView` and `RemoveView` edit the `views` of a project (`ViewDTO`,
  `ViewBlockDTO`: one result quantity of chosen elements at one frequency or
  RMS, as chart or table), undoably; `ProjectSession.view_table` returns a
  block's numbers from the stored result. `SetColourScheme` keeps
  `Diagram.color_scheme`.
- **Tables and pandapower through the session.**
  `ProjectSession.export_tables(directory)`, `ProjectSession.from_tables` and
  `ProjectSession.import_pandapower(path, ...)` (frequencies and types from
  the session's catalogue); `~` and environment variables are expanded.
  `ProjectSession.import_diagnostics` keeps what the importer reported
  (skipped transformers and switches, open line switches); the GUI shows
  them when the imported project opens.
- **GUI: every function of groundinsight.** A *Calculation* menu runs single
  and all faults, the check, outage study, rho-f variation with statistics,
  cuts, bus response, the largest admissible rho scaling, the thermal check,
  the EN 50522 touch-voltage check, a transient and the reference cases as
  jobs with progress and cancel; their tables (the library frames) and charts
  appear in the results tab. Evaluation tabs with chart and table blocks are
  saved in the project. An *Import/Export* menu exports and imports the
  tables (CSV) and imports a pandapower net. The chosen colouring is kept in
  the project.
- **Earthing characteristics of typical electrodes, also from the GUI.**
  `integrations.groundfield.add_electrode` builds a station ring with rods,
  a house foundation or a rod in a groundfield world (the same geometry alone
  and in a larger world), `electrode_world` turns it into a `build_world`,
  and `characterize(..., quantity="input")` characterises a whole system --
  a station with the houses on its PEN -- by the driving-point impedance at
  its feed. The job `CharacterizeRequestDTO` (result `CharacterizeResultDTO`)
  runs it for the service layer; the bus dialog of the GUI computes a
  characteristic with groundfield and attaches it to the bus or its type as
  one undoable command (`groundfield_available()` tells whether it can).
- **Example: a station and five houses** (`docs/examples/ortsnetzstation_5_haeuser.json`).
  Drawn in the GUI, with characteristics computed by groundfield in
  two-layer soil. Against groundfield's full field solution of the coupled
  arrangement, the node model -- one characteristic per electrode -- gives
  an earthing impedance 43 % too low at 25 m house spacing (1.9 % at 800 m),
  because it ignores the mutual resistance of the electrodes; the
  characteristic of the whole LV network attached to the station reproduces
  the field solution.
- **Standard library of types** (`gi.standard_branch_types()`,
  `gi.standard_bus_types()`, module `groundinsight.library`). Sixteen cables
  from data sheets: 20 kV systems NA2XS(F)2Y 1x95 ... 1x500 and N2XS(F)2Y
  1x95 ... 1x300 as three single-core cables in trefoil with the screens
  bonded at both ends, and NAYY 4x50 ... 4x240 with the PEN as earthing
  conductor and the phase-PEN coupling; every type cites its source. Four
  earth electrodes (substation ring with rods, house foundation, rods of 2.5
  and 5 m) with characteristics computed by groundfield in homogeneous soil,
  stored as data so the library needs no groundfield. The builders
  `gi.cable_system_type(...)` and `gi.lv_cable_type(...)` make the type of
  any other cable from its data sheet. Documented on the new reference page
  "Standard types".
- **The type catalogue is kept in the project file.** The new `types`
  section holds the types no element uses (`save_project(...,
  bus_types=..., branch_types=...)`, `Project.bus_types` /
  `Project.branch_types`); a session saves and reopens its whole catalogue,
  so a project can start empty and a type survives deleting its last
  element. The section is optional when reading.
  `ProjectSession.type_definition(kind, name)` returns a type's fields as
  `AddBusType`/`AddBranchType` take them.
- **GUI: the type catalogue.** Under the type tables: *New …*, *Edit …*
  (every field, a rename included), *Copy* and *From the standard library …*;
  the same library dialog from a **+** next to the palette's type fields. A
  new template *Empty project*, and the network's frequencies can be changed
  above the tables. Every action is one undo step.

- **Tables for and from a German Excel.** `write_tables(..., csv_format="excel")`
  and `ProjectSession.export_tables(..., csv_format="excel")` write CSV files
  with semicolons and decimal commas that Excel opens as a table in a German
  setting; `network_from_tables` reads them back, also with `WAHR`/`FALSCH`
  and in the Windows code page. The standard form stays the default of the
  library; the export dialog of the GUI offers both.

- **GUI: dark appearance and narrow windows.** *Appearance* in the toolbar
  switches between light, dark and the setting of the system (the default);
  plan, tables and charts follow. Below a window width of 1024 px the tools
  and the properties beside the plan are folded, so that the plan keeps the
  width; the arrows beside the plan fold and unfold them at any width.

### Changed

- **One calculation method: phase conductors, shields and earth are solved
  together.** `phase_current_mode="auto"` (the default) solves one linear
  system per frequency: per branch the 2×2 impedance matrix of shield and
  phase conductor, both loops with earth return, with
  `Z_pp = Z_red + Z_m²/Z_s` from the type's `phase_impedance_formula` (types
  are unchanged), every electrode, the sources and the fault bond. Before,
  the phase current was split on a phase-only network with `Z_red`, which
  ignores what the shields carry; with one cable type per mesh and in every
  radial network both give the same numbers (radial networks bit for bit),
  in a 20 kV ring with two cable types the EPR moves by up to 1.2 % at a bus, in a ring of
  cable and overhead line by 7 %. A Thevenin source is now its EMF in series
  with `source_impedance`, the phase conductor in the branches: its loop
  current is solved, the EPR is no longer 6–38 % low, and
  `THEVENIN_COUPLING` is raised only in the deprecated path mode. Checked
  against the coupled multi-conductor solvers of both test oracles. The
  study sessions of the ρ searches re-solve the coupled system with the
  trial's electrodes, so a search on a meshed network stays as fast and gives
  the numbers of `run_fault`. The GUI has no choice of method any more.
- **`SCHEMA_VERSION` of the project file is 2** (see *Breaking*).
  `save_network_to_json` writes a version-2 file without diagram and views;
  `load_network_from_json` reads every version and returns the network.
- **DTO schema version 2 (`groundinsight.api.DTO_SCHEMA_VERSION`).** DTOs
  are written as version 2 and versions 1 and 2 are read
  (`READABLE_DTO_SCHEMA_VERSIONS`): version 2 adds fields with defaults
  only, so requests written for version 1 still parse; a key-figure row of
  version 1 is read without its `r_epr` and `r_current`, whose definitions
  are gone (see *Breaking*).
- **`MemoryStore` keeps the text of a project file** (diagram and views
  included) instead of the network's JSON; `ProjectStore` gains
  `load_project` / `save_project`, which default to the network alone, as
  `DatabaseStore` keeps it.

- **The summary of a sweep covers the RMS values only.** The statistics of a
  rho-f sweep in `groundinsight.api` counted every frequency and the RMS value
  of a point as samples of one quantity.

- **GUI: one spelling for units, one message for an import, tiles at mains
  frequency.** Every label writes its unit in brackets (`Length [km]`). An
  import reports in one message, its details are in the tab *Check*. The
  tiles of the results show impedance, earth current and reduction factor at
  mains frequency instead of at the lowest frequency.

### Deprecated

- **`phase_current_mode="paths"`.** The path-based phase split with
  `Branch.parallel_coefficient` is wrong for rings and meshes; it works for
  the deprecation period with a `DeprecationWarning` (removal no earlier
  than two releases and six months after this release).
- **`ResultReductionFactor.value_current`.** An alias of `value` with a
  `DeprecationWarning`; removal no earlier than two releases and six months
  after this release.

### Removed

- **The group quantities of the earth current**: `ResultReductionFactor.earth_buses`,
  `u_earthing_group` and `z_earthing_group`, the module
  `groundinsight.utils.earth_current`, and the diagnostics
  `EARTH_GROUP_SPREAD`, `EARTH_GROUP_UNDEFINED` and
  `REDUCTION_FACTOR_UNDEFINED` (see *Breaking*). `BusResponse.voltages_no_mutual`
  and the solve without coupling behind the EPR ratio
  (`ElectricalNetwork.u_vectors_no_mutual`, `i_vectors_no_mutual`) went with
  it; `run_fault` saves that back substitution per frequency.

### Fixed

- **A formula that divides by zero is refused where it is typed.** `1/0`,
  `rho/0` or `log(0)` passed as the formula of a `BusType` or `BranchType`
  and failed only when an element was built from the type ("Error compiling
  impedance formula '1/0': 'ComplexInfinity'"). The formula check now refuses
  an expression that is complex infinity for every `f` and `rho`. A pole at
  one frequency (`1/(f - 50)`) stays a matter of the evaluation.

- **GUI: a branch at a bus out of service is drawn as out of service.** The
  plan drew it like a branch in service, although it carries no current; it
  is now dotted like an open branch and its tooltip names the bus. The
  branch's own switch and its menu are unchanged.

- **GUI: the dialog of a bus type says when a characteristic table decides.**
  The types of the standard library carry a table from groundfield, and the
  table wins over the formula: a changed formula had no effect and nothing
  said so. The dialog now shows a hint at such a type. An empty formula is
  refused with the name of its field instead of the parser's message.

- **`Database.save_network` on a file of the legacy schema names the schema.**
  With `migrate=False` the method queried the network before it checked the
  layout of the file, so a file that lacked a newer column failed with the
  SQL error of that column instead of the message that names
  `migrate_database`. The check now runs first.

- **`~` and environment variables in project paths.** `ProjectSession`
  (`from_file`, `save`), and with it the GUI's *Open* and *Save as* and the
  command line, expand `~/projekt.json` and `$HOME/projekt.json`; before,
  the path was taken literally and failed with "No such file or directory".
- **GUI: the tile of the reduction factor read "R = IE / IF".** The tile
  titles were set in upper case by style, which turned the reduction factor
  `r` into an `R`; they are shown as written.
- **GUI: a column header named its unit twice** (the initial short-circuit
  current of the sources table carried `[A]` two times).
- **Changing the frequencies keeps the fault scalings complete.**
  `api.SetFrequencies` gives a fault with scalings the scaling 1.0 at every
  new frequency and drops the scaling of a removed one (undo restores
  them); before, a fault drawn at 50 Hz kept `{50: 1.0}`, and every solve
  at the added frequencies warned `SCALINGS_INCOMPLETE`. In the GUI the
  fault tab of the bus dialog edits the scaling per frequency and the fault
  duration.

- **The earth current is 0 A where no fault current flows.** `i_earth` and
  `I_E_A` were undefined at a frequency with `I_F = 0`, although
  `I_E = U_E / Z_E` has a value there. The reduction factor stays undefined.

- The message of `PHASE_PROXY` names five branches and their number instead
  of every branch of the network; its `elements` stay complete.

### Docs

- **Formulas are typeset on every page.** MathJax now processes exactly the
  formulas of the Markdown pages and docstrings (pymdownx.arithmatex) and the
  markdown cells of the example notebooks, and typesets again after each page
  change of Material's instant loading. Before, the notebook formulas stayed
  TeX source -- the configuration ignored every paragraph inside a notebook
  cell -- and docstrings written with reST math (`.. math::`, `:math:`)
  showed it raw; they use `$$ ... $$` and `\( ... \)` now. A `$` outside a
  formula or a notebook cell stays a dollar sign.
- **New pages.** The tutorial *Draw and solve a network* takes the first
  network through `groundinsight-gui` and computes the same numbers with the
  library; the how-to *Earthing characteristic from groundfield* reads,
  computes and attaches characteristics (in the GUI and in Python) and says
  which ρ, grid and backend they need; the explanation *Touch voltage and
  transferred potential* derives `U_vT = k_touch · |U_E|`, and shows with the
  example of a station and five houses why closely spaced electrodes need one
  characteristic of the whole system. *Result tables* documents the frames of
  `check_touch_voltages` and `EarthingCharacteristic.to_frame()`, the glossary
  the new symbols, and the EN 50522 how-to maps `U_vT` and the transferred
  potential to the result fields instead of calling them not computed.
- **The GUI's README** describes the installation from the repository: the
  GUI is not on PyPI yet and needs the library of the same checkout.

### Internal

- **The regression tests against release 2026.11.1 run on Linux and
  Windows.** Pinned results are compared bit for bit on the platform that
  wrote them and to a relative 1e-12 elsewhere, where BLAS may round the last
  place differently; the angle of a phasor that is zero but for rounding is
  compared on the reference platform only. Two tests found their files by
  splitting a path at `/`, which Windows does not use.
- **Vendored files are checked out byte for byte** (`.gitattributes`): on
  Windows the conversion of line endings changed three files of MathJax and
  with them their checksums.
- **The two search timing tests tolerate a stalled runner as well**
  (`tests/test_audit_pass19_studies_session.py`): a timing over its limit is
  measured once more on a freshly built network and the faster attempt
  counts.
- **MathJax is served with the documentation, and a browser checks every
  formula.** MathJax 3.2.2 is vendored under `docs/javascripts/mathjax/`
  (`scripts/vendor_mathjax.py build` fetches the pinned npm tarball, checks
  its sha512 and writes `SHA256SUMS`; a test compares the files offline), so
  the site loads nothing from a CDN. `tests/test_docs_math_gate.py` opens every
  page of the built site in Chromium and fails on a MathJax error and on TeX
  source left visible outside code; the docs job of CI runs it after the
  build (`GI_DOCS_GATE=1`), and a probe page shows that the gate catches both.
- **Documentation deploys queue instead of racing
  (`.github/workflows/docs.yml`).** The merge before 2026.11.1 and its release
  commit started two deploys within seconds. The second one built on the
  `gh-pages` tip it had checked out, the first one moved that tip, and the
  repository ruleset rejected the second push as a non-fast-forward update.
  Deploys now share a concurrency group, so the second run checks out after
  the first has pushed, and the command no longer passes `--force`, which
  the ruleset never grants.
- **The timing acceptance tests tolerate a stalled runner
  (`tests/test_audit_pass19_performance.py`).** On the macOS runner of the
  2026.11.1 release commit one solve took 3.4 s against a limit of 3 s; the
  same solve needs 0.5-1.5 s elsewhere. A timing over its limit is now
  measured once more on a freshly built network and the faster attempt
  counts, garbage is collected before each timed call, and the limit for a
  solve of the large networks is 5 s -- still a quarter of what the dense
  kernel needs. The structural tests that fail on any dense solve are
  unchanged.
- **The GUI ships the browser libraries of its coming network canvas
  (`gui/groundinsight_gui/static/vueflow/`).** Vue Flow 1.48.2 (core,
  minimap, controls, background) and elkjs 0.12.1 for the automatic layout,
  bundled into one ES module with Vue left to NiceGUI's import map; elkjs is
  a chunk of its own, loaded on the first layout. Nothing is fetched from a
  CDN at run time. `gui/scripts/bundle_vendor.py build` reproduces the bundle
  from exact versions and a lock file with the sha512 of every tarball,
  resolved as of two weeks before the pin; `check` (part of the GUI tests,
  no Node.js needed) compares the shipped files with their SHA-256 sums and
  the manifest with the pins. The licence texts of all 19 bundled packages
  ship next to the bundle; elkjs is taken under EPL-2.0.

---

## [2026.11.1] — 2026-11-14

2026.11.0 was tagged but never published: the test gate of the release
workflow stopped it before the build. This release carries its content
unchanged; the notes are in the 2026.11.0 section below.

### Internal

- **The changelog check passes on a release commit
  (`tests/test_audit_pass19_standards.py`).** The check asked for `###`
  headings under `[Unreleased]`, but right after a release the release script
  leaves only the `_No changes yet._` stub there, so the test gate of the
  release workflow stopped the publish of 2026.11.0. The check now reads
  `[Unreleased]` during regular work and the section just cut on a release
  commit. Its tests roll changelogs with `scripts/release.py` itself, so check
  and script cannot drift apart again.

---

## [2026.11.0] — 2026-11-14

_Tagged, but not published on PyPI; the same content was released as the
next version._

### Breaking

Each item is detailed under its regular category below; this list is the
migration checklist.

- **Version scheme.** The first release after 0.6.0 is numbered by the
  calendar (`YYYY.M.MICRO`). A Poetry constraint such as `groundinsight =
  "^0.6"` will not pick it up; use `groundinsight = ">=2026.11"`.
- **`frequency_Hz` is numeric** in `res_buses()`, `res_branches()` and the
  sweep frames; the RMS rows are marked by the boolean column `is_rms`.
  Replace `pl.col("frequency_Hz") == "RMS"` with `pl.col("is_rms")` and
  `== "50"` with `== 50.0`. (`OutageStudyResult.compare_*()` keeps its string
  join key.)
- **`network.paths` is empty after a default `run_fault`.** Call
  `gi.create_paths(network)` where the enumerated paths are needed as data.
- **Networks that used to solve silently now raise**: an active element
  without an impedance at a solved frequency, `kappa`/`n` outside the
  IEC 60909 range, negative `R/L/C/M` fields in the state-space solver,
  assignments that violate a field validator, formulas calling functions
  outside the whitelist, `bus_response` on a stale nodal system, and
  `ImportDefaults(frequencies=[])`. Each message names the element and the
  fix.
- **Values change** where the old ones were wrong: `value_current` with a
  source on the fault bus; `BusResponse.evaluate` (`Z_G_Ohm`, `r_epr`);
  `I_th`/`i_p` with a 0 Hz bin; `analyze_cuts` at 0 Hz and with Thévenin
  sources (new row `source_loop`); FFT transients with unreachable sources;
  the state-space solver with 0 Hz first in the frequency list, and its time
  series is one sample shorter.
- **Persistence.** Databases written by 0.6.0 or earlier are migrated when
  they are opened (a backup is kept); JSON writes `"inf"` instead of the
  non-standard `Infinity` (old files still load); `save_network` refuses to
  rewrite a bus or branch type shared with another network unless
  `overwrite_types=True`.
- **Top-level API.** `gi.NetworkDB`, `gi.BusTypeDB` and `gi.BranchTypeDB`
  are no longer re-exported; `gi.Path` is the domain model, not
  `pathlib.Path`; `BusResponse.admittance` lost its unused `freq`
  argument; the reference case `en50522_chain` now checks `I_E`.
- **Release tooling.** The console command `poetry run release` is gone;
  run `poetry run python scripts/release.py`.
- **Dependencies.** pillow 13.0.0 or newer is required (security floor, see
  *Security*). Upgrade pillow in the environment; if another package there
  caps pillow below 13, that package has to move first (SEC2).
- **State-space transients of meshed networks with mutual coupling change
  value.** The phase current that drives the coupling is now divided between
  the routes of a ring or mesh like the stationary default
  `phase_current_mode="auto"`; before, every route carried the full source
  current. Chains, trees and networks without coupling are unchanged.
  Migration: there is no switch back — the old numbers were those of the
  legacy split (`run_fault(..., phase_current_mode="paths")`, still available
  stationarily). `Branch.parallel_coefficient` is no longer read by
  `TransientStudy`, and a state-space solve no longer fills `network.paths`;
  call `gi.create_paths(network)` where the paths are needed as data. (PH2)
- **`session` and `db_session` are no longer in `groundinsight.__all__`, and
  the session globals can no longer be assigned.** A star import does not
  bind them any more, and assigning `gi.session`, `gi.engine` & co. no longer
  redirects the module-level persistence functions, which now use the default
  `gi.Database`. Migration: use the object that `gi.start_dbsession(path)`
  returns, or `gi.Database(path)` — `db.session()` yields a short-lived
  SQLAlchemy session, `db.engine` is the engine. Reading `gi.session` keeps
  working with a `DeprecationWarning`. (ARC2)
- **Formulas of a bus or branch type may only use the symbols the evaluator
  binds.** A bus formula is evaluated with `f` and `rho`, a branch formula with
  `f`, `rho` and `l`; `j`, `I`, `pi` and `E` are available in both. Any other
  name (`L`, `F`, `Rho`, `R + j*X` …) used to be accepted and failed only at
  `create_bus`/`create_branch` with "Cannot convert expression to float"; it
  now raises when the type is created, naming the symbol, the allowed set and
  the case-insensitive match. Migration: write the symbols in lower case as
  listed; a bus formula has no `l`. (USE2)
- **`Branch.length` must be a finite length > 0 km.** Zero, negative, NaN and
  infinite lengths are rejected at construction and on assignment, with a
  message about the length. They used to surface as "exactly zero impedance"
  or as a negative real part, and a detached branch was not checked at all.
  Migration: model a bus coupler or jumper with a short positive length
  (e.g. `0.001`). A database or JSON file with such a branch no longer loads
  until the length is corrected. (USE5)
- **Tighter formula limits.** Exponents above 12 (written out or computed,
  e.g. `10**-15`, `9**(2*7)`), number literals with more than 100 digits,
  hexadecimal/octal/binary literals, more than 512 terms, more than 8 calls
  or more than 3 arguments per call, `floor`/`ceiling` of a value with more
  than 100 digits and `exp`/`sinh`/`cosh` of an argument above 1e100 are
  rejected. No formula in the documentation, the notebooks or the test suite
  comes near any of them (at most 6 digits, exponent 2, 27 terms, 2 calls,
  2 arguments). Migration: write small factors with an exponent part
  (`1e-15` instead of `10**-15`). (SEC1)
- **Edit invariants.** Renaming a bus, branch, source or fault that belongs to
  a network, rewiring a branch, source or fault to a bus the network does not
  have, adding an element that belongs to another network, and assigning a
  field of a `BusType`/`BranchType` now raise `ValueError`. Migration: remove
  the element and add a renamed copy; add `element.model_copy(deep=True)` to a
  second network; change a type with
  `new = bus_type.model_copy(update={...})` and `network.update_bus(name, type=new)`.
  (GUI3, F9)
- **`ResultReductionFactor.u_earthing` / `z_earthing` and the grounding
  impedance are now the EN 50522 quantities at the fault bus.** `u_earthing`
  is the EPR of the fault bus (`U_E`); `z_earthing`,
  `ResultGroundingImpedance.value`, `Z_G` in `res_all_impedances()` and
  `Z_G_Ohm` of `bus_response` are the driving-point impedance of the earthing
  network there (`Z_E`). Migration: the old values (the current-weighted mean
  potential of the earth group and that mean divided by `I_E`) are in
  `u_earthing_group`/`z_earthing_group`. A result stored before the change
  loads with its values moved to those fields, `u_earthing`/`z_earthing` and
  the grounding impedance left empty, and an info diagnostic
  `LEGACY_EARTHING_DEFINITION`; run the fault again to get `U_E` and `Z_E`.
  (PH4, F4)
- **`run_fault` raises `ValueError` for a source that has no value at any
  network frequency.** Such a source used to contribute 0 A, and the run
  reported 0 V at every bus. Migration: give the source values at the network
  frequencies, or deactivate it. (USE3, F8)
- **Earth-return quantities that are undefined are `None`, not rounding
  noise.** `I_E`, `value_current` and the earth group are `None`/`[]` when no
  electrode current exceeds `1e-9·|I_F|`. The EPR-based `value` is `None` when
  the fault-bus EPR without coupling is below `1e-9·|I_F|·|Z_E|`. Migration:
  code that turns these fields into floats has to handle `None`; the
  diagnostics `EARTH_GROUP_UNDEFINED` and `REDUCTION_FACTOR_UNDEFINED` give
  the reason. (P9, F14)
- **A real part of minus infinity is refused, not read as an open circuit.**
  A bus formula with a `log(f)` term that no factor of `f` cancels, such as
  `rho*0.01 + log(f)`, is −∞ at 0 Hz (`log(0)`). The passivity checks looked
  at finite values only, so −∞ passed and the solver read `1/(−∞) = 0`: the
  electrode was disconnected at DC without a word — in a DC study and in the
  0 Hz bin of every transient study, while a bin just above 0 Hz is refused
  for its negative real part (`1 + log(f)` is negative below 0.37 Hz). −∞ is
  the limit of negative resistances and is now refused like one, for bus
  impedances, grounding-conductor self impedances and voltage-source
  impedances: where the element is built, on the transient FFT grid and
  before the solve. Refusing rather than warning, because there is no value
  to continue with — +∞ would be an open circuit the formula does not
  describe — and because the same formula with a Carson term beside it was
  already refused (its approach to 0 Hz ends on a finite negative value).
  Positive infinity — the `"nan"` open end, `1/f`, a capacitance at DC —
  stays an open circuit, and a network that does not list 0 Hz never
  evaluates the formula there and is not affected (a transient study always
  does). Migration: give the formula a finite DC value — let the
  frequency-dependent part vanish at 0 Hz (`f*log(...)`, as in Carson's
  terms) or state the DC resistance as a term without `f` — or leave 0 Hz out
  of a stationary study. (D7)

### Added

- `run_outage_study(..., on_error="raise"|"record")` and
  `OutageStudyResult.failures`, matching `run_sweep`.
- `ImportDefaults.switch_branch_type`, `switch_length_km` and
  `derive_phase_impedance` (a `phase_impedance_formula` from
  `r_ohm_per_km + I*x_ohm_per_km`, deduplicated by formula) for the
  pandapower importer; `preview_pandapower_import(..., defaults=...)`.
- `utils.impedance_calculator.compute_impedance_array` and
  `check_passive_impedance_array` — the array path the transient solver
  uses; same results, same messages, without a `ComplexNumber` per bin.
- `Network.sources_reaching(fault_name)`, `PathFinder.reaches`,
  `set_/get_pathfinder_max_paths`, `ElectricalNetwork.state_fingerprint()`.
- A shared `simple_network` fixture in `tests/conftest.py`.
- CI: the release workflow runs the test suite before it builds; pull
  requests run `mkdocs build --strict` and execute `docs/examples/*.ipynb`.
- **`TransientStudy.solve(..., fft_block_bytes=None)` bounds the memory of the
  FFT solver.** Upper bound in bytes for one batch of dense admittance
  matrices, 256 MiB by default; the batch holds
  `max(1, min(512, fft_block_bytes // (16 * n**2)))` frequency bins for `n`
  active buses. A non-integer raises `TypeError`, a value ≤ 0 `ValueError`.
  (P8)
- **Diagnostic code `TRANSIENT_PHASE_SPLIT`** (`ModelAssumptionWarning`,
  elements: the coupled branches). Raised by the state-space solver when the
  phase split of a meshed network depends on frequency — routes of different
  R/L ratio — so that a DC offset and harmonics are divided as at `f_eval`.
  (PH2)
- **`gi.Database(path, *, migrate=True)` — the SQLite store as an object.**
  It owns its engine and session factory and offers the persistence
  operations as methods: `save_bustype`/`load_bustypes`/`delete_bustype`,
  the same for branch types, `save_network`/`load_network`/`list_networks`/
  `delete_network`, `needs_migration`/`migrate`, `session()` for direct ORM
  work, `close()` and the context-manager protocol; `":memory:"` gives a
  private in-memory database. Up to 0.6.0 the store lived in module globals:
  one database per process (a second file raised) and one session registry
  shared by every caller, which a GUI with two open projects or a server
  cannot use. Every method now runs in its own short-lived session; two
  databases on two files work from two threads at the same time, and one
  database works from several threads — operations on the same file are
  serialised by a lock shared by every `Database` of the process on that
  file. Without that lock, two threads saving networks that share a bus type
  failed with `IntegrityError` in 5 of 5 trials; with it, in none. A type a
  stored network still uses cannot be deleted. The new list/delete
  operations are also available as `groundinsight.database.crud` functions.
  (ARC2)
- **The JSON project file carries `schema_version` and
  `groundinsight_version`.** Both are top-level keys in front of the model
  fields, so `Network.model_validate_json` still reads a project file and a
  0.6.0 installation still opens one. `load_network_from_json` refuses a file
  of a newer schema with a `ValueError` that names both versions, instead of
  silently dropping what the newer release stored; files without the keys
  (0.6.0 and earlier) load unchanged. The current version is
  `groundinsight.io.project_file.SCHEMA_VERSION = 1`. (GUI1)
- **`Network.stale_results()` and `Network.is_result_stale(fault)` tell which
  stored results no longer match the network.** `run_fault` stamps
  `Result.input_digest`, a digest of everything the result was computed from:
  the frequencies, every bus, branch and source as the solver reads them, and
  the definition of the result's own fault. The comparison is by content, so
  an undone edit makes a result current again, and `outage_context`,
  `run_sweep` and the rho searches -- which restore the network -- leave the
  flags as they found them; the result a study leaves behind computed under
  modified inputs (last outage scenario, last sweep point) is reported stale.
  Metadata (`description`, `Fault.t_k_s`/`n_factor`, a source's IEC 60909
  characteristics) and other faults do not count. The digest survives JSON and
  the database (results are stored as JSON there; no migration); results
  without one -- written by an older version -- are never reported. Cost:
  10 ms per check on a 1000-bus ring with 7 frequencies. (GUI3, F9)
- **`Network.update_bus(name, **fields)` and `Network.update_branch(name, **fields)`.**
  Every value is validated on a detached copy, bus references are checked and
  the impedances derived before anything is written -- all or nothing.
  Derived fields (`impedance`, `self_impedance`, …) and `name` are refused with
  an explanation. (GUI3, F9)
- **`Network.remove_bus/remove_branch/remove_source/remove_fault`.**
  `remove_bus` refuses while a branch, source or fault refers to the bus and
  names every one of them; `remove_fault` also drops the stored result and the
  active flag; enumerated paths through a removed element are invalidated.
  Unknown names raise `ValueError`, like `run_fault` for an unknown fault.
  (GUI3, F9)
- **`utils.validations.check_formula_symbols`, `BUS_FORMULA_SYMBOLS`,
  `BRANCH_FORMULA_SYMBOLS`, `FORMULA_CONSTANTS`** -- the symbol check of the
  type validators, usable by a formula editor. (USE2)
- **`ResultReductionFactor.i_fault`, `u_earthing_group`,
  `z_earthing_group`.** `i_fault` is the denominator of `value_current` (the
  sum of the scaled source currents that reach the fault). The two group
  fields keep the earth-group mean as a diagnostic. (PH4, F4)
- **`Fault.scaling_at(frequency)`, and `scalings` is optional.**
  `create_fault(..., scalings=None)`, `scalings={}` and `Fault(...)` without
  the argument all mean factor 1.0 at every frequency. `scaling_at` is the one
  place that applies this default. (PH6, USE4, F7)
- **`ElectricalNetwork.earthing_admittance_matrix(freq)` and
  `ElectricalNetwork.thevenin_loop_admittances(freq)`.** The first is the
  earthing network alone: electrodes and shields, without coupling and
  without Thevenin loop closures, from which `Z_E` is computed. The second
  returns the loop-closure stamps that the Y assembly and the earthing matrix
  share. `BusResponse.fault_driving_point(z_bus, freq)` returns `Z_E` for the
  electrode under test. (PH4)
- **Diagnostics with codes, collected in `Result.diagnostics`:**
  `ModelAssumptionWarning` `EARTH_GROUP_UNDEFINED`,
  `REDUCTION_FACTOR_UNDEFINED`, `EARTHING_IMPEDANCE_UNDEFINED` (P9, PH4),
  `PHASE_PROXY` (PH3), `THEVENIN_COUPLING` (PH1),
  `SOURCE_WITHOUT_PHASE_PATH` (PH9) and `THERMAL_DC_EXCLUDED` (PH10);
  `InputWarning` `SOURCE_FREQUENCY_GAP`, `SOURCE_FREQUENCY_OUTSIDE_NETWORK`
  (USE3) and `SCALINGS_INCOMPLETE` (PH6); info `LEGACY_EARTHING_DEFINITION`
  (PH4).
- **`BusResponse.z_fault_ideal`.** Where the electrode at the studied bus is
  the only one on the fault side, the earthing network without it floats and
  its open-network values (`z_fault_open`, `z_fault_transfer`, `z_bus_open`)
  do not exist. `Z_E` still exists for every electrode there, because all of
  the current leaves through it: `fault_driving_point(z_bus)` returns
  `z_bus + z_fault_ideal`, where `z_fault_ideal` is the driving point at the
  fault bus with an ideal electrode at the studied bus. With no electrode, it
  returns `None`. (PH4 follow-up)
- **`gi.solve(network, fault)` — a fault solve that writes nothing into its
  input.** `run_fault` stores the result, activates the fault, may drop or
  rebuild the path set and attaches the assembled admittance system: right
  for a notebook, wrong for a GUI whose worker thread solves while the user
  interface reads the network, for an undo history, or for a study that
  promises to hand its input back. `solve` runs the unchanged `run_fault`
  pipeline on an overlay that shares the bus, branch and source objects
  (read only) and owns everything a solve writes, so its result is
  bit-identical to `run_fault`'s — serialised comparison on a chain, a ring
  and a Thevenin network in both phase-current modes, and the closed form
  `r = |(Z_s - Z_m)/(Z_s + Z_A + Z_B)|` of a two-bus line to 4.4e-16 — and the
  network is unchanged afterwards: serialised form, stored results, active
  fault, path set, assembled system and private state, also when the solve
  raises. The overlay is a copy, not a construction, so the input's elements
  stay attached to the input and keep re-deriving on edits. The result
  carries the input digest `run_fault` would stamp: kept with
  `network.results[fault] = result`, it counts as current for
  `stale_results()` until the next edit. Not for two threads solving the
  same network object at once — the path caches are module-level. (ARC1)
- **`gi.check_network(network, *, fault=None)` — every problem of a network
  as data.** Returns a list of `Diagnostic` records (code, severity, message,
  elements) and never raises; `[]` for a sound network. 25 codes, listed with
  their severity in `groundinsight.checks.CHECK_CODES`: invalid elements and
  frequencies, missing excitation, references to buses that do not exist,
  impedances the solver cannot invert (missing, NaN, not passive, formula
  errors), source frequency coverage, faults on unknown or inactive buses,
  partial scalings, faults no source reaches, isolated buses and earthing
  islands without a reference to earth. A branch end or a source on a bus
  that does not exist is something the solver drops without a word — on a
  four-bus ring with one branch pointing at a missing bus the maximum EPR
  became 239 V instead of 73 V; the editing API refuses such a reference,
  but a hand-edited project file or a script-filled network can carry one.
  The check is structural — no assembly, no solve — so a GUI can run it
  after every edit, and every severity is cross-checked against the solver:
  in 20 malformed networks each `error` is one on which `run_fault` raises
  or returns 0 V for a network that is not the one described. The codes
  `SCALINGS_INCOMPLETE`, `SOURCE_FREQUENCY_GAP` and
  `SOURCE_FREQUENCY_OUTSIDE_NETWORK` mean what they mean in
  `Result.diagnostics`. (GUI9)
- **Progress reports and cooperative cancellation in the five long-running
  studies.** `run_sweep`, `run_outage_study`, `find_max_rho_scaling`,
  `find_max_rho_f_scaling` and `TransientStudy.solve` take
  `progress(done, total, label)`, called after every unit of work — a sweep
  point, an outage scenario, one solve of a search, a batch of FFT bins (at
  most 512, fewer under a tight `fft_block_bytes`), a stage of the
  state-space solver — and `should_cancel()`, asked before every unit. A true
  answer raises the new `gi.StudyCancelled` (a `RuntimeError` with `done`
  and `total`) and puts the network back exactly as it was when the study
  was called: serialised form, stored results and their order, active fault,
  paths, assembled system. Python cannot stop a thread from outside, so until
  now a GUI or a server could only wait for a running study. The searches
  announce their total before the first solve — a log-bisection needs the
  same number of halvings wherever the threshold lies — and match it: 20
  progress calls for 20 solves at the default settings, and the announced
  total equals `n_scan + k` for every tolerance and grid tried. Results with
  and without hooks are identical. (GUI5)
- **Networks as tables: `gi.network_from_tables(...)` and
  `Network.to_tables()`.** Ten tables with a pinned schema
  (`groundinsight.io.TABLE_SCHEMAS`: column order and dtype; only
  `frequencies`, `bus_types` and `buses` are required), as Polars frames,
  CSV files or a directory of `<table>.csv` files; for a workbook,
  `pl.read_excel(path, sheet_id=0)` returns the dict of sheets
  `network_from_tables` takes (Polars needs its optional `fastexcel` for
  that). The tables hold input only: the network is built through the same
  `Network.add_*` path as `create_bus` & co., so every formula passes the
  formula guard and every impedance is evaluated from its type; results and
  paths are not exported. Network → tables → network is identical
  (`model_dump_json` without results) for four example networks and the
  shared test fixture, through frames and through CSV, and the rebuilt
  networks solve to identical results. Malformed tables raise one
  `ValueError` that lists every problem with table, row and column — missing
  or unknown columns (a typo such as `lenght` is not dropped silently),
  decimal commas, duplicate names, references to buses, types, sources or
  faults that do not exist, validation errors. Also
  `groundinsight.io.network_to_tables`. (USE6)
- **`Network.res_fault(fault)` — the key figures of a fault in one table.**
  Fault current, EPR at the fault and the largest EPR with its bus, the
  EPR-based and the current-based reduction factor, the earth-return
  current `I_E`, the EN 50522 earthing voltage `U_E` and earthing impedance
  `Z_E` were spread over `Network.faults`, `ResultBus`,
  `ResultReductionFactor` and `ResultGroundingImpedance`, and every GUI
  tile, report template or script picked them out itself. `res_fault`
  returns one Polars frame with the pinned schema `gi.RES_FAULT_SCHEMA`: one
  row per network frequency and one RMS row (`is_rms`, `frequency_Hz`
  null), magnitudes and angles, and `n_diagnostics`, the number of records
  in `Result.diagnostics`, on every row. A value the result marks as
  undefined is null — `r_current` and `I_E_A` at a frequency without fault
  current, `U_E`/`Z_E`/`I_F` of a result stored before these fields
  existed; ratios, impedances and angles are null on the RMS row, which
  carries the stored RMS EPR and root sums of squares of `I_F`, `I_E` and
  `U_E`. It reads the stored result only and changes nothing: an unknown
  fault is a `ValueError`, a fault without stored result a `RuntimeError`
  that names `run_fault` and `solve`, and a stale result is reported as
  stored (`stale_results()` says so). Every column agrees with the result
  field it names and with an independent nodal solver to 1e-12 on a radial
  chain, a meshed cable/overhead-line ring and a network with two infeeds of
  different angle. (USE1, GUI6)
- **`gi.PathfinderSettings` and `Network.pathfinder_settings` — the limit and
  the memory of the path search belong to the network.** Up to 0.6.0 the limit
  (`set_pathfinder_max_paths`) and the memory size (`set_pathfinder_cache_size`)
  were process-wide switches, and the memory was three module-level
  dictionaries shared by every network. A limit set for one network applied to
  all of them — also to a network another thread was solving at that moment —
  the dictionaries were changed from several threads without a lock, and they
  kept every branch of a deleted network alive. Now
  `net.pathfinder_settings = gi.PathfinderSettings(max_paths=…, cache_size=…)`
  configures one network; the settings are frozen and validated (positive
  integers, no `bool`, no float), `None` returns to the process default
  (`max_paths=100_000`, `cache_size=256`), and a network only accepts a
  `PathfinderSettings` (`TypeError` otherwise). Each network owns its memory:
  three LRU tables bounded by its own `cache_size`, holding the network only
  weakly; every copy (`model_copy`, `copy`, `deepcopy`, pickle) starts with an
  empty one and keeps the settings. The settings are runtime configuration and
  are not written to project files or the database. The limit error names the
  per-network fix. Measured: two 4 × 4 grids (184 paths each) with limits 100
  and 1000, solved in two threads for four rounds — before, one of the two
  results was wrong in every round (4 of 8, independent of timing, because the
  last global write wins); now 0 of 8, equal to two sequential runs. (ARC2)
- **Service layer `groundinsight.api` for front ends.** A GUI, a server and the
  command line need the same things around a network that a notebook does not:
  a session that owns one project, undoable edits, calculations off the
  caller's thread, and data that travels as JSON. `ProjectSession` holds one
  network with a revision counter (undo/redo return to the number of the state
  they restore), resource limits as constructor parameters (`max_buses`,
  `max_branches`, `max_job_runtime_s`, `max_undo`, `max_paths`) and a file or a
  `ProjectStore` location (`MemoryStore`, `DatabaseStore` over `gi.Database`);
  open and save use the library's project-file functions, without results.
  Nineteen commands (add/update/remove for buses, branches, sources, faults,
  bus types, branch types; `SetFrequencies`) go through the library's editing
  API, are atomic and undoable — after undo the serialised network equals the
  one before, and a rejected command changes nothing and names the library's
  reason. Whether a result is stale is the library's verdict
  (`Network.is_result_stale`), so undo makes a result current again.
  `JobRunner` runs solve, solve_all, sweep, outage and max_rho jobs in a thread
  or a process with progress, cancel (`JobCancelled` is a `gi.StudyCancelled`),
  a runtime limit and results bound to the revision they were computed from.
  25 DTOs (pydantic, strictly JSON-safe, `dto_schema_version = 1`) with
  `json_schemas()` for 27 schemas. The key figures equal `res_fault` exactly
  and the independent reference solver to 1e-10 on the documented examples.
  Exported from `groundinsight.api`, not from the package root. (GUI1–GUI9,
  ARC1)
- **Command line `python -m groundinsight` / `groundinsight`.** `run
  <project.json> --fault <name> [--format table|json|csv]` and `check`, built on
  the service layer (the same DTOs as the GUI); exit codes 0 (fine), 1 (check
  errors or a failed solve), 2 (usage or file problems).
- **`groundinsight-gui`, a separate distribution in `gui/` (GUI phase 0).**
  NiceGUI 4.0, browser mode by default, `--native` for a desktop window,
  German and English. Start page with templates and opening a project file,
  editable element tables (every edit a command, undo/redo), a fault or all
  faults as a background job with progress and cancel, key-figure tiles, key
  figures per frequency, EPR per bus as chart and table, the diagnostics of the
  result with links to the elements they name, the stale marker, the
  pre-flight check, save and save-as. Every number on screen is a DTO field;
  the GUI tests check the shown values against `res_fault`/`res_buses` of an
  independently solved twin and against the reference solver. Released
  together with the library under the same version, pinned to it.
- **`groundinsight.diagnostics.note()` records an informational diagnostic on the current run without raising a warning.** Some findings explain a result rather than cast doubt on it; raising them as warnings would make every study that places trial faults on every bus repeat them, and a strict warnings filter would turn a correct result into an error. `note` appends a `Diagnostic` with severity `"info"` to the active `collecting()` sink and does nothing outside one.

### Changed

- **Calendar versioning (`YYYY.M.MICRO`) instead of SemVer.**
  `scripts/release.py` computes the next version from the release date —
  the first release in a month gets the counter 0, every further one counts
  up — and `set` accepts only a well-formed calendar version for the month of
  the release date that is newer than the current one. The SemVer bump kinds
  `major`/`minor`/`patch` stop with an explanation instead of guessing, and
  `CITATION.cff` gains a `date-released` field on every release. The month
  carries no leading zero because PEP 440 strips it (`2026.01.0` is published
  as `2026.1.0`), so a padded tag would never match PyPI. The head of this
  file states the scheme and the deprecation policy that replaces the
  compatibility promise SemVer used to carry.
- **Two reference cases were replaced by ones that can fail.**
  `en50522_chain` checked `U_E = 3*I_0 * Z_E * r` with all three factors read
  out of one result — an identity the implementation closes by construction,
  so the case agreed to 1e-16 whatever the model did, and tripling every
  electrode current made the deviation *smaller*. It now re-derives `I_E` from
  an independently assembled nodal system (quantity and tolerance changed).
  `ladder_potential_decay` built its matrix from local constants rather than
  from the model and is now assembled from `bus.impedance` /
  `branch.self_impedance`.
- **`summarize` gains an `n_nan` column** and `check_conductor_limits` /
  `check_node_limits` gain `I_dc_A` and `I_ac_rms_A`. Code that asserts an
  exact column set has to be updated.
- **`BusResponse.admittance` lost its `freq` argument**, which it never read.

- **`res_buses()` / `res_branches()` report `frequency_Hz` as `Float64`**
  with the RMS row marked by a new `is_rms` column, instead of a string
  column mixing `"50"` and `"RMS"` that could not be compared with a number
  and disagreed with `res_all_impedances()`. Filter with
  `pl.col("is_rms")` and `pl.col("frequency_Hz") == 50.0`; both frames also
  gain `I_inj_A` / `I_inj_degree`, the earthing-conductor current the
  `ResultBus` docstring warns not to confuse with the electrode current.
  All three `res_*` frames carry a pinned schema, so an empty result keeps
  its columns.
- **`net.paths` is empty after a default `run_fault`** (see *Fixed*); paths
  that were persisted with the network are adopted on load and survive the
  next solve as long as the topology still matches.
- **The FFT transient solver warns** (`TransientModelWarning`, exported)
  when the network carries mutual coupling it does not model, when the
  active fault has `scalings` other than 1 (both solvers ignore them), and
  when the window ends while the response is still ringing — the periodic
  DFT then wraps the tail into the start of the trace (measured −37 % on the
  peak with a 0.4 s window). `solve(..., zero_pad=True)` computes on a window
  twice as long and reports the first half. `|M_mutual| > L_self` warns as the
  usual mH/H slip. Both solvers share one time grid; the state-space series
  is one sample shorter than before (`[0, t_end)`), a real branch named
  `__vsrc__…` is refused.
- **Non-finite floats are written as the strings `"inf"`, `"-inf"`, `"nan"`**
  in JSON and in the SQLite JSON columns, because the open-end sentinel of
  the `"nan"` formula used to be emitted as the literal `Infinity`, which is
  not RFC 8259 JSON (SQLite `json_valid()` = 0, `JSON.parse` throws). Old
  files still load.
- **`gi.Path` is the domain model**, not `pathlib.Path`; `Network`, `Bus`,
  `BusType`, `Branch`, `BranchType`, `Fault`, `Source`, `Result`,
  `ResultBus`, `ResultBranch`, `ComplexNumber` are exported and in
  `__all__`; the ORM classes `BusTypeDB` / `BranchTypeDB` / `NetworkDB` are
  no longer reachable from the top-level package.
- **`run_fault(auto_parallel_coefficients=…)` emits a `DeprecationWarning`**
  in addition to the log line, which without a logging setup nobody saw.
- **`scripts/` is not packaged and the `release` /
  `generate-third-party-licenses` entry points are gone**: they installed a
  top-level module `scripts` and an executable called `release` into every
  user's environment. Run `poetry run python scripts/release.py …` instead.
- **`python = "^3.13"`** (was `^3.14`); the suite passes unchanged on 3.13 and
  CI runs both.
- **`ImportDefaults` validates `rho`, `frequencies` and `switch_length_km`**
  on construction, so an empty frequency list fails at the defaults rather
  than deep in the importer.
- **Python 3.12 is the floor (`python = "^3.12"`, was `^3.13`).** The full
  suite passes on 3.12, 3.13 and 3.14, and `groundfield` — which requires
  `^3.12` and was therefore held at groundinsight 0.3.0 — can follow current
  releases again. README and the installation page say "Python 3.12 or
  newer" (they said 3.14); the wheel declares `Requires-Python >=3.12,<4.0`
  and the 3.12/3.13/3.14 classifiers, which Poetry derives from the
  constraint (F10, REL4, REL6).
- **`save_network_to_json` writes UTF-8 atomically; `load_network_from_json`
  reads UTF-8.** The file used to be opened without an encoding, so the
  locale decided: on Windows (cp1252) a name with `Ω` or `ρ` raised
  `UnicodeEncodeError` on save, and a file with `"Süd"` written on macOS came
  back as mojibake. The writer serialised *after* truncating the target, so a
  failure in between left an empty or half-written project. Now the network
  is serialised first, written to a temporary file in the target directory,
  flushed and `fsync`-ed, and moved over the target with `os.replace`; a
  failure leaves the previous file byte-identical. The replaced file keeps
  its permission bits, a read-only file is refused, a symbolic link keeps
  pointing at the saved file; hard links to the old file keep the old
  content. Reading accepts a UTF-8 byte-order mark. A file that is not UTF-8
  (0.6.0 on a Windows machine) is read with the platform's preferred
  encoding, as 0.6.0 did, with an `InputWarning` `PROJECT_FILE_LEGACY_ENCODING`.
  Invalid JSON and a non-object top level are reported as `ValueError` naming
  the file (formerly a `pydantic.ValidationError`, which is a `ValueError` as
  well). The functions live in `groundinsight.io.project_file`; names and
  signatures are unchanged, and `path` may be any `os.PathLike`. (GUI1)
- **`gi.start_dbsession(path)` returns the default `Database`.** The
  module-level helpers (`start_dbsession`, `close_dbsession`,
  `save_*_to_db`, `load_*_from_db`) keep their names, arguments, messages and
  errors and delegate to that object; without a started session they still
  raise `RuntimeError`. They moved from the package `__init__` to
  `groundinsight.database.store` (re-exported as before). (ARC2)
- **`import groundinsight` no longer imports `matplotlib.pyplot`.** The
  plotting helpers import it on their first call. The package import is
  about a third faster — median 1.33 s → 0.83 s (minimum 0.95 s → 0.60 s,
  40 interleaved runs in fresh interpreters) — and a program that never
  plots, such as a GUI or a server, never loads pyplot's global state.
  `typing.get_type_hints` on a plotting helper needs `matplotlib.pyplot`
  imported first. (GUI8)
- **Assigning an input of an element that belongs to a network re-derives it.**
  `Bus.type`, `Bus.specific_earth_resistance`, `Branch.type`, `Branch.length`
  and `Branch.specific_earth_resistance` go through `calculate_impedance`, the
  code path of `add_*`; assigning `Network.frequencies` re-derives every
  element, computing all of them before writing any. A failing derivation
  leaves the element as it was and raises. `bus.specific_earth_resistance = 1000`
  used to be accepted while the impedance kept its old value, and the next
  `run_fault` used it silently (measured on a four-bus ring after editing one
  bus and one branch: EPR at the fault bus 113.4 V instead of 148.4 V, at a
  neighbouring bus 0 V instead of 13.6 V). On an element that belongs to no network an assignment only stores
  the value. (GUI3, F9)
- **`BusType` and `BranchType` are read-only after construction.** A type has
  been evaluated into every element that uses it, and after a JSON or database
  round trip every element holds its own copy, so an in-place change could
  neither reach the elements nor be traced to them. (GUI3, F9)
- **The optional derived fields are `None` when the type has no formula for
  them** (`R`/`L`/`C`, `phase_impedance`, `R_self` … `M_mutual`), instead of
  keeping whatever an earlier type left there. (GUI3, ARC9)
- **`U_E = 3·I_0·Z_E·r` now holds as physics, not by definition.** The
  earth-group mean, which `u_earthing`/`z_earthing` used to report, came out
  43 % below the fault-bus EPR and 45 % below the driving-point impedance on a
  homogeneous cable chain with the fault far from the infeed, the norm's ideal
  case. Taken as `U_E` into a touch-voltage assessment, that is
  unconservative. The chain closed only because `Z_E` was defined as
  `U_E/I_E`. On a 64-section chain the new values match the closed forms
  `|u_F| = |1−k|·I·|Z_∞|` and `Z_∞ = −Z'/2 + √(Z'²/4 + Z_e·Z')` to 1e-5.
  `Z_E` equals the driving point of an independent reference solver to 1e-12
  on 17 structural networks. Thevenin loops are not part of `Z_E`; a fault
  bus that only a Thevenin loop reaches gives `None` and
  `EARTHING_IMPEDANCE_UNDEFINED`. `value` and `value_current` keep their
  definitions. (PH4, F4)
- **A Thevenin source that drives coupled branches is announced.** The
  stationary solver takes the Norton current `E/Z_src` as the phase current.
  Compared with a fully coupled multi-conductor reference, that puts the
  fault EPR 5.8 / 22.2 / 37.9 % too low for `Z_src` = 5+15j / 1+3j /
  0.3+1j Ω on a cable chain. `run_fault` emits `THEVENIN_COUPLING` once per
  run until the loop-current solution lands; a Thevenin source on the fault
  bus is exact and stays silent. (PH1, F5)
- **Source coverage is checked.** A source that reaches the fault but lacks
  values at some network frequencies gives one `SOURCE_FREQUENCY_GAP` per
  source and run. Keys outside the network frequencies are announced by
  `create_source`, `create_voltage_source` and `Network.add_source` with
  `SOURCE_FREQUENCY_OUTSIDE_NETWORK`; the solve ignores them, as before.
  The run-time checks belong to `run_fault`: `build_electrical_network`
  switches them on (`ElectricalNetwork(..., input_checks=True)`), while the
  phase-split probe of the transient solver leaves them off. A source that
  carries only a transient waveform stays legitimate there. (USE3, F8)
- **An incomplete `scalings` mapping is announced.** One `SCALINGS_INCOMPLETE`
  per run names the frequencies that fall back to 1.0. (PH6, F7)
- **The phase-proxy note and the note on a source without a phase path are
  structured warnings.** Both used to be `logger.warning` lines, which the
  library's `NullHandler` hides. They are now `ModelAssumptionWarning`s,
  emitted once per run (the source note used to repeat at every frequency),
  and the source note says that the source current still enters the earthing
  system with reduction factor 1 for its share. (PH3, PH9)
- **The thermal checks name the direct current they leave out.**
  `check_conductor_limits` and `check_node_limits` keep the 0 Hz bin out of
  `I_th` (pass 18). They now emit `THERMAL_DC_EXCLUDED` with the elements and
  the increase of `I_th` from `I_th² = I_ac²(m + n) + I_dc²`, because a direct
  current that flows during `T_k` makes the check unconservative. The formula
  leaves out a cross term with the decaying DC offset, which can have either
  sign: for 1000 A AC, 700 A DC, R/X = 0.1 and `T_k` = 0.5 s, the numerically
  integrated current gives an `I_th` 3.7 % above or 4.4 % below it. (PH10)
- **`run_fault` solves the phase-conductor network sparse, once per frequency for all sources.**
  The automatic phase-current split (`phase_current_mode="auto"`, the default)
  assembled the phase network as a dense `n x n` array and called
  `numpy.linalg.solve` once per source and frequency — the dominant cost of a
  run, growing faster than `n**2` and multiplied by the number of sources. The
  reduced phase network is now assembled straight into CSC, factorised once
  per frequency with SciPy's `splu` and solved for one right-hand side with a
  column per source. Measured interleaved in one process (CPU time, median of
  three, seven frequencies): phase stage 17.3 s → 0.017 s on a 2000-bus radial
  feeder with three sources, 3.17 s → 0.015 s on a 2000-bus ring. The proxy
  rule (including a broken shield, PH3), the `PHASE_PROXY` and
  `SOURCE_WITHOUT_PHASE_PATH` diagnostics, the errors and `phase_currents` are
  unchanged. On long radial feeders the sparse factorisation is also the more
  accurate one: 8e-14 against the exact KCL currents at 300 buses, where the
  dense solve is 1.9e-12 off. (P1, P13)
- **The nodal admittance matrices are assembled straight into CSC, and only
  those are kept.** The positions of all stamps are laid out once per network
  and each frequency only sums its admittances into them, in the order the
  former dense loops added them. Peak memory of `run_fault` (tracemalloc, ring,
  seven frequencies): 146 → 25 MB at 1000 buses, 579 → 51 MB at 2000, 903 →
  63 MB at 2500; at 4000 buses 101 MB, where the dense kernel needs 2.3 GB
  (fit of the sizes measured here, exponent 1.99; the audit measured 2.31 GB).
  The sparse kernel grows linearly (exponent 1.00). The new attribute `ElectricalNetwork.Y_sparse`
  holds the CSC matrices the solver factorises; `ElectricalNetwork.Y_matrices`
  is now a read-only view that materialises a dense copy when it is read, and
  so is `ElectricalNetwork.earthing_admittance_matrix(freq)`: `Z_E` is computed
  from the sparse earthing matrix (the solved one with the Thevenin loop
  closures taken out source by source, bit for bit the entries of the dense
  definition), with the cached factorisation when there is no voltage source.
  Migration: code that *wrote* into `Y_matrices` to change the solve has to
  write into `Y_sparse` (nothing in the package did; two pass-18 mutation tests
  were retargeted). (P2, PH4)
- **`run_fault` is 4× to 68× faster on networks of 500 to 2500 buses** (P1, P2,
  P5a, P6 together; CPU time, median of three interleaved runs, seven
  frequencies): ring 1000 1.06 → 0.12 s, ring 2000 4.04 → 0.22 s, ring 2500
  7.8 → 0.30 s, radial 2000 with three sources 18.1 → 0.27 s, 40 × 40 mesh
  with four sources 7.0 → 0.35 s. At 4000 buses: ring 0.53 s, radial with
  three sources 0.57 s, 50 × 50 mesh with four sources 0.59 s; the dense
  kernel does not fit into 2 GB there — extrapolated from the sizes measured
  here it needs about 20 s, 200 s and 20 s (audit pass 19 measured 28 s,
  143 s and 27 s on another machine). The sparse kernel's time grows almost
  linearly (exponent 1.12 from 1000 to 8000 buses; ring 8000: 1.16 s, peak
  203 MB). What remains on large networks is mostly the result objects (P5):
  0.2–0.3 s of the 0.53 s of the 4000-bus ring.
- **`bus_response` and `analyze_cuts` factorise the sparse matrix instead of
  solving a dense copy.** 2000-bus ring at seven frequencies: `bus_response`
  5.6 → 0.032 s (it solved a second dense system for the earthing columns of
  `fault_driving_point`; those now come from the same factorisation, or from a
  sparse one of the earthing matrix when a voltage source is present),
  `analyze_cuts` 2.8 → 0.031 s (CPU, median of three); `z_network`, the
  driving-point impedance and `z_fault_open` agree to 4e-16. (P7)
- **Results move in the last digits, and more on condition-limited systems.**
  The admittances come from NumPy's instead of Python's complex division
  (different in the last bit for about a quarter of all values) and the
  factorisations are sparse. Where the system is badly conditioned by
  construction — the 0 Hz bin with a short replaced by its stand-in
  (`sqrt(eps)` times the smallest impedance, condition numbers 1e8 to 1e11) —
  results stay within the forward-error bound `kappa * eps` (at most 3 % of it
  in the test battery) but may differ from 0.6.0 by up to about 1e-7 relative:
  both kernels are up to 6e-8..8e-8 away from the exact solution there. Tests
  that compare such values bit-exactly or at 1e-9 need a tolerance; two were
  adjusted. (P13)
- **A declared phase impedance obeys the passivity rule of the other
  elements.** When the phase network is solved (`phase_current_mode="auto"`),
  `run_fault` refuses a `phase_impedance_formula` value with a `ValueError`
  naming the branch when it is zero or too small to invert above 0 Hz, or has
  a negative real part at any frequency. Before, an exact zero above 0 Hz
  raised a bare `ZeroDivisionError`, and a negative real part was accepted.
- **One name per concept in the public API.** `fault` (was `fault_name`),
  `u_limit` (was `u_max`), `t_k_s` (was `t_k`, like the field `Fault.t_k_s`),
  `n_factor` (was `n`, like `Fault.n_factor`) and `frequency` (was `f` or
  `freq`): 26 parameters of 18 public functions and methods, and a signature
  walk over `__all__` and the public methods finds none of the old names
  left. Positional calls are unaffected and the old keywords keep working
  (see Deprecated). Error messages and hints name the new keywords, for
  example `u_limit must be a finite positive number`,
  `n_factor must lie in (0, 1]`, `t_k_s must be strictly positive` and
  `Pass t_k_s=...`. Field and column names of results are unchanged
  (`FaultShortCircuitData.fault_name`, the `fault_name` report column,
  `TransientStudy.fault_name`). The new `BusResponse.fault_driving_point`
  takes `frequency` from the start. (USE8, STD3)
- **Result-relevant log lines are structured warnings.** The package logs
  through a `NullHandler`, so a `logger.warning` reached nobody who had not
  configured logging, and a GUI could neither attach it to an element nor
  tell a hint from a warning. All 62 `logger.warning`/`logger.error` calls
  were classified; the 24 that a user needs to read a result now raise an
  `InputWarning`, `ModelAssumptionWarning` or `TransientModelWarning` with a
  stable code and the elements concerned, and inside `run_fault` they are
  collected into `Result.diagnostics`, also when logging is off and
  warnings are ignored: the pandapower importer's fallbacks and skips
  (`IMPORT_LENGTH_DEFAULT`, `IMPORT_BUS_SKIPPED`, `IMPORT_LINE_SKIPPED`,
  `IMPORT_SWITCH_NOT_IMPORTED`, `IMPORT_ELEMENT_NOT_IMPORTED`,
  `IMPORT_VOLTAGE_LEVEL_MISMATCH`, `IMPORT_EMPTY`), the short-circuit
  reader and applier (`SC_VALUE_REPLACED`, `SC_KAPPA_OUT_OF_RANGE`,
  `SC_KAPPA_MISSING`, `SC_ROW_AMBIGUOUS`, `SC_SPLIT_EQUAL`,
  `SC_VOLTAGE_SOURCE_SKIPPED`), the IEC 60909 aggregation (`SC_KAPPA_MIXED`,
  and `SC_DATA_INCOMPLETE` for the current share without IEC data), the
  thermal checks (`THERMAL_DATA_INCOMPLETE`), the stationary solver
  (`PARALLEL_COEFFICIENT_DEFAULT`, `EARTH_GROUP_SPREAD` — now once per run
  for all frequencies —, and `REDUCTION_FACTOR_UNDEFINED` when the solve
  without coupling fails) and the transient solvers
  (`TRANSIENT_SOURCE_NOT_CONNECTED`, `TRANSIENT_COUPLING_SKIPPED`,
  `TRANSIENT_BRANCH_SKIPPED`, `TRANSIENT_RESISTIVE_COUPLING_IGNORED`). Each
  code is documented in the docstring of the function that raises it. These
  messages no longer go to the `groundinsight` logger; a setup that reads
  them from the log can route warnings there with
  `logging.captureWarnings(True)` (logger `py.warnings`, as text — code and
  elements stay with the records). The other 38 stay log lines: persistence,
  migration and session bookkeeping, cost notices, an explicit overwrite,
  and summaries of what the returned object already carries (status of the
  ρ searches, failures of sweeps and outage studies, the `within_limit`
  column of the thermal checks). (GUI4, STD5)
- **`gi.solve` no longer touches any shared path-search state.** The overlay it
  solves on gets a memory of its own that goes with it; before, its entries
  went into the shared dictionaries, keyed on `id(overlay)`, and had to be
  removed again so that a later object at the same address could not find
  them. Different networks can now be solved from different threads. (ARC2)
- **The inverse searches re-solve their trials on the assembly of their first
  solve.** `find_max_rho_scaling` and `find_max_rho_f_scaling` evaluate the
  same fault for twenty or more trial values of the bus grounding
  impedances, and every trial used to be a complete `run_fault`. A trial
  changes nothing but the diagonal of the nodal matrix, so only the first
  trial per fault location is a full solve now; every later one
  re-assembles the matrix values with the kernel's own assembly (same
  summation order), factorises them and solves the injection vector of the
  first solve. Matrix, factorisation and EPR are bit for bit those of a full
  `run_fault`, so the searches take the same steps and return identical
  dictionaries (checked against the same searches with the re-solve switched
  off). Where the re-solve cannot answer — a 0 Hz stand-in, a bus that gains
  or loses its electrode, an open, NaN, zero or non-passive value, a failing
  factorisation — the trial is a full `run_fault` again, with its errors and
  messages. `find_max_rho_f_scaling` also shares one factorisation per trial
  between fault locations whose nodal matrix is the same. Progress reports
  still count one unit per solve, and the network is still left as found.
  Measured interleaved in one process (CPU, median of three): 1000-bus ring
  with every bus scaled 5.47 s → 0.59 s, with five buses 2.91 s → 0.21 s,
  40×40 mesh 11.3 s → 1.86 s; rho-f search on a 300-bus ring over five fault
  locations 3.79 s → 0.26 s, on a 1000-bus ring over ten 23.9 s → 1.42 s.
  (P4)
- **`Network.res_buses` and `Network.res_branches` are built column-wise.**
  They built one Python dictionary per row and took magnitude and angle of
  every phasor one NumPy scalar at a time; on a 4000-bus ring at seven
  frequencies the frame took a quarter of the solve that produced it. The
  frames are unchanged bit for bit (rows, order, schema, `null` for a missing
  entry; compared with the former construction with `check_exact=True`).
  Magnitudes come from `numpy.hypot`, which agrees with Python's `abs` of a
  complex number in every bit; `numpy.abs` of a complex array does not.
  `res_buses`: 0.044 s → 0.010 s at 1000 buses, 0.21 s → 0.035 s at 4000,
  0.96 s → 0.18 s at 20 000; `res_branches` 4–6× likewise. (P11)
- **The earth-return current is the split of exactly the electrode currents
  the result reports.** `I_E` and the earth group of the current-based
  reduction factor were computed from electrode currents recomputed bus by
  bus with Python's complex division, while `ResultBus.ia` comes from the
  array division of the solve; the two could differ in the last bit, so
  `I_E` was not always exactly the sum of the reported currents of its group.
  The split now reads the reported currents (52 → 17 ms on a 4000-bus
  ring), and the check behind the `THEVENIN_COUPLING` diagnostic reads the
  gathered impedance arrays instead of resolving every branch at every
  frequency (9.2 → 0.65 ms). (P6)
- **Building a network validates each derived impedance once.** Every
  `create_bus`/`create_branch` (and every re-derivation) packed each value of
  a derived impedance table into a validated `ComplexNumber` and then
  validated it a second time when the table was assigned to the element.
  Derived tables are now stored as the validated assignment stores them,
  without the second pass; the passivity check runs on the evaluated array
  before it is packed (same rules and message as the dictionary check), and
  a formula whose values all came back finite skips the masks of the NaN and
  `inf+nan*j` repairs. The stored model is unchanged bit for bit (the JSON of
  a built and re-derived 5000-bus ring is byte-identical; the edit invariants
  — re-derivation on assignment, roll-back, `input_digest` — are untouched).
  Building a 5000-bus ring 2.02 s → 1.51 s, a 50 000-bus ring 22.9 s →
  16.7 s; `Branch.calculate_impedance` 155 → 111 µs,
  `Bus.calculate_impedance` 73 → 50 µs. (P10)

### Deprecated

- **`gi.session`, `gi.db_session`, `gi.engine` and `gi.SessionLocal`.** They
  resolve to the default database's scoped session (the same object for both
  session names), engine and session factory, or `None` without a started
  session, and raise a `DeprecationWarning` on every access. Removal no
  earlier than two releases and six months after this release. Replacement:
  the methods of `gi.Database` (or of the object `gi.start_dbsession`
  returns), `with db.session() as s:` for a raw session, `db.engine`. (ARC2)
- **The keywords `fault_name`, `u_max`, `t_k`, `n`, `f` and `freq`** of the
  18 callables renamed above. They work as before and emit a
  `DeprecationWarning` that names the replacement and the policy: an old
  name keeps working for at least two releases and six months after the
  release that deprecated it. A value under both names is a `TypeError`. The
  full table is on the service API page. (USE8)
- **`set_pathfinder_max_paths`, `get_pathfinder_max_paths`,
  `gi.set_pathfinder_cache_size` and `gi.get_pathfinder_cache_size`.** They
  keep working with a `DeprecationWarning` and now set or read the process
  default — the settings of every network without settings of its own;
  `set_pathfinder_cache_size` trims the memory of those networks at once.
  Removal no earlier than two releases and six months after this release.
  Replacement: `net.pathfinder_settings = gi.PathfinderSettings(max_paths=n)`
  (or `cache_size=n`); `net.pathfinder_settings.max_paths` to read.
  `clear_pathfinder_cache(network)` and `clear_pathfinder_cache()` stay as
  they are. (ARC2)

### Fixed

- **The inverse searches no longer leave a stale nodal system behind
  (`analysis/inverse_rho.py`, `analysis/inverse_rho_f.py`).** Both `finally`
  blocks restored `rho`, impedances, results, paths and the active fault but
  not `network.electrical_network`, so the network was left carrying the `Y`
  of the last bisection step next to the restored `rho`. `bus_response` read
  a **negative** driving-point impedance out of that pair, without error or
  warning. The pre-search object is put back (or `None`), and
  `ElectricalNetwork` carries a fingerprint of the model values it was
  assembled from so `bus_response` refuses a stale system by name.
- **`BusResponse.evaluate` reports the current `Z_G` definition.** It computed
  `Z_G = u_b/(r*I_F)` — the definition 0.6.0 replaced — with the *varied*
  bus's voltage, a factor of 39 against `run_fault`. It is now
  `Z_E = U_E/I_E` of the bonded group, matching `run_fault` to 1e-9.
- **`BusResponse.evaluate` evaluates `r_epr` per electrode.** It was carried
  through as an invariant, which it is only at the fault bus; away from it the
  factor moves with the electrode by 18 %. A third right-hand side of the same
  factorisation (the mutual-free injection) makes it exact for every
  electrode.
- **`analyze_cuts` decomposes the system that was solved.** It assembled its
  own nodal matrix, which disagreed with the solver's in two places: a 0 Hz
  short, which the solver substitutes and the decomposition read as an open
  circuit (`Z_dp` 10 Ω against 2.5 Ω), and the Thévenin loop closure `Y_src`,
  which exists only in the solver's matrix and carried up to 23 % of the fault
  current out of the fault bus. The loop closure is reported as its own
  direction `"source_loop"`; `kcl_residual` falls from 22.5 % to 1e-16.
- **`find_max_rho_scaling` no longer assumes monotonicity.** Where only part
  of the impedance formula carries `rho`, `EPR(c)` falls before it rises, and
  the bisection reported "no scaling factor satisfies the constraint" for
  limits a whole band of factors satisfies. A logarithmic pre-scan
  (`monotonicity_grid`, default 9) measures the shape first.
- **`kappa` and `n` are validated in the thermal checks.** Both docstrings
  promised `(1, 2]` and `(0, 1]`; neither was enforced, and every out-of-range
  value failed in the unsafe direction.
- **The 0 Hz bin is no longer counted twice in `I_th`.** It entered both the
  RMS and `m`; on the audit case `[50 Hz]` gave 1028 A and `[0, 50 Hz]` with
  700 A of direct current gave 1255 A.
- **`classify` leaves a NaN unassessed** instead of putting it in the highest
  band, where a failed sweep point was counted among the violations.
- **`analyze_cuts` explains an incomplete result** instead of raising a bare
  `KeyError`, and `CutAnalysis.to_polars()` pins its schema so an unsolved
  analysis stacks with a solved one.
- **`sweep([])` and a non-positive network conductance in
  `worst_case_electrode`** raise `ValueError` instead of a polars error and a
  negative "worst case".

- **`run_fault` no longer enumerates every source-to-fault path in the
  default mode.** `phase_current_mode="auto"` only needs to know which
  sources reach the fault, yet `define_paths` ran the exhaustive DFS on every
  call; a 6×6 grid of 36 buses spent 55–68 s on 1 262 816 paths while the
  solve itself took milliseconds. `Network.sources_reaching(fault_name)`
  answers the question with a breadth-first search, and the enumeration runs
  only for `phase_current_mode="paths"`, the transient state-space solver and
  an explicit `gi.create_paths(network)`. Results are bit-identical on every
  network where the old path was affordable; the 6×6 grid now solves in
  0.09 s. `PathFinder` additionally caps the enumeration at
  `set_pathfinder_max_paths()` (default 100 000) with an error that names
  the bus pair and points at `"auto"`. `analysis/shortcircuit._sources_feeding`
  keeps its old behaviour through the same reachability helper.
- **A frequency an element does not cover is an error, not an open circuit.**
  `_construct_Y_matrices` skipped any bus or branch whose impedance dict
  lacked the frequency being solved, silently — extending
  `network.frequencies` in place and recomputing only the buses left the
  branches out of the 250 Hz bin and reported an EPR of 1000 V where 4.95 V
  was right. `ElectricalNetwork` now checks that every active element
  covers `network.frequencies` before assembling anything.
- **`value_current` with a source on the fault bus.** `I_fault` was read as
  the net injection at the fault bus, which with a source there is
  `I_src,F − ΣI_src` rather than the fault current; the current-based
  reduction factor came out as 0.005 instead of 0.5. It is now
  `Σ scaling·I_src` over the sources that reach the fault.
- **`run_sweep` leaves the network as it found it, in every case.** A point
  naming an unknown bus raised *after* the earlier buses had been
  overwritten, and because the return value of `_apply` was never bound, the
  `finally` block skipped the restore — with `on_error="record"` every later
  point was solved on the corrupted model. Names are validated before the
  first mutation, the snapshot is taken once per bus (`R`, `L`, `C` included,
  and a point overriding both `bus_impedance` and `bus_rho` on one bus can no
  longer save the overwritten table as the original), restore runs in
  reverse order, and the previously active fault keeps its cached result.
- **The FFT transient solver injects only sources that reach the fault**, as
  the stationary solver does; a source on a galvanically separate bus used to
  add 1000 V at that bus and shift every other trace through the fault-bus
  term.
- **The state-space solver no longer reads its operating frequency from
  `frequencies[0]`.** With 0 Hz first in the list the source inductance
  became `L_src = 0` (a factor 680 in the first time step). `solve()` takes
  `f_eval`, defaulting to the smallest frequency above 0 Hz, and refuses a
  reactive `Z_src` at `ω = 0`.
- **Negative `R_self`, `L_self`, `C_self`, bus `L` and `C` are rejected by the
  state-space solver** instead of being silently treated as absent, which
  made a branch with `R_self = −0.5` lossless.
- **`ComplexNumber == None` is `False`**, not a `TypeError`; the class is
  hashable; NumPy scalars (`np.int64`, `np.complex64`, …) work on either side
  of an operator; `repr` is a valid constructor call again.
- **`Network.frequencies` and every other model field validate on
  assignment** (`validate_assignment=True` on `Bus`, `Branch`, `Fault`,
  `Source`, `Network`). `apply_shortcircuit_characteristics` could write
  `kappa = 42` and a shortened `t_k_s` straight past the validators that
  promised to reject them, inflating `i_p` by 21 and `I_adm` by 7.7 — the
  unsafe direction — and left the network unserialisable. A rejected
  assignment is rolled back, because Pydantic writes the value before the
  model-level validators run.
- **`Fault.scalings` values are validated** (finite, non-negative) — `nan`
  and `inf` went through and broke the JSON round-trip of the whole network.
- **The `add_columns` database migration works.** The DDL it rendered for
  the eight NOT-NULL columns with Python-side defaults (`position`, `active`,
  `source_type`) had no `DEFAULT` clause, SQLite refused it, and because
  `start_dbsession` migrates before it binds, the file was unopenable. The
  column DDL is rendered with the declared default.
- **`save_network` no longer rewrites a shared type silently.** Saving
  network B replaced the formula of a `BusType` network A also uses; A was
  then internally inconsistent (stored 1 Ω, formula 999 Ω) and every
  analysis that re-evaluates the formula — `find_max_rho_scaling`,
  `run_sweep` — switched to the wrong value. A changed formula on a type
  other networks reference is refused unless `overwrite_types=True`.
- **`res_buses` handles a missing `ia_freq` entry** (`None` instead of an
  `AttributeError`), and the plot helpers release their figure when the
  drawing step raises (a bad `yscale` used to leak one figure per call).
- **The pandapower importer honours closed bus–bus switches** when
  `ImportDefaults.switch_branch_type` is set, and otherwise warns and lists
  them in the preview together with transformers and impedances, which were
  dropped without a trace before — a station bonded to its neighbour by a
  switch came out isolated at 0 V. Bus voltage levels are matched with
  `math.isclose` instead of exact equality, so rounding noise from a
  CSV/DGS import no longer empties the whole import.
- **`scripts/release.py` runs git in the repository root**, whatever the
  current directory, and refuses to touch the three version files when the
  target tag already exists.
- **Three doctests had gone stale** (`create_fault`, `create_source`, the
  `simulation/outage.py` module example); the suite now runs the doctests
  (`--doctest-modules`) so they cannot rot again.
- **The state-space solver divides the phase current of a ring like the
  stationary solver.** It took the phase factor of each branch from the
  enumerated source-to-fault paths as `sign * parallel_coefficient` (default
  1.0), i.e. the legacy `"paths"` mode, which gives every route of a ring the
  full source current: 338.3 V at the fault of a symmetric four-bus ring in
  steady state against 166.6 V from `run_fault` (+103 %), without a warning.
  The split now comes from the same phase-network solve as
  `phase_current_mode="auto"`, at `f_eval`, with 1 A per source; the complex
  split is folded into the coupling of each branch,
  `R' + jωM' = (R_mut + jωM)·α`, which makes the `f_eval` steady state exact
  for every topology (keeping only `Re α` put a cable/overhead-line ring 4.4 %
  low at the fault). Measured against `run_fault`: 3.6e-7 in the symmetric
  ring, 6.9e-8 in a chain (unchanged), 3.3e-7 in the mixed ring. Against an
  independent reference that integrates shield and phase conductors as
  states: 5.8e-7 of the peak for a homogeneous ring of unequal lengths under
  a fully offset fault current, 0.99 % for the mixed ring, where the solver
  says so (`TRANSIENT_PHASE_SPLIT`). The study no longer rebuilds
  `network.paths` and never touches `network.active_fault`. (PH2)
- **The FFT solver's coupling warning names the right direction.** The
  `TransientModelWarning` for the mutual coupling the FFT solver does not
  evaluate said "expect a lower earth potential rise"; it is higher: 77.6 V
  against 49.2 V in the steady state of a coupled two-bus cable link, exactly
  `1/|1 − Z_m/Z_s|` for one coupled branch, and +44 % to +101 % on the
  post-inception peak of a fully offset fault current in four networks.
  Without the coupling no induced share of the fault current returns through
  the shields, so the FFT answer is conservative at the fault bus and as the
  network maximum (higher in all of 600 random chains and meshes, while 6 % of
  the remote buses came out lower, which the message now says). The warning
  is emitted with code `TRANSIENT_MODEL` and every coupled branch as an
  element, and points at the caller's line. `docs/transient.md` claimed the
  same wrong direction. (PH-L1)
- **The FFT solver no longer needs gigabytes for mid-size networks.** It
  assembled 512 frequency bins as one dense `(512, n, n)` block — 1.3 GB at
  400 buses, 8.2 GB at 1000 — and kept the previous block alive while
  building the next, so the peak was about two blocks. The batch now follows
  the `fft_block_bytes` budget and is released before the next one: a 400-bus
  ring over 1001 bins peaks at 293 MB (tracemalloc, whole solve), a 100-bus
  ring at 89 MB instead of 167 MB with the default and at 10.7 MB with a
  4 MiB budget. The spectra are bit-identical to the old batching, and the
  run time is unchanged (200 buses, interleaved median: 1.23 s old, 1.03 s
  new). (P8)
- **A solved network can be copied and pickled again.** `copy.deepcopy(net)`,
  `net.model_copy(deep=True)` and `pickle.dumps(net)` failed after `run_fault`
  with `TypeError: cannot pickle 'SuperLU' object` -- a regression of the LU
  reuse. The factor cache is dropped in copies (it is rebuilt when needed); the
  copied solver state refers to the copy, so `bus_response` works on it without
  a new solve, with the same numbers as the original and as a network built
  from scratch. (GUI2)
- **Creating a bus or branch is atomic.** A formula that only fails when it is
  evaluated (negative resistance, NaN at one frequency, a complex `R_self`)
  left an element without impedances in the network, and the next `run_fault`
  failed on "carries no impedance" instead of on the formula. The impedances
  are now derived before the element is inserted; with `overwrite=True` the
  previous element stays. (ARC9)
- **`create_fault(active=True)` without a network** raises a `ValueError` that
  says what is missing, instead of `AttributeError` on `None`. (ARC9)
- **A broken shield no longer opens the phase conductor.** For a branch with
  a grounding conductor and an infinite self impedance (`"nan"`, the
  documented broken shield) and no declared phase impedance, the phase-split
  proxy `1/Z_self` was 0. That removed the phase conductor too. On a
  symmetric ring, the branch carried 0 A instead of half the current, and the
  fault EPR was 207.1 V instead of 342.0 V. Because the phase network then
  looked radial, the proxy note was suppressed as well. The branch now falls
  back to the length proxy (520.4 A / 541.3 A, 300.7 V), and `PHASE_PROXY`
  names it. (PH3)
- **Earth group, `I_E` and the reduction factors are no longer decided by
  rounding noise.** Electrode currents of zero in exact arithmetic come out
  of the solver at about 1e-17 of the largest one, at an arbitrary angle,
  and joined an arbitrary group: 786 membership flips in 514 random networks
  between two kernels that otherwise agree to 1e-13. Without an electrode at
  the fault bus, `I_E` flipped sign and `Z_G` moved by a factor of 2.2. A
  fault bus at zero potential reported the quotient of two rounding errors
  as `value` (0.449 = 5.1e-14 V / 1.1e-13 V for a source behind a dead end).
  Currents up to `1e-9·max|I_a|` now join no group. Without a fault-bus
  electrode, the group in phase with the fault-bus EPR feeds. When no current
  is dropped, the split is bit for bit the previous one. (P9, F14)
- **The earth-return split is O(n log n).** It was quadratic: 11.2 s per
  frequency at 20 000 buses, now 9 ms (0.6 / 2.1 / 106 ms at 1 000 /
  4 000 / 100 000). On 2 000 random phasor sets and a 4 000-bus set, the
  result equals that of the previous implementation with `==`. (P3)
- **Carson mutual impedances no longer warn at 0 Hz.** The resolution test of
  the DC limit compared the last step of the approach (10⁻⁷ → 10⁻⁸ Hz) with
  10⁻⁶ of the value plus 10⁻¹² Ω. A real part without a constant term — the
  earth-return resistance π²·10⁻⁴·f of every Carson mutual impedance — moves
  by 90 % of its value per decade however small it is, so every such cable
  longer than 11.3 m warned "converges only slowly" in a network that lists
  0 Hz, although its value there is π²·10⁻¹²·l Ω. A step that shrinks at
  least five-fold per decade now counts as resolved, since at most a quarter
  of it then remains to the limit: anything linear in `f` shrinks it ten-fold,
  `f*log(1/f)` 8.5-fold, while `sqrt(f)` (3.2-fold) and `log(f)` (not at all)
  are still reported, now with the measured step ratio in the message. The
  verdict no longer depends on the branch length, and the value used at
  0 Hz is unchanged. The FFT transient solver was not affected; it evaluates
  self impedances only. (D7)
- **`EARTHING_IMPEDANCE_UNDEFINED` is decided by structure.** `Z_E`
  (`z_earthing`, the grounding impedance) is `None` when no bus connected to
  the fault bus through shields has an electrode. That decision used to be
  left to the sparse solver, which caught only a fault bus standing alone.
  With one or three electrode-less buses behind the fault bus, the earthing
  matrix is singular only up to rounding, and `z_earthing` came out as about
  −4.5e15 or −3.6e15 Ω with no diagnostic. The reverse case was wrong too: a
  voltage source on a bus without an electrode reported `Z_E = None` for a
  fault side earthed at both ends, and the note blamed the fault bus. Now
  only the fault bus's own group is factorised, and the note names that
  group. `bus_response` uses the same rule for its earthing columns, and its
  check that another electrode remains now looks at the studied bus's group
  instead of the whole network. Checked against the closed forms of a series
  chain (Σ Z_s + Z_e) and a parallel pair (Z_F ∥ (Z_s + Z_B)), and against
  the reference solver of the tests, which finds the group by its own search
  and refuses a group without an electrode. (PH4, F4)
- **A group of buses with no path to earth is refused by the solve.**
  `run_fault` refused a network in which no bus is earthed. A group of
  electrode-less buses joined by shields, for example a tower behind an
  overhead line without an earth wire, was solved to rounding noise: 2.18e18 V
  at the fault bus, with no warning. Every group of buses that the nodal
  matrix couples now needs a bus with an electrode. Otherwise `run_fault`
  raises the documented `ValueError` ("Singular admittance matrix … no path
  to reference earth"), naming the group. The check costs 0.5 ms per
  frequency on a 4000-bus ring and 2 ms on a 20 000-bus ring, less than 1 %
  of `run_fault`.
- **A purely inductive phase conductor at 0 Hz no longer makes `run_fault`
  raise `ZeroDivisionError`.** A `phase_impedance_formula` such as
  `j*2*pi*f*L*l` is exactly zero at DC. The 0 Hz scan did not cover phase
  conductors, so a network whose only DC short was one crashed. Phase
  conductors now get the documented DC stand-in `sqrt(eps)·Z_min` with a
  `DCLimitWarning` that names them. `Z_min` remains the smallest impedance
  of the earthing network, so the earthing results of networks that already
  had a DC short are unchanged, bit for bit. Where every parallel route of
  the phase network is an ideal short at DC, the routes split as if all
  conductors had one and the same impedance; declare the DC resistance where
  that split matters.
- **`run_sweep` leaves the network exactly as found, as it always
  promised.** It put the bus and branch parameters back but left the result
  and the assembled system of its *last point* in the network: on a four-bus
  ring, `network.results["F"]` read 52.2 V at the source bus after a sweep —
  the last point's value — instead of the 70.1 V of the restored network,
  and `bus_response` would have read the last point's matrices. Stored
  results and their order, active fault, path set and assembled system are
  now those of the moment the sweep was called, so the sweep's own fault is
  no longer reported by `stale_results()` afterwards. (GUI5)
- **`find_max_rho_scaling` and `find_max_rho_f_scaling` restore the network
  exactly.** They put back the active fault, the stored result and the
  assembled system one by one, but re-inserted the result at the end of
  `network.results`: with results for `F` and `F1` stored, the order became
  `F1, F` and the serialised network changed. (GUI5)
- **The pandapower import honours open line switches.** A ring operated open
  at a line switch (`net.switch` row with `et="l"`, `closed=False`) arrived
  closed: only bus-to-bus switches were evaluated, so the phase-conductor
  network got a mesh that does not exist in operation and the fault current
  divided over both halves of the ring — 643 A of 1000 A took the route
  through the open switch on a four-bus test ring. An open line switch
  interrupts the phase conductor of its line at that end; the cable screen is
  bonded to the station earth independently of the switch and stays connected
  at both ends. `from_pandapower` now imports such a line with its
  `default_branch_type` and `phase_impedance_formula = "nan"` (type
  `<name>_phase_open`): it carries no fault current, and its screen stays in
  the earthing network. It says so with the new `InputWarning`
  `IMPORT_LINE_SWITCH_OPEN` (severity `info`; elements: the branch and the
  switches). `preview_pandapower_import` marks the switch and its line
  `line_switch_open`, a closed line switch `line_switch_closed` and the switch
  of a line that is not imported `line_not_imported`. Switches at transformer
  terminals change nothing (transformers are not imported); an open
  bus-to-bus switch stays no connection. With one cable type on every line
  the EPR does not depend on the switch state — the coupling relief is
  `1 - Z_m/Z_s` however the phase current divides — but the phase and screen
  currents do, and with them the thermal check; in a ring of mixed
  construction the EPR moves as well. The legacy
  `phase_current_mode="paths"` enumerates routes over every active branch and
  does not see an open phase conductor.
- **A fault on the bus of every source that feeds it now says why its reduction factors are empty.** Source and fault put `+I` and `-I` on the same row, so nothing is injected into the earthing network: the EPR and the earth-return current are zero and both reduction factors are `None` by definition. The run was silent about it; it now records the info diagnostic `FAULT_AT_FEEDING_BUS` (elements: the fault and its bus) on the result. `U_E` is 0 V, `Z_E` remains the driving-point impedance.
- **`run_outage_study(auto_parallel_coefficients=...)` warns at its caller.** The deprecated keyword was forwarded to `run_fault`, whose `DeprecationWarning` then pointed at a line inside the package, where Python's default filters hide it. The study resolves the alias itself; the old argument still wins when given.
- **Warning texts name limitations, not internal audit identifiers** (`THEVENIN_COUPLING`).
- **`res_fault` names the bus of the largest EPR the same way on every platform.** With a strict comparison, two buses with the same EPR magnitude -- both ends of a symmetric line -- were told apart by the last bit of the solution, which differs between the BLAS/LAPACK builds of Linux, macOS and Windows. Magnitudes within `1e-9` of the largest now count as a tie, and a tie names the fault bus if it is part of it, otherwise the first tied bus in result order.

### Security

- **The impedance formula guard is a whitelist and normalises Unicode
  (`utils/validations.py`).** It compared raw token strings against an ASCII
  denylist, but CPython NFKC-normalises identifiers when it compiles the
  source `sympy.lambdify` generates: a fullwidth `ｅval` passed the guard and
  reached the builtin `eval` through `create_bus`, i.e. through every JSON and
  database load. Names must now be ASCII and NFKC-stable, only a fixed set of
  SymPy functions may be *called* (free symbols stay unrestricted — a user
  may name a parameter whatever they like, and a bare name can never become
  a call), only `+ - * / ** ( ) ,` are accepted as operators, and a power
  whose exponent is itself a power or a literal above 1000 is refused (the
  `10**10**9` denial of service). Formulas longer than 4096 characters are
  rejected up front. Nothing in the repository's docs, tests or notebooks is
  affected; a formula calling a function outside the list (`factorial`,
  `besselj`, …) now fails with a message that names the allowed set.
- **`NetworkDB.frequencies` is a JSON column, no longer a `PickleType`.**
  Loading a database ran `pickle.loads` on the stored blob before any
  Pydantic validator saw a field, so a `.db` file from another hand was
  code execution — the very thing the formula guard exists to prevent. Files
  written before this release are converted by `gi.migrate_database(...)`
  (`start_dbsession` does it automatically) through a restrictive unpickler
  that resolves nothing but `builtins.list/float/int` and aborts before the
  first write when the blob names anything else.
- **pillow floor 13.0.0, without an upper bound (`pyproject.toml`).**
  `pillow = "^11.3.0"` meant `<12`, while every fix lies at 12.1.1 or later.
  pip-audit lists 73 advisories for 11.3.0 and still 39 for 12.3.0; 13.0.0
  is the first release without one. groundinsight never imports PIL —
  matplotlib does, and asks for `pillow>=8` — so the declaration is a pure
  security floor, and it carries no upper bound: the cap is what kept the
  fixes out of reach of everyone installing groundinsight (SEC2).
- **Refreshed lock with the open Dependabot updates (#5, #6).** The previous
  lock carried 171 known advisories in 16 packages (pillow 73, mistune 30,
  tornado 28, urllib3 7, …); the new one has none. numpy 2.1.3 → 2.4.6
  (pandapower caps it below 2.5), scipy 1.17.1 → 1.18.1, pydantic 2.13.4 →
  2.14.3, polars 1.16.0 → 1.44.2, sqlalchemy 2.0.36 → 2.1.8, matplotlib
  3.10.9 → 3.11.2, pandapower 3.1.2 → 3.5.6, pytest 8.3.4 → 9.2.0,
  mkdocstrings 0.26.2 → 1.0.8. Installed from the lock, the suite passes on
  3.12, 3.13 and 3.14 (REL2, SEC2). tornado 6.6 → 6.6.1 (development and
  documentation groups only) for CVE-2026-126347, published after the
  refresh and the first finding of the new audit job.
- **Dependency audit in CI (`.github/workflows/audit.yml`).** On pushes and
  pull requests to `main`, weekly and on demand,
  `scripts/audit_dependencies.py` checks every version pinned in
  `poetry.lock` — all groups, extras and platforms — with pip-audit, and any
  known advisory fails the job. The ignore list
  `.github/pip-audit-ignore.txt` is empty; an entry needs a reason and an
  end date, and an expired entry fails the audit (SEC2).
- **Every GitHub Action is pinned to a commit SHA** with its release as a
  comment, including `pypa/gh-action-pypi-publish`, which ran from the
  moving branch `release/v1` inside the job that holds the PyPI OIDC token.
  Dependabot updates SHA and comment together (SEC3).
- **The workflow token is read-only by default.** Every workflow declares
  `permissions: contents: read`; only the PyPI publish (`id-token: write`),
  the GitHub release and the docs deploy (`contents: write`) ask for more,
  each with a comment saying why. Checkouts in jobs that never push no
  longer leave the token in `.git/config`. zizmor: 50 findings (28 high,
  7 medium) → 1 informational (SEC4).
- **bandit B608 in `database/migration.py` triaged and annotated.** The four
  f-string SQL statements interpolate only module constants, caller literals
  and columns of the target schema the ORM just created; names read from the
  file being migrated are only used in membership tests. Each site carries
  `# nosec B608` with that reason, and a test migrates a file with a hostile
  column and table name while recording every statement the module sends
  (SEC6).
- **Formula strings cannot make SymPy burn CPU any more.** SymPy evaluates
  arithmetic on numbers exactly while it parses, and the guard only capped the
  *literal* exponent: `<4080 digits>**999` cost 1.9 s per formula and a JSON
  with 20 such bus types 17.9 s to load; `9**(99999*99999)` and
  `floor(exp(10**12))` never returned, `(0*f + 9)**(f - f + 4000000)` cancelled
  its symbols (2.2 s), `Max` with 120 symbolic arguments took 6.6 s. The guard
  now bounds, before SymPy runs, the digits of number literals, every
  exponent (by the value it can reach), the size of every exact intermediate
  result, `floor`/`ceiling` and `exp`-like arguments, and the number of terms,
  calls and call arguments; each message names its limit. Measured: every case
  above is rejected in under 4 ms; the most expensive admitted formula (eight
  `Max` of three symbolic arguments) costs about 50 ms with cold caches.
  (SEC1)
- **The formula guard fails closed.** A string Python's tokenizer cannot split
  was handed on to SymPy unchecked; it is now rejected by the guard ("could
  not be tokenized"), and so is a string that tokenizes but is no expression.
  The string is parsed inside parentheses, which accepts exactly the leading
  blanks and line breaks SymPy accepts. (SEC5)

### Docs

- `find_max_rho_f_scaling` states the monotonicity assumption and that it is
  proven at a single bus and unproven in the coupled multi-bus case.
- `resolve_fault_sc_characteristics` states exactly what it averages —
  `kappa` over the sources carrying 60909 data, `i_k_a` over all of them — and
  its warning names the share of the current the data does not cover.
- `kappa_from_r_to_x` documents its actual range, `[1.02, 2]`.
- `CutAnalysis.identity_residual` says what it can and cannot show.

- `Source.values` and `ElectricalNetwork._calculate_rms` state the
  convention: phasors are RMS amplitudes, the total RMS over all frequency
  components is `√Σ|X(f)|²` with the 0 Hz term entering as `|X_dc|`.
- `compute_grounding_impedance`, `CLAUDE.md`, `docs/concepts.md` and
  `docs/api/electrical_network.md` say `Z_G = Z_E = U_E / I_E` and name the
  pre-0.6.0 expression as such.
- `docs/transient.md` no longer claims the FFT solver injects mutual
  currents; the limitations list the Nyquist bin, the non-causal kernel of a
  frequency-independent reactance and the sign convention of the transient
  EPR. `docs/api/pathfinder.md` and `docs/concepts.md` state the real cost of
  the path enumeration. The transient example notebook runs again
  (`mv_ring_transient.ipynb`, cell 10), the README no longer recommends the
  deprecated `auto_parallel_coefficients`, and the notebooks import the
  model classes from `gi.*`.
- The installation page names pillow among the runtime dependencies (DOC5).
- **`docs/transient.md` describes the state-space coupling the code
  implements.** The "Mutual coupling" section derived the phase factor from
  "the network's path topology — same algorithm as the FFT solver's mutual
  Norton injection", a coupling the FFT solver does not have; it now states
  the auto split at `f_eval`, the fold of a complex split and the
  `TRANSIENT_PHASE_SPLIT` warning. The API page documents
  `fft_block_bytes`, including that a very small budget costs time on
  mid-size networks (150 buses: 0.7 s at the default, 4.5 s at 1 MiB).
  (PH15, P8)
- **Project files and the database object are documented.** The I/O page
  describes the project-file format, its guarantees and the schema-version
  table; the Database page the object, threading, the module-level helpers
  and a migration table for the deprecated globals; the plotting page the
  lazy import. (GUI1, ARC2, GUI8)
- **"Editing a network and stale results"** in the core-models API page:
  re-derivation on assignment, `update_*`/`remove_*`, read-only types, and what
  makes a result stale. `BusType`/`BranchType` document their formula symbols
  and that they are read-only; `core_models` and `utils/validations` have
  module docstrings explaining the invariants and the resource limits.
  (GUI3, USE2, SEC1)
- **`docs/concepts.md` defines `U_E`, `Z_E`, `I_E` and `r` at the fault bus.**
  The section on the EN 50522 reduction factor and the grounding-impedance
  section are rewritten, and `docs/examples/fault_decomposition.ipynb`
  prints the new quantities next to the group mean. (PH4)
- **A missing `scalings` key means 1.0.** The DC section said 0 ("a fault
  that does not scale 0 Hz contributes nothing at DC"); a fault without a
  0 Hz key in fact gives |u_F(0 Hz)| = 33.47 V. (PH6, USE4)
- **The driving point of `bus_response` is monotone only for an electrode
  within 90° of the network admittance.** Along `Y_B = t·e^{jφ}`, `|Z_dp|`
  falls for every `t` if and only if `cos(φ − arg(1/Z_net)) ≥ 0`, which a
  resistive electrode always meets. The passive worst case
  `|Z_net|/cos(arg Z_net)` is 0.08 % above `|Z_net|` on a nearly resistive
  site and 57 % above it at the far end of a four-bus cable chain; the
  documentation called it "very little". (PH13)
- **How-to "Bus and branch types from data sheets".** The documentation only
  showed the illustrative formula `(0.25 + j*f*0.012)*l` and did not say how a
  cable or electrode becomes a `BranchType` or `BusType`. The new page derives
  the screen–earth loop `Z_s`, the coupling `Z_m` (Carson with
  `D_E = 658·√(ρ/f)`), `r = |1 − Z_m/Z_s| = R_s'/|Z_s'|` and the quantity
  `phase_impedance_formula` has to carry, `Z_red = Z_pp − Z_m²/Z_s`. Worked
  example NA2XS(F)2Y 1×300 RM/25 12/20 kV (Prysmian data sheet, EN 60228) at
  100 Ω·m, computed three ways in `docs/snippets/types_from_datasheets.py`:
  closed form, Pollaczek's integral, a one-branch `run_fault` — r = 0.703286 /
  0.703244 / 0.703286 at 50 Hz; the closed form stays within 1.5·10⁻⁴ of the
  integral in r over 16.7 Hz … 2.5 kHz and 10 … 10 000 Ω·m. Also the
  three-phase system in trefoil (r = 0.342 at 50 Hz; the screen of the faulted
  core carries 35.9 % of the bundle current, which sets the thermal
  cross-section), the flat formation, an overhead line with earth wire,
  electrode formulas and what the evaluator returns at 0 Hz. Values that no
  data sheet gives are named as estimates. (D7, PH5)
- **How-to "Compare results with EN 50522 limits".** Which result is which
  symbol (`3I_0` → `i_fault`, `r` → `value_current`, not `value`; `I_E`,
  `Z_E`, `U_E` as defined in this release), the procedure of EN 50522:2022 by
  clause without permissible values, EPR as the upper bound of the touch
  voltage, and harmonics and DC as total RMS against the 50 Hz curve —
  conservative for the body current by the frequency factors of IEC 60479-2,
  not shown for the touch voltage because the impedance of the skin falls with
  frequency (DIN IEC/TS 60479-1:2007-05, 4.2). Worked example in
  `docs/snippets/en50522_check.py`. (D5, D6, DOC8, PH4)
- **Reference pages "Formula syntax", "Conventions and units", "Glossary and
  symbols".** The formula symbols per type, the 28 callable functions, the
  limits of the formula guard and why it exists, with the messages of 13
  refused formulas; units, RMS phasors against peak waveform amplitudes, the
  sign frame (earth-side phasors are the negatives of the physical ones, shield
  and phase currents are physical — shown on a two-bus example), source
  coverage and the `scalings` default; `Z_B` for the bus electrode and `Z_E`
  only for the earthing impedance. (DOC6, DOC7, PH8, USE2, SEC1)
- **Explanation pages "Standards and scope" and "Verification and
  validation".** What the package implements of EN 50522:2022, IEC 61936-1,
  IEC 60909-0, IEC 60949 and IEC 60479, and what it does not; the verification
  evidence, with the reference-case table generated at build time from
  `REFERENCE_CASES`, and plainly: not yet validated against field measurements
  or other programs. (D8, DOC7)
- **Liability note** on the home page, the EN 50522 how-to and the standards
  page. (D10)
- The data-sheet how-to, the formula syntax reference, the concepts chapter
  and the transient chapter state both rules at 0 Hz; the how-to no longer
  documents the Carson warning as expected. (D7)
- **`docs/concepts.md` covers both rules.** The grounding-impedance section
  states when `Z_E` is `None` and how `z_fault_ideal` is used. The 0 Hz
  section covers phase conductors.
- **New page "Service functions"** (`docs/api/service.md`): which function
  answers which question, `solve` next to `run_fault`, the full
  `check_network` code table (kept in sync with `CHECK_CODES` by a test), the
  progress and cancellation protocol, the table of canonical names, and the
  API reference of `service`, `checks`, `progress`, `diagnostics` and
  `utils.compat`. (ARC1, GUI9, GUI5, USE8)
- **I/O page: "Networks as tables"** — the schema with its required columns
  (kept in sync with `TABLE_SCHEMAS` by a test), a CSV example, the error
  semantics and the Excel route. (USE6)
- README, concepts, quickstart, the transient guide, the API pages and the
  example notebooks use the canonical keywords. (USE8)
- **Result tables page: "Key figures of a fault"** — the columns of
  `res_fault` with type and meaning (kept in sync with `RES_FAULT_SCHEMA` by
  a test), the null rules and an example. (USE1, GUI6)
- **Service page: "Diagnostic codes"** — every code the package raises, with
  its category and the function that raises it (kept complete by a test),
  how to collect the records around any call, and the route into logging.
  (GUI4)
- **The database stores the results of a network.** The Database page and the
  docstrings of `Database.save_network`/`load_network` said that results are
  not stored; they are, as a JSON column of the network row (since pass 9). A
  test pins the round trip (dump equality and a fresh solve, EPR rel. 1e-12).
  (ARC2)
- **The pathfinder page describes the settings and memory per network**, with
  a migration table for the deprecated switches; the Service page drops the
  warning about shared path caches. (ARC2)
- **"Internal API" is defined in the API reference index.** Functions and
  methods that modules of the package share carry no underscore and say
  "Internal API" in their docstring; they are not exported and can change in
  any release. (ARC5)
- **Eleven how-to guides, each with a runnable script and its stated
  output.** Multi-frequency input, sweeps, outages, the inverse searches, the
  pandapower importers, the thermal checks, transients, persistence,
  performance, diagnostics and the service layer were covered by fragments in
  the quickstart and prose on the API pages, mostly without an example that
  runs or a result to compare with. The new pages under `docs/howto/` —
  harmonics, sweeps, outage, inverse-rho, pandapower, thermal, transient,
  persistence, performance, diagnostics, service-layer — include a script from
  `docs/snippets/` by section, state what it prints and explain every
  diagnostic code it shows. Among the contents: what a missing scaling and a
  scaling of 0.0 mean (F7), which sources reach a frequency (F8), the 0 Hz
  rules and the stand-in for an ideal bond; that the searches and sweeps scale
  the bus resistivity only (PH11); the minimum pandapower data of an
  earth-fault short-circuit case; that `derive_phase_impedance` gives
  R₁ + jX₁ where the phase network wants `Z_red` — exact only for routes of
  equal construction; that pandapower line switches are not evaluated, so a
  ring operated open at a line switch is imported closed (with the
  workaround); the measured numbers of the sparse kernel and of the study
  sessions; the exit codes of `groundinsight run|check`. Every number is
  recomputed a second way in the test suite — closed forms of a two-bus line,
  a hand-merged DC chain, the independent reference solver, IEC 60909/60949 by
  hand, the corner-to-corner path counts of grid graphs (2, 12, 184, 8512).
  (DOC5, DOC6, DOC8, DOC10, DOC12, F7, F8, PH11)
- **Reference "Result tables" and "Warnings and diagnostics".** Fifteen
  result frames with column, dtype, unit and meaning — the names and dtypes
  are generated at build time from the schema constants (`RES_FAULT_SCHEMA`
  and the others) or from a probe solve, so they cannot drift. Both reduction
  factors are named everywhere (`r_epr`/`reduction_factor` is the EPR ratio,
  `r_current`/`reduction_factor_current` the `r` of EN 50522), and
  `frequency_Hz` is a number with a null RMS row everywhere except in the
  outage comparison frames, where it is text with `"RMS"`. All 63 diagnostic
  codes with category, severity, elements, trigger and remedy; a test holds
  the page to the codes in `src/` in both directions. (DOC6, DOC8, DOC10,
  DOC12, GUI4)
- **Every public name is on an API page.** 12 of the 104 names of
  `groundinsight.__all__` and 2 of the 64 of `groundinsight.api` were rendered
  nowhere — among them `migrate_database`, `needs_migration`,
  `set_log_level`, `show_versions`, three warning classes and the thermal
  catalogues. A new page "Top-level package" lists each name with the page
  that documents it; the API overview links every API page. (DOC4)
- **Seven false statements on the API pages corrected.** The electrode
  currents of all buses sum to zero (not to r·I_F); the branch current is
  counted positive from `from_bus` to `to_bus`; the electrical-network page
  names both reduction factors and calls the bus electrode `Z_B`, keeping
  `Z_E` for the earthing impedance of EN 50522; the reference-case table is
  generated at build time; the importer example is the connected 20 kV level
  of `example_simple()` with the bond switch as a branch (4 buses, 4
  branches); the short-circuit example is a runnable script with the minimum
  pandapower data; the voltage-level comparison is `math.isclose(...,
  rel_tol=1e-9)`, as implemented, and the skip-reason table lists all twelve
  reasons. Also: `create_paths` and `auto_parallel_coefficients` are no longer
  taught as steps (DOC3); the EPR limit of the rho searches is not a
  touch-voltage limit (DOC8); the steel default is 300 °C since 0.5.0, not
  400 °C; the search status `"non_monotone"` is documented; a waveform
  amplitude is a peak value, √2·1000 A for 1000 A RMS; the outage comparison
  frames carry `frequency_Hz` as text and the averaging example leaves the RMS
  rows out (DOC10); no reference to an ADR outside this repository (DOC9).
  (DOC3, DOC7, DOC8, DOC9, DOC10)
- **EN 50522 how-to reads the key figures from `res_fault`.** The symbol
  table names the column for each quantity (`I_F_A` = 3I₀, `r_current` = r,
  `I_E_A`, `Z_E_Ohm`, `U_E_V`) and the worked example reads all five in one
  call, recomputed in the tests with the independent reference solver.
- **The documentation follows the Diátaxis structure: Getting started, How-to
  guides, Understanding the model, Examples, Reference, Project.** The flat
  navigation mixed tutorials, explanations and the API, and the audit log made
  up a fifth of the search index; it now sits under Project and out of the
  search, like the changelog. `mkdocs build --strict` validates links and
  anchors (`validation`: omitted files, unrecognised links, anchors). (D1,
  DOC12, DOC9)
- **The Concepts page is split into six explanation pages, and its old address
  still works.** `explanation/theory.md` (model, assumptions and their limits:
  one-way coupling exact if and only if `k = Z_m/Z_s` is constant per mesh,
  one phase conductor, inverse rho scales only bus rho, the local source in
  the current-based reduction factor, the sign frame), `formulas.md`,
  `phase-currents.md` (`phase_impedance_formula` = `Z_red = Z_pp − Z_m²/Z_s`,
  the proxy, the legacy `"paths"` mode, which gives `(1 − 2k)·I` in a
  two-route ring instead of `(1 − k)·I`), `reduction-factors.md` (EPR ratio
  against the EN 50522 `r`, `U_E`/`Z_E`/`I_E` with the chain example: on a
  64-section run the group mean lies 43 % and 44.5 % below the fault-bus EPR
  and the driving-point impedance), `decomposition.md` and `dc.md`. The
  plugin `mkdocs-redirects` (pinned to 1.2.2; 1.2.3 adds a second
  documentation tool as a dependency only for a banner) forwards
  `concepts.md`, `quickstart.md` and `installation.md`; every former section
  anchor lands on its new place. Every number on the new pages is checked a
  second way in the test suite. (D1, PH5, PH8, PH11, PH12, PH14)
- **Getting started: installation with a self-test, and two tutorials whose
  numbers the reader can compute by hand.** *Your first fault calculation*
  (two stations, a 5 km cable, 1000 A at 50 Hz: `U_E` = 275.43 V,
  `Z_E` = 0.8440 Ω, `r` = 0.274064, EPR ratio 0.384615) and *From a line to a
  ring* (the split, the phase impedance, the legacy mode 2.6 times too high,
  a harmonic) — each number from the code included on the page and from the
  closed forms, both checked by the test suite against an independent
  nodal solve. (DOC5)
- **The example notebooks are executed when the site is built.** They are
  stored without outputs, and a cell that raises stops the build: a stored
  output had shown a reduction factor of 0.904 next to code that gives 0.310.
  The six notebooks were corrected where narrative and code disagreed and use
  site links; five notebooks join them — thermal limits, direct current,
  phase currents in meshes (against a fully coupled multi-conductor solve),
  the electrode at the fault location (cuts, a rho-f catalogue) and the
  location response bracket — each checking its numbers a second way. Strict
  build with all eleven executed: about a minute, 23 s from the cache.
  (D2, D3, DOC1, DOC2, DOC9, DOC14)
- **Project pages: changelog, contributing, citation, license.** The new
  `CONTRIBUTING.md` states the conventions a pull request is reviewed against
  (module header, NumPy docstrings, typing style, logging, error classes,
  diagnostics through `groundinsight.diagnostics.emit`, internal API, tests
  first with two independent methods, changelog categories with **Breaking**,
  deprecation over two releases and six months, calendar versioning, lint
  instead of reformat). The citation page writes BibTeX and APA from
  `CITATION.cff` at build time; the license page carries the scope note. (D1,
  D10)
- **README rewritten**: a quickstart that shows its output (checked by a
  test), the current features with the measured numbers of the sparse kernel,
  the model overview with the definitions of `U_E`, `Z_E`, `I_E` and both
  reduction factors, links to the new structure and the scope note. The
  advice to run a formatter over the code base is gone. (DOC5, D10)
- `transient.md` and the DC page describe the current behaviour without
  release history; the history stays in this changelog. (D4)
- **Import from pandapower:** the switch handling replaces the limitation and
  its workaround; the example compares the import with the same net with
  every switch closed. The I/O page lists the reasons `line_switch_open`,
  `line_switch_closed` and `line_not_imported`; the warnings reference and the
  service page list `IMPORT_LINE_SWITCH_OPEN` and the element kind `switch`.
- `find_max_rho_scaling` and `find_max_rho_f_scaling` no longer ask for
  "consistent paths": the default phase-current mode needs none, and the
  legacy `"paths"` mode enumerates its own. (DOC3)
- **Every object of `groundinsight.__all__` has an example that runs, every
  public model field is documented, and every module says why it exists.**
  The API pages are generated from the docstrings, and numpydoc found 88
  places where they lacked what the NumPy convention requires: properties
  without `Returns`, methods without docstrings, pydantic fields that
  appeared nowhere. All 99
  public objects have an `Examples` section run by the doctests (`+SKIP`
  only where a file, a plot or the pandapower extra is needed), every field
  of a public model is listed under `Attributes`, and every Python file of
  the package, the tests, the scripts, the GUI and the how-to scripts starts
  with its path and a docstring. numpydoc findings: 88 → 0. (STD1, STD2)
- **Docstrings and comments state the contract and its reason, not the
  history.** "Until audit pass 19 …", "used to …", "since decision F4 …"
  next to the code aged and had to be subtracted to find what holds now:
  167 comment and docstring blocks in 41 files say what holds and why, a
  former behaviour that motivates a rule became its reason in the
  conditional. History markers in the shipped code: 115 → 0, kept there by
  a test. The transient module describes both solvers instead of announcing
  the state-space solver for "the next release". (D4)
- **The legacy `"paths"` mode on a ring is stated exactly.** `run_fault` and
  the `PARALLEL_COEFFICIENT_DEFAULT` warning said a symmetric ring collapses
  to EPR = 0 at the default coefficient. The coupled injections of a
  two-route ring add up to `(1 − 2k)·I` instead of `(1 − k)·I`; the EPR
  is 0 only for `k = 0.5` and, for the cable of the tutorials
  (`|1 − 2k| = 1`), as if the shields did not couple. The warning no longer
  claims `Z_G = None` either — `Z_E` does not depend on the mode.
  `compute_grounding_impedance` cites the explanation page and its value:
  the group quotient lies 44.5 % below `Z_E`.
- **CONTRIBUTING.md gives the lint commands, the rule for `# noqa` and the
  warning policy of the test suite.** (STD8)

### Internal

- Performance, core: `solve_network` keeps the per-frequency `splu`
  factorisation and `compute_reduction_factors` reuses it instead of a dense
  `np.linalg.solve` of the same matrix; `is_short_circuit`,
  `_is_open_circuit` and `check_passive_impedance` are array/`math` based
  (12–31× on the checks); `validate_impedance_formula_value` is memoised
  behind the guard (`model_validate_json` of a 120-bus network 246 ms → 5 ms).
  `run_fault` on a 200-bus chain × 50 frequencies: 1.10 s → 0.71 s.
- Performance, transient: the FFT path evaluates impedances as arrays,
  assembles `Y` as a stacked `(K, n, n)` array solved in blocks of 512 bins
  and builds `ResultTransient.to_polars()` column-wise — 9.3 s → 0.3 s on
  25 buses × 20 000 samples, results identical to 1e-13.
- `tests/test_audit_pass18_*.py` — twenty files, 394 tests, one per
  finding of the 2026-09-08 review; each fails without its change.

- `analysis/_guards.py` holds the shared completeness guard, previously
  private to `thermal.py`. Its lookup set is built once; it was quadratic
  (398 ms at n = 4000).
- Performance: `analyze_cuts` reuses the assembled `Y` (26.2 ms → 9.5 ms at
  150 buses × 9 f), `bus_response` solves three right-hand sides against one
  factorisation instead of two against two, `BusResponse.extremes()` is linear
  in the frequency count (90.7 ms → 22.9 ms at 9 f), and
  `find_max_rho_f_scaling` drops its closing re-evaluation
  (`(iter + 3)·N` → `(iter + 2)·N` `run_fault` calls).

- **`scripts/generate_graphify_report.py` removed, replaced by
  `scripts/refresh_graphify.sh`.** The Python script existed only because
  `graphify` 0.7.x stopped emitting `graphify-out/GRAPH_REPORT.md` while the
  `CLAUDE.md` hook still pointed at it. Verified against `graphifyy` 0.9.53:
  the report is written again — but by `cluster-only`, never by `extract`, in
  **either** variant. `extract` writes `graph.json` and leaves the communities
  as `Community N` placeholders; skipping the second pass leaves a stale
  report sitting next to a fresh graph without anything failing, which is the
  same silent drift the removed workaround was papering over. The shell script
  runs both passes in order, pins the DeepSeek backend to `deepseek-v4-flash` with an explicit
  `--model` rather than relying on the backend default, prompts for
  `DEEPSEEK_API_KEY` rather than storing it, and falls back to a local
  AST-only run when none is given. It also checks up front that graphify's
  environment has the `openai` package — DeepSeek has no extra of its own and
  is reached through the OpenAI-compatible client, so without it the AST pass
  completes and *then* every semantic chunk fails. Development tooling only —
  `graphify-out/` is gitignored and the package does not depend on any of it.
- **Dependabot** for GitHub Actions and Python dependencies
  (`.github/dependabot.yml`), monthly, grouped into one pull request per
  ecosystem. Added because the Node 20 runner deprecation reached the release
  workflow unnoticed: `v0.5.0` built with actions GitHub was already forcing
  onto Node 24, and the warning only surfaced in a release log. Grouping is
  deliberate — a single-maintainer repository reads a dozen separate bump PRs
  as noise, which defeats the purpose.
- **Audit pass 18 — full review of the 0.6.0 code base, documentation and
  project setup (2026-09-08).** The review itself changed nothing; the
  patch series that followed it is what the *Security*, *Fixed*,
  *Changed*, *Added* and *Docs* entries above record. The complete
  record — reproduction scripts, measurements, the proposed order of work
  and the GUI concept it was commissioned with — is kept with the
  maintainer's working notes outside this repository. The
  suite was green throughout (992 passed, `mkdocs build --strict` clean),
  and every finding listed here was reproduced twice — once by the reviewer
  who raised it and once independently — so the list is short on
  speculation. What the pass confirmed as *correct* is worth stating first:
  the coupling model and both reduction factors, the Thévenin ⇄ Norton
  equivalence in both solvers, the Sherman–Morrison/Möbius form
  (1.4e-14 at every bus), the ring current split, `iec60909_m` against
  numerical integration (1e-15), `iec60949_k`, and all four closed forms
  in `analysis/reference.py` re-derived by hand. The findings sit one layer
  above the core and at the edges.
  - *Two ways to execute code by loading foreign data.* The formula guard
    in `utils/validations.py` compares raw token strings against an ASCII
    denylist, but CPython NFKC-normalises identifiers when it compiles the
    source that `sympy.lambdify` generates — a fullwidth `ｅval` passes
    the guard and reaches the builtin `eval` (verified through
    `create_bus`). And `NetworkDB.frequencies` is a `PickleType`: a
    `.db` file from another hand runs `pickle.loads` before Pydantic sees
    a single field. Both contradict what `assert_safe_formula` promises.
  - *`run_fault` enumerates every simple source→fault path in every
    mode.* The default `phase_current_mode="auto"` only needs
    reachability, yet `define_paths` runs the full DFS: a 6×6 grid of 36
    buses takes 54–68 s for 1.26 million paths while the solve itself is
    milliseconds. `docs/concepts.md` and `docs/api/pathfinder.md` state
    the opposite scaling.
  - *The transient FFT solver ignores mutual coupling* (17 % on the
    verification case, no warning) while `docs/transient.md` says it
    injects mutual currents like the stationary solver; it also injects
    sources that have no path to the fault, and the state-space solver
    reads its evaluation frequency from `frequencies[0]`, so a leading
    0 Hz silently drops the source inductance.
  - *`run_sweep` does not restore the network after a point fails in
    `_apply`* (the return value is never bound, so `finally` skips the
    restore) and the following points are solved on the corrupted model;
    three smaller restore gaps (`R/L/C`, impedance-plus-rho on one bus,
    the previous fault's cached result) sit next to it.
  - *The 0.6.0 analysis layer against its own core:* `bus_response`
    passes `r_epr` through as invariant although it is only invariant at
    the fault bus, and computes `Z_G_Ohm` with the `u/(r·I)` expression
    that 0.6.0 replaced; the inverse-rho searches leave a stale
    `network.electrical_network` behind from which `bus_response` then
    reads a *negative* driving-point impedance; the bisection assumes a
    monotonicity that a rho-only sweep with a fixed reactive part does
    not have; `analyze_cuts` assembles its own `Y` and therefore treats a
    0 Hz short circuit as an open end and omits the Thévenin loop
    admittance, while its `identity_residual` is structurally zero and
    cannot show either.
  - *Persistence and models:* the `add_columns` migration cannot add the
    eight NOT-NULL columns with Python-side defaults it exists for and
    leaves the file unopenable; `save_network` merges bus/branch types
    globally and leaves the other network inconsistent; no model sets
    `validate_assignment`, so `apply_shortcircuit_characteristics` can
    write `kappa = 42` past the validator that promises to reject it.
  - *Documentation:* `docs/examples/mv_ring_transient.ipynb` does not run
    (`KeyError: 'F1'`, cell 10) while its stored output shows a result;
    the README still recommends the deprecated
    `auto_parallel_coefficients=True`; `concepts.md` claims an RMS row in
    `res_all_impedances` that does not exist; the migration API is absent
    from the site; and the four chapters an engineer without Python
    routine needs most — assumptions and limits of the stationary model,
    where the impedance formulas come from, how to read the result
    columns and carry a verification through to an EN 50522 limit, and a
    glossary — do not exist yet.
  - *Runtime, without touching the architecture:* reuse the `splu`
    factorisation in `compute_reduction_factors` instead of a dense
    re-factorisation (13× on the linear-algebra share), vectorise the
    scalar passivity/short-circuit checks (three hot loops at once), an
    `lru_cache` on `validate_impedance_formula_value` (8.4× on
    `model_validate_json`), and a batched `(K, n, n)` assembly in the FFT
    solver (≈10× end to end).
  The open items are listed under **Roadmap → From the 2026-09-08
  review**. Fixes follow the house rule: a test that is red without the
  change, in `tests/test_audit_pass18_*.py`, with the measurement protocol
  in `docs/audit-log.md`.
- **Audit pass 19 — review of the `audit-pass-18` state together with the
  prepared pass-18 series (2026-11-07).** Review only; nothing below is fixed
  yet. The pass looked at what is still open *after* patches 0006–0024 —
  which still apply cleanly on `audit-pass-18` and keep the suite green
  (1413 passed; 1163 without them) — so that the pass-18 findings are not
  found a second time. Five independent tracks (numerics and performance,
  physics with an independently written reference solver, security,
  documentation and code standards, a GUI prototype) plus architecture,
  usability and versioning; every physical or numerical statement checked by
  two independent methods. Confirmed as *correct* first: the stationary core
  matches a branch-current MNA reference to ≤ 3·10⁻¹⁴ on 17 structural cases
  and 60 random networks, KCL, reciprocity and the power balance hold to
  10⁻¹⁵, `bus_response` matches re-solves to 10⁻¹⁴, `iec60909_m` matches
  numerical integration to six digits, and the pass-18 formula guard and
  pickle fixes hold against 19 bypass vectors and a hostile `.db`. The
  suite also passes unchanged on Python 3.12.
  - *Model, not numerics.* A Thévenin source couples with `E/Z_src` instead
    of the loop current it actually drives (fault EPR 6–38 % low against a
    fully coupled multi-conductor model, unconservative, no warning); the
    state-space transient still splits the phase current per enumerated path
    (a symmetric ring settles at +103 % of the stationary `"auto"` result);
    a broken shield (`"nan"`) without `phase_impedance_formula` also opens
    the phase conductor through the proxy and silences the cycle warning
    (−39 % EPR); and in the textbook case of the standard — a long uniform
    cable feeder, remote source — `u_earthing` and `z_earthing` come out
    43–45 % below the fault-bus EPR and the driving-point impedance that the
    ladder closed form reproduces to six digits. The one-way coupling of the
    `"auto"` phase solve is exact iff `Z_m/Z_s` is constant around every
    mesh; `phase_impedance_formula` has to describe the screened loop
    impedance `Z_pp − Z_m²/Z_s`, which the documentation does not say.
  - *Regressions and silent misuse.* Since the `splu` reuse (K3) a solved
    network can no longer be deep-copied or pickled (`SuperLU` in the cached
    factorisation); assigning `specific_earth_resistance` or `length` is
    validated but leaves the stored impedance stale; a source with no value
    at any solved frequency solves to 0 V everywhere without a word; a failed
    `create_bus`/`create_branch` leaves a half-built element in the network;
    a missing `scalings` key still means a factor of 1.0 while
    `docs/concepts.md` says it contributes nothing.
  - *Scale.* The phase network is solved dense per source and frequency and
    the admittance matrix is assembled dense per frequency, all of them kept:
    a 4000-bus ring over seven frequencies takes 28 s and 2.3 GB, a 4000-bus
    radial feeder with three sources 143 s — `splu` itself accounts for
    19 ms of it. A sparse prototype solves the same cases in 1.0 s and 1.15 s
    with 93 MB, agreeing on 606 networks to ≤ 2.6·10⁻¹², while the
    documentation promises thousands of buses. `split_earth_currents` is
    quadratic, and the earth-group partition behind `I_E` and `Z_G` is
    decided by rounding noise in nameable cases (buses without physical earth
    current, a fault bus without electrode): `Z_G` changes by a factor of
    2.2 between two solvers that agree to 10⁻¹⁵ everywhere else.
  - *Security and supply chain.* The guard caps the exponent but not the
    size of the base (`<4080 digits>**999` costs 1.9 s of `sympify` per
    formula, 17.9 s for a 20-type JSON); every fixed Pillow release lies
    outside `pillow = "^11.3.0"`; third-party actions are pinned by tag, the
    publish action by a moving branch inside the `id-token: write` job.
  - *Documentation.* The site publishes stored notebook outputs, and all six
    curated notebooks are stale — `mv_ring` shows `r = 0.904` against 0.310
    today; the tutorials still teach `create_paths` as a mandatory step; 24
    of 95 public symbols have no API page; seven factual statements on API
    pages are wrong; there is no route from installation to a first verified
    number.
  - *For a graphical interface* the library lacks a stable project file
    (UTF-8, atomic write, schema version), copyable networks, edit
    invariants, structured diagnostics with element references, progress
    and cancellation hooks and a key-figure accessor at the fault.
  The planned work is listed under **Roadmap → From the 2026-11-07 review**.
  The house rule stands: a test that is red without the change, in
  `tests/test_audit_pass19_*.py`.

---
- **CI on macOS and Windows.** The test matrix runs 3.12/3.13/3.14 on Linux
  and the two ends, 3.12 and 3.14, on macOS and Windows — seven jobs — with
  bash as the job shell, `MPLBACKEND=Agg`, no restored virtualenv on Windows
  and a single coverage upload. Four test sites read or wrote text with the
  platform's default encoding (cp1252 on Windows) and now say UTF-8; an AST
  scan over `tests/` keeps it that way (REL7, F10).
- **The lock is checked where the suite runs.** It had been solved for
  `^3.14` while `pyproject.toml` said `^3.13`, which Poetry 2 refuses at
  `poetry install`, so every CI job would have stopped before its first
  test. The suite compares the lock with the declaration and runs
  `poetry check --lock` when Poetry is installed (REL2).
- **The documentation is deployed only from a strict build**
  (`mkdocs gh-deploy --strict`) (STD11, DOC15).
- `tests/test_audit_pass19_supply_chain.py` and
  `tests/test_audit_pass19_workflows.py` — 63 tests on the dependency
  floor, the lock, the audit script, the workflows and the migration
  triage. Workflow checks read the YAML as text, because PyYAML is not in
  the CI test environment, and repeat each check on the parsed document
  where PyYAML is installed.
- **Independent reference solver for transient tests**
  (`tests/_transient_reference.py`): modified nodal analysis with shield and
  phase-conductor branch currents as unknowns, phasor and trapezoidal
  time-domain solve, optionally with a prescribed phase split; reproduces
  `run_fault` to 1e-15. `tests/test_audit_pass19_transient.py` (35 tests)
  checks PH2, PH-L1, PH15 and P8 against it, against the stationary solver,
  against `1/|1 − Z_m/Z_s|` and against a verbatim copy of the old FFT block
  loop. Three pass-10 tests that pinned the path-based factor (paths rebuilt
  with a log line, factor exactly 1.0) now assert untouched paths and the
  factor to 1e-12.
- **The package `__init__` lost its persistence code** (878 → 455 lines):
  JSON I/O moved to `io/project_file.py`, the database session and its
  wrappers to `database/store.py`. Tests that pinned the removed globals
  (`_set_session`, direct assignment of `gi.engine`/`gi.session`) were
  rewritten to the new contract. A project file written by the genuine 0.6.0
  writer is a test fixture. (ARC2, GUI1)
- `ElectricalNetwork._UNCOPYABLE_CACHES` lists the attributes that hold SciPy
  factorisations; a new factor cache has to be listed there, or a solved
  network stops being copyable. (GUI2)
- `Bus/Branch._derive()` computes every derived field without writing;
  `calculate_impedance()` is `_apply_derived(_derive(...))`. Elements share a
  `_NetworkElement` base with a weak, equality-neutral link to their network.
  A test keeps the table of digested and exempt model fields complete, so a new
  field has to be classified before a result can silently stay "current".
  (GUI3, ARC9)
- Four tests in `test_core_models.py` used the formula `"1+roh+f"`, a typo the
  symbol check now catches; they use `"1+rho+f"`. (USE2)
- **An independent reference solver as a test helper.**
  `tests/_reference_mna.py` uses modified nodal analysis with branch currents
  as unknowns, in the physical sign frame. With it, the permanent physics
  tests (`tests/test_audit_pass19_physics.py`) pin 17 structural networks to
  1e-12, and KCL, reciprocity, passivity and Tellegen on seeded random meshes
  (plus a hypothesis variant when hypothesis is installed). A 1e-6 error in
  the coupling injection turns 38 of 39 of these tests red. (PQ-REF, PQ-INV)
- **`groundinsight.utils.earth_current`:** `NOISE_REL = 1e-9`,
  `earth_current_vanishes()`, and `split_earth_currents(..., anchor=,
  noise_rel=)`. The pytest marker `slow` is registered in `pyproject.toml`.
  (P3, P9)
- **CI runs every test the suite has; a missing test dependency fails.**
  The CI test job installs only the `dev` group, but PyYAML (for the YAML
  cross-checks of the workflow tests) sat in the `docs` group, and bandit
  (for the SEC6 check) and hypothesis (for one variant of the PQ-INV
  invariant tests) were in no group at all. So 12 tests were skipped in CI
  without anyone seeing it, and the hypothesis variant was not even defined
  there. All three are dev dependencies now (`pyyaml ^6.0`, `bandit ^1.9`,
  `hypothesis ^6.0`); the lock keeps every other version and adds bandit
  1.9.4, hypothesis 6.170.15, rich 15.0.0, sortedcontainers 2.4.0 and
  stevedore 5.9.1 (pip-audit: 133 pins, no known advisory). The test jobs of
  `ci.yml` and `release.yml` set `GROUNDINSIGHT_CI=1`, under which
  `tests/conftest.py` turns a skip caused by `pytest.importorskip` — in a
  test, a fixture or at module level — into a failure, and a new
  `require_tool` fixture does the same for a missing executable (`poetry`).
  Without hypothesis, the PQ-INV module now defines a stand-in that skips
  visibly instead of leaving no trace. Skips for any other reason
  (platform, permissions, `+SKIP` doctests) are untouched, and outside CI
  everything skips as before. A test scans the suite's `importorskip`
  targets and requires each of them in the `dev` group, so the next
  optional import cannot go missing in CI either.
- **Documentation examples run in the test suite.** `docs/snippets/*.py` are
  included into the pages with `pymdownx.snippets` (now with `check_paths`)
  and executed by `tests/test_audit_pass19_docs_examples.py`;
  `tests/test_audit_pass19_docs_pages.py` reads the formula whitelist and the
  guard limits from the code, replays the documented error messages, checks
  the sign-frame and RMS examples a second way and runs every code block of
  the new pages. A build hook, `docs/hooks/reference_cases.py`, writes the
  reference-case table. `mkdocs-jupyter` is limited to `*.ipynb`: its default
  turned every `*.py` file under `docs/` into a notebook page. (DOC13)
- **One pass over the model per assembly.** Impedances, flags and topology are
  gathered into `(elements, frequencies)` arrays once (`_NetworkTables`), with
  the 0 Hz stand-in applied to whole columns; the passivity rules, the Thevenin
  loop closures (`thevenin_loop_admittances` reads the same table rule the
  assembly stamps with), the mutual Norton injections, the floating-network
  guard, the electrode and shield currents and the result rows run on those
  arrays. The element-wise passivity check (0.18 s on a 4000-bus ring at seven
  frequencies, against 0.7 ms vectorised) still raises its full message when
  the vectorised one fails. (P6)
- **The state fingerprint is a BLAKE2 digest of the gathered arrays** with the
  same coverage as the former tuple (every bus, branch and voltage source by
  name, values at all stored frequencies). A build digests the tables the
  assembly has gathered (about 5 ms on a 4000-bus ring at seven frequencies)
  instead of a separate pass over the model (about 26 ms);
  `matches_network_state` reads the model afresh and costs about the same as
  before (about 25 ms). (P6)
- **Result rows are built with the cyclic garbage collector paused**
  (`_gc_paused`: restores a collector that was on, also on error; pauses nest
  and overlap across threads; a collector the caller switched off stays off).
  Result-building stage: 0.49 → 0.19 s on a 4000-bus ring at seven
  frequencies, 0.69 → 0.26 s on a 10 000-bus ring at three. (P5a)
- **Equivalence harness for the stationary kernel.** `tests/_dense_oracle.py`
  re-implements the model densely from the public data (no `ElectricalNetwork`
  code), optionally with iterative refinement in `clongdouble`;
  `tests/test_audit_pass19_performance.py` compares every physical quantity of
  150 random and 7 structured networks (n ≤ 300) at 1e-12 — with the earth
  group oriented as the kernel orients it and `Z_E = Z_dp(F)` at every bin —
  checks the sparse matrices against the dense assembly (1e-15, and bit for
  bit with the same division), guards against dense `n x n` allocations (with
  current and with Thevenin sources, also in `bus_response`/`analyze_cuts`)
  and checks linear memory, checks large networks against exact (tree KCL,
  closed-form ring split) and refined references, checks that the sparse
  matrices and their dense view travel together through `copy.deepcopy` and
  `pickle`, and holds the `slow`-marked size acceptance. (P1, P2, P6, P7, P13)
- **The reference solver of the tests is group-aware.**
  `tests/_reference_mna.py` gains `earthing_group`, `has_electrode`,
  `driving_point_system` and `FloatingEarthError`. The driving point is now
  solved on the bus's earthing group only, and a group without an electrode
  is refused.
- `groundinsight._state.NetworkState`: exact snapshot and restore of the
  network-level state — every field with the content of its containers, the
  private attributes of the network and its faults, the fields-set
  bookkeeping — used by the cancellation and by the searches.
  `groundinsight.utils.compat.renamed_parameters`: the alias decorator; it
  checks its renames when the function is decorated and records them in
  `__deprecated_parameters__`. `analysis._bisection.planned_steps`.
- The outage study and the frequency-dependent search call `run_fault` with
  the canonical keyword, so no study triggers the deprecation warning itself.
- `groundinsight.utils.compat.warn_stacklevel`: the `stacklevel` for a
  warning raised under the alias decorator, counted without its wrapper
  frame, so the warnings of functions with a renamed parameter — the
  diagnostics and the `DeprecationWarning` of `auto_parallel_coefficients` —
  name the caller's line on Python 3.12 as on 3.14
  (`warnings.warn(skip_file_prefixes=...)` matches no complete file name on
  3.12).
- Tests: `tests/test_audit_pass19_api.py` (126),
  `tests/test_audit_pass19_studies_progress.py` (27),
  `tests/test_audit_pass19_tables_io.py` (33),
  `tests/test_audit_pass19_res_fault.py` (21: every column against the
  result objects and the reference solver of `tests/_reference_mna.py`),
  `tests/test_audit_pass19_diagnostics_inventory.py` (42: the remaining log
  sites pinned with the reason each is operational, so a new
  `logger.warning` fails until it is classified; every converted code raised
  in its module and documented there; a triggering network or table per
  code), eight doctests. Three older tests match the new message wording,
  one test of the edit invariants expects the sweep to leave no stale
  result, and 21 older tests in six files read the structured records
  instead of `caplog`.
- **The package `__init__` holds imports, `__all__`, `__version__` and the
  deprecation `__getattr__` only.** The logging default and `set_log_level`
  moved to `groundinsight/_logging.py`, `show_versions` to
  `groundinsight/_versions.py`; both stay re-exported. Re-importing the package
  (`importlib.reload`) no longer adds a second `NullHandler`. A test checks the
  allowed statements and that each of the 103 names of the previous `__all__`
  stays importable. Import time unchanged: median 0.912 s → 0.895 s (30
  interleaved runs in fresh interpreters). (ARC3)
- **One reachability search and one passivity classification.** The transient
  study asks `Network.sources_reaching` for the sources that feed the fault
  instead of running a breadth-first search of its own. The four passivity
  rules have one implementation, `passivity_classes`, used by the dictionary
  checker, the array checker of the transient solver and the vectorised check
  of the stationary kernel (`non_passive_mask`); the message builder exists
  once as well. Decisions and messages are unchanged: both checkers agree with
  a rule-by-rule oracle on 48 edge cases (zero, signed zero, subnormal, ±∞,
  NaN, …), and the reachability agrees with connected components from
  `scipy.sparse.csgraph` on 40 random networks with inactive elements and
  islands. (ARC6)
- **Internal API instead of underscore names across modules.** Modules used 23
  underscore names of other modules (`electrical._resolved_impedance`,
  `fault._set_active`, `network._needs_path_rebuild`, …). They are now
  internal API without the underscore: `ElectricalNetwork.resolved_impedance`,
  `.grounding_shunts`, `.earthed_buses`, `.remove_loop_closures`,
  `.compute_phase_currents`; `electrical_network.component_labels`,
  `.restricted_columns`; `Fault.mark_active` (was `_set_active`);
  `Network.needs_path_rebuild`, `Network.input_digest`;
  `impedance_calculator.render_frequencies`, `.short_circuit_mask`;
  `analysis.shortcircuit.sources_feeding`;
  `io.pandapower_import.bus_index_to_name`, `.require_pandapower`. The rules
  of `Network.frequencies` moved from the field validator into
  `models.core_models.validate_frequencies`, which the validator and
  `check_network` call; the order warning still points at the code that
  builds the network. Code that used the former underscore names has to use
  the new ones. An AST test finds every remaining use of another module's
  underscore name (also through `getattr`/`setattr`/`hasattr`/`delattr`/
  `object.__setattr__`); it finds none, with an empty allow-list. (ARC5)
- **Tests use `gi.Database` instead of the deprecated session globals**,
  except the tests of the deprecation path, which assert the warning; the
  suite raises 11 `DeprecationWarning`s fewer. (ARC2)
- **Release and CI keep the GUI on the library's version.** `scripts/release.py`
  rewrites `gui/pyproject.toml` (version and `groundinsight==` pin) and
  `gui/groundinsight_gui/__init__.py` with the other version sources and stops
  on drift — the drift check no longer keeps one entry per file, which would
  have hidden a pin disagreeing with the version line of the same file. The
  release workflow's guard refuses a tag that one of them disagrees with
  (tested by executing the guard on copies of the files). A CI job installs
  the library and the GUI from the checkout in one pip call and runs the GUI
  tests on ubuntu/Python 3.14; Dependabot watches the GUI's NiceGUI range and
  leaves the library pin to the release script.
- **Concurrent solves of different networks are tested under thread
  pressure.** While the pathfinder kept module-level caches shared by every
  network, clearing one network's entries while another thread inserted failed
  with `OrderedDict mutated during iteration` (4 threads × 150 solves: 7 of 600
  raised); the per-network memo of ARC2 removes the shared state, and the new
  tests keep it that way (results bit-identical to solo solves).
- New internal API (not exported, see `docs/api/index.md`):
  `ElectricalNetwork.nodal_parts()` with the `NodalParts` tuple,
  `assemble_nodal_matrices`, `bus_admittances`, `rms_columns` and
  `stack_columns` in `groundinsight.electrical_network`, and
  `impedance_table` in `groundinsight.utils.impedance_calculator`.
- **Every Python block of the documentation runs or is marked as a
  fragment.** `tests/test_audit_pass19_docs_codeblocks.py` (runner
  `tests/_docs_codeblocks.py`) executes the Python blocks of `docs/**/*.md`
  page by page in one namespace, in a subprocess with a 120 s timeout per
  block; a block whose first line is `# fragment` is an excerpt, `>>>`
  sessions are `pycon` blocks, a snippet include runs the whole script once,
  and blocks needing the pandapower extra are skipped without it except under
  `GROUNDINSIGHT_CI=1`. Before, 12 pages failed this; now 119 blocks on 43
  pages pass (21 inline, 69 snippet includes, 29 fragments). (DOC13)
- **The docs CI job checks the built inventory.** After `mkdocs build
  --strict`, `scripts/check_api_inventory.py site/objects.inv` fails the job
  when a public name of `groundinsight` or `groundinsight.api` is not
  rendered; `tests/test_audit_pass19_docs_api.py` checks the same statically
  from the `:::` directives. (DOC4)
- **Build hook for the result tables.** `docs/hooks/result_tables.py` replaces
  `<!-- result-table: <key> -->` markers with tables generated from the code;
  a column without a description stops the build. It is called from the
  registered `docs/hooks/reference_cases.py` until `mkdocs.yml` lists it.
- **Build hooks for the documentation.** `docs/hooks/notebooks.py` points the
  notebook kernel at `src/`, limits a cell to 600 s and names the notebook
  cache after a digest of the package source, so a local build never shows
  outputs of older code; it also fails a strict build when a notebook page
  shows a path of the build machine (an unhandled warning).
  `docs/hooks/project_pages.py` shows `CHANGELOG.md` and `CONTRIBUTING.md`
  with their links rewritten for the site and writes the citation.
  `docs/hooks/result_tables.py` is registered. A theme override adds a
  download button to the notebook pages.
- **CI runs the notebooks in one place, the strict docs build**, which now
  installs the pandapower extra and has a 30-minute limit; the separate
  nbconvert job is removed. The deploy workflow installs the same.
- **Structure gates** in `tests/test_audit_pass19_docs_structure.py`: every
  page in the navigation and the sections in order, redirects and every former
  anchor, the documented Python floor, the tutorial snippets against their
  pages and the closed forms, notebooks stored clean, executed at build,
  listed and linked with site addresses, the hooks, the project pages,
  `CONTRIBUTING.md` linked from README and docs, the README quickstart.
- Tests: `tests/test_audit_pass19_line_switches.py` (14) — the open switch
  against the same pandapower net with the switch closed and with the line
  removed, against the documented construction by hand and against the
  reference solver of `tests/_reference_mna.py` (EPR, screen and phase
  currents to 1e-12), and the preview.
- **ruff and numpydoc gate every push; their 367 and 88 findings were fixed
  by hand.** The house conventions were written down and checked by no
  tool. `pyproject.toml` configures ruff (E, W, F, B, N, D, SIM, UP,
  RUF013, T20, every ignored code with its reason) over `src`, `tests`,
  `scripts`, `gui` and `docs/snippets`, and numpydoc validation for the
  package. Lint, never format: no formatter in the configuration, the
  dependency groups (black is gone from the dev group) or CI; every finding
  was a deliberate edit — 78 `zip()` calls state `strict=` or became
  `itertools.pairwise`, 14 unclosed files in the migration tests are
  closed. ruff 0.17.4, numpydoc 1.11.0 and radon 6.0.1 are exact pins in the
  dev group, and the new blocking CI job `lint` runs both linters at those
  versions. ruff 367 → 0, numpydoc 88 → 0. (STD8)
- **The test suite runs warning-free under strict filters: 1152 warnings
  per run → 0.** A new warning could not be told from the noise. 351
  DeprecationWarnings came from tests that still passed `fault_name=`,
  `u_max=`, `t_k=` or `auto_parallel_coefficients=`; they use the canonical
  names now, and the alias tests assert their warning. `pytest` turns
  DeprecationWarnings of the package and the tests, ResourceWarnings,
  unraisable exceptions and every `GroundinsightWarning` into errors; a test
  that provokes a package warning asserts it or acknowledges it by name with
  a reason (`tests/_warning_policy.py`, 35 names), and the one remaining
  ignore — a pandas FutureWarning inside pandapower — says why. The strict
  filters found an unclosed database in a test that makes `dispose` fail on
  purpose. The doctest sweep fails on a module it cannot import instead of
  passing over it. (STD5)
- **Code standards are tests.** `tests/test_audit_pass19_standards.py`
  checks the lint configuration and pins, module headers (203 files), field
  documentation and examples of the public API, docstrings without history,
  no `print` in the package, a package or removal category for every
  `warnings.warn`, the order of the `[Unreleased]` sections, the documented
  Python floor on every page and in the GUI, the canonical parameter names
  with an allowlist of 18 deprecated aliases that can only shrink, and a
  complexity ratchet: the 80 functions above radon complexity 10 are listed
  in `tests/data/complexity_ratchet.toml` and none may become more complex.
  (STD1, STD2, STD3, STD5, STD7, STD10, STD11)
- **The test suite runs on macOS and Windows.** The first CI run on those systems found assertions that measured the platform: a doctest printing a float to its last digit, a child process read as UTF-8 on Windows, platform path separators, a refined reference that needs the 80-bit extended long double of x86-64 Linux (skipped with that reason elsewhere), Poetry's lock check on Windows runners (runs on Linux and macOS), and an absolute timing bound (now relative to the solve on the same machine).

---

## [0.6.0] — 2026-09-01

### Added

- **Closed-form reference cases (`gi.run_reference_cases`).** Six
  configurations whose answer is known in closed form, run through the ordinary
  public API and compared, with the derivation in each case's docstring rather
  than a quoted equation number. Measured deviations: the textbook
  `r = |1 - Z_m/Z_s|` under its own condition of negligible station electrodes
  (2e-6), the same line with finite earthing (5e-16), the EN 50522 chain
  (1e-16), the ladder-network input impedance
  `Z_in = -Z'/2 + sqrt(Z'^2/4 + Z_e*Z')` over 80 sections (3e-9), the potential
  decay `u_n/u_0 = e^(-n*gamma)` with `gamma = arccosh(1 + Z'/(2*Z_e))` (3e-7),
  and the parallel decomposition at a station (1e-15). Each case states the
  boundary conditions its closed form needs, because a deviation more often
  means a condition was not met than that the model is wrong. Also run as tests,
  so a change that quietly breaks agreement cannot reach a release.

- **Characterising a location without knowing the electrode there
  (`gi.bus_response`).** Adding an electrode is a rank-one change to the nodal
  matrix, so by Sherman-Morrison every nodal voltage is a Möbius function of its
  admittance. Two solves with the electrode removed therefore determine the
  response for **every** electrode — measured against genuine solves at `Z_B`
  from 0.05 Ω to 500 Ω and at `4+9j` Ω, the closed form agrees to `3e-15`
  relative, on every bus and for the current-based reduction factor as well.
  `BusResponse.extremes()` gives the bracket: `open` (no electrode), `ideal`
  (`Z_B = 0`) and `worst_passive`. Both endpoints are exact limits rather than
  numerical stand-ins — the ideal electrode in particular, which the solver
  rejects outright because a zero impedance is not invertible. `.evaluate(z)`
  and `.sweep([...])` cost no solve at all.
  - `BusResponse.z_network` is the site-independent number the analysis is built
    around: the driving-point impedance of everything except the local
    electrode. Verified identical whether the response was built from a network
    carrying a 0.5 Ω electrode or a 200 Ω one.
  - `Z_dp = 1/(Y_B + 1/Z_net)` exactly, so it runs monotonically from `Z_net` to
    zero. The largest magnitude over all *passive* electrodes is not at the open
    end but at the reactive resonance `Y_B = -j·Im(1/Z_net)`, worth 0.1 % more
    in the verification network — small, but reported rather than assumed.
  - The closed form **derives** the invariance of the EPR-based reduction factor
    that the electrode sweep above measured: `u_b(Y_B) = u_0b/(1 + Y_B·Z_net)`
    holds with and without mutual coupling alike, so the quotient cancels.
    Algebra, not an accident.
  - The guard that the location is characterisable at all is structural, not a
    tolerance: at least one *other* bus must carry a finite grounding impedance
    once the electrode is removed. Leaving it to the linear solver is not enough
    — on the exactly singular case numpy returns a finite but meaningless
    `-2.25e15` instead of raising, the same inconsistency the DC work found in
    scipy's `splu`.

- **Splitting the network at the fault location (`gi.Cut`, `gi.analyze_cuts`).**
  A cut is a named set of branches, all incident to the fault bus; the analysis
  reports what each direction contributes.

      parallel impedance left --- fault location --- parallel impedance right

  `Z_side` comes from **source-free current division**: one ampere is injected
  at the fault bus with all sources and mutual injections removed, and the share
  leaving through each cut gives `Z_side = u_fault / i_cut`. The decomposition
  closes by construction — `1/Z_local + Σ 1/Z_side` reproduces the
  driving-point impedance of the whole network, measured residual `1.2e-15` on a
  five-bus chain and on the same network with the ring closed. Isolating each
  side into its own sub-network would have been equivalent for a radial network
  and **wrong in a ring**, where removing one branch separates nothing and the
  far side comes out empty; that formulation was discarded before it shipped.
  From a solved fault the analysis additionally reports `i_shield` and
  `current_share` per direction (KCL at the fault bus closes to `2.4e-16`), and
  where the directions are disjoint also `i_earth`, `i_total` and the side
  reduction factor. `sides_are_disjoint` says which case you are in; a passive
  spur gets `r = None` rather than a division by zero. Results as a typed
  `CutAnalysis` and as a long-format frame via `.to_polars()`.

- **A second reduction factor, on a current basis
  (`ResultReductionFactor.value_current`).** The existing EPR-based `value` is
  structurally blind to the impedance *at* the fault bus: both solves use the
  same `Y`, so changing `Y_ff` is a rank-1 update that cancels in the quotient.
  Measured: sweeping the fault-bus electrode over four decades leaves it at
  `0.500000` while `Z_G` moves by two orders of magnitude and the potential rise
  by a factor of fifty. A rho-f sensitivity study plotted against it would be a
  horizontal line. `value_current` is the share of the fault current that
  returned through earth rather than through the shields and does respond —
  `0.0414 → 0.00053` over the same sweep. **Both are kept**: `value` so earlier
  results stay reproducible and so the closed form `r = |1 - Z_m/Z_s|` keeps its
  meaning, `value_current` for sensitivity work. `res_all_impedances()` reports
  both.

- **Parameter sweeps (`gi.run_sweep`, `gi.SweepPoint`, `gi.rho_f_points`).**
  Solve one fault once per parameter combination and stack the results into
  long-format frames that carry the parameters as ordinary columns
  (`.buses()`, `.branches()`, `.impedances()`, `.cuts()`). A point can override
  bus impedance tables, soil resistivity, the fault location or the harmonic
  scalings. `rho_f_points` builds the points from a catalogue of five-parameter
  rho-f vectors — the form `groundfield` exports — and rejects a vector that
  gives `Re(Z) <= 0` where it is built rather than three layers down in the
  solver, because an unconstrained least-squares fit can land there. Overrides
  are undone in a `finally` block, so a failing point leaves neither the network
  nor the remaining points contaminated; failures are recorded per point and the
  sweep carries on (`on_error="raise"` for the strict variant).

- **Statistics and classification (`gi.summarize`, `gi.classify`).** Count,
  spread, named quantiles and extremes for any numeric column, grouped or not;
  and a class column that bins a quantity into user-supplied bands, closed on
  the right so a value exactly on a limit stays in the lower band. There is
  deliberately **no built-in table of admissible values** — touch-voltage limits
  depend on the clearing time, the standard edition and the assumed additional
  resistances, and a constant baked in here would be carried into a result
  without ever being checked. The edges come from the caller, who can cite them.
  `summarize` names the `frequency_Hz`-is-a-string trap in its error message
  rather than just refusing.

- **`BranchType.phase_impedance_formula`** (optional, symbols `f`, `rho`,
  `l`) and the evaluated `Branch.phase_impedance`, mirrored in SQLite and
  JSON. It describes the *phase* conductor -- the faulted conductor whose
  current induces the longitudinal EMF on the shield -- and is what the
  automatic phase-current distribution solves on. It never enters the nodal
  admittance matrix and is therefore not passivity-checked. Where it is
  absent **and** the phase network around the fault carries a cycle, the
  solve falls back to `1/Z_self` (with a grounding conductor) or `1/length`
  (without) and warns once per solve, naming the branches: those two
  quantities are not comparable, so the split between routes of different
  construction is a heuristic rather than a physical result. On a ring whose
  two legs differ by a factor of ten in phase impedance the declared formula
  divides the current 909.1 A / 90.9 A, as it should.

### Changed

- **Breaking: `ResultGroundingImpedance.value` is now `Z_E` in the EN 50522
  sense** — the earthing voltage of the bonded earthing system over the current
  it passes into the soil — instead of `u_EPR / (r_coupling * I_F)`. The old
  expression mixed the coupling ratio into an impedance: on the verification
  feeder it reported 0.219 Ω where the earthing system actually presents
  3.298 Ω, a factor of fifteen, the same one that separates the two reduction
  factors. With the new definition the norm's chain `U_E = 3*I_0 * Z_E * r`
  closes on the reported value itself. Every ingredient of the old expression is
  still in the result (`ResultBus.uepr`, `ResultReductionFactor.value`, the
  source currents), so an earlier number can be reconstructed where a
  comparison needs it.

- `run_outage_study` forwards `phase_current_mode` and defaults it to
  `"auto"` as well -- an outage study is precisely where a ring turns into a
  chain and back, so the modelling assumption must not change underneath it.

- **Breaking (behaviour, meshed networks only):** the default phase-current
  determination moved from the path-based scheme to the phase-network solve.
  A meshed network solved with the previous default returns different -- and
  now non-degenerate -- numbers. Radial networks are unchanged.
  `Branch.parallel_coefficient` is ignored in `"auto"` mode; it still applies
  in `"paths"`.

### Deprecated

- `run_fault(auto_parallel_coefficients=...)` is deprecated in favour of
  `phase_current_mode`. It still wins when passed explicitly, so existing
  call sites keep their exact behaviour, and passing it logs that it is
  deprecated.

### Fixed

- **The current-based reduction factor summed the wrong thing.** `I_E` is the
  *total earth-return current*, and in a cable network with continuous shields
  the stations are bonded to one another, so the current spreads along the
  shields and leaks into the soil at **every** bonded station — the earthing
  current is distributed by construction. The first implementation summed the
  electrode currents of every bus *except* the faulted one, which by Kirchhoff
  (`Σ I_a = 0` over the whole network) is identically the electrode current of
  the faulted station alone. Measured on a six-station feeder at 50 Hz:

  | fault position | as shipped first | correct | factor |
  |---|---|---|---|
  | mid-feeder | 0.010947 | 0.032385 | **2.96×** |
  | one station from the infeed | 0.001955 | 0.009138 | **4.67×** |
  | far end | 0.026939 | 0.048327 | **1.79×** |

  The group is *not* found from the potential profile: the crossing falls
  between stations rather than on one, and with the fault near the infeed
  `|EPR|` runs 91.4, 19.6, 18.7, 18.1, 17.7, 17.5 V — no crossing anywhere. What
  is unambiguous per bus is the *direction* of its electrode current, so the
  split is made in the complex plane over the half-plane whose sum is largest:
  threshold-free, no angle nominated, and it reduces to the obvious answer when
  the two groups are cleanly opposed. New `groundinsight.utils.earth_current`
  with `split_earth_currents`; `ResultReductionFactor` gains `i_earth` (the
  ampere value) and `earth_buses` (the group) so the split is inspectable, and a
  `separation` diagnostic is logged when the phasors are spread in angle. Both
  groups carry the same sum with opposite signs, so `|I_E|` is independent of
  which is named which; the fault bus anchors the naming. `BusResponse` uses the
  same definition, and there the electrode under test contributes its own current
  rather than the one the response happened to be built with.

- **The EN 50522 chain `U_E = 3*I_0 * Z_E * r` now closes in the result.**
  `ResultReductionFactor` gains `u_earthing` (the earthing voltage of the bonded
  group, the mean potential weighted by each station's electrode current) and
  `z_earthing` (`Z_E = U_E / I_E`). All three routes to `r` — the current ratio
  `|I_E|/|3I_0|`, the voltage route `U_E/(Z_E*3I_0)`, and the reported
  `value_current` — agree to machine precision across three decades of
  electrode impedance, which settles that **`value_current` is the norm's
  reduction factor**. Rearranging the norm to `U_E(r)/U_E(r=1) = r` is correct
  and its reference case is `r = 1`, meaning the whole fault current through
  `Z_E`: 3298 V on the verification feeder, against the 214 V that removing only
  the mutual coupling gives while the shield stays in place as a metallic
  return. The ratio of those two reference voltages is exactly the ratio of the
  two factors and nothing else. Two further things are worth knowing and are
  pinned by tests: `Z_E` is *not* the electrodes in parallel — the shield
  sections between the bonded stations add to it, 3.30 Ω against 2.50 Ω — and
  where the group is not actually equipotential the lumped `U_E` is a weighted
  average of different voltages, which is reported at INFO.

- **The two reduction factors are now documented as the different quantities
  they are, and the gap between them is reported.** They are not two
  computations of one number: for a route with shield impedance `Z_s`, mutual
  impedance `Z_m` and station electrodes summing to `Z_E`,
  `r_coupling = (Z_s-Z_m)/Z_s` against `r_current = (Z_s-Z_m)/(Z_s+Z_E)`, so
  their ratio is the current divider `Z_s/(Z_s+Z_E)` and nothing else.
  `ResultReductionFactor.value` is the **ideally bonded limit** — the tabulated
  cable property `1 - Z_m/Z_s`, blind to the station earths by construction —
  while `value_current` is what this earthing system actually passes into the
  soil. Verified against the closed form to machine precision over five decades
  of electrode impedance: exact convergence as `Z_E → 0` (ratio 0.999980 at
  10 µΩ) and a factor of 45 apart at 10 Ω electrodes against a 0.45 Ω shield.
  The divider is logged at INFO where it drops below 0.5 — a wide gap is a
  property of the network rather than a defect, and with ordinary station
  electrodes it is the normal case.

- **`BusResponse.extremes()` was documented as a bracket for more than it
  brackets.** The three cases are extremes of the *local* quantities — the
  potential rise at the bus itself and its driving-point impedance. Transfer
  quantities are not bounded by them: at the verification feeder a purely
  capacitive `Z_B = -0.5569j` at the faulted station — passive, so inside the
  same class the `worst_passive` case is drawn from — reaches
  **`EPR_S0 = 1032.5 V` against the `ideal` case's 928.0 V** (+11 %) and
  `r_current = 0.3429` against 0.2799 (+23 %), confirmed by a genuine solve and
  not only by the closed form. The module docstring said the current-based
  factor and the potential rise "are reported as brackets"; it now says which
  columns the bracket covers and points at `.sweep([...])`, which costs no
  solve, for the worst case of a transfer quantity. Behaviour unchanged — the
  numbers `extremes()` returns were always correct for what they are.
- **`EarthCurrentSplit.__repr__` was dead code.** It sat inside
  `earthing_voltage` after that function's `return`, so the class never had it
  and inspecting a split printed the default `<... object at 0x...>`. Moved
  into the class.
- **`earth_buses` now reports the fault side.** The two groups carry the same
  sum with opposite signs, so `|I_E|` never depended on the choice, but the
  reported membership did. It is now the set of stations from the fault
  outwards, in every direction — a ring or a mesh has more than one — up to
  where the potential profile turns, which is how the earthing current is read
  off a network.

- **`compute_reduction_factors` raised a bare `KeyError` instead of skipping.**
  Its `except LinAlgError: continue` never wrote `u_vectors_no_mutual[freq]`,
  and the loop straight after it dereferenced that key. A frequency whose
  no-mutual solve fails is now reported as `None`.

- **A ring, a mesh or a second parallel cable no longer collapses the
  result.** The phase current per branch used to be handed out by walking
  the enumerated source-to-fault paths and giving *every* branch on any
  path the **full** source current, scaled by
  `Branch.parallel_coefficient`. Without a cycle that is exact -- there is
  one route and it carries everything. With a cycle the same current was
  handed out more than once instead of being divided, and the mutual
  injections it drives were multiplied with it. Measured on a symmetric
  ring (S-A-F / S-B-F, `Z_self = (0.1+0.2j)*l`, `Z_mutual = (0.05+0.1j)*l`,
  1000 A) at the default coefficient of `1.0`, the two contributions
  cancelled the source exactly and the network solved to
  **`EPR = 0 V`, `r = 0`, `Z_G = None`** across every bus -- announced with
  nothing louder than a log line. Two identical cables between the same two
  buses did the same thing. In a mesh the outcome additionally depended on
  the order the branches had been declared in, because "the first path a
  branch appears on fixes its direction": the same topology gave
  `Z_G = -0.00272 + 0.11121j` or `+0.00272 - 0.11121j` depending on
  insertion order.

- **`run_fault` gained `phase_current_mode`, defaulting to `"auto"`.** The
  new default solves a reduced phase-conductor network per source -- fault
  bus as reference, source current injected at the source bus -- and reads
  the branch phase currents off that solution. On the ring above it lands
  on `EPR = 55.6208 V`, `r = 0.5`, `Z_G = 0.0507 + 0.0990j`, which is
  bit-for-bit the result a user previously had to reach by setting
  `parallel_coefficient = 0.5` on every branch by hand. **Radial networks
  are unaffected**: both modes agree to 1e-9 there, so existing studies keep
  their numbers. `phase_current_mode="paths"` restores the old behaviour
  verbatim, including the collapse, so pre-0.6 studies stay reproducible.

- **An island no longer discards a whole source contribution in silence.**
  The phase-network solve pinned the fault bus over the *whole* bus index
  range, which leaves any other island without a reference node and makes
  the reduced matrix singular; the resulting `LinAlgError` was caught and
  the source skipped, removing all mutual coupling -- `r` jumped from 0.5 to
  1.0 and the EPR doubled, with no warning. This hit
  `run_outage_study(auto_parallel_coefficients=True)` directly, since an
  outage disables named elements and leaves orphaned buses active. The solve
  is now restricted to the fault bus's own galvanic component, a source with
  no phase-conductor route to the fault is reported by name, and a genuinely
  singular restricted system raises with the branch types to check.

- **`_warning_parallel_coeffcient` no longer false-alarms.** It counted
  paths across *all* faults, so a strictly radial network that merely
  carried two fault definitions triggered the meshed-network warning. The
  check is now scoped to the active fault and to a single source reaching it
  over more than one path -- the only configuration in which the path-based
  mode multiplies the current.

### Docs

- `docs/concepts.md`: the path-finding section now describes the two modes,
  what the phase impedance is for and when the proxy fallback matters. The
  branch-current formula was corrected -- the page had
  `(u_from - u_to)/Z_self` while `compute_branch_currents` evaluates
  `(u_to - u_from)/Z_self`, so a positive `ResultBranch.i_s` means
  `to_bus` -> `from_bus`, the opposite of the phase-current convention. That
  sign is load-bearing for any side-resolved evaluation.

- New notebook `notebooks/25_mesh_phase_currents.ipynb` reproducing the
  collapse, the fix and the phase-impedance-driven split.

- New notebook `notebooks/26_cuts_and_rho_f_sweep.ipynb` walking the whole
  chain on a 20 kV feeder: cuts left and right of the fault, both reduction
  factors, a rho-f catalogue sweep and the statistics on top.

- `docs/concepts.md` gains "Reduction factor on a current basis",
  "Splitting the network at the fault" and "Characterising a location without
  its electrode"; new API pages `api/decomposition.md`, `api/sweep.md`,
  `api/statistics.md` and `api/response.md`, all registered in the nav.

- New notebook `notebooks/27_bus_response_extremes.ipynb`: the extremes, the
  closed form against genuine solves, and the whole curve at no solve cost. It
  also shows the counter-intuitive consequence the extremes exist to surface —
  an *ideal* electrode at the faulted station roughly doubles the potential rise
  at the source station.

- **New published example `docs/examples/fault_decomposition.ipynb`**, the
  curated counterpart to the three research notebooks above: a six-station
  20 kV feeder carried through both reduction factors, `analyze_cuts`,
  `bus_response` and a soil-resistivity sweep with `summarize`/`classify`,
  closing on `run_reference_cases`. Registered in the nav and in
  `docs/examples/index.md`. It also puts the `U_E`-versus-bus-EPR confusion
  on the page rather than leaving it to be rediscovered: the norm's chain
  closes on `u_earthing` (353.46 V here), **not** on the EPR at the fault bus
  (500.17 V), and the notebook prints both side by side.
- `README.md` and `docs/index.md`: the feature lists were still those of
  0.5.0 and mentioned none of the analysis layer. Both now carry the phase
  current solve, the two reduction factors, cuts, sweeps, `bus_response` and
  the reference cases. The README's model overview said the reduction factor
  *is* the EPR quotient; it now names the quotient's structural blindness to
  the fault-bus electrode and points at the current-based factor for
  sensitivity work.

---

## [0.5.0] — 2026-07-31

> This release makes direct current a real operating point, adds transient
> simulation with two independent solver paths, and adds the
> equipment-integrity side of a grounding study — thermal limits for the
> conductor between two buses and for the two grounding elements at a bus —
> next to the potential rise that was there before. It also carries fourteen
> audit passes worth of correctness work. The full measurement protocol for
> every finding (reproduction, negative control, and mutation testing where
> the change touched drawing or matrix-assembly code) is kept out of these
> notes and lives in [`docs/audit-log.md`](docs/audit-log.md).
>
> **Breaking changes are marked in _Changed_.** Databases written by an
> earlier release are converted automatically — see _Added_.

### Added

- **`f = 0 Hz` is a frequency, not a special case.** A study at zero
  frequency used to raise, and the documented workaround was to enter
  `f = 0.1 Hz` instead. Both solvers now evaluate the DC bin, and the three
  singularities a formula string can hit there are told apart rather than
  lumped together: Carson's removable `0·∞` resolves to its limit, the
  capacitive `1/(jωC)` stays an infinite open circuit, and a genuine failure
  (`√ρ` with negative `ρ`, a `NaN`) still raises. An impedance that becomes a
  true short circuit at DC is replaced by a substitute impedance sized from
  the network's own smallest impedance (`√eps · |Z|min`) and reported through
  the new `gi.DCLimitWarning`; `docs/concepts.md` explains when to merge the
  two buses instead. New public helpers `is_short_circuit(z)` and
  `dc_substitute_impedance(...)` in
  `groundinsight.utils.impedance_calculator`. What the old workaround cost,
  measured: for the common `(0.25 + j*0.6)*l` spelling it reported
  **718.54 V instead of 456.62 V** and `Z_G = 2.87 Ω` instead of `1.82 Ω`,
  and the error did not shrink with the frequency.
- **Transient simulation** — the new `groundinsight.simulation.transient`
  sub-module, with two solver paths behind one contract:
  `gi.TransientStudy(network, fault_name)` plus `set_source_waveform`,
  `set_observation(buses=, branches=)` and `solve(t_end, dt, solver=)`,
  returning `gi.ResultTransient` (`time_s`, `epr_t`, `i_branch_t`,
  `source_t`, `to_polars()`). Switching solver paths is a one-line change.
  - `solver="fft"` — frequency-domain superposition of a user waveform.
  - `solver="state_space"` — modified nodal analysis assembled as
    `dx/dt = A·x + B·u` and integrated with `scipy.signal.lsim`. Resolves
    the true ring-down that the FFT path cannot, and supports bus
    capacitance, automatic pi-section lumping of branch shunt capacitance,
    voltage sources (Norton reduction for a resistive loop, an explicit
    inductor state for `L_src > 0`) and Carson-style mutual coupling.
- **Lumped RLC parameterisation** — optional `R_formula`, `L_formula`,
  `C_formula` on `BusType` and `R_self_formula`, `L_self_formula`,
  `C_self_formula`, `R_mutual_formula`, `M_mutual_formula` on `BranchType`,
  evaluated into real `Dict[float, float]` fields on `Bus` and `Branch` by
  the new `compute_real_value` helper. All default to `None`, so the
  frequency-domain path and existing networks are unaffected; the
  duplication against `impedance_formula` is intentional so the stationary
  and transient parameterisations can be maintained independently.
- **`gi.waveforms`** — `step`, `sinusoidal_with_dc_offset` and
  `damped_oscillation` factory functions returning vectorised time-domain
  callables, plus the plotting helpers `gi.plot_epr_transient` and
  `gi.plot_branch_current_transient`.
- **Thermal limit check for conductors (roadmap F1).**
  `gi.check_conductor_limits(network, fault, t_k, *, kappa=/r_to_x=, n=, f=)`
  compares every grounding branch's thermally equivalent short-time current
  against its adiabatic limit and returns a long-format Polars frame.
  `I_th = I_rms·√(m + n)` (IEC 60909-0) is applied to the *superposed* AC RMS
  shield current — linear superposition first, the non-linear factor on the
  aggregate — against `I_adm = k·S/√t_k` (IEC 60949). `BranchType` gains
  `conductor_material`, `cross_section_mm2`, `theta_initial_C` and
  `theta_final_C`; new helpers `gi.iec60949_k`, `gi.iec60909_m`,
  `gi.kappa_from_r_to_x` and the catalog `gi.IEC60949_MATERIALS`, verified
  against the published `k` tables (Cu/XLPE 143, Cu/PVC 115, Al/XLPE 94).
- **Thermal limit check for nodes (roadmap F4).** EN 50522 and IEC 61936-1
  size the **earthing conductor** and the **earth electrode** for different
  currents, and the solver did not expose the first of them at all — in the
  verification network the two differ by a factor of 41.
  `gi.check_node_limits(...)` assesses both per bus and reports every bus,
  leaving `within_limit = None` where the `BusType` declares nothing.
  `ResultBus.i_inj` / `i_inj_freq` report the source-only nodal injection —
  the current a lumped earthing conductor carries into the system — which is
  *not* `ResultBus.ia = u_EPR / Z_B`, the share dissipated into the soil
  through the electrode. `BusType` gains five fields per element
  (`material`, `cross_section_mm2`, `theta_initial_C`, `theta_final_C`,
  `current_split`). `current_split ∈ (0, 1]` is a declared factor, not a
  derived one: the split depends on geometry the nodal model does not carry.
  `gi.final_temperature(material, covering)` and `gi.FINAL_TEMPERATURES`
  name their source per entry and raise rather than return a
  plausible-looking number for an entry they cannot cite.
- **IEC 60909 short-circuit characteristics from a solved pandapower case
  (roadmap F2/F3).** `gi.read_shortcircuit_results(net_pp, ...)` reads a
  `calc_sc` result as 60909 quantities in amperes,
  `gi.apply_shortcircuit_characteristics(...)` writes them onto the model
  and returns an audit frame including the previous values, and
  `gi.resolve_fault_sc_characteristics(...)` reduces several infeeds to one
  effective `kappa` (current-weighted by default, reproducing the sum of the
  individual peaks to 1.6e-16; `aggregation="max"` for the conservative
  variant). `Source` gains `i_k_a`, `r_to_x`, `kappa`, `Fault` gains
  `t_k_s`, `n_factor` — metadata that never enters the linear solve. Two
  deliberate deviations from pandapower, both pinned by tests: `ip_ka` and
  `ith_ka` are derived here because pandapower returns `NaN` for the `1ph`
  case that matters for grounding, and `I_th` is always recomputed because
  pandapower sets `m = 0` for `kappa > 1.99` where the analytic limit is
  `m = 2`, which under-estimates the thermal stress. The `R/X` driving
  `kappa` is that of the earth-fault loop `2·Z1 + Z0`, not `R1/X1`.
- **Databases written by an older release are converted, not rejected.**
  `gi.migrate_database(path)` converts a file written by the name-keyed
  schema to the current one and `gi.needs_migration(path)` classifies a file
  without touching it; `gi.start_dbsession()` migrates automatically
  (`migrate=False` restores the previous behaviour, which now raises a
  `RuntimeError` naming the tool and your file). The original is copied to
  `<path>.bak` first and an existing backup is never overwritten; the
  conversion is written to a temporary sibling and moved in with
  `os.replace`, so an interruption leaves either the old file or the new one.
  Every converted network is loaded back *before* the swap, because a
  structurally valid file is not necessarily a usable one.
  `gi.MigrationReport` names what could not be recovered — shared elements,
  paths whose segment order does not form a connected chain, orphans,
  dangling memberships, defaulted cells — instead of quietly guessing, and a
  missing `length` or `scalings` aborts the migration rather than being
  invented.
- **The plotting helpers accept `ax=` and `close=`.** `ax=` draws into an
  axis you already have, which is what makes a base case and an outage case
  comparable in one figure; `close=True` unregisters the figure the call
  created, so a parameter sweep no longer accumulates figures until
  matplotlib warns at twenty. Both are keyword-only and appended behind a
  `*`, so the historical positional signature is unaffected.

### Changed

- **Breaking: the SQLite schema keys elements per network.** Buses,
  branches, faults, sources and paths carry the composite primary key
  `(network_name, name)`; the five `network_*` association tables are gone,
  the relationships are ordinary one-to-many, and `path_segments` was
  promoted to a mapped `PathSegmentDB` keyed
  `(network_name, path_name, position)`. Two networks in one file that both
  contained a bus called `"A"` previously shared a single row, so saving the
  second silently overwrote the first one's impedance. Element order now
  survives the round-trip — before, the load order was whatever SQLite
  returned, which reordered the Y-matrix assembly and changed the LU
  factorisation in the last bits; a save/load/re-solve is now bit-identical.
- **Breaking: a zero, a sub-invertible or a negative-real-part impedance
  raises `ValueError`.** `Z = 0` was assembled as an *open circuit* — the
  exact opposite of the ideal earth it is written to mean — and an impedance
  too small to invert put `inf` on the diagonal and `NaN` in the result. The
  rule covers bus grounding impedances, branch self impedances where
  `grounding_conductor=True`, and `Source.source_impedance`, and it runs
  again immediately before the matrix is assembled. Deliberately out of
  scope: mutual impedances (`Z_mutual = 0` is the ordinary way to say "no
  coupling"), non-grounding branches, inactive elements, frequencies outside
  `network.frequencies`, and `inf`, which remains the documented open-end
  sentinel. Replace a deliberate `0.0` with a small finite value — `1e-6 Ω`
  is seven digits of the ideal limit in a 1 Ω network and, unlike `0.0`,
  actually behaves like one.
- **Breaking: `create_paths` — and therefore `run_fault` — rejects a network
  with no sources or no faults**, which previously produced a complete,
  structurally valid all-zero result. The check is on the *collections being
  empty*, never on the resulting path count: an outage scenario that islands
  the fault bus still runs and still legitimately returns all zeros.
- **Breaking: `create_network_assistant` validates `number_buses` and
  `branch_length`.** A line of `n` buses has `n − 1` branches; passing `n`
  lengths silently dropped the last one and passing too few raised a bare
  `IndexError`. A scalar `branch_length=1.0` now gets a message instead of
  `TypeError: 'float' object is not subscriptable`.
- **Breaking: `max_iter` must be an `int >= 1`** in `find_max_rho_scaling`
  and `find_max_rho_f_scaling`. `max_iter=60.0` was never harmless — the
  loop condition rounds up, so `2.7` meant three steps, and a cap that does
  not mean what it says is worse than no cap.
- **Breaking: the plotting helpers reject two argument combinations and an
  unusable `figsize`.** `ax=` with `figsize=` and `ax=` with `close=True`
  both raise `ValueError`, because the figure belongs to the caller in that
  case. A `figsize` that cannot be used raises instead of being swapped for
  the default: matplotlib accepts `figsize=(0, 0)` at creation and only
  fails when the figure is drawn, which pointed the traceback at `savefig`
  rather than at the call responsible.
- **Final temperatures now have two regimes with one source each.** The
  catalogue previously mixed the National Grid Earthing Technical
  Specification and IEC 60364-5-54 in one table. Uninsulated conductors
  follow **EN 50522 Table 2** — 300 °C for bare copper, aluminium, steel and
  galvanised steel, 150 °C for tinned copper, whose tin coating melts at
  231.9 °C. Insulated conductors are capped by their insulation, not by the
  metal: **IEC 60364-5-54 Table 54.2** gives 160 °C for PVC and 250 °C for
  XLPE and EPR, for every conductor material, because the insulation fails
  first. `IEC60949_MATERIALS["Steel"]["theta_final_default_C"]` is lowered
  from 400 °C to 300 °C: `θ_f` enters the IEC 60949 material constant `k`
  under a logarithm, so the old default produced a larger `k` and permitted
  *more* current — the unsafe direction for a limit check. Pass
  `theta_final_C=400.0` explicitly to reproduce earlier studies. `"PE"` is
  deliberately not tabulated and raises, as do physically impossible
  pairings such as `("Al", "tinned")`.
- **A finite reactance at 0 Hz falls back to the real part, with a warning.**
  `(0.25 + j·0.6)·l` reports 0.6 Ω of reactance at *every* frequency, and at
  DC that is a statement about nothing — a reactance either vanishes or is
  infinite. The warning quotes the length-invariant X/R ratio rather than the
  two values, so Python's default filter collapses a hundred-branch network
  into one line, and it names the remedy: write the reactance as
  `j*2*pi*f*L` and it vanishes at DC by itself. The fallback is off for
  R/L/C parameters, which are real at every frequency by contract.
  Correspondingly, `Z = 0` and a non-invertible `|Z|` are accepted at 0 Hz
  and rejected above it — an inductance really is a short circuit at DC and
  really is not one at 50 Hz — while a **negative real part stays rejected at
  every frequency**, because a passive element is passive at DC too.
- **`find_max_rho_scaling` and `find_max_rho_f_scaling` return four new
  keys.** `status` is one of `"converged"`,
  `"bracket_within_tol_on_entry"`, `"bracket_fully_admissible"` or
  `"max_iter_reached"`, `converged` is `True` for the first two, `c_bracket`
  is the interval that provably contains the threshold, and
  `bracket_rel_width` is its relative width. For a fully admissible bracket
  the interval is `(c_hi, inf)`, which makes "widen `c_bounds`"
  machine-readable. Every previous key keeps its name and meaning, so code
  reading `c_max` still works — it now has a way to find out whether that
  number is a maximum.
- **An unsolvable nodal system is diagnosed instead of being reported as a
  singular matrix.** A `NaN` in `Y` or in the injection vector is now a
  computation error naming the buses and branches whose stored impedance is
  `NaN`, with self and mutual told apart, rather than reaching SciPy and
  coming back as "singular matrix" — which sends the engineer looking for a
  topology error. "No path to reference earth" lists which buses were
  examined and why each failed, grouped into `Z = 0`, infinite, `NaN` and no
  value stored at that frequency, truncated after five names with the total
  reported. The word `Singular` is kept at the front for callers matching on
  it.

### Fixed

- **Security: an impedance or RLC formula string was an arbitrary-code
  execution vector**, and `mkdocs.yml` loaded `polyfill.io`, a domain that
  had changed hands and was serving malicious redirects. Both closed.
- **Formula evaluation.** A formula that merely *contained* the letters
  `nan` (`nan_factor`, `tanh`) became an open circuit. A parameter whose name
  collides with one of SymPy's ~680 exported names was shadowed, and
  `params={"I": ...}` was silently overwritten with the imaginary unit. Every
  formula whose argument goes negative — the common `√(1 − x)` fit outside
  its range — collapsed to `NaN`, which was then passed on as if it were a
  number, into `ComplexNumber`, into `Y`, and out the far side as a result.
  `compute_real_value(..., name=...)` now actually reaches the caller, so two
  `BranchType` fields sharing an expression no longer produce two
  byte-identical messages.
- **Paths and topology.** The path set went stale after a fault or a source
  was added following the first `run_fault`: the new element was never given
  paths, which made `find_max_rho_scaling` over-estimate the admissible soil
  resistivity. `run_fault` now rebuilds when the active topology changed, and
  `Network.invalidate_paths()` is an atomic rebind scoped to the calling
  network rather than a clear of the global cache. Two topology fingerprints
  collapsed parallel branches into one key, so two structurally different
  networks hashed alike. `Network.define_paths` no longer shadows
  `(source, fault)` pairs that share a source.
- **Transient solvers.** With `network.paths` empty or stale the state-space
  path dropped the entire Carson coupling silently, and a branch shared by
  two parallel paths of one source received the coupling twice. Branch
  currents from the state-space solver were inverted relative to
  `compute_branch_currents` and the FFT solver; both now follow
  `i_branch = (v_to − v_from) · Y_self`, so the two traces sit on top of each
  other for the forced response. The source waveform is treated as the
  literal injection instead of being rescaled.
- **Persistence.** `save_network` committed its delete-then-insert in two
  steps, so an interruption could leave a half-written network on disk, and
  it wrote raw type rows instead of merging them. `Network.results`,
  `Fault.active` and open-end `inf` values now survive the JSON and SQLite
  round-trips. Inconsistent path segments are rejected before anything is
  written.
- **pandapower import.** `calc_sc`'s `tk_s=1.0` signature default was read
  as the protection's actual clearing time. Three `pl.DataFrame(...)` sites
  relied on polars inferring a schema from the first row. A missing line
  length was silently replaced by 1.0 km — a fabricated length changes the
  earth potential rise with nothing in the output to show it was invented —
  and zero or negative lengths are now rejected. Duplicate line names no
  longer abort the import.
- **Results that looked like answers.** A frequency that was never computed
  was plotted as a bar of height zero, indistinguishable from a computed
  zero. The relative delta of an outage study divided by the reference value
  without guarding a zero reference. `check_conductor_limits` and
  `check_node_limits` reported "no violations" on a result that was only
  half built, and an element carrying just one half of its thermal data was
  skipped without a word. `str()` on `ResultReductionFactor` and
  `ResultGroundingImpedance` raised `AttributeError`. An unresolvable bus or
  branch type surfaced as an `AttributeError` from deep inside the solver,
  and two documented `ValueError`s were never raised at all.
- **The inverse-`ρ` searches.** `iterations == 0` meant three different
  things; exhausting `max_iter` was silent; `tol_rel` and `max_iter` were
  unvalidated; a `NaN` EPR limit passed the positivity guard because
  `nan <= 0` is `False`; and `c_bounds=(1e-3, inf)` passed the ordering
  check. The shared checks and the report builder now live in
  `analysis/_bisection.py` so the two searches cannot drift apart. The
  routines also restore network state instead of leaving the scaling they
  last tried in place.
- **A single un-earthed tower no longer fails the whole network**, and a
  genuinely singular or floating network raises a clear `ValueError` naming
  the cause instead of surfacing as a SciPy factorisation error.
- **Session and cache handling.** `_set_session` is the single source of
  truth for the module globals; `start_dbsession` is hardened against a
  second call and `close_dbsession` tears down all three globals;
  `set_log_level` is handler-idempotent across repeated calls; the
  pathfinder caches are bounded LRUs that no longer key on `id(network)`;
  `outage_context` clears them and is re-entrant. `Network.frequencies` is
  validated at construction and warns on a non-monotonic order.
  `gi.set_active_fault(network, fault_name, keep_results=False)` is
  available at the top level, and `__all__` lists every public helper.

### Docs

- `docs/concepts.md` gains **"Direct current (`f = 0`)"** — the three
  singularities and how they are told apart, the reactance fallback and how
  to write a formula that does not need it, what the short-circuit
  substitution costs and when to merge two buses instead — and **"Which
  values a formula may produce"** under *Impedance formulas*.
- `docs/transient.md` documents the state-space solver, the DC bin, the
  Carson-mutual substitution and the waveform contract.
- New API pages for the transient sub-module and the analysis helpers;
  `docs/api/analysis.md` carries the documented discrepancy between the
  `IEC60949_MATERIALS["Steel"]` default and EN 50522 Table 2.
- The dead **"Research notebooks"** nav section was removed from
  `mkdocs.yml`. mkdocs only collects files below `docs_dir`, so every
  `../notebooks/*.ipynb` entry was reported as unresolvable and silently
  dropped — the section never appeared on the site, and the build stayed
  green because `mkdocs gh-deploy` runs without `--strict`. Curated
  notebooks live in `docs/examples/`.
- `mkdocs.yml` uses `docstring_style: numpy`, matching the docstrings the
  project actually writes.

### Internal

- The audit narrative moved out of this file into
  [`docs/audit-log.md`](docs/audit-log.md): fourteen passes, each finding
  with its reproduction, its negative control, and — where the change
  touched drawing or matrix-assembly code — a mutation-testing result. The
  open findings not yet scheduled are in the same document; the roadmap is
  at the end of this file.
- **The thermal assessment is opt-in and provably so.** A grounding study is
  useful long before anybody has decided on a cross-section, so an element
  with no thermal data is reported with its current columns filled and
  `within_limit = None` rather than being dropped or defaulted. The
  *excitation* is not optional: once a check is requested, `t_k` and the
  peak factor must be resolvable, and a half-declared element is a warning
  rather than a silent skip.
- The release tooling's own preconditions are now tested rather than
  assumed. `pyproject.toml`, `src/groundinsight/__init__.py` and
  `CITATION.cff` are checked against each other by
  `test_version_matches_pyproject` and `test_version_matches_citation_cff`,
  which read the expectation from the project metadata instead of pinning a
  literal that `scripts/release.py` rewrites on every release commit.

---

## [0.4.0] — 2026-05-09

### Added

- **Thevenin (voltage) source mode for `Source`** — opt-in alternative to
  the legacy current-source injection, intended for transient simulations
  where the actual fault current is determined by the loop impedance
  rather than being prescribed. New fields on `Source`: `source_type`
  (`"current"` default, `"voltage"` for Thevenin), `voltage`, and
  `source_impedance` (both `Dict[float, ComplexNumber]`). A
  `model_validator` enforces that exactly the fields belonging to the
  declared mode are populated, that `voltage` and `source_impedance`
  share frequency keys, and that no `source_impedance` entry is zero.
- **`gi.create_voltage_source(name, bus, voltage, source_impedance, ...)`**
  — convenience factory that mirrors `gi.create_source` but constructs a
  Thevenin source and validates that the bus exists in the optional
  network argument.
- **Y-matrix loop closure for Thevenin sources** —
  `ElectricalNetwork._construct_Y_matrices` now adds an admittance
  `Y_src = 1/Z_src` between source bus and the active fault bus for every
  voltage-mode source. Together with the Norton-equivalent injection
  `I_N = scaling * U / Z_src` at the source bus and `-I_N` at the fault
  bus this is the exact Norton-Thevenin translation of the legacy
  current-source formulation. Default behaviour is unchanged: a network
  without any voltage-mode source produces bit-identical results to
  `0.3.x`.
- **Notebook `notebooks/08_thevenin_source.ipynb`** — demonstrates that a
  Thevenin source with very large `Z_src` reproduces the current-source
  EPR, that a finite `Z_src` reduces the effective fault loop current
  below the open-circuit Norton value, and visualises the transition
  between the two limits via a `Z_src` sweep.

### Internal

- Persistence: `SourceDB` gained `source_type`, `voltage` and
  `source_impedance` columns; the existing `values` column became
  nullable. `from_pydantic` / `to_pydantic` route the data through the
  new helpers `_freq_dict_to_pydantic` / `_freq_dict_to_json`. JSON and
  SQLite roundtrip tests cover both source modes.

- **`groundinsight.io` sub-package** — new home for external-network
  importers. First inhabitant: a pandapower importer.
- **`ImportDefaults` Pydantic model** (`groundinsight.io.defaults`) —
  shared shape for every importer: `rho`, `frequencies`,
  `default_bus_type`, `default_branch_type`. Future importers (PowerFactory
  `.dgs`, NEPLAN, PSS®E) reuse the same model so a single
  `ImportDefaults` instance can drive all of them.
- **Pandapower importer** (`groundinsight.io.pandapower_import`) with two
  entry points:
  - `from_pandapower(net, *, defaults, voltage_level_kV, network_name=None,
    include_trafos=False) -> Network` — maps `pp.bus` and `pp.line` rows on
    a single voltage level to groundinsight `Bus` and `Branch` objects,
    using `defaults.default_bus_type` / `default_branch_type` and
    `length=length_km`. Switches, ext_grids, sgens and loads are ignored;
    `include_trafos=True` is reserved for a future release. Pandapower
    `in_service=False` propagates to the new `Bus.active` / `Branch.active`
    flag so the imported network plugs straight into the outage / what-if
    layer.
  - `preview_pandapower_import(net, *, voltage_level_kV) -> pl.DataFrame`
    — pre-flight summary listing kept and skipped elements with
    explicit `reason` (`voltage_level_mismatch`,
    `endpoint_off_target_voltage_level`, `endpoint_bus_missing`).
- Public re-exports: `gi.ImportDefaults`, `gi.from_pandapower`,
  `gi.preview_pandapower_import`.
- **Optional dependency**: pandapower is now declared as an optional
  extra. Install with `pip install 'groundinsight[pandapower]'` (or
  `poetry install --extras pandapower`); the core install stays lean.
- **`active` flag on `Bus` and `Branch`** — both Pydantic models now carry
  a boolean `active` field (default `True`). An inactive `Bus` is removed
  from the nodal system entirely; an inactive `Branch` behaves like an
  open circuit (no contribution to the admittance matrix, no
  Norton-equivalent injection from the mutual coupling, branch current in
  the result is zero). The pathfinder skips inactive elements when
  building the adjacency graph, so `define_paths` no longer enumerates
  paths that cross them. Backwards compatible: existing JSON / SQLite
  payloads load with `active=True` for every element.
- **`groundinsight.simulation.outage`** — new sub-module for what-if
  studies built on top of the new `active` flag. Exposes:
  - `Outage` — Pydantic model describing a scenario (named, with
    `disabled_buses` and `disabled_branches` lists).
  - `outage_context(network, outage)` — context manager that flips the
    listed elements to `active=False` for the duration of a `with` block
    and restores them afterwards (including the previous path cache).
  - `run_outage_study(network, fault=..., scenarios=[...])` — runs
    `run_fault` for the base case (optional) and every scenario in one
    call and returns an `OutageStudyResult` aggregating per-scenario
    `res_buses` / `res_branches` DataFrames.
  - `OutageStudyResult.compare_buses(...)` /
    `compare_branches(...)` — long-format Polars DataFrames with absolute
    and relative deltas against a reference scenario (default: the base
    case). Same names are re-exported on the package: `gi.Outage`,
    `gi.run_outage_study`, …
- **`groundinsight.analysis` sub-package** — new home for higher-level
  analysis routines on top of `run_fault`. First inhabitant: an inverse
  determination of the maximum admissible bus rho-f characteristic.
- **`find_max_rho_scaling`** (`groundinsight.analysis.inverse_rho`) —
  given an existing network, an active fault and a set of selected
  buses, log-bisects the largest uniform scaling factor `c` of those
  buses' `specific_earth_resistance` such that the RMS earth potential
  rise at the fault bus stays at or below a user-supplied limit
  `u_max`. Returns `c_max`, the EPR at `c_max`, the per-bus
  `rho_max = c_max * rho_0`, and the iteration count. Honours every
  user-defined `BusType.impedance_formula`, restores the original
  `rho` values via a `finally` block (success or failure). Re-exported
  on the package as `gi.find_max_rho_scaling`.
- **rho-f model inversion** (`groundinsight.analysis.inverse_rho_f`) —
  foundation layer for inverting the canonical rho-f bus model
  `Z(rho, f) = k1*rho + (k2+jk3)*f + (k4+jk5)*rho*f` (the same form
  fitted by `groundmeas.services.analytics.rho_f_model`). Two public
  entry points, both re-exported on the package:
  - `evaluate_max_epr_under_k(network, bus_names, k, *,
    fault_scalings=None, run_fault_kwargs=None) -> Dict[str, float]` —
    overwrites every selected bus' impedance with the rho-f form for
    the given `k = (k1..k5)`, sweeps each bus once as the active fault
    (reusing pre-existing faults at swept buses, otherwise creating
    temporary ones with `fault_scalings`), runs `run_fault` and returns
    the per-bus RMS EPR. Restores bus impedances, drops temporary
    faults, and rebuilds the path cache in a `finally` block.
  - `find_max_rho_f_scaling(network, bus_names, u_limit, k_ref, *,
    c_bounds=(1e-3, 1e3), tol_rel=1e-3, max_iter=60, ...)` —
    log-bisects the largest scaling factor `c` such that
    `k = c * k_ref` keeps the maximum RMS EPR across the swept buses
    at or below `u_limit`. Returns `c_max`, `k_max = c_max * k_ref`,
    the achieved max EPR and the per-bus EPR breakdown at `c_max`.
  - `select_rho_f_from_catalog(network, bus_names, u_limit, candidates,
    *, fault_scalings=None, run_fault_kwargs=None,
    sort_by="max_epr_asc")` — evaluates every entry of a curated
    catalog `{name: (k1..k5)}` and returns a Polars DataFrame with
    columns `name`, `k1..k5`, `max_epr_rms_V`, `admissible` (bool) and
    one `epr_<bus>_V` per swept bus. Default sort puts admissible
    candidates first, ordered by ascending EPR margin. Useful for
    picking the feasible soil/curve from a hand-curated list (e.g.
    `groundmeas` fits per soil class).
  A full Pareto front in ℝ⁵ remains a roadmap item and will land as a
  separate `find_max_rho_f_pareto_front` on top of the same helper.
- **`notebooks/07_inverse_rho_f.ipynb`** — step-by-step demonstration
  of the three rho-f inversion entry points on a small three-bus MV
  line with frequency-dependent excitation.

### Changed

- **`BusDB` / `BranchDB`** schema gains a `active BOOLEAN NOT NULL DEFAULT 1`
  column to mirror the new Pydantic field. `from_pydantic` /
  `to_pydantic` round-trip the value; existing SQLite databases that
  predate this change still load (the column defaults to `True`).
- **Pathfinder graph and solver assembly** filter inactive elements
  (see *Added*). The behaviour is unchanged whenever every bus and
  branch keeps the default `active=True`.

---

## [0.3.2] — 2026-05-07

### Added

- **`groundinsight.set_log_level(level)` helper** — convenience entry
  point for interactive use. Attaches a single `StreamHandler` with a
  simple formatter to the package logger and sets the requested level.
  Idempotent: repeated calls only adjust the level. Default behaviour of
  the library is unchanged (a `NullHandler` is attached on import, no
  output without explicit configuration).

### Changed

- **Minimum Python version raised to 3.14.** `pyproject.toml` now
  declares `python = "^3.14"`; the CI matrix runs only against 3.14
  and the docs / release workflows pin the same version. This aligns
  the dissertation tool family (`groundinsight`, `groundmeas`,
  `groundfield`) on a single supported interpreter. **Breaking** for
  users still on 3.12 / 3.13 — pin to `groundinsight<0.3.2` if you
  cannot upgrade your Python yet.
- **User-facing messages migrated from `print()` to the standard
  `logging` module.** Every call previously printing status, warnings or
  solver errors in `__init__.py`, `network_operations.py`,
  `electrical_network.py` and `models/core_models.py` now goes through
  a per-module `logging.getLogger(__name__)`. Level mapping:
  - `INFO` for status (database session started/closed).
  - `WARNING` for recoverable issues that the user should notice
    (already-started/no-session-to-close, overwriting an existing
    `Bus`/`Branch`/`Fault`/`Source`, missing results when
    aggregating, parallel-coefficient guidance in
    `build_electrical_network`).
  - `ERROR` (with `exc_info=True`) for `numpy.linalg.LinAlgError` raised
    while solving the nodal equation per frequency.

  Callers can silence everything by doing nothing (the default), enable
  console output with `groundinsight.set_log_level("INFO")`, or wire the
  package logger into their own `logging` configuration. Doctests
  continue to use plain `print(...)` as before — they are not library
  output.

---

## [0.3.1] — 2026-05-06

### Changed

- **Impedance evaluation is now cached and vectorised.**
  `utils.impedance_calculator.compute_impedance` no longer calls
  `sympy.sympify` and `sympy.lambdify` on every invocation. Compiled
  functions are memoised with an `lru_cache` keyed on the formula
  string and parameter signature, so all buses sharing a `BusType`
  (and all branches sharing a `BranchType`) reuse the same compiled
  callable. Evaluation across all frequencies happens in a single
  vectorised numpy call instead of a Python loop. The public API of
  `compute_impedance` is unchanged. Expected speed-up for the
  impedance-build phase of `run_fault`: roughly one to two orders of
  magnitude on networks with many buses/branches per type.

### Internal
- Added `_compile_formula(formula_str, param_names)` helper in
  `utils/impedance_calculator.py` exposing the cached compilation
  step, plus a `clear_formula_cache()` function for tests and
  long-running processes that want to release compiled SymPy
  callables.
- (existing) `_compile_formula(...)` + `clear_formula_cache()` …
- Topology test bench extended in `tests/test_topology_and_reduction.py`
  with two frequency-sweep cases (single cable, 20-bus symmetric ring
  with the fault diametrically opposite to the source). Both assert the
  closed form `r(f) = R / sqrt(R² + (ωL)²)` and convergence to 0 for
  rising frequency. New helper
  `_ms_cable_branch_type_freq_dependent` derives constant
  `L_self = M ≈ 1.910 mH/km` from the existing 50 Hz reference values.

### Docs

- `notebooks/02_topologies.ipynb` extended with two new sections:
  a 20-bus symmetric ring (EPR profile assertions: maximum at the
  fault, mirror symmetry, source-side rise) and a frequency sweep
  showing the reduction factor decaying from ~0.385 at 50 Hz to
  ~0.004 at 5 kHz, with a side-by-side comparison against the
  closed-form analytical curve.

---

## [0.3.0] — 2026-04-23

Bug fix for mutual coupling in meshed topologies, new automatic
parallel-path distribution, first MkDocs documentation site, and a complete
CI/release pipeline.

### Added

- `run_fault(..., auto_parallel_coefficients=True)` runs a phase-only
  pre-solve to derive the per-path current share for ring and mesh
  topologies, instead of requiring hand-tuned `parallel_coefficient` values
  on each branch.
- Reference test suite
  (`tests/test_topology_and_reduction.py`) covering reduction factor on
  line, ring and mixed line/ring topologies.
- MkDocs Material documentation site with Installation, Quickstart,
  Concepts, Examples (three notebooks) and an `mkdocstrings`-driven API
  reference. Published automatically to
  <https://ce1ectric.github.io/groundinsight/>.
- `CITATION.cff` for scientific citation metadata.
- `scripts/release.py` — Poetry-invoked release script
  (`poetry run release {patch|minor|major|set X.Y.Z}`) that bumps the
  version in `pyproject.toml`, `src/groundinsight/__init__.py` and
  `CITATION.cff`, commits, tags and pushes.
- `scripts/generate_third_party_licenses.py` — regenerates the
  third-party license report on release.
- GitHub Actions workflows:
  - `ci.yml` — pytest matrix on Python 3.12 and 3.13, coverage report.
  - `docs.yml` — `mkdocs gh-deploy` on push to `main`.
  - `release.yml` — build → publish to PyPI via OIDC Trusted Publishing
    → create GitHub Release with auto-generated notes, on tag `v*`.

### Changed

- `README.md` rewritten: new badges, feature list including ring/mesh
  support, quickstart, model overview with math, mermaid workflow
  diagram, link to the docs site.
- `.gitignore` extended to cover AI-assistant context (`CLAUDE.md`,
  `.claude/`), regenerated notebook and test artefacts
  (`notebooks/grounding.db`, `notebooks/network.json`,
  `tests/test_grounding.db`) and the third-party license report.

### Fixed

- **Mutual-coupling direction in meshed topologies**: the Norton
  equivalent current injected along the path from source to fault now
  uses the path-derived direction (Variant A) instead of an
  index-based heuristic. The old behaviour produced wrong EPR and
  reduction factors on rings and meshes.
- Math rendering in the Jupyter notebooks on the docs site: replaced
  the Markdown-ambiguous `*` with `\cdot` inside the `$...$` blocks of
  the low-voltage example, so `mkdocs-jupyter`'s Markdown parser no
  longer eats the multiplication signs as emphasis markers.

### Internal

- Added MathJax 3 configuration (`docs/javascripts/mathjax.js`)
  supporting both `\(...\)` / `\[...\]` (arithmatex) and
  `$...$` / `$$...$$` (notebooks) delimiters, with re-typesetting on
  Material's instant-loading navigation.
- Consistency checks in the Y-matrix assembly
  (`_construct_Y_matrices`) to catch dimension and symmetry bugs
  earlier.
- `utils/impedance_calculator.py` hardened against missing symbols and
  case-insensitive `nan` strings (open-ended branches).

---

## [0.2.0] — 2024-12-07

First PyPI release with the full object model and solver.

### Added

- Public API: `create_network`, `create_bus`, `create_branch`,
  `create_source`, `create_fault`, `run_fault`.
- Pydantic v2 data model: `Bus`, `Branch`, `Fault`, `Source`,
  `Network`, `BusType`, `BranchType`, `Path`, `Result*`,
  `ComplexNumber`.
- Electrical network solver: nodal-admittance assembly per frequency,
  SciPy sparse LU (`splu`), mutual-coupling Norton equivalents,
  reduction factor and grounding impedance computation.
- DFS-based path finder between source and fault buses.
- SQLite persistence via SQLAlchemy (`save_/load_network`) and
  JSON import/export via Pydantic.
- Polars-DataFrame accessors `res_buses`, `res_branches`,
  `res_all_impedances`.
- Matplotlib helpers for EPR, branch-current and bus-current bar
  plots.
- Three example notebooks: `simple`, `CIRED`, `low_voltage_network`.

## [0.1.2] — 2024-12-05

Development release. See the git history for details.

## [0.1.1] — 2024-12-01

Development release. See the git history for details.

## 0.1.0 — 2024-12-01

Initial development release. Not installable via PyPI in the current
form — superseded by 0.2.0.

---

[Unreleased]: https://github.com/Ce1ectric/groundinsight/compare/v2026.12.4...HEAD
[2026.12.4]: https://github.com/Ce1ectric/groundinsight/releases/tag/v2026.12.4
[2026.12.3]: https://github.com/Ce1ectric/groundinsight/releases/tag/v2026.12.3
[2026.12.2]: https://github.com/Ce1ectric/groundinsight/releases/tag/v2026.12.2
[2026.12.1]: https://github.com/Ce1ectric/groundinsight/releases/tag/v2026.12.1
[2026.12.0]: https://github.com/Ce1ectric/groundinsight/releases/tag/v2026.12.0
[2026.11.1]: https://github.com/Ce1ectric/groundinsight/releases/tag/v2026.11.1
[2026.11.0]: https://github.com/Ce1ectric/groundinsight/releases/tag/v2026.11.0
[0.6.0]: https://github.com/Ce1ectric/groundinsight/releases/tag/v0.6.0
[0.5.0]: https://github.com/Ce1ectric/groundinsight/releases/tag/v0.5.0
[0.4.0]: https://github.com/Ce1ectric/groundinsight/releases/tag/v0.4.0
[0.3.2]: https://github.com/Ce1ectric/groundinsight/releases/tag/v0.3.2
[0.3.1]: https://github.com/Ce1ectric/groundinsight/commit/28db80d1092d8e143b6a63f22979bd6e7d7c3d0e
[0.3.0]: https://github.com/Ce1ectric/groundinsight/releases/tag/v0.3.0
[0.2.0]: https://pypi.org/project/groundinsight/0.2.0/
[0.1.2]: https://pypi.org/project/groundinsight/0.1.2/
[0.1.1]: https://pypi.org/project/groundinsight/0.1.1/

---

## Roadmap

Feature ideas and scheduled work. Graduate an item from here into the
appropriate category of `[Unreleased]` once it is implemented and ready
for release.

### Scope boundary

`groundinsight` is a **reduced-model** solver for networked grounding
systems: nodal admittance assembly in the frequency domain, driven by
formula-based or tabulated impedance values. PDE/FEM field computation
is an **explicit non-goal** — it belongs in a companion package
`groundfield` that depends on `groundinsight` and produces reduced
models (impedance tables, multi-port Z matrices, `Network` objects)
which `groundinsight` consumes. The roadmap below is organised around
that split: the "bridge" items below define the data-exchange surface
between the two packages.

### Near term — bridge to `groundfield`

These items define the data-exchange surface between field-level
computations in `groundfield` and circuit-level solves in
`groundinsight`. The first work package (AP 1) of the dissertation
drives the priority.

- **Two-layer `SoilModel`** — dedicated Pydantic model with `rho_1`,
  `rho_2` and `h_12` fields, recognised as symbols by the formula
  evaluator (`rho1`, `rho2`, `h` in
  `utils/impedance_calculator.py` and `utils/validations.py`).
  Backwards compatible: single-layer behaviour when only `rho` is
  given. Shared type with `groundfield`.
- **`ImpedanceTable` as an alternative to formula strings** — accept
  `Dict[Tuple[rho, f], ComplexNumber]` or a user callback on
  `BusType` / `BranchType` alongside the existing SymPy formula path.
  Primary use case: ingest FEM-computed impedances from `groundfield`
  without pressing them into a closed-form formula.
- **Multi-port impedance matrix export (`Z_ON`)** — function
  `Network.impedance_matrix(f)` returning the full multi-port Z matrix
  of the grounding subsystem for a chosen set of terminal buses. This
  is the return channel: a field solution in `groundfield` can be
  reduced to a multi-port representation that `groundinsight`
  produces or consumes through the same interface.
- **Parametric TN-Ortsnetz builder** (new module
  `src/groundinsight/simulation/tn_builder.py`) — constructs a
  `Network` from structural parameters (number of family houses,
  small / medium commercial connections, cable-distributor quota,
  topology class). Directly supports the AP 1 parameter grid
  (5 / 10 / 30 / 80 / 200 × …).
- **Parameter-sweep runner** (`src/groundinsight/simulation/sweep.py`)
  — sweeps over `rho`, soil-layer thickness, network size, fault
  location and frequency; returns a long-format Polars DataFrame.
  Matches the AP 1 investigation programme.
- **Touch-voltage result type** — `ResultTouchVoltage` plus
  `Network.res_touch_voltages()`. Initial implementation uses a simple
  analytical surface-potential model in layered earth; higher-fidelity
  surface potentials come from `groundfield` via `ImpedanceTable`.

### Near term — external network import

Building grounding networks by hand is the single most time-consuming
step in any case study. Re-using existing distribution-network models
from established power-system tools eliminates that work and makes
`groundinsight` directly applicable to real network data. The two
priority importers below cover the dominant tools in the German
distribution-network space.

- **`pandapower` importer** — new module
  `src/groundinsight/io/pandapower_import.py` exposing
  `from_pandapower(net, *, defaults: ImportDefaults) -> Network`. Maps
  pandapower `bus`, `line`, `trafo` (and optionally `switch`,
  `ext_grid`) tables to `groundinsight` `Bus` and `Branch` objects.
  Required user-supplied defaults: `rho`, `frequencies`, default
  `BusType` and `BranchType` (impedance formulas), plus a
  per-`std_type` override map for cable shields / overhead PEN
  conductors. Length is taken from `line.length_km`; transformer
  branches default to a configurable star-point impedance formula.
  Round-trip example notebook under `notebooks/import_pandapower.ipynb`.
  *Shipped — `gi.from_pandapower`, `gi.ImportDefaults`,
  `gi.preview_pandapower_import`. The PowerFactory paths below are
  still open.*
- **PowerFactory importer** — new module
  `src/groundinsight/io/powerfactory_import.py` with two ingestion
  paths:
  - **`.dgs` export** (preferred, no PowerFactory installation needed)
    — `from_powerfactory_dgs(path, *, defaults)` parses the
    PowerFactory data-grid CSV/XML export and emits a `Network`.
  - **Live PowerFactory Python API** —
    `from_powerfactory(app, *, defaults)` for users running
    `groundinsight` next to a PowerFactory session
    (`powerfactory.GetApplication()`); kept behind a soft import so
    the dependency stays optional.
  Both paths share the same `ImportDefaults` schema as the pandapower
  importer.
- **`ImportDefaults` Pydantic model** — common schema for all
  importers: `rho`, `frequencies`, default `BusType` / `BranchType`
  references, per-element-type overrides, and a hook for
  user-supplied resolver callbacks (`resolve_bus_type(row) ->
  BusType`). Lives in `src/groundinsight/io/__init__.py` so future
  importers (DIgSILENT NEPLAN, PSS®E raw files) reuse it.
- **CLI / notebook helper** —
  `groundinsight.io.preview_import(net, defaults)` returns a Polars
  DataFrame summarising which buses and branches will be created and
  which elements were skipped (with reason), so users can validate
  the mapping before committing to a full network build.
  *Shipped as `gi.preview_pandapower_import`.*

### Near term — other

- **Codecov / Coveralls integration** — upload coverage from CI and
  show a PR diff badge; currently the XML report is only uploaded as
  a workflow artifact.
- **`CITATION.cff` validation in CI** — `cff-validator` step to catch
  broken metadata before a release is cut.
- **Release-notes template** — the GitHub Release body is currently
  auto-generated from PR titles, which reads rough. Either a manual
  `release_notes/vX.Y.Z.md` workflow or a `release-drafter` config
  would give cleaner user-facing notes. (Partially addressed by the
  new `CHANGELOG.md` flow.)

### Medium term

- **`MeasurementScenario` abstraction** — model the earthing
  measurement (auxiliary electrode at distance `d`, measurement-loop
  source) as a first-class object instead of an ad-hoc `Fault`. Lets
  the AP 1 reference-case studies (variation of auxiliary-electrode
  position) be expressed without notebook scaffolding.
  Add a measurement setup with current injection into the power system to the neighbour bus. Add a comparing function of real earthfault to, measurement with auxiliary electrode and current injection to the neighbour substation, to understand systematic errors. 
- **Optional bus geometry (`position_xy`)** — no hard dependency, but
  enables Carson distance calculations and map-style visualisations.
  Must stay optional so existing networks keep working.
- **Plot refactor**: the matplotlib helpers are one-shot bar plots.
  Extract an optional Plotly backend so results can be explored
  interactively in notebooks and embedded in the docs site.
- **REST/HTTP API surface** — the empty `src/groundinsight/api/`
  package was reserved for this. Likely FastAPI-based, exposing
  `run_fault` and the `res_*` accessors. Decide scope (thin RPC vs.
  job-oriented) before writing code.
- **Performance**: parallelise the per-frequency solve in
  `ElectricalNetwork.solve_network` with `concurrent.futures`
  (threads are enough — the work is in SciPy's native sparse LU,
  which releases the GIL). Roadmap item in the README.

### Long term

- **Kron reduction / multi-port model reduction** — eliminate
  internal buses and emit a reduced-port Z (or Y) matrix. This is the
  `groundinsight`-side counterpart of the dissertation's AP 2: once a
  large reference network exists, reduce it to a transferable model
  class.
- **Time-domain extension** — convert frequency-domain results into
  transient EPR / branch-current waveforms via inverse FFT, given a
  user-supplied fault-current time function. Needs design work on how
  to spec the input and what assumptions (linearity, bandwidth) to
  guard.
  *Shipped — `gi.TransientStudy` with `solver="fft"` for exactly this,
  and `solver="state_space"` beyond it.*
- **Typed impedance DSL** — replace SymPy formula strings with a
  small typed expression tree so units and argument domains can be
  checked at construction time. Would also let the docs site render a
  formula catalogue automatically.
- **Grey-box measurement identification** — given a measurement
  data set (e.g. from `groundmeas`), estimate bus grounding
  impedances and coupling parameters. Likely lives in a dedicated
  identification package or in `groundmeas` itself; the hook on the
  `groundinsight` side is the `ImpedanceTable` interface listed under
  the `groundfield` bridge.

### From the audit passes (2026-05 – 2026-07)

Open items raised by the audit passes, de-duplicated across passes.
Items the passes proposed and that have since shipped are not repeated
here — they are in `[Unreleased]` or in an earlier version section. The
verbatim per-pass roadmap blocks are preserved in
`docs/audit-log.md`, Part 4.

**Safety assessment — the missing half of a grounding study.** 0.5.0 added
the equipment-integrity side (thermal limits for conductors and nodes);
person safety is still unassessed.

- `Network.res_touch_voltages()` and `ResultTouchVoltage`, then a thin
  `assess_touch_voltage(t_clearing_ms, standard="EN50522"|"IEEE80")`
  returning the admissible limit and a pass/fail flag per bus. Initial
  implementation from a simple analytical surface-potential model in
  layered earth; higher-fidelity surface potentials come from
  `groundfield` through `ImpedanceTable`. This is the single most useful
  safety-engineering deliverable on top of the present steady-state
  solver.
- **Mechanical (electrodynamic) limits** — `F ∝ i_p²` between parallel
  conductors, the deliberate second step after the thermal check.
  Needs conductor geometry (spacing, support distance), which the nodal
  model does not carry today.

**Modelling.**

- **PEN-conductor-aware `BranchType`** — `BranchType` distinguishes only
  `grounding_conductor: bool`. In a TN-Ortsnetz the PEN sits in parallel
  with the cable shield and the soil; modelling it explicitly
  (`pen_impedance_formula`) gives a cleaner reduction-factor split for
  low-voltage networks. Directly relevant to AP 1 of the dissertation.
- **`Network.frequencies` as a `tuple[float, ...]`** — a tuple plus the
  existing validator makes the network hashable, which is what the
  pathfinder cache key wants; it currently keys on a network fingerprint
  because `List[float]` is unhashable.
- **`gi.PathfinderConfig(cache_scope="per_network"|"global"|"none")`** —
  make the cache-scope decision explicit rather than a property of the
  module-level dictionaries.

**Convenience factories** — each of these removes notebook boilerplate
that the example notebooks currently carry by hand.

- **`Source.from_waveform(waveform, frequencies)`** — do the FFT once for
  a Thevenin source instead of forcing the user to assemble a
  per-frequency `voltage` dict.
- **`gi.waveforms.from_array(t_samples, values)`** — wrap a measured
  fault-current trace (e.g. from a digital fault recorder) into the
  `Callable[[np.ndarray], np.ndarray]` contract via `np.interp`.
- **`gi.TransientStudy.from_steady_state(network, fault_name)`** —
  pre-populate a transient study from the most recent `run_fault` result
  on the same network, copying fault scalings and the observation set.
- **`gi.from_pandapower_multi_voltage(net, defaults_map)`** — take a
  `Dict[float, ImportDefaults]` and produce one `Network` per voltage
  level (or one combined network once transformer branches land). Closes
  the gap to the AP 1 case studies that span 110 / 20 / 0.4 kV.

**Diagnostics.**

- **`Network.verify_steady_state_match(transient_result)`** — promote the
  manual cross-check in `test_state_space_matches_fft_on_lti_network` to a
  public diagnostic, so a user can validate a new transient setup against
  the per-frequency phasor solve.
- **`gi.diagnose(network)`** — one-call health check: stale
  `network.paths`, duplicate frequencies, missing impedance formulas,
  untyped branches, the inverse-`ρ` bus mismatch. Useful before each
  `run_fault` in a long notebook.

**Performance.**

- **Parallel per-frequency solve** — a `ThreadPoolExecutor` over the
  frequency loop in `solve_network`. SciPy's `splu` releases the GIL, so a
  near-linear speed-up is realistic for a harmonic study over 10–30
  frequencies. Low effort, high payoff. (Also listed under *Medium term*.)

**Cross-repo toolchain** (`groundfield` field solver, `groundinsight`
reduced network, `groundmeas` measurement store).

- **ADR for the `show_versions` return shape** — `gi.show_versions()`
  shipped in 0.5.0, but the key set must be pinned across
  `gf.show_versions()` and the planned `gm-cli doctor` before the other
  two implement it, so one dashboard or CI pipeline can consume all
  three. Tie to `ADR-0013` in `groundfield`.
- **`gi.cross_repo` namespace and `docs/cross-repo.md`** — one page
  naming the three packages and their data-flow contracts (`ρ(f)` fit
  handoff, `multilayer_soil_model` bridge, planned
  `Measurement → ImpedanceTable` exporter), which currently live in three
  separate `CLAUDE.md` files. Blocked on `ADR-0013`.
- **`gi.audit_apply(report_path)`** — read a Markdown audit report and
  insert its bullets into the matching section of `[Unreleased]`.
  Seventeen passes of hand-merging is the argument for it; the
  `docs/audit-log.md` split in 0.5.0 is the argument against, since the
  destination is no longer a single file.
- **`gi.docs.assert_api_pages_exist`** — walk `__all__` and assert every
  public symbol has at least one mkdocstrings `:::` directive under
  `docs/api/`. Companion to the `mkdocs build --strict` check.
- **`gi.connectors.dashboard_state`** — a serialisable state object so a
  future dashboard can resume a notebook session.
- **`docs/api/database.md` sub-section for `gi.show_versions()`** — the
  helper is in `__all__` but has no rendered docs page entry.

### From the 2026-09-08 review (audit pass 18)

Implemented by the pass-18 series that is recorded under *Security*,
*Fixed*, *Changed*, *Added* and *Docs* of `[Unreleased]`. What the series
deliberately left open is carried forward into the 2026-11-07 work packages
below:

- the two follow-up de-duplications the integration exposed — one
  reachability search instead of `transient._sources_reaching_fault` next to
  `Network.sources_reaching`, one passivity mask instead of two
  (→ WP 6);
- the residual JSON risk of plain float fields outside `ComplexNumber`
  that are not covered by the RFC-8259-safe encoding (→ WP 5, project file);
- a fresh `poetry lock` after the Python floor change (→ WP 4);
- the nine documentation chapters and the Diátaxis navigation (→ WP 9).

### From the 2026-11-07 review (audit pass 19)

Implemented in this release and recorded under `[Unreleased]`: work packages
0–10 of the review -- the pass-18 series, no silent wrong result, the
EN 50522 quantities, the transient phase split, the sparse kernel and the
study sessions, supply chain and CI, the API and service-layer
prerequisites, the architecture steps, standards and lint gates, calendar
versioning, the documentation, and phase 0 of the graphical interface.
Carried forward:

**Model fidelity.**

- The pandapower import derives the phase impedance as `Z_red = Z_pp −
  Z_m²/Z_s` (`ImportDefaults.derive_phase_impedance`) instead of `R₁ + jX₁`,
  now that the coupled solve rebuilds `Z_pp` from it. (Thévenin loop current
  and the coupled solve: done, see `[Unreleased]`.)
- Eight further reference cases through `run_fault`: uniform and asymmetric
  ring split, long feeder against the ladder limit, Thévenin single line,
  superposition of two sources, resistive DC chain, the ladder cases through
  the solver, a coupled uniform ring.
- Capacitances as shunt admittances with a voltage-driven fault: the voltage
  profile along long lines and the resonance of harmonics in the residual
  current of an isolated or resonant-earthed system (today the charging
  currents are impressed, and the current spectrum of a neutral-point
  element is an input), with the zero-sequence data of transformer and coil
  that this needs. Neutral-point elements in the transient solvers.

**Scale.**

- Array-backed result objects (P5c): they now dominate a large run (0.2–0.3 s
  of 0.53 s on a 4000-bus ring) and a sweep step (45–58 %).
- A solve session for `run_sweep` once the result objects are cheap (a
  bit-identical prototype saved 11–24 % per point).
- Vectorised formula evaluation in the network build, provided it stays
  bit-identical to the per-element evaluation that `input_digest` relies on.

**API and naming.**

- The `bus_response` frames still call the driving-point impedance
  `Z_G_Ohm`; rename it to `Z_E_Ohm` with a deprecation period, as
  `res_fault` names it.
- The frequency rules exist a second time in `io/defaults.py`.

**Earthing characteristics.**

- Electrode couplings over the frequency. The matrix holds the resistances at
  direct current. In two layers of 100 and 500 Ω·m the coupling at 250 Hz differs
  from them by up to 9 % for electrodes 300 m apart, at 1 kHz by up to 25 %.
- Recompute the characteristics of the example project
  `docs/examples/ortsnetzstation_5_haeuser.json` and the electrode presets of
  the standard library (`scripts/build_standard_bus_types.py`) with the
  released groundfield 2026.11.0; their provenance names the pre-release
  0.15.0.

**Graphical interface.**

- Phase 1: adding and pasting elements, a network graph, a session that
  survives a page reload, the remaining studies (`find_max_rho_f_scaling`,
  `TransientStudy`) as jobs, packaging with signed Windows and notarised
  macOS builds.
- The server variant (FastAPI with its own front end, single sign-on for
  the internal deployment, a public demo) on the REST-ready DTOs of
  `groundinsight.api`.
- Report upstream: with NiceGUI 4.0 and AG Grid 36 the browser drops
  `rowClicked` events (circular context); the GUI works around it.

**Repository and CI.**

- Register the `lint` job as a required status check so that it blocks
  merges.
- Strict warning filters for the GUI test suite as in the library suite, and
  the remaining local `simplefilter("ignore")` blocks of the tests (68 in 22
  modules) asserted or acknowledged by name.

### Explicit non-goals

- **PDE / FEM field computation**. The 3-D field solve (potential
  function φ(x, y, z, f), surface potentials, current distribution
  in the soil) is out of scope for `groundinsight`. It will live in
  a dedicated companion package `groundfield`, developed separately,
  with a one-way dependency on `groundinsight` for shared data types
  (`SoilModel`, `ComplexNumber`, `Network`). The bridge in both
  directions is the `ImpedanceTable` / `Network.impedance_matrix`
  surface listed under *Near term — bridge to `groundfield`*.
- **Mesh generation and 3-D visualisation** (gmsh, meshio, pyvista,
  VTK). Same reasoning — these belong in `groundfield`, not here,
  because they pull in heavy native dependencies that the
  reduced-model user of `groundinsight` should not be forced to
  install.
