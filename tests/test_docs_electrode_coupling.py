# tests/test_docs_electrode_coupling.py
"""
The pages on electrodes in the same soil show what the library computes.

The table and the numbers in the text of "Electrodes in the same soil" come from
``docs/snippets/soil.py`` and are computed a second time with the reference
solver of the suite. The code of the example notebook runs here as it stands,
and the numbers its text quotes are compared with what it computes. Where
groundfield is installed, the resistance matrix, the touch voltages and what the
page says about the frequency are calculated again in the field.
"""

import contextlib
import io
import json
import math
import pathlib
import re
import runpy
import warnings

import matplotlib.pyplot as plt
import numpy as np
import polars as pl
import pytest

import groundinsight as gi
from groundinsight.integrations import groundfield as feld

from tests import _reference_mna as ref

ROOT = pathlib.Path(gi.__file__).parents[2]
SNIPPET = ROOT / "docs" / "snippets" / "soil.py"
NOTEBOOK = ROOT / "docs" / "examples" / "electrodes_in_one_soil.ipynb"


def _flat(text: str) -> str:
    """The text with every run of white space as one space, so that a sentence is found across lines."""
    return re.sub(r"\s+", " ", text)


@pytest.fixture(scope="module")
def page() -> str:
    return (ROOT / "docs" / "explanation" / "soil-coupling.md").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def snippet() -> dict:
    """The names of the snippet, and what it prints as ``printed``."""
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed), warnings.catch_warnings():
        # The cases without the coupling, which the table is about.
        warnings.simplefilter("ignore", gi.ModelAssumptionWarning)
        names = runpy.run_path(str(SNIPPET), run_name="docs_snippet")
    return {**names, "printed": printed.getvalue()}


# -- the explanation page -------------------------------------------------------

def test_the_table_shows_every_case(page, snippet):
    """Every row of the table is a case of the snippet, with the numbers it computes."""
    shown = re.findall(r"^\| ((?:station with|feeder with|the same,) [^|]+?) \| (.+) \|$", page, re.M)
    assert shown == [
        (case, f"{alone[0]:.3f} → {together[0]:.3f} | {alone[1]:.1f} → {together[1]:.1f} | "
               f"{bus}: {alone[2]:.1f} → {together[2]:.1f}")
        for case, (bus, alone, together) in snippet["TABLE"].items()]


def _by_the_reference_solver(net: gi.Network, bus: str) -> list:
    """What ``key_figures`` of the snippet returns, from the reference solver."""
    model = ref.package_model(ref.reference_network(net, 50.0, "F"))
    potential = ref.solve_coupled(model)["u"]
    fault = net.faults["F"].bus
    return [abs(ref.driving_point_impedance(model, fault)), abs(potential[fault]), abs(potential[bus])]


def test_the_table_holds_in_the_reference_solver(snippet):
    """The cases of the table, solved again by the reference solver, with and without the coupling."""
    for case, (build, changes, bus) in snippet["CASES"].items():
        _, alone, together = snippet["TABLE"][case]
        net = build()
        for branch, change in changes.items():
            net.update_branch(branch, **change)
        assert _by_the_reference_solver(net, bus) == pytest.approx(alone, rel=1e-9, abs=1e-9), case
        buses, matrix = (("HOUSES", "HOUSES_OHM") if build is snippet["station_with_houses"] else ("FEEDER", "FEEDER_OHM"))
        gi.create_electrode_coupling(name="soil", buses=snippet[buses], resistance_Ohm=snippet[matrix], network=net)
        assert _by_the_reference_solver(net, bus) == pytest.approx(together, rel=1e-9), case


def test_the_numbers_in_the_text(page, snippet):
    text = _flat(page)
    own, table = np.diag(snippet["HOUSES_OHM"]), snippet["TABLE"]
    assert f"ring electrode with four rods, {own[0]:.1f} Ω" in text
    assert {f"{resistance:.1f}" for resistance in own[1:]} == {"10.5"} and "foundation electrodes, 10.5 Ω each" in text
    assert f"mesh electrode, {snippet['FEEDER_OHM'][0][0]:.1f} Ω" in text
    _, alone, together = table["station with five houses"]
    assert f"would have {1 / (1 / own).sum():.2f} Ω in parallel" in text
    assert f"they have {together[0]:.2f} Ω" in text
    assert f"the potential of the soil around them, {table['the same, PEN broken after the first house'][2][2]:.0f} V" in text
    _, alone, together = table["feeder with five stations"]
    rise = [f"{100 * (after / before - 1):.1f} %" for before, after in zip(alone[:2], together[:2], strict=True)]
    assert f"by {rise[0]} against {rise[1]}" in text


