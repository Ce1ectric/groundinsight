# tests/test_trench_coupling.py
"""
Inductive coupling between branches in one trench (``groundinsight.trench``).

The impedance is checked against Carson's integral. The solver is checked
three ways: a network of two feeders by hand, random and extreme networks
against the reference solver -- which reads the place of the branches and
evaluates the impedance itself, see ``_reference_mna.trench_mutuals`` -- and
by what has to hold whatever the numbers are: a cable cut in two is still the
same cable, and where the coupling vanishes the result is that without a
trench. ngspice and OpenDSS solve the same random networks in
``test_program_comparison.py``.

The analyses built on the solver (cuts, response of a station, contributions
of the source locations, search for the soil resistivity, outages) are
checked on networks with trenches against the same reference or against a
complete solve. What the input accepts, refuses and stores closes the file.
"""

from __future__ import annotations

import cmath
import contextlib
import copy
import math
import re
import sqlite3
import warnings
from typing import Dict

import mpmath
import numpy as np
import pytest

import groundinsight as gi
from groundinsight import api
from groundinsight.analysis import _session
from groundinsight.database.migration import migrate_database
from groundinsight.library.earth_return import earth_value
from groundinsight.simulation import waveforms
from groundinsight.trench import _mutual_impedance_per_km
from tests import _reference_mna as ref
from tests import test_audit_pass19_physics as physics
from tests._trench_cases import CABLES, OVERHEAD, TYPES, add_station, feeders, street

#: Largest relative deviation from the reference solver; the largest found is 3e-12.
TOLERANCE = 1e-10


# ---------------------------------------------------------------------------
# the impedance
# ---------------------------------------------------------------------------


def carson(distance_m: float, rho: float, frequency: float) -> complex:
    """Carson's integral for two conductors on the ground, evaluated numerically, Ohm/km."""
    omega, mu_0 = 2 * mpmath.pi * frequency, 4e-7 * mpmath.pi
    earth = mpmath.sqrt(1j * omega * mu_0 / rho)

    def integrand(u):
        return mpmath.cos(distance_m * u) / (u + mpmath.sqrt(u**2 + earth**2))

    # the integrand bends at |earth|, for a small distance far below the first zero of the cosine
    first_zero = mpmath.pi / (2 * distance_m)
    bends = [b for b in (abs(earth) * 10**k for k in range(-1, 12)) if b < first_zero]
    head = mpmath.quad(integrand, [0, *bends, first_zero])
    tail = mpmath.quadosc(integrand, [first_zero, mpmath.inf], omega=distance_m)
    return complex(1000 * 1j * omega * mu_0 / mpmath.pi * (head + tail))


@pytest.mark.parametrize(("distance_m", "rho", "frequency"), [
    (0.07, 100, 50), (0.2, 100, 50), (0.5, 30, 350), (20, 100, 50), (1000, 100, 50), (3000, 1000, 250),
    (0.2, 10_000, 1),
])
def test_the_impedance_is_carsons_integral(distance_m, rho, frequency):
    expected = carson(distance_m, rho, frequency)
    assert abs(complex(_mutual_impedance_per_km(distance_m, rho, frequency)) - expected) <= 1e-13 * abs(expected)


def test_the_impedance_has_all_its_digits_near_and_far():
    """1 cm to 100 km, 1 Ohm*m to 10 kOhm*m, 10 mHz to 100 kHz, against 30 digits: series and Bessel function meet."""
    grid = [(d, rho, f) for d in 10.0 ** np.arange(-2, 5.5, 0.5) for rho in (1.0, 100.0, 1e4)
            for f in (0.01, 1.0, 50.0, 2000.0, 1e5)]
    found = _mutual_impedance_per_km(*map(np.array, zip(*grid, strict=True)))
    expected = np.array([ref.earth_return_mutual(*point) for point in grid])
    # far apart the impedance vanishes against the terms it is the difference of
    scale = np.maximum(np.abs(expected), 1e-3 * np.array([rho / (math.pi * d**2) * 1e3 for d, rho, _ in grid]))
    assert np.max(np.abs(found - expected) / scale) <= 1e-12


@pytest.mark.parametrize("distance_m", [0.07, 0.2, 0.5])
@pytest.mark.parametrize("frequency", [50.0, 350.0])
def test_close_together_it_is_the_earth_return_of_the_cable_types(distance_m, frequency):
    """The types use the logarithm with the rounded constant 658 (658.87); the trench adds no other earth."""
    near = complex(_mutual_impedance_per_km(distance_m, 100.0, frequency))
    assert abs(near / earth_value(distance_m, 100.0, frequency) - 1) <= 3e-3


