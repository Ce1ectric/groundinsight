# gui/tests/test_out_of_service.py
"""
What the plan and the type dialog say about parts that do not take part.

Driven by NiceGUI's simulated ``User``. A branch at a bus out of service
carries no current, whatever its own switch says: the plan draws it like an
open branch and the tooltip names the bus. The second way is the library's own
solve, which gives exactly these branches no current. A bus type with a
characteristic table takes its impedance from the table: the dialog says so,
and the library confirms that the formula alone changes nothing.
"""

import warnings

import pytest
from nicegui.testing import User

import groundinsight as gi
from groundinsight.api import EXAMPLES, UpdateBus, UpdateBusType

from groundinsight_gui.app import AppOptions, build_app

pytestmark = pytest.mark.anyio

RING = "Substation ring 2.5 m, 4 rods 2.5 m"


async def _page(user: User, example: str = "empty"):
    pages = build_app(AppOptions(start_example=example))
    await user.open("/")
    return pages[0]


def _canvas(user: User):
    return next(iter(user.find(marker="canvas").elements))


def _set(user: User, marker: str, value):
    element = next(iter(user.find(marker=marker).elements))
    element.set_value(value)
    return element


async def test_a_branch_at_a_bus_out_of_service_is_drawn_as_out_of_service(user: User):
    page = await _page(user, "mv_ring")
    session = page.session
    notes = _canvas(user)._props["annotations"]
    assert not any(note.get("dead") for note in notes["edges"].values())
    session.apply(UpdateBus(name="b05", fields={"active": False}))
    page.plan.refresh()
    notes = _canvas(user)._props["annotations"]
    dead = {name for name, note in notes["edges"].items() if note.get("dead")}
    assert dead == {"L_04_05", "L_05_06"}
    for name in dead:
        assert notes["edges"][name]["tip"].endswith("Bus b05 außer Betrieb")
        assert session.network.branches[name].active  # its own switch is still closed
    # Second way: the library's solve gives exactly these branches no current.
    twin = EXAMPLES["mv_ring"]()
    twin.buses["b05"].active = False
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = gi.run_fault(twin, "F1")
    frequency = twin.frequencies[0]
    without_current = {branch.name for branch in result.branches if abs(complex(
        branch.i_s_freq[frequency].real, branch.i_s_freq[frequency].imag)) == 0.0}
    carried = {branch.name for branch in result.branches} - without_current
    assert dead <= without_current | ({b for b in twin.branches} - {branch.name for branch in result.branches})
    assert carried and not (carried & dead)


async def test_the_dialog_of_a_type_with_a_table_says_that_the_table_decides(user: User):
    page = await _page(user)
    session = page.session
    user.find(marker="type-library-bus").click()
    await user.should_see(marker="library-dialog")
    _set(user, "library-pick", RING)
    user.find(marker="library-apply").click()
    page.selected["bus_types"] = RING
    user.find(marker="type-edit-bus").click()
    await user.should_see(marker="type-dialog")
    await user.should_see(marker="type-table-hint")
    await user.should_see("Kennlinie")
    # Second way: with the library, the formula alone does not move a bus of this type.
    net = gi.create_network(name="n", frequencies=[50.0])
    bus_type = gi.BusType.model_validate(session.type_definition("bus", RING))
    before = gi.create_bus(name="a", type=bus_type, specific_earth_resistance=100.0, network=net).impedance[50.0]
    after = gi.create_bus(name="b", type=bus_type.model_copy(update={"impedance_formula": "7*rho"}),
                          specific_earth_resistance=100.0, network=net).impedance[50.0]
    assert (before.real, before.imag) == (after.real, after.imag) and abs(before.real - 700.0) > 600.0
    # Without the table the formula decides: that is what the hint points to.
    session.apply(UpdateBusType(name=RING, fields={"characteristic": None, "impedance_formula": "7*rho"}))
    free = gi.create_bus(name="c", type=gi.BusType.model_validate(session.type_definition("bus", RING)),
                         specific_earth_resistance=100.0, network=net).impedance[50.0]
    assert free.real == pytest.approx(700.0)


async def test_the_dialog_of_a_type_with_a_formula_only_has_no_such_hint(user: User):
    page = await _page(user, "quickstart")
    page.selected["bus_types"] = "SubstationBus"
    user.find(marker="type-edit-bus").click()
    await user.should_see(marker="type-dialog")
    await user.should_not_see(marker="type-table-hint")


async def test_an_empty_formula_is_refused_in_the_words_of_the_dialog(user: User):
    page = await _page(user)
    user.find(marker="type-new-bus").click()
    await user.should_see(marker="type-dialog")
    _set(user, "type-name", "Mast")
    _set(user, "type-impedance_formula", "   ")
    user.find(marker="type-apply").click()
    await user.should_see("Impedanzformel Z(f, ρ) [Ω]: Die Formel fehlt.")
    assert page.session.summary().bus_types == [] and page.session.history() == []
    await user.should_see(marker="type-dialog")
