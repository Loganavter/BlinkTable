"""Canonical keyboard navigation for the Image-properties dialog.

The dialog is a read-only document canvas plus one action row.  Its whole
dialog subtree is declared as one canonical auto-scan region on the dialog's
base surface; the toolkit owns key routing and focus reveal.
"""

from __future__ import annotations

from PySide6.QtWidgets import QDialog


def register_image_properties_navigation(dialog) -> None:
    """Declare the dialog's auto-scan region (idempotent)."""
    if getattr(dialog, "_image_properties_nav_handle", None) is not None:
        return
    from core.nav_surfaces import declare_auto_surface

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
    handle = declare_auto_surface(
        dialog,
        tag="image-properties",
        root=dialog,
        on_escape=on_escape,
    )
    dialog._image_properties_nav_handle = handle
    dialog._image_properties_nav_section = handle
