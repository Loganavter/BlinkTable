"""Canonical app-shell navigation declarations (title bar, tab strip, picker).

Title bar, tab strip and session picker are canonical ``NavRegion`` entries
of the main window's base navigation surface.  The toolkit
``NavigationManager`` routes keys between regions by geometry and the strict
directional band; this module publishes the region data only.
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from sli_ui_toolkit.managers import (
    ControlCapability,
    NavRegion,
    NavigationControl,
)

__all__ = [
    "register_picker_page_surface",
    "register_tab_strip_surface",
]


def register_tab_strip_surface(tab_strip: QWidget, *, root: QWidget):
    """Declare the workspace tab strip as one canonical region."""
    from core.nav_surfaces import declare_surface_region

    tab_bar = getattr(tab_strip, "tab_bar", None)
    add_button = getattr(tab_strip, "add_button", None)

    def _rows():
        row: list[NavigationControl] = []
        if tab_bar is not None and tab_bar.isVisible():
            row.append(
                NavigationControl(
                    tab_bar,
                    capabilities={ControlCapability.ACTIVATION},
                    on_activate=getattr(tab_bar, "activate", None),
                )
            )
        if add_button is not None and add_button.isVisible():
            row.append(NavigationControl(add_button))
        return [row] if row else []

    region = NavRegion(
        id="tab-strip",
        owner=tab_strip,
        rows=_rows,
        edges={"left": "wrap", "right": "wrap", "up": "title-bar"},
    )
    return declare_surface_region(root, region)


def register_picker_page_surface(page: QWidget, *, root: QWidget):
    """Declare the picker's create cards, recent header and recent cards."""
    from core.nav_surfaces import declare_surface_region

    def _create_rows():
        cards = [
            card
            for _type, card in list(getattr(page, "_card_entries", lambda: [])() or [])
            if card is not None and card.isVisible()
        ]
        return [[card] for card in cards]

    create_region = NavRegion(
        id="session-picker",
        owner=page,
        rows=_create_rows,
    )
    create_handle = declare_surface_region(root, create_region)

    panel = getattr(page, "_recent_panel", None)
    header = getattr(panel, "_header", None) if panel is not None else None
    items = getattr(panel, "_items", None) if panel is not None else None
    if header is None:
        return create_handle

    def _header_controls():
        buttons = [
            b
            for b in (
                getattr(header, "sort_button", None),
                getattr(header, "sort_order_button", None),
                getattr(header, "view_button", None),
            )
            if b is not None and b.isVisible()
        ]
        return [[NavigationControl(button) for button in buttons]] if buttons else []

    header_region = NavRegion(
        id="session-recent-header",
        owner=header,
        rows=_header_controls,
        # The header controls sit right-aligned while grid cards start at the
        # left margin; geometry alone cannot reach any card below at narrow
        # widths, so the region id enters the shelf's first row.
        edges={"down": "session-recent-items"},
    )
    declare_surface_region(root, header_region)

    if items is None:
        return create_handle

    def _recent_rows():
        try:
            live = list(items._ordered_live_cards())
        except Exception:
            live = []
        columns = max(1, int(getattr(items, "_grid_columns", 1) or 1))
        cards = [card for _index, card in live if card.isVisible()]
        rows = []
        for start in range(0, len(cards), columns):
            chunk = cards[start : start + columns]
            if chunk:
                rows.append([NavigationControl(card) for card in chunk])
        return rows

    items_region = NavRegion(
        id="session-recent-items",
        owner=items,
        rows=_recent_rows,
        # Left-column cards do not overlap the right-aligned header controls,
        # so Up must enter the header region explicitly.
        edges={"up": "session-recent-header"},
    )
    declare_surface_region(root, items_region)
    return create_handle
