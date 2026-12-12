# gui/tests/test_dialog_keys.py
"""
Every dialog with the keyboard alone (pass 20, UI-03).

Typing starts in the first field, Enter in a text field applies (or starts a
study), and an entry the library would refuse is reported at its field, in
the page's language, with the reason; nothing is applied then.
"""

import pathlib

import pytest
from nicegui.testing import User

from groundinsight.api import EXAMPLES

from groundinsight_gui.app import AppOptions, build_app

pytestmark = pytest.mark.anyio

JOB_RETRIES = 300


def _stations():
    """The station network of the study tests: touch factors, a curve can be checked."""
    from test_studies import _station_network
    return _station_network()


async def _page(user: User, example: str = "mv_ring"):
    templates = dict(EXAMPLES, stations=_stations)
    pages = build_app(AppOptions(start_example=example, templates=templates))
    await user.open("/")
    return pages[0]


def _element(user: User, marker: str):
    return next(iter(user.find(marker=marker).elements))


async def test_the_criteria_dialog_reports_at_the_field_and_applies_on_enter(user: User):
    page = await _page(user, "stations")
    user.find(marker="tab-network").click()
    user.find(marker="criteria-edit").click()
    await user.should_see(marker="criteria-dialog")
    assert "autofocus" in _element(user, "criteria-u_e_limit_V").props
    _element(user, "criteria-u_e_limit_V").set_value("-5")
    _element(user, "criteria-u_touch_limit").set_value("0,5:220; 0,5:117")
    _element(user, "criteria-t_f_s").set_value("abc")
    user.find(marker="criteria-apply").click()
    assert _element(user, "criteria-u_e_limit_V").error == "Muss größer als 0 sein"
    assert _element(user, "criteria-u_touch_limit").error == "Die Zeiten t der Kurve müssen aufsteigen"
    assert _element(user, "criteria-t_f_s").error == "Keine Zahl: abc"
    assert not user.notify.messages  # said at the fields, not as the DTO's field name
    await user.should_see(marker="criteria-dialog")
    assert page.session.history() == []
    _element(user, "criteria-u_e_limit_V").set_value("400")
    _element(user, "criteria-u_touch_limit").set_value("0,5:220; 1:117")
    _element(user, "criteria-t_f_s").set_value("0,5")
    user.find(marker="criteria-t_f_s").trigger("keydown.enter")
    await user.should_not_see(marker="criteria-dialog")
    criteria = page.session.criteria()
    assert criteria.u_touch_limit == [(0.5, 220.0), (1.0, 117.0)]
    assert (criteria.u_e_limit_V, criteria.t_f_s) == (400.0, 0.5)


async def test_a_study_starts_on_enter_and_a_wrong_curve_is_reported_at_its_field(user: User):
    await _page(user, "stations")
    user.find(marker="calc-touch").click()
    await user.should_see(marker="study-dialog")
    assert "autofocus" in _element(user, "study-fault").props
    _element(user, "study-u_limit").set_value("0,5:220")
    user.find(marker="study-u_limit").trigger("keydown.enter")
    assert _element(user, "study-u_limit").error == "Eine Kurve braucht mindestens zwei Punkte t:U"
    await user.should_see(marker="study-dialog")
    _element(user, "study-u_limit").set_value("0,1:600; 1:100")
    user.find(marker="study-u_limit").trigger("keydown.enter")
    await user.should_see(marker="study-result", retries=JOB_RETRIES)


async def test_the_type_dialog_starts_in_the_name_and_applies_on_enter(user: User):
    page = await _page(user)
    name = page.session.table("branch_types").rows[0]["name"]
    page.types.open_edit("branch", name)
    await user.should_see(marker="type-dialog")
    assert "autofocus" in _element(user, "type-name").props
    _element(user, "type-description").set_value("typed with the keyboard")
    user.find(marker="type-description").trigger("keydown.enter")
    await user.should_not_see(marker="type-dialog")
    row = next(r for r in page.session.table("branch_types").rows if r["name"] == name)
    assert row["description"] == "typed with the keyboard"


async def test_the_frequency_dialog_starts_in_its_field_and_applies_on_enter(user: User):
    page = await _page(user)
    user.find(marker="tab-network").click()
    user.find(marker="frequencies-edit").click()
    await user.should_see(marker="frequency-dialog")
    assert "autofocus" in _element(user, "frequency-input").props
    _element(user, "frequency-input").set_value("50; 150")
    user.find(marker="frequency-input").trigger("keydown.enter")
    await user.should_not_see(marker="frequency-dialog")
    assert page.session.summary().frequencies == [50.0, 150.0]


@pytest.mark.parametrize("duration", ["0,03", "20"])
async def test_a_duration_outside_the_curve_is_refused_at_its_field(user: User, duration):
    """Pass 20, NO-12: refused only after the start, as "Rechnung fehlgeschlagen: ValueError" in English."""
    page = await _page(user, "stations")
    user.find(marker="calc-touch").click()
    await user.should_see(marker="study-dialog")
    _element(user, "study-u_limit").set_value("0,05:716; 10:85")
    _element(user, "study-t_k_s").set_value(duration)
    user.find(marker="study-run").click()
    assert _element(user, "study-t_k_s").error == (
        "Liegt außerhalb der Kurve (0,05 … 10 s); eine Normkurve wird nicht verlängert")
    assert page.handle is None and not user.notify.messages
    await user.should_see(marker="study-dialog")
    # Second way: the library refuses the same duration.
    from groundinsight.analysis.touch import limit_at
    with pytest.raises(ValueError, match="outside the limit curve"):
        limit_at([(0.05, 716.0), (10.0, 85.0)], float(duration.replace(",", ".")))


async def test_a_touch_study_without_a_limit_says_so_at_the_field(user: User):
    await _page(user, "stations")
    user.find(marker="calc-touch").click()
    await user.should_see(marker="study-dialog")
    user.find(marker="study-run").click()
    assert _element(user, "study-u_limit").error == "Bitte einen Grenzwert angeben (aus der Norm zitieren)"
    await user.should_see(marker="study-dialog")


async def test_the_toolbar_wraps_in_a_narrow_window(user: User):
    """Pass 20, UI-05: at half the screen's width the toolbar was cut off (the page scrolled sideways)."""
    await _page(user)
    toolbar = next(e for e in user.find(marker="toolbar").elements)
    assert "no-wrap" not in toolbar.classes and "wrap" in toolbar.classes


@pytest.mark.parametrize(("language", "expected"), [
    ("de", {"zoom_in": "Vergrößern", "zoom_out": "Verkleinern", "fit": "Ganzen Plan zeigen"}),
    ("en", {"zoom_in": "Zoom in", "zoom_out": "Zoom out", "fit": "Show the whole plan"}),
])
async def test_the_zoom_buttons_of_the_plan_are_named(user: User, language, expected):
    """Pass 20, UI-06: the three buttons had no tooltip and no name for a screen reader."""
    build_app(AppOptions(start_example="mv_ring", language=language))
    await user.open("/")
    canvas = _element(user, "canvas")
    assert canvas._props["controls"] == expected
    script = (pathlib.Path(__file__).parents[1] / "groundinsight_gui" / "network_canvas.js").read_text()
    # The component puts each name on its button, as title and as aria-label (seen in the browser
    # in the acceptance test; the browser tests of this suite need Playwright).
    assert '["zoomin", "zoom_in"], ["zoomout", "zoom_out"]' in script
    assert 'setAttribute("aria-label"' in script and ':title="controls.fit" :aria-label="controls.fit"' in script
