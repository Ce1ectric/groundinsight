# tests/test_audit_pass19_transient.py

"""
Audit pass 19 -- transient solver: PH2, PH-L1, PH15 and P8.

* **PH2** -- the state-space solver distributed the phase current over the
  routes of a ring with the enumerated source-to-fault paths and
  ``parallel_coefficient`` (default 1.0), i.e. the legacy
  ``phase_current_mode="paths"``. In a symmetric four-bus ring the steady-state
  EPR at the fault came out at 338.3 V -- exactly the ``"paths"`` result --
  against 166.6 V from the stationary default ``"auto"`` (+103 %), without a
  warning. The pass took the split from the solve of ``"auto"`` at one
  frequency; by now the currents of the phase conductors are part of the
  equations, so there is no split left that could be wrong.
* **PH-L1** -- the FFT solver did not evaluate the mutual coupling, and its
  warning said "expect a *lower* EPR". Measured, the EPR without coupling is
  *higher* (77.6 V against 49.2 V). By now it evaluates the coupling.
* **PH15** -- ``docs/transient.md`` described the state-space phase factor as
  the "same algorithm as the FFT solver's mutual Norton injection", a coupling
  the FFT solver did not have at the time. No page may name a warning of the
  transient solvers that they do not raise.
* **P8** -- the FFT solver assembled the admittance matrices of 512 frequency
  bins as one dense ``(512, n, n)`` block: 1.3 GB at n = 400, 8.2 GB at
  n = 1000. The block now follows a byte budget.

Second methods (house rule): the stationary phasor solver
(``run_fault(..., phase_current_mode="auto")``), the independent reference
in :mod:`tests._transient_reference` (the current of every shield *and* phase
conductor as an unknown, trapezoidal integration), closed forms
(``1/|1 - Z_m/Z_s|`` for a single coupled branch) and a verbatim copy of the
pre-P8 block solve. The networks of :mod:`tests.test_transient_phase_currents`
cover the coupling in both solvers in full.
"""

import contextlib
import logging
import math
import pathlib
import re
import tracemalloc
import warnings

import numpy as np
import pytest

import groundinsight as gi
from groundinsight import diagnostics
from groundinsight.simulation import waveforms
from groundinsight.simulation.transient import TransientStudy, _time_grid

from tests import _transient_reference as ref
from tests._transient_cases import W50, build
from tests._warning_policy import acknowledge

#: The ring cases split their phase current by the proxy; that split is what
#: the transient solvers have to reproduce.
pytestmark = acknowledge("PHASE_PROXY")


ROOT = pathlib.Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SOURCE = ROOT / "src" / "groundinsight"


# ---------------------------------------------------------------------------
# Networks
# ---------------------------------------------------------------------------


# Cable of the PH2 finding: per km, consistent R/L/M.
_CABLE = dict(R_s=0.29, L_s=0.625 / W50, R_m=0.049, M=0.55 / W50,
              R_p=0.29, L_p=0.625 / W50)


def _electrodes(**resistances):
    return {bus: (R, None, None) for bus, R in resistances.items()}


def _four_bus(ring: bool, lengths=(1.0, 1.0, 1.0, 1.0)):
    """S -- A -- F -- B (-- S): the network of the PH2 finding."""
    ends = [("L1", "S", "A"), ("L2", "A", "F"), ("L3", "F", "B")]
    if ring:
        ends.append(("L4", "B", "S"))
    branches = [
        ref.RefBranch(name, a, b, **{k: v * lengths[i] for k, v in _CABLE.items()})
        for i, (name, a, b) in enumerate(ends)
    ]
    return ref.RefNetwork(_electrodes(S=0.3, A=2.0, F=2.0, B=2.0), branches, [ref.RefSource("s", "S")], "F")


def _mixed_ring():
    """Cable route S-A-F and overhead-line route F-B-S (steel earth wire).

    The two routes have different R/L ratios, so the division of the current
    is complex at 50 Hz and changes with frequency: a DC offset and harmonics
    divide otherwise than the fundamental.
    """
    cable = dict(R_s=0.29, L_s=0.625 / W50, R_m=0.049, M=0.55 / W50,
                 R_p=0.174, L_p=0.75 / W50)
    ohl = dict(R_s=2.5, L_s=0.9 / W50, R_m=0.049, M=0.35 / W50,
               R_p=0.169, L_p=1.25 / W50)
    return ref.RefNetwork(
        _electrodes(S=0.3, A=2.0, F=2.0, B=15.0),
        [
            ref.RefBranch("L1", "S", "A", **cable),
            ref.RefBranch("L2", "A", "F", **cable),
            ref.RefBranch("L3", "F", "B", **ohl),
            ref.RefBranch("L4", "B", "S", **ohl),
        ],
        [ref.RefSource("s", "S")], "F",
    )