def test_limits_of_the_impedance():
    distances = 10.0 ** np.arange(-2, 7)
    magnitudes = np.abs(_mutual_impedance_per_km(distances, 100.0, 50.0))
    assert np.all(np.diff(magnitudes) < 0) and magnitudes[-1] < 1e-7   # to zero for a distance to infinity
    assert complex(_mutual_impedance_per_km(0.2, 100.0, 0.0)) == 0     # a constant current induces nothing
    low = [complex(_mutual_impedance_per_km(0.2, 100.0, f)) for f in (1.0, 1e-3, 1e-6)]
    assert [abs(z) for z in low] == sorted((abs(z) for z in low), reverse=True) and abs(low[-1]) < 1e-7


# ---------------------------------------------------------------------------
# the solver
# ---------------------------------------------------------------------------


def potentials(net: gi.Network, frequency: float = 50.0) -> Dict[str, complex]:
    """Solve ``net`` and return the earth potentials against the direction of the fault current."""
    return {bus.name: -complex(bus.uepr_freq[frequency]) for bus in physics.solve(net).buses}


def assert_reference(net: gi.Network, **kwargs) -> None:
    """``run_fault`` gives the potentials, currents and earthing impedance of the reference solver."""
    result = physics.solve(net, **kwargs)
    factor = result.reduction_factor
    for f in net.frequencies:
        model = ref.package_model(ref.reference_network(net, f, "F1"))
        expected = ref.solve_coupled(model)
        largest = max(abs(i) for i in (*expected["I_s"].values(), *expected["I_p"].values()))
        phase = net.electrical_network.phase_currents[f]
        found = {
            "u": ref.max_relative_deviation(
                {bus.name: -complex(bus.uepr_freq[f]) for bus in result.buses}, expected["u"]),
            "I_s": ref.max_relative_deviation(
                {branch.name: complex(branch.i_s_freq[f]) for branch in result.branches}, expected["I_s"],
                scale=largest),
            "I_p": ref.max_relative_deviation(
                {name: complex(phase.get(name, 0j)) for name in net.branches}, expected["I_p"], scale=largest),
            "I_F": abs(complex(factor.i_fault[f]) / expected["I_F"] - 1),
            "Z_E": abs(complex(factor.z_earthing[f]) / ref.driving_point_impedance(model, model["fault_bus"]) - 1),
        }
        assert max(found.values()) <= TOLERANCE, (net.name, f, found)


def test_two_feeders_by_hand():
    """Two cables leave the substation in one trench; the fault sits at the end of the first.

    With both shield currents counted from the substation, the voltage along a
    shield is ``Z_s I_s + Z_m I_p`` of its own cable plus ``M (I_s + I_p)`` of
    the other one. Two loops, substation - station - remote earth, give two
    equations; Cramer's rule solves them.
    """
    net = feeders(2, km=2.0, spacing=0.2, stations=1)
    physics.solve(net)
    z_sub, z_station, i_p = 0.15 + 0.05j, 5.0, 1000.0
    cable = net.branches["K1.1"]
    z_s, z_m = complex(cable.self_impedance[50.0]), complex(cable.mutual_impedance[50.0])
    mutual = 2.0 * carson(0.2, 100.0, 50.0)

    loop, common = z_sub + z_station + z_s, z_sub + mutual
    first, second = -(z_sub + z_station + z_m) * i_p, -(z_sub + mutual) * i_p
    determinant = loop**2 - common**2
    i_1, i_2 = (first * loop - common * second) / determinant, (loop * second - common * first) / determinant
    expected = {"SUB": -z_sub * (i_p + i_1 + i_2), "F1.1": z_station * (i_p + i_1), "F2.1": z_station * i_2}

    found = potentials(net)
    for bus, value in expected.items():
        assert found[bus] == pytest.approx(value, rel=1e-10), bus
    # induction lifts the station of the healthy feeder six times as high as the substation it hangs on
    assert [round(abs(expected[bus]), 1) for bus in ("F2.1", "SUB")] == [77.6, 11.8]


@pytest.mark.parametrize("seed", range(40))
def test_random_networks_match_the_reference_solver(seed):
    """Meshes, two sources, both directions, partial sections, interrupted shields, 0 to 350 Hz."""
    assert_reference(street(seed))


#: One value of the four feeders each pushed to where it stops being realistic.
EXTREMES = {
    "typical": {},
    "axes 7 cm apart": {"spacing": 0.07},
    "axes 1 km apart": {"spacing": 1000.0},
    "cables of 1 m": {"km": 0.001},
    "cables of 100 km": {"km": 100.0},
    "1 mHz to 10 kHz": {"frequencies": (0.001, 10_000.0)},
    "screens of 16, 25 and 35 mm2": {"cables": (CABLES[0], CABLES[1], CABLES[3])},
    "a neighbour with an interrupted shield": {"cables": (CABLES[1], OVERHEAD)},
}


