from __future__ import annotations

import logging

from PySide6.QtCore import QPoint, QPointF
from PySide6.QtGui import QColor, QPixmap

_DEFAULT_FILTER = 9729

from tabs.image_compare.canvas.texture_parts.common import (
    ensure_feature_overlay_slot_capacity,
)
from tabs.image_compare.canvas.loupe_trace import (
    frame_context_from_widget,
    trace_loupe,
)
from core.log_names import APP_LOGGER_NAME

_log = logging.getLogger(f"{APP_LOGGER_NAME}.feature_overlay.gpu")

# P1B verdict: ``upload_feature_overlay_crop`` below has zero live call
# chains (repo-wide grep: only its own def + the ``CanvasWidget`` forwarder
# in ``canvas/widget.py``, which itself has no callers). It is NOT deleted
# here because ``canvas/widget.py`` hard-imports the symbol by name and is
# owned by a sibling crew — removing the def would break that import and
# turn a dead path into a red suite. Removal handoff: delete the def here
# together with the ``widget.py`` import + forwarder method in one change.
# Until then the legacy entry stays callable but announces itself once.
_legacy_crop_path_warned = False


def _slot_signature(slot):
    if not slot:
        return None
    center = slot.get("center")
    uv_rect = tuple(float(v) for v in (slot.get("uv_rect") or (0.0, 0.0, 0.0, 0.0)))
    uv_rect2 = tuple(float(v) for v in (slot.get("uv_rect2") or (0.0, 0.0, 0.0, 0.0)))
    divider_color = slot.get("divider_color")
    divider_color_sig = (
        tuple(float(v) for v in divider_color) if divider_color is not None else None
    )
    return (
        round(float(center.x()), 4) if center is not None else None,
        round(float(center.y()), 4) if center is not None else None,
        round(float(slot.get("radius", 0.0) or 0.0), 4),
        int(slot.get("source", 0) or 0),
        bool(slot.get("is_combined", False)),
        round(float(slot.get("internal_split", 0.0) or 0.0), 4),
        bool(slot.get("horizontal", False)),
        bool(slot.get("divider_visible", False)),
        round(float(slot.get("divider_thickness_px", 0.0) or 0.0), 4),
        round(float(slot.get("divider_thickness_uv", 0.0) or 0.0), 6),
        divider_color_sig,
        uv_rect,
        uv_rect2,
        slot.get("border_color"),
        round(float(slot.get("border_width", 0.0) or 0.0), 4),
    )


def set_feature_overlay_content(
    widget, pixmap: QPixmap | None, top_left: QPoint | None
):
    state = widget.runtime_state
    overlay = state._feature_overlay_gpu
    overlay._pixmap = pixmap
    overlay._top_left = top_left

    if not widget._feature_overlay_tex_ids:
        ensure_feature_overlay_slot_capacity(widget, 1)

    if (
        pixmap is None
        or pixmap.isNull()
        or top_left is None
        or not widget._feature_overlay_tex_ids
        or not widget._feature_overlay_tex_ids[0]
    ):
        for i in range(len(overlay._quads)):
            overlay._quads[i] = None
        widget._request_update()
        return

    w, h = widget.width(), widget.height()
    if w > 0 and h > 0:
        pw, ph = pixmap.width(), pixmap.height()
        cx = top_left.x() + pw / 2.0
        cy = top_left.y() + ph / 2.0
        r = max(pw, ph) / 2.0
        # First 4 slots are a dead x0/y0/x1/y1 NDC rect no renderer reads --
        # every live consumer of ``_quads[i]`` (MagnifierPass.prepare) only
        # unpacks cx/cy/r and reprojects position itself through
        # widget_px_to_screen_px (docs/dev/rendering/patterns.md "Screen
        # position from widget-px"). Kept as zeros only to hold the tuple's
        # arity stable for that unpack.
        overlay._quads[0] = (0.0, 0.0, 0.0, 0.0, cx, cy, r)
        overlay._use_circle_mask[0] = False
    else:
        overlay._quads[0] = None

    for i in range(1, len(overlay._quads)):
        overlay._quads[i] = None
    widget._request_update()