def _sine(rms=1000.0, phase=0.0):
    return lambda t: math.sqrt(2.0) * rms * np.cos(W50 * t + phase)


def _offset_fault_current(rms=1000.0, tau=0.04):
    """Fully offset fault current that starts at zero (consistent start)."""
    amplitude = math.sqrt(2.0) * rms
    return lambda t: amplitude * (np.sin(W50 * t - np.pi / 2) + np.exp(-t / tau))


def _state_space(model, *, waves=None, t_end=0.4, dt=1e-5, buses=None,
                 branches=(), fault="F1"):
    study = TransientStudy(model, fault=fault)
    for name, wave in (waves or {"s": _sine()}).items():
        study.set_source_waveform(name, wave)
    study.set_observation(buses=list(buses or model.buses), branches=list(branches))
    result = study.solve(t_end=t_end, dt=dt, solver="state_space")
    return study, result


def _stationary(model, fault="F1"):
    gi.run_fault(model, fault, phase_current_mode="auto")
    return {
        b.name: complex(b.uepr_freq[50.0].real, b.uepr_freq[50.0].imag)
        for b in model.results[fault].buses
    }


def _phasors(result, buses, periods=5):
    t = np.asarray(result.time_s)
    return {b: ref.steady_phasor(t, np.asarray(result.epr_t[b]), 50.0, periods)
            for b in buses}


def _max_rel(a, b):
    scale = max(abs(v) for v in b.values())
    return max(abs(a[k] - b[k]) for k in b) / scale


# ---------------------------------------------------------------------------
# PH2 -- the state-space solver uses the auto phase split
# ---------------------------------------------------------------------------


def test_reference_reproduces_the_stationary_solver():
    """The oracle itself: same model and sign convention as ``run_fault``.

    Measured 1e-15 on the four networks below; without this the reference
    could agree with the transient for the wrong reason. The mixed ring is
    the one whose division of the current depends on the shields and the
    electrodes as well, not only on the phase conductors.
    """
    for label, rn, declare in (
        ("chain", _four_bus(False), False),
        ("ring", _four_bus(True), False),
        ("asym", _four_bus(True, lengths=(0.5, 1.0, 2.0, 1.5)), True),
        ("mixed", _mixed_ring(), True),
    ):
        model = build(rn, name=f"oracle_{label}", declare_phase=declare)
        stationary = _stationary(model)
        reference = ref.phasor_solve(rn, 50.0, [1000.0])["epr"]
        assert _max_rel(reference, stationary) < 1e-12, label


def test_ring_state_space_matches_the_stationary_auto_solve():
    """PH2 acceptance: symmetric ring, steady-state RMS at the fault = ``auto``.

    Pre-fix 338.3 V (the ``"paths"`` answer) against 166.6 V.
    Second method: the stationary phasor solver; third: the reference.
    """
    rn = _four_bus(True)
    model = build(rn, name="ph2_ring", declare_phase=False)
    stationary = _stationary(model)
    _, result = _state_space(model)
    t = np.asarray(result.time_s)
    u_f = np.asarray(result.epr_t["F"])
    last = t >= t[-1] - 5 * 0.02 + 0.5 * (t[1] - t[0])  # five whole periods
    rms = float(np.sqrt(np.mean(u_f[last] ** 2)))

    assert rms == pytest.approx(abs(stationary["F"]), rel=1e-3)
    assert abs(stationary["F"]) == pytest.approx(166.641, abs=1e-3)
    # Phasors, not only magnitudes, at every bus -- and against the reference.
    phasors = _phasors(result, rn.electrodes)
    assert _max_rel(phasors, stationary) < 1e-5       # measured 3.6e-7
    reference = ref.phasor_solve(rn, 50.0, [1000.0])["epr"]
    assert _max_rel(phasors, reference) < 1e-5


