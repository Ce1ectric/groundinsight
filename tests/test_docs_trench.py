# tests/test_docs_trench.py
"""
The pages on cables in one trench show what the library computes.

The tables and the numbers in the text of "Cables in one trench" come from
``docs/snippets/trench.py`` and are computed a second time with the reference
solver of the suite. The limits the page gives for what the model leaves out
(burial depth, the offset of the cores) are checked with Pollaczek's integral.
The code of the example notebook runs here as it stands, and the numbers its
text quotes are compared with what it computes.
"""

import cmath
import contextlib
import io
import json
import math
import pathlib
import re
import runpy

import matplotlib.pyplot as plt
import numpy as np
import polars as pl
import pytest

import groundinsight as gi

from tests import _reference_mna as ref

ROOT = pathlib.Path(gi.__file__).parents[2]
SNIPPETS = ROOT / "docs" / "snippets"
NOTEBOOK = ROOT / "docs" / "examples" / "cables_in_one_trench.ipynb"


def _snippet(name: str) -> dict:
    with contextlib.redirect_stdout(io.StringIO()):
        return runpy.run_path(str(SNIPPETS / name), run_name="docs_snippet")


def _flat(text: str) -> str:
    """The text with every run of white space as one space, so that a sentence is found across lines."""
    return re.sub(r"\s+", " ", text)


@pytest.fixture(scope="module")
def page() -> str:
    return (ROOT / "docs" / "explanation" / "trench.md").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def snippet() -> dict:
    return _snippet("trench.py")


# -- the explanation page -------------------------------------------------------

def test_the_table_shows_every_case(page, snippet):
    """Every row of the table is a case of the snippet, with the numbers it computes."""
    shown = re.findall(r"^\| ((?:\d feeders|double cable), [^|]+?) \| (.+) \|$", page, re.M)
    expected = []
    for case, (alone, together) in snippet["TABLE"].items():
        cells = [f"{alone[0]:.1f} → {together[0]:.1f}"]
        cells.append("–" if alone[1] is None else f"{alone[1]:.1f} → {together[1]:.1f}")
        cells += [f"{a:.3f} → {b:.3f}" for a, b in zip(alone[2:], together[2:], strict=True)]
        expected.append((case, " | ".join(cells)))
    assert shown == expected


def _by_the_reference_solver(net: gi.Network) -> list:
    """What ``key_figures`` of the snippet returns, from the reference solver; without the column left empty."""
    model = ref.package_model(ref.reference_network(net, 50.0, "F"))
    solution = ref.solve_coupled(model)
    fault = net.faults["F"].bus
    others = [abs(u) for bus, u in solution["u"].items() if bus[0] == "F" and not bus.startswith("F1.")]
    u_e, z_e = abs(solution["u"][fault]), abs(ref.driving_point_impedance(model, fault))
    return [u_e, *([max(others)] if others else []), u_e / (z_e * abs(solution["I_F"])), z_e]


def test_the_table_holds_in_the_reference_solver(snippet):
    """The cases of the table, solved again by the reference solver, with and without the trench."""
    for case, ((net, cables), _) in snippet["CASES"].items():
        alone, together = ([value for value in row if value is not None] for row in snippet["TABLE"][case])
        assert _by_the_reference_solver(net) == pytest.approx(together, rel=1e-9), case
        for name in cables:
            net.update_branch(name, trench=None, trench_position_m=None)
        assert _by_the_reference_solver(net) == pytest.approx(alone, rel=1e-9), case


def _screen_currents(net: gi.Network, cables) -> list:
    currents = {branch.name: complex(branch.i_s_freq[50.0]) for branch in gi.run_fault(net, "F").branches}
    return [currents[name] for name in cables]


