# groundinsight_gui/designer.py
"""
The dialog "Design a type": a branch type from a few accessible values.

Cable or overhead line, materials, cross-sections, the formation and its
distances -- the dialog reads these into a :class:`groundinsight.CableDesign`
or a :class:`groundinsight.OverheadLineDesign` and shows what
:func:`groundinsight.design_branch_type` returns: the name, the per-km
figures and the assumptions. It computes nothing itself (rule R2); the
reduction factor on screen is the library's number, formatted.

Adding the type is the same command as taking one from the standard library
(``AddBranchType``), one undo step. A value the library refuses is reported
at its field and blocks "Apply".
"""

import logging
from typing import Any, Dict, List, Optional, Tuple

from nicegui import ui

import groundinsight as gi

from .formatting import format_number, parse_number

logger = logging.getLogger(__name__)

__all__ = ["DEFAULTS", "DATA_SHEET", "FIELDS", "DesignDialog", "preview", "read_design"]

#: Fields per kind: (field of the design, how it is read, key of its choices in
#: :func:`groundinsight.branch_design_options`). ``number`` must be given,
#: ``optional`` may stay empty (the library then estimates or uses the typical
#: value), ``choice`` is one of the options, ``none_or_choice`` adds "none",
#: ``count`` is a small whole number.
FIELDS: Dict[str, List[Tuple[str, str, Optional[str]]]] = {
    "cable": [
        ("construction", "choice", "constructions"),
        ("voltage_level", "number", None),
        ("conductor_material", "choice", "conductor_materials"),
        ("conductor_cross_section_mm2", "number", None),
        ("screen_material", "choice", "screen_materials"),
        ("screen_cross_section_mm2", "number", None),
        ("formation", "choice", "formations"),
        ("axial_spacing_mm", "optional", None),
        ("bonding", "choice", "bondings"),
        ("temperature_C", "number", None),
        ("conductor_resistance", "optional", None),
        ("screen_resistance", "optional", None),
        ("diameter_over_insulation_mm", "optional", None),
        ("insulation_thickness_mm", "optional", None),
        ("outer_diameter_mm", "optional", None),
        ("screen_diameter_mm", "optional", None),
        ("capacitance_nf_per_km", "optional", None),
    ],
    "line": [
        ("conductor", "choice", "line_conductors"),
        ("voltage_level", "number", None),
        ("earthing_conductor", "none_or_choice", "line_conductors"),
        ("earth_wires", "count", None),
        ("earth_wire_spacing_m", "optional", None),
        ("phase_distance_m", "optional", None),
        ("earthing_conductor_distance_m", "optional", None),
        ("mean_height_m", "optional", None),
        ("bundle", "count", None),
        ("bundle_spacing_m", "number", None),
    ],
}

#: The cable fields a data sheet gives; the dialog folds them away.
DATA_SHEET = ("conductor_resistance", "screen_resistance", "diameter_over_insulation_mm",
              "insulation_thickness_mm", "outer_diameter_mm", "screen_diameter_mm", "capacitance_nf_per_km")

#: Choices of the ``count`` fields.
COUNTS = {"earth_wires": [1, 2], "bundle": [1, 2, 3, 4]}

#: What the dialog starts with, as typed text and chosen options.
DEFAULTS: Dict[str, Dict[str, Any]] = {
    "cable": {"construction": "single-core", "voltage_level": "20", "conductor_material": "Al",
              "conductor_cross_section_mm2": "150", "screen_material": "Cu", "screen_cross_section_mm2": "25",
              "formation": "trefoil", "axial_spacing_mm": "", "bonding": "both-ends", "temperature_C": "20",
              **{name: "" for name in DATA_SHEET}},
    "line": {"conductor": "94-AL1/15-ST1A", "voltage_level": "20", "earthing_conductor": "", "earth_wires": 1,
             "earth_wire_spacing_m": "", "phase_distance_m": "", "earthing_conductor_distance_m": "",
             "mean_height_m": "", "bundle": 1, "bundle_spacing_m": "0,4"},
}

_DESIGNS = {"cable": gi.CableDesign, "line": gi.OverheadLineDesign}


