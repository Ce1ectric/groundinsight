# gui/tests/test_formatting.py
"""
Number formatting and parsing of the GUI -- the only arithmetic it does.

The GUI shows the numbers of the DTOs with four significant digits and the
decimal separator of the language, and reads a typed cell back with either
separator (a German user types ``0,8``). Rounding is Python's ``g`` format; the
tests compare against it rather than against hand-written strings where
rounding could be ambiguous.
"""


import re
from pathlib import Path

import pytest

from groundinsight_gui.formatting import format_exact, format_number, format_scale, format_unit, parse_number


@pytest.mark.parametrize(
    "value, language, expected",
    [
        (275.43107335362464, "de", "275,4"),
        (275.43107335362464, "en", "275.4"),
        (0.31000292631538, "de", "0,31"),
        (1000.0, "de", "1000"),
        (1.5e-5, "en", "1.5e-05"),
        (-12.25, "de", "-12,25"),
        (None, "de", "–"),
        (float("nan"), "en", "–"),
        (float("inf"), "de", "–"),
    ],
)
def test_format_number(value, language, expected):
    assert format_number(value, language) == expected


def test_format_number_is_pythons_rounding():
    for value in (187.54548718780015, 0.17825804092290826, 0.6169172832662088):
        assert format_number(value, "en") == f"{value:.4g}"
        assert format_number(value, "de") == f"{value:.4g}".replace(".", ",")


@pytest.mark.parametrize(
    "text, expected",
    [("0,8", 0.8), (" 1.5 ", 1.5), ("1e3", 1000.0), ("-2,5", -2.5), (3, 3.0), (2.25, 2.25)],
)
def test_parse_number(text, expected):
    assert parse_number(text) == expected


@pytest.mark.parametrize("text", ["", "abc", "1,2,3", True, None, "nan", "inf"])
def test_parse_number_rejects(text):
    with pytest.raises(ValueError):
        parse_number(text)


def test_units_are_shown_with_their_symbols():
    assert format_unit("Ohm*m") == "Ω·m"
    assert format_unit("Ohm") == "Ω"
    assert format_unit("km") == "km"
    assert format_unit(None) == ""


@pytest.mark.parametrize(
    "low, high, language, expected",
    [
        (5.505e-13, 196.5, "de", ("0", "196,5")),       # numerical zero of a solve, not 5,505e-13
        (36.62, 934.0, "de", ("36,6", "934")),          # both ends to the same decimal place
        (0.0123, 0.5, "en", ("0.0123", "0.5")),
        (2236.07, 4325.3, "de", ("2236", "4325")),
        (-3.0, 3.0, "en", ("-3", "3")),
    ],
)
def test_the_two_ends_of_a_colour_scale_share_their_decimal_place(low, high, language, expected):
    assert format_scale(low, high, language) == expected


def test_a_numerical_zero_beside_real_values_reads_as_zero():
    from groundinsight_gui.formatting import format_value

    assert format_value(5.89e-15, 18.03, "de") == "0"
    assert format_value(-3e-9, 934.0, "en") == "0"
    # A small value that is a value keeps its digits; so does everything without a larger neighbour.
    assert format_value(0.0366, 934.0, "de") == "0,0366"
    assert format_value(5.89e-15, 5.89e-15, "en") == "5.89e-15"
    assert format_value(None, 1.0, "de") == "–"


def _run_formatter(formatter, values):
    """What a grid shows: the formatter run by node, as the browser runs it."""
    import json
    import shutil
    import subprocess
    node = shutil.which("node")
    if node is None:
        pytest.skip("needs node to run the grid's formatter")
    script = f"const f = {formatter};\nconsole.log(JSON.stringify({json.dumps(values)}.map(v => f({{value: v}}))));"
    return json.loads(subprocess.run([node, "-e", script], capture_output=True, text=True, check=True).stdout)


@pytest.mark.parametrize("language", ["de", "en"])
def test_a_grid_writes_a_number_as_the_tiles_do(language):
    """Pass 20, IO-10: a numerical zero showed as 0,0000000001424 in a grid, as 1,424e-10 on a tile."""
    from groundinsight_gui.formatting import number_formatter
    locale = "de-DE" if language == "de" else "en-US"
    values = [196.5, 0.31000292631538, 1.4241e-10, -2.848e-11, 5e-05, 0.0, 9.9996e-05, 3.65073, 1000.0, -12.25]
    shown = _run_formatter(number_formatter(locale, 4), values)
    assert shown == [format_number(v, language) for v in values]  # second way: Python's g format
    assert _run_formatter(number_formatter(locale, 4), [None, "x"]) == ["–", "–"]
    # Above the digits a grid keeps every digit (a tile writes 1,235e+04).
    assert _run_formatter(number_formatter(locale, 4), [12345.6]) == ["12350"]
    # A ratio shown in percent.
    assert _run_formatter(number_formatter(locale, 4, scale=100.0), [3.65073, 0.874]) == [
        format_number(365.073, language), format_number(87.4, language)]


