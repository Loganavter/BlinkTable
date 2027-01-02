"""Host NavMonkey/NavScenario gates on real Session Picker widgets.

The hardened toolkit classifier catches an undeclared container taking focus
and a synchronous focus bounce.  These tests pin the picker background click
against them and run the seeded monkey over the real canonical surface.
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from devtools import nav_scenarios
from sli_ui_toolkit.devtools.nav_monkey import NavScenario
from sli_ui_toolkit.devtools.nav_probe import NavProbe
from sli_ui_toolkit.managers import NavigationManager
from tabs.session_picker.widget import SessionPickerWidget

_PANEL = "tabs.session_picker.recent.panel"
_FORBIDDEN = {"unowned-focus", "focus-fight"}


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


def _build_picker(qapp, qtbot, monkeypatch, *, assembled: bool = True):
    from core.navigation_sections import (
        register_picker_page_surface,
        register_tab_strip_surface,
    )
    from ui.icon_manager import AppIcon
    from ui.widgets.workspace_tab_strip import WorkspaceTabStrip

    _empty_recent(monkeypatch)
    if assembled:
        window = QWidget()
        window.resize(1040, 860)
        layout = QVBoxLayout(window)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        strip = WorkspaceTabStrip(add_icon=AppIcon.ADD, close_icon=AppIcon.CLOSE)
        strip.addTab("Session Picker")
        strip.addTab("Image Compare")
        strip.setCurrentIndex(0)
        picker = SessionPickerWidget(context=_Context())
        layout.addWidget(strip)
        layout.addWidget(picker, 1)
        window.ui = SimpleNamespace(workspace_tabs=strip)
    else:
        strip = None
        picker = SessionPickerWidget(context=_Context())
        window = picker
    qtbot.addWidget(window)
    window.resize(1040, 784 if not assembled else 860)
    window.show()
    qtbot.waitExposed(window)
    QTest.qWait(80)
    QApplication.setActiveWindow(window)
    qapp.processEvents()
    manager = NavigationManager.get_instance()
    root = window.window() or window
    if strip is not None:
        register_tab_strip_surface(strip, root=root)
    register_picker_page_surface(picker, root=root)
    qapp.processEvents()
    cards = [card for _kind, card in picker._card_entries() if card.isVisible()]
    assert len(cards) >= 2
    return window, picker, strip, cards, manager


def _cleanup_picker(window, picker) -> None:
    from core.nav_surfaces import undeclare, undeclare_all_for_root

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


def _picker_points(picker, cards):
    content = picker._page_content
    first, second = cards[0], cards[1]
    c1, c2 = first.mapTo(content, QPoint(0, 0)), second.mapTo(content, QPoint(0, 0))
    title, subtitle = picker._title_label, picker._subtitle_label
    bottom = max(
        title.mapTo(content, QPoint(0, title.height())).y(),
        subtitle.mapTo(content, QPoint(0, subtitle.height())).y(),
    )
    top = c1.y()
    blank_y = (bottom + top) // 2 if top - bottom >= 2 else max(4, top - 8)
    cx = c1.x() + first.width() // 2
    left_x = max(1, c1.x() - max(6, min(24, c1.x() - 1)))
    container = picker._cards_container
    cc = container.mapTo(content, QPoint(0, 0))
    gap_y = (c1.y() + first.height() + c2.y()) // 2
    return (
        ("title", title, QPoint(10, title.height() // 2), "Down", 0),
        ("subtitle", subtitle, QPoint(10, subtitle.height() // 2), "Down", 0),
        ("blank-above", content, QPoint(cx, blank_y), "Down", 0),
        ("gap", container, QPoint(cx - cc.x(), gap_y - cc.y()), "Down", 1),
        ("blank-left", content, QPoint(left_x, c1.y() + first.height() // 2), "Right", 0),
    )


@pytest.mark.parametrize(
    "case",
    ["title", "subtitle", "blank-above", "gap", "blank-left"],
)
def test_session_picker_background_click_owned_and_arrow_lands_card(
    qapp, qtbot, monkeypatch, case
):
    from core.control.nav_state import owner_of
    from core.nav_surfaces import claim_widget, widget_region_id

    window, picker, _strip, cards, manager = _build_picker(qapp, qtbot, monkeypatch)
    try:
        probe = NavProbe(qapp, window, Qt, QTest)
        probe.quiesce()
        selected = next(item for item in _picker_points(picker, cards) if item[0] == case)
        _name, target, pos, key, expected_index = selected
        cards[-1].setFocus(Qt.FocusReason.OtherFocusReason)
        manager.note_keyboard_input(int(Qt.Key.Key_F1))
        qapp.processEvents()
        manager.note_keyboard_input()
        scenario = NavScenario(probe)
        click = scenario.click(target, pos=pos)
        click_kinds = {
            violation.get("kind")
            for violation in (click.get("violations") or [])
            if isinstance(violation, dict)
        }
        assert click.get("outcome") not in ("unowned-focus", "focus-fight"), click
        assert not (click_kinds & _FORBIDDEN), click
        clicked_focus = QApplication.focusWidget()
        assert clicked_focus is not None and clicked_focus is not picker, (
            f"{case}: click must not focus the undeclared SessionPickerWidget container"
        )
        claim = claim_widget(clicked_focus, manager)
        assert claim is not None and claim.exact is True, (
            f"{case}: clicked focus {clicked_focus!r} is not a canonical control ({claim!r})"
        )
        assert widget_region_id(clicked_focus) == "session-picker"
        assert owner_of(manager, clicked_focus) == "session-picker"
        assert scenario.report().ok, json.dumps(
            scenario.report().as_dict(), indent=2, default=str
        )

        record = scenario.key(key)
        key_kinds = {
            violation.get("kind")
            for violation in (record.get("violations") or [])
            if isinstance(violation, dict)
        }
        assert not (key_kinds & _FORBIDDEN), (case, key, record)
        focused = QApplication.focusWidget()
        assert focused is cards[expected_index], (case, focused, cards[expected_index])
        assert widget_region_id(focused) == "session-picker"
        assert getattr(focused, "_keyboard_focus", False) is True
    finally:
        _cleanup_picker(window, picker)


def test_session_picker_seeded_monkey_gate(qapp, qtbot, monkeypatch):
    window, picker, _strip, cards, _manager = _build_picker(
        qapp, qtbot, monkeypatch, assembled=False
    )
    try:
        outcome = nav_scenarios.run_session_picker_monkey_gate(
            qapp,
            picker,
            Qt,
            QTest,
            seeds=range(5),
            steps=40,
            window=window,
        )
        assert outcome.ok, json.dumps(outcome.as_dict(), indent=2, default=str)
        names = {check.name for check in outcome.checks}
        for seed in range(5):
            assert f"monkey/blank-arrows/seed-{seed}/blank-clicks" in names
            assert f"monkey/escape-arrows/seed-{seed}/escape" in names
        assert len(cards) >= 2
    finally:
        _cleanup_picker(window, picker)
