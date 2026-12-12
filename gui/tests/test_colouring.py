# gui/tests/test_colouring.py
"""
The colouring of the plan: pure functions of DTOs, checked against the library.

The plan offers what an earthing engineer reads off it: the types, the
topology (earthing groups, supply areas), the EPR and the currents (into the
earth electrodes and in the shields). The numerical modes are checked a second
way against ``res_buses`` / ``res_branches`` of a twin of the network solved
with ``groundinsight.run_fault`` (the end colours sit at the minimum and
maximum of the frame), the earthing groups against a breadth-first search
written here.
"""

import warnings
from collections import deque

import pytest

import groundinsight as gi
from groundinsight.api import EXAMPLES, ProjectSession, UpdateBranch

from groundinsight_gui.colouring import MODES, NEUTRAL, SCALE, colour, scale_colour


def _session(example="mv_ring"):
    return ProjectSession.from_example(example)


def _solved(session, fault):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return session.solve(fault)


def test_the_plan_offers_types_topology_epr_and_currents():
    assert MODES == ("type", "group", "supply_area", "epr", "currents")
    # What was offered before and is not any more is refused like any unknown mode.
    for gone in ("voltage_level", "infeed_fault", "u_touch", "i_branch", "util_epr", "util_touch",
                 "util_thermal", "characteristic", "diagnostics"):
        with pytest.raises(ValueError, match="unknown colouring"):
            colour(gone, _session("minimal").diagram())


@pytest.mark.parametrize("mode", MODES)
def test_every_mode_colours_every_element(mode):
    session = _session()
    result = _solved(session, "F1")
    out = colour(mode, session.diagram(), result=result)
    assert set(out.nodes) == {f"b{i:02d}" for i in range(1, 21)}
    assert set(out.edges) == set(session.network.branches)
    assert all(c.startswith("#") and len(c) == 7 for c in [*out.nodes.values(), *out.edges.values()])


def test_the_scale_runs_from_the_smallest_to_the_largest_epr():
    session = _session()
    result = _solved(session, "F1")
    out = colour("epr", session.diagram(), result=result)
    twin = EXAMPLES["mv_ring"]()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        gi.run_fault(twin, "F1")
    frame = twin.res_buses("F1").filter(twin.res_buses("F1")["frequency_Hz"].is_null())
    epr = dict(zip(frame["bus_name"], frame["EPR_V"], strict=True))
    low, high, unit = out.scale
    assert (low, high, unit) == (min(epr.values()), max(epr.values()), "V")
    assert out.nodes[max(epr, key=epr.get)] == SCALE[-1]
    assert out.nodes[min(epr, key=epr.get)] == SCALE[0]


def _twin_currents(example, fault):
    """Second way: RMS electrode and shield currents of the library's own solve."""
    twin = EXAMPLES[example]()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        gi.run_fault(twin, fault)
    buses = twin.res_buses(fault).filter(twin.res_buses(fault)["frequency_Hz"].is_null())
    branches = twin.res_branches(fault).filter(twin.res_branches(fault)["frequency_Hz"].is_null())
    return (dict(zip(buses["bus_name"], buses["I_bus_A"], strict=True)),
            dict(zip(branches["branch_name"], branches["I_branch_A"], strict=True)))


def test_currents_colour_electrodes_and_shields_on_one_scale():
    session = _session()
    result = _solved(session, "F1")
    out = colour("currents", session.diagram(), result=result)
    electrodes, shields = _twin_currents("mv_ring", "F1")
    assert out.node_values == electrodes and out.edge_values == shields
    both = [*electrodes.values(), *shields.values()]
    assert out.scale == (min(both), max(both), "A") and out.unit == "A"
    # One scale for both: the largest current of the network is at the top, whichever element carries it.
    largest_bus, largest_branch = max(electrodes, key=electrodes.get), max(shields, key=shields.get)
    top = out.nodes[largest_bus] if electrodes[largest_bus] > shields[largest_branch] else out.edges[largest_branch]
    assert top == SCALE[-1]
    assert out.nodes[min(electrodes, key=electrodes.get)] != NEUTRAL
    # The tooltip names the quantity by the element: electrode current at a bus, shield current at a branch.
    assert (out.node_quantity, out.edge_quantity) == ("value_i_bus", "value_i_branch")
    epr = colour("epr", session.diagram(), result=result)
    assert (epr.node_quantity, epr.edge_quantity) == ("value_epr", "")


