# Transient simulation

The stationary solver described in [Model and assumptions](explanation/theory.md) operates in the
phasor domain: one linear system per frequency, RMS / per-frequency
post-processing. Many fault studies in low- and medium-voltage grounding
analysis need a *time-domain* answer instead — for example to look at the
fault-on / fault-off transient, the asymmetric peak with a decaying DC
component, the L/C ringing on a switching edge, or the post-clearing
ring-down of a grounding network with non-zero capacitive coupling.

`groundinsight` ships two solvers for this. They share the user-facing
contract — define waveforms per source, declare observation points, get
back a `ResultTransient` with time series — but they take fundamentally
different mathematical paths. This page derives both, lists the
assumptions each one makes, and explains where one is the right choice
over the other.

```python
# fragment: assumes a network `network` with the source "src" and the fault "F1"
study = gi.TransientStudy(network, fault="F1")
study.set_source_waveform("src", waveforms.sinusoidal_with_dc_offset(...))
study.set_observation(buses=["b10"], branches=["L_09_10"])

result_fft = study.solve(t_end=0.2, dt=1e-4, solver="fft")
result_ss  = study.solve(t_end=0.2, dt=5e-5, solver="state_space")
```

## Problem statement

For a linear, time-invariant grounding network with a single excitation
$u(t)$ at one source and a fixed topology between the observation start
$t = 0$ and the end $t_{\text{end}}$, the response at any observation
point is the convolution

$$
y(t) \;=\; \int_{0}^{t} h(t - \tau)\, u(\tau)\, \mathrm{d}\tau
$$

where $h(t)$ is the impulse response from the source's input port to the
observation point. The two solvers are two ways of evaluating this
convolution numerically; both, when applied to the same physical model
with the same input and zero initial conditions, return the same
$y(t)$ to numerical precision.

## Phase currents

