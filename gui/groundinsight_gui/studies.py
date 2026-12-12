# groundinsight_gui/studies.py
"""
The *Calculation* menu: every study of groundinsight as a job.

Each menu entry opens a small dialog for its parameters and submits one job
request of ``groundinsight.api`` -- the same request a script or a server
would send. The job runs off the page's event loop with progress and cancel
(the page's poller), and its :class:`~groundinsight.api.StudyResultDTO` is
shown in the *Results* tab: the scalar values, every table of the study
(the library's frames, unchanged) and, where it helps, a chart of one of its
columns. Nothing is computed here; a parameter typed into a dialog is read
(numbers with a decimal comma, lists separated by commas) and handed over.

=================  =====================================================
menu entry         job request
=================  =====================================================
outage study       ``OutageStudyRequestDTO``: one scenario per branch
rho-f sweep        ``SweepRequestDTO``: rho values for chosen buses,
                   with the per-bus statistics (``summarize``)
cuts               ``CutsRequestDTO``: one cut per chosen branch
bus response       ``BusResponseRequestDTO``
max. rho scaling   ``MaxRhoRequestDTO``
thermal check      ``ThermalRequestDTO``
EN 50522 check     ``TouchCheckRequestDTO``
transient          ``TransientRequestDTO``
reference cases    ``ReferenceCasesRequestDTO``
=================  =====================================================
"""

import logging
import math
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from nicegui import ui

from groundinsight.api import (
    BusResponseRequestDTO,
    CharacterizeRequestDTO,
    CutDTO,
    CutsRequestDTO,
    MaxRhoRequestDTO,
    OutageScenarioDTO,
    OutageStudyRequestDTO,
    ReferenceCasesRequestDTO,
    StudyResultDTO,
    SweepPointDTO,
    SweepRequestDTO,
    ThermalRequestDTO,
    TouchCheckRequestDTO,
    TableDTO,
    TransientRequestDTO,
    series_statistics,
)

from .formatting import (format_number, frequency_formatter, header_min_width, number_formatter, parse_number,
                         words_formatter)
from .i18n import COLUMN_LABELS, column_label, text, value_words

logger = logging.getLogger(__name__)

__all__ = ["STUDIES", "LimitError", "StudyDialog", "parse_curve", "parse_positive", "parse_numbers", "signal_label", "study_chart",
           "transient_chart", "transient_signals", "transient_statistics"]

#: The studies of the menu, in menu order.
STUDIES = ("outage", "sweep", "cuts", "bus_response", "max_rho", "thermal", "touch", "transient",
           "reference_cases")


def parse_numbers(text: str) -> List[float]:
    """
    Numbers separated by semicolons, or by commas where a comma is not a decimal comma.

    A comma followed by a space, or one of several commas without one,
    separates; a single comma between digits is the decimal comma of
    ``"0,5"``, one number.

    Parameters
    ----------
    text : str
        ``"50; 100; 200"``, ``"50, 100, 200"``, ``"0,5; 1,5"``, ``"0,5, 1,5"``
        or ``"0,5"``.

    Returns
    -------
    list of float
        The numbers.

    Raises
    ------
    ValueError
        If an entry is not a number or there is none.

    Examples
    --------
    >>> parse_numbers("50, 100, 200"), parse_numbers("0,5; 1,5"), parse_numbers("0,5")
    ([50.0, 100.0, 200.0], [0.5, 1.5], [0.5])
    """
    if ";" in text:
        parts = text.split(";")
    elif re.search(r",\s", text):
        parts = re.split(r",\s+", text)
    elif text.count(",") > 1:
        parts = text.split(",")
    else:
        parts = [text]
    values = [parse_number(part) for part in parts if part.strip()]
    if not values:
        raise ValueError("no number given")
    return values


class LimitError(ValueError):
    """
    A typed limit that the library would refuse, and the reason.

    Parameters
    ----------
    key : str
        The text key of the reason: ``"not_a_number"``, ``"not_positive"``,
        ``"curve_too_short"``, ``"curve_not_increasing"`` or
        ``"curve_not_positive"``.
    value : str
        What was typed.
    """

    def __init__(self, key: str, value: str) -> None:
        super().__init__(f"{key}: {value!r}")
        self.key = key
        self.value = value


