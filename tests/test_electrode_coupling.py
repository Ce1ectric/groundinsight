# tests/test_electrode_coupling.py
"""
Electrodes that influence each other through the soil (``ElectrodeCoupling``).

The solver is checked by hand on a station with a house beside it, on random
networks against the reference solver -- which reads the couplings and writes
the law of every electrode down itself, see ``_reference_mna.soil_mutuals`` --
and by what has to hold whatever the numbers are: the soil is no line, an
electrode out of service does nothing, and where the influence vanishes the
result is that without it. The two transient solvers follow such networks in
``test_transient_phase_currents.py``.

The analyses built on the solver are checked against the same reference or
against a complete solve. What the input accepts, refuses and stores follows,
and groundfield, which calculates the matrix, closes the file.
"""

from __future__ import annotations

import contextlib
import math
import re
import sqlite3
import warnings
from dataclasses import replace
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import polars as pl
import pytest

import groundinsight as gi
from groundinsight.analysis import _session
from groundinsight.database.migration import migrate_database
from groundinsight.integrations import groundfield as feld
from tests import _random_networks
from tests import _reference_mna as ref
from tests._transient_cases import CASES, build, damped_current, solve
from tests._warning_policy import acknowledge

#: Largest relative deviation from the reference solver; the largest found is 2e-9.
TOLERANCE = 1e-7

#: Resistance matrix in Ohm of a mesh electrode of 50 m x 100 m and of four
#: ring electrodes, 300 m from one to the next, in 100 Ohm*m down to 2 m and
#: 500 Ohm*m below. ``test_the_matrix_of_the_feeder_is_that_of_groundfield``
#: calculates it.
FIELD = (
    (2.398655, 0.264214, 0.132499, 0.088381, 0.066298),
    (0.264214, 17.219087, 0.264910, 0.132563, 0.088391),
    (0.132499, 0.264910, 17.219352, 0.264973, 0.132590),
    (0.088381, 0.132563, 0.264973, 17.219366, 0.264979),
    (0.066298, 0.088391, 0.132590, 0.264979, 17.219369),
)
STATIONS = ("UW", "S1", "S2", "S3", "S4")

#: Random networks; the ones left out have no two electrodes in one soil or
#: no fault location with a solution, with the coupling as without it.
SEEDS = [seed for seed in range(48) if seed not in (6, 7, 15, 16, 20, 21, 26, 27, 28, 29, 32, 36, 38, 45)]


# ---------------------------------------------------------------------------
# networks
# ---------------------------------------------------------------------------


def electrode(formula: object, **fields) -> gi.BusType:
    """A bus type with this earthing impedance."""
    return gi.BusType(name=f"electrode {formula}", system_type="station", voltage_level=20.0,
                      impedance_formula=str(formula), **fields)


def conductor(shield: object, name: str) -> gi.BranchType:
    """A line whose shield has this impedance in Ohm and no coupling to the phase; ``None``: no earth wire."""
    return gi.BranchType(name=name, grounding_conductor=shield is not None, self_impedance_formula=str(shield or 1.0),
                         mutual_impedance_formula="0", phase_impedance_formula="0.1")


def station_and_house(own: Tuple[object, object] = (8.0, 4.5), mutual: float = 0.64, pen: Optional[float] = None,
                      frequencies: Sequence[float] = (50.0,)) -> gi.Network:
    """
    A station ``S`` that a line without earth wire feeds, and a house ``H`` 25 m beside it.

    1000 A flow to a fault in the station. ``pen`` is the resistance of a PEN
    conductor between the two, ``None`` for none.
    """
    net = gi.create_network(name="station and house", frequencies=list(frequencies))
    for name, resistance in (("Q", 1.0), ("S", own[0]), ("H", own[1])):
        gi.create_bus(name=name, type=electrode(resistance), network=net)
    gi.create_branch(name="line", type=conductor(None, "overhead line"), from_bus="Q", to_bus="S", length=20.0,
                     network=net)
    if pen is not None:
        gi.create_branch(name="PEN", type=conductor(pen, "PEN"), from_bus="S", to_bus="H", length=0.025, network=net)
    gi.create_source(name="Q", bus="Q", values=dict.fromkeys(net.frequencies, 1000.0), network=net)
    gi.create_fault(name="F1", bus="S", network=net)
    if mutual:
        matrix = [[abs(complex(net.buses[b].impedance[max(frequencies)])) for b in "SH"][i] if i == j else mutual
                  for i in range(2) for j in range(2)]
        gi.create_electrode_coupling(name="soil", buses=["S", "H"], resistance_Ohm=[matrix[:2], matrix[2:]], network=net)
    return net


def feeder(matrix: Optional[Sequence[Sequence[float]]] = FIELD) -> gi.Network:
    """
    A substation and four stations 300 m apart on a cable, a fault at each of them.

    Parameters
    ----------
    matrix : sequence of sequence of float, optional
        Resistance matrix of the electrodes; ``None`` leaves the coupling out.
    """
    net = gi.create_network(name="feeder", frequencies=[50.0])
    cable = gi.standard_branch_types()["NA2XS(F)2Y 1x150RM/25 12/20 kV"]
    for name, row in zip(STATIONS, FIELD, strict=True):
        # rho = 500 Ohm*m gives the resistance of the field calculation
        gi.create_bus(name=name, type=electrode(f"rho*{row[STATIONS.index(name)] / 500.0!r}"), network=net,
                      specific_earth_resistance=500.0)
    for start, end in zip(STATIONS[:-1], STATIONS[1:], strict=True):
        gi.create_branch(name=f"{start}-{end}", type=cable, from_bus=start, to_bus=end, length=0.3, network=net,
                         specific_earth_resistance=500.0)
    gi.create_source(name="Q", bus="UW", values={50.0: 1000.0}, network=net)
    for name in STATIONS[1:]:
        gi.create_fault(name=f"at {name}", bus=name, network=net)
    gi.create_fault(name="F1", bus="S3", network=net)
    if matrix is not None:
        gi.create_electrode_coupling(name="soil", buses=STATIONS, resistance_Ohm=matrix, network=net)
    return net


def coupled_network(seed: int) -> gi.Network:
    """A random network with electrodes in the same soil."""
    net = _random_networks.network(seed).network
    _random_networks.couple_electrodes(net, seed)
    assert net.electrode_couplings
    return net


def in_service(net: gi.Network) -> List[str]:
    """Names of the buses in service."""
    return [name for name, bus in net.buses.items() if bus.active]


