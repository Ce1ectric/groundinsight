# tests/test_docs_cross_country_fault.py
"""
The pages on the cross-country fault show what the library computes.

The how-to "Cross-country fault" states the output of its script and further
numbers in its text; both are computed here. Its statements about the model are
checked where the answer is known: with ideal electrodes the current is that of
IEC 60909-3, and the current is the same seen from either location. The full
three-phase network is in ``tests/test_program_comparison.py``. The code of the
example notebook runs here as it stands, and the numbers its text quotes are
compared with what it computes.
"""

import contextlib
import io
import itertools
import json
import math
import pathlib
import re
import runpy

import matplotlib.pyplot as plt
import polars as pl
import pytest

import groundinsight as gi

ROOT = pathlib.Path(gi.__file__).parents[2]
SCRIPT = ROOT / "docs" / "snippets" / "cross_country_fault.py"
PAGE = ROOT / "docs" / "howto" / "cross-country-fault.md"
NOTEBOOK = ROOT / "docs" / "examples" / "cross_country_fault.ipynb"


def _run() -> tuple:
    """The namespace of the script and what it prints."""
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        namespace = runpy.run_path(str(SCRIPT), run_name="__main__")
    return namespace, printed.getvalue()


def _flat(text: str) -> str:
    """The text with every run of white space as one space, so that a sentence is found across lines."""
    return re.sub(r"\s+", " ", text)


def _screen_currents(script: dict, first: str, second: str) -> dict:
    """Current in the screens of every cable in A, with the faults at two stations."""
    script["solve"](first, second)
    frame = script["net"].res_branches("first").filter(~pl.col("is_rms"))
    return dict(frame.select("branch_name", "I_branch_A").iter_rows())


@pytest.fixture(scope="module")
def script() -> dict:
    return _run()[0]


@pytest.fixture(scope="module")
def page() -> str:
    return _flat(PAGE.read_text(encoding="utf-8"))


# -- the how-to -----------------------------------------------------------------

def test_the_page_shows_the_output_of_the_script():
    shown = re.search(r'^```text title="Output of cross_country_fault.py"\n(.*?)^```', PAGE.read_text(encoding="utf-8"),
                      re.M | re.S)
    assert shown is not None
    assert shown[1].splitlines() == _run()[1].splitlines()


def test_the_pair_in_the_text(page, script):
    """Current and potentials for the faults at A3 and B2."""
    u = script["potentials"]
    assert f"With the faults at A3 and B2 a current of {script['at_a3']['I_F_A']:.0f} A flows" in page
    assert f"A3 rises to {abs(u['A3']):.0f} V and B2 to {abs(u['B2']):.0f} V" in page
    assert f"between A3 and B2 there are {abs(u['A3'] - u['B2']):.0f} V" in page
    assert abs(u["A3"] - u["B2"]) > 0.99 * (abs(u["A3"]) + abs(u["B2"])) and u["B3"] == 0


def test_the_current_is_the_same_from_either_location(script):
    for first, second in itertools.combinations(script["net"].buses, 2):
        there, back = script["solve"](first, second)["I_F_A"], script["solve"](second, first)["I_F_A"]
        assert there == pytest.approx(back, rel=1e-12), (first, second)


def test_the_worst_second_location(page, script):
    """The substation for five of seven stations, B3 for the two others."""
    worst = dict(script["highest"].select("fault_bus", "second").iter_rows())
    assert worst == {"UW": "B3", "B1": "B3"} | dict.fromkeys(("A1", "A2", "A3", "B2", "B3"), "UW")
    assert "The substation is the worst second location for five of the seven stations." in page
    with_uw = {row["fault_bus"]: row for row in script["with_uw"].iter_rows(named=True)}
    b3 = with_uw["B3"]
    assert f"B3 reaches {b3['U_E_V'] / 1000:.1f} kV, since its electrode carries the full {b3['I_F_A']:.0f} A" in page
    assert b3["U_E_V"] == pytest.approx(b3["I_F_A"] * abs(complex(script["net"].buses["B3"].impedance[50.0])))
    assert with_uw["UW"]["I_F_A"] == pytest.approx(math.sqrt(3) / 2 * script["I_K3"]) and with_uw["UW"]["U_E_V"] == 0
    pairs = script["pairs"].filter(pl.col("second") == "UW")
    for row in pairs.iter_rows(named=True):
        assert row["U_E_V"] == pytest.approx(with_uw[row["fault_bus"]]["U_E_V"], rel=1e-9)


