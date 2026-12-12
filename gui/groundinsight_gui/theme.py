# groundinsight_gui/theme.py
"""
Light and dark appearance, and the side columns of the plan.

The page is written in light colours. In the dark appearance the rules of
:data:`DARK_CSS` replace them in one place, so a widget never asks which
appearance is on. NiceGUI switches its own widgets and the tables; the charts
are switched by :data:`PAGE_JS`, because ECharts draws on a bitmap that CSS
does not reach.

The same script folds the side columns of the plan (tools, properties) in a
narrow window, where the two would leave the plan a strip of 100 to 200
pixels. That depends on the window alone, so the server is not asked.
"""

from typing import Any, Dict, Optional

from nicegui import ui

from .formatting import DASH

__all__ = ["DARK_CSS", "NARROW_WINDOW_PX", "PAGE_JS", "SIDE_CSS", "THEMES", "chart", "chart_options", "side_toggle"]

#: The appearances: the choice and the value of ``ui.dark_mode`` (``None``
#: follows the system).
THEMES: Dict[str, Optional[bool]] = {"auto": None, "light": False, "dark": True}

#: Icon of each appearance on its button in the toolbar.
THEME_ICONS = {"auto": "brightness_auto", "light": "light_mode", "dark": "dark_mode"}

#: Below this window width the side columns of the plan start folded.
NARROW_WINDOW_PX = 1024

#: Colours of the dark appearance: for the classes the page uses.
DARK_CSS = """
.body--dark { --q-primary: #6aa9f0 !important; background: #14171a; color: #e3e8ee; }
/* NiceGUI writes the utility classes as "!important" in a cascade layer. Among important rules the
   first layer wins, so only a rule in a layer before theirs replaces them. */
@layer base {
.body--dark .q-btn.bg-primary, .body--dark .bg-primary.text-white { color: #10151b !important; }
.body--dark .bg-white { background: #1e2227 !important; }
.body--dark .bg-amber-50 { background: #3a2c12 !important; }
.body--dark .bg-amber-100 { background: #4a3410 !important; }
.body--dark .text-gray-500 { color: #9aa3ad !important; }
.body--dark .text-gray-600 { color: #aab3bd !important; }
.body--dark .text-gray-700 { color: #c3cad2 !important; }
.body--dark .text-gray-800, .body--dark .text-gray-900 { color: #e8edf2 !important; }
.body--dark .text-grey-8 { color: #b8c0c9 !important; }
.body--dark .text-amber-600, .body--dark .text-amber-700, .body--dark .text-amber-800,
.body--dark .text-amber-900 { color: #f2b84b !important; }
.body--dark .text-green-800 { color: #7bd6a0 !important; }
.body--dark .text-red-800, .body--dark .text-negative { color: #ff9088 !important; }
.body--dark .border, .body--dark .border-t { border-color: #3a414a !important; }
}
"""

SIDE_CSS = """
.gi-side-toggle { flex: none; width: 14px; padding: 0; border: none; border-radius: 4px; cursor: pointer;
                  display: flex; align-items: center; justify-content: center; background: transparent;
                  color: #6b7480; }
.gi-side-toggle:hover, .gi-side-toggle:focus-visible { background: rgba(107, 116, 128, 0.18); }
.gi-side-toggle .q-icon { font-size: 16px; }
.gi-side-toggle[aria-expanded="false"] .q-icon { transform: rotate(180deg); }
body.gi-no-tools .gi-side-tools, body.gi-no-properties .gi-side-properties { display: none; }
.body--dark .gi-side-toggle { color: #9aa3ad; }
"""