def test_without_a_result_everything_is_neutral():
    session = _session("minimal")
    for mode in ("epr", "currents"):
        out = colour(mode, session.diagram())
        assert out.scale is None and set(out.nodes.values()) | set(out.edges.values()) == {NEUTRAL}
        assert (out.node_values, out.edge_values) == ({}, {})


def _bfs_groups(session):
    """Second way: connected parts over active branches with an earth conductor."""
    net = session.network
    neighbours = {b: [] for b, bus in net.buses.items() if bus.active}
    for branch in net.branches.values():
        if branch.active and branch.type.grounding_conductor:
            neighbours[branch.from_bus].append(branch.to_bus)
            neighbours[branch.to_bus].append(branch.from_bus)
    groups, seen = [], set()
    for start in neighbours:
        if start in seen:
            continue
        part, queue = {start}, deque([start])
        while queue:
            for other in neighbours[queue.popleft()]:
                if other not in part:
                    part.add(other)
                    queue.append(other)
        seen |= part
        groups.append(part)
    return groups


def test_earthing_groups_follow_the_open_branches():
    session = _session()
    assert len(set(colour("group", session.diagram()).nodes.values())) == 1  # the closed ring
    session.apply(UpdateBranch(name="L_05_06", fields={"active": False}))
    session.apply(UpdateBranch(name="L_15_16", fields={"active": False}))
    out = colour("group", session.diagram())
    groups = _bfs_groups(session)
    assert len(groups) == 2 and [e.label for e in out.entries] == ["#1", "#2"]
    for part in groups:
        assert len({out.nodes[b] for b in part}) == 1
    assert out.nodes["b01"] != out.nodes["b10"]


def test_categorical_modes_and_their_legends():
    session = _session()
    out = colour("type", session.diagram())
    labels = [e.label for e in out.entries]
    assert labels[0] == session.network.buses["b01"].type.name
    assert session.network.branches["L_01_02"].type.name in labels
    assert (out.node_quantity, out.edge_quantity) == ("", "")


@pytest.mark.parametrize(("language", "level"), [("de", "0,4 kV"), ("en", "0.4 kV")])
def test_a_voltage_level_in_a_legend_is_written_in_the_language_of_the_page(language, level):
    """Pass 20, A.16: the German legend of the supply areas showed "0.4 kV"."""
    diagram = _session("minimal").diagram()
    branch, bus = diagram.edges[0].name, diagram.nodes[0].name
    area = {"voltage_level_kV": 0.4, "feeding_elements": ["N1"], "buses": [bus], "branches": [branch]}
    out = colour("supply_area", diagram, areas=[area], language=language)
    assert out.entries[0].label == f"{level} · N1"
    assert out.edges[branch] == out.nodes[bus] != NEUTRAL
    # Without a language the legend is English.
    assert colour("supply_area", diagram, areas=[area]).entries[0].label == "0.4 kV · N1"


def test_unknown_modes_are_refused_and_the_scale_has_its_ends():
    with pytest.raises(ValueError, match="unknown colouring"):
        colour("rainbow", _session("minimal").diagram())
    assert scale_colour(0.0) == SCALE[0] and scale_colour(1.0) == SCALE[-1]
    assert scale_colour(-1.0) == SCALE[0] and scale_colour(2.0) == SCALE[-1]


def test_a_numerical_mode_keeps_the_values_it_coloured():
    """The plan writes the value beside the element: the same number that chose the colour."""
    session = _session()
    result = _solved(session, "F1")
    twin = EXAMPLES["mv_ring"]()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        gi.run_fault(twin, "F1")
    buses = twin.res_buses("F1").filter(twin.res_buses("F1")["frequency_Hz"].is_null())
    branches = twin.res_branches("F1").filter(twin.res_branches("F1")["frequency_Hz"].is_null())
    epr = colour("epr", session.diagram(), result=result)
    assert epr.node_values == dict(zip(buses["bus_name"], buses["EPR_V"], strict=True))
    assert (epr.edge_values, epr.unit) == ({}, "V")
    current = colour("currents", session.diagram(), result=result)
    assert current.edge_values == dict(zip(branches["branch_name"], branches["I_branch_A"], strict=True))
    assert current.node_values == dict(zip(buses["bus_name"], buses["I_bus_A"], strict=True))
    assert current.unit == "A"
    # A categorical mode and a mode without its result have no numbers to write.
    assert colour("type", session.diagram()).node_values == {}
    assert colour("epr", session.diagram()).node_values == {}
