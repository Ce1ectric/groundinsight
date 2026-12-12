# groundinsight_gui/plan.py
"""
The network plan: palette, canvas, properties, element dialogs.

Every gesture on the canvas becomes a command of ``groundinsight.api``:

==========================  ==================================================
gesture                     command
==========================  ==================================================
click with *Bus*            ``PlaceBus`` (a bus of the palette's bus type)
click with *Source bus*     ``Batch``: ``PlaceBus`` + ``AddSource``
drag bus to bus, *Branch*   ``AddBranch`` (the palette's branch type, 1 km)
click a bus with *Fault*    ``AddFault`` (scaling 1 at every frequency)
drag a symbol               ``MoveNodes``
*Delete*                    ``RemoveBranch``, or for a bus a ``Batch`` that
                            removes its faults, sources and branches first;
                            for several selected elements one ``Batch``
dialog *Apply*              one ``Batch`` of every change (rename last)
auto layout                 ``AutoLayout`` (library, or positions from elkjs)
Ctrl/Cmd+C, then +V         one ``Batch``: a ``PlaceBus`` per copied bus (with
(or Ctrl/Cmd+D)             its own characteristic and its infeed), an
                            ``AddBranch`` per copied branch
right click                 the context menu: the gestures above for the
                            element under the pointer, ``UpdateBranch`` for
                            its switch, ``AddSource`` for an infeed
*Esc*                       no command: the selection tool, nothing selected
Ctrl/Cmd+A                  no command: every bus and branch selected
==========================  ==================================================

so a rejected gesture changes nothing and every accepted one is one undo
step. Several elements are selected with Shift, Ctrl or Cmd and a click, or
with Shift and a dragged frame; a selected group is moved and deleted as one. New elements get the first free name of their kind (``B1``, ``L1``,
``I1``, ``F1``, ...), which the dialog renames.
"""

import json
import logging
import math
from typing import Any, Callable, Dict, List, Optional, Tuple

from nicegui import events, ui

from groundinsight.api import (
    AddBranch,
    AddFault,
    AddNeutral,
    AddSource,
    AutoLayout,
    Batch,
    ClearCharacteristic,
    Command,
    ImportCharacteristic,
    MoveNodes,
    PlaceBus,
    ProjectError,
    RemoveFault,
    RemoveNeutral,
    RemoveSource,
    RenameBranch,
    RenameBus,
    RenameFault,
    RenameNeutral,
    RenameSource,
    SetColourScheme,
    UpdateBranch,
    UpdateBus,
    UpdateFault,
    UpdateNeutral,
    UpdateSource,
    duplication,
    groundfield_available,
    removal,
)

from .canvas import CANVAS_CSS, TOOLS, NetworkCanvas
from .colouring import MODES, RESULT_MODES, UTILISATION_MODES, Colouring, colour
from .formatting import DASH, format_exact, format_number, format_scale, format_unit, format_value, parse_number
from .i18n import column_label
from .theme import side_toggle
from .studies import grid_options

logger = logging.getLogger(__name__)

__all__ = ["DEFAULT_BRANCH_LENGTH_KM", "DEFAULT_SOURCE_A", "PlanView", "free_name"]

#: Length of a newly drawn branch, in km; the dialog changes it.
DEFAULT_BRANCH_LENGTH_KM = 1.0

#: Current of a newly drawn infeed at every network frequency, in A.
DEFAULT_SOURCE_A = 1000.0

#: The context menus of the canvas: per group the entries ``(action, text
#: key, options)``. ``Mod`` is Ctrl or Cmd; ``when`` shows an entry only for
#: an element that is in (``"active"``) or out of service (``"inactive"``).
CONTEXT_MENUS: Dict[str, List[Tuple[str, str, Dict[str, Any]]]] = {
    "bus": [("open", "edit", {}), ("duplicate", "menu_duplicate", {"key": "Mod+D"}),
            ("fault", "menu_fault", {"rule": True}), ("source", "menu_source", {}),
            ("show_row", "menu_show_row", {"rule": True}),
            ("delete", "delete", {"danger": True, "rule": True, "key": "Del"})],
    "branch": [("open", "edit", {}), ("duplicate", "menu_duplicate", {"key": "Mod+D"}),
               ("open_switch", "menu_open_switch", {"rule": True, "when": "active"}),
               ("close_switch", "menu_close_switch", {"rule": True, "when": "inactive"}),
               ("show_row", "menu_show_row", {"rule": True}),
               ("delete", "delete", {"danger": True, "rule": True, "key": "Del"})],
    "group": [("duplicate", "menu_duplicate", {"key": "Mod+D"}),
              ("delete", "delete", {"danger": True, "rule": True, "key": "Del"})],
    "pane": [("place_bus", "menu_place_bus", {}), ("paste", "menu_paste", {"key": "Mod+V"}),
             ("select_all", "menu_select_all", {"rule": True, "key": "Mod+A"}), ("fit", "menu_fit", {})],
}

TOOL_ICONS = {"select": "near_me", "bus": "radio_button_unchecked", "source_bus": "crop_square",
              "branch": "timeline", "fault": "flash_on"}


def free_name(prefix: str, taken: List[str]) -> str:
    """
    The first name ``<prefix><n>`` (n = 1, 2, ...) not in ``taken``.

    Parameters
    ----------
    prefix : str
        ``"B"``, ``"L"``, ``"I"``, ``"F"``, ...
    taken : list of str
        Names in use.

    Returns
    -------
    str
        The name.

    Examples
    --------
    >>> free_name("B", ["B1", "B3"])
    'B2'
    """
    used = set(taken)
    n = 1
    while f"{prefix}{n}" in used:
        n += 1
    return f"{prefix}{n}"


def search_match(options: Dict[str, str], text: str) -> Optional[str]:
    """
    The element a text typed into the search of the plan means, for Enter.

    The element of exactly that name, else the first one whose label contains
    the text: the one the list of the search shows first. Upper and lower
    case are the same, spaces around the text are ignored.

    Parameters
    ----------
    options : dict of str to str
        The options of the search, ``"bus:<name>"`` or ``"branch:<name>"`` to
        their label.
    text : str
        The typed text.

    Returns
    -------
    str or None
        The key of the option, None if no element has the text in its label.

    Examples
    --------
    >>> options = {"bus:b119": "b119", "bus:b19": "b19"}
    >>> search_match(options, "B19"), search_match(options, "19")
    ('bus:b19', 'bus:b119')
    """
    needle = text.strip().lower()
    if not needle:
        return None
    for key in options:
        if key.split(":", 1)[1].lower() == needle:
            return key
    return next((key for key, label in options.items() if needle in label.lower()), None)


