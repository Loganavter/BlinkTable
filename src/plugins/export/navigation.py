"""Canonical keyboard navigation for the Export dialog.

The dialog is a vertical form whose rows change visibility with the chosen
format.  The whole dialog subtree is declared as one canonical auto-scan
region on its base surface, so hidden rows drop out live.
"""

from __future__ import annotations

from PySide6.QtWidgets import QDialog


def register_export_navigation(dialog) -> None:
    """Declare the dialog's auto-scan region (idempotent)."""
    if getattr(dialog, "_export_nav_handle", None) is not None:
        return
    from core.nav_surfaces import declare_surface_region
    from sli_ui_toolkit.managers import NavRegion

    on_escape = dialog.reject if isinstance(dialog, QDialog) else None
    region = NavRegion(id="export", owner=dialog)
    handle = declare_surface_region(dialog, region, on_escape=on_escape)
    dialog._export_nav_handle = handle
    dialog._export_nav_section = handle


def unregister_export_navigation(dialog) -> None:
    """Drop the dialog's region (idempotent)."""
    handle = getattr(dialog, "_export_nav_handle", None)
    if handle is None:
        return
    try:
        handle.unregister()
    except Exception:
        pass
    dialog._export_nav_handle = None
    dialog._export_nav_section = None
