# tests/test_proximity.py
"""
Electrodes that stand close together: ``ELECTRODES_CLOSE``.

The network ties every bus to remote earth on its own. How far neighbouring
electrodes are from that is estimated from the solution of the network
(:mod:`groundinsight._proximity`), and what the estimate has to reproduce is
the network in which they do influence each other. That one is easy to write
down: the admittances of the electrodes stop being a diagonal and become the
inverse of the matrix of self and mutual resistances (:func:`_coupled`). The
tests hold the estimate against it

* where the influence is weak, so that the first order is the whole of it: any
  factor, sign or unit that is wrong shows in every digit;
* at the limits: lines of a millimetre and of a million kilometres, electrodes
  in one place, a shield that is interrupted;
* at random networks of cables with screens of 16, 25 and 35 mm2 and of
  overhead lines without earth wire: no influence from 5 % on may stay
  without a word;
* at a station with five houses, whose mutual resistances groundfield
  calculates from the field in layered soil.

The rest is what a reader of the message relies on: which electrodes it
names, when it is a warning, and that the sweep over all fault locations
says the same as ``run_fault``.
"""

from __future__ import annotations

import contextlib
import functools
import math
import re
import warnings
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np
import pytest
from scipy.sparse.csgraph import minimum_spanning_tree

import groundinsight as gi
from groundinsight import _proximity
from groundinsight._proximity import SoilCoupling
from groundinsight.simulation import fault_sweep
from tests import _random_networks
from tests._random_networks import CONDUCTORS

CODE = "ELECTRODES_CLOSE"
#: ``rho / (2 pi)`` for 100 Ohm m: the mutual resistance at 1 m in Ohm.
AT_ONE_METRE = 100.0 / (2 * math.pi)


# --------------------------------------------------------------------------
# networks, and the solution in which the electrodes influence each other
# --------------------------------------------------------------------------


def _formula(impedance: Optional[complex]) -> str:
    """An impedance in Ohm that depends on nothing, ``None`` for an open circuit."""
    return "nan" if impedance is None else f"{complex(impedance).real!r} + j*{complex(impedance).imag!r}"


def _bus(net: gi.Network, name: str, resistance: Optional[complex], rho: float = 100.0) -> None:
    """A station with an earthing impedance of its own; ``None``: no electrode."""
    gi.create_bus(name=name, network=net, specific_earth_resistance=rho, type=gi.BusType(
        name=f"station {name}", system_type="station", voltage_level=20.0, impedance_formula=_formula(resistance)))


def _line(net: gi.Network, start: str, end: str, km: float, shield: Optional[complex], coupling: complex = 0.0,
          rho: float = 100.0, phase: str = "0.1") -> gi.Branch:
    """A line whose impedances do not depend on its length, so that the length is the distance alone."""
    name = f"{start}{end}{len(net.branches)}"
    gi.create_branch(name=name, from_bus=start, to_bus=end, length=km, network=net, specific_earth_resistance=rho,
                     type=gi.BranchType(name=f"line {name}", grounding_conductor=shield is not None,
                                        self_impedance_formula=_formula(shield),
                                        mutual_impedance_formula=_formula(coupling), phase_impedance_formula=phase))
    return net.branches[name]


def _row(resistances: Sequence[Optional[complex]], km: Sequence[float], shields: Sequence[Optional[complex]], *,
         rho: float = 100.0, coupling: complex = 0.0, frequencies: Sequence[float] = (50.0,), fault: str = "B",
         source: Optional[str] = "A") -> gi.Network:
    """Stations ``A``, ``B``, ``C`` ... in a straight row, a current source at one of them and a fault."""
    net = gi.create_network(name="row", frequencies=list(frequencies))
    names = "ABCDEFGHIJ"[: len(resistances)]
    for name, resistance in zip(names, resistances, strict=True):
        _bus(net, name, resistance, rho)
    for start, end, length, shield in zip(names[:-1], names[1:], km, shields, strict=True):
        _line(net, start, end, length, shield, coupling, rho)
    if source is not None:
        gi.create_source(name="Q", bus=source, values=dict.fromkeys(net.frequencies, 1000.0), network=net)
    gi.create_fault(name="F", bus=fault, network=net, scalings=dict.fromkeys(net.frequencies, 1.0))
    return net


