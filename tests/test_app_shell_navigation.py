"""Smoke test: app-shell navigation regions declare in visual order.

``core.app_shell_navigation.register_app_shell_navigation`` declares the three
fixed app-shell regions (title bar -> tab strip -> session picker) on the main
window's canonical base surface in declaration/geometric order.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from sli_ui_toolkit import CustomTitleBar
from sli_ui_toolkit.widgets import Button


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


def _csd_shell_window(qapp, qtbot, monkeypatch, *, with_leading_file: bool):
    """Assembled CSD shell: real CustomTitleBar + WorkspaceTabStrip only."""
    from types import SimpleNamespace

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

    from core.app_shell_navigation import register_app_shell_navigation
    from core.nav_surfaces import widget_region_id
    from tabs.registry import TabRegistry
    from ui.icon_manager import AppIcon
    from ui.widgets.workspace_tab_strip import WorkspaceTabStrip

    monkeypatch.setattr(TabRegistry, "get_page", lambda self, session_type: None)

    window = QWidget()
    window.resize(1000, 600)
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)

    bar = CustomTitleBar(
        window,
        title="CSD shell",
        show_minimize=True,
        show_maximize=True,
        show_close=True,
    )
    if with_leading_file:
        file_btn = Button("File", parent=bar)
        file_btn.setObjectName("csd.file")
        bar.add_buttons([file_btn], zone="leading")
    layout.addWidget(bar)

    strip = WorkspaceTabStrip(add_icon=AppIcon.ADD, close_icon=AppIcon.CLOSE)
    strip.addTab("Session Picker")
    strip.addTab("Image Compare")
    strip.setCurrentIndex(0)
    layout.addWidget(strip)
    layout.addStretch(1)

    window._custom_title_bar = bar
    window.ui = SimpleNamespace(workspace_tabs=strip)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    QTest.qWait(80)
    QApplication.setActiveWindow(window)
    qapp.processEvents()
    register_app_shell_navigation(window)
    qtbot.waitUntil(
        lambda: widget_region_id(strip.tab_bar) == "tab-strip"
        and widget_region_id(bar._controls._min_btn) == "title-bar",
        timeout=3000,
    )
    return window, bar, strip


def _csd_up_down_assertions(qapp, strip, bar, *, with_leading_file: bool):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from core.nav_surfaces import widget_region_id

    title_controls = [
        getattr(bar._controls, name, None)
        for name in ("_min_btn", "_max_btn", "_close_btn")
    ]
    if with_leading_file:
        title_controls.append(bar.findChild(Button, "csd.file"))
    title_controls = [control for control in title_controls if control is not None]
    strip_controls = (strip.tab_bar, strip.add_button)

    for name, control in zip(("tab_bar", "add_button"), strip_controls):
        control.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        assert QApplication.focusWidget() is control
        QTest.keyClick(control, Qt.Key.Key_Up)
        qapp.processEvents()
        up_focused = QApplication.focusWidget()
        assert up_focused is not strip, "Up must never land on the undeclared tab strip parent"
        assert up_focused is not control, f"Up from {name} left focus unchanged"
        assert up_focused in title_controls, (
            f"Up from {name} must reach a title-bar control, got {up_focused!r}"
        )
        assert widget_region_id(up_focused) == "title-bar"

        QTest.keyClick(up_focused, Qt.Key.Key_Down)
        qapp.processEvents()
        down_focused = QApplication.focusWidget()
        assert down_focused is not strip, "Down must never land on the undeclared tab strip parent"
        assert down_focused in strip_controls, (
            f"Down from title bar must reach a tab-strip control, got {down_focused!r}"
        )
        assert widget_region_id(down_focused) == "tab-strip"


@pytest.mark.parametrize("with_leading_file", [False, True])
def test_assembled_csd_shell_tab_strip_up_reaches_title_bar(
    qapp, qtbot, monkeypatch, with_leading_file
):
    """CSD shell: Up from tab bar/add reaches title bar even without x-overlap."""
    from core.nav_surfaces import undeclare_all_for_root

    window, bar, strip = _csd_shell_window(
        qapp, qtbot, monkeypatch, with_leading_file=with_leading_file
    )
    try:
        _csd_up_down_assertions(
            qapp, strip, bar, with_leading_file=with_leading_file
        )
    finally:
        from PySide6.QtWidgets import QApplication

        undeclare_all_for_root(window)
        window.close()
        window.deleteLater()
        QApplication.processEvents()


def _empty_strip_point(qapp, strip):
    """A global point on the strip's empty stretch, outside its declared controls."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication

    right = max(strip.add_button.geometry().right(), strip.tab_bar.geometry().right())
    left = right + 8
    if left >= strip.width() - 4:
        left = max(right + 2, strip.width() // 2)
    local = QPoint(left, strip.height() // 2)
    global_pos = strip.mapToGlobal(local)
    hit = QApplication.widgetAt(global_pos)
    assert hit is strip, f"expected empty strip stretch at {global_pos}, got {hit!r}"
    return global_pos


def test_tab_strip_container_is_not_focusable(qapp):
    from PySide6.QtCore import Qt

    from ui.icon_manager import AppIcon
    from ui.widgets.workspace_tab_strip import WorkspaceTabStrip

    strip = WorkspaceTabStrip(add_icon=AppIcon.ADD, close_icon=AppIcon.CLOSE)
    assert strip.focusPolicy() == Qt.FocusPolicy.NoFocus, (
        "the tab-strip container is not a declared navigation control; only "
        "tab_bar and add_button may take focus"
    )
    strip.deleteLater()
    qapp.processEvents()


@pytest.mark.parametrize("with_leading_file", [False, True])
def test_assembled_csd_shell_empty_strip_click_and_tab_never_focus_container(
    qapp, qtbot, monkeypatch, with_leading_file
):
    """Empty strip click/Tab stays on declared controls, never the container."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from core.control.nav_state import nav_hit_test_payload
    from core.nav_surfaces import undeclare_all_for_root

    window, bar, strip = _csd_shell_window(
        qapp, qtbot, monkeypatch, with_leading_file=with_leading_file
    )
    try:
        _csd_up_down_assertions(
            qapp, strip, bar, with_leading_file=with_leading_file
        )

        global_pos = _empty_strip_point(qapp, strip)
        strip.add_button.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        assert QApplication.focusWidget() is strip.add_button

        QTest.mouseClick(
            strip, Qt.MouseButton.LeftButton, pos=strip.mapFromGlobal(global_pos)
        )
        qapp.processEvents()
        assert QApplication.focusWidget() is not strip, (
            "clicking the empty strip stretch must not focus the container"
        )
        assert QApplication.focusWidget() is strip.add_button, (
            f"empty strip click must leave focus on a declared control, got {QApplication.focusWidget()!r}"
        )

        hit = nav_hit_test_payload(
            registry=None, app=QApplication.instance(), window=window,
            point=[global_pos.x(), global_pos.y()],
        )
        assert hit["hit"]["widget"] == "WorkspaceTabStrip"
        assert hit["claim"] is not None
        assert hit["claim"]["region_id"] == "tab-strip"
        assert hit["claim"]["owned"] is False
        assert hit["focusable"] is False
        assert hit["would_focus"] is False
        assert "NoFocus" in hit["why"]
        assert "not focusable" in hit["why"]

        # Tab traversal from a title-bar control must never land on the
        # container, and must reach the tab strip's declared add_button stop.
        title_controls = [
            getattr(bar._controls, name, None)
            for name in ("_min_btn", "_max_btn", "_close_btn")
        ]
        if with_leading_file:
            title_controls.append(bar.findChild(Button, "csd.file"))
        title_controls = [c for c in title_controls if c is not None]
        start = title_controls[0]
        start.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        seen = []
        for _ in range(24):
            QTest.keyClick(QApplication.focusWidget() or start, Qt.Key.Key_Tab)
            qapp.processEvents()
            focused = QApplication.focusWidget()
            assert focused is not strip, "Tab traversal landed on the undeclared container"
            seen.append(focused)
            if focused is strip.add_button:
                break
        assert strip.add_button in seen, (
            "Tab traversal must reach the declared add_button tab stop"
        )
        assert strip.focusPolicy() == Qt.FocusPolicy.NoFocus
    finally:
        undeclare_all_for_root(window)
        window.close()
        window.deleteLater()
        QApplication.processEvents()
