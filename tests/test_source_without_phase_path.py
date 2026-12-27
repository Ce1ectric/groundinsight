# tests/test_source_without_phase_path.py
"""
The fault current of a voltage source whose phase conductor is open.

Shields and soil still join the station of such a source to the fault bus, and
``run_fault`` lets its current return through them
(``SOURCE_WITHOUT_PHASE_PATH``). How large that current is follows from a loop:
the EMF, ``Z_src``, the earth of the fault bus, shields and soil back to the
station of the source. Up to 2026.12.2 the potentials came from that loop, but
the fault current was reported as ``E / Z_src``, without the earthing network
in it. The reduction factor has the fault current in its denominator and came
out too small.

Every number is checked in two of these ways:

* by hand for two stations with a cable or a line between them, up to the
  limits of the electrodes and of the source;
* by the reference solver (:mod:`tests._reference_mna`), in which the current of
  each source is an unknown of its own;
* by a current source that delivers what the voltage source does: the earthing
  network cannot tell the two apart;
* by Kirchhoff's current law at every bus.
"""

from __future__ import annotations

import itertools
import random
import warnings
from collections import defaultdict
from typing import Dict, List, Tuple

import pytest

import groundinsight as gi
from tests import _random_networks, _reference_mna as ref
from tests._warning_policy import acknowledge

pytestmark = acknowledge("SOURCE_WITHOUT_PHASE_PATH")

LIBRARY = gi.standard_branch_types()
#: By the cross-section of the screen in mm2; the line has no earth wire and interrupts the screens.
KINDS = {
    "16": LIBRARY["NA2XS(F)2Y 1x95RM/16 12/20 kV"],
    "25": LIBRARY["NA2XS(F)2Y 1x150RM/25 12/20 kV"],
    "35": LIBRARY["NA2XS(F)2Y 1x500RM/35 12/20 kV"],
    "line": LIBRARY["70-AL1/11-ST1A 10 kV overhead line, no earth wire"],
}
FREQUENCIES = (50.0, 250.0)
EMF = {50.0: 11547.0 + 0.0j, 250.0: 300.0 - 80.0j}
TOL = 1e-9


def _open(kind: gi.BranchType) -> gi.BranchType:
    """The same branch with its phase conductor open."""
    return kind.model_copy(update={"name": f"{kind.name}, open", "phase_impedance_formula": "nan"})


def _source_impedance(z: complex) -> Dict[float, complex]:
    return {f: complex(z.real, z.imag * f / 50.0) for f in FREQUENCIES}


def _network(electrodes: Dict[str, str], branches: List[Tuple[str, str, gi.BranchType, float]]) -> gi.Network:
    """Stations by name with the formula of their electrode, branches as (from, to, type, km); no source, no fault."""
    net = gi.create_network(name="network", frequencies=list(FREQUENCIES))
    for name, formula in electrodes.items():
        gi.create_bus(name=name, network=net, type=gi.BusType(
            name=f"station {name}", system_type="station", voltage_level=20.0, impedance_formula=formula))
    for start, end, kind, km in branches:
        gi.create_branch(name=start + end, type=kind, from_bus=start, to_bus=end, length=km, network=net)
    return net


def _two_stations(kind: str, at_source: str, at_fault: str, z_src: complex) -> gi.Network:
    """The source at ``A``, the fault at ``B``, 2 km with an open phase conductor between them."""
    net = _network({"A": at_source, "B": at_fault}, [("A", "B", _open(KINDS[kind]), 2.0)])
    gi.create_voltage_source(name="Q", bus="A", voltage=EMF, source_impedance=_source_impedance(z_src), network=net)
    gi.create_fault(name="F", bus="B", network=net)
    return net


def _key_figures(result: gi.Result, f: float) -> Tuple[complex, complex, complex, float]:
    """``I_F``, ``U_E``, ``Z_E`` (phasors) and ``r``."""
    earthing = result.reduction_factor
    return (complex(earthing.i_fault[f]), complex(earthing.u_earthing[f]), complex(earthing.z_earthing[f]),
            earthing.value[f])


# --------------------------------------------------------------------------
# two stations by hand
# --------------------------------------------------------------------------


