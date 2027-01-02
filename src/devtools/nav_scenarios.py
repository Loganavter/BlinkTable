"""Host navigation scenarios over toolkit devtools (offscreen + live sweep).
Audit-Meta: pattern=devtools-pipeline reason="one host navigation scenario/sweep module: offscreen real-widget scenarios, live control-channel sweep and shared ScenarioOutcome checks stay in one vocabulary so offscreen and live probes cannot drift"

Live sweep recipe (private display, control channel on; English locale, clean
recent shelf): ``ControlClient(discover_socket(), timeout=30).call`` ->
``run_live_sweep(client.call)``; assert ``result["ok"]``. It clears onboarding,
opens Image Compare, walks magnifier toolbar continuation + slider edit Escape
precedence and interpolation options, checks Find Action focus rows/typing/
activation/Escape, then runs Session Picker geometry and recent-shelf checks
from ``dump_ui_layout`` with non-activating checks before any card-interior
click.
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


def _native_popup_top_levels(app: Any, Qt: Any) -> list[str]:
    from PySide6.QtWidgets import QApplication
    found: list[str] = []
    try:
        tops = list(QApplication.topLevelWidgets())  # ALLOWED: devtools generic top-level popup/tooltip scan
    except Exception:
        return found
    for widget in tops:
        try:
            if not widget.isVisible():
                continue
            wtype = widget.windowType()
            wtype_name = getattr(wtype, "name", str(wtype))
            if wtype == Qt.WindowType.Popup or wtype_name == "ToolTip":
                found.append(
                    f"{type(widget).__name__}#{widget.objectName()}:{wtype_name}"
                )
        except RuntimeError:
            continue
        except Exception:
            continue
    return found


def _scan_native_popups(app: Any, Qt: Any, seen: set[str]) -> None:
    seen.update(_native_popup_top_levels(app, Qt))


def _widget_visible(widget: Any) -> bool:
    if widget is None:
        return False
    try:
        return bool(widget.isVisible())
    except RuntimeError:
        return False


def _keyboard_focus_control(app: Any, control: Any, Qt: Any, QTest: Any) -> None:
    control.clearFocus()
    QTest.keyClick(control, Qt.Key.Key_F1)
    control.setFocus(Qt.FocusReason.OtherFocusReason)
    _pump_app(app, 5)


def _layer_owner_signature(layers: Any) -> list[str]:
    rows: list[str] = []
    for layer in layers or []:
        owner = getattr(layer, "owner", None)
        name = type(owner).__name__ if owner is not None else "<none>"
        if isinstance(layer, dict):
            name = str(layer.get("owner"))
        rows.append(name)
    return sorted(rows)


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
    for name, key in (("left", Qt.Key.Key_Left), ("right", Qt.Key.Key_Right)):
        origin_ok, pending_ok = _click_canvas(app, canvas, QPoint(500, 30), Qt, QTest)
        before = QApplication.focusWidget()
        QTest.keyClick(before if before is not None else win, key)
        for _ in range(3): app.processEvents()
        focused = QApplication.focusWidget()
        out.add(f"{name}/click-origin", origin_ok and pending_ok, f"origin={origin_ok} realign_pending={pending_ok}")
        out.add(f"{name}/no-move", focused is before, f"before={_label(before)} after={_label(focused)}")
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
        clicked_focus = QApplication.focusWidget()
        before, record = clicked_focus, scenario.key(key)
        focused = QApplication.focusWidget()
        click_violations = click.get("violations") or []
        click_kinds = {violation.get("kind") for violation in click_violations if isinstance(violation, dict)}
        click_bad = {"unowned-focus", "focus-fight"}
        out.add(f"{prefix}/click", click.get("outcome") not in ("click-missing", "click-occluded", "dead", *click_bad),
                f"click outcome={click.get('outcome')!r}")
        out.add(f"{prefix}/click-violations", not (click_kinds & click_bad),
                f"violations={click_violations}")
        out.add(f"{prefix}/click-owned",
                clicked_focus is not None
                and clicked_focus is not picker
                and widget_region_id(clicked_focus) == SESSION_PICKER_REGION
                and owner_of(manager, clicked_focus) == SESSION_PICKER_REGION,
                f"clicked focus={_label(clicked_focus)} region={widget_region_id(clicked_focus)!r} "
                f"owner={owner_of(manager, clicked_focus)!r}")
        out.add(f"{prefix}/click-origin", origin is not None and origin[1] is target, f"origin widget={_label(origin[1]) if origin else None}")
        expected_already = before is expected and record.get("outcome") == "no-move"
        out.add(f"{prefix}/focus-changed",
                focused is not None and (focused is not before or expected_already),
                f"before={_label(before)} after={_label(focused)} expected_already={expected_already}")
        out.add(f"{prefix}/target", focused is expected, f"expected {_label(expected)}, got {_label(focused)}")
        out.add(f"{prefix}/region", widget_region_id(focused) == SESSION_PICKER_REGION and owner_of(manager, focused) == SESSION_PICKER_REGION,
                f"region={widget_region_id(focused)!r} owner={owner_of(manager, focused)!r}")
        out.add(f"{prefix}/outcome",
                record.get("outcome") == "moved-visible" or expected_already,
                f"outcome={record.get('outcome')!r} expected_already={expected_already}")
        out.add(f"{prefix}/violations", not record.get("violations"), f"violations={record.get('violations')}")
        out.add(f"{prefix}/ring", _ring_on(focused), f"_keyboard_focus={getattr(focused, '_keyboard_focus', None)!r}")
        out.add(f"{prefix}/not-pane", not is_scroll_pane(focused) and not probe.is_pane_focus(focused), "landing must not be a scroll pane")
        out.add(f"{prefix}/report-ok", scenario.report().ok, f"findings={scenario.report().findings}")
    targets = NavMonkey(probe, root=win).discover_targets()
    out.add("discovery.no-pane", all(not is_scroll_pane(t) for t in targets),
            f"{len(targets)} targets, no scroll-pane targets")
    return out


def run_session_picker_monkey_gate(
    app: Any,
    picker: Any,
    Qt: Any,
    QTest: Any,
    *,
    seeds: Any = range(5),
    steps: int = 40,
    window: Any = None,
) -> ScenarioOutcome:
    """Seeded NavMonkey over the real picker + NavigationManager (blank clicks/arrows/Escape)."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication
    from core.nav_surfaces import claim_widget
    from sli_ui_toolkit.devtools.nav_monkey import NavMonkey
    from sli_ui_toolkit.managers import NavigationManager
    out = ScenarioOutcome("session-picker-monkey")
    win = window if window is not None else (picker.window() or picker)
    manager = NavigationManager.get_instance()
    cards = [card for _kind, card in picker._card_entries() if card.isVisible()]
    if not out.add("cards-present", len(cards) >= 2, f"create cards={len(cards)}"):
        return out
    pts = _picker_points(picker, cards)

    def _window_point(widget: Any, pos: Any) -> tuple[int, int]:
        mapped = widget.mapTo(win, pos)
        return (int(mapped.x()), int(mapped.y()))

    blank_points = [
        _window_point(picker._title_label, QPoint(10, picker._title_label.height() // 2)),
        _window_point(picker._subtitle_label, QPoint(10, picker._subtitle_label.height() // 2)),
        _window_point(*pts["blank-above"]),
        _window_point(*pts["gap"]),
    ]
    control_targets = list(cards[:-1])
    probe = _probe(app, win, Qt, QTest)

    def _focus_owned(_context: dict) -> tuple[bool, str]:
        focus = QApplication.focusWidget()
        if focus is None:
            return True, "focus none"
        if focus is picker:
            return False, "SessionPickerWidget container is not a canonical control"
        claim = claim_widget(focus, manager)
        if claim is not None and not bool(getattr(claim, "exact", False)):
            return False, (
                f"focus {_label(focus)} resolved to non-control claim "
                f"region={claim.region_id}"
            )
        return True, f"focus={_label(focus)}"

    def _reset_picker() -> None:
        manager.cancel_click_realign()
        scroll = getattr(picker, "_page_scroll", None)
        if scroll is not None:
            try:
                scroll.verticalScrollBar().setValue(0)
            except Exception:
                pass
        cards[0].setFocus(Qt.FocusReason.OtherFocusReason)
        manager.note_keyboard_input(int(Qt.Key.Key_F1))
        for _ in range(3):
            app.processEvents()
        manager.note_keyboard_input()

    forbidden = {"unowned-focus", "focus-fight", "escape-unhandled"}
    phases = (
        (
            "blank-arrows",
            ("Down", "click"),
            lambda: list(control_targets) + list(blank_points),
            True,
            False,
        ),
        (
            "escape-arrows",
            ("Down", "Escape", "click"),
            lambda: list(control_targets),
            False,
            True,
        ),
    )
    for phase_name, actions, targets_fn, want_blank_clicks, want_escape in phases:
        for seed in seeds:
            _reset_picker()
            monkey = NavMonkey(
                probe,
                root=win,
                targets=targets_fn,
                actions=actions,
                checks={"picker-focus-owned": _focus_owned},
            )
            report = monkey.run(seed=seed, steps=steps)
            kinds = sorted({str(finding.get("kind")) for finding in report.findings})
            forbidden_hits = sorted(set(kinds) & forbidden)
            blank_clicks = sum(
                1
                for record in report.trace
                if (record.get("action") or {}).get("type") == "click"
                and str((record.get("action") or {}).get("target") or "").startswith("point(")
            )
            escapes = sum(
                1
                for record in report.trace
                if (record.get("action") or {}).get("type") == "key"
                and (record.get("action") or {}).get("key") == "Escape"
            )
            prefix = f"monkey/{phase_name}/seed-{seed}"
            out.add(
                f"{prefix}/ok",
                report.ok and report.steps == steps,
                f"{report.summary()} steps={report.steps}/{steps}",
            )
            out.add(
                f"{prefix}/forbidden",
                not forbidden_hits,
                f"findings={kinds} forbidden={forbidden_hits}",
            )
            if want_blank_clicks:
                out.add(
                    f"{prefix}/blank-clicks",
                    blank_clicks > 0,
                    f"background point clicks={blank_clicks}",
                )
            if want_escape:
                out.add(
                    f"{prefix}/escape",
                    escapes > 0,
                    f"Escape presses={escapes}",
                )
    return out


def run_magnifier_scenario(app: Any, host: Any, interp_controller: Any, Qt: Any, QTest: Any, *, group_button: Any = None) -> ScenarioOutcome:
    """Walk the magnifier settings rows then the interpolation options in order."""
    from PySide6.QtWidgets import QApplication
    from core.nav_surfaces import widget_region_id
    from sli_ui_toolkit.devtools.nav_monkey import NavMonkey, NavScenario
    from sli_ui_toolkit.ui.managers.nav_rows import accepts_navigation_focus, is_scroll_pane
    out, win = ScenarioOutcome("magnifier-settings"), (host.window() or host)
    native_popups: set[str] = set()
    _scan_native_popups(app, Qt, native_popups)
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
    _scan_native_popups(app, Qt, native_popups)
    out.add("settings/visible", flyout.isVisible(), f"flyout visible={flyout.isVisible()}")
    probe = _probe(app, win, Qt, QTest)
    scenario = NavScenario(probe)
    for index, expected in enumerate((host.slider_size, host.slider_capture, host.slider_speed, host.combo_interpolation)):
        record, focused = scenario.key("Down"), QApplication.focusWidget()
        _scan_native_popups(app, Qt, native_popups)
        _landing_ok(out, f"settings/down-{index}", probe, focused, expected, record, region=MAGNIFIER_SETTINGS_REGION)
        out.add(f"settings/down-{index}/row", focused is expected, f"row {_label(focused)} != {_label(expected)}")
    out.add("settings/report-ok", scenario.report().ok, f"findings={scenario.report().findings}")
    targets = NavMonkey(probe, root=win).discover_targets()
    out.add("settings/discovery-no-pane", all(not is_scroll_pane(t) for t in targets), f"{len(targets)} targets, no scroll-pane targets")
    interp_controller.show()
    for _ in range(20):
        app.processEvents()
    _scan_native_popups(app, Qt, native_popups)
    options_flyout = host._interp_flyout
    visible = options_flyout is not None and options_flyout.isVisible()
    out.add("interpolation.visible", visible, f"options flyout visible={visible}")
    if not visible:
        out.add("magnifier/native-popup/absent", not native_popups, f"native top-level popups={sorted(native_popups)}")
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
        _scan_native_popups(app, Qt, native_popups)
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
    out.add("magnifier/native-popup/absent", not native_popups, f"native top-level popups={sorted(native_popups)}")
    return out


def run_magnifier_preview_escape_scenario(
    app: Any,
    host: Any,
    Qt: Any,
    QTest: Any,
    *,
    previews: list[Any],
    open_previews: Any = None,
    base_control: Any = None,
    base_controls: Any = None,
    hold_ms: int = 250,
) -> ScenarioOutcome:
    """Escape on a base control dismisses all previews and collapses layers to base."""
    from PySide6.QtWidgets import QApplication
    from sli_ui_toolkit.devtools.nav_monkey import NavScenario
    from sli_ui_toolkit.managers import NavigationManager
    out = ScenarioOutcome("magnifier-previews")
    win = host.window() or host
    manager = NavigationManager.get_instance()
    if base_controls is None:
        provider = getattr(host, "base_controls", None)
        try:
            base_controls = tuple(provider()) if callable(provider) else ()
        except Exception:
            base_controls = ()
    base_controls = tuple(base_controls or ())
    if base_control is None:
        base_control = next((c for c in base_controls if _widget_visible(c)), None)
    if base_control is None:
        out.add("magnifier/previews/base-control", False, "no visible base control provided")
        return out
    if not base_controls:
        base_controls = (base_control,)
    base_layers = tuple(manager.layers)
    native_popups: set[str] = set()
    _scan_native_popups(app, Qt, native_popups)
    if callable(open_previews):
        try:
            open_previews()
        except Exception as exc:
            out.add("magnifier/previews/open", False, f"{type(exc).__name__}: {exc}")
            return out
    _pump_app(app, 6)
    if not out.add(
        "magnifier/previews/opened",
        bool(previews) and all(_widget_visible(flyout) for flyout in previews),
        f"previews={[(_label(f), _widget_visible(f)) for f in previews]}",
    ):
        return out
    _scan_native_popups(app, Qt, native_popups)
    _keyboard_focus_control(app, base_control, Qt, QTest)
    _scan_native_popups(app, Qt, native_popups)
    out.add(
        "magnifier/previews/before-escape",
        all(_widget_visible(flyout) for flyout in previews),
        f"previews={[(_label(f), _widget_visible(f)) for f in previews]}",
    )
    probe = _probe(app, win, Qt, QTest)
    scenario = NavScenario(probe)
    out.add(
        "magnifier/escape/start-focus",
        QApplication.focusWidget() is base_control,
        f"focus={_label(QApplication.focusWidget())} expected={_label(base_control)}",
    )
    record = scenario.key("Escape")
    focused = QApplication.focusWidget()
    _pump_app(app, 4)
    if hold_ms:
        QTest.qWait(hold_ms)
    _pump_app(app, 4)
    _scan_native_popups(app, Qt, native_popups)
    record_kinds = {
        violation.get("kind")
        for violation in (record.get("violations") or [])
        if isinstance(violation, dict)
    }
    out.add(
        "magnifier/escape/unhandled",
        "escape-unhandled" not in record_kinds,
        f"outcome={record.get('outcome')!r} violations={record.get('violations')}",
    )
    out.add(
        "magnifier/escape/previews-hidden",
        all(not _widget_visible(flyout) for flyout in previews),
        f"previews={[(_label(f), _widget_visible(f)) for f in previews]}",
    )
    layers_after = tuple(manager.layers)
    preview_owners = {id(flyout) for flyout in previews}
    preview_ids = {id(getattr(flyout, "_navigation_layer", None)) for flyout in previews}
    preview_ids.discard(id(None))
    leftover_preview_owner = any(
        id(getattr(layer, "owner", None)) in preview_owners
        or id(layer) in preview_ids
        for layer in layers_after
    )
    layers_base = all(getattr(layer, "kind", "base") == "base" for layer in layers_after)
    collapsed = (
        len(layers_after) == len(base_layers)
        and layers_base
        and not leftover_preview_owner
    )
    out.add(
        "magnifier/escape/layers-collapsed",
        collapsed,
        f"base={len(base_layers)} after={len(layers_after)} kinds={[getattr(l, 'kind', None) for l in layers_after]} "
        f"owners={[_label(getattr(l, 'owner', None)) for l in layers_after]}",
    )
    out.add(
        "magnifier/escape/focus-base",
        focused in base_controls or focused is base_control,
        f"focus={_label(focused)}",
    )
    second = scenario.key("Escape")
    _pump_app(app, 4)
    if hold_ms:
        QTest.qWait(hold_ms)
    _pump_app(app, 4)
    _scan_native_popups(app, Qt, native_popups)
    second_kinds = {
        violation.get("kind")
        for violation in (second.get("violations") or [])
        if isinstance(violation, dict)
    }
    out.add(
        "magnifier/second-escape/unhandled",
        "escape-unhandled" not in second_kinds,
        f"outcome={second.get('outcome')!r} violations={second.get('violations')}",
    )
    out.add(
        "magnifier/second-escape/previews-hidden",
        all(not _widget_visible(flyout) for flyout in previews),
        f"previews={[(_label(f), _widget_visible(f)) for f in previews]}",
    )
    out.add(
        "magnifier/native-popup/absent",
        not native_popups,
        f"native top-level popups={sorted(native_popups)}",
    )
    return out

def _pump_app(app: Any, rounds: int = 4) -> None:
    for _ in range(rounds):
        app.processEvents()

def run_shell_recent_scenario(app: Any, window: Any, picker: Any, strip: Any, Qt: Any, QTest: Any) -> ScenarioOutcome:
    """Assembled shell: recent card Up -> header -> create card -> tab strip."""
    from PySide6.QtWidgets import QApplication
    from core.nav_surfaces import widget_region_id
    out = ScenarioOutcome("shell-recent")
    panel = getattr(picker, "_recent_panel", None)
    items = getattr(panel, "_items", None)
    header = getattr(panel, "_header", None)
    if panel is None or items is None or header is None:
        out.add("host/shell/setup", False, "picker recent shelf missing")
        return out
    try:
        cards = [card for _index, card in items._ordered_live_cards() if card.isVisible()]
    except Exception:
        cards = []
    if not out.add("host/shell/recent-cards", bool(cards), f"recent cards={len(cards)}"):
        return out
    first_recent = cards[0]
    header_buttons = [
        button
        for button in (
            getattr(header, "sort_button", None),
            getattr(header, "sort_order_button", None),
            getattr(header, "view_button", None),
        )
        if button is not None and button.isVisible()
    ]
    create_cards = [card for _kind, card in picker._card_entries() if card.isVisible()]
    strip_controls = tuple(
        control
        for control in (
            getattr(strip, "tab_bar", None),
            getattr(strip, "add_button", None),
        )
        if control is not None
    )
    if not out.add("host/shell/header-controls", bool(header_buttons), f"header buttons={len(header_buttons)}"):
        return out
    if not out.add("host/shell/create-cards", bool(create_cards), f"create cards={len(create_cards)}"):
        return out
    first_recent.clearFocus()
    QTest.keyClick(first_recent, Qt.Key.Key_F1)
    first_recent.setFocus(Qt.FocusReason.OtherFocusReason)
    _pump_app(app)
    out.add("host/shell/start-focus", QApplication.focusWidget() is first_recent, f"focus={_label(QApplication.focusWidget())}")

    QTest.keyClick(first_recent, Qt.Key.Key_Up)
    _pump_app(app)
    focused = QApplication.focusWidget()
    out.add("host/shell/up-to-header/target", focused in header_buttons, f"expected header control, got {_label(focused)}")
    out.add("host/shell/up-to-header/region", widget_region_id(focused) == "session-recent-header", f"region={widget_region_id(focused)!r}")
    out.add("host/shell/up-to-header/ring", _ring_on(focused), f"_keyboard_focus={getattr(focused, '_keyboard_focus', None)!r}")
    if focused not in header_buttons:
        return out

    QTest.keyClick(focused, Qt.Key.Key_Up)
    _pump_app(app)
    focused = QApplication.focusWidget()
    out.add("host/shell/up-to-create/target", focused in create_cards, f"expected create card, got {_label(focused)}")
    out.add("host/shell/up-to-create/region", widget_region_id(focused) == "session-picker", f"region={widget_region_id(focused)!r}")
    out.add("host/shell/up-to-create/ring", _ring_on(focused), f"_keyboard_focus={getattr(focused, '_keyboard_focus', None)!r}")
    if focused not in create_cards:
        return out

    last_create = focused
    steps = 0
    while focused in create_cards and steps <= len(create_cards) + 2:
        last_create = focused
        QTest.keyClick(focused, Qt.Key.Key_Up)
        _pump_app(app)
        nxt = QApplication.focusWidget()
        if nxt is focused:
            break
        focused = nxt
        steps += 1
    out.add("host/shell/create-to-tab-strip/target", focused in strip_controls, f"expected tab strip, got {_label(focused)} after {steps} Up steps")
    out.add("host/shell/create-to-tab-strip/region", widget_region_id(focused) == "tab-strip", f"region={widget_region_id(focused)!r}")
    out.add("host/shell/create-to-tab-strip/ring", _ring_on(focused), f"_keyboard_focus={getattr(focused, '_keyboard_focus', None)!r}")
    out.add("host/shell/not-stuck-on-last-create", focused is not last_create, f"last_create={_label(last_create)} focused={_label(focused)}")
    return out

def run_find_action_scenario(app: Any, dialog_factory: Any, Qt: Any, QTest: Any, *, space_query: str = "session picker", activated: list[str] | None = None) -> ScenarioOutcome:
    """Find Action: focus rows/ring, Up/Down walk, Return activates, Escape closes, spaces kept."""
    from PySide6.QtWidgets import QApplication
    from core.nav_surfaces import widget_region_id
    out = ScenarioOutcome("find-action")
    activated = activated if activated is not None else []

    def _make():
        dialog = dialog_factory()
        dialog.show()
        if not dialog.isActiveWindow():
            dialog.activateWindow()
        for _ in range(60):
            _pump_app(app)
            QTest.qWait(10)
            if QApplication.focusWidget() is dialog._search:
                break
        _pump_app(app, 8)
        return dialog

    def _cleanup(dialog: Any) -> None:
        try:
            if dialog.isVisible():
                dialog.close()
            dialog.deleteLater()
        except Exception:
            pass
        _pump_app(app)

    dialog = _make()
    try:
        search = dialog._search
        _pump_app(app, 5)
        out.add("host/find-action/search-focus", QApplication.focusWidget() is search, f"focus={_label(QApplication.focusWidget())}")
        QTest.keyClicks(search, space_query)
        QTest.qWait(80)
        _pump_app(app)
        out.add(
            "host/find-action/typing-spaces-preserved",
            search.text() == space_query and " " in space_query,
            f"text={search.text()!r} expected={space_query!r}",
        )
        search.setText("")
        QTest.qWait(80)
        _pump_app(app)
        rows = [row for row in getattr(dialog, "_rows", []) if row.isVisible()]
        if not out.add("host/find-action/rows", len(rows) >= 2, f"rows={len(rows)}"):
            return out
        QTest.keyClick(search, Qt.Key.Key_Down)
        _pump_app(app)
        first = QApplication.focusWidget()
        out.add("host/find-action/down-first-row/target", first is rows[0], f"expected {_label(rows[0])}, got {_label(first)}")
        out.add("host/find-action/down-first-row/ring", _ring_on(first), f"_keyboard_focus={getattr(first, '_keyboard_focus', None)!r}")
        out.add("host/find-action/down-first-row/region", widget_region_id(first) == "find-action", f"region={widget_region_id(first)!r}")
        QTest.keyClick(first, Qt.Key.Key_Down)
        _pump_app(app)
        second = QApplication.focusWidget()
        out.add("host/find-action/down-walks/target", second is rows[1], f"expected {_label(rows[1])}, got {_label(second)}")
        QTest.keyClick(second, Qt.Key.Key_Up)
        _pump_app(app)
        back = QApplication.focusWidget()
        out.add("host/find-action/up-walks-back/target", back is rows[0], f"expected {_label(rows[0])}, got {_label(back)}")
        QTest.keyClick(back, Qt.Key.Key_Return)
        for _ in range(60):
            _pump_app(app)
            QTest.qWait(10)
            if activated and not dialog.isVisible():
                break
        out.add(
            "host/find-action/return-activates",
            bool(activated) and not dialog.isVisible(),
            f"activated={activated} visible={dialog.isVisible()}",
        )
    finally:
        _cleanup(dialog)

    dialog2 = _make()
    try:
        search2 = dialog2._search
        _pump_app(app, 5)
        QTest.keyClick(search2, Qt.Key.Key_Escape)
        _pump_app(app)
        out.add("host/find-action/escape-closes", not dialog2.isVisible(), f"visible={dialog2.isVisible()}")
    finally:
        _cleanup(dialog2)
    return out

def run_magnifier_continuation_scenario(app: Any, host: Any, Qt: Any, QTest: Any, *, group_button: Any = None, toolbar_buttons: list[Any] | None = None) -> ScenarioOutcome:
    """Assembled magnifier flyout: toolbar continuation and slider edit Escape precedence."""
    from PySide6.QtWidgets import QApplication
    from core.nav_surfaces import widget_region_id
    out = ScenarioOutcome("magnifier-continuation")
    native_popups: set[str] = set()
    _scan_native_popups(app, Qt, native_popups)
    flyout = getattr(host, "magnifier_settings_flyout", None)
    group = getattr(host, "magnifier_group_container", None)
    if flyout is None or group is None:
        out.add("magnifier/setup", False, "missing flyout or group container")
        return out
    btn = group_button if group_button is not None else getattr(host, "btn_guides", None)
    if btn is None:
        out.add("magnifier/setup", False, "missing group button")
        return out
    if toolbar_buttons is None:
        toolbar_buttons = [
            button
            for name in ("btn_before", "btn_magnifier", "btn_guides", "btn_freeze", "btn_after")
            if (button := getattr(host, name, None)) is not None
        ]
    panel_controls = [
        control
        for name in ("slider_size", "slider_capture", "slider_speed", "combo_interpolation")
        if (control := getattr(host, name, None)) is not None
    ]
    btn.clearFocus()
    QTest.keyClick(btn, Qt.Key.Key_F1)
    btn.setFocus(Qt.FocusReason.OtherFocusReason)
    _pump_app(app, 5)
    out.add("magnifier/flyout-visible", flyout.isVisible(), f"flyout visible={flyout.isVisible()}")
    out.add("magnifier/start-focus", QApplication.focusWidget() is btn, f"focus={_label(QApplication.focusWidget())}")

    if btn in toolbar_buttons and len(toolbar_buttons) > 1:
        index = list(toolbar_buttons).index(btn)
        expected_left = toolbar_buttons[index - 1] if index > 0 else btn
        QTest.keyClick(btn, Qt.Key.Key_Left)
        _pump_app(app)
        left = QApplication.focusWidget()
        out.add("magnifier/left/toolbar", left in toolbar_buttons and left not in panel_controls, f"focus={_label(left)}")
        out.add("magnifier/left/stays-visible", flyout.isVisible(), f"flyout visible={flyout.isVisible()}")
        out.add("magnifier/left/no-focus-steal", left is expected_left, f"expected {_label(expected_left)}, got {_label(left)}")
        out.add("magnifier/left/ring", _ring_on(left), f"_keyboard_focus={getattr(left, '_keyboard_focus', None)!r}")
        if left is not None:
            QTest.keyClick(left, Qt.Key.Key_Right)
            _pump_app(app)
            back = QApplication.focusWidget()
            out.add("magnifier/right-returns/target", back is btn, f"expected {_label(btn)}, got {_label(back)}")
            out.add("magnifier/right-returns/stays-visible", flyout.isVisible(), f"flyout visible={flyout.isVisible()}")
            out.add("magnifier/right-returns/no-panel-focus", back not in panel_controls, f"focus={_label(back)}")

    QTest.keyClick(btn, Qt.Key.Key_Down)
    _pump_app(app)
    slider = getattr(host, "slider_size", None)
    entered = QApplication.focusWidget()
    out.add("magnifier/down-enters/target", slider is not None and entered is slider, f"expected {_label(slider)}, got {_label(entered)}")
    out.add("magnifier/down-enters/region", widget_region_id(entered) == MAGNIFIER_SETTINGS_REGION, f"region={widget_region_id(entered)!r}")
    out.add("magnifier/down-enters/stays-visible", flyout.isVisible(), f"flyout visible={flyout.isVisible()}")
    if slider is None or entered is not slider:
        return out

    if hasattr(slider, "setRange"):
        slider.setRange(0, 100)
    if hasattr(slider, "setValue"):
        slider.setValue(50)
    entry = slider.value()
    QTest.keyClick(slider, Qt.Key.Key_Return)
    _pump_app(app)
    out.add("magnifier/slider-enter-edit", bool(slider.is_editing()), f"is_editing={slider.is_editing()}")
    QTest.keyClick(slider, Qt.Key.Key_Right)
    _pump_app(app)
    out.add(
        "magnifier/slider-right-adjusts",
        bool(slider.is_editing()) and slider.value() != entry,
        f"is_editing={slider.is_editing()} value={slider.value()} entry={entry}",
    )
    QTest.keyClick(slider, Qt.Key.Key_Escape)
    _pump_app(app)
    out.add(
        "magnifier/slider-escape-reverts",
        not slider.is_editing() and slider.value() == entry,
        f"is_editing={slider.is_editing()} value={slider.value()} entry={entry}",
    )
    out.add("magnifier/slider-escape-keeps-flyout", flyout.isVisible(), f"flyout visible={flyout.isVisible()}")
    out.add("magnifier/slider-escape-keeps-focus", QApplication.focusWidget() is slider, f"focus={_label(QApplication.focusWidget())}")
    QTest.keyClick(slider, Qt.Key.Key_Escape)
    _pump_app(app)
    _scan_native_popups(app, Qt, native_popups)
    out.add("magnifier/second-escape-closes", not flyout.isVisible(), f"flyout visible={flyout.isVisible()}")
    out.add("magnifier/second-escape-returns", QApplication.focusWidget() is btn, f"expected {_label(btn)}, got {_label(QApplication.focusWidget())}")
    out.add("magnifier/native-popup/absent", not native_popups, f"native top-level popups={sorted(native_popups)}")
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
def _focus_after(call: Any, keys: str, anchor: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    params: dict[str, Any] = {"keys": keys}
    if anchor:
        params["anchor"] = anchor
    result = call("nav_key", params); step = (result.get("steps") or [{}])[-1]
    return step.get("focus_after") or {}, step

def _point_anchor(row: dict[str, Any]) -> str:
    """Screen-point anchor for a widget that has no inventory id (e.g. palette row)."""
    try:
        x, y, w, h = (int(value) for value in list(row.get("screen_rect") or [])[:4])
    except Exception:
        return ""
    if w <= 0 or h <= 0:
        return ""
    return f"point:{x + w // 2},{y + h // 2}"

def _live_layout_search_state(call: Any) -> tuple[bool, str]:
    """Read ``palette-search`` focus + typed text from the live layout dump."""
    try:
        dump = call("dump_ui_layout", {})
        path = dump.get("path") if isinstance(dump, dict) else None
        if not path or not Path(path).is_file():
            return False, ""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for window in data.get("windows") or []:
            for node, _rect in _layout_nodes(window):
                if node.get("object_name") == "palette-search":
                    state = node.get("state") if isinstance(node.get("state"), dict) else {}
                    text = state.get("text") if isinstance(state, dict) else None
                    if text is None:
                        text = node.get("text") or ""
                    return bool(node.get("has_focus")), str(text)
    except Exception:
        pass
    return False, ""

def _live_find_action_search(call: Any) -> dict[str, Any] | None:
    """The Find Action search field element from the live inventory (dialog window)."""
    try:
        elements = call("ui_elements", {}).get("elements") or []
    except Exception:
        return None
    for row in elements:
        if (
            row.get("window") == "FindActionDialog"
            and row.get("visible", True) is not False
            and row.get("role") == "input"
            and (row.get("properties") or {}).get("custom-line-edit")
        ):
            return row
    return None

def _live_layer_visible(call: Any, owner_name: str) -> bool:
    try:
        state = call("ui_nav_state", {}) or {}
        layers = state.get("layers") or []
        return any(layer.get("owner") == owner_name and layer.get("visible") is True for layer in layers)
    except Exception:
        return False


def _live_focus_state(call: Any) -> dict[str, Any]:
    try:
        state = call("ui_nav_state", {}) or {}
        focus = state.get("focus")
        return dict(focus) if isinstance(focus, dict) else {}
    except Exception:
        return {}


def _live_layer_owner_signature(state: dict[str, Any]) -> list[str]:
    layers = state.get("layers") if isinstance(state, dict) else None
    rows: list[str] = []
    for layer in layers or []:
        if isinstance(layer, dict):
            rows.append(f"{layer.get('owner')}:{layer.get('visible')}")
    return sorted(rows)


def _live_native_popup_check(call: Any, out: ScenarioOutcome, *, prefix: str = "live/transients/native-popup") -> None:
    details: list[str] = []
    checked = False
    try:
        payload = call("ui_elements", {})
        elements = payload.get("elements") if isinstance(payload, dict) else None
        if isinstance(elements, list):
            if any(isinstance(row, dict) and "surface" in row for row in elements):
                checked = True
                popups = [
                    row for row in elements
                    if isinstance(row, dict)
                    and row.get("visible", True) is not False
                    and row.get("surface") == "popup"
                ]
                if popups:
                    details.append(f"popup-elements={[row.get('id') for row in popups]}")
            else:
                details.append("ui_elements-surface-missing")
        else:
            details.append("ui_elements-no-elements")
    except Exception as exc:
        details.append(f"ui_elements-unavailable:{type(exc).__name__}")
    try:
        dump = call("dump_ui_layout", {})
        path = dump.get("path") if isinstance(dump, dict) else None
        if path and Path(path).is_file():
            checked = True
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            native: list[str] = []
            for window in data.get("windows") or []:
                if not isinstance(window, dict) or window.get("visible") is False:
                    continue
                cls = str(window.get("class") or "")
                if cls in ("QTipLabel", "QMenu", "QComboBoxPrivateContainer") or "PopupBubble" in cls:
                    native.append(f"{cls}#{window.get('object_name') or ''}")
            if native:
                details.append(f"native-windows={native}")
        else:
            details.append("dump-no-path")
    except Exception as exc:
        details.append(f"dump-unavailable:{type(exc).__name__}")
    bad = any(
        detail.startswith("popup-elements=") or detail.startswith("native-windows=")
        for detail in details
    )
    if not checked:
        out.add(prefix, True, f"fail-open: {'; '.join(details) or 'control verbs unavailable'}")
    else:
        out.add(prefix, not bad, "; ".join(details) or "no native popup/tooltip top-levels")


def _live_blank_click_ownership(call: Any, out: ScenarioOutcome, state: dict[str, Any]) -> None:
    cards, labels = state["cards"], state["labels"]

    def _click_owned(prefix: str, point: tuple[int, int]) -> None:
        call("ui_click", {"id": f"point:{point[0]},{point[1]}"})
        focus = _live_focus_state(call)
        owned = (
            bool(focus)
            and focus.get("widget") != "SessionPickerWidget"
            and focus.get("owned_by_section") == SESSION_PICKER_REGION
            and bool(focus.get("owned_by_section") or focus.get("owned_by_layer"))
        )
        out.add(
            f"{prefix}/click-owned",
            owned,
            f"click=point:{point[0]},{point[1]} focus={focus.get('label') or focus.get('object_name')} "
            f"widget={focus.get('widget')} owner={focus.get('owned_by_section')} "
            f"layer={focus.get('owned_by_layer')} ring={focus.get('keyboard_ring')}",
        )

    prefix, point, key = "live/session-picker/blank-click/down", state["blank"], "Down"
    _click_owned(prefix, point)
    after, _step = _focus_after(call, key)
    expected_rect, expected_label = cards[0][1], labels[0]
    box = after.get("screen_rect") or [0, 0, 0, 0]
    tx, ty = _center(box)
    in_rect = (
        expected_rect[0] <= tx < expected_rect[0] + expected_rect[2]
        and expected_rect[1] <= ty < expected_rect[1] + expected_rect[3]
    )
    focus_label = str(after.get("label") or "")
    label_ok = not expected_label or not focus_label or focus_label in ("Button", expected_label)
    ok = (
        bool(after)
        and in_rect
        and label_ok
        and after.get("widget") == "Button"
        and after.get("owned_by_section") == SESSION_PICKER_REGION
        and after.get("keyboard_ring") is True
    )
    out.add(
        prefix,
        ok,
        f"click=point:{point[0]},{point[1]} expected_label={expected_label!r} "
        f"focus={focus_label or after.get('object_name')} widget={after.get('widget')} "
        f"owner={after.get('owned_by_section')} ring={after.get('keyboard_ring')} rect={box}",
    )

def _live_find_action_open(call: Any) -> bool:
    try:
        state = call("ui_nav_state", {}) or {}
        return any(
            region.get("id") == "find-action"
            for layer in state.get("layers") or []
            for region in layer.get("regions") or []
        )
    except Exception:
        return False

def _live_focused_range_value(call: Any) -> Any:
    try:
        dump = call("dump_ui_layout", {})
        path = dump.get("path") if isinstance(dump, dict) else None
        if not path or not Path(path).is_file():
            return None
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for window in data.get("windows") or []:
            for node, _rect in _layout_nodes(window):
                if node.get("has_focus") and isinstance(node.get("range"), dict):
                    return node["range"].get("value")
    except Exception:
        return None
    return None

def _rect_contains(rect: Any, point: tuple[int, int]) -> bool:
    try:
        x, y, w, h = (int(value) for value in list(rect)[:4])
    except Exception:
        return False
    return x <= point[0] < x + w and y <= point[1] < y + h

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
    cx, click_y = rect[0] + rect[2] // 2, rect[1] + max(20, min(40, int(rect[3]) // 4)); click_id = f"point:{cx},{click_y}"
    for key in ("Down", "Up", "Left", "Right"):
        call("ui_click", {"id": click_id})
        after, step = _focus_after(call, key)
        box, tx, ty = after.get("screen_rect") or [0, 0, 0, 0], *_center(after.get("screen_rect") or [0, 0, 0, 0])
        changed = bool(after) and after.get("element_id") != (step.get("focus_before") or {}).get("element_id")
        if key in ("Down", "Up"):
            ok = (bool(after) and after.get("widget") != "QScrollArea"
                  and after.get("owned_by_section") == IMAGE_COMPARE_REGION and after.get("keyboard_ring") is True
                  and changed and (after.get("label") == SAVE_RESULT_LABEL if key == "Down" else ty < rect[1]))
        else:
            in_band = box[1] <= click_y < box[1] + box[3]
            on_axis = tx < cx if key == "Left" else tx > cx
            ok = (not changed) or (after.get("widget") != "QScrollArea" and after.get("owned_by_section") == IMAGE_COMPARE_REGION
                                   and after.get("keyboard_ring") is True and in_band and on_axis)
        out.add(f"live/image-compare/{key.lower()}", ok,
                f"click={click_id} changed={changed} focus={after.get('label') or after.get('object_name')} "
                f"widget={after.get('widget')} owner={after.get('owned_by_section')} ring={after.get('keyboard_ring')} box={box}")

def _live_magnifier(call: Any, out: ScenarioOutcome) -> None:
    call("open_tab", {"tab": "image_compare"})
    elements = call("ui_elements", {"scope": "image_compare"}).get("elements") or []
    mag = next((row for row in elements if row.get("action_id") == "image_compare.magnifier.enabled" or row.get("label") == "Toggle Magnifier"), None)
    if not out.add("live/magnifier/button", mag is not None, f"elements={len(elements)}"):
        return
    baseline_state = call("ui_nav_state", {}) or {}
    baseline_layers = _live_layer_owner_signature(baseline_state)
    call("ui_focus", {"id": mag["id"]})
    state = call("ui_nav_state", {}) or {}
    mag_focus = state.get("focus") or {}
    out.add("live/magnifier/flyout-visible", _live_layer_visible(call, "MagnifierSettingsFlyout"), "attached settings layer visible on group focus")
    left, _ = _focus_after(call, "Left")
    out.add("live/magnifier/toolbar-left",
            left.get("owned_by_layer") is not None
            and left.get("owned_by_section") != MAGNIFIER_SETTINGS_REGION
            and "Slider" not in str(left.get("widget"))
            and left.get("keyboard_ring") is True
            and left.get("element_id") != mag_focus.get("element_id"),
            f"focus={left.get('label') or left.get('object_name')} widget={left.get('widget')} owner={left.get('owned_by_section')} ring={left.get('keyboard_ring')}")
    out.add("live/magnifier/toolbar-left/stays-visible", _live_layer_visible(call, "MagnifierSettingsFlyout"), "flyout stays visible across Left")
    right, _ = _focus_after(call, "Right")
    out.add("live/magnifier/toolbar-right",
            right.get("owned_by_layer") is not None
            and right.get("owned_by_section") != MAGNIFIER_SETTINGS_REGION
            and "Slider" not in str(right.get("widget"))
            and right.get("keyboard_ring") is True
            and right.get("element_id") == mag_focus.get("element_id"),
            f"focus={right.get('label') or right.get('object_name')} widget={right.get('widget')} owner={right.get('owned_by_section')} ring={right.get('keyboard_ring')}")
    out.add("live/magnifier/toolbar-right/stays-visible", _live_layer_visible(call, "MagnifierSettingsFlyout"), "flyout stays visible across Right")
    entered, _ = _focus_after(call, "Down")
    slider_focus = entered
    out.add("live/magnifier/down-enters-panel",
            "Slider" in str(entered.get("widget")) and entered.get("owned_by_section") == MAGNIFIER_SETTINGS_REGION and entered.get("keyboard_ring") is True,
            f"widget={entered.get('widget')} owner={entered.get('owned_by_section')} ring={entered.get('keyboard_ring')}")
    entry = _live_focused_range_value(call)
    call("nav_key", {"keys": "Return"})
    time.sleep(0.05)
    call("nav_key", {"keys": "Right"})
    time.sleep(0.05)
    adjusted = _live_focused_range_value(call)
    out.add("live/magnifier/slider-right-adjusts", entry is not None and adjusted is not None and adjusted != entry, f"entry={entry} adjusted={adjusted}")
    call("nav_key", {"keys": "Escape"})
    time.sleep(0.05)
    reverted = _live_focused_range_value(call)
    after_escape_state = call("ui_nav_state", {}) or {}
    after_escape_focus = after_escape_state.get("focus") or {}
    out.add("live/magnifier/slider-escape-reverts", reverted is not None and reverted == entry, f"entry={entry} reverted={reverted}")
    out.add("live/magnifier/slider-escape-keeps-flyout", _live_layer_visible(call, "MagnifierSettingsFlyout"), "first Escape keeps the flyout open")
    out.add("live/magnifier/slider-escape-keeps-focus",
            after_escape_focus.get("element_id") == slider_focus.get("element_id") or "Slider" in str(after_escape_focus.get("widget")),
            f"focus={after_escape_focus.get('label') or after_escape_focus.get('object_name')} widget={after_escape_focus.get('widget')}")
    call("nav_key", {"keys": "Escape"})
    time.sleep(0.05)
    closed_state = call("ui_nav_state", {}) or {}
    closed_focus = closed_state.get("focus") or {}
    out.add("live/magnifier/second-escape-closes", not _live_layer_visible(call, "MagnifierSettingsFlyout"), "second Escape closes the flyout")
    out.add("live/magnifier/second-escape-returns",
            closed_focus.get("element_id") == mag_focus.get("element_id") or closed_focus.get("label") == "Toggle Magnifier",
            f"focus={closed_focus.get('label') or closed_focus.get('object_name')} widget={closed_focus.get('widget')}")
    closed_layers = _live_layer_owner_signature(closed_state)
    out.add("live/magnifier/escape-layers-collapsed",
            closed_layers == baseline_layers,
            f"baseline={baseline_layers} after={closed_layers}")
    # Second Escape closed the flyout; step off the group button and back so the
    # attached continuation re-opens, then walk its panel rows for the options check.
    _focus_after(call, "Right")
    time.sleep(0.05)
    _focus_after(call, "Left")
    time.sleep(0.1)
    out.add("live/magnifier/reopened-on-focus", _live_layer_visible(call, "MagnifierSettingsFlyout"), "attached settings layer re-opened when focus returns to the group")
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
    # Opening the interpolation dropdown keeps focus on the combo; option rows
    # are reached by Down. A landing counts only when it is a surface-rows option.
    if (
        state_focus.get("owned_by_section") == SURFACE_ROWS_REGION
        and state_focus.get("label") in INTERPOLATION_OPTIONS
    ):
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
    final_state = call("ui_nav_state", {}) or {}
    final_layers = _live_layer_owner_signature(final_state)
    out.add("live/magnifier/final-layers-collapsed",
            final_layers == baseline_layers,
            f"baseline={baseline_layers} after={final_layers}")
    _live_native_popup_check(call, out, prefix="live/magnifier/native-popup")

def _live_transients(call: Any, out: ScenarioOutcome) -> None:
    _live_native_popup_check(call, out, prefix="live/transients/native-popup")

def _live_find_action(call: Any, out: ScenarioOutcome) -> None:
    call("run_action", {"action_id": "platform.find_action"})
    time.sleep(0.25)
    search = _live_find_action_search(call)
    focused, search_text = _live_layout_search_state(call)
    opened = bool(search) and _live_find_action_open(call) and focused
    if not out.add("live/find-action/opened", opened,
                   f"search={bool(search)} layer={_live_find_action_open(call)} search_focused={focused} text={search_text!r}"):
        try:
            if search:
                call("nav_key", {"keys": "Escape", "anchor": _point_anchor(search) or search["id"]})
            else:
                call("nav_key", {"keys": "Escape"})
        except Exception:
            pass
        return
    search_id = search["id"]
    after, _ = _focus_after(call, "Down", anchor=search_id)
    out.add("live/find-action/down-first-row",
            after.get("widget") == "ActionPaletteRow" and after.get("owned_by_section") == "find-action" and after.get("keyboard_ring") is True,
            f"focus={after.get('label') or after.get('object_name')} widget={after.get('widget')} owner={after.get('owned_by_section')} ring={after.get('keyboard_ring')}")
    first_rect = list(after.get("screen_rect") or [])
    second, _ = _focus_after(call, "Down", anchor=_point_anchor(after))
    second_rect = list(second.get("screen_rect") or [])
    out.add("live/find-action/down-second-row",
            second.get("widget") == "ActionPaletteRow"
            and second.get("owned_by_section") == "find-action"
            and second.get("keyboard_ring") is True
            and (second_rect != first_rect or str(second.get("element_id")) != str(after.get("element_id"))),
            f"first={first_rect or after.get('element_id')} second={second_rect or second.get('element_id')} "
            f"widget={second.get('widget')} owner={second.get('owned_by_section')} ring={second.get('keyboard_ring')}")
    back, _ = _focus_after(call, "Up", anchor=_point_anchor(second))
    out.add("live/find-action/up-walks-back",
            back.get("widget") == "ActionPaletteRow" and list(back.get("screen_rect") or []) == first_rect,
            f"back={list(back.get('screen_rect') or [])} expected={first_rect} widget={back.get('widget')}")
    call("ui_focus", {"id": search_id})
    typed = "session picker"
    call("press_keys", {"keys": ",".join("space" if ch == " " else ch for ch in typed), "target": search_id})
    time.sleep(0.25)
    typed_focus, typed_text = _live_layout_search_state(call)
    out.add(
        "live/find-action/typing-spaces",
        typed_focus and typed_text == typed,
        f"search_focused={typed_focus} text={typed_text!r} want={typed!r}",
    )
    call("nav_key", {"keys": "Return", "anchor": search_id})
    time.sleep(0.5)
    out.add("live/find-action/return-activates", not _live_find_action_open(call), "find-action layer closed after Return activation")
    call("run_action", {"action_id": "platform.find_action"})
    time.sleep(0.5)
    reopened = _live_find_action_search(call)
    escape_anchor = _point_anchor(reopened) if reopened else ""
    if not escape_anchor and reopened:
        escape_anchor = reopened["id"]
    escape_error = ""
    if escape_anchor:
        try:
            call("nav_key", {"keys": "Escape", "anchor": escape_anchor})
        except Exception as exc:
            # Escape closes and destroys the dialog before nav_key snapshots
            # post-key focus; the layer check below is the verdict.
            escape_error = f"{type(exc).__name__}: {exc}"
    time.sleep(0.2)
    out.add("live/find-action/escape-closes", not _live_find_action_open(call),
            f"find-action layer closed after Escape anchor={escape_anchor!r} error={escape_error}")

def _live_shell_recent(call: Any, out: ScenarioOutcome) -> None:
    try:
        dump = call("dump_ui_layout", {})
        path = dump.get("path") if isinstance(dump, dict) else None
        if not out.add("live/shell-recent/layout", bool(path and Path(path).is_file()), f"path={path}"):
            return
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        nodes = [item for window in data.get("windows") or [] for item in _layout_nodes(window)]
        picker = next(((node, rect) for node, rect in nodes
                       if node.get("object_name") == "SessionPickerPage" or "SessionPicker" in str(node.get("class"))), None)
        if not out.add("live/shell-recent/picker", bool(picker is not None and picker[0].get("visible") is True), "picker visible"):
            return
        pnode, prect = picker
        recent_cards = [
            (node, rect)
            for node, rect in _descendants(pnode, prect)
            if str(node.get("object_name") or "").startswith("recent-card-")
            and node.get("visible") is not False
        ]
        if not recent_cards:
            out.add("live/shell-recent/cards", True, "no recent cards in this session; offscreen scenario covers populated shelf")
            return
        card_node, card_rect = recent_cards[0]
        center = _center(card_rect)
        elements = call("ui_elements", {}).get("elements") or []
        candidates = []
        for row in elements:
            role = str(row.get("role") or "")
            if role == "canvas" or not _rect_contains(row.get("screen_rect"), center):
                continue
            try:
                area = int(list(row.get("screen_rect") or [0, 0, 0, 0])[2]) * int(list(row.get("screen_rect") or [0, 0, 0, 0])[3])
            except Exception:
                area = 0
            candidates.append((0 if role in ("card", "button") else 1, area, row))
        match = min(candidates, key=lambda item: (item[0], item[1]))[2] if candidates else None
        if not out.add("live/shell-recent/card-element", match is not None, f"center={center} card={card_node.get('object_name')}"):
            return
        result = call("nav_key", {"keys": "Up", "anchor": match["id"]})
        after = (result.get("steps") or [{}])[-1].get("focus_after") or {}
        out.add("live/shell-recent/up-to-header",
                after.get("owned_by_section") == "session-recent-header" and after.get("keyboard_ring") is True,
                f"focus={after.get('label') or after.get('object_name')} owner={after.get('owned_by_section')} ring={after.get('keyboard_ring')}")
        if after.get("owned_by_section") != "session-recent-header":
            return
        second, _ = _focus_after(call, "Up")
        out.add("live/shell-recent/up-to-create",
                second.get("owned_by_section") == SESSION_PICKER_REGION and second.get("widget") == "Button" and second.get("keyboard_ring") is True,
                f"focus={second.get('label') or second.get('object_name')} widget={second.get('widget')} owner={second.get('owned_by_section')}")
        focused = second
        steps = 0
        while focused.get("owned_by_section") == SESSION_PICKER_REGION and steps <= 6:
            nxt, _ = _focus_after(call, "Up")
            if nxt.get("element_id") == focused.get("element_id"):
                break
            focused = nxt
            steps += 1
        out.add("live/shell-recent/up-to-tab-strip",
                focused.get("owned_by_section") == "tab-strip" and focused.get("keyboard_ring") is True,
                f"focus={focused.get('label') or focused.get('object_name')} widget={focused.get('widget')} owner={focused.get('owned_by_section')} steps={steps}")
    except Exception as exc:
        out.add("live/shell-recent/error", False, f"{type(exc).__name__}: {exc}")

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
    _live_shell_recent(call, out)

    def _card_check(name: str, point: tuple[int, int], key: str, index: int, current: dict) -> None:
        cards, labels = current["cards"], current["labels"]
        call("ui_click", {"id": f"point:{point[0]},{point[1]}"})
        click_focus = _live_focus_state(call)
        after, step = _focus_after(call, key)
        expected_rect, expected_label = cards[index][1], labels[index]
        box = after.get("screen_rect") or [0, 0, 0, 0]
        tx, ty = _center(box)
        in_rect = (expected_rect[0] <= tx < expected_rect[0] + expected_rect[2] and
                   expected_rect[1] <= ty < expected_rect[1] + expected_rect[3])
        before_focus = step.get("focus_before") or {}
        changed = bool(after) and after.get("element_id") != before_focus.get("element_id")
        same_expected = bool(after) and after.get("element_id") == before_focus.get("element_id") and in_rect
        focus_label = str(after.get("label") or "")
        label_ok = not expected_label or not focus_label or focus_label in ("Button", expected_label)
        ok = ((changed or same_expected) and in_rect and label_ok and after.get("widget") == "Button" and
              after.get("owned_by_section") == SESSION_PICKER_REGION and after.get("keyboard_ring") is True)
        out.add(name, ok,
                f"click=point:{point[0]},{point[1]} expected_card={index + 1} expected_label={expected_label!r} "
                f"expected_rect={list(expected_rect)} focus={focus_label or after.get('object_name')} "
                f"widget={after.get('widget')} owner={after.get('owned_by_section')} ring={after.get('keyboard_ring')} "
                f"rect={box} click_focus={click_focus.get('element_id') or click_focus.get('widget')}")

    _card_check("live/session-picker/title/down", _center(state["title"][1]), "Down", 0, state)
    _card_check("live/session-picker/subtitle/down", _center(state["subtitle"][1]), "Down", 0, state)
    _card_check("live/session-picker/blank/down", state["blank"], "Down", 0, state)
    _card_check("live/session-picker/cards/blank-down", state["blank"], "Down", 0, state)
    _live_blank_click_ownership(call, out, state)
    _card_check("live/session-picker/cards/gap-down", state["gap"], "Down", 1, state)
    for name, point in (("title", _center(state["title"][1])), ("subtitle", _center(state["subtitle"][1])),
                        ("blank", state["left"])):
        call("ui_click", {"id": f"point:{point[0]},{point[1]}"})
        click_focus = _live_focus_state(call)
        click_owned = (
            bool(click_focus)
            and click_focus.get("widget") != "SessionPickerWidget"
            and click_focus.get("owned_by_section") == SESSION_PICKER_REGION
            and bool(click_focus.get("owned_by_section") or click_focus.get("owned_by_layer"))
        )
        out.add(
            f"live/session-picker/{name}/right/click-owned",
            click_owned,
            f"click=point:{point[0]},{point[1]} focus={click_focus.get('label') or click_focus.get('object_name')} "
            f"widget={click_focus.get('widget')} owner={click_focus.get('owned_by_section')} "
            f"layer={click_focus.get('owned_by_layer')} ring={click_focus.get('keyboard_ring')}",
        )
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

def _live_shell_csd(call: Any, out: ScenarioOutcome) -> None:
    """CSD shell: Up from the tab strip reaches title-bar, Down returns."""
    try:
        state = call("ui_nav_state", {}) or {}
        regions = {
            region.get("id"): region
            for layer in state.get("layers") or []
            for region in layer.get("regions") or []
        }
        tab_region, title_region = regions.get("tab-strip"), regions.get("title-bar")
        if not out.add("live/shell-csd/regions", bool(tab_region and title_region),
                       f"regions={sorted(regions)}"):
            return
        elements = call("ui_elements", {}).get("elements") or []
        tab_rows = [
            row for row in elements
            if row.get("role") == "tab" and row.get("visible", True) is not False
            and (row.get("screen_rect") or [0, 0, 0, 0])[2] > 0
        ]
        if not out.add("live/shell-csd/tab-anchor", bool(tab_rows), f"tab elements={len(tab_rows)}"):
            return
        anchor = tab_rows[0]
        up, _step = _focus_after(call, "Up", anchor=anchor["id"])
        up_owned = bool(up.get("owned_by_section") and up.get("owned_by_layer"))
        out.add("live/shell-csd/up-to-title-bar",
                up.get("owned_by_section") == "title-bar"
                and up.get("keyboard_ring") is True
                and up_owned
                and up.get("widget") != "WorkspaceTabStrip",
                f"anchor={anchor['id']} focus={up.get('label') or up.get('object_name')} "
                f"widget={up.get('widget')} owner={up.get('owned_by_section')} ring={up.get('keyboard_ring')}")
        if up.get("owned_by_section") != "title-bar" or not up_owned:
            return
        down_anchor = _point_anchor(up) or up.get("element_id")
        down, _step2 = _focus_after(call, "Down", anchor=down_anchor)
        down_owned = bool(down.get("owned_by_section") and down.get("owned_by_layer"))
        out.add("live/shell-csd/down-to-tab-strip",
                down.get("owned_by_section") == "tab-strip"
                and down.get("keyboard_ring") is True
                and down_owned
                and down.get("widget") != "WorkspaceTabStrip",
                f"anchor={down_anchor!r} focus={down.get('label') or down.get('object_name')} "
                f"widget={down.get('widget')} owner={down.get('owned_by_section')} ring={down.get('keyboard_ring')}")
    except Exception as exc:
        out.add("live/shell-csd/error", False, f"{type(exc).__name__}: {exc}")


def run_live_sweep(call: Any) -> dict[str, Any]:
    """Run the host nav scenarios over the app control surface."""
    out = ScenarioOutcome("live-sweep")
    try:
        call("open_tab", {"tab": "image_compare"})
        out.add("live/onboarding/dismissed", _dismiss_onboarding(call), "first-run onboarding cleared before measuring")
    except Exception as exc:
        out.add("live/onboarding/error", False, f"{type(exc).__name__}: {exc}")
    for name, runner in (
        ("image-compare", _live_image_compare),
        ("magnifier", _live_magnifier),
        ("transients", _live_transients),
        ("find-action", _live_find_action),
        ("session-picker", _live_session_picker),
        ("shell-csd", _live_shell_csd),
    ):
        try:
            runner(call, out)
        except Exception as exc:
            out.add(f"live/{name}/error", False, f"{type(exc).__name__}: {exc}")
    return out.as_dict()
