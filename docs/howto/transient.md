# Transient studies

A real earth-fault current switches on, may carry a decaying DC offset and
switches off again. This guide computes the earth potential rise and the
screen currents over time with `gi.TransientStudy`, chooses between its two
solvers and reads the warnings that come with them. The script is
[`transient.py`](../snippets/transient.py); its output is at the
[end of the page](#output). The derivations of both solvers are in
[Transient simulation](../transient.md).

## Choose the solver

| | `solver="fft"` | `solver="state_space"` |
|---|---|---|
| model | the stationary nodal system at every FFT bin, from the impedance formulas | a state-space model from the lumped R/L/C fields, evaluated at one frequency `f_eval` |
| needs | the impedance formulas only | `R_formula` (and optionally `L_formula`, `C_formula`) on the bus types, `R_self_formula`, `L_self_formula` (`C_self_formula`, `R_mutual_formula`, `M_mutual_formula`) on the branch types |
| sources | current sources | current and voltage (Thévenin) sources |
| phase conductors | `phase_impedance_formula` in a ring or mesh | the same, and with a voltage source in every network |
| coupling | of screens and phase conductors, also in a [trench](../explanation/trench.md) | the same, for screens with an inductance |
| frequency dependence | exact per bin | fixed at `f_eval` (the smallest positive network frequency, or `solve(..., f_eval=...)`) |
| watch for | the window: the response must have decayed before `t_end` | the screen of a branch without `R_self`/`L_self` is missing |

Both solvers calculate the network of `gi.run_fault`, with screens, electrodes
and phase conductors, and reach its result in the steady state. Use the FFT
solver where the types carry impedance formulas only, as those of the library
do, or where an impedance depends on the frequency in a way that one value each
of R, L and C does not describe. Use the state-space solver for a voltage
source, whose current is then part of the answer, and for a source that is
still on at the end of the window. Where both are possible, running both is the
cheapest cross-check the package offers.

## Describe the network for both solvers

The impedance formulas serve the stationary solve and the FFT solver; the
lumped fields serve the state-space solver. Declare both when you want to
compare:

```python
--8<-- "docs/snippets/transient.py:network"
```

## The source waveform

The waveform factories of `gi.waveforms` take **peak** values of the
instantaneous current, whereas `Source.values` holds RMS phasors: a fault
current of 1000 A RMS has the amplitude $\sqrt 2 \cdot 1000$ A. `step`,
`sinusoidal_with_dc_offset` (switched sinusoid with a decaying DC offset,
`dc_amplitude`, `dc_decay_tau`) and `damped_oscillation` are provided; any
vectorised callable `f(t)` works. Both solvers use the waveform as the
literal injection and ignore `Fault.scalings` — scale the waveform itself; a
fault with scalings other than 1 is announced (`TRANSIENT_MODEL`).

```python
--8<-- "docs/snippets/transient.py:waveform"
```

## Solve and read the result

`study.set_observation(buses=..., branches=...)` names what is recorded;
`study.solve(t_end=..., dt=..., solver=...)` returns a `ResultTransient` with
`time_s`, `epr_t[bus]` and `i_branch_t[branch]` (instantaneous values, in the
earth-side sign frame of the stationary results) and `to_polars()` for a long
frame. `progress=` and `should_cancel=` report and stop a long solve.

```python
--8<-- "docs/snippets/transient.py:solve"
```

```python
--8<-- "docs/snippets/transient.py:steady_state"
```

## The warnings of a transient study

| Code | Solver | Meaning |
|---|---|---|
| `TRANSIENT_MODEL` | both | FFT: the window ends while the response still rings — lengthen `t_end` or pass `zero_pad=True` — or stations have no path to earth at 0 Hz, and the response lacks its constant component; state space: `M_mutual` exceeds `L_self` (a unit slip); both: the fault carries scalings |
| `TRANSIENT_SOURCE_NOT_CONNECTED` | both | a source with a waveform does not feed the fault and injects nothing: no active branch joins it to the fault bus, it belongs to another voltage level, or the impedance of a voltage source is infinite at `f_eval` |
| `PHASE_PROXY` | both | branches without a `phase_impedance_formula` decide how the phase current divides in a mesh, or how large the current of a voltage source is |
| `SOURCE_WITHOUT_PHASE_PATH` | both | only screens join a source to the fault bus, no phase conductor |
| `TRANSIENT_WITHOUT_NEUTRALS` | both | neutral-point elements and the charging currents of the branches take no part |
| `TRANSIENT_BRANCH_SKIPPED` | state space | the screens of branches without `R_self`/`L_self` are missing; their phase conductors carry current all the same |
| `TRANSIENT_RESISTIVE_COUPLING_IGNORED` | state space | mutual data on screens without inductance is ignored |
| `DC_LIMIT` | both | FFT: every grid contains a 0 Hz bin, so every formula is evaluated at DC; state space: with `f_eval=0` a phase conductor in a loop has no resistance; see [Harmonics, fault scalings and DC](harmonics.md#direct-current-f-0) |

They arrive as warnings; collect them with
`groundinsight.diagnostics.collecting()` around `solve`. Details:
[Warnings and diagnostics](../reference/warnings.md).

## Memory and time

The FFT solver assembles a dense $n \times n$ admittance matrix per frequency
bin — $16\,n^2$ bytes for $n$ active buses — in batches of at most 512 bins
that stay within the byte budget `fft_block_bytes` of `solve`, 256 MiB by default. The
budget binds from about 180 buses on; a 400-bus solve over 1001 bins peaks at
about 0.3 GB. Every loop of the phase conductors takes a few columns more, so in
a dense mesh the budget binds earlier, on a grid of 10 by 10 stations already.
A smaller budget saves memory and costs time on mid-size
networks (150 buses, 1001 bins: 0.7 s at the default, 4.5 s at 1 MiB); the
result does not change. The state-space solver's cost grows linearly with the
number of samples.

## Output

```text title="Output of transient.py"
stationary EPR at S: 381.2 V (RMS)
        fft: steady-state RMS 381.2 V, peak 539.3 V, codes []
state_space: steady-state RMS 381.2 V, peak 539.3 V, codes []
```

Both solvers reproduce the stationary result in the steady state. The peak is √2
times the RMS value, plus a small switching transient.

**Check it by hand.** For the two-bus line the earth current is
$I_E = I\,(Z_s - Z_m)/(Z_{UW} + Z_S + Z_s)$ with
$Z_s = (0.2 + j\,2\pi\,50 \cdot 1.2\cdot10^{-3}) \cdot 3 = 0.6 + 1.131j\ \Omega$ and
$Z_m = j\,2\pi\,50 \cdot 10^{-3} \cdot 3 = 0.942j\ \Omega$:
$U_E = 2 \cdot 1000 \cdot |0.6 + 0.188j| / |3.1 + 1.131j| = 381.2$ V. Without
the coupling ($Z_m = 0$) it would be
$2 \cdot 1000 \cdot |0.6 + 1.131j| / |3.1 + 1.131j| = 776.0$ V, twice as much. The
test suite checks both solvers against this closed form.
