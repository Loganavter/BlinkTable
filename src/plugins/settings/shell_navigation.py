"""Canonical navigation declarations for the Settings dialog shell.

Regions on the dialog's base surface in visual order:

* search field (priority -90) — above the sidebar and pages;
* sidebar list and the active page (priority -20 / -10);
* action bar OK / Cancel (priority 100) — below the content pages.

Title bar is declared by ``register_dialog_title_bar_navigation``.
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from sli_ui_toolkit.managers import NavigationManager


def register_title_bar_navigation(dialog) -> None:
    """Declare the CSD title bar region (idempotent)."""
    title_bar = getattr(dialog, "_csd_title_bar", None)
    if title_bar is None or getattr(dialog, "_title_bar_nav_handle", None) is not None:
        return
    from shared_toolkit.ui.decorate_dialog import register_dialog_title_bar_navigation

    register_dialog_title_bar_navigation(dialog)


def register_search_navigation(dialog) -> None:
    """Declare the search field region (idempotent)."""
    host = getattr(dialog, "search_header_host", None)
    if host is None or getattr(dialog, "_search_nav_handle", None) is not None:
        return
    from core.nav_surfaces import declare_rows_surface

    handle = declare_rows_surface(
        host,
        lambda: [host],
        tag="settings-search",
        mode="containers",
        root=dialog,
        priority=-90,
    )
    dialog._search_nav_handle = handle
    dialog._search_nav_section = handle


def register_action_bar_navigation(dialog) -> None:
    """Declare the OK/Cancel action bar region (idempotent)."""
    bar = getattr(dialog, "action_bar", None)
    if bar is None or getattr(dialog, "_action_bar_nav_handle", None) is not None:
        return
    from core.nav_surfaces import declare_rows_surface

    handle = declare_rows_surface(
        bar,
        lambda: [bar],
        tag="settings-actions",
        mode="containers",
        root=dialog,
        priority=100,
    )
    dialog._action_bar_nav_handle = handle
    dialog._action_bar_nav_section = handle
