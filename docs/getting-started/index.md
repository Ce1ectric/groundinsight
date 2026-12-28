# Getting started

Three pages take you from an empty Python environment to a solved ring;
a fourth draws and solves a network in the GUI. Each states the numbers you
should get, computes them a second way, and the test suite checks both on
every change.

1. [Installation](installation.md) — a virtual environment, the package,
   Jupyter or VS Code, and a self-test that takes a second.
2. [Your first fault calculation](first-calculation.md) — two stations and a
   cable at 50 Hz: earth potential rise, earthing impedance, earth current
   and reduction factor.
3. [From a line to a ring](ring.md) — the same cable as a ring: how the fault
   current divides, the phase impedance, a harmonic.
4. [Draw and solve a network](gui.md) — the first network in
   `groundinsight-gui`: a station drawn on the canvas, a fault solved, the
   same numbers from the library.

## Tasks after the tutorials

| Task | How-to guide |
|---|---|
| Derive bus and branch types from cable and electrode data | [Bus and branch types from data sheets](../howto/types-from-datasheets.md) |
| Several frequencies, fault scalings, direct current | [Harmonics, fault scalings and DC](../howto/harmonics.md) |
| Compare the results with the limits of EN 50522 | [Compare results with EN 50522 limits](../howto/en50522-check.md) |
| Two earth faults at two stations at the same time (in EN 50522 a double earth fault) | [Cross-country fault](../howto/cross-country-fault.md) |
| Earthing impedance and touch factors of a station from a field calculation | [Earthing characteristic from groundfield](../howto/groundfield-characteristics.md) |
| Vary soil resistivity or electrodes over many cases | [Parameter sweeps and statistics](../howto/sweeps.md) |
| Take branches or stations out of service | [Outage and what-if studies](../howto/outage.md) |
| Find the largest admissible soil resistivity | [Admissible soil resistivity](../howto/inverse-rho.md) |
| Import a network and its short-circuit results from pandapower | [Import from pandapower](../howto/pandapower.md) |
| Check earthing conductors and electrodes thermally | [Thermal limits of earthing conductors](../howto/thermal.md) |
| Study the fault current in time: DC offset, switching | [Transient studies](../howto/transient.md) |
| Save, load and migrate networks and type libraries | [Save, load and migrate](../howto/persistence.md) |
| Large and meshed networks | [Large and meshed networks](../howto/performance.md) |
| Warnings, diagnostics and logging | [Diagnostics, logging and warnings](../howto/diagnostics.md) |
| Drive a study from another program or the command line | [Service layer and command line](../howto/service-layer.md) |

## Where the sections of the former Quickstart went

These pages replace the single page *Quickstart*. Its address forwards here,
and each of its section links lands on the matching row below.

| Section of *Quickstart* | Now |
|---|---|
| [1. Import and create a network](first-calculation.md#step-1-a-network-at-50-hz){ #1-import-and-create-a-network } | Your first fault calculation, step 1 |
| [2. Define bus and branch types](first-calculation.md#step-2-types){ #2-define-bus-and-branch-types } | Your first fault calculation, step 2 |
| [3. Add buses and branches](first-calculation.md#step-3-buses-and-the-cable){ #3-add-buses-and-branches } | Your first fault calculation, step 3 |
| [4. Add the source and the fault](first-calculation.md#step-4-the-source-and-the-fault){ #4-add-the-source-and-the-fault } | Your first fault calculation, step 4 |
| [5. Create paths and solve](first-calculation.md#step-5-solve){ #5-create-paths-and-solve } | Your first fault calculation, step 5 — no paths needed |
| [6. Inspect the results](first-calculation.md#step-6-read-the-results){ #6-inspect-the-results } | Your first fault calculation, step 6 |
| [7. Plot](first-calculation.md#step-8-plot-and-save){ #7-plot } | Your first fault calculation, step 8; [Figure ownership](../api/plotting.md#figure-ownership) |
| [8. Save and load](first-calculation.md#step-8-plot-and-save){ #8-save-and-load } | Your first fault calculation, step 8; [Save, load and migrate](../howto/persistence.md) |
| [9. Optional: outage / what-if studies](../howto/outage.md){ #9-optional-outage-what-if-studies } | Outage and what-if studies |
| [10. Optional: inverse rho analysis](../howto/inverse-rho.md){ #10-optional-inverse-rho-analysis } | Admissible soil resistivity |
| [11. Optional: import from pandapower](../howto/pandapower.md){ #11-optional-import-from-pandapower } | Import from pandapower |
| [12. Optional: transient simulation](../howto/transient.md){ #12-optional-transient-simulation } | Transient studies; [Transient simulation](../transient.md) explains the solvers |
| [13. Logging and silencing output](../howto/diagnostics.md){ #13-logging-and-silencing-output } | Diagnostics, logging and warnings |