@pytest.mark.parametrize("electrode", [1e-6, 5.0, 1e6])
@pytest.mark.parametrize("case", EXTREMES)
def test_limits_match_the_reference_solver(case, electrode):
    """Also with an ideal electrode and practically none at the faulted station."""
    net = feeders(4, **EXTREMES[case])
    net.buses["F1.3"].type = net.buses["F1.3"].type.model_copy(update={"impedance_formula": repr(electrode)})
    assert_reference(net)


VANISHES = {
    "a neighbour 100 000 km away": {"trench_position_m": 1e8},
    "1 mm in common": {"trench_length_km": 1e-6},
}
ABSENT = {
    "another trench": {"trench": "side street"},
    "one behind the other": {"trench_start_km": 2.0},
    "the neighbour switched off": {"active": False},
}


@pytest.mark.parametrize("case", VANISHES)
def test_the_coupling_vanishes_with_distance_and_common_length(case):
    net, apart = feeders(2), feeders(2, trench=False)
    net.update_branch("K2.1", **VANISHES[case])
    assert ref.max_relative_deviation(potentials(net), potentials(apart)) <= 1e-6


@pytest.mark.parametrize("case", ABSENT)
def test_without_a_common_section_nothing_changes_to_the_last_bit(case):
    net, apart = feeders(2, frequencies=(0.0, 50.0)), feeders(2, trench=False, frequencies=(0.0, 50.0))
    net.update_branch("K2.1", **ABSENT[case])
    if "active" in ABSENT[case]:
        apart.update_branch("K2.1", active=False)
    for f in net.frequencies:
        assert potentials(net, f) == potentials(apart, f)


def test_a_constant_current_does_not_couple():
    net, apart = feeders(3, frequencies=(0.0, 50.0)), feeders(3, trench=False, frequencies=(0.0, 50.0))
    assert potentials(net, 0.0) == potentials(apart, 0.0)
    assert potentials(net, 50.0) != potentials(apart, 50.0)


def test_a_cable_cut_in_two_is_still_the_same_cable():
    """Joints without electrode at 0.8 and 1.3 km: four sections, three common lengths, one result."""
    whole = feeders(2, km=2.0)
    cut = feeders(2, km=2.0)
    for cable, km in (("K1.1", 0.8), ("K2.1", 1.3)):
        old = cut.branches[cable]
        joint = f"joint of {cable}"
        add_station(cut, joint, None)
        cut.remove_branch(cable)
        for part, (a, b, start, length) in enumerate(
                ((old.from_bus, joint, 0.0, km), (joint, old.to_bus, km, 2.0 - km))):
            gi.create_branch(
                name=f"{cable} part {part}", type=old.type, from_bus=a, to_bus=b, length=length, network=cut,
                trench=old.trench, trench_position_m=old.trench_position_m, trench_start_bus=a, trench_start_km=start)
    table = gi.trench_couplings(cut)
    assert sorted(table["common_length_km"].to_list()) == pytest.approx([0.5, 0.7, 0.8])
    assert_reference(cut)
    found, expected = potentials(cut), potentials(whole)
    assert ref.max_relative_deviation({bus: found[bus] for bus in expected}, expected) <= 1e-12


def test_the_direction_of_the_input_is_free():
    """A cable entered from the far end, and a trench measured from the far end, give the same network."""
    expected = potentials(feeders(3))
    turned = feeders(3)
    turned.update_branch("K2.1", from_bus="F2.1", to_bus="SUB")
    from_behind = feeders(3)
    for k in (1, 2, 3):
        from_behind.update_branch(f"K{k}.1", trench_start_bus=f"F{k}.1")
    for net in (turned, from_behind):
        assert ref.max_relative_deviation(potentials(net), expected) <= 1e-13
    signs = gi.trench_couplings(turned).select("branch_a", "branch_b", "same_direction").rows()
    assert signs == [("K1.1", "K2.1", False), ("K1.1", "K3.1", True), ("K2.1", "K3.1", False)]


