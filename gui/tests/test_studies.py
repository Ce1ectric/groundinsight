# gui/tests/test_studies.py
"""
The *Calculation* menu, the evaluation tabs and import/export, driven by ``User``.

Every study is started the way a user starts it -- menu, dialog, *Run* -- runs
as a job, and the table the GUI shows (the AG Grid's row data) is compared,
row by row, with the frame of the direct library call on an independently
built network: the same numbers, or the test fails (briefing WP5).
"""

import asyncio
import math
import warnings

import pytest
from nicegui.testing import User

import groundinsight as gi
from groundinsight.api import EXAMPLES

from groundinsight_gui.app import AppOptions, build_app
from groundinsight_gui.colouring import NEUTRAL, utilisation_colour
from groundinsight_gui.studies import LimitError, parse_curve

pytestmark = pytest.mark.anyio

JOB_RETRIES = 300


def _cell(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (list, tuple)):
        return str(value)
    return value


def _rows(frame):
    return [{k: _cell(v) for k, v in row.items()} for row in frame.to_dicts()]


def _quiet(function, *args, **kwargs):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return function(*args, **kwargs)


def _thermal_network():
    net = gi.create_network(name="thermal", frequencies=[50.0])
    bus_type = gi.BusType(name="b", system_type="s", voltage_level=20.0, impedance_formula="rho*0 + 0.5")
    cable = gi.BranchType(name="c", grounding_conductor=True,
                          self_impedance_formula="(rho*0 + 0.25 + j*f*0.012)*l",
                          mutual_impedance_formula="(rho*0 + 0.05 + j*f*0.012)*l",
                          conductor_material="Cu", cross_section_mm2=50.0,
                          theta_initial_C=20.0, theta_final_C=300.0)
    for name in ("b1", "b2"):
        gi.create_bus(name=name, type=bus_type, network=net)
    gi.create_branch(name="c1", type=cable, from_bus="b1", to_bus="b2", length=1.0, network=net)
    gi.create_source(name="src", bus="b1", values={50.0: 5000.0}, network=net)
    gi.create_fault(name="F", bus="b2", scalings={50.0: 1.0}, network=net)
    return net


def _station_network():
    """Two stations with a touch factor, fed from a remote substation."""
    rhos, freqs = (50.0, 100.0, 200.0), (50.0,)
    table = gi.EarthingCharacteristic(rho_Ohm_m=rhos, frequency_Hz=freqs,
                                      impedance_Ohm=[[r / 50.0] for r in rhos],
                                      k_touch=[[0.3], [0.35], [0.4]])
    net = gi.create_network(name="stations", frequencies=list(freqs))
    station = gi.BusType(name="station", system_type="MV/LV", voltage_level=20.0,
                         impedance_formula="rho / 50", characteristic=table)
    remote = gi.BusType(name="remote", system_type="HV/MV", voltage_level=110.0,
                        impedance_formula="0.2 + rho * 0")
    cable = gi.BranchType(name="cable", grounding_conductor=True, self_impedance_formula="(0.2 + j*0.6)*l",
                          mutual_impedance_formula="j*0.5*l", phase_impedance_formula="(0.1 + j*0.3)*l")
    gi.create_bus(name="Q", type=remote, network=net)
    gi.create_bus(name="S1", type=station, specific_earth_resistance=200.0, network=net)
    gi.create_bus(name="S2", type=station, specific_earth_resistance=100.0, network=net)
    gi.create_branch(name="K1", type=cable, from_bus="Q", to_bus="S1", length=2.0, network=net)
    gi.create_branch(name="K2", type=cable, from_bus="S1", to_bus="S2", length=1.0, network=net)
    gi.create_source(name="I", bus="Q", values={50.0: 1000.0}, network=net)
    gi.create_fault(name="F", bus="S1", scalings={50.0: 1.0}, network=net)
    return net


def _transient_network():
    net = gi.create_network(name="pulse", frequencies=[50.0])
    grid = gi.BusType(name="grid", system_type="Substation", voltage_level=20.0,
                      impedance_formula="rho * 0.01", R_formula="rho * 0.01")
    line = gi.BranchType(name="line", grounding_conductor=True, self_impedance_formula="0.25 * l",
                         mutual_impedance_formula="0 * l", R_self_formula="0.25 * l")
    for name in ("B1", "B2"):
        gi.create_bus(name=name, type=grid, network=net)
    gi.create_branch(name="L1", type=line, from_bus="B1", to_bus="B2", length=1.0, network=net)
    gi.create_source(name="S1", bus="B1", values={50.0: 100.0}, network=net)
    gi.create_fault(name="F1", bus="B2", scalings={50.0: 1.0}, network=net)
    return net