def parse_positive(text: str) -> float:
    """
    A number greater than zero, as a limit, a duration or a ratio of the criteria.

    Parameters
    ----------
    text : str
        The typed number, with a decimal comma or point.

    Returns
    -------
    float
        The number.

    Raises
    ------
    LimitError
        If the text is no finite number (``"not_a_number"``) or the number
        is not greater than zero (``"not_positive"``).

    Examples
    --------
    >>> parse_positive("0,5")
    0.5
    """
    try:
        value = parse_number(text)
    except ValueError:
        raise LimitError("not_a_number", text) from None
    if not math.isfinite(value):
        raise LimitError("not_a_number", text)
    if value <= 0.0:
        raise LimitError("not_positive", text)
    return value


def parse_curve(text: str) -> Any:
    """
    A limit: one number, or a curve ``t:U; t:U; ...``, checked as the library checks it.

    Parameters
    ----------
    text : str
        ``"80"`` or ``"0,1:600; 1:100"``.

    Returns
    -------
    float or list of (float, float)
        What ``TouchCheckRequestDTO.u_limit`` and the criteria take.

    Raises
    ------
    LimitError
        If a part is no number, the number or a value of the curve is not
        greater than zero, the curve has fewer than two points, or its times
        do not increase: the rules of ``groundinsight.analysis.touch.limit_at``,
        said where the limit is typed instead of where it is used later.

    Examples
    --------
    >>> parse_curve("80"), parse_curve("0,1:600; 1:100")
    (80.0, [(0.1, 600.0), (1.0, 100.0)])
    >>> try:
    ...     parse_curve("0,5:220; 0,5:117")
    ... except LimitError as exc:
    ...     print(exc.key)
    curve_not_increasing
    """

    def number(part: str) -> float:
        try:
            value = parse_number(part)
        except ValueError:
            raise LimitError("not_a_number", text) from None
        if not math.isfinite(value):
            raise LimitError("not_a_number", text)
        return value

    if ":" not in text:
        return parse_positive(text)
    points = []
    for part in (p for p in text.split(";") if p.strip()):
        pieces = part.split(":")
        if len(pieces) != 2:
            raise LimitError("not_a_number", text)
        points.append((number(pieces[0]), number(pieces[1])))
    if len(points) < 2:
        raise LimitError("curve_too_short", text)
    if any(t <= 0.0 or u <= 0.0 for t, u in points):
        raise LimitError("curve_not_positive", text)
    if any(b[0] <= a[0] for a, b in zip(points[:-1], points[1:], strict=True)):
        raise LimitError("curve_not_increasing", text)
    return points


class _RefusedAtFieldError(Exception):
    """An entry was refused and the reason is shown at its field."""


def signal_label(kind: str, name: str) -> str:
    """
    The label of a transient signal: its name, the unit of its kind.

    Parameters
    ----------
    kind : {"epr", "i_branch", "source"}
        The signal kind of ``ResultTransient.to_polars``.
    name : str
        The bus, branch or source.

    Returns
    -------
    str
        ``"B1 [V]"``, ``"L1 [A]"``, ``"S1 [A]"``.

    Examples
    --------
    >>> signal_label("epr", "B1"), signal_label("i_branch", "L1")
    ('B1 [V]', 'L1 [A]')
    """
    return f"{name} [{'V' if kind == 'epr' else 'A'}]"


def transient_signals(dto: StudyResultDTO) -> List[Tuple[str, str]]:
    """
    The ``(kind, name)`` of every signal of a transient study, in table order.

    Parameters
    ----------
    dto : StudyResultDTO
        A result of the ``transient`` study.

    Returns
    -------
    list of (str, str)
        One entry per signal.
    """
    seen: Dict[Tuple[str, str], None] = {}
    for row in dto.tables["series"].rows:
        seen.setdefault((row["signal_kind"], row["name"]), None)
    return list(seen)