def test_chain_state_space_is_unchanged():
    """Control: in a chain ``auto`` and ``paths`` coincide (0.02 % before)."""
    rn = _four_bus(False)
    model = build(rn, name="ph2_chain", declare_phase=False)
    stationary = _stationary(model)
    _, result = _state_space(model)
    phasors = _phasors(result, rn.electrodes)
    assert abs(phasors["F"]) == pytest.approx(abs(stationary["F"]), rel=2e-4)
    assert _max_rel(phasors, stationary) < 1e-5       # measured 6.9e-7


@pytest.mark.parametrize("name, rn", [
    ("asymmetric", _four_bus(True, lengths=(0.5, 1.0, 2.0, 1.5))),
    ("mixed", _mixed_ring()),
])
def test_a_ring_follows_the_reference_in_time(name, rn):
    """A fully offset fault current, sample by sample, in two rings.

    With one cable type and unequal lengths the current divides 0.7 to 0.3 at
    every frequency; pre-fix the path rule gave both routes the full current
    and the worst deviation was 124 % of the peak. In the mixed ring the
    division depends on frequency. It used to be held as at 50 Hz for the DC
    offset as well, with the warning ``TRANSIENT_PHASE_SPLIT``.
    """
    model = build(rn, name=f"ph2_{name}")
    _, result = _state_space(model, waves={"s": _offset_fault_current()}, t_end=0.3, dt=2e-5)
    exact = ref.time_solve(rn, np.asarray(result.time_s), [_offset_fault_current()])["epr"]
    peak = max(np.max(np.abs(v)) for v in exact.values())
    worst = max(np.max(np.abs(np.asarray(result.epr_t[b]) - exact[b])) for b in exact)
    assert peak > 100.0
    assert worst / peak < 1e-5                         # measured 1.3e-6


def test_mixed_ring_settles_at_the_stationary_solve():
    """Steady state at 50 Hz equals ``run_fault`` at every bus. Holding the
    real part of the split at 50 Hz was 4.4 % low at the fault, unconservative."""
    model = build(_mixed_ring(), name="ph2_mixed")
    stationary = _stationary(model)
    _, steady = _state_space(model)
    assert _max_rel(_phasors(steady, model.buses), stationary) < 1e-5   # 3.3e-7


def test_state_space_leaves_paths_and_active_fault_alone(caplog):
    """The split needs no path enumeration and no active-fault switch.

    Pre-fix the solver rebuilt ``network.paths`` (with a log line advising a
    preceding ``run_fault`` "so the stationary and the transient result rest
    on the same path set" -- misleading, ``run_fault`` no longer builds paths).
    """
    rn = _four_bus(True)
    model = build(rn, name="ph2_untouched", declare_phase=False)
    assert not model.paths and model.active_fault is None
    flags = {name: fault.active for name, fault in model.faults.items()}

    with caplog.at_level(logging.WARNING, logger="groundinsight"):
        _, before = _state_space(model, t_end=0.1, dt=1e-4)
    assert not model.paths
    assert model.active_fault is None
    assert {n: f.active for n, f in model.faults.items()} == flags
    assert not [r for r in caplog.records if "paths" in r.getMessage()]

    gi.run_fault(model, "F1")
    _, after = _state_space(model, t_end=0.1, dt=1e-4)
    for bus in model.buses:
        np.testing.assert_allclose(after.epr_t[bus], before.epr_t[bus],
                                   rtol=0, atol=1e-9)


def test_study_fault_that_is_not_the_active_fault():
    """The split is taken for the study's fault, whatever is active."""
    rn = _four_bus(True)
    model = build(rn, name="ph2_two_faults", declare_phase=False)
    gi.create_fault(name="F2", bus="A", scalings={50.0: 1.0}, network=model)
    expected = _stationary(model, "F1")
    gi.run_fault(model, "F2")
    assert model.active_fault == "F2"
    _, result = _state_space(model, fault="F1")
    assert model.active_fault == "F2"
    assert _max_rel(_phasors(result, rn.electrodes), expected) < 1e-5


def test_two_current_sources_are_split_independently():
    """Superposition: each source gets the split of its own bus."""
    rn = _four_bus(True, lengths=(0.5, 1.0, 2.0, 1.5))
    model = build(rn, name="ph2_two_sources", declare_phase=True)
    i_b = 400.0 * np.exp(1j * 0.6)
    gi.create_source(name="s2", bus="B", values={50.0: i_b}, network=model)
    stationary = _stationary(model)
    _, result = _state_space(
        model, waves={"s": _sine(), "s2": _sine(abs(i_b), float(np.angle(i_b)))},
    )
    assert _max_rel(_phasors(result, rn.electrodes), stationary) < 1e-5