TEMPLATES = {**EXAMPLES, "thermal": _thermal_network, "stations": _station_network, "pulse": _transient_network}


async def _page(user: User, template: str):
    pages = build_app(AppOptions(start_example=template, templates=TEMPLATES))
    await user.open("/")
    return pages[0]


def _element(user: User, marker: str):
    return next(iter(user.find(marker=marker).elements))


async def _study(user: User, study: str, **fields):
    """Open the dialog of a study from the menu, fill it, run it, wait for the result."""
    user.find(marker=f"calc-{study}").click()
    await user.should_see(marker="study-dialog")
    for key, value in fields.items():
        element = _element(user, f"study-{key}")
        element.set_value(value)
    user.find(marker="study-run").click()
    await user.should_see(marker="study-result", retries=JOB_RETRIES)


async def _run_fault(user: User) -> None:
    user.find(marker="tab-results").click()
    user.find(marker="run").click()
    await user.should_see(marker="result-footer", retries=JOB_RETRIES)


def _shown(user: User, table: str):
    return _element(user, f"study-table-{table}").options["rowData"]


async def test_outage_study(user: User):
    await _page(user, "mv_ring")
    await _study(user, "outage", branches=["L_05_06", "L_15_16"])
    study = _quiet(gi.run_outage_study, EXAMPLES["mv_ring"](), fault="F1", scenarios=[
        gi.Outage(name="L_05_06 offen", disabled_branches=["L_05_06"]),
        gi.Outage(name="L_15_16 offen", disabled_branches=["L_15_16"])])
    assert _shown(user, "buses") == _rows(study.compare_buses())
    await user.should_see(marker="study-chart")


async def test_rho_f_sweep_with_statistics(user: User):
    await _page(user, "quickstart")
    await _study(user, "sweep", buses=["bus_fault"], rho="50; 100; 200")
    points = [gi.SweepPoint(label=f"ρ = {r:g} Ω·m", bus_rho={"bus_fault": r}, parameters={"rho_Ohm_m": r})
              for r in (50.0, 100.0, 200.0)]
    study = _quiet(gi.run_sweep, EXAMPLES["quickstart"](), fault="fault_at_remote_bus", points=points)
    buses = study.buses()
    assert _shown(user, "summary") == _rows(
        gi.summarize(buses.filter(buses["is_rms"]), "EPR_V", by=["bus_name"]))
    assert {row["n"] for row in _shown(user, "summary")} == {3}  # one value per point (UI-09)
    assert _shown(user, "buses") == _rows(study.buses())


async def test_cuts(user: User):
    await _page(user, "mv_ring")
    await _study(user, "cuts", branches=["L_09_10", "L_10_11"])
    twin = EXAMPLES["mv_ring"]()
    _quiet(gi.run_fault, twin, "F1")
    frame = gi.analyze_cuts(twin, fault="F1", cuts=[gi.Cut(name="L_09_10", branches=["L_09_10"]),
                                                     gi.Cut(name="L_10_11", branches=["L_10_11"])]).to_polars()
    assert _shown(user, "cuts") == _rows(frame)


async def test_bus_response(user: User):
    await _page(user, "mv_ring")
    await _study(user, "bus_response", electrodes="1; 5")
    twin = EXAMPLES["mv_ring"]()
    _quiet(gi.run_fault, twin, "F1")
    response = gi.bus_response(twin, fault="F1")
    assert _shown(user, "extremes") == _rows(response.extremes())
    assert _shown(user, "sweep") == _rows(response.sweep([1.0, 5.0], labels=["1 Ω", "5 Ω"]))


async def test_max_rho_scaling(user: User):
    await _page(user, "minimal")
    await _study(user, "max_rho", u_limit="500")
    net = EXAMPLES["minimal"]()
    report = _quiet(gi.find_max_rho_scaling, net, "fault", list(net.buses), 500.0)
    shown = {r["bus_name"]: r["rho_max"] for r in _shown(user, "rho_max")}
    assert shown == {k: float(v) for k, v in report["rho_max"].items()}


