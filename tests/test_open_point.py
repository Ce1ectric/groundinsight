# tests/test_open_point.py
"""
Two substations and the open point between their feeders.

A medium-voltage ring is run open: a switch that is normally open separates
the feeders of two substations. An earth fault is then fed from one side only.
The voltage source of the other substation carries no fault current, and the
electrodes there stay at zero, because no active element joins the two earthing
systems. Up to 2026.12.1 ``run_fault`` closed the loop of such a source all the
same, with ``1/Z_src`` between its substation and the fault, and part of the
fault current returned through the separated earthing system. On the network
below the potential at the fault came out 26 % too low (1344 V instead of
1822 V), and the substation beyond the open point rose to 149 V.

Second methods: the reference solver ``tests/_reference_mna.py``, the network
without the source beyond the open point, and for the studies the direct solve
of the network as switched.
"""

from __future__ import annotations

import pytest

import groundinsight as gi
from tests import _reference_mna as ref

FREQUENCIES = (50.0, 250.0)
TOLERANCE = 1e-10

_LIBRARY = gi.standard_branch_types()
CABLES = [_LIBRARY[f"NA2XS(F)2Y 1x{size} 12/20 kV"] for size in ("95RM/16", "150RM/25", "500RM/35")]
#: No earth wire: joins the phase conductors of its ends, not their earthing.
OVERHEAD = _LIBRARY["70-AL1/11-ST1A 10 kV overhead line, no earth wire"]

#: Electrodes in Ohm, from substation to substation; the open point is between C and D.
STATIONS = {"UW1": 0.3, "A": 5.0, "B": 5.0, "C": 5.0, "D": 5.0, "E": 5.0, "UW2": 0.4}
LEFT, RIGHT = {"UW1", "A", "B", "C"}, {"D", "E", "UW2"}


def network(*, sources=("Q1", "Q2"), is_open=True, across=CABLES[1], earthed=True) -> gi.Network:
    """
    A chain of stations between two substations, each with a voltage source.

    Parameters
    ----------
    sources : sequence of str
        ``"Q1"`` at ``UW1``, ``"Q2"`` at ``UW2``.
    is_open : bool
        Whether the branch ``"open point"`` is inactive.
    across : gi.BranchType
        Its type.
    earthed : bool
        ``False`` leaves the stations beyond the open point without electrodes.
    """
    net = gi.create_network(name="open ring", frequencies=list(FREQUENCIES))
    for name, ohm in STATIONS.items():
        ohm = str(ohm) if earthed or name in LEFT else "nan"
        kind = gi.BusType(name=f"station {ohm}", system_type="station", voltage_level=20.0, impedance_formula=ohm)
        gi.create_bus(name=name, type=kind, network=net)
    names = list(STATIONS)
    for k, (start, end) in enumerate(zip(names, names[1:], strict=False)):
        crossing = (start, end) == ("C", "D")
        gi.create_branch(name="open point" if crossing else f"K{k}", type=across if crossing else CABLES[k % 3],
                         from_bus=start, to_bus=end, length=1.5, network=net)
    net.branches["open point"].active = not is_open
    for name, bus, z in (("Q1", "UW1", 0.5 + 2.0j), ("Q2", "UW2", 0.8 + 3.0j)):
        if name in sources:
            gi.create_voltage_source(name=name, bus=bus, voltage={50.0: 11547.0, 250.0: 200.0}, network=net,
                                     source_impedance={f: complex(z.real, z.imag * f / 50.0) for f in FREQUENCIES})
    for bus in ("B", "E"):
        gi.create_fault(name=f"at {bus}", bus=bus, network=net)
    return net


def solve(net, fault):
    """Potentials and shield currents of ``run_fault`` per frequency, in one mapping."""
    result = gi.run_fault(net, fault)
    return {f: {**{bus.name: complex(bus.uepr_freq[f]) for bus in result.buses},
                **{branch.name: complex(branch.i_s_freq[f]) for branch in result.branches}} for f in FREQUENCIES}