def _solved(net: gi.Network, fault: str = "F") -> List[gi.Diagnostic]:
    """Solve a fault and return what was said about the electrodes."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        gi.run_fault(net, fault)
    return [record for record in net.results[fault].diagnostics if record.code == CODE]


def _estimate(net: gi.Network, fault: str = "F") -> Tuple[float, float]:
    """The estimated relative change of ``Z_E`` and ``U_E`` of a solved fault."""
    electrical = net.electrical_network
    soil = SoilCoupling(electrical)
    own = np.array([electrical.bus_indices[net.faults[fault].bus]])
    z, u = soil.changes(own, electrical.earthing_responses[soil.frequency][:, None],
                        electrical.u_vectors[soil.frequency][:, None])[0]
    return float(z), float(u)


def _mutual(net: gi.Network, places: Dict[str, Tuple[float, float]], rho: float) -> np.ndarray:
    """``rho / (2 pi d)`` between the electrodes at some places in m, in the order of the solution."""
    xy = np.array([places[name] for name in net.electrical_network.bus_indices], dtype=float)
    distance = np.hypot(*(xy[:, None] - xy[None, :]).T)
    np.fill_diagonal(distance, np.inf)
    return rho / (2 * math.pi * distance)


def _coupled(net: gi.Network, mutual: np.ndarray, fault: str = "F", freq: float = 50.0) -> Tuple[float, float]:
    """
    Relative change of ``Z_E`` and ``U_E`` by mutual resistances, from the nodal equations.

    Only for a network that current sources feed over one route: the currents
    that lines and faults inject into the earthing network are then the same.
    """
    electrical = net.electrical_network
    apart = electrical.earthing_admittance_matrix(freq)
    impedance, admittance = electrical.grounding_shunts(freq)
    earthed = np.flatnonzero(admittance != 0)
    electrodes = np.zeros_like(apart)
    block = np.ix_(earthed, earthed)
    electrodes[block] = np.linalg.inv(np.diag(impedance[earthed]) + mutual[block])
    together = apart - np.diag(admittance) + electrodes
    own, potentials = electrical.bus_indices[net.faults[fault].bus], electrical.u_vectors[freq]
    z = np.linalg.inv(together)[own, own] / np.linalg.inv(apart)[own, own]
    u = np.linalg.solve(together, apart @ potentials)[own] / potentials[own]
    return abs(z) - 1, abs(u) - 1


# --------------------------------------------------------------------------
# the estimate where the first order is the whole of it
# --------------------------------------------------------------------------


@pytest.mark.parametrize("fault", list("BCDE"))
def test_a_weak_influence_is_estimated_exactly(fault):
    """
    Soil of 0.001 Ohm m under electrodes of some Ohm: the mutual resistances
    are millionths of the others, and the change of the coupled solution is
    the first order to six digits. Screens of 16, 25 and 35 mm2, inductive
    coupling and a reactive electrode make every current complex.
    """
    km, rho = (0.3, 0.7, 0.2, 0.45), 1e-3
    net = _row([0.4, 7.0 + 1.5j, 3.0, 12.0, 5.0], km, [CONDUCTORS[kind][0] * length for kind, length in zip(
        ("35 mm2", "25 mm2", "25 mm2", "16 mm2"), km, strict=True)], rho=rho, coupling=0.05 + 0.2j, fault=fault)
    _solved(net)
    along = dict(zip("ABCDE", 1000.0 * np.cumsum((0.0, *km)), strict=True))
    exact = _coupled(net, _mutual(net, {name: (x, 0.0) for name, x in along.items()}, rho))
    assert min(map(abs, exact)) > 1e-9
    assert _estimate(net) == pytest.approx(exact, rel=1e-4)


def test_two_electrodes_by_hand():
    """``p`` is the current divider between A and the way over the shield to B; ``Z_E`` rises by ``2 p_A p_B M``."""
    r_a, r_b, z_s, metres, rho = 2.0, 5.0, 0.3 + 0.4j, 150.0, 80.0
    net = _row([r_a, r_b], [metres / 1000], [z_s], rho=rho)
    _solved(net)
    loop = r_a + z_s + r_b
    z_e, mutual = r_b * (r_a + z_s) / loop, rho / (2 * math.pi * metres)
    change = 2 * (r_a + z_s) / loop * r_b / loop * mutual
    assert _estimate(net)[0] == pytest.approx(abs(z_e + change) / abs(z_e) - 1, rel=1e-6)


# --------------------------------------------------------------------------
# limits
# --------------------------------------------------------------------------


@pytest.mark.parametrize("km", [1e6, 1e9, math.inf])
def test_electrodes_far_apart_do_not_influence_each_other(km):
    net = _row([4.0, 4.0, 4.0], [min(km, 1e12)] * 2, [0.2, 0.2])
    assert not _solved(net)
    assert _estimate(net) == pytest.approx((0.0, 0.0), abs=1e-6)


@pytest.mark.parametrize("km", [1e-9, 1e-6, 1e-3])
def test_electrodes_that_almost_touch_are_one(km):
    """
    Two electrodes of 4 Ohm in one place are one of 4 Ohm, not two in
    parallel: twice the impedance. The mutual resistance ends at that of the
    electrodes, however short the line is.
    """
    net = _row([4.0, 4.0, 4.0], [1e6, km], [None, 1e-9])
    record, = _solved(net)
    assert _estimate(net) == pytest.approx((1.0, 1.0), rel=1e-6)
    assert record.severity == "warning"
    assert "Z_E is about 100 % higher and U_E about 100 % higher" in record.message


def test_a_small_electrode_next_to_a_large_one_adds_nothing():
    """
    4 Ohm and 40 Ohm in one place are 4 Ohm. The mutual resistance is that of
    the large electrode: with p = 40/44 and 4/44 the first order gives
    2 (40/44) (4/44) 4 Ohm on 160/44 Ohm, 18 % for the true 10 %.
    """
    net = _row([4.0, 4.0, 40.0], [1e6, 1e-6], [None, 1e-9])
    _solved(net)
    assert _estimate(net)[0] == pytest.approx(2 * 4 * (40 / 44) * (4 / 44) / (160 / 44), rel=1e-6)
    assert _coupled(net, np.array([[0, 0, 0], [0, 0, 4], [0, 4, 0]]) * (1 - 1e-9))[0] == pytest.approx(0.1, rel=1e-4)


def test_the_influence_falls_with_the_distance():
    lengths = [1e-6, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0, 3.0, 10.0, 100.0, 1e4]
    found = []
    for km in lengths:
        net = _row([0.5, 4.0, 4.0], [1e6, km], [0.3, 0.01])
        _solved(net)
        found.append(_estimate(net)[0])
    assert all(np.diff(found) <= 0) and found[0] > 0.25 and 0 < found[-1] < 1e-4


def test_an_interrupted_shield_takes_the_neighbour_out_of_the_earthing_impedance():
    """
    An overhead line without earth wire: nothing of a current into B reaches
    the electrode of C 10 m away, so Z_E is that of B, neighbour or not.
    """
    net = _row([0.5, 4.0, 4.0], [5.0, 0.01], [0.3, 0.05])
    record, = _solved(net)
    assert set(record.elements) == {("fault", "F"), ("bus", "B"), ("bus", "C")}
    broken = _row([0.5, 4.0, 4.0], [5.0, 0.01], [0.3, None])
    assert not [name for r in _solved(broken) for name in r.elements if name == ("bus", "C")]
    assert _estimate(broken)[0] < 0.01 < _estimate(net)[0]


@pytest.mark.parametrize("metres", [50.0, 400.0])
def test_a_station_behind_overhead_lines_has_an_earthing_impedance_of_its_own(metres):
    """
    No shield at all: Z_E is the electrode, and only the current that leaves
    the soil at the source acts on U_E. It lowers it, by 16 % at 50 m. Z_E
    decides, and there is no message.
    """
    net = _row([1.0, 2.0], [metres / 1000], [None])
    assert not _solved(net)
    assert not _said_by_the_sweep(net)
    z, u = _estimate(net)
    assert z == 0.0
    assert u == pytest.approx(-AT_ONE_METRE / metres / 2.0, rel=1e-6)


# --------------------------------------------------------------------------
# distance, resistivity, frequency
# --------------------------------------------------------------------------


def _two_ways(km: Sequence[float], active: Sequence[bool] = ()) -> gi.Network:
    """B and C joined by several lines side by side, of the lengths ``km``; the first of them carries the shield."""
    net = _row([4.0, 4.0, 4.0], [1e6, km[0]], [None, 0.01])
    for length in km[1:]:
        _line(net, "B", "C", length, None)
    for branch, state in zip(list(net.branches.values())[1:], active, strict=False):
        branch.active = state
    _solved(net)
    return net


def test_the_distance_is_the_shortest_line():
    """Of lines side by side the shortest, neither the first nor their sum."""
    alone = _estimate(_two_ways([0.05]))
    assert _estimate(_two_ways([0.05, 0.05])) == pytest.approx(alone, rel=1e-6)
    assert _estimate(_two_ways([0.3, 0.05, 0.2])) == pytest.approx(alone, rel=1e-3)


def test_a_line_that_is_switched_off_still_says_how_far_it_is():
    assert _estimate(_two_ways([0.3, 0.05], active=[True, False])) == pytest.approx(
        _estimate(_two_ways([0.3, 0.05])), rel=1e-9)


def test_a_station_that_is_switched_off_is_a_way_but_no_electrode():
    """
    B and C are 300 m apart along the cable in service and 50 m past X, which
    is out of service: it has no row in the solution, and its 1000 Ohm m
    belong to nobody else.
    """
    net = gi.create_network(name="with a gap", frequencies=[50.0])
    for name, rho in (("X", 1000.0), ("A", 100.0), ("B", 100.0), ("C", 200.0)):
        _bus(net, name, 4.0, rho)
    _line(net, "A", "B", 1e6, None)
    _line(net, "B", "C", 0.3, 0.01)
    for start, end, km in (("B", "X", 0.02), ("X", "C", 0.03)):
        _line(net, start, end, km, 0.01).active = False
    net.buses["X"].active = False
    gi.create_source(name="Q", bus="A", values={50.0: 1000.0}, network=net)
    gi.create_fault(name="F", bus="B", network=net, scalings={50.0: 1.0})
    record, = _solved(net)
    assert ("bus", "X") not in record.elements
    assert _estimate(net)[0] == pytest.approx(math.sqrt(2) * _estimate(_two_ways([0.05]))[0], rel=1e-3)


def test_the_way_round_a_ring_is_the_shorter_one():
    """Four stations in a ring: 100 m between neighbours, 200 m across, however long the closing line is."""
    change = {}
    for closing in (0.1, 5.0):
        net = _row([4.0] * 5, [1e6, 0.1, 0.1, 0.1], [None, 1e-6, 1e-6, 1e-6])
        _line(net, "E", "B", closing, 1e-6)
        _solved(net)
        change[closing] = _estimate(net)[0]
    # Each of the four carries a quarter: twelve ordered pairs of the mean of 1/L.
    mutual = 100.0 / (2 * math.pi)
    ring = (8 / 100 + 4 / 200) / 16 * mutual
    row = (6 / 100 + 4 / 200 + 2 / 300) / 16 * mutual
    assert change[0.1] == pytest.approx(ring, rel=1e-4)
    assert change[5.0] == pytest.approx(row, rel=1e-4)


@pytest.mark.parametrize("stations, line, expected", [
    ((100.0, 100.0), 100.0, 100.0), ((100.0, 100.0), 500.0, 500.0), ((500.0, 100.0), 100.0, math.sqrt(500.0 * 100.0)),
    ((500.0, 80.0), 100.0, math.sqrt(500.0 * 100.0)), ((300.0, 300.0), 20.0, 300.0)])
def test_the_resistivity_is_the_highest_at_each_electrode(stations, line, expected):
    """Deep soil is often described by the line alone; between two electrodes counts the geometric mean."""
    def change(rho_b, rho_c, rho_line):
        net = gi.create_network(name="pair", frequencies=[50.0])
        for name, rho in zip("ABC", (100.0, rho_b, rho_c), strict=True):
            _bus(net, name, 4.0, rho)
        _line(net, "A", "B", 1e6, None, rho=1e-3)
        _line(net, "B", "C", 0.1, 1e-6, rho=rho_line)
        gi.create_source(name="Q", bus="A", values={50.0: 1000.0}, network=net)
        gi.create_fault(name="F", bus="B", network=net, scalings={50.0: 1.0})
        _solved(net)
        return _estimate(net)[0]

    assert change(*stations, line) == pytest.approx(change(expected, expected, expected), rel=1e-6)


@pytest.mark.parametrize("frequencies, chosen", [
    ([50.0], 50.0), ([250.0, 50.0, 150.0], 50.0), ([0.0, 50.0], 50.0), ([0.0, 16.7, 50.0], 16.7), ([0.0], 0.0)])
def test_the_lowest_alternating_frequency_counts(frequencies, chosen):
    """With the frequency the shields' impedance rises, and fewer electrodes take part."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        net = _row([4.0, 4.0, 4.0], [1.0, 0.05], [0.3, 0.02], frequencies=frequencies)
    assert _solved(net)
    assert SoilCoupling(net.electrical_network).frequency == chosen