async def test_thermal_check(user: User):
    await _page(user, "thermal")
    await _study(user, "thermal", t_k_s="1", r_to_x="0,1")
    twin = _thermal_network()
    _quiet(gi.run_fault, twin, "F")
    assert _shown(user, "limits") == _rows(gi.check_conductor_limits(twin, "F", t_k_s=1.0, r_to_x=0.1))


async def test_touch_check_and_the_utilisation_colouring(user: User):
    page = await _page(user, "stations")
    await _study(user, "touch", u_limit="0,1:600; 1:100", t_k_s="0,5")
    twin = _station_network()
    _quiet(gi.run_fault, twin, "F")
    frame = gi.check_touch_voltages(twin, "F", [(0.1, 600.0), (1.0, 100.0)], 0.5)
    assert _shown(user, "touch") == _rows(frame)

    # The limits of the project: the criteria dialog of the network tab.
    user.find(marker="tab-network").click()
    user.find(marker="criteria-edit").click()
    await user.should_see(marker="criteria-dialog")
    _element(user, "criteria-u_touch_limit").set_value("0,1:600; 1:100")
    _element(user, "criteria-t_f_s").set_value("0,5")
    _element(user, "criteria-u_e_limit_V").set_value("400")
    user.find(marker="criteria-apply").click()
    criteria = page.session.criteria()
    assert criteria.u_touch_limit == [(0.1, 600.0), (1.0, 100.0)] and criteria.u_e_limit_V == 400.0

    await _run_fault(user)
    user.find(marker="tab-plan").click()
    user.find(marker="colour-util_touch").click()
    canvas = _element(user, "canvas")
    # Second way: the library's check, in percent, on the ramp of the GUI.
    percent = {r["bus_name"]: None if r["utilisation"] is None else 100.0 * r["utilisation"]
               for r in frame.iter_rows(named=True)}
    top = max(150.0, max(v for v in percent.values() if v is not None))
    expected = {b: NEUTRAL if v is None else utilisation_colour(v, top) for b, v in percent.items()}
    assert canvas._props["colours"]["nodes"] == expected
    assert page.session.diagram_model.color_scheme == "util_touch"
    # EPR against U_E: the RMS EPR of the twin over 400 V.
    user.find(marker="colour-util_epr").click()
    epr = {r["bus_name"]: 100.0 * r["EPR_V"] / 400.0 for r in frame.iter_rows(named=True)}
    top = max(150.0, max(epr.values()))
    assert canvas._props["colours"]["nodes"] == {b: utilisation_colour(v, top) for b, v in epr.items()}


async def test_transient(user: User):
    await _page(user, "pulse")
    await _study(user, "transient", amplitude="100", t_off="0,02", t_end="0,04", dt="0,001",
                 observe_branches=["L1"])
    from groundinsight.simulation import waveforms

    study = gi.TransientStudy(_transient_network(), "F1")
    study.set_source_waveform("S1", waveforms.step(100.0, t_off=0.02))
    study.set_observation(buses=["B1", "B2"], branches=["L1"])
    result = study.solve(t_end=0.04, dt=0.001)
    assert _shown(user, "series") == _rows(result.to_polars())
    chart = _element(user, "study-chart")
    assert [s["name"] for s in chart.options["series"]] == ["B1 [V]", "B2 [V]", "L1 [A]"]
    # Only the chosen signals are drawn.
    _element(user, "transient-signals").set_value(["epr:B2"])
    assert [s["name"] for s in chart.options["series"]] == ["B2 [V]"]
    # Statistics over a window: the library's own, a second way.
    _element(user, "transient-t-start").set_value("0,005")
    _element(user, "transient-t-end").set_value("0,03")
    user.find(marker="transient-statistics-run").click()
    shown = _element(user, "transient-statistics").options["rowData"]
    assert shown == _rows(result.statistics(0.005, 0.03))


