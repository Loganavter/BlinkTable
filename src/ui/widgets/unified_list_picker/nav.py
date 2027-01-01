"""Canonical keyboard navigation for the unified list picker's two panels.

Two canonical regions (left panel and right panel) are declared on the host
window's base surface while the picker is visible.  Each region lists the
materialized row cells (row button + rating steppers) in visual rows; a cell's
declared ``SELECTION_CURSOR`` hook handles vertical movement as a documented
local grid cursor (including virtual-list scrolling past the materialized
window) while horizontal movement stays the toolkit row walk and the
left/right region edges carry focus across the panel gap by geometry.
"""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QScrollArea, QWidget

from sli_ui_toolkit.managers import (
    ControlCapability,
    NavigationControl,
    NavigationManager,
)

__all__ = [
    "register_picker_navigation",
    "unregister_picker_navigation",
]


def _focus_reason() -> Qt.FocusReason:
    try:
        return NavigationManager.get_instance().current_focus_reason()
    except Exception:
        return Qt.FocusReason.OtherFocusReason


def _scroll_into_view(widget: QWidget) -> None:
    try:
        area: QWidget | None = widget.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if isinstance(area, QScrollArea):
            area.ensureWidgetVisible(widget, 0, 40)
    except Exception:
        pass


def _global_x(widget: QWidget) -> float:
    try:
        return float(widget.mapToGlobal(widget.rect().center()).x())
    except Exception:
        return 0.0


def _global_y(widget: QWidget) -> float:
    try:
        return float(widget.mapToGlobal(widget.rect().center()).y())
    except Exception:
        return 0.0


def _contains(items: list[QWidget], widget: QWidget) -> bool:
    return any(item is widget for item in items)


def _panels(picker: QWidget) -> list[QWidget]:
    panels: list[QWidget] = []
    try:
        for attr in ("panel_left", "panel_right"):
            panel = getattr(picker, attr, None)
            if not isinstance(panel, QWidget):
                continue
            if panel.isVisible():
                panels.append(panel)
    except RuntimeError:
        return []
    return panels


def _cells(panel: QWidget) -> list[QWidget]:
    content = getattr(panel, "content_widget", None)
    if not isinstance(content, QWidget):
        return []
    try:
        candidates = content.findChildren(QWidget)
    except RuntimeError:
        return []
    cells: list[QWidget] = []
    for widget in candidates:
        try:
            if widget is content or not shiboken6.isValid(widget):
                continue
            if widget.focusPolicy() != Qt.FocusPolicy.StrongFocus:
                continue
            if not widget.isVisible() or not widget.isEnabled():
                continue
        except RuntimeError:
            continue
        cells.append(widget)
    return cells


def _panel_rows(panel: QWidget) -> list[list[QWidget]]:
    rows: list[list[QWidget]] = []
    for cell in sorted(_cells(panel), key=lambda w: (round(_global_y(w)), _global_x(w))):
        if rows and abs(_global_y(cell) - _global_y(rows[-1][0])) <= 12:
            rows[-1].append(cell)
        else:
            rows.append([cell])
    for row in rows:
        row.sort(key=_global_x)
    return rows


def _row_cells(row: QWidget) -> list[QWidget]:
    cells = [row]
    try:
        children = row.findChildren(QWidget)
    except RuntimeError:
        children = []
    for child in children:
        try:
            if not shiboken6.isValid(child):
                continue
            if child.focusPolicy() != Qt.FocusPolicy.StrongFocus:
                continue
            if not child.isVisible() or not child.isEnabled():
                continue
        except RuntimeError:
            continue
        cells.append(child)
    cells.sort(key=_global_x)
    return cells


def _row_host_of(widget: QWidget) -> QWidget | None:
    current: QWidget | None = widget
    for _ in range(8):
        if current is None:
            return None
        if getattr(current, "index", None) is not None:
            return current
        current = current.parentWidget()
    return None