def test_opposite_directions_need_the_start_bus():
    """Two cables that enter one trench from its two ends induce with the other sign.

    The same two cables, once with the start bus where it is and once at the
    wrong end: the neighbour's potential turns around, not only its size.
    """
    def crossing(start: str) -> gi.Network:
        net = gi.create_network(name="crossing", frequencies=[50.0])
        for name, z in (("A", 0.2), ("B", 5.0), ("C", 5.0), ("D", 5.0)):
            add_station(net, name, complex(z))
        for name, a, b, position, first in (("faulted", "A", "B", 0.0, "A"), ("passing", "C", "D", 0.2, start)):
            gi.create_branch(name=name, type=TYPES[CABLES[1]], from_bus=a, to_bus=b, length=2.0, network=net,
                             trench="t", trench_position_m=position, trench_start_bus=first)
        gi.create_source(name="Q", bus="A", values={50.0: 1000.0}, network=net)
        gi.create_fault(name="F1", bus="B", network=net)
        return net

    for start in "CD":
        assert_reference(crossing(start))
    same, opposite = potentials(crossing("C")), potentials(crossing("D"))
    assert abs(same["C"]) > 40
    assert same["C"] == pytest.approx(-same["D"], rel=1e-12)     # two equal electrodes share the voltage
    assert opposite["C"] == pytest.approx(-same["C"], rel=1e-12)
    assert opposite["B"] == pytest.approx(same["B"], rel=1e-12)


def test_a_group_without_electrode_reacts_and_floats():
    """A loop of two cables without any electrode next to the faulted cable.

    The circulating current in the loop is defined and changes the earthing
    impedance; the potential of the loop is that of its own Thevenin source.
    """
    def loop(trench: bool) -> gi.Network:
        net = gi.create_network(name="loop", frequencies=[50.0])
        for name, z in (("A", None), ("B", None), ("F", 2 + 0.1j), ("G", 5 + 0j)):
            add_station(net, name, z)
        place = {"trench": "t"} if trench else {}
        gi.create_branch(name="line", type=TYPES[OVERHEAD], from_bus="A", to_bus="F", length=3.0, network=net)
        for k in (1, 2):
            gi.create_branch(name=f"loop {k}", type=TYPES[CABLES[k]], from_bus="A", to_bus="B", length=2.0,
                             network=net, trench_position_m=0.2 * k, trench_start_bus="A", **place)
        gi.create_branch(name="cable", type=TYPES[CABLES[1]], from_bus="F", to_bus="G", length=2.5, network=net,
                         trench_position_m=0.0, trench_start_bus="F", **place)
        gi.create_voltage_source(name="Q", bus="A", network=net, voltage={50.0: 11547.0},
                                 source_impedance={50.0: 0.5 + 5j})
        gi.create_source(name="Q2", bus="G", values={50.0: 1000.0}, network=net)
        gi.create_fault(name="F1", bus="F", network=net)
        return net

    with_loop, alone = loop(True), loop(False)
    assert_reference(with_loop)
    z_e = [complex(physics.solve(net).reduction_factor.z_earthing[50.0]) for net in (with_loop, alone)]
    assert abs(z_e[0] / z_e[1] - 1) > 1e-4


def test_the_paths_mode_injects_the_same_coupling():
    """Without a mesh the deprecated path mode gives the phase currents of the solve, and so the same result."""
    net = feeders(4, frequencies=(50.0, 250.0))
    solved = {f: potentials(net, f) for f in net.frequencies}
    result = physics.solve(net, phase_current_mode="paths")
    for f in net.frequencies:
        expected = ref.solve_oneway(ref.reference_network(net, f, "F1"))["u"]
        found = {bus.name: -complex(bus.uepr_freq[f]) for bus in result.buses}
        assert ref.max_relative_deviation(found, expected) <= TOLERANCE
        assert ref.max_relative_deviation(found, solved[f]) <= 1e-12


def test_the_nodal_matrix_stays_symmetric():
    """Reciprocity: what 1 A at one station lifts another by is the same the other way round."""
    for seed in range(10):
        net = street(seed)
        physics.solve(net)
        for matrix in net.electrical_network.Y_sparse.values():
            assert abs(matrix - matrix.T).max() <= 1e-15 * abs(matrix).max()


# ---------------------------------------------------------------------------
# what is built on the solver
# ---------------------------------------------------------------------------


def _current_streets(count: int):
    """The first random networks without a voltage source, whose cuts and loops need no convention."""
    found = (street(seed, (50.0, 250.0)) for seed in range(200))
    nets = [net for net in (next(found) for _ in range(4 * count))
            if all(source.source_type == "current" for source in net.sources.values())]
    return nets[:count]


