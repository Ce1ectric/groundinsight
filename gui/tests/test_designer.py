# gui/tests/test_designer.py
"""
The dialog "Design a type" of the GUI: a branch type from a few accessible values.

The dialog computes nothing itself: it reads the fields into a design of
``groundinsight`` and shows the figures the library returns. Every test
compares a second way -- the type the session holds equals the type
:func:`groundinsight.design_branch_type` returns for the same values, or the
standard library's type of that name -- and adding is one undo step.
"""

import pytest
from nicegui.testing import User

import groundinsight as gi

from groundinsight_gui.app import AppOptions, build_app
from groundinsight_gui.designer import DEFAULTS, FIELDS, preview, read_design
from groundinsight_gui.i18n import STRINGS

pytestmark = pytest.mark.anyio

CABLE = "3 x 1x150 Al / 25 Cu, 20 kV cable, trefoil"


async def _page(user: User, example: str = "empty"):
    pages = build_app(AppOptions(start_example=example))
    await user.open("/")
    return pages[0]


def _set(user: User, marker: str, value):
    element = next(iter(user.find(marker=marker).elements))
    element.set_value(value)
    return element


def _text(user: User, marker: str) -> str:
    return " | ".join(str(getattr(e, "text", "") or getattr(e, "value", "")) for e in user.find(marker=marker).elements)


async def _open(user: User):
    page = await _page(user)
    user.find(marker="type-design-branch").click()
    await user.should_see(marker="design-dialog")
    return page


# --- reading and previewing, without a browser --------------------------------------------------------

def test_the_fields_are_read_with_either_decimal_separator():
    raw = {**DEFAULTS["cable"], "screen_cross_section_mm2": "16", "axial_spacing_mm": "70,5",
           "temperature_C": "65.5", "formation": "flat", "outer_diameter_mm": " "}
    design = read_design("cable", raw)
    assert isinstance(design, gi.CableDesign)
    assert (design.screen_cross_section_mm2, design.axial_spacing_mm, design.temperature_C) == (16.0, 70.5, 65.5)
    assert design.formation == "flat" and design.outer_diameter_mm is None
    line = read_design("line", {**DEFAULTS["line"], "earthing_conductor": "St 50", "voltage_level": "110",
                                "earthing_conductor_distance_m": "9,5", "bundle": 2})
    assert isinstance(line, gi.OverheadLineDesign)
    assert (line.earthing_conductor, line.voltage_level, line.earthing_conductor_distance_m, line.bundle) == (
        "St 50", 110.0, 9.5, 2)
    assert read_design("line", DEFAULTS["line"]).earthing_conductor is None


def test_every_field_has_a_label_in_both_languages_and_a_default():
    for kind, fields in FIELDS.items():
        for name, _how, _options in fields:
            assert name in DEFAULTS[kind], name
            for language in ("de", "en"):
                assert f"design_{name}" in STRINGS[language], (language, name)


@pytest.mark.parametrize(("language", "number"), [("de", "0,337"), ("en", "0.337")])
def test_the_preview_shows_the_figures_of_the_library(language, number):
    shown = preview("cable", DEFAULTS["cable"], language)
    reference = gi.design_branch_type(gi.CableDesign())
    assert shown["error"] is None and shown["name"] == reference.branch_type.name == CABLE
    assert shown["result"].branch_type == reference.branch_type
    rows = dict(shown["rows"])
    assert rows["design_figure_r"] == number
    assert shown["assumptions"] == reference.assumptions and len(shown["assumptions"]) == 6


def test_the_preview_of_a_flat_formation_names_the_exact_reduction():
    rows = dict(preview("cable", {**DEFAULTS["cable"], "formation": "flat", "axial_spacing_mm": "200"}, "de")["rows"])
    reference = gi.design_branch_type(gi.CableDesign(formation="flat", axial_spacing_mm=200.0)).figures
    assert rows["design_figure_r"] == "0,3756"
    assert rows["design_figure_r_exact"] == "0,3757 / 0,3771"
    assert f"{reference['r_exact_max']:.4f}" == "0.3771"


def test_a_line_without_earth_wire_shows_its_phase_loop_only():
    shown = preview("line", DEFAULTS["line"], "en")
    rows = dict(shown["rows"])
    assert rows["design_figure_r"] == "1" and rows["design_figure_capacitance_earth"] == "5.06"
    assert "design_figure_z_mutual" not in rows and "design_figure_z_self" not in rows
    loop = gi.design_branch_type(gi.OverheadLineDesign()).figures
    assert rows["design_figure_z_loop"] == f"{loop['Z_phase_re']:.4g} + j{loop['Z_phase_im']:.4g}"


