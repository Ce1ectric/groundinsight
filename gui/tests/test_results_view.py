# gui/tests/test_results_view.py
"""
Results where they are needed: on the tiles, over the plan, in the evaluation tabs.

The tiles name their quantity as the standard writes it (a lower-case r stays
one); the fault is chosen and solved from the plan, which then shows the
result without a change of tab; an evaluation tab is renamed.
"""

import warnings

import pytest
from nicegui.testing import User

import groundinsight as gi
from groundinsight.api import EXAMPLES, AddFault, AddView, KeyFigureRowDTO

from groundinsight_gui.app import AppOptions, build_app
from groundinsight_gui.formatting import DASH, format_number

pytestmark = pytest.mark.anyio

JOB_RETRIES = 100


async def _page(user: User, example: str = "minimal"):
    pages = build_app(AppOptions(start_example=example))
    await user.open("/")
    return pages[0]


def _element(user: User, marker: str):
    return next(iter(user.find(marker=marker).elements))


async def test_the_tile_of_the_reduction_factor_keeps_its_lower_case_r(user: User):
    page = await _page(user)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        page.session.solve("fault")
    page.result_view.refresh()
    page.show_tab("results")
    await user.should_see(marker="tile-r-label")
    label = _element(user, "tile-r-label")
    assert label.text == "Reduktionsfaktor r = IE / IF"
    # Upper case by style would show "R = IE / IF", a resistance.
    assert "uppercase" not in label.classes


async def test_the_fault_is_chosen_and_solved_from_the_plan(user: User):
    page = await _page(user, "mv_ring")
    session = page.session
    session.apply(AddFault(name="F2", bus="b05", scalings={50.0: 1.0}))
    page._after_change()
    assert _element(user, "plan-fault").options == ["F1", "F2"] and _element(user, "plan-fault").value == "F1"
    _element(user, "plan-fault").set_value("F2")
    # One choice for the page: the results tab shows the same fault.
    assert page.fault == "F2" and page.fault_select.value == "F2"
    page.fault_select.set_value("F1")
    assert _element(user, "plan-fault").value == "F1"
    user.find(marker="plan-run").click()
    await user.should_see(marker="result-footer", retries=JOB_RETRIES)
    assert page.tab == "plan"  # the plan stays in front
    # The plan shows the result at once: coloured by EPR, the values at the buses.
    assert page.plan.mode == "epr"
    twin = EXAMPLES["mv_ring"]()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        gi.run_fault(twin, "F1")
    frame = twin.res_buses("F1").filter(twin.res_buses("F1")["frequency_Hz"].is_null())
    notes = _element(user, "canvas")._props["annotations"]["nodes"]
    assert notes["b10"]["value"] == f"{dict(zip(frame['bus_name'], frame['EPR_V'], strict=True))['b10']:.4g} V".replace(
        ".", ",")


async def test_solving_from_the_plan_keeps_a_result_colouring_that_was_chosen(user: User):
    page = await _page(user, "mv_ring")
    user.find(marker="colour-currents").click()
    user.find(marker="plan-run").click()
    await user.should_see(marker="result-footer", retries=JOB_RETRIES)
    assert page.plan.mode == "currents"


async def test_without_a_fault_the_plan_says_what_is_missing(user: User):
    page = await _page(user, "empty")
    user.find(marker="plan-run").click()
    await user.should_see("Kein Fehlerort")
    assert page.handle is None


async def test_an_evaluation_tab_is_renamed(user: User):
    page = await _page(user)
    page.apply(AddView(view={"id": "v1", "title": "Auswertung", "blocks": []}))
    page.show_tab("v1")
    await user.should_see(marker="view-rename-v1")
    user.find(marker="view-rename-v1").click()
    await user.should_see(marker="view-title")
    user.find(marker="view-title").clear().type("EPR je Station")
    user.find(marker="view-create").click()
    assert page.session.views[0]["title"] == "EPR je Station" and page.session.views[0]["id"] == "v1"
    await user.should_see("EPR je Station")
    assert _element(user, "tab-v1").props["label"] == "EPR je Station"  # the tab itself, too
    assert page.tab == "v1"
    page.session.undo()
    assert page.session.views[0]["title"] == "Auswertung"


async def test_result_tables_show_whole_headers_and_the_sources_their_kind_in_words(user: User):
    page = await _page(user)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        page.session.solve("fault")
    page.result_view.refresh()
    page.show_tab("results")
    await user.should_see(marker="grid-bus_results")
    grid = _element(user, "grid-bus_results")
    assert grid.options["defaultColDef"]["wrapHeaderText"] and grid.options["defaultColDef"]["autoHeaderHeight"]
    kind = next(c for c in page.grids["sources"].options["columnDefs"] if c["field"] == "source_type")
    assert "Stromquelle" in kind[":valueFormatter"] and "Spannungsquelle" in kind[":valueFormatter"]


