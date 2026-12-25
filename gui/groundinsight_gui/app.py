# groundinsight_gui/app.py
"""
The NiceGUI app of groundinsight-gui.

Start page, the network plan (a drawing canvas, :mod:`groundinsight_gui.plan`),
the network tables, fault jobs, key figures, diagnostics and the pre-flight
check.

Everything that touches the network goes through ``groundinsight.api``:

* a :class:`~groundinsight.api.ProjectSession` per browser tab holds the
  project (one session per user and project -- the same code serves a desktop
  window and, later, a team server);
* a cell edit becomes an update command, the delete button a remove command,
  the undo/redo buttons the session's undo and redo -- the library validates
  and re-derives, a rejected edit changes nothing and is reported;
* "Run" submits a job to the session's :class:`~groundinsight.api.JobRunner`
  and a 0.2 s timer polls its status, so the event loop never waits for a
  solve (rule R5); "Cancel" uses the library's cooperative cancellation;
* every number on screen is a field of a DTO, formatted by
  :mod:`groundinsight_gui.formatting` -- the tiles show the rows of
  ``res_fault``, the chart and the grids the rows of ``res_buses``; the only
  logic here is *which* row (the RMS row, the lowest non-zero frequency).

The stale marker is the library's verdict (``FaultResultDTO.stale``, from
``Network.is_result_stale``): it appears after an edit that changes an input of
the result and disappears again when the edit is undone.

The plan and the tables show the same session: a selection in one selects
the element in the other, and a command from either refreshes both.

Unsaved changes are not thrown away without a question: a template, a file
or an import that would replace the project asks first, and the browser asks
before the page is left or reloaded.

Limits, by design: no paste from spreadsheets, no formula editor beyond a
text cell; a page reload starts a new session.
"""

import json
import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from nicegui import app, run, ui

from groundinsight.api import (
    EXAMPLES,
    FaultResultDTO,
    FaultResultsDTO,
    JobRunner,
    KeyFigureRowDTO,
    ProjectError,
    ProjectSession,
    RemoveBranch,
    RemoveBranchType,
    RemoveBus,
    RemoveBusType,
    RemoveFault,
    RemoveNeutral,
    RemoveSource,
    CharacterizeResultDTO,
    SetCharacteristic,
    SetCriteria,
    SetFrequencies,
    SolveAllRequestDTO,
    StudyResultDTO,
    ColumnDTO,
    TableDTO,
    UpdateBranch,
    UpdateBranchType,
    UpdateBus,
    UpdateBusType,
    UpdateFault,
    UpdateNeutral,
    UpdateSource,
)

from .catalogue import TypeDialogs
from .colouring import MODES, RESULT_MODES
from .evaluations import EvaluationTabs
from .formatting import (DASH, format_exact, format_number, format_unit, header_min_width, mains_frequency,
                         number_formatter, parse_number, words_formatter)
from .i18n import STRINGS, column_label, template_label, text, value_words
from .plan import PlanView
from .files import FileDialog, start_directory
from .studies import (
    STUDIES,
    StudyDialog,
    grid_options,
    signal_label,
    study_chart,
    study_tables,
    transient_chart,
    transient_signals,
    transient_statistics,
    window_problem,
)
from .theme import DARK_CSS, PAGE_JS, SIDE_CSS, THEME_ICONS, THEMES, chart as themed_chart, chart_options

logger = logging.getLogger(__name__)

__all__ = ["AppOptions", "ProjectPage", "build_app", "run_app"]

ACCENT = "#2a78d6"
MUTED = "#a9c4e8"

#: The element tables shown, in this order.
TABLES = ("buses", "branches", "sources", "neutrals", "faults", "bus_types", "branch_types")

#: Editable columns per table and how a typed value is read: ``number``
#: (decimal comma or point), ``bool``, ``text`` (empty means none), ``type``
#: (a catalogue type, picked from a list), ``bus`` (a bus, from a list),
#: ``end`` (one of the two buses of the row's branch, or none), ``formula``
#: (text, checked by the library's formula guard).
EDITABLE = {
    "buses": {
        "type": "type",
        "specific_earth_resistance": "number",
        "active": "bool",
        "description": "text",
    },
    "branches": {
        "type": "type",
        "from_bus": "bus",
        "to_bus": "bus",
        "length": "number",
        "specific_earth_resistance": "number",
        "parallel_coefficient": "number",
        "active": "bool",
        "description": "text",
        "trench": "text",
        "trench_position_m": "number",
        "trench_start_bus": "end",
        "trench_start_km": "number",
        "trench_length_km": "number",
    },
    "sources": {"bus": "bus", "i_k_a": "number", "r_to_x": "number", "kappa": "number", "description": "text"},
    "neutrals": {"bus": "bus", "voltage_level": "number", "remaining_capacitive_current": "number",
                 "active": "bool", "description": "text"},
    "faults": {"bus": "bus", "t_k_s": "number", "n_factor": "number", "description": "text"},
    "bus_types": {"description": "text", "impedance_formula": "formula"},
    "branch_types": {
        "description": "text",
        "self_impedance_formula": "formula",
        "mutual_impedance_formula": "formula",
        "phase_impedance_formula": "formula",
    },
}

#: Cells that take only a number greater than zero: refused in words before
#: the library would refuse them with its own explanation.
POSITIVE_COLUMNS = {("buses", "specific_earth_resistance"), ("branches", "length"),
                    ("branches", "specific_earth_resistance"), ("branches", "trench_length_km")}

#: The ones of them that may be empty: a branch without a length in the
#: trench lies there from end to end.
OPTIONAL_COLUMNS = {("branches", "trench_length_km")}

UPDATE_COMMANDS = {
    "buses": UpdateBus,
    "branches": UpdateBranch,
    "sources": UpdateSource,
    "neutrals": UpdateNeutral,
    "faults": UpdateFault,
    "bus_types": UpdateBusType,
    "branch_types": UpdateBranchType,
}

REMOVE_COMMANDS = {
    "buses": RemoveBus,
    "branches": RemoveBranch,
    "sources": RemoveSource,
    "neutrals": RemoveNeutral,
    "faults": RemoveFault,
    "bus_types": RemoveBusType,
    "branch_types": RemoveBranchType,
}

#: Tables whose rows have a place in the plan: the element kind of a bus or
#: branch row; a source and a fault are shown at their bus.
PLAN_KINDS = {"buses": "bus", "branches": "branch", "sources": "bus", "neutrals": "bus", "faults": "bus"}

#: The type tables and the catalogue each one shows.
TYPE_TABLES = {"bus_types": "bus", "branch_types": "branch"}

#: The table that lists an element kind of a diagnostic.
KIND_TABLES = {
    "bus": "buses",
    "branch": "branches",
    "source": "sources",
    "neutral": "neutrals",
    "fault": "faults",
    "bus_type": "bus_types",
    "branch_type": "branch_types",
}

#: Columns of the per-frequency key-figure grid: the fields of the DTO row,
#: which are the columns of ``res_fault``.
KEY_FIGURE_COLUMNS = [name for name in KeyFigureRowDTO.model_fields if name != "dto_schema_version"]



def _value_kind(annotation: Any) -> str:
    """
    The value kind of a DTO field: ``"str"``, ``"bool"``, ``"int"`` or ``"float"``.

    Parameters
    ----------
    annotation : type
        The field's annotation; ``Optional[X]`` counts as ``X``.

    Returns
    -------
    str
        The kind the result grid formats the column by.

    Examples
    --------
    >>> _value_kind(Optional[str]), _value_kind(bool), _value_kind(Optional[float])
    ('str', 'bool', 'float')
    """
    kinds = [kind for kind in getattr(annotation, "__args__", (annotation,)) if kind is not type(None)]
    return {str: "str", bool: "bool", int: "int"}.get(kinds[0] if kinds else annotation, "float")


def _each_problem_once(diagnostics: List[Any]) -> List[Any]:
    """
    Messages about the same problem, kept once: the first one, in order.

    The check before a solve and the solve itself may report one problem
    each in their own words (``SCALINGS_INCOMPLETE`` of a fault, for
    example); a problem is its code, severity and elements.

    Parameters
    ----------
    diagnostics : list of DiagnosticDTO
        The messages, those of the check first.

    Returns
    -------
    list of DiagnosticDTO
        One message per problem.
    """
    seen = set()
    kept = []
    for record in diagnostics:
        key = (record.code, record.severity, tuple((e.kind, e.name) for e in record.elements))
        if key not in seen:
            seen.add(key)
            kept.append(record)
    return kept


#: Value kinds of the key-figure columns, read from the DTO: a text column
#: added to it (the bus of the largest touch voltage) is never shown as a number.
_KEY_FIGURE_DTYPES = {name: _value_kind(KeyFigureRowDTO.model_fields[name].annotation)
                      for name in KEY_FIGURE_COLUMNS}

#: Buses up to which the chart labels every bar.
MAX_LABELLED_BARS = 40

#: Element buttons shown per diagnostic before the rest is summarised.
MAX_ELEMENT_LINKS = 6

#: Keys that act on the whole page: undo, redo and save, with Ctrl or Cmd.
#: A text field keeps its own undo, and an open dialog its keys; saving is
#: taken from the browser everywhere (it would save the HTML page).
_SHORTCUTS_JS = """
<script>
window.addEventListener("keydown", (event) => {
  if (!(event.metaKey || event.ctrlKey) || event.altKey) return;
  const key = event.key.toLowerCase();
  const action = key === "z" ? (event.shiftKey ? "redo" : "undo") : key === "y" ? "redo" : key === "s" ? "save" : null;
  if (!action) return;
  const target = event.target;
  const typing = target && (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) || target.isContentEditable);
  if (action !== "save" && (typing || document.querySelector(".q-dialog"))) return;
  event.preventDefault();
  emitEvent("gi_shortcut", { action: action });
});
</script>
"""

#: Leaving the page -- closing the tab or the window, a reload -- with unsaved
#: changes: the browser asks first. It decides by the marker of unsaved
#: changes in the toolbar, which the server shows and hides.
_UNSAVED_JS = """
<script>
window.addEventListener("beforeunload", (event) => {
  const marker = document.querySelector(".gi-dirty");
  if (marker && !marker.classList.contains("hidden")) {
    event.preventDefault();
    event.returnValue = "";
  }
});
</script>
"""