def test_a_station_without_an_electrode_neither_counts_nor_is_named():
    """A joint 10 m from the fault has no electrode: the way goes through it, a current does not leave it."""
    net = _row([1.0, 4.0, None, 4.0], [1.0, 0.01, 0.04], [0.3, 0.01, 0.01])
    record, = _solved(net)
    assert ("bus", "C") not in record.elements and ("bus", "D") in record.elements
    direct = _row([1.0, 4.0, 4.0], [1.0, 0.05], [0.3, 0.02])
    _solved(direct)
    assert _estimate(net) == pytest.approx(_estimate(direct), rel=1e-6)


@pytest.mark.parametrize("shield, of_z, of_u", [
    (0.002 + 0.001j, 0.11, 0.15), (0.005 + 0.0065j, 0.02, 0.08), (0.05 + 0.065j, 0.001, 0.005)])
def test_of_many_electrodes_the_leading_ones_stand_for_all(shield, of_z, of_u):
    """
    300 stations 100 m apart, 100 of them in every pair that is added up: the
    result is close to the double sum over all, written out here. The usual
    shield keeps the current near the fault; one of a tenth and a thirtieth
    of its impedance spreads it over the network.
    """
    count, metres, own = 300, 100.0, 120
    net = gi.create_network(name="feeder", frequencies=[50.0])
    for k in range(count):
        _bus(net, f"S{k}", 10.0 + k % 7)
    for k in range(count - 1):
        _line(net, f"S{k}", f"S{k + 1}", metres / 1000, shield)
    gi.create_source(name="Q", bus="S0", values={50.0: 1000.0}, network=net)
    gi.create_fault(name="F", bus=f"S{own}", network=net, scalings={50.0: 1.0})
    _solved(net)
    electrical = net.electrical_network
    _, admittance = electrical.grounding_shunts(50.0)
    response = np.linalg.inv(electrical.earthing_admittance_matrix(50.0))[:, own]
    potentials = electrical.u_vectors[50.0]
    ways = metres * np.abs(np.subtract.outer(np.arange(count), np.arange(count)))
    np.fill_diagonal(ways, np.inf)
    raised = (admittance * response) @ (AT_ONE_METRE / ways)
    exact = [abs(1 + raised @ (admittance * values) / values[own]) - 1 for values in (response, potentials)]
    z, u = _estimate(net)
    assert exact[0] > 0.04
    assert z == pytest.approx(exact[0], rel=of_z)
    assert u == pytest.approx(exact[1], abs=of_u * exact[0])