@pytest.mark.parametrize("z_src", [1e-3 + 0j, 0.5 + 2.0j, 5.0 + 15.0j, 1e6 + 0j])
@pytest.mark.parametrize("kind", KINDS)
def test_two_stations_by_hand(kind, z_src):
    """Electrodes from ideal to none at both stations, a stiff source and an open one.

    The shield lies in parallel to the soil between the two electrodes; both
    together close the loop of the source. ``r`` is the share of the current an
    ideal electrode at ``B`` takes, so the source and the electrode at ``B``
    do not appear in it.
    """
    for r_a, r_b in itertools.product([1e-3, 0.5, 5.0, 1e4], repeat=2):
        net = _two_stations(kind, repr(r_a), repr(r_b), z_src)
        result = gi.run_fault(net, "F")
        for f in FREQUENCIES:
            z_shield = net.branches["AB"].self_impedance[f]
            shield = 0.0 if kind == "line" else 1 / complex(z_shield)
            soil = 1 / (r_a + r_b)
            current = EMF[f] / (_source_impedance(z_src)[f] + 1 / (shield + soil))
            i_fault, u_e, z_e, r = _key_figures(result, f)
            # The fault current has the opposite sign of the potentials (see the page on the model).
            assert i_fault == pytest.approx(current, rel=1e-7)
            assert u_e == pytest.approx(-current * r_b * soil / (shield + soil), rel=1e-7)
            assert z_e == pytest.approx(1 / (1 / r_b + shield / (1 + r_a * shield)), rel=1e-7)
            assert r == pytest.approx(1 / abs(1 + r_a * shield), rel=1e-7)


@pytest.mark.parametrize("kind", ["16", "25", "35"])
def test_without_an_electrode_at_one_end(kind):
    """The whole current returns through the screen. Without an electrode at the
    source nothing enters the soil at the fault either; without one at the
    fault the screen lifts the station."""
    for at_source, at_fault in (("nan", "5"), ("0.5", "nan")):
        net = _two_stations(kind, at_source, at_fault, 0.5 + 2.0j)
        result = gi.run_fault(net, "F")
        for f in FREQUENCIES:
            z_shield = complex(net.branches["AB"].self_impedance[f])
            current = EMF[f] / (_source_impedance(0.5 + 2.0j)[f] + z_shield)
            i_fault, u_e, z_e, r = _key_figures(result, f)
            assert i_fault == pytest.approx(current, rel=TOL)
            if at_source == "nan":
                assert (abs(u_e), r) == pytest.approx((0.0, 0.0), abs=1e-9)
                assert z_e == pytest.approx(5.0, rel=TOL)
            else:
                assert u_e == pytest.approx(-current * z_shield, rel=TOL)
                assert z_e == pytest.approx(0.5 + z_shield, rel=TOL)
                assert r == pytest.approx(abs(z_shield / (0.5 + z_shield)), rel=TOL)


def test_the_example_of_the_changelog():
    """2 km of cable between 0.5 Ohm at a substation and 5 Ohm at the fault, the conductor open."""
    net = _two_stations("25", "0.5", "5", 0.5 + 2.0j)
    i_fault, u_e, z_e, r = _key_figures(gi.run_fault(net, "F"), 50.0)
    assert (abs(i_fault), abs(u_e), abs(z_e), r) == pytest.approx((3524, 4080, 1.3705, 0.8448), rel=2e-4)
    # What was reported as fault current, and the reduction factor with it.
    norton = EMF[50.0] / (0.5 + 2.0j)
    assert (abs(norton), abs(u_e / z_e / norton)) == pytest.approx((5601, 0.5315), rel=2e-4)


# --------------------------------------------------------------------------
# networks with an infeed on both sides of the open conductor
# --------------------------------------------------------------------------

ELECTRODES = {"S": "0.2", "A": "5", "F": "5", "R": "2"}
#: The conductor is open between ``A`` and ``F`` and, in the rings, between ``R`` and ``S``: a fault at any bus has
#: one infeed with a phase conductor and one without.
LAYOUTS = {
    "feeder": [("S", "A", KINDS["16"], 2.0), ("A", "F", _open(KINDS["25"]), 2.0), ("F", "R", KINDS["35"], 2.0)],
    "ring": [("S", "A", KINDS["16"], 2.0), ("A", "F", _open(KINDS["25"]), 2.0), ("F", "R", KINDS["35"], 2.0),
             ("R", "S", _open(KINDS["16"]), 3.0)],
    "ring with a line": [("S", "A", KINDS["35"], 2.0), ("A", "F", _open(KINDS["16"]), 2.0),
                         ("F", "R", KINDS["line"], 2.0), ("R", "S", _open(KINDS["25"]), 3.0)],
}