async def test_a_window_the_statistics_cannot_use_is_refused_at_its_field(user: User):
    """Pass 20, G9: a reversed window came as "Änderung abgelehnt: the window ends at 0.01 s, before ..."."""
    await _page(user, "pulse")
    await _study(user, "transient", amplitude="100", t_off="0,02", t_end="0,04", dt="0,001",
                 observe_branches=["L1"])
    start, end = _element(user, "transient-t-start"), _element(user, "transient-t-end")
    shown = _element(user, "transient-statistics").options["rowData"]
    for typed_start, typed_end, field, message in (
            ("0,03", "0,01", end, "Endet vor dem Anfang des Fensters (0,03 s)"),
            ("0,05", "", start, "Kein Abtastwert im Fenster; die Rechnung reicht von 0 bis 0,039 s"),
            ("abc", "", start, "Keine Zahl: abc")):
        start.set_value(typed_start)
        end.set_value(typed_end)
        user.find(marker="transient-statistics-run").click()
        assert field.error == message
        assert (start if field is end else end).error is None
        assert _element(user, "transient-statistics").options["rowData"] == shown  # the last good table stays
    assert not any("abgelehnt" in m or "window" in m for m in user.notify.messages)
    # A good window clears the reason and computes; second way: the library refuses the same windows.
    start.set_value("0,005")
    end.set_value("0,03")
    user.find(marker="transient-statistics-run").click()
    assert start.error is None and end.error is None
    result = gi.TransientStudy(_transient_network(), "F1")
    from groundinsight.simulation import waveforms
    result.set_source_waveform("S1", waveforms.step(100.0, t_off=0.02))
    solved = result.solve(t_end=0.04, dt=0.001)
    assert solved.to_polars()["time_s"].max() == 0.039  # the last sample, as the reason says
    for window in ((0.03, 0.01), (0.05, None)):
        with pytest.raises(ValueError):
            solved.statistics(*window)


def test_the_window_of_a_transient_holds_samples_or_says_why_not():
    from groundinsight_gui.studies import window_problem

    times = [0.0, 0.01, 0.02]
    assert window_problem(times, None, None) is None
    assert window_problem(times, 0.01, 0.01) is None
    assert window_problem(times, 0.02, 0.01) == "window_reversed"
    assert window_problem(times, 0.005, 0.008) == "window_empty"
    assert window_problem(times, 0.03, None) == "window_empty"
    assert window_problem(times, None, -0.01) == "window_empty"


@pytest.mark.parametrize(("language", "word"), [("de", "Schirmstrom"), ("en", "shield current")])
async def test_the_shield_current_of_a_transient_is_named_in_words(user: User, language, word):
    """Pass 20, G9: the statistics showed the signal kind "i_branch" as the library names it."""
    build_app(AppOptions(start_example="pulse", templates=TEMPLATES, language=language))
    await user.open("/")
    await _study(user, "transient", amplitude="100", t_off="0,02", t_end="0,04", dt="0,001",
                 observe_branches=["L1"])
    kind = next(c for c in _element(user, "transient-statistics").options["columnDefs"]
                if c["field"] == "signal_kind")
    assert f'"i_branch": "{word}"' in kind[":valueFormatter"]
    assert "i_branch" in {r["signal_kind"] for r in _element(user, "transient-statistics").options["rowData"]}


async def test_reference_cases(user: User):
    await _page(user, "minimal")
    await _study(user, "reference_cases")
    assert _shown(user, "cases") == _rows(gi.run_reference_cases())


async def test_single_fault_from_the_menu(user: User):
    page = await _page(user, "minimal")
    user.find(marker="calc-solve").click()
    await user.should_see(marker="result-footer", retries=JOB_RETRIES)
    assert page.tab == "results" and page.session.stale_results() == []


async def test_an_evaluation_tab_with_a_chart_of_the_result(user: User, tmp_path):
    page = await _page(user, "mv_ring")
    user.find(marker="view-add").click()
    await user.should_see(marker="view-dialog")
    user.find(marker="view-title").clear().type("Spannungen")
    user.find(marker="view-create").click()
    await user.should_see(marker="block-add-v1")
    assert page.session.views[0]["title"] == "Spannungen" and page.tab == "v1"
    user.find(marker="block-add-v1").click()
    await user.should_see(marker="block-dialog")
    _element(user, "block-elements").set_value(["b09", "b10", "b11"])
    user.find(marker="block-create").click()
    assert page.session.views[0]["blocks"][0]["quantity"] == "EPR_V"
    user.find(marker="calc-solve").click()
    await user.should_see(marker="block-chart-v1-0", retries=JOB_RETRIES)
    chart = _element(user, "block-chart-v1-0")
    twin = EXAMPLES["mv_ring"]()
    _quiet(gi.run_fault, twin, "F1")
    frame = twin.res_buses("F1")
    rms = {r["bus_name"]: r["EPR_V"] for r in frame.to_dicts() if r["frequency_Hz"] is None}
    assert chart.options["series"][0]["data"] == [rms[b] for b in ("b09", "b10", "b11")]
    page.session.save(str(tmp_path / "p.json"))
    assert gi.load_project(tmp_path / "p.json").views[0]["title"] == "Spannungen"
    user.find(marker="undo").click()  # the block
    user.find(marker="undo").click()  # the tab
    assert page.session.views == []