def test_the_output_of_the_example(page, snippet):
    """The page shows what the snippet prints, and reads the last house out of it."""
    assert f'```text title="Output"\n{snippet["printed"]}```' in page
    currents = dict(snippet["net"].res_buses("F").filter(~pl.col("is_rms")).select("bus_name", "I_bus_A").iter_rows())
    assert max(snippet["HOUSES"], key=currents.get) == "H5" and "The last house leads most of the current" in page


def test_what_the_overview_pages_say(snippet):
    """The README and the guide quote the station with five houses."""
    _, alone, together = snippet["TABLE"]["station with five houses"]
    readme = _flat((ROOT / "README.md").read_text(encoding="utf-8"))
    assert f"earthing impedance of {together[0]:.1f} Ω then, not {alone[0]:.1f} Ω" in readme


# -- the example notebook -------------------------------------------------------

@pytest.fixture(scope="module")
def notebook() -> tuple:
    """The text of the notebook on one line, the namespace its code cells leave behind and what they print."""
    plt.switch_backend("Agg")
    cells = json.loads(NOTEBOOK.read_text(encoding="utf-8"))["cells"]
    source = {kind: ["".join(cell["source"]) for cell in cells if cell["cell_type"] == kind]
              for kind in ("markdown", "code")}
    namespace: dict = {"__name__": "docs_notebook", "display": lambda frame: None}
    printed = io.StringIO()
    with pl.Config(), contextlib.redirect_stdout(printed):          # the notebook sets how tables print
        for index, code in enumerate(source["code"]):
            code = code.replace("%matplotlib inline\n", "")
            exec(compile(code, f"{NOTEBOOK.name}[{index}]", "exec"), namespace)  # noqa: S102 - our own notebook
    plt.close("all")
    return _flat(" ".join(source["markdown"])), namespace, printed.getvalue()


def test_the_notebook_has_the_matrix_of_the_page(notebook, snippet):
    assert notebook[1]["R"].tolist() == snippet["HOUSES_OHM"]


def test_the_notebook_quotes_the_station_with_houses(notebook):
    text, names, _ = notebook
    # The last sections of the notebook change this network: solve it as it was.
    fresh = names["in_one_soil"](names["station_with_houses"]())
    gi.run_fault(fresh, "F")
    alone, together = names["alone"], fresh
    (z_alone, u_alone), (z, u) = (
        names["at_50_hz"](net.res_fault("F")).select("Z_E_Ohm", "U_E_V").row(0) for net in (alone, together))
    assert f"the earthing impedance is {z:.2f} Ω and not {z_alone:.2f} Ω" in text
    assert f"raises the station to {u:.0f} V and not to {u_alone:.0f} V" in text
    assert f"Six resistances side by side would give {1 / (1 / np.diag(names['R'])).sum():.2f} Ω" in text
    before, after = (names["column"](net, "I_bus_A") for net in (alone, together))
    assert f"the last house {after['H5']:.0f} A instead of {before['H5']:.0f} A" in text
    assert after["S"] > before["S"] and all(after[bus] < before[bus] for bus in ("H2", "H3", "H4"))


def test_the_notebook_quotes_the_hemispheres(notebook):
    text, names, printed = notebook
    alone = names["R_ALONE"] / 2
    assert [round(100 * (names["two_hemispheres"](d * names["RADIUS"]) / alone - 1), 3) for d in (10, 50)] == [10.0, 2.0]
    assert "10 % at ten radii, 2 % at fifty" in text
    assert "+50.00% against no coupling" in printed                                         # touching
    assert f"= {500.0 / (2 * math.pi * names['R'][0, 0]):.1f} m" in text


def test_the_notebook_quotes_the_broken_pen(notebook):
    text, names, printed = notebook
    behind = [names["column"](names["broken_together"], "EPR_V")[bus] for bus in ("H2", "H3", "H4", "H5")]
    assert f"they have {np.mean(behind):.0f} V" in text and max(behind) - min(behind) < 2.0
    assert all(names["column"](names["broken_alone"], "EPR_V")[bus] < 1e-6 for bus in ("H2", "H3", "H4", "H5"))
    assert f"takes {abs(names['currents']['H2']):.0f} A out of the soil" in text and "H2:  -113.9 A into the soil" in printed
    assert abs(sum(names["currents"][bus] for bus in ("H2", "H3", "H4", "H5"))) < 1e-6


