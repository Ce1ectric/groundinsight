# tests/test_transient_phase_currents.py

"""
Both transient solvers with the currents of the phase conductors.

A shield couples to the phase conductor next to it, so its current depends on
where the phase currents flow: along the one way of a feeder, divided between
the routes of a mesh, and for a voltage source at a strength that follows from
its whole loop. Up to 2026.12.1 the FFT solver left the coupling out, and the
state-space solver held the division of a mesh fixed at one frequency and left
the phase conductors out of the loop of a voltage source. On the networks
below the peaks of the FFT solver were 1.5 to 3.0 times too high, and with a
voltage source those of the state-space solver 1.5 to 3.7 times.

Second methods: :mod:`tests._transient_reference`, which keeps the current of
every single conductor as an unknown and eliminates nothing; ``gi.run_fault``
for the steady state of random networks; closed forms and pairs of networks
that are physically the same for the limits. ngspice takes part in
:mod:`tests.test_program_comparison`.
"""

import math
import random
import warnings
from dataclasses import replace

import numpy as np
import pytest

import groundinsight as gi
from groundinsight.simulation import _state_space
from groundinsight.trench import trench_groups
from tests import _transient_reference as ref
from tests._transient_cases import CASES, W50, build, damped_current, emf, offset_current, section, solve, waves
from tests._transient_reference import RefNetwork, RefSource

CURRENT_CASES = [name for name, rn in CASES.items() if all(s.R is None for s in rn.sources)]


def _study(rn, solver, shapes, *, t_end, dt=2e-5, net=None, **options):
    """Solve a reference network; returns the result and the codes of the warnings."""
    named = {source.name: wave for source, wave in zip(rn.sources, shapes, strict=True)}
    return solve(net or build(rn), named, t_end=t_end, dt=dt, solver=solver, **options)


def _deviation(result, epr, currents=None):
    """Largest deviation of the potentials, and of the shield currents, relative to the peak of each."""
    worst = 0.0
    for got, want in ((result.epr_t, epr), (result.i_branch_t, currents or {})):
        peak = max((np.abs(values).max() for values in want.values()), default=1.0)
        worst = max([worst, *(np.abs(np.asarray(got[name]) - want[name]).max() / peak for name in want)])
    return worst


# ---------------------------------------------------------------------------
# in time, against every conductor
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", CASES)
def test_the_state_space_solver_follows_every_conductor(name):
    """Potentials and shield currents over five periods from a switching
    instant with the full DC offset; measured 6e-6 of the peak at most, the
    error of the two integrations at 20 us."""
    rn = CASES[name]
    result, codes = _study(rn, "state_space", waves(rn), t_end=0.1)
    exact = ref.time_solve(rn, np.asarray(result.time_s), waves(rn))
    assert codes == []
    assert _deviation(result, exact["epr"], exact["i_shield"]) < 2e-5


@pytest.mark.parametrize("name", CURRENT_CASES)
def test_the_fft_solver_follows_every_conductor(name):
    """A pulse that dies out within the window. Measured 1.3e-4 of the peak
    with inductance and capacitance at the electrodes and 2.5e-5 without: the
    pulse is not band-limited, so 20 us leave that much of it out."""
    rn = CASES[name]
    shapes = waves(rn, damped_current)
    result, codes = _study(rn, "fft", shapes, t_end=0.4)
    exact = ref.time_solve(rn, np.asarray(result.time_s), shapes)
    assert codes == []
    assert _deviation(result, exact["epr"], exact["i_shield"]) < 2e-4