async def _new_session(page, old, user):
    """Wait until an import (off the event loop) has replaced the session."""
    for _ in range(200):
        if page.session is not old:
            return page.session
        await asyncio.sleep(0.05)
    raise AssertionError("the import did not replace the project")


async def test_tables_export_and_import(user: User, tmp_path):
    page = await _page(user, "mv_ring")
    user.find(marker="io-export_tables").click()
    await user.should_see(marker="io-dialog")
    user.find(marker="io-path").type(str(tmp_path / "t"))
    user.find(marker="io-apply").click()
    await user.should_see("Exportiert", retries=50)
    old = page.session
    user.find(marker="io-import_tables").click()
    await user.should_see(marker="io-dialog")
    user.find(marker="io-path").type(str(tmp_path / "t"))
    user.find(marker="io-apply").click()
    imported = (await _new_session(page, old, user)).network
    direct = gi.network_from_tables(str(tmp_path / "t"))
    assert imported.model_dump_json() == direct.model_dump_json()
    assert {n: b.impedance for n, b in imported.buses.items()} == {
        n: b.impedance for n, b in old.network.buses.items()}


async def test_pandapower_import(user: User, tmp_path):
    pp = pytest.importorskip("pandapower")
    import pandapower.networks as pn

    path = tmp_path / "net.json"
    pp.to_json(pn.example_simple(), str(path))
    page = await _page(user, "mv_ring")
    old = page.session
    user.find(marker="io-import_pandapower").click()
    await user.should_see(marker="io-dialog")
    user.find(marker="io-path").type(str(path))
    user.find(marker="io-rho").clear().type("150")
    user.find(marker="io-apply").click()
    imported = (await _new_session(page, old, user)).network
    defaults = gi.ImportDefaults(rho=150.0, frequencies=list(old.network.frequencies),
                                 default_bus_type=old.network.buses["b01"].type,
                                 default_branch_type=old.network.branches["L_01_02"].type)
    direct = _quiet(gi.from_pandapower, pp.from_json(str(path)), defaults=defaults, voltage_level_kV=20.0)
    assert imported.model_dump_json() == direct.model_dump_json()
    # The importer's reports (a transformer and a bus-to-bus switch are skipped) reach the user.
    # In one message with the way to the list, not one message each (pass 20, C.2).
    records = page.session.import_diagnostics
    assert len(records) > 1
    assert user.notify.messages == [f"{len(records)} Meldungen zum Import. Einzelheiten im Reiter „Prüfung“."]
    user.find(marker="tab-check").click()
    await user.should_see(marker="import-diagnostics")
    await user.should_see(f"Meldungen des Imports ({len(records)})")
    for record in records:
        await user.should_see(record.message)


async def test_a_project_that_was_not_imported_has_no_import_list(user: User):
    await _page(user, "mv_ring")
    user.find(marker="tab-check").click()
    await user.should_see(marker="check-ok")
    await user.should_not_see(marker="import-diagnostics")


def _loose(text):
    """The typed limit without any check: what the dialog used to pass on."""
    def number(part):
        return float(part.strip().replace(",", "."))

    if ":" not in text:
        return number(text)
    return [(number(t), number(u)) for t, u in (p.split(":") for p in text.split(";") if p.strip())]