# ---------------------------------------------------------------------------
# PH-L1 -- the FFT solver evaluates the coupling
# ---------------------------------------------------------------------------


def _two_bus_coupled(name, *, coupled=True):
    """The PH-L1 case: one coupled cable link between two 5-Ohm buses."""
    bus_type = gi.BusType(name=f"bt_{name}", system_type="S", voltage_level=20.0,
                          impedance_formula="rho*0 + 5", R_formula="rho*0 + 5")
    r_m, m = (0.05, 2e-3) if coupled else (0.0, 0.0)
    branch_type = gi.BranchType(
        name=f"brt_{name}", grounding_conductor=True,
        self_impedance_formula="((rho*0+0.5) + I*2*pi*f*5e-3)*l",
        mutual_impedance_formula=f"((rho*0+{r_m}) + I*2*pi*f*{m})*l",
        R_self_formula="(rho*0+0.5)*l", L_self_formula="(rho*0+5e-3)*l",
        R_mutual_formula=f"(rho*0+{r_m})*l", M_mutual_formula=f"(rho*0+{m})*l",
    )
    net = gi.create_network(name=name, frequencies=[50.0])
    gi.create_bus(name="b1", type=bus_type, network=net)
    gi.create_bus(name="b2", type=bus_type, network=net)
    gi.create_branch(name="link", type=branch_type, from_bus="b1", to_bus="b2",
                     length=1.0, network=net)
    gi.create_source(name="src", bus="b1", values={50.0: 100.0}, network=net)
    gi.create_fault(name="F1", bus="b2", scalings={50.0: 1.0}, network=net)
    return net


def _steady_rms(result, bus, t_min=0.5):
    t = np.asarray(result.time_s)
    u = np.asarray(result.epr_t[bus])
    return float(np.sqrt(np.mean(u[t >= t_min] ** 2)))


@acknowledge("TRANSIENT_RINGING")  # a sinusoid over whole periods wraps around rightly
def test_fft_evaluates_the_coupling_like_the_other_solvers():
    """PH-L1: 49.2 V from both transient solvers and ``run_fault``.

    Without the coupling it was 77.6 V. Second method: for a single coupled
    branch the ratio is exactly ``1/|1 - Z_m/Z_s|`` (the coupling scales every
    injection by ``1 - k``), which ``run_fault`` confirms with the mutual
    impedance set to zero.
    """
    net = _two_bus_coupled("pl1")
    study = TransientStudy(net, fault="F1")
    study.set_source_waveform("src", waveforms.sinusoidal_with_dc_offset(
        amplitude=100.0 * math.sqrt(2.0), frequency_hz=50.0, t_on=0.0))
    study.set_observation(buses=["b1", "b2"])
    fft = _steady_rms(study.solve(t_end=1.0, dt=2e-4, solver="fft"), "b2")
    ss = _steady_rms(study.solve(t_end=1.0, dt=2e-4, solver="state_space"), "b2")

    coupled = _stationary(net)
    assert fft == pytest.approx(49.186, abs=2e-3)
    assert fft == pytest.approx(abs(coupled["b2"]), rel=1e-4)
    assert ss == pytest.approx(abs(coupled["b2"]), rel=2e-3)

    uncoupled = _stationary(_two_bus_coupled("pl1_off", coupled=False))
    assert abs(uncoupled["b2"]) == pytest.approx(77.634, abs=2e-3)
    z_s = complex(0.5, W50 * 5e-3)
    z_m = complex(0.05, W50 * 2e-3)
    assert abs(uncoupled["b2"]) / abs(coupled["b2"]) == pytest.approx(
        1.0 / abs(1.0 - z_m / z_s), rel=1e-12)


@pytest.mark.parametrize("solver", ["fft", "state_space"])
def test_a_warning_of_a_transient_study_is_collected_as_a_diagnostic(solver):
    """The proxy behind the division of a ring, with everything it concerns."""
    study = TransientStudy(build(_four_bus(True), declare_phase=False), fault="F1")
    study.set_source_waveform("s", waveforms.step(amplitude=100.0))
    study.set_observation(buses=["F"])
    with diagnostics.collecting() as sink, warnings.catch_warnings():
        warnings.simplefilter("ignore")
        study.solve(t_end=0.05, dt=1e-4, solver=solver)
    (proxy,) = [d for d in sink if d.code == "PHASE_PROXY"]
    assert proxy.category == "ModelAssumptionWarning"
    assert proxy.elements == [("branch", name) for name in ("L1", "L2", "L3", "L4")] + [("fault", "F1")]


