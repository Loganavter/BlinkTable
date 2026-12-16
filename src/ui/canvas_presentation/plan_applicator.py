from __future__ import annotations

import logging

from .composition import CompositionPlan, resolve_composition
from .plan import CanvasRenderPlan
from core.log_names import APP_LOGGER_NAME

logger = logging.getLogger(APP_LOGGER_NAME)

#: Service ids already reported as unprovided this session (log once, not per frame).
_logged_missing_services: set[str] = set()


def _call_tab_canvas_service(service_id: str, *args, **kwargs):
    from engine.cache.tab_canvas_services import call_canvas_service

    # Hot path (per-frame) — neutral shared-layer lookup over the process-wide
    # tab registry; shared canvas layers never import tabs.* directly.
    result = call_canvas_service(service_id, *args, **kwargs)
    if result is None and service_id not in _logged_missing_services:
        # Expected for tabs without a canvas. Recorded once per service id (not
        # per frame) so the degradation is a visible fact instead of silence;
        # callers already degrade gracefully.
        _logged_missing_services.add(service_id)
        logger.debug(
            "[canvas-plan] no tab provides the %r service — that plan step is "
            "skipped (logged once per session)",
            service_id,
        )
    return result


def apply_plan_runtime_overlays(canvas, plan: CanvasRenderPlan) -> None:
    """Compatibility wrapper; the active tab owns plan/runtime overlay behavior."""
    return _call_tab_canvas_service("canvas_plan_runtime_overlays", canvas, plan)


def _sync_geometry_state(canvas, store) -> None:
    """Compatibility wrapper; the active tab owns geometry-state synchronization."""
    return _call_tab_canvas_service("canvas_sync_geometry_state", canvas, store)


def apply_canvas_render_plan(
    canvas,
    plan: CanvasRenderPlan,
    *,
    store=None,
    clip_overlays_to_image_bounds: bool = False,
) -> None:
    """
    Unified canvas configurator.

    Composition plans are resolved in the shared presentation layer. Legacy
    image-compare render-plan application belongs to the image_compare tab and
    is reached through a tab service boundary.
    """
    if plan.composition_root is not None:
        _apply_composition_plan(canvas, plan)
        return
    _call_tab_canvas_service(
        "canvas_legacy_render_plan",
        canvas,
        plan,
        store=store,
        clip_overlays_to_image_bounds=clip_overlays_to_image_bounds,
    )


def apply_render_plan_to_canvas(canvas, plan: CanvasRenderPlan) -> None:
    """Snapshot / export / preview path: thin wrapper around apply_canvas_render_plan."""
    apply_canvas_render_plan(canvas, plan)


def _apply_composition_plan(canvas, plan: CanvasRenderPlan) -> None:
    """Resolve the composition tree and stash it on the canvas.

    Composition-aware backends read ``canvas._active_composition`` and dispatch
    their own draw calls.
    """
    composition = plan.composition_plan
    if composition is None:
        root = plan.composition_root
        assert root is not None
        composition = CompositionPlan(
            root=root,
            canvas_w=int(plan.canvas_w),
            canvas_h=int(plan.canvas_h),
            fill_rgba=plan.fill_rgba,
        )
    resolved = resolve_composition(composition)
    canvas._active_render_plan = plan
    canvas._active_composition = resolved