def _read(name: str, how: str, raw: Any) -> Any:
    """One field as the design wants it."""
    text = str(raw if raw is not None else "").strip()
    if how in ("choice", "none_or_choice"):
        return text or None
    if how == "count":
        return int(raw)
    if how == "optional" and not text:
        return None
    try:
        return parse_number(text)
    except ValueError:
        raise ValueError(f"{name} = {text!r}: is not a number.") from None


def read_design(kind: str, raw: Dict[str, Any]) -> Any:
    """
    The design of the typed and chosen values.

    Parameters
    ----------
    kind : {"cable", "line"}
        Cable system or overhead line.
    raw : dict
        The values of the dialog by field: text as typed (either decimal
        separator), chosen options as they are.

    Returns
    -------
    groundinsight.CableDesign or groundinsight.OverheadLineDesign
        The design; an empty optional field is ``None``.

    Raises
    ------
    ValueError
        If a field does not read as a number; the message starts with the
        name of the field.
    """
    return _DESIGNS[kind](**{name: _read(name, how, raw.get(name)) for name, how, _ in FIELDS[kind]})


def _complex(real: float, imag: float, language: str) -> str:
    """A complex per-km value as ``a + jb``."""
    sign = "−" if imag < 0 else "+"
    return f"{format_number(real, language)} {sign} j{format_number(abs(imag), language)}"


def _resistance_rows(figures: Dict[str, float], language: str) -> List[Tuple[str, str]]:
    """The reduction factor, the resistances and the equivalent radius of a design."""
    rows = [("design_figure_r", format_number(figures["r"], language))]
    worst = figures.get("r_exact_max")
    if worst is not None and abs(worst - figures["r"]) > 1e-4 * figures["r"]:
        rows.append(("design_figure_r_exact", f"{format_number(figures['r_exact_mean'], language)} / "
                                              f"{format_number(worst, language)}"))
    for key, name in (("design_figure_r_conductor", "R_conductor_Ohm_per_km"),
                      ("design_figure_r_earthing", "R_earthing_Ohm_per_km")):
        if name in figures:
            rows.append((key, format_number(figures[name], language)))
    if "GMR_earthing_m" in figures:
        rows.append(("design_figure_gmr", format_number(1e3 * figures["GMR_earthing_m"], language)))
    return rows


def _rows(result: Any, language: str) -> List[Tuple[str, str]]:
    """The figures of a design as (key of the label, formatted value)."""
    figures, branch_type = result.figures, result.branch_type
    rows = _resistance_rows(figures, language)
    bonded = branch_type.grounding_conductor
    impedances = (("design_figure_z_self", "Z_self"), ("design_figure_z_mutual", "Z_mutual"),
                  ("design_figure_z_phase", "Z_phase")) if bonded else (("design_figure_z_loop", "Z_phase"),)
    for key, name in impedances:
        rows.append((key, _complex(figures[f"{name}_re"], figures[f"{name}_im"], language)))
    for key, value in (("design_figure_capacitance_screen", branch_type.c_shield_nf_per_km),
                       ("design_figure_capacitance_earth", branch_type.c_earth_nf_per_km)):
        if value is not None:
            rows.append((key, format_number(value, language)))
    if branch_type.cross_section_mm2 is not None:
        rows.append(("design_figure_cross_section",
                     f"{format_number(branch_type.cross_section_mm2, language)} ({branch_type.conductor_material})"))
    return rows


def preview(kind: str, raw: Dict[str, Any], language: str) -> Dict[str, Any]:
    """
    What the dialog shows for the typed values.

    Parameters
    ----------
    kind : {"cable", "line"}
        Cable system or overhead line.
    raw : dict
        The values of the dialog by field.
    language : {"de", "en"}
        Language of the number format.

    Returns
    -------
    dict
        ``result`` (the library's :class:`groundinsight.BranchTypeDesign`, or
        ``None`` if a value is refused), ``name`` (the suggested name),
        ``rows`` (label key and formatted value of every figure),
        ``assumptions`` (the library's sentences), ``error`` (the reason of a
        refusal, without the field) and ``field`` (the refused field).
    """
    try:
        result = gi.design_branch_type(read_design(kind, raw))
    except ValueError as exc:
        message = str(exc)
        head, _, reason = message.partition(": ")
        field = head.split(" = ")[0].strip()
        known = field in {name for name, _how, _options in FIELDS[kind]}
        return {"result": None, "name": "", "rows": [], "assumptions": [],
                "error": reason if known else message, "field": field if known else None}
    return {"result": result, "name": result.branch_type.name, "rows": _rows(result, language),
            "assumptions": list(result.assumptions), "error": None, "field": None}