def test_cuts_split_the_earthing_impedance_with_the_trench():
    """The sides seen from the fault against the currents of the reference solver, solved and not solved before."""
    compared = 0
    for net in _current_streets(12):
        fault = net.faults["F1"].bus
        around = [b.name for b in net.branches.values()
                  if fault in (b.from_bus, b.to_bus) and b.type.grounding_conductor]
        cuts = [gi.Cut(name=name, branches=[name]) for name in around]
        if not cuts:
            continue
        before = gi.analyze_cuts(net, fault="F1", cuts=cuts)
        physics.solve(net)
        after = gi.analyze_cuts(net, fault="F1", cuts=cuts)
        for f in net.frequencies:
            model = ref.reference_network(net, f, "F1")
            matrix, rhs, buses = ref.driving_point_system(model, fault)
            x = np.linalg.solve(matrix, rhs)
            shields = ref._shield_branches(model, {bus: k for k, bus in enumerate(buses)})
            for name in around:
                current = x[len(buses) + shields.index(name)] * (1 if net.branches[name].from_bus == fault else -1)
                expected = x[buses.index(fault)] / current
                for found in (before, after):
                    assert complex(found.z_side[name][f]) == pytest.approx(expected, rel=TOLERANCE)
                    assert found.identity_residual[f] <= 1e-12
                compared += 1
            assert after.kcl_residual[f] <= 1e-12
    assert compared >= 20


def test_the_response_of_a_station_with_the_trench():
    """Another electrode at every station, a formula of one solve against the reference solver.

    Potentials, fault current and Z_E of trees and rings, fed by current and
    by voltage sources: the phase currents that follow the electrode couple
    into the other cables of the trench as well.
    """
    compared, with_voltage_source = 0, 0
    for seed in range(12):
        net = street(seed, (50.0, 250.0))
        physics.solve(net)
        fault = net.faults["F1"].bus
        model = ref.reference_network(net, 250.0, "F1")
        for bus in net.buses:
            response = gi.bus_response(net, fault="F1", bus=bus)
            for electrode in (0.2, 3.0 - 1j, 50.0):
                changed = copy.deepcopy(model)
                changed["buses"][bus]["z"] = complex(electrode)
                expected = ref.solve_package(changed)
                potentials = ref.to_package_frame(expected)["u"]
                assert ref.max_relative_deviation(response.voltages(electrode, 250.0), potentials) <= TOLERANCE
                assert response.fault_current(electrode, 250.0) == pytest.approx(-expected["I_F"], rel=TOLERANCE)
                z_earthing = ref.driving_point_impedance(changed, fault)
                assert complex(response.fault_driving_point(electrode, 250.0)) == pytest.approx(z_earthing, rel=TOLERANCE)
                compared += 1
        with_voltage_source += any(s.source_type != "current" for s in net.sources.values())
    assert compared >= 150 and 4 <= with_voltage_source <= 8


def test_the_source_locations_add_up_with_the_trench():
    """An isolated network: the charging currents of all cables end at the stations, each with its own factor.

    The factor of a station is the reduction factor of a network with a single
    source there, and the contributions of all stations add up to the earth
    current of the fault.
    """
    net = feeders(2)
    net.remove_source("Q")
    gi.create_isolated_neutral(name="N", bus="SUB", voltage_level=20.0, network=net)
    solved = physics.solve(net).reduction_factor
    table = {row["bus_name"]: row for row in gi.earth_current_contributions(net, "F1").iter_rows(named=True)}
    total = sum(cmath.rect(row["I_E_A"], math.radians(row["I_E_degree"])) for row in table.values())
    assert abs(total) == pytest.approx(abs(complex(solved.i_earth[50.0])), rel=1e-10)
    for bus in ("SUB", "F1.1", "F2.1"):
        single = feeders(2)
        single.remove_source("Q")
        gi.create_source(name="Q", bus=bus, values={50.0: 1.0}, network=single)
        assert table[bus]["r_S"] == pytest.approx(physics.solve(single).reduction_factor.value[50.0], rel=1e-10)


def test_the_rho_search_re_solves_with_the_trench(monkeypatch):
    """The study session keeps what the trench adds: the same dictionary as with a full solve per trial."""
    kwargs = {"c_bounds": (0.05, 20.0), "tol_rel": 1e-4}
    net = feeders(4)
    for bus in net.buses.values():
        if bus.name != "SUB":
            bus.type = bus.type.model_copy(update={"impedance_formula": "rho/20"})
    limit = 1.3 * abs(potentials(net)["F1.3"])
    selected = [name for name in net.buses if name != "SUB"]
    found = gi.find_max_rho_scaling(net, "F1", selected, limit, **kwargs)
    monkeypatch.setattr(_session, "_ENABLED", False)
    assert found == gi.find_max_rho_scaling(net, "F1", selected, limit, **kwargs)
    assert found["status"] == "converged" and found["c_max"] > 1
    without = feeders(4, trench=False)
    for bus in without.buses.values():
        if bus.name != "SUB":
            bus.type = bus.type.model_copy(update={"impedance_formula": "rho/20"})
    # the coupling lifts the potential, so the soil may be less resistive than without it
    assert found["c_max"] < gi.find_max_rho_scaling(without, "F1", selected, limit, **kwargs)["c_max"]