def transient_chart(dto: StudyResultDTO, signals: Sequence[Tuple[str, str]]) -> Dict[str, Any]:
    """
    ECharts options of the chosen signals of a transient study over time.

    Parameters
    ----------
    dto : StudyResultDTO
        A result of the ``transient`` study.
    signals : sequence of (str, str)
        ``(kind, name)`` of the signals to draw.

    Returns
    -------
    dict
        A line chart, one series per signal; potentials on the left axis in
        V, currents on the right one in A.
    """
    chosen = set(signals)
    rows = [r for r in dto.tables["series"].rows if (r["signal_kind"], r["name"]) in chosen]
    series = []
    for kind, name in signals:
        series.append({"type": "line", "name": signal_label(kind, name), "showSymbol": False,
                       "yAxisIndex": 0 if kind == "epr" else 1,
                       "data": [[r["time_s"], r["value"]] for r in rows
                                if r["signal_kind"] == kind and r["name"] == name]})
    return {"tooltip": {"trigger": "axis"}, "legend": {"type": "scroll"},
            "xAxis": {"type": "value", "name": "t [s]"},
            "yAxis": [{"type": "value", "name": "[V]"}, {"type": "value", "name": "[A]"}],
            "series": series}


def window_problem(times: Sequence[float], t_start: Optional[float], t_end: Optional[float]) -> Optional[str]:
    """
    Why a window over the samples of a transient holds nothing to compute.

    The library refuses such a window with an English reason; the GUI names
    it at the field instead.

    Parameters
    ----------
    times : sequence of float
        The sample times of the result in s.
    t_start, t_end : float or None
        The window in s, both ends included; ``None`` for the start or the
        end of the result.

    Returns
    -------
    str or None
        ``"window_reversed"`` if it ends before it starts,
        ``"window_empty"`` if no sample lies in it, ``None`` for a window
        that can be computed.

    Examples
    --------
    >>> window_problem([0.0, 0.01, 0.02], 0.02, 0.01), window_problem([0.0, 0.01, 0.02], 0.005, 0.008)
    ('window_reversed', 'window_empty')
    >>> window_problem([0.0, 0.01, 0.02], None, 0.01) is None
    True
    """
    if t_start is not None and t_end is not None and t_end < t_start:
        return "window_reversed"
    low = -math.inf if t_start is None else t_start
    high = math.inf if t_end is None else t_end
    return None if any(low <= t <= high for t in times) else "window_empty"


def transient_statistics(dto: StudyResultDTO, t_start: Optional[float], t_end: Optional[float]) -> TableDTO:
    """
    Minimum, maximum, peak and RMS of every signal over a window.

    The library's own computation (:meth:`groundinsight.ResultTransient.statistics`)
    on the rows of the study.

    Parameters
    ----------
    dto : StudyResultDTO
        A result of the ``transient`` study.
    t_start, t_end : float or None
        The window in s; ``None`` for the start or the end of the result.

    Returns
    -------
    TableDTO
        Table ``statistics``.

    Raises
    ------
    ValueError
        For an empty or reversed window.
    """
    return series_statistics(dto.tables["series"], t_start, t_end)


def study_chart(dto: StudyResultDTO, language: str) -> Optional[Dict[str, Any]]:
    """
    ECharts options for the result of a study, where a chart helps.

    Parameters
    ----------
    dto : StudyResultDTO
        The result.
    language : str
        For the axis names.

    Returns
    -------
    dict or None
        A bar chart of the touch-voltage utilisation per bus, a line chart of
        the transient potentials over time, a bar chart of the RMS EPR per
        bus and scenario of an outage study, or ``None``.
    """
    if dto.study == "touch":
        rows = [r for r in dto.tables["touch"].rows if r["utilisation"] is not None]
        return _bars([r["bus_name"] for r in rows], {"UvT/Ulimit": [r["utilisation"] for r in rows]},
                     column_label(language, "utilisation"))
    if dto.study == "transient":
        return transient_chart(dto, [s for s in transient_signals(dto) if s[0] != "source"])
    if dto.study == "outage":
        # compare_buses() is long: one row per bus, frequency ("RMS" for the
        # RMS row), metric and scenario.
        rows = [r for r in dto.tables["buses"].rows if r["frequency_Hz"] == "RMS" and r["metric"] == "EPR_V"]
        buses = list(dict.fromkeys(r["bus_name"] for r in rows))
        scenarios = list(dict.fromkeys(r["scenario"] for r in rows))
        words = value_words(language, "scenario") or {}
        values = {words.get(s, s): [next((r["value"] for r in rows if r["scenario"] == s and r["bus_name"] == b),
                                         None) for b in buses] for s in scenarios}
        return _bars(buses, values, "EPR [V]")
    return None


