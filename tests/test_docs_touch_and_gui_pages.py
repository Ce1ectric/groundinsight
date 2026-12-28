# tests/test_docs_touch_and_gui_pages.py
"""
The pages on the GUI tutorial, earthing characteristics and touch voltages.

* ``getting-started/gui.md`` and ``howto/groundfield-characteristics.md``
  print what their ``text`` blocks say, and the how-to's numbers are the
  closed form of a hemisphere (``Z = rho / (2 pi r)``, ``k_touch = 1/(r+1)``).
* ``explanation/touch-and-transfer.md``: the "network" columns are what the
  example project computes (the field columns come from groundfield and are
  checked against the network columns through the stated differences), the
  parallel connection and the touch factor are those of the project's own
  characteristics.
* ``howto/en50522-check.md`` maps ``U_vT`` and the transferred potential to
  the result fields.
"""

import contextlib
import io
import math
import os
import pathlib
import re
import warnings

import pytest

import groundinsight as gi

ROOT = pathlib.Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
EXAMPLE = DOCS / "examples" / "ortsnetzstation_5_haeuser.json"


def _page(relative: str) -> str:
    return (DOCS / relative).read_text(encoding="utf-8")


def _blocks(text: str, language: str):
    return re.findall(rf"^```{language}[^\n]*\n(.*?)^```", text, re.M | re.S)


def _run_page(relative: str, tmp_path) -> str:
    """Run the python blocks of a page in one namespace; return what they print."""
    namespace, out = {}, io.StringIO()
    cwd = os.getcwd()
    os.chdir(tmp_path)
    try:
        with contextlib.redirect_stdout(out):
            for code in _blocks(_page(relative), "python"):
                if code.lstrip().startswith("# fragment"):
                    continue
                exec(compile(code, relative, "exec"), namespace)
    finally:
        os.chdir(cwd)
    return out.getvalue()


def _stated(relative: str) -> str:
    return "".join(_blocks(_page(relative), "text"))


@pytest.mark.parametrize("page", ["getting-started/gui.md", "howto/groundfield-characteristics.md"])
def test_page_prints_what_it_states(page, tmp_path):
    assert _run_page(page, tmp_path).splitlines() == _stated(page).splitlines()


def test_howto_numbers_are_the_closed_form_of_a_hemisphere():
    z = 100.0 / (2 * math.pi * 2.0)
    epr = 100.0 * z
    stated = _stated("howto/groundfield-characteristics.md")
    assert f"Z_B = {z:.3f} Ohm, EPR = {epr:.1f} V, U_vT = {epr / 3:.1f} V" in stated


def test_tutorial_tiles_are_the_library_numbers(tmp_path):
    """The figures the tutorial quotes from the GUI's tiles are those of its code block."""
    text = _page("getting-started/gui.md")
    printed = _run_page("getting-started/gui.md", tmp_path)
    for quoted in ("`U_E` = 296.5 V", "`Z_E` = 0.7718 Ω", "`I_E` = 383.4 A", "`r` = 0.3834"):
        assert quoted in text
    assert "Z_E = 0.7718 Ohm, I_E = 383.4 A, r = 0.3834" in printed
    assert "station_3   296.5 V" in printed


@pytest.fixture(scope="module")
def example():
    project = gi.load_project(EXAMPLE)
    with pytest.warns(gi.ModelAssumptionWarning, match="stand so close together"):
        gi.run_fault(project.network, "F")
    return project.network


def _table(text: str, first_cell: str):
    rows = [line for line in text.splitlines() if line.startswith("| ")]
    for k, row in enumerate(rows):
        if row.startswith(f"| {first_cell} |"):
            return [[c.strip() for c in r.strip("|").split("|")] for r in rows[k:]]
    raise AssertionError(first_cell)


def _number(cell: str) -> float:
    return float(re.match(r"[−-]?[\d.]+", cell).group(0).replace("−", "-"))