class PlanView:
    """
    The plan tab of a :class:`~groundinsight_gui.app.ProjectPage`.

    Parameters
    ----------
    page : ProjectPage
        The page; its session, texts, fault selection and refresh.
    """

    def __init__(self, page: Any) -> None:
        self.page = page
        self.tool = "select"
        self.mode = "type"
        self.selection: List[Tuple[str, str]] = []
        self.bus_type: Optional[str] = None
        self.branch_type: Optional[str] = None
        self.canvas: Optional[NetworkCanvas] = None
        self.dialog_host: Optional[Any] = None
        self.type_selects: Dict[str, Any] = {}
        self.tool_toggle: Optional[Any] = None
        self.search: Optional[Any] = None
        self.fault_select: Optional[Any] = None
        self.run_button: Optional[Any] = None
        self.spinner: Optional[Any] = None
        # A solve started from the plan shows its result in the plan when it ends.
        self.show_result = False
        # What Ctrl/Cmd+C took: names, not values -- a paste copies the
        # elements as they are then, and leaves out what was deleted since.
        self.clipboard: List[Tuple[str, str]] = []
        # Whether the result the plan is coloured by is older than the inputs.
        self.result_stale = False
        # The colouring on the canvas; the legend shows the same one.
        self.colours: Optional[Colouring] = None

    # -- helpers ------------------------------------------------------------------

    @property
    def session(self) -> Any:
        """The page's session."""
        return self.page.session

    def t(self, key: str, **values: Any) -> str:
        """The text of ``key`` in the page's language."""
        return self.page.t(key, **values)

    @property
    def selected(self) -> Optional[Tuple[str, str]]:
        """The selected element ``(kind, name)``; ``None`` for none or several."""
        return self.selection[0] if len(self.selection) == 1 else None

    def apply(self, command: Command) -> bool:
        """
        Apply a command and refresh the page; report a rejection.

        Parameters
        ----------
        command : Command
            The command.

        Returns
        -------
        bool
            Whether it was applied.
        """
        try:
            report = self.session.apply(command)
        except ValueError as exc:  # CommandError is a ValueError
            ui.notify(f"{self.t('edit_rejected')}: {exc}", type="negative", multi_line=True)
            self.refresh()  # a dragged symbol goes back to its place
            return False
        self.page._notify_diagnostics(report.diagnostics)
        self.page._after_change()
        return True

    def _names(self, table: str) -> List[str]:
        """The names in an element table."""
        return [row["name"] for row in self.session.table(table).rows]

    def colouring(self, diagram: Any = None) -> Colouring:
        """
        The colours of the current mode.

        Parameters
        ----------
        diagram : DiagramDTO, optional
            The diagram to colour; default the session's current one.

        Returns
        -------
        Colouring
            Colours, legend and the values of a numerical mode.
        """
        if diagram is None:
            diagram = self.session.diagram()
        result = None
        if self.mode in RESULT_MODES and self.page.fault:
            result = self.session.result(self.page.fault)
        self.result_stale = bool(result is not None and result.stale)
        check = self.session.check() if self.mode == "diagnostics" else None
        assessment = None
        if self.mode in UTILISATION_MODES and result is not None:
            try:
                assessment = self.session.assessment(self.page.fault)
            except ProjectError:
                assessment = None
        self.colours = colour(self.mode, diagram, result=result, check=check, assessment=assessment,
                              areas=self._supply_rows() if self.mode == "supply_area" else None,
                              levels=self._branch_levels() if self.mode == "voltage_level" else None,
                              language=self.page.language)
        return self.colours

    def _supply_rows(self) -> List[Dict[str, Any]]:
        """The rows of the session's supply areas; none where they cannot be formed."""
        try:
            rows = self.session.supply_areas().rows
        except ValueError:
            return []
        return [{**row, **{key: json.loads(row[key]) for key in ("feeding_elements", "buses", "branches")}}
                for row in rows]

    def _branch_levels(self) -> Dict[str, Optional[float]]:
        """Voltage level of the type of every branch, in kV."""
        of_type = {row["name"]: row.get("voltage_level") for row in self.session.table("branch_types").rows}
        return {row["name"]: of_type.get(row["type"]) for row in self.session.table("branches").rows}

    def neutral_texts(self) -> Dict[str, List[str]]:
        """
        What the plan writes at a bus with a neutral point.

        Returns
        -------
        dict of str to list of str
            Per bus, for each active neutral-point element there:
            ``"<level> kV · <treatment>"``.
        """
        texts: Dict[str, List[str]] = {}
        language = self.page.language
        for row in self.session.table("neutrals").rows:
            if row["active"]:
                texts.setdefault(row["bus"], []).append(
                    f"{format_number(row['voltage_level'], language, 4)} kV · {self.t('neutral_' + row['kind'])}")
        return texts

    def area_text(self, bus: str, level: Optional[float] = None) -> Optional[str]:
        """
        The supply area of a bus in one line.

        Parameters
        ----------
        bus : str
            A bus.
        level : float, optional
            The voltage level in kV, where several areas meet at the bus;
            default the first area with a neutral-point element.

        Returns
        -------
        str or None
            Capacitive earth-fault current, coil current, detuning and
            residual current of the area; ``None`` if no area with a
            neutral-point element holds the bus.
        """
        language = self.page.language

        def shown(value: Optional[float], factor: float = 1.0) -> str:
            return DASH if value is None else format_number(factor * value, language, 4)

        for row in self._supply_rows():
            if bus not in row["buses"] or row["I_CE_A"] is None:
                continue
            if level is not None and abs(row["voltage_level_kV"] - level) > 1e-9 * level:
                continue
            return self.t("neutral_area", level=format_number(row["voltage_level_kV"], language, 4),
                          ice=shown(row["I_CE_A"]), coil=shown(row["I_coil_A"]),
                          detuning=shown(row["detuning"], 100.0), rest=shown(row["I_residual_A"]))
        return None

    def annotations(self, colours: Colouring, diagram: Any = None) -> Dict[str, Any]:
        """
        What the canvas writes at the elements.

        Parameters
        ----------
        colours : Colouring
            The colouring shown; a numerical mode brings the values.
        diagram : DiagramDTO, optional
            The diagram the colouring belongs to; default the session's
            current one.

        Returns
        -------
        dict
            ``{"nodes": {name: note}, "edges": {name: note}, "stale": bool}``
            for :class:`~groundinsight_gui.canvas.NetworkCanvas`: per element
            the value of the colouring with its unit (four significant
            digits, like the tiles; a numerical zero as ``0``), the tooltip,
            and for a bus the names of its faults and sources.
        """
        language = self.page.language
        quantity = self.t(f"value_{self.mode}") if (colours.node_values or colours.edge_values) else ""
        largest = max((abs(v) for v in [*colours.node_values.values(), *colours.edge_values.values()]), default=0.0)
        at_bus: Dict[str, Dict[str, List[str]]] = {"faults": {}, "sources": {}}
        for table, names in at_bus.items():
            for row in self.session.table(table).rows:
                names.setdefault(row["bus"], []).append(row["name"])
        if diagram is None:
            diagram = self.session.diagram()
        neutral_texts = self.neutral_texts()
        nodes: Dict[str, Dict[str, Any]] = {}
        for node in diagram.nodes:
            note: Dict[str, Any] = {}
            tip = [node.name, node.bus_type]
            if node.name in colours.node_values:
                note["value"] = f"{format_value(colours.node_values[node.name], largest, language)} {colours.unit}"
                tip.append(f"{quantity} {note['value']}")
            for table, kind in (("faults", "fault"), ("sources", "source")):
                if node.name in at_bus[table]:
                    note[table] = at_bus[table][node.name]
                    tip.append(f"{self.t('kind_' + kind)} {', '.join(note[table])}")
            if node.name in neutral_texts:
                note["neutrals"] = neutral_texts[node.name]
                tip.append(f"{self.t('kind_neutral')} {', '.join(note['neutrals'])}")
            if not node.active:
                tip.append(self.t("out_of_service"))
            note["tip"] = " · ".join(str(part) for part in tip if part)
            nodes[node.name] = note
        edges: Dict[str, Dict[str, Any]] = {}
        out_of_service = {node.name for node in diagram.nodes if not node.active}
        for edge in diagram.edges:
            note = {}
            tip = [edge.name, edge.branch_type]
            if edge.name in colours.edge_values:
                note["value"] = f"{format_value(colours.edge_values[edge.name], largest, language)} {colours.unit}"
                tip.append(f"{quantity} {note['value']}")
            if not edge.active:
                tip.append(self.t("switch_is_open"))
            ends_off = self._ends_out_of_service(edge, out_of_service)
            if ends_off:
                note["dead"] = True
                tip.extend(ends_off)
            note["tip"] = " · ".join(str(part) for part in tip if part)
            edges[edge.name] = note
        return {"nodes": nodes, "edges": edges, "stale": bool(quantity) and self.result_stale}

    def _ends_out_of_service(self, edge: Any, out_of_service: Any) -> List[str]:
        """
        What the tooltip of a branch says about end buses out of service.

        A branch at a bus out of service carries nothing, whatever its own
        switch says; the plan draws it like an open branch.
        """
        return [self.t("bus_out_of_service", bus=bus) for bus in (edge.from_bus, edge.to_bus)
                if bus in out_of_service]

    def _hint(self) -> str:
        """The text in the middle of a plan without elements; empty once it has one."""
        return "" if self.session.diagram_model.nodes or self.session.network.buses else self.t("plan_empty")

    def _mode_of_diagram(self) -> str:
        """The colouring the project keeps (``Diagram.color_scheme``), or by type."""
        scheme = self.session.diagram_model.color_scheme
        return scheme if scheme in MODES else "type"

    # -- layout -------------------------------------------------------------------

    def build(self) -> None:
        """Palette, canvas with legend, properties."""
        ui.add_css(CANVAS_CSS)
        self.mode = self._mode_of_diagram()
        summary = self.session.summary()
        if self.bus_type not in summary.bus_types:
            self.bus_type = summary.bus_types[0] if summary.bus_types else None
        if self.branch_type not in summary.branch_types:
            self.branch_type = summary.branch_types[0] if summary.branch_types else None
        with ui.row().classes("w-full no-wrap gap-1 items-stretch grow min-h-0"):
            self._palette(summary)
            side_toggle("tools", self.t("side_tools"))
            with ui.column().classes("grow gap-1 min-w-0 min-h-0"):
                diagram = self.session.diagram()
                colours = self.colouring(diagram)
                # The legend, and at the right the fault with its solve and the search. In a window too
                # narrow for both the controls move to a second line: the legend is never cut.
                with ui.row().classes("w-full items-center gap-x-2 gap-y-1"):
                    with ui.element("div").classes("min-w-0"):
                        self.legend()
                    with ui.row().classes("items-center no-wrap gap-2 ml-auto"):
                        # The fault the plan shows, and its solve: without a change of tab.
                        self.spinner = ui.spinner(size="sm").mark("plan-busy")
                        self.spinner.set_visibility(False)
                        self.fault_select = ui.select(self.session.fault_names(), value=self.page.fault,
                                                      on_change=self._on_fault_choice).props(
                            f'dense outlined options-dense aria-label="{self.t("fault")}"').classes(
                            "gi-plan-search w-32 shrink-0").mark("plan-fault")
                        with self.fault_select.add_slot("prepend"):
                            ui.icon("flash_on", size="xs").classes("text-amber-800")
                        self.run_button = ui.button(self.t("run"), icon="play_arrow", on_click=self.run).props(
                            "dense no-caps no-wrap unelevated").classes("gi-plan-run px-2 shrink-0").tooltip(
                            self.t("calc_solve")).mark("plan-run")
                        # Type a name: the element is selected and moved into the middle. No floating
                        # label: the row stays as low as the legend, the plan as high as it can be.
                        self.search = ui.select(self._search_options(), with_input=True,
                                                on_change=self._on_search).props(
                            "dense outlined hide-dropdown-icon options-dense "
                            f'placeholder="{self.t("plan_search")}" aria-label="{self.t("plan_search")}"').classes(
                            "gi-plan-search w-40 shrink-0").mark("plan-search")
                        # Enter takes the element of the typed name, unless the arrow keys went to one in
                        # the list: then the list takes it itself.
                        self.search.on("keydown.enter", self._on_search_enter, js_handler=(
                            "(e) => { if (!document.querySelector('.q-menu .q-manual-focusable--focused')) "
                            "emit(e.target.value) }"))
                self.canvas = NetworkCanvas(diagram.model_dump(mode="json"),
                                            colours={"nodes": colours.nodes, "edges": colours.edges},
                                            tool=self.tool, menus=self._menus(),
                                            annotations=self.annotations(colours, diagram),
                                            hint=self._hint(),
                                            controls={"zoom_in": self.t("zoom_in"), "zoom_out": self.t("zoom_out"),
                                                      "fit": self.t("menu_fit")}).classes(
                    "w-full rounded border bg-white grow min-h-0").mark("canvas")
                for name, handler in (("place", self._on_place), ("move", self._on_move),
                                      ("connect", self._on_connect), ("fault", self._on_fault),
                                      ("select", self._on_select), ("select_many", self._on_select_many),
                                      ("open", self._on_open),
                                      ("delete", self._on_delete), ("layout", self._on_layout),
                                      ("key", self._on_key), ("menu", self._on_menu)):
                    self.canvas.on(name, lambda e, h=handler: h(e.args or {}))
            side_toggle("properties", self.t("side_properties"))
            with ui.column().classes("gi-side-properties w-72 shrink-0 gap-1 overflow-auto"):
                self.properties()
        # Dialogs are created here: an event handler runs in the slot of the
        # element that fired it, and the canvas renders no slot.
        self.dialog_host = ui.element("div").mark("dialog-host")
        self._sync_selection()

    def _menus(self) -> Dict[str, List[Dict[str, Any]]]:
        """The context menus with their texts in the page's language."""
        def entry(action: str, key: str, options: Dict[str, Any]) -> Dict[str, Any]:
            out = {"action": action, "label": self.t(key), **options}
            if out.get("key") == "Del":
                out["key"] = self.t("key_delete")
            return out

        return {group: [entry(*item) for item in entries] for group, entries in CONTEXT_MENUS.items()}

    def _palette(self, summary: Any) -> None:
        """Tools and the types new elements get."""
        with ui.column().classes("gi-side-tools w-56 shrink-0 gap-1 bg-white rounded border p-2 overflow-auto").mark("palette"):
            ui.label(self.t("palette")).classes("text-xs uppercase tracking-wide text-gray-500")
            self.tool_toggle = ui.toggle({tool: self.t(f"tool_{tool}") for tool in TOOLS}, value=self.tool,
                                         on_change=lambda e: self.set_tool(e.value)).props(
                "dense no-caps spread").classes("flex-col w-full").mark("tools")
            self.type_selects = {}
            for kind in ("bus", "branch"):
                options = summary.bus_types if kind == "bus" else summary.branch_types
                with ui.row().classes("w-full no-wrap items-center gap-0"):
                    self.type_selects[kind] = ui.select(
                        options, value=getattr(self, f"{kind}_type"), label=self.t(f"new_{kind}_type"),
                        on_change=lambda e, k=kind: setattr(self, f"{k}_type", e.value)).props(
                        "dense outlined").classes("grow min-w-0").mark(f"new-{kind}-type")
                    ui.button(icon="add", on_click=lambda _, k=kind: self.page.types.open_library(
                        k, for_palette=True)).props(
                        f'flat dense round aria-label="{self.t("type_add_" + kind)}"').tooltip(
                        self.t("type_add_" + kind)).mark(f"palette-add-{kind}")
            self.tool_hint = ui.label(self.t(f"tool_hint_{self.tool}")).classes("text-xs text-gray-500").mark(
                "tool-hint")

    def set_tool(self, tool: str) -> None:
        """
        Switch the palette tool.

        Parameters
        ----------
        tool : str
            One of :data:`groundinsight_gui.canvas.TOOLS`.
        """
        self.tool = tool
        if self.canvas is not None:
            self.canvas.set_tool(tool)
            self.tool_hint.set_text(self.t(f"tool_hint_{tool}"))
            if self.tool_toggle.value != tool:
                self.tool_toggle.set_value(tool)  # the tool was not picked in the palette

    @ui.refreshable_method
    def legend(self) -> None:
        """Colouring mode and its legend."""
        colours = self.colours if self.colours is not None else self.colouring()
        with ui.row().classes("items-center gap-3 no-wrap whitespace-nowrap").mark("legend"):
            ui.icon("palette").classes("text-gray-500")
            ui.label(self.t(f"colour_{self.mode}")).classes("text-sm font-medium").mark("colour-mode")
            if colours.scale is not None:
                low, high, unit = colours.scale
                low_text, high_text = format_scale(low, high, self.page.language)
                ui.label(f"{low_text} {unit}").classes("text-xs").mark("legend-min")
                ui.element("div").classes("shrink-0").style(
                    f"width: 120px; height: 10px; border-radius: 3px; background: {colours.gradient}")
                ui.label(f"{high_text} {unit}").classes("text-xs").mark("legend-max")
                if self.result_stale:
                    ui.label(self.t("stale_short")).classes(
                        "text-xs text-amber-900 bg-amber-100 rounded px-2").tooltip(self.t("stale")).mark(
                        "legend-stale")
            elif self.mode in RESULT_MODES:
                ui.label(self.t("legend_no_result")).classes("text-xs text-gray-500").mark("legend-empty")
            for entry in colours.entries:
                with ui.row().classes("items-center gap-1 no-wrap"):
                    ui.element("span").style(f"display:inline-block;width:12px;height:12px;"
                                             f"border-radius:50%;background:{entry.colour}").classes("gi-swatch")
                    ui.label(self.t(entry.label) if entry.key else entry.label).classes("text-xs")

    def set_mode(self, mode: str) -> None:
        """
        Switch the colouring.

        Parameters
        ----------
        mode : str
            One of :data:`groundinsight_gui.colouring.MODES`.
        """
        if mode != self.session.diagram_model.color_scheme:
            # Kept in the project, like every other edit (and undone like one).
            self.page.apply(SetColourScheme(color_scheme=mode))
        self.mode = mode
        self.refresh()

    def refresh(self) -> None:
        """Send the current diagram and colours to the canvas; redraw legend and properties."""
        if self.canvas is None or self.session is None:
            return
        self.mode = self._mode_of_diagram()
        self._refresh_type_selects()
        if self.search is not None:
            self.search.set_options(self._search_options(), value=None)
        if self.fault_select is not None:
            self.fault_select.set_options(self.session.fault_names(), value=self.page.fault)
        diagram = self.session.diagram()
        colours = self.colouring(diagram)
        self.canvas.show(diagram.model_dump(mode="json"),
                         {"nodes": colours.nodes, "edges": colours.edges},
                         annotations=self.annotations(colours, diagram), hint=self._hint())
        self.selection = self._existing(self.selection)
        self._sync_selection()
        self.legend.refresh()
        self.properties.refresh()

    def _refresh_type_selects(self) -> None:
        """Offer the catalogue's current types; keep the chosen one while it exists."""
        summary = self.session.summary()
        for kind, options in (("bus", summary.bus_types), ("branch", summary.branch_types)):
            chosen = getattr(self, f"{kind}_type")
            if chosen not in options:
                chosen = options[0] if options else None
                setattr(self, f"{kind}_type", chosen)
            select = self.type_selects.get(kind)
            if select is not None:
                # set_options reports the interim value through on_change: restore the choice after it.
                select.set_options(list(options), value=chosen)
                setattr(self, f"{kind}_type", chosen)

    # -- selection and properties -------------------------------------------------

    def select(self, kind: Optional[str], name: Optional[str], *, from_table: bool = False) -> None:
        """
        Select one element in the plan (and, unless it came from there, in its table).

        Parameters
        ----------
        kind : {"bus", "branch"} or None
            The element kind; ``None`` clears.
        name : str or None
            The element.
        from_table : bool
            The selection came from a table row.
        """
        self.select_items([(kind, name)] if kind and name else [], from_table=from_table)

    def select_items(self, items: List[Tuple[str, str]], *, from_table: bool = False) -> None:
        """
        Select several elements in the plan.

        Parameters
        ----------
        items : list of (kind, name)
            The elements, in the order they were picked; elements the network
            does not have are left out.
        from_table : bool
            The selection came from a table row.
        """
        self.selection = self._existing(items)
        self._sync_selection()
        self.properties.refresh()
        if self.selected is not None and not from_table:
            kind, name = self.selected
            self.page.select_row({"bus": "buses", "branch": "branches"}[kind], name)

    def _on_fault_choice(self, event: Any) -> None:
        """Another fault was chosen over the plan: the page's one choice of a fault follows."""
        if event.value and event.value != self.page.fault:
            self.page.fault_select.set_value(event.value)

    def run(self) -> None:
        """Solve the chosen fault from the plan; the plan shows the result when the job ends."""
        if self.page.fault is None:
            ui.notify(self.t("no_fault"), type="warning")
            return
        self.show_result = self.page.run_fault()

    def set_busy(self, busy: bool) -> None:
        """
        Show that a job runs.

        Parameters
        ----------
        busy : bool
            Whether a job of the page is running.
        """
        if self.spinner is not None:
            self.spinner.set_visibility(busy)
            self.run_button.set_enabled(not busy)

    def after_solve(self) -> None:
        """
        A fault was solved: after a solve from the plan, show its result there.

        A colouring by a result stays; any other one gives way to the EPR, so
        the numbers appear where the solve was started.
        """
        if self.show_result and self.mode not in RESULT_MODES:
            self.show_result = False
            self.set_mode("epr")
        else:
            self.show_result = False
            self.refresh()

    def _search_options(self) -> Dict[str, str]:
        """What the search of the plan offers: every bus and branch by name."""
        options = {f"bus:{name}": name for name in self._names("buses")}
        options.update({f"branch:{name}": f"{name} ({self.t('kind_branch')})" for name in self._names("branches")})
        return options

    def _on_search(self, event: Any) -> None:
        """An element was chosen in the search: show it, and clear the field for the next one."""
        if not event.value:
            return
        kind, name = str(event.value).split(":", 1)
        self.show(kind, name)
        self.search.set_value(None)

    def _on_search_enter(self, event: Any) -> None:
        """Enter in the search: show the element of the typed name, and empty the field for the next one."""
        key = search_match(self._search_options(), str(event.args or ""))
        if key is None:
            return
        kind, name = key.split(":", 1)
        self.show(kind, name)
        self.search.run_method("updateInputValue", "", True)

    def show(self, kind: str, name: str) -> None:
        """
        Select an element and move it into the middle of the plan.

        Parameters
        ----------
        kind : {"bus", "branch"}
            The element kind.
        name : str
            The element.
        """
        self.select(kind, name)
        if self.selected == (kind, name) and self.canvas is not None:
            self.canvas.focus(kind, name)

    def _existing(self, items: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
        """The items that are buses or branches of the network, without repeats."""
        names = {"bus": set(self._names("buses")), "branch": set(self._names("branches"))}
        out: List[Tuple[str, str]] = []
        for kind, name in items:
            if name in names.get(kind, ()) and (kind, name) not in out:
                out.append((kind, name))
        return out

    def _sync_selection(self) -> None:
        """Show the selection on the canvas."""
        if self.canvas is not None:
            self.canvas.select_items(self.selection)

    @ui.refreshable_method
    def properties(self) -> None:
        """The fields of the selected element, with edit and delete."""
        with ui.card().classes("w-full p-3 gap-1").props("flat bordered").mark("properties"):
            if not self.selection:
                ui.label(self.t("properties")).classes("text-xs uppercase tracking-wide text-gray-500")
                ui.label(self.t("nothing_selected_plan")).classes("text-sm text-gray-500")
                return
            if len(self.selection) > 1:
                self._group_properties()
                return
            kind, name = self.selected
            dto = self.session.table("buses" if kind == "bus" else "branches")
            units = {column.name: column.unit for column in dto.columns}
            row = next((r for r in dto.rows if r["name"] == name), None)
            ui.label(f"{self.t('kind_' + kind)} {name}").classes("text-base font-medium").mark("properties-title")
            for key, value in (row or {}).items():
                if key in ("name", "characteristic"):
                    continue
                if isinstance(value, bool):
                    text = self.t("yes") if value else self.t("no")
                elif isinstance(value, (int, float)):
                    text = format_number(value, self.page.language, 6)
                else:
                    text = DASH if value is None else value
                with ui.row().classes("w-full justify-between no-wrap gap-2"):
                    ui.label(column_label(self.page.language, key, format_unit(units.get(key)))).classes(
                        "text-xs text-gray-500 whitespace-nowrap")
                    ui.label(str(text)).classes("text-xs text-right truncate").mark(f"prop-{key}")
            if kind == "bus":
                for line in self.neutral_texts().get(name, []):
                    ui.label(f"{self.t('kind_neutral')}: {line}").classes("text-xs text-gray-700").mark("prop-neutral")
                area = self.area_text(name)
                if area is not None:
                    ui.label(area).classes("text-xs text-gray-700").mark("prop-supply-area")
            with ui.row().classes("gap-1 mt-2 no-wrap items-center"):
                ui.button(self.t("edit"), icon="edit", on_click=lambda: self.open_dialog(kind, name)).props(
                    "dense no-caps no-wrap").mark("properties-edit")
                ui.button(icon="table_view", on_click=lambda: self.page.show_row(kind, name)).props(
                    f'dense flat aria-label="{self.t("menu_show_row")}"').tooltip(self.t("menu_show_row")).mark(
                    "properties-show-row")
                ui.button(self.t("delete"), icon="delete", on_click=lambda: self._on_delete(
                    {"kind": kind, "name": name})).props("dense flat no-caps no-wrap color=negative").mark(
                    "properties-delete")

    def _group_properties(self) -> None:
        """What is selected when it is more than one element, and the group's delete."""
        buses = sum(1 for kind, _ in self.selection if kind == "bus")
        branches = len(self.selection) - buses
        ui.label(self.t("selection_count", n=len(self.selection))).classes("text-base font-medium").mark(
            "properties-count")
        parts = [f"1 {self.t('kind_bus')}" if buses == 1 else self.t("selection_buses", n=buses) if buses else "",
                 f"1 {self.t('kind_branch')}" if branches == 1 else self.t("selection_branches", n=branches)
                 if branches else ""]
        ui.label(", ".join(p for p in parts if p)).classes("text-xs text-gray-500")
        ui.label(self.t("selection_hint")).classes("text-xs text-gray-500")
        with ui.row().classes("gap-1 mt-2"):
            ui.button(self.t("delete"), icon="delete", on_click=lambda: self._on_delete({})).props(
                "dense flat no-caps color=negative").mark("properties-delete")

    # -- canvas events -----------------------------------------------------------

    def _on_place(self, args: Dict[str, Any]) -> None:
        """Place a bus (with an infeed for the source-bus tool)."""
        if self.bus_type is None:
            ui.notify(self.t("no_bus_type"), type="warning")
            return
        name = free_name("B", self._names("buses"))
        symbol = args.get("symbol") if args.get("symbol") in ("bus", "source_bus") else "bus"
        place = PlaceBus(name=name, type=self.bus_type, x=float(args["x"]), y=float(args["y"]), symbol=symbol)
        if symbol == "source_bus":
            frequencies = self.session.summary().frequencies
            source = AddSource(name=free_name("I", self._names("sources")), bus=name,
                               values={f: DEFAULT_SOURCE_A for f in frequencies})
            command: Command = Batch(title=self.t("draw_source_bus", name=name), commands=[place, source])
        else:
            command = place
        if self.apply(command):
            self.select("bus", name)

    def _on_move(self, args: Dict[str, Any]) -> None:
        """Store the new place of dragged symbols."""
        positions = {name: (float(p[0]), float(p[1])) for name, p in (args.get("positions") or {}).items()}
        if positions:
            self.apply(MoveNodes(positions=positions))

    def _on_connect(self, args: Dict[str, Any]) -> None:
        """Draw a branch between two buses."""
        if self.branch_type is None:
            ui.notify(self.t("no_branch_type"), type="warning")
            return
        name = free_name("L", self._names("branches"))
        if self.apply(AddBranch(name=name, type=self.branch_type, from_bus=args["from_bus"],
                                to_bus=args["to_bus"], length=DEFAULT_BRANCH_LENGTH_KM)):
            self.select("branch", name)

    def _on_fault(self, args: Dict[str, Any]) -> None:
        """Put a fault on a bus."""
        frequencies = self.session.summary().frequencies
        self.apply(AddFault(name=free_name("F", self._names("faults")), bus=args["bus"],
                            scalings={f: 1.0 for f in frequencies}))

    def _on_select(self, args: Dict[str, Any]) -> None:
        """Select what was clicked (or nothing); with a modifier key, add it or take it away."""
        kind, name = args.get("kind"), args.get("name")
        if not (kind and name):
            self.select_items([])
        elif not args.get("add"):
            self.select(kind, name)
        elif (kind, name) in self.selection:
            self.select_items([item for item in self.selection if item != (kind, name)])
        else:
            self.select_items([*self.selection, (kind, name)])

    def _on_select_many(self, args: Dict[str, Any]) -> None:
        """Select what a dragged frame holds."""
        self.select_items(self._items(args))

    @staticmethod
    def _items(args: Dict[str, Any]) -> List[Tuple[str, str]]:
        """The ``(kind, name)`` pairs an event names in its ``items``."""
        return [(str(item.get("kind")), str(item.get("name"))) for item in (args.get("items") or [])
                if isinstance(item, dict) and item.get("kind") and item.get("name")]

    def duplication(self, items: List[Tuple[str, str]],
                    at: Optional[Tuple[float, float]] = None) -> Tuple[Optional[Command], List[Tuple[str, str]]]:
        """
        The command that copies elements of the plan, and what it creates.

        A bus is copied with its fields, its symbol, its own earthing
        characteristic and its infeed (a source bus without a source would
        feed nothing); a fault is not copied, a fault location is set on
        purpose. A branch is copied with its fields; each end goes to the
        copy of its bus if that bus is copied too, else it stays -- so a
        branch copied alone is a parallel branch. Copies are named
        ``<name> Kopie``, ``<name> Kopie 2``, ... (``copy`` in English).

        Parameters
        ----------
        items : list of (kind, name)
            Buses and branches.
        at : tuple of float, optional
            Where the centre of the copied buses goes (diagram coordinates);
            default two raster steps right of and below the originals. Either
            way the copies move on to the lower right until none of them lies
            on another symbol.

        Returns
        -------
        command : Command or None
            One command (a ``Batch`` for more than one step); ``None`` for no
            element.
        created : list of (kind, name)
            The copies, buses first.
        """
        items = self._existing(items)
        return duplication(self.session, items, at, suffix=self.t("copy_suffix"),
                           title=self.t("duplicate_elements", n=len(items)))

    def duplicate(self, items: List[Tuple[str, str]], at: Optional[Tuple[float, float]] = None) -> bool:
        """
        Copy elements of the plan and select the copies.

        Parameters
        ----------
        items : list of (kind, name)
            Buses and branches.
        at : tuple of float, optional
            Where the centre of the copied buses goes; see :meth:`duplication`.

        Returns
        -------
        bool
            Whether anything was copied.
        """
        command, created = self.duplication(items, at)
        if command is None or not self.apply(command):
            return False
        self.select_items(created)
        return True

    def _on_key(self, args: Dict[str, Any]) -> None:
        """A key of the canvas: Escape, select all, copy, paste, duplicate."""
        action = args.get("action")
        at = (float(args["x"]), float(args["y"])) if args.get("x") is not None and args.get("y") is not None \
            else None
        if action == "copy":
            self.clipboard = list(self.selection)
        elif action == "paste":
            self.duplicate(self.clipboard, at)
        elif action == "duplicate":
            self.duplicate(self.selection, at)
        elif action == "escape":
            self.set_tool("select")
            self.select_items([])
        elif action == "select_all":
            self.select_items([("bus", name) for name in self._names("buses")]
                              + [("branch", name) for name in self._names("branches")])

    def _on_menu(self, args: Dict[str, Any]) -> None:
        """An entry of a context menu was chosen."""
        action, kind, name = args.get("action"), args.get("kind"), args.get("name")
        at = (float(args["x"]), float(args["y"])) if args.get("x") is not None and args.get("y") is not None \
            else None
        items = [(kind, name)] if kind in ("bus", "branch") and name else list(self.selection)
        if action == "open" and len(items) == 1:
            self._on_open({"kind": kind, "name": name})
        elif action == "duplicate":
            self.duplicate(items)
        elif action == "delete":
            self._on_delete({"items": [{"kind": k, "name": n} for k, n in items]})
        elif action == "fault" and kind == "bus":
            self._on_fault({"bus": name})
        elif action == "source" and kind == "bus":
            self._add_source(name)
        elif action in ("open_switch", "close_switch") and kind == "branch":
            self.apply(UpdateBranch(name=name, fields={"active": action == "close_switch"}))
        elif action == "show_row" and len(items) == 1:
            self.page.show_row(kind, name)
        elif action == "place_bus" and at is not None:
            self._on_place({"x": at[0], "y": at[1], "symbol": "bus"})
        elif action == "paste":
            self.duplicate(self.clipboard, at)
        elif action == "select_all":
            self._on_key({"action": "select_all"})

    def _add_source(self, bus: str) -> None:
        """An infeed at a bus (1000 A at every frequency), unless it has one."""
        if any(row["bus"] == bus for row in self.session.table("sources").rows):
            ui.notify(self.t("bus_has_source", name=bus), type="info")
            return
        frequencies = self.session.summary().frequencies
        self.apply(AddSource(name=free_name("I", self._names("sources")), bus=bus,
                             values={f: DEFAULT_SOURCE_A for f in frequencies}))

    def _on_open(self, args: Dict[str, Any]) -> None:
        """Open the dialog of a double-clicked element."""
        self.select(args.get("kind"), args.get("name"))
        self.open_dialog(args["kind"], args["name"])

    def removal(self, kind: str, name: str) -> Command:
        """
        The command that deletes an element from the plan.

        Parameters
        ----------
        kind : {"bus", "branch"}
            The element kind.
        name : str
            The element.

        Returns
        -------
        Command
            ``RemoveBranch``; for a bus a ``Batch`` removing what refers to it
            first (faults, sources, branches), so the delete key works on a
            connected bus as one undo step.
        """
        return removal(self.session, [(kind, name)], title=self.t("delete_bus_with", name=name))

    def removal_of(self, items: List[Tuple[str, str]]) -> Optional[Command]:
        """
        The command that deletes several elements from the plan.

        Parameters
        ----------
        items : list of (kind, name)
            Buses and branches.

        Returns
        -------
        Command or None
            For one element :meth:`removal`; for several one ``Batch`` that
            removes the faults and sources at the buses, then every branch
            named or ending at one of the buses (once), then the buses.
            ``None`` for no element.
        """
        items = self._existing(items)
        if len(items) == 1:
            return self.removal(*items[0])
        return removal(self.session, items, title=self.t("delete_elements", n=len(items)))

    def _on_delete(self, args: Dict[str, Any]) -> None:
        """Delete the elements the event names; without any, the selection."""
        items = self._items(args)
        if not items and args.get("kind") and args.get("name"):
            items = [(args["kind"], args["name"])]
        command = self.removal_of(items or self.selection)
        if command is not None and self.apply(command):
            self.select_items([])

    def _on_layout(self, args: Dict[str, Any]) -> None:
        """Take the layout elkjs computed in the browser."""
        positions = {name: (float(p[0]), float(p[1])) for name, p in (args.get("positions") or {}).items()}
        if self.apply(AutoLayout(positions=positions, routes={})):
            self.canvas.fit()

    def auto_layout(self, how: str) -> None:
        """
        Lay the plan out.

        Parameters
        ----------
        how : {"library", "unplaced", "elk"}
            groundinsight's layered layout of everything, of the unplaced
            elements only, or elkjs in the browser.
        """
        if how == "elk":
            self.canvas.layout_elk()
            return
        if self.apply(AutoLayout(only_unplaced=how == "unplaced")):
            self.canvas.fit()

    # -- dialogs ------------------------------------------------------------------

    def open_dialog(self, kind: str, name: str) -> None:
        """
        The element dialog with its tabs.

        Parameters
        ----------
        kind : {"bus", "branch"}
            The element kind.
        name : str
            The element.
        """
        if kind == "bus":
            BusDialog(self, name).open()
        elif kind == "branch":
            BranchDialog(self, name).open()


class _FieldError(ValueError):
    """
    An entry of a dialog that cannot be read or accepted, and its field.

    Parameters
    ----------
    element : ui.element
        The input the message belongs to.
    message : str
        The message, in the page's language.
    """

    def __init__(self, element: Any, message: str) -> None:
        super().__init__(message)
        self.element = element


class _ElementDialog:
    """
    Base of the element dialogs: a dialog with tabs and an Apply button.

    The name has the focus when the dialog opens, Enter in a text field
    applies, Escape cancels. An entry that cannot be read or is out of range
    (no number, a name that is missing or taken, a length or resistivity not
    greater than zero) is reported at its field, in the page's language, its
    tab is shown, and nothing is applied; what the library rejects is
    reported as a notification and the dialog stays open.
    """

    TABS: Tuple[str, ...] = ()
    KIND = ""
    #: Tailwind width of the dialog card.
    WIDTH = "w-[40rem]"

    def __init__(self, plan: PlanView, name: str) -> None:
        self.plan = plan
        self.name = name
        self.inputs: Dict[str, Any] = {}
        self._fields: List[Tuple[Any, str]] = []
        self._tab = ""
        self.panels: Any = None

    def t(self, key: str, **values: Any) -> str:
        """The text of ``key`` in the page's language."""
        return self.plan.t(key, **values)

    def row(self, table: str) -> Dict[str, Any]:
        """The element's row in a table."""
        return next(r for r in self.plan.session.table(table).rows if r["name"] == self.name)

    def open(self) -> None:
        """Build and open the dialog (in the plan's dialog host; deleted when closed)."""
        with self.plan.dialog_host, ui.dialog() as self.dialog, ui.card().classes(
                f"{self.WIDTH} max-w-none").style("max-width: 95vw").mark("element-dialog"):
            ui.label(self.title()).classes("text-base font-medium")
            with ui.tabs().props("dense").classes("w-full") as tabs:
                for tab in self.TABS:
                    ui.tab(tab, label=self.t(f"dialog_{tab}")).mark(f"dialog-tab-{tab}")
            with ui.tab_panels(tabs, value=self.TABS[0]).classes("w-full") as self.panels:
                for tab in self.TABS:
                    self._tab = tab
                    with ui.tab_panel(tab).classes("gap-3"):
                        getattr(self, f"_tab_{tab}")()
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(self.t("cancel_dialog"), on_click=self.dialog.close).props("flat no-caps").mark(
                    "dialog-cancel")
                ui.button(self.t("apply"), on_click=self.submit).props("no-caps").mark("dialog-apply")
        self.dialog.on_value_change(lambda e: None if e.value else self.dialog.delete())
        self.dialog.open()

    def field(self, element: Any, key: Optional[str] = None) -> Any:
        """
        Register an input of the dialog.

        Parameters
        ----------
        element : ui.element
            A text field, a select or a switch.
        key : str, optional
            The key under which :attr:`inputs` keeps it.

        Returns
        -------
        ui.element
            The element: remembered with its tab (an error shows that tab),
            and a text field applies the dialog on Enter.
        """
        self._fields.append((element, self._tab))
        if isinstance(element, ui.input):
            element.on("keydown.enter", self.submit)
        if key is not None:
            self.inputs[key] = element
        return element

    def number(self, element: Any, *, empty: Optional[float] = None) -> Optional[float]:
        """
        The number typed into a field.

        Parameters
        ----------
        element : ui.input
            The field.
        empty : float, optional
            What an empty field means.

        Returns
        -------
        float or None
            The number.

        Raises
        ------
        _FieldError
            If the text is no number.
        """
        value = element.value
        if value is None or (isinstance(value, str) and not value.strip()):
            return empty
        try:
            return parse_number(value)
        except ValueError:
            raise _FieldError(element, self.t("not_a_number", value=str(value).strip())) from None

    def positive(self, fields: Dict[str, Any], key: str) -> None:
        """
        Refuse a changed value that is missing or not greater than zero.

        Only a value that changed is checked, so an element read from a file
        stays editable in its other fields.

        Parameters
        ----------
        fields : dict
            The changed fields, from :meth:`changed`.
        key : str
            The field (and key of its input) that must be greater than zero.

        Raises
        ------
        _FieldError
            If the field was emptied, or holds a number that is not finite
            and greater than zero.
        """
        if key not in fields:
            return
        value = fields[key]
        if value is None:
            raise _FieldError(self.inputs[key], self.t("value_missing"))
        if not (math.isfinite(value) and value > 0.0):
            raise _FieldError(self.inputs[key], self.t("not_positive"))

    def new_name(self, element: Any, current: Optional[str], taken: List[str]) -> str:
        """
        The name typed into a name field.

        Parameters
        ----------
        element : ui.input
            The field.
        current : str or None
            The name the element has now (it may keep it).
        taken : list of str
            The names of its kind in the network.

        Returns
        -------
        str
            The name, stripped.

        Raises
        ------
        _FieldError
            If it is empty or another element has it.
        """
        name = str(element.value or "").strip()
        if not name:
            raise _FieldError(element, self.t("name_missing"))
        if name != current and name in taken:
            raise _FieldError(element, self.t("name_taken"))
        return name

    def title(self) -> str:
        """The dialog title."""
        raise NotImplementedError

    def commands(self) -> List[Command]:
        """The commands of the changed fields."""
        raise NotImplementedError

    def after_apply(self, commands: List[Command]) -> None:
        """
        Follow what the applied commands renamed.

        Parameters
        ----------
        commands : list of Command
            The commands that were applied.
        """
        renamed = next((c for c in commands if isinstance(c, (RenameBus, RenameBranch))), None)
        if renamed is not None:
            self.plan.select(self.KIND, renamed.new_name)

    def submit(self) -> None:
        """Apply the changes as one undo step and close."""
        for element, _ in self._fields:
            if getattr(element, "error", None):
                element.error = None
        try:
            commands = self.commands()
        except _FieldError as exc:
            exc.element.error = str(exc)
            tab = next((tab for element, tab in self._fields if element is exc.element), None)
            if tab and self.panels is not None:
                self.panels.set_value(tab)
            return
        if commands:
            command = commands[0] if len(commands) == 1 else Batch(
                title=self.t("edit_element", name=self.name), commands=commands)
            if not self.plan.apply(command):
                return
            self.after_apply(commands)
        self.dialog.close()

    def changed(self, row: Dict[str, Any], fields: Dict[str, Callable[[Any], Any]]) -> Dict[str, Any]:
        """
        The fields whose input differs from the row.

        Parameters
        ----------
        row : dict
            The current values.
        fields : dict of str to callable
            Field name to the reader of its input element.

        Returns
        -------
        dict
            Field name to new value.
        """
        out = {}
        for field, read in fields.items():
            value = read(self.inputs[field])
            if value != row.get(field):
                out[field] = value
        return out


def _value(element: Any) -> Any:
    """The value of a select."""
    return element.value


def _flag(element: Any) -> bool:
    """The value of a switch."""
    return bool(element.value)


def _text(element: Any) -> Optional[str]:
    """A text input; empty is ``None``."""
    value = element.value
    return str(value) if value is not None and str(value).strip() else None


class BusDialog(_ElementDialog):
    """The bus dialog: general, source, neutral point, fault, earthing characteristic."""

    TABS = ("general", "source", "neutral", "fault", "characteristic")
    NEUTRAL_KINDS = ("isolated", "resonant", "low_impedance")
    KIND = "bus"
    # Wide enough for the eight columns of the characteristic with their numbers.
    WIDTH = "w-[54rem]"

    def title(self) -> str:
        """``Bus <name>``."""
        return f"{self.t('kind_bus')} {self.name}"

    def _tab_general(self) -> None:
        row = self.row("buses")
        summary = self.plan.session.summary()
        self.field(ui.input(self.t("name"), value=self.name).props("autofocus").classes("w-full"), "name").mark(
            "dlg-name")
        with ui.row().classes("w-full no-wrap gap-4"):
            self.field(ui.select(summary.bus_types, value=row["type"], label=self.t("type")).classes(
                "grow basis-0 min-w-0"), "type").mark("dlg-type")
            self.field(ui.input("ρ [Ω·m]", value=format_exact(
                row["specific_earth_resistance"], self.plan.page.language)).classes("grow basis-0 min-w-0"),
                "specific_earth_resistance").mark("dlg-rho")
        self.field(ui.switch(self.t("active"), value=row["active"]), "active").mark("dlg-active")
        self.field(ui.input(self.t("description"), value=row.get("description") or "").classes("w-full"),
                   "description")

    def _sources(self) -> List[Dict[str, Any]]:
        return [r for r in self.plan.session.table("sources").rows if r["bus"] == self.name]

    def _source_values(self, source: str) -> Dict[float, Dict[str, float]]:
        """The current phasors of a source, by frequency."""
        return {r["frequency_Hz"]: {"real": r["real"], "imag": r["imag"]}
                for r in self.plan.session.table("source_values").rows
                if r["source"] == source and r["quantity"] == "current"}

    def _tab_source(self) -> None:
        sources = self._sources()
        language = self.plan.page.language
        values = self._source_values(sources[0]["name"]) if sources else {}
        self.field(ui.switch(self.t("source_here"), value=bool(sources)), "has_source").mark("dlg-source")
        name = sources[0]["name"] if sources else free_name("I", self.plan._names("sources"))
        self.field(ui.input(self.t("source_name"), value=name).classes("w-full"), "source_name").mark(
            "dlg-source-name")
        level = sources[0].get("voltage_level") if sources else None
        self.field(ui.input(self.t("source_level"), value="" if level is None else format_exact(
            level, language)).classes("w-full"), "source_voltage").mark("dlg-source-voltage")
        ui.label(self.t("source_values_hint")).classes("text-xs text-gray-500")
        self.source_inputs: Dict[float, Tuple[Any, Any]] = {}
        for f in self.plan.session.summary().frequencies:
            row = values.get(f, {})
            with ui.row().classes("w-full items-center gap-4 no-wrap"):
                ui.label(f"{format_number(f, language, 6)} Hz").classes("w-20 text-sm")
                default = 0.0 if sources else DEFAULT_SOURCE_A
                real = self.field(ui.input("Re [A]", value=format_exact(row.get("real", default), language)).classes(
                    "grow basis-0 min-w-0"))
                imag = self.field(ui.input("Im [A]", value=format_exact(row.get("imag", 0.0), language)).classes(
                    "grow basis-0 min-w-0"))
                self.source_inputs[f] = (real, imag)

    def _neutrals(self) -> List[Dict[str, Any]]:
        return [r for r in self.plan.session.table("neutrals").rows if r["bus"] == self.name]

    def _neutral_fields(self, row: Dict[str, Any]) -> Dict[str, Any]:
        """
        The fields of a stored neutral-point element, in the form the dialog reads its inputs.

        Parameters
        ----------
        row : dict
            Its row of the table ``neutrals``.

        Returns
        -------
        dict
            Field name to value, as :class:`~groundinsight.api.UpdateNeutral`
            takes them; only the fields of its kind.
        """
        fields: Dict[str, Any] = {
            "kind": row["kind"], "voltage_level": row["voltage_level"],
            "nominal_frequency": row["nominal_frequency"],
            "remaining_capacitive_current": row["remaining_capacitive_current"],
            "harmonic_currents": {r["frequency_Hz"]: {"real": r["real"], "imag": r["imag"]}
                                  for r in self.plan.session.table("neutral_harmonics").rows
                                  if r["neutral"] == row["name"]},
        }
        if row["kind"] == "resonant":
            fields.update(coil_current=row["coil_current"], active_residual_current=row["active_residual_current"])
        if row["kind"] == "low_impedance":
            fields["current"] = {"real": row["current_real"], "imag": row["current_imag"]}
        return fields

    def _tab_neutral(self) -> None:
        neutrals = self._neutrals()
        row = neutrals[0] if neutrals else {}
        stored = self._neutral_fields(row) if neutrals else {}
        language = self.plan.page.language

        def shown(value: Any, default: Any = "") -> str:
            value = default if value is None else value
            return value if isinstance(value, str) else format_exact(value, language)

        bus_type = self.plan.session.type_definition("bus", self.row("buses")["type"])
        self.field(ui.switch(self.t("neutral_here"), value=bool(neutrals)), "has_neutral").mark("dlg-neutral")
        with ui.row().classes("w-full no-wrap gap-4"):
            name = row.get("name") or free_name("N", self.plan._names("neutrals"))
            self.field(ui.input(self.t("neutral_name"), value=name).classes("grow basis-0 min-w-0"),
                       "neutral_name").mark("dlg-neutral-name")
            kinds = {kind: self.t(f"neutral_{kind}") for kind in self.NEUTRAL_KINDS}
            kind = self.field(ui.select(kinds, value=row.get("kind") or "isolated", label=self.t("neutral_kind")).classes(
                "grow basis-0 min-w-0"), "neutral_kind").mark("dlg-neutral-kind")
        with ui.row().classes("w-full no-wrap gap-4"):
            self.field(ui.input(self.t("neutral_voltage"), value=shown(
                row.get("voltage_level"), bus_type.get("voltage_level"))).classes("grow basis-0 min-w-0"),
                "neutral_voltage").mark("dlg-neutral-voltage")
            self.field(ui.input(self.t("neutral_frequency"), value=shown(row.get("nominal_frequency"), 50.0)).classes(
                "grow basis-0 min-w-0"), "neutral_frequency").mark("dlg-neutral-frequency")
            self.field(ui.input(self.t("neutral_remaining"), value=shown(
                row.get("remaining_capacitive_current"), 0.0)).classes("grow basis-0 min-w-0"),
                "neutral_remaining").mark("dlg-neutral-remaining")
        with ui.row().classes("w-full no-wrap gap-4").bind_visibility_from(kind, "value", value="resonant"):
            self.field(ui.input(self.t("neutral_coil"), value=shown(row.get("coil_current"))).classes(
                "grow basis-0 min-w-0"), "neutral_coil").mark("dlg-neutral-coil")
            self.field(ui.input(self.t("neutral_active"), value=shown(row.get("active_residual_current"), 0.0)).classes(
                "grow basis-0 min-w-0"), "neutral_active").mark("dlg-neutral-active")
        with ui.row().classes("w-full no-wrap gap-4").bind_visibility_from(kind, "value", value="low_impedance"):
            self.field(ui.input(self.t("neutral_current_re"), value=shown(row.get("current_real"))).classes(
                "grow basis-0 min-w-0"), "neutral_current_re").mark("dlg-neutral-current-re")
            self.field(ui.input(self.t("neutral_current_im"), value=shown(row.get("current_imag"), 0.0)).classes(
                "grow basis-0 min-w-0"), "neutral_current_im").mark("dlg-neutral-current-im")
        nominal = row.get("nominal_frequency") or 50.0
        others = [f for f in self.plan.session.summary().frequencies if abs(f - nominal) > 1e-9 * nominal]
        self.neutral_harmonics: Dict[float, Tuple[Any, Any]] = {}
        if others:
            ui.label(self.t("neutral_harmonics_hint")).classes("text-xs text-gray-500")
        for f in others:
            value = stored.get("harmonic_currents", {}).get(f, {})
            with ui.row().classes("w-full items-center gap-4 no-wrap"):
                ui.label(f"{format_number(f, language, 6)} Hz").classes("w-20 text-sm")
                mark = format_number(f, "en", 6)
                real = self.field(ui.input(self.t("neutral_harmonic_re"), value=shown(value.get("real"), 0.0)).classes(
                    "grow basis-0 min-w-0")).mark(f"dlg-neutral-harmonic-re-{mark}")
                imag = self.field(ui.input(self.t("neutral_harmonic_im"), value=shown(value.get("imag"), 0.0)).classes(
                    "grow basis-0 min-w-0")).mark(f"dlg-neutral-harmonic-im-{mark}")
                self.neutral_harmonics[f] = (real, imag)
        area = self.plan.area_text(self.name, row.get("voltage_level")) if neutrals else None
        ui.label(area or self.t("neutral_area_none")).classes("text-xs text-gray-700").mark("dlg-neutral-area")

    def _neutral_commands(self) -> List[Command]:
        neutrals = self._neutrals()
        if not self.inputs["has_neutral"].value:
            return [RemoveNeutral(name=r["name"]) for r in neutrals]
        current = neutrals[0]["name"] if neutrals else None
        name = self.new_name(self.inputs["neutral_name"], current, self.plan._names("neutrals"))
        kind = self.inputs["neutral_kind"].value
        fields: Dict[str, Any] = {
            "kind": kind,
            "voltage_level": self._required("neutral_voltage"),
            "nominal_frequency": self.number(self.inputs["neutral_frequency"], empty=50.0),
            "remaining_capacitive_current": self.number(self.inputs["neutral_remaining"], empty=0.0),
            "harmonic_currents": {
                f: phasor for f, phasor in (
                    (f, {"real": self.number(re, empty=0.0), "imag": self.number(im, empty=0.0)})
                    for f, (re, im) in self.neutral_harmonics.items())
                if phasor["real"] or phasor["imag"]},
        }
        if kind == "resonant":
            fields["coil_current"] = self._required("neutral_coil")
            fields["active_residual_current"] = self.number(self.inputs["neutral_active"], empty=0.0)
        if kind == "low_impedance":
            fields["current"] = {"real": self._required("neutral_current_re"),
                                 "imag": self.number(self.inputs["neutral_current_im"], empty=0.0)}
        if current is None:
            return [AddNeutral(name=name, bus=self.name, **fields)]
        stored = self._neutral_fields(neutrals[0])
        changed = {key: value for key, value in fields.items() if stored.get(key) != value}
        commands: List[Command] = [UpdateNeutral(name=current, fields=changed)] if changed else []
        if name != current:
            commands.append(RenameNeutral(name=current, new_name=name))
        return commands

    def _required(self, key: str) -> float:
        """
        The number of a field that must not stay empty.

        Parameters
        ----------
        key : str
            Key of the input.

        Returns
        -------
        float
            The number.

        Raises
        ------
        _FieldError
            If the field is empty or holds no number.
        """
        value = self.number(self.inputs[key])
        if value is None:
            raise _FieldError(self.inputs[key], self.t("value_missing"))
        return value

    def _faults(self) -> List[Dict[str, Any]]:
        return [r for r in self.plan.session.table("faults").rows if r["bus"] == self.name]

    def _scalings(self, fault: str) -> Dict[float, float]:
        """The scalings of a fault, by frequency (empty: 1.0 everywhere)."""
        return {r["frequency_Hz"]: r["scaling"] for r in self.plan.session.table("fault_scalings").rows
                if r["fault"] == fault}

    def _tab_fault(self) -> None:
        faults = self._faults()
        language = self.plan.page.language
        self.field(ui.switch(self.t("fault_here"), value=bool(faults)), "has_fault").mark("dlg-fault")
        if len(faults) > 1:
            ui.label(self.t("fault_others", names=", ".join(r["name"] for r in faults[1:]))).classes(
                "text-xs text-gray-500")
        name = faults[0]["name"] if faults else free_name("F", self.plan._names("faults"))
        scalings = self._scalings(faults[0]["name"]) if faults else {}
        t_k_s = faults[0]["t_k_s"] if faults else None
        with ui.row().classes("w-full no-wrap gap-4"):
            self.field(ui.input(self.t("fault_name"), value=name).classes("grow basis-0 min-w-0"),
                       "fault_name").mark("dlg-fault-name")
            self.field(ui.input(column_label(language, "t_k_s"),
                                value="" if t_k_s is None else format_exact(t_k_s, language)).classes(
                "grow basis-0 min-w-0"), "t_k_s").mark("dlg-t-k")
        level = faults[0].get("voltage_level") if faults else None
        self.field(ui.input(self.t("fault_level"), value="" if level is None else format_exact(
            level, language)).classes("w-full"), "fault_voltage").mark("dlg-fault-voltage")
        ui.label(self.t("fault_scalings_hint")).classes("text-xs text-gray-500")
        self.scaling_inputs: Dict[float, Any] = {}
        for f in self.plan.session.summary().frequencies:
            with ui.row().classes("w-full items-center gap-4 no-wrap"):
                ui.label(f"{format_number(f, language, 6)} Hz").classes("w-20 text-sm")
                self.scaling_inputs[f] = self.field(ui.input(column_label(language, "scaling"), value=format_exact(
                    scalings.get(f, 1.0), language)).classes("grow")).mark(
                    f"dlg-scaling-{format_number(f, 'en', 6)}")

    def _tab_characteristic(self) -> None:
        self.characteristic_view()

    @ui.refreshable_method
    def characteristic_view(self) -> None:
        """Where the characteristic comes from, its table, import and clear."""
        dto = self.plan.session.characteristic("bus", self.name)
        if dto is None:
            ui.label(self.t("char_none")).classes("text-sm").mark("char-origin")
        else:
            origin = self.t("char_own") if dto.origin == "bus" else self.t("char_type")
            source = self.t(f"char_source_{dto.impedance_source}")
            ui.label(f"{origin}: {dto.name or DASH} · {self.t('char_source')} {source}").classes(
                "text-sm").mark("char-origin")
            if dto.extrapolated:
                ui.label(self.t("char_extrapolated")).classes("text-xs text-amber-800")
            language = self.plan.page.language
            options = grid_options(dto.table, language, lambda lang: "de-DE" if lang == "de" else "en-US")
            ui.aggrid(options, theme="quartz").classes("w-full h-64").mark("char-table")
        with ui.row().classes("w-full gap-2 items-center"):
            ui.upload(label=self.t("char_import"), auto_upload=True, on_upload=self._import).props(
                "accept=.json flat dense").classes("gi-upload w-72").mark("char-upload")
            compute = ui.button(self.t("char_compute"), icon="calculate", on_click=self._compute).props(
                "dense no-caps").mark("char-compute")
            if dto is not None and dto.origin == "bus":
                ui.button(self.t("char_clear"), on_click=self._clear).props("flat dense no-caps").mark("char-clear")
        if not groundfield_available():
            compute.disable()
            # In words: a disabled button reports no hover, so a tooltip on it never shows.
            ui.label(self.t("char_needs_groundfield")).classes("text-xs text-gray-500").mark("char-compute-reason")

    async def _import(self, event: events.UploadEventArguments) -> None:
        """Attach the uploaded groundfield BusType document to this bus."""
        try:
            document = json.loads(await event.file.text())
        except ValueError as exc:
            ui.notify(f"{self.t('edit_rejected')}: {exc}", type="negative")
            return
        if self.plan.apply(ImportCharacteristic(target="bus", name=self.name, document=document)):
            self.characteristic_view.refresh()

    def _compute(self) -> None:
        """Compute the characteristic with groundfield as a job (attached when it ends)."""
        from .studies import StudyDialog

        self.dialog.close()
        StudyDialog(self.plan.page, "characterize", owner=self.name).open()

    def _clear(self) -> None:
        """Remove the bus's own characteristic."""
        if self.plan.apply(ClearCharacteristic(target="bus", name=self.name)):
            self.characteristic_view.refresh()

    def commands(self) -> List[Command]:
        """Field updates, source and fault, then the rename."""
        row = self.row("buses")
        new_name = self.new_name(self.inputs["name"], self.name, self.plan._names("buses"))
        commands: List[Command] = []
        fields = self.changed(row, {"type": _value, "specific_earth_resistance": self.number,
                                    "active": _flag, "description": _text})
        self.positive(fields, "specific_earth_resistance")
        if fields:
            commands.append(UpdateBus(name=self.name, fields=fields))
        commands += self._source_commands()
        commands += self._neutral_commands()
        commands += self._fault_commands()
        if new_name != self.name:
            commands.append(RenameBus(name=self.name, new_name=new_name))
        return commands

    def _source_commands(self) -> List[Command]:
        sources = self._sources()
        if not self.inputs["has_source"].value:
            return [RemoveSource(name=r["name"]) for r in sources]
        current = sources[0]["name"] if sources else None
        name = self.new_name(self.inputs["source_name"], current, self.plan._names("sources"))
        values = {f: {"real": self.number(re, empty=0.0), "imag": self.number(im, empty=0.0)}
                  for f, (re, im) in self.source_inputs.items()}
        level = self.number(self.inputs["source_voltage"])
        if current is None:
            return [AddSource(name=name, bus=self.name, values=values, voltage_level=level)]
        commands: List[Command] = []
        fields: Dict[str, Any] = {}
        if self._source_values(current) != values:
            fields["values"] = values
        if level != sources[0].get("voltage_level"):
            fields["voltage_level"] = level
        if fields:
            commands.append(UpdateSource(name=current, fields=fields))
        if name != current:
            commands.append(RenameSource(name=current, new_name=name))
        return commands

    def _fault_commands(self) -> List[Command]:
        faults = self._faults()
        if not self.inputs["has_fault"].value:
            return [RemoveFault(name=r["name"]) for r in faults]
        current = faults[0]["name"] if faults else None
        name = self.new_name(self.inputs["fault_name"], current, self.plan._names("faults"))
        scalings = {f: self.number(box, empty=1.0) for f, box in self.scaling_inputs.items()}
        t_k_s = self.number(self.inputs["t_k_s"])
        level = self.number(self.inputs["fault_voltage"])
        if current is None:
            return [AddFault(name=name, bus=self.name, scalings=scalings, t_k_s=t_k_s, voltage_level=level)]
        fields: Dict[str, Any] = {}
        if self._scalings(current) != scalings:
            fields["scalings"] = scalings
        if t_k_s != faults[0]["t_k_s"]:
            fields["t_k_s"] = t_k_s
        if level != faults[0].get("voltage_level"):
            fields["voltage_level"] = level
        commands: List[Command] = [UpdateFault(name=current, fields=fields)] if fields else []
        if name != current:
            commands.append(RenameFault(name=current, new_name=name))
        return commands

    def after_apply(self, commands: List[Command]) -> None:
        """
        Follow a renamed bus in the selection and a renamed fault in the fault choice.

        Parameters
        ----------
        commands : list of Command
            The commands that were applied.
        """
        super().after_apply(commands)
        renamed = next((c for c in commands if isinstance(c, RenameFault)), None)
        if renamed is not None:
            self.plan.page.fault_renamed(renamed.name, renamed.new_name)


class BranchDialog(_ElementDialog):
    """The branch dialog: general, type parameters, switch state."""

    TABS = ("general", "type_parameters", "switch")
    KIND = "branch"

    def title(self) -> str:
        """``Branch <name>``."""
        return f"{self.t('kind_branch')} {self.name}"

    def _tab_general(self) -> None:
        row = self.row("branches")
        summary = self.plan.session.summary()
        buses = self.plan._names("buses")
        language = self.plan.page.language
        self.field(ui.input(self.t("name"), value=self.name).props("autofocus").classes("w-full"), "name").mark(
            "dlg-name")
        with ui.row().classes("w-full no-wrap gap-4"):
            self.field(ui.select(summary.branch_types, value=row["type"], label=self.t("type")).classes(
                "grow basis-0 min-w-0"), "type").mark("dlg-type")
            self.field(ui.input(self.t("length_km"), value=format_exact(row["length"], language)).classes(
                "grow basis-0 min-w-0"), "length").mark("dlg-length")
        with ui.row().classes("w-full no-wrap gap-4"):
            self.field(ui.select(buses, value=row["from_bus"], label=self.t("from_bus")).classes(
                "grow basis-0 min-w-0"), "from_bus").mark("dlg-from")
            self.field(ui.select(buses, value=row["to_bus"], label=self.t("to_bus")).classes(
                "grow basis-0 min-w-0"), "to_bus").mark("dlg-to")
        self.field(ui.input(self.t("description"), value=row.get("description") or "").classes("w-full"),
                   "description")

    def _tab_type_parameters(self) -> None:
        row = self.row("branches")
        language = self.plan.page.language
        table = self.plan.session.table("branch_types")
        units = {column.name: column.unit for column in table.columns}
        type_row = next(r for r in table.rows if r["name"] == row["type"])
        ui.label(self.t("type_parameters_hint", name=row["type"])).classes("text-xs text-gray-500")
        for key, value in type_row.items():
            if value is None or key == "name":
                continue
            if isinstance(value, bool):
                shown = self.t("yes") if value else self.t("no")
            elif isinstance(value, (int, float)):
                shown = format_number(value, language, 6)
            else:
                shown = str(value)
            with ui.row().classes("w-full justify-between no-wrap gap-3"):
                ui.label(column_label(language, key, format_unit(units.get(key)))).classes(
                    "text-xs text-gray-500 whitespace-nowrap")
                ui.label(shown).classes("text-xs font-mono text-right break-all").mark(f"type-{key}")

    def _tab_switch(self) -> None:
        row = self.row("branches")
        self.field(ui.switch(self.t("switch_closed"), value=row["active"]), "active").mark("dlg-active")
        ui.label(self.t("switch_hint")).classes("text-xs text-gray-500")

    def commands(self) -> List[Command]:
        """Field updates, then the rename."""
        row = self.row("branches")
        new_name = self.new_name(self.inputs["name"], self.name, self.plan._names("branches"))
        commands: List[Command] = []
        fields = self.changed(row, {"type": _value, "length": self.number, "from_bus": _value,
                                    "to_bus": _value, "active": _flag, "description": _text})
        self.positive(fields, "length")
        if fields:
            commands.append(UpdateBranch(name=self.name, fields=fields))
        if new_name != self.name:
            commands.append(RenameBranch(name=self.name, new_name=new_name))
        return commands
