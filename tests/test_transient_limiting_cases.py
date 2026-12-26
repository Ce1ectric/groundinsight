# tests/test_transient_limiting_cases.py

"""
Both transient solvers where an element is open, a short circuit or missing.

``'nan'`` in a formula declares an open conductor, a series capacitor opens
one at 0 Hz, and an inductance is a short circuit there. ``gi.run_fault``
decides per frequency what such an element does. The transient solvers follow
the same rules, in every bin of the FFT and at the one frequency the
state-space solver reads its values at; where ``run_fault`` refuses a network,
they do so too, and with its words.

Second methods: ``gi.run_fault``, and the network without the element.
"""

import math
import random
import re
import tracemalloc
import warnings
from dataclasses import replace

import numpy as np
import pytest

import groundinsight as gi
from groundinsight.simulation._state_space import _growth, _semidefinite
from tests._transient_cases import CASES, W50, build, damped_current, emf, offset_current, section, solve
from tests._transient_reference import RefNetwork, RefSource

SOLVERS = pytest.mark.parametrize("solver", ["fft", "state_space"])

#: Phase impedances that matter at 0 Hz: a short circuit there, and an open end.
INDUCTIVE = "j*2*pi*f*1.1e-3"
CAPACITIVE = "0.3 + j*2*pi*f*1.1e-3 + 1/(j*2*pi*f*1e-3)"
SMALL_CAPACITOR = f"{INDUCTIVE} + 1/(j*2*pi*f*1e-9)"


def _edited(net, edits):
    """Change fields of the types of some branches: branch name -> field -> value."""
    for name, fields in edits.items():
        net.update_branch(name, type=net.branches[name].type.model_copy(update=fields))
    return net


def _phases(names, formula):
    """The edits that give some branches one phase impedance."""
    return {name: {"phase_impedance_formula": formula} for name in names.split()}


def _direct(t):
    """1000 A, switched on at the start."""
    return np.full(t.shape, 1000.0)


def _with_capacitors_to_earth(net, leak=None):
    """Make every electrode a capacitor, the first one with a resistance beside it on request."""
    for farad, (name, bus) in enumerate(net.buses.items(), start=1):
        admittance = f"j*2*pi*f*{farad}e-5" + (f" + 1/{leak!r}" if leak and farad == 1 else "")
        net.update_bus(name, type=bus.type.model_copy(update={"impedance_formula": f"1/({admittance})"}))
    return net


def _deviation(got, want):
    """Largest deviation of two mappings of name to values, relative to the largest value."""
    peak = max(np.abs(np.asarray(values)).max() for values in want.values())
    return max(np.abs(np.asarray(got[name]) - want[name]).max() for name in want) / peak


