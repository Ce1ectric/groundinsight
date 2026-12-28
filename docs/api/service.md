# Service functions

Functions for code that holds a network on behalf of someone else — a GUI
session, a server answering requests, a study that has to hand the network
back unchanged. They answer the questions such a caller asks before and
during a calculation without the side effects of the interactive API:

| Question | Function |
|---|---|
| What would `run_fault` return — without touching my network? | [`gi.solve`](#solve-without-side-effects) |
| What is wrong with this network, all at once, as data? | [`gi.check_network`](#pre-flight-check) |
| How far is this study, and can I stop it? | [`progress` / `should_cancel`](#progress-and-cancellation) |
| How do I get a network from a spreadsheet, and back? | [`gi.network_from_tables` / `Network.to_tables`](io.md#networks-as-tables) |
| Which spelling of a parameter is the current one? | [canonical names](#canonical-parameter-names) |
| Which conditions qualify a result, by code? | [diagnostic codes](#diagnostic-codes) |
| How does a GUI or a server hold a project, edit it with undo and run jobs? | [`groundinsight.api`](#service-layer-for-front-ends-groundinsightapi) |
| How do I solve or check a project file without writing Python? | [`groundinsight run` / `check`](#command-line) |

## Solve without side effects

`gi.run_fault(net, fault)` activates the fault, may drop or rebuild
`net.paths`, attaches the assembled electrical network and stores the
result in `net.results` — convenient in a notebook, where `net.res_buses()`
follows. `gi.solve(net, fault)` runs the same pipeline on an *overlay* that
shares the bus, branch and source objects of `net` (a solve only reads them)
and owns everything a solve writes. The numbers are therefore bit-identical
to `run_fault`, and `net` is the same object afterwards: same JSON, same
stored results, same active fault, same paths, same assembled system — also
when the solve raises.

| | `run_fault` | `solve` |
|---|---|---|
| returns the `Result` | yes | yes (a new object) |
| `net.results[fault]` | replaced | unchanged |
| `net.active_fault` | set to `fault` | unchanged |
| `net.paths` | may be dropped or rebuilt | unchanged |
| `net.electrical_network` | replaced (read by `bus_response`, `analyze_cuts`) | unchanged |
| `Result.diagnostics` | yes | yes, identical |
| `Result.input_digest` | stamped | stamped, identical |

```python
# fragment: assumes a network `net` with the fault "F1"
import groundinsight as gi

result = gi.solve(net, "F1")              # net is left as it was
epr = {bus.name: bus.uepr for bus in result.buses}

net.results["F1"] = result                # keep it after all, if wanted
net.res_buses(fault="F1")
net.stale_results()                       # [] -- current until the next edit
```

Do not modify the network while a solve runs, and do not solve the *same*
`Network` object from several threads at once. Different networks can be
solved in parallel: the path search keeps its settings and memo per network
(see [Pathfinder](pathfinder.md#settings-and-memo-per-network)). Reading the
network from another thread meanwhile is safe.

## Pre-flight check

`gi.check_network(net)` returns every problem of a network as a list of
[`Diagnostic`][groundinsight.diagnostics.Diagnostic] records — the same type
as `Result.diagnostics` — and never raises. Each record has a stable `code`,
the `elements` it is about as `(kind, name)` pairs, and a `severity`:

- **`error`** — `run_fault` would raise, or would return an answer that does
  not describe the network: a branch whose end names an unknown bus, or a
  source on such a bus, is dropped by the solver without a word and the
  result reads 0 V. The editing API refuses such a reference, but a network
  loaded from a hand-edited file or filled in by a script can carry one.
- **`warning`** — the network solves, but part of the input has no effect or
  a documented default stands in for a missing value.

```python
# fragment: assumes a network `net` with the fault "F1"
issues = gi.check_network(net)
blocking = [d for d in issues if d.severity == "error"]
for d in issues:
    print(d.severity, d.code, d.elements, d.message)

gi.check_network(net, fault="F1")         # fault checks for F1 only
```

The check is structural — no assembly, no solve — so an editor can run it
after every change. Where the solver already validates something, the check
calls that code and converts its exception or warning, so the two cannot
disagree. Conditions only a solve can detect (a heuristic phase-current
split, for example) arrive with the result in `Result.diagnostics`. Package
warnings raised during the check keep their own codes (`FREQUENCY_ORDER`,
`DC_LIMIT`).

| Code | Severity | Meaning |
|---|---|---|
| `NOT_A_NETWORK` | error | The argument is not a `Network`. |
| `CHECK_FAILED` | error | A check raised on an unforeseen malformation; the others still ran. |
| `ELEMENT_INVALID` | error | An entry of `buses`/`branches`/`sources`/`faults` is not an element of the expected type. |
| `FREQUENCIES_INVALID` | error | Empty frequency list, duplicates, non-finite or negative values (in-place edits bypass the validator). |
| `NO_ACTIVE_BUS` | error | No active bus. |
| `NO_SOURCE` | error | No source. |
| `NO_FAULT` | error | No fault. |
| `FAULT_UNKNOWN` | error | The `fault=` argument names no fault of the network. |
| `BRANCH_UNKNOWN_BUS` | error | A branch end names an unknown bus; the solver would drop the branch. |
| `BRANCH_SELF_LOOP` | warning | A branch joins a bus to itself and carries nothing; new ones are refused, a stored network may hold one. |
| `SOURCE_UNKNOWN_BUS` | error | A source names an unknown bus; the solver would ignore it. |
| `FAULT_UNKNOWN_BUS` | error | A fault names an unknown bus. |
| `NEUTRAL_UNKNOWN_BUS` | error | A neutral-point element names an unknown bus. |
| `NEUTRAL_FREQUENCY_MISMATCH` | error | The neutral-point elements of one supply area name different nominal frequencies. |
| `NEUTRAL_FREQUENCY_NOT_SOLVED` | warning | The nominal frequency of a neutral-point element is not a network frequency; its capacitances are not charged. |
| `FAULT_VOLTAGE_LEVEL_AMBIGUOUS` | error | Feeding elements of several voltage levels reach the fault bus and the fault names none. |
| `FAULT_BUS_INACTIVE` | error | A fault sits on an inactive bus. |
| `SOURCE_BUS_INACTIVE` | warning | A source sits on an inactive bus and injects nothing. |
| `IMPEDANCE_MISSING` | error | An element of the nodal system has no impedance at a network frequency. |
| `FORMULA_ERROR` | error | No stored impedance, and the type formula cannot be evaluated. |
| `IMPEDANCE_NOT_PASSIVE` | error | An inverted impedance is zero, too small to invert or has a negative real part. |
| `IMPEDANCE_NOT_FINITE` | error | An impedance is NaN at a network frequency. |
| `SOURCE_FREQUENCY_NONE` | error | A source has a value at none of the network frequencies. |
| `SOURCE_FREQUENCY_GAP` | warning | A source has no value at some network frequencies. |
| `SOURCE_FREQUENCY_OUTSIDE_NETWORK` | warning | A source has values at frequencies the network does not solve. |
| `SOURCE_VALUE_NOT_FINITE` | error | A source value is NaN or infinite. |
| `SCALINGS_INCOMPLETE` | warning | A fault's scalings miss network frequencies (scaled with 1.0). |
| `FAULT_NOT_REACHED` | warning | No source reaches the fault over active elements; every potential is 0 V. |
| `ISOLATED_BUS` | warning | An active bus has no active branch to any other bus. |
| `FLOATING_ISLAND` | error | Buses joined by grounding conductors with no reference to earth. |
| `TRENCH_INVALID` | error | The values of a trench are missing or contradict each other, or its shields couple more strongly than their self impedances allow. |
| `TRENCH_WITHOUT_NEIGHBOUR` | warning | A branch names a trench but shares its section with no other branch. |
| `ELECTRODE_COUPLING_INVALID` | error | An electrode coupling names a bus that does not exist or belongs to another one as well, or its mutual resistances do not fit the electrodes of the network. |
| `ELECTRODE_MISMATCH` | warning | The earthing impedance of a bus differs by more than 20 % from the resistance its electrode coupling was calculated with. |

## Progress and cancellation

The six long-running entry points — `run_sweep`, `run_fault_sweep`,
`run_outage_study`, `find_max_rho_scaling`, `find_max_rho_f_scaling` and
`TransientStudy.solve` — take two optional keyword arguments:

- `progress(done, total, label)` is called after every unit of work: a sweep
  point, up to 64 locations of a fault sweep, an outage scenario (the base
  case included), one solve of a
  bisection search (one bus solve of the rho-f search), a batch of FFT bins
  (at most 512, fewer under a tight `fft_block_bytes`), a stage of the
  state-space solver. `done` counts up by one, `label` names the unit,
  `done <= total` holds at every call.
- `should_cancel()` is asked before every unit. A true answer raises
  `gi.StudyCancelled` (a `RuntimeError` with `.done` and `.total`), and the
  network is back in the state it had when the study was called — JSON,
  stored results, active fault, paths and assembled system.

```python
# fragment: assumes a network `net` with the fault "F1" and sweep points `points`
import threading

stop = threading.Event()

def report(done, total, label):
    print(f"{done}/{total} {label}")      # a GUI forwards this to its event loop

try:
    study = gi.run_sweep(net, fault="F1", points=points,
                         progress=report, should_cancel=stop.is_set)
except gi.StudyCancelled as cancelled:
    print(f"stopped after {cancelled.done} of {cancelled.total} points")
```

Cancellation is cooperative: it takes effect at the next unit boundary. The
integration step of the state-space solver is a single library call and runs
to its end once started. Both callbacks run in the study's thread; an
exception raised by a callback propagates unchanged.

`total` is fixed for sweeps, outage studies and transients. A bisection
search announces the evaluations its bracket and tolerance require — a
log-bisection needs the same number of halvings wherever the threshold lies —
and ends below that when it stops early (a fully admissible bracket).

## Diagnostic codes

Every condition that changes how a result has to be read is raised as a
structured warning — a subclass of `gi.GroundinsightWarning` with a stable
`code`, a `severity` and the `elements` it is about — and not only logged:
the library's logging default is a `NullHandler`, so a log line reaches
nobody who has not configured logging. Inside `run_fault` (and `gi.solve`)
the records are collected into `Result.diagnostics`; around any other call
a program collects them with `groundinsight.diagnostics.collecting()`:

```python
# fragment: assumes a pandapower net `pp_net` and import defaults `defaults`
from groundinsight.diagnostics import collecting

with collecting() as records:
    network = gi.from_pandapower(pp_net, defaults=defaults, voltage_level_kV=20.0)
for record in records:
    print(record.code, record.elements, record.message)
```

A program that reads warnings from its log can route them there with
`logging.captureWarnings(True)`: they arrive at the logger `py.warnings` as
formatted text, while code and elements stay with the records.

What stays a log line reports what the library does — sessions, migrations,
caches, costs — or summarises something the returned object already carries
(a `status` field, a `failures` map, a table column). The codes, with the
category and the function whose docstring describes the condition:

| Code | Category | Raised by |
|---|---|---|
| `CHARACTERISTIC_EXTRAPOLATED` | `ModelAssumptionWarning` | `run_fault`, `check_network`: a bus evaluated outside the grid of its earthing characteristic |
| `DC_LIMIT` | `DCLimitWarning` | impedance evaluation at 0 Hz |
| `EARTHING_IMPEDANCE_UNDEFINED` | `ModelAssumptionWarning` | `run_fault`: `Z_E` undefined at a frequency |
| `ELECTRODES_CLOSE` | `ModelAssumptionWarning` | `run_fault`, `run_fault_sweep`: electrodes that influence each other through the soil |
| `ELECTRODE_MISMATCH` | `InputWarning` | `groundfield.adapt`: a bus and its electrode in the field calculation differ |
| `FAULT_LOCATIONS_FAILED` | `InputWarning` | `run_fault_sweep`: fault locations without a solution, missing from the table |
| `FREQUENCY_ORDER` | `NetworkFrequencyOrderWarning` | `Network.frequencies` not strictly increasing |
| `IMPORT_BUS_SKIPPED` | `InputWarning` | `from_pandapower` / preview: a bus with an unparsable `vn_kv` |
| `IMPORT_ELEMENT_NOT_IMPORTED` | `InputWarning` | `from_pandapower`: transformers and impedance elements |
| `IMPORT_EMPTY` | `InputWarning` | `from_pandapower`: no bus or no branch imported |
| `IMPORT_LENGTH_DEFAULT` | `InputWarning` | `from_pandapower` / preview: a line without usable length got the fallback |
| `IMPORT_LINE_SKIPPED` | `InputWarning` | `from_pandapower` / preview: a self-loop, or a length that cannot be imported |
| `IMPORT_LINE_SWITCH_OPEN` | `InputWarning` | `from_pandapower`: a line imported with an open phase conductor because of an open line switch |
| `IMPORT_SWITCH_NOT_IMPORTED` | `InputWarning` | `from_pandapower`: closed bus-to-bus switches without `switch_branch_type` |
| `IMPORT_VOLTAGE_LEVEL_MISMATCH` | `InputWarning` | `from_pandapower`: the default bus type declares another voltage level |
| `PARALLEL_COEFFICIENT_DEFAULT` | `ModelAssumptionWarning` | `run_fault(phase_current_mode="paths")`: parallel routes with default coefficients |
| `PHASE_PROXY` | `ModelAssumptionWarning` | `run_fault`, `TransientStudy.solve`: a meshed phase network split, or the current of a voltage source computed, with proxy impedances |
| `PROJECT_FILE_LEGACY_ENCODING` | `InputWarning` | `load_network_from_json`: a file that is not UTF-8 |
| `SC_DATA_INCOMPLETE` | `InputWarning` | `resolve_fault_sc_characteristics`: sources without IEC 60909 data |
| `SC_KAPPA_MISSING` | `InputWarning` | `read_shortcircuit_results`: no `kappa` derivable for a bus |
| `SC_KAPPA_MIXED` | `ModelAssumptionWarning` | `resolve_fault_sc_characteristics`: sources of different R/X |
| `SC_KAPPA_OUT_OF_RANGE` | `InputWarning` | `read_shortcircuit_results`: pandapower's `ip`/`ikss` imply `kappa` outside (1, 2] |
| `SC_ROW_AMBIGUOUS` | `InputWarning` | `apply_shortcircuit_characteristics`: several matching rows |
| `SC_SPLIT_EQUAL` | `InputWarning` | `apply_shortcircuit_characteristics`: `I_k''` split equally |
| `SC_VALUE_REPLACED` | `InputWarning` | `apply_shortcircuit_characteristics`: a different `t_k_s` / `n_factor` replaced |
| `SC_VOLTAGE_SOURCE_SKIPPED` | `InputWarning` | `apply_shortcircuit_characteristics`: a voltage source keeps its values |
| `SCALINGS_INCOMPLETE` | `InputWarning` | `run_fault`: a fault's scalings miss network frequencies |
| `SOURCE_FREQUENCY_GAP` | `InputWarning` | `run_fault`: a source misses network frequencies |
| `SOURCE_FREQUENCY_OUTSIDE_NETWORK` | `InputWarning` | `Network.add_source`: values at frequencies the network does not solve |
| `SOURCE_WITHOUT_PHASE_PATH` | `ModelAssumptionWarning` | `run_fault`, `TransientStudy.solve`: a source with no phase-conductor path to the fault |
| `THERMAL_DATA_INCOMPLETE` | `InputWarning` | `check_conductor_limits` / `check_node_limits`: half-declared thermal data |
| `THERMAL_DC_EXCLUDED` | `ModelAssumptionWarning` | `check_conductor_limits` / `check_node_limits`: 0 Hz left out of the adiabatic check |
| `TOUCH_FACTORS_MISSING` | `InputWarning` | `check_touch_voltages`: no bus of the result has a tabulated touch factor |
| `TOUCH_FACTORS_NOT_USED` | `ModelAssumptionWarning` | `run_fault` (record only), `check_touch_voltages`: touch factors at electrodes that others influence |
| `THEVENIN_COUPLING` | `ModelAssumptionWarning` | `run_fault(phase_current_mode="paths")`: a Thevenin source drives coupled branches |
| `TRANSIENT_BRANCH_SKIPPED` | `InputWarning` | `TransientStudy.solve` (state space): shields of branches without `R_self`/`L_self` |
| `TRANSIENT_MODEL` | `TransientModelWarning` | `TransientStudy.solve`: the model is narrower than the input |
| `TRANSIENT_WITHOUT_NEUTRALS` | `ModelAssumptionWarning` | `TransientStudy.solve`: neutral-point elements and charging currents take no part |
| `TRANSIENT_RESISTIVE_COUPLING_IGNORED` | `TransientModelWarning` | `TransientStudy.solve` (state space): mutual data on resistive branches |
| `TRANSIENT_SOURCE_NOT_CONNECTED` | `InputWarning` | `TransientStudy.solve`: a source with a waveform that does not feed the fault |

`gi.check_network` returns its own codes, listed [above](#pre-flight-check);
`SCALINGS_INCOMPLETE`, `SOURCE_FREQUENCY_GAP` and
`SOURCE_FREQUENCY_OUTSIDE_NETWORK` mean the same there. What each code means
and what to do about it: [Warnings and diagnostics](../reference/warnings.md).

## Canonical parameter names

Every concept of the public API has one parameter name. The former names
still work as keyword arguments and raise a `DeprecationWarning` that names
the replacement; positional calls are unaffected. Following the project's
deprecation policy, an old name keeps working for at least two releases and
six months after the release that deprecated it.

| Concept | Name | Former name(s) | Where |
|---|---|---|---|
| fault | `fault` | `fault_name` | `run_fault`, `set_active_fault`, `Network.set_active_fault`, `Network.sources_reaching`, `TransientStudy`, `find_max_rho_scaling`, `check_conductor_limits`, `check_node_limits`, `resolve_fault_sc_characteristics`, `apply_shortcircuit_characteristics` |
| EPR limit | `u_limit` | `u_max` | `find_max_rho_scaling` |
| fault duration | `t_k_s` | `t_k` | `check_conductor_limits`, `check_node_limits`, `admissible_short_circuit_current`, `iec60909_m` |
| AC heat factor | `n_factor` | `n` | `check_conductor_limits`, `check_node_limits`, `thermal_equivalent_current` |
| frequency | `frequency` | `f`, `freq` | `check_conductor_limits`, `check_node_limits`, `iec60909_m`, `read_shortcircuit_results`, `BusResponse.voltages`, `.driving_point`, `.worst_case_electrode` |

```python
# fragment: assumes a network `net` with the fault "F1"
gi.run_fault(net, fault="F1")             # current spelling
gi.run_fault(net, "F1")                   # positional: unchanged
gi.run_fault(net, fault_name="F1")        # works, DeprecationWarning
```

## Service layer for front ends: `groundinsight.api`

`groundinsight.api` is what a front end imports -- the NiceGUI app of the
separate `groundinsight-gui` distribution, the [command line](#command-line),
a later REST server. It wraps the functions above into what a user interface
needs and a notebook does not, and adds no physics:

| Building block | What it does |
|---|---|
| `ProjectSession` | One open project: open/save, edit commands with undo/redo and a revision counter, a type catalogue, the diagram, resource limits, results, jobs. |
| Commands (`AddBus`, `UpdateBranch`, `RenameBus`, `MoveNodes`, `SetCharacteristic`, ...) | Every edit of network and diagram, atomic and undoable, through the library's editing API. |
| `JobRunner` | Solves and studies off the caller's thread, in a thread or a process, with progress, cancel and a runtime limit. |
| DTOs (`FaultResultDTO`, `NetworkTablesDTO`, `JobStatusDTO`, ...) | The only data shape towards a front end: JSON-safe, versioned, with JSON schemas. |
| `EXAMPLES` | The documented example networks (`quickstart`, `minimal`, `mv_ring`) as project templates. |

The names are exported from `groundinsight.api`, not from the top-level
namespace, which stays the library's.

### Design rules

The service-layer tests hold these rules; a front end built on the layer
inherits them.

| # | Rule |
|---|---|
| R1 | A front end imports `groundinsight.api` and the top-level `groundinsight` namespace only (the GUI and the command line are checked for it). |
| R2 | No physics in a front end: every number comes from a DTO, the front end only formats it. |
| R3 | DTOs are the only data shape between library and front end: pydantic models, strictly JSON-safe (a non-finite number is `null`), each with `dto_schema_version`. |
| R4 | Every change is a command: atomic (a rejected command changes nothing, not even the revision), undoable, through the library's editing API. |
| R5 | Library work that can take longer than a moment runs as a job, never in a user interface's event loop. |
| R6 | The diagnostics of a run belong to its result: they arrive in the DTO with code, severity and the elements they concern. |
| R7 | The project file is the library's project file -- UTF-8, written atomically, with `schema_version` -- holding the network without stored results, its diagram and the evaluation tabs. |
| R8 | The service layer imports no UI or web toolkit and keeps no module state: one session per user and project, two sessions never share state. |
| R9 | Every number a front end shows is checked against the library two independent ways (the DTOs of the documented examples against the `res_*` frames of `run_fault` and against an independent reference solver; thread against process execution). |
| R10 | A result is bound to the revision it was computed from; whether it is stale is the library's verdict (`Network.is_result_stale`), so undoing an edit makes a result current again. |

### A session

```python
from groundinsight.api import ProjectSession, UpdateBus

session = ProjectSession.from_example("quickstart")   # or .from_file("projekt.json")
result = session.solve("fault_at_remote_bus")          # a FaultResultDTO
rms = result.key_figures.rms()                         # the RMS row of res_fault
print(rms.EPR_fault_V, rms.I_E_A, [d.code for d in result.diagnostics])

report = session.apply(UpdateBus(name="bus_fault",
                                 fields={"specific_earth_resistance": 250.0}))
report.revision, session.is_stale("fault_at_remote_bus")    # (1, True)
session.undo()
session.is_stale("fault_at_remote_bus")                      # False: current again

session.save("~/projekt.json")    # UTF-8, atomic, schema-versioned, no results
session.close()
```

A session owns one network and its diagram. Front ends read them through the
DTO methods -- `summary()`, `tables()` (the tables of `Network.to_tables`,
plus catalogue types nobody uses yet), `diagram()` (every bus and branch with
its place), `characteristic(kind, name)` (the earthing characteristic of a bus
or bus type), `check()` (the pre-flight check), `result(fault)`,
`supply_areas()` (who feeds which branches, with the capacitive earth-fault
current and the detuning) and `earth_current(fault)` (the earth current by
the buses its current returns to) -- and change them only through
`apply(command)`. `revision` identifies an input
state: a new command gets a new number, undo and redo return to the number of
the state they restore. `dirty` compares it with the last opened or saved
revision.

Opening and saving use the library's project-file functions
(`gi.load_project`, `gi.save_project`), so a file written by the GUI opens in
a notebook and the other way round; a path may start with `~` and contain
environment variables, which are expanded. Results are left out of the file
(they are derived and go stale with the next edit); a file that carries
results keeps them on open, and the library says whether they are stale. The
diagram and the evaluation tabs (`session.views`) are saved with the network.
A network opened without a diagram -- a file of 2026.11.x, a database -- is
laid out automatically (`gi.Diagram.with_layout`), and so is every element
without a place; that layout is not an edit and does not make the project
dirty. A server keeps projects in a `ProjectStore` instead: a `MemoryStore`
(which keeps the diagram and views), or a `DatabaseStore` over a
`gi.Database` (network only) (`ProjectSession.from_store(store, key)`,
`session.save_to(store, key)`).

The constructor takes the resource limits a server sets per user:
`max_buses`, `max_branches` (a larger file is refused on open, a command that
would exceed them is rejected), `max_job_runtime_s` (every job of the session),
`max_undo` (history depth) and `max_paths`, the cap of the path enumeration of
the `"paths"` phase-current mode. `max_paths` becomes the network's own
`gi.PathfinderSettings` (see [Pathfinder](pathfinder.md#settings-and-memo-per-network)),
so two sessions with different caps share nothing.

### Commands

| Element | Add | Update (`fields`) | Rename (`new_name`) | Remove |
|---|---|---|---|---|
| bus | `AddBus`, `PlaceBus` (with its symbol) | `UpdateBus` (`Network.update_bus`) | `RenameBus` | `RemoveBus` |
| branch | `AddBranch` | `UpdateBranch` (`Network.update_branch`) | `RenameBranch` | `RemoveBranch` |
| source | `AddSource` | `UpdateSource` (a validated replacement) | `RenameSource` | `RemoveSource` |
| neutral-point element | `AddNeutral` (`kind`: `isolated`, `resonant`, `low_impedance`) | `UpdateNeutral` (a validated replacement; `kind` may change) | `RenameNeutral` | `RemoveNeutral` |
| fault | `AddFault` | `UpdateFault` (validated, then assigned) | `RenameFault` | `RemoveFault` |
| electrode coupling | `AddElectrodeCoupling` | `AddElectrodeCoupling` with `overwrite` | -- | `RemoveElectrodeCoupling` |
| bus type | `AddBusType` | `UpdateBusType` | `RenameBusType` | `RemoveBusType` |
| branch type | `AddBranchType` | `UpdateBranchType` | `RenameBranchType` | `RemoveBranchType` |
| frequencies | -- | `SetFrequencies` | -- | -- |

| Diagram | Earthing characteristic (`target="bus"` or `"bus_type"`) |
|---|---|
| `MoveNodes` (several symbols, one undo step), `RouteBranch` (waypoints), `UpdateDiagramNode` (symbol, label offset, busbar length), `AutoLayout` (the library's layout, or positions a front end computed) | `SetCharacteristic` (its JSON form), `ImportCharacteristic` (a groundfield BusType document), `ClearCharacteristic` |

`Batch(commands=[...], title=...)` applies several commands as one step of
the history, all or nothing -- a bus drawn with its infeed, a bus deleted with
its branches, the changes of an element dialog. The evaluation tabs of a
project (`session.views`, stored in the project file) are edited with
`AddView`, `UpdateView` and `RemoveView` (a `ViewDTO` of `ViewBlockDTO`s);
`session.view_table(block)` picks a block's numbers out of the stored result.
`SetColourScheme` keeps the diagram's colouring in the project.
`session.export_tables(directory)`, `ProjectSession.from_tables(directory)`
and `session.import_pandapower(path, ...)` move a network in and out as CSV
tables or from a pandapower file; `csv_format="excel"` of `export_tables`
writes semicolons and decimal commas for a German Excel, and `from_tables`
reads both forms.

A command calls the library's own editing API, so the library validates the
input and re-derives the impedances; a rejected command raises `CommandError`
and changes nothing -- not the network, not the revision, not the history.
Undo runs the inverse operations through the same API and restores what the
library dropped as a side effect (the stored result and active state of a
removed fault, the position of a re-added element): after an undo the
serialised network is identical to the one before the command. Elements refer
to types by name; types are read-only in the library, so a type edit creates
a changed copy and swaps it into every element of that type, all or nothing.
A rename follows the element everywhere it is named: `RenameBus` adds a
renamed copy, rewires every branch, source, neutral-point element, fault and
electrode coupling to it and removes the old bus, and the diagram entry moves
with it; stored results become stale (they
name the old element) and are current again after undo -- the result of a
renamed fault is put aside until then. Removing an element removes its
diagram entry. Diagram commands change no input of a result, so every result
stays current. The commands are pydantic models with a discriminator `op`, so
`parse_command({"op": "update_bus", "name": "b1", "fields": {"active": False}})`
builds one from JSON; `COMMAND_OPS` lists the `op` value of every command.

### Edits of several elements

Deleting a selection and copying it are sequences of the single commands: a
bus goes only after everything that refers to it, a copy needs free names and
a place of its own. The sequences are built in the service layer, so that a
script and a front end do the same thing, and each is one undo step.
`removal(session, items)` returns the command that deletes buses and branches
with the faults, sources, neutral-point elements and branches that refer to
them; `duplication(session, items, at=None)` the command that copies buses
(with their symbol, their own earthing characteristic and their sources) and
branches, and the names it creates. `session.remove_elements(items)` and
`session.duplicate_elements(items)` apply them.

```python
from groundinsight.api import ProjectSession

session = ProjectSession.from_example("minimal")
created = session.duplicate_elements([("bus", "bus3")])     # [("bus", "bus3 copy")]
session.remove_elements([("bus", "bus2")])                  # with its two branches
session.undo()                                              # one step each
```

### Jobs

```python
# fragment: assumes an open session whose project has the fault "F1"
handle = session.submit_solve("F1")              # returns at once
status = handle.status()                         # JobStatusDTO: state, progress, elapsed
dto = handle.result(timeout=60)                  # FaultResultDTO, or JobCancelled/JobTimeout/JobFailed
```

`session.submit(request)` takes a job request and runs it on a snapshot of
the network taken at submission, so editing can go on meanwhile:

| Request | Library call | Result tables |
|---|---|---|
| `SolveRequestDTO`, `SolveAllRequestDTO` | `gi.solve` | a `FaultResultDTO` per fault |
| `SweepRequestDTO` | `gi.run_sweep` (+ `gi.summarize` of the RMS `summary_value` per bus) | `buses`, `impedances`, `branches`, `summary` |
| `OutageStudyRequestDTO` | `gi.run_outage_study` | `buses`, `branches` |
| `MaxRhoRequestDTO` | `gi.find_max_rho_scaling` | `rho_max` |
| `CutsRequestDTO` | `gi.analyze_cuts` | `cuts` |
| `BusResponseRequestDTO` | `gi.bus_response` | `extremes`, `sweep` |
| `ThermalRequestDTO` | `gi.check_conductor_limits` / `gi.check_node_limits` | `limits` |
| `TouchCheckRequestDTO` | `gi.check_touch_voltages` | `touch` |
| `TransientRequestDTO` | `gi.TransientStudy` | `series` |
| `ReferenceCasesRequestDTO` | `gi.run_reference_cases` | `cases` |

The analyses that read a solved fault solve it on the job's copy first. Progress and cancellation use the
studies' `progress`/`should_cancel` hooks ([above](#progress-and-cancellation));
`handle.cancel()` and the runtime limit both end a study at its next unit
boundary with `gi.StudyCancelled` (`JobCancelled` and `JobTimeout` subclass
it). `JobRunner(backend="process")` runs jobs in a spawned process instead of
a thread: it costs the interpreter start, needs inputs that pickle, and can
stop a job hard. Both backends run the same task code and return identical
DTOs. A job that completes stores its fault results on the network; a result
computed from an older revision is stale at once, and it never replaces a
current one.

### DTOs and JSON schemas

Every DTO is a pydantic model with `dto_schema_version`; `model_dump_json()`
is the wire format and never contains `NaN` or `Infinity`. This release
writes version 4 (`DTO_SCHEMA_VERSION`) and reads versions 1 to 4
(`READABLE_DTO_SCHEMA_VERSIONS`): version 2 added `DiagramDTO`,
`CharacteristicDTO`, the touch-voltage columns of `KeyFigureRowDTO` and
further commands, version 3 the trench fields of `add_branch`, version 4 the
table `electrode_couplings` and the commands `add_electrode_coupling` and
`remove_electrode_coupling`. All of them have defaults or did not exist
before, so a request written for an older version still parses.
`groundinsight.api.schemas.json_schemas()` returns the JSON schema of every
DTO plus `Command` (all edit commands) and `JobRequest` (all job requests) --
the request and response schemas of a future REST API. The key figures are
the rows of `Network.res_fault` (`KeyFigureRowDTO` has its columns), the
per-element results those of `res_buses`/`res_branches`, the element tables
those of `Network.to_tables`.

## Command line

Installing groundinsight installs the console script `groundinsight`;
`python -m groundinsight` is the same without the script.

```bash
groundinsight run projekt.json --fault F1                # readable report
groundinsight run projekt.json --fault F1 --format json  # FaultResultDTO
groundinsight run projekt.json --format csv              # res_fault rows; the only fault
groundinsight check projekt.json                         # the pre-flight check
```

`run` opens the file in a `ProjectSession`, runs the pre-flight check for the
fault, solves it and prints the result: `table` (default) the key figures per
frequency and RMS with the diagnostics, `json` the `FaultResultDTO`, `csv` the
key-figure rows with the columns of `RES_FAULT_SCHEMA` (the diagnostics then
go to stderr). `--phase-current-mode paths` selects the legacy mode. Without
`--fault`, a project with exactly one fault solves that one. `check` prints
every finding of `check_network`, as `table`, `json` (`CheckReportDTO`) or
`csv`.

| Exit code | Meaning |
|---|---|
| 0 | Success. |
| 1 | A diagnostic of severity `error`: the check found the network unsolvable as described (`run` then solves nothing and prints the check), the solve failed, or the result carries an error record. |
| 2 | A usage error: invalid arguments, a file that is not a project, an unknown fault, or `run` without `--fault` on a project with several faults. |

## API reference

::: groundinsight.service

::: groundinsight.checks

::: groundinsight.progress

::: groundinsight.diagnostics

::: groundinsight.utils.compat

### `groundinsight.api`

::: groundinsight.api.session

::: groundinsight.api.commands

::: groundinsight.api.commands.COMMAND_OPS
    options:
      heading_level: 3

::: groundinsight.api.jobs

::: groundinsight.api.tasks.groundfield_available

::: groundinsight.api.schemas

::: groundinsight.api.editing
    options:
      heading_level: 3
      members:
        - removal
        - duplication
        - copy_name

::: groundinsight.api.views.table_dto
    options:
      heading_level: 3

::: groundinsight.api.views.series_statistics
    options:
      heading_level: 3

::: groundinsight.api.assessment

::: groundinsight.api.examples

::: groundinsight.api.examples.EXAMPLES
    options:
      heading_level: 3

### Command line

::: groundinsight.cli
