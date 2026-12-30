"""Devtool: dump/validate the canonical navigation graph.

Usage:
    python src/devtools/nav_graph.py --dump
    python src/devtools/nav_graph.py --dump --json
    python src/devtools/nav_graph.py --check
    python src/devtools/nav_graph.py --write-snapshot docs/dev/nav_graph_snapshot.json
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class CanonicalNavNode:
    owner: str
    kind: str
    layer_id: str
    visible: bool
    regions: tuple[str, ...]
    controls: int
    edges: tuple[str, ...]


@dataclass(frozen=True)
class CanonicalNavGraph:
    nodes: tuple[CanonicalNavNode, ...]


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


def snapshot() -> CanonicalNavGraph:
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
            )
        )
    return CanonicalNavGraph(nodes=tuple(nodes))


def validate(graph: CanonicalNavGraph | None = None) -> list[str]:
    if graph is None:
        graph = snapshot()
    violations: list[str] = []
    for node in graph.nodes:
        if node.kind not in ("base", "popup", "flyout", "menu", "combo", "modal"):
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
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Canonical navigation graph dump/validate")
    ap.add_argument("--dump", action="store_true", help="Human dump")
    ap.add_argument("--json", action="store_true", help="JSON dump (with --dump)")
    ap.add_argument("--check", action="store_true", help="Validate and exit non-zero on violations")
    ap.add_argument("--write-snapshot", type=Path, default=None, help="Write snapshot JSON")
    args = ap.parse_args()

    if args.check:
        graph = snapshot()
        code, message = evaluate_check(graph, validate)
        print(message, file=sys.stderr if code else sys.stdout)
        return code

    if args.write_snapshot:
        graph = snapshot()
        data = {
            "_generated_by": "src/devtools/nav_graph.py --write-snapshot",
            "nodes": [_node_dict(n) for n in graph.nodes],
        }
        args.write_snapshot.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {args.write_snapshot} ({len(data['nodes'])} nodes)")
        return 0

    graph = snapshot()
    reason = _focus_reason()
    if args.json:
        data = {
            "focus_reason": reason.name,
            "nodes": [_node_dict(n) for n in graph.nodes],
        }
        json.dump(data, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0

    print(
        f"Focus reason (current input): {reason.name} "
        f"({'keyboard' if reason.name != 'MouseFocusReason' else 'mouse'})"
    )
    if not graph.nodes:
        print("(no layers declared — run inside app or with QApplication)")
        return 0
    print(f"Graph nodes ({len(graph.nodes)}):")
    for i, n in enumerate(graph.nodes):
        vis = "visible" if n.visible else "hidden"
        regions = ",".join(n.regions) if n.regions else "-"
        print(
            f"  {i}: {n.owner:24} {n.kind:8} {vis:7} "
            f"regions={regions} controls={n.controls}"
        )
    violations = validate(graph)
    if violations:
        print(f"\nViolations ({len(violations)}):")
        for v in violations:
            print(f"  - {v}")
    else:
        print("\nNo violations")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