def test_the_currents_in_the_text(page, snippet):
    """Screen currents of four feeders and of the double cable, alone and in the trench."""
    text = _flat(page)
    net, cables = snippet["feeders"](4, km=2.0)
    faulted, *_ = map(abs, _screen_currents(net, cables))
    assert f"returns most of the fault current, {faulted:.0f} A of the 1000 A in the case of four feeders" in text
    snippet["lay_in_one_trench"](net, cables, 0.2)
    faulted, *others = map(abs, _screen_currents(net, cables))
    assert (f"{min(others):.0f} to {max(others):.0f} A each, while the screen of the faulted cable now returns "
            f"{faulted:.0f} A") in text

    net, cables = snippet["double_cable"](km=5.0)
    alone = abs(sum(_screen_currents(net, cables)))
    snippet["lay_in_one_trench"](net, cables, 0.2)
    together = abs(sum(_screen_currents(net, cables)))
    assert f"return {together:.0f} A together instead of {alone:.0f} A" in text


def test_the_pairs_of_the_street(page, snippet):
    """The table of pairs shows what ``gi.trench_couplings`` returns for the street."""
    rows = [
        f"| {a} | {b} | {distance:g} | {km:.1f} | {str(same).lower()} | {z_m:.3f} |"
        for a, b, distance, km, same, z_m in snippet["PAIRS"].select(
            "branch_a", "branch_b", "distance_m", "common_length_km", "same_direction", "Z_M_Ohm").iter_rows()
    ]
    assert len(rows) == 2
    assert "\n".join(rows) in page


def test_what_the_readme_says(snippet):
    """The effect the README names is that of four feeders over 2 km."""
    alone, together = snippet["TABLE"]["4 feeders, 2 km, 0.2 m"]
    text = _flat((ROOT / "README.md").read_text(encoding="utf-8"))
    assert (f"with four feeders side by side over 2 km this raises the earth potential rise at the fault by "
            f"{together[0] / alone[0] - 1:.0%}".replace("%", " %")) in text
    assert "that at a station of a neighbouring feeder more than fivefold" in text
    assert 5.0 < together[1] / alone[1] < 6.0


# -- the limits the page gives for the model ------------------------------------

def _mutual(distance_m: float, rho: float, frequency: float) -> complex:
    """Z_M in Ohm for two cables of 1 km, as ``gi.trench_couplings`` returns it."""
    net = gi.create_network(name="pair", frequencies=[frequency])
    cable = gi.standard_branch_types()["NA2XS(F)2Y 1x150RM/25 12/20 kV"]
    electrode = gi.BusType(name="electrode", system_type="station", voltage_level=20.0, impedance_formula="1")
    for name in "AB":
        gi.create_bus(name=name, type=electrode, network=net)
    for name, position in (("K1", 0.0), ("K2", distance_m)):
        gi.create_branch(name=name, type=cable, from_bus="A", to_bus="B", length=1.0, network=net,
                         specific_earth_resistance=rho, trench="T", trench_position_m=position)
    size, angle = gi.trench_couplings(net).select("Z_M_Ohm", "Z_M_degree").row(0)
    return cmath.rect(size, math.radians(angle))


def test_the_burial_depth_may_be_left_out(page):
    """Pollaczek's integral at a depth of 1.2 m, against the formula for the surface of the earth."""
    buried = _snippet("types_from_datasheets.py")["pollaczek_earth_impedance"]
    text = _flat(page)
    for frequency, limit in ((50.0, 0.002), (350.0, 0.006)):
        largest = max(
            abs(_mutual(distance, rho, frequency) / complex(buried(distance, 1.2, rho, frequency)) - 1)
            for rho in (10.0, 100.0, 1000.0, 10000.0) for distance in (0.07, 0.2, 0.5, 1.0))
        assert limit / 2 < largest < limit, frequency
    assert ("At 1.2 m it changes $Z_M$ by less than 0.2 % at 50 Hz and 0.6 % at 350 Hz, in soils from 10 Ω·m on"
            in text)


def test_the_cores_may_count_as_one_axis(page):
    """Two cores 4 cm beside the axis move the distance of 0.2 m to 0.16 m or 0.24 m."""
    axis = _mutual(0.2, 100.0, 50.0)
    largest = max(abs(_mutual(distance, 100.0, 50.0) / axis - 1) for distance in (0.16, 0.24))
    assert 0.02 < largest < 0.03
    assert "at a distance of 0.2 m a shift of 4 cm changes $Z_M$ by less than 3 %" in _flat(page)