async def test_every_bus_column_of_the_key_figures_shows_a_name_not_a_number(user: User):
    """Pass 20, PH-12: the bus of the largest touch voltage read ``NaN``."""
    page = await _page(user)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        page.session.solve("fault")
    page.result_view.refresh()
    page.show_tab("results")
    await user.should_see(marker="grid-key_figures")
    definitions = {c["field"]: c for c in _element(user, "grid-key_figures").options["columnDefs"]}
    bus_columns = [name for name in definitions if name.endswith("_bus")]
    # Every bus column of the DTO, the two of pass 19 included.
    assert {"fault_bus", "EPR_max_bus", "U_vT_max_bus", "U_transfer_max_bus"} <= set(bus_columns)
    # Second way: from the DTO itself, every text field is shown as text.
    text_fields = [name for name, field in KeyFigureRowDTO.model_fields.items()
                   if str in (field.annotation, *getattr(field.annotation, "__args__", ()))]
    assert set(bus_columns) | {"fault"} == set(text_fields)
    for name in text_fields:
        assert ":valueFormatter" not in definitions[name], name
        assert definitions[name].get("type") != "numericColumn", name


async def test_the_assessment_names_where_a_limit_comes_from_in_words(user: User):
    """Pass 20, NO-09: the column "Grenze aus" showed the library's words "criteria" and "thermal"."""
    from groundinsight.api import SetCriteria
    page = await _page(user, "mv_ring")
    branch_type = page.session.summary().branch_types[0]
    page.plan.apply(SetCriteria(criteria={"t_f_s": 0.5, "r_to_x": 0.1, "branch_current_limits_A": {branch_type: 800.0}}))
    user.find(marker="tab-results").click()
    user.find(marker="run").click()
    await user.should_see(marker="result-footer", retries=300)
    grid = next(iter(user.find(marker="grid-assessment_branches").elements))
    column = next(c for c in grid.options["columnDefs"] if c["field"] == "limit_source")
    assert "'criteria'" not in column[":valueFormatter"] and '"criteria": "Kriterien"' in column[":valueFormatter"]
    assert {r["limit_source"] for r in grid.options["rowData"]} >= {"criteria"}  # the row keeps the library's value
    assert grid.options["localeText"] == {"noRowsToShow": "Keine Zeilen"}


async def test_a_header_is_never_broken_inside_a_word(user: User):
    """Pass 20, UI-04: "Berührungsspannun / g UvT [V]" in the assessment of a narrow grid."""
    from groundinsight.api import SetCriteria
    from groundinsight_gui.formatting import header_min_width
    page = await _page(user, "mv_ring")
    page.plan.apply(SetCriteria(criteria={"u_e_limit_V": 400.0}))
    user.find(marker="tab-results").click()
    user.find(marker="run").click()
    await user.should_see(marker="result-footer", retries=300)
    for marker in ("grid-assessment_buses", "grid-bus_results"):
        grid = next(iter(user.find(marker=marker).elements))
        for column in grid.options["columnDefs"]:
            longest = max(len(word) for word in column["headerName"].split())
            assert column["minWidth"] == header_min_width(column["headerName"]) >= 8 * longest + 32, column
    assert header_min_width("Berührungsspannung UvT [V]") == 8 * len("Berührungsspannung") + 40
    assert header_min_width("Bus") == 80  # a short header keeps the grid's own minimum


async def test_the_tiles_show_the_mains_frequency(user: User):
    """Pass 20, PH-12 b: a network with 0.01/50/1000 Hz showed the tiles at 0.01 Hz."""
    from groundinsight.api import SetFrequencies, UpdateFault, UpdateSource
    page = await _page(user, "mv_ring")
    frequencies = [0.01, 50.0, 1000.0]
    page.session.apply(SetFrequencies(frequencies=frequencies))
    for source in page.session.table("sources").rows:
        page.session.apply(UpdateSource(name=source["name"], fields={"values": {f: 1000.0 for f in frequencies}}))
    page.session.apply(UpdateFault(name="F1", fields={"scalings": {f: 1.0 for f in frequencies}}))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        page.session.solve("F1")
    page.result_view.refresh()
    page.show_tab("results")
    await user.should_see(marker="tile-z_e")
    row = page.session.result("F1").key_figures.at(50.0)
    other = page.session.result("F1").key_figures.at(0.01)
    assert format_number(row.Z_E_Ohm, "de") != format_number(other.Z_E_Ohm, "de")
    assert _element(user, "tile-z_e").text == format_number(row.Z_E_Ohm, "de")
    assert _element(user, "tile-r").text == format_number(row.r, "de")
    assert "50 Hz" in _element(user, "tile-z_e-note").text


async def test_the_tiles_show_no_earth_current_as_zero(user: User):
    """Pass 20, PH-14: a dash for I_E where I_F is 0 A; the ratio r has no value there."""
    from groundinsight.api import UpdateFault
    page = await _page(user, "mv_ring")
    page.session.apply(UpdateFault(name="F1", fields={"scalings": {
        f: 0.0 for f in page.session.summary().frequencies}}))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        page.session.solve("F1")
    page.result_view.refresh()
    page.show_tab("results")
    await user.should_see(marker="tile-i_e")
    assert _element(user, "tile-i_f").text == "0" and _element(user, "tile-i_e").text == "0"
    assert _element(user, "tile-r").text == DASH