def test_an_outage_takes_the_cable_out_of_the_trench():
    """A disconnected neighbour couples no longer: the scenario equals the network without the cable."""
    base, without = feeders(3), feeders(3)
    without.remove_branch("K2.1")
    study = gi.run_outage_study(feeders(3), fault="F1", scenarios=[gi.Outage(name="K2.1", disabled_branches=["K2.1"])])
    for label, net in (("base", base), ("K2.1", without)):
        physics.solve(net)
        assert study.bus_results[label].equals(net.res_buses("F1"))
    assert not study.bus_results["base"].equals(study.bus_results["K2.1"])


def test_a_transient_study_says_that_it_leaves_the_coupling_out():
    """The potential of the transient is that without a trench, and a warning names the cables."""
    resistive = gi.BranchType(name="resistive", grounding_conductor=True, self_impedance_formula="0.5*l",
                              mutual_impedance_formula="0*l")       # nothing else for the solver to remark on
    solved = {}
    for trench in (True, False):
        net = feeders(2, trench=trench, stations=1)
        for name in net.branches:
            net.branches[name].type = resistive
        study = gi.TransientStudy(net, "F1")
        study.set_source_waveform("Q", waveforms.step(amplitude=100.0))
        study.set_observation(buses=["F1.1"])
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            solved[trench] = study.solve(t_end=0.02, dt=1e-3).epr_t["F1.1"]
        found = [w.message for w in caught if getattr(w.message, "code", None) == "TRANSIENT_WITHOUT_TRENCH"]
        assert len(found) == trench
        if trench:
            assert found[0].elements == (("branch", "K1.1"), ("branch", "K2.1"))
            assert isinstance(found[0], gi.ModelAssumptionWarning) and "'main street'" in str(found[0])
    assert max(map(abs, solved[True])) > 50.0 and solved[True] == solved[False]


# ---------------------------------------------------------------------------
# what the input says, accepts and refuses
# ---------------------------------------------------------------------------


def test_the_table_of_the_coupled_pairs():
    net = feeders(3, km=2.0, spacing=0.2, frequencies=(0.0, 50.0))
    net.update_branch("K2.1", trench_start_km=0.5, trench_length_km=1.0)
    net.update_branch("K3.1", from_bus="F3.1", to_bus="SUB")
    table = gi.trench_couplings(net)
    assert table.schema == gi.TRENCH_COUPLINGS_SCHEMA
    at_50 = table.filter(table["frequency_Hz"] == 50.0)
    assert at_50.select("trench", "branch_a", "branch_b", "distance_m", "common_length_km", "same_direction").rows() == [
        ("main street", "K1.1", "K2.1", 0.2, 1.0, True),
        ("main street", "K1.1", "K3.1", 0.4, 2.0, False),
        ("main street", "K2.1", "K3.1", 0.2, 1.0, False),
    ]
    for row in at_50.iter_rows(named=True):
        expected = row["common_length_km"] * carson(row["distance_m"], 100.0, 50.0)
        found = cmath.rect(row["Z_M_Ohm"], math.radians(row["Z_M_degree"]))
        assert found == pytest.approx(expected, rel=1e-12)
    assert table.filter(table["frequency_Hz"] == 0.0)["Z_M_Ohm"].to_list() == [0.0, 0.0, 0.0]
    net.update_branch("K2.1", active=False)
    assert gi.trench_couplings(net).height == 2
    assert gi.trench_couplings(feeders(3, trench=False)).equals(table.clear())


def test_two_soils_count_with_their_geometric_mean():
    net, mean = feeders(2), feeders(2)
    net.update_branch("K1.1", specific_earth_resistance=50.0)
    net.update_branch("K2.1", specific_earth_resistance=200.0)
    columns = ("Z_M_Ohm", "Z_M_degree")
    for name in columns:
        assert gi.trench_couplings(net)[name].to_list() == pytest.approx(gi.trench_couplings(mean)[name].to_list())