def test_the_distance_enters_as_a_logarithm(page, snippet):
    text = _flat(page)
    share = abs(_mutual(1.0, 100.0, 50.0) / _mutual(0.2, 100.0, 50.0))
    assert f"At 1 m the mutual impedance is still {100 * share:.0f} % of that at 0.2 m" in text
    alone, together = snippet["TABLE"]["4 feeders, 2 km, 20 m"]
    assert f"20 m away raises $U_\\text{{E}}$ by {100 * (together[0] / alone[0] - 1):.0f} %" in text
    assert f"(about {round(658 * math.sqrt(100 / 50), -1):.0f} m at 50 Hz and 100 Ω·m)" in text


# -- the example notebook -------------------------------------------------------

@pytest.fixture(scope="module")
def notebook() -> tuple:
    """The text of the notebook on one line, and the namespace its code cells leave behind."""
    plt.switch_backend("Agg")
    cells = json.loads(NOTEBOOK.read_text(encoding="utf-8"))["cells"]
    source = {kind: ["".join(cell["source"]) for cell in cells if cell["cell_type"] == kind]
              for kind in ("markdown", "code")}
    namespace: dict = {"__name__": "docs_notebook"}
    with pl.Config(), contextlib.redirect_stdout(io.StringIO()):          # the notebook sets how tables print
        for index, code in enumerate(source["code"]):
            code = code.replace("%matplotlib inline\n", "")
            exec(compile(code, f"{NOTEBOOK.name}[{index}]", "exec"), namespace)  # noqa: S102 - our own notebook
    plt.close("all")
    return _flat(" ".join(source["markdown"])), namespace


def test_the_notebook_quotes_the_potentials(notebook):
    text, namespace = notebook
    alone, together = (namespace["potentials"](namespace[name]) for name in ("alone", "together"))
    assert f"goes up by {abs(together['A3']) / abs(alone['A3']) - 1:.0%}".replace("%", " %") in text
    before, after = ([f"{abs(u[bus]):.0f} V" for bus in ("B1", "C1")] for u in (alone, together))
    assert f"from {' and '.join(before)} to {' and '.join(after)}" in text
    shift = [abs(math.degrees(cmath.phase(together["A3"] / together[bus]))) for bus in ("B1", "C1")]
    assert min(shift) > 135 and max(shift) < 150 and "about 140° out of phase" in text
    assert abs(together["UW"]) < abs(alone["UW"]) and "The substation goes down" in text
    factors = [namespace["at_50_hz"](namespace[name].res_fault("F"))["r"][0] for name in ("alone", "together")]
    assert "The reduction factor rises from {:.2f} to {:.2f}".format(*factors) in text


def test_the_notebook_quotes_the_impedances_and_the_returned_share(notebook):
    text, namespace = notebook
    z_m = gi.trench_couplings(namespace["together"])["Z_M_Ohm"][0] / 2.0
    own = abs(complex(namespace["together"].branches["K-A1"].mutual_impedance[50.0])) / 2.0
    assert f"0.2 m apart is about {z_m:.2f} Ω/km" in text
    assert f"its own screen is {own:.2f} Ω/km" in text
    share = [
        -sum(namespace["screen_currents"](namespace[name])[f"K-{feeder}1"] for feeder in "ABC").real / 1000.0
        for name in ("together", "alone")]
    assert "{:.0f} % instead of {:.0f} %".format(*(100 * value for value in share)) in text


def test_the_notebook_quotes_the_sweeps_and_its_check(notebook):
    text, namespace = notebook
    effect = [namespace["rise_at_fault"](namespace["build"](distance=d)) / namespace["U_ALONE"] - 1
              for d in (0.07, 1.0, 100.0)]
    assert "From 0.07 m to 1 m the effect falls only from {:.0f} % to {:.0f} %".format(
        *(100 * value for value in effect[:2])) in text
    assert effect[2] > 0.02 and "100 m apart still act on each other" in text
    assert np.all(np.diff(namespace["by_distance"]) < 0) and np.all(np.diff(namespace["by_length"]) > 0)
    assert namespace["largest"] < 1e-12
