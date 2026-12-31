"""Canonical dialog rows navigation and title-bar pairing.

``register_dialog_auto_navigation`` declares a dialog's controls as a
canonical :class:`NavigationRegion` on the dialog's own base surface.  Key
routing, edge policy, caret/value capabilities and focus restore live in the
toolkit ``NavigationManager``.
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

__all__ = ["register_dialog_auto_navigation"]

ROWS_NAV_HANDLE_ATTR = "_rows_nav_handle"


def register_dialog_auto_navigation(dialog: QWidget, rows, *, tag: str = "dialog-rows"):
    """Declare *dialog*'s visual rows as a canonical region (idempotent)."""
    from core.nav_surfaces import declare_surface_region
    from sli_ui_toolkit.managers import NavRegion

    from PySide6.QtWidgets import QDialog

    on_escape = dialog.reject if isinstance(dialog, QDialog) else None
    region = NavRegion(id=tag, owner=dialog, rows=rows)
    handle = declare_surface_region(dialog, region, on_escape=on_escape, claim_mode="explicit")
    dialog._rows_nav_section = handle  # type: ignore[attr-defined]
    dialog._rows_nav_handle = handle  # type: ignore[attr-defined]
    return handle
