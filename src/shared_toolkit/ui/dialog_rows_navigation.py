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
    from core.nav_surfaces import declare_rows_surface

    from PySide6.QtWidgets import QDialog, QApplication

    on_escape = None
    if isinstance(dialog, QDialog):
        def _escape() -> bool:
            try:
                if dialog.isVisible():
                    dialog.reject()
                    return True
            except RuntimeError:
                return False
            return False
        on_escape = _escape
    handle = declare_rows_surface(
        dialog,
        rows,
        tag=tag,
        mode="explicit",
        root=dialog,
        on_escape=on_escape,
        priority=0,
    )
    dialog._rows_nav_section = handle  # type: ignore[attr-defined]
    return handle
