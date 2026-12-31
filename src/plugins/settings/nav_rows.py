"""Settings-dialog canonical row declarations.

Each settings page accumulates its visual row containers in order and then
declares them as one canonical :class:`NavRegion` on the dialog's base
surface.  Sidebar, search, pages and action bar are regions of the same
surface; Left/Right hand-offs are explicit region `edges` targets resolved by
the toolkit manager.
"""

from __future__ import annotations

from PySide6.QtWidgets import QLayout, QScrollArea, QVBoxLayout, QWidget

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
    from core.nav_surfaces import declare_surface_region
    from sli_ui_toolkit.managers import NavRegion

    existing = getattr(dialog, "_sidebar_nav_handle", None)
    if existing is not None:
        return existing
    sidebar = getattr(dialog, "sidebar", None)
    if sidebar is None:
        return None
    region = NavRegion(
        id=SIDEBAR_TAG,
        owner=sidebar,
        rows=lambda: _sidebar_rows(sidebar),
        edges={"right": PAGE_TAG, "down": "settings-actions"},
    )
    handle = declare_surface_region(dialog, region, claim_mode="explicit")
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
    from core.nav_surfaces import container_control_rows, declare_surface_region
    from sli_ui_toolkit.managers import NavRegion

    _ensure_sidebar_surface(dialog)
    rows_snapshot = builder.rows

    def _page_rows():
        rows = []
        for container in rows_snapshot:
            rows.extend(container_control_rows(container, page))
        return rows

    region = NavRegion(
        id=PAGE_TAG,
        owner=page,
        rows=_page_rows,
        edges={"left": SIDEBAR_TAG},
    )
    scroll_containers = []
    scroll = getattr(page, "scroll_area", None)
    if not isinstance(scroll, QWidget):
        scroll = page.findChild(QScrollArea)
    if isinstance(scroll, QWidget):
        scroll_containers.append(scroll)
    handle = declare_surface_region(
        dialog, region, scroll_containers=scroll_containers
    )
    tag_attr = builder.tag.replace("-", "_")
    setattr(dialog, f"_{tag_attr}_nav_section", handle)
    dialog._sidebar_nav_section = getattr(dialog, "_sidebar_nav_handle", None)
    return handle
