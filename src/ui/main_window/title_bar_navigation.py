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
    priority: int = -100,
    on_escape: Callable[[], object] | None = None,
):
    """Declare *title_bar* as the top canonical region of *root*."""
    from core.nav_surfaces import declare_rows_surface

    return declare_rows_surface(
        title_bar,
        lambda: [title_bar],
        tag=tag,
        mode="containers",
        root=root,
        priority=priority,
        on_escape=on_escape,
    )


__all__ = ["declare_title_bar_surface"]