@pytest.mark.parametrize("sources", ["current", "voltage"])
def test_a_trench_couples_in_time_as_well(sources):
    """Three cables of one trench, two of them passing the fault by. The
    trench gives resistance and inductance between them at 50 Hz, which the
    reference takes over. Without them the deviation is 9.5 %."""
    rn = RefNetwork(
        CASES["feeder, current"].electrodes,
        [section("L1", "S", "A", 3.0, "cable"), section("L2", "S", "B", 2.0, "large cable"),
         section("L3", "S", "C", 4.0, "cable")],
        CASES[f"feeder, {sources}"].sources, "A",
    )
    net = build(rn, trench={"L1": ("T", 0.0, "S"), "L2": ("T", 0.3, "S"), "L3": ("T", 0.6, "S")})
    (group,) = trench_groups(net)
    z = group.mutual_impedance([50.0])[0]
    pairs = [(group.branches[i], group.branches[j], z[i, j].real, z[i, j].imag / W50)
             for i in range(3) for j in range(i)]
    result, codes = _study(rn, "state_space", waves(rn), t_end=0.1, net=net)
    t = np.asarray(result.time_s)
    assert codes == []
    exact = ref.time_solve(replace(rn, trench=pairs), t, waves(rn))
    assert _deviation(result, exact["epr"], exact["i_shield"]) < 2e-5
    apart = ref.time_solve(rn, t, waves(rn))
    assert _deviation(result, apart["epr"]) > 0.05


# ---------------------------------------------------------------------------
# steady state: the phasors of run_fault
# ---------------------------------------------------------------------------


def _random_type(name, kind, declared):
    """A branch type per km whose formulas and lumped fields agree."""
    b = section(name, "", "", 1.0, kind)
    z_red = f"({b.R_p!r} + j*2*pi*f*{b.L_p!r})"
    if not b.shield:
        fields = dict(grounding_conductor=False, self_impedance_formula="nan", mutual_impedance_formula="0")
    else:
        z_s, z_m = f"({b.R_s!r} + j*2*pi*f*{b.L_s!r})", f"({b.R_m!r} + j*2*pi*f*{b.M!r})"
        z_red = f"({z_red} - {z_m}**2/{z_s})"
        fields = dict(
            grounding_conductor=True, self_impedance_formula=f"{z_s}*l", mutual_impedance_formula=f"{z_m}*l",
            R_self_formula=f"{b.R_s!r}*l", L_self_formula=f"{b.L_s!r}*l",
            R_mutual_formula=f"{b.R_m!r}*l", M_mutual_formula=f"{b.M!r}*l",
        )
    return gi.BranchType(name=name, phase_impedance_formula=f"{z_red}*l" if declared else None, **fields)


def _random_network(seed):
    """A tree with chords and parallel lines: every kind of line, proxies,
    broken shields, open phase conductors, trenches, open branches, one to
    three sources of both sorts anywhere, electrodes with inductance and
    capacitance."""
    rnd = random.Random(seed)
    net = gi.create_network(name=f"random {seed}", frequencies=[50.0, 100.0])
    n = rnd.randint(3, 8)
    for k in range(n):
        R, L, C = rnd.choice([0.2, 1.0, 5.0, 200.0]), rnd.choice([None, None, 8e-3]), rnd.choice([None, None, 2e-5])
        admittance = f"1/{R!r}" + (f" + 1/(j*2*pi*f*{L!r})" if L else "") + (f" + j*2*pi*f*{C!r}" if C else "")
        kind = gi.BusType(name=f"station {k}", system_type="station", voltage_level=20.0, R_formula=repr(R),
                          impedance_formula=f"1/({admittance})", L_formula=L and repr(L), C_formula=C and repr(C))
        gi.create_bus(name=f"S{k}", type=kind, network=net)
    types = [_random_type(kind, kind, True) for kind in ("cable", "large cable", "thin screen", "earth wire",
                                                         "no earth wire")]
    types += [_random_type(f"{kind} without phase impedance", kind, False) for kind in ("cable", "no earth wire")]
    types.append(gi.BranchType(name="broken shield", grounding_conductor=True, self_impedance_formula="nan",
                               mutual_impedance_formula="0", phase_impedance_formula="(0.3 + j*2*pi*f*0.002)*l"))
    types.append(_random_type("open phase conductor", "cable", True).model_copy(update={"phase_impedance_formula": "nan"}))
    # Without an inductance of its own, as the proxy of a line has none, no conductor can couple to another.
    lying_apart = ("broken shield", "no earth wire without phase impedance")
    ends = [(rnd.randrange(k), k) for k in range(1, n)] + [rnd.sample(range(n), 2) for _ in range(rnd.randint(0, 3))]
    ends += rnd.sample(ends, rnd.randint(0, 1))
    for m, (a, b) in enumerate(ends):
        kind = rnd.choices(types, [5, 5, 3, 2, 2, 2 * (seed % 3 == 0), seed % 3 == 0, 1, seed % 5 == 0])[0]
        trench = dict(trench=f"T{min(a, b)}", trench_position_m=0.2 * m, trench_start_bus=f"S{min(a, b)}")
        name = f"L{m}"
        gi.create_branch(name=name, type=kind, from_bus=f"S{a}", to_bus=f"S{b}", length=round(rnd.uniform(0.3, 6), 2),
                         network=net, **(trench if seed % 2 and kind.name not in lying_apart else {}))
        net.branches[name].active = rnd.random() > 0.05
    for q in range(rnd.randint(1, 3)):
        bus, phasor = f"S{rnd.randrange(n)}", complex(rnd.uniform(-1, 1), rnd.uniform(-1, 1))
        if seed % 4 < 2 and rnd.random() < 0.6:
            R, X = rnd.choice([(0.5, 2.0), (2.0, 0.0), (0.0, 1.0)])
            gi.create_voltage_source(name=f"Q{q}", bus=bus, voltage={50.0: 11547 * phasor, 100.0: 900 * phasor},
                                     source_impedance={f: complex(R, X * f / 50.0) for f in (50.0, 100.0)},
                                     network=net)
        else:
            gi.create_source(name=f"Q{q}", bus=bus, values={50.0: 1000 * phasor, 100.0: 80j * phasor}, network=net)
    gi.create_fault(name="F1", bus=f"S{rnd.randrange(n)}", network=net)
    return net