def test_leaving_out_the_common_way(page, script):
    """The current is then too high, by the shares in the text."""
    net, too_high = script["net"], {}
    for first, second in itertools.combinations(net.buses, 2):
        exact = script["solve"](first, second)["I_F_A"]
        net.sources["second"].source_impedance = {50.0: 2 * script["Z_Q"]}
        gi.run_fault(net, "first")
        too_high[first, second] = net.res_fault("first")["I_F_A"][0] / exact - 1
    assert min(too_high.values()) > -1e-12
    assert (f"never too low: by {100 * too_high['B1', 'B3']:.0f} % for B1 and B3, "
            f"by {100 * too_high['A2', 'A3']:.0f} % for A2 and A3") in page


def test_the_formula_of_iec_60909_3(page, script):
    """The numbers in the text, and the calculation by hand."""
    formula, solve, net = script["iec_60909_3"], script["solve"], script["net"]
    cables, line = (formula("A3", second) for second in ("B2", "B3"))
    assert f"the formula gives {cables:.0f} A instead of {solve('A3', 'B2')['I_F_A']:.0f} A" in page
    assert f"it gives {line:.0f} A instead of {solve('A3', 'B3')['I_F_A']:.0f} A" in page
    electrode = complex(net.buses["B3"].impedance[50.0]).real
    assert f"{line:.0f} A · {electrode:.2f} Ω = {line * electrode / 1000:.1f} kV" in page
    assert line * electrode > script["E"]

    z_q = script["Z_Q"]
    way = sum(complex(branch.phase_impedance[50.0]) for name, branch in net.branches.items() if name != "B2-B3")
    assert f"= {abs(z_q):.3f}\\ \\Omega$" in page
    assert f"add up to ${way.real:.3f} + j\\,{way.imag:.3f}\\ \\Omega$" in page
    assert f"$2\\,Z_Q = {2 * z_q.real:.3f} + j\\,{2 * z_q.imag:.3f}\\ \\Omega$" in page
    assert f"the loop has {abs(way + 2 * z_q):.4f} Ω, and the formula gives" in page
    assert f"22\\,000/{abs(way + 2 * z_q):.4f} = {cables:.0f}$ A" in page
    assert f"the electrode of {electrode:.4f} Ω" in page


def test_the_formula_is_the_network_with_ideal_electrodes():
    """1e-6 Ohm at every station, every pair of locations."""
    script, _ = _run()
    ideal = gi.BusType(name="ideal", system_type="Station", voltage_level=20.0, impedance_formula="1e-6")
    for name in script["net"].buses:
        script["net"].update_bus(name, type=ideal)
    for first, second in itertools.combinations(script["net"].buses, 2):
        assert script["solve"](first, second)["I_F_A"] == pytest.approx(
            script["iec_60909_3"](first, second), rel=1e-5), (first, second)


def test_the_screens_in_the_text(page, script):
    """Share of the screens, thermal currents for 1 s and 0.5 s."""
    net, ends = script["net"], script["solve"]("B1", "B2")
    limits = {
        t_k_s: gi.check_conductor_limits(net, "first", t_k_s=t_k_s, r_to_x=script["loop"].real / script["loop"].imag)
        .row(by_predicate=pl.col("branch_name") == "B1-B2", named=True) for t_k_s in (1.0, 0.5)}
    long, short = limits[1.0], limits[0.5]
    assert f"Between B1 and B2 they return {100 * long['I_s_rms_A'] / ends['I_F_A']:.0f} % of it" in page
    assert (f"the thermally equivalent current is {long['I_th_A']:.0f} A, and the screens of 16 mm² admit "
            f"{long['I_admissible_A']:.0f} A. For 0.5 s they admit {short['I_admissible_A']:.0f} A") in page
    assert not long["within_limit"] and short["within_limit"]


def test_the_faults_that_load_a_cable_most(page, script):
    """The two at its ends, or a pair near them that loads it by less than 1 % more."""
    assert "The screens of a cable carry the highest current when the two faults sit at or near its ends." in page
    net = script["net"]
    found = {pair: _screen_currents(script, *pair) for pair in itertools.combinations(net.buses, 2)}
    for branch in net.branches.values():
        if branch.type.grounding_conductor:
            at_its_ends = found[branch.from_bus, branch.to_bus][branch.name]
            assert max(currents[branch.name] for currents in found.values()) < 1.01 * at_its_ends, branch.name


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