@pytest.mark.parametrize(("typed", "key"), [
    ("abc", "not_a_number"),
    ("0,5:220; x:117", "not_a_number"),
    ("0", "not_positive"),
    ("-5", "not_positive"),
    ("0,5:220", "curve_too_short"),
    ("0,5:220; 0,5:117", "curve_not_increasing"),
    ("1:117; 0,5:220", "curve_not_increasing"),
    ("0,5:-220; 1:117", "curve_not_positive"),
])
async def test_a_limit_the_library_would_refuse_is_refused_with_its_reason(typed, key):
    """Pass 20, FE-13: a curve with one time twice was taken, and the assessment vanished later."""
    with pytest.raises(LimitError) as caught:
        parse_curve(typed)
    assert caught.value.key == key and caught.value.value == typed
    if key != "not_a_number":
        # Second way: the library refuses what the dialog used to pass on.
        from groundinsight.analysis.touch import limit_at
        with pytest.raises(ValueError):
            limit_at(_loose(typed), 0.7)


async def test_a_limit_the_library_takes_is_read_unchanged():
    assert parse_curve("80") == 80.0
    assert parse_curve("0,1:600; 1:100") == [(0.1, 600.0), (1.0, 100.0)]
    assert parse_curve(" 0,05:716; 0,1:654 ;") == [(0.05, 716.0), (0.1, 654.0)]


async def test_a_study_table_shows_a_ratio_in_percent_and_a_yes_or_no_in_words(user: User):
    """Pass 20, NO-11: the touch check showed the utilisation as 3,65073 and "eingehalten" as false."""
    await _page(user, "stations")
    await _study(user, "touch", u_limit="0,1:600; 1:100", t_k_s="0,5")
    grid = _element(user, "study-table-touch")
    columns = {c["field"]: c for c in grid.options["columnDefs"]}
    assert columns["utilisation"]["headerName"] == "Ausnutzung [%]"
    assert "100" in columns["utilisation"][":valueFormatter"]  # shown in percent, the row keeps the ratio
    assert columns["within_limit"][":valueFormatter"] == 'p => p.value == null ? \'–\' : ({"true": "ja", "false": "nein"})[String(p.value)]'
    # The words, not a checkbox: a grid would infer "boolean" from a column of true and false and draw
    # a checkbox, which ignores the formatter (the reference cases showed empty boxes).
    assert columns["within_limit"]["cellDataType"] is False
    assert "maximumSignificantDigits: 4" in columns["EPR_V"][":valueFormatter"]
    assert grid.options["localeText"] == {"noRowsToShow": "Keine Zeilen"}
    # Second way: the row is the library's, the ratio unchanged.
    twin = _station_network()
    _quiet(gi.run_fault, twin, "F")
    frame = gi.check_touch_voltages(twin, "F", [(0.1, 600.0), (1.0, 100.0)], 0.5)
    assert _shown(user, "touch") == _rows(frame)


async def test_the_thermal_study_names_its_columns_and_elements_in_german(user: User):
    """Pass 20, NO-06: "element", "current split", "I admissible", "earthing_conductor", "Umfang: nodes"."""
    from groundinsight_gui.i18n import COLUMN_LABELS
    await _page(user, "thermal")
    await _study(user, "thermal", scope="nodes", t_k_s="1")
    grid = _element(user, "study-table-limits")
    for column in grid.options["columnDefs"]:
        assert column["field"] in COLUMN_LABELS["de"], column["field"]  # a header of its own, not the code name
    element = next(c for c in grid.options["columnDefs"] if c["field"] == "element")
    assert '"earthing_conductor": "Erdungsleiter"' in element[":valueFormatter"]
    assert "Umfang: Erdungsleiter und Erder" in _element(user, "study-values").text


async def test_a_cut_offers_the_branches_at_the_fault_only(user: User):
    """Pass 20, D.2: every branch was offered; one away from the fault failed with the library's ValueError."""
    from groundinsight.api import AddFault, UpdateBranch

    page = await _page(user, "mv_ring")
    page.apply(AddFault(name="F2", bus="b03"))
    page.apply(UpdateBranch(name="L_03_04", fields={"active": False}))  # no cut through an open branch
    user.find(marker="calc-cuts").click()
    await user.should_see(marker="study-dialog")
    branches = _element(user, "study-branches")
    assert list(branches.options) == ["L_09_10", "L_10_11"]  # F1 at b10
    branches.set_value(["L_10_11"])
    _element(user, "study-fault").set_value("F2")
    assert list(branches.options) == ["L_02_03"] and branches.value == []


