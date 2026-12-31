"""Host navigation scenarios over toolkit devtools (offscreen + live sweep).

Live sweep recipe (private display, control channel on; English locale, clean
recent shelf): ``ControlClient(discover_socket(), timeout=30).call`` ->
``run_live_sweep(client.call)``; assert ``result["ok"]``. It clears onboarding,
opens Image Compare, walks magnifier options via Enter, then runs Session Picker
geometry checks from ``dump_ui_layout`` with non-activating checks before any
card-interior click.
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
        return {"name": self.name, "ok": self.ok, "checks": [c.as_dict() for c in self.checks]}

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
    probe = NavProbe(app, window, Qt, QTest); probe.quiesce(); return probe

def _landing_ok(out: ScenarioOutcome, prefix: str, probe: Any, widget: Any, expected: Any, record: dict, *, region: str) -> None:
    from core.nav_surfaces import widget_owner_node, widget_region_id
    from sli_ui_toolkit.ui.managers.nav_rows import is_scroll_pane
    checks = (
        ("target", widget is expected, f"expected {_label(expected)}, got {_label(widget)}"),
        ("region", widget_region_id(widget) == region, f"region {widget_region_id(widget)!r} != {region!r}"),
        ("owned", widget_owner_node(widget) is not None, "landing must be owned"),
        ("outcome", record.get("outcome") == "moved-visible", f"outcome={record.get('outcome')!r}"),
        ("violations", not record.get("violations"), f"violations={record.get('violations')}"),
        ("ring", _ring_on(widget), f"_keyboard_focus={getattr(widget, '_keyboard_focus', None)!r}"),
        ("not-pane", not is_scroll_pane(widget) and not probe.is_pane_focus(widget), f"widget={_label(widget)} must not be a scroll pane"),
    )
    for suffix, ok, detail in checks:
        out.add(f"{prefix}/{suffix}", ok, detail)

def _click_canvas(app: Any, canvas: Any, local: Any, Qt: Any, QTest: Any) -> tuple[bool, bool]:
    from sli_ui_toolkit.managers import NavigationManager
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, local); app.processEvents()
    manager = NavigationManager.get_instance()
    return manager.click_origin() is not None, bool(getattr(manager._realign, "realign_pending", False))

def run_image_compare_canvas_scenario(app: Any, page: Any, ui: Any, Qt: Any, QTest: Any, *, window: Any = None) -> ScenarioOutcome:
    """Blank-canvas click then Down/Up/Left/Right against the real IC page."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication
    from sli_ui_toolkit.devtools.nav_monkey import NavMonkey, NavScenario
    from sli_ui_toolkit.ui.managers.nav_rows import is_scroll_pane
    out, win = ScenarioOutcome("image-compare-canvas"), (window if window is not None else page)
    probe, canvas = _probe(app, win, Qt, QTest), ui.image_label
    cases = (
        ("down-top", "Down", QPoint(500, 30), ui.btn_save),
        ("down-lower", "Down", QPoint(500, 400), ui.btn_save),
        ("up", "Up", QPoint(500, 30), ui.btn_record),
    )
    click_x = canvas.mapTo(win, QPoint(500, 30)).x()
    for name, key, local, expected in cases:
        origin_ok, pending_ok = _click_canvas(app, canvas, local, Qt, QTest)
        before, scenario = QApplication.focusWidget(), NavScenario(probe, geometry_checks=False)
        record, focused = scenario.key(key), QApplication.focusWidget()
        out.add(f"{name}/click-origin", origin_ok and pending_ok, f"origin={origin_ok} realign_pending={pending_ok}")
        out.add(f"{name}/focus-changed", focused is not before and focused is not None, f"before={_label(before)} after={_label(focused)}")
        _landing_ok(out, name, probe, focused, expected, record, region=IMAGE_COMPARE_REGION)
        out.add(f"{name}/report-ok", scenario.report().ok, f"findings={scenario.report().findings}")
        if name == "up":
            center_y = focused.mapTo(win, focused.rect().center()).y() if focused is not None else 0
            canvas_top = canvas.mapTo(win, QPoint(0, 0)).y()
            out.add(f"{name}/spatial", center_y < canvas_top, f"target_y={center_y} canvas_top={canvas_top}")
    # Strict directional band: a blank-canvas click above the toolbar's y-band
    # has no Left/Right candidate on its band; the key is consumed with no
    # focus move (never an off-axis toolbar/title-bar jump).
    for name, key in (("left", "Left"), ("right", "Right")):
        origin_ok, pending_ok = _click_canvas(app, canvas, QPoint(500, 30), Qt, QTest)
        before, scenario = QApplication.focusWidget(), NavScenario(probe, geometry_checks=False)
        record, focused = scenario.key(key), QApplication.focusWidget()
        out.add(f"{name}/click-origin", origin_ok and pending_ok, f"origin={origin_ok} realign_pending={pending_ok}")
        out.add(f"{name}/no-move", focused is before, f"before={_label(before)} after={_label(focused)}")
        out.add(
            f"{name}/outcome",
            record.get("outcome") in ("no-move", "moved-visible"),
            f"outcome={record.get('outcome')!r}",
        )
    targets = NavMonkey(probe, root=win).discover_targets()
    out.add("discovery.no-pane", all(not is_scroll_pane(t) for t in targets),
            f"{len(targets)} targets, no scroll-pane targets")
    return out