# The page is as high as the window: toolbar and tabs stay where they are,
# the open tab takes the rest and scrolls on its own -- so the plan always
# ends at the bottom edge of the window, on a small screen too.
_CSS = """
body { background: #f6f6f4; }
.nicegui-content { height: 100vh; padding: 8px; gap: 8px; flex-wrap: nowrap; }
.gi-toolbar { flex: none; }
.gi-toolbar .q-btn { flex: none; }
.gi-tabs { flex: none; }
.gi-panels { flex: 1 1 0; min-height: 0; }
.gi-panels .q-tab-panel { padding: 8px; }
/* A tab's content keeps its height and the tab scrolls; only the plan fits itself into the tab. */
.gi-panels .q-tab-panel > * { flex-shrink: 0; }
.gi-panels .q-tab-panel.gi-plan-panel { padding: 4px 0 0 0; }
.gi-panels .q-tab-panel.gi-plan-panel > * { flex-shrink: 1; }
/* The upload field as a plain button: no size and percent line, no file list. */
.gi-upload .q-uploader__subtitle, .gi-upload .q-uploader__list { display: none; }
.gi-upload .q-uploader__header-content { padding: 2px 6px; }
.gi-num { font-variant-numeric: tabular-nums; }
.gi-tile { min-width: 0; }
"""


@dataclass(frozen=True)
class AppOptions:
    """
    How the app starts.

    Attributes
    ----------
    language : {"de", "en"}
        Initial language.
    backend : {"thread", "process"}
        Job backend of the sessions.
    max_job_runtime_s : float, optional
        Runtime limit of every job.
    start_example : str, optional
        Open this template at once instead of the start page.
    start_file : str, optional
        Open this project file at once.
    templates : dict of str to callable, optional
        Template name to network builder; default
        :data:`groundinsight.api.EXAMPLES`.
    """

    language: str = "de"
    backend: str = "thread"
    max_job_runtime_s: Optional[float] = None
    start_example: Optional[str] = None
    start_file: Optional[str] = None
    templates: Optional[Dict[str, Callable[[], Any]]] = None

    def template_builders(self) -> Dict[str, Callable[[], Any]]:
        """
        The templates offered.

        Returns
        -------
        dict of str to callable
            Name to network builder.
        """
        return dict(self.templates) if self.templates else dict(EXAMPLES)


def build_app(options: AppOptions = AppOptions()) -> List["ProjectPage"]:  # noqa: B008 -- frozen dataclass
    """
    Register the app's page with NiceGUI.

    Each browser tab gets its own :class:`ProjectPage` with its own session;
    a page closes its session when NiceGUI deletes the client, and every page
    is closed on shutdown.

    Parameters
    ----------
    options : AppOptions
        Start options.

    Returns
    -------
    list of ProjectPage
        The open pages (filled as tabs are opened); tests read the sessions
        from it to compare what the GUI did with the library.
    """
    pages: List[ProjectPage] = []

    @ui.page("/")
    def index() -> None:
        page = ProjectPage(options)
        pages.append(page)

        def forget() -> None:
            page.close()
            if page in pages:
                pages.remove(page)

        ui.context.client.on_delete(forget)
        page.build()

    def close_all() -> None:
        for page in list(pages):
            page.close()
        pages.clear()

    app.on_shutdown(close_all)
    return pages


def run_app(options: AppOptions, *, native: bool = False, host: str = "127.0.0.1",
            port: Optional[int] = None, open_browser: bool = True) -> None:
    """
    Build the app and start NiceGUI.

    Parameters
    ----------
    options : AppOptions
        Start options.
    native : bool
        Open a desktop window (pywebview) instead of using a browser.
    host : str
        Interface to listen on; ``127.0.0.1`` keeps the app local.
    port : int, optional
        Port; a free one in native mode, 8080 otherwise.
    open_browser : bool
        Browser mode: open the page in the default browser.
    """
    build_app(options)
    if port is None and native:
        from nicegui import native as native_module

        port = native_module.find_open_port()
    ui.run(
        title="groundinsight",
        host=host,
        port=port or 8080,
        native=native,
        window_size=(1440, 900) if native else None,
        reload=False,
        show=open_browser and not native,
        language="de" if options.language == "de" else "en-US",
        favicon="⏚",
    )


