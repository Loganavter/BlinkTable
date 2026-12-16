"""Multi-compare keeps state, canvas-px layout, and framebuffer projection separate."""

import pytest

from tabs.multi_compare.models import (
    CompareSlot,
    LeafNode,
    MultiCompareState,
    SplitNode,
)
from tabs.multi_compare.scene.passes.dividers import DividersOverlaySource
from tabs.multi_compare.scene.projection import build_render_context
from tabs.multi_compare.services.composition_builder import (
    DEFAULT_SPLIT_GAP_PX,
    build_composition_plan,
)
from tabs.multi_compare.tests.pixel_fixtures import slot_image
from ui.canvas_presentation.composition import resolve_composition


def _image(w=100, h=80):
    return slot_image(w, h)


def _sources():
    return {1: _image(), 2: _image()}


def _plan(state, **kw):
    return build_composition_plan(state, sources=_sources(), **kw)


def _state(*, weights=(1.0, 1.0), focused_slot_id=None):
    return MultiCompareState(
        slots=[
            CompareSlot(id=1, label="one"),
            CompareSlot(id=2, label="two"),
        ],
        root=SplitNode("h", [LeafNode(1), LeafNode(2)], list(weights)),
        focused_slot_id=focused_slot_id,
    )


def test_multi_compare_layers_are_resolved_in_canvas_px_before_sr_projection():
    state = _state(weights=(1.0, 3.0))
    plan = _plan(
        state,
        canvas_w=404,
        canvas_h=200,
        include_labels=False,
    )
    composition = resolve_composition(plan)

    assert [layer.rect for layer in composition.layers] == [
        (0, 0, 100, 200),
        (104, 0, 300, 200),
    ]

    ctx = build_render_context(
        composition=composition,
        framebuffer_size=(202.0, 100.0),
        clip_matrix=(1.0,) * 16,
        available_slot_ids={1, 2},
    )

    assert ctx.scale == 0.5
    assert ctx.offset == (0.0, 0.0)
    assert [layer.rect for layer in composition.layers] == [
        (0, 0, 100, 200),
        (104, 0, 300, 200),
    ]
    assert [projected.rect_fb for projected in ctx.projected_layers] == [
        (0.0, 0.0, 50.0, 100.0),
        (52.0, 0.0, 150.0, 100.0),
    ]
    assert [projected.slot_rect_uv for projected in ctx.projected_layers] == [
        (0.0, 0.0, 100.0 / 404.0, 1.0),
        (104.0 / 404.0, 0.0, 300.0 / 404.0, 1.0),
    ]


def test_multi_compare_dividers_read_resolved_composition_gaps():
    """Divider geometry is baked into ``ResolvedComposition.gaps`` at
    plan-build time — the overlay source takes no ``state`` argument at all,
    so live and offscreen-export rendering (which never populates a widget
    ``state``) see identical divider geometry."""
    composition = resolve_composition(
        _plan(
            _state(weights=(1.0, 3.0)),
            canvas_w=404,
            canvas_h=200,
            include_labels=False,
        )
    )

    rects = DividersOverlaySource().projected_divider_rects(
        composition=composition,
        scale=0.5,
        offset=(0.0, 0.0),
        framebuffer_size=(202.0, 100.0),
    )

    assert len(rects) == 1
    assert rects[0].x() == 50.0
    assert rects[0].width() == 2.0
    assert rects[0].height() == 100.0

    other_composition = resolve_composition(
        _plan(
            _state(weights=(3.0, 1.0)),
            canvas_w=404,
            canvas_h=200,
            include_labels=False,
        )
    )
    shifted = DividersOverlaySource().projected_divider_rects(
        composition=other_composition,
        scale=0.5,
        offset=(0.0, 0.0),
        framebuffer_size=(202.0, 100.0),
    )

    assert shifted[0].x() == 150.0


def test_multi_compare_dividers_are_suppressed_in_focused_redux_state():
    focused = _state(focused_slot_id=1)
    composition = resolve_composition(
        _plan(
            focused,
            canvas_w=404,
            canvas_h=200,
            include_labels=False,
        )
    )

    rects = DividersOverlaySource().projected_divider_rects(
        composition=composition,
        scale=1.0,
        offset=(0.0, 0.0),
        framebuffer_size=(404.0, 200.0),
    )

    assert rects == ()


def test_multi_compare_divider_gap_thickness_scales_with_canvas_scale():
    """Divider thickness is the composition gap band in canvas px (the
    setting's thickness), projected by the scene camera scale — so it scales
    with the zoomed image and matches export, not the framebuffer short edge.
    See DividersOverlaySource._project_gap."""
    state = _state()
    composition = resolve_composition(
        _plan(
            state,
            canvas_w=204,
            canvas_h=100,
            include_labels=False,
        )
    )

    rects = DividersOverlaySource().projected_divider_rects(
        composition=composition,
        scale=3.0,
        offset=(0.0, 0.0),
        framebuffer_size=(612.0, 300.0),
    )

    assert DEFAULT_SPLIT_GAP_PX == 4
    # gap_px (4) * camera scale (3.0) = 12 framebuffer px
    assert rects[0].x() == pytest.approx(300.0)
    assert rects[0].width() == pytest.approx(12.0)

    zoomed_out = DividersOverlaySource().projected_divider_rects(
        composition=composition,
        scale=0.05,
        offset=(0.0, 0.0),
        framebuffer_size=(612.0, 300.0),
    )
    # 4 * 0.05 = 0.2 px: stays sub-pixel, never clamped to a screen hairline.
    assert zoomed_out[0].width() == pytest.approx(0.2)
