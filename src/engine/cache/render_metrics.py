"""Pure render scaling policy: view metrics, short-edge du, content strokes.

Single owner for the pure math every canvas renderer shares: ``RenderMetrics``
carries the frame's space conversions, ``resolve_*`` convert design units
(``du`` against a 1000px reference short edge) into view px, and
``content_display_scale`` / ``resolve_content_stroke_px`` scale content-space
strokes (canvas/source px) into the current widget-px space.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

RELATIVE_REFERENCE_SHORT_EDGE_PX = 1000.0


@dataclass(frozen=True, slots=True)
class RenderMetrics:
    canvas_to_view: float
    view_to_screen: float
    output_scale: float
    content_width: float
    content_height: float
    mode: Literal["interactive", "preview", "export"]


def relative_short_edge_scale(
    short_edge_px: float,
    *,
    output_scale: float = 1.0,
) -> float:
    short_edge = max(0.0, float(short_edge_px))
    if short_edge <= 0.0:
        return max(0.0, float(output_scale))
    return (short_edge / RELATIVE_REFERENCE_SHORT_EDGE_PX) * max(
        0.0, float(output_scale)
    )


def resolve_relative_px(
    value: float,
    *,
    short_edge_px: float,
    output_scale: float = 1.0,
) -> float:
    return max(0.0, float(value)) * relative_short_edge_scale(
        short_edge_px,
        output_scale=output_scale,
    )


def resolve_view_px(value: float, metrics: RenderMetrics) -> float:
    short_edge = min(
        max(0.0, float(metrics.content_width)),
        max(0.0, float(metrics.content_height)),
    )
    return resolve_relative_px(
        value,
        short_edge_px=short_edge,
        output_scale=metrics.output_scale,
    )


def resolve_font_px(base_px: float, metrics: RenderMetrics) -> int:
    return max(1, int(round(resolve_view_px(base_px, metrics))))


def _positive_finite_factor(value: float) -> float:
    try:
        factor = float(value)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(factor) or not (factor > 0.0):
        return 1.0
    return factor


def content_display_scale(
    canvas_to_view: float,
    zoom_level: float = 1.0,
) -> float:
    """Canvas-px -> current widget-px factor for content-space strokes.

    Positive fit scale times positive camera zoom; a missing, invalid,
    non-finite or non-positive factor falls back to 1.0 independently.
    """
    return _positive_finite_factor(canvas_to_view) * _positive_finite_factor(
        zoom_level
    )


def resolve_content_stroke_px(
    value: float,
    *,
    canvas_to_view: float,
    zoom_level: float = 1.0,
) -> float:
    """Content-space stroke width (canvas px) in current widget px."""
    return max(0.0, float(value)) * content_display_scale(
        canvas_to_view, zoom_level
    )
