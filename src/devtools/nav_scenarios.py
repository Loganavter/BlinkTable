"""Host navigation scenarios for BlinkTable over toolkit devtools.

``sli_ui_toolkit.devtools`` owns the measurement half (``NavProbe``,
``NavScenario``, ``NavMonkey``, ``LayoutMap``). This module declares the host
scenarios (surface, click origin, exact target/row order, ring and pane
invariants) against real widgets offscreen and replays them live.

Live sweep recipe (private display, control channel on; English locale, clean
recent shelf)::

    from devtools.scenario_cost import ControlClient, discover_socket
    client = ControlClient(discover_socket(), timeout=30)
    result = run_live_sweep(client.call)   # call(method, params) -> dict
    assert result["ok"], result["checks"]

It dismisses first-run onboarding (Get Started), opens Image Compare, walks
the magnifier settings rows and interpolation options via keyboard Enter, then
clicks Session Picker title/subtitle/blank. In the full shell Right from there
may land on the nearest declared control above the create-card row (e.g. the
tab strip's Open Session Picker), so Right requires a declared nav-owned
ringed control; Down must land a session-picker create card.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

INTERPOLATION_OPTIONS = ("Nearest Neighbor", "Bilinear", "Bicubic", "Lanczos", "EWA Lanczos")
IMAGE_COMPARE_REGION = "image-compare"
MAGNIFIER_SETTINGS_REGION = "magnifier-settings"
SESSION_PICKER_REGION = "session-picker"
SURFACE_ROWS_REGION = "surface-rows"
SAVE_RESULT_LABEL = "Save Result"

@dataclass
class ScenarioCheck:
    name: str
    ok: bool
    detail: str = ""
    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": bool(self.ok), "detail": self.detail}

@dataclass
class ScenarioOutcome:
    name: str
    checks: list[ScenarioCheck] = field(default_factory=list)
    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append(ScenarioCheck(name, bool(ok), detail))
        return bool(ok)
    @property
    def ok(self) -> bool:
        return bool(self.checks) and all(check.ok for check in self.checks)
    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": self.ok,
                "checks": [check.as_dict() for check in self.checks]}

def _label(widget: Any) -> str:
    if widget is None:
        return "<none>"
    try:
        name = widget.objectName()
        return f"{type(widget).__name__}#{name}" if name else type(widget).__name__
    except RuntimeError:
        return "<dead>"

def _ring_on(widget: Any) -> bool:
    try:
        return getattr(widget, "_keyboard_focus", False) is True
    except RuntimeError:
        return False

def _probe(app: Any, window: Any, Qt: Any, QTest: Any):
    from sli_ui_toolkit.devtools.nav_probe import NavProbe
    probe = NavProbe(app, window, Qt, QTest)
    probe.quiesce()
    return probe

def _landing_ok(out: ScenarioOutcome, prefix: str, probe: Any, widget: Any,
                expected: Any, record: dict, *, region: str) -> None:
    from core.nav_surfaces import widget_owner_node, widget_region_id
    from sli_ui_toolkit.ui.managers.nav_rows import is_scroll_pane
    checks = (
        ("target", widget is expected, f"expected {_label(expected)}, got {_label(widget)}"),
        ("region", widget_region_id(widget) == region,
         f"region {widget_region_id(widget)!r} != {region!r}"),
        ("owned", widget_owner_node(widget) is not None, "landing must be owned"),
        ("outcome", record.get("outcome") == "moved-visible",
         f"outcome={record.get('outcome')!r}"),
        ("violations", not record.get("violations"), f"violations={record.get('violations')}"),
        ("ring", _ring_on(widget),
         f"_keyboard_focus={getattr(widget, '_keyboard_focus', None)!r}"),
        ("not-pane", not is_scroll_pane(widget) and not probe.is_pane_focus(widget),
         f"widget={_label(widget)} must not be a scroll pane"),
    )
    for suffix, ok, detail in checks:
        out.add(f"{prefix}/{suffix}", ok, detail)

def _click_canvas(app: Any, canvas: Any, local: Any, Qt: Any, QTest: Any) -> tuple[bool, bool]:
    from sli_ui_toolkit.managers import NavigationManager
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, local)
    app.processEvents()
    manager = NavigationManager.get_instance()
    return manager.click_origin() is not None, bool(getattr(manager._realign, "realign_pending", False))

def run_image_compare_canvas_scenario(app: Any, page: Any, ui: Any, Qt: Any, QTest: Any, *, window: Any = None) -> ScenarioOutcome:
    """Blank-canvas click then Down/Up/Left/Right against the real IC page."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication
    from sli_ui_toolkit.devtools.nav_monkey import NavMonkey, NavScenario
    from sli_ui_toolkit.ui.managers.nav_rows import is_scroll_pane
    out = ScenarioOutcome("image-compare-canvas")
    win = window if window is not None else page
    probe = _probe(app, win, Qt, QTest)
    canvas = ui.image_label
    cases = (
        ("down-top", "Down", QPoint(500, 30), ui.btn_save),
        ("down-lower", "Down", QPoint(500, 400), ui.btn_save),
        ("up", "Up", QPoint(500, 30), ui.combo_image1),
        ("left", "Left", QPoint(500, 30), ui.btn_magnifier_color_settings),
        ("right", "Right", QPoint(500, 30), ui.btn_video_editor),
    )
    click_x = canvas.mapTo(win, QPoint(500, 30)).x()
    for name, key, local, expected in cases:
        origin_ok, pending_ok = _click_canvas(app, canvas, local, Qt, QTest)
        before = QApplication.focusWidget()
        scenario = NavScenario(probe, geometry_checks=False)
        record = scenario.key(key)
        focused = QApplication.focusWidget()
        out.add(f"{name}/click-origin", origin_ok and pending_ok,
                f"origin={origin_ok} realign_pending={pending_ok}")
        out.add(f"{name}/focus-changed", focused is not before and focused is not None,
                f"before={_label(before)} after={_label(focused)}")
        _landing_ok(out, name, probe, focused, expected, record, region=IMAGE_COMPARE_REGION)
        out.add(f"{name}/report-ok", scenario.report().ok,
                f"findings={scenario.report().findings}")
        if key in ("Left", "Right"):
            center = focused.mapTo(win, focused.rect().center()) if focused is not None else QPoint()
            ok = center.x() < click_x if key == "Left" else center.x() > click_x
            out.add(f"{name}/spatial", ok, f"target_x={center.x()} click_x={click_x}")
        elif key == "Up":
            center_y = focused.mapTo(win, focused.rect().center()).y() if focused is not None else 0
            canvas_top = canvas.mapTo(win, QPoint(0, 0)).y()
            out.add(f"{name}/spatial", center_y < canvas_top,
                    f"target_y={center_y} canvas_top={canvas_top}")
    targets = NavMonkey(probe, root=win).discover_targets()
    out.add("discovery.no-pane", all(not is_scroll_pane(t) for t in targets),
            f"{len(targets)} targets, no scroll-pane targets")
    return out

