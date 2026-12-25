# gui/tests/test_plan.py
"""
The network plan, driven by NiceGUI's simulated ``User``: event -> command.

The canvas runs in a browser (``tests/test_browser.py`` drives it with a
mouse); here its events are fired directly, as the browser would send them,
and the test checks the command the page applied -- through the session's
history, network and diagram -- and that nothing changed when the library
rejected it. Numbers are compared with the library a second way: a bus
edited in the dialog derives the same impedance as a network built with
``groundinsight`` directly.
"""

import json
import os

import pytest
from nicegui import ui
from nicegui.testing import User

import groundinsight as gi
from groundinsight.api import EXAMPLES, SetFrequencies

from groundinsight_gui.app import AppOptions, build_app
from groundinsight_gui.plan import DEFAULT_BRANCH_LENGTH_KM, DEFAULT_SOURCE_A, free_name

pytestmark = pytest.mark.anyio


async def _page(user: User, example: str = "minimal"):
    pages = build_app(AppOptions(start_example=example))
    await user.open("/")
    return pages[0]


def _fire(user: User, event: str, **args):
    user.find(marker="canvas").trigger(event, args)


def _state(session):
    return (session.network.model_dump_json(exclude={"results", "paths"}),
            session.diagram_model.model_dump_json())


async def test_the_plan_is_the_first_tab_and_shows_the_diagram(user: User):
    page = await _page(user, "mv_ring")
    await user.should_see(marker="canvas")
    canvas = next(iter(user.find(marker="canvas").elements))
    assert page.tab == "plan"
    assert [n["name"] for n in canvas.diagram["nodes"]] == list(page.session.network.buses)
    assert canvas.tool == "select"


async def test_placing_buses_and_a_source_bus(user: User):
    page = await _page(user)
    session = page.session
    before = _state(session)
    page.plan.set_tool("bus")
    _fire(user, "place", x=400, y=200, symbol="bus")
    assert session.history() == ["place bus 'B1'"]
    assert session.diagram_model.nodes["B1"].x == 400.0
    assert session.network.buses["B1"].type.name == page.plan.bus_type
    _fire(user, "place", x=400, y=320, symbol="source_bus")
    assert session.network.sources["I1"].bus == "B2"
    assert {f: complex(v) for f, v in session.network.sources["I1"].values.items()} == {
        f: DEFAULT_SOURCE_A for f in session.network.frequencies}
    assert session.diagram_model.nodes["B2"].symbol == "source_bus"
    assert len(session.history()) == 2  # bus and source: one step
    user.find(marker="undo").click()
    user.find(marker="undo").click()
    assert _state(session) == before


async def test_moving_drawing_a_branch_and_a_fault(user: User):
    page = await _page(user)
    session = page.session
    session.solve("fault")
    _fire(user, "move", positions={"bus2": [180, 120], "bus3": [360, 120]})
    assert (session.diagram_model.nodes["bus2"].y, session.history()[-1]) == (120.0, "move 2 node(s)")
    assert session.stale_results() == []  # moving a symbol is no input of a result
    _fire(user, "connect", from_bus="bus1", to_bus="bus3")
    branch = session.network.branches["L1"]
    assert (branch.from_bus, branch.to_bus, branch.length) == ("bus1", "bus3", DEFAULT_BRANCH_LENGTH_KM)
    assert branch.type.name == page.plan.branch_type and page.plan.selected == ("branch", "L1")
    _fire(user, "fault", bus="bus2")
    assert session.network.faults["F1"].bus == "bus2"
    assert session.network.faults["F1"].scalings == {f: 1.0 for f in session.network.frequencies}


async def test_a_rejected_gesture_changes_nothing(user: User):
    page = await _page(user)
    session = page.session
    before = (_state(session), session.history())
    _fire(user, "connect", from_bus="bus1", to_bus="ghost")
    _fire(user, "move", positions={"ghost": [0, 0]})
    assert (_state(session), session.history()) == before
    await user.should_see("Änderung abgelehnt")


