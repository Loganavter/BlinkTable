"""Host nav scenarios: real session picker, negative controls, live sweep stub."""

from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.nav_surfaces import NavRegion, declare_surface_region, undeclare
from devtools import nav_scenarios
from sli_ui_toolkit.devtools.nav_monkey import NavMonkey, NavScenario
from sli_ui_toolkit.devtools.nav_probe import NavProbe
from sli_ui_toolkit.managers import NavigationManager
from tabs.session_picker.widget import SessionPickerWidget

_PANEL = "tabs.session_picker.recent.panel"


class _PickerSession:
    def __init__(self) -> None:
        self.id = "picker-session"


class _Context:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self._session = _PickerSession()

    def _tr(self, key: str, default: str = "") -> str:
        return default or key

    def call_service(self, name: str, *args, **kwargs):
        self.calls.append((name, args, kwargs))
        if name == "list_session_blueprints":
            return ()
        return None

    def get_active_session(self):
        return self._session


def _empty_recent(monkeypatch) -> None:
    monkeypatch.setattr(f"{_PANEL}.list_recent_projects", lambda **kwargs: [])
    monkeypatch.setattr(f"{_PANEL}.sort_recent_projects", lambda recs, **kwargs: list(recs))
    monkeypatch.setattr(f"{_PANEL}.get_recent_view_mode", lambda **kwargs: "grid")


def _cleanup_picker(widget: SessionPickerWidget) -> None:
    undeclare(widget)
    panel = widget._recent_panel
    if panel is not None:
        undeclare(panel._header)
        undeclare(panel._items)
    widget.close()
    widget.deleteLater()
    QApplication.processEvents()


def test_session_picker_real_widget_scenario(qapp, qtbot, monkeypatch):
    """Click title/subtitle/blank then Down/Right -> ringed create-card Button."""
    from core.navigation_sections import register_picker_page_surface

    _empty_recent(monkeypatch)
    widget = SessionPickerWidget(context=_Context())
    qtbot.addWidget(widget)
    widget.resize(1040, 784)
    widget.show()
    QTest.qWait(60)
    QApplication.setActiveWindow(widget)
    qapp.processEvents()
    NavigationManager.get_instance()
    register_picker_page_surface(widget, root=widget.window() or widget)
    qapp.processEvents()
    try:
        outcome = nav_scenarios.run_session_picker_scenario(qapp, widget, Qt, QTest)
        assert outcome.ok, json.dumps(outcome.as_dict(), indent=2, default=str)
        names = {check.name for check in outcome.checks}
        for case in (
            "title/down",
            "subtitle/down",
            "blank-above/down",
            "gap/down",
            "card1-upper/down",
            "card1-lower/down",
            "blank-left/right",
        ):
            assert f"{case}/target" in names
            assert f"{case}/ring" in names
            assert f"{case}/click-origin" in names
    finally:
        _cleanup_picker(widget)


class _PaneLanding(QPushButton):
    def __init__(self, pane: QScrollArea, parent: QWidget | None = None) -> None:
        super().__init__("Pane landing", parent)
        self.pane = pane

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Right:
            self.pane.setFocus(Qt.FocusReason.TabFocusReason)
            event.accept()
            return
        super().keyPressEvent(event)


class _Ringed(QPushButton):
    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._keyboard_focus = True

    def focusInEvent(self, event) -> None:  # noqa: N802
        super().focusInEvent(event)
        self._keyboard_focus = True


class _Ringless(_Ringed):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Ringless", parent)
        self._keyboard_focus = False

    def focusInEvent(self, event) -> None:  # noqa: N802
        super().focusInEvent(event)
        self._keyboard_focus = False


def _show_window(app: QApplication, window: QWidget) -> None:
    window.resize(360, 260)
    window.show()
    window.activateWindow()
    QApplication.setActiveWindow(window)
    app.processEvents()
    for _ in range(8):
        app.processEvents()


