"""Canonical app-shell navigation declarations (title bar, tab strip, picker).

Title bar, tab strip and session picker are canonical ``NavRegion`` entries
of the main window's base navigation surface.  The toolkit
``NavigationManager`` routes keys between regions by geometry; this module
only publishes the region data and a few focus helpers used by the shell and
tests.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QWidget

from sli_ui_toolkit.managers import (
    ControlCapability,
    NavRegion,
    NavigationControl,
    NavigationManager,
)

__all__ = [
    "register_picker_page_surface",
    "register_tab_strip_surface",
    "TabStripSection",
    "tab_strip_focus_first",
    "tab_strip_focus_last",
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
                    capabilities={
                        ControlCapability.ACTIVATION,
                        ControlCapability.CARET,
                    },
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
        edges={"left": "wrap", "right": "wrap"},
    )
    return declare_surface_region(root, region, claim_mode="explicit")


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
        edges={
            "left": "consume",
            "right": "consume",
            "up": "consume",
            "down": "session-recent-header",
        },
    )
    create_handle = declare_surface_region(root, create_region, claim_mode="explicit")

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
        controls = []
        for button in buttons:
            def _caret(key: int, _button=button) -> bool:
                key_int = int(key)
                if key_int == int(Qt.Key.Key_Up):
                    fn = getattr(page, "focus_last_create_card", None)
                    return bool(fn()) if callable(fn) else False
                if key_int == int(Qt.Key.Key_Down):
                    target = None
                    try:
                        live = items._ordered_live_cards() if items is not None else []
                        target = live[0][1] if live else None
                    except Exception:
                        target = None
                    if target is None:
                        return False
                    try:
                        target.setFocus(NavigationManager.get_instance().current_focus_reason())
                        return True
                    except Exception:
                        return False
                return False

            controls.append(
                NavigationControl(
                    button,
                    capabilities={ControlCapability.CARET},
                    on_caret=_caret,
                )
            )
        return [controls] if controls else []

    header_region = NavRegion(
        id="session-recent-header",
        owner=header,
        rows=_header_controls,
        edges={
            "left": "consume",
            "right": "consume",
            "up": "session-picker",
            "down": "session-recent-items",
        },
    )
    declare_surface_region(root, header_region, claim_mode="explicit")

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
        edges={
            "left": "consume",
            "right": "consume",
            "up": "session-recent-header",
            "down": "consume",
        },
    )
    declare_surface_region(root, items_region, claim_mode="explicit")
    return create_handle


def tab_strip_focus_first(tab_strip: QWidget, ref_x: float | None = None, *, reason: Qt.FocusReason) -> bool:
    """Focus the tab bar (nearest tab cursor) or the add button."""
    tab_bar = getattr(tab_strip, "tab_bar", None)
    add_btn = getattr(tab_strip, "add_button", None)
    add_visible = add_btn is not None and add_btn.isVisible()
    if tab_bar is None:
        if add_visible:
            add_btn.setFocus(reason)
            return True
        return False
    if ref_x is not None and add_visible:
        try:
            tab_bar_x = tab_bar.mapToGlobal(tab_bar.rect().center()).x()
            add_x = add_btn.mapToGlobal(add_btn.rect().center()).x()
            if abs(add_x - ref_x) < abs(tab_bar_x - ref_x):
                add_btn.setFocus(reason)
                return True
        except Exception:
            pass
    if ref_x is not None:
        try:
            count = len(getattr(tab_bar, "_tabs", None) or [])
            if count:
                local_x = tab_bar.mapFromGlobal(QPoint(int(ref_x), 0)).x()
                idx = tab_bar.tabAt(QPoint(int(local_x), tab_bar.height() // 2))
                if idx < 0:
                    idx = 0 if local_x < 0 else count - 1
                tab_bar._focused_index = idx
                tab_bar._ensure_visible(idx)
                tab_bar.update()
        except Exception:
            pass
    try:
        tab_bar.setFocus(reason)
        return True
    except Exception:
        if add_visible:
            add_btn.setFocus(reason)
            return True
        return False


def tab_strip_focus_last(tab_strip: QWidget, ref_x: float | None = None, *, reason: Qt.FocusReason) -> bool:
    """Entering the strip from below lands on the add button or nearest tab."""
    if ref_x is not None:
        return tab_strip_focus_first(tab_strip, ref_x, reason=reason)
    add_btn = getattr(tab_strip, "add_button", None)
    if add_btn is not None and add_btn.isVisible():
        add_btn.setFocus(reason)
        return True
    return tab_strip_focus_first(tab_strip, None, reason=reason)


class TabStripSection:
    """Focus-placement helper for the workspace tab strip (no key routing)."""

    def __init__(self, tab_strip: QWidget) -> None:
        self._tab_strip = tab_strip

    def focus_first(self, ref_x: float | None = None, *, reason: Qt.FocusReason) -> bool:
        return tab_strip_focus_first(self._tab_strip, ref_x, reason=reason)

    def focus_last(self, ref_x: float | None = None, *, reason: Qt.FocusReason) -> bool:
        return tab_strip_focus_last(self._tab_strip, ref_x, reason=reason)
