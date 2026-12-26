# Transient simulations

The `groundinsight.simulation.transient` module extends the package
beyond the steady-state phasor solve into the time domain. A
`TransientStudy` binds a network, an active fault and one or more
user-defined source waveforms together and produces a
`ResultTransient` with EPR and shield-current time series at the
declared observation points.

## Physical / modelling context

The frequency-domain solver answers *"given a sinusoidal injection at
frequency $f$, what is the EPR?"*. Real fault currents are
non-sinusoidal: they switch on at fault inception, may carry an
exponentially decaying DC offset, and switch off again at clearing.
Two complementary solver paths are implemented to capture that
behaviour:

- **FFT solver (`solver="fft"`)** — samples the user waveform on a
  regular time grid, transforms to the frequency domain via NumPy's
  real-valued FFT, solves the network at every FFT bin, and transforms
  the bus voltages back via IFFT. It evaluates the impedance formulas of
  `BusType` and `BranchType` at every bin and is therefore consistent
  with the stationary results bin-by-bin. Only current sources are
  accepted. The DFT's periodicity is checked at the end of the window and
  `solve(..., zero_pad=True)` solves on a doubled window when the
  response has not decayed.
- **State-space solver (`solver="state_space"`)** — assembles a
  modified-nodal-analysis ODE system $\dot x = A x + B u$,
  $y = C x + D u$ from the lumped RLC fields on `BusType` and
  `BranchType` (`R_formula`, `L_formula`, `C_formula`,
  `R_self_formula`, `L_self_formula`, `C_self_formula`,
  `R_mutual_formula`, `M_mutual_formula`) and integrates with
  `scipy.signal.lsim`. It takes current and voltage sources and
  models the capacitance of a branch as a pi-section.

Both calculate the network of `gi.run_fault`: electrodes, shields and
phase conductors, with the coupling between them and between the branches
of a [trench](../explanation/trench.md). A current source sends its
current to the fault, divided in a mesh as the impedances have it at
every instant; the current of a voltage source follows from its whole
loop. The phase conductors enter through `phase_impedance_formula`, which
a mesh and a voltage source need. Only a source that feeds the fault
injects, by the rule of the stationary solve.

Source waveforms are produced by the small library in
[`groundinsight.simulation.waveforms`](#waveforms): `step`,
`sinusoidal_with_dc_offset` (the textbook
single-line-to-ground fault current with DC asymmetry) and
`damped_oscillation`. Custom waveforms are any vectorised callable
`f(t) -> values`. A waveform gives instantaneous values, so its
`amplitude` is a **peak** value, while `Source.values` holds RMS phasors:
a fault current of 1000 A RMS has the amplitude $\sqrt 2 \cdot 1000$ A.

## Example

```python
# fragment: assumes a network `net` with the current source "infeed", the fault "fault1", the bus "bus_fault" and the branch "cable_1"
import math

import groundinsight as gi
from groundinsight import waveforms

# Assume `net` is a built network with one current source 'infeed'
# and a fault 'fault1'.

study = gi.TransientStudy(network=net, fault="fault1")
study.set_source_waveform(
    "infeed",
    waveforms.sinusoidal_with_dc_offset(
        amplitude=math.sqrt(2) * 1e3,   # peak value: a fault current of 1000 A RMS
        frequency_hz=50.0,
        t_on=0.02, t_off=0.12,
        dc_amplitude=500.0,             # initial value of the DC offset, in A
        dc_decay_tau=0.05,
    ),
)
study.set_observation(buses=["bus_fault"], branches=["cable_1"])

result = study.solve(t_end=0.2, dt=1e-4, solver="fft")

# Plot the time series
gi.plot_epr_transient(result=result, title="EPR transient")
gi.plot_branch_current_transient(result=result, title="Shield current")

# Long-format DataFrame for further post-processing
df = result.to_polars()
```

Switching to the state-space solver only requires changing the
`solver` argument and ensuring the network's bus and branch types
carry the lumped RLC formulas required by the ODE form. That path reads
those values at one frequency — the smallest strictly positive entry of
`network.frequencies` unless `solve(..., f_eval=...)` names another one —
and rejects a negative `R`, `L` or `C` instead of dropping the element.

Both solvers ignore `Fault.scalings` (the source waveform is the literal
injection) and both warn when the active fault carries any. See
[Transient simulation](../transient.md) for the derivations, the
limitations of each path and the measured cross-checks.

### Memory of the FFT solver

The FFT solver assembles the dense $n \times n$ admittance matrices of up
to 512 frequency bins at a time and hands them to LAPACK as one stacked
array — $16\,n^2$ bytes per bin for $n$ active buses. Since audit pass 19
the batch also stays within a byte budget, `solve(..., fft_block_bytes=...)`,
256 MiB by default, which binds from 182 buses on. The fixed 512-bin batch
needed 1.3 GB at 400 buses and 8.2 GB at 1000, and the previous batch was
still alive while the next one was assembled; with the default budget a
400-bus solve over 1001 bins peaks at about 0.3 GB. The budget changes the
memory, not the result: every bin is an independent solve, and the
spectra are bit-identical to the old batching. A very small budget does
cost time on mid-size networks, because each batch is one assembly pass
over all elements — 150 buses and 1001 bins take 0.7 s at the default and
4.5 s at 1 MiB (two bins per batch). A single matrix larger than the
budget is solved one bin at a time, with a log message.

```python
# fragment: continues the study above
result = study.solve(t_end=0.2, dt=1e-4, solver="fft",
                     fft_block_bytes=64 * 2**20)   # 64 MiB per batch
```

## API reference

### Transient study and result

::: groundinsight.simulation.transient

### Waveforms

::: groundinsight.simulation.waveforms

The matching matplotlib helpers `plot_epr_transient` and
`plot_branch_current_transient` are documented on the
[Plotting](plotting.md) page.