#: What is wrong with the trench of three feeders: the values that make it so, and what the message says.
REFUSED = {
    "no position": (
        {"K2.1": {"trench_position_m": None}},
        "Branch 'K2.1' lies in trench 'main street' with 'K1.1', 'K3.1', but has no trench_position_m."),
    "one place for two": (
        {"K2.1": {"trench_position_m": 0.0}},
        "Branches 'K1.1' and 'K2.1' lie at the same position (0 m) of trench 'main street' over 2 km."),
    "longer than the cable": (
        {"K2.1": {"trench_length_km": 5.0}},
        "Branch 'K2.1' is 2 km long and cannot lie in trench 'main street' over trench_length_km = 5 km."),
    "the end of another cable": (
        {"K2.1": {"trench_start_bus": "F1.1"}},
        "Branch 'K2.1' joins 'SUB' and 'F2.1'; its trench_start_bus 'F1.1' is neither of them."),
    "no bus in common": (
        {"K2.2": {"trench": "main street", "trench_position_m": 0.7}},
        "The branches of trench 'main street' have no bus in common, so the direction in which 'K1.1', 'K2.1', "
        "'K2.2', 'K3.1' run through it is not known. Set trench_start_bus"),
    "axes closer than the screens allow": (
        {"K2.1": {"trench_position_m": 0.001}},
        "Trench 'main street': at 50 Hz the mutual reactance of branches 'K1.1' and 'K2.1' is "),
}


@pytest.mark.parametrize("case", REFUSED)
def test_a_contradiction_is_refused_by_name_and_reported_by_the_check(case):
    """The solve, the table and the check say the same sentence; the check does not raise."""
    values, message = REFUSED[case]
    net = feeders(3)
    for name, fields in values.items():
        net.update_branch(name, **fields)
    with pytest.raises(ValueError) as refused:
        physics.solve(net)
    assert str(refused.value).startswith(message)
    if "Trench" not in message[:6]:                      # the table shows the geometry, not the shields
        with pytest.raises(ValueError, match=re.escape(message)):
            gi.trench_couplings(net)
    finding, = [d for d in gi.check_network(net) if d.code == "TRENCH_INVALID"]
    assert (finding.severity, finding.message) == ("error", str(refused.value))
    assert ("branch", "K2.1") in finding.elements


def test_the_check_reports_every_trench_and_a_branch_on_its_own():
    net = feeders(3)
    assert not [d for d in gi.check_network(net) if d.code.startswith("TRENCH")]
    net.update_branch("K3.1", trench="mian street")                          # a typing error
    lonely, = [d for d in gi.check_network(net) if d.code.startswith("TRENCH")]
    assert (lonely.code, lonely.severity, lonely.elements) == (
        "TRENCH_WITHOUT_NEIGHBOUR", "warning", [("branch", "K3.1")])
    net.update_branch("K3.1", trench="side street")
    net.update_branch("K3.2", trench="side street", trench_start_km=1.0)     # no position either
    net.update_branch("K2.1", trench_position_m=None)
    assert [d.code for d in gi.check_network(net) if d.severity == "error"] == ["TRENCH_INVALID"] * 2


def test_a_neighbour_that_is_switched_off_is_no_finding():
    net = feeders(2)
    net.update_branch("K2.1", active=False)
    assert not [d for d in gi.check_network(net) if d.code.startswith("TRENCH")]


@pytest.mark.parametrize(("field", "value"), [
    ("trench_position_m", math.nan), ("trench_position_m", math.inf), ("trench_start_km", -0.1),
    ("trench_start_km", math.nan), ("trench_length_km", 0.0), ("trench_length_km", -1.0),
])
def test_a_value_that_is_no_place_is_refused_where_it_is_set(field, value):
    net = feeders(2)
    with pytest.raises(ValueError, match=f"Branch.{field} must be a finite"):
        net.update_branch("K2.1", **{field: value})


def test_an_empty_name_is_no_trench():
    net = feeders(2)
    net.update_branch("K2.1", trench="  ", trench_start_bus="")
    assert (net.branches["K2.1"].trench, net.branches["K2.1"].trench_start_bus) == (None, None)
    net.update_branch("K2.1", trench=" main street ")
    assert gi.trench_couplings(net).height == 1


# ---------------------------------------------------------------------------
# what the model keeps
# ---------------------------------------------------------------------------

#: A place in the trench with every field set.
PLACE = {"trench": "main street", "trench_position_m": 0.3, "trench_start_bus": "SUB", "trench_start_km": 0.25,
         "trench_length_km": 1.5}


def placed() -> gi.Network:
    """Two feeders, the second one with every field set."""
    net = feeders(2)
    net.update_branch("K2.1", **PLACE)
    return net


@pytest.mark.parametrize("field", PLACE)
def test_a_stored_result_is_stale_once_a_value_changes(field):
    net = feeders(2)
    physics.solve(net)
    assert net.stale_results() == []
    net.update_branch("K2.1", **{field: PLACE[field] if field != "trench" else "side street"})
    assert net.stale_results() == ["F1"]


def test_the_values_have_no_effect_without_a_name():
    net = feeders(2, trench=False)
    physics.solve(net)
    net.update_branch("K2.1", **{**PLACE, "trench": None})
    assert net.stale_results() == [] and gi.trench_couplings(net).is_empty()