def set_feature_overlay_gpu_params(
    widget,
    slots,
    channel_mode=0,
    diff_mode=0,
    diff_threshold=20.0 / 255.0,
    border_color: QColor | None = None,
    border_width: float = 2.0,
    interp_mode: int = 1,
):
    state = widget.runtime_state
    overlay = state._feature_overlay_gpu
    target_count = max(len(slots), len(overlay._gpu_slots))
    incoming_slots_sig = tuple(
        _slot_signature(slots[i] if i < len(slots) else None)
        for i in range(target_count)
    )
    current_slots_sig = tuple(
        _slot_signature(overlay._gpu_slots[i] if i < len(overlay._gpu_slots) else None)
        for i in range(target_count)
    )
    if (
        bool(overlay._gpu_active)
        and current_slots_sig == incoming_slots_sig
        and int(overlay._gpu_channel_mode or 0) == int(channel_mode or 0)
        and int(overlay._gpu_diff_mode or 0) == int(diff_mode or 0)
        and abs(
            float(overlay._gpu_diff_threshold or 0.0) - float(diff_threshold or 0.0)
        )
        <= 1e-9
        and int(overlay._gpu_interp_mode or 0) == int(interp_mode or 0)
        and overlay._border_color == border_color
        and abs(float(overlay._border_width or 0.0) - float(border_width or 0.0))
        <= 1e-6
        and abs(
            float(overlay._radius or 0.0)
            - float(slots[0]["radius"] if slots and slots[0] else 0.0)
        )
        <= 1e-6
    ):
        # P3 (M1 slot-dedup point): identical params keep the previous
        # upload -- record the skip with its reason (sig-throttled) instead
        # of returning silently.
        trace_loupe(
            frame_context_from_widget(widget),
            "loupe.slot_dedup",
            "skipped",
            f"slot_dedup identical gpu params slots={len(slots)}"
            f" channel={int(channel_mode or 0)} diff={int(diff_mode or 0)}"
            f" interp={int(interp_mode or 0)} -> keep previous upload",
            sig=(
                target_count,
                int(channel_mode or 0),
                int(diff_mode or 0),
                int(interp_mode or 0),
            ),
        )
        return
    ensure_feature_overlay_slot_capacity(widget, len(slots))
    overlay._gpu_active = True
    overlay._gpu_channel_mode = channel_mode
    overlay._gpu_diff_mode = diff_mode
    overlay._gpu_diff_threshold = diff_threshold
    overlay._gpu_interp_mode = interp_mode

    w, h = widget.width(), widget.height()
    for i in range(len(overlay._gpu_slots)):
        slot = slots[i] if i < len(slots) else None
        overlay._gpu_slots[i] = slot
        if slot and w > 0 and h > 0:
            cx, cy = slot["center"].x(), slot["center"].y()
            r = slot["radius"]
            # See set_feature_overlay_content's comment: the first 4 slots
            # are a dead NDC rect, unread by every live consumer.
            overlay._quads[i] = (0.0, 0.0, 0.0, 0.0, cx, cy, r)
        else:
            overlay._quads[i] = None
            overlay._use_circle_mask[i] = False

    overlay._radius = slots[0]["radius"] if slots and slots[0] else 0
    if border_color is not None:
        overlay._border_color = border_color
    overlay._border_width = border_width
    widget._request_update()


def clear_feature_overlay_gpu(widget):
    from tabs.image_compare.canvas.state import DYNAMIC_OVERLAY_PAYLOAD_KEYS

    state = widget.runtime_state
    overlay = state._feature_overlay_gpu
    overlay._gpu_active = False
    for i in range(len(overlay._gpu_slots)):
        overlay._gpu_slots[i] = None
        overlay._quads[i] = None
        overlay._use_circle_mask[i] = False
    overlay._pixmap = None
    overlay._top_left = None
    state._capture_center = None
    state._capture_radius = 0
    state._capture_circles = []
    state._guide_sets = []
    state._hidden_capture_circles = []
    state._occluded_capture_arcs = []
    state._hidden_overlay_circles = []
    dynamic_overrides = getattr(state, "_dynamic_feature_overrides", None)
    if isinstance(dynamic_overrides, dict):
        for key in DYNAMIC_OVERLAY_PAYLOAD_KEYS:
            dynamic_overrides.pop(key, None)
    overlay._centers = []
    overlay._radius = 0
    widget._request_update()


def upload_feature_overlay_crop(
    widget,
    pil_image,
    center: QPointF,
    radius: float,
    border_color: QColor | None = None,
    border_width: float = 2.0,
    index: int = 0,
    canvas_filter: int | None = None,
):
    """Legacy raster crop upload — superseded by ``set_feature_overlay_gpu_params``.

    P1B explicit-state verdict: the active magnifier runtime never calls
    this (zero live call chains; see module note). Kept only because
    ``canvas/widget.py`` hard-imports it. If this warning ever fires, a
    new caller appeared and the removal handoff must be revisited.
    """
    global _legacy_crop_path_warned
    if not _legacy_crop_path_warned:
        _legacy_crop_path_warned = True
        _log.warning(
            "feature_overlay legacy_raster_crop_upload:"
            " verdict=deprecated_path_used reason=upload_feature_overlay_crop"
            " called despite zero live callers (expected only via"
            " CanvasWidget forwarder) index=%s",
            index,
        )
    state = widget.runtime_state
    overlay = state._feature_overlay_gpu
    if index < 0:
        return
    ensure_feature_overlay_slot_capacity(widget, index + 1)
    tid = (
        widget._feature_overlay_tex_ids[index]
        if index < len(widget._feature_overlay_tex_ids)
        else 0
    )
    if pil_image is None or not tid:
        overlay._quads[index] = None
        widget.update()
        return

    if canvas_filter is None:
        canvas_filter = _DEFAULT_FILTER

    _ = pil_image.convert("RGBA")

    w, h = widget.width(), widget.height()
    if w > 0 and h > 0:
        cx, cy = center.x(), center.y()
        overlay._quads[index] = (0.0, 0.0, 0.0, 0.0, cx, cy, radius)
    else:
        overlay._quads[index] = None

    overlay._use_circle_mask[index] = True
    overlay._radius = radius
    if border_color is not None:
        overlay._border_color = border_color
    overlay._border_width = border_width
    widget.update()
