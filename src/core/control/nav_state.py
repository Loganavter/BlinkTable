"""The live keyboard-navigation model for the control channel (read side).

Reports the canonical toolkit ``NavigationManager`` stack: ``layers`` ->
``regions`` -> ``controls`` declared by the host and toolkit widgets.  Focus
attribution walks canonical declared controls rather than any private legacy
section registry.
"""

from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QWidget

from .elements.inventory import Element, collect_elements, rect_list, screen_rect_of

MAX_OVERLAY_CHILDREN = 80
MAX_TRACES_REQUEST = 100
_TRACE_COUNT_LIMIT = 1000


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


def nav_state_payload(
    *, registry: Any, app: Any, window: Any, traces: int = 0
) -> dict[str, Any]:
    """The live canonical navigation model: layers/regions/controls, focus, modality."""
    manager = nav_manager()
    elements = element_map(registry)
    focused = focus_widget(window)
    try:
        last_keyboard = manager.last_keyboard_focus() if manager is not None else None
    except Exception:
        last_keyboard = None
    layers, controls_count = _layers_payload(manager, elements)
    owner = owner_of(manager, focused)
    owner_layer = owner_layer_of(manager, focused)
    trace_count = 0
    if manager is not None:
        try: trace_count = len(manager.navigation_traces(limit=_TRACE_COUNT_LIMIT))
        except Exception: trace_count = 0
    payload = {
        "source": "live", "modality": _modality(manager),
        "focus": widget_row(focused, elements, manager),
        "last_keyboard_focus": widget_row(last_keyboard, elements, manager),
        "owner_layer": owner_layer, "owner_section": owner,
        "layers": layers, "layers_count": len(layers), "controls_count": controls_count,
        "overlays": _overlays(window, elements, manager, focused),
        "trace_count": trace_count,
    }
    requested = max(0, min(MAX_TRACES_REQUEST, int(traces or 0)))
    if requested > 0:
        try:
            source = manager.navigation_traces(limit=requested) if manager else []
            payload["traces"] = [trace for trace in source if isinstance(trace, dict)]
        except Exception:
            payload["traces"] = []
    return payload

def parse_hit_point(point: Any) -> tuple[float, float]:
    """Parse ``[x, y]`` / ``{"x","y"}`` / ``"x,y"`` into finite floats."""
    if isinstance(point, bool) or point is None:
        raise ValueError("nav_hit_test needs a 'point' (global logical screen coordinates)")
    if isinstance(point, (list, tuple)):
        if len(point) != 2:
            raise ValueError(f"nav_hit_test point must have two coordinates, got {point!r}")
        raw_x, raw_y = point
    elif isinstance(point, dict):
        if "x" not in point or "y" not in point:
            raise ValueError(f"nav_hit_test point object needs x and y, got {point!r}")
        raw_x, raw_y = point["x"], point["y"]
    elif isinstance(point, str):
        parts = point.split(",")
        if len(parts) != 2:
            raise ValueError(f"nav_hit_test point string must be 'x,y', got {point!r}")
        raw_x, raw_y = parts[0].strip(), parts[1].strip()
    else:
        raise ValueError(f"nav_hit_test point must be [x, y], {{'x': x, 'y': y}} or 'x,y', got {point!r}")
    out: list[float] = []
    for raw in (raw_x, raw_y):
        if isinstance(raw, bool):
            raise ValueError(f"nav_hit_test point coordinate must be numeric: {point!r}")
        try: value = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"nav_hit_test point coordinate must be numeric: {point!r}") from None
        if not math.isfinite(value):
            raise ValueError(f"nav_hit_test point coordinate must be finite: {point!r}")
        out.append(value)
    return out[0], out[1]

def _canonical_claim(widget: QWidget, manager) -> dict[str, Any] | None:
    """Toolkit canonical claim snapshot, normalised to the frozen five keys."""
    try:
        from sli_ui_toolkit.ui.managers.navigation_trace import claim_snapshot
        raw = claim_snapshot(widget, manager)
    except Exception:
        return None
    if not isinstance(raw, dict):
        return None
    claim = {key: raw.get(key) for key in ("layer_id", "layer_kind", "region_id", "control_name")}
    claim["owned"] = bool(raw.get("owned"))
    return claim

