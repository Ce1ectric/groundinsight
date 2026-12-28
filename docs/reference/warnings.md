# Warnings and diagnostics

`groundinsight` reports a condition that changes how a result must be read —
a heuristic phase-current split, a frequency the input does not cover, a
reactance that has no meaning at 0 Hz — as a **warning with a stable code**,
not as a log line. This page lists every code the package can produce: the
warning class it is raised with, its severity, the elements it names, when it
is raised and what to do about it. A test compares the page with the source
code in both directions, so a code cannot be added without a row here.

## How a diagnostic reaches you

Every package warning is an instance of a subclass of
`gi.GroundinsightWarning` (itself a `UserWarning`) and carries three fields
next to its message:

| Field | Meaning |
|---|---|
| `code` | stable upper-case identifier; programs branch on it, never on the message text |
| `severity` | `info`, `warning` or `error` (only the pre-flight check produces `error`) |
| `elements` | the network elements concerned, as `(kind, name)` pairs, e.g. `("branch", "K2")`; kinds are `bus`, `branch`, `source`, `fault`, `bus_type`, `branch_type`, `network` and `switch` (a pandapower switch, by its import label) |

Where you find them:

- **During a solve.** `gi.run_fault` and `gi.solve` collect every package
  warning of the run into `Result.diagnostics`, a list of `gi.Diagnostic`
  records with `code`, `severity`, `category`, `message` and `elements`. The
  record is made even when the warning is filtered out or shown only once, so
  the result always carries its full set; `Network.res_fault` counts them in
  `n_diagnostics`. `gi.run_fault_sweep` does the same for all its fault
  locations together, in `FaultSweepResult.diagnostics`.
- **Around any other call** (importing, creating elements, a thermal check,
  a transient study), collect them yourself with
  `groundinsight.diagnostics.collecting()`:
  `with collecting() as records: ...`. The collection is per thread and per
  asyncio task, so two runs in parallel never see each other's records.