def test_every_pair_with_a_leading_electrode_is_added_up(monkeypatch):
    """
    Three leading electrodes of eight, pair by pair: those with at least one
    of the three count as they are, all others together the ratio of the
    currents times the pairs of one of the three and one of the others.
    """
    net = _row([1.0, 8.0, 5.0, 9.0, 4.0, 7.0, 6.0, 3.0], (0.2, 0.05, 0.1, 0.08, 0.06, 0.1, 0.09),
               [0.3 + 0.2j, 0.4 + 0.3j, 0.2 + 0.1j, 0.5 + 0.3j, 0.3 + 0.4j, 0.6 + 0.2j, 0.2 + 0.2j],
               coupling=0.1 + 0.2j, fault="D")
    _solved(net)
    electrical = net.electrical_network
    mutual = SoilCoupling(electrical).mutual_resistances(np.arange(8)).astype(float)
    _, admittance = electrical.grounding_shunts(50.0)
    response, potentials = electrical.earthing_responses[50.0], electrical.u_vectors[50.0]
    shares, currents = admittance * response, admittance * potentials
    leading = sorted(range(8), key=lambda k: -abs(shares[k]))[:3]
    ratio = sum(abs(shares[k]) for k in range(8) if k not in leading) / sum(abs(shares[k]) for k in leading)
    expected = []
    for other, values in ((shares, response), (currents, potentials)):
        added = mixed = 0.0
        for i in range(8):
            for j in range(8):
                pair = shares[i] * mutual[i, j] * other[j]
                added += pair * (i in leading or j in leading)
                mixed += pair * (i in leading and j not in leading)
        expected.append(abs(1 + (added + ratio * mixed) / values[3]) - 1)
    everything = _estimate(net)
    monkeypatch.setattr(_proximity, "_LEADING", 3)
    assert _estimate(net) == pytest.approx(expected, rel=1e-6)
    assert abs(expected[0] / everything[0] - 1) > 0.01


# --------------------------------------------------------------------------
# networks of the usual kind: nothing that matters stays without a word
# --------------------------------------------------------------------------


class _Town(NamedTuple):
    network: gi.Network
    mutual: np.ndarray  # rho / (2 pi d) between the electrodes, by the way a mole would take


@functools.cache
def _town(seed: int) -> _Town:
    """
    Stations at random places, joined to a tree of cables and now and then an overhead line without earth wire.

    An electrode has the resistance of a ring of 2.5 m radius with four rods,
    0.087 Ohm per Ohm m, the substation that of a mesh of 50 m by 100 m. A
    line is 5 to 70 % longer than the straight way. A fault at every station.
    """
    rng = np.random.default_rng([20261228, seed])
    count, spacing = int(rng.integers(4, 21)), 10 ** rng.uniform(math.log10(60), math.log10(1200))
    rho, side = float(rng.choice([30.0, 100.0, 400.0, 1000.0])), spacing * math.sqrt(count)
    xy = np.vstack([[side / 2, -0.3 * side - 50.0], rng.uniform(0, side, (count, 2))])
    distance = np.hypot(*(xy[:, None] - xy[None, :]).T)
    names = ["UW"] + [f"S{k}" for k in range(1, count + 1)]
    net = gi.create_network(name=f"town {seed}", frequencies=[50.0])
    for name in names:
        _bus(net, name, rho * (0.0066 if name == "UW" else 0.087 * rng.uniform(0.7, 1.4)), rho)
    tree = minimum_spanning_tree(np.triu(distance)).tocoo()
    for start, end, metres in zip(tree.row, tree.col, tree.data, strict=True):
        km = max(metres, 1.0) / 1000 * rng.uniform(1.05, 1.7)
        shield, _, coupling = CONDUCTORS[str(rng.choice(["16 mm2", "25 mm2", "35 mm2"]))]
        if rng.random() < 0.08:
            shield, coupling = math.nan, 0.0
        _line(net, names[start], names[end], km, None if math.isnan(abs(shield)) else shield * km, coupling * km, rho)
    gi.create_source(name="Q", bus="UW", values={50.0: 1000.0}, network=net)
    for name in names:
        gi.create_fault(name=name, bus=name, network=net, scalings={50.0: 1.0})
    np.fill_diagonal(distance, np.inf)
    return _Town(net, rho / (2 * math.pi * np.maximum(distance, 5.0)))


TOWNS = range(40)


def test_no_influence_that_matters_stays_without_a_word():
    """Where the coupled solution moves Z_E or U_E by 5 % or more, there is a message; most of the harmless have none."""
    matters, harmless = [], []
    for seed in TOWNS:
        net, mutual = _town(seed)
        for bus in list(net.buses)[1:]:
            said, true = bool(_solved(net, bus)), max(map(abs, _coupled(net, mutual, bus)))
            if true >= 0.05:
                matters.append(said)
            elif true < 0.02:
                harmless.append(said)
    assert len(matters) > 100 and len(harmless) > 100
    assert all(matters)
    assert sum(harmless) < 0.3 * len(harmless)