def test_negative_controls_detect_pane_focus_and_ring_missing(qapp):
    """The invariant wiring is non-vacuous: synthetic real defects are caught."""
    pane_window = QWidget()
    layout = QVBoxLayout(pane_window)
    pane = QScrollArea()
    pane.setObjectName("strong_pane")
    pane.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    pane.setFixedHeight(120)
    pane.setWidget(QWidget())
    layout.addWidget(pane)
    landing = _PaneLanding(pane, pane_window)
    layout.addWidget(landing)
    layout.addWidget(_Ringed("other", pane_window))
    _show_window(qapp, pane_window)
    handle = declare_surface_region(
        pane_window,
        NavRegion(id="pane-caret", owner=pane_window, rows=lambda: [[pane]]),
    )
    try:
        landing.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        probe = NavProbe(qapp, pane_window, Qt, QTest)
        probe.quiesce()
        manager = NavigationManager.get_instance()
        manager.note_keyboard_input(int(Qt.Key.Key_Right))
        scenario = NavScenario(probe)
        record = scenario.key("Right")
        kinds = [finding["kind"] for finding in scenario.report().findings]
        assert QApplication.focusWidget() is pane
        assert record["outcome"] == "pane-focus"
        assert "pane-focus" in kinds
        assert scenario.report().ok is False

        landing.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        press = probe.press("Right", source=landing)
        assert press["outcome"] == "pane-focus"

        walk = probe.walk(pane_window, probe.entry_of(pane_window), budget=20)
        assert walk.total == 2, walk.summary()
        assert not walk.ok
        assert "pane-focus" in [finding[0] for finding in walk.findings]
        assert pane not in NavMonkey(probe, root=pane_window).discover_targets()

        landing.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        monkey_report = NavMonkey(
            probe, root=pane_window, actions=("Right",)
        ).run(seed=1, steps=1)
        assert not monkey_report.ok
        assert "pane-focus" in [finding["kind"] for finding in monkey_report.findings]
    finally:
        undeclare(pane_window)
        pane_window.close()
        pane_window.deleteLater()
        qapp.processEvents()

    ring_window = QWidget()
    layout = QVBoxLayout(ring_window)
    ringed = _Ringed("Ringed", ring_window)
    ringless = _Ringless(ring_window)
    layout.addWidget(ringed)
    layout.addWidget(ringless)
    _show_window(qapp, ring_window)
    try:
        ringed.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        probe = NavProbe(qapp, ring_window, Qt, QTest)
        probe.quiesce()
        manager = NavigationManager.get_instance()
        manager.note_keyboard_input(int(Qt.Key.Key_Right))
        scenario = NavScenario(probe)
        record = scenario.key("Right")
        kinds = [finding["kind"] for finding in scenario.report().findings]
        assert QApplication.focusWidget() is ringless
        assert record["outcome"] == "ring-missing"
        assert "ring-missing" in kinds
        assert scenario.report().ok is False

        ringed.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        press = probe.press("Right", source=ringed)
        assert press["outcome"] == "ring-missing"

        ringed.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        monkey_report = NavMonkey(
            probe, root=ring_window, actions=("Right",)
        ).run(seed=1, steps=1)
        assert not monkey_report.ok
        assert "ring-missing" in [finding["kind"] for finding in monkey_report.findings]
    finally:
        ring_window.close()
        ring_window.deleteLater()
        qapp.processEvents()