- **Before a solve.** `gi.check_network(net)` returns the problems of a
  network as `gi.Diagnostic` records without raising; its codes are listed
  [below](#codes-of-the-pre-flight-check).
- **In a front end.** The service layer `groundinsight.api` passes the
  records on unchanged as `DiagnosticDTO` (code, severity, category,
  elements, message).

A worked example of all four: [Diagnostics, logging and warnings](../howto/diagnostics.md).

As Python warnings they also follow the usual machinery: `warnings.simplefilter("error", gi.ModelAssumptionWarning)`
turns a category into an exception (useful in CI),
`python -W error::groundinsight.DCLimitWarning` does the same from the command
line, and `logging.captureWarnings(True)` routes them into logging. Renamed
parameters and deprecated attributes raise Python's own `DeprecationWarning`,
which has no code.

## Warning classes

| Code | Category | Severity | Elements | Raised when | What to do |
|---|---|---|---|---|---|
| `GROUNDINSIGHT` | `GroundinsightWarning` | warning | – | Default code of the base class (a `UserWarning`); every package warning is an instance of it. The package raises its subclasses with their own codes. | Filter or catch `gi.GroundinsightWarning` to handle all package warnings at once. |
| `MODEL_ASSUMPTION` | `ModelAssumptionWarning` | warning | – | Default code of the class for results that rest on a modelling assumption or heuristic; the package raises it with the specific codes below. | Read the specific code. |
| `INPUT` | `InputWarning` | warning | – | Default code of the class for input that is incomplete or inconsistent but can be solved; the package raises it with the specific codes below. | Read the specific code. |
| `FREQUENCY_ORDER` | `NetworkFrequencyOrderWarning` | warning | – | `Network.frequencies` is not strictly increasing. The order is kept, but the FFT transient solver maps spectral bins by position. | Sort the list, unless the order is intended. |
| `DC_LIMIT` | `DCLimitWarning` | warning | – | An impedance formula is evaluated at 0 Hz and the limit needs a decision: it has a **pole** (modelled as an open circuit — right for a series capacitance), it **converges only slowly** (the value reached is an approximation of the limit, e.g. `sqrt(f)` or `log(f)` terms), it carries a **finite reactance** (the 0 Hz bin takes the real part and drops the reactance), or it is **zero** (an ideal short: modelled with a stand-in of √ε times the smallest other impedance of the network). Only what is calculated at 0 Hz is affected. | Write reactances as `j*2*pi*f*L` so they vanish at DC; state a known DC value as a term without `f`; give an ideal bond a small resistance or merge its two buses. See [Formula syntax: direct current](formula-syntax.md#direct-current-f-0). |
| `TRANSIENT_MODEL` | `TransientModelWarning` | warning | – | The transient model is narrower than the input: the **FFT window ends while the response still rings** (the tail wraps around), stations have **no path to earth at 0 Hz** (capacitive electrodes), so the FFT solver leaves out the constant component, the active fault carries **scalings other than 1** (both solvers use the waveform as the literal injection), or a branch has **\|M_mutual\| > L_self** (almost always a unit slip). | Lengthen `t_end` or pass `zero_pad=True`; scale the waveform itself; check the units of the RLC formulas. |

## Codes raised during a solve

These are raised by `gi.run_fault` and `gi.solve` and stored in
`Result.diagnostics`. A transient study raises `PHASE_PROXY` and
`SOURCE_WITHOUT_PHASE_PATH` as well, for the same reasons; its result stores no
diagnostics. `gi.run_fault_sweep` raises each of them once for all its fault
locations. It defines no fault: where the table says "the fault", its record
names the fault buses concerned, or none if it holds for all of them
(`SCALINGS_INCOMPLETE`). The record of `ELECTRODES_CLOSE` names the fault buses
only, not the electrodes.

| Code | Category | Severity | Elements | Raised when | What to do |
|---|---|---|---|---|---|
| `PHASE_PROXY` | `ModelAssumptionWarning` | warning | the branches concerned, the voltage sources, the fault | Branches without a `phase_impedance_formula` decide the result: the phase network is meshed (a ring, parallel cables) and the phase current is split with proxy impedances (the screen self impedance, or the length), or a voltage source feeds the fault and its current follows from them, in a radial network as well. Broken screens are named. | Declare `phase_impedance_formula` on the branch types — the reduced phase impedance, see [Phase impedance for rings and meshes](../howto/types-from-datasheets.md#phase-impedance-for-rings-and-meshes) — or, instead of the voltage source, enter a known fault current as a current source. |
| `THEVENIN_COUPLING` | `ModelAssumptionWarning` | warning | the voltage sources | Only in the deprecated `phase_current_mode="paths"`: a Thévenin (voltage) source away from the fault bus reaches the fault while a coupled branch has a mutual impedance. The coupling is driven by the source's Norton current instead of its loop current; in the reference cases the EPR came out 6–38 % too low, i.e. unconservative. The default mode solves the loop current and does not raise it. | Use the default `phase_current_mode="auto"`. |
| `SCALINGS_INCOMPLETE` | `InputWarning` | warning | the fault | `Fault.scalings` is a non-empty mapping that misses network frequencies; those are scaled with 1.0 (full contribution). Once per run. Also reported by `gi.check_network`. | Give every network frequency a scaling; `0.0` excludes a frequency. Leaving `scalings` out means 1.0 everywhere, without a warning. |
| `SOURCE_FREQUENCY_GAP` | `InputWarning` | warning | the source | A source that reaches the fault has no value at some network frequencies and contributes 0 A there. Once per source and run. Also reported by `gi.check_network`. | Complete `Source.values`, or accept the gap deliberately. A source with a value at *no* network frequency is an error (`ValueError`). |
| `SOURCE_WITHOUT_PHASE_PATH` | `ModelAssumptionWarning` | warning | the source, the fault | A source reaches the fault through the earthing network but has no phase-conductor connection to the fault bus. Its current is still injected, as if it returned entirely through soil and screens, of which the screens carry their galvanic share alone. For a voltage source that is the current its EMF drives through `Z_src`, soil and screens. | Check the topology and the `active` flags; a phase path needs branches that carry a phase conductor. |
| `FAULT_AT_FEEDING_BUS` | `ModelAssumptionWarning` | info | the fault, the fault bus | The fault sits on the bus of every source that feeds it: the fault current closes through that station's own earthing back to the source, nothing is injected into the earthing network, and `U_E`, the earth current `I_E` and the reduction factor `r` are 0. `Z_E` is still the driving-point impedance. Recorded in `Result.diagnostics` only (`groundinsight.diagnostics.note`), never raised as a Python warning. | Nothing to fix for the station itself; to study what the surrounding network sees, place the fault at another bus or add the other infeeds. |
| `EARTH_CURRENT_EXCEEDS_FAULT_CURRENT` | `ModelAssumptionWarning` | info | the fault | With neutral-point elements the reduction factor of the fault exceeds 1: the currents that feed the fault (charging currents, coil current) cancel in the fault current but return to different buses of the earthing network, so the fault current is not the current that loads it. Recorded in `Result.diagnostics` only, never raised as a Python warning. | Nothing to fix. Read `gi.earth_current_contributions(network, fault)` for the current and the reduction factor of every feeding bus; see [Capacitive currents](../explanation/capacitive-currents.md#above-one). |
| `EARTHING_IMPEDANCE_UNDEFINED` | `ModelAssumptionWarning` | warning | the fault, the fault bus, the buses of its earthing group | No bus connected to the fault bus through screens has an electrode, or the fault bus reaches the earthing network only through a Thévenin loop: `z_earthing` and `Z_G` are `None`. | Give the earthing group an electrode; a Thévenin loop is not an earthing impedance. |
| `ELECTRODES_CLOSE` | `ModelAssumptionWarning` | info, from 5 % on warning | the fault, the buses with the electrodes, the most important first | The electrodes stand so close together that the current of each raises the potential at the others through the soil, and the network has no [coupling](../explanation/soil-coupling.md) for them. It estimates the effect from the electrode currents, the distances along the lines and the specific earth resistance: from 2 % of `Z_E` on it is recorded in `Result.diagnostics`, from 5 % on raised as a warning. The message has the estimates for `Z_E` and `U_E`; the result is not changed. | Have groundfield calculate these electrodes together and enter their coupling (`groundfield.adapt`), see [Electrodes in the same soil](../explanation/soil-coupling.md). Two electrodes a few metres apart are often one that was entered twice. |
| `TOUCH_FACTORS_NOT_USED` | `ModelAssumptionWarning` | info | the buses | Buses with a touch or transfer factor belong to an [electrode coupling](../explanation/soil-coupling.md#touch-voltages). The factors hold for an electrode that stands alone, so `U_vT` and `U_transfer` of these buses are left empty. Recorded in `Result.diagnostics`; `gi.check_touch_voltages` raises it as a warning. | Take the touch voltages from the field: `groundfield.touch_voltages`. |
| `CHARACTERISTIC_EXTRAPOLATED` | `ModelAssumptionWarning` | warning | the bus | A bus's earthing characteristic (its own, or its type's) is evaluated at a specific earth resistance or a frequency outside its grid. Impedance and touch factors are continued from the edge cell (a power law in rho and f; touch factors clipped at 0; at or below 0 Hz the lowest grid frequency). Once per bus and run. Also reported by `gi.check_network`. | Extend the table over the network's resistivities and frequencies, e.g. a groundfield sweep over a wider rho range. |
| `PARALLEL_COEFFICIENT_DEFAULT` | `ModelAssumptionWarning` | warning | the sources | Legacy mode `phase_current_mode="paths"`: a source reaches the fault over several paths whose `parallel_coefficient` is left at the default, so each path carries the full current. | Use the default mode `"auto"`, or set the coefficients. |

`DC_LIMIT` and `FREQUENCY_ORDER` can appear in `Result.diagnostics` as well, when an
impedance is evaluated during the run; see [Warning classes](#warning-classes).

`gi.run_sweep` and `gi.run_outage_study` solve many faults and raise the warning
`ELECTRODES_CLOSE` once, for the case with the largest change.
`gi.find_max_rho_scaling` and `gi.find_max_rho_f_scaling` do not raise it: the values
they try on their way say nothing about the network. `gi.run_fault` does.

## Codes raised outside a solve

These are raised by the function named in the row; collect them with
`collecting()` around the call.

| Code | Category | Severity | Elements | Raised when | What to do |
|---|---|---|---|---|---|
| `SOURCE_FREQUENCY_OUTSIDE_NETWORK` | `InputWarning` | warning | the source | `create_source`, `create_voltage_source` or `Network.add_source` get values at frequencies the network does not solve; they are ignored. Also reported by `gi.check_network`. | Add the frequency to `Network.frequencies`, or drop the value. |
| `FAULT_LOCATIONS_FAILED` | `InputWarning` | warning | the fault buses | `run_fault_sweep`: a fault at these buses has no solution because `run_fault` would refuse it — the bus is inactive, no electrode defines its potential, the feeding elements of several voltage levels reach it. They are missing from the table; `FaultSweepResult.failures` has the reason for each. | Correct the network, pass `voltage_level=`, or leave these buses out with `buses=`. |
| `THERMAL_DATA_INCOMPLETE` | `InputWarning` | warning | the branches or buses, the fault | `check_conductor_limits` / `check_node_limits`: a type declares half of its thermal data (a material without a cross-section, or the reverse), so `within_limit` is null for it. | Declare both, or neither. |
| `THERMAL_DC_EXCLUDED` | `ModelAssumptionWarning` | warning | the branches or buses, the fault | The 0 Hz component is left out of the adiabatic check, because `m` already carries the DC content of an alternating fault current. A genuine direct current during T_k adds about I_dc² to I_th²; the message quotes the increase. | If a direct current really flows during the fault (DC railway, rectifier), check with the increased I_th. |
| `TOUCH_FACTORS_MISSING` | `InputWarning` | warning | the fault | `check_touch_voltages`: no bus of the result has a tabulated touch factor, so every `U_vT_V` is null -- not a passed check. Where factors are there but not used, `TOUCH_FACTORS_NOT_USED` (above) comes instead. | Give the station buses an earthing characteristic with `k_touch` and run the fault again. |
| `SC_KAPPA_MIXED` | `ModelAssumptionWarning` | warning | the sources, the fault | `resolve_fault_sc_characteristics`: the sources feeding the fault have different R/X; the non-linear IEC 60909 factors are applied once, with the aggregated κ. | Use the transient solver for an exact result with mixed R/X. |
| `SC_DATA_INCOMPLETE` | `InputWarning` | warning | the sources, the fault | `resolve_fault_sc_characteristics`: sources that carry part of the current have no IEC 60909 data; κ is that of the others. | Set `i_k_a`, `r_to_x` or `kappa` on every source. |
| `SC_KAPPA_MISSING` | `InputWarning` | warning | the buses | `read_shortcircuit_results`: neither `ip_ka` nor a usable R/X is available for a bus. | Complete the zero-sequence data in pandapower (`x0x_max`, `r0x0_max`, `r0_ohm_per_km`, …). |
| `SC_KAPPA_OUT_OF_RANGE` | `InputWarning` | warning | the bus | `read_shortcircuit_results`: pandapower's `ip_ka`/`ikss_ka` imply a κ outside (1, 2]. | Check the pandapower case. |
| `SC_ROW_AMBIGUOUS` | `InputWarning` | warning | the fault, the bus | `apply_shortcircuit_characteristics`: several rows match the fault bus; the first is used. | Pass `pp_bus=` or `bus_name=`. |
| `SC_SPLIT_EQUAL` | `InputWarning` | warning | the sources, the fault | `apply_shortcircuit_characteristics`: the sources inject nothing at the frequency, so I_k'' is split equally. | Set the relative infeed shares first. |
| `SC_VALUE_REPLACED` | `InputWarning` | warning | the fault | `apply_shortcircuit_characteristics` replaced a different `t_k_s` or `n_factor` of the fault with the value of the short-circuit case. | Pass the value explicitly if the previous one was intended. |
| `SC_VOLTAGE_SOURCE_SKIPPED` | `InputWarning` | warning | the source | `apply_shortcircuit_characteristics`: a voltage source keeps its values. | Model the infeed as a current source if its share should be written. |
| `IMPORT_BUS_SKIPPED` | `InputWarning` | warning | the bus | `from_pandapower` / `preview_pandapower_import`: a bus has no usable `vn_kv`. | Fix `vn_kv` in pandapower. |
| `IMPORT_LINE_SKIPPED` | `InputWarning` | warning | the branch | A line is a self-loop, or its length cannot be imported. | Fix the line in pandapower. |
| `IMPORT_LENGTH_DEFAULT` | `InputWarning` | warning | the branch | A line has no usable `length_km` and gets the fallback of 1 km. | Set `length_km`; every impedance of the branch scales with it. |
| `IMPORT_SWITCH_NOT_IMPORTED` | `InputWarning` | warning | the buses the switches would bond | Closed bus-to-bus switches were not imported because `ImportDefaults.switch_branch_type` is not set; a bus behind such a switch is isolated and reads 0 V. | Set `switch_branch_type`. |
| `IMPORT_LINE_SWITCH_OPEN` | `InputWarning` | info | the branch, the switches | `from_pandapower`: a line has an open line switch (`et="l"`) and is imported with an open phase conductor (`phase_impedance_formula = "nan"`); it carries no fault current, its screen stays connected at both ends. | Nothing, if the screen is bonded at both stations; set the branch inactive if it is interrupted as well. |
| `IMPORT_ELEMENT_NOT_IMPORTED` | `InputWarning` | warning | – | Transformers and impedance elements are not modelled and were left out. | Check the preview; model the connection by hand if it matters. |
| `IMPORT_VOLTAGE_LEVEL_MISMATCH` | `InputWarning` | warning | the bus type | The default bus type declares another voltage level than `voltage_level_kV`. | Use a bus type written for the imported level. |
| `IMPORT_EMPTY` | `InputWarning` | warning | the network | The import produced no bus or no branch — usually a wrong `voltage_level_kV`. | Check `voltage_level_kV` against `net.bus.vn_kv`. |
| `TRANSIENT_SOURCE_NOT_CONNECTED` | `InputWarning` | warning | the sources | `TransientStudy.solve`: a source with a waveform does not feed the fault and injects nothing. No active branch joins it to the fault bus, it belongs to another voltage level than the fault, or (state-space solver) the `source_impedance` of a voltage source is infinite at `f_eval`. | Check the topology, the voltage levels and the source impedance. |
| `TRANSIENT_BRANCH_SKIPPED` | `InputWarning` | warning | the branches | State-space solver: the shields of branches without `R_self`/`L_self` are left out. Their phase conductors carry current all the same. | Declare `R_self_formula` and `L_self_formula` on the branch types. |
| `TRANSIENT_RESISTIVE_COUPLING_IGNORED` | `TransientModelWarning` | warning | the branches | State-space solver: `R_mutual`/`M_mutual` on branches without `L_self`, or their neighbours in a [trench](../explanation/trench.md), are ignored. | Give those branches an inductance. |
| `TRANSIENT_WITHOUT_NEUTRALS` | `ModelAssumptionWarning` | warning | the neutral-point elements | A transient study runs on a network with active neutral-point elements: the solvers apply the waveforms of the sources only, so the charging currents of the branches and the current through the neutral take no part. | Study the transient of the source current alone, or set the elements inactive to make the choice explicit; neutral-point elements in the transient solvers are on the roadmap. |
| `PROJECT_FILE_LEGACY_ENCODING` | `InputWarning` | warning | the network | `load_network_from_json` read a file that is not UTF-8 (written by 0.6.0 or earlier on a non-UTF-8 system) with the platform encoding. | Save it again; the new file is UTF-8. |
| `LEGACY_EARTHING_DEFINITION` | `InputWarning` | info | the fault | A result stored by 0.6.0, whose `U_E` and `Z_E` were group means, is loaded: `U_E`, `Z_E`, `Z_G`, the earth current and the reduction factor stay empty. A record in `Result.diagnostics`, not a Python warning. | Run the fault again. |
| `LEGACY_REDUCTION_FACTOR` | `InputWarning` | info | the fault | A result stored with the earlier reduction factors (EPR ratio with and without coupling, group sum of electrode currents) is loaded: `r` and `I_E` were recomputed from the stored `U_E`, `Z_E` and `I_F` as `r = |U_E / (Z_E·I_F)|`, the group quantities dropped. A record in `Result.diagnostics`, not a Python warning. | Nothing; run the fault again for a result with this release's digest. |

## Codes of the pre-flight check

`gi.check_network(net, fault=None)` returns these as records of category
`InputWarning` (the codes it shares with the solve — `SCALINGS_INCOMPLETE`,
`SOURCE_FREQUENCY_GAP`, `SOURCE_FREQUENCY_OUTSIDE_NETWORK`, and
`CHARACTERISTIC_EXTRAPOLATED`, which keeps its category `ModelAssumptionWarning`
— are listed above).
An `error` means that `run_fault` would raise or would return an answer that
does not describe the network; a `warning` that the network solves but part of
the input has no effect.

| Code | Category | Severity | Elements | Raised when | What to do |
|---|---|---|---|---|---|
| `NOT_A_NETWORK` | `InputWarning` | error | – | The argument is not a `Network`. | Pass a network. |
| `CHECK_FAILED` | `InputWarning` | error | the network | A check raised on an unforeseen malformation; the other checks still ran. | Read the message; it names the check. |
| `ELEMENT_INVALID` | `InputWarning` | error | the entry | An entry of `buses`, `branches`, `sources` or `faults` is not an element of the expected type. | Rebuild the entry through the API. |
| `FREQUENCIES_INVALID` | `InputWarning` | error | the network | Empty frequency list, duplicates, non-finite or negative values (an in-place edit bypasses the validator). | Assign a valid list to `Network.frequencies`. |
| `NO_ACTIVE_BUS` | `InputWarning` | error | the network | No bus is active. | Activate the buses. |
| `NO_SOURCE` | `InputWarning` | error | the network | The network has no source. | Add a source. |
| `NO_FAULT` | `InputWarning` | error | the network | The network has no fault. | Add a fault. |
| `FAULT_UNKNOWN` | `InputWarning` | error | the fault | The `fault=` argument names no fault of the network. | Check the name. |
| `BRANCH_UNKNOWN_BUS` | `InputWarning` | error | the branch | A branch end names a bus that does not exist; the solver would drop the branch. | Fix the reference. |
| `BRANCH_SELF_LOOP` | `InputWarning` | warning | the branch, the bus | A branch joins a bus to itself and carries nothing; new ones are refused, a stored network may hold one. | Move one end or remove the branch. |
| `SOURCE_UNKNOWN_BUS` | `InputWarning` | error | the source | A source names a bus that does not exist; the solver would ignore it. | Fix the reference. |
| `FAULT_UNKNOWN_BUS` | `InputWarning` | error | the fault | A fault names a bus that does not exist. | Fix the reference. |
| `FAULT_BUS_INACTIVE` | `InputWarning` | error | the fault, the bus | A fault sits on an inactive bus. | Activate the bus or move the fault. |
| `SOURCE_BUS_INACTIVE` | `InputWarning` | warning | the source, the bus | A source sits on an inactive bus and injects nothing. | Activate the bus if the source should feed. |
| `IMPEDANCE_MISSING` | `InputWarning` | error | the element | An element of the nodal system has no impedance at a network frequency. | Re-derive it (assign the type again) or complete the dictionary. |
| `FORMULA_ERROR` | `InputWarning` | error | the element | No stored impedance, and the type formula cannot be evaluated. | Fix the formula; see [Formula syntax](formula-syntax.md). |
| `IMPEDANCE_NOT_PASSIVE` | `InputWarning` | error | the element | An impedance that is inverted is zero, too small to invert or has a negative real part. | Check the formula at the lowest ρ, frequency and length of the model. |
| `IMPEDANCE_NOT_FINITE` | `InputWarning` | error | the element | An impedance is NaN at a network frequency. | Fix the formula or the stored value. |
| `SOURCE_FREQUENCY_NONE` | `InputWarning` | error | the source | A source has a value at none of the network frequencies (`run_fault` raises a `ValueError`). | Give it values at the network frequencies. |
| `SOURCE_VALUE_NOT_FINITE` | `InputWarning` | error | the source | A source value is NaN or infinite at a network frequency. | Fix the value. |
| `NEUTRAL_UNKNOWN_BUS` | `InputWarning` | error | the neutral-point element, the bus | A neutral-point element names a bus that does not exist. | Fix the reference. |
| `NEUTRAL_FREQUENCY_MISMATCH` | `InputWarning` | error | the network | The neutral-point elements of one supply area name different nominal frequencies; `run_fault` refuses the network. | Give the elements of one system the same `nominal_frequency`. |
| `NEUTRAL_FREQUENCY_NOT_SOLVED` | `InputWarning` | warning | the neutral-point element | The nominal frequency of an active neutral-point element is not a network frequency: the capacitances of its supply area are not charged, only its `harmonic_currents` feed a fault. | Add the frequency to the network, or correct `nominal_frequency`. |
| `FAULT_VOLTAGE_LEVEL_AMBIGUOUS` | `InputWarning` | error | the fault, the fault bus | The feeding elements of several voltage levels reach the fault bus (a substation, a distribution substation) and the fault does not say which system it is in; `run_fault` refuses to guess. | Set `Fault.voltage_level`. |
| `FAULT_NOT_REACHED` | `InputWarning` | warning | the fault | No source reaches the fault over active elements; every potential is 0 V. | Correct for an outage that islands the fault bus; otherwise check the topology. |
| `ISOLATED_BUS` | `InputWarning` | warning | the bus | An active bus has no active branch to another active bus. | Connect it or deactivate it. |
| `TRENCH_INVALID` | `InputWarning` | error | the branches of the trench | The values of a [trench](../explanation/trench.md#how-to-enter-a-trench) are missing or contradict each other: a branch without `trench_position_m`, two at the same position, a section longer than its branch, a `trench_start_bus` that is no end of the branch, no bus in common and no `trench_start_bus`; or the shields couple more strongly than their self impedances allow. `run_fault` raises the same message. | Follow the message, which names the branch and the field; `gi.trench_couplings` shows the pairs of the trenches that can be read. |
| `ELECTRODE_COUPLING_INVALID` | `InputWarning` | error | the electrode coupling | An [electrode coupling](../explanation/soil-coupling.md#how-to-enter-it) names a bus that does not exist or that belongs to another coupling as well, or its mutual resistances are too large for the electrodes the network has. `run_fault` raises the same message as a `ValueError`. | Correct the names, or calculate the coupling again for the electrodes of the network. |
| `ELECTRODE_MISMATCH` | `InputWarning` | warning | the electrode coupling, the buses | The earthing impedance of a bus differs by more than 20 % from the resistance its electrode had in the field calculation. The network calculates with its own value. Also raised by `groundfield.adapt`. | Use the same shape, size and soil in both programs. |
| `TRENCH_WITHOUT_NEIGHBOUR` | `InputWarning` | warning | the branch | A branch names a trench but shares its section with no other branch, so it couples to none. | Check the spelling of the name, and `trench_start_km` and `trench_length_km` where sections follow one another. |
| `FLOATING_ISLAND` | `InputWarning` | error | the buses of the island | Buses joined by grounding conductors have no electrode, and no voltage source that feeds the fault ties them to an earthed bus, so they have no reference to earth; their potential is undefined and `run_fault` refuses the network. The message names the faults where that holds for some of them only. | Give one bus of the group an electrode. |

## Errors

Conditions that leave no meaningful answer raise instead of warning:

- `ValueError` — invalid input or a violated model rule: an unknown element
  name, a formula the guard refuses, a non-passive impedance, a source without
  a value at any network frequency, a group of buses without a path to earth
  ("Singular admittance matrix … no path to reference earth"), a project file
  with a newer `schema_version` than the running release supports.
- `RuntimeError` — a state that does not allow the call: no started database
  session for the module-level helpers, a database written by an older
  release opened with `migrate=False`, `res_fault` for a fault without stored
  result. `gi.StudyCancelled`, raised when a study's `should_cancel()`
  answers true, is a `RuntimeError` too.
- `TypeError` — a value of the wrong type for a model field, or a callback
  that is not callable.
- `ImportError` — a function of the optional `pandapower` extra without
  pandapower installed; the message names the extra.

## Codes of the diagram check

`Diagram.check(network)` compares a diagram with its network and returns
these as records of category `InputWarning`; it never raises.

| Code | Category | Severity | Elements | Raised when | What to do |
|---|---|---|---|---|---|
| `DIAGRAM_UNKNOWN_ELEMENT` | `InputWarning` | warning | the bus, branch, fault or source | The diagram has an entry for an element the network does not have (removed or renamed outside the diagram); it is not drawn. | Remove the entry (`Diagram.without`), or rename it with the element (`Diagram.renamed`). |
| `DIAGRAM_ELEMENT_NOT_PLACED` | `InputWarning` | info | the bus or branch | A bus or branch of the network has no entry in the diagram yet — a network from a script, an import or the tables. | Nothing: a front end places it automatically; save the project to keep the place. |
