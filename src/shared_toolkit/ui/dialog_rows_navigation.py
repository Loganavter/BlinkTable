"""Canonical dialog rows navigation and title-bar pairing.

``register_dialog_auto_navigation`` declares a dialog's controls as a
canonical :class:`NavigationRegion` on the dialog's own base surface.  Key
routing, edge policy, caret/value capabilities and focus restore live in the
toolkit ``NavigationManager``.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

__all__ = ["register_dialog_auto_navigation"]

ROWS_NAV_HANDLE_ATTR = "_rows_nav_handle"


def register_dialog_auto_navigation(dialog: QWidget, rows, *, tag: str = "dialog-rows"):
    """Declare *dialog*'s visual rows as a canonical region (idempotent)."""
    from core.nav_surfaces import declare_surface_region
    from sli_ui_toolkit.managers import NavRegion

    from PySide6.QtWidgets import QDialog

    on_escape = dialog.reject if isinstance(dialog, QDialog) else None
    _promote_declared_click_focus(rows)
    region = NavRegion(id=tag, owner=dialog, rows=rows)
    handle = declare_surface_region(dialog, region, on_escape=on_escape)
    dialog._rows_nav_section = handle  # type: ignore[attr-defined]
    dialog._rows_nav_handle = handle  # type: ignore[attr-defined]
    return handle


def _promote_declared_click_focus(rows) -> None:
    """Explicit row controls must be arrow-ring leaves.

    The canonical snapshot includes only TabFocus-capable controls; a
    click-focus row control (e.g. the selectable message body) declared in the
    dialog's rows is promoted so the declared row walk can land on and leave
    it (the toolkit does the same for CSD title-bar role buttons).
    """
    if callable(rows):
        return
    try:
        items = list(rows)
    except TypeError:
        return
    for item in items:
        members = list(item) if isinstance(item, (list, tuple)) else [item]
        for member in members:
            widget = getattr(member, "widget", member)
            if not isinstance(widget, QWidget):
                continue
            try:
                if widget.focusPolicy() == Qt.FocusPolicy.ClickFocus:
                    widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            except RuntimeError:
                continue
