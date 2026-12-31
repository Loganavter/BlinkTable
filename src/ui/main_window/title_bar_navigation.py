"""Canonical app-side declarations for CSD title bars.

The toolkit ``CustomTitleBar`` declares its own base navigation surface for
Left/Right between its buttons.  The host adds the cross-region layout: the
title bar is the top row of its window/dialog surface, so Down hands off to
the region below and Up stays at the top.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtWidgets import QWidget


def declare_title_bar_surface(
    title_bar: QWidget,
    *,
    root: QWidget,
    tag: str = "title-bar",
    on_escape: Callable[[], object] | None = None,
    edges: dict[str, str] | None = None,
):
    """Declare *title_bar* as the top canonical region of *root*."""
    from core.nav_surfaces import declare_surface_region
    from sli_ui_toolkit.managers import NavRegion

    region = NavRegion(id=tag, owner=title_bar, edges=dict(edges or {}))
    return declare_surface_region(root, region, on_escape=on_escape)


__all__ = ["declare_title_bar_surface"]
