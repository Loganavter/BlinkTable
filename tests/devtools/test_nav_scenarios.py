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

from core.nav_surfaces import declare_rows_surface, undeclare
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
        for name in ("title", "subtitle", "blank"):
            for key in ("down", "right"):
                assert f"{name}/{key}/target" in names
                assert f"{name}/{key}/ring" in names
                assert f"{name}/{key}/click-origin" in names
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
    handle = declare_rows_surface(
        pane_window, [[pane]], tag="pane-caret", mode="explicit", root=pane_window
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
            return {"ran": True}
        if method == "dump_ui_layout":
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
                rows = {
                    "Down": ("ic.save", "Button", "Save Result", [8, 659, 984, 33]),
                    "Up": ("ic.combo1", "ScrollableComboBox", "Select an image", [42, 47, 454, 33]),
                    "Left": ("ic.color", "ColorSettingsButton", "", [390, 94, 36, 36]),
                    "Right": ("ic.video", "Button", "Export Video", [576, 94, 36, 36]),
                }
                element_id, widget, label, rect = rows[key]
                after = {
                    "element_id": element_id, "widget": widget, "label": label,
                    "owned_by_section": "image-compare",
                    "keyboard_ring": not self.broken_ring, "screen_rect": rect,
                }
                before = {"element_id": "ic.canvas"}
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
                if key == "Right":
                    after = {
                        "element_id": "sp.tabstrip", "widget": "Button",
                        "label": "Open Session Picker",
                        "owned_by_section": "tab-strip", "owned_by_layer": "base",
                        "keyboard_ring": True, "screen_rect": [300, 20, 140, 28],
                    }
                else:
                    after = {
                        "element_id": "sp.card", "widget": "Button",
                        "label": "Image Compare", "owned_by_section": "session-picker",
                        "keyboard_ring": True, "screen_rect": [50, 138, 464, 76],
                    }
                before = {"element_id": "sp.page"}
            return {
                "focus_after": after,
                "steps": [{"key": key, "focus_before": before, "focus_after": after}],
            }
        raise AssertionError(f"unexpected control method {method}")

def _layout_file(tmp_path):
    path = tmp_path / "ui-layout.json"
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
                                "children": [
                                    {
                                        "class": "Text",
                                        "text": "Create a workspace",
                                        "geometry": [48, 40, 300, 40],
                                    },
                                    {
                                        "class": "Text",
                                        "text": "Pick a session type to begin",
                                        "geometry": [48, 90, 300, 24],
                                    },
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