async def test_deleting_a_connected_bus_is_one_step(user: User):
    page = await _page(user)
    session = page.session
    before = _state(session)
    page.plan.select("bus", "bus3")
    _fire(user, "delete", kind="bus", name="bus3")
    assert "bus3" not in session.network.buses and "fault" not in session.network.faults
    assert "bus3" not in session.diagram_model.nodes and len(session.history()) == 1
    session.undo()
    assert _state(session) == before


async def test_selection_is_shared_by_plan_table_and_properties(user: User):
    page = await _page(user)
    _fire(user, "select", kind="bus", name="bus2")
    assert page.plan.selected == ("bus", "bus2") and page.selected["buses"] == "bus2"
    canvas = next(iter(user.find(marker="canvas").elements))
    assert canvas.selected == {"kind": "bus", "name": "bus2"}
    await user.should_see(marker="properties-title")
    page._on_row_clicked("branches", {"data": {"name": "b23"}})
    assert canvas.selected == {"kind": "branch", "name": "b23"}
    _fire(user, "select", kind=None, name=None)
    assert canvas.selected is None


async def test_the_bus_dialog_applies_every_change_as_one_step(user: User):
    page = await _page(user)
    session = page.session
    _fire(user, "open", kind="bus", name="bus2")
    await user.should_see(marker="element-dialog")
    user.find(marker="dlg-rho").clear().type("250,5")
    user.find(marker="dlg-name").clear().type("Station 2")
    user.find(marker="dlg-fault").click()  # a fault at this bus
    user.find(marker="dialog-apply").click()
    assert "Station 2" in session.network.buses and len(session.history()) == 1
    bus = session.network.buses["Station 2"]
    assert bus.specific_earth_resistance == 250.5
    assert [f.bus for f in session.network.faults.values()].count("Station 2") == 1
    # Second way: the same bus built with the library directly.
    fresh = EXAMPLES["minimal"]()
    twin = gi.create_bus(name="x", type=fresh.buses["bus2"].type, specific_earth_resistance=250.5,
                         network=fresh)
    assert bus.impedance == twin.impedance
    assert page.plan.selected == ("bus", "Station 2")


async def test_the_bus_dialog_adds_a_source_with_its_values(user: User):
    page = await _page(user)
    session = page.session
    _fire(user, "open", kind="bus", name="bus3")
    await user.should_see(marker="dlg-source")
    user.find(marker="dlg-source").click()
    user.find(marker="dialog-apply").click()
    source = next(s for s in session.network.sources.values() if s.bus == "bus3")
    assert {f: complex(v) for f, v in source.values.items()} == {50.0: DEFAULT_SOURCE_A}


async def test_the_bus_dialog_keeps_the_values_of_an_existing_source(user: User):
    page = await _page(user, "quickstart")
    session = page.session
    before = {f: complex(v) for f, v in session.network.sources["substation_infeed"].values.items()}
    _fire(user, "open", kind="bus", name="bus_source")
    await user.should_see(marker="dlg-source")
    # The source tab shows the stored phasors, not zeros.
    shown = [e.value for e in user.find(kind=ui.input).elements if e.props.get("label") == "Re [A]"]
    assert sorted(shown, key=float) == ["25", "50", "100", "200", "1000"]
    user.find(marker="dlg-name").clear().type("Station 1")
    user.find(marker="dialog-apply").click()
    assert len(session.history()) == 1
    source = session.network.sources["substation_infeed"]
    assert source.bus == "Station 1"
    assert {f: complex(v) for f, v in source.values.items()} == before
    # Second way: the stored values are the template's, read from the library directly.
    assert before == {f: complex(v) for f, v in EXAMPLES["quickstart"]().sources["substation_infeed"].values.items()}