def test_the_electrodes_that_are_not_named_change_next_to_nothing():
    """
    What a field program is to calculate together: leave all other electrodes
    out of the double sum, and neither Z_E nor U_E moves by more than 0.25 %.
    """
    named, all_of_them = 0, 0
    for seed in TOWNS:
        net = _town(seed).network
        for bus in list(net.buses)[1::3]:
            for record in _solved(net, bus):
                electrical = net.electrical_network
                soil, rows = SoilCoupling(electrical), np.arange(electrical.num_buses)
                group = np.array([electrical.bus_indices[name] for kind, name in record.elements if kind == "bus"])
                _, admittance = electrical.grounding_shunts(50.0)
                shares = admittance * electrical.earthing_responses[50.0]
                own, mutual = electrical.bus_indices[bus], soil.mutual_resistances(rows)
                for values in (electrical.earthing_responses[50.0], electrical.u_vectors[50.0]):
                    full, part = (shares[among] @ mutual[np.ix_(among, among)] @ (admittance * values)[among]
                                  for among in (rows, group))
                    assert abs(full - part) <= 0.0025 * abs(values[own]) * (1 + 1e-6)
                named, all_of_them = named + group.size, all_of_them + rows.size
    assert 0 < named < 0.9 * all_of_them


# --------------------------------------------------------------------------
# what the message says
# --------------------------------------------------------------------------

@pytest.mark.parametrize("metres, severity", [
    (20.0, "warning"), (79.0, "warning"), (80.0, "info"), (198.0, "info"), (200.0, None), (1000.0, None)])
def test_recorded_from_2_percent_and_a_warning_from_5(metres, severity):
    """Two electrodes of 4 Ohm on one shield share the current: Z_E rises by M / 4 Ohm, 5 % at 79.6 m, 2 % at 198.9 m."""
    net = _row([4.0, 4.0, 4.0], [1e6, metres / 1000], [None, 1e-6])
    if severity == "warning":
        with pytest.warns(gi.ModelAssumptionWarning) as caught:
            gi.run_fault(net, "F")
        assert [(w.message.code, w.filename) for w in caught] == [(CODE, __file__)]
    else:
        gi.run_fault(net, "F")  # a warning would fail the test
    records = [record for record in net.results["F"].diagnostics if record.code == CODE]
    assert [record.severity for record in records] == [severity] * (severity is not None)
    assert _estimate(net)[0] == pytest.approx(AT_ONE_METRE / metres / 4.0, rel=1e-3)


def test_the_message_of_run_fault():
    """
    Three electrodes of 4 Ohm on one shield at 0, 50 and 150 m carry a third
    each; Z_E rises by (1/50 + 1/100 + 1/150) / 6 * 15.9 Ohm m / 1 Ohm = 9.7 %.
    C has the closest neighbours, D the farthest.
    """
    assert (1 / 50 + 1 / 100 + 1 / 150) / 6 * AT_ONE_METRE == pytest.approx(0.0973, abs=1e-4)
    record, = _solved(_row([4.0] * 4, [1e6, 0.05, 0.1], [None, 1e-6, 1e-6]))
    assert record.message == (
        "Fault 'F': the electrodes at 'C', 'B', 'D' stand so close together that the current of each raises the "
        "potential at the others. The network leaves this out; by an estimate, Z_E is about 10 % higher and U_E about "
        "10 % higher. Let groundfield calculate these electrodes together and enter their coupling "
        "(groundinsight.integrations.groundfield.adapt).")
    assert record.elements == [("fault", "F"), ("bus", "C"), ("bus", "B"), ("bus", "D")]
    assert record.category == "ModelAssumptionWarning"


def test_a_long_list_of_electrodes_is_cut_short_in_the_text_only():
    record, = _solved(_row([4.0] * 9, [1e6] + [0.05] * 7, [None] + [1e-6] * 7))
    names = [name for kind, name in record.elements if kind == "bus"]
    assert sorted(names) == list("BCDEFGHI")
    assert f"at {', '.join(map(repr, names[:5]))} and 3 more stand" in record.message


def test_a_neighbour_on_the_way_back_lowers_the_potential():
    """
    30 m next to the feeding station, joined by a poor shield: the current
    that enters the soil at B leaves it at A, and A lowers the potential of B.
    Z_E is higher all the same.
    """
    net = _row([0.5, 2.0], [0.03], [4.0])
    record, = _solved(net)
    exact = _coupled(net, AT_ONE_METRE / 30.0 * (1 - np.eye(2)))
    assert exact[0] > 0.1 and exact[1] < -0.1
    assert np.sign(_estimate(net)).tolist() == [1.0, -1.0]
    assert re.search(r"Z_E is about \d+ % higher and U_E about \d+ % lower\.", record.message)


@pytest.mark.parametrize("value, words", [
    (0.004, "practically the same"), (-0.004, "practically the same"), (0.006, "up to about 1 % higher (at 'B')"),
    (-0.2, "up to about 20 % lower (at 'B')"), (1.0, "up to about 100 % higher (at 'B')")])
def test_a_change_in_words(value, words):
    assert _proximity._change(value, "up to ", " (at 'B')") == words


def test_a_fault_at_the_feeding_station_has_no_potential_to_speak_of():
    net = _row([4.0, 4.0], [0.03], [0.01], fault="A")
    record, = _solved(net)
    assert net.res_fault("F")["EPR_fault_V"][0] == 0.0
    assert "by an estimate, Z_E is about 13 % higher. Let groundfield" in record.message


# --------------------------------------------------------------------------
# all fault locations in one call
# --------------------------------------------------------------------------


def test_the_message_of_the_sweep():
    """
    One warning for all locations, attributed to the line that called the
    sweep. B is 30 m from the feeding station A, C a kilometre: its estimate
    is below 2 %. At A nothing raises the potential, so B is the largest.
    """
    net = _row([0.5, 2.0, 2.0], [0.03, 1.0], [4.0, 4.0])
    with pytest.warns(gi.ModelAssumptionWarning) as caught:
        sweep = gi.run_fault_sweep(net)
    assert [(w.message.code, w.filename) for w in caught] == [(CODE, __file__)]
    record, = (record for record in sweep.diagnostics if record.code == CODE)
    assert (record.severity, record.elements) == ("warning", [("bus", "A"), ("bus", "B")])
    assert record.message == str(caught[0].message) == (
        "For a fault at 'A', 'B' (2 of 3 locations) the electrodes stand so close together that the current of each "
        "raises the potential at the others. The network leaves this out; by an estimate, Z_E is up to about 13 % "
        "higher (at 'B') and U_E up to about 12 % lower (at 'B'). Let groundfield calculate these electrodes together "
        "and enter their coupling (groundinsight.integrations.groundfield.adapt).")