def _focus(picker: QWidget, widget: QWidget, reason: Qt.FocusReason) -> bool:
    row_host = _row_host_of(widget)
    index = getattr(row_host, "index", None)
    panel = None
    try:
        if picker.panel_left is widget or picker.panel_left.isAncestorOf(widget):
            panel = picker.panel_left
        elif picker.panel_right is widget or picker.panel_right.isAncestorOf(widget):
            panel = picker.panel_right
    except Exception:
        panel = None
    controller = getattr(panel, "_controller", None) if panel is not None else None
    if row_host is None or index is None or controller is None:
        _scroll_into_view(widget)
    else:
        ref_x = _global_x(widget)
        try:
            before = controller.scroll_offset
            controller.ensure_visible(int(index))
            if controller.scroll_offset != before:
                controller.rebind(force=True)
                replacement = controller.widget_for_index(int(index))
                if replacement is not None:
                    widget = min(
                        _row_cells(replacement),
                        key=lambda w: abs(_global_x(w) - ref_x),
                    )
        except Exception:
            _scroll_into_view(widget)
    try:
        manager = NavigationManager.get_instance()
        manager.set_navigation_focus(widget, reason=reason)
    except Exception:
        try:
            widget.setFocus(reason)
        except RuntimeError:
            return False
    return True


def _step_virtual_row(
    picker: QWidget,
    panel: QWidget,
    rows: list[list[QWidget]],
    index: int,
    delta: int,
    reference: QWidget,
    reason: Qt.FocusReason,
) -> bool:
    row_widget = None
    for cell in rows[index]:
        if getattr(cell, "index", None) is not None:
            row_widget = cell
            break
    controller = getattr(panel, "_controller", None)
    current = getattr(row_widget, "index", None)
    if controller is None or current is None:
        return False
    wanted = int(current) + delta
    try:
        count = int(controller.count())
    except Exception:
        return False
    if not 0 <= wanted < count:
        return False
    try:
        before = controller.scroll_offset
        controller.ensure_visible(wanted)
        if controller.scroll_offset != before:
            rebind = getattr(controller, "rebind", None)
            if callable(rebind):
                rebind(force=True)
    except RuntimeError:
        return False
    target = controller.widget_for_index(wanted)
    if target is None:
        return False
    cells = _row_cells(target)
    if not cells:
        return False
    ref_x = _global_x(reference)
    target_widget = min(cells, key=lambda w: abs(_global_x(w) - ref_x))
    return _focus(picker, target_widget, reason)


def _vertical_move(picker: QWidget, panel: QWidget, widget: QWidget, delta: int) -> bool:
    rows = _panel_rows(panel)
    if not rows:
        return False
    row_index = next(
        (i for i, row in enumerate(rows) if _contains(row, widget)),
        None,
    )
    if row_index is None:
        return False
    target = row_index + delta
    reason = _focus_reason()
    if 0 <= target < len(rows):
        dest = min(rows[target], key=lambda w: abs(_global_x(w) - _global_x(widget)))
        return _focus(picker, dest, reason)
    return _step_virtual_row(picker, panel, rows, row_index, delta, widget, reason)


def _dismiss_picker(picker: QWidget) -> bool:
    """Canonical Escape action for the picker's base-layer regions."""
    try:
        picker.hide()
    except RuntimeError:
        return False
    return True