def test_explanation_network_columns_are_the_example_project(example):
    text = _page("explanation/touch-and-transfer.md")
    frame = example.res_fault("F")
    rows = {r["frequency_Hz"]: r for r in frame.iter_rows(named=True) if not r["is_rms"]}
    for row in _table(text, "f")[1:4]:
        f = _number(row[0])
        z_field, z_net, dz, u_field, u_net, du = (_number(c.replace("−", "-")) for c in row[1:])
        assert z_net == pytest.approx(rows[f]["Z_E_Ohm"], abs=5e-4)
        assert u_net == pytest.approx(rows[f]["U_vT_max_V"], abs=0.05)
        assert dz == pytest.approx(100 * (z_net - z_field) / z_field, abs=0.06)
        assert du == pytest.approx(100 * (u_net - u_field) / u_field, abs=0.06)


def test_explanation_spacing_differences_follow_from_the_stated_impedances():
    rows = _table(_page("explanation/touch-and-transfer.md"), "House spacing")
    field = [_number(c) for c in rows[1][1:]]
    network = [_number(c) for c in rows[2][1:]]
    stated = [_number(c.replace("−", "-")) for c in rows[3][1:]]
    for f, n, d in zip(field, network, stated, strict=True):
        assert d == pytest.approx(100 * (n - f) / f, abs=0.15)


@pytest.mark.parametrize("column", range(6), ids=["25 m", "50 m", "100 m", "200 m", "400 m", "800 m"])
def test_explanation_estimate_of_the_network_against_the_field(column):
    """The example project with other distances, and with the lower layer of the soil at the PEN."""
    text = _page("explanation/touch-and-transfer.md")
    head, stated_field, stated_estimate = (row[column + 1] for row in _table(text, "Spacing of the houses")[:3])
    field, network = (_number(row[column + 1]) for row in _table(text, "House spacing")[1:3])
    assert _number(stated_field) == pytest.approx(100 * (field / network - 1), abs=0.5)

    net = gi.load_project(EXAMPLE).network
    for name in list(net.branches):
        if name.startswith("PEN"):  # the houses stand 15 m off the line through the station
            metres = math.hypot(15.0, _number(head)) if name == "PEN_ONS_H1" else _number(head)
            net.update_branch(name, length=metres / 1000, specific_earth_resistance=500.0)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", gi.ModelAssumptionWarning)
        said = [record for record in gi.run_fault(net, "F").diagnostics if record.code == "ELECTRODES_CLOSE"]
    if _number(stated_estimate) > 2:
        assert f"Z_E is about {stated_estimate} higher" in said[0].message
        assert said[0].severity == ("warning" if _number(stated_estimate) >= 5 else "info")
    else:
        assert said == []


def test_explanation_estimate_of_the_example_as_it_stands(example):
    text = _page("explanation/touch-and-transfer.md")
    [record] = [record for record in example.results["F"].diagnostics if record.code == "ELECTRODES_CLOSE"]
    share = re.search(r"Z_E is about (\d+ %) higher", record.message).group(1)
    assert f"and there the estimate for 25 m is {share}." in " ".join(text.split())
    assert {name for kind, name in record.elements if kind == "bus"} == {"ONS", "H1", "H2", "H3", "H4", "H5"}


def test_explanation_parallel_connection_and_touch_factor(example):
    text = _page("explanation/touch-and-transfer.md")
    station, house = example.buses["ONS"], example.buses["H1"]
    z_s = abs(station.resolved_characteristic().evaluate(station.specific_earth_resistance, [50.0]).impedance[0])
    z_h = abs(house.resolved_characteristic().evaluate(house.specific_earth_resistance, [50.0]).impedance[0])
    assert f"station {z_s:.2f} Ω, five houses {z_h:.2f} Ω each, together\n{1 / (1 / z_s + 5 / z_h):.3f} Ω" in text
    assert f"from {station.k_touch[50.0]:.3f} alone" in text


def test_en50522_page_maps_the_touch_quantities():
    text = _page("howto/en50522-check.md")
    assert "| `U_vT` | prospective touch voltage | `ResultBus.u_touch`" in text
    assert "`U_transfer_V` of `res_buses()`" in text
    assert "not computed | – |" in text  # U_T with body resistances stays out
    assert "check_touch_voltages" in text