def _swept(monkeypatch, net: gi.Network, **arguments) -> Dict[str, List[float]]:
    """What the sweep estimates for every location, before it is put into words."""
    caught: Dict[str, List[float]] = {}
    with monkeypatch.context() as patch, warnings.catch_warnings():
        warnings.simplefilter("ignore")
        patch.setattr(fault_sweep, "report_proximity_at",
                      lambda names, changes: caught.update(zip(names, changes.tolist(), strict=True)))
        gi.run_fault_sweep(net, **arguments)
    return caught


def _said_by_the_sweep(net: gi.Network) -> List[gi.Diagnostic]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return [record for record in gi.run_fault_sweep(net).diagnostics if record.code == CODE]


@pytest.mark.parametrize("seed", TOWNS[:12])
def test_the_sweep_says_once_what_run_fault_says_at_every_location(seed, monkeypatch):
    net = _town(seed).network
    single = {bus: _solved(net, bus) for bus in net.buses}
    estimates = {}
    for bus in net.buses:
        _solved(net, bus)
        estimates[bus] = _estimate(net, bus)
    swept = _swept(monkeypatch, net)
    assert list(swept) == list(net.buses)
    for bus, expected in estimates.items():
        assert swept[bus] == pytest.approx(expected, rel=1e-6, abs=1e-9, nan_ok=True), bus

    concerned = [bus for bus, records in single.items() if records]
    records = _said_by_the_sweep(net)
    assert [record.elements for record in records] == ([[("bus", bus) for bus in concerned]] if concerned else [])
    for record in records:
        assert record.severity == max(records[0].severity for records in single.values() if records)
        assert f"({len(concerned)} of {len(net.buses)} locations)" in record.message
        for place, quantity in enumerate(("Z_E is", "U_E")):
            values = {bus: estimates[bus][place] for bus in concerned if not math.isnan(estimates[bus][place])}
            largest = max(values, key=lambda bus: abs(values[bus]))
            size = f"about {round(100 * abs(values[largest]))} % {'higher' if values[largest] > 0 else 'lower'}"
            if round(100 * abs(values[largest])):
                assert f"{quantity} up to {size} (at '{largest}')" in record.message


@pytest.mark.parametrize("levels", [False, True], ids=["one system", "voltage levels"])
@pytest.mark.parametrize("seed", range(0, 60, 3))
def test_the_sweep_estimates_the_same_in_networks_with_everything(seed, levels, monkeypatch):
    """
    Voltage sources, islands, stations without electrode or switched off,
    broken screens, trenches: the same numbers as from ``run_fault``, no
    message where Z_E is not defined, and no warning from numpy on the way.
    """
    net, scalings, level = _random_networks.network(seed, levels)
    with np.errstate(all="raise", under="ignore"):
        try:
            swept = _swept(monkeypatch, net, buses=net.buses, scalings=scalings, voltage_level=level)
        except ValueError as exc:
            assert str(exc).startswith("No fault location has a solution.")
            swept = {}
    for bus, estimate in swept.items():
        gi.create_fault(name=bus, bus=bus, scalings=scalings, voltage_level=level, network=net)
        records = _solved(net, bus)
        electrical = net.electrical_network
        soil = SoilCoupling(electrical)
        if electrical.earthing_responses.get(soil.frequency) is None:
            assert not records and np.isnan(estimate).all()
            continue
        assert estimate[0] == pytest.approx(_estimate(net, bus)[0], rel=1e-6, abs=1e-9)
        potentials = np.abs(electrical.u_vectors[soil.frequency])
        if potentials[electrical.bus_indices[bus]] > 1e-6 * potentials.max():
            assert estimate[1] == pytest.approx(_estimate(net, bus)[1], rel=1e-6, abs=1e-6)


def _ring(count: int, *, mixed: bool, shield: complex = 0.05 + 0.065j) -> gi.Network:
    """A ring of stations 100 m apart whose buses are created along it or in any order; a source at S0."""
    net = gi.create_network(name="ring", frequencies=[50.0])
    order = np.random.default_rng(1).permutation(count) if mixed else np.arange(count)
    for k in order.tolist():
        _bus(net, f"S{k}", 10.0 + k % 7)
    for k in range(count):
        _line(net, f"S{k}", f"S{(k + 1) % count}", 0.1, shield)
    gi.create_source(name="Q", bus="S0", values={50.0: 1000.0}, network=net)
    return net


def test_neither_the_order_of_the_buses_nor_the_memory_shows_in_the_numbers(monkeypatch):
    """300 stations, five blocks: created in any order, kept or calculated anew, in one go or row by row."""
    expected = _swept(monkeypatch, _ring(300, mixed=False))
    monkeypatch.setattr(_proximity, "_KEPT", 40_000)
    monkeypatch.setattr(_proximity, "_AT_ONCE", 300)
    found = _swept(monkeypatch, _ring(300, mixed=True))
    assert sorted(found) == sorted(expected)
    assert np.array([found[bus] for bus in expected]) == pytest.approx(
        np.array(list(expected.values())), rel=1e-6, abs=1e-9, nan_ok=True)


def test_the_way_from_an_electrode_is_calculated_about_once(monkeypatch):
    """
    Locations in one block share the electrodes that count if they are
    neighbours. Taken in the order of 600 buses created at random, the 64 of
    a block would need nearly all rows of the network, block after block.
    """
    rows = []
    calculated = _proximity.dijkstra
    monkeypatch.setattr(_proximity, "dijkstra", lambda *args, indices, **kwargs: (
        rows.append(len(indices)), calculated(*args, indices=indices, **kwargs))[1])
    monkeypatch.setattr(_proximity, "_KEPT", 200 * 600)
    _swept(monkeypatch, _ring(600, mixed=True))
    assert 600 < sum(rows) < 4 * 600  # not all are kept


def test_the_walk_along_the_lines_visits_every_part_of_the_network():
    """Two rings, a pair and two lonely stations: each electrode once, neighbours in a ring next to each other."""
    net = _ring(20, mixed=True)
    for name in ("P1", "P2", "X", "Y", *(f"R{k}" for k in range(9))):
        _bus(net, name, 5.0)
    _line(net, "P2", "P1", 0.1, 0.1)
    for k in range(9):
        _line(net, f"R{k}", f"R{(k + 1) % 9}", 0.1, 0.1)
    gi.create_fault(name="F", bus="S5", network=net, scalings={50.0: 1.0})
    _solved(net)
    electrical = net.electrical_network
    names = [name for name in electrical.bus_indices if name != "S7"]
    walk = SoilCoupling(electrical).neighbours_together(np.array([electrical.bus_indices[name] for name in names]))
    assert sorted(walk.tolist()) == list(range(len(names)))
    place = {names[k]: position for position, k in enumerate(walk.tolist())}
    assert abs(place["P1"] - place["P2"]) == 1
    for ring in (["S8", *(f"S{k % 20}" for k in range(9, 27))], [f"R{k}" for k in range(9)]):
        apart = [abs(place[a] - place[b]) for a, b in zip(ring, ring[1:], strict=False)]
        assert sum(steps == 1 for steps in apart) >= len(apart) - 1


