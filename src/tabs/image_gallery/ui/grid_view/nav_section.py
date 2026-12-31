"""Canonical navigation declaration for the gallery card grid.

The grid's live cards and series headers are published as visual row bands on
the main window's base surface.  The toolkit manager owns row walking,
Home/End (through a declared caret callback for exact first/last card) and
cross-region hand-off to the tab toolbar above and whatever is below.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from sli_ui_toolkit.managers import ControlCapability, NavigationControl
from sli_ui_toolkit.ui.managers.nav_rows import accepts_keyboard_focus, group_visual_rows

__all__ = ["declare_grid_navigation", "grid_navigation_rows"]


def _home_end_control(view, widget) -> NavigationControl:
    def _caret(key: int) -> bool:
        key_int = int(key)
        if key_int == int(Qt.Key.Key_Home):
            return bool(view.focus_first_card())
        if key_int == int(Qt.Key.Key_End):
            return bool(view.focus_last_card())
        return False

    return NavigationControl(
        widget,
        capabilities={ControlCapability.CARET},
        on_caret=_caret,
    )


def _scroll_caret_control(view, scroll):
    def _caret(key: int) -> bool:
        key_int = int(key)
        if key_int == int(Qt.Key.Key_Up):
            return bool(view.focus_first_card())
        if key_int == int(Qt.Key.Key_Down):
            return bool(view.focus_last_card())
        return False

    return NavigationControl(
        scroll,
        capabilities={ControlCapability.CARET},
        on_caret=_caret,
    )


def grid_navigation_rows(view):
    cards = list(view._live_cards_in_order())
    headers = list(view._live_headers_in_order())
    widgets = [
        w
        for w in (*headers, *cards)
        if isinstance(w, object) and w is not None and accepts_keyboard_focus(w)
    ]
    rows = group_visual_rows(widgets)
    if not rows:
        # Bootstrap row: first card or header even before layout settles.
        fallback = cards[:1] or headers[:1]
        rows = [[fallback[0]]] if fallback else []
    return [[_home_end_control(view, w) for w in row] for row in rows]


def declare_grid_navigation(view, *, root=None):
    from core.nav_surfaces import declare_surface_region
    from sli_ui_toolkit.managers import NavRegion

    target_root = root if root is not None else (view.window() or view)
    handle = declare_surface_region(
        target_root,
        NavRegion(
            id="image-gallery-grid",
            owner=view,
            rows=lambda: grid_navigation_rows(view),
        ),
    )
    view._nav_section = handle
    scroll = getattr(view, "scroll_area", None)
    scroll_handle = None
    if isinstance(scroll, QWidget):
        scroll_handle = declare_surface_region(
            target_root,
            NavRegion(
                id="image-gallery-grid-scroll",
                owner=scroll,
                rows=lambda: [[_scroll_caret_control(view, scroll)]],
                edges={
                    "up": "consume",
                    "down": "consume",
                    "left": "consume",
                    "right": "consume",
                },
            ),
        )
    view._nav_scroll_section = scroll_handle
    return handle