def _phasors(table, frequency):
    return np.array([complex(z.real, z.imag) for z in (row.get(frequency) for row in table)])


def _run_fault(net):
    """Potentials and shield currents of ``run_fault`` per frequency, and the codes of its warnings."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = gi.run_fault(net, "F1")
    phasors = {f: (_phasors([b.uepr_freq for b in result.buses], f),
                   _phasors([b.i_s_freq for b in result.branches], f)) for f in net.frequencies}
    return phasors, [w.message.code for w in caught]


def _assert_phasors(got, want):
    """Potentials and currents to twelve digits of the largest one; 1e-9 V and A where all are zero."""
    for values, exact in zip(got, want, strict=True):
        assert np.abs(values - exact).max() <= 1e-9 + 1e-10 * np.abs(exact).max()


def _assert_same_warnings(codes, of_run_fault):
    """What a phase current rests on is said once, and by both kinds of study."""
    for code in ("PHASE_PROXY", "SOURCE_WITHOUT_PHASE_PATH"):
        assert codes.count(code) == of_run_fault.count(code)


@pytest.mark.parametrize("seed", range(60))
def test_the_state_space_solver_settles_at_the_phasors_of_run_fault(seed, monkeypatch):
    """The frequency response of the model at the frequency its values are
    read at, for potentials and shield currents."""
    models = []

    def response(self, t, w, buses, branches):
        models.append((self, *self.outputs(buses, branches)))
        return np.zeros((t.size, len(buses) + len(branches)))

    net = _random_network(seed)
    exact, of_run_fault = _run_fault(net)
    monkeypatch.setattr(_state_space.StateSpaceModel, "run", response)
    for f in net.frequencies:
        _, codes = solve(net, dict.fromkeys(net.sources, np.zeros_like), t_end=0.1, dt=0.01, solver="state_space",
                         f_eval=f)
        _assert_same_warnings(codes, of_run_fault)
        model, by_state, by_input = models.pop()
        w = _phasors([q.values if q.source_type == "current" else q.voltage for q in net.sources.values()], f)
        x = np.linalg.solve(2j * math.pi * f * np.eye(model.A.shape[0]) - model.A, model.B @ w)
        _assert_phasors(np.split(by_state @ x + by_input @ w, [len(net.buses)]), exact[f])


@pytest.mark.parametrize("seed", [seed for seed in range(120) if seed % 4 >= 2])
def test_the_fft_solver_gives_the_phasors_of_run_fault(seed):
    """50 Hz and 100 Hz together over whole periods, so both sit in one bin each."""
    net = _random_network(seed)
    exact, of_run_fault = _run_fault(net)

    def wave(source):
        values = net.sources[source].values
        return lambda t: sum((_phasors([values], f)[0] * np.exp(2j * math.pi * f * t)).real for f in net.frequencies)

    result, codes = solve(net, {name: wave(name) for name in net.sources}, t_end=0.1, dt=2.5e-3, solver="fft")
    _assert_same_warnings(codes, of_run_fault)
    for f in net.frequencies:
        spectra = [np.array([np.fft.rfft(series)[round(f * 0.1)] / 20 for series in table.values()])
                   for table in (result.epr_t, result.i_branch_t)]
        _assert_phasors(spectra, exact[f])


# ---------------------------------------------------------------------------
# limits
# ---------------------------------------------------------------------------

_FEEDER, _RING = CASES["feeder, current"], CASES["ring, current"]
_STATIONS = _FEEDER.electrodes


def _halved(branch):
    """Two equal branches side by side, as one."""
    values = {key: getattr(branch, key) / 2.0 for key in ("R_s", "L_s", "R_m", "M", "R_p", "L_p")}
    return replace(branch, **values)


_SYMMETRIC = [section("L1", "S", "A", 3.0, "cable"), section("L2", "A", "C", 2.0, "large cable"),
              section("L3", "C", "B", 2.0, "large cable"), section("L4", "B", "S", 3.0, "cable")]

#: Two networks that are physically the same: branches and electrodes of the
#: first, of the second, and the fault bus.
SAME = {
    "an endless line opens the ring": (
        _RING.branches[:3] + [section("L4", "C", "S", 1e8, "large cable")], _STATIONS,
        _RING.branches[:3], _STATIONS, "B"),
    "a line without length joins two stations": (
        _RING.branches[:2] + [section("L3", "B", "C", 1e-8, "cable"), _RING.branches[3]], _STATIONS,
        _RING.branches[:2] + [replace(_RING.branches[3], from_bus="B")],
        {"S": _STATIONS["S"], "A": _STATIONS["A"], "B": (5.0 * 2.0 / 7.0, None, None)}, "B"),
    "a symmetric ring folds into a feeder": (
        _SYMMETRIC, {**_STATIONS, "B": _STATIONS["A"]},
        [_halved(b) for b in _SYMMETRIC[:2]], {"S": _STATIONS["S"], "A": (1.0, None, None), "C": _STATIONS["C"]}, "C"),
    "two cables side by side are one of half the length": (
        [replace(_FEEDER.branches[0], name=name) for name in ("L1", "L1b")] + _FEEDER.branches[1:], _STATIONS,
        [_halved(_FEEDER.branches[0]), *_FEEDER.branches[1:]], _STATIONS, "C"),
    "a shield without conductance is no shield": (
        [_RING.branches[0], replace(section("L2", "A", "B", 2.0, "earth wire"), R_s=1e9), *_RING.branches[2:]],
        _STATIONS,
        [_RING.branches[0], section("L2", "A", "B", 2.0, "no earth wire"), *_RING.branches[2:]], _STATIONS, "B"),
}


@pytest.mark.parametrize("solver, source", [
    ("fft", RefSource("Q", "S")), ("state_space", RefSource("Q", "S")),
    ("state_space", RefSource("Q", "S", R=0.5, L=2.0 / W50)),
], ids=["fft", "state space", "state space, voltage"])
@pytest.mark.parametrize("name", SAME)
def test_networks_that_are_physically_the_same(name, solver, source):
    first, stations, second, others, fault = SAME[name]
    shapes = [damped_current if source.R is None else emf]
    limit, _ = _study(RefNetwork(stations, first, [source], fault), solver, shapes, t_end=0.3, dt=1e-4)
    plain, _ = _study(RefNetwork(others, second, [source], fault), solver, shapes, t_end=0.3, dt=1e-4)
    assert _deviation(limit, {bus: np.asarray(epr) for bus, epr in plain.epr_t.items()}) < 1e-6


@pytest.mark.parametrize("name", ["feeder, current", "ring with line, current", "mesh, current"])
def test_a_voltage_source_behind_a_large_impedance_is_a_current_source(name):
    """``E = R i`` with ``R`` of 1e8 Ohm drives ``i`` through any network. The
    two sources enter the equations differently: one as a prescribed current
    along a way through the phase conductors, the other as a loop."""
    rn, R = CASES[name], 1e8
    current, _ = _study(rn, "state_space", [offset_current], t_end=0.1, dt=1e-4)
    voltage, _ = _study(replace(rn, sources=[RefSource("Q", "S", R=R)]), "state_space",
                        [lambda t: R * offset_current(t)], t_end=0.1, dt=1e-4)
    assert _deviation(voltage, {bus: np.asarray(epr) for bus, epr in current.epr_t.items()}) < 1e-6


@pytest.mark.parametrize("lines", [1, 2])
@pytest.mark.parametrize("km", [1e-6, 2.0, 1e4])
@pytest.mark.parametrize("R, X", [(1e-6, 0.0), (0.5, 2.0), (1e4, 0.0), (0.0, 1e4)])
def test_a_line_without_earth_wire_is_one_loop(lines, km, R, X):
    """Source, phase conductor and the two electrodes in series, switched on
    at the zero crossing: ``i = E/|Z| (sin(wt - phi) + sin(phi) exp(-t R/L))``.
    The loop used to consist of the source and the electrodes alone. A second
    line three times as long leaves three quarters of the impedance: no shield
    asks how the current divides, but the source does."""
    kind = "no earth wire"
    beside = [section("L1", "S", "A", km, kind), section("L2", "A", "S", 3.0 * km, kind)][:lines]
    line = section("L", "S", "A", km if lines == 1 else 0.75 * km, kind)
    rn = RefNetwork({"S": (0.5, None, None), "A": (2.0, None, None)}, beside, [RefSource("Q", "S", R=R, L=X / W50)], "A")
    result, _ = _study(rn, "state_space", [emf], t_end=0.1, dt=2e-5)
    t = np.asarray(result.time_s)
    r, x = R + line.R_p + 2.5, X + W50 * line.L_p
    phi = math.atan2(x, r)
    current = emf(0.25 / 50.0) / math.hypot(r, x) * (
        np.sin(W50 * t - phi) + math.sin(phi) * np.exp(-t * W50 * r / x))
    assert _deviation(result, {"S": 0.5 * current, "A": -2.0 * current}) < 1e-5


@pytest.mark.parametrize("solver, tolerance", [("fft", 1e-6), ("state_space", 5e-4)])
@pytest.mark.parametrize("km", [0.01, 3.0, 100.0])
def test_without_an_electrode_all_current_returns_through_the_shield(solver, tolerance, km):
    """An electrode of at least 10 MOhm at the fault: the shield carries
    ``-i`` and the potential is what it drops, ``(R_s - R_m) i +
    (L_s - M) i'``. The state-space solver takes ``i`` as straight between two
    samples, so ``i'`` comes half a step late (1e-4 of the peak)."""
    cable, tau = section("L", "S", "A", km, "thin screen"), 2.5e-3
    rn = RefNetwork({"S": (0.5, None, None), "A": (1e7 * max(km, 1.0), None, None)}, [cable], [RefSource("Q", "S")], "A")

    def pulse(t):
        return 200.0 * (t / tau) ** 4 * np.exp(-t / tau)

    result, _ = _study(rn, solver, [pulse], t_end=0.2)
    t = np.asarray(result.time_s)
    slope = 200.0 / tau * (4.0 * (t / tau) ** 3 - (t / tau) ** 4) * np.exp(-t / tau)
    drop = (cable.R_s - cable.R_m) * pulse(t) + (cable.L_s - cable.M) * slope
    assert _deviation(result, {"A": -drop}, {"L": -pulse(t)}) < tolerance