# --------------------------------------------------------------------------
# studies and searches, which solve many faults one after the other
# --------------------------------------------------------------------------


def _feeder(km: float, count: int = 12) -> gi.Network:
    """A substation and stations on a cable, all of whose electrodes depend on the resistivity."""
    net = gi.create_network(name="feeder", frequencies=[50.0])
    station = gi.BusType(name="station", system_type="station", voltage_level=20.0, impedance_formula="0.05*rho")
    large = gi.BusType(name="large", system_type="substation", voltage_level=110.0, impedance_formula="0.002*rho")
    names = [f"S{number}" for number in range(count + 1)]
    for name in names:
        gi.create_bus(name=name, type=station if name != "S0" else large, network=net, specific_earth_resistance=100.0)
    for start, end in zip(names[:-1], names[1:], strict=True):
        _line(net, start, end, km, (0.2 + 0.3j) * km, (0.05 + 0.25j) * km, phase="0.1 + j*0.1")
    gi.create_source(name="Q", bus="S0", values={50.0: 1000.0}, network=net)
    gi.create_fault(name="F", bus=f"S{count // 2}", scalings={50.0: 1.0}, network=net)
    return net


@pytest.mark.parametrize("search", [
    lambda net, limit: gi.find_max_rho_scaling(net, "F", list(net.buses), limit),
    lambda net, limit: gi.find_max_rho_f_scaling(net, list(net.buses), limit, (0.05, 0.0, 0.0, 0.0, 0.0)),
], ids=["rho", "rho and f"])
def test_a_search_says_nothing_about_the_values_it_tries(search):
    """It begins at a thousandth of the resistivity, where the electrodes seem closer together than they are."""
    net = _feeder(0.4)
    assert [record.severity for record in _solved(net)] == ["info"]
    limit = 1.2 * max(bus.uepr for bus in net.results["F"].buses)
    tried = _feeder(0.4)
    for bus in tried.buses.values():
        bus.specific_earth_resistance = 0.1
    assert [record.severity for record in _solved(tried)] == ["warning"]
    search(net, limit)  # a warning would be an error here
    with pytest.warns(gi.ModelAssumptionWarning, match="stand so close together"):
        gi.run_fault(_feeder(0.1), "F")


def _outages(net: gi.Network) -> Tuple[functools.partial, List[contextlib.AbstractContextManager]]:
    """An outage study, and every case of it on its own."""
    scenarios = [gi.Outage(name=name, disabled_branches=[name]) for name in list(net.branches)[1:]]
    return (functools.partial(gi.run_outage_study, net, fault="F", scenarios=scenarios),
            [contextlib.nullcontext(), *(gi.outage_context(net, scenario) for scenario in scenarios)])


@contextlib.contextmanager
def _with_resistivity(net: gi.Network, rho: float):
    """Another resistivity at the buses, that of the lines stays."""
    for bus in net.buses.values():
        bus.specific_earth_resistance = rho
    yield
    for bus in net.buses.values():
        bus.specific_earth_resistance = 100.0


def _resistivities(net: gi.Network) -> Tuple[functools.partial, List[contextlib.AbstractContextManager]]:
    """A parameter sweep, and every case of it on its own."""
    values = [1000.0, 300.0, 100.0, 30.0, 10.0, 3.0]
    points = [gi.SweepPoint(label=f"{rho:g}", bus_rho=dict.fromkeys(net.buses, rho)) for rho in values]
    return (functools.partial(gi.run_sweep, net, fault="F", points=points),
            [_with_resistivity(net, rho) for rho in values])


@pytest.mark.parametrize("study, km, warned", [
    (_outages, 0.1, 12), (_outages, 0.2, 6), (_outages, 0.4, 0),
    (_resistivities, 0.1, 6), (_resistivities, 0.25, 5), (_resistivities, 5.0, 0),
])
def test_a_study_warns_once_for_its_most_affected_case(study, km, warned):
    """The message is the one ``run_fault`` has for that case, with the number of cases that would have warned."""
    net = _feeder(km)
    run, cases = study(net)
    alone = []
    for case in cases:
        with case:
            said = _solved(net)
            alone.append((abs(_estimate(net)[0]), said))
    assert sum(record.severity == "warning" for _, said in alone for record in said) == warned
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        run()
    raised = [entry for entry in caught if getattr(entry.message, "code", None) == CODE]
    assert len(raised) == bool(warned)
    if warned:
        [largest] = max(alone, key=lambda case: case[0])[1]
        assert str(raised[0].message) == (
            f"{largest.message} Z_E changes by 5 % or more in {warned} case(s) of the study; this is the largest change."
        )
        assert list(raised[0].message.elements) == largest.elements
        assert raised[0].filename == __file__


def test_the_result_of_a_case_keeps_its_own_record():
    """A finished outage study leaves the solution of its last scenario in the network, with everything said."""
    net = _feeder(0.1)
    scenarios = [gi.Outage(name="end", disabled_branches=[list(net.branches)[-1]])]
    with gi.outage_context(net, scenarios[0]):
        alone = _solved(net)
    with pytest.warns(gi.ModelAssumptionWarning, match=r"in 2 case\(s\) of the study"):
        gi.run_outage_study(net, fault="F", scenarios=scenarios)
    assert [record for record in net.results["F"].diagnostics if record.code == CODE] == alone
    assert [record.severity for record in alone] == ["warning"]


def test_a_study_that_fails_says_nothing_and_the_next_fault_does():
    """The report belongs to the end of a study; the way there must not swallow the next one."""
    net = _feeder(0.1)
    scenarios = [gi.Outage(name="unknown", disabled_branches=["no such line"])]
    with pytest.raises(ValueError, match="unknown branches"):
        gi.run_outage_study(net, fault="F", scenarios=scenarios, on_error="raise")
    with pytest.warns(gi.ModelAssumptionWarning, match="stand so close together"):
        gi.run_fault(net, "F")