def test_no_page_names_a_transient_code_the_package_does_not_raise():
    """Codes went when both solvers took the coupling and the phase conductors in; the log of past audits keeps them."""
    pattern = re.compile(r"\bTRANSIENT_[A-Z_]+\b")
    source = {code for path in SOURCE.rglob("*.py") for code in pattern.findall(path.read_text(encoding="utf-8"))}
    pages = [path for path in DOCS.rglob("*") if path.suffix in (".md", ".ipynb") and path.name != "audit-log.md"]
    named = {(path.name, code) for path in pages for code in pattern.findall(path.read_text(encoding="utf-8"))}
    assert len(named) > 5
    assert not {(page, code) for page, code in named if code not in source}


# ---------------------------------------------------------------------------
# P8 -- the FFT block follows a byte budget
# ---------------------------------------------------------------------------


def _ring_network(name, n_bus):
    bus_type = gi.BusType(name=f"bt_{name}", system_type="MV", voltage_level=20.0,
                          impedance_formula="0.05*rho + I*2*pi*f*1e-3")
    branch_type = gi.BranchType(
        name=f"brt_{name}", grounding_conductor=True,
        self_impedance_formula="(0.25 + I*2*pi*f*1.2e-3)*l",
        mutual_impedance_formula="(0.0 + I*f*0)*l",
    )
    net = gi.create_network(name, frequencies=[50.0])
    for k in range(n_bus):
        gi.create_bus(name=f"b{k}", type=bus_type, specific_earth_resistance=100.0,
                      network=net)
    for k in range(n_bus):
        gi.create_branch(name=f"L{k}", type=branch_type, from_bus=f"b{k}",
                         to_bus=f"b{(k + 1) % n_bus}", length=0.5, network=net)
    gi.create_source(name="src", bus="b0", values={50.0: 1000.0 + 0j}, network=net)
    gi.create_fault(name="F1", bus=f"b{n_bus // 2}", scalings={50.0: 1.0},
                    network=net)
    return net


def _fft_study(net):
    study = TransientStudy(net, fault="F1")
    study.set_source_waveform("src", waveforms.sinusoidal_with_dc_offset(
        amplitude=1000.0, frequency_hz=50.0, t_on=0.01, t_off=0.05,
        dc_amplitude=500.0, dc_decay_tau=0.02))
    study.set_observation(buses=["b0", net.faults["F1"].bus], branches=["L0"])
    return study


def _old_blocked_spectrum(study, bus_index, bus_Z, branch_Z, i_spectrum, freqs):
    """The pre-P8 block solve, verbatim apart from the loop variables: blocks
    of ``512`` bins, a singular block redone bin by bin."""
    n_freqs = freqs.size
    u_spectrum = np.zeros((len(bus_index), n_freqs), dtype=complex)
    for start in range(0, n_freqs, 512):
        stop = min(start + 512, n_freqs)
        bins = np.arange(start, stop)
        Y_block = study._build_y_stack(bus_index, bus_Z, branch_Z, bins)
        rhs = i_spectrum[start:stop, :, np.newaxis]
        try:
            u_spectrum[:, start:stop] = np.linalg.solve(Y_block, rhs)[:, :, 0].T
        except np.linalg.LinAlgError:
            for offset, k in enumerate(bins):
                with contextlib.suppress(np.linalg.LinAlgError):
                    u_spectrum[:, k] = np.linalg.solve(Y_block[offset], i_spectrum[k])
    return u_spectrum


def _spectrum_inputs(study, t_end, dt):
    """Everything the block solve consumes, prepared as ``_solve_fft`` does."""
    net = study.network
    t, n = _time_grid(t_end, dt)
    freqs = np.fft.rfftfreq(n, d=dt)
    bus_index = {name: k for k, name in enumerate(net.buses)}
    freq_list = freqs.tolist()
    bus_Z = study._eval_bus_impedances(bus_index, freq_list)
    branch_Z = study._eval_branch_self_impedances(bus_index, freq_list)
    study._dc_substitute = study._dc_substitute_for(freq_list, bus_Z, branch_Z)
    study._dc_bin = freq_list.index(0.0) if study._dc_substitute is not None else None
    spectra = {name: np.fft.rfft(np.asarray(w(t), dtype=float))
               for name, w in study._source_waveforms.items()}
    fault_idx = bus_index[net.faults["F1"].bus]
    i_spectrum = study._build_i_stack(bus_index, spectra, fault_idx, freqs.size)
    return bus_index, bus_Z, branch_Z, i_spectrum, freqs