def _bars(categories: List[str], series: Dict[str, List[Any]], axis: str) -> Dict[str, Any]:
    """ECharts options of grouped bars."""
    return {"tooltip": {"trigger": "axis"}, "legend": {"type": "scroll"},
            "grid": {"left": 56, "right": 16, "top": 40, "bottom": 60},
            "xAxis": {"type": "category", "data": categories, "axisLabel": {"rotate": 45}},
            "yAxis": {"type": "value", "name": axis},
            "series": [{"type": "bar", "name": name, "data": data} for name, data in series.items()]}


class StudyDialog:
    """
    The parameter dialog of one study.

    Parameters
    ----------
    page : ProjectPage
        The page: session, texts, the selected fault, ``submit_study``.
    study : str
        One of :data:`STUDIES`.
    """

    def __init__(self, page: Any, study: str, owner: Optional[str] = None) -> None:
        self.page = page
        self.study = study
        self.owner = owner
        self.inputs: Dict[str, Any] = {}

    def t(self, key: str, **values: Any) -> str:
        """The text of ``key`` in the page's language."""
        return self.page.t(key, **values)

    def _names(self, table: str) -> List[str]:
        return [r["name"] for r in self.page.session.table(table).rows]

    def _fault(self) -> None:
        faults = self.page.session.fault_names()
        self.inputs["fault"] = ui.select(faults, value=self.page.fault or (faults[0] if faults else None),
                                         label=self.t("fault")).classes("w-full").mark("study-fault")

    def _multi(self, key: str, table: str, label: str) -> None:
        self.inputs[key] = ui.select(self._names(table), multiple=True, value=[], label=label).props(
            "use-chips").classes("w-full").mark(f"study-{key}")

    def _text(self, key: str, label: str, value: str) -> None:
        self.inputs[key] = ui.input(label, value=value).classes("w-full").on(
            "keydown.enter", self.submit).mark(f"study-{key}")

    def open(self) -> None:
        """Build and open the dialog."""
        with self.page.dialog_host, ui.dialog() as self.dialog, ui.card().classes("w-[34rem]").mark(
                "study-dialog"):
            ui.label(self.t(f"study_{self.study}")).classes("text-base font-medium")
            ui.label(self.t(f"study_hint_{self.study}")).classes("text-xs text-gray-500")
            getattr(self, f"_fields_{self.study}")()
            first = next(iter(self.inputs.values()), None)
            if first is not None:
                first.props("autofocus")  # typing starts in the first field
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(self.t("cancel_dialog"), on_click=self.dialog.close).props("flat no-caps")
                ui.button(self.t("run"), icon="play_arrow", on_click=self.submit).props("no-caps").mark(
                    "study-run")
        self.dialog.on_value_change(lambda e: None if e.value else self.dialog.delete())
        self.dialog.open()

    def submit(self) -> None:
        """Build the request and hand it to the page; report what cannot be read."""
        for element in self.inputs.values():
            if getattr(element, "error", None):
                element.error = None
        try:
            request = getattr(self, f"_request_{self.study}")()
        except _RefusedAtFieldError:
            return
        except ValueError as exc:
            ui.notify(f"{self.t('edit_rejected')}: {exc}", type="negative", multi_line=True)
            return
        if self.page.submit_study(request, self.t(f"study_{self.study}")):
            self.dialog.close()

    def value(self, key: str) -> Any:
        """The value of an input."""
        return self.inputs[key].value

    def limit(self, key: str, curve: bool = True) -> Any:
        """
        The limit typed into an input, refused at its field if the library would refuse it.

        Parameters
        ----------
        key : str
            The input.
        curve : bool, optional
            Whether the input takes a curve ``t:U; ...`` too; else only a
            number greater than zero (a duration).

        Returns
        -------
        float or list of (float, float)
            The limit, see :func:`parse_curve` and :func:`parse_positive`.

        Raises
        ------
        _RefusedAtFieldError
            The reason is shown at the field.
        """
        try:
            text = str(self.value(key) or "")
            return parse_curve(text) if curve else parse_positive(text)
        except LimitError as exc:
            self.inputs[key].error = self.t(exc.key, value=exc.value)
            raise _RefusedAtFieldError() from None

    # -- the studies ----------------------------------------------------------------

    def _fields_outage(self) -> None:
        self._fault()
        self._multi("branches", "branches", self.t("study_outage_branches"))

    def _request_outage(self) -> OutageStudyRequestDTO:
        branches = list(self.value("branches") or [])
        if not branches:
            raise ValueError(self.t("study_choose_branches"))
        return OutageStudyRequestDTO(fault=self.value("fault"), scenarios=[
            OutageScenarioDTO(name=self.t("outage_scenario", name=b), disabled_branches=[b]) for b in branches])

    def _fields_sweep(self) -> None:
        self._fault()
        self._multi("buses", "buses", self.t("study_sweep_buses"))
        self._text("rho", self.t("study_rho_values"), "50; 100; 200; 400; 800")

    def _request_sweep(self) -> SweepRequestDTO:
        buses = list(self.value("buses") or []) or self._names("buses")
        language = self.page.language
        points = [SweepPointDTO(label=f"ρ = {format_number(r, language, 6)} Ω·m", bus_rho={b: r for b in buses},
                                parameters={"rho_Ohm_m": r})
                  for r in parse_numbers(self.value("rho"))]
        return SweepRequestDTO(fault=self.value("fault"), points=points)

    def _fields_cuts(self) -> None:
        self._fault()
        self._multi("branches", "branches", self.t("study_cut_branches"))
        self._offer_branches_at_fault()
        self.inputs["fault"].on_value_change(lambda _: self._offer_branches_at_fault())

    def _offer_branches_at_fault(self) -> None:
        """Offer the branches a cut can name: the ones at the bus of the chosen fault."""
        offered = self._branches_at_fault()
        chosen = [name for name in (self.value("branches") or []) if name in offered]
        self.inputs["branches"].set_options(offered, value=chosen)

    def _branches_at_fault(self) -> List[str]:
        """
        The branches at the bus of the chosen fault, as the library's cuts take them.

        Active, with a grounding conductor, between two active buses (the
        grounding branches of ``groundinsight.analysis.decomposition``): a
        cut through any other is refused by the library.
        """
        session = self.page.session
        bus = next((row["bus"] for row in session.table("faults").rows if row["name"] == self.value("fault")), None)
        active = {row["name"] for row in session.table("buses").rows if row["active"]}
        grounded = {row["name"] for row in session.table("branch_types").rows if row["grounding_conductor"]}
        return [row["name"] for row in session.table("branches").rows
                if row["active"] and row["type"] in grounded and bus in (row["from_bus"], row["to_bus"])
                and {row["from_bus"], row["to_bus"]} <= active]

    def _request_cuts(self) -> CutsRequestDTO:
        branches = list(self.value("branches") or [])
        if not branches:
            raise ValueError(self.t("study_choose_branches"))
        return CutsRequestDTO(fault=self.value("fault"), cuts=[CutDTO(name=b, branches=[b]) for b in branches])

    def _fields_bus_response(self) -> None:
        self._fault()
        self.inputs["bus"] = ui.select([""] + self._names("buses"), value="", label=self.t("study_bus")).classes(
            "w-full").mark("study-bus")
        self._text("electrodes", self.t("study_electrodes"), "0,5; 1; 2; 5")

    def _request_bus_response(self) -> BusResponseRequestDTO:
        values = parse_numbers(self.value("electrodes")) if (self.value("electrodes") or "").strip() else []
        return BusResponseRequestDTO(fault=self.value("fault"), bus=self.value("bus") or None,
                                     electrodes={f"{format_number(z, self.page.language, 6)} Ω": z for z in values})

    def _fields_max_rho(self) -> None:
        self._fault()
        self._multi("buses", "buses", self.t("study_scaled_buses"))
        self._text("u_limit", self.t("study_epr_limit"), "1000")

    def _request_max_rho(self) -> MaxRhoRequestDTO:
        buses = list(self.value("buses") or []) or self._names("buses")
        return MaxRhoRequestDTO(fault=self.value("fault"), bus_names=buses,
                                u_limit=parse_number(self.value("u_limit")))

    def _fields_thermal(self) -> None:
        self._fault()
        self.inputs["scope"] = ui.toggle({"conductors": self.t("study_conductors"), "nodes": self.t("study_nodes")},
                                         value="conductors").mark("study-scope")
        self._text("t_k_s", self.t("study_t_k"), "1")
        self._text("r_to_x", "R/X", "0,1")

    def _request_thermal(self) -> ThermalRequestDTO:
        r_to_x = (self.value("r_to_x") or "").strip()
        return ThermalRequestDTO(fault=self.value("fault"), scope=self.value("scope"),
                                 t_k_s=parse_number(self.value("t_k_s")),
                                 r_to_x=parse_number(r_to_x) if r_to_x else None)

    def _fields_touch(self) -> None:
        self._fault()
        self._text("u_limit", self.t("study_touch_limit"), "")
        self._text("t_k_s", self.t("study_t_f"), "0,5")

    def _request_touch(self) -> TouchCheckRequestDTO:
        if not (self.value("u_limit") or "").strip():
            self.inputs["u_limit"].error = self.t("study_limit_needed")
            raise _RefusedAtFieldError()
        limit = self.limit("u_limit")
        duration = self.limit("t_k_s", curve=False) if str(self.value("t_k_s") or "").strip() else None
        if isinstance(limit, list) and duration is not None and not limit[0][0] <= duration <= limit[-1][0]:
            # A curve of a standard is not extrapolated (limit_at): said here, before the job.
            language = self.page.language
            self.inputs["t_k_s"].error = self.t("outside_curve", t0=format_number(limit[0][0], language, 6),
                                                t1=format_number(limit[-1][0], language, 6))
            raise _RefusedAtFieldError()
        return TouchCheckRequestDTO(fault=self.value("fault"), u_limit=limit, t_k_s=duration)

    def _fields_transient(self) -> None:
        self._fault()
        self.inputs["waveform"] = ui.toggle({"step": self.t("study_step"), "sine": self.t("study_sine")},
                                            value="step").mark("study-waveform")
        self._text("amplitude", self.t("study_amplitude"), "1000")
        self._text("t_off", self.t("study_t_off"), "0,02")
        self._text("t_end", self.t("study_t_end"), "0,1")
        self._text("dt", self.t("study_dt"), "0,0001")
        self._multi("observe_branches", "branches", self.t("study_observe_branches"))

    def _request_transient(self) -> TransientRequestDTO:
        t_off = (self.value("t_off") or "").strip()
        return TransientRequestDTO(fault=self.value("fault"), waveform=self.value("waveform"),
                                   observe_branches=list(self.value("observe_branches") or []),
                                   amplitude=parse_number(self.value("amplitude")),
                                   t_off=parse_number(t_off) if t_off else None,
                                   t_end=parse_number(self.value("t_end")), dt=parse_number(self.value("dt")))

    def _fields_reference_cases(self) -> None:
        pass

    def _fields_characterize(self) -> None:
        bus = next(r for r in self.page.session.table("buses").rows if r["name"] == self.owner)
        self.inputs["target"] = ui.toggle({"bus": self.t("char_for_bus", name=self.owner),
                                           "bus_type": self.t("char_for_type", name=bus["type"])},
                                          value="bus").mark("study-target")
        self.inputs["electrode"] = ui.toggle({"ring": self.t("electrode_ring"),
                                              "foundation": self.t("electrode_foundation"),
                                              "rod": self.t("electrode_rod")}, value="ring").mark("study-electrode")
        self._text("dimension", self.t("electrode_dimension"), "")
        self.inputs["soil"] = ui.toggle({"homogeneous": self.t("soil_homogeneous"),
                                         "two_layer": self.t("soil_two_layer")}, value="two_layer").mark("study-soil")
        with ui.row().classes("w-full no-wrap gap-2"):
            self._text("rho_1", "ρ1 [Ω·m]", "100")
            self._text("rho_2", "ρ2 [Ω·m]", "500")
            self._text("h_1", "h1 / m", "2")
        self._text("factors", self.t("char_factors"), "0,5; 1; 2; 4")
        frequencies = "; ".join(format_number(f, self.page.language, 6)
                                for f in self.page.session.summary().frequencies)
        self._text("frequencies", self.t("frequencies") + " [Hz]", frequencies)
        self._text("transfer", self.t("char_transfer"), "")
        self.inputs["backend"] = ui.toggle({"image": "image", "mom": "mom"}, value="image").mark("study-backend")

    def _request_characterize(self) -> CharacterizeRequestDTO:
        kind = self.value("electrode")
        dimension = (self.value("dimension") or "").strip()
        key = {"ring": "radius_m", "foundation": "size_m", "rod": "length_m"}[kind]
        transfer = (self.value("transfer") or "").strip()
        bus = next(r for r in self.page.session.table("buses").rows if r["name"] == self.owner)
        target = self.value("target")
        two_layer = self.value("soil") == "two_layer"
        return CharacterizeRequestDTO(
            electrode=kind, dimensions={key: parse_number(dimension)} if dimension else {},
            soil=self.value("soil"), rho_1=parse_number(self.value("rho_1")),
            rho_2=parse_number(self.value("rho_2")) if two_layer else None,
            h_1=parse_number(self.value("h_1")) if two_layer else None,
            factors=parse_numbers(self.value("factors")), frequencies=parse_numbers(self.value("frequencies")),
            rho_preset=("station" if kind == "ring" else "lv_network") if two_layer else None,
            backend=self.value("backend"), transfer_distances=parse_numbers(transfer) if transfer else [],
            target=target, owner=self.owner if target == "bus" else bus["type"],
            name=f"{self.t('electrode_' + kind)} ({'ρ1/ρ2' if two_layer else 'ρ'})")

    def _request_reference_cases(self) -> ReferenceCasesRequestDTO:
        return ReferenceCasesRequestDTO()