class DesignDialog:
    """
    The dialog "Design a type" of a :class:`~groundinsight_gui.catalogue.TypeDialogs`.

    Parameters
    ----------
    types : TypeDialogs
        The type dialogs of the page; they add the designed type.
    """

    def __init__(self, types: Any) -> None:
        self.types = types
        self.page = types.page
        self.kind = "cable"
        self.raw: Dict[str, Dict[str, Any]] = {kind: dict(values) for kind, values in DEFAULTS.items()}
        self.shown: Dict[str, Any] = {}
        self.name_typed = False
        self.setting_name = False
        self.name_input: Any = None
        self.error_label: Any = None
        self.apply_button: Any = None
        self.typical_label: Any = None

    def t(self, key: str, **values: Any) -> str:
        """The text of ``key`` in the page's language."""
        return self.page.t(key, **values)

    def open(self, *, for_palette: bool = False) -> None:
        """
        Open the dialog.

        Parameters
        ----------
        for_palette : bool
            Opened from the palette: the added type becomes the type of new
            branches.
        """
        with self.page.dialog_host, ui.dialog() as dialog, ui.card().classes(
                "w-[64rem] max-w-full max-h-[90vh] overflow-auto").mark("design-dialog"):
            ui.label(self.t("design_title")).classes("text-base font-medium")
            ui.toggle({"cable": self.t("design_kind_cable"), "line": self.t("design_kind_line")}, value=self.kind,
                      on_change=lambda e: self._set_kind(e.value)).props("no-caps dense").mark("design-kind")
            with ui.row().classes("w-full items-start gap-4 flex-wrap md:flex-nowrap"):
                with ui.column().classes("grow basis-0 min-w-[18rem] gap-1"):
                    self.fields()
                with ui.column().classes("grow basis-0 min-w-[18rem] gap-1"):
                    self.name_input = ui.input(self.t("design_name"), on_change=self._name_changed).classes(
                        "w-full").mark("design-name")
                    self.error_label = ui.label("").classes("text-sm text-red-700").mark("design-error")
                    self.figures()
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(self.t("cancel_dialog"), on_click=dialog.close).props("flat no-caps")
                self.apply_button = ui.button(
                    self.t("apply"), on_click=lambda: self._apply(dialog, for_palette)).props("no-caps").mark(
                    "design-apply")
        dialog.on_value_change(lambda e: None if e.value else dialog.delete())
        self._update()
        dialog.open()

    # -- fields ----------------------------------------------------------------------

    def _options(self, name: str, how: str, key: Optional[str]) -> Dict[Any, str]:
        """The choices of a field with their labels."""
        if how == "count":
            return {count: str(count) for count in COUNTS[name]}
        values = gi.branch_design_options()[key]
        if key == "line_conductors":
            options = {value: value for value in values}
            return {"": self.t("design_no_earthing_conductor"), **options} if how == "none_or_choice" else options
        return {value: self.t("design_option_" + value.replace("-", "_")) for value in values}

    def _field(self, name: str, how: str, key: Optional[str]) -> None:
        """One field of the form, bound to :attr:`raw`."""
        label = self.t(f"design_{name}")
        value = self.raw[self.kind][name]

        def changed(event: Any) -> None:
            self.raw[self.kind][name] = event.value
            self._update()

        if how in ("choice", "none_or_choice", "count"):
            ui.select(self._options(name, how, key), value=value, label=label, on_change=changed).props(
                "dense outlined").classes("w-full").mark(f"design-{name}")
        else:
            ui.input(label, value=value, on_change=changed).props("dense outlined").classes("w-full").mark(
                f"design-{name}")

    @ui.refreshable_method
    def fields(self) -> None:
        """The form of the chosen kind; a cable's data-sheet values fold away."""
        folded = [field for field in FIELDS[self.kind] if field[0] in DATA_SHEET]
        with ui.grid(columns=2).classes("w-full gap-x-2 gap-y-1"):
            for field in FIELDS[self.kind]:
                if field not in folded:
                    self._field(*field)
        if folded:
            with ui.expansion(self.t("design_data_sheet")).props("dense").classes("w-full").mark(
                    "design-data-sheet"):
                with ui.grid(columns=2).classes("w-full gap-x-2 gap-y-1"):
                    for field in folded:
                        self._field(*field)
            self.typical_label = None
        else:
            self.typical_label = ui.label(self._typical()).classes("text-xs text-gray-500").mark("design-typical")

    def _typical(self) -> str:
        """The typical geometry of the line's voltage level, as a hint."""
        try:
            level = parse_number(self.raw["line"]["voltage_level"])
        except ValueError:
            return ""
        geometry = gi.branch_design_options()["line_geometries"].get(level)
        if geometry is None:
            return self.t("design_no_typical", level=format_number(level, self.page.language))
        parts = [f"{self.t('design_' + name).replace(' [m]', '')} {format_number(geometry[name], self.page.language)} m"
                 for name in ("phase_distance_m", "earthing_conductor_distance_m", "mean_height_m")
                 if geometry[name] is not None]
        return self.t("design_typical", level=format_number(level, self.page.language), values="; ".join(parts))

    def _set_kind(self, kind: str) -> None:
        """Cable or overhead line: other fields, a new preview."""
        self.kind = kind
        self.name_typed = False
        self.fields.refresh()
        self._update()

    # -- preview ---------------------------------------------------------------------

    def _name_changed(self, event: Any) -> None:
        """A name typed by the user stays; the suggested one follows the design."""
        if not self.setting_name:
            self.name_typed = bool(str(event.value or "").strip()) and event.value != self.shown.get("name")

    def _update(self) -> None:
        """Compute the preview of the current values and show it."""
        self.shown = preview(self.kind, self.raw[self.kind], self.page.language)
        if self.name_input is None:
            return
        if self.shown["result"] is not None and not self.name_typed:
            self.setting_name = True
            self.name_input.set_value(self.shown["name"])
            self.setting_name = False
        field = self.shown["field"]
        label = f"{self.t('design_' + field)}: " if field else ""
        self.error_label.set_text(f"{label}{self.shown['error']}" if self.shown["error"] else "")
        self.apply_button.set_enabled(self.shown["result"] is not None)
        if self.typical_label is not None:           # a label, not a rebuilt form: typing keeps its focus
            self.typical_label.set_text(self._typical())
        self.figures.refresh()

    @ui.refreshable_method
    def figures(self) -> None:
        """The figures and the assumptions of the design."""
        result = self.shown.get("result")
        if result is None:
            return
        language = self.page.language
        with ui.column().classes("w-full gap-0").mark("design-preview"):
            ui.label(self.t("design_figures_title", f=format_number(result.figures["f"], language),
                            rho=format_number(result.figures["rho"], language))).classes(
                "text-xs tracking-wide text-gray-500")   # not upper case: it would turn "Ω·m" into "Ω·M"
            with ui.grid(columns="auto auto").classes("gap-x-4 gap-y-0 text-sm"):
                for key, value in self.shown["rows"]:
                    ui.label(self.t(key))
                    ui.label(value).classes("tabular-nums")
            if not result.branch_type.grounding_conductor:
                ui.label(self.t("design_no_earthing")).classes("text-sm text-amber-800")
            if self.shown["assumptions"]:
                ui.label(self.t("design_assumptions")).classes("text-xs uppercase tracking-wide text-gray-500 mt-2")
                for note in self.shown["assumptions"]:
                    ui.label(note).classes("text-xs text-gray-600")

    def _apply(self, dialog: Any, for_palette: bool) -> None:
        """Add the designed type; the dialog stays open while a value is refused."""
        result = self.shown.get("result")
        if result is None:
            ui.notify(self.error_label.text or self.t("edit_rejected"), type="negative", multi_line=True)
            return
        self.types.add_type("branch", result.branch_type, self.name_input.value, dialog, for_palette)