def reference(net, fault, frequency):
    """The same from the reference solver."""
    solved = ref.to_package_frame(ref.solve_package(ref.reference_network(net, frequency, fault)))
    return {**solved["u"], **solved["i_s"]}


def test_the_potentials_are_the_ones_of_the_docstring():
    beside, alone = (solve(network(sources=names), "at B")[50.0] for names in (("Q1", "Q2"), ("Q1",)))
    assert abs(beside["B"]) == pytest.approx(1822.0, abs=0.05) == abs(alone["B"])
    assert beside["UW2"] == 0


@pytest.mark.parametrize("across", [CABLES[1], OVERHEAD], ids=["cable", "line without earth wire"])
def test_the_substation_beyond_the_open_point_takes_no_part(across):
    """Either side in turn on one and the same network, open and closed again."""
    net = network(across=across)
    for fault, own, beyond in (("at B", "Q1", RIGHT), ("at E", "Q2", LEFT), ("at B", "Q1", RIGHT)):
        solved, alone = solve(net, fault), solve(network(sources=(own,), across=across), fault)
        for f in FREQUENCIES:
            assert ref.max_relative_deviation(solved[f], reference(net, fault, f)) <= TOLERANCE
            assert ref.max_relative_deviation(solved[f], alone[f]) <= TOLERANCE
            assert not any(solved[f][bus] for bus in beyond)
    net.branches["open point"].active = True
    closed = solve(net, "at B")
    for f in FREQUENCIES:
        assert ref.max_relative_deviation(closed[f], reference(net, "at B", f)) <= TOLERANCE
        assert all(closed[f][bus] for bus in RIGHT)


def test_a_station_out_of_service_opens_the_ring_as_well():
    net = network(is_open=False)
    net.buses["D"].active = False
    solved, alone = solve(net, "at B"), solve(network(sources=("Q1",)), "at B")
    for f in FREQUENCIES:
        assert ref.max_relative_deviation({bus: solved[f][bus] for bus in LEFT}, alone[f]) <= TOLERANCE


def test_an_outage_study_switches_the_source_off_with_the_branch():
    """Opening the ring in a scenario, and closing it in the network of the study."""
    outage = gi.Outage(name="open", disabled_branches=["open point"])
    study = gi.run_outage_study(network(is_open=False), fault="at B", scenarios=[outage])
    for label, net in (("base", network(is_open=False)), ("open", network(sources=("Q1",)))):
        gi.run_fault(net, "at B")
        expected = net.res_buses("at B")
        found = study.bus_results[label]
        assert found["bus_name"].to_list() == expected["bus_name"].to_list()
        assert found["EPR_V"].to_list() == pytest.approx(expected["EPR_V"].to_list(), rel=1e-10, abs=1e-9)


@pytest.mark.parametrize("bus", ["B", "UW1"])
def test_the_analyses_see_the_same_network(bus):
    """Impedance and reduction factor, the response to an electrode and the directions at the fault."""
    found = []
    for sources in (("Q1", "Q2"), ("Q1",)):
        net = network(sources=sources)
        result = gi.run_fault(net, "at B")
        response = gi.bus_response(net, fault="at B", bus=bus)
        cuts = gi.analyze_cuts(net, fault="at B", cuts=[gi.Cut(name="ahead", branches=["K2"])])
        found.append([result.reduction_factor.value[50.0], abs(response.voltages(0.5, 50.0)["B"]),
                      abs(response.fault_current(0.5, 50.0)), abs(complex(cuts.z_side["ahead"][50.0]))])
    assert found[0] == pytest.approx(found[1], rel=1e-10)


def test_a_part_beyond_the_open_point_needs_a_path_to_earth_of_its_own():
    """Without electrodes there is nothing that fixes its potential. The loop of
    its source did, by way of the fault; now it is refused as it always was
    with a current source or without any."""
    messages = []
    for sources in (("Q1", "Q2"), ("Q1",)):
        with pytest.raises(ValueError, match="no path to reference earth") as refused:
            gi.run_fault(network(sources=sources, earthed=False), "at B")
        messages.append(str(refused.value))
    assert messages[0] == messages[1]