def study_tables(dto: StudyResultDTO) -> List[Tuple[str, Any]]:
    """
    The tables of a study result, in the order they are shown.

    Parameters
    ----------
    dto : StudyResultDTO
        The result.

    Returns
    -------
    list of (str, TableDTO)
        Name and table; the statistics of a sweep first.
    """
    order = ["summary", "touch", "limits", "cuts", "extremes", "sweep", "cases", "rho_max", "buses",
             "branches", "impedances", "series"]
    names = sorted(dto.tables, key=lambda n: order.index(n) if n in order else len(order))
    return [(name, dto.tables[name]) for name in names]


#: Columns of the library's checks that hold a ratio (``I_th / I_adm``,
#: ``U_vT / U_limit``); a table shows them in percent, as the assessment does.
RATIO_COLUMNS = ("utilisation", "utilization")


def grid_options(table: Any, language: str, format_cell: Callable[[str], str]) -> Dict[str, Any]:
    """
    AG Grid options of a read-only study table.

    Numbers show four significant digits, as the result tables do; a ratio
    of a check (:data:`RATIO_COLUMNS`) in percent; a yes/no column and a
    column of library words (:func:`~groundinsight_gui.i18n.value_words`) in
    words of the language. The rows keep the library's values.

    Parameters
    ----------
    table : TableDTO
        The table.
    language : str
        For the headers and words.
    format_cell : callable
        Locale string for the number formatter (``"de-DE"``).

    Returns
    -------
    dict
        The options; rows unchanged.
    """
    locale = format_cell(language)
    columns = []
    for column in table.columns:
        ratio = column.name in RATIO_COLUMNS
        own = f"{table.name}.{column.name}"  # a name this table means otherwise, e.g. the count n of a sweep
        header = column_label(language, own if own in COLUMN_LABELS[language] else column.name,
                              "%" if ratio else None)
        definition = {"field": column.name, "headerName": header, "sortable": True, "resizable": True,
                      "minWidth": max(90, header_min_width(header))}
        words = value_words(language, column.name)
        if column.name == "metric":  # the library's column names, e.g. EPR_V: their headers
            words = {value: column_label(language, value) for value in {row.get("metric") for row in table.rows}
                     if value}
        if column.name == "frequency_Hz" and column.dtype == "str":  # "50.0" beside "RMS"
            definition[":valueFormatter"] = frequency_formatter(locale, text(language, "rms"))
        elif column.dtype in ("float", "int"):
            definition["type"] = "numericColumn"
            definition[":valueFormatter"] = number_formatter(locale, 4, scale=100.0 if ratio else 1.0)
        elif column.dtype == "bool":
            # In words; without cellDataType the grid would draw a checkbox and ignore the formatter.
            definition["cellDataType"] = False
            definition[":valueFormatter"] = words_formatter({True: text(language, "yes"), False: text(language, "no")})
        elif words is not None:
            definition[":valueFormatter"] = words_formatter(words)
        columns.append(definition)
    return {"columnDefs": columns, "rowData": table.rows,
            "defaultColDef": {"minWidth": 90, "flex": 1, "wrapHeaderText": True, "autoHeaderHeight": True},
            "localeText": {"noRowsToShow": text(language, "no_rows")}}