def potentials(net: gi.Network, fault: str = "F1") -> Dict[str, complex]:
    """Solve a fault and return the potential of every bus."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", gi.ModelAssumptionWarning)
        gi.run_fault(net, fault)
    return {bus.name: complex(bus.uepr_freq[50.0]) for bus in net.results[fault].buses}


def electrode_currents(net: gi.Network, fault: str = "F1") -> Dict[str, complex]:
    """What the electrodes of a solved fault lead into the soil."""
    return {bus.name: complex(bus.ia_freq[50.0]) for bus in net.results[fault].buses}


def earthing_impedance(net: gi.Network, fault: str = "F1") -> complex:
    """``Z_E`` of a solved fault."""
    return complex(net.results[fault].reduction_factor.z_earthing[50.0])


def assert_reference(net: gi.Network, fault: str = "F1") -> None:
    """Potentials, electrode and shield currents and ``Z_E`` of a solved fault are those of the reference solver."""
    result = net.results[fault]
    for f in net.frequencies:
        model = ref.reference_network(net, f, fault)
        expected = ref.solve_package(model)
        voltage = max(map(abs, expected["u"].values()))
        if voltage < 1e-6:
            continue
        current = max(1e-6 * voltage, *map(abs, expected["I_a"].values()), *map(abs, expected["I_s"].values()))
        found = {
            "u": max(abs(complex(bus.uepr_freq[f]) + expected["u"][bus.name]) for bus in result.buses) / voltage,
            "I_a": max(abs(complex(bus.ia_freq[f]) + expected["I_a"][bus.name]) for bus in result.buses) / current,
            "I_s": max((abs(complex(b.i_s_freq[f]) - expected["I_s"][b.name]) for b in result.branches
                        if b.name in expected["I_s"]), default=0.0) / current,
        }
        group = ref.earthing_group(model, model["fault_bus"])
        if any(ref.has_electrode(model, bus) for bus in group):
            z_earthing = ref.driving_point_impedance(model, model["fault_bus"])
            found["Z_E"] = abs(complex(result.reduction_factor.z_earthing[f]) / z_earthing - 1)
        assert max(found.values()) <= TOLERANCE, (net.name, fault, f, found)


# ---------------------------------------------------------------------------
# the solver
# ---------------------------------------------------------------------------


def test_a_house_without_a_line_stands_in_the_potential_of_the_station():
    """No current reaches the house, but one ampere into the station raises its electrode by 0.64 V."""
    net = station_and_house()
    u, i = potentials(net), electrode_currents(net)
    assert (abs(u["S"]), abs(u["H"])) == pytest.approx((8000.0, 640.0), rel=1e-12)
    assert abs(i["S"]) == pytest.approx(1000.0, rel=1e-12) and abs(i["H"]) <= 1e-9
    assert abs(earthing_impedance(net)) == pytest.approx(8.0, rel=1e-12)     # the house takes no part in it
    alone = potentials(station_and_house(mutual=0.0))
    assert abs(alone["S"]) == pytest.approx(8000.0, rel=1e-12) and alone["H"] == 0


@pytest.mark.parametrize("pen", [0.001, 0.05, 5.0])
def test_a_station_and_a_house_on_its_pen_by_hand(pen):
    r"""
    Two electrodes and a conductor between them, solved on paper.

    With ``u_S = R_S I_S + M I_H``, ``u_H = M I_S + R_H I_H``,
    ``u_S - u_H = z I_H`` and ``I_S + I_H = I``:
    ``I_H = I (R_S - M) / (R_S + R_H - 2 M + z)``.
    """
    net = station_and_house(pen=pen)
    u, i = potentials(net), electrode_currents(net)
    house = 1000.0 * (8.0 - 0.64) / (8.0 + 4.5 - 2 * 0.64 + pen)
    station = 1000.0 - house
    assert (abs(i["S"]), abs(i["H"])) == pytest.approx((station, house), rel=1e-12)
    assert abs(u["S"]) == pytest.approx(8.0 * station + 0.64 * house, rel=1e-12)
    assert abs(u["H"]) == pytest.approx(0.64 * station + 4.5 * house, rel=1e-12)
    assert abs(earthing_impedance(net)) == pytest.approx(abs(u["S"]) / 1000.0, rel=1e-12)


def test_the_limits_of_two_equal_electrodes():
    """Far apart they are two resistances side by side, in one place they are one electrode, and between only grow."""
    def z(mutual: float) -> float:
        net = station_and_house(own=(8.0, 8.0), mutual=mutual, pen=1e-6)
        potentials(net)
        return abs(earthing_impedance(net))

    assert z(0.0) == pytest.approx(4.0, rel=1e-6)
    assert z(1e-12) == pytest.approx(z(0.0), rel=1e-12)
    assert z(8.0 * (1 - 1e-6)) == pytest.approx(8.0, rel=1e-6)
    steps = [z(mutual) for mutual in (0.0, 0.01, 0.5, 2.0, 5.0, 7.9)]
    assert steps == sorted(steps) and steps[3] == pytest.approx((8.0 + 2.0) / 2, rel=1e-6)


def test_the_feeder_against_the_reference_solver():
    """The earthing impedance rises, most of it at the station in the middle, and the substation takes less."""
    without, net = feeder(None), feeder()
    for fault in net.faults:
        potentials(net, fault)
        assert_reference(net, fault)
        potentials(without, fault)
        assert abs(earthing_impedance(net, fault)) > abs(earthing_impedance(without, fault))


@pytest.mark.parametrize("seed", SEEDS)
def test_random_networks_match_the_reference_solver(seed):
    """Every fault location of a network, and the sweep over all of them in one call."""
    net = coupled_network(seed)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", gi.GroundinsightWarning)
        sweep = gi.run_fault_sweep(net)
        table = {(row["fault_bus"], row["frequency_Hz"]): row for row in sweep.to_polars().iter_rows(named=True)}
        for bus in sweep.buses:
            gi.create_fault(name=bus, bus=bus, network=net)
            gi.run_fault(net, bus)
            assert_reference(net, bus)
            single = net.res_fault(bus).filter(~pl.col("is_rms"))
            for row in single.iter_rows(named=True):
                at_once = table[bus, row["frequency_Hz"]]
                for column in ("EPR_fault_V", "Z_E_Ohm"):
                    if row[column] is None or not math.isfinite(row[column]):
                        assert at_once[column] is None or not math.isfinite(at_once[column])
                    else:
                        assert at_once[column] == pytest.approx(row[column], rel=1e-9, abs=1e-9)


def test_the_soil_is_no_line():
    """A cable is open: no fault current, whatever the soil ties together. ``Z_E`` is that of the other part."""
    net = feeder()
    net.update_branch("S1-S2", active=False)
    u = potentials(net)
    assert max(map(abs, u.values())) <= 1e-9
    assert abs(complex(net.results["F1"].reduction_factor.i_fault[50.0])) <= 1e-9
    assert_reference(net)
    # three of the electrodes at the fault bus, tied by two shields; UW and S1 float and take no part
    shield = 1 / complex(net.branches["S2-S3"].self_impedance[50.0])
    y = np.linalg.inv(np.array(FIELD)[2:, 2:]) + shield * np.array([[1, -1, 0], [-1, 2, -1], [0, -1, 1]])
    far = np.array(FIELD)[2:, :2]
    assert np.abs(far).max() < 0.3
    by_hand = np.linalg.solve(y, [0.0, 1.0, 0.0])[1]
    assert abs(earthing_impedance(net)) == pytest.approx(abs(by_hand), rel=2e-3)


@pytest.mark.parametrize("station", ["UW", "S1", "S2", "S4"])
def test_a_station_out_of_service_influences_nothing(station):
    """The network with the station switched off is the one in which neither it nor its row of the matrix exists."""
    def fed_from_both_sides() -> gi.Network:
        net = feeder()
        for name in ("UW", "S4"):
            if name != station:
                gi.create_source(name=f"at {name}", bus=name, values={50.0: 400.0 + 300.0j}, network=net)
        net.remove_source("Q")
        return net

    net = fed_from_both_sides()
    net.update_bus(station, active=False)
    without = fed_from_both_sides()
    without.add_electrode_coupling(without.electrode_couplings["soil"].without([station]), overwrite=True)
    for branch in [b.name for b in without.branches.values() if station in (b.from_bus, b.to_bus)]:
        without.remove_branch(branch)
    if f"at {station}" in without.faults:
        without.remove_fault(f"at {station}")
    without.remove_bus(station)
    u, expected = potentials(net), potentials(without)
    assert station not in u and u == pytest.approx(expected, rel=1e-12) and abs(u["S3"]) > 1.0
    assert earthing_impedance(net) == pytest.approx(earthing_impedance(without), rel=1e-12)
    assert_reference(net)


@pytest.mark.parametrize("seed", [7, 16, 21, 27, 36, 38, 45, *range(49, 59), *range(60, 69)])
def test_the_soil_never_decides_whether_a_fault_can_be_solved(seed):
    """A part of the network without an electrode floats or is refused as it does without the coupling."""
    outcome = {}
    for coupled in (True, False):
        net = coupled_network(seed) if coupled else _random_networks.network(seed).network
        for bus in in_service(net):
            gi.create_fault(name=bus, bus=bus, network=net)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", gi.GroundinsightWarning)
                try:
                    gi.run_fault(net, bus)
                    said = [z is None or not np.isfinite(complex(z))
                            for z in net.results[bus].reduction_factor.z_earthing.values()]
                except ValueError as refused:
                    said = re.sub(r"[-+0-9.e]+", "#", str(refused))
            outcome.setdefault(bus, []).append(said)
    assert all(one == other for one, other in outcome.values())


@pytest.mark.parametrize("seed", SEEDS[:8])
def test_without_mutual_resistances_nothing_changes(seed):
    """A matrix with nothing beside its diagonal gives the network without a coupling."""
    net, without = _random_networks.network(seed).network, _random_networks.network(seed).network
    size = len(net.buses)
    gi.create_electrode_coupling(name="soil", buses=list(net.buses), resistance_Ohm=np.eye(size), network=net)
    bus = in_service(net)[0]
    values = []
    for one in (net, without):
        gi.create_fault(name="F1", bus=bus, network=one)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", gi.GroundinsightWarning)
            gi.run_fault(one, "F1")
        values.append(one.res_buses("F1").select(pl.col("EPR_V", "I_bus_A")).to_numpy())
    assert values[0] == pytest.approx(values[1], rel=1e-9, abs=1e-9)


def test_a_bus_without_an_electrode_influences_nothing():
    """The PEN of the house ends at an open earth electrode: its place in the matrix does not count."""
    net = station_and_house(own=(8.0, "nan"), mutual=0.0, pen=0.05)
    gi.create_electrode_coupling(name="soil", buses=["S", "H"], resistance_Ohm=[[8.0, 0.64], [0.64, 4.5]], network=net)
    u = potentials(net)
    assert [abs(u["S"]), abs(u["H"])] == pytest.approx([8000.0, 8000.0], rel=1e-12)


def test_an_interrupted_shield_still_leaves_the_soil():
    """An overhead line without earth wire between two stations: only the soil carries the potential across."""
    net = feeder()
    net.update_branch("S3-S4", type=conductor(None, "overhead line"))
    u, i = potentials(net), electrode_currents(net)
    expected = sum(FIELD[4][k] * i[name] for k, name in enumerate(STATIONS[:-1]))
    assert u["S4"] == pytest.approx(expected, rel=1e-9) and abs(i["S4"]) <= 1e-9 and abs(u["S4"]) > 1.0
    assert_reference(net)


def test_the_matrix_follows_the_specific_earth_resistance():
    """Twice the resistivity at both ends doubles a mutual resistance; at one end it is the root of two."""
    coupling = feeder().electrode_couplings["soil"]
    everywhere = coupling.mutual_resistances([1000.0] * 5)
    at_one = coupling.mutual_resistances([1000.0] + [500.0] * 4)
    assert everywhere[0, 1] == pytest.approx(2 * FIELD[0][1], rel=1e-12)
    assert at_one[0, 1] == at_one[1, 0] == pytest.approx(math.sqrt(2) * FIELD[0][1], rel=1e-12)
    assert at_one[1, 2] == FIELD[1][2] and np.all(np.diag(everywhere) == 0)
    net = feeder()
    for name in STATIONS:
        net.update_bus(name, specific_earth_resistance=1000.0)
    potentials(net)
    assert_reference(net)


def test_the_paths_mode_injects_the_same_currents():
    """``phase_current_mode="paths"`` changes the injection, not the electrodes."""
    net = feeder()
    values = {}
    for mode in ("auto", "paths"):
        gi.run_fault(net, "F1", phase_current_mode=mode)
        values[mode] = net.res_buses("F1").select(pl.col("EPR_V", "I_bus_A")).to_numpy()
    assert values["paths"] == pytest.approx(values["auto"], rel=1e-9)


# ---------------------------------------------------------------------------
# the analyses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS[:20])
def test_cuts_split_the_earthing_impedance(seed):
    """The sides and the electrode in parallel give ``Z_E``; that of the electrode is its potential over its current."""
    net = coupled_network(seed)
    compared = 0
    for bus in in_service(net):
        around = [b.name for b in net.branches.values()
                  if b.active and b.type.grounding_conductor and bus in (b.from_bus, b.to_bus)
                  and net.buses[b.from_bus].active and net.buses[b.to_bus].active]
        if not around:
            continue
        gi.create_fault(name=bus, bus=bus, network=net)
        cut = gi.analyze_cuts(net, fault=bus, cuts=[gi.Cut(name="one", branches=around[:1])], include_currents=False)
        for f in net.frequencies:
            if not np.isfinite(cut.z_driving_point[f]):
                continue
            model = ref.reference_network(net, f, bus)
            assert cut.z_driving_point[f] == pytest.approx(ref.driving_point_impedance(model, bus), rel=TOLERANCE)
            assert cut.identity_residual[f] <= 1e-10
            compared += 1
    assert compared


def test_the_electrode_of_a_cut_is_what_its_neighbours_leave_of_it():
    """By hand: ``u_S / I_S`` of the station with a house beside it, not the 8 Ohm of the station alone."""
    net = station_and_house(pen=0.05)
    cut = gi.analyze_cuts(net, fault="F1", cuts=[gi.Cut(name="PEN", branches=["PEN"])], include_currents=False)
    u, i = potentials(net), electrode_currents(net)
    assert cut.z_local[50.0] == pytest.approx(u["S"] / i["S"], rel=1e-12)
    assert abs(cut.z_local[50.0]) > 8.5


def test_the_response_of_a_station_beside_the_coupled_ones():
    """Another electrode at a bus outside of the couplings, one formula against the reference solver."""
    compared = 0
    for seed in SEEDS:
        net = coupled_network(seed)
        coupled = {bus for coupling in net.electrode_couplings.values() for bus in coupling.buses}
        fault, *_ = in_service(net)
        gi.create_fault(name="F1", bus=fault, network=net)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", gi.GroundinsightWarning)
            gi.run_fault(net, "F1")
            for bus in set(in_service(net)) - coupled:
                f = net.frequencies[-1]
                changed = ref.reference_network(net, f, "F1")
                others = set(ref.earthing_group(changed, bus)) - {bus}
                if not any(ref.has_electrode(changed, other) for other in others):
                    continue
                response = gi.bus_response(net, fault="F1", bus=bus)
                changed["buses"][bus]["z"] = 3.0 - 1.0j
                expected = ref.to_package_frame(ref.solve_package(changed))["u"]
                assert ref.max_relative_deviation(response.voltages(3.0 - 1.0j, f), expected) <= TOLERANCE, (seed, bus)
                compared += 1
    assert compared >= 10


def test_the_response_of_a_coupled_station_is_refused():
    net = feeder()
    potentials(net)
    with pytest.raises(ValueError, match="belongs to the electrode coupling 'soil'.*run_fault again"):
        gi.bus_response(net, fault="F1")
    net.update_bus("S4", active=False)
    net.add_electrode_coupling(net.electrode_couplings["soil"].without(["UW", "S1", "S2"]), overwrite=True)
    potentials(net)
    assert gi.bus_response(net, fault="F1", bus="S3") is not None      # its only neighbour is out of service


def test_the_rho_search_scales_the_coupling(monkeypatch):
    """The specific earth resistance found is the one whose complete solution meets the limit."""
    kwargs = {"c_bounds": (0.01, 20.0), "tol_rel": 1e-6}
    net = feeder()
    limit = 0.8 * abs(potentials(net)["S3"])
    found = gi.find_max_rho_scaling(net, "F1", list(STATIONS), limit, **kwargs)
    monkeypatch.setattr(_session, "_ENABLED", False)
    assert found == gi.find_max_rho_scaling(net, "F1", list(STATIONS), limit, **kwargs)
    assert found["status"] == "converged" and found["c_max"] < 0.5
    scaled = feeder()
    for name in STATIONS:
        scaled.update_bus(name, specific_earth_resistance=500.0 * found["c_max"])
    assert max(map(abs, potentials(scaled).values())) == pytest.approx(limit, rel=1e-5)
    # the influence lifts the potential, so the soil has to be better than without it
    assert found["c_max"] < gi.find_max_rho_scaling(feeder(None), "F1", list(STATIONS), limit, **kwargs)["c_max"]


def test_the_search_for_another_electrode_is_refused():
    """It replaces the electrodes, and the coupling was calculated with the ones that are there."""
    net, k = feeder(), (0.05, 0.0, 0.0, 0.0, 0.0)
    for search in (lambda: gi.find_max_rho_f_scaling(net, ["S3"], 100.0, k),
                   lambda: gi.evaluate_max_epr_under_k(net, ["S2", "S3"], k)):
        with pytest.raises(ValueError, match="influence each other through the soil .electrode coupling 'soil'"):
            search()
    gi.create_bus(name="far", type=electrode(5.0), network=net)
    gi.create_branch(name="to far", type=conductor(0.5, "long line"), from_bus="S4", to_bus="far", length=5.0,
                     network=net)
    assert gi.evaluate_max_epr_under_k(net, ["far"], k)


def test_the_outage_study_takes_the_station_out_of_the_soil():
    """Every scenario equals the network that was changed by hand."""
    outages = {"S2 out": dict(disabled_buses=["S2"]), "cable open": dict(disabled_branches=["S1-S2"]),
               "S4 out": dict(disabled_buses=["S4"])}
    study = gi.run_outage_study(feeder(), fault="F1", scenarios=[gi.Outage(name=n, **o) for n, o in outages.items()])
    for label, outage in {"base": {}, **outages}.items():
        net = feeder()
        for name in outage.get("disabled_buses", ()):
            net.update_bus(name, active=False)
        for name in outage.get("disabled_branches", ()):
            net.update_branch(name, active=False)
        gi.run_fault(net, "F1")
        assert study.bus_results[label].equals(net.res_buses("F1")), label
        assert_reference(net)


def test_a_sweep_over_the_soil_solves_every_point():
    """``bus_rho`` scales the coupling with the impedances, ``bus_impedance`` leaves it."""
    points = [gi.SweepPoint(label="dry", bus_rho=dict.fromkeys(STATIONS, 1500.0)),
              gi.SweepPoint(label="wet at S3", bus_rho={"S3": 200.0}),
              gi.SweepPoint(label="another substation", bus_impedance={"UW": {50.0: 1.5 + 0.2j}})]
    net = feeder()
    study = gi.run_sweep(net, fault="F1", points=points)
    assert study.failures == {}
    assert net.electrode_couplings == feeder().electrode_couplings
    for point in points:
        changed = feeder()
        for name, rho in point.bus_rho.items():
            changed.update_bus(name, specific_earth_resistance=rho)
        if point.bus_impedance:
            changed.update_bus("UW", type=electrode("1.5 + j*0.2"))
        expected = {bus: abs(u) for bus, u in potentials(changed).items()}
        assert_reference(changed)
        found = study.buses().filter((pl.col("point") == point.label) & ~pl.col("is_rms"))
        assert dict(found.select("bus_name", "EPR_V").iter_rows()) == pytest.approx(expected, rel=1e-9)


def test_the_source_locations_add_up():
    """An isolated network: the contributions of all stations add up to the earth current of the fault."""
    net = feeder()
    net.remove_source("Q")
    for branch in net.branches.values():
        assert branch.type.c_shield_nf_per_km or branch.type.c_earth_nf_per_km
    gi.create_isolated_neutral(name="N", bus="UW", voltage_level=20.0, network=net)
    potentials(net)
    total = sum(row["I_E_A"] * np.exp(1j * math.radians(row["I_E_degree"]))
                for row in gi.earth_current_contributions(net, "F1").iter_rows(named=True))
    earth = complex(net.results["F1"].reduction_factor.i_earth[50.0])
    assert abs(total) == pytest.approx(abs(earth), rel=1e-9) and abs(earth) > 0.01


def test_the_check_for_close_electrodes_leaves_out_what_the_network_has():
    """25 m apart on a PEN: reported without the coupling, silent with it; a third house is still reported."""
    def said(net: gi.Network):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", gi.ModelAssumptionWarning)
            gi.run_fault(net, "F1")
        return [record for record in net.results["F1"].diagnostics if record.code == "ELECTRODES_CLOSE"]

    [record] = said(station_and_house(mutual=0.0, pen=0.001))
    assert {("bus", "S"), ("bus", "H")} <= set(record.elements)
    net = station_and_house(pen=0.001)
    assert said(net) == []
    gi.create_bus(name="H2", type=electrode(4.5), network=net)
    gi.create_branch(name="PEN 2", type=conductor(0.001, "PEN"), from_bus="H", to_bus="H2", length=0.025, network=net)
    [record] = said(net)
    assert ("bus", "H2") in record.elements


@acknowledge("TRANSIENT_RINGING")  # a sinusoid over whole periods wraps around rightly
def test_a_sinusoid_over_whole_periods_gives_the_phasors():
    """The FFT solver on the feeder against ``run_fault``."""
    net = feeder()
    study = gi.TransientStudy(net, "F1")
    study.set_source_waveform("Q", lambda t: 1000.0 * np.cos(2.0 * np.pi * 50.0 * t))
    study.set_observation(buses=list(net.buses), branches=list(net.branches))
    result = study.solve(t_end=0.1, dt=1e-3, solver="fft")
    for name, phasor in potentials(net).items():
        assert np.fft.rfft(result.epr_t[name])[5] / 50.0 == pytest.approx(phasor, rel=1e-9)


@pytest.mark.parametrize("solver", ["fft", "state_space"])
def test_over_time_a_coupled_electrode_has_to_be_a_resistance(solver):
    """A capacitance or an inductance beside it is refused by both solvers, with the bus and the way out."""
    for parts in ((2.0, None, 40e-6), (2.0, 3e-3, None)):
        case = CASES["mesh in one soil, current"]
        net = build(replace(case, electrodes={**case.electrodes, "A": parts}))
        with pytest.raises(ValueError, match=r"have to be resistances, but bus\(es\) \['A'\].*remove_electrode_coupling"):
            solve(net, {"Q": damped_current}, t_end=0.1, dt=2e-5, solver=solver)
        net.remove_electrode_coupling("soil")
        solve(net, {"Q": damped_current}, t_end=0.02, dt=2e-5, solver=solver)


def with_touch_factors(net: gi.Network, *buses: str) -> gi.Network:
    """Give buses a characteristic with the impedance they have and a touch and a transfer factor."""
    for name in buses:
        bus = net.buses[name]
        net.update_bus(name, characteristic=gi.EarthingCharacteristic(
            name=f"characteristic of {name}", rho_Ohm_m=(bus.specific_earth_resistance,), frequency_Hz=(50.0,),
            impedance_Ohm=[[abs(complex(bus.impedance[50.0]))]], k_touch=[[0.3]], k_transfer=[[0.9]]))
    return net


def test_a_touch_factor_holds_for_an_electrode_that_stands_alone():
    """No touch voltage where others raise the ground around an electrode; the result and the check say so."""
    net = with_touch_factors(station_and_house(pen=0.05), "Q", "S", "H")
    potentials(net)
    rows = {row["bus_name"]: row for row in net.res_buses("F1").filter(~pl.col("is_rms")).iter_rows(named=True)}
    assert rows["Q"]["U_vT_V"] == pytest.approx(0.3 * rows["Q"]["EPR_V"], rel=1e-12)
    assert rows["Q"]["U_transfer_V"] == pytest.approx(0.9 * rows["Q"]["EPR_V"], rel=1e-12)
    assert {rows[bus][column] for bus in "SH" for column in ("U_vT_V", "U_transfer_V")} == {None}
    assert net.res_fault("F1")["U_vT_max_bus"].to_list() == ["Q", "Q"]
    [record] = [r for r in net.results["F1"].diagnostics if r.code == "TOUCH_FACTORS_NOT_USED"]
    assert record.severity == "info" and list(record.elements) == [("bus", "S"), ("bus", "H")]
    with pytest.warns(gi.ModelAssumptionWarning, match="touch and transfer factors of 'S', 'H' are not used") as caught:
        table = gi.check_touch_voltages(net, "F1", u_limit=1e6)
    assert [w.message.code for w in caught] == ["TOUCH_FACTORS_NOT_USED"]
    assert dict(table.select("bus_name", "within_limit").iter_rows()) == {"Q": True, "S": None, "H": None}


@pytest.mark.parametrize("alone", [
    lambda net: net.update_bus("H", active=False),
    lambda net: net.update_bus("H", characteristic=None, type=electrode("nan")),
    lambda net: net.remove_electrode_coupling("soil"),
])
def test_a_touch_factor_holds_again_once_no_neighbour_is_left(alone):
    net = with_touch_factors(station_and_house(pen=0.05), "S", "H")
    alone(net)
    u = potentials(net)
    station = next(bus for bus in net.results["F1"].buses if bus.name == "S")
    assert station.u_touch == pytest.approx(0.3 * abs(u["S"]), rel=1e-12)
    assert "TOUCH_FACTORS_NOT_USED" not in [record.code for record in net.results["F1"].diagnostics]


# ---------------------------------------------------------------------------
# what the input accepts, refuses and reports
# ---------------------------------------------------------------------------

GOOD = dict(name="soil", buses=("S", "H"), resistance_Ohm=((8.0, 0.64), (0.64, 4.5)), rho_Ohm_m=(100.0, 100.0))

REFUSED = {
    "one bus": (dict(buses=("S",)), "at least two buses"),
    "a bus twice": (dict(buses=("S", "S")), "'S' more than once"),
    "one resistivity": (dict(rho_Ohm_m=(100.0,)), "one positive value for each of the 2 buses"),
    "no resistivity": (dict(rho_Ohm_m=(100.0, 0.0)), "one positive value for each of the 2 buses"),
    "a row too short": (dict(resistance_Ohm=((8.0,), (0.64, 4.5))), "2 rows of 2 values"),
    "a row too few": (dict(resistance_Ohm=((8.0, 0.64),)), "2 rows of 2 values"),
    "a value missing": (dict(resistance_Ohm=((8.0, 0.64), (0.64, math.nan))), "finite values"),
    "an infinite value": (dict(resistance_Ohm=((8.0, math.inf), (math.inf, 4.5))), "finite values"),
    "no resistance": (dict(resistance_Ohm=((0.0, 0.0), (0.0, 4.5))), "positive ones on the diagonal"),
    "a negative one": (dict(resistance_Ohm=((8.0, -0.64), (-0.64, 4.5))), "no negative ones beside it"),
    "not symmetric": (dict(resistance_Ohm=((8.0, 0.64), (0.7, 4.5))), "between 'S' and 'H' it holds 0.64 and 0.7"),
    "one electrode": (dict(resistance_Ohm=((8.0, 6.0), (6.0, 4.5))),
                      "The strongest coupling is that of 'S' and 'H', 6 Ohm between electrodes of 8 and 4.5 Ohm"),
    "an unknown field": (dict(distance_m=25.0), "Extra inputs are not permitted"),
}


@pytest.mark.parametrize("case", REFUSED)
def test_a_matrix_that_cannot_be_one_is_refused(case):
    changes, message = REFUSED[case]
    with pytest.raises(ValueError, match=re.escape(message)):
        gi.ElectrodeCoupling(**{**GOOD, **changes})


def test_three_electrodes_can_be_too_close_together_while_no_pair_is():
    """Every pair passes alone; together they would give off power for some currents."""
    close = np.full((3, 3), 0.0) + np.diag([1.0, 1.0, 1.0])
    close[0, 1] = close[1, 0] = close[1, 2] = close[2, 1] = 0.9
    for pair in ([0, 1], [1, 2]):
        gi.ElectrodeCoupling(name="pair", buses=("A", "B"), resistance_Ohm=close[np.ix_(pair, pair)],
                             rho_Ohm_m=(100.0, 100.0))
    assert np.linalg.eigvalsh(close)[0] < 0
    with pytest.raises(ValueError, match="give off power instead of taking it up"):
        gi.ElectrodeCoupling(name="all", buses=("A", "B", "C"), resistance_Ohm=close, rho_Ohm_m=(100.0,) * 3)


def test_the_network_refuses_what_does_not_belong_to_it():
    net = feeder()
    pair = dict(resistance_Ohm=[[8.0, 0.64], [0.64, 4.5]], network=net)
    with pytest.raises(ValueError, match="'more' names 'S9', which the network has no bus for"):
        gi.create_electrode_coupling(name="more", buses=["S1", "S9"], rho_Ohm_m=[1.0, 1.0], **pair)
    with pytest.raises(ValueError, match="no bus 'S9' in network 'feeder'"):
        gi.create_electrode_coupling(name="more", buses=["S1", "S9"], **pair)
    with pytest.raises(ValueError, match="belongs to the electrode couplings 'soil' and 'more'"):
        gi.create_electrode_coupling(name="more", buses=["S1", "S2"], **pair)
    with pytest.raises(ValueError, match="'soil' already exists.*overwrite=True"):
        gi.create_electrode_coupling(name="soil", buses=["S1", "S2"], **pair)
    with pytest.raises(ValueError, match="rho_Ohm_m must say"):
        gi.create_electrode_coupling(name="more", buses=["S1", "S2"], resistance_Ohm=pair["resistance_Ohm"])
    with pytest.raises(ValueError, match="cannot be removed: .*electrode coupling 'soil'.*remove_electrode_coupling"):
        net.remove_bus("S4")
    with pytest.raises(ValueError, match="Electrode coupling 'other' does not exist"):
        net.remove_electrode_coupling("other")
    assert list(net.electrode_couplings) == ["soil"]
    assert net.remove_electrode_coupling("soil").buses == STATIONS and net.electrode_couplings == {}


def _unknown_bus(net):
    net.electrode_couplings["soil"] = net.electrode_couplings["soil"].model_copy(update={"buses": STATIONS[:4] + ("S9",)})


def _shared(net):
    net.electrode_couplings["again"] = net.electrode_couplings["soil"].model_copy(update={"name": "again"})


def _too_small(net):
    net.update_bus("S2", type=electrode(0.01))


@pytest.mark.parametrize(("spoil", "message"), [
    (_unknown_bus, "names 'S9', which the network has no bus for"),
    (_shared, "belongs to the electrode couplings 'soil' and 'again'"),
    (_too_small, "does not fit the earthing impedances of its buses at 50 Hz"),
])
def test_what_the_solver_refuses_the_check_reports(spoil, message):
    """``run_fault`` stops, ``check_network`` says the same as an error, with the coupling."""
    net = feeder()
    assert [d.code for d in gi.check_network(net)] == []
    spoil(net)
    with pytest.raises(ValueError, match=re.escape(message)):
        gi.run_fault(net, "F1")
    [record] = [d for d in gi.check_network(net) if d.code == "ELECTRODE_COUPLING_INVALID"]
    assert record.severity == "error" and message in record.message
    assert ("electrode_coupling", "soil") in record.elements


def test_the_check_looks_at_the_network_as_it_is():
    """A bus out of service or without an electrode is no finding, another soil than that of the matrix is none."""
    net = feeder()
    net.remove_fault("at S2")
    net.update_bus("S2", active=False)
    net.update_bus("S1", type=electrode("nan"))
    for name in ("UW", "S3", "S4"):
        net.update_bus(name, specific_earth_resistance=2000.0)
    assert [d.code for d in gi.check_network(net) if "ELECTRODE" in d.code] == []
    potentials(net)
    assert_reference(net)


def test_another_electrode_than_that_of_the_field_is_reported():
    """From 20 % on, with both resistances and the way out; the soil of the bus is taken into account."""
    net = feeder()
    net.update_bus("S1", type=electrode(17.219 * 1.15))
    assert [d.code for d in gi.check_network(net)] == []
    net.update_bus("S2", type=electrode(4.3))
    net.update_bus("S3", type=electrode(40.0))
    [record] = gi.check_network(net)
    assert (record.code, record.severity) == ("ELECTRODE_MISMATCH", "warning")
    assert "'S2' (4.3 instead of 17.2 Ohm), 'S3' (40 instead of 17.2 Ohm)" in record.message
    assert list(record.elements) == [("electrode_coupling", "soil"), ("bus", "S2"), ("bus", "S3")]


def test_a_stored_result_is_stale_once_the_coupling_changes():
    net = feeder()

    def stale(change) -> bool:
        potentials(net)
        assert net.stale_results() == []
        change()
        return net.stale_results() == ["F1"]

    soil = net.electrode_couplings["soil"]
    assert stale(lambda: net.update_bus("S1", specific_earth_resistance=400.0))
    assert stale(lambda: net.remove_electrode_coupling("soil"))
    assert stale(lambda: net.add_electrode_coupling(soil))
    assert stale(lambda: net.add_electrode_coupling(soil.without(["S4"]), overwrite=True))
    described = soil.without(["S4"]).model_copy(update={"description": "calculated again"})
    assert not stale(lambda: net.add_electrode_coupling(described, overwrite=True))


def test_only_the_soil_changes_a_bus_whose_impedance_does_not_depend_on_it():
    """The impedance of the bus stays, its place in the matrix does not: the result has to follow."""
    net = station_and_house(pen=0.05)
    before = abs(potentials(net)["S"])
    net.update_bus("H", specific_earth_resistance=400.0)
    assert net.stale_results() == ["F1"]
    assert abs(potentials(net)["S"]) > before
    assert_reference(net)


def test_the_table_of_a_coupling():
    frame = feeder().electrode_couplings["soil"].to_frame()
    assert frame.schema == pl.Schema(gi.ELECTRODE_COUPLING_SCHEMA) and frame.height == 15
    own = frame.filter(pl.col("bus_a") == pl.col("bus_b"))
    assert own["resistance_Ohm"].to_list() == [FIELD[k][k] for k in range(5)]
    assert own["rho_Ohm_m"].to_list() == [500.0] * 5


# ---------------------------------------------------------------------------
# what the model keeps
# ---------------------------------------------------------------------------


def _through_json(net: gi.Network, folder) -> gi.Network:
    gi.save_network_to_json(net, folder / "net.json")
    return gi.load_network_from_json(folder / "net.json")


def _through_project(net: gi.Network, folder) -> gi.Network:
    gi.save_project(folder / "net.gi.json", net)
    return gi.load_project(folder / "net.gi.json").network


def _through_csv(net: gi.Network, folder) -> gi.Network:
    for name, frame in net.to_tables().items():
        frame.write_csv(folder / f"{name}.csv")
    return gi.network_from_tables(folder)


def _through_database(net: gi.Network, folder) -> gi.Network:
    with gi.Database(folder / "net.db") as database:
        database.save_network(net)
        return database.load_network(net.name)


def _described(net: gi.Network) -> gi.Network:
    net.add_electrode_coupling(net.electrode_couplings["soil"].model_copy(update={
        "description": "four stations", "provenance": gi.CharacteristicProvenance(source="manual", note="report 7")}),
        overwrite=True)
    return net


@pytest.mark.parametrize("way", [_through_json, _through_project, _through_csv, _through_database])
def test_the_coupling_is_stored(way, tmp_path):
    """Every value to the last bit; the tables have no column for where the matrix comes from."""
    net = _described(feeder())
    restored = way(net, tmp_path)
    kept = net.electrode_couplings["soil"]
    if way is _through_csv:
        kept = kept.model_copy(update={"provenance": None})
    assert restored.electrode_couplings == {"soil": kept}
    assert potentials(restored) == potentials(net)


def test_a_database_of_the_previous_release_gets_the_column(tmp_path):
    path = str(tmp_path / "old.db")
    with gi.Database(path) as database:
        database.save_network(feeder(None))
    with contextlib.closing(sqlite3.connect(path)) as connection:
        connection.execute("ALTER TABLE networks DROP COLUMN electrode_couplings")
        connection.commit()
    report = migrate_database(path)
    assert report.kind == "add_columns" and list(report.added_columns["networks"]) == ["electrode_couplings"]
    with gi.Database(path) as database:
        net = database.load_network("feeder")
        assert net.electrode_couplings == {}
        net.add_electrode_coupling(feeder().electrode_couplings["soil"])
        database.save_network(net, overwrite=True)
        assert database.load_network("feeder").electrode_couplings == net.electrode_couplings


@pytest.mark.parametrize(("change", "message"), [
    (lambda t: t.head(14), "coupling 'soil' is missing the resistance of 'S4' and 'S4'"),
    (lambda t: pl.concat([t, t.slice(1, 1)]), "row 16, column 'bus_b': the pair 'UW' and 'S1' of coupling 'soil' is there twice"),
    (lambda t: t.with_columns(rho_Ohm_m=pl.lit(None, pl.Float64)), "coupling 'soil' is missing rho_Ohm_m for 'UW'"),
    (lambda t: t.with_columns(bus_b=pl.col("bus_b").replace("S4", "S9")), "column 'bus_b': bus 'S9' is not in buses"),
    (lambda t: t.with_columns(resistance_Ohm=pl.lit(5.0)), "not the matrix of separate electrodes"),
])
def test_a_table_with_a_mistake_says_where_it_is(change, message):
    tables = feeder().to_tables()
    tables["electrode_couplings"] = change(tables["electrode_couplings"])
    with pytest.raises(ValueError, match=re.escape(message)):
        gi.network_from_tables(tables)


def test_a_table_may_give_a_pair_in_either_order():
    tables = feeder().to_tables()
    frame = tables["electrode_couplings"]
    tables["electrode_couplings"] = frame.with_columns(bus_a=frame["bus_b"], bus_b=frame["bus_a"])
    assert gi.network_from_tables(tables).electrode_couplings == feeder().electrode_couplings


# ---------------------------------------------------------------------------
# the matrix from groundfield
# ---------------------------------------------------------------------------


@pytest.fixture(name="gf")
def _groundfield():
    return pytest.importorskip("groundfield")


@pytest.mark.groundfield
def test_the_matrix_of_the_feeder_is_that_of_groundfield(gf):
    """The matrix this file calculates with, and what the coupling says about where it comes from."""
    world = gf.create_world(soil=gf.TwoLayerSoil(rho_1=100.0, rho_2=500.0, h_1=2.0))
    for k, name in enumerate(STATIONS):
        feld.add_electrode(world, "ring" if k else "mesh", name=name, position=(300.0 * k, 0.0))
    net = feeder(None)
    coupling = feld.electrode_coupling(net, world, segment_length=1.0, name="soil", description="feeder")
    assert np.array(coupling.resistance_Ohm) == pytest.approx(np.array(FIELD), rel=1e-5)
    assert (coupling.name, coupling.description, coupling.buses) == ("soil", "feeder", STATIONS)
    assert coupling.rho_Ohm_m == (500.0,) * 5 and net.electrode_couplings == {}
    origin = coupling.provenance
    assert (origin.source, origin.groundfield_version, origin.solver) == ("groundfield", gf.__version__, "image")
    assert origin.soil["rho_2"] == 500.0 and re.fullmatch("sha256:[0-9a-f]{64}", origin.input_hash)


HOUSES = {"S": ("ring", 0.0), "H1": ("foundation", 25.0), "H2": ("foundation", 45.0)}
PEN = 0.188  # Ohm/km, 150 mm2 aluminium


def station_and_houses() -> gi.Network:
    """A station and two houses on a PEN conductor, with the bus types of the library for 100 Ohm*m."""
    types = gi.standard_bus_types()
    net = gi.create_network(name="station and houses", frequencies=[50.0])
    gi.create_bus(name="Q", type=electrode(1.0), network=net)
    for name, (kind, _) in HOUSES.items():
        kind = "Substation ring 2.5 m, 4 rods 2.5 m" if kind == "ring" else "House foundation 10 x 10 m"
        gi.create_bus(name=name, type=types[kind], network=net, specific_earth_resistance=100.0)
    gi.create_branch(name="line", type=conductor(None, "overhead line"), from_bus="Q", to_bus="S", length=20.0,
                     network=net)
    for start, end in (("S", "H1"), ("H1", "H2")):
        gi.create_branch(name=f"{start}-{end}", type=conductor(f"{PEN}*l", "PEN"), from_bus=start, to_bus=end, network=net,
                         length=(HOUSES[end][1] - HOUSES[start][1]) / 1000.0)
    gi.create_source(name="Q", bus="Q", values={50.0: 1000.0}, network=net)
    gi.create_fault(name="F1", bus="S", network=net)
    return net


def world_of_the_houses(gf):
    """The electrodes of :func:`station_and_houses` in the soil."""
    world = gf.create_world(soil=gf.HomogeneousSoil(rho=100.0))
    for name, (kind, x) in HOUSES.items():
        feld.add_electrode(world, kind, name=name, position=(x, 0.0))
    return world


@pytest.mark.groundfield
def test_the_adapted_network_is_the_whole_arrangement_in_the_field(gf):
    """
    Station, houses and PEN in one field calculation against the network with the coupling.

    Without the coupling the network is a fifth too low.
    """
    def in_the_field(*pen: str) -> Dict[str, float]:
        """Potentials of the electrodes, with these pieces of the PEN conductor."""
        world = world_of_the_houses(gf)
        for piece in pen:
            start, end = piece.split("-")
            gf.create_conductor(world, start=start, end=end, cross_section=150e-6, resistivity=PEN / 1000 * 150e-6)
        gf.create_source(world, attached_to="S", magnitude=1000.0)
        field = gf.create_engine(frequencies=[50.0], segment_length=0.5).solve(world)
        return {name: abs(field.electrode_potentials[name][0]) for name in HOUSES}

    def in_the_network(net: gi.Network) -> Dict[str, float]:
        return {name: abs(u) for name, u in potentials(net).items() if name in HOUSES}

    net, field = station_and_houses(), in_the_field("S-H1", "H1-H2")
    adapted = feld.adapt(net, world_of_the_houses(gf))
    assert in_the_network(adapted) == pytest.approx(field, rel=0.01)       # with the bus types of the library
    assert in_the_network(net) == pytest.approx({name: 0.807 * u for name, u in field.items()}, rel=0.01)
    own = np.diag(adapted.electrode_couplings["groundfield"].resistance_Ohm)
    for name, resistance in zip(HOUSES, own, strict=True):
        adapted.update_bus(name, type=electrode(resistance))
    assert in_the_network(adapted) == pytest.approx(field, rel=3e-4)
    # with the PEN open the houses stand in the potential of the station
    adapted.update_branch("S-H1", active=False)
    assert in_the_network(adapted) == pytest.approx(in_the_field("H1-H2"), rel=3e-4)


@pytest.mark.groundfield
def test_a_whole_low_voltage_network_can_be_one_electrode(gf):
    """
    Two stations 200 m apart with four houses each: every electrode on its own against one per station.

    Joined in the world, the electrodes of a low-voltage network are one earthing
    system with one resistance, and one row of the matrix. Its PEN conductors
    count as ideal then, which makes the difference.
    """
    cable = gi.standard_branch_types()["NA2XS(F)2Y 1x150RM/25 12/20 kV"]

    def two_stations(joined: bool) -> gi.Network:
        world = gf.create_world(soil=gf.TwoLayerSoil(rho_1=100.0, rho_2=500.0, h_1=2.0))
        net = gi.create_network(name="two stations", frequencies=[50.0])
        gi.create_bus(name="Q", type=electrode(0.15), network=net)
        for station, x in (("A", 0.0), ("B", 200.0)):
            names = [station] + [f"{station}{k}" for k in range(1, 5)]
            for k, name in enumerate(names):
                feld.add_electrode(world, "foundation" if k else "ring", name=name, position=(x + 25.0 * k, 15.0 * bool(k)))
                if k and joined:
                    gf.create_conductor(world, start=names[k - 1], end=name)
                if not (k and joined):
                    gi.create_bus(name=name, type=electrode(1.0), network=net)
                if k and not joined:
                    gi.create_branch(name=f"PEN {name}", type=conductor(f"{PEN}*l", "PEN"), from_bus=names[k - 1],
                                     to_bus=name, length=0.025, network=net)
        for start, end, length in (("Q", "A", 3.0), ("A", "B", 0.2)):
            gi.create_branch(name=f"{start}-{end}", type=cable, from_bus=start, to_bus=end, length=length, network=net)
        gi.create_source(name="Q", bus="Q", values={50.0: 1000.0}, network=net)
        gi.create_fault(name="F1", bus="B", network=net)
        coupling = feld.electrode_coupling(net, world)
        for name, resistance in zip(coupling.buses, np.diag(coupling.resistance_Ohm), strict=True):
            net.update_bus(name, type=electrode(resistance))
        net.add_electrode_coupling(coupling)
        return net

    each, joined = two_stations(False), two_stations(True)
    assert len(each.electrode_couplings["groundfield"].buses) == 10
    assert joined.electrode_couplings["groundfield"].buses == ("A", "B")
    expected = potentials(each)
    for name, u in potentials(joined).items():
        assert abs(u - expected[name]) < 0.002 * abs(expected["B"]), name
    joined.remove_electrode_coupling("groundfield")
    assert abs(potentials(joined)["B"]) < 0.96 * abs(expected["B"])


@pytest.mark.groundfield
def test_adapt_changes_a_copy(gf):
    net, world = station_and_houses(), world_of_the_houses(gf)
    potentials(net)
    before = net.input_digest("F1")
    adapted = feld.adapt(net, world, description="25 m apart")
    assert net.electrode_couplings == {} and list(net.results) == ["F1"] and net.stale_results() == []
    assert net.input_digest("F1") == before
    assert adapted.results == {} and adapted.electrode_couplings["groundfield"].buses == ("S", "H1", "H2")
    assert adapted.electrode_couplings["groundfield"].description == "25 m apart"
    assert gi.check_network(adapted) == []
    with pytest.raises(ValueError, match="'groundfield' already exists.*overwrite=True"):
        feld.adapt(adapted, world)
    assert feld.adapt(adapted, world, overwrite=True).electrode_couplings["groundfield"].description is None
    # the world says 100 Ohm*m, the bus 400: not the same soil
    net.update_bus("H1", specific_earth_resistance=400.0)
    with pytest.warns(gi.InputWarning, match=r"'H1' \(1\d.* instead of 4\.\d* Ohm\)") as caught:
        feld.adapt(net, world)
    assert [w.message.code for w in caught] == ["ELECTRODE_MISMATCH"] and caught[0].filename == __file__


@pytest.mark.groundfield
def test_which_electrode_belongs_to_which_bus(gf):
    """By name, or as the caller says; a mistake is refused before the field calculation."""
    net, world = station_and_houses(), world_of_the_houses(gf)
    crossed = feld.electrode_coupling(net, world, electrodes={"H2": "S", "S": "H2"})
    by_name = feld.electrode_coupling(net, world)
    assert crossed.buses == ("S", "H2")
    assert crossed.resistance_Ohm[0][0] == pytest.approx(by_name.resistance_Ohm[2][2], rel=1e-9)
    for electrodes, message in (({"S": "S"}, "Only 1 bus"), ({"S": "S", "H1": "house"}, "no electrode 'house'"),
                                ({"S": "S", "X": "H1"}, "no bus for"), ({"S": "S", "H1": "S"}, "the same electrode")):
        with pytest.raises(ValueError, match=message):
            feld.electrode_coupling(net, world, electrodes=electrodes)


@pytest.mark.groundfield
def test_touch_voltages_of_two_rods_by_hand(gf):
    r"""
    Two driven rods 6 m apart against the potential of uniformly loaded lines.

    A rod of the length ``l`` from the surface with the current ``I`` gives
    ``phi(x) = rho I / (2 pi l) asinh(l / x)`` at the surface, and Dwight's
    ``rho / (2 pi l) (ln(4 l / a) - 1)`` is its own resistance. The feet are
    1 m from the rod, on the side away from the other one.
    """
    length, radius, apart, rho = 3.0, 0.01, 6.0, 100.0
    world = gf.create_world(soil=gf.HomogeneousSoil(rho=rho))
    for name, x in (("S", 0.0), ("H", apart)):
        gf.create_electrode(world, "rod", name=name, position=(x, 0.0, 0.0), length=length, wire_radius=radius)
    factor = rho / (2 * math.pi * length)
    own = factor * (math.log(4 * length / radius) - 1)
    net = station_and_house(own=(own, own), mutual=0.0, pen=2.0, frequencies=(50.0, 250.0))
    for bus in "SH":
        net.update_bus(bus, specific_earth_resistance=rho)
    adapted = feld.adapt(net, world, segment_length=0.1)
    with pytest.raises(ValueError, match="no current result for the fault 'F1'"):
        feld.touch_voltages(adapted, world, fault="F1")
    currents = {}
    potentials(adapted)
    for f in adapted.frequencies:
        currents[f] = {bus.name: complex(bus.ia_freq[f]) for bus in adapted.results["F1"].buses}
    table = feld.touch_voltages(adapted, world, fault="F1", segment_length=0.1)
    assert table.schema == pl.Schema(feld.TOUCH_VOLTAGE_SCHEMA) and table.height == 6
    mutual = adapted.electrode_couplings["groundfield"].resistance_Ohm[0][1]

    def on_the_surface(x: float) -> float:
        return factor * math.asinh(length / x)

    for name, other in ("SH", "HS"):
        rows = table.filter(pl.col("bus_name") == name)
        for f, i in currents.items():
            by_hand = abs(i[name] * (own - on_the_surface(1.0)) + i[other] * (mutual - on_the_surface(apart + 1.0)))
            row = rows.row(by_predicate=pl.col("frequency_Hz") == f, named=True)
            assert row["U_vT_V"] == pytest.approx(by_hand, rel=0.03)
            assert row["I_bus_A"] == pytest.approx(abs(i[name]), rel=1e-12)
        effective = rows.row(by_predicate=pl.col("is_rms"), named=True)
        single = rows.filter(~pl.col("is_rms"))["U_vT_V"].to_numpy()
        assert effective["U_vT_V"] == pytest.approx(math.sqrt((single**2).sum()), rel=1e-9)
    adapted.update_bus("H", specific_earth_resistance=200.0)
    with pytest.raises(ValueError, match="no current result for the fault 'F1'"):
        feld.touch_voltages(adapted, world, fault="F1")