PAGE_JS = """
<script>
(() => {
  const SIDES = ["tools", "properties"];
  const narrow = () => window.innerWidth < NARROW_WINDOW_PX;
  // What the user chose for a side column; forgotten when the window gets wide or narrow.
  let chosen = {};
  let wasNarrow = narrow();
  const open = (side) => chosen[side] ?? !narrow();
  function sides() {
    if (narrow() !== wasNarrow) {
      wasNarrow = narrow();
      chosen = {};
    }
    for (const side of SIDES) {
      document.body.classList.toggle("gi-no-" + side, !open(side));
      for (const button of document.querySelectorAll(`.gi-side-toggle[data-side="${side}"]`)) {
        button.setAttribute("aria-expanded", String(open(side)));
      }
    }
  }
  window.giToggleSide = (side) => {
    chosen[side] = !open(side);
    sides();
  };
  function charts() {
    const theme = document.body.classList.contains("body--dark") ? "dark" : "default";
    for (const element of document.getElementsByClassName("nicegui-echart")) {
      const chart = getElement(element)?.chart;
      if (!chart) {
        setTimeout(schedule, 50);  // still being created
      } else if ((chart.giTheme ?? "default") !== theme) {
        chart.giTheme = theme;
        chart.setTheme(theme);
      }
    }
  }
  let waiting = false;
  function schedule() {
    if (waiting) return;
    waiting = true;
    requestAnimationFrame(() => {
      waiting = false;
      sides();
      charts();
    });
  }
  window.addEventListener("resize", schedule);
  window.addEventListener("DOMContentLoaded", () => {
    // A chart is made anew when its tab is shown; the plan rebuilds its columns on a change of language.
    new MutationObserver(schedule).observe(document.body,
      { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
    schedule();
  });
})();
</script>
""".replace("NARROW_WINDOW_PX", str(NARROW_WINDOW_PX))


def _number(language: str, digits: int) -> str:
    """A JavaScript function that writes a number of a chart as the tables do: no thousands separator."""
    locale = "de-DE" if language == "de" else "en-US"
    return (f'v => typeof v === "number" && isFinite(v) ? v.toLocaleString("{locale}", '
            f'{{ useGrouping: false, maximumSignificantDigits: {digits} }}) : "{DASH}"')


def _axis(axis: Dict[str, Any], language: str) -> Dict[str, Any]:
    """An axis; the labels of a value axis as numbers of the language."""
    if axis.get("type") != "value":
        return axis
    return {**axis, "axisLabel": {":formatter": _number(language, 10), **axis.get("axisLabel", {})}}


def chart_options(options: Dict[str, Any], language: str) -> Dict[str, Any]:
    """
    The options of a chart with the ground and the numbers of the page.

    Parameters
    ----------
    options : dict
        ECharts options.
    language : {"de", "en"}
        Language of the page.

    Returns
    -------
    dict
        The options on the background of the page. Value axes and tooltips
        write ``1000`` and ``0,5``; ECharts itself writes ``1,000``, which is
        one to a German reader.

    Examples
    --------
    >>> options = chart_options({"yAxis": {"type": "value"}, "xAxis": {"type": "category"}}, "de")
    >>> options["backgroundColor"], "de-DE" in options["yAxis"]["axisLabel"][":formatter"], options["xAxis"]
    ('transparent', True, {'type': 'category'})
    """
    out = {"backgroundColor": "transparent", **options}
    for name in ("xAxis", "yAxis"):
        axes = out.get(name)
        if isinstance(axes, list):
            out[name] = [_axis(axis, language) for axis in axes]
        elif axes is not None:
            out[name] = _axis(axes, language)
    if "tooltip" in out:
        out["tooltip"] = {":valueFormatter": _number(language, 4), **out["tooltip"]}
    return out


def chart(options: Dict[str, Any], language: str) -> ui.echart:
    """
    A chart that follows the appearance and the language of the page.

    Parameters
    ----------
    options : dict
        ECharts options.
    language : {"de", "en"}
        Language of the page.

    Returns
    -------
    ui.echart
        The chart.
    """
    return ui.echart(chart_options(options, language))


def side_toggle(side: str, name: str) -> ui.element:
    """
    The narrow button beside a side column that folds and unfolds it.

    Parameters
    ----------
    side : {"tools", "properties"}
        The column; its element carries the class ``gi-side-<side>``.
    name : str
        Accessible name and tooltip.

    Returns
    -------
    ui.element
        The button.
    """
    button = ui.element("button").classes("gi-side-toggle").props(
        f'type=button data-side={side} title="{name}" aria-label="{name}" aria-expanded=true')
    with button:
        ui.icon("chevron_left" if side == "tools" else "chevron_right")
    button.on("click", js_handler=f'() => giToggleSide("{side}")')
    return button.mark(f"side-{side}")
