"""Smoke test: app-shell navigation regions declare in visual order.

``core.app_shell_navigation.register_app_shell_navigation`` declares the three
fixed app-shell regions (title bar -> tab strip -> session picker) on the main
window's canonical base surface in declaration/geometric order.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch


def test_app_shell_navigation_declares_in_order(qtbot):
    from core.app_shell_navigation import register_app_shell_navigation

    window = MagicMock()
    window.ui.workspace_tabs = MagicMock()

    calls: list[str] = []
    priority_kwargs: list[object] = []

    def _track(name):
        def _fn(*args, **kwargs):
            calls.append(name)
            if "priority" in kwargs:
                priority_kwargs.append(kwargs["priority"])
            return MagicMock()
        return _fn

    with patch(
        "ui.main_window.title_bar_navigation.declare_title_bar_surface",
        side_effect=_track("title_bar"),
    ), patch(
        "core.navigation_sections.register_tab_strip_surface",
        side_effect=_track("tab_strip"),
    ), patch(
        "core.navigation_sections.register_picker_page_surface",
        side_effect=_track("session_picker"),
    ), patch("tabs.registry.TabRegistry") as MockTabRegistry:
        MockTabRegistry.return_value.get_page.return_value = MagicMock()
        register_app_shell_navigation(window)

    assert calls == ["title_bar", "tab_strip", "session_picker"], (
        f"regions must declare top-to-bottom in visual order; got {calls}"
    )
    assert priority_kwargs == [], "canonical declarations must not pass priority"


def test_assembled_shell_recent_up_walks_header_create_then_tab_strip(
    qapp, qtbot, tmp_path, monkeypatch
):
    """Assembled shell: recent card Up reaches header → create card → tab strip."""
    from types import SimpleNamespace

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

    from core.app_shell_navigation import register_app_shell_navigation
    from core.nav_surfaces import undeclare_all_for_root, widget_region_id
    from core.store import INITIAL_WORKSPACE_SESSION_TYPE
    from services.io.recent_projects import RecentProjectRecord, VIEW_GRID
    from tabs.registry import TabRegistry
    from tabs.session_picker.widget import SessionPickerWidget
    from ui.icon_manager import AppIcon
    from ui.widgets.workspace_tab_strip import WorkspaceTabStrip

    panel_path = "tabs.session_picker.recent.panel"
    records: list[RecentProjectRecord] = []
    for i in range(4):
        path = tmp_path / f"shell{i}.imgsli"
        path.write_text("{}")
        records.append(
            RecentProjectRecord(
                path=str(path),
                display_name=f"shell{i}",
                opened_at="2026-01-01T00:00:00+00:00",
                session_types=("image_compare",),
            )
        )
    monkeypatch.setattr(f"{panel_path}.list_recent_projects", lambda **kwargs: list(records))
    monkeypatch.setattr(
        f"{panel_path}.sort_recent_projects", lambda recs, **kwargs: list(recs)
    )
    monkeypatch.setattr(f"{panel_path}.get_recent_view_mode", lambda **kwargs: VIEW_GRID)

    class _Context:
        def _tr(self, _key: str, default: str = "", *_args, **_kwargs) -> str:
            return default or _key

        def call_service(self, name: str, *_args, **_kwargs):
            if name == "list_session_blueprints":
                return ()
            return None

        def get_active_session(self):
            return None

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
    QApplication.processEvents()

    monkeypatch.setattr(
        TabRegistry,
        "get_page",
        lambda self, session_type: (
            picker if session_type == INITIAL_WORKSPACE_SESSION_TYPE else None
        ),
    )
    register_app_shell_navigation(window)
    qtbot.waitUntil(
        lambda: widget_region_id(picker._card_entries()[0][1]) == "session-picker",
        timeout=3000,
    )
    try:
        first_recent = picker._recent_panel._items.card_for(records[0].path)
        assert first_recent is not None
        first_recent.setFocus(Qt.FocusReason.OtherFocusReason)
        QTest.qWait(30)
        assert QApplication.focusWidget() is first_recent

        QTest.keyClick(first_recent, Qt.Key.Key_Up)
        QTest.qWait(30)
        header = picker._recent_panel._header
        header_buttons = [
            b
            for b in (
                header.sort_button,
                header.sort_order_button,
                header.view_button,
            )
            if b.isVisible()
        ]
        focused = QApplication.focusWidget()
        assert focused in header_buttons, (
            "Up from a recent card must land on the shelf header, "
            f"got {focused!r}"
        )
        assert getattr(focused, "_keyboard_focus", False) is True

        QTest.keyClick(focused, Qt.Key.Key_Up)
        QTest.qWait(30)
        focused = QApplication.focusWidget()
        create_cards = [
            card for _type, card in picker._card_entries() if card.isVisible()
        ]
        assert focused in create_cards, (
            "Up from the shelf header must reach a create card, "
            f"got {focused!r}"
        )
        assert getattr(focused, "_keyboard_focus", False) is True

        strip_controls = (strip.tab_bar, strip.add_button)
        for _ in range(len(create_cards) + 2):
            if focused in strip_controls:
                break
            QTest.keyClick(focused, Qt.Key.Key_Up)
            QTest.qWait(30)
            focused = QApplication.focusWidget()
        assert focused in strip_controls, (
            "Up past the last create card must reach the tab strip, "
            f"got {focused!r}"
        )
        assert widget_region_id(focused) == "tab-strip"
        assert getattr(focused, "_keyboard_focus", False) is True
    finally:
        undeclare_all_for_root(window)
        window.close()
        window.deleteLater()
        QApplication.processEvents()
