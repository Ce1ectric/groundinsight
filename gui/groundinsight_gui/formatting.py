# groundinsight_gui/formatting.py
"""
Number formatting and parsing -- the only arithmetic the GUI does.

Rule R2 of the service layer: a front end computes no physics, it formats the
numbers of the DTOs. Formatting means four significant digits (the precision
of the input data of a grounding study, not of the solver) and the decimal
separator of the language; parsing means reading a typed cell back with
either separator, because a German user types ``0,8``. Both are pure
functions, tested on their own.
"""

import json
import math
from typing import Any, Dict, Optional, Sequence, Tuple

__all__ = ["DASH", "format_number", "format_scale", "format_unit", "format_value", "frequency_formatter",
           "header_min_width", "mains_frequency", "number_formatter", "parse_number", "words_formatter"]

#: Shown where a DTO carries ``None`` (an undefined or non-finite value).
DASH = "–"

_UNIT_SYMBOLS = {"Ohm*m": "Ω·m", "Ohm": "Ω", "deg": "°"}


def format_number(value: Optional[float], language: str, digits: int = 4) -> str:
    """
    Format a number for display.

    Parameters
    ----------
    value : float or None
        The number; ``None`` and non-finite values show as a dash.
    language : {"de", "en"}
        ``"de"`` uses a decimal comma.
    digits : int, optional
        Significant digits (Python's ``g`` format). Default 4.

    Returns
    -------
    str
        The text.

    Examples
    --------
    >>> format_number(187.54548718780015, "de")
    '187,5'
    >>> format_number(None, "en")
    '–'
    """
    if value is None or isinstance(value, bool):
        return DASH
    number = float(value)
    if not math.isfinite(number):
        return DASH
    text = f"{number:.{digits}g}"
    return text.replace(".", ",") if language == "de" else text


def format_exact(value: Optional[float], language: str) -> str:
    """
    Format a number for an input field: the shortest text that reads back as it.

    A dialog compares what it reads from a field with the value it showed;
    a field rounded to fewer digits than the value has would change it when
    the dialog is applied unchanged (``213.4467315844493`` read back as
    ``213.446731584``).

    Parameters
    ----------
    value : float or None
        The number; ``None`` and non-finite values show as a dash, as in
        :func:`format_number`.
    language : {"de", "en"}
        ``"de"`` uses a decimal comma.

    Returns
    -------
    str
        The text; :func:`parse_number` reads it back as ``value``.

    Examples
    --------
    >>> format_exact(213.4467315844493, "de"), format_exact(1000.0, "de"), format_exact(2.5e-07, "en")
    ('213,4467315844493', '1000', '2.5e-07')
    """
    if value is None or isinstance(value, bool):
        return DASH
    number = float(value)
    if not math.isfinite(number):
        return DASH
    text = repr(number)
    if text.endswith(".0"):
        text = text[:-2]
    return text.replace(".", ",") if language == "de" else text


def number_formatter(locale: str, digits: int, scale: float = 1.0) -> str:
    """
    The AG Grid value formatter of a number column: a number as :func:`format_number` writes it.

    The digits and the decimal separator are the locale's; a magnitude below
    ``1e-4`` -- a numerical zero of a solve beside values in volts -- is
    written with an exponent as Python's ``g`` format writes it
    (``1,424e-10``), not as a run of zeros. Above the digits a grid keeps
    every digit of the integer part (``12350``, where a tile writes
    ``1,235e+04``).

    Parameters
    ----------
    locale : str
        ``"de-DE"`` or ``"en-US"``.
    digits : int
        Significant digits.
    scale : float, optional
        Factor applied before formatting: ``100`` shows a ratio in percent.

    Returns
    -------
    str
        A JavaScript arrow function for a ``:valueFormatter``; a missing or
        non-numeric value shows as a dash.

    Examples
    --------
    >>> number_formatter("de-DE", 4).startswith("p => {")
    True
    """
    options = f"{{maximumSignificantDigits: {digits}, useGrouping: false}}"
    return (
        f"p => {{ const v = {scale!r} * Number(p.value); "
        f"if (p.value == null || p.value === '' || !Number.isFinite(v)) return '{DASH}'; "
        f"const a = Math.abs(v); "
        f"if (a !== 0 && Number(a.toPrecision({digits})) < 1e-4) {{ "
        f"const [m, e] = v.toExponential({digits - 1}).split('e'); "
        f"return Number(m).toLocaleString('{locale}', {options}) + 'e' + (e[0] === '-' ? '-' : '+') "
        f"+ e.replace(/^[+-]/, '').padStart(2, '0'); }} "
        f"return v.toLocaleString('{locale}', {options}); }}"
    )