def _two_infeeds(layout: str, scale: float = 1.0) -> gi.Network:
    """Voltage sources at ``S`` and ``R`` with impedances multiplied by ``scale``, a fault at every bus."""
    net = _network(ELECTRODES, LAYOUTS[layout])
    for bus, z_src, turn in (("S", 0.5 + 2.0j, 1.0), ("R", 1.0 + 5.0j, 0.8 - 0.6j)):
        gi.create_voltage_source(name=bus, bus=bus, voltage={f: turn * e for f, e in EMF.items()},
                                 source_impedance=_source_impedance(scale * z_src), network=net)
    for bus in net.buses:
        gi.create_fault(name=bus, bus=bus, network=net)
    return net


def _by_bus(result: gi.Result, field: str, f: float) -> Dict[str, complex]:
    return {bus.name: complex(getattr(bus, field)[f]) for bus in result.buses}


def _assert_kirchhoff(net: gi.Network, result: gi.Result, f: float) -> None:
    """At every bus the injected current is what electrode and shields carry away."""
    injected = _by_bus(result, "i_inj_freq", f)
    balance = defaultdict(complex, _by_bus(result, "ia_freq", f))
    scale = max(map(abs, (*injected.values(), *balance.values())))
    for branch in result.branches:
        # In the frame of ``i_inj`` and ``ia`` the shield current leaves at to_bus.
        balance[net.branches[branch.name].to_bus] += complex(branch.i_s_freq[f])
        balance[net.branches[branch.name].from_bus] -= complex(branch.i_s_freq[f])
    for bus, current in injected.items():
        assert abs(current - balance[bus]) <= 1e-8 * scale + 1e-9, (bus, f)


def _assert_equals_reference(net: gi.Network, fault: str, result: gi.Result) -> None:
    """Potentials, fault current, reduction factor and the current of every source."""
    fault_bus = net.faults[fault].bus
    for f in map(float, net.frequencies):
        model = ref.reference_network(net, f, fault)
        solution = ref.solve_package(model)
        potentials = {bus: -u for bus, u in solution["u"].items()}
        level = max(map(abs, potentials.values()))
        for bus, u in _by_bus(result, "uepr_freq", f).items():
            assert abs(u - potentials[bus]) <= 1e-8 * level + 1e-9, (bus, f)
        earthing = result.reduction_factor
        i_fault, z_e, factor = complex(earthing.i_fault[f]), earthing.z_earthing[f], earthing.value[f]
        assert i_fault == pytest.approx(solution["I_F"], rel=1e-8, abs=1e-8), f
        expected = dict.fromkeys(potentials, 0j)
        for name, current in solution["I_src"].items():
            expected[net.sources[name].bus] += current
            expected[fault_bus] -= current
        scale = max(map(abs, solution["I_src"].values()), default=0.0)
        for bus, current in _by_bus(result, "i_inj_freq", f).items():
            assert abs(current - expected[bus]) <= 1e-8 * scale + 1e-9, (bus, f)
        assert (factor is None) == (z_e is None or i_fault == 0), f
        if factor is not None:
            z_e = ref.driving_point_impedance(model, fault_bus)
            r, rounding = (abs(u / z_e / solution["I_F"]) for u in (potentials[fault_bus], 1e-9 * level))
            assert factor == pytest.approx(r, rel=1e-7, abs=rounding + 1e-12), f
        _assert_kirchhoff(net, result, f)


@pytest.mark.parametrize("fault", list(ELECTRODES))
@pytest.mark.parametrize("layout", LAYOUTS)
def test_two_infeeds_by_the_reference_solver(layout, fault):
    net = _two_infeeds(layout)
    result = gi.run_fault(net, fault)
    apart = {name for record in result.diagnostics if record.code == "SOURCE_WITHOUT_PHASE_PATH"
             for kind, name in record.elements if kind == "source"}
    assert apart == {"R"} if fault in "SA" else {"S"}
    _assert_equals_reference(net, fault, result)