def _picker_points(picker: Any, cards: list[Any]) -> dict[str, tuple[Any, Any]]:
    from PySide6.QtCore import QPoint
    content, first, second = picker._page_content, cards[0], cards[1]
    c1, c2 = first.mapTo(content, QPoint(0, 0)), second.mapTo(content, QPoint(0, 0))
    title, subtitle = picker._title_label, picker._subtitle_label
    bottom = max(title.mapTo(content, QPoint(0, title.height())).y(),
                 subtitle.mapTo(content, QPoint(0, subtitle.height())).y())
    top = c1.y()
    blank_y = (bottom + top) // 2 if top - bottom >= 2 else max(4, top - 8)
    cx = c1.x() + first.width() // 2
    left_x = max(1, c1.x() - max(6, min(24, c1.x() - 1)))
    container = picker._cards_container
    cc = container.mapTo(content, QPoint(0, 0))
    gap_y = (c1.y() + first.height() + c2.y()) // 2
    return {
        "blank-above": (content, QPoint(cx, blank_y)),
        "gap": (container, QPoint(cx - cc.x(), gap_y - cc.y())),
        "blank-left": (content, QPoint(left_x, c1.y() + first.height() // 2)),
        "card1-upper": (first, QPoint(first.width() // 2, max(2, first.height() // 4))),
        "card1-lower": (first, QPoint(first.width() // 2, min(first.height() - 2, first.height() * 3 // 4))),
    }

def run_session_picker_scenario(app: Any, picker: Any, Qt: Any, QTest: Any) -> ScenarioOutcome:
    """Geometry-derived title/subtitle/blank/card click then Down/Right -> exact card."""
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
    if not out.add("cards-present", len(cards) >= 2, f"create cards={len(cards)}"):
        return out
    manager = NavigationManager.get_instance()
    title, subtitle = picker._title_label, picker._subtitle_label
    pts = _picker_points(picker, cards)
    cases = (
        ("title", title, QPoint(10, title.height() // 2), "Down", cards[0]),
        ("subtitle", subtitle, QPoint(10, subtitle.height() // 2), "Down", cards[0]),
        ("blank-above", *pts["blank-above"], "Down", cards[0]),
        ("gap", *pts["gap"], "Down", cards[1]),
        ("card1-upper", *pts["card1-upper"], "Down", cards[1]),
        ("card1-lower", *pts["card1-lower"], "Down", cards[1]),
        ("blank-left", *pts["blank-left"], "Right", cards[0]),
    )
    for name, target, pos, key, expected in cases:
        prefix = f"{name}/{key.lower()}"
        scenario = NavScenario(probe)
        click, origin = scenario.click(target, pos=pos), manager.click_origin()
        before, record = QApplication.focusWidget(), scenario.key(key)
        focused = QApplication.focusWidget()
        out.add(f"{prefix}/click", click.get("outcome") not in ("click-missing", "click-occluded", "dead"), f"click outcome={click.get('outcome')!r}")
        out.add(f"{prefix}/click-origin", origin is not None and origin[1] is target, f"origin widget={_label(origin[1]) if origin else None}")
        out.add(f"{prefix}/focus-changed", focused is not before and focused is not None, f"before={_label(before)} after={_label(focused)}")
        out.add(f"{prefix}/target", focused is expected, f"expected {_label(expected)}, got {_label(focused)}")
        out.add(f"{prefix}/region", widget_region_id(focused) == SESSION_PICKER_REGION and owner_of(manager, focused) == SESSION_PICKER_REGION,
                f"region={widget_region_id(focused)!r} owner={owner_of(manager, focused)!r}")
        out.add(f"{prefix}/outcome", record.get("outcome") == "moved-visible", f"outcome={record.get('outcome')!r}")
        out.add(f"{prefix}/violations", not record.get("violations"), f"violations={record.get('violations')}")
        out.add(f"{prefix}/ring", _ring_on(focused), f"_keyboard_focus={getattr(focused, '_keyboard_focus', None)!r}")
        out.add(f"{prefix}/not-pane", not is_scroll_pane(focused) and not probe.is_pane_focus(focused), "landing must not be a scroll pane")
        out.add(f"{prefix}/report-ok", scenario.report().ok, f"findings={scenario.report().findings}")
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
    out, win = ScenarioOutcome("magnifier-settings"), (host.window() or host)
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
    for index, expected in enumerate((host.slider_size, host.slider_capture, host.slider_speed, host.combo_interpolation)):
        record, focused = scenario.key("Down"), QApplication.focusWidget()
        _landing_ok(out, f"settings/down-{index}", probe, focused, expected, record, region=MAGNIFIER_SETTINGS_REGION)
        out.add(f"settings/down-{index}/row", focused is expected, f"row {_label(focused)} != {_label(expected)}")
    out.add("settings/report-ok", scenario.report().ok, f"findings={scenario.report().findings}")
    targets = NavMonkey(probe, root=win).discover_targets()
    out.add("settings/discovery-no-pane", all(not is_scroll_pane(t) for t in targets), f"{len(targets)} targets, no scroll-pane targets")
    interp_controller.show()
    for _ in range(20):
        app.processEvents()
    options_flyout = host._interp_flyout
    visible = options_flyout is not None and options_flyout.isVisible()
    out.add("interpolation.visible", visible, f"options flyout visible={visible}")
    if not visible:
        return out
    rows = options_flyout.rows()
    out.add("interpolation.options", tuple(row.text for row in rows) == INTERPOLATION_OPTIONS, f"labels={tuple(row.text for row in rows)}")
    scroll = getattr(options_flyout, "_scroll_area", None)
    if scroll is not None:
        discover2 = NavMonkey(probe, root=win).discover_targets()
        out.add("interpolation.pane-excluded",
                not accepts_navigation_focus(scroll) and is_scroll_pane(scroll) and scroll not in discover2,
                f"pane={_label(scroll)} policy={scroll.focusPolicy().name}")
    start = QApplication.focusWidget()
    out.add("interpolation.first-row-focus", start in rows, f"focus={_label(start)}")
    if start in rows:
        out.add("interpolation.first-row-ring", _ring_on(start), f"_keyboard_focus={getattr(start, '_keyboard_focus', None)!r}")
    probe2 = _probe(app, win, Qt, QTest)
    scenario2 = NavScenario(probe2)
    start_index = list(rows).index(start) if start in rows else 0
    observed: list[Any] = []
    for i in range(start_index, len(rows)):
        if i == start_index:
            focused, record = QApplication.focusWidget(), {"outcome": "moved-visible", "violations": []}
        else:
            record, focused = scenario2.key("Down"), QApplication.focusWidget()
        observed.append(getattr(focused, "text", None))
        landed = f"interpolation.row-{i}"
        out.add(f"{landed}/target", focused is rows[i], f"expected {rows[i].text!r}, got {getattr(focused, 'text', None)!r}")
        out.add(f"{landed}/region", widget_region_id(focused) == SURFACE_ROWS_REGION, f"region={widget_region_id(focused)!r}")
        out.add(f"{landed}/ring", _ring_on(focused), f"_keyboard_focus={getattr(focused, '_keyboard_focus', None)!r}")
        out.add(f"{landed}/not-pane", not is_scroll_pane(focused) and not probe2.is_pane_focus(focused), f"widget={_label(focused)}")
        out.add(f"{landed}/outcome", record.get("outcome") == "moved-visible" and not record.get("violations"),
                f"outcome={record.get('outcome')!r} violations={record.get('violations')}")
    out.add("interpolation.order", tuple(observed) == INTERPOLATION_OPTIONS, f"observed={tuple(observed)}")
    out.add("interpolation.report-ok", scenario2.report().ok, f"findings={scenario2.report().findings}")
    walk = probe2.walk(options_flyout, probe2.entry_of(options_flyout), budget=100)
    out.add("interpolation.walk-ok", walk.ok and walk.total == len(rows) and walk.reached == len(rows), walk.summary())
    out.add("interpolation.walk-no-pane", walk.invariants.get("no-pane-focus") is True and "pane-focus" not in walk.outcomes, f"outcomes={walk.outcomes}")
    return out

def _layout_nodes(node: dict[str, Any], ox: int = 0, oy: int = 0, top: bool = True):
    x, y, w, h = (int(value) for value in (node.get("geometry") or [0, 0, 0, 0])[:4])
    gx, gy = (x, y) if top else (ox + x, oy + y); yield node, (gx, gy, w, h)
    for child in node.get("children") or []:
        yield from _layout_nodes(child, gx, gy, False)

def _descendants(node: dict[str, Any], rect: tuple[int, int, int, int]):
    for child in node.get("children") or []:
        x, y, w, h = (int(value) for value in (child.get("geometry") or [0, 0, 0, 0])[:4])
        gr = (rect[0] + x, rect[1] + y, w, h); yield child, gr; yield from _descendants(child, gr)

def _center(rect: Any) -> tuple[int, int]:
    return rect[0] + rect[2] // 2, rect[1] + rect[3] // 2
def _focus_after(call: Any, keys: str) -> tuple[dict[str, Any], dict[str, Any]]:
    result = call("nav_key", {"keys": keys}); step = (result.get("steps") or [{}])[-1]
    return step.get("focus_after") or {}, step

def _dismiss_onboarding(call: Any, attempts: int = 20) -> bool:
    time.sleep(0.1)
    for _ in range(attempts):
        elements = call("ui_elements", {}).get("elements") or []
        start = next((row for row in elements if "get started" in str(row.get("label") or "").strip().lower()), None)
        if start is None:
            return True
        call("ui_click", {"id": start["id"]}); time.sleep(0.15)
    return False

def _live_image_compare(call: Any, out: ScenarioOutcome) -> None:
    call("open_tab", {"tab": "image_compare"})
    elements = call("ui_elements", {"scope": "image_compare"}).get("elements") or []
    canvas = next((row for row in elements if row.get("role") == "canvas"), None)
    if not out.add("live/image-compare/canvas", canvas is not None, f"elements={len(elements)}"):
        return
    rect = canvas.get("screen_rect") or canvas.get("rect") or [0, 0, 0, 0]
    cx = rect[0] + rect[2] // 2
    click_y = rect[1] + max(20, min(40, int(rect[3]) // 4))
    click_id = f"point:{cx},{click_y}"
    for key in ("Down", "Up", "Left", "Right"):
        call("ui_click", {"id": click_id})
        after, step = _focus_after(call, key)
        box = after.get("screen_rect") or [0, 0, 0, 0]
        tx, ty = _center(box)
        before_id = (step.get("focus_before") or {}).get("element_id")
        changed = bool(after) and after.get("element_id") != before_id
        if key in ("Down", "Up"):
            ok = (bool(after) and after.get("widget") != "QScrollArea" and after.get("owned_by_section") == IMAGE_COMPARE_REGION and
                  after.get("keyboard_ring") is True and changed)
            if key == "Down":
                ok = ok and after.get("label") == SAVE_RESULT_LABEL
            else:
                ok = ok and ty < rect[1]
        else:
            # Strict directional band: no focus move is the correct outcome
            # here; any move must still stay on the click's y-band inside the
            # active tab surface (never a title-bar/tab-strip off-axis jump).
            in_band = box[1] <= click_y < box[1] + box[3]
            on_axis = tx < cx if key == "Left" else tx > cx
            ok = (not changed) or (
                after.get("widget") != "QScrollArea"
                and after.get("owned_by_section") == IMAGE_COMPARE_REGION
                and after.get("keyboard_ring") is True
                and in_band
                and on_axis
            )
        out.add(f"live/image-compare/{key.lower()}", ok,
                f"click={click_id} changed={changed} focus={after.get('label') or after.get('object_name')} "
                f"widget={after.get('widget')} owner={after.get('owned_by_section')} ring={after.get('keyboard_ring')} "
                f"box={box}")

def _live_magnifier(call: Any, out: ScenarioOutcome) -> None:
    call("open_tab", {"tab": "image_compare"})
    elements = call("ui_elements", {"scope": "image_compare"}).get("elements") or []
    mag = next((row for row in elements if row.get("action_id") == "image_compare.magnifier.enabled" or row.get("label") == "Toggle Magnifier"), None)
    if not out.add("live/magnifier/button", mag is not None, f"elements={len(elements)}"):
        return
    call("ui_focus", {"id": mag["id"]})
    expected, after = ("Slider", "Slider", "Slider", "ScrollableComboBox"), {}
    for i in range(4):
        after, _step = _focus_after(call, "Down")
        widget = str(after.get("widget"))
        class_ok = ("Slider" in widget) if expected[i] == "Slider" else widget == expected[i]
        ok = class_ok and after.get("owned_by_section") == MAGNIFIER_SETTINGS_REGION and after.get("keyboard_ring") is True and widget != "QScrollArea"
        out.add(f"live/magnifier/down-{i}", ok, f"widget={widget} owner={after.get('owned_by_section')} ring={after.get('keyboard_ring')}")
    out.add("live/magnifier/combo", after.get("widget") == "ScrollableComboBox" and after.get("label") == INTERPOLATION_OPTIONS[0] and
            after.get("owned_by_section") == MAGNIFIER_SETTINGS_REGION and after.get("keyboard_ring") is True,
            f"widget={after.get('widget')} label={after.get('label')} owner={after.get('owned_by_section')} ring={after.get('keyboard_ring')}")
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
        observed.append(after["label"]); landings.append(after)
    out.add("live/magnifier/options", tuple(observed) == INTERPOLATION_OPTIONS, f"options={observed}")
    for index, landing in enumerate(landings):
        label = landing.get("label")
        out.add(f"live/magnifier/option-{index}",
                index < len(INTERPOLATION_OPTIONS) and label == INTERPOLATION_OPTIONS[index] and landing.get("keyboard_ring") is True and
                landing.get("widget") != "QScrollArea" and landing.get("owned_by_section") == SURFACE_ROWS_REGION,
                f"label={label} widget={landing.get('widget')} owner={landing.get('owned_by_section')} ring={landing.get('keyboard_ring')}")
    out.add("live/magnifier/option-order", tuple(observed) == INTERPOLATION_OPTIONS, f"observed={observed}")
    for _ in range(2):
        try:
            call("nav_key", {"keys": "Escape"})
        except Exception:
            break

def _session_picker_state(call: Any, out: ScenarioOutcome, prefix: str = ""):
    call("run_action", {"action_id": "workspace.open_session_picker"})
    time.sleep(0.15)
    dump = call("dump_ui_layout", {})
    path = dump.get("path") if isinstance(dump, dict) else None
    base = f"live/session-picker/{prefix}"
    if not out.add(f"{base}layout", bool(path and Path(path).is_file()), f"path={path}"):
        return None
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    nodes = [item for window in data.get("windows") or [] for item in _layout_nodes(window)]
    picker = next(((node, rect) for node, rect in nodes
                   if node.get("object_name") == "SessionPickerPage" or "SessionPicker" in str(node.get("class"))), None)
    visible = bool(picker is not None and picker[0].get("visible") is True)
    out.add(f"{base}visible", visible, f"present={picker is not None} visible={picker[0].get('visible') if picker else None}")
    if not out.add(f"{base}page", picker is not None, "SessionPickerPage node") or not visible:
        return None
    pnode, prect = picker
    texts = [(node, rect) for node, rect in _descendants(pnode, prect)
             if node.get("text") and str(node.get("class", "")).endswith("Text")]
    title = next(((node, rect) for node, rect in texts if node.get("text") == "Create a workspace"), texts[0] if texts else None)
    subtitle = next(((node, rect) for node, rect in texts if node.get("text") == "Pick a session type to begin"),
                    texts[1] if len(texts) > 1 else None)
    if not out.add(f"{base}texts", bool(title and subtitle), f"text nodes={len(texts)}"):
        return None
    cards = [(node, rect) for node, rect in _descendants(pnode, prect)
             if node.get("class") == "Button" and node.get("visible") is not False
             and rect[2] >= max(80, prect[2] // 2) and rect[3] >= 40]
    cards.sort(key=lambda item: (item[1][1], item[1][0]))
    if not out.add(f"{base}cards", len(cards) >= 2, f"create cards={len(cards)}"):
        return None
    c1, c2 = cards[0][1], cards[1][1]
    labels = [str(node.get("text") or node.get("tooltip") or "") for node, _rect in cards]
    cx = c1[0] + c1[2] // 2
    bottom = max(title[1][1] + title[1][3], subtitle[1][1] + subtitle[1][3])
    blank_y = (bottom + c1[1]) // 2 if c1[1] - bottom >= 2 else max(prect[1] + 2, c1[1] - 8)
    return {
        "title": title, "subtitle": subtitle, "cards": cards, "labels": labels,
        "blank": (cx, blank_y), "gap": (cx, (c1[1] + c1[3] + c2[1]) // 2),
        "upper": (cx, c1[1] + max(2, c1[3] // 4)),
        "lower": (cx, c1[1] + min(c1[3] - 2, c1[3] * 3 // 4)),
        "left": (max(prect[0] + 2, c1[0] - 12), c1[1] + c1[3] // 2),
    }

def _live_picker_open(call: Any) -> tuple[bool, str]:
    try:
        dump = call("dump_ui_layout", {})
        path = dump.get("path") if isinstance(dump, dict) else None
        if not path or not Path(path).is_file():
            return False, "no layout dump"
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        nodes = [item for window in data.get("windows") or [] for item in _layout_nodes(window)]
        picker = next(((node, rect) for node, rect in nodes
                       if node.get("object_name") == "SessionPickerPage" or "SessionPicker" in str(node.get("class"))), None)
        ok = bool(picker is not None and picker[0].get("visible") is True)
        return ok, f"present={picker is not None} visible={picker[0].get('visible') if picker else None}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"

def _live_session_picker(call: Any, out: ScenarioOutcome) -> None:
    state = _session_picker_state(call, out)
    if state is None:
        return

    def _card_check(name: str, point: tuple[int, int], key: str, index: int, current: dict) -> None:
        cards, labels = current["cards"], current["labels"]
        call("ui_click", {"id": f"point:{point[0]},{point[1]}"})
        after, step = _focus_after(call, key)
        expected_rect, expected_label = cards[index][1], labels[index]
        box = after.get("screen_rect") or [0, 0, 0, 0]
        tx, ty = _center(box)
        in_rect = (expected_rect[0] <= tx < expected_rect[0] + expected_rect[2] and
                   expected_rect[1] <= ty < expected_rect[1] + expected_rect[3])
        changed = bool(after) and after.get("element_id") != (step.get("focus_before") or {}).get("element_id")
        focus_label = str(after.get("label") or "")
        label_ok = not expected_label or not focus_label or focus_label in ("Button", expected_label)
        ok = (changed and in_rect and label_ok and after.get("widget") == "Button" and
              after.get("owned_by_section") == SESSION_PICKER_REGION and after.get("keyboard_ring") is True)
        out.add(name, ok,
                f"click=point:{point[0]},{point[1]} expected_card={index + 1} expected_label={expected_label!r} "
                f"expected_rect={list(expected_rect)} focus={focus_label or after.get('object_name')} "
                f"widget={after.get('widget')} owner={after.get('owned_by_section')} ring={after.get('keyboard_ring')} rect={box}")

    _card_check("live/session-picker/title/down", _center(state["title"][1]), "Down", 0, state)
    _card_check("live/session-picker/subtitle/down", _center(state["subtitle"][1]), "Down", 0, state)
    _card_check("live/session-picker/blank/down", state["blank"], "Down", 0, state)
    _card_check("live/session-picker/cards/blank-down", state["blank"], "Down", 0, state)
    _card_check("live/session-picker/cards/gap-down", state["gap"], "Down", 1, state)
    for name, point in (("title", _center(state["title"][1])), ("subtitle", _center(state["subtitle"][1])),
                        ("blank", state["left"])):
        call("ui_click", {"id": f"point:{point[0]},{point[1]}"})
        after, step = _focus_after(call, "Right")
        changed = bool(after) and after.get("element_id") != (step.get("focus_before") or {}).get("element_id")
        box = after.get("screen_rect") or [0, 0, 0, 0]
        tx, _ty = _center(box)
        owned = bool(after.get("owned_by_section") or after.get("owned_by_layer"))
        common = after.get("widget") != "QScrollArea" and after.get("keyboard_ring") is True
        picker_focus = (after.get("owned_by_section") == SESSION_PICKER_REGION or
                        after.get("widget") == "SessionPickerWidget")
        picker_open, open_detail = _live_picker_open(call)
        if changed:
            ok = common and owned and after.get("widget") != "SessionPickerWidget" and tx > point[0] and picker_open
            detail = "Right target must be a declared ringed control right of the click"
        else:
            ok = bool(after) and after.get("widget") != "QScrollArea" and picker_focus and picker_open
            detail = "Right: no geometric target -> focus must stay inside the live session picker"
        out.add(f"live/session-picker/{name}/right", ok,
                f"{detail} picker_open={open_detail} click=point:{point[0]},{point[1]} "
                f"focus={after.get('label') or after.get('object_name')} widget={after.get('widget')} "
                f"owner={after.get('owned_by_section')} layer={after.get('owned_by_layer')} "
                f"ring={after.get('keyboard_ring')} rect={box}")
    _card_check("live/session-picker/cards/upper-down", state["upper"], "Down", 1, state)
    time.sleep(0.5)
    try:
        call("nav_key", {"keys": "Escape"})
    except Exception:
        pass
    reopened = _session_picker_state(call, out, prefix="reopened/")
    if reopened is None:
        out.add("live/session-picker/cards/lower-down", False, "picker not visible after deferred activation/reopen")
        return
    _card_check("live/session-picker/cards/lower-down", reopened["lower"], "Down", 1, reopened)

def run_live_sweep(call: Any) -> dict[str, Any]:
    """Run the host nav scenarios over the app control surface."""
    out = ScenarioOutcome("live-sweep")
    try:
        call("open_tab", {"tab": "image_compare"})
        out.add("live/onboarding/dismissed", _dismiss_onboarding(call), "first-run onboarding cleared before measuring")
    except Exception as exc:
        out.add("live/onboarding/error", False, f"{type(exc).__name__}: {exc}")
    for name, runner in (("image-compare", _live_image_compare), ("magnifier", _live_magnifier), ("session-picker", _live_session_picker)):
        try:
            runner(call, out)
        except Exception as exc:
            out.add(f"live/{name}/error", False, f"{type(exc).__name__}: {exc}")
    return out.as_dict()