def _hit_parent_chain(hit: QWidget, manager) -> list[dict[str, Any]]:
    chain: list[dict[str, Any]] = []
    try:
        parent = hit.parentWidget()
    except Exception:
        parent = None
    while parent is not None and len(chain) < 8:
        if not _safe(parent):
            break
        try:
            name = parent.objectName() or ""
        except Exception:
            name = ""
        chain.append({
            "widget": type(parent).__name__,
            "object_name": name,
            "owned_by_layer": owner_layer_of(manager, parent),
            "owned_by_section": owner_of(manager, parent),
        })
        try:
            parent = parent.parentWidget()
        except Exception:
            break
    return chain

def _hit_focus_predicates(widget: QWidget) -> tuple[str, bool, bool]:
    """Return ``(policy_name, keyboard_focusable, click_would_focus)``."""
    try:
        policy = widget.focusPolicy()
    except Exception:
        return "?", False, False
    name = getattr(policy, "name", None)
    policy_name = name if isinstance(name, str) and name else str(policy)
    try:
        if not (widget.isVisible() and not widget.isHidden() and widget.isEnabled()):
            return policy_name, False, False
    except Exception:
        return policy_name, False, False
    try:
        from sli_ui_toolkit.ui.managers import accepts_keyboard_focus
        keyboard_ok = bool(accepts_keyboard_focus(widget))
    except Exception:
        try:
            keyboard_ok = bool(policy & Qt.FocusPolicy.TabFocus)
        except Exception:
            keyboard_ok = False
    try:
        click_ok = bool(policy & Qt.FocusPolicy.ClickFocus)
    except Exception:
        click_ok = False
    return policy_name, keyboard_ok, click_ok

def nav_hit_test_payload(
    *, registry: Any, app: Any, window: Any, point: Any
) -> dict[str, Any]:
    """Canonical hit-test for a global logical point: no click is delivered."""
    x, y = parse_hit_point(point)
    ix, iy = int(round(x)), int(round(y))
    manager = nav_manager()
    elements = element_map(registry)
    hit: QWidget | None = None
    inst = app if isinstance(app, QApplication) else QApplication.instance()
    if inst is not None:
        try:
            candidate = QApplication.widgetAt(QPoint(ix, iy))
        except Exception:
            candidate = None
        if isinstance(candidate, QWidget) and _safe(candidate):
            hit = candidate
    if hit is None:
        return {"source": "live", "point": [ix, iy], "hit": None, "claim": None,
                "parent_chain": [], "focus_policy": "None", "focusable": False,
                "enabled": False, "visible": False, "would_focus": False,
                "why": "no widget at point"}
    try:
        visible = bool(hit.isVisible() and not hit.isHidden())
        enabled = bool(hit.isEnabled())
    except Exception:
        visible = enabled = False
    policy_name, keyboard_ok, click_ok = _hit_focus_predicates(hit)
    focusable = bool(visible and enabled and keyboard_ok)
    would_focus = bool(visible and enabled and click_ok)
    claim = _canonical_claim(hit, manager)
    if not visible or not enabled:
        why = "hidden or disabled"
    else:
        phrase = f"focusable {policy_name}" if focusable else f"not focusable: {policy_name}"
        if claim is not None and claim.get("owned"):
            why = f"owned by {claim.get('region_id')}/{claim.get('control_name')}; {phrase}"
        elif claim is not None:
            why = (f"canonical layer {claim.get('layer_kind')}:{claim.get('layer_id')} "
                   f"owner matches but no declared control; {phrase}")
        else:
            why = f"not declared in any canonical layer; {phrase}"
    return {
        "source": "live", "point": [ix, iy], "hit": widget_row(hit, elements, manager),
        "claim": claim, "parent_chain": _hit_parent_chain(hit, manager),
        "focus_policy": policy_name, "focusable": focusable, "enabled": enabled,
        "visible": visible, "would_focus": would_focus, "why": why,
    }


__all__ = [
    "MAX_OVERLAY_CHILDREN",
    "MAX_TRACES_REQUEST",
    "element_map",
    "focus_widget",
    "nav_hit_test_payload",
    "nav_manager",
    "nav_state_payload",
    "owner_layer_of",
    "owner_of",
    "parse_hit_point",
    "widget_row",
]