def test_a_library_value_is_shown_in_words():
    from groundinsight_gui.i18n import value_words
    assert value_words("de", "limit_source") == {"criteria": "Kriterien", "thermal": "thermisch"}
    assert value_words("en", "limit_source") == {"criteria": "criteria", "thermal": "thermal"}
    assert value_words("de", "element") == {"earthing_conductor": "Erdungsleiter", "electrode": "Erder"}
    assert value_words("de", "bus_name") is None
    from groundinsight_gui.formatting import words_formatter
    assert _run_formatter(words_formatter(value_words("de", "limit_source")), ["criteria", "thermal", None, "other"]) \
        == ["Kriterien", "thermisch", "–", "other"]
    assert _run_formatter(words_formatter({True: "ja", False: "nein"}), [True, False, None]) == ["ja", "nein", "–"]


@pytest.mark.parametrize("value", [213.4467315844493, 0.1, 0.025, 1000.0, 1 / 3, 2.5e-7, 1e16, -0.5,
                                   123456789.12345679, 0.30000000000000004])
@pytest.mark.parametrize("language", ["de", "en"])
def test_a_field_shows_a_number_that_reads_back_as_the_same_number(value, language):
    """Pass 20, B.8: a dialog showed twelve digits, and applying it unchanged rounded the value to them."""
    text = format_exact(value, language)
    assert parse_number(text) == value
    assert ("." not in text) if language == "de" else ("," not in text)


def test_a_field_shows_a_whole_number_without_a_decimal_place():
    assert format_exact(1000.0, "de") == "1000" and format_exact(0.025, "de") == "0,025"
    assert format_exact(213.4467315844493, "de") == "213,4467315844493"
    assert format_exact(None, "de") == format_number(None, "de")


# ---------------------------------------------------------------------------
# pass 20, UI-04: one spelling of units, "[km]", in tables, dialogs and studies
# ---------------------------------------------------------------------------

#: Texts that are sentences, not labels: "a limit as a number in V".
_PROSE = {"study_hint_touch", "study_hint_bus_response", "neutral_harmonics_hint", "source_values_hint"}


@pytest.mark.parametrize("language", ["de", "en"])
def test_a_label_writes_its_unit_in_brackets(language):
    from groundinsight_gui.i18n import COLUMN_LABELS, STRINGS
    unit = r"(km|kV|Hz|A|V|s|m|Ω|Ω·m)"
    other = re.compile(rf"( / | in ){unit}(?![\w·²])")
    texts = {**STRINGS[language], **COLUMN_LABELS[language]}
    assert {key: value for key, value in texts.items() if other.search(value) and key not in _PROSE} == {}


def test_no_label_in_the_code_writes_a_unit_after_a_slash():
    import groundinsight_gui
    folder = Path(groundinsight_gui.__file__).parent
    hits = [f"{path.name}: {line.strip()}" for path in folder.glob("*.py") for line in path.read_text("utf-8").splitlines()
            if re.search(r"\"[^\"]* / (km|kV|Hz|A|V|s|Ω·m|Ω)\"", line)]
    assert hits == []


@pytest.mark.parametrize("language", ["de", "en"])
def test_the_columns_of_the_element_tables_carry_their_unit(language):
    from groundinsight_gui.i18n import column_label
    units = {"length": "km", "specific_earth_resistance": "Ω·m", "voltage_level": "kV",
             "impedance_formula": "Ω", "self_impedance_formula": "Ω", "mutual_impedance_formula": "Ω",
             "phase_impedance_formula": "Ω", "R_formula": "Ω", "L_formula": "H", "C_formula": "F",
             "R_self_formula": "Ω", "L_self_formula": "H", "C_self_formula": "F", "R_mutual_formula": "Ω",
             "M_mutual_formula": "H"}
    for column, unit in units.items():
        assert column_label(language, column).endswith(f" [{unit}]"), column
        # The unit of the DTO is not added a second time.
        assert column_label(language, column, unit) == column_label(language, column)
