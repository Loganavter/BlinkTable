"""Compatibility re-export shim: the render scaling policy lives in the engine.

``engine.cache.render_metrics`` is the single owner. Existing imports from
this UI path resolve to the exact same objects.
"""

from __future__ import annotations

from engine.cache.render_metrics import (
    RELATIVE_REFERENCE_SHORT_EDGE_PX,
    RenderMetrics,
    content_display_scale,
    relative_short_edge_scale,
    resolve_content_stroke_px,
    resolve_font_px,
    resolve_relative_px,
    resolve_view_px,
)

__all__ = [
    "RELATIVE_REFERENCE_SHORT_EDGE_PX",
    "RenderMetrics",
    "content_display_scale",
    "relative_short_edge_scale",
    "resolve_content_stroke_px",
    "resolve_font_px",
    "resolve_relative_px",
    "resolve_view_px",
]