@pytest.mark.parametrize("fault", list(ELECTRODES))
@pytest.mark.parametrize("layout", LAYOUTS)
def test_current_sources_that_deliver_the_same(layout, fault):
    """Each voltage source replaced by a current source of the current it delivers."""
    net = _two_infeeds(layout)
    result = gi.run_fault(net, fault)
    delivered = {f: _by_bus(result, "i_inj_freq", f) for f in FREQUENCIES}
    for f in FREQUENCIES:  # a source at the fault bus feeds the fault without the earthing network
        if fault in ("S", "R"):
            delivered[f][fault] = complex(result.reduction_factor.i_fault[f]) - delivered[f]["R" if fault == "S" else "S"]
    other = _network(ELECTRODES, LAYOUTS[layout])
    for bus in ("S", "R"):
        gi.create_source(name=bus, bus=bus, values={f: delivered[f][bus] for f in FREQUENCIES}, network=other)
    gi.create_fault(name=fault, bus=fault, network=other)
    same = gi.run_fault(other, fault)
    for f in FREQUENCIES:
        assert _key_figures(result, f) == pytest.approx(_key_figures(same, f), rel=TOL)
        for field in ("uepr_freq", "ia_freq", "i_inj_freq"):
            assert _by_bus(result, field, f) == pytest.approx(_by_bus(same, field, f), rel=TOL, abs=1e-6)
        assert {b.name: complex(b.i_s_freq[f]) for b in result.branches} == pytest.approx(
            {b.name: complex(b.i_s_freq[f]) for b in same.branches}, rel=TOL, abs=1e-6)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_the_source_does_not_show_in_the_reduction_factor(layout):
    """One infeed: ``r`` is a property of the earthing network, whatever drives the current through it."""
    for bus in ("F", "R"):
        net = _network(ELECTRODES, LAYOUTS[layout])
        gi.create_source(name="Q", bus="S", values=dict.fromkeys(FREQUENCIES, 1000.0), network=net)
        gi.create_fault(name="F", bus=bus, network=net)
        expected = gi.run_fault(net, "F")
        for z_src, emf in ((1e-6 + 0j, 1.0), (0.5 + 2.0j, 11547.0), (5.0 + 15.0j, 1e6), (1e9 + 0j, 11547.0)):
            net.remove_source("Q")
            gi.create_voltage_source(name="Q", bus="S", voltage=dict.fromkeys(FREQUENCIES, emf),
                                     source_impedance=_source_impedance(z_src), network=net)
            result = gi.run_fault(net, "F")
            for f in FREQUENCIES:
                assert result.reduction_factor.value[f] == pytest.approx(expected.reduction_factor.value[f], rel=1e-7)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_from_a_stiff_source_to_an_open_one(layout):
    """Without an impedance of its own the source is limited by the earthing
    network, not at all by ``E / Z_src``; one of a very high impedance does not
    notice the earthing network."""
    stiff, stiffer = ([complex(gi.run_fault(_two_infeeds(layout, scale), "F").reduction_factor.i_fault[f])
                       for f in FREQUENCIES] for scale in (1e-6, 1e-9))
    assert stiff == pytest.approx(stiffer, rel=1e-4)
    result = gi.run_fault(_two_infeeds(layout, 1e8), "F")
    for f in FREQUENCIES:
        norton = 1e-8 * EMF[f] * (1 / _source_impedance(0.5 + 2.0j)[f] + (0.8 - 0.6j) / _source_impedance(1.0 + 5.0j)[f])
        assert complex(result.reduction_factor.i_fault[f]) == pytest.approx(norton, rel=1e-6)


@pytest.mark.parametrize("infeeds", [1, 2])
@pytest.mark.parametrize("conductor", ["open", "closed"])
def test_a_loop_that_nothing_closes_carries_no_current(conductor, infeeds):
    """No electrode at the infeed and a line without earth wire behind it: there
    is no way back, with the phase conductor or without. What two transformers
    at the infeed drive through each other does not reach the fault either.
    The solver finds 0 A as a difference, and what rounding left of it, 1e-16 A,
    once stood in the denominator of ``r``: values up to 5 were reported."""
    line = KINDS["line"] if conductor == "closed" else _open(KINDS["line"])
    for z_src in (0.5 + 2.0j, 0.3 + 0.1j, 5.0 + 15.0j, 1.0 + 7.0j):
        net = _network({"S": "nan", "A": "5", "B": "3"}, [("S", "A", line, 2.0), ("A", "B", KINDS["25"], 2.0)])
        for k in range(infeeds):
            gi.create_voltage_source(name=f"Q{k}", bus="S", voltage={f: (1 - 0.3j * k) * e for f, e in EMF.items()},
                                     source_impedance=_source_impedance(z_src), network=net)
        sweep = gi.run_fault_sweep(net, ["A", "B"]).to_polars()
        assert sweep["I_F_A"].to_list() == [0.0] * len(sweep) and sweep["r"].null_count() == len(sweep)
        for bus in ("A", "B"):
            gi.create_fault(name=bus, bus=bus, network=net)
            result = gi.run_fault(net, bus)
            for f in FREQUENCIES:
                earthing = result.reduction_factor
                assert (complex(earthing.i_fault[f]), earthing.value[f]) == (0j, None)
                assert abs(complex(earthing.u_earthing[f])) < 1e-9