def _panel_controls(picker: QWidget, panel: QWidget, panel_name: str):
    rows_controls: list[list[NavigationControl]] = []
    for row in _panel_rows(panel):
        controls: list[NavigationControl] = []
        for cell in row:
            def _selection_key(
                key: int,
                _picker=picker,
                _panel=panel,
                _cell=cell,
            ) -> bool:
                key_int = int(key)
                if key_int in (int(Qt.Key.Key_Down), int(Qt.Key.Key_Up)):
                    if _vertical_move(_picker, _panel, _cell, 1 if key_int == int(Qt.Key.Key_Down) else -1):
                        return True
                    if key_int == int(Qt.Key.Key_Up) and _panel is getattr(
                        _picker, "panel_left", None
                    ):
                        # Left-panel top row yields to the opener/geometry edge.
                        return False
                    return True
                if (
                    key_int == int(Qt.Key.Key_Right)
                    and _panel is getattr(_picker, "panel_right", None)
                ):
                    row_host = _row_host_of(_cell)
                    cells = _row_cells(row_host) if row_host is not None else [_cell]
                    if cells and _cell is cells[-1]:
                        return True
                return False

            controls.append(
                NavigationControl(
                    cell,
                    capabilities={ControlCapability.SELECTION_CURSOR},
                    on_caret=_selection_key,
                    on_escape=lambda _picker=picker: _dismiss_picker(_picker),
                )
            )
        if controls:
            rows_controls.append(controls)
    return rows_controls


def _opener_region_id(picker: QWidget) -> str | None:
    """Canonical region id owning the picker's opener anchors, if any."""
    try:
        from core.nav_surfaces import widget_region_id

        manager = NavigationManager.get_instance()
        anchors: list[QWidget] = []
        getter = getattr(picker, "anchor_widgets", None)
        if callable(getter):
            anchors.extend(a for a in getter() if isinstance(a, QWidget))
        for list_num in (1, 2):
            getter = getattr(picker, "anchor_for_list", None)
            if callable(getter):
                anchor = getter(list_num)
                if isinstance(anchor, QWidget) and not any(
                    anchor is existing for existing in anchors
                ):
                    anchors.append(anchor)
        for anchor in anchors:
            rid = widget_region_id(anchor, manager)
            if rid and rid not in ("unified-left", "unified-right"):
                return str(rid)
    except Exception:
        return None
    return None


def register_picker_navigation(picker: QWidget) -> object | None:
    """Declare the picker's two canonical panel regions (idempotent)."""
    existing = getattr(picker, "_nav_section", None)
    if existing is not None:
        return existing
    try:
        from core.nav_surfaces import declare_surface_region
        from sli_ui_toolkit.managers import NavRegion

        root = picker.window() or picker
        left = getattr(picker, "panel_left", None)
        right = getattr(picker, "panel_right", None)
        opener_region = _opener_region_id(picker)
        handles = []
        if isinstance(left, QWidget):
            left_edges = {
                "left": "consume",
                "right": "unified-right",
                "down": "consume",
            }
            if opener_region:
                left_edges["up"] = opener_region
            handles.append(
                declare_surface_region(
                    root,
                    NavRegion(
                        id="unified-left",
                        owner=left,
                        rows=lambda: _panel_controls(picker, left, "left"),
                        edges=left_edges,
                        on_escape=lambda _picker=picker: _dismiss_picker(_picker),
                    ),
                )
            )
        if isinstance(right, QWidget):
            handles.append(
                declare_surface_region(
                    root,
                    NavRegion(
                        id="unified-right",
                        owner=right,
                        rows=lambda: _panel_controls(picker, right, "right"),
                        edges={
                            "left": "unified-left",
                            "right": "consume",
                            "down": "consume",
                            "up": "consume",
                        },
                        on_escape=lambda _picker=picker: _dismiss_picker(_picker),
                    ),
                )
            )
        picker._nav_section = tuple(handles) if handles else True  # type: ignore[attr-defined]
        return picker._nav_section  # type: ignore[attr-defined]
    except Exception:
        return None


def unregister_picker_navigation(picker: QWidget) -> None:
    """Drop the picker's canonical regions, if registered."""
    if getattr(picker, "_nav_section", None) is None:
        return
    try:
        from core.nav_surfaces import undeclare

        for attr in ("panel_left", "panel_right"):
            panel = getattr(picker, attr, None)
            if isinstance(panel, QWidget):
                undeclare(panel)
    except Exception:
        pass
    try:
        picker._nav_section = None  # type: ignore[attr-defined]
    except RuntimeError:
        pass