def test_the_notebook_has_the_network_of_the_how_to(notebook, script):
    _, namespace = notebook
    assert namespace["SECTIONS"] == script["SECTIONS"] and namespace["E"] == script["E"]
    assert complex(namespace["Z_Q"]) == pytest.approx(script["Z_Q"], rel=1e-12)
    same = pl.DataFrame(script["pairs"]).select("second", "fault_bus", "I_F_A", "U_E_V")
    for row, other in zip(same.sort("second", "fault_bus").iter_rows(),
                          namespace["pairs"].select(same.columns).sort("second", "fault_bus").iter_rows(), strict=True):
        assert row[:2] == other[:2] and row[2:] == pytest.approx(other[2:], rel=1e-9)


def test_the_notebook_quotes_the_first_fault():
    """Charging current and potential with one earth fault, as in the notebook before the second one."""
    script, _ = _run()
    net = script["net"]
    net.remove_source("second")
    net.faults["first"].bus = "A3"
    gi.create_isolated_neutral(name="neutral", bus="UW", voltage_level=20.0, network=net)
    gi.run_fault(net, "first")
    figures = net.res_fault("first").row(0, named=True)
    text = "".join("".join(cell["source"]) for cell in json.loads(NOTEBOOK.read_text(encoding="utf-8"))["cells"])
    assert f"{figures['I_F_A']:.0f} A raise the station by {figures['U_E_V']:.0f} V" in _flat(text)


def test_the_notebook_quotes_the_second_fault(notebook):
    """Current, potentials and the share of the screens for the faults at A3 and B2, and at A2 and A3."""
    text, namespace = notebook
    figures, u = namespace["cross_country_fault"]("A3", "B2"), namespace["potentials"]()
    assert f"Now {figures['I_F_A']:.0f} A flow, and both stations rise to more than 3 kV" in text
    assert min(abs(u["A3"]), abs(u["B2"])) > 3000 and u["B3"] == 0
    assert f"with {abs(u['A3'] - u['B2']) / 1000:.1f} kV between them" in text
    assert all(float(row["screens"].rstrip("%")) > 80 for row in namespace["rows"])
    a2, a3 = namespace["cross_country_fault"]("A2", "A3"), namespace["cross_country_fault"]("A3", "A2")
    assert f"{a2['U_E_V']:.0f} V at A2 and {a3['U_E_V']:.0f} V at A3, with {a2['I_F_A']:.0f} A between them" in text


def test_the_notebook_solves_the_same_network_by_hand(notebook):
    _, namespace = notebook
    assert len(namespace["deviations"]) == 42 * 8
    assert namespace["largest"] < 1e-12


def test_the_notebook_quotes_the_electrode_and_its_limits(notebook):
    """From an ideal electrode, where the current is the largest, to none, where the voltage is c U_n."""
    text, namespace = notebook
    (largest, _), (small, _), (current, rise), (_, high), (_, none) = (
        namespace["at_b3"](ohm) for ohm in (1e-6, 0.1, 5.9, 100.0, 1e6))
    e = namespace["E"] / 1000
    assert small > 0.99 * largest and "Below 0.1 Ω the electrode no longer limits the current" in text
    assert high > 0.98 * e and "Above 100 Ω it takes nearly the whole voltage" in text
    assert none == pytest.approx(e, rel=1e-4) and f"= {e:.0f} kV, line to line" in text
    assert 0.45 < current / largest < 0.55 and 0.63 < rise / e < 0.70
    assert "it cuts the current to about half and takes two thirds of the voltage" in text


# -- the term -------------------------------------------------------------------

def _prose(path: pathlib.Path) -> str:
    """The text of a page on one line; of a notebook the sources of its cells."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".ipynb":
        text = "\n".join("".join(cell["source"]) for cell in json.loads(text)["cells"])
    return _flat(text)


def test_double_earth_fault_is_named_as_the_term_of_en_50522():
    """The documentation says cross-country fault; the other term only stands next to the standard that uses it."""
    pages = [path for path in (ROOT / "docs").rglob("*") if path.suffix in (".md", ".ipynb")]
    named = [match for path in pages for match in re.findall(r".{0,20}double[ -]earth[ -]fault", _prose(path), re.I)]
    assert named and all("EN 50522 a double earth fault" in place for place in named), named
