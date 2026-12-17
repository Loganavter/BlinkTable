"""Engine owns the pure overlay/content scaling policy (single owner).

Doctrine:
* ``engine.cache.render_metrics`` is the one owner of ``RenderMetrics``, the
  short-edge ``du`` math, and the content-space stroke scaling helpers. It is
  pure math (stdlib/typing only) and names no UI, tab, plugin or Qt module.
* ``ui.canvas_infra.rhi.render_metrics`` is a compatibility re-export shim
  only -- same objects (``is`` identity), no duplicate class/function/constant.
* Tab call sites import the engine helpers; the tab-local content-display
  formula (divider ``_content_display_scale`` / filename fit-scale copy) is
  gone.
"""

from __future__ import annotations

import ast
import importlib
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENGINE_METRICS = ROOT / "src" / "engine" / "cache" / "render_metrics.py"
UI_METRICS = ROOT / "src" / "ui" / "canvas_infra" / "rhi" / "render_metrics.py"

_ENGINE_ALLOWED_IMPORT_ROOTS = frozenset(
    {"__future__", "dataclasses", "typing", "math"}
)
_EXPORTED_NAMES = (
    "RenderMetrics",
    "RELATIVE_REFERENCE_SHORT_EDGE_PX",
    "relative_short_edge_scale",
    "resolve_relative_px",
    "resolve_view_px",
    "resolve_font_px",
    "content_display_scale",
    "resolve_content_stroke_px",
)


def _read(path: Path) -> str:
    assert path.is_file(), f"{path.relative_to(ROOT).as_posix()} is missing"
    return path.read_text(encoding="utf-8")


def _tree(path: Path) -> ast.Module:
    return ast.parse(_read(path))


def _approx(actual: float, expected: float) -> None:
    assert math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-12), (
        f"{actual!r} != {expected!r}"
    )


def _imported_names_from(tree: ast.Module, module: str) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == module:
            for alias in node.names:
                names.add(alias.asname or alias.name)
    return names


def test_engine_render_metrics_is_pure_math_module():
    tree = _tree(ENGINE_METRICS)
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            if top not in _ENGINE_ALLOWED_IMPORT_ROOTS:
                offenders.append(f"imports {node.module!r} at line {node.lineno}")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top not in _ENGINE_ALLOWED_IMPORT_ROOTS:
                    offenders.append(
                        f"imports {alias.name!r} at line {node.lineno}"
                    )
    assert not offenders, (
        "engine.cache.render_metrics must stay pure stdlib/typing math:\n  - "
        + "\n  - ".join(offenders)
    )
    text = _read(ENGINE_METRICS)
    for forbidden in ("PySide6", "PyQt", "tabs.", "plugins.", "ui."):
        assert forbidden not in text, (
            f"engine.cache.render_metrics names {forbidden!r} -- pure engine math only"
        )


def test_ui_render_metrics_shim_reexports_without_duplicates():
    shim_tree = _tree(UI_METRICS)
    offenders: list[str] = []
    for node in ast.walk(shim_tree):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            offenders.append(
                f"defines {node.name} at line {node.lineno} -- shim re-exports only"
            )
    for node in shim_tree.body:
        if isinstance(node, ast.Assign):
            targets = ", ".join(ast.unparse(t) for t in node.targets)
            if targets != "__all__":
                offenders.append(
                    f"assigns {targets!r} at line {node.lineno} -- no duplicate constants"
                )
        elif isinstance(node, ast.AnnAssign):
            target = ast.unparse(node.target)
            if target != "__all__":
                offenders.append(
                    f"assigns {target!r} at line {node.lineno} -- no duplicate constants"
                )
    assert not offenders, (
        "ui.canvas_infra.rhi.render_metrics must be a thin re-export shim:\n  - "
        + "\n  - ".join(offenders)
    )

    engine = importlib.import_module("engine.cache.render_metrics")
    shim = importlib.import_module("ui.canvas_infra.rhi.render_metrics")
    for name in _EXPORTED_NAMES:
        assert hasattr(engine, name), f"engine.cache.render_metrics lacks {name}"
        assert getattr(shim, name) is getattr(engine, name), (
            f"ui shim {name} is not the engine object (duplicate definition?)"
        )
    assert engine.RELATIVE_REFERENCE_SHORT_EDGE_PX == 1000.0


