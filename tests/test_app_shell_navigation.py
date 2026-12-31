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
