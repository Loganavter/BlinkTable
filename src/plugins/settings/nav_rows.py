"""Settings-dialog canonical row declarations.

Each settings page accumulates its visual row containers in order and then
declares them as one canonical :class:`NavigationRegion` on the dialog's base
surface.  Sidebar, search, pages and action bar are regions of the same
surface; Left/Right hand-offs are region `edges` targets resolved by the
toolkit manager.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtWidgets import QLayout, QVBoxLayout, QWidget

from sli_ui_toolkit.managers import NavigationManager

SIDEBAR_TAG = "settings-sidebar"
PAGE_TAG = "settings-page"


def _wrap_row(item: QWidget | QLayout) -> QWidget:
    if isinstance(item, QWidget):
        row = QWidget()
        row_layout = QVBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(item)
        return row
    row = QWidget()
    row.setLayout(item)
    return row


class SettingsRowBuilder:
    """Accumulates page row containers in visual construction order."""

    def __init__(self, *, tag: str = "settings-page") -> None:
        self._tag = tag
        self._rows: list[QWidget] = []

    @property
    def tag(self) -> str:
        return self._tag

    @property
    def rows(self) -> list[QWidget]:
        return list(self._rows)

    def row(self, item: QWidget | QLayout) -> QWidget:
        row = _wrap_row(item)
        self._rows.append(row)
        return row

    def extend(self, rows: list[QWidget]) -> None:
        self._rows.extend(rows)


def _sidebar_rows(sidebar: QWidget) -> list[list[QWidget]]:
    rows: list[list[QWidget]] = []
    count = int(getattr(sidebar, "count", lambda: 0)() or 0)
    row_button = getattr(sidebar, "row_button", None)
    for index in range(count):
        button = row_button(index) if callable(row_button) else None
        if button is not None:
            rows.append([button])
    return rows


def _ensure_sidebar_surface(dialog):
    from core.nav_surfaces import declare_rows_surface

    existing = getattr(dialog, "_sidebar_nav_handle", None)
    if existing is not None:
        return existing
    sidebar = getattr(dialog, "sidebar", None)
    if sidebar is None:
        return None
    handle = declare_rows_surface(
        sidebar,
        lambda: _sidebar_rows(sidebar),
        tag=SIDEBAR_TAG,
        mode="explicit",
        root=dialog,
        edges={"right": PAGE_TAG, "down": "settings-actions"},
        priority=-20,
    )
    dialog._sidebar_nav_handle = handle
    dialog._sidebar_nav_section = handle  # legacy attr name kept for callers/tests
    return handle


def page_nav_builder(dialog, *, tag: str):
    """Return a fresh row builder for one settings page.

    Also ensures the sidebar region exists (its Right hand-off targets the
    active page region).
    """
    _ensure_sidebar_surface(dialog)
    return SettingsRowBuilder(tag=tag)


def register_page_navigation(dialog, page: QWidget, builder: SettingsRowBuilder) -> None:
    """Declare *page*'s accumulated rows as the active page region."""
    from core.nav_surfaces import declare_rows_surface

    _ensure_sidebar_surface(dialog)
    rows_snapshot = builder.rows
    handle = declare_rows_surface(
        page,
        lambda: rows_snapshot,
        tag=PAGE_TAG,
        mode="containers",
        root=dialog,
        edges={"left": SIDEBAR_TAG},
        priority=-10,
    )
    tag_attr = builder.tag.replace("-", "_")
    setattr(dialog, f"_{tag_attr}_nav_section", handle)
    dialog._sidebar_nav_section = getattr(dialog, "_sidebar_nav_handle", None)
    return handle
