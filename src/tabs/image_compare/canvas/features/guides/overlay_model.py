"""Immediate-overlay pilot: stateless guide-span resolver (Engine Phase 3).

Pure decision + geometry layer for ``GuidesPass``. Every public function
takes the frame context first and returns frozen plain data — no QRhi
objects, no uniform buffers, no pipelines, no module-level mutable
state, no ``store`` import, no export-mode branch. ``GuidesPass``
(``passes.py``) keeps the retained GPU shell its ``CanvasRenderPass``
contract requires (``initialize``-owned ``FullscreenUniformPassResources``,
``prepare`` → ``resource_updates`` staging, ``record`` draw) and
delegates all span decisions here, so live and snapshot rendering share
one source of truth.

Retained on purpose (see ``test_overlay_stateless.py``): pipeline /
buffer ownership stays in the pass — creating them per frame would
recompile shaders every frame, and
``tests/contracts/test_pass_reads_only_ctx.py`` pins ``record()`` as
"ctx plus its own retained GPU resources".
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QColor

from engine.cache.screen_projection import project_px_to_screen

__all__ = ["GuideSpan", "resolve_guide_spans"]


@dataclass(frozen=True, slots=True)
class GuideSpan:
    """One laser guide line, fully resolved to canvas-px (plain data)."""

    start_x: float
    start_y: float
    end_x: float
    end_y: float
    start_radius: float
    end_radius: float
    line_width: float
    red: float
    green: float
    blue: float
    alpha: float


def _point_xy(point) -> tuple[float, float]:
    """Read (x, y) from a domain ``Point`` (float attrs) or Qt ``QPointF`` (methods)."""
    x = point.x
    y = point.y
    if callable(x):
        x = x()
    if callable(y):
        y = y()
    return float(x), float(y)


def _guide_set_thickness(guide_set, fallback: int) -> int:
    """Thickness slot of one guide set (legacy 5-tuples use ``fallback``).

    The set is ``(capture_center, capture_radius, target_centers,
    target_radii, color, thickness)``; both producers (live
    ``apply_guides_object`` and export ``apply_magnifier_plan_overlay``)
    append the slot, and a 5-tuple from an older caller still resolves to the
    widget-level value instead of silently painting the theme floor.
    """
    if len(guide_set) > 5:
        return int(guide_set[5])
    return int(fallback)


def resolve_guide_spans(ctx, widget) -> tuple[GuideSpan, ...]:
    """Resolve canvas-px guide spans for this frame from the context (pure).

    Reads ``widget.runtime_state._guide_sets``, ``ctx`` zoom / pan /
    canvas geometry / style only. Projection inputs come from ``ctx``
    (canvas dims, zoom, pan, tile offsets) via the shared engine
    projector -- the widget handle only sources the guide sets.
    Calling twice with an unchanged frame yields an equal tuple;
    nothing is cached, stored, or mutated.

    Painted width is ``max(annotation_line_stroke_px, thickness)`` px, the
    unit the shader's ``lineWidthPx`` is packed in: the pass projects the span
    *coordinates* to screen px and passes the width through unchanged, so both
    operands live in that same space. The thickness slot IS the width -- the
    convention the magnifier/table/grid dividers already use, where the
    toolbar value becomes the bar width with no theme multiplier
    (``plan_builder.py``: ``divider_thickness_px`` straight into the layout).
    ``annotation_line_stroke_px`` (``resolve_view_px(tokens.guides_stroke_du)``)
    is only the hairline FLOOR, so ``thickness=1`` reproduces the pre-thickness
    look exactly and 1..10 stays a line, not a band: multiplying the theme
    stroke by the control value painted ``10 x stroke`` (a fat red band on
    large canvases -- owner report 2026-10-26).
    """
    guide_sets = tuple(getattr(widget.runtime_state, "_guide_sets", ()) or ())
    if not guide_sets:
        return ()
    style_px = float(ctx.resolved_style.annotation_line_stroke_px)
    widget_thickness = int(
        getattr(widget.runtime_state, "_guides_thickness", 1) or 1
    )
    zoom = float(ctx.zoom_level)
    pan_x = float(getattr(ctx, "pan_offset_x", 0.0))
    pan_y = float(getattr(ctx, "pan_offset_y", 0.0))
    canvas_w = float(ctx.canvas_width)
    canvas_h = float(ctx.canvas_height)
    offset_x = float(ctx.canvas_offset_x)
    offset_y = float(ctx.canvas_offset_y)
    spans: list[GuideSpan] = []
    for guide_set in guide_sets:
        (
            capture_center,
            capture_radius,
            target_centers,
            target_radii,
            color,
        ) = tuple(guide_set[:5])
        # The slot is a WIDTH in canvas px (same unit family as the divider's
        # ``divider_thickness_px``), not a multiplier on the theme stroke. The
        # theme stroke is the hairline floor, so thickness 1 is byte-identical
        # to the pre-#696 look and 10 is a 10 px line, never 10 x stroke.
        # Floored at 1 px as before, so a stale 0 cannot paint a zero-width
        # line (thickness 0 disables guides upstream via ``enabled``).
        line_width = max(
            1.0, style_px, float(_guide_set_thickness(guide_set, widget_thickness))
        )
        if capture_center is None:
            continue
        capture_x, capture_y = _point_xy(capture_center)
        end_x, end_y = project_px_to_screen(
            capture_x,
            capture_y,
            canvas_w,
            canvas_h,
            zoom,
            pan_x,
            pan_y,
            canvas_offset_x=offset_x,
            canvas_offset_y=offset_y,
        )
        end_radius = max(0.0, float(capture_radius or 0.0) * zoom)
        draw_color = QColor(color)
        targets = tuple(target_centers or ())
        radii = tuple(target_radii or ())
        for index, target_center in enumerate(targets):
            if target_center is None:
                continue
            target_radius = (
                radii[index]
                if index < len(radii)
                else (radii[-1] if radii else 0.0)
            )
            target_x, target_y = _point_xy(target_center)
            start_x, start_y = project_px_to_screen(
                target_x,
                target_y,
                canvas_w,
                canvas_h,
                zoom,
                pan_x,
                pan_y,
                canvas_offset_x=offset_x,
                canvas_offset_y=offset_y,
            )
            spans.append(
                GuideSpan(
                    start_x=float(start_x),
                    start_y=float(start_y),
                    end_x=float(end_x),
                    end_y=float(end_y),
                    start_radius=max(0.0, float(target_radius or 0.0) * zoom),
                    end_radius=end_radius,
                    line_width=line_width,
                    red=draw_color.redF(),
                    green=draw_color.greenF(),
                    blue=draw_color.blueF(),
                    alpha=draw_color.alphaF(),
                )
            )
    return tuple(spans)