def test_short_edge_du_formula_is_engine_owned():
    engine = importlib.import_module("engine.cache.render_metrics")
    metrics = engine.RenderMetrics(
        canvas_to_view=0.5,
        view_to_screen=1.0,
        output_scale=2.0,
        content_width=2000.0,
        content_height=1500.0,
        mode="interactive",
    )
    short_edge = min(2000.0, 1500.0)
    expected_scale = short_edge / 1000.0 * 2.0
    _approx(engine.relative_short_edge_scale(short_edge, output_scale=2.0), expected_scale)
    _approx(engine.resolve_view_px(10.0, metrics), 10.0 * expected_scale)
    _approx(
        engine.resolve_relative_px(10.0, short_edge_px=short_edge, output_scale=2.0),
        10.0 * expected_scale,
    )
    assert engine.resolve_font_px(1.0, metrics) == max(
        1, int(round(1.0 * expected_scale))
    )
    assert engine.resolve_font_px(10.0, metrics) == 30
    # Short edge flips with the smaller content dimension.
    wide = engine.RenderMetrics(
        canvas_to_view=1.0,
        view_to_screen=1.0,
        output_scale=1.0,
        content_width=1500.0,
        content_height=2000.0,
        mode="export",
    )
    _approx(engine.resolve_view_px(10.0, wide), 15.0)


def test_content_display_scale_and_stroke_formulas():
    engine = importlib.import_module("engine.cache.render_metrics")
    fit = 0.80625
    _approx(engine.content_display_scale(1.0), 1.0)
    _approx(engine.content_display_scale(fit, 0.1), 0.080625)
    _approx(engine.content_display_scale(fit, 1.0), fit)
    _approx(engine.content_display_scale(fit, 2.0), fit * 2.0)
    _approx(
        engine.resolve_content_stroke_px(3.0, canvas_to_view=fit, zoom_level=0.1),
        3.0 * fit * 0.1,
    )
    _approx(
        engine.resolve_content_stroke_px(3.0, canvas_to_view=fit, zoom_level=1.0),
        3.0 * fit,
    )
    _approx(
        engine.resolve_content_stroke_px(3.0, canvas_to_view=fit, zoom_level=2.0),
        3.0 * fit * 2.0,
    )
    for bad in (0.0, -1.0, float("nan"), float("inf"), float("-inf"), None, "bad"):
        assert engine.content_display_scale(bad, 1.0) == 1.0, f"fit fallback: {bad!r}"
        assert engine.content_display_scale(1.0, bad) == 1.0, f"zoom fallback: {bad!r}"
    _approx(engine.content_display_scale(0.0, 2.0), 2.0)
    _approx(engine.content_display_scale(2.0, -3.0), 2.0)
    assert engine.resolve_content_stroke_px(
        -4.0, canvas_to_view=0.5, zoom_level=2.0
    ) == 0.0


def test_tab_call_sites_route_through_engine_scaling_helpers():
    expected_imports = {
        "src/tabs/image_compare/canvas/features/divider/overlay_model.py": {
            "resolve_content_stroke_px"
        },
        "src/tabs/image_compare/canvas/features/filename_overlay/passes.py": {
            "resolve_content_stroke_px"
        },
        "src/tabs/image_compare/canvas/render_arch.py": {
            "resolve_font_px",
            "resolve_view_px",
        },
        "src/tabs/image_compare/canvas/render_context.py": {"RenderMetrics"},
        "src/tabs/image_compare/canvas/features/magnifier/geometry/layout_plan.py": set(),
        "src/tabs/multi_compare/scene/passes/labels.py": {"resolve_relative_px"},
        "src/tabs/multi_compare/scene/projection.py": {"content_display_scale"},
    }
    offenders: list[str] = []
    for rel_path, names in expected_imports.items():
        tree = _tree(ROOT / rel_path)
        imported = _imported_names_from(tree, "engine.cache.render_metrics")
        missing = names - imported
        if missing:
            offenders.append(
                f"{rel_path} does not import {sorted(missing)} from "
                "engine.cache.render_metrics"
            )
    assert not offenders, "\n  - " + "\n  - ".join(offenders)

    overlay_model = _read(
        ROOT / "src/tabs/image_compare/canvas/features/divider/overlay_model.py"
    )
    assert "_content_display_scale" not in overlay_model, (
        "divider overlay_model still carries its local _content_display_scale copy"
    )
    assert "fit_scale * zoom" not in overlay_model, (
        "divider overlay_model still multiplies fit*zoom locally"
    )
    filename_passes = _read(
        ROOT / "src/tabs/image_compare/canvas/features/filename_overlay/passes.py"
    )
    assert "divider_fit_scale" not in filename_passes, (
        "filename overlay still carries its local fit-scale formula"
    )
    layout_plan = _read(
        ROOT
        / "src/tabs/image_compare/canvas/features/magnifier/geometry/layout_plan.py"
    )
    assert "resolve_relative_px" not in layout_plan, (
        "magnifier divider/border must stay in content/source px, not a "
        "short-edge du override (the downsteam fit * zoom is applied once)"
    )
