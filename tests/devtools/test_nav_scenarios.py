"""Host nav scenarios: real session picker, negative controls, live sweep stub."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QPoint, Qt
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
            assert f"{case}/click-violations" in names
            assert f"{case}/click-owned" in names
            by_name = {check.name: check for check in outcome.checks}
            assert by_name[f"{case}/click-violations"].ok, by_name[f"{case}/click-violations"].detail
            assert by_name[f"{case}/click-owned"].ok, by_name[f"{case}/click-owned"].detail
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
        self.option_focus = False
        self.option_index = 0
        self.option_label = "Nearest Neighbor"
        self.broken_ring = False
        self.onboarding_clicks = 1
        self.element_roles: set = set()
        self.session_point = None
        self.session_focus = {"element_id": "sp.page", "widget": "SessionPickerWidget"}
        self.blank_click_unowned = False
        self.native_popup_window = False
        self.magnifier_transient_after_close = False
        self.magnifier_transient_layer_polls = 0
        self.magnifier_transient_layer_seen = 0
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
        # Find Action state
        self.fa_open = False
        self.fa_query = ""
        self.fa_focus = "search"
        # Magnifier continuation state
        self.mag_toolbar_index = 1
        self.mag_flyout_open = False
        self.panel_index = 0
        self.slider_value = 50
        self.slider_entry = 50
        self.slider_editing = False
        # Assembled shell recent-shelf state
        self.shell_active = False
        self.shell_stage = None
        # Negative-control switches (falsifiability of the live checks)
        self.find_action_no_focus_move = False
        self.find_action_no_ring = False
        self.find_action_drop_spaces = False
        self.find_action_return_noop = False
        self.find_action_escape_noop = False
        self.magnifier_left_to_panel = False
        self.magnifier_left_hides_flyout = False
        self.magnifier_no_reopen_on_focus = False
        self.slider_no_revert = False
        self.slider_escape_closes_flyout = False
        self.second_escape_keeps_flyout = False
        self.shell_stuck_on_create = False
        self.magnifier_layer_leak = False
        # Assembled shell CSD title-bar/tab-strip state
        self.shell_csd_stage = None
        self.shell_csd_no_up = False
        self.shell_csd_unowned = False
        self._layout_doc = json.loads(self.layout_path.read_text(encoding="utf-8"))

    def _apply_picker_visibility(self):
        doc = json.loads(json.dumps(self._layout_doc))

        def _visit(node):
            if node.get("object_name") == "SessionPickerPage":
                node["visible"] = self.picker_open
            if node.get("object_name") == "ic.slider-size":
                node["range"] = {"value": self.slider_value, "min": 0, "max": 100}
                node["has_focus"] = bool(
                    self.mag_flyout_open
                    and self.context == "magnifier_panel"
                    and self.panel_index == 0
                )
            for child in node.get("children") or []:
                _visit(child)

        for window in doc.get("windows") or []:
            _visit(window)
        doc["windows"] = [
            window for window in doc.get("windows") or []
            if window.get("object_name") != "FindActionDialog"
        ]
        if self.fa_open:
            doc["windows"].append(
                {
                    "class": "FindActionDialog",
                    "object_name": "FindActionDialog",
                    "geometry": [200, 80, 560, 420],
                    "visible": True,
                    "children": [
                        {
                            "class": "CustomLineEdit",
                            "object_name": "palette-search",
                            "geometry": [20, 40, 520, 32],
                            "visible": True,
                            "has_focus": self.fa_focus == "search",
                            "state": {"text": self.fa_query, "placeholder": "Search actions…"},
                        }
                    ],
                }
            )
        if self.native_popup_window:
            doc.setdefault("windows", []).append(
                {
                    "class": "QTipLabel",
                    "object_name": "qtooltip",
                    "geometry": [10, 10, 40, 20],
                    "visible": True,
                    "children": [],
                }
            )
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
            "owned_by_layer": "base",
            "keyboard_ring": not self.broken_ring,
            "screen_rect": list(rect),
        }

    def _nearest_session_card(self, point: tuple[int, int]) -> int:
        cards = self._session_cards()
        if not cards:
            return 0
        px, py = point
        return min(
            range(len(cards)),
            key=lambda index: (
                (cards[index][1][0] + cards[index][1][2] // 2 - px) ** 2
                + (cards[index][1][1] + cards[index][1][3] // 2 - py) ** 2,
                index,
            ),
        )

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

    def _toolbar_row(self, index: int | None = None) -> dict:
        rows = [
            {"element_id": "ic.toolbar-prev", "widget": "Button", "label": "Image 1",
             "owned_by_section": "image-compare", "owned_by_layer": "base",
             "keyboard_ring": True, "screen_rect": [440, 96, 36, 36]},
            {"element_id": "ic.mag", "widget": "Button", "label": "Toggle Magnifier",
             "owned_by_section": "image-compare", "owned_by_layer": "base",
             "keyboard_ring": True, "screen_rect": [500, 96, 36, 36]},
            {"element_id": "ic.toolbar-next", "widget": "Button", "label": "Guides",
             "owned_by_section": "image-compare", "owned_by_layer": "base",
             "keyboard_ring": True, "screen_rect": [560, 96, 36, 36]},
        ]
        return dict(rows[self.mag_toolbar_index if index is None else index])

    def _panel_row(self, index: int | None = None) -> dict:
        rows = [
            ("ic.slider-size", "ValueSlider", "", [450, 180, 160, 32]),
            ("ic.slider-capture", "ValueSlider", "", [450, 214, 160, 32]),
            ("ic.slider-speed", "ValueSlider", "", [450, 248, 160, 32]),
            ("ic.interp", "ScrollableComboBox", "Nearest Neighbor", [450, 282, 160, 33]),
        ]
        element_id, widget, label, rect = rows[self.panel_index if index is None else index]
        return {
            "element_id": element_id, "widget": widget, "label": label,
            "owned_by_section": "magnifier-settings", "owned_by_layer": "flyout",
            "keyboard_ring": True, "screen_rect": list(rect),
        }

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

    def _fa_focus_row(self) -> dict:
        if self.fa_focus == "search":
            return {
                "element_id": "fa.search", "widget": "CustomLineEdit",
                "object_name": "palette-search", "label": self.fa_query,
                "owned_by_section": "find-action", "owned_by_layer": "base",
                "keyboard_ring": False, "screen_rect": [200, 100, 300, 30],
            }
        index = 1 if self.fa_focus == "row1" else 0
        return {
            "element_id": f"fa.row-{index}", "widget": "ActionPaletteRow",
            "object_name": "", "label": f"Action {index}",
            "owned_by_section": "find-action", "owned_by_layer": "base",
            "keyboard_ring": not self.find_action_no_ring,
            "screen_rect": [200, 150 + index * 48, 300, 44],
        }

    def _shell_row(self, stage: str | None = None) -> dict:
        stage = self.shell_stage if stage is None else stage
        if stage == "recent":
            return {
                "element_id": "sp.recent-0", "widget": "Button", "label": "recent0",
                "owned_by_section": "session-recent-items", "owned_by_layer": "base",
                "keyboard_ring": True, "screen_rect": [48, 500, 300, 120],
            }
        if stage == "header":
            return {
                "element_id": "sp.header-0", "widget": "Button", "label": "Date modified",
                "owned_by_section": "session-recent-header", "owned_by_layer": "base",
                "keyboard_ring": True, "screen_rect": [600, 420, 100, 28],
            }
        if stage == "tabstrip":
            return {
                "element_id": "sp.tabstrip", "widget": "Button",
                "label": "Open Session Picker",
                "owned_by_section": "tab-strip", "owned_by_layer": "base",
                "keyboard_ring": True, "screen_rect": [600, 20, 140, 28],
            }
        if stage and stage.startswith("create-"):
            index = int(stage.split("-", 1)[1])
            return self._session_card_row(index)
        return {}

    def _shell_csd_row(self) -> dict:
        if self.shell_csd_stage == "titlebar":
            return {
                "element_id": "shell.titlebar-min", "widget": "CustomTitleBarButton",
                "label": "Minimize", "owned_by_section": "title-bar", "owned_by_layer": "base",
                "keyboard_ring": True, "screen_rect": [920, 8, 46, 36],
            }
        if self.shell_csd_stage == "unowned":
            return {
                "element_id": "shell.parent", "widget": "WorkspaceTabStrip",
                "label": "", "owned_by_section": None, "owned_by_layer": None,
                "keyboard_ring": None, "screen_rect": [0, 0, 1000, 700],
            }
        return {
            "element_id": "shell.tabstrip-tab", "widget": "_AdaptiveTabBar",
            "label": "Session Picker", "owned_by_section": "tab-strip", "owned_by_layer": "base",
            "keyboard_ring": True, "screen_rect": [8, 44, 140, 28],
        }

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
            {"id": "sp.recent-0", "role": "card", "label": "recent0", "screen_rect": [48, 500, 300, 120]},
            {"id": "shell.tab-0", "role": "tab", "label": "Session Picker", "screen_rect": [8, 44, 140, 28]},
        ]
        if self.fa_open:
            rows.append(
                {
                    "id": "fa.search",
                    "role": "input",
                    "label": "",
                    "window": "FindActionDialog",
                    "visible": True,
                    "properties": {"custom-line-edit": True},
                    "screen_rect": [220, 120, 520, 32],
                }
            )
        if self.onboarding_clicks > 0:
            rows.append({"id": "onb.start", "role": "button", "label": "Get Started"})
        for row in rows:
            rect = list(row.get("screen_rect") or [0, 0, 0, 0])
            row.setdefault("rect", [0, 0, rect[2], rect[3]])
            row.setdefault("window", "MainWindow")
            row.setdefault("owner_tab", None)
            row.setdefault("action_id", None)
            row.setdefault("enabled", True)
            row.setdefault("visible", True)
            row.setdefault("properties", {})
        return rows

    def _close_find_action(self, after_row: dict | None = None) -> dict:
        self.fa_open = False
        self.fa_focus = "search"
        after = after_row or {
            "element_id": "main.window", "widget": "Window", "label": "",
            "owned_by_section": None, "owned_by_layer": None,
            "keyboard_ring": None, "screen_rect": [0, 0, 1000, 700],
        }
        return after

    def __call__(self, method: str, params: dict | None = None):
        params = dict(params or {})
        self.calls.append((method, params))
        if method == "open_tab":
            self.stage = "image_compare"
            self.context = "none"
            return {"launched": False, "reused": True}
        if method == "run_action":
            action_id = params.get("action_id")
            if action_id == "platform.find_action":
                self.fa_open = True
                self.fa_query = ""
                self.fa_focus = "search"
            elif action_id == "workspace.open_session_picker":
                self.stage = "session_picker"
                self.context = "none"
                self.shell_active = False
                self.shell_stage = None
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
        if method == "press_keys":
            keys = str(params.get("keys") or "")
            tokens = [token.strip() for token in keys.split(",") if token.strip()]
            if self.fa_open:
                text = "".join(" " if token.lower() == "space" else token for token in tokens)
                if self.find_action_drop_spaces:
                    text = text.replace(" ", "")
                self.fa_query += text
                self.fa_focus = "search"
            return {"pressed": tokens, "count": len(tokens), "activated": False, "focus_is_ours": True}
        if method == "ui_click":
            target = params.get("id", "")
            if target == "onb.start":
                self.onboarding_clicks = max(0, self.onboarding_clicks - 1)
            elif str(target).startswith("point:"):
                self.shell_active = False
                self.shell_stage = None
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
                    if inside is not None:
                        self.session_focus = self._session_card_row(inside)
                    elif self.blank_click_unowned:
                        self.session_focus = {
                            "element_id": "sp.page", "widget": "SessionPickerWidget",
                            "owned_by_section": None, "owned_by_layer": None,
                            "keyboard_ring": None,
                        }
                    else:
                        self.session_focus = self._session_card_row(
                            self._nearest_session_card((x, y))
                        )
            return {"clicked": True, "id": target}
        if method == "ui_focus":
            target = params.get("id")
            if self.fa_open and target == "fa.search":
                self.fa_focus = "search"
                return {"focused": True, "id": target}
            self.context = "magnifier_toolbar"
            self.mag_toolbar_index = 1
            self.mag_flyout_open = True
            self.options_open = False
            return {"focused": True, "id": target}
        if method == "ui_nav_state":
            layers: list[dict] = []
            layers.append({
                "owner": "MainWindow", "visible": True,
                "regions": [
                    {"id": "title-bar", "edges": {"down": "tab-strip"}},
                    {"id": "tab-strip", "edges": {"left": "wrap", "right": "wrap", "up": "title-bar"}},
                ],
            })
            if self.shell_csd_stage is not None:
                focus = self._shell_csd_row()
            elif self.fa_open:
                focus = self._fa_focus_row()
                layers.append({
                    "owner": "FindActionDialog", "visible": True,
                    "regions": [{"id": "find-action"}],
                })
            elif self.shell_active and self.shell_stage:
                focus = self._shell_row()
            elif self.options_open:
                focus = (
                    self._option_row(self.option_index, f"ic.option-{self.option_index}")
                    if self.option_focus
                    else self._panel_row(3)
                )
                focus["element_id"] = (
                    f"ic.option-{self.option_index}" if self.option_focus else "ic.interp"
                )
            elif self.context == "magnifier_panel":
                focus = self._panel_row()
            elif self.context == "magnifier_toolbar":
                focus = self._toolbar_row()
            elif self.context == "session":
                focus = dict(self.session_focus)
            else:
                focus = {}
            if self.mag_flyout_open or (
                self.magnifier_layer_leak
                and self.context in ("magnifier_panel", "magnifier_toolbar", "options")
            ):
                layers.append({
                    "owner": "MagnifierSettingsFlyout", "visible": True,
                    "regions": [{"id": "magnifier-settings"}],
                })
            if self.magnifier_transient_layer_polls > 0:
                layers.append({
                    "owner": "_ScrollValueFlyout", "visible": True,
                    "regions": [],
                })
                self.magnifier_transient_layer_polls -= 1
                self.magnifier_transient_layer_seen += 1
            return {"focus": focus, "layers": layers, "modality": {"last_input_was_keyboard": True}}
        if method == "nav_key":
            key = params.get("keys", "Down")
            anchor = params.get("anchor")
            if anchor == "shell.tab-0":
                self.shell_active = False
                self.shell_stage = None
                self.shell_csd_stage = "tabstrip"
            if self.shell_csd_stage is not None:
                before = self._shell_csd_row()
                if key == "Up" and self.shell_csd_stage == "tabstrip":
                    if self.shell_csd_no_up:
                        self.shell_csd_stage = "tabstrip"
                    elif self.shell_csd_unowned:
                        self.shell_csd_stage = "unowned"
                    else:
                        self.shell_csd_stage = "titlebar"
                elif key == "Down" and self.shell_csd_stage == "titlebar":
                    self.shell_csd_stage = "tabstrip"
                after = self._shell_csd_row()
                return {"focus_after": after,
                        "steps": [{"key": key, "focus_before": before, "focus_after": after}]}
            if anchor == "sp.recent-0":
                self.shell_active = True
                self.shell_stage = "recent"
            if self.shell_active:
                before = self._shell_row()
                if key == "Up":
                    if self.shell_stage == "recent":
                        self.shell_stage = "header"
                    elif self.shell_stage == "header":
                        self.shell_stage = f"create-{max(0, len(self._session_cards()) - 1)}"
                    elif self.shell_stage and self.shell_stage.startswith("create-"):
                        index = int(self.shell_stage.split("-", 1)[1])
                        if self.shell_stuck_on_create and index == max(0, len(self._session_cards()) - 1):
                            self.shell_stage = f"create-{index}"
                        elif index <= 0:
                            self.shell_stage = "tabstrip"
                        else:
                            self.shell_stage = f"create-{index - 1}"
                after = self._shell_row()
                return {"focus_after": after,
                        "steps": [{"key": key, "focus_before": before, "focus_after": after}]}
            if self.fa_open:
                before = self._fa_focus_row()
                if key == "Down":
                    if not self.find_action_no_focus_move:
                        if self.fa_focus == "search":
                            self.fa_focus = "row0"
                        else:
                            self.fa_focus = "row1"
                elif key == "Up":
                    if not self.find_action_no_focus_move:
                        self.fa_focus = "search" if self.fa_focus == "row0" else "row0"
                elif key in ("Return", "Enter"):
                    if not self.find_action_return_noop:
                        after = self._close_find_action()
                        return {"focus_after": after,
                                "steps": [{"key": key, "focus_before": before, "focus_after": after}]}
                elif key == "Escape":
                    if not self.find_action_escape_noop:
                        after = self._close_find_action()
                        return {"focus_after": after,
                                "steps": [{"key": key, "focus_before": before, "focus_after": after}]}
                after = self._fa_focus_row()
                return {"focus_after": after,
                        "steps": [{"key": key, "focus_before": before, "focus_after": after}]}
            if self.context == "magnifier_toolbar":
                before = self._toolbar_row()
                if key == "Left":
                    if self.magnifier_left_to_panel:
                        self.context = "magnifier_panel"
                        self.panel_index = 0
                    else:
                        self.mag_toolbar_index = max(0, self.mag_toolbar_index - 1)
                    if self.magnifier_left_hides_flyout:
                        self.mag_flyout_open = False
                    elif self.mag_toolbar_index == 1 and not self.magnifier_no_reopen_on_focus:
                        self.mag_flyout_open = True
                    after = self._panel_row() if self.magnifier_left_to_panel else self._toolbar_row()
                elif key == "Right":
                    self.mag_toolbar_index = min(2, self.mag_toolbar_index + 1)
                    if (
                        self.mag_toolbar_index == 1
                        and not self.magnifier_left_hides_flyout
                        and not self.magnifier_no_reopen_on_focus
                    ):
                        self.mag_flyout_open = True
                    after = self._toolbar_row()
                elif key == "Down":
                    self.context = "magnifier_panel"
                    self.panel_index = 0
                    self.slider_editing = False
                    if not self.magnifier_left_hides_flyout:
                        self.mag_flyout_open = True
                    after = self._panel_row()
                else:
                    after = dict(before)
                return {"focus_after": after,
                        "steps": [{"key": key, "focus_before": before, "focus_after": after}]}
            if self.context == "magnifier_panel":
                before = self._panel_row()
                if key in ("Enter", "Return") and self.panel_index == 3:
                    self.options_open = True
                    self.option_focus = False
                    self.context = "options"
                    self.option_index = 0
                    after = self._panel_row(3)
                    return {"focus_after": after,
                            "steps": [{"key": key, "focus_before": before, "focus_after": after}]}
                if key in ("Enter", "Return") and self.panel_index == 0:
                    self.slider_editing = True
                    self.slider_entry = self.slider_value
                    after = self._panel_row()
                elif key == "Right" and self.panel_index == 0 and self.slider_editing:
                    self.slider_value += 1
                    after = self._panel_row()
                elif key == "Down":
                    self.panel_index = min(3, self.panel_index + 1)
                    after = self._panel_row()
                elif key == "Up":
                    self.panel_index = max(0, self.panel_index - 1)
                    after = self._panel_row()
                elif key == "Escape":
                    if self.slider_editing:
                        if not self.slider_no_revert:
                            self.slider_value = self.slider_entry
                        self.slider_editing = False
                        if self.slider_escape_closes_flyout:
                            if self.magnifier_transient_after_close:
                                self.magnifier_transient_layer_polls = 4
                            self.mag_flyout_open = False
                            self.context = "magnifier_toolbar"
                            self.mag_toolbar_index = 1
                            after = self._toolbar_row()
                        else:
                            after = self._panel_row()
                    elif self.second_escape_keeps_flyout:
                        after = self._panel_row()
                    else:
                        if self.magnifier_transient_after_close:
                            self.magnifier_transient_layer_polls = 4
                        self.mag_flyout_open = False
                        self.context = "magnifier_toolbar"
                        self.mag_toolbar_index = 1
                        after = self._toolbar_row()
                else:
                    after = dict(before)
                return {"focus_after": after,
                        "steps": [{"key": key, "focus_before": before, "focus_after": after}]}
            if self.options_open:
                before = (
                    self._option_row(self.option_index, f"ic.option-{self.option_index}")
                    if self.option_focus
                    else self._panel_row(3)
                )
                if key == "Escape":
                    self.options_open = False
                    self.option_focus = False
                    self.context = "magnifier_panel"
                    self.panel_index = 3
                    after = self._panel_row()
                else:
                    if self.option_focus:
                        self.option_index = min(
                            self.option_index + 1, len(nav_scenarios.INTERPOLATION_OPTIONS) - 1
                        )
                    else:
                        self.option_focus = True
                        self.option_index = 0
                    self.option_label = nav_scenarios.INTERPOLATION_OPTIONS[self.option_index]
                    after = self._option_row(self.option_index, f"ic.option-{self.option_index}")
                return {"focus_after": after,
                        "steps": [{"key": key, "focus_before": before, "focus_after": after}]}
            if key == "Escape" and self.context not in ("canvas", "session"):
                after = self._panel_row(3)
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
            elif self.context == "session":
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
            else:
                if key == "Escape":
                    after = self._panel_row(3)
                else:
                    after = {}
                before = {}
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
                                "class": "ValueSlider",
                                "object_name": "ic.slider-size",
                                "geometry": [450, 180, 160, 32],
                                "visible": False,
                                "range": {"value": 50, "min": 0, "max": 100},
                            },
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
                                    },
                                    {
                                        "class": "RecentProjectsPanel",
                                        "object_name": "RecentProjectsPanel",
                                        "geometry": [0, 400, 1040, 360],
                                        "visible": True,
                                        "children": [
                                            {
                                                "class": "Button",
                                                "object_name": "recent-card-test",
                                                "text": "recent0",
                                                "geometry": [48, 100, 300, 120],
                                            }
                                        ],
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
    by_name = {check["name"]: check for check in result["checks"]}
    assert by_name["live/transients/native-popup"]["ok"]
    assert by_name["live/transients/native-popup"]["detail"] == "no native popup/tooltip top-levels"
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
    assert "menu-row" not in double.element_roles
    assert "input" in double.element_roles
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


# ---------------------------------------------------------------------------
# Assembled real-widget scenarios for the four user-visible regressions
# ---------------------------------------------------------------------------


def _shell_with_recent(qapp, qtbot, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from core.app_shell_navigation import register_app_shell_navigation
    from core.store import INITIAL_WORKSPACE_SESSION_TYPE
    from services.io.recent_projects import RecentProjectRecord, VIEW_GRID
    from tabs.registry import TabRegistry
    from tabs.session_picker.widget import SessionPickerWidget
    from ui.icon_manager import AppIcon
    from ui.widgets.workspace_tab_strip import WorkspaceTabStrip

    records: list[RecentProjectRecord] = []
    for index in range(4):
        path = tmp_path / f"scenario_shell_{index}.imgsli"
        path.write_text("{}", encoding="utf-8")
        records.append(
            RecentProjectRecord(
                path=str(path),
                display_name=f"scenario_shell_{index}",
                opened_at="2026-01-01T00:00:00+00:00",
                session_types=("image_compare",),
            )
        )
    monkeypatch.setattr(f"{_PANEL}.list_recent_projects", lambda **kwargs: list(records))
    monkeypatch.setattr(
        f"{_PANEL}.sort_recent_projects", lambda recs, **kwargs: list(recs)
    )
    monkeypatch.setattr(f"{_PANEL}.get_recent_view_mode", lambda **kwargs: VIEW_GRID)

    window = QWidget()
    window.resize(900, 760)
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    strip = WorkspaceTabStrip(add_icon=AppIcon.ADD, close_icon=AppIcon.CLOSE)
    for title in ("Session Picker", "Image Compare"):
        strip.addTab(title)
    strip.setCurrentIndex(0)
    picker = SessionPickerWidget(context=_Context())
    layout.addWidget(strip)
    layout.addWidget(picker, 1)
    window.ui = SimpleNamespace(workspace_tabs=strip)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    QTest.qWait(80)
    picker._recent_panel._items.reflow_columns_now()
    QApplication.setActiveWindow(window)
    qapp.processEvents()
    monkeypatch.setattr(
        TabRegistry,
        "get_page",
        lambda self, session_type: (
            picker if session_type == INITIAL_WORKSPACE_SESSION_TYPE else None
        ),
    )
    register_app_shell_navigation(window)
    from core.nav_surfaces import widget_region_id

    qtbot.waitUntil(
        lambda: widget_region_id(picker._card_entries()[0][1]) == "session-picker",
        timeout=3000,
    )
    return window, picker, strip


def _cleanup_shell(window, picker) -> None:
    from core.nav_surfaces import undeclare_all_for_root

    undeclare_all_for_root(window)
    try:
        undeclare(picker)
        panel = picker._recent_panel
        if panel is not None:
            undeclare(panel._header)
            undeclare(panel._items)
    except Exception:
        pass
    window.close()
    window.deleteLater()
    QApplication.processEvents()


def test_assembled_shell_recent_scenario_real_widgets(qapp, qtbot, tmp_path, monkeypatch):
    window, picker, strip = _shell_with_recent(qapp, qtbot, tmp_path, monkeypatch)
    try:
        outcome = nav_scenarios.run_shell_recent_scenario(
            qapp, window, picker, strip, Qt, QTest
        )
        assert outcome.ok, json.dumps(outcome.as_dict(), indent=2, default=str)
        names = {check.name for check in outcome.checks}
        for name in (
            "host/shell/up-to-header/target",
            "host/shell/up-to-header/region",
            "host/shell/up-to-create/target",
            "host/shell/create-to-tab-strip/target",
            "host/shell/not-stuck-on-last-create",
        ):
            assert name in names, name
    finally:
        _cleanup_shell(window, picker)


def test_assembled_shell_scenario_falsified_without_header_region(qapp, qtbot, tmp_path, monkeypatch):
    window, picker, strip = _shell_with_recent(qapp, qtbot, tmp_path, monkeypatch)
    try:
        undeclare(picker._recent_panel._header)
        qapp.processEvents()
        outcome = nav_scenarios.run_shell_recent_scenario(
            qapp, window, picker, strip, Qt, QTest
        )
        assert outcome.ok is False
        failed = {check.name for check in outcome.checks if not check.ok}
        assert "host/shell/up-to-header/target" in failed, failed
    finally:
        _cleanup_shell(window, picker)


def _find_action_actions():
    from core.actions.types import ActionDescriptor
    from ui.actions.registry import get_action_registry, reset_action_registry_for_tests

    reset_action_registry_for_tests()
    registry = get_action_registry()
    activated: list[str] = []
    label_keys = ("menu.settings", "menu.show_help", "menu.file")
    for index, label_key in enumerate(label_keys):
        registry.register(
            ActionDescriptor(
                action_id=f"scenario.find_action.{index}",
                label_key=label_key,
                run=lambda i=index: activated.append(f"action-{i}"),
            )
        )
    return activated


def test_find_action_scenario_real_widgets(qapp, qtbot):
    from ui.actions.palette.dialog import FindActionDialog
    from ui.actions.registry import reset_action_registry_for_tests

    activated = _find_action_actions()
    try:
        outcome = nav_scenarios.run_find_action_scenario(
            qapp,
            lambda: FindActionDialog(None, query=""),
            Qt,
            QTest,
            activated=activated,
        )
        assert outcome.ok, json.dumps(outcome.as_dict(), indent=2, default=str)
        assert activated, "Return must activate the focused action"
        names = {check.name for check in outcome.checks}
        for name in (
            "host/find-action/typing-spaces-preserved",
            "host/find-action/down-first-row/target",
            "host/find-action/down-first-row/ring",
            "host/find-action/down-walks/target",
            "host/find-action/up-walks-back/target",
            "host/find-action/return-activates",
            "host/find-action/escape-closes",
        ):
            assert name in names, name
    finally:
        reset_action_registry_for_tests()


def test_find_action_scenario_falsified_without_canonical_region(qapp, qtbot):
    from core.nav_surfaces import undeclare
    from ui.actions.palette.dialog import FindActionDialog
    from ui.actions.registry import reset_action_registry_for_tests

    activated = _find_action_actions()

    def _broken_factory():
        dialog = FindActionDialog(None, query="")
        undeclare(dialog)
        return dialog

    try:
        outcome = nav_scenarios.run_find_action_scenario(
            qapp, _broken_factory, Qt, QTest, activated=activated
        )
        assert outcome.ok is False
        failed = {check.name for check in outcome.checks if not check.ok}
        assert "host/find-action/down-first-row/target" in failed, failed
    finally:
        reset_action_registry_for_tests()


class _ScenarioMagHost(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.resize(900, 480)
        outer = QVBoxLayout(self)
        outer.addStretch(1)
        from PySide6.QtWidgets import QHBoxLayout

        row = QWidget(self)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(8)
        from sli_ui_toolkit.widgets import Button, ButtonGroup, ComboBox, Slider

        self.checkbox_widget = row
        self.btn_before = Button("before", parent=row)
        self.btn_magnifier = Button("magnifier", parent=row)
        self.btn_guides = Button("guides", parent=row)
        self.btn_after = Button("after", parent=row)
        self.magnifier_group_container = ButtonGroup(
            [self.btn_magnifier, self.btn_guides], label="magnifier", parent=row
        )
        row_layout.addWidget(self.btn_before)
        row_layout.addWidget(self.magnifier_group_container)
        row_layout.addWidget(self.btn_after)
        outer.addWidget(row)
        outer.addStretch(1)
        panel = QWidget(self)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(4, 4, 4, 4)
        self.slider_size = Slider(parent=panel)
        self.slider_capture = Slider(parent=panel)
        self.slider_speed = Slider(parent=panel)
        self.combo_interpolation = ComboBox(parent=panel)
        for widget in (
            self.slider_size,
            self.slider_capture,
            self.slider_speed,
            self.combo_interpolation,
        ):
            panel_layout.addWidget(widget)
        self.magnifier_settings_panel = panel
        from tabs.image_compare.ui.magnifier_settings_flyout import (
            MagnifierSettingsFlyout,
        )

        self.magnifier_settings_flyout = MagnifierSettingsFlyout(self, panel)


def _magnifier_continuation_host(qapp, qtbot, monkeypatch):
    from PySide6.QtCore import QPoint

    from core.nav_surfaces import with_linked_extension_entry
    from sli_ui_toolkit.managers import bind_group_flyout
    import tabs.image_compare.ui.transient_magnifier_settings as transient_settings

    host = _ScenarioMagHost()
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    qapp.processEvents()
    bind_group_flyout(
        host.magnifier_group_container,
        host.magnifier_settings_flyout,
        side="below",
    )
    controller = transient_settings.MagnifierSettingsHoverController(host)
    toolbar_buttons = [
        host.btn_before,
        host.btn_magnifier,
        host.btn_guides,
        host.btn_after,
    ]
    handle = declare_surface_region(
        host,
        NavRegion(
            id="magnifier-continuation-scenario",
            owner=host.checkbox_widget,
            rows=lambda: [[with_linked_extension_entry(button) for button in toolbar_buttons]],
        ),
    )
    far = host.mapToGlobal(QPoint(8000, 8000))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: far))
    qapp.processEvents()
    return host, controller, handle, toolbar_buttons


def _cleanup_magnifier_continuation(host, controller, handle) -> None:
    from core.nav_surfaces import undeclare

    undeclare(host.checkbox_widget)
    undeclare(host.magnifier_settings_flyout)
    try:
        handle.unregister()
    except Exception:
        pass
    controller.deleteLater()
    host.magnifier_settings_flyout.hide()
    host.close()
    host.deleteLater()
    QApplication.processEvents()


def test_magnifier_continuation_scenario_real_widgets(qapp, qtbot, monkeypatch):
    host, controller, handle, toolbar_buttons = _magnifier_continuation_host(
        qapp, qtbot, monkeypatch
    )
    try:
        outcome = nav_scenarios.run_magnifier_continuation_scenario(
            qapp,
            host,
            Qt,
            QTest,
            group_button=host.btn_guides,
            toolbar_buttons=toolbar_buttons,
        )
        assert outcome.ok, json.dumps(outcome.as_dict(), indent=2, default=str)
        names = {check.name for check in outcome.checks}
        for name in (
            "magnifier/left/stays-visible",
            "magnifier/left/no-focus-steal",
            "magnifier/right-returns/target",
            "magnifier/down-enters/target",
            "magnifier/slider-enter-edit",
            "magnifier/slider-right-adjusts",
            "magnifier/slider-escape-reverts",
            "magnifier/slider-escape-keeps-flyout",
            "magnifier/second-escape-closes",
            "magnifier/second-escape-returns",
        ):
            assert name in names, name
    finally:
        _cleanup_magnifier_continuation(host, controller, handle)


def test_magnifier_continuation_scenario_falsified_by_toolbar_focus_hide(
    qapp, qtbot, monkeypatch
):
    host, controller, handle, toolbar_buttons = _magnifier_continuation_host(
        qapp, qtbot, monkeypatch
    )

    def _hide_on_maggle_focus(_old, new):
        if new is host.btn_magnifier:
            host.magnifier_settings_flyout.hide()

    qapp.focusChanged.connect(_hide_on_maggle_focus)
    try:
        outcome = nav_scenarios.run_magnifier_continuation_scenario(
            qapp,
            host,
            Qt,
            QTest,
            group_button=host.btn_guides,
            toolbar_buttons=toolbar_buttons,
        )
        assert outcome.ok is False
        failed = {check.name for check in outcome.checks if not check.ok}
        assert "magnifier/left/stays-visible" in failed, failed
    finally:
        qapp.focusChanged.disconnect(_hide_on_maggle_focus)
        _cleanup_magnifier_continuation(host, controller, handle)


def test_magnifier_continuation_scenario_falsified_by_slider_no_revert(
    qapp, qtbot, monkeypatch
):
    host, controller, handle, toolbar_buttons = _magnifier_continuation_host(
        qapp, qtbot, monkeypatch
    )
    host.slider_size.revertEdit = lambda: None  # type: ignore[method-assign]
    try:
        outcome = nav_scenarios.run_magnifier_continuation_scenario(
            qapp,
            host,
            Qt,
            QTest,
            group_button=host.btn_guides,
            toolbar_buttons=toolbar_buttons,
        )
        assert outcome.ok is False
        failed = {check.name for check in outcome.checks if not check.ok}
        assert "magnifier/slider-escape-reverts" in failed, failed
    finally:
        _cleanup_magnifier_continuation(host, controller, handle)


class _PreviewGateHost(QWidget):
    """Toolbar stand with settings, visibility, color and scroll previews."""

    def __init__(self) -> None:
        super().__init__()
        from PySide6.QtWidgets import QHBoxLayout

        from sli_ui_toolkit.widgets import Button, ButtonGroup, ComboBox, Slider
        from tabs.image_compare.ui.magnifier_color_controls import ColorSettingsButton
        from tabs.image_compare.ui.magnifier_settings_flyout import (
            MagnifierSettingsFlyout,
        )
        from ui.widgets.panel_visibility_flyout import PanelVisibilityFlyout
        from ui.widgets.scroll_value_button import ScrollValueButton

        self.resize(1000, 560)
        outer = QVBoxLayout(self)
        outer.addStretch(1)
        row = QWidget(self)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(8)
        self.checkbox_widget = row
        self.btn_before = Button("before", parent=row)
        self.btn_magnifier = Button("magnifier", parent=row)
        self.btn_magnifier_guides = ScrollValueButton(
            icon=None, min_value=0, max_value=10, start=4, parent=row
        )
        self.btn_magnifier_color_settings = ColorSettingsButton(
            parent=row, current_language="en"
        )
        self.btn_freeze = Button("freeze", parent=row)
        self.btn_after = Button("after", parent=row)
        self.magnifier_group_container = ButtonGroup(
            [
                self.btn_magnifier,
                self.btn_magnifier_guides,
                self.btn_magnifier_color_settings,
                self.btn_freeze,
            ],
            label="magnifier",
            parent=row,
        )
        for widget in (
            self.btn_before,
            self.magnifier_group_container,
            self.btn_after,
        ):
            row_layout.addWidget(widget)
        outer.addWidget(row)
        outer.addStretch(1)
        self.selection_widget = None
        self.footer_info_widget = None
        self.edit_layout_widget = None
        self.save_buttons_widget = None

        panel = QWidget(self)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(4, 4, 4, 4)
        self.slider_size = Slider(parent=panel)
        self.slider_capture = Slider(parent=panel)
        self.slider_speed = Slider(parent=panel)
        self.combo_interpolation = ComboBox(parent=panel)
        for widget in (
            self.slider_size,
            self.slider_capture,
            self.slider_speed,
            self.combo_interpolation,
        ):
            panel_layout.addWidget(widget)
        self.magnifier_settings_panel = panel
        self.magnifier_settings_flyout = MagnifierSettingsFlyout(self, panel)
        self.magnifier_visibility_flyout = PanelVisibilityFlyout(
            self, slot_icon="visibility"
        )
        self.parent_widget = self
        self.store = SimpleNamespace(
            viewport=SimpleNamespace(view_state=SimpleNamespace())
        )

    def base_controls(self):
        return (
            self.btn_before,
            self.btn_magnifier,
            self.btn_magnifier_guides,
            self.btn_magnifier_color_settings,
            self.btn_freeze,
            self.btn_after,
        )


class _PreviewVisibilityDispatchHost(QObject):
    def __init__(self, parent_widget) -> None:
        super().__init__(parent_widget)
        self.store = SimpleNamespace()
        self.parent_widget = parent_widget
        self._magn_popup_open = False
        self._magn_popup_last_open_ts = 0.0
        self.controller = None

    def eventFilter(self, watched, event):  # noqa: N802 - Qt override
        if self.controller is not None:
            return bool(self.controller.event_filter(watched, event))
        return False


def _preview_gate_fixture(qapp, qtbot, monkeypatch):
    from sli_ui_toolkit.managers import (
        FlyoutManager,
        GroupShowPolicy,
        bind_group_flyout,
    )
    import tabs.image_compare.ui.transient_magnifier as transient_magnifier
    import tabs.image_compare.ui.transient_magnifier_settings as transient_settings
    from tabs.image_compare.tab import ImageCompareTab

    flyout_manager = FlyoutManager.get_instance()
    previous_policy = flyout_manager.show_policy()
    previous_stack = flyout_manager.layer_stack()
    previous_registered = set(getattr(flyout_manager, "_registered_flyouts", ()))
    previous_active = getattr(flyout_manager, "_active_flyout", None)
    policy = GroupShowPolicy()
    for group in (
        "canvas_feature_settings",
        "toggle",
        "actions",
        "scroll_value",
        "default",
    ):
        policy.configure_group(group, dismisses=(), claim_active=False)
    flyout_manager.set_show_policy(policy)
    monkeypatch.setattr(
        transient_magnifier, "_query_overlay", lambda _store, _cap, default=None: True
    )
    host = _PreviewGateHost()
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    QApplication.processEvents()
    bind_group_flyout(
        host.magnifier_group_container, host.magnifier_settings_flyout, side="below"
    )
    settings_controller = transient_settings.MagnifierSettingsHoverController(host)
    host._magnifier_settings_hover = settings_controller
    vis_host = _PreviewVisibilityDispatchHost(host)
    manager = SimpleNamespace(
        host=vis_host, panel_instances=SimpleNamespace(hide=lambda: None)
    )
    vis_controller = transient_magnifier.MagnifierVisibilityController(manager, host)
    vis_host.controller = vis_controller
    far = host.mapToGlobal(QPoint(8000, 8000))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: far))
    tab = ImageCompareTab()
    tab._widget = host
    tab._register_nav_section()
    from sli_ui_toolkit.config import reset_toolkit_config

    reset_toolkit_config()
    previews = [
        host.magnifier_settings_flyout,
        host.magnifier_visibility_flyout,
        host.btn_magnifier_color_settings.flyout,
        host.btn_magnifier_guides._flyout,
    ]

    def open_previews() -> None:
        settings_controller._show()
        vis_controller.show(reason="keyboard")
        host.btn_magnifier_color_settings._show_preview()
        host.btn_magnifier_guides._show_flyout()
        previews[3] = host.btn_magnifier_guides._flyout
        QApplication.processEvents()

    def cleanup() -> None:
        from core.nav_surfaces import undeclare

        try:
            if tab._nav_section is not None:
                tab._nav_section.unregister()
        except Exception:
            pass
        undeclare(host)
        undeclare(host.magnifier_settings_flyout)
        undeclare(host.magnifier_visibility_flyout)
        vis_controller.teardown()
        settings_controller.deleteLater()
        try:
            host.magnifier_visibility_flyout.hide()
        except Exception:
            pass
        try:
            host.magnifier_settings_flyout.hide()
        except Exception:
            pass
        try:
            host.btn_magnifier_guides._hide_flyout()
        except Exception:
            pass
        try:
            host.btn_magnifier_color_settings.flyout.hide()
        except Exception:
            pass
        flyout_manager.set_show_policy(previous_policy)
        flyout_manager.set_layer_stack(previous_stack)
        flyout_manager._registered_flyouts = previous_registered
        flyout_manager._active_flyout = previous_active
        QApplication.processEvents()

    return host, tab, previews, open_previews, cleanup


def test_magnifier_preview_escape_gate_real_widgets(qapp, qtbot, monkeypatch):
    host, _tab, previews, open_previews, cleanup = _preview_gate_fixture(
        qapp, qtbot, monkeypatch
    )
    try:
        outcome = nav_scenarios.run_magnifier_preview_escape_scenario(
            qapp,
            host,
            Qt,
            QTest,
            previews=previews,
            open_previews=open_previews,
            base_control=host.btn_freeze,
        )
        assert outcome.ok, json.dumps(outcome.as_dict(), indent=2, default=str)
        names = {check.name for check in outcome.checks}
        for name in (
            "magnifier/previews/opened",
            "magnifier/escape/unhandled",
            "magnifier/escape/previews-hidden",
            "magnifier/escape/layers-collapsed",
            "magnifier/escape/focus-base",
            "magnifier/second-escape/previews-hidden",
            "magnifier/second-escape/unhandled",
            "magnifier/native-popup/absent",
        ):
            assert name in names, name
    finally:
        cleanup()


def test_magnifier_preview_escape_gate_falsified_when_escape_keeps_previews(
    qapp, qtbot, monkeypatch
):
    import tabs.image_compare.ui.popup_closing as popup_closing

    host, _tab, previews, open_previews, cleanup = _preview_gate_fixture(
        qapp, qtbot, monkeypatch
    )
    try:
        monkeypatch.setattr(
            popup_closing,
            "dismiss_image_compare_transients",
            lambda _widget: False,
        )
        outcome = nav_scenarios.run_magnifier_preview_escape_scenario(
            qapp,
            host,
            Qt,
            QTest,
            previews=previews,
            open_previews=open_previews,
            base_control=host.btn_freeze,
            hold_ms=0,
        )
        assert outcome.ok is False
        by_name = {check.name: check for check in outcome.checks}
        assert (
            by_name["magnifier/escape/previews-hidden"].ok is False
            or by_name["magnifier/escape/unhandled"].ok is False
        )
    finally:
        cleanup()


def test_magnifier_preview_gate_falsified_by_native_popup(qapp, qtbot, monkeypatch):
    host, _tab, previews, open_previews, cleanup = _preview_gate_fixture(
        qapp, qtbot, monkeypatch
    )
    popup = QWidget(None, Qt.WindowType.Popup)
    popup.setGeometry(10, 10, 120, 40)
    popup.show()
    qapp.processEvents()
    try:
        def _open_with_popup() -> None:
            open_previews()
            popup.show()
            qapp.processEvents()

        outcome = nav_scenarios.run_magnifier_preview_escape_scenario(
            qapp,
            host,
            Qt,
            QTest,
            previews=previews,
            open_previews=_open_with_popup,
            base_control=host.btn_freeze,
            hold_ms=0,
        )
        assert outcome.ok is False
        by_name = {check.name: check for check in outcome.checks}
        assert by_name["magnifier/native-popup/absent"].ok is False
        assert "Popup" in by_name["magnifier/native-popup/absent"].detail
    finally:
        popup.close()
        popup.deleteLater()
        cleanup()


def test_live_sweep_fails_when_blank_click_unowned(tmp_path):
    double = _LiveCallDouble(_layout_file(tmp_path))
    double.blank_click_unowned = True
    result = nav_scenarios.run_live_sweep(double)
    assert result["ok"] is False
    failed = {check["name"] for check in result["checks"] if not check["ok"]}
    assert "live/session-picker/blank-click/down/click-owned" in failed
    assert "live/session-picker/blank/right/click-owned" in failed


def test_live_sweep_fails_on_native_popup(tmp_path):
    double = _LiveCallDouble(_layout_file(tmp_path))
    double.native_popup_window = True
    result = nav_scenarios.run_live_sweep(double)
    assert result["ok"] is False
    failed = {check["name"] for check in result["checks"] if not check["ok"]}
    assert "live/transients/native-popup" in failed
    assert "live/magnifier/native-popup" in failed
    by_name = {check["name"]: check for check in result["checks"]}
    assert "QTipLabel#qtooltip" in by_name["live/transients/native-popup"]["detail"]


def test_live_native_popup_check_fails_open_when_dump_unavailable():
    class _NoDumpCall:
        def __call__(self, method: str, params: dict | None = None):
            raise RuntimeError(f"{method} unsupported")

    out = nav_scenarios.ScenarioOutcome("native-popup-fail-open")
    nav_scenarios._live_native_popup_check(_NoDumpCall(), out)
    assert len(out.checks) == 1
    assert out.checks[0].ok is True
    assert "fail-open" in out.checks[0].detail


def test_live_sweep_waits_for_transient_magnifier_layer_settle(tmp_path):
    double = _LiveCallDouble(_layout_file(tmp_path))
    double.magnifier_transient_after_close = True
    result = nav_scenarios.run_live_sweep(double)
    assert result["ok"], json.dumps(result, indent=2, default=str)
    assert double.magnifier_transient_layer_seen > 0
    by_name = {check["name"]: check for check in result["checks"]}
    assert by_name["live/magnifier/escape-layers-collapsed"]["ok"]
    assert by_name["live/magnifier/final-layers-collapsed"]["ok"]


def test_live_sweep_fails_on_magnifier_layer_accumulation(tmp_path):
    double = _LiveCallDouble(_layout_file(tmp_path))
    double.magnifier_layer_leak = True
    result = nav_scenarios.run_live_sweep(double)
    assert result["ok"] is False
    failed = {check["name"] for check in result["checks"] if not check["ok"]}
    assert "live/magnifier/escape-layers-collapsed" in failed
    assert "live/magnifier/final-layers-collapsed" in failed
    by_name = {check["name"]: check for check in result["checks"]}
    assert "MagnifierSettingsFlyout" in by_name["live/magnifier/escape-layers-collapsed"]["detail"]
    assert "MagnifierSettingsFlyout" in by_name["live/magnifier/final-layers-collapsed"]["detail"]


def test_live_sweep_stub_covers_four_regressions_and_falsifies_defects(tmp_path):
    double = _LiveCallDouble(_layout_file(tmp_path))
    result = nav_scenarios.run_live_sweep(double)
    assert result["ok"], json.dumps(result, indent=2, default=str)
    names = {check["name"] for check in result["checks"]}
    for name in (
        "live/shell-csd/regions",
        "live/shell-csd/tab-anchor",
        "live/shell-csd/up-to-title-bar",
        "live/shell-csd/down-to-tab-strip",
        "live/shell-recent/up-to-header",
        "live/shell-recent/up-to-create",
        "live/shell-recent/up-to-tab-strip",
        "live/find-action/down-first-row",
        "live/find-action/down-second-row",
        "live/find-action/up-walks-back",
        "live/find-action/typing-spaces",
        "live/find-action/return-activates",
        "live/find-action/escape-closes",
        "live/magnifier/toolbar-left",
        "live/magnifier/toolbar-right",
        "live/magnifier/toolbar-left/stays-visible",
        "live/magnifier/down-enters-panel",
        "live/magnifier/slider-right-adjusts",
        "live/magnifier/slider-escape-reverts",
        "live/magnifier/slider-escape-keeps-flyout",
        "live/magnifier/second-escape-closes",
        "live/magnifier/second-escape-returns",
        "live/magnifier/reopened-on-focus",
    ):
        assert name in names, name
        assert next(c for c in result["checks"] if c["name"] == name)["ok"], name

    mutations = (
        ("shell_csd_no_up", "live/shell-csd/up-to-title-bar"),
        ("shell_csd_unowned", "live/shell-csd/up-to-title-bar"),
        ("shell_stuck_on_create", "live/shell-recent/up-to-tab-strip"),
        ("find_action_no_focus_move", "live/find-action/down-first-row"),
        ("find_action_no_ring", "live/find-action/down-first-row"),
        ("find_action_drop_spaces", "live/find-action/typing-spaces"),
        ("find_action_return_noop", "live/find-action/return-activates"),
        ("find_action_escape_noop", "live/find-action/escape-closes"),
        ("magnifier_left_to_panel", "live/magnifier/toolbar-left"),
        ("magnifier_left_hides_flyout", "live/magnifier/toolbar-left/stays-visible"),
        ("magnifier_no_reopen_on_focus", "live/magnifier/reopened-on-focus"),
        ("slider_no_revert", "live/magnifier/slider-escape-reverts"),
        ("slider_escape_closes_flyout", "live/magnifier/slider-escape-keeps-flyout"),
        ("second_escape_keeps_flyout", "live/magnifier/second-escape-closes"),
    )
    for attribute, expected_failure in mutations:
        subdir = tmp_path / attribute
        subdir.mkdir()
        broken = _LiveCallDouble(_layout_file(subdir))
        setattr(broken, attribute, True)
        broken_result = nav_scenarios.run_live_sweep(broken)
        failed = {check["name"] for check in broken_result["checks"] if not check["ok"]}
        assert broken_result["ok"] is False, attribute
        assert expected_failure in failed, (attribute, expected_failure, failed)