async def test_the_fault_tab_edits_scalings_and_duration(user: User):
    page = await _page(user)
    session = page.session
    page.session.apply(SetFrequencies(frequencies=[50.0, 250.0]))
    _fire(user, "open", kind="bus", name="bus3")
    await user.should_see(marker="dlg-fault")
    # The new frequency shows the scaling the command gave it.
    assert user.find(marker="dlg-scaling-250").elements.pop().value == "1"
    user.find(marker="dlg-scaling-250").clear().type("0,5")
    user.find(marker="dlg-t-k").clear().type("0,3")
    user.find(marker="dialog-apply").click()
    fault = session.network.faults["fault"]
    assert (fault.scalings, fault.t_k_s) == ({50.0: 1.0, 250.0: 0.5}, 0.3)
    assert len(session.history()) == 2
    # A fault set on another bus gets a scaling at every frequency.
    _fire(user, "open", kind="bus", name="bus2")
    await user.should_see(marker="dlg-fault")
    user.find(marker="dlg-fault").click()
    user.find(marker="dialog-apply").click()
    new = next(f for f in session.network.faults.values() if f.bus == "bus2")
    assert new.scalings == {50.0: 1.0, 250.0: 1.0}


async def test_the_properties_say_yes_and_no(user: User):
    await _page(user)
    _fire(user, "select", kind="branch", name="b12")
    await user.should_see(marker="prop-active")
    assert [e.text for e in user.find(marker="prop-active").elements] == ["ja"]
    await user.should_not_see(marker="prop-trench")                      # listed only for a branch in a trench


async def test_the_branch_dialog_opens_the_switch(user: User):
    page = await _page(user)
    session = page.session
    _fire(user, "open", kind="branch", name="b23")
    await user.should_see(marker="dlg-active")
    user.find(marker="dlg-active").click()
    user.find(marker="dlg-length").clear().type("2,5")
    user.find(marker="dialog-apply").click()
    branch = session.network.branches["b23"]
    assert (branch.active, branch.length) == (False, 2.5)
    edge = next(e for e in session.diagram().edges if e.name == "b23")
    assert edge.active is False


async def test_colouring_and_auto_layout_from_the_toolbar(user: User):
    page = await _page(user, "mv_ring")
    session = page.session
    user.find(marker="colour-group").click()
    assert page.plan.mode == "group"
    canvas = next(iter(user.find(marker="canvas").elements))
    assert set(canvas._props["colours"]["nodes"].values()) == {"#0072B2"}  # the closed ring: one earthing group
    user.find(marker="colour-epr").click()
    await user.should_see(marker="legend-empty")  # no result yet
    _fire(user, "move", positions={"b05": [900, 900]})
    user.find(marker="layout-library").click()
    assert session.diagram_model.nodes == gi.Diagram().with_layout(session.network).nodes
    assert session.diagram_model.color_scheme == "epr"  # the colouring is kept in the project
    _fire(user, "layout", positions={"b01": [0, 0], "b02": [100, 0]})
    assert session.history()[-1] == "auto layout (front end)"
    assert session.diagram_model.nodes["b02"].x == 100.0