class ProjectPage:
    """
    One browser tab: a session and the widgets that show it.

    Parameters
    ----------
    options : AppOptions
        Start options.
    """

    def __init__(self, options: AppOptions) -> None:
        self.options = options
        self.language = options.language
        # The appearance: a key of THEMES; "auto" follows the system.
        self.theme = "auto"
        self.templates = options.template_builders()
        self.runner = JobRunner(backend=options.backend, max_runtime_s=options.max_job_runtime_s)
        self.session: Optional[ProjectSession] = None
        self.handle = None
        self.fault: Optional[str] = None
        self.tab = "plan"
        self.plan = PlanView(self)
        self.types = TypeDialogs(self)
        self.evaluations = EvaluationTabs(self)
        self.study: Optional[StudyResultDTO] = None
        # The folder of the last project file opened or saved: where the file
        # manager opens next.
        self.last_directory: Optional[Path] = None
        self.dialog_host: Any = None
        self.view_ids: List[str] = []
        self.view_titles: List[str] = []
        self.durations: Dict[str, Optional[float]] = {}
        #: Findings of the pre-flight check about a fault, from its last solve.
        self.preflight: Dict[str, List[Any]] = {}
        self.selected: Dict[str, Optional[str]] = {table: None for table in TABLES}
        self.grids: Dict[str, Any] = {}
        self.expansions: Dict[str, Any] = {}
        # The text of the search field over the tables: a quick filter of every grid.
        self.table_filter = ""
        self.start_error: Optional[str] = None
        if options.start_file:
            try:
                self.session = self._session_from_file(options.start_file)
            except ProjectError as exc:
                self.start_error = str(exc)
        elif options.start_example:
            self.session = self._session_from_template(options.start_example)
        self._reset_view_state()

    # -- lifecycle --------------------------------------------------------------

    def t(self, key: str, **values: Any) -> str:
        """The text of ``key`` in the page's language."""
        return text(self.language, key, **values)

    def build(self) -> None:
        """Create the page content and the job poller."""
        ui.add_css(_CSS + SIDE_CSS + DARK_CSS)
        ui.add_head_html(_SHORTCUTS_JS)
        ui.add_head_html(_UNSAVED_JS)
        ui.add_head_html(PAGE_JS)
        ui.on("gi_shortcut", lambda e: self.shortcut(e.args or {}))
        ui.colors(primary=ACCENT, dark="#1e2227", dark_page="#14171a")
        self.dark_mode = ui.dark_mode(THEMES[self.theme])
        self.root()
        ui.timer(0.2, self._poll)
        if self.start_error:
            ui.notify(f"{self.t('open_failed')}: {self.start_error}", type="negative", multi_line=True)

    def close(self) -> None:
        """Close the session and stop the page's job runner."""
        if self.session is not None:
            self.session.close()
            self.session = None
        self.runner.shutdown(wait=False)

    def _session_from_template(self, name: str) -> ProjectSession:
        """A new session on a template network (the empty one named in the page's language)."""
        builder = self.templates[name]
        network = builder(name=self.t("new_network_name")) if name == "empty" else builder()
        return ProjectSession(
            network,
            runner=self.runner,
            max_job_runtime_s=self.options.max_job_runtime_s,
        )

    def _session_from_file(self, path: str) -> ProjectSession:
        """A session on a project file (raises :class:`ProjectError`)."""
        return ProjectSession.from_file(
            path, runner=self.runner, max_job_runtime_s=self.options.max_job_runtime_s
        )

    def _reset_view_state(self) -> None:
        """Select the first fault and forget per-project view state."""
        faults = self.session.fault_names() if self.session is not None else []
        self.fault = faults[0] if faults else None
        self.handle = None
        self.durations = {}
        self.preflight = {}
        self.selected = {table: None for table in TABLES}
        self.table_filter = ""
        self.tab = "plan"
        self.plan = PlanView(self)
        self.study = None

    def _replace_session(self, session: ProjectSession) -> None:
        """Show another project; the previous session is closed."""
        if self.session is not None:
            self.session.close()
        self.session = session
        self._reset_view_state()
        self.root.refresh()

    # -- layout -----------------------------------------------------------------

    @ui.refreshable_method
    def root(self) -> None:
        """Toolbar plus start page or workspace (rebuilt on a language switch)."""
        self.grids, self.expansions = {}, {}
        self.dialog_host = ui.element("div").mark("page-dialog-host")
        self._toolbar()
        if self.session is None:
            self._start_page()
        else:
            self._workspace()

    def _toolbar(self) -> None:
        """Title, file actions, undo/redo, language."""
        # In a narrow window the menus move to a second line instead of out of the window.
        with ui.row().classes("gi-toolbar w-full items-center gap-2 px-4 py-2 bg-white shadow-sm wrap").mark(
                "toolbar"):
            ui.label(self.t("app_title")).classes("text-lg font-semibold tracking-tight whitespace-nowrap")
            # Project and file name; the folder is in the tooltip (a long path
            # would take the room of the menus).
            self.title_label = ui.label().classes("text-sm text-gray-600 truncate min-w-0").mark("project-title")
            with self.title_label:
                self.title_tooltip = ui.tooltip("")
            self.dirty_marker = ui.label("●").classes("gi-dirty text-amber-600").mark("dirty")
            self.dirty_marker.tooltip(self.t("unsaved"))
            ui.space()
            # The file actions as icons (with tooltip and accessible name): the
            # menus to their right need the room for their labels.
            with self._icon_button("new", "note_add", None):
                with ui.menu():
                    for name in self.templates:
                        ui.menu_item(template_label(self.language, name),
                                     on_click=lambda _, n=name: self._ask_before_replacing(
                                         lambda: self._open_template(n))).mark(f"new-{name}")
            self._icon_button("open", "folder_open", lambda: self._ask_before_replacing(self._open_open_dialog))
            if self.session is not None:
                self._icon_button("save", "save", self._save)
                self._icon_button("save_as", "save_as", self._open_save_dialog).mark("save-as")
                self.undo_button = ui.button(icon="undo", on_click=self._undo).props("flat dense").mark("undo")
                self.redo_button = ui.button(icon="redo", on_click=self._redo).props("flat dense").mark("redo")
                self.undo_button.props(f'aria-label="{self.t("undo")}"')
                self.redo_button.props(f'aria-label="{self.t("redo")}"')
                with ui.button(self.t("colouring"), icon="palette").props("flat dense no-caps no-wrap").mark(
                        "colouring"):
                    with ui.menu():
                        for mode in MODES:
                            if mode == RESULT_MODES[0]:
                                ui.separator()  # types and topology above, results below
                            ui.menu_item(self.t(f"colour_{mode}"), on_click=lambda _, m=mode: self._colour(m)).mark(
                                f"colour-{mode}")
                with ui.button(self.t("calculation"), icon="calculate").props("flat dense no-caps no-wrap").mark(
                        "calculation"):
                    with ui.menu():
                        ui.menu_item(self.t("calc_solve"), on_click=lambda: self._calculate("solve")).mark("calc-solve")
                        ui.menu_item(self.t("calc_solve_all"), on_click=lambda: self._calculate("solve_all")).mark(
                            "calc-solve_all")
                        ui.menu_item(self.t("calc_check"), on_click=lambda: self.show_tab("check")).mark(
                            "calc-check")
                        ui.separator()
                        for study in STUDIES:
                            ui.menu_item(self.t(f"study_{study}"),
                                         on_click=lambda _, st=study: StudyDialog(self, st).open()).mark(
                                f"calc-{study}")
                with ui.button(self.t("import_export"), icon="import_export").props(
                        "flat dense no-caps no-wrap").mark("import-export"):
                    with ui.menu():
                        for action in ("export_tables", "import_tables", "import_pandapower"):
                            # An import replaces the project; an export does not.
                            ui.menu_item(self.t(action), on_click=lambda _, a=action: (
                                self._io_dialog(a) if a == "export_tables"
                                else self._ask_before_replacing(lambda: self._io_dialog(a)))).mark(f"io-{action}")
                with ui.button(self.t("auto_layout"), icon="account_tree").props(
                        "flat dense no-caps no-wrap").mark("auto-layout"):
                    with ui.menu():
                        for how in ("library", "unplaced", "elk"):
                            ui.menu_item(self.t(f"layout_{how}"), on_click=lambda _, h=how: self._layout(h)).mark(
                                f"layout-{how}")
            with self._icon_button("theme", THEME_ICONS[self.theme], None) as self.theme_button:
                with ui.menu():
                    for theme in THEMES:
                        ui.menu_item(self.t(f"theme_{theme}"), on_click=lambda _, th=theme: self._set_theme(th)).mark(
                            f"theme-{theme}")
            ui.toggle(
                {"de": "DE", "en": "EN"},
                value=self.language,
                on_change=lambda e: self._set_language(e.value),
            ).props(f'dense aria-label="{self.t("language")}"').mark("lang")
        self._refresh_toolbar()

    def _icon_button(self, key: str, icon: str, on_click: Any) -> Any:
        """
        A toolbar button with an icon, a tooltip and an accessible name.

        Parameters
        ----------
        key : str
            Text key of its name; also its marker (``save_as`` is marked
            ``save-as`` by the caller).
        icon : str
            Material icon.
        on_click : callable or None
            The action; ``None`` for a button that opens a menu.

        Returns
        -------
        ui.button
            The button.
        """
        button = ui.button(icon=icon, on_click=on_click).props(
            f'flat dense aria-label="{self.t(key)}"').tooltip(self.t(key))
        return button.mark(key)

    def _set_theme(self, theme: str) -> None:
        """Switch to the light or dark appearance, or to that of the system."""
        self.theme = theme
        self.dark_mode.set_value(THEMES[theme])
        self.theme_button.set_icon(THEME_ICONS[theme])

    def _refresh_toolbar(self) -> None:
        """Project title, dirty marker and the undo/redo state."""
        if self.session is None:
            self.title_label.set_text("")
            self.title_tooltip.set_text("")
            self.title_tooltip.set_visibility(False)
            self.dirty_marker.set_visibility(False)
            return
        summary = self.session.summary()
        file_name = Path(summary.location).name if summary.location else self.t("not_saved_yet")
        self.title_label.set_text(f"{summary.name} · {file_name}")
        self.title_tooltip.set_text(summary.location or self.t("not_saved_yet"))
        self.title_tooltip.set_visibility(True)
        self.dirty_marker.set_visibility(summary.dirty)
        self.undo_button.set_enabled(summary.can_undo)
        self.redo_button.set_enabled(summary.can_redo)

    def _start_page(self) -> None:
        """Templates and the open-file field."""
        with ui.column().classes("w-full items-center gap-6 p-8"):
            ui.label(self.t("start_title")).classes("text-2xl font-semibold")
            ui.label(self.t("from_template")).classes("text-base text-gray-700")
            with ui.row().classes("gap-4 justify-center"):
                for name in self.templates:
                    with ui.card().classes("w-80 gap-2"):
                        ui.button(template_label(self.language, name), icon="hub",
                                  on_click=lambda _, n=name: self._open_template(n)).props(
                            "flat no-caps").classes("text-lg").mark(f"template-{name}")
                        key = f"template_{name}"
                        description = self.t(key) if key in STRINGS[self.language] else name
                        ui.label(description).classes("text-sm text-gray-600")
            ui.label(self.t("open_project")).classes("text-base text-gray-700 mt-4")
            with ui.row().classes("items-end gap-2"):
                self.open_input = ui.input(self.t("path"), placeholder=self.t("path_example")).classes(
                    "w-[32rem]").mark("open-path")
                ui.button(self.t("open"), icon="folder_open", on_click=self._open_file).mark("open-button")
                ui.button(self.t("browse"), icon="folder", on_click=self._open_open_dialog).props(
                    "outline no-caps").mark("open-browse")

    def _workspace(self) -> None:
        """The three tabs of an open project."""
        with ui.tabs(value=self.tab, on_change=lambda e: setattr(self, "tab", e.value)).props(
                "dense inline-label align=left").classes("gi-tabs w-full bg-white text-gray-700").mark(
                "tabs") as self.tabs:
            ui.tab("plan", label=self.t("tab_plan"), icon="schema").mark("tab-plan")
            ui.tab("network", label=self.t("tab_network"), icon="table_view").mark("tab-network")
            ui.tab("results", label=self.t("tab_results"), icon="bar_chart").mark("tab-results")
            ui.tab("check", label=self.t("tab_check"), icon="fact_check").mark("tab-check")
            self.view_ids = self.evaluations.ids()
            self.view_titles = [view.title for view in self.evaluations.views()]
            for view in self.evaluations.views():
                ui.tab(view.id, label=view.title, icon="insights").mark(f"tab-{view.id}")
            ui.button(icon="add", on_click=self.evaluations.add_tab).props(
                f'flat dense round aria-label="{self.t("view_new")}"').tooltip(self.t("view_new")).mark("view-add")
        if self.tab not in ("plan", "network", "results", "check", *self.view_ids):
            self.tab = "plan"
        with ui.tab_panels(self.tabs, value=self.tab).classes("gi-panels w-full bg-transparent"):
            with ui.tab_panel("plan").classes("gi-plan-panel gap-2 h-full"):
                self.plan.build()
            with ui.tab_panel("network").classes("gap-2"):
                self._network_panel()
            with ui.tab_panel("results").classes("gap-3"):
                self._results_panel()
            with ui.tab_panel("check").classes("gap-2"):
                self.check_view()
            for view_id in self.view_ids:
                with ui.tab_panel(view_id).classes("gap-2"):
                    self.view_panel(view_id)

    # -- network tables ---------------------------------------------------------

    def _network_panel(self) -> None:
        """One editable grid per element table."""
        tables = self.session.tables()
        ui.label(self.t("edit_hint")).classes("text-xs text-gray-500")
        with ui.row().classes("w-full items-center gap-2"):
            self.frequency_label = ui.label().classes("text-sm text-gray-700").mark("frequencies")
            ui.button(self.t("frequencies_edit"), icon="tune", on_click=self._open_frequency_dialog).props(
                "flat dense no-caps").mark("frequencies-edit")
            ui.button(self.t("criteria_edit"), icon="rule", on_click=self._open_criteria_dialog).props(
                "flat dense no-caps").mark("criteria-edit")
            ui.space()
            ui.input(label=self.t("table_filter"), value=self.table_filter,
                     on_change=lambda e: self._filter_tables(e.value)).props(
                "dense outlined clearable debounce=200").classes("w-72").mark("table-filter")
        self._refresh_frequencies()
        for table in TABLES:
            with ui.expansion(self.t(f"table_{table}"), value=table in ("buses", "branches")).classes(
                    "w-full bg-white rounded") as expansion:
                grid = ui.aggrid(self._grid_options(table, tables.tables[table]), theme="quartz").classes(
                    "h-64").mark(f"grid-{table}")
                # Only the fields used are sent: the full event of AG Grid 36
                # carries the grid's internal context, which is circular and
                # makes the browser drop a rowClicked event entirely.
                grid.on("cellValueChanged", lambda e, tbl=table: self._on_cell_edit(tbl, e.args),
                        args=["colId", "newValue", "oldValue", "data"])
                grid.on("rowClicked", lambda e, tbl=table: self._on_row_clicked(tbl, e.args),
                        args=["data", "rowId"])
                with ui.row().classes("gap-1"):
                    if table in PLAN_KINDS:
                        ui.button(self.t("show_in_plan"), icon="schema",
                                  on_click=lambda _, tbl=table: self._show_selected_in_plan(tbl)).props(
                            "flat dense no-caps").mark(f"show-in-plan-{table}")
                    if table in TYPE_TABLES:
                        self._type_buttons(table)
                    ui.button(self.t("remove_selected"), icon="delete",
                              on_click=lambda _, tbl=table: self._remove_selected(tbl)).props(
                        "flat dense no-caps").mark(f"remove-{table}")
            self.grids[table] = grid
            self.expansions[table] = expansion
        with ui.expansion(self.t("table_supply_areas"), value=False).classes("w-full bg-white rounded").mark(
                "supply-areas"):
            ui.label(self.t("supply_areas_hint")).classes("text-xs text-gray-500")
            self.supply_view()

    def supply_table(self) -> TableDTO:
        """
        The supply areas as the page shows them.

        Returns
        -------
        TableDTO
            ``ProjectSession.supply_areas`` with the lists as text, the
            neutral treatment in words and the detuning in percent; a table
            with the reason as its only row if the areas cannot be formed.
        """
        try:
            dto = self.session.supply_areas()
        except ValueError as exc:
            return TableDTO(name="supply_areas", columns=[ColumnDTO(name="description", dtype="str")],
                            rows=[{"description": str(exc)}])
        shown = ("area", "voltage_level_kV", "neutral", "feeding_elements", "branches", "length_km", "I_CE_A",
                 "I_coil_A", "I_residual_A", "detuning")
        rows = []
        for row in dto.rows:
            shown_row = {key: row[key] for key in shown}
            shown_row["neutral"] = " + ".join(self.t(f"neutral_{kind}") for kind in str(row["neutral"]).split("+"))
            shown_row["feeding_elements"] = ", ".join(json.loads(row["feeding_elements"]))
            shown_row["branches"] = ", ".join(json.loads(row["branches"]))
            if row["detuning"] is not None:
                shown_row["detuning"] = 100.0 * row["detuning"]
            rows.append(shown_row)
        columns = [column.model_copy(update={"unit": "%"}) if column.name == "detuning" else column
                   for column in dto.columns if column.name in shown]
        return TableDTO(name="supply_areas", columns=columns, rows=rows)

    @ui.refreshable_method
    def supply_view(self) -> None:
        """The table of the supply areas (derived, read only)."""
        ui.aggrid(grid_options(self.supply_table(), self.language, lambda lang: "de-DE" if lang == "de" else "en-US"),
                  theme="quartz").classes("h-40").mark("grid-supply_areas")

    def _type_buttons(self, table: str) -> None:
        """New, edit, copy and from the library, under a type table."""
        kind = TYPE_TABLES[table]

        def selected(action: Any) -> None:
            name = self.selected.get(table)
            if not name:
                ui.notify(self.t("nothing_selected"), type="info")
                return
            action(kind, name)

        ui.button(self.t("type_new"), icon="add", on_click=lambda: self.types.open_new(kind)).props(
            "flat dense no-caps").mark(f"type-new-{kind}")
        ui.button(self.t("type_library"), icon="library_books", on_click=lambda: self.types.open_library(kind)).props(
            "flat dense no-caps").mark(f"type-library-{kind}")
        if kind == "branch":
            ui.button(self.t("type_design"), icon="calculate", on_click=self.types.open_design).props(
                "flat dense no-caps").mark("type-design-branch")
        ui.button(self.t("type_edit"), icon="edit", on_click=lambda: selected(self.types.open_edit)).props(
            "flat dense no-caps").mark(f"type-edit-{kind}")
        ui.button(self.t("type_copy"), icon="content_copy", on_click=lambda: selected(self.types.copy)).props(
            "flat dense no-caps").mark(f"type-copy-{kind}")

    def _open_frequency_dialog(self) -> None:
        """Change the network's frequencies (one undoable command)."""
        language = self.language
        current = "; ".join(format_exact(f, language) for f in self.session.summary().frequencies)
        with self.dialog_host, ui.dialog() as dialog, ui.card().classes("w-[30rem]").mark("frequency-dialog"):
            ui.label(self.t("frequencies_edit")).classes("text-base font-medium")
            field = ui.input(self.t("frequencies_hint"), value=current).classes("w-full").props(
                "autofocus").on("keydown.enter", lambda: submit()).mark("frequency-input")

            def submit() -> None:
                field.error = None
                values = []
                for part in (v.strip() for v in str(field.value or "").split(";")):
                    if not part:
                        continue
                    try:
                        values.append(parse_number(part))
                    except ValueError:
                        field.error = self.t("not_a_number", value=part)
                        return
                if self.plan.apply(SetFrequencies(frequencies=values)):
                    dialog.close()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(self.t("cancel_dialog"), on_click=dialog.close).props("flat no-caps")
                ui.button(self.t("apply"), on_click=submit).props("no-caps").mark("frequency-apply")
        dialog.on_value_change(lambda e: None if e.value else dialog.delete())
        dialog.open()

    def _open_criteria_dialog(self) -> None:
        """
        Edit the assessment criteria of the project (one undoable command).

        Typing starts in the first field and Enter applies. Every limit is
        checked as the library checks it when the result is assessed -- a
        number greater than zero, a curve of at least two points with
        increasing times -- and refused at its field, with the reason.
        """
        from .studies import LimitError, parse_curve, parse_positive

        language = self.language
        criteria = self.session.criteria()

        def shown(value: Any) -> str:
            if value is None:
                return ""
            if isinstance(value, list):
                return "; ".join(f"{format_exact(t, language)}:{format_exact(u, language)}" for t, u in value)
            return format_exact(value, language)

        with self.dialog_host, ui.dialog() as dialog, ui.card().classes("w-[36rem]").mark("criteria-dialog"):
            ui.label(self.t("criteria_edit")).classes("text-base font-medium")
            ui.label(self.t("criteria_hint")).classes("text-xs text-gray-500")
            fields = {
                "u_e_limit_V": ui.input(self.t("criteria_u_e"), value=shown(criteria.u_e_limit_V)),
                "u_touch_limit": ui.input(self.t("criteria_u_touch"), value=shown(criteria.u_touch_limit)),
                "t_f_s": ui.input(self.t("criteria_t_f"), value=shown(criteria.t_f_s)),
                "r_to_x": ui.input(self.t("criteria_r_to_x"), value=shown(criteria.r_to_x)),
            }
            for key, box in fields.items():
                box.classes("w-full").on("keydown.enter", lambda: submit()).mark(f"criteria-{key}")
            fields["u_e_limit_V"].props("autofocus")
            ui.label(self.t("criteria_branch_limits")).classes("text-xs text-gray-500")
            limits = {}
            for name in self.session.summary().branch_types:
                limits[name] = ui.input(name, value=shown(criteria.branch_current_limits_A.get(name))).classes(
                    "w-full").on("keydown.enter", lambda: submit()).mark(f"criteria-limit-{name}")

            def read(box: Any, curve: bool) -> Any:
                """The value of a field (``None`` when empty); a refusal is shown at the field."""
                text = str(box.value or "").strip()
                if not text:
                    return None
                try:
                    return parse_curve(text) if curve else parse_positive(text)
                except LimitError as exc:
                    box.error = self.t(exc.key, value=exc.value)
                    raise

            def submit() -> None:
                for box in (*fields.values(), *limits.values()):
                    box.error = None
                values: Dict[str, Any] = {}
                branch_limits: Dict[str, float] = {}
                refused = False
                for target, boxes in ((values, fields), (branch_limits, limits)):
                    for key, box in boxes.items():
                        try:
                            value = read(box, curve=(boxes is fields and key == "u_touch_limit"))
                        except LimitError:
                            refused = True
                            continue
                        if value is not None:
                            target[key] = value
                if refused:
                    return
                values["branch_current_limits_A"] = branch_limits
                if self.plan.apply(SetCriteria(criteria=values)):
                    dialog.close()
                    self.plan.refresh()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(self.t("cancel_dialog"), on_click=dialog.close).props("flat no-caps")
                ui.button(self.t("apply"), on_click=submit).props("no-caps").mark("criteria-apply")
        dialog.on_value_change(lambda e: None if e.value else dialog.delete())
        dialog.open()

    def _refresh_frequencies(self) -> None:
        """The frequency line above the tables."""
        frequencies = self.session.summary().frequencies
        shown = ", ".join(format_number(f, self.language, 6) for f in frequencies)
        self.frequency_label.set_text(f"{self.t('frequencies')}: {shown} Hz")

    def _grid_options(self, table: str, dto: TableDTO) -> Dict[str, Any]:
        """
        AG Grid options for one table DTO.

        Parameters
        ----------
        table : str
            The table name.
        dto : TableDTO
            Its columns and rows.

        Returns
        -------
        dict
            Column definitions (headers, units, editors) and the row data,
            which are the DTO's rows unchanged.
        """
        locale = "de-DE" if self.language == "de" else "en-US"
        editable = EDITABLE.get(table, {})
        summary = self.session.summary()
        choices = {
            "type": summary.bus_types if table == "buses" else summary.branch_types,
            "bus": [r["name"] for r in self.session.table("buses").rows] if "bus" in editable.values() else [],
        }
        definitions = []
        for column in dto.columns:
            kind = editable.get(column.name)
            definition: Dict[str, Any] = {
                "field": column.name,
                # The pencil marks the columns a double-click edits.
                "headerName": column_label(self.language, column.name, format_unit(column.unit))
                + (" ✎" if kind is not None else ""),
                "editable": kind is not None,
                "sortable": True,
                "resizable": True,
            }
            if column.dtype in ("float", "int"):
                definition["type"] = "numericColumn"
                definition[":valueFormatter"] = number_formatter(locale, 6)
                if kind is not None:
                    definition["cellDataType"] = False  # a text editor: accepts a decimal comma
            elif column.dtype == "bool":
                definition["cellDataType"] = "boolean"
            elif column.name == "source_type":
                # The kind of a source in words (the library's value stays in the row).
                words = ", ".join(f"{value}: '{self.t('source_' + value)}'" for value in ("current", "voltage"))
                definition[":valueFormatter"] = f"p => ({{{words}}})[p.value] || p.value"
            elif column.name == "kind" and table == "neutrals":
                # The neutral treatment in words (the library's value stays in the row).
                words = ", ".join(f"{value}: '{self.t('neutral_' + value)}'"
                                  for value in ("isolated", "resonant", "low_impedance"))
                definition[":valueFormatter"] = f"p => ({{{words}}})[p.value] || p.value"
            if kind in ("type", "bus"):
                definition["cellEditor"] = "agSelectCellEditor"
                definition["cellEditorParams"] = {"values": list(choices[kind])}
            elif kind == "end":
                definition["cellEditor"] = "agSelectCellEditor"
                definition[":cellEditorParams"] = "p => ({values: ['', p.data.from_bus, p.data.to_bus]})"
            definitions.append(definition)
        return {
            # Flex widths follow the grid's size, also for a grid built while
            # its tab is hidden (a fit-to-width at creation would measure 0).
            "defaultColDef": {"flex": 1, "minWidth": 100, "wrapHeaderText": True, "autoHeaderHeight": True},
            "columnDefs": definitions,
            "rowData": dto.rows,
            ":getRowId": "p => String(p.data.name)",
            "rowSelection": {"mode": "singleRow", "checkboxes": False, "enableClickSelection": True},
            "stopEditingWhenCellsLoseFocus": True,
            "quickFilterText": self.table_filter,
            "localeText": {"noRowsToShow": self.t("no_rows")},
        }

    @staticmethod
    def _read_value(kind: str, raw: Any) -> Any:
        """
        A typed cell value as the command takes it.

        Parameters
        ----------
        kind : str
            The column's kind (see :data:`EDITABLE`).
        raw : Any
            What the grid sent.

        Returns
        -------
        Any
            The value.

        Raises
        ------
        ValueError
            If a number cannot be read.
        """
        if kind == "number":
            if raw is None or (isinstance(raw, str) and not raw.strip()):
                return None
            return parse_number(raw)
        if kind == "bool":
            if isinstance(raw, bool):
                return raw
            return str(raw).strip().lower() in ("true", "1", "ja", "yes")
        if kind in ("text", "end"):
            return str(raw) if raw is not None and str(raw).strip() else None
        return raw

    def _on_cell_edit(self, table: str, args: Dict[str, Any]) -> None:
        """A cell was edited: apply it as an update command."""
        column = args.get("colId")
        name = (args.get("data") or {}).get("name")
        kind = EDITABLE.get(table, {}).get(column)
        try:
            if kind is None:
                raise ValueError(f"'{column}' cannot be edited here")
            value = self._read_value(kind, args.get("newValue"))
            positive = POSITIVE_COLUMNS - OPTIONAL_COLUMNS if value is None else POSITIVE_COLUMNS
            if (table, column) in positive and (value is None or not (math.isfinite(value) and value > 0.0)):
                label = column_label(self.language, column).partition(" [")[0]  # in a sentence, without the unit
                raise ValueError(f"{label}: {self.t('not_positive')}")
            report = self.session.apply(UPDATE_COMMANDS[table](name=name, fields={column: value}))
        except ValueError as exc:  # CommandError is a ValueError
            ui.notify(f"{self.t('edit_rejected')}: {exc}", type="negative", multi_line=True)
            self._push_grid(table, self.session.table(table))  # back to the session's values
            return
        self._notify_diagnostics(report.diagnostics)
        self._after_change()

    def _on_row_clicked(self, table: str, args: Dict[str, Any]) -> None:
        """Remember the clicked row for the delete button; select a bus or branch in the plan."""
        name = (args.get("data") or {}).get("name")
        self.selected[table] = name
        kind = {"buses": "bus", "branches": "branch"}.get(table)
        if kind is not None and name:
            self.plan.select(kind, name, from_table=True)

    def select_row(self, table: str, name: str) -> None:
        """
        Select an element's row in its table (the plan selected it).

        Parameters
        ----------
        table : str
            The table.
        name : str
            The element.
        """
        self.selected[table] = name
        grid = self.grids.get(table)
        if grid is not None:
            self._select_grid_row(grid, name)

    @staticmethod
    def _select_grid_row(grid: Any, name: str) -> None:
        """
        Select a row of a grid in the browser.

        The grid may still be taking its rows when the selection arrives -- a
        grid rebuilt for new choices, a row added by the same gesture. The
        browser therefore asks for the row a few times instead of reporting
        one that is not there yet as an error.

        Parameters
        ----------
        grid : ui.aggrid
            The grid.
        name : str
            The row id, an element name.
        """
        # Through the grid's client: the call needs no UI slot (it also comes from a canvas event).
        grid.client.run_javascript(
            f"(function select(tries) {{ const grid = getElement({grid.id}); "
            f"const row = grid && grid.api && grid.api.getRowNode({json.dumps(name)}); "
            "if (row) { row.setSelected(true); } "
            "else if (tries > 0) { setTimeout(() => select(tries - 1), 120); } })(5);")

    def _filter_tables(self, value: Optional[str]) -> None:
        """Show only the rows that contain the text of the search field, in every table."""
        self.table_filter = (value or "").strip()
        for grid in self.grids.values():
            grid.options["quickFilterText"] = self.table_filter
            grid.run_grid_method("setGridOption", "quickFilterText", self.table_filter)

    def _show_selected_in_plan(self, table: str) -> None:
        """Show the selected row of a table in the plan."""
        name = self.selected.get(table)
        row = next((r for r in self.session.table(table).rows if r["name"] == name), None) if name else None
        if row is None:
            ui.notify(self.t("nothing_selected"), type="info")
            return
        self.show_in_plan(PLAN_KINDS[table], row["bus"] if table in ("sources", "neutrals", "faults") else name)

    def show_in_plan(self, kind: str, name: str) -> None:
        """
        Show an element in the plan: the plan tab, the element selected and in the middle.

        Parameters
        ----------
        kind : {"bus", "branch"}
            The element kind.
        name : str
            The element.
        """
        self.show_tab("plan")
        self.plan.show(kind, name)

    def _remove_selected(self, table: str) -> None:
        """Delete the selected row through a remove command."""
        name = self.selected.get(table)
        if not name:
            ui.notify(self.t("nothing_selected"), type="info")
            return
        try:
            report = self.session.apply(REMOVE_COMMANDS[table](name=name))
        except ValueError as exc:
            ui.notify(f"{self.t('edit_rejected')}: {exc}", type="negative", multi_line=True)
            return
        self.selected[table] = None
        self._notify_diagnostics(report.diagnostics)
        self._after_change()

    def _notify_diagnostics(self, diagnostics: List[Any]) -> None:
        """Show the library warnings a command raised."""
        for record in diagnostics:
            ui.notify(f"{record.code}: {record.message}", type="warning", multi_line=True)

    def _push_grid(self, table: str, dto: TableDTO) -> None:
        """
        Show a table's current rows in its grid.

        Only the rows are sent when the columns are unchanged: the grid keeps
        its scroll position, sort order and selection (the rows have stable
        ids, their names). A change of the columns -- the choices of a type or
        bus column after a removal -- rebuilds the grid.
        """
        grid = self.grids[table]
        options = self._grid_options(table, dto)
        if grid.options.get("columnDefs") == options["columnDefs"]:
            grid.options["rowData"] = options["rowData"]
            grid.run_grid_method("setGridOption", "rowData", options["rowData"])
        else:
            grid.options.update(options)
            grid.update()

    def _after_change(self) -> None:
        """Refresh everything that shows the network after a command."""
        tables = self.session.tables()
        for table in self.grids:
            self._push_grid(table, tables.tables[table])
        faults = self.session.fault_names()
        if self.fault not in faults:
            self.fault = faults[0] if faults else None
        self.fault_select.set_options(faults, value=self.fault)
        self._refresh_frequencies()
        self._refresh_toolbar()
        self.supply_view.refresh()
        self.result_view.refresh()
        self.check_view.refresh()
        self.plan.refresh()
        views = self.evaluations.views()
        if [v.id for v in views] != self.view_ids or [v.title for v in views] != self.view_titles:
            self.root.refresh()  # a tab was added, removed or renamed (or that was undone)
        else:
            self.view_panel.refresh()

    def _colour(self, mode: str) -> None:
        """Colour the plan in another mode and show the plan."""
        self.plan.set_mode(mode)
        self.show_tab("plan")

    def _layout(self, how: str) -> None:
        """Lay the plan out and show it."""
        self.show_tab("plan")
        self.plan.auto_layout(how)

    def show_tab(self, tab: str) -> None:
        """
        Switch the workspace tab.

        Parameters
        ----------
        tab : str
            ``"plan"``, ``"network"``, ``"results"``, ``"check"`` or the id
            of an evaluation tab.
        """
        self.tab = tab
        self.tabs.set_value(tab)

    def apply(self, command: Any) -> bool:
        """
        Apply a command, report a rejection, refresh the page.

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
            return False
        self._notify_diagnostics(report.diagnostics)
        self._after_change()
        return True

    @ui.refreshable_method
    def view_panel(self, view_id: str) -> None:
        """One evaluation tab (refreshed after every command)."""
        view = next((v for v in self.evaluations.views() if v.id == view_id), None)
        if view is not None:
            self.evaluations.panel(view)

    def _calculate(self, what: str) -> None:
        """Run one fault or all faults from the menu, in the results tab."""
        self.show_tab("results")
        if what == "solve":
            self._run()
        else:
            self._run_all()

    def submit_study(self, request: Any, label: str) -> bool:
        """
        Run a study job and show its result in the results tab when it ends.

        Parameters
        ----------
        request : job request DTO
            The request.
        label : str
            What runs, for the progress line.

        Returns
        -------
        bool
            Whether the job was started (not while another one runs).
        """
        if self._busy():
            ui.notify(self.t("job_running"), type="warning")
            return False
        try:
            self.handle = self.session.submit(request)
        except ValueError as exc:
            ui.notify(f"{self.t('edit_rejected')}: {exc}", type="negative", multi_line=True)
            return False
        self.show_tab("results")
        self.progress_label.set_text(f"{label} · {self.t('running')}")
        self._update_busy()
        return True

    async def shortcut(self, args: Dict[str, Any]) -> None:
        """
        A key combination of the page: undo, redo, save.

        Parameters
        ----------
        args : dict
            ``{"action": "undo" | "redo" | "save"}``, as the browser sends it.
        """
        if self.session is None:
            return
        action = args.get("action")
        if action == "undo":
            self._undo()
        elif action == "redo":
            self._redo()
        elif action == "save":
            await self._save()

    def _undo(self) -> None:
        """Undo the last command."""
        if self.session.undo() is not None:
            self._after_change()

    def _redo(self) -> None:
        """Redo the last undone command."""
        if self.session.redo() is not None:
            self._after_change()

    def show_row(self, kind: str, name: str) -> None:
        """
        Show an element in its table: the tables tab, its row selected and in view.

        Parameters
        ----------
        kind : str
            ``"bus"``, ``"branch"``, ``"source"``, ``"fault"``, ``"bus_type"``
            or ``"branch_type"``.
        name : str
            The element.
        """
        self._goto(kind, name)

    def _goto(self, kind: str, name: str) -> None:
        """Show an element of a diagnostic in its table."""
        self.tab = "network"
        self.tabs.set_value("network")
        table = KIND_TABLES.get(kind)
        if table is None or table not in self.grids:
            return
        self.expansions[table].open()
        self.selected[table] = name
        names = [row["name"] for row in self.session.table(table).rows]
        grid = self.grids[table]
        # Fire and forget: selection and scrolling happen in the browser.
        self._select_grid_row(grid, name)
        if name in names:
            grid.run_grid_method("ensureIndexVisible", names.index(name), "middle")
        ui.run_javascript(f"getHtmlElement({grid.id})?.scrollIntoView({{block: 'center'}})")

    # -- results ----------------------------------------------------------------

    def _results_panel(self) -> None:
        """Fault selection, run/cancel, progress, the result view."""
        with ui.row().classes("items-end gap-3 w-full"):
            self.fault_select = ui.select(
                self.session.fault_names(), value=self.fault, label=self.t("fault"),
                on_change=self._on_fault_change,
            ).props("outlined dense").classes("w-56").mark("fault-select")
            self.run_button = ui.button(self.t("run"), icon="play_arrow", on_click=self._run).mark("run")
            self.run_all_button = ui.button(self.t("run_all"), icon="playlist_play",
                                            on_click=self._run_all).props("outline").mark("run-all")
            self.cancel_button = ui.button(self.t("cancel"), icon="stop", on_click=self._cancel).props(
                "flat color=negative").mark("cancel")
        self.progress = ui.linear_progress(value=0, show_value=False).props("rounded size=6px").classes(
            "w-full").mark("progress")
        self.progress_label = ui.label().classes("text-xs text-gray-500").mark("progress-label")
        self._update_busy()
        self.result_view()
        self.study_view()

    def _on_fault_change(self, event: Any) -> None:
        """Show the stored result of the chosen fault, if any."""
        self.fault = event.value
        self.result_view.refresh()
        self.plan.refresh()

    def fault_renamed(self, old: str, new: str) -> None:
        """
        Keep a renamed fault chosen.

        Parameters
        ----------
        old, new : str
            The fault's name before and after the rename.
        """
        if self.fault == old or self.fault not in self.session.fault_names():
            self.fault_select.set_value(new)  # reports the change: result view and plan follow

    def _busy(self) -> bool:
        """Whether a job of this page is running."""
        return self.handle is not None and not self.handle.done

    def _update_busy(self) -> None:
        """Enable/disable the run buttons, show/hide cancel and progress."""
        busy = self._busy()
        self.run_button.set_enabled(not busy)
        self.run_all_button.set_enabled(not busy)
        self.cancel_button.set_visibility(busy)
        self.progress.set_visibility(busy)
        self.plan.set_busy(busy)

    def _run(self) -> None:
        """Solve the chosen fault as a job."""
        self.run_fault()

    def run_fault(self) -> bool:
        """
        Solve the chosen fault as a job.

        Returns
        -------
        bool
            Whether the job was started (not without a fault, not while
            another job runs).
        """
        if self._busy() or self.fault is None or not self._checked(self.fault):
            return False
        self.handle = self.session.submit_solve(self.fault)
        self.progress_label.set_text(self.t("running"))
        self._update_busy()
        return True

    def _checked(self, fault: Optional[str]) -> bool:
        """
        Run the pre-flight check before a solve.

        A network the check calls unsolvable as described (a finding of
        severity ``"error"``, such as no source) is not solved: the page says
        so and points to the check. A warning about a solved fault -- such as
        a fault the sources cannot reach -- is shown when the solve starts and
        kept beside its result, which would otherwise be a silent zero.

        Parameters
        ----------
        fault : str, optional
            The fault to be solved; ``None`` for every fault.

        Returns
        -------
        bool
            Whether the solve may start.
        """
        report = self.session.check(fault=fault)
        if not report.ok:
            codes = ", ".join(dict.fromkeys(d.code for d in report.diagnostics if d.severity == "error"))
            ui.notify(self.t("run_refused", n=report.n_errors, codes=codes, tab=self.t("tab_check")),
                      type="negative", multi_line=True)
            return False
        faults = [fault] if fault is not None else self.session.summary().faults
        for name in faults:
            self.preflight[name] = [d for d in report.diagnostics
                                    if any(e.kind == "fault" and e.name == name for e in d.elements)]
        self._notify_diagnostics([d for name in faults for d in self.preflight[name]])
        return True

    def _run_all(self) -> None:
        """Solve every fault as one job, cancellable between faults."""
        if self._busy() or not self._checked(None):
            return
        self.handle = self.session.submit(SolveAllRequestDTO())
        self.progress_label.set_text(self.t("running"))
        self._update_busy()

    def _cancel(self) -> None:
        """Ask the running job to stop."""
        if self.handle is not None:
            self.handle.cancel()

    def _poll(self) -> None:
        """Timer callback: progress of the running job, its end."""
        handle = self.handle
        if handle is None or self.session is None:
            return
        status = handle.status()
        if not handle.done:
            progress = status.progress
            self.progress.set_value(progress.fraction or 0.0)
            if progress.total:
                self.progress_label.set_text(f"{progress.done}/{progress.total} · {progress.label}")
            return
        self.handle = None
        if status.state == "done":
            result = handle.result(timeout=0)
            if isinstance(result, CharacterizeResultDTO):
                self.progress_label.set_text("")
                self._update_busy()
                self._attach_characteristic(result)
                return
            if isinstance(result, StudyResultDTO):
                self.study = result
                self.progress_label.set_text("")
                self.study_view.refresh()
                self.plan.refresh()
                self._update_busy()
                return
            results = result.results if isinstance(result, FaultResultsDTO) else [result]
            for item in results:
                if isinstance(item, FaultResultDTO):
                    self.durations[item.fault] = item.duration_s
            self.progress_label.set_text("")
            self.result_view.refresh()
            self._refresh_toolbar()
            self.plan.after_solve()
            self.view_panel.refresh()  # the evaluation tabs read the stored results
        else:
            message = {
                "cancelled": self.t("cancelled"),
                "timeout": self.t("timed_out"),
            }.get(status.state)
            if message is None:
                error = status.error
                message = f"{self.t('job_failed')}: {error.type}: {error.message}" if error else self.t("job_failed")
                ui.notify(message, type="negative", multi_line=True)
            else:
                ui.notify(message, type="info")
            self.progress_label.set_text(message)
        self._update_busy()

    @ui.refreshable_method
    def result_view(self) -> None:
        """Stale marker, tiles, key figures, chart, bus results, diagnostics."""
        result = self.session.result(self.fault) if (self.session and self.fault) else None
        if result is None:
            ui.label(self.t("no_result")).classes("text-gray-500 italic py-6")
            return
        if result.stale:
            with ui.row().classes("items-center gap-2 text-amber-800 bg-amber-50 rounded px-3 py-1").mark(
                    "stale-banner"):
                ui.icon("warning_amber")
                ui.label(self.t("stale"))
        self._tiles(result)
        with ui.row().classes("w-full gap-3 no-wrap items-stretch"):
            with ui.card().classes("w-1/2 p-3"):
                themed_chart(self._chart(result), self.language).classes("w-full h-80").mark("epr-chart")
            with ui.card().classes("w-1/2 p-3"):
                ui.label(self.t("bus_results")).classes("text-sm font-medium text-gray-700")
                rms_rows = [row for row in result.buses.rows if row["is_rms"]]
                columns = [c for c in result.buses.columns if c.name in ("bus_name", "EPR_V", "I_bus_A", "I_inj_A")]
                ui.aggrid(self._result_grid(columns, rms_rows, digits=4), theme="quartz").classes(
                    "h-80").mark("grid-bus_results")
        ui.label(self.t("key_figures")).classes("text-sm font-medium text-gray-700")
        rows = [row.model_dump(exclude={"dto_schema_version"}) for row in result.key_figures.rows]
        key_columns = [{"name": name, "dtype": _KEY_FIGURE_DTYPES.get(name, "float")} for name in KEY_FIGURE_COLUMNS]
        ui.aggrid(self._result_grid(key_columns, rows, digits=4, fit="content"), theme="quartz",
                  auto_size_columns=False).classes("h-48").mark("grid-key_figures")
        self._earth_current_panel(result.fault)
        self._assessment_panel(result.fault)
        # What the check said about this fault when it was solved, then the solve's own messages;
        # a problem both report stands once.
        self._diagnostics_panel(_each_problem_once([*self.preflight.get(result.fault, []), *result.diagnostics]),
                                title=self.t("diagnostics"))
        duration = self.durations.get(result.fault)
        parts = [
            f"{self.t('revision')} {result.revision if result.revision is not None else DASH}",
            f"{self.t('input_digest')} {(result.input_digest or DASH)[:20]}",
            f"{self.t('duration')} {format_number(duration * 1e3, self.language, 3) if duration else DASH} ms",
            f"groundinsight {result.groundinsight_version}",
        ]
        ui.label(" · ".join(parts)).classes("text-xs text-gray-500").mark("result-footer")

    def _earth_current_panel(self, fault: str) -> None:
        """
        The earth current of a fault by the buses its current returns to, computed when opened.

        Parameters
        ----------
        fault : str
            The fault of the result shown.
        """
        with ui.expansion(self.t("earth_current"), icon="call_split", value=False).classes(
                "w-full bg-white rounded").mark("earth-current") as expansion:
            ui.label(self.t("earth_current_hint")).classes("text-xs text-gray-500")
            holder = ui.column().classes("w-full")

        def show(event: Any) -> None:
            if not event.value or holder.default_slot.children:
                return
            with holder:
                try:
                    table = self.session.earth_current(fault)
                except ValueError as exc:
                    ui.label(str(exc)).classes("text-sm text-red-800").mark("earth-current-error")
                    return
                rows = [{**row, "sources": ", ".join(json.loads(row["sources"]))} for row in table.rows]
                shown = TableDTO(name=table.name, columns=table.columns, rows=rows)
                ui.aggrid(grid_options(shown, self.language, lambda lang: "de-DE" if lang == "de" else "en-US"),
                          theme="quartz").classes("h-56").mark("grid-earth_current")

        expansion.on_value_change(show)

    @ui.refreshable_method
    def study_view(self) -> None:
        """The result of the last study of the *Calculation* menu."""
        dto = self.study
        if dto is None:
            return
        with ui.card().classes("w-full p-3 gap-2").props("flat bordered").mark("study-result"):
            title = self.t(f"study_{dto.study}") if f"study_{dto.study}" in STRINGS[self.language] else dto.study
            ui.label(f"{title}{' · ' + dto.fault if dto.fault else ''}").classes("text-base font-medium")
            if dto.values:
                ui.label(" · ".join(f"{column_label(self.language, k)}: {self._study_value(k, v)}"
                                    for k, v in dto.values.items())).classes("text-sm text-gray-700").mark(
                    "study-values")
            for name, reason in dto.failures.items():
                ui.label(f"{name}: {reason}").classes("text-xs text-red-800")
            if dto.study == "transient":
                self._transient_view(dto)
            else:
                chart = study_chart(dto, self.language)
                if chart is not None:
                    themed_chart(chart, self.language).classes("w-full h-72").mark("study-chart")
            for name, table in study_tables(dto):
                ui.label(self.t(f"study_table_{name}") if f"study_table_{name}" in STRINGS[self.language]
                         else name).classes("text-sm font-medium text-gray-700")
                ui.aggrid(grid_options(table, self.language, lambda lang: "de-DE" if lang == "de" else "en-US"),
                          theme="quartz").classes("h-64").mark(f"study-table-{name}")
            self._diagnostics_panel(dto.diagnostics, title=self.t("diagnostics"))

    def _study_value(self, key: str, value: Any) -> str:
        """A value of a study's summary line; the scope of the thermal study in the words of its dialog."""
        if key == "scope" and f"study_{value}" in STRINGS[self.language]:
            return self.t(f"study_{value}")
        words = value_words(self.language, key) or {}
        if isinstance(value, str) and value in words:  # the stop of the rho search, as words
            return words[value]
        return self._cell(value)

    def _transient_view(self, dto: StudyResultDTO) -> None:
        """The signals of a transient: chosen ones in the chart, statistics over a window."""
        signals = transient_signals(dto)
        labels = {f"{kind}:{name}": signal_label(kind, name) for kind, name in signals}
        chosen = [key for key in labels if not key.startswith("source:")]

        def pairs(keys: List[str]) -> List[Tuple[str, str]]:
            return [tuple(key.split(":", 1)) for key in keys]  # type: ignore[misc]

        chart = themed_chart(transient_chart(dto, pairs(chosen)), self.language).classes("w-full h-72").mark("study-chart")

        def show(event: Any) -> None:
            chart.options.clear()
            chart.options.update(chart_options(transient_chart(dto, pairs(list(event.value or []))), self.language))
            chart.update()

        ui.select(labels, multiple=True, value=chosen, label=self.t("transient_signals"),
                  on_change=show).props("use-chips").classes("w-full").mark("transient-signals")
        with ui.row().classes("items-end gap-2"):
            start = ui.input(self.t("transient_t_start"), value="").classes("w-40").mark("transient-t-start")
            end = ui.input(self.t("transient_t_end"), value="").classes("w-40").mark("transient-t-end")
        holder = ui.column().classes("w-full")

        times = sorted({row["time_s"] for row in dto.tables["series"].rows})

        def bound(field: Any) -> Optional[float]:
            """The time typed in a field, ``None`` for an empty one; the reason at the field otherwise."""
            typed = str(field.value or "").strip()
            try:
                return parse_number(typed) if typed else None
            except ValueError:
                field.error = self.t("not_a_number", value=typed)
                raise

        def statistics() -> None:
            # A window the library would refuse is named at its field, in the page's language;
            # the last table stays.
            start.error = end.error = None
            try:
                t_start, t_end = bound(start), bound(end)
            except ValueError:
                return
            problem = window_problem(times, t_start, t_end)
            if problem == "window_reversed":
                end.error = self.t(problem, value=format_number(t_start, self.language, 6))
                return
            if problem == "window_empty":
                (start if t_start is not None else end).error = self.t(
                    problem, first=format_number(times[0] if times else 0.0, self.language, 6),
                    last=format_number(times[-1] if times else 0.0, self.language, 6))
                return
            table = transient_statistics(dto, t_start, t_end)
            holder.clear()
            with holder:
                ui.aggrid(grid_options(table, self.language, lambda lang: "de-DE" if lang == "de" else "en-US"),
                          theme="quartz").classes("h-56").mark("transient-statistics")

        with ui.row().classes("items-end gap-2"):
            ui.button(self.t("transient_statistics"), icon="functions", on_click=statistics).props(
                "outline no-caps").mark("transient-statistics-run")
        statistics()

    def _attach_characteristic(self, dto: CharacterizeResultDTO) -> None:
        """Attach a characteristic computed by a job (one undoable command)."""
        command = SetCharacteristic(target=dto.target, name=dto.owner, characteristic=dto.characteristic)
        if self.apply(command):
            ui.notify(self.t("char_attached", name=dto.owner, seconds=format_number(dto.duration_s or 0.0,
                                                                                     self.language, 3)),
                      type="positive")
        self._notify_diagnostics(dto.diagnostics)

    def _cell(self, value: Any) -> str:
        """A scalar of a study for the values line."""
        if isinstance(value, bool) or value is None or isinstance(value, str):
            return {True: self.t("yes"), False: self.t("no"), None: DASH}.get(value, value)
        return format_number(value, self.language, 6)

    def _io_dialog(self, action: str) -> None:
        """Export or import tables, import a pandapower net."""
        with self.dialog_host, ui.dialog() as dialog, ui.card().classes("w-[34rem]").mark("io-dialog"):
            ui.label(self.t(action)).classes("text-base font-medium")
            path = ui.input(self.t("directory") if action != "import_pandapower" else self.t("path"),
                            placeholder="~/…").classes("w-full").mark("io-path")
            extra: Dict[str, Any] = {}
            if action == "export_tables":
                # The form a spreadsheet of the page's language opens; the import tells them apart itself.
                extra["csv_format"] = ui.select(
                    {name: self.t(f"csv_{name}") for name in ("excel", "standard")},
                    value="excel" if self.language == "de" else "standard", label=self.t("csv_format"),
                ).classes("w-full").mark("io-csv-format")
            if action == "import_pandapower" and self.session is not None:
                summary = self.session.summary()
                extra["voltage"] = ui.input(self.t("voltage_level_kv"), value="20").mark("io-voltage")
                extra["rho"] = ui.input("ρ [Ω·m]", value="100").mark("io-rho")
                extra["bus_type"] = ui.select(summary.bus_types, value=summary.bus_types[0] if summary.bus_types
                                              else None, label=self.t("new_bus_type")).classes("w-full")
                extra["branch_type"] = ui.select(summary.branch_types, value=summary.branch_types[0]
                                                 if summary.branch_types else None,
                                                 label=self.t("new_branch_type")).classes("w-full")
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(self.t("cancel_dialog"), on_click=dialog.close).props("flat no-caps").mark("io-cancel")
                ui.button(self.t("apply"), on_click=lambda: self._io(action, path.value, extra, dialog)).props(
                    "no-caps").mark("io-apply")
        dialog.on_value_change(lambda e: None if e.value else dialog.delete())
        dialog.open()

    async def _io(self, action: str, path: Optional[str], extra: Dict[str, Any], dialog: Any) -> None:
        """Run an import or export (off the event loop) and report it."""
        path = (path or "").strip()
        try:
            if action == "export_tables":
                written = await run.io_bound(self.session.export_tables, path, extra["csv_format"].value)
                ui.notify(f"{self.t('exported')}: {len(written)} · {path}", type="positive")
                dialog.close()
                return
            if action == "import_tables":
                session = await run.io_bound(ProjectSession.from_tables, path, runner=self.runner,
                                             max_job_runtime_s=self.options.max_job_runtime_s)
            else:
                session = await run.io_bound(
                    self.session.import_pandapower, path, voltage_level_kV=parse_number(extra["voltage"].value),
                    rho=parse_number(extra["rho"].value), bus_type=extra["bus_type"].value,
                    branch_type=extra["branch_type"].value, runner=self.runner,
                    max_job_runtime_s=self.options.max_job_runtime_s)
        except ValueError as exc:  # ProjectError is a ValueError
            ui.notify(f"{self.t('open_failed')}: {exc}", type="negative", multi_line=True)
            return
        # What the importer skipped or changed, in one message (the list is in
        # the check tab); notified while the dialog's slot still exists.
        records = session.import_diagnostics
        if records:
            ui.notify(self.t("import_notes_one" if len(records) == 1 else "import_notes", n=len(records),
                             tab=self.t("tab_check")),
                      type="info" if all(r.severity == "info" for r in records) else "warning",
                      timeout=10000, close_button=True)
        dialog.close()
        self._replace_session(session)

    def _tiles(self, result: FaultResultDTO) -> None:
        """The key-figure tiles: RMS row and the row of the mains frequency."""
        rms = result.key_figures.rms()
        frequencies = [r.frequency_Hz for r in result.key_figures.rows if not r.is_rms]
        reference = mains_frequency(frequencies)
        row = result.key_figures.at(reference) if reference is not None else None
        at = f"{self.t('at')} {format_number(reference, self.language, 6)} Hz" if reference is not None else ""
        tiles = [
            ("epr_fault", rms.EPR_fault_V if rms else None, "V", f"{result.fault_bus} · {self.t('rms')}"),
            ("epr_max", rms.EPR_max_V if rms else None, "V",
             f"{self.t('at_bus')} {rms.EPR_max_bus if rms else DASH} · {self.t('rms')}"),
            ("i_f", row.I_F_A if row else None, "A", at),
            ("r", row.r if row else None, "", at),
            ("i_e", row.I_E_A if row else None, "A", at),
            ("z_e", row.Z_E_Ohm if row else None, "Ω", at),
        ]
        with ui.element("div").classes("grid gap-3 w-full grid-cols-2 md:grid-cols-3 xl:grid-cols-6"):
            for key, value, unit, note in tiles:
                with ui.card().classes("gi-tile p-3 gap-0").props("flat bordered"):
                    # As written: upper case by style would turn the reduction factor r into an R.
                    ui.label(self.t(f"tile_{key}")).classes("text-xs tracking-wide text-gray-500").mark(
                        f"tile-{key}-label")
                    with ui.row().classes("items-baseline gap-1"):
                        ui.label(format_number(value, self.language)).classes(
                            "text-2xl font-semibold gi-num text-gray-900").mark(f"tile-{key}")
                        ui.label(unit).classes("text-sm text-gray-600")
                    ui.label(note).classes("text-xs text-gray-500").mark(f"tile-{key}-note")

    def _chart(self, result: FaultResultDTO) -> Dict[str, Any]:
        """ECharts options: RMS EPR per bus, the fault bus highlighted."""
        rows = [row for row in result.buses.rows if row["is_rms"]]
        names = [row["bus_name"] for row in rows]
        data = [
            {"value": row["EPR_V"], "itemStyle": {"color": ACCENT if row["bus_name"] == result.fault_bus else MUTED}}
            for row in rows
        ]
        return {
            "title": {"text": self.t("chart_title"), "textStyle": {"fontSize": 13, "fontWeight": 500}},
            "aria": {"enabled": True},
            "grid": {"left": 56, "right": 16, "top": 48, "bottom": 48},
            "tooltip": {"trigger": "axis"},
            # Every bus is labelled while the labels fit; a long ring is thinned
            # by ECharts (the tooltip still names each bar).
            "xAxis": {"type": "category", "data": names,
                      "axisLabel": {"interval": 0 if len(names) <= MAX_LABELLED_BARS else "auto",
                                    "rotate": 45, "fontSize": 10}},
            "yAxis": {"type": "value", "name": "EPR [V]"},
            "series": [{"type": "bar", "name": "EPR", "data": data, "barMaxWidth": 24,
                        "itemStyle": {"borderRadius": [4, 4, 0, 0]}}],
        }

    def _result_grid(self, columns: List[Any], rows: List[Dict[str, Any]], digits: int,
                     fit: str = "width") -> Dict[str, Any]:
        """
        AG Grid options for a read-only result table.

        Parameters
        ----------
        columns : list
            Column DTOs or ``{"name", "dtype"}`` dicts.
        rows : list of dict
            The rows, unchanged.
        digits : int
            Significant digits shown.
        fit : {"width", "content"}
            Share the grid's width (flex), or give each column the width of
            its header (wide tables, which then scroll sideways). Both are
            independent of the grid being visible when it is built.

        Returns
        -------
        dict
            The grid options.
        """
        locale = "de-DE" if self.language == "de" else "en-US"
        definitions = []
        for column in columns:
            name = column["name"] if isinstance(column, dict) else column.name
            dtype = column["dtype"] if isinstance(column, dict) else column.dtype
            header = column_label(self.language, name)
            definition: Dict[str, Any] = {"field": name, "headerName": header, "sortable": True, "resizable": True,
                                          "minWidth": header_min_width(header)}
            if fit == "content":
                definition["width"] = 40 + 8 * max(len(header), 6)
            words = value_words(self.language, name)
            if dtype == "bool":
                definition["cellDataType"] = "boolean"
            elif dtype in ("float", "int"):
                definition["type"] = "numericColumn"
                definition[":valueFormatter"] = number_formatter(locale, digits)
            elif words is not None:
                definition[":valueFormatter"] = words_formatter(words)  # the row keeps the library's value
            definitions.append(definition)
        default = {"minWidth": 70} if fit == "content" else {"flex": 1, "minWidth": 80}
        # A long header takes a second line instead of ending in dots.
        default.update({"wrapHeaderText": True, "autoHeaderHeight": True})
        return {"defaultColDef": default, "columnDefs": definitions, "rowData": rows,
                "localeText": {"noRowsToShow": self.t("no_rows")}}

    def _assessment_panel(self, fault: str) -> None:
        """The result held to the project's criteria: percent of each limit."""
        try:
            assessment = self.session.assessment(fault)
        except ProjectError:
            return
        with ui.expansion(self.t("assessment"), icon="rule", value=False).classes(
                "w-full bg-white rounded").mark("assessment"):
            for note in assessment.notes:
                ui.label(note).classes("text-xs text-gray-500")
            for table, marker in ((assessment.buses, "grid-assessment_buses"),
                                  (assessment.branches, "grid-assessment_branches")):
                ui.aggrid(self._result_grid(table.columns, table.rows, digits=4), theme="quartz").classes(
                    "h-56").mark(marker)

    def _diagnostics_panel(self, diagnostics: List[Any], title: str, marker: str = "diagnostics") -> None:
        """Diagnostics with severity, code, element links and message."""
        count = len(diagnostics)
        with ui.expansion(f"{title} ({count})", icon="notes", value=count > 0).classes(
                "w-full bg-white rounded").mark(marker):
            ui.label(self.t("diagnostics_hint")).classes("text-xs text-gray-500")
            if not count:
                ui.label(self.t("no_diagnostics")).classes("text-sm text-gray-600")
            for record in diagnostics:
                icon = {"error": "error", "warning": "warning_amber"}.get(record.severity, "info")
                with ui.row().classes("w-full items-start gap-2 no-wrap py-1 border-t"):
                    ui.icon(icon).classes("text-amber-700 mt-1")
                    with ui.column().classes("gap-0 grow"):
                        with ui.row().classes("items-center gap-2"):
                            ui.badge(record.code).props("outline color=grey-8")
                            ui.label(self.t(f"severity_{record.severity}")).classes("text-xs text-gray-600")
                            for element in record.elements[:MAX_ELEMENT_LINKS]:
                                ui.button(
                                    f"{self._kind_label(element.kind)} {element.name} →",
                                    on_click=lambda _, e=element: self._goto(e.kind, e.name),
                                ).props("flat dense no-caps size=sm").mark(f"goto-{element.kind}-{element.name}")
                            if len(record.elements) > MAX_ELEMENT_LINKS:
                                ui.label(f"+{len(record.elements) - MAX_ELEMENT_LINKS}").classes("text-xs")
                        ui.label(record.message).classes("text-sm text-gray-800 whitespace-normal")

    def _count(self, what: str, n: int) -> str:
        """``n`` errors or warnings, in the singular for one."""
        return self.t(f"count_{what}_one") if n == 1 else self.t(f"count_{what}", n=n)

    def _kind_label(self, kind: str) -> str:
        """An element kind of a diagnostic in the page's language."""
        key = f"kind_{kind}"
        return self.t(key) if key in STRINGS[self.language] else kind

    # -- check ------------------------------------------------------------------

    @ui.refreshable_method
    def check_view(self) -> None:
        """The pre-flight check of the current network."""
        report = self.session.check()
        ui.label(self.t("check_title")).classes("text-base font-medium")
        if report.ok:
            ui.label(self.t("check_ok")).classes("text-green-800").mark("check-ok")
        else:
            ui.label(self.t("check_errors")).classes("text-red-800 font-medium").mark("check-errors")
        ui.label(self.t("check_counts", errors=self._count("errors", report.n_errors),
                        warnings=self._count("warnings", report.n_warnings))).classes("text-sm text-gray-600")
        self._diagnostics_panel(report.diagnostics, title=self.t("tab_check"))
        if self.session.import_diagnostics:
            self._diagnostics_panel(self.session.import_diagnostics, title=self.t("import_diagnostics"),
                                    marker="import-diagnostics")

    # -- files and language -----------------------------------------------------

    def _ask_before_replacing(self, action: Callable[[], Any]) -> None:
        """
        Run an action that replaces the project -- after a question, if there are unsaved changes.

        Parameters
        ----------
        action : callable
            Opens a template, the file manager or an import dialog. It runs
            at once for a project without unsaved changes; else the page
            offers to cancel, to discard the changes, or to save them first.
        """
        if self.session is None or not self.session.summary().dirty:
            action()
            return
        with self.dialog_host, ui.dialog() as dialog, ui.card().classes("w-[30rem]").mark("discard-dialog"):
            ui.label(self.t("discard_title")).classes("text-base font-medium")
            ui.label(self.t("discard_text", name=self.session.summary().name)).classes("text-sm text-gray-700")

            def discard() -> None:
                dialog.close()
                action()

            async def save_first() -> None:
                if self.session.location is None:
                    dialog.close()
                    self._open_save_dialog()  # a place is needed first; the action is asked for again after it
                    return
                # The dialog stays until the file is written: the handler runs in its slot.
                saved = await self._do_save(None)
                dialog.close()
                if saved:
                    action()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(self.t("cancel_dialog"), on_click=dialog.close).props("flat no-caps").mark("discard-cancel")
                ui.button(self.t("discard"), on_click=discard).props("flat no-caps color=negative").mark(
                    "discard-confirm")
                ui.button(self.t("save_and_continue"), on_click=save_first).props("no-caps").mark("discard-save")
        dialog.on_value_change(lambda e: None if e.value else dialog.delete())
        dialog.open()

    def _open_template(self, name: str) -> None:
        """Start a new, unsaved project from a template."""
        self._replace_session(self._session_from_template(name))

    async def _open_file(self) -> None:
        """Open the project file named in the start page's field."""
        await self._open_path(self.open_input.value)

    def _open_open_dialog(self) -> None:
        """The file manager: pick a project file to open."""
        location = self.session.location if self.session is not None else None
        with self.dialog_host:
            FileDialog(self.t, "open", start_directory(location, self.last_directory), self._open_path).open()

    async def _open_path(self, path: Optional[str]) -> bool:
        """Open a project file (``~`` and variables are expanded by the session)."""
        path = (path or "").strip()
        try:
            session = await run.io_bound(self._session_from_file, path)
        except ProjectError as exc:
            ui.notify(f"{self.t('open_failed')}: {exc}", type="negative", multi_line=True)
            return False
        self.last_directory = Path(path).expanduser().parent
        self._replace_session(session)
        return True

    def _open_save_dialog(self) -> None:
        """The file manager: a folder and a name to save under."""
        location = self.session.location
        name = Path(location).name if location else f"{self.session.summary().name}.json"
        with self.dialog_host:
            FileDialog(self.t, "save", start_directory(location, self.last_directory), self._do_save,
                       name=name).open()

    async def _save(self) -> None:
        """Save to the project's location, or ask for one."""
        if self.session.location is None:
            self._open_save_dialog()
            return
        await self._do_save(None)

    async def _do_save(self, path: Optional[str]) -> bool:
        """Save (to ``path`` if given) and report the location."""
        target = path.strip() if isinstance(path, str) and path.strip() else None
        try:
            location = await run.io_bound(self.session.save, target)
        except ProjectError as exc:
            ui.notify(f"{self.t('save_failed')}: {exc}", type="negative", multi_line=True)
            return False
        if target is not None:
            self.last_directory = Path(target).expanduser().parent
        ui.notify(f"{self.t('saved')}: {location}", type="positive")
        self._refresh_toolbar()
        return True

    def _set_language(self, language: str) -> None:
        """Switch the language without losing the session."""
        if language == self.language:
            return
        self.language = language
        self.root.refresh()