# --------------------------------------------------------------------------
# special networks
# --------------------------------------------------------------------------


def test_a_voltage_source_does_not_enter_the_estimate_of_the_earthing_impedance():
    """Z_E is that of the earthing network alone: the loop of a voltage source is no part of it."""
    net = _row([1.0, 4.0, 6.0], [0.3, 0.05], [0.3, 0.05])
    _solved(net)
    expected = _estimate(net)[0]
    del net.sources["Q"]
    gi.create_voltage_source(name="Q", bus="A", voltage={50.0: 11547.0}, source_impedance={50.0: 0.1 + 0.4j},
                             network=net)
    _solved(net)
    assert net.electrical_network.thevenin_loop_admittances(50.0)
    assert _estimate(net)[0] == pytest.approx(expected, rel=1e-9)


@pytest.mark.parametrize("build", [
    lambda: _row([4.0], [], [], fault="A"),
    lambda: _row([4.0, None, None], [0.01, 0.01], [0.1, 0.1], fault="C"),
], ids=["one station", "one electrode"])
def test_a_single_electrode_has_nothing_to_influence(build, monkeypatch):
    net = build()
    with np.errstate(all="raise"):
        assert not _solved(net)
        assert _estimate(net)[0] == 0.0
        assert all(values[0] == 0.0 for values in _swept(monkeypatch, net).values())


def test_stations_that_no_line_joins_are_far_apart(monkeypatch):
    net = _row([4.0, 4.0], [0.01], [0.1])
    net.branches.clear()
    assert not _solved(net)
    assert _estimate(net)[0] == 0.0


def test_nothing_is_estimated_where_the_earthing_impedance_is_not_defined(monkeypatch):
    """C has no electrode and hangs on a line without earth wire. A and B influence each other, but not Z_E at C."""
    net = _row([1.0, 4.0, None], [0.02, 0.01], [0.3, None], source=None, fault="C")
    gi.create_voltage_source(name="Q", bus="A", voltage={50.0: 11547.0}, source_impedance={50.0: 0.1 + 0.4j},
                             network=net)
    with np.errstate(all="raise"):  # no 0/0 to get there either
        assert np.isnan(_swept(monkeypatch, net, buses=["C"])["C"]).all()
    assert not _said_by_the_sweep(net)
    monkeypatch.setattr(SoilCoupling, "changes", None)  # nobody asks for them
    assert not _solved(net)
    assert "EARTHING_IMPEDANCE_UNDEFINED" in {record.code for record in net.results["F"].diagnostics}


# --------------------------------------------------------------------------
# the coupled solution another way, and the field in layered soil
# --------------------------------------------------------------------------


def _joined_by_the_soil(net: gi.Network, resistances: np.ndarray) -> gi.Network:
    """
    The network whose electrodes have a full matrix of resistances, as an ordinary network.

    With ``Y`` its inverse, every electrode is one of ``1 / sum_j Y_ij`` to
    remote earth and every pair a branch of ``-1 / Y_ij`` through the soil.
    """
    names, admittance = list(net.electrical_network.bus_indices), np.linalg.inv(resistances)
    joined = net.model_copy(deep=True)
    for name, to_earth in zip(names, admittance.sum(axis=1), strict=True):
        joined.buses[name].type = gi.BusType(name=f"station {name}, adapted", system_type="station",
                                             voltage_level=20.0, impedance_formula=_formula(1 / to_earth))
    for i, j in zip(*np.triu_indices(len(names), 1), strict=True):
        _line(joined, names[i], names[j], 0.001, -1 / admittance[i, j], phase="nan")
    return joined


@pytest.mark.parametrize("fault", list("BCD"))
def test_the_coupled_solution_is_that_of_a_network_with_branches_through_the_soil(fault):
    """What this file measures the estimate by, solved by ``run_fault`` itself."""
    net = _row([0.5, 4.0, 7.0, 5.0], (0.1, 0.06, 0.09), [0.2 + 0.1j, 0.15 + 0.1j, None], coupling=0.05 + 0.1j,
               fault=fault)
    _solved(net)
    places = {"A": (0.0, 0.0), "B": (90.0, 0.0), "C": (120.0, 40.0), "D": (60.0, 70.0)}
    mutual = _mutual(net, places, 100.0)
    own, _ = net.electrical_network.grounding_shunts(50.0)
    z, u = _coupled(net, mutual)
    joined = _joined_by_the_soil(net, np.diag(own.real) + mutual)
    _solved(joined)
    apart, together = (network.res_fault("F").row(0, named=True) for network in (net, joined))
    assert max(abs(z), abs(u)) > 0.02
    assert together["Z_E_Ohm"] / apart["Z_E_Ohm"] - 1 == pytest.approx(z, rel=1e-6, abs=1e-9)
    assert together["EPR_fault_V"] / apart["EPR_fault_V"] - 1 == pytest.approx(u, rel=1e-6, abs=1e-9)


@pytest.mark.groundfield
@pytest.mark.parametrize("metres, tolerance", [(25.0, 0.1), (50.0, 0.03), (100.0, 0.01), (200.0, 0.01), (400.0, 0.01)])
def test_a_station_with_five_houses_against_groundfield(metres, tolerance):
    """
    Along a street in soil of 100 Ohm m on 500 Ohm m below 2 m: groundfield
    calculates all self and mutual resistances from the field. The network
    holds the self resistances and the resistivity of the lower layer as that
    of its cables; the estimate finds the rest by itself.
    """
    gf = pytest.importorskip("groundfield")
    from groundinsight.integrations.groundfield import add_electrode

    world = gf.create_world(soil=gf.TwoLayerSoil(rho_1=100.0, rho_2=500.0, h_1=2.0))
    names = "ABCDEF"
    for place, name in enumerate(names):
        add_electrode(world, "foundation" if place else "ring", name=name, position=(place * metres, 0.0))
    engine = gf.create_engine(frequencies=[50.0], segment_length=1.0)
    resistances = np.real(gf.solve_mutual_matrix(world, engine, list(names)))
    net = _row(np.diag(resistances).tolist(), [metres / 1000] * 5, [0.2 * metres / 1000] * 5, rho=500.0)
    _solved(net)
    exact = _coupled(net, resistances - np.diag(np.diag(resistances)))
    assert exact[0] > 0.05
    assert _estimate(net) == pytest.approx(exact, rel=tolerance)
