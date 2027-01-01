"""Devtool: dump/validate the canonical navigation graph.

Usage:
    python src/devtools/nav_graph.py --dump
    python src/devtools/nav_graph.py --dump --json
    python src/devtools/nav_graph.py --dump --traces 5
    python src/devtools/nav_graph.py --check
    python src/devtools/nav_graph.py --write-snapshot docs/dev/nav_graph_snapshot.json
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]

_LAYER_KINDS = ("base", "popup", "flyout", "menu", "combo", "modal")


@dataclass(frozen=True)
class CanonicalNavNode:
    owner: str
    kind: str
    layer_id: str
    visible: bool
    regions: tuple[str, ...]
    controls: int
    edges: tuple[str, ...]
    region_details: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class CanonicalNavGraph:
    nodes: tuple[CanonicalNavNode, ...]
    focus: dict[str, Any] | None = None
    modality: dict[str, Any] = field(default_factory=dict)
    trace_count: int = 0
    traces: tuple[dict[str, Any], ...] = ()


def _manager():
    try:
        from sli_ui_toolkit.managers import NavigationManager

        return NavigationManager.get_instance()
    except Exception:
        return None


def _focus_reason():
    from PySide6.QtCore import Qt

    mgr = _manager()
    if mgr is not None:
        try:
            return mgr.current_focus_reason()
        except Exception:
            pass
    return Qt.FocusReason.OtherFocusReason


def _alive(widget: Any) -> bool:
    try:
        import shiboken6

        return bool(shiboken6.isValid(widget))
    except Exception:
        return True


def _focus_policy_name(widget: Any) -> str:
    try:
        policy = widget.focusPolicy()
        name = getattr(policy, "name", None)
        return name if isinstance(name, str) and name else str(policy)
    except Exception:
        return "?"


def _control_dict(control: Any) -> dict[str, Any] | None:
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QWidget

    widget = getattr(control, "widget", control)
    if not isinstance(widget, QWidget):
        return None
    alive = _alive(widget)
    object_name = ""
    visible = False
    enabled = False
    focus_policy = "?"
    window_rect: list[int] | None = None
    if alive:
        try:
            object_name = str(widget.objectName() or "")
        except Exception:
            object_name = ""
        try:
            visible = bool(widget.isVisible())
            enabled = bool(widget.isEnabled())
        except Exception:
            visible = enabled = False
        focus_policy = _focus_policy_name(widget)
        try:
            window = widget.window()
            if isinstance(window, QWidget) and _alive(window):
                local = widget.mapTo(window, QPoint(0, 0))
                window_rect = [
                    int(local.x()),
                    int(local.y()),
                    int(widget.width()),
                    int(widget.height()),
                ]
        except Exception:
            window_rect = None
    capabilities = sorted(
        str(getattr(cap, "value", cap))
        for cap in (getattr(control, "capabilities", ()) or ())
    )
    return {
        "widget": type(widget).__name__,
        "object_name": object_name,
        "name": getattr(control, "name", None),
        "capabilities": capabilities,
        "visible": visible,
        "enabled": enabled,
        "focus_policy": focus_policy,
        "window_rect": window_rect,
    }


def _region_dict(region: Any, rows: list[list[dict[str, Any]]]) -> dict[str, Any]:
    return {
        "id": getattr(region, "id", None),
        "layout": str(getattr(region, "layout", "rows")),
        "scope": str(getattr(region, "scope", "visible")),
        "edges": dict(getattr(region, "edges", {}) or {}),
        "rows": rows,
    }


def _region_details(node: Any) -> list[dict[str, Any]]:
    details: list[dict[str, Any]] = []
    resolved_list = None
    try:
        from sli_ui_toolkit.ui.managers.navigation_model import _resolve_node_regions

        resolved_list = _resolve_node_regions(node, include_occluded=True)
    except Exception:
        resolved_list = None
    if resolved_list is not None:
        for resolved in resolved_list:
            region = resolved.region
            rows: list[list[dict[str, Any]]] = []
            for row in resolved.rows:
                entries: list[dict[str, Any]] = []
                for control in row:
                    entry = _control_dict(control)
                    if entry is not None:
                        entries.append(entry)
                rows.append(entries)
            details.append(_region_dict(region, rows))
        return details
    for region in getattr(node, "regions", ()) or ():
        source = getattr(region, "rows", ())
        if callable(source):
            try:
                raw = source() or ()
            except Exception:
                raw = ()
        else:
            raw = source or ()
        rows = []
        for item in raw:
            if item is None:
                continue
            members = list(item) if isinstance(item, (list, tuple)) else [item]
            entries = []
            for member in members:
                entry = _control_dict(member)
                if entry is not None:
                    entries.append(entry)
            rows.append(entries)
        details.append(_region_dict(region, rows))
    return details


def _modality(manager: Any) -> dict[str, Any]:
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


def _focus_payload(manager: Any) -> dict[str, Any] | None:
    try:
        from PySide6.QtWidgets import QApplication
        from sli_ui_toolkit.ui.managers.navigation_trace import focus_snapshot

        return focus_snapshot(QApplication.focusWidget(), manager)
    except Exception:
        return None


def _trace_count(manager: Any) -> int:
    if manager is None:
        return 0
    try:
        return len(manager.navigation_traces(limit=1000))
    except Exception:
        return 0


def _recent_traces(manager: Any, count: int) -> tuple[dict[str, Any], ...]:
    if manager is None or count <= 0:
        return ()
    try:
        return tuple(
            trace
            for trace in manager.navigation_traces(limit=count)
            if isinstance(trace, dict)
        )
    except Exception:
        return ()


def snapshot(*, traces: int = 0) -> CanonicalNavGraph:
    mgr = _manager()
    if mgr is None:
        return CanonicalNavGraph(nodes=())
    from core.nav_surfaces import iter_node_controls

    nodes: list[CanonicalNavNode] = []
    try:
        layers = list(mgr.layers)
    except Exception:
        layers = []
    for layer in layers:
        owner = getattr(layer, "owner", None)
        try:
            visible = bool(owner.isVisible()) if owner is not None else False
        except Exception:
            visible = False
        regions = []
        edges: list[str] = []
        for region in getattr(layer, "regions", ()) or ():
            rid = getattr(region, "id", None)
            if rid:
                regions.append(str(rid))
            for key, value in (getattr(region, "edges", {}) or {}).items():
                edges.append(f"{rid or '?'}.{key}={value}")
        controls = len(iter_node_controls(layer))
        nodes.append(
            CanonicalNavNode(
                owner=type(owner).__name__ if owner is not None else "None",
                kind=str(getattr(layer, "kind", "base")),
                layer_id=str(getattr(layer, "layer_id", "")),
                visible=visible,
                regions=tuple(regions),
                controls=controls,
                edges=tuple(edges),
                region_details=tuple(_region_details(layer)),
            )
        )
    requested = max(0, int(traces or 0))
    return CanonicalNavGraph(
        nodes=tuple(nodes),
        focus=_focus_payload(mgr),
        modality=_modality(mgr),
        trace_count=_trace_count(mgr),
        traces=_recent_traces(mgr, requested),
    )


def validate(graph: CanonicalNavGraph | None = None) -> list[str]:
    if graph is None:
        graph = snapshot()
    violations: list[str] = []
    for node in graph.nodes:
        if node.kind not in _LAYER_KINDS:
            violations.append(f"unknown layer kind {node.kind!r} on {node.layer_id}")
        if not node.regions and node.kind == "base":
            violations.append(f"base layer {node.layer_id} declares no regions")
    return violations


def evaluate_check(graph, validate_fn) -> tuple[int, str]:
    """Non-vacuous check verdict for a navigation graph snapshot."""
    nodes = getattr(graph, "nodes", None) or []
    if not nodes:
        return (
            2,
            "nav_graph EMPTY — no layers declared; refusing vacuous OK "
            "(run inside the app with UI open)",
        )
    violations = validate_fn(graph)
    if not violations:
        return 0, "nav_graph OK — no violations"
    lines = [f"nav_graph violations ({len(violations)}):"]
    lines.extend(f"  - {v}" for v in violations)
    return 1, "\n".join(lines)


def _node_dict(node: CanonicalNavNode) -> dict:
    return {
        "owner": node.owner,
        "kind": node.kind,
        "layer_id": node.layer_id,
        "visible": node.visible,
        "regions": list(node.regions),
        "controls": node.controls,
        "edges": list(node.edges),
        "region_details": [
            {
                "id": region.get("id"),
                "layout": region.get("layout"),
                "scope": region.get("scope"),
                "edges": dict(region.get("edges") or {}),
                "rows": region.get("rows") or [],
            }
            for region in node.region_details
        ],
    }


def _snapshot_dict(graph: CanonicalNavGraph, reason) -> dict[str, Any]:
    return {
        "focus_reason": reason.name,
        "modality": dict(graph.modality),
        "focus": graph.focus,
        "trace_count": graph.trace_count,
        "traces": [dict(trace) for trace in graph.traces],
        "nodes": [_node_dict(n) for n in graph.nodes],
    }


def _print_human(graph: CanonicalNavGraph, reason) -> None:
    print(
        f"Focus reason (current input): {reason.name} "
        f"({'keyboard' if reason.name != 'MouseFocusReason' else 'mouse'})"
    )
    modality = graph.modality or {}
    print(
        f"Modality: last_input_was_keyboard={modality.get('last_input_was_keyboard')} "
        f"focus_reason={modality.get('focus_reason')}"
    )
    focus = graph.focus
    if isinstance(focus, dict):
        widget = focus.get("widget") or {}
        claim = focus.get("claim")
        claim_text = (
            f"{claim.get('layer_id')}/{claim.get('region_id')}/{claim.get('control_name')}"
            if isinstance(claim, dict)
            else "unowned"
        )
        print(
            f"Focus row: {widget.get('type')}({widget.get('label') or widget.get('object_name') or ''}) "
            f"claim={claim_text} focus_policy={focus.get('focus_policy')}"
        )
    else:
        print("Focus row: none")
    print(f"Buffered traces: {graph.trace_count}")
    if not graph.nodes:
        print("(no layers declared — run inside app or with QApplication)")
        return
    print(f"Graph nodes ({len(graph.nodes)}):")
    for i, n in enumerate(graph.nodes):
        vis = "visible" if n.visible else "hidden"
        regions = ",".join(n.regions) if n.regions else "-"
        print(
            f"  {i}: {n.owner:24} {n.kind:8} {vis:7} "
            f"regions={regions} controls={n.controls}"
        )
        for region in n.region_details:
            edges = region.get("edges") or {}
            edge_text = ", ".join(f"{k}={v}" for k, v in edges.items()) or "-"
            rows = region.get("rows") or []
            print(
                f"    region {region.get('id') or '-'} layout={region.get('layout')} "
                f"scope={region.get('scope')} edges=[{edge_text}] rows={len(rows)}"
            )
            for row_index, row in enumerate(rows):
                for control in row:
                    caps = ",".join(control.get("capabilities") or []) or "-"
                    print(
                        f"      row {row_index}: {control.get('widget')}"
                        f"({control.get('object_name')}) name={control.get('name')} "
                        f"caps={caps} visible={control.get('visible')} "
                        f"enabled={control.get('enabled')} "
                        f"focus={control.get('focus_policy')} "
                        f"rect={control.get('window_rect')}"
                    )
    if graph.traces:
        print(f"Recent traces ({len(graph.traces)}):")
        for trace in graph.traces:
            try:
                from sli_ui_toolkit.ui.managers.navigation_trace import format_trace

                line = format_trace(trace)
            except Exception:
                line = json.dumps(trace, ensure_ascii=False)
            print(f"  {line}")
    violations = validate(graph)
    if violations:
        print(f"\nViolations ({len(violations)}):")
        for v in violations:
            print(f"  - {v}")
    else:
        print("\nNo violations")


def main() -> int:
    ap = argparse.ArgumentParser(description="Canonical navigation graph dump/validate")
    ap.add_argument("--dump", action="store_true", help="Human dump")
    ap.add_argument("--json", action="store_true", help="JSON dump (with --dump)")
    ap.add_argument(
        "--traces",
        type=int,
        default=0,
        help="Include the newest N canonical traces in the dump (default 0)",
    )
    ap.add_argument("--check", action="store_true", help="Validate and exit non-zero on violations")
    ap.add_argument("--write-snapshot", type=Path, default=None, help="Write snapshot JSON")
    args = ap.parse_args()

    if args.check:
        graph = snapshot()
        code, message = evaluate_check(graph, validate)
        print(message, file=sys.stderr if code else sys.stdout)
        return code

    if args.write_snapshot:
        graph = snapshot(traces=args.traces)
        reason = _focus_reason()
        data = {
            "_generated_by": "src/devtools/nav_graph.py --write-snapshot",
            **_snapshot_dict(graph, reason),
        }
        args.write_snapshot.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {args.write_snapshot} ({len(data['nodes'])} nodes)")
        return 0

    graph = snapshot(traces=args.traces)
    reason = _focus_reason()
    if args.json:
        json.dump(_snapshot_dict(graph, reason), sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0

    _print_human(graph, reason)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