# --------------------------------------------------------------------------
# a conductor that is open at one frequency only
# --------------------------------------------------------------------------


@acknowledge("DC_LIMIT")
def test_a_capacitor_in_the_conductor_opens_it_for_direct_current():
    """The same source has a phase conductor to the fault at 50 Hz and none at 0 Hz."""
    cable = KINDS["25"]
    blocked = cable.model_copy(update={
        "name": "capacitor", "phase_impedance_formula": f"({cable.phase_impedance_formula}) + 1/(j*2*pi*f*2e-3)"})
    net = gi.create_network(name="network", frequencies=[0.0, 50.0])
    for name, formula in (("A", "0.5"), ("B", "5")):
        gi.create_bus(name=name, network=net, type=gi.BusType(
            name=f"station {name}", system_type="station", voltage_level=20.0, impedance_formula=formula))
    gi.create_branch(name="AB", type=blocked, from_bus="A", to_bus="B", length=2.0, network=net)
    gi.create_voltage_source(name="Q", bus="A", voltage={0.0: 200.0, 50.0: 11547.0},
                             source_impedance={0.0: 0.5, 50.0: 0.5 + 2.0j}, network=net)
    gi.create_fault(name="F", bus="B", network=net)
    result = gi.run_fault(net, "F")
    screen = complex(net.branches["AB"].self_impedance[0.0])
    assert screen.imag == 0.0
    loop = 0.5 + 1 / (1 / screen + 1 / 5.5)
    assert complex(result.reduction_factor.i_fault[0.0]) == pytest.approx(200.0 / loop, rel=TOL)
    _assert_equals_reference(net, "F", result)


# --------------------------------------------------------------------------
# random networks
# --------------------------------------------------------------------------


def _opened(seed: int) -> gi.Network:
    """A random network with mostly voltage sources and an open phase conductor in every other branch."""
    net, rnd = _random_networks.network(seed).network, random.Random(seed)
    for name, branch in list(net.branches.items()):
        if branch.trench is None and rnd.random() < 0.5:
            net.update_branch(name, type=_open(branch.type))
    for name, source in list(net.sources.items()):
        if source.source_type == "current" and rnd.random() < 0.7:
            z_src = {f: complex(rnd.choice([0.1, 1.0]), rnd.choice([0.5, 5.0]) * f / 50) for f in source.values}
            net.remove_source(name)
            gi.create_voltage_source(
                name=name, bus=source.bus, source_impedance=z_src, network=net,
                voltage={f: z_src[f] * complex(current) for f, current in source.values.items()})
    return net


def test_random_networks_by_the_reference_solver():
    """``run_fault`` and ``run_fault_sweep`` at every bus."""
    counted = 0
    for seed in range(60):
        net = _opened(seed)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # undeclared conductors, gaps, stations without a path to earth
            try:
                sweep = gi.run_fault_sweep(net, net.buses)
            except ValueError as exc:
                assert "No fault location has a solution" in str(exc)
                continue
            for bus in sweep.buses:
                gi.create_fault(name=bus, bus=bus, network=net)
                result = gi.run_fault(net, bus)
                _assert_equals_reference(net, bus, result)
                rows = {row["frequency_Hz"]: row for row in sweep.to_polars().iter_rows(named=True)
                        if row["fault_bus"] == bus and not row["is_rms"]}
                for f, row in rows.items():
                    expected = result.reduction_factor
                    assert row["I_F_A"] == pytest.approx(abs(complex(expected.i_fault[f])), rel=1e-8, abs=1e-8)
                    assert row["r"] == (None if expected.value[f] is None else
                                        pytest.approx(expected.value[f], rel=1e-7, abs=1e-9))
                counted += any(
                    net.sources[name].source_type == "voltage" for record in result.diagnostics
                    if record.code == "SOURCE_WITHOUT_PHASE_PATH" for kind, name in record.elements if kind == "source")
    assert counted > 60