def test_the_notebook_shows_what_the_network_says(notebook):
    """The warning without the coupling, the touch factor that is not used, another electrode, an impossible matrix."""
    text, names, printed = notebook
    for code in ("ELECTRODES_CLOSE", "TOUCH_FACTORS_NOT_USED", "ELECTRODE_MISMATCH"):
        assert printed.count(code) == 1, code
    assert "refused: Value error, resistance_Ohm is not the matrix of separate electrodes" in printed
    assert f"times the potential would be {0.31 * names['column'](names['together'], 'EPR_V')['S']:.0f} V" in text


# -- the same in the field ------------------------------------------------------

@pytest.fixture(scope="module")
def gf():
    return pytest.importorskip("groundfield")


def _world(gf):
    """The station and its houses in the soil of the page."""
    world = gf.create_world(soil=gf.TwoLayerSoil(rho_1=100.0, rho_2=500.0, h_1=2.0))
    feld.add_electrode(world, "ring", name="S", position=(0.0, 0.0))
    for k in range(1, 6):
        feld.add_electrode(world, "foundation", name=f"H{k}", position=(25.0 * k, 15.0))
    return world


@pytest.mark.groundfield
def test_the_matrix_and_the_touch_voltages_come_from_the_field(gf, page, notebook, snippet):
    """The call of the page gives the matrix of the snippet and the touch voltages of the table."""
    world, net = _world(gf), snippet["station_with_houses"]()
    adapted = feld.adapt(net, world)
    coupling, = adapted.electrode_couplings.values()
    assert np.abs(np.array(coupling.resistance_Ohm) - np.array(snippet["HOUSES_OHM"])).max() < 1e-4

    engine = gf.create_engine(backend="mom", segment_length=0.5, frequencies=[50.0])
    factor = {}
    for kind in ("ring", "foundation"):
        alone = feld.electrode_world(kind, name="E")(gf.TwoLayerSoil(rho_1=100.0, rho_2=500.0, h_1=2.0))
        gf.create_source(alone, attached_to="E", magnitude=1.0)
        field = engine.solve(alone)
        around = gf.touch_voltage_envelope(field, alone, electrode="E", frequency_index=0, distance=1.0, n_angles=24)[1]
        factor[kind] = np.abs(around).max() / abs(field.input_impedance()[0])

    rows = []
    for broken in (False, True):
        adapted.update_branch("H1-H2", active=not broken)
        gi.run_fault(adapted, "F")
        table = feld.touch_voltages(adapted, world, fault="F", engine=engine).filter(~pl.col("is_rms"))
        rows += [table["U_vT_V"].to_list(),
                 [factor["ring" if bus == "S" else "foundation"] * u for bus, u in table.select("bus_name", "EPR_V").iter_rows()]]
    labels = ("touch voltage in V", "`k_touch` times the potential, in V",
              "touch voltage with the PEN broken after H1, in V", "`k_touch` times the potential, in V")
    assert "\n".join(f"| {label} | {' | '.join(f'{value:.0f}' for value in row)} |"
                     for label, row in zip(labels, rows, strict=True)) in page
    assert 2.0 < max(k / u for k, u in zip(rows[1], rows[0], strict=True)) < 2.1 and "up to twice the voltage" in page
    assert f"its touch voltage is {rows[2][2] / rows[3][2]:.1f} times the product" in _flat(page)
    assert f"groundfield finds {rows[0][0]:.0f} V at the station" in notebook[0]


@pytest.mark.groundfield
def test_what_the_page_says_about_the_frequency(gf, page):
    """Two station rings in the soil that shows it most, the resistance against groundfield's coupling at a frequency."""
    frequencies = [50.0, 250.0, 1000.0]
    soil = gf.TwoLayerSoil(rho_1=100.0, rho_2=500.0, h_1=10.0)
    for metres, limits in ((25.0, (0.5, 2.0, 6.0)), (300.0, (3.0, 9.0, 25.0))):
        world = gf.create_world(soil=soil)
        for name, place in (("A", 0.0), ("B", metres)):
            feld.add_electrode(world, "ring", name=name, position=(place, 0.0))
        resistance = gf.solve_mutual_matrix(world, gf.create_engine(frequencies=[50.0]), ["A", "B"])[0, 1]
        engine = gf.create_engine(frequencies=frequencies, earth_galvanic_model="frequency")
        for place, limit in enumerate(limits):
            z_m = gf.solve_mutual_matrix(world, engine, ["A", "B"], frequency_index=place)[0, 1]
            assert 0.8 * limit < 100 * abs(z_m - resistance) / abs(z_m) < limit, (metres, frequencies[place])
    text = _flat(page)
    assert "25 m apart the coupling at 50, 250 and 1000 Hz differs from them by up to 0.5 %, 2 % and 6 %" in text
    assert "300 m apart by up to 3 %, 9 % and 25 %" in text