async def test_the_study_tables_name_their_columns_and_words_in_german(user: User):
    """Pass 20, D.2: "Wärmefaktor n" over the count of a sweep, "std", "p05", "base", "EPR_V", "50.0", "open"."""
    await _page(user, "mv_ring")
    await _study(user, "outage", branches=["L_05_06"])
    columns = {c["field"]: c for c in _element(user, "study-table-buses").options["columnDefs"]}
    assert {r["scenario"] for r in _shown(user, "buses")} == {"base", "L_05_06 offen"}
    assert '"base": "Grundzustand"' in columns["scenario"][":valueFormatter"]
    assert '"EPR_V": "EPR [V]"' in columns["metric"][":valueFormatter"]
    assert "Effektivwert" in columns["frequency_Hz"][":valueFormatter"]
    assert "toLocaleString('de-DE'" in columns["frequency_Hz"][":valueFormatter"]  # 50, not 50.0
    await _study(user, "sweep", rho="50; 100")
    await user.should_see(marker="study-table-summary", retries=JOB_RETRIES)  # the next result
    headers = {c["field"]: c["headerName"] for c in _element(user, "study-table-summary").options["columnDefs"]}
    assert headers["n"] == "Anzahl n" and headers["std"] == "Standardabweichung" and headers["p05"] == "5-%-Quantil"
    assert {r["point"] for r in _shown(user, "buses")} == {"ρ = 50 Ω·m", "ρ = 100 Ω·m"}
    await _study(user, "bus_response", electrodes="0,5")
    await user.should_see(marker="study-table-extremes", retries=JOB_RETRIES)  # the next result
    extremes = {c["field"]: c for c in _element(user, "study-table-extremes").options["columnDefs"]}
    assert extremes["Z_network_Ohm"]["headerName"] == "Impedanz des Netzes [Ω]"
    assert '"worst_passive": "ungünstigster passiver Erder"' in extremes["case"][":valueFormatter"]
    assert {r["case"] for r in _shown(user, "sweep")} == {"0,5 Ω"}
    await _study(user, "max_rho", u_limit="1000")
    await user.should_see(marker="study-table-rho_max", retries=JOB_RETRIES)  # the next result
    values = _element(user, "study-values").text
    assert "Status: im ganzen Suchbereich zulässig" in values and "u epr" not in values and "bracket" not in values
    await _study(user, "cuts", branches=["L_09_10"])
    await user.should_see(marker="study-table-cuts", retries=JOB_RETRIES)  # the next result
    from groundinsight_gui.i18n import COLUMN_LABELS
    for column in _element(user, "study-table-cuts").options["columnDefs"]:
        assert column["field"] in COLUMN_LABELS["de"], column["field"]
    assert "Schnitte: 1" in _element(user, "study-values").text


def test_a_decimal_comma_alone_is_one_number_not_two():
    """Pass 20, D.2: "0,5" as the electrode of the bus response gave two electrodes, 0 Ω and 5 Ω."""
    from groundinsight_gui.studies import parse_numbers

    assert parse_numbers("0,5") == [0.5]
    assert parse_numbers("0,5; 1") == [0.5, 1.0]
    assert parse_numbers("0,5, 1,5") == [0.5, 1.5]
    assert parse_numbers("50, 100, 200") == parse_numbers("50,100,200") == [50.0, 100.0, 200.0]


@pytest.mark.parametrize(("csv_format", "start"), [(None, b"\xef\xbb\xbfname;type;"), ("standard", b"name,type,")])
async def test_the_export_is_for_excel_or_standard(user: User, tmp_path, csv_format, start):
    """Pass 20, IO-06: semicolons and decimal commas by default on a German page; both are read back."""
    page = await _page(user, "mv_ring")
    user.find(marker="io-export_tables").click()
    await user.should_see(marker="io-csv-format")
    user.find(marker="io-path").type(str(tmp_path / "t"))
    if csv_format:
        _element(user, "io-csv-format").set_value(csv_format)
    user.find(marker="io-apply").click()
    await user.should_see("Exportiert", retries=50)
    assert (tmp_path / "t" / "branches.csv").read_bytes().startswith(start)
    direct = gi.network_from_tables(str(tmp_path / "t"))
    assert direct.model_dump_json() == gi.network_from_tables(EXAMPLES["mv_ring"]().to_tables()).model_dump_json()
    assert page.session.network.name == direct.name
