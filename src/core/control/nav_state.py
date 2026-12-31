"""The live keyboard-navigation model for the control channel (read side).

Reports the canonical toolkit ``NavigationManager`` stack: ``layers`` ->
``regions`` -> ``controls`` declared by the host and toolkit widgets.  Focus
attribution walks canonical declared controls rather than any private legacy
section registry.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from .elements.inventory import Element, collect_elements, rect_list, screen_rect_of

MAX_OVERLAY_CHILDREN = 80


def nav_manager():
    """The toolkit ``NavigationManager`` singleton, or ``None`` (import-guarded)."""
    try:
        from sli_ui_toolkit.managers import NavigationManager

        return NavigationManager.get_instance()
    except Exception:
        return None


def _layers(manager) -> list[Any]:
    if manager is None:
        return []
    try:
        return list(manager.layers)
    except Exception:
        return []


def _region_controls(region) -> list[Any]:
    from core.nav_surfaces import iter_node_controls

    class _Node:
        regions = (region,)

    return [control for _region, control in iter_node_controls(_Node())]


def _layer_controls(node) -> list[tuple[Any, Any]]:
    from core.nav_surfaces import iter_node_controls

    return iter_node_controls(node)


def owner_of(manager, widget: QWidget | None) -> str | None:
    """Canonical region id whose declared controls claim *widget*, or ``None``."""
    if widget is None or manager is None:
        return None
    for node in reversed(_layers(manager)):
        for region, control in _layer_controls(node):
            target = control.widget
            try:
                if target is widget or target.isAncestorOf(widget):
                    rid = getattr(region, "id", None)
                    return str(rid) if rid else str(getattr(node, "layer_id", ""))
            except RuntimeError:
                continue
    return None


def owner_layer_of(manager, widget: QWidget | None) -> str | None:
    """Canonical layer id whose declared controls claim *widget*, or ``None``."""
    if widget is None or manager is None:
        return None
    for node in reversed(_layers(manager)):
        for _region, control in _layer_controls(node):
            target = control.widget
            try:
                if target is widget or target.isAncestorOf(widget):
                    return str(getattr(node, "layer_id", "") or getattr(node, "kind", ""))
            except RuntimeError:
                continue
    return None


def _focus_policy_name(widget: QWidget) -> str:
    try:
        policy = widget.focusPolicy()
    except Exception:
        return "?"
    try:
        return policy.name
    except Exception:
        return str(policy)


def _keyboard_ring(widget: QWidget) -> bool | None:
    try:
        flag = getattr(widget, "_keyboard_focus", None)
    except Exception:
        return None
    return bool(flag) if isinstance(flag, bool) else None


def element_map(registry: Any) -> dict[int, Element]:
    try:
        collected = collect_elements(registry=registry, include_disabled=True)
    except Exception:
        return {}
    out: dict[int, Element] = {}
    for element in collected:
        out.setdefault(id(element.widget), element)
    return out


def widget_row(
    widget: QWidget | None,
    elements: dict[int, Element],
    manager,
) -> dict[str, Any] | None:
    if widget is None:
        return None
    element = elements.get(id(widget))
    try:
        screen_rect: list[int] | None = rect_list(screen_rect_of(widget, widget.rect()))
    except Exception:
        screen_rect = None
    return {
        "widget": type(widget).__name__,
        "object_name": widget.objectName() if hasattr(widget, "objectName") else "",
        "label": element.label if element is not None else "",
        "role": element.role if element is not None else None,
        "element_id": element.id if element is not None else None,
        "focus_policy": _focus_policy_name(widget),
        "keyboard_ring": _keyboard_ring(widget),
        "owned_by_layer": owner_layer_of(manager, widget),
        "owned_by_section": owner_of(manager, widget),
        "enabled": bool(element.enabled) if element is not None else None,
        "visible": bool(element.visible) if element is not None else None,
        "screen_rect": screen_rect,
    }


def focus_widget(window: Any) -> QWidget | None:
    if isinstance(window, QWidget):
        try:
            child = window.focusWidget()
            if child is not None:
                return child
        except Exception:
            pass
    return QApplication.focusWidget()


def _focusables(root: QWidget) -> list[QWidget]:
    out: list[QWidget] = []
    try:
        children = root.findChildren(QWidget)
    except Exception:
        return out
    for child in children:
        try:
            if child.focusPolicy() == Qt.FocusPolicy.NoFocus:
                continue
            if not child.isVisibleTo(root) or not child.isEnabled():
                continue
            if child.width() <= 0 or child.height() <= 0:
                continue
        except Exception:
            continue
        out.append(child)
    return out


def _overlays(
    window: QWidget | None,
    elements: dict[int, Element],
    manager,
    focused: QWidget | None,
) -> list[dict[str, Any]]:
    if window is None:
        return []
    rows: list[dict[str, Any]] = []
    try:
        children = window.findChildren(QWidget)
    except Exception:
        return rows
    for child in children:
        if not type(child).__name__.endswith("Overlay"):
            continue
        try:
            if not child.isVisible() or child.isWindow():
                continue
        except Exception:
            continue
        focusables = _focusables(child)
        row = widget_row(child, elements, manager) or {}
        row.update(
            {
                "children_total": len(focusables),
                "children_shown": min(len(focusables), MAX_OVERLAY_CHILDREN),
                "children_truncated": len(focusables) > MAX_OVERLAY_CHILDREN,
                "focused_child": widget_row(focused, elements, manager)
                if focused is not None and child.isAncestorOf(focused)
                else None,
                "children": [
                    widget_row(item, elements, manager)
                    for item in focusables[:MAX_OVERLAY_CHILDREN]
                ],
            }
        )
        rows.append(row)
    return rows


def _modality(manager) -> dict[str, Any]:
    payload: dict[str, Any] = {"last_input_was_keyboard": None, "focus_reason": None}
    if manager is None:
        return payload
    try:
        payload["last_input_was_keyboard"] = bool(manager.last_input_was_keyboard())
    except Exception:
        pass
    try:
        payload["focus_reason"] = manager.current_focus_reason().name
    except Exception:
        pass
    return payload


def _region_row_count(region) -> int:
    source = getattr(region, "rows", None)
    try:
        raw = source() if callable(source) else (source or ())
        return len(list(raw or ()))
    except Exception:
        return 0


def _layers_payload(manager, elements: dict[int, Element]) -> tuple[list[dict[str, Any]], int]:
    out: list[dict[str, Any]] = []
    total_controls = 0
    for index, node in enumerate(_layers(manager)):
        owner = getattr(node, "owner", None)
        try:
            visible = bool(owner.isVisible()) if isinstance(owner, QWidget) else True
        except Exception:
            visible = False
        regions_payload: list[dict[str, Any]] = []
        for region in getattr(node, "regions", ()) or ():
            controls_payload: list[dict[str, Any]] = []
            for control in _region_controls(region):
                widget = getattr(control, "widget", None)
                if not isinstance(widget, QWidget):
                    continue
                total_controls += 1
                controls_payload.append(
                    {
                        "widget": type(widget).__name__,
                        "object_name": widget.objectName(),
                        "name": getattr(control, "name", None),
                        "capabilities": sorted(
                            str(getattr(cap, "value", cap))
                            for cap in (getattr(control, "capabilities", ()) or ())
                        ),
                        "visible": bool(widget.isVisible()) if _safe(widget) else False,
                        "enabled": bool(widget.isEnabled()) if _safe(widget) else False,
                    }
                )
            regions_payload.append(
                {
                    "id": getattr(region, "id", None),
                    "layout": getattr(region, "layout", "rows"),
                    "edges": dict(getattr(region, "edges", {}) or {}),
                    "rows": _region_row_count(region),
                    "controls": controls_payload,
                }
            )
        out.append(
            {
                "index": index,
                "kind": getattr(node, "kind", "base"),
                "layer_id": getattr(node, "layer_id", ""),
                "owner": type(owner).__name__ if owner is not None else None,
                "visible": visible,
                "regions": regions_payload,
            }
        )
    return out, total_controls


def _safe(widget: QWidget) -> bool:
    try:
        import shiboken6

        return bool(shiboken6.isValid(widget))
    except Exception:
        return True


def nav_state_payload(*, registry: Any, app: Any, window: Any) -> dict[str, Any]:
    """The live canonical navigation model: layers/regions/controls, focus, modality."""
    manager = nav_manager()
    elements = element_map(registry)
    focused = focus_widget(window)
    last_keyboard = None
    try:
        last_keyboard = manager.last_keyboard_focus() if manager is not None else None
    except Exception:
        last_keyboard = None
    layers, controls_count = _layers_payload(manager, elements)
    owner = owner_of(manager, focused)
    owner_layer = owner_layer_of(manager, focused)
    return {
        "source": "live",
        "modality": _modality(manager),
        "focus": widget_row(focused, elements, manager),
        "last_keyboard_focus": widget_row(last_keyboard, elements, manager),
        "owner_layer": owner_layer,
        "owner_section": owner,
        "layers": layers,
        "layers_count": len(layers),
        "controls_count": controls_count,
        "overlays": _overlays(window, elements, manager, focused),
    }


__all__ = [
    "MAX_OVERLAY_CHILDREN",
    "element_map",
    "focus_widget",
    "nav_manager",
    "nav_state_payload",
    "owner_layer_of",
    "owner_of",
    "widget_row",
]