def test_a_value_the_library_refuses_is_reported_at_its_field():
    shown = preview("cable", {**DEFAULTS["cable"], "axial_spacing_mm": "5"}, "de")
    assert shown["result"] is None and shown["field"] == "axial_spacing_mm"
    assert "overlap" in shown["error"]
    typed = preview("cable", {**DEFAULTS["cable"], "temperature_C": "warm"}, "de")
    assert typed["result"] is None and typed["field"] == "temperature_C"
    missing = preview("line", {**DEFAULTS["line"], "voltage_level": "30"}, "en")
    assert missing["field"] == "phase_distance_m"


# --- the dialog ----------------------------------------------------------------------------------------

async def test_a_cable_from_the_dialog_is_the_librarys_design(user: User):
    page = await _open(user)
    assert CABLE in _text(user, "design-name")
    await user.should_see("0,337")
    _set(user, "design-screen_cross_section_mm2", "16")
    _set(user, "design-formation", "flat")
    _set(user, "design-axial_spacing_mm", "70")
    name = "3 x 1x150 Al / 16 Cu, 20 kV cable, flat at 70 mm"
    assert name in _text(user, "design-name")
    user.find(marker="design-apply").click()
    added = gi.BranchType.model_validate(page.session.type_definition("branch", name))
    assert added == gi.design_branch_type(gi.CableDesign(
        screen_cross_section_mm2=16.0, formation="flat", axial_spacing_mm=70.0)).branch_type
    assert page.session.history() == [f"add branch type '{name}'"]
    page.session.undo()
    assert page.session.summary().branch_types == []


async def test_an_overhead_line_from_the_dialog_is_the_standard_type(user: User):
    page = await _open(user)
    _set(user, "design-kind", "line")
    await user.should_see(marker="design-conductor")
    _set(user, "design-conductor", "243-AL1/39-ST1A")
    _set(user, "design-voltage_level", "110")
    _set(user, "design-earthing_conductor", "St 50")
    name = "243-AL1/39-ST1A 110 kV overhead line, earth wire St 50"
    assert name in _text(user, "design-name")
    user.find(marker="design-apply").click()
    added = gi.BranchType.model_validate(page.session.type_definition("branch", name))
    assert added == gi.standard_branch_types()[name]


async def test_switching_the_kind_changes_the_fields_and_the_preview(user: User):
    await _open(user)
    await user.should_see(marker="design-formation")
    _set(user, "design-kind", "line")
    await user.should_see(marker="design-conductor")
    await user.should_not_see(marker="design-formation")
    assert "94-AL1/15-ST1A 20 kV overhead line, no earth wire" in _text(user, "design-name")
    _set(user, "design-kind", "cable")
    await user.should_see(marker="design-formation")
    assert CABLE in _text(user, "design-name")


async def test_a_refused_value_blocks_apply_and_names_its_field(user: User):
    page = await _open(user)
    _set(user, "design-axial_spacing_mm", "5")
    error = _text(user, "design-error")
    assert "Achsabstand" in error and "overlap" in error
    user.find(marker="design-apply").click()
    assert page.session.summary().branch_types == [] and page.session.history() == []
    await user.should_see(marker="design-dialog")
    _set(user, "design-axial_spacing_mm", "")
    assert _text(user, "design-error") == ""
    user.find(marker="design-apply").click()
    assert page.session.summary().branch_types == [CABLE]


async def test_a_typed_name_is_kept_and_a_taken_name_is_refused(user: User):
    page = await _open(user)
    _set(user, "design-name", "Ring Nord")
    _set(user, "design-screen_cross_section_mm2", "35")           # the typed name survives a change
    assert "Ring Nord" in _text(user, "design-name")
    user.find(marker="design-apply").click()
    assert page.session.summary().branch_types == ["Ring Nord"]
    user.find(marker="type-design-branch").click()
    await user.should_see(marker="design-dialog")
    _set(user, "design-name", "Ring Nord")
    user.find(marker="design-apply").click()
    assert page.session.summary().branch_types == ["Ring Nord"] and len(page.session.history()) == 1
    await user.should_see(marker="design-dialog")


async def test_the_library_dialog_of_the_palette_leads_to_the_designer(user: User):
    page = await _page(user)
    user.find(marker="palette-add-branch").click()
    await user.should_see(marker="library-dialog")
    user.find(marker="library-design").click()
    await user.should_see(marker="design-dialog")
    user.find(marker="design-apply").click()
    assert page.session.summary().branch_types == [CABLE] and page.plan.branch_type == CABLE


async def test_bus_types_have_no_designer(user: User):
    await _page(user)
    user.find(marker="palette-add-bus").click()
    await user.should_see(marker="library-dialog")
    await user.should_not_see(marker="library-design")