def test_a_series_capacitor_blocks_direct_current_only():
    """Its line is open in the bin at 0 Hz and in no other: a direct current
    takes the second line alone, as if the first had no phase conductor."""
    rn = RefNetwork(
        {bus: _STATIONS[bus] for bus in "SA"},
        [section("L1", "S", "A", 3.0, "cable"), section("L2", "S", "A", 2.0, "large cable")], [RefSource("Q", "S")], "A")
    net = build(rn)
    capacitor = "0.3 + j*2*pi*f*1e-3 + 1/(j*2*pi*f*5e-3)"
    net.update_branch("L1", type=net.branches["L1"].type.model_copy(update={"phase_impedance_formula": capacitor}))
    opened = replace(rn, branches=[replace(rn.branches[0], phase=False), rn.branches[1]])

    def direct(t):
        return np.full(t.shape, 100.0)

    blocked, _ = _study(rn, "fft", [direct], t_end=0.1, dt=1e-3, net=net)
    without, _ = _study(opened, "fft", [direct], t_end=0.1, dt=1e-3)
    assert _deviation(blocked, {bus: np.asarray(epr) for bus, epr in without.epr_t.items()}) < 1e-5
    alternating = [damped_current]
    both, _ = _study(rn, "fft", alternating, t_end=0.4, dt=1e-4, net=net)
    one, _ = _study(opened, "fft", alternating, t_end=0.4, dt=1e-4)
    assert _deviation(both, {bus: np.asarray(epr) for bus, epr in one.epr_t.items()}) > 0.1


