"""Centralized canonical app-shell navigation registration.

Declares the three fixed app-shell regions (title bar, tab strip, session
picker) on the main window's base navigation surface once, in visual
top-to-bottom order: title bar -> tab strip -> session picker.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from core.nav_debug import nav_debug
from core.log_names import APP_LOGGER_NAME

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget

logger = logging.getLogger(APP_LOGGER_NAME)


def register_app_shell_navigation(window: "QWidget") -> None:
    """Declare title bar, tab strip, and session picker regions on *window*."""
    from core.nav_surfaces import declare_toolbar_navigation

    # 1. CSD title bar (topmost region).
    title_bar = getattr(window, "_custom_title_bar", None)
    if title_bar is not None:
        from ui.main_window.title_bar_navigation import declare_title_bar_surface

        declare_title_bar_surface(title_bar, root=window, priority=-100)
        nav_debug("[nav-titlebar] declared title bar surface")

    # 2. Workspace tab strip — below title bar, above session picker.
    tab_strip = getattr(window.ui, "workspace_tabs", None) if hasattr(window, "ui") else None
    if tab_strip is not None:
        from core.navigation_sections import register_tab_strip_surface

        register_tab_strip_surface(tab_strip, root=window, priority=-50)
        nav_debug("[nav-tabstrip] declared tab strip surface")

    # 3. Session picker — bottom of the visual shell hierarchy.
    from core.store import INITIAL_WORKSPACE_SESSION_TYPE
    from tabs.registry import TabRegistry

    _picker_page = TabRegistry().get_page(INITIAL_WORKSPACE_SESSION_TYPE)
    if _picker_page is not None:
        from core.navigation_sections import register_picker_page_surface

        register_picker_page_surface(_picker_page, root=window, priority=0)
        nav_debug("[nav-picker] declared session picker surface")