Both solvers calculate the network of the stationary solve
([One coupled solve](explanation/phase-currents.md#one-coupled-solve)):
electrodes, shields and the phase conductors next to them. A shield couples to
the phase conductor of its branch, so its current depends on where the phase
currents flow:

- with a **current source on a radial network**, every branch between source
  and fault carries the source current;
- in a **ring or mesh** that current divides between the routes, at every
  instant as the resistances and inductances of all conductors have it. A DC
  offset divides differently from the 50 Hz current it comes with;
- the current of a **voltage source** follows from its whole loop: the source,
  the phase conductors to the fault, and the earthing system through which it
  returns.

Both solvers write the phase currents of the branches as

$$
\underline{i}_p \;=\; P\,\underline{i}_{\text{source}} + T\,\underline{i}_{\text{loop}}
$$

with entries 0 and ±1. A spanning tree of the phase conductors around the
fault bus holds one way from every bus to the fault. A current source sends
its current along the tree ($P$). Every branch outside the tree closes a mesh,
and every voltage source closes a loop over the tree and the earthing system
($T$). Kirchhoff's voltage law around each loop gives one equation per loop
current. A radial network with current sources has no loop; there the phase
currents are prescribed, and the impedance of the phase conductors is not
needed.

In a loop it is: `phase_impedance_formula` describes a phase conductor as in the
stationary solve, and without it the same
[proxy](explanation/phase-currents.md#without-the-formula-the-proxy) takes its
place, with the same warning (`PHASE_PROXY`). Branches that lie in one
[trench](explanation/trench.md) couple with all their conductors.

**Electrodes in the same soil** influence each other in both solvers as in the
[stationary solve](explanation/soil-coupling.md). An electrode of such a group with
an `L_formula` or a `C_formula` is refused: nothing in the model says how much of
the current beside its resistance the neighbours feel.

**Which sources take part.** A source with a waveform injects if it feeds the
fault in the stationary solve as well: active branches connect it to the fault
bus, and it belongs to the voltage level that carries the fault. Any other one
injects nothing and is named in a warning (`TRANSIENT_SOURCE_NOT_CONNECTED`),
and so is a voltage source whose `source_impedance` is infinite. The state-space
solver raises a `ValueError` for a source at a station that is switched off. A
source without a waveform is not part of the study.

**The steady state** of a sinusoid is the phasor solution of `gi.run_fault`: at
every frequency in the FFT solver, at $f_{\text{eval}}$ in the state-space
solver. The test suite checks that on random networks to ten digits, and the
way there against a solver of its own that keeps the current of every single
conductor as an unknown, and against
[ngspice](explanation/program-comparison.md#in-the-time-domain).

## FFT solver

### Derivation

For an LTI system, multiplication in the frequency domain replaces
convolution in the time domain:

$$
Y(f) \;=\; H(f)\, U(f).
$$

In `groundinsight` the transfer function $H(f)$ is *not* stored as an
analytic expression; instead it is evaluated implicitly per frequency by
re-using the existing nodal solver. Pick a regular time grid

$$
t_k \;=\; k\,\Delta t,\quad k = 0,\dots,N-1,
$$

with $N$ even. The discrete real-valued FFT of the source samples is

$$
U_m \;=\; \sum_{k=0}^{N-1} u(t_k)\,e^{-2\pi\mathrm{i}\, km / N},
\qquad m = 0,\dots,\tfrac{N}{2},
$$

evaluated on the frequency grid $f_m = m / (N\,\Delta t)$ (the real-FFT
frequencies). The Nyquist limit is $f_{\max} = 1 / (2\,\Delta t)$.

For each $f_m$ the solver builds the per-frequency admittance matrix
$Y(f_m)$ from the network's `BusType.impedance_formula` and
`BranchType.self_impedance_formula` (exactly the same matrices the
stationary `run_fault` builds at $f = 50\,\mathrm{Hz}$), then solves

$$
Y(f_m)\,\underline{v}(f_m) \;=\; \underline{i}(f_m)
$$

with $+U_m$ at the source bus and $-U_m$ at the fault bus on the right-hand
side, and with what the phase currents induce. In the shield of a branch they
drive the current $-k\,\underline{i}_p$, $k = Z_m/Z_{\text{self}}$, which enters
$\underline{i}$ at the two ends of the branch. With the
[phase currents](#phase-currents) from above,

$$
Y\,\underline{v} \;=\; \underline{J}_0 + J_T\,\underline{i}_{\text{loop}},
$$

$\underline{J}_0$ the injection of the sources and of the shield currents they
induce, $J_T$ the same for one ampere in every loop. The voltage along a phase
conductor is $Z_{\text{red}}\,i_p + k\,(v_{\text{to}} - v_{\text{from}})$ with
$Z_{\text{red}}$ from `phase_impedance_formula`, so Kirchhoff's voltage law
around the loops reads

$$
\left[T^{\mathsf T} Z_{\text{red}}\,T + J_T^{\mathsf T}\,Y^{-1} J_T\right] \underline{i}_{\text{loop}}
\;=\; -\left[T^{\mathsf T} Z_{\text{red}}\,P\,\underline{i}_{\text{source}}
      + J_T^{\mathsf T}\,Y^{-1} \underline{J}_0\right].
$$

One factorisation of $Y(f_m)$ serves all right-hand sides, and without a loop
there is a single one.

For each observation bus $b$ the resulting spectrum
$\underline{v}_b(f_m)$ is transformed back into the time domain via the
inverse real FFT:

$$
y_b(t_k) \;=\; \frac{1}{N}\sum_{m=0}^{N/2} \underline{v}_b(f_m)\,
              e^{+2\pi\mathrm{i}\,km / N}\,(\text{conjugate-symmetric reconstruction}).
$$

Branch currents are computed analogously: each shield's frequency-domain
current is $(\underline{v}_{\text{to}} - \underline{v}_{\text{from}})/Z_{\text{self}} - k\,\underline{i}_p$,
transformed back in the same way.

### Implementation notes

*Compile cache.* The compiled SymPy callables for every type's impedance
formula are cached, so even at $\sim 2000$ FFT bins each unique formula
is parsed exactly once.

*Every formula at every bin.* The grid reaches up to
$1/(2\,\Delta t)$, 25 kHz at $\Delta t = 20\,\text{µs}$, and the formulas are
evaluated there as well. An impedance has to be passive at all of these
frequencies. In a [trench](explanation/trench.md) the mutual resistance of the
earth return grows with the frequency, so a cable whose self impedance has a
constant earth-return resistance, fitted at 50 Hz, is refused with an error that
names the frequency. Write that part as a term in `f`, as the types of the
library have it, or use the state-space solver, which reads all values at one
frequency.

*Time grid.* Both solvers use the same grid: $N = \operatorname{round}(t_{\text{end}}/\Delta t)$
samples over $t = 0 \dots (N-1)\Delta t$, rounded *up* to an even $N$ so that
`rfft`/`irfft` round-trip cleanly. $N\,\Delta t$ — the *period* of the DFT
window — is therefore never shorter than the requested $t_{\text{end}}$, which
is what keeps a source that repeats with $t_{\text{end}}$ exactly on a bin.
The rounding is logged at debug level.

*DC bin.* The lowest FFT bin sits at $f_0 = 0$, so **every** transient run
evaluates every impedance formula at zero frequency — there is no such thing
as a transient study that avoids DC. Three cases have to be told apart there,
and all of them arrive as `NaN` or `inf` in floating point: a removable
singularity such as Carson's earth-return term (limit 0, so the conductor
tends to its DC resistance), a true pole such as a series capacitance
(infinite, i.e. the open circuit it should be) and a genuine formula error
(raises). A real part of $-\infty$ — a `log(f)` term without a factor $f$ — is
refused at this bin, even when the network lists no 0 Hz and its stationary
study accepts the same formula. A phase conductor that is open in this bin is
no way for a direct current, as in `gi.run_fault` at 0 Hz. A purely inductive
element is an exact
*short circuit* at DC; since zero has no reciprocal, that one bin uses a small
finite stand-in and warns with a `DCLimitWarning`. Up to v0.4.0 such an
element was dropped from the matrix instead, i.e. a short circuit was
modelled as a disconnection — see
[Direct current (`f = 0`)](explanation/dc.md#an-ideal-bond-is-a-short-circuit-and-a-short-circuit-has-no-admittance)
for the measured error and for when to merge the two buses instead.
Stations without a path to earth at 0 Hz, because all electrodes of their group
are capacitive, have no defined potential in this bin. It is then left out for
the whole network, and a `TransientModelWarning` says so if the source has a
constant component: potentials and currents lack theirs. Where shields join the
source to the fault, a finite resistance to earth at one of these stations brings
it back; 10 MΩ will do. Stations without a path to earth in any other bin are
refused, with the message of `gi.run_fault`.

### Limitations

- **LTI and fixed topology.** The FFT solver assumes the network is the
  same at every $f_m$ that the FFT visits. Topology changes
  mid-simulation (e.g. a breaker that opens half-way through the
  trace) are not modelled.
- **Wraparound.** The DFT is implicitly periodic. If the network's
  impulse response has not decayed by $t_{\text{end}}$, the tail
  wraps around and corrupts the start of the next "period", which is
  what the user sees as the simulation start. Measured on an $R \parallel L$
  bus with a fault pulse at $0.1\,\mathrm{s}$ and a $0.4\,\mathrm{s}$
  window: an EPR of $45.9\,\mathrm{V}$ at $t = 0$, i.e. *before* the fault,
  and a post-fault peak 37 % below the state-space answer. Choose
  $t_{\text{end}} \gg \tau_{\text{slowest}}$ in practice. The solver checks
  the last sample of the window against the peak and raises a
  `TransientModelWarning` when it is above 1 %, and `solve(..., zero_pad=True)`
  solves on a window twice as long and reports only its first half — the
  same trace at twice the solve cost, with the wrap pushed out of the
  reported interval.
- **Aliasing.** Source-waveform content above the Nyquist
  $1 / (2\,\Delta t)$ is folded back into the resolved band. Sharp
  switching edges have nominally infinite bandwidth; the FFT result
  shows Gibbs-style ringing on the rising/falling edges.
- **The Nyquist bin is real.** With an even $N$ the last bin
  $f_{N/2} = 1/(2\,\Delta t)$ has no conjugate partner, and `irfft`
  discards its imaginary part. Whatever phase shift the network applies at
  exactly the Nyquist frequency is therefore lost. It matters only for a
  network whose response is still significant at $f_{\max}$, which is the
  same condition that makes the aliasing above unacceptable — halve
  $\Delta t$ and both go away.
- **Fault scalings are not applied.** `Fault.scalings` weights the source
  phasors per frequency in the stationary solve. Both transient solvers take
  the source *waveform* as the literal injection instead — the waveform
  already carries the spectral content, and the FFT bin grid is set by
  $t_{\text{end}}$ and $\Delta t$ and has no relation to
  `network.frequencies`. A fault carrying scalings other than 1 raises a
  `TransientModelWarning`; scale the waveform itself if the transient is
  meant to carry the same weighting as the stationary solve.
- **A frequency-independent reactance is acausal.** A real impulse response
  requires $Z(-f) = \overline{Z(f)}$. A formula such as `(0.25 + I*0.6)*l`,
  where the reactance does not scale with $f$, does not satisfy that: the
  reconstructed kernel has a small non-zero part *before* the excitation
  (1.6–2.8 % of the peak, measured). It is a modelling artefact, not a
  solver defect — write reactances as `I*2*pi*f*L` and the artefact
  disappears. The stationary solver is unaffected, because it never
  reconstructs a time-domain kernel.
- **Sign of the transient EPR at the fault bus.** The injection convention
  is `+I` at the source bus and `-sum(I)` at the fault bus (the same one the
  stationary solver uses), so a *positive* fault current produces a
  *negative* EPR at the fault bus in the time series. The stationary result
  reports magnitudes and hides this. Take $|u(t)|$, or compare the two
  solvers' traces rather than their signs.
- **Voltage sources.** The FFT solver takes current sources only. A voltage
  source with a waveform is rejected at `solve()` time, with a pointer to the
  state-space solver.

## State-space solver

### Elements and unknowns

The state-space path reads the lumped values of the types at one frequency
$f_{\text{eval}}$ and builds an explicit ODE system from them. Every active bus
has up to three parallel paths to remote earth: a resistance $R_k$
(mandatory), an inductance $L_k$ and a capacitance $C_k$ (both optional). The
shield of a branch is a resistance and an inductance in series, coupled to its
phase conductor by a mutual resistance and inductance. The unknowns are

- the potentials $\underline{v}$ of the buses, and
- the currents $\underline{i}$ of everything that has an inductance: the
  inductances of the electrodes, the shields (positive from `from_bus` to
  `to_bus`), and the loops of the [phase currents](#phase-currents).

A shield without an inductance is part of the conductance matrix $G$ of the
electrodes, and so are the [mutual resistances](explanation/soil-coupling.md#the-model)
of electrodes in the same soil.

### Equations

Kirchhoff's voltage law along the shields and around the loops, and his current
law at the buses, read

$$
\begin{aligned}
L\,\dot{\underline{i}} + L_w\,\dot{\underline{w}} + R\,\underline{i} + R_w\,\underline{w}
  &= C_u\,\underline{v} + E\,\underline{w}, \\
C\,\dot{\underline{v}} + G\,\underline{v} + C_u^{\mathsf T}\,\underline{i} &= J\,\underline{w}
\end{aligned}
$$

with the waveforms $\underline{w}$ of the sources. $C_u$ holds the ends of every
shield and of every loop, $E$ the voltage source of a loop, and $J$ the current
sources, $+1$ at their bus and $-1$ at the fault bus.

$L$ and $R$ follow from the conductors. Let $\mathcal{L}$ and $\mathcal{R}$ be the
symmetric matrices of all shields and phase conductors that carry a current,
with the coupling between them. The shield currents are unknowns themselves, the
phase currents are $P\,\underline{i}_{\text{source}} + T\,\underline{i}_{\text{loop}}$, so a
matrix $S$ with the entries of $T$ gives all conductor currents by the unknown
ones and a matrix $S_w$ with those of $P$ by the waveforms:

$$
L = S^{\mathsf T} \mathcal{L}\,S,\quad R = S^{\mathsf T} \mathcal{R}\,S,\quad
L_w = S^{\mathsf T} \mathcal{L}\,S_w,\quad R_w = S^{\mathsf T} \mathcal{R}\,S_w .
$$

The coupling between shield and phase conductor needs no separate treatment.
It is part of both matrices, for a current source, for a mesh and for a voltage
source alike, and so is the coupling between the branches of a trench.

**The phase conductor.** The package gets it as
$Z_{\text{red}} = Z_{pp} - Z_m^2/Z_s$ (`phase_impedance_formula`). At
$f_{\text{eval}}$ that is taken apart into the resistance and inductance of the
conductor itself, $Z_{pp} = Z_{\text{red}} + Z_m^2/Z_s$. If those are constants,
the result is exact at all frequencies, although $Z_{\text{red}}$ is not
proportional to anything simple. A $Z_{\text{red}}$ that is too small makes
$\mathcal{L}$ or $\mathcal{R}$ the matrix of a system that gives off energy; a
positive-sequence impedance from a data sheet, which leaves out the earth return
and the losses in the shield, can be that. Where currents would grow without a
source, the solver raises a `ValueError` that names the branches.

### State-space form

The derivative of the waveforms does not have to be formed. The substitution

$$
\underline{z} \;=\; \underline{i} + L^{-1} L_w\,\underline{w}
$$

removes it, and $\underline{w}$ enters as an ordinary linear input. What has no
derivative of its own is a linear function of the other unknowns and of
$\underline{w}$: the potential of a bus without capacitance, and the current of a
loop in which every impedance is a resistance. With $\underline{x}$ for the
unknowns that have a derivative and $\underline{y}$ for those that do not, the
system is

$$
\begin{bmatrix} D\,\dot{\underline{x}} \\ 0 \end{bmatrix}
=
\begin{bmatrix} K_{xx} & K_{xy} \\ K_{yx} & K_{yy} \end{bmatrix}
\begin{bmatrix} \underline{x} \\ \underline{y} \end{bmatrix}
+
\begin{bmatrix} F_x \\ F_y \end{bmatrix} \underline{w},
$$

$D$ made of the inductances and capacitances. The second row is solved once for
$\underline{y}$, and the first becomes

$$
\dot{\underline{x}} \;=\;
\underbrace{D^{-1}\!\left(K_{xx} - K_{xy} K_{yy}^{-1} K_{yx}\right)}_{A}\,\underline{x}
+ \underbrace{D^{-1}\!\left(F_x - K_{xy} K_{yy}^{-1} F_y\right)}_{B}\,\underline{w}.
$$

Potentials and shield currents are recovered from $\underline{x}$ and
$\underline{w}$ by the same substitutions.

### Voltage sources

A Thévenin source is its EMF $u(t)$ in series with

$$
R_{\text{src}} \;=\; \mathrm{Re}\,Z_{\text{src}},
\qquad
L_{\text{src}} \;=\; \mathrm{Im}\,Z_{\text{src}}\,/\,(2\pi f_{\text{eval}}).
$$

Its loop runs through the phase conductors to the fault and back through the
earthing system, so the rise of the fault current, its DC offset and its final
value follow from the whole circuit. `source_impedance` is the impedance of the
infeed alone, as for `gi.run_fault`. Up to version 2026.12.1 the loop left the
phase conductors out; where their impedance was added to `source_impedance` by
hand, take it out again. A capacitive `source_impedance` is refused.

A voltage source at the fault bus itself drives its current through the station
and none through the earthing network, as in the stationary solve.

#### Which frequency is $f_{\text{eval}}$?

The state-space model carries one set of `R` / `L` / `C` values and treats
them as frequency-independent, so one entry of `network.frequencies` has to
be chosen as the operating point. The default is the **smallest strictly
positive** frequency in the list, and `solve(..., f_eval=...)` selects a
different one explicitly (it must be one of `network.frequencies`, because
that is where the lumped tables are stored). A list position such as
`frequencies[0]` would not be a physical choice: with `frequencies=[0, 50]`
it would parameterise the model at DC, where
$L_{\text{src}} = \mathrm{Im}\,Z_{\text{src}} / \omega$ is not defined. A reactive $Z_{\text{src}}$ combined with
$f_{\text{eval}} = 0$ is rejected with a `ValueError` rather than turned
into a purely resistive source.

With $f_{\text{eval}} = 0$ and current sources the solver settles at the direct
current of `gi.run_fault`, also behind a series capacitor and where a phase
conductor without a resistance gets the
[stand-in](explanation/dc.md#an-ideal-bond-is-a-short-circuit-and-a-short-circuit-has-no-admittance)
of the stationary solve (`DC_LIMIT`). How fast it gets there is another matter:
an impedance at 0 Hz says nothing about an inductance, so the phase conductors of
a loop have none beyond their coupling to the shield. Read the final state from
such a run, not the way to it.

### Pi-section lumping of branch shunt capacitance

Each grounding branch with a defined `C_self_formula` is treated as a
pi-section: $C_{\text{self}}/2$ is added to each endpoint bus's
effective capacitance. Buses with non-zero effective $C$ become
capacitive states (see [State-space form](#state-space-form));
for branches without `L_self` the lumping still happens but only
modifies the bus's algebraic capacitance term. The rule is purely
additive: a substation with its own grounding capacitance plus two
adjacent cables sees

$$
C_{\text{eff},k} \;=\; C_{\text{bus},k} + \tfrac{1}{2}\sum_{j \in \mathcal{E}(k)} C_{\text{self},j}.
$$

For a uniform ring topology this simplifies to
$C_{\text{eff}} = C_{\text{branch}}$ at every bus.

### Time integration

`scipy.signal.lsim` is used for the actual ODE integration. For an LTI
system on a regular time grid it discretises the state-space form via
the matrix exponential

$$
\Phi \;=\; \exp(A\,\Delta t),
\qquad
\Gamma \;=\; \int_0^{\Delta t} \exp\!\bigl(A(\Delta t - \tau)\bigr)\,B\,\mathrm{d}\tau,
$$

and steps through the discrete-time system

$$
\underline{x}_{k+1} \;=\; \Phi\,\underline{x}_k + \Gamma\,\underline{u}_k
$$

with first-order hold on the input. Both $\Phi$ and $\Gamma$ are
computed *once* (per integration step size $\Delta t$); each subsequent
sample is just a matrix-vector product. There is no Runge-Kutta
function evaluation, no adaptive step control, no event detection — for
the LTI case this is a strict win over a generic ODE solver.

### Limitations

- **LTI.** The current implementation cannot handle nonlinear elements
  (saturable inductors, surge arresters, arc models). Adding a
  nonlinear path requires switching to `scipy.integrate.solve_ivp` with
  an implicit method.
- **Fixed topology.** Switching events are modelled via the source
  waveform window (`t_on`, `t_off` of the waveform factories), not via
  topology changes mid-integration. A real breaker that opens at a
  zero crossing, or an arc that re-strikes, would need event detection
  and state continuation between segments.
- **One operating point for R, L and C.** The lumped values, the phase
  impedances and the coupling of a trench are read at a single
  $f_{\text{eval}}$ (see [above](#which-frequency-is-f_texteval)); a
  frequency-dependent earth-return resistance is therefore represented by
  its value at that one frequency.
- **Coupling needs an inductance.** A shield whose type gives `R_self` but no
  `L_self` is a plain resistance; its mutual values and its neighbours in a
  trench are left out, and the solver says so
  (`TRANSIENT_RESISTIVE_COUPLING_IGNORED`).
- **Fault scalings are not applied**, exactly as in the FFT solver — the
  source waveform is the injection. A fault carrying scalings other than 1
  raises a `TransientModelWarning`.
- **Passivity is checked, not repaired.** A negative `R_self`, `L_self`,
  `C_self`, bus `L` or bus `C` is rejected with a `ValueError`. Dropping
  such an element instead would read as a lossless and therefore
  never-decaying network rather than as the formula error it is. A mutual inductance above the branch's own `L_self` is not realisable
  for two coupled conductors and raises a `TransientModelWarning` (it is
  almost always a mH/H unit slip, worth a factor of 1000 on the coupled EPR).

## When to choose which solver

The two solvers, applied to the *same* physical network with the *same*
input and zero initial conditions, return the same time series, provided that
the resistances, inductances and capacitances of the network do not depend on
the frequency, and that the FFT window is long enough for the response to decay
in it. The second condition is checked and warned about. The remaining
differences are practical, not mathematical:

| Concern | FFT | State-space |
| --- | --- | --- |
| Source types | current only | current + voltage (Thevenin) |
| Coupling, division in a mesh, [trench](explanation/trench.md) | with the formulas at every bin | with the values at $f_{\text{eval}}$ |
| Impedance model | full $Z(f)$ per bin from the formulas | lumped R/L/C at one $f_{\text{eval}}$ |
| Bus capacitance | via `impedance_formula` | via `C_formula` and pi-lumping |
| Fault `scalings` | ignored (warns) | ignored (warns) |
| Window artefacts | periodic wraparound, aliasing (warns; `zero_pad=True`) | none |
| Topology change mid-sim | not supported | not supported (yet) |
| Initial conditions | always zero | always zero (extension point) |
| Speed (LTI) | very fast for short traces | very fast via matrix exponential |
| Speed (long traces) | grows with sample count | grows linearly per sample, $\Phi$ reused |
| Future nonlinear elements | impossible | natural via `solve_ivp` |

Both return the same time grid for the same `(t_end, dt)`, so the two traces
can be compared element-wise without resampling — the cheapest cross-check
the package offers.

Use the FFT solver when:

- the source is a current source (any waveform, including a switched
  sinusoid with DC offset) and its waveform ends within the window,
- the types carry impedance formulas only, as those of the library do,
- the impedances are genuinely frequency-dependent and you want them
  evaluated at every bin rather than at one operating point,
- you want a cross-check against the stationary solver, which uses the same
  matrices.

Use the state-space solver when:

- the source is a Thevenin voltage source, so that rise, DC offset and
  division of the fault current are part of the answer,
- the source is still on at the end of the window, or you need clean
  post-clearing ring-down behaviour (the FFT can have wraparound artifacts
  there if $t_{\text{end}}$ is short),
- you plan to extend the model with nonlinear elements, custom event
  handling, or non-zero initial conditions in a future iteration.

## Why the state-space integration is fast

A common surprise from users with a Matlab/Simulink background is that
the state-space solver runs at least as fast as the FFT
solver, even for a 20-bus ring with mutual coupling and pi-lumped
capacitances. Several factors combine:

1. **Closed-form LTI integration.** `lsim` discretises the LTI system
   once per $\Delta t$ via the matrix exponential. The inner loop is
   a pair of matrix-vector products, not the 4–7 function evaluations
   of a Runge-Kutta step plus adaptive step control.
2. **One-shot algebraic elimination.** The Schur complement that
   eliminates $\underline{y}$ runs once at matrix-build time. A
   generic DAE solver iterates the algebraic sub-system at every
   integration step.
3. **Small dense matrices on BLAS/LAPACK.** A 20-bus ring with mutual
   coupling has on the order of 50 states; the resulting $50 \times 50$
   matrices fit in CPU cache and run at SIMD-vectorised speed. Block
   diagram engines that route signals between hundreds of separate
   blocks pay overhead for every connection.
4. **Pure linear network.** No nonlinear element forces a Newton
   iteration per step; no event detection forces step refinement.

The combination is essentially a hand-tuned LTI integrator without any
of the bells and whistles a general-purpose simulation engine has to
provide. As soon as nonlinear elements, real switching events, or
adaptive step control are needed the speed advantage closes — at that
point the path forward is `scipy.integrate.solve_ivp` with an implicit
method, which is an extension point of the current implementation.