def test_the_capacitance_of_a_shield_sits_half_at_each_end():
    """Two equal stations and a resistive shield, a current switched on from
    one to the other: ``u = I R (1 - exp(-t / (R C/2)))`` with ``1/R = 1/R_E +
    2/R_s``, and the shield carries ``2 u / R_s``."""
    R_E, R_s, C = 2.0, 1.0, 1e-3
    net = gi.create_network(name="shield capacitance", frequencies=[50.0])
    station = gi.BusType(name="station", system_type="station", voltage_level=20.0, impedance_formula=repr(R_E),
                         R_formula=repr(R_E))
    shield = gi.BranchType(name="shield", grounding_conductor=True, self_impedance_formula=repr(R_s),
                           mutual_impedance_formula="0", R_self_formula=repr(R_s), C_self_formula=repr(C))
    for bus in "SA":
        gi.create_bus(name=bus, type=station, network=net)
    gi.create_branch(name="L", type=shield, from_bus="S", to_bus="A", length=1.0, network=net)
    gi.create_source(name="Q", bus="S", values={50.0: 100.0}, network=net)
    gi.create_fault(name="F1", bus="A", network=net)
    result, codes = solve(net, {"Q": lambda t: np.full(t.shape, 100.0)}, t_end=2e-3, dt=1e-5, solver="state_space")
    R = 1.0 / (1.0 / R_E + 2.0 / R_s)
    u = 100.0 * R * (1.0 - np.exp(-np.asarray(result.time_s) / (R * C / 2.0)))
    assert codes == []
    assert _deviation(result, {"S": u, "A": -u}, {"L": -2.0 * u / R_s}) < 1e-12