def frequency_formatter(locale: str, rms: str) -> str:
    """
    The AG Grid value formatter of a frequency column that holds text.

    A long table of the library (the comparison of an outage study) writes
    the frequency as text, ``"50.0"``, to hold ``"RMS"`` in the same column:
    a frequency shows as a number of the locale, ``"RMS"`` as the word of the
    language.

    Parameters
    ----------
    locale : str
        ``"de-DE"`` or ``"en-US"``.
    rms : str
        The word for ``"RMS"``.

    Returns
    -------
    str
        A JavaScript arrow function for a ``:valueFormatter``; a missing value
        shows as a dash, any other text unchanged.

    Examples
    --------
    >>> print(frequency_formatter("de-DE", "Effektivwert"))
    p => p.value == null ? '–' : p.value === 'RMS' ? "Effektivwert" : Number.isFinite(Number(p.value)) ? Number(p.value).toLocaleString('de-DE', {maximumSignificantDigits: 6, useGrouping: false}) : p.value
    """
    return (f"p => p.value == null ? '{DASH}' : p.value === 'RMS' ? {json.dumps(rms, ensure_ascii=False)} : "
            f"Number.isFinite(Number(p.value)) ? Number(p.value).toLocaleString('{locale}', "
            f"{{maximumSignificantDigits: 6, useGrouping: false}}) : p.value")


def words_formatter(words: Dict[Any, str]) -> str:
    """
    The AG Grid value formatter of a column whose values are words of the library.

    Parameters
    ----------
    words : dict
        The library's value and the word shown for it; ``True``/``False``
        for a yes/no column. The row keeps the library's value.

    Returns
    -------
    str
        A JavaScript arrow function for a ``:valueFormatter``: the word, an
        unknown value unchanged, a missing one as a dash.

    Examples
    --------
    >>> print(words_formatter({"criteria": "Kriterien"}))
    p => p.value == null ? '–' : ({"criteria": "Kriterien"})[String(p.value)] || p.value
    >>> print(words_formatter({True: "ja", False: "nein"}))
    p => p.value == null ? '–' : ({"true": "ja", "false": "nein"})[String(p.value)]
    """
    table = json.dumps({json.dumps(k) if isinstance(k, bool) else str(k): v for k, v in words.items()},
                       ensure_ascii=False)
    fallback = "" if all(isinstance(k, bool) for k in words) else " || p.value"
    return f"p => p.value == null ? '{DASH}' : ({table})[String(p.value)]{fallback}"


def mains_frequency(frequencies: Sequence[Optional[float]]) -> Optional[float]:
    """
    The frequency the key figures of a result are shown at.

    The quantities of EN 50522 are those of the power frequency, also where a
    network is solved below it (a low frequency stands for direct current).

    Parameters
    ----------
    frequencies : sequence of float or None
        The frequencies of a result in Hz.

    Returns
    -------
    float or None
        50 Hz if it is one of them, else 60 Hz, else the lowest positive
        one, else the first; ``None`` without any.

    Examples
    --------
    >>> mains_frequency([0.01, 50.0, 1000.0]), mains_frequency([0.0, 16.7, 150.0]), mains_frequency([])
    (50.0, 16.7, None)
    """
    given = [f for f in frequencies if f is not None]
    for mains in (50.0, 60.0):
        match = next((f for f in given if math.isclose(f, mains)), None)
        if match is not None:
            return match
    positive = [f for f in given if f > 0]
    return min(positive) if positive else next(iter(given), None)