@pytest.mark.parametrize(
    "n_bus, budget, expected",
    [
        (25, None, 512),             # small networks keep the 512-bin cap
        (181, None, 512),            # last size the default budget leaves capped
        (182, None, 506),            # 256 MiB / (16 B * 182**2)
        (400, None, 104),
        (1000, None, 16),
        (5000, None, 1),             # one matrix exceeds the budget
        (100, 4 * 2**20, 26),
        (100, 1, 1),
    ],
)
def test_fft_block_size_follows_the_byte_budget(n_bus, budget, expected):
    study = TransientStudy(_ring_network(f"p8_k_{n_bus}", 3), fault="F1")
    assert study._fft_block_bins(n_bus, budget) == expected


@pytest.mark.parametrize("n_bus", [25, 100, 200])
@pytest.mark.parametrize("budget", [None, 2**20])
def test_fft_blocked_solve_equals_the_old_routine(n_bus, budget):
    """P8: identical spectra (≤ 1e-12, measured bit-identical) on n <= 200."""
    study = _fft_study(_ring_network(f"p8_eq_{n_bus}", n_bus))
    inputs = _spectrum_inputs(study, t_end=0.06, dt=1e-4)
    old = _old_blocked_spectrum(study, *inputs)
    block = study._fft_block_bins(n_bus, budget)
    new = study._solve_spectrum(*inputs, block=block)
    assert np.max(np.abs(new - old)) <= 1e-12 * np.max(np.abs(old))


def test_fft_results_do_not_depend_on_the_budget():
    net = _ring_network("p8_budget_end_to_end", 60)
    default = _fft_study(net).solve(t_end=0.1, dt=1e-4, solver="fft")
    tiny = _fft_study(net).solve(t_end=0.1, dt=1e-4, solver="fft",
                                 fft_block_bytes=1)
    for bus in default.epr_t:
        np.testing.assert_array_equal(tiny.epr_t[bus], default.epr_t[bus])
    np.testing.assert_array_equal(tiny.i_branch_t["L0"], default.i_branch_t["L0"])


def test_fft_peak_memory_is_bounded_by_the_budget():
    """P8 at test size: n = 100, 1001 bins. The old 512-bin block alone is
    512 * 100**2 * 16 B = 82 MB, and the old loop held *two* blocks at once
    (the previous one stayed referenced while the next was assembled):
    162 MB measured for the block solve. With a 4 MiB budget the whole solve
    stays far below one block; with the budget lifted, one block is alive at
    a time (tracemalloc sees NumPy's allocations)."""
    net = _ring_network("p8_mem", 100)

    def peak(**kwargs):
        study = _fft_study(net)
        tracemalloc.start()
        try:
            study.solve(t_end=0.2, dt=1e-4, solver="fft", **kwargs)
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    bounded = peak(fft_block_bytes=4 * 2**20)
    assert bounded < 20e6                         # measured 10.7 MB
    block = 512 * 100**2 * 16                     # the pre-P8 block, 82 MB
    unbounded = peak(fft_block_bytes=2**40)       # 512-bin cap -> old block size
    assert block < unbounded < 1.5 * block        # measured 89 MB: one block


@pytest.mark.parametrize("value, error", [
    (0, ValueError), (-5, ValueError), (1.5, TypeError), ("1", TypeError),
    (True, TypeError),
])
def test_fft_block_bytes_is_validated(value, error):
    study = _fft_study(_ring_network("p8_validate", 4))
    with pytest.raises(error, match="fft_block_bytes must be"):
        study.solve(t_end=0.02, dt=1e-4, solver="fft", fft_block_bytes=value)


def test_fft_budget_below_one_matrix_says_so(caplog):
    study = _fft_study(_ring_network("p8_tiny", 20))
    with caplog.at_level(logging.WARNING, logger="groundinsight"):
        study.solve(t_end=0.1, dt=1e-4, solver="fft", fft_block_bytes=1000)
    assert any("fft_block_bytes" in r.getMessage() for r in caplog.records)