@pytest.mark.parametrize("solver", ["fft", "state_space"])
def test_a_perfect_electrode_at_the_fault_holds_it_at_zero(solver):
    rn = replace(CASES["mesh, current"], electrodes={**_STATIONS, "B": (1e-9, None, None)})
    result, _ = _study(rn, solver, [damped_current], t_end=0.3, dt=1e-4)
    peaks = {bus: np.abs(epr).max() for bus, epr in result.epr_t.items()}
    assert peaks["B"] < 1e-5 < 10.0 < min(peaks[bus] for bus in "SAC")


# ---------------------------------------------------------------------------
# which sources take part, and what the solvers say
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("solver", ["fft", "state_space"])
def test_the_phase_impedance_matters_only_where_there_is_a_loop(solver):
    """A current source prescribes the current of a feeder: nothing is missing
    without a declared impedance, and the result is the same to the last bit."""
    for name, codes in (("feeder, current", []), ("ring, current", ["PHASE_PROXY"])):
        rn = CASES[name]
        with_proxy, said = _study(rn, solver, [damped_current], t_end=0.3, dt=1e-4, net=build(rn, declare_phase=False))
        assert said == codes
        declared, said = _study(rn, solver, [damped_current], t_end=0.3, dt=1e-4)
        assert said == []
        assert (with_proxy.epr_t == declared.epr_t) is (codes == [])
    _, said = _study(CASES["feeder, voltage"], "state_space", [emf], t_end=0.1, dt=1e-4,
                     net=build(CASES["feeder, voltage"], declare_phase=False))
    assert said == ["PHASE_PROXY"]