async def test_opening_a_project_from_the_toolbar(user: User, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    gi.save_network_to_json(EXAMPLES["mv_ring"](), tmp_path / "ring.json")
    page = await _page(user)
    user.find(marker="open").click()
    await user.should_see(marker="file-dialog-open")
    user.find(marker="file-path").type("~/ring.json")
    user.find(marker="file-confirm").click()
    await user.should_see(marker="project-title", content="ring.json")  # the title, after the open
    assert page.session.location == os.path.join(str(tmp_path), "ring.json")
    assert len(page.session.network.buses) == 20


class _Upload:
    """What ui.upload hands its handler: a file whose text is a document."""

    def __init__(self, document):
        self.file = self
        self._text = json.dumps(document)

    async def text(self):
        return self._text


async def test_a_groundfield_document_is_imported_from_the_bus_dialog(user: User):
    from groundinsight_gui.plan import BusDialog

    page = await _page(user)
    rhos, freqs = (50.0, 100.0, 200.0), (50.0, 250.0)
    points = [(r, f) for r in rhos for f in freqs]
    document = {
        "schema": "groundfield.bustype", "schema_version": 1, "name": "ONS A", "system_type": "MV/LV",
        "voltage_level": 20.0, "impedance_formula": "0.01*rho + 0.0001*j*f",
        "samples": {"rho_Ohm_m": [r for r, _ in points], "frequency_Hz": [f for _, f in points],
                    "Z_real_Ohm": [0.01 * r for r, _ in points], "Z_imag_Ohm": [1e-4 * f for _, f in points]},
        "metadata": {"source": "groundfield 2026.11.0"},
    }
    dialog = BusDialog(page.plan, "bus2")
    dialog.open()
    await dialog._import(_Upload(document))
    bus = page.session.network.buses["bus2"]
    assert bus.characteristic is not None and bus.characteristic.name == "ONS A"
    assert complex(bus.impedance[50.0]) == pytest.approx(0.01 * bus.specific_earth_resistance + 0.005j)
    # Shown in the reader's language: the origin in words, the numbers with a decimal comma.
    await user.should_see("Eigene Kennlinie: ONS A · Impedanz aus Tabelle")
    grid = next(iter(user.find(marker="char-table").elements))
    numeric = [c for c in grid.options["columnDefs"] if c["field"] != "frequency_Hz"]
    assert numeric and all("de-DE" in c[":valueFormatter"] for c in numeric)


def test_free_names():
    assert free_name("L", []) == "L1" and free_name("L", ["L1", "L2"]) == "L3"


async def test_the_colouring_menu_offers_types_topology_epr_and_currents(user: User):
    """An earthing engineer reads the topology, the EPR and the currents off the plan; no more is offered."""
    from groundinsight_gui.colouring import MODES
    from groundinsight_gui.i18n import text

    await _page(user, "mv_ring")
    assert MODES == ("type", "group", "supply_area", "epr", "currents")
    for mode in MODES:
        assert len(user.find(marker=f"colour-{mode}").elements) == 1
    for gone in ("voltage_level", "infeed_fault", "u_touch", "i_branch", "util_epr", "util_touch", "util_thermal",
                 "characteristic", "diagnostics"):
        await user.should_not_see(marker=f"colour-{gone}")
        for language in ("de", "en"):
            with pytest.raises(KeyError):  # no text is kept for what is not offered
                text(language, f"colour_{gone}")


async def test_a_project_with_a_colouring_that_is_not_offered_opens_coloured_by_type(user: User):
    """A project file keeps its colouring by name; a name the menu does not offer must not break the plan."""
    from groundinsight.api import SetColourScheme

    page = await _page(user, "mv_ring")
    page.apply(SetColourScheme(color_scheme="util_touch"))
    assert page.plan.mode == "type"
    await user.should_see("Bus- und Zweigtyp", marker="colour-mode")
    page.apply(SetColourScheme(color_scheme="currents"))
    assert page.plan.mode == "currents"
    await user.should_see("Ergebnis: Erder- und Schirmströme (RMS)", marker="colour-mode")


async def test_the_currents_are_written_at_electrodes_and_shields(user: User):
    """Second way: the RMS currents of the library's own solve of a twin, formatted like the tiles."""
    import warnings

    from groundinsight.api import EXAMPLES
    from groundinsight_gui.formatting import format_value

    page = await _page(user, "mv_ring")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        page.session.solve("F1")
        twin = EXAMPLES["mv_ring"]()
        gi.run_fault(twin, "F1")
    page.fault = "F1"
    user.find(marker="colour-currents").click()
    canvas = next(iter(user.find(marker="canvas").elements))
    buses = twin.res_buses("F1").filter(twin.res_buses("F1")["frequency_Hz"].is_null())
    branches = twin.res_branches("F1").filter(twin.res_branches("F1")["frequency_Hz"].is_null())
    electrode = dict(zip(buses["bus_name"], buses["I_bus_A"], strict=True))
    shield = dict(zip(branches["branch_name"], branches["I_branch_A"], strict=True))
    largest = max([*electrode.values(), *shield.values()])
    notes = canvas._props["annotations"]
    for bus, value in electrode.items():
        text = f"{format_value(value, largest, 'de')} A"
        assert notes["nodes"][bus]["value"] == text
        assert f"Erderstrom {text}" in notes["nodes"][bus]["tip"]
    for branch, value in shield.items():
        text = f"{format_value(value, largest, 'de')} A"
        assert notes["edges"][branch]["value"] == text
        assert f"Schirmstrom {text}" in notes["edges"][branch]["tip"]
    assert page.session.diagram_model.color_scheme == "currents"