def run_session_picker_scenario(app: Any, picker: Any, Qt: Any, QTest: Any) -> ScenarioOutcome:
    """Title/subtitle/blank click then Down/Right -> ringed session-picker card."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication
    from core.control.nav_state import owner_of
    from core.nav_surfaces import widget_region_id
    from sli_ui_toolkit.devtools.nav_monkey import NavMonkey, NavScenario
    from sli_ui_toolkit.managers import NavigationManager
    from sli_ui_toolkit.ui.managers.nav_rows import is_scroll_pane
    out = ScenarioOutcome("session-picker")
    win = picker.window() or picker
    probe = _probe(app, win, Qt, QTest)
    cards = [card for _kind, card in picker._card_entries() if card.isVisible()]
    out.add("cards-present", bool(cards), f"create cards={len(cards)}")
    manager = NavigationManager.get_instance()
    page_label = _label(picker)
    title, subtitle = picker._title_label, picker._subtitle_label
    cases = (
        ("title", title, QPoint(10, title.height() // 2)),
        ("subtitle", subtitle, QPoint(10, subtitle.height() // 2)),
        ("blank", picker._page_content, QPoint(22, 602)),
    )
    for name, target, pos in cases:
        for key in ("Down", "Right"):
            prefix = f"{name}/{key.lower()}"
            scenario = NavScenario(probe, allowed_jumps=[{"from": page_label}])
            click = scenario.click(target, pos=pos)
            origin = manager.click_origin()
            before = QApplication.focusWidget()
            record = scenario.key(key)
            focused = QApplication.focusWidget()
            out.add(f"{prefix}/click",
                    click.get("outcome") not in ("click-missing", "click-occluded", "dead"),
                    f"click outcome={click.get('outcome')!r}")
            out.add(f"{prefix}/click-origin", origin is not None and origin[1] is target,
                    f"origin widget={_label(origin[1]) if origin else None}")
            out.add(f"{prefix}/focus-changed", focused is not before and focused is not None,
                    f"before={_label(before)} after={_label(focused)}")
            out.add(f"{prefix}/target", focused in cards,
                    f"expected a create-card Button, got {_label(focused)}")
            out.add(f"{prefix}/region",
                    widget_region_id(focused) == SESSION_PICKER_REGION and
                    owner_of(manager, focused) == SESSION_PICKER_REGION,
                    f"region={widget_region_id(focused)!r} owner={owner_of(manager, focused)!r}")
            out.add(f"{prefix}/outcome", record.get("outcome") == "moved-visible",
                    f"outcome={record.get('outcome')!r}")
            out.add(f"{prefix}/violations", not record.get("violations"),
                    f"violations={record.get('violations')}")
            out.add(f"{prefix}/ring", _ring_on(focused),
                    f"_keyboard_focus={getattr(focused, '_keyboard_focus', None)!r}")
            out.add(f"{prefix}/not-pane",
                    not is_scroll_pane(focused) and not probe.is_pane_focus(focused),
                    "landing must not be a scroll pane")
            out.add(f"{prefix}/report-ok", scenario.report().ok,
                    f"findings={scenario.report().findings}")
    targets = NavMonkey(probe, root=win).discover_targets()
    out.add("discovery.no-pane", all(not is_scroll_pane(t) for t in targets),
            f"{len(targets)} targets, no scroll-pane targets")
    return out

def run_magnifier_scenario(app: Any, host: Any, interp_controller: Any, Qt: Any, QTest: Any, *, group_button: Any = None) -> ScenarioOutcome:
    """Walk the magnifier settings rows then the interpolation options in order."""
    from PySide6.QtWidgets import QApplication
    from core.nav_surfaces import widget_region_id
    from sli_ui_toolkit.devtools.nav_monkey import NavMonkey, NavScenario
    from sli_ui_toolkit.ui.managers.nav_rows import accepts_navigation_focus, is_scroll_pane
    out = ScenarioOutcome("magnifier-settings")
    win = host.window() or host
    btn = group_button if group_button is not None else host.btn_guides
    btn.clearFocus()
    QTest.keyClick(btn, Qt.Key.Key_F1)
    btn.setFocus(Qt.FocusReason.OtherFocusReason)
    for _ in range(5):
        app.processEvents()
    flyout = host.magnifier_settings_flyout
    if not flyout.isVisible():
        flyout.show_for_group(host.magnifier_group_container)
        for _ in range(5):
            app.processEvents()
    out.add("settings/visible", flyout.isVisible(), f"flyout visible={flyout.isVisible()}")
    probe = _probe(app, win, Qt, QTest)
    scenario = NavScenario(probe)
    expected_rows = (host.slider_size, host.slider_capture, host.slider_speed,
                     host.combo_interpolation)
    for index, expected in enumerate(expected_rows):
        record = scenario.key("Down")
        focused = QApplication.focusWidget()
        _landing_ok(out, f"settings/down-{index}", probe, focused, expected, record,
                    region=MAGNIFIER_SETTINGS_REGION)
        out.add(f"settings/down-{index}/row", focused is expected,
                f"row {_label(focused)} != {_label(expected)}")
    out.add("settings/report-ok", scenario.report().ok,
            f"findings={scenario.report().findings}")
    targets = NavMonkey(probe, root=win).discover_targets()
    out.add("settings/discovery-no-pane", all(not is_scroll_pane(t) for t in targets),
            f"{len(targets)} targets, no scroll-pane targets")
    interp_controller.show()
    for _ in range(20):
        app.processEvents()
    options_flyout = host._interp_flyout
    visible = options_flyout is not None and options_flyout.isVisible()
    out.add("interpolation.visible", visible, f"options flyout visible={visible}")
    if not visible:
        return out
    rows = options_flyout.rows()
    out.add("interpolation.options",
            tuple(row.text for row in rows) == INTERPOLATION_OPTIONS,
            f"labels={tuple(row.text for row in rows)}")
    scroll = getattr(options_flyout, "_scroll_area", None)
    if scroll is not None:
        discover2 = NavMonkey(probe, root=win).discover_targets()
        out.add("interpolation.pane-excluded",
                not accepts_navigation_focus(scroll) and is_scroll_pane(scroll) and
                scroll not in discover2,
                f"pane={_label(scroll)} policy={scroll.focusPolicy().name}")
    start = QApplication.focusWidget()
    out.add("interpolation.first-row-focus", start in rows, f"focus={_label(start)}")
    if start in rows:
        out.add("interpolation.first-row-ring", _ring_on(start),
                f"_keyboard_focus={getattr(start, '_keyboard_focus', None)!r}")
    probe2 = _probe(app, win, Qt, QTest)
    scenario2 = NavScenario(probe2, allowed_jumps=[{"from": _label(options_flyout)}])
    start_index = list(rows).index(start) if start in rows else 0
    observed: list[Any] = []
    for i in range(start_index, len(rows)):
        if i == start_index:
            focused = QApplication.focusWidget()
            record = {"outcome": "moved-visible", "violations": []}
        else:
            record = scenario2.key("Down")
            focused = QApplication.focusWidget()
        observed.append(getattr(focused, "text", None))
        landed = f"interpolation.row-{i}"
        out.add(f"{landed}/target", focused is rows[i],
                f"expected {rows[i].text!r}, got {getattr(focused, 'text', None)!r}")
        out.add(f"{landed}/region", widget_region_id(focused) == SURFACE_ROWS_REGION,
                f"region={widget_region_id(focused)!r}")
        out.add(f"{landed}/ring", _ring_on(focused),
                f"_keyboard_focus={getattr(focused, '_keyboard_focus', None)!r}")
        out.add(f"{landed}/not-pane",
                not is_scroll_pane(focused) and not probe2.is_pane_focus(focused),
                f"widget={_label(focused)}")
        out.add(f"{landed}/outcome", record.get("outcome") == "moved-visible" and
                not record.get("violations"),
                f"outcome={record.get('outcome')!r} violations={record.get('violations')}")
    out.add("interpolation.order", tuple(observed) == INTERPOLATION_OPTIONS,
            f"observed={tuple(observed)}")
    out.add("interpolation.report-ok", scenario2.report().ok,
            f"findings={scenario2.report().findings}")
    walk = probe2.walk(options_flyout, probe2.entry_of(options_flyout), budget=100)
    out.add("interpolation.walk-ok",
            walk.ok and walk.total == len(rows) and walk.reached == len(rows), walk.summary())
    out.add("interpolation.walk-no-pane",
            walk.invariants.get("no-pane-focus") is True and "pane-focus" not in walk.outcomes,
            f"outcomes={walk.outcomes}")
    return out

def _layout_nodes(node: dict[str, Any], ox: int = 0, oy: int = 0, top: bool = True):
    geo = (node.get("geometry") or [0, 0, 0, 0])[:4]
    x, y, w, h = (int(value) for value in geo)
    gx, gy = (x, y) if top else (ox + x, oy + y)
    yield node, (gx, gy, w, h)
    for child in node.get("children") or []:
        yield from _layout_nodes(child, gx, gy, False)

def _descendants(node: dict[str, Any], rect: tuple[int, int, int, int]):
    for child in node.get("children") or []:
        x, y, w, h = (int(value) for value in (child.get("geometry") or [0, 0, 0, 0])[:4])
        gr = (rect[0] + x, rect[1] + y, w, h)
        yield child, gr
        yield from _descendants(child, gr)

def _center(rect: Any) -> tuple[int, int]:
    return rect[0] + rect[2] // 2, rect[1] + rect[3] // 2

def _focus_after(call: Any, keys: str) -> tuple[dict[str, Any], dict[str, Any]]:
    result = call("nav_key", {"keys": keys})
    step = (result.get("steps") or [{}])[-1]
    return step.get("focus_after") or {}, step

def _dismiss_onboarding(call: Any, attempts: int = 20) -> bool:
    time.sleep(0.1)
    for _ in range(attempts):
        elements = call("ui_elements", {}).get("elements") or []
        start = next((row for row in elements
                      if "get started" in str(row.get("label") or "").strip().lower()), None)
        if start is None:
            return True
        call("ui_click", {"id": start["id"]})
        time.sleep(0.15)
    return False

def _live_image_compare(call: Any, out: ScenarioOutcome) -> None:
    call("open_tab", {"tab": "image_compare"})
    elements = call("ui_elements", {"scope": "image_compare"}).get("elements") or []
    canvas = next((row for row in elements if row.get("role") == "canvas"), None)
    if not out.add("live/image-compare/canvas", canvas is not None, f"elements={len(elements)}"):
        return
    rect = canvas.get("screen_rect") or canvas.get("rect") or [0, 0, 0, 0]
    cx = rect[0] + rect[2] // 2
    click_id = f"point:{cx},{rect[1] + max(20, min(40, int(rect[3]) // 4))}"
    for key in ("Down", "Up", "Left", "Right"):
        call("ui_click", {"id": click_id})
        after, step = _focus_after(call, key)
        box = after.get("screen_rect") or [0, 0, 0, 0]
        tx, ty = _center(box)
        ok = (bool(after) and after.get("widget") != "QScrollArea" and
              after.get("owned_by_section") == IMAGE_COMPARE_REGION and
              after.get("keyboard_ring") is True and
              after.get("element_id") != (step.get("focus_before") or {}).get("element_id"))
        if key == "Down":
            ok = ok and after.get("label") == SAVE_RESULT_LABEL
        elif key == "Up":
            ok = ok and ty < rect[1]
        elif key == "Left":
            ok = ok and tx < cx
        else:
            ok = ok and tx > cx
        out.add(f"live/image-compare/{key.lower()}", ok,
                f"click={click_id} focus={after.get('label') or after.get('object_name')} "
                f"widget={after.get('widget')} owner={after.get('owned_by_section')} "
                f"ring={after.get('keyboard_ring')}")

def _live_magnifier(call: Any, out: ScenarioOutcome) -> None:
    call("open_tab", {"tab": "image_compare"})
    elements = call("ui_elements", {"scope": "image_compare"}).get("elements") or []
    mag = next((row for row in elements
                if row.get("action_id") == "image_compare.magnifier.enabled" or
                row.get("label") == "Toggle Magnifier"), None)
    if not out.add("live/magnifier/button", mag is not None, f"elements={len(elements)}"):
        return
    call("ui_focus", {"id": mag["id"]})
    expected = ("Slider", "Slider", "Slider", "ScrollableComboBox")
    after: dict[str, Any] = {}
    for i in range(4):
        after, _step = _focus_after(call, "Down")
        widget = str(after.get("widget"))
        class_ok = ("Slider" in widget) if expected[i] == "Slider" else widget == expected[i]
        ok = (class_ok and after.get("owned_by_section") == MAGNIFIER_SETTINGS_REGION and
              after.get("keyboard_ring") is True and widget != "QScrollArea")
        out.add(f"live/magnifier/down-{i}", ok,
                f"widget={widget} owner={after.get('owned_by_section')} "
                f"ring={after.get('keyboard_ring')}")
    out.add("live/magnifier/combo",
            after.get("widget") == "ScrollableComboBox" and
            after.get("label") == INTERPOLATION_OPTIONS[0] and
            after.get("owned_by_section") == MAGNIFIER_SETTINGS_REGION and
            after.get("keyboard_ring") is True,
            f"widget={after.get('widget')} label={after.get('label')} "
            f"owner={after.get('owned_by_section')} ring={after.get('keyboard_ring')}")
    call("nav_key", {"keys": "Enter"})
    time.sleep(0.1)
    state_focus = (call("ui_nav_state", {}) or {}).get("focus") or {}
    observed: list[str] = []
    landings: list[dict[str, Any]] = []
    if state_focus.get("label") in INTERPOLATION_OPTIONS:
        observed.append(state_focus["label"]); landings.append(state_focus)
    while len(observed) < len(INTERPOLATION_OPTIONS):
        after, _step = _focus_after(call, "Down")
        if after.get("label") not in INTERPOLATION_OPTIONS:
            break
        observed.append(after["label"])
        landings.append(after)
    out.add("live/magnifier/options", tuple(observed) == INTERPOLATION_OPTIONS, f"options={observed}")
    for index, landing in enumerate(landings):
        label = landing.get("label")
        out.add(f"live/magnifier/option-{index}",
                index < len(INTERPOLATION_OPTIONS) and
                label == INTERPOLATION_OPTIONS[index] and
                landing.get("keyboard_ring") is True and
                landing.get("widget") != "QScrollArea" and
                landing.get("owned_by_section") == SURFACE_ROWS_REGION,
                f"label={label} widget={landing.get('widget')} "
                f"owner={landing.get('owned_by_section')} ring={landing.get('keyboard_ring')}")
    out.add("live/magnifier/option-order", tuple(observed) == INTERPOLATION_OPTIONS, f"observed={observed}")
    for _ in range(2):
        try:
            call("nav_key", {"keys": "Escape"})
        except Exception:
            break

def _live_session_picker(call: Any, out: ScenarioOutcome) -> None:
    call("run_action", {"action_id": "workspace.open_session_picker"})
    dump = call("dump_ui_layout", {})
    path = dump.get("path") if isinstance(dump, dict) else None
    if not out.add("live/session-picker/layout", bool(path and Path(path).is_file()), f"path={path}"):
        return
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    nodes = [item for window in data.get("windows") or [] for item in _layout_nodes(window)]
    picker = next(((node, rect) for node, rect in nodes
                   if node.get("object_name") == "SessionPickerPage" or
                   "SessionPicker" in str(node.get("class"))), None)
    if not out.add("live/session-picker/page", picker is not None, "SessionPickerPage node"):
        return
    pnode, prect = picker
    texts = [(node, rect) for node, rect in _descendants(pnode, prect)
             if node.get("text") and str(node.get("class", "")).endswith("Text")]
    title = next(((node, rect) for node, rect in texts
                  if node.get("text") == "Create a workspace"), texts[0] if texts else None)
    subtitle = next(((node, rect) for node, rect in texts
                     if node.get("text") == "Pick a session type to begin"),
                    texts[1] if len(texts) > 1 else None)
    if not out.add("live/session-picker/texts", bool(title and subtitle),
                   f"text nodes={len(texts)}"):
        return
    blank = (prect[0] + min(24, max(8, prect[2] // 40)),
             prect[1] + prect[3] - min(24, max(12, prect[3] // 32)))
    for name, point in (("title", _center(title[1])), ("subtitle", _center(subtitle[1])),
                        ("blank", blank)):
        for key in ("Down", "Right"):
            call("ui_click", {"id": f"point:{point[0]},{point[1]}"})
            after, step = _focus_after(call, key)
            changed = bool(after) and after.get("element_id") != (
                step.get("focus_before") or {}
            ).get("element_id")
            common = (changed and after.get("keyboard_ring") is True and
                      after.get("widget") != "QScrollArea")
            if key == "Down":
                ok = (common and after.get("widget") == "Button" and
                      after.get("owned_by_section") == SESSION_PICKER_REGION)
                detail = "Down must land a session-picker create card"
            else:
                owned = bool(after.get("owned_by_section") or after.get("owned_by_layer"))
                ok = (common and owned and after.get("widget") != "SessionPickerWidget")
                detail = "Right: full-shell nearest declared control (e.g. tab strip)"
            out.add(f"live/session-picker/{name}/{key.lower()}", ok,
                    f"{detail} focus={after.get('label') or after.get('object_name')} "
                    f"widget={after.get('widget')} owner={after.get('owned_by_section')} "
                    f"layer={after.get('owned_by_layer')} ring={after.get('keyboard_ring')}")

def run_live_sweep(call: Any) -> dict[str, Any]:
    """Run the host nav scenarios over the app control surface."""
    out = ScenarioOutcome("live-sweep")
    try:
        call("open_tab", {"tab": "image_compare"})
        out.add("live/onboarding/dismissed", _dismiss_onboarding(call),
                "first-run onboarding cleared before measuring")
    except Exception as exc:
        out.add("live/onboarding/error", False, f"{type(exc).__name__}: {exc}")
    for name, runner in (("image-compare", _live_image_compare),
                         ("magnifier", _live_magnifier),
                         ("session-picker", _live_session_picker)):
        try:
            runner(call, out)
        except Exception as exc:
            out.add(f"live/{name}/error", False, f"{type(exc).__name__}: {exc}")
    return out.as_dict()