def _through_json(net: gi.Network, folder) -> gi.Network:
    gi.save_network_to_json(net, folder / "net.json")
    return gi.load_network_from_json(folder / "net.json")


def _through_csv(net: gi.Network, folder) -> gi.Network:
    for name, frame in net.to_tables().items():
        frame.write_csv(folder / f"{name}.csv")
    return gi.network_from_tables(folder)


def _through_database(net: gi.Network, folder) -> gi.Network:
    gi.start_dbsession(str(folder / "net.db"))
    try:
        gi.save_network_to_db(net)
        return gi.load_network_from_db(net.name)
    finally:
        gi.close_dbsession()


@pytest.mark.parametrize("way", [_through_json, _through_csv, _through_database])
def test_the_place_in_the_trench_is_stored(way, tmp_path):
    net = placed()
    restored = way(net, tmp_path)
    for name, branch in net.branches.items():
        assert {f: getattr(restored.branches[name], f) for f in PLACE} == {f: getattr(branch, f) for f in PLACE}
    assert potentials(restored) == potentials(net)


def test_a_database_of_the_previous_release_gets_the_columns(tmp_path):
    path = str(tmp_path / "old.db")
    gi.start_dbsession(path)
    gi.save_network_to_db(feeders(2, trench=False))
    gi.close_dbsession()
    with contextlib.closing(sqlite3.connect(path)) as connection:
        for column in PLACE:
            connection.execute(f"ALTER TABLE branches DROP COLUMN {column}")
        connection.commit()
    report = migrate_database(path)
    assert report.kind == "add_columns" and sorted(report.added_columns["branches"]) == sorted(PLACE)
    gi.start_dbsession(path)
    try:
        net = gi.load_network_from_db("2 feeders")
        assert net.branches["K2.1"].trench is None
        net.update_branch("K2.1", **PLACE)
        gi.save_network_to_db(net, overwrite=True)
        assert gi.load_network_from_db("2 feeders").branches["K2.1"].trench_position_m == 0.3
    finally:
        gi.close_dbsession()


def test_the_beginning_of_the_trench_moves_with_the_end_of_the_cable():
    net = placed()
    net.update_branch("K2.1", from_bus="F1.1")                      # the end at the beginning moves
    assert net.branches["K2.1"].trench_start_bus == "F1.1"
    net.update_branch("K2.1", to_bus="F2.2")                        # the other one does not matter
    assert net.branches["K2.1"].trench_start_bus == "F1.1"
    net.update_branch("K2.1", from_bus="F2.2", to_bus="F1.1")       # turned around: the place is the same
    assert net.branches["K2.1"].trench_start_bus == "F1.1"
    net.update_branch("K2.1", to_bus="SUB", trench_start_bus="F2.2")  # said otherwise
    assert net.branches["K2.1"].trench_start_bus == "F2.2"


def test_the_session_edits_renames_undoes_and_copies():
    """Commands of the service layer: a place is set and undone, follows a renamed bus, and is not copied."""
    session = api.ProjectSession(feeders(2, trench=False))
    session.apply(api.UpdateBranch(name="K1.1", fields={"trench": "main street", "trench_position_m": 0.0}))
    before = session.network.model_dump_json()
    session.apply(api.UpdateBranch(name="K2.1", fields=dict(PLACE)))
    after = potentials(session.network.model_copy(deep=True))
    session.undo()
    assert session.network.model_dump_json() == before
    session.redo()
    session.apply(api.RenameBus(name="SUB", new_name="substation"))
    assert session.network.branches["K2.1"].trench_start_bus == "substation"
    renamed = potentials(session.network.model_copy(deep=True))
    assert renamed == {("substation" if bus == "SUB" else bus): value for bus, value in after.items()}
    (_, copied), = session.duplicate_elements([("branch", "K2.1")])
    assert {getattr(session.network.branches[copied], field) for field in PLACE} == {None}
    add = api.AddBranch(name="K3", type=CABLES[1], from_bus="substation", to_bus="F2.3", length=3.0,
                        trench="main street", trench_position_m=0.6)
    session.apply(add)
    assert set(gi.trench_couplings(session.network)["branch_b"]) == {"K2.1", "K3"}


def test_the_bus_type_of_a_station_may_change_without_touching_the_trench():
    """Two branches of one trench with stored results: an electrode is no part of the coupling."""
    net = feeders(2)
    before = gi.trench_couplings(net)
    net.buses["F2.1"].type = net.buses["F2.1"].type.model_copy(update={"impedance_formula": "50"})
    assert gi.trench_couplings(net).equals(before)
    assert_reference(net)