def header_min_width(header: str) -> int:
    """
    The narrowest a grid column may get without breaking a word of its header.

    A header wraps between its words; a word wider than its column is cut
    into pieces ("Berührungsspannun / g"). Eight pixels a character and
    room for the sort icon and the padding keep the longest word whole.

    Parameters
    ----------
    header : str
        The header text.

    Returns
    -------
    int
        The ``minWidth`` in pixels, at least 80.

    Examples
    --------
    >>> header_min_width("Berührungsspannung UvT [V]"), header_min_width("Bus")
    (184, 80)
    """
    longest = max((len(word) for word in header.split()), default=0)
    return max(80, 8 * longest + 40)


def format_scale(low: float, high: float, language: str) -> Tuple[str, str]:
    """
    The two ends of a colour scale, rounded to the same decimal place.

    Four significant digits of the larger end fix the decimal place of both,
    so a numerical zero of a solve (``5.5e-13`` V next to ``196.5`` V) reads
    as ``0`` and not in scientific notation.

    Parameters
    ----------
    low, high : float
        The ends of the scale.
    language : {"de", "en"}
        ``"de"`` uses a decimal comma.

    Returns
    -------
    tuple of str
        The texts of ``low`` and ``high``.

    Examples
    --------
    >>> format_scale(5.505e-13, 196.5, "de")
    ('0', '196,5')
    """
    largest = max(abs(low), abs(high))
    decimals = max(0, 3 - math.floor(math.log10(largest))) if largest > 0 else 0

    def text(value: float) -> str:
        fixed = f"{round(value, decimals) + 0.0:.{decimals}f}"
        if "." in fixed:
            fixed = fixed.rstrip("0").rstrip(".")
        fixed = "0" if fixed == "-0" else fixed
        return fixed.replace(".", ",") if language == "de" else fixed

    return text(low), text(high)


def format_value(value: Optional[float], largest: float, language: str, digits: int = 4) -> str:
    """
    Format one value of a set, with the largest of the set in view.

    Like :func:`format_number`, but a value a million times smaller than the
    largest one of its set is a numerical zero of the solve and reads as
    ``0`` (``5.9e-15`` V beside ``18.03`` V), not in scientific notation.

    Parameters
    ----------
    value : float or None
        The number.
    largest : float
        The largest magnitude of the set the value belongs to.
    language : {"de", "en"}
        ``"de"`` uses a decimal comma.
    digits : int, optional
        Significant digits. Default 4.

    Returns
    -------
    str
        The text.

    Examples
    --------
    >>> format_value(5.89e-15, 18.03, "de"), format_value(18.03, 18.03, "de")
    ('0', '18,03')
    """
    if value is not None and not isinstance(value, bool) and abs(float(value)) < 1e-6 * abs(largest):
        return "0"
    return format_number(value, language, digits)


def parse_number(value: Any) -> float:
    """
    Read a number typed into a cell, with a decimal comma or point.

    Parameters
    ----------
    value : str, int or float
        The cell value. A string may use ``,`` or ``.`` as decimal separator
        and an exponent (``1e3``); thousands separators are not accepted.

    Returns
    -------
    float
        The finite number.

    Raises
    ------
    ValueError
        For an empty text, text that is no number, a boolean, ``None`` and
        non-finite numbers.

    Examples
    --------
    >>> parse_number("0,8")
    0.8
    """
    if isinstance(value, bool) or value is None:
        raise ValueError(f"not a number: {value!r}")
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip()
        if text.count(",") > 1 or ("," in text and "." in text):
            raise ValueError(f"not a number: {value!r}")
        try:
            number = float(text.replace(",", "."))
        except ValueError:
            raise ValueError(f"not a number: {value!r}") from None
    if not math.isfinite(number):
        raise ValueError(f"not a finite number: {value!r}")
    return number


def format_unit(unit: Optional[str]) -> str:
    """
    A unit as it is shown: ``Ohm`` as ``Ω``, ``Ohm*m`` as ``Ω·m``.

    Parameters
    ----------
    unit : str or None
        The unit as the DTOs name it (ASCII).

    Returns
    -------
    str
        The display form; empty for ``None``.
    """
    if not unit:
        return ""
    return _UNIT_SYMBOLS.get(unit, unit)