class _LiveCallDouble:
    """Control-surface double for run_live_sweep; state follows each verb."""

    def __init__(self, layout_path) -> None:
        self.layout_path = layout_path
        self.calls: list[tuple[str, dict]] = []
        self.context = "none"
        self.stage = "none"
        self.options_open = False
        self.magnifier_index = 0
        self.option_index = 0
        self.option_label = "Nearest Neighbor"
        self.broken_ring = False
        self.onboarding_clicks = 1
        self.element_roles: set = set()
        self.session_point = None
        self.session_focus = {"element_id": "sp.page", "widget": "SessionPickerWidget"}
        self.old_center_heuristic = False
        self.canvas_off_band_jump = False
        self._session_cards_cache = None
        self.picker_open = False
        self._picker_opened_once = False
        self.reopen_picker = True
        self.deferred_activation_closes_picker = True
        self.close_picker_before_right = False
        self._right_closed_once = False
        self.pending_card_close = False
        self._layout_doc = json.loads(self.layout_path.read_text(encoding="utf-8"))

    def _apply_picker_visibility(self):
        doc = json.loads(json.dumps(self._layout_doc))

        def _visit(node):
            if node.get("object_name") == "SessionPickerPage":
                node["visible"] = self.picker_open
            for child in node.get("children") or []:
                _visit(child)

        for window in doc.get("windows") or []:
            _visit(window)
        self.layout_path.write_text(json.dumps(doc), encoding="utf-8")

    def _session_cards(self):
        if self._session_cards_cache is None:
            data = self._layout_doc
            nodes = [item for window in data.get("windows") or []
                     for item in nav_scenarios._layout_nodes(window)]
            picker = next(((node, rect) for node, rect in nodes
                           if node.get("object_name") == "SessionPickerPage"), None)
            cards = []
            if picker is not None:
                pnode, prect = picker
                cards = [
                    (str(node.get("text") or f"Card {index + 1}"), rect)
                    for index, (node, rect) in enumerate(
                        item for item in nav_scenarios._descendants(pnode, prect)
                        if item[0].get("class") == "Button" and item[0].get("visible") is not False
                        and item[1][2] >= max(80, prect[2] // 2) and item[1][3] >= 40
                    )
                ]
                cards.sort(key=lambda item: (item[1][1], item[1][0]))
            self._session_cards_cache = cards
        return self._session_cards_cache

    def _session_card_row(self, index: int) -> dict:
        label, rect = self._session_cards()[index]
        return {
            "element_id": f"sp.card-{index}",
            "widget": "Button",
            "label": label,
            "owned_by_section": "session-picker",
            "keyboard_ring": not self.broken_ring,
            "screen_rect": list(rect),
        }

    def _session_down_index(self) -> int | None:
        cards = self._session_cards()
        if not cards:
            return None
        px, py = self.session_point or (0, 0)
        candidates = [
            (index, label, rect)
            for index, (label, rect) in enumerate(cards)
            if rect[1] >= py
        ]
        if self.old_center_heuristic:
            centers = [
                (index, label, rect)
                for index, (label, rect) in enumerate(cards)
                if rect[1] + rect[3] // 2 > py
            ]
            if not centers:
                return None
            centers.sort(key=lambda item: (
                abs(item[2][1] + item[2][3] // 2 - py), item[0]))
            chosen = centers[0][0]
            return min(chosen + 1, len(cards) - 1)
        if not candidates:
            return None
        candidates.sort(key=lambda item: (
            0 if item[2][0] <= px < item[2][0] + item[2][2] else 1,
            item[2][1] - py,
            abs(item[2][0] + item[2][2] // 2 - px),
            item[0],
        ))
        return candidates[0][0]

    def _elements(self):
        rows = [
            {"id": "ic.canvas", "role": "canvas", "label": "", "screen_rect": [0, 150, 1000, 464]},
            {
                "id": "ic.mag",
                "role": "button",
                "label": "Toggle Magnifier",
                "action_id": "image_compare.magnifier.enabled",
                "screen_rect": [500, 96, 36, 36],
            },
        ]
        if self.onboarding_clicks > 0:
            rows.append({"id": "onb.start", "role": "button", "label": "Get Started"})
        return rows

    def _option_row(self, index: int, element_id: str):
        label = nav_scenarios.INTERPOLATION_OPTIONS[index]
        return {
            "element_id": element_id,
            "widget": "_SimpleRow",
            "label": label,
            "owned_by_section": "surface-rows",
            "keyboard_ring": True,
            "screen_rect": [450, 240 + index * 34, 160, 32],
        }

    def __call__(self, method: str, params: dict | None = None):
        params = dict(params or {})
        self.calls.append((method, params))
        if method == "open_tab":
            self.stage = "image_compare"
            self.context = "none"
            return {"launched": False, "reused": True}
        if method == "run_action":
            if params.get("action_id") == "workspace.open_session_picker":
                self.stage = "session_picker"
                self.context = "none"
                if self._picker_opened_once and not self.reopen_picker:
                    self.picker_open = False
                else:
                    self.picker_open = True
                self._picker_opened_once = True
                self.pending_card_close = False
                self._apply_picker_visibility()
            return {"ran": True}
        if method == "dump_ui_layout":
            self._apply_picker_visibility()
            return {"path": str(self.layout_path)}
        if method == "ui_elements":
            rows = self._elements()
            self.element_roles.update(str(row.get("role")) for row in rows)
            return {"elements": rows, "total": len(rows)}
        if method == "ui_click":
            target = params.get("id", "")
            if target == "onb.start":
                self.onboarding_clicks = max(0, self.onboarding_clicks - 1)
            elif str(target).startswith("point:"):
                self.context = "canvas" if self.stage == "image_compare" else "session"
                if self.context == "session":
                    x, y = (int(part) for part in str(target)[6:].split(",", 1))
                    self.session_point = (x, y)
                    inside = next((index for index, (_label, rect) in enumerate(self._session_cards())
                                   if rect[0] <= x < rect[0] + rect[2]
                                   and rect[1] <= y < rect[1] + rect[3]), None)
                    self.pending_card_close = bool(
                        inside is not None and self.deferred_activation_closes_picker
                    )
                    self.session_focus = (self._session_card_row(inside) if inside is not None
                                          else {"element_id": "sp.page", "widget": "SessionPickerWidget"})
            return {"clicked": True, "id": target}
        if method == "ui_focus":
            self.context = "magnifier"
            self.magnifier_index = 0
            return {"focused": True, "id": params.get("id")}
        if method == "ui_nav_state":
            if self.options_open:
                focus = self._option_row(self.option_index, f"ic.option-{self.option_index}")
                focus["element_id"] = f"ic.option-{self.option_index}"
            else:
                focus = {}
            return {"focus": focus, "modality": {"last_input_was_keyboard": True}}
        if method == "nav_key":
            key = params.get("keys", "Down")
            if key == "Escape":
                self.options_open = False
                if self.context == "options":
                    self.context = "magnifier"
                after = {
                    "element_id": "ic.interp", "widget": "ScrollableComboBox",
                    "label": "Nearest Neighbor", "owned_by_section": "magnifier-settings",
                    "keyboard_ring": True, "screen_rect": [450, 300, 160, 33],
                }
                return {"focus_after": after,
                        "steps": [{"key": key, "focus_before": after, "focus_after": after}]}
            if self.context == "canvas":
                before = {"element_id": "ic.canvas"}
                if key in ("Left", "Right"):
                    if self.canvas_off_band_jump:
                        after = {
                            "element_id": "tb.minimize", "widget": "CustomTitleBarButton",
                            "label": "Minimize", "owned_by_section": "title-bar",
                            "keyboard_ring": True, "screen_rect": [1500, 8, 46, 36],
                        }
                    else:
                        after = {
                            "element_id": "ic.canvas", "widget": "CanvasWidget",
                            "label": "", "owned_by_section": None,
                            "keyboard_ring": False, "screen_rect": [0, 150, 1000, 464],
                        }
                else:
                    rows = {
                        "Down": ("ic.save", "Button", "Save Result", [8, 659, 984, 33]),
                        "Up": ("ic.combo1", "ScrollableComboBox", "Select an image", [42, 47, 454, 33]),
                    }
                    element_id, widget, label, rect = rows[key]
                    after = {
                        "element_id": element_id, "widget": widget, "label": label,
                        "owned_by_section": "image-compare",
                        "keyboard_ring": not self.broken_ring, "screen_rect": rect,
                    }
            elif self.context == "magnifier":
                if key == "Enter":
                    self.options_open = True
                    self.context = "options"
                    self.option_index = 0
                    after = self._option_row(0, "ic.option-0")
                    before = {"element_id": "ic.interp"}
                else:
                    rows = [
                        ("ic.slider-size", "ValueSlider", ""),
                        ("ic.slider-capture", "ValueSlider", ""),
                        ("ic.slider-speed", "ValueSlider", ""),
                        ("ic.interp", "ScrollableComboBox", "Nearest Neighbor"),
                    ]
                    element_id, widget, label = rows[self.magnifier_index]
                    self.magnifier_index += 1
                    after = {
                        "element_id": element_id, "widget": widget, "label": label,
                        "owned_by_section": "magnifier-settings", "keyboard_ring": True,
                        "screen_rect": [450, 180 + self.magnifier_index * 34, 160, 32],
                    }
                    before = {"element_id": "ic.mag"}
            elif self.context == "options":
                self.option_index = min(
                    self.option_index + 1, len(nav_scenarios.INTERPOLATION_OPTIONS) - 1
                )
                self.option_label = nav_scenarios.INTERPOLATION_OPTIONS[self.option_index]
                after = self._option_row(self.option_index, f"ic.option-{self.option_index}")
                before = {"element_id": "ic.interp"}
            else:
                before = dict(self.session_focus)
                if not self.picker_open or (
                    key == "Right" and self.close_picker_before_right and not self._right_closed_once
                ):
                    if key == "Right":
                        self._right_closed_once = True
                        self.picker_open = False
                        self._apply_picker_visibility()
                    before = {"element_id": "main.window"}
                    after = {
                        "element_id": "main.window", "widget": "ImageCompareWidget",
                        "label": "", "owned_by_section": None, "owned_by_layer": None,
                        "keyboard_ring": None, "screen_rect": [0, 0, 1000, 700],
                    }
                else:
                    if key == "Down":
                        index = self._session_down_index()
                        after = self._session_card_row(index) if index is not None else dict(before)
                    elif key == "Right":
                        px, py = self.session_point or (0, 0)
                        cards = self._session_cards()
                        candidates = [
                            (index, label, rect)
                            for index, (label, rect) in enumerate(cards)
                            if rect[0] >= px
                        ]
                        if candidates:
                            candidates.sort(key=lambda item: (
                                0 if item[2][1] <= py < item[2][1] + item[2][3] else 1,
                                item[2][0] - px,
                                abs(item[2][1] + item[2][3] // 2 - py),
                                item[0],
                            ))
                            after = self._session_card_row(candidates[0][0])
                        else:
                            after = {
                                "element_id": "sp.tabstrip", "widget": "Button",
                                "label": "Open Session Picker",
                                "owned_by_section": "tab-strip", "owned_by_layer": "base",
                                "keyboard_ring": True, "screen_rect": [600, 20, 140, 28],
                            }
                    else:
                        after = dict(before)
                    if key == "Down" and self.pending_card_close:
                        self.pending_card_close = False
                        self.picker_open = False
                        self._apply_picker_visibility()
                self.session_focus = dict(after)
            return {
                "focus_after": after,
                "steps": [{"key": key, "focus_before": before, "focus_after": after}],
            }
        raise AssertionError(f"unexpected control method {method}")

def _layout_file(tmp_path):
    path = tmp_path / "ui-layout.json"
    cards = [
        ("Image Compare", 0),
        ("Image Gallery", 86),
        ("Multi Compare", 172),
    ]
    path.write_text(
        json.dumps(
            {
                "windows": [
                    {
                        "class": "MainWindow",
                        "geometry": [0, 0, 1040, 784],
                        "children": [
                            {
                                "class": "SessionPickerWidget",
                                "object_name": "SessionPickerPage",
                                "geometry": [0, 0, 1040, 784],
                                "visible": True,
                                "children": [
                                    {
                                        "class": "OverlayScrollArea",
                                        "geometry": [0, 0, 1040, 784],
                                        "children": [
                                            {
                                                "class": "_OpaqueFillWidget",
                                                "geometry": [0, 0, 1040, 784],
                                                "children": [
                                                    {
                                                        "class": "Text",
                                                        "text": "Create a workspace",
                                                        "geometry": [48, 40, 944, 36],
                                                    },
                                                    {
                                                        "class": "Text",
                                                        "text": "Pick a session type to begin",
                                                        "geometry": [48, 96, 944, 20],
                                                    },
                                                    {
                                                        "class": "_OpaqueFillWidget",
                                                        "geometry": [48, 136, 944, 248],
                                                        "children": [
                                                            {
                                                                "class": "Button",
                                                                "text": label,
                                                                "geometry": [0, y, 944, 76],
                                                            }
                                                            for label, y in cards
                                                        ],
                                                    },
                                                ],
                                            }
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    return path


def test_live_sweep_helper_with_stub_control_surface(tmp_path):
    double = _LiveCallDouble(_layout_file(tmp_path))
    result = nav_scenarios.run_live_sweep(double)
    assert result["ok"], json.dumps(result, indent=2, default=str)
    names = {check["name"] for check in result["checks"]}
    assert "live/onboarding/dismissed" in names
    assert "live/image-compare/down" in names
    assert "live/magnifier/option-order" in names
    assert "live/magnifier/option-4" in names
    assert "live/session-picker/blank/down" in names
    methods = [method for method, _params in double.calls]
    assert "open_tab" in methods
    assert "ui_click" in methods
    assert "nav_key" in methods
    assert "ui_nav_state" in methods
    assert "dump_ui_layout" in methods
    assert ("ui_click", {"id": "onb.start"}) in double.calls
    clicks = [params for method, params in double.calls if method == "ui_click"]
    assert any(str(params.get("id", "")).startswith("point:") for params in clicks)


def test_live_sweep_keyboard_options_without_ui_elements_combo_rows(tmp_path):
    double = _LiveCallDouble(_layout_file(tmp_path))
    double.onboarding_clicks = 2
    result = nav_scenarios.run_live_sweep(double)
    assert result["ok"], json.dumps(result, indent=2, default=str)
    assert not (double.element_roles & {"input", "menu-row"})
    assert ("nav_key", {"keys": "Enter"}) in double.calls
    assert sum(1 for call in double.calls if call == ("ui_click", {"id": "onb.start"})) == 2
    by_name = {check["name"]: check for check in result["checks"]}
    assert by_name["live/magnifier/options"]["ok"]
    assert by_name["live/magnifier/option-order"]["ok"]
    assert by_name["live/session-picker/title/right"]["ok"]


def test_live_sweep_detects_ringless_landing(tmp_path):
    double = _LiveCallDouble(_layout_file(tmp_path))
    double.broken_ring = True
    result = nav_scenarios.run_live_sweep(double)
    assert result["ok"] is False
    failed = [check["name"] for check in result["checks"] if not check["ok"]]
    assert "live/image-compare/down" in failed
    assert "live/magnifier/down-0" not in failed


def test_live_sweep_rejects_off_band_canvas_jump(tmp_path):
    double = _LiveCallDouble(_layout_file(tmp_path))
    double.canvas_off_band_jump = True
    result = nav_scenarios.run_live_sweep(double)
    assert result["ok"] is False
    failed = [check["name"] for check in result["checks"] if not check["ok"]]
    assert "live/image-compare/left" in failed
    assert "live/image-compare/right" in failed


def test_live_sweep_session_picker_geometry_points_and_labels(tmp_path):
    double = _LiveCallDouble(_layout_file(tmp_path))
    result = nav_scenarios.run_live_sweep(double)
    assert result["ok"], json.dumps(result, indent=2, default=str)
    by_name = {check["name"]: check for check in result["checks"]}
    for name in (
        "live/session-picker/cards/blank-down",
        "live/session-picker/cards/gap-down",
        "live/session-picker/cards/upper-down",
        "live/session-picker/cards/lower-down",
    ):
        assert name in by_name, name
        assert by_name[name]["ok"], by_name[name]
    assert "expected_card=1 expected_label='Image Compare'" in by_name["live/session-picker/cards/blank-down"]["detail"]
    assert "expected_card=2 expected_label='Image Gallery'" in by_name["live/session-picker/cards/gap-down"]["detail"]
    click_points = [
        params["id"] for method, params in double.calls
        if method == "ui_click" and str(params.get("id", "")).startswith("point:")
    ]
    assert "point:520,126" in click_points  # blank above cards
    assert "point:520,217" in click_points  # gap between card1 and card2
    assert "point:520,155" in click_points  # card1 upper quarter
    assert "point:520,193" in click_points  # card1 lower quarter (below center 174)
    assert "point:36,174" in click_points  # blank left of the card column


def test_live_sweep_runs_right_checks_before_card_activation_and_reopens(tmp_path):
    double = _LiveCallDouble(_layout_file(tmp_path))
    result = nav_scenarios.run_live_sweep(double)
    assert result["ok"], json.dumps(result, indent=2, default=str)
    calls = double.calls
    open_calls = [
        index for index, (method, params) in enumerate(calls)
        if method == "run_action"
        and params.get("action_id") == "workspace.open_session_picker"
    ]
    right_calls = [
        index for index, (method, params) in enumerate(calls)
        if method == "nav_key" and params.get("keys") == "Right"
    ]
    upper_index = next(
        index for index, (method, params) in enumerate(calls)
        if method == "ui_click" and params.get("id") == "point:520,155"
    )
    lower_index = next(
        index for index, (method, params) in enumerate(calls)
        if method == "ui_click" and params.get("id") == "point:520,193"
    )
    session_right_calls = [index for index in right_calls if index > open_calls[0]]
    assert len(open_calls) >= 2
    assert len(session_right_calls) == 3
    assert max(session_right_calls) < upper_index < lower_index
    assert open_calls[1] > upper_index
    by_name = {check["name"]: check for check in result["checks"]}
    for name in (
        "live/session-picker/visible",
        "live/session-picker/reopened/layout",
        "live/session-picker/reopened/visible",
        "live/session-picker/reopened/texts",
        "live/session-picker/reopened/cards",
    ):
        assert name in by_name and by_name[name]["ok"], (name, by_name.get(name))


def test_live_sweep_fails_when_deferred_card_activation_leaves_picker_closed(tmp_path):
    double = _LiveCallDouble(_layout_file(tmp_path))
    double.reopen_picker = False
    result = nav_scenarios.run_live_sweep(double)
    assert result["ok"] is False
    failed = [check["name"] for check in result["checks"] if not check["ok"]]
    assert "live/session-picker/reopened/visible" in failed
    assert "live/session-picker/cards/lower-down" in failed
    assert double.picker_open is False
    by_name = {check["name"]: check for check in result["checks"]}
    assert by_name["live/session-picker/cards/upper-down"]["ok"]
    assert by_name["live/session-picker/title/right"]["ok"]


def test_live_sweep_fails_right_checks_when_picker_closed_and_focus_escaped(tmp_path):
    double = _LiveCallDouble(_layout_file(tmp_path))
    double.close_picker_before_right = True
    result = nav_scenarios.run_live_sweep(double)
    assert result["ok"] is False
    failed = [check["name"] for check in result["checks"] if not check["ok"]]
    for name in (
        "live/session-picker/title/right",
        "live/session-picker/subtitle/right",
        "live/session-picker/blank/right",
    ):
        assert name in failed
    by_name = {check["name"]: check for check in result["checks"]}
    assert "ImageCompareWidget" in by_name["live/session-picker/title/right"]["detail"]
    assert "picker_open=" in by_name["live/session-picker/title/right"]["detail"]


def test_live_sweep_fails_when_old_center_heuristic_lands_wrong_card(tmp_path):
    double = _LiveCallDouble(_layout_file(tmp_path))
    double.old_center_heuristic = True
    result = nav_scenarios.run_live_sweep(double)
    assert result["ok"] is False
    failed = [check["name"] for check in result["checks"] if not check["ok"]]
    assert "live/session-picker/cards/blank-down" in failed
    assert "live/session-picker/cards/gap-down" in failed
    assert "live/session-picker/cards/lower-down" in failed
    by_name = {check["name"]: check for check in result["checks"]}
    assert "expected_card=1 expected_label='Image Compare'" in by_name["live/session-picker/cards/blank-down"]["detail"]
    assert "focus=Image Gallery" in by_name["live/session-picker/cards/blank-down"]["detail"]