@pytest.mark.parametrize("solver", ["fft", "state_space"])
@pytest.mark.parametrize("why", ["island", "voltage level"])
def test_a_source_that_does_not_feed_the_fault_takes_no_part(solver, why):
    """Behind an open point, or on another voltage level: 0 V from it, as in
    ``run_fault``, and a warning."""
    rn = CASES["feeder, current"]
    net = build(replace(rn, sources=rn.sources + [RefSource("P", "C")]))
    if why == "island":
        net.branches["L3"].active = False
    else:
        net.sources["P"].voltage_level = 110.0
    net.faults["F1"].bus, net.faults["F1"].voltage_level = "B", 20.0
    alone = build(replace(rn, fault_bus="B", branches=rn.branches[:2 if why == "island" else 3]))
    both, codes = solve(net, {"Q": damped_current, "P": damped_current}, t_end=0.3, dt=1e-4, solver=solver)
    assert codes == ["TRANSIENT_SOURCE_NOT_CONNECTED"]
    one, _ = solve(alone, {"Q": damped_current}, t_end=0.3, dt=1e-4, solver=solver)
    assert _deviation(both, {bus: np.asarray(epr) for bus, epr in one.epr_t.items()}) < 1e-12


@pytest.mark.parametrize("solver", ["fft", "state_space"])
def test_a_line_of_another_voltage_level_is_an_earthing_conductor(solver):
    """L4 closes the ring for the shields only: its phase conductors belong
    to the 110 kV system and carry nothing of a fault in the 20 kV system."""
    rn = CASES["ring, current"]
    net = build(rn)
    net.update_branch("L4", type=net.branches["L4"].type.model_copy(update={"voltage_level": 110.0}))
    net.sources["Q"].voltage_level = net.faults["F1"].voltage_level = 20.0
    result, codes = _study(rn, solver, [damped_current], t_end=0.4, net=net)
    assert codes == []
    apart = replace(rn, branches=[replace(b, phase=b.name != "L4") for b in rn.branches])
    exact = ref.time_solve(apart, np.asarray(result.time_s), [damped_current])
    assert _deviation(result, exact["epr"], exact["i_shield"]) < 2e-4


def test_a_voltage_source_at_the_fault_lifts_nothing():
    """Its current returns to the source on the spot; it used to lift the
    fault bus by several kilovolts."""
    rn = replace(CASES["ring, voltage"], sources=[RefSource("Q", "B", R=0.5, L=2.0 / W50)])
    result, codes = _study(rn, "state_space", [emf], t_end=0.1, dt=1e-4)
    assert codes == []
    assert all(np.all(np.asarray(values) == 0.0) for values in [*result.epr_t.values(), *result.i_branch_t.values()])


@pytest.mark.parametrize("solver", ["fft", "state_space"])
def test_a_source_without_a_phase_conductor_to_the_fault(solver):
    """The phase conductor of L2 is open, its shield is not: the current
    returns through the earthing system as in ``run_fault``, without the
    relief of the coupling."""
    rn = CASES["feeder, current"]
    opened = replace(rn, branches=[replace(b, phase=b.name != "L2") for b in rn.branches])
    result, codes = _study(opened, solver, [damped_current], t_end=0.3, dt=1e-4)
    assert codes == ["SOURCE_WITHOUT_PHASE_PATH"]
    uncoupled = replace(rn, branches=[replace(b, R_m=0.0, M=0.0) for b in rn.branches])
    same, _ = _study(uncoupled, solver, [damped_current], t_end=0.3, dt=1e-4)
    assert _deviation(result, {bus: np.asarray(epr) for bus, epr in same.epr_t.items()}) < 1e-12