def _direct_current_of_run_fault(net):
    """Potentials and shield currents at 0 Hz."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = gi.run_fault(net, "F1")
    return ({bus.name: complex(bus.uepr_freq[0.0]).real for bus in result.buses},
            {branch.name: complex(branch.i_s_freq[0.0]).real for branch in result.branches})


# ---------------------------------------------------------------------------
# open conductors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("solver, lumped", [
    ("fft", {}), ("state_space", {"R_self_formula": "nan"}), ("state_space", {"L_self_formula": "nan"}),
    ("state_space", {"R_self_formula": "nan", "L_self_formula": "nan"}),
], ids=["fft", "state space, R", "state space, L", "state space, both"])
@pytest.mark.parametrize("coupling", ["nan", "0", "1e-3"])
def test_a_line_with_an_open_shield_is_one_without(solver, lumped, coupling):
    """Whatever its coupling says: no current flows in the shield. An infinite
    one used to give NaN everywhere."""
    rn = CASES["feeder, current"]
    fields = {"self_impedance_formula": "nan", **lumped}
    fields |= dict.fromkeys(("mutual_impedance_formula", "R_mutual_formula", "M_mutual_formula"), coupling)
    waves, grid = {"Q": damped_current}, dict(t_end=0.3, dt=1e-4, solver=solver)
    broken, codes = solve(_edited(build(rn), {"L3": fields}), waves, **grid)
    without = replace(rn, branches=[*rn.branches[:2], section("L3", "B", "C", 4.0, "no earth wire")])
    plain, _ = solve(build(without), waves, **grid)
    assert codes == []
    assert _deviation(broken.epr_t, plain.epr_t) < 1e-12
    assert _deviation(broken.i_branch_t, plain.i_branch_t) < 1e-12


@SOLVERS
def test_an_infinite_coupling_of_a_closed_shield_is_refused(solver):
    fields = dict.fromkeys(("mutual_impedance_formula", "M_mutual_formula"), "nan")
    net = _edited(build(CASES["feeder, current"]), {"L2": fields})
    with pytest.raises(ValueError, match="Branch 'L2' has an infinite .* next to a closed shield"):
        solve(net, {"Q": damped_current}, t_end=0.3, dt=1e-3, solver=solver)


def test_the_capacitance_of_an_open_shield_stays_at_its_ends():
    """Half of it at either one, like a capacitor at the station."""
    rn, waves = CASES["feeder, current"], {"Q": damped_current}
    grid = dict(t_end=0.1, dt=1e-4, solver="state_space")
    broken = {"self_impedance_formula": "nan", "R_self_formula": "nan", "C_self_formula": "4e-5"}
    halves = {bus: (R, L, 2e-5 if bus in "BC" else C) for bus, (R, L, C) in rn.electrodes.items()}
    without = replace(rn, branches=[*rn.branches[:2], section("L3", "B", "C", 4.0, "no earth wire")])
    result = solve(_edited(build(rn), {"L3": broken}), waves, **grid)[0].epr_t
    assert _deviation(result, solve(build(replace(without, electrodes=halves)), waves, **grid)[0].epr_t) < 1e-12
    assert _deviation(result, solve(build(without), waves, **grid)[0].epr_t) > 1e-3


def test_open_elements_of_an_electrode():
    """``L`` as ``'nan'`` is no inductance; an infinite ``C`` would be a short circuit."""
    rn, waves = CASES["mesh, both"], {"Q": emf, "P": offset_current}
    grid = dict(t_end=0.1, dt=1e-4, solver="state_space")
    net = build(rn)
    net.buses["A"].L = {50.0: math.inf}
    assert solve(net, waves, **grid)[0].epr_t == solve(build(rn), waves, **grid)[0].epr_t
    net.buses["A"].C = {50.0: math.inf}
    with pytest.raises(ValueError, match=re.escape("capacitance to earth of bus(es) ['A'] is infinite at 50 Hz")):
        solve(net, waves, **grid)


@pytest.mark.parametrize("impedance", [complex(math.inf, 0.0), complex(0.0, math.inf)])
def test_a_voltage_source_behind_an_open_impedance_takes_no_part(impedance):
    """The other source alone, as in ``run_fault``, and a warning."""
    rn, grid = CASES["mesh, both"], dict(t_end=0.1, dt=1e-4, solver="state_space")
    net = build(rn)
    net.sources["Q"].source_impedance = {50.0: impedance}
    both, codes = solve(net, {"Q": emf, "P": offset_current}, **grid)
    alone, _ = solve(build(replace(rn, sources=rn.sources[1:])), {"P": offset_current}, **grid)
    assert codes == ["TRANSIENT_SOURCE_NOT_CONNECTED"]
    assert _deviation(both.epr_t, alone.epr_t) < 1e-12
    assert _deviation(both.i_branch_t, alone.i_branch_t) < 1e-12


def test_a_large_source_reactance_leaves_the_loops_of_the_mesh_alone():
    """1e10 Ohm in one loop: the inductance of the others is no rounding next to it."""
    rn, grid = CASES["mesh, both"], dict(t_end=0.1, dt=1e-4, solver="state_space")
    weak = replace(rn, sources=[RefSource("Q", "S", R=0.5, L=1e10 / W50), rn.sources[1]])
    both, codes = solve(build(weak), {"Q": emf, "P": offset_current}, **grid)
    alone, _ = solve(build(replace(rn, sources=rn.sources[1:])), {"P": offset_current}, **grid)
    assert codes == []
    assert _deviation(both.epr_t, alone.epr_t) < 1e-7


def test_a_station_without_a_path_to_earth_is_refused_by_the_fft_solver():
    """In the words of ``run_fault``; it used to report 0 V at every station.
    The state-space solver asks for a resistance at every station anyway."""
    net = _edited(build(CASES["feeder, current"]), {"L3": {"self_impedance_formula": "nan"}})
    net.update_bus("C", type=net.buses["C"].type.model_copy(update={"impedance_formula": "nan"}))
    with pytest.raises(ValueError, match="Singular admittance matrix at f=50.0 Hz: the bus 'C'") as stationary:
        gi.run_fault(net, "F1")
    with pytest.raises(ValueError, match=re.escape(str(stationary.value).partition("Hz: ")[2])):
        solve(net, {"Q": damped_current}, t_end=0.3, dt=1e-3, solver="fft")


@pytest.mark.parametrize("seed", range(20))
def test_floating_stations_are_found_in_every_bin_above_0_hz(seed):
    """Electrodes and shields that are open in some bins, against a search
    from bus to bus. The message names the first bin with such stations."""
    rnd = random.Random(seed)
    net = build(CASES["mesh, current"])
    study = gi.TransientStudy(net, fault="F1")
    index, freqs = {bus: k for k, bus in enumerate(net.buses)}, np.arange(5.0) * 10.0

    def table(names, closed):
        return {name: np.array([1.0 if rnd.random() < closed else math.inf for _ in freqs], dtype=complex) for name in names}

    earth, shields = table(net.buses, 0.7), table([name for name in net.branches if name != "L5"], 0.7)

    def floating(k):
        held = {bus for bus, z in earth.items() if np.isfinite(z[k])}
        for _ in net.buses:
            for name, z in shields.items():
                ends = {net.branches[name].from_bus, net.branches[name].to_bus}
                if np.isfinite(z[k]) and ends & held:
                    held |= ends
        return [bus for bus in net.buses if bus not in held]

    found = [(freqs[k], floating(k)) for k in range(1, freqs.size) if floating(k)]
    if not found:
        assert study._refuse_floating_buses(index, earth, shields, freqs) == floating(0)
        return
    frequency, buses = found[0]
    with pytest.raises(ValueError, match=re.escape(f"at f={frequency} Hz: the bus")) as refused:
        study._refuse_floating_buses(index, earth, shields, freqs)
    assert all(repr(bus) in str(refused.value) for bus in buses)


@pytest.mark.parametrize("direct, codes", [(0.0, []), (300.0, ["TRANSIENT_MODEL"])])
@pytest.mark.parametrize("km", [1.0, 0.31, 2.3, 4.7])
def test_stations_that_have_no_path_to_earth_at_0_hz_only(km, direct, codes):
    """Capacitive electrodes at every station: 50 Hz gives the phasors of
    ``run_fault``, and a direct current of the source is left out with a
    warning. Depending on the lengths, rounding made a potential of it."""
    rn = CASES["ring, current"]
    net = _with_capacitors_to_earth(build(replace(rn, branches=[section("L1", "S", "A", km, "cable"), *rn.branches[1:]])))
    study = gi.TransientStudy(net, fault="F1")
    study.set_source_waveform("Q", lambda t: direct + 1000.0 * np.cos(W50 * t))
    study.set_observation(buses=list(net.buses), branches=list(net.branches))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = study.solve(t_end=0.1, dt=1e-3, solver="fft")
    said = [w for w in caught if "ringing" not in str(w.message)]  # an alternating current never ends
    assert [(w.message.code, w.filename) for w in said] == [(code, __file__) for code in codes]
    assert all("4 bus(es) ('S', 'A', 'B', ...) have no path to earth at 0 Hz" in str(w.message) for w in said)
    stationary = gi.run_fault(net, "F1")
    for found, wanted in ((result.epr_t, {bus.name: bus.uepr_freq for bus in stationary.buses}),
                          (result.i_branch_t, {branch.name: branch.i_s_freq for branch in stationary.branches})):
        for name, phasors in wanted.items():
            spectrum = np.fft.rfft(found[name]) / 50
            assert spectrum[5] == pytest.approx(complex(phasors[50.0]), rel=1e-9)
            assert abs(spectrum[0]) < 1e-9 * abs(spectrum[5])


def test_a_resistance_to_earth_at_one_of_them_brings_the_direct_current_back():
    """10 MOhm carry nothing, but they are a reference for the potentials. The
    direct current returns through the shields as in ``run_fault``."""
    net = _with_capacitors_to_earth(build(CASES["ring, current"], frequencies=(0.0, 50.0)), leak=1e7)
    result, _ = solve(net, {"Q": _direct}, t_end=0.1, dt=2.5e-3, solver="fft")
    for series, exact in zip((result.epr_t, result.i_branch_t), _direct_current_of_run_fault(net), strict=True):
        assert _deviation({element: np.mean(values) for element, values in series.items()}, exact) < 1e-6
    assert result.epr_t["S"][0] == pytest.approx(0.0, abs=1e-3)
    assert result.epr_t["B"][0] < -100.0


# ---------------------------------------------------------------------------
# direct current: open and short-circuited phase conductors
# ---------------------------------------------------------------------------

#: Case, edits, codes of the state-space solver at ``f_eval = 0`` and of the FFT solver.
DIRECT = {
    "capacitor in a ring": ("ring, current", _phases("L2", CAPACITIVE), [], []),
    "capacitor in a feeder": ("feeder, current", _phases("L2", CAPACITIVE), *2 * [["SOURCE_WITHOUT_PHASE_PATH"]]),
    "two conductors without resistance": ("ring, current", _phases("L2 L3", INDUCTIVE), *2 * [["DC_LIMIT"]]),
    "no conductor with a resistance": ("ring, current", _phases("L1 L2 L3 L4", INDUCTIVE), *2 * [["DC_LIMIT"]]),
    "small capacitors beside them": (
        "mesh, current", {**_phases("L2 L4 L5 L6", INDUCTIVE), **_phases("L1 L3", SMALL_CAPACITOR)}, *2 * [["DC_LIMIT"]]),
    "electrodes with an inductance beside it": (
        "mesh with L and C, current", _phases("L2", INDUCTIVE), *2 * [["DC_LIMIT"]]),
}


@pytest.mark.parametrize("name", DIRECT)
def test_the_state_space_solver_settles_at_the_direct_current_of_run_fault(name):
    """Read at 0 Hz, the conductors divide a direct current as there: open
    behind a capacitor, and in equal parts where all are short circuits.
    Without a resistance that takes the time constant of the shields, minutes."""
    case, edits, codes, _ = DIRECT[name]
    net = _edited(build(CASES[case], frequencies=(0.0, 50.0)), edits)
    result, said = solve(net, {"Q": _direct}, t_end=1000.0, dt=1.0, solver="state_space", f_eval=0.0)
    assert said == codes
    for series, exact in zip((result.epr_t, result.i_branch_t), _direct_current_of_run_fault(net), strict=True):
        assert _deviation({element: values[-1] for element, values in series.items()}, exact) < 1e-6


@pytest.mark.parametrize("name", DIRECT)
def test_the_fft_solver_gives_the_direct_current_of_run_fault(name):
    """In the bin at 0 Hz; a finite stand-in for an open conductor would let
    a part of the current through beside conductors without a resistance."""
    case, edits, _, codes = DIRECT[name]
    net = _edited(build(CASES[case], frequencies=(0.0, 50.0)), edits)
    result, said = solve(net, {"Q": _direct}, t_end=0.1, dt=2.5e-3, solver="fft")
    assert [code for code in said if code != "TRANSIENT_MODEL"] == codes  # which says that the source stays on
    for series, exact in zip((result.epr_t, result.i_branch_t), _direct_current_of_run_fault(net), strict=True):
        assert _deviation({element: np.mean(values) for element, values in series.items()}, exact) < 1e-6


def test_an_electrode_with_an_inductance_is_no_scale_for_a_bond():
    """2 Ohm parallel to 8 mH at S, 1 Ohm to A, an ideal bond to B with the
    fault, 2 Ohm at either one. By hand: a direct current of 100 A finds S at
    0 V and 1/1 + 1/2 + 1/2 S at the bond, so -50 V; the shields carry 50 A and,
    with the 25 A from the electrode at A, 75 A, counted towards S. What the
    formula of S leaves at 0 Hz is 1e-19 Ohm, and a stand-in scaled to that
    was lost in rounding."""
    inductive = gi.BusType(name="R parallel L", system_type="station", voltage_level=20.0, R_formula="2", L_formula="8e-3",
                           impedance_formula="1/(1/2 + 1/(j*2*pi*f*8e-3))")
    resistive = gi.BusType(name="R", system_type="station", voltage_level=20.0, R_formula="2", impedance_formula="2")
    net = gi.create_network(name="bond", frequencies=[0.0])
    for name, kind in {"S": inductive, "A": resistive, "B": resistive}.items():
        gi.create_bus(name=name, type=kind, network=net)
    for start, end, R in (("S", "A", 1.0), ("A", "B", 0.0)):
        shield = gi.BranchType(
            name=f"{R} Ohm", grounding_conductor=True, self_impedance_formula=f"{R} + j*2*pi*f*1e-3",
            mutual_impedance_formula="0", R_self_formula=str(R), L_self_formula="1e-3")
        gi.create_branch(name=start + end, type=shield, from_bus=start, to_bus=end, length=1.0, network=net)
    gi.create_source(name="Q", bus="S", values={0.0: 100.0}, network=net)
    gi.create_fault(name="F1", bus="B", network=net)
    potentials, currents = {"S": 0.0, "A": -50.0, "B": -50.0}, {"SA": -50.0, "AB": -75.0}

    steady = {"Q": lambda t: np.full(t.shape, 100.0)}
    spectral, _ = solve(net, steady, t_end=0.1, dt=2.5e-3, solver="fft")
    lumped, _ = solve(net, steady, t_end=1.0, dt=1e-3, solver="state_space", f_eval=0.0)
    for found in (_direct_current_of_run_fault(net), (spectral.epr_t, spectral.i_branch_t), (lumped.epr_t, lumped.i_branch_t)):
        settled = [{name: np.atleast_1d(values)[-1] for name, values in series.items()} for series in found]
        assert settled[0] == pytest.approx(potentials, abs=1e-5)
        assert settled[1] == pytest.approx(currents, abs=1e-5)


@SOLVERS
def test_a_phase_conductor_without_an_impedance_is_refused_above_0_hz(solver):
    """As by ``run_fault``: nothing but 0 Hz makes a conductor a short circuit."""
    net = _edited(build(CASES["ring, current"]), _phases("L2", "0*f"))
    with pytest.raises(ValueError, match=r"branch 'L2' \(phase impedance.*exactly zero"):
        solve(net, {"Q": damped_current}, t_end=0.3, dt=1e-3, solver=solver)
    undeclared = {"phase_impedance_formula": None, "self_impedance_formula": "0*f"}
    with pytest.raises(ValueError, match=r"branch 'L2' \(self impedance.*exactly zero"):
        solve(_edited(net, {"L2": undeclared}), {"Q": damped_current}, t_end=0.3, dt=1e-3, solver=solver)


# ---------------------------------------------------------------------------
# phase impedances that make a current grow
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rate", [0.05, 1.0, 1e3, 1e16])
def test_a_growth_stands_out_from_the_rounding_of_faster_states(rate):
    """Next to states that settle within a second and within 50 fs, over a
    window of 1 s; ``1/window`` is a rate of its own kind for the second of the
    two ways to look for it."""
    assert _growth(np.diag([rate, -1.0, -2e13]), 1.0) == pytest.approx(rate, rel=1e-3)
    assert _growth(np.diag([-rate, -1.0, -2e13]), 1.0) < 0.0


@pytest.mark.parametrize("fast", [1e9, 1e12])
def test_rounding_is_no_growth(fast):
    """A state that hardly settles at all within the window, next to a fast one."""
    assert _growth(np.diag([0.0, -1.0, -fast]), 1.0) < 0.0
    for seed in range(20):
        turned, _ = np.linalg.qr(np.random.default_rng(seed).normal(size=(3, 3)))
        assert _growth(turned @ np.diag([-1e-6, -1.0, -fast]) @ turned.T, 1.0) < 1e-3


@pytest.mark.parametrize("large", [1.0, 1e18])
def test_every_conductor_counts_on_its_own_scale(large):
    """Whether two conductors can give off energy does not depend on a third one."""
    coupling = large**0.5
    for mutual, passive in ((1.0 - 1e-6, True), (1.0, True), (1.0 + 1e-6, False)):
        matrix = np.array([[large, 0.5 * coupling, 0.5 * coupling], [0.5 * coupling, 1.0, mutual], [0.5 * coupling, mutual, 1.0]])
        assert _semidefinite(matrix) is passive


def test_a_growth_counts_within_the_window_of_the_study():
    """A current that grows by less than a part in a thousand spoils no result."""
    net = _edited(build(CASES["ring, current"]), _phases("L1 L2 L3 L4", "0.3 + j*2*pi*f*1e-3"))
    solve(net, {"Q": offset_current}, t_end=1e-5, dt=1e-6, solver="state_space")
    with pytest.raises(ValueError, match="the currents of the network grow without a source"):
        solve(net, {"Q": offset_current}, t_end=1e-4, dt=1e-6, solver="state_space")


@pytest.mark.parametrize("C", [None, 1e-6, 1e-9, 1e-12, 1e-15])
def test_growth_is_found_next_to_the_fastest_electrode(C):
    """0.05 Ohm and 1 pF settle within 50 fs, and rounding in the rate of that
    state, 2e13 per second, is larger than the growth of a ring with too small
    a phase impedance. With the right one the capacitance changes nothing
    (3e-4 at 1 fF, from rounding in the integration)."""
    rn, grid = CASES["ring, current"], dict(t_end=0.2, dt=1e-4, solver="state_space")
    fast = replace(rn, electrodes={**rn.electrodes, "S": (0.05, None, C)})
    small = _phases("L1 L2 L3 L4", "0.3 + j*2*pi*f*1e-3")
    with pytest.raises(ValueError, match="the currents of the network grow without a source"):
        solve(_edited(build(fast), small), {"Q": offset_current}, **grid)
    with_capacitor, codes = solve(build(fast), {"Q": offset_current}, **grid)
    plain, _ = solve(build(replace(rn, electrodes={**rn.electrodes, "S": (0.05, None, None)})), {"Q": offset_current}, **grid)
    assert codes == []
    assert _deviation(with_capacitor.epr_t, plain.epr_t) < 1e-3


# ---------------------------------------------------------------------------
# memory and warnings
# ---------------------------------------------------------------------------


def test_the_loops_of_a_mesh_count_towards_the_budget():
    """8 x 8 stations have 49 loops, which take ten times the memory of the
    admittance matrix. A smaller budget changes no result."""
    names = [f"{row} {column}" for row in range(8) for column in range(8)]
    lines = [section(f"{a} - {b}", a, b, 1.0 + 0.1 * (k % 3), "cable") for k, (a, b) in enumerate(
        (a, b) for a in names for b in names
        if (int(b[0]) - int(a[0]), int(b[2]) - int(a[2])) in ((0, 1), (1, 0)))]
    net = build(RefNetwork(dict.fromkeys(names, (2.0, None, None)), lines, [RefSource("Q", names[0])], names[-1]))
    study = gi.TransientStudy(net, fault="F1")
    study.set_source_waveform("Q", damped_current)
    study.set_observation(buses=[names[-1]], branches=[lines[0].name])
    free, budget = study.solve(t_end=0.2, dt=1e-3), 4 * 2**20
    tracemalloc.start()
    try:
        bounded = study.solve(t_end=0.2, dt=1e-3, fft_block_bytes=budget)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 2 * budget  # 7.6 times before the loops were counted
    assert (bounded.epr_t, bounded.i_branch_t) == (free.epr_t, free.i_branch_t)


def _pulse(t):
    """Smooth, without a mean value and over within 0.3 s: what is left at the end of the window is a mistake."""
    return 100.0 * (t / 0.01) ** 4 * (5.0 - t / 0.01) * np.exp(-t / 0.01)


def _with_a_source_beyond_an_open_point():
    rn = CASES["feeder, current"]
    net = build(replace(rn, sources=[*rn.sources, RefSource("P", "C")], fault_bus="A"))
    net.branches["L3"].active = False
    return net


def _with_an_open_source():
    net = build(CASES["feeder, voltage"])
    net.sources["Q"].source_impedance = {50.0: math.inf}
    return net


def _with_scalings():
    net = build(CASES["feeder, current"])
    net.faults["F1"].scalings = {50.0: 0.5}
    return net


def _case(name, edits, **options):
    return lambda: _edited(build(CASES[name], **options), edits)


_SHORT = {"self_impedance_formula": INDUCTIVE, "phase_impedance_formula": INDUCTIVE}

#: Code and a part of the message, solvers, network, further options of ``solve``.
WARNINGS = {
    "proxy": ("PHASE_PROXY", "at least one cycle", "both", _case("ring, current", {}, declare_phase=False), {}),
    "no way": ("SOURCE_WITHOUT_PHASE_PATH", "to the fault bus 'C'", "both", _case(
        "feeder, current", _phases("L2", "nan")), {}),
    "no way for a direct current": ("SOURCE_WITHOUT_PHASE_PATH", "to the fault bus 'C' at 0 Hz, so", "fft", _case(
        "feeder, current", _phases("L2", CAPACITIVE)), {}),
    "open point": ("TRANSIENT_SOURCE_NOT_CONNECTED", "['P'] have no galvanic connection", "both",
                   _with_a_source_beyond_an_open_point, {}),
    "open source": ("TRANSIENT_SOURCE_NOT_CONNECTED", "['Q'] have an infinite source impedance at 50 Hz", "state_space",
                    _with_an_open_source, {}),
    "scalings": ("TRANSIENT_MODEL", "scalings", "both", _with_scalings, {}),
    "ringing": ("TRANSIENT_MODEL", "still ringing", "fft", _case("feeder, current", {}), {"t_end": 0.1}),
    "short circuit in the spectrum": ("DC_LIMIT", "transient FFT grid", "fft", _case("ring, current", {"L1": _SHORT}), {}),
    "short circuit at f_eval": ("DC_LIMIT", "branch 'L1' (phase conductor)", "state_space", _case(
        "ring, current", {"L1": _SHORT}, frequencies=(0.0, 50.0)), {"f_eval": 0.0}),
    "no lumped values": ("TRANSIENT_BRANCH_SKIPPED", "['L1']", "state_space", _case(
        "feeder, current", {"L1": {"R_self_formula": None, "L_self_formula": None}}), {}),
    "resistive coupling": ("TRANSIENT_RESISTIVE_COUPLING_IGNORED", "['L1']", "state_space", _case(
        "feeder, current", {"L1": {"L_self_formula": None}}), {}),
    "M above L": ("TRANSIENT_MODEL", "Branch 'L1' has |M_mutual| = 0.02 H", "state_space", _case(
        "feeder, current", {"L1": {"M_mutual_formula": "0.02"}}), {}),
}


@pytest.mark.parametrize("name, solver", [
    (name, solver) for name, (_, _, by, _, _) in WARNINGS.items() for solver in ("fft", "state_space")
    if by in ("both", solver)
])
def test_a_warning_points_to_the_line_that_called_solve(name, solver):
    code, text, _, network, options = WARNINGS[name]
    net = network()
    study = gi.TransientStudy(net, fault="F1")
    for source in net.sources:
        study.set_source_waveform(source, _pulse)
    study.set_observation(buses=list(net.buses), branches=list(net.branches))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        study.solve(**{"t_end": 0.4, "dt": 1e-3, "solver": solver, **options})
    assert [(w.message.code, w.filename) for w in caught] == [(code, __file__)]
    assert text in str(caught[0].message)
