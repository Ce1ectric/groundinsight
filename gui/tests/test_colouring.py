# gui/tests/test_colouring.py
"""
The colouring of the plan: pure functions of DTOs, checked against the library.

The numerical modes are checked a second way against ``res_buses`` /
``res_branches`` of a twin of the network solved with ``groundinsight.run_fault``
(the end colours sit at the minimum and maximum of the frame), the earthing
groups against a breadth-first search written here.
"""

import warnings
from collections import deque

import pytest

import groundinsight as gi
from groundinsight.api import EXAMPLES, ProjectSession, UpdateBranch

from groundinsight_gui.colouring import MODES, NEUTRAL, PALETTE, SCALE, colour, scale_colour


def _session(example="mv_ring"):
    return ProjectSession.from_example(example)


def _solved(session, fault):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return session.solve(fault)


@pytest.mark.parametrize("mode", MODES)
def test_every_mode_colours_every_element(mode):
    session = _session()
    result = _solved(session, "F1")
    out = colour(mode, session.diagram(), result=result, check=session.check())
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


def test_branch_currents_colour_the_lines():
    session = _session("minimal")
    result = _solved(session, "fault")
    out = colour("i_branch", session.diagram(), result=result)
    rms = {r["branch_name"]: r["I_branch_A"] for r in result.branches.rows if r["is_rms"]}
    assert out.scale[:2] == (min(rms.values()), max(rms.values()))
    assert set(out.nodes.values()) == {NEUTRAL}


def test_without_a_result_or_touch_factors_everything_is_neutral():
    session = _session("minimal")
    assert colour("epr", session.diagram()).scale is None
    result = _solved(session, "fault")
    out = colour("u_touch", session.diagram(), result=result)  # no characteristic: no U_vT
    assert out.scale is None and set(out.nodes.values()) == {NEUTRAL}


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
    out = colour("infeed_fault", session.diagram())
    assert out.nodes["b01"] == PALETTE[0] and out.nodes["b10"] == PALETTE[5]
    assert [e.label for e in out.entries] == ["legend_infeed", "legend_fault", "legend_other"]
    out = colour("type", session.diagram())
    labels = [e.label for e in out.entries]
    assert labels[0] == session.network.buses["b01"].type.name
    assert session.network.branches["L_01_02"].type.name in labels
    out = colour("voltage_level", session.diagram())
    assert [e.label for e in out.entries] == ["20 kV"]


@pytest.mark.parametrize(("language", "level"), [("de", "0,4 kV"), ("en", "0.4 kV")])
def test_a_voltage_level_in_a_legend_is_written_in_the_language_of_the_page(language, level):
    """Pass 20, A.16: the German legend of the voltage levels showed "0.4 kV"."""
    diagram = _session("minimal").diagram()
    branch, bus = diagram.edges[0].name, diagram.nodes[0].name
    out = colour("voltage_level", diagram, levels={branch: 0.4}, language=language)
    assert level in [e.label for e in out.entries]
    assert out.edges[branch] != NEUTRAL
    area = {"voltage_level_kV": 0.4, "feeding_elements": ["N1"], "buses": [bus], "branches": [branch]}
    out = colour("supply_area", diagram, areas=[area], language=language)
    assert out.entries[0].label == f"{level} · N1"
    # Without a language the legend stays as before (English).
    assert [e.label for e in colour("voltage_level", _session().diagram()).entries] == ["20 kV"]


def test_unknown_modes_are_refused_and_the_scale_has_its_ends():
    with pytest.raises(ValueError, match="unknown colouring"):
        colour("rainbow", _session("minimal").diagram())
    assert scale_colour(0.0) == SCALE[0] and scale_colour(1.0) == SCALE[-1]
    assert scale_colour(-1.0) == SCALE[0] and scale_colour(2.0) == SCALE[-1]


def test_the_thermal_utilisation_colours_branches_and_buses_in_percent():
    """Second way: the assessment of the session against the library's check
    of the standard cable, on the GUI's ramp (green, amber at 100 %, red)."""
    from groundinsight import api
    from groundinsight_gui.colouring import utilisation_colour

    net = gi.create_network(name="thermal", frequencies=[50.0])
    ring = gi.standard_bus_types()["Substation ring 2.5 m, 4 rods 2.5 m"]
    cable = gi.standard_branch_types()["NA2XS(F)2Y 1x95RM/25 12/20 kV"]
    for name in ("A", "B"):
        gi.create_bus(name=name, type=ring, network=net)
    gi.create_branch(name="K", type=cable, from_bus="A", to_bus="B", length=1.0, network=net)
    gi.create_source(name="Q", bus="A", values={50.0: 20000.0}, network=net)
    gi.create_fault(name="F", bus="B", t_k_s=1.0, network=net)
    session = api.ProjectSession(net)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", gi.GroundinsightWarning)
        session.solve("F")
    session.apply(api.SetCriteria(criteria={"r_to_x": 0.1}))
    out = colour("util_thermal", session.diagram(), assessment=session.assessment("F"))
    limits = gi.check_conductor_limits(session.network, "F", 1.0, r_to_x=0.1)
    percent = 100.0 * limits["utilization"][0]
    assert percent > 100.0  # 20 kA for 1 s exceed a 25 mm2 screen
    top = max(150.0, percent)
    assert out.edges == {"K": utilisation_colour(percent, top)}
    assert out.scale == (0.0, top, "%")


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
    current = colour("i_branch", session.diagram(), result=result)
    assert current.edge_values == dict(zip(branches["branch_name"], branches["I_branch_A"], strict=True))
    assert (current.node_values, current.unit) == ({}, "A")
    # A categorical mode and a mode without its result have no numbers to write.
    assert colour("type", session.diagram()).node_values == {}
    assert colour("epr", session.diagram()).node_values == {}


def _rgb(colour_hex):
    return tuple(int(colour_hex[i:i + 2], 16) for i in (1, 3, 5))


def test_a_utilisation_above_the_limit_is_red_however_little_it_exceeds():
    """Pass 20, NO-02: 133 % and 142 % looked amber, like 99 %. Above 100 % is red, darker the more."""
    from groundinsight_gui.colouring import utilisation_colour, utilisation_gradient

    top = 164.3
    below, just, s5, s4, s3 = (utilisation_colour(p, top) for p in (99.9, 100.1, 133.1, 142.1, 164.3))
    r, g, _ = _rgb(below)
    assert g > 0.55 * r  # amber: green is high too
    for exceeded in (just, s5, s4, s3):
        r, g, _ = _rgb(exceeded)
        assert r > 2.5 * g, exceeded  # red: green is low
    assert sum(_rgb(just)) > sum(_rgb(s5)) > sum(_rgb(s4)) > sum(_rgb(s3))  # the more, the darker
    # Second way: the legend steps from amber to red at 100 % of the limit, no blend in between.
    stop = f"{100.0 * 100.0 / top:.1f}%"
    gradient = utilisation_gradient(top)
    assert f"{utilisation_colour(100.0, top)} {stop}" in gradient.lower()
    assert f"{just[:7]}" != utilisation_colour(100.0, top)
    assert f"{utilisation_colour(100.0 + 1e-9, top)} {stop}" in gradient.lower()