@pytest.mark.parametrize("case, advice", [("ring, current", ", or use solver='fft', which"), ("ring, voltage", r"\.$")])
def test_phase_impedances_that_give_off_energy_are_refused(case, advice):
    """A positive-sequence impedance leaves out the earth return and the losses
    in the shield. In a ring the current could then grow by itself; the
    message names the branches and, for current sources, the solver that does
    not integrate."""
    net = build(CASES[case])
    for name in ("L1", "L3"):
        net.branches[name].phase_impedance = {50.0: gi.ComplexNumber(real=0.0, imag=0.1)}
    named = r"rejects the phase impedance of 'L1' \(0\+0\.1j Ohm\), 'L3' \(0\+0\.1j Ohm\): with it"
    with pytest.raises(ValueError, match=f"{named} .*design_cable as a pattern{advice}"):
        solve(net, {"Q": emf}, t_end=0.1, dt=1e-4, solver="state_space")


@pytest.mark.parametrize("neighbour", ["cable", "no earth wire"])
def test_a_proxy_that_gives_off_energy_in_a_trench_is_refused(neighbour):
    """The proxy of a cable without a shield is a resistance of 1 Ohm per km.
    Side by side with another cable of the same trench it would have a
    coupling without an inductance of its own; the message names it alone, and
    says that nobody declared this value."""
    stations = {bus: _STATIONS[bus] for bus in "SA"}
    beside = [section("L1", "S", "A", 1.0, neighbour), section("L2", "S", "A", 1.0, "no earth wire")]
    net = build(RefNetwork(stations, beside, [RefSource("Q", "S")], "A"),
                trench={"L1": ("T", 0.0, "S"), "L2": ("T", 0.3, "S")})
    solve(net, {"Q": offset_current}, t_end=0.1, dt=1e-4, solver="state_space")
    net.update_branch("L2", type=net.branches["L2"].type.model_copy(update={"phase_impedance_formula": None}))
    with pytest.raises(ValueError, match=r"rejects the phase impedance of 'L2' \(1\+0j Ohm, a stand-in because its "
                                         r"type declares no phase_impedance_formula\): with it"):
        solve(net, {"Q": offset_current}, t_end=0.1, dt=1e-4, solver="state_space")


def test_a_capacitive_source_impedance_is_refused():
    net = build(CASES["feeder, voltage"])
    net.sources["Q"].source_impedance = {50.0: gi.ComplexNumber(real=0.5, imag=-2.0)}
    with pytest.raises(ValueError, match="capacitive source impedance"):
        solve(net, {"Q": emf}, t_end=0.1, dt=1e-4, solver="state_space")


def test_a_bus_without_a_path_to_earth_is_named():
    """An open electrode as a formula gives an infinite resistance, which the
    integration cannot take; 1e9 Ohm stands for it."""
    net = build(CASES["feeder, current"])
    net.buses["A"].R = {50.0: math.inf}
    with pytest.raises(ValueError, match="Bus 'A' is missing a resistive ground path"):
        solve(net, {"Q": offset_current}, t_end=0.1, dt=1e-4, solver="state_space")


def test_a_trench_of_constant_resistances_names_the_other_solver():
    """The mutual resistance of a trench grows with the frequency. With shields
    of a constant resistance the FFT solver meets a bin in which they would
    not be passive, and says which solver takes all values at one frequency."""
    rn = replace(CASES["feeder, current"], branches=[section("L1", "S", "A", 3.0, "cable"),
                                                     section("L2", "S", "B", 3.0, "cable")], fault_bus="A")
    rn = replace(rn, electrodes={bus: rn.electrodes[bus] for bus in "SAB"})
    net = build(rn, trench={"L1": ("T", 0.0, "S"), "L2": ("T", 0.07, "S")})
    with pytest.raises(ValueError, match="solver='state_space' reads all values at one frequency"):
        solve(net, {"Q": damped_current}, t_end=0.1, dt=1e-5, solver="fft")
    solve(net, {"Q": damped_current}, t_end=0.1, dt=1e-4, solver="state_space")
