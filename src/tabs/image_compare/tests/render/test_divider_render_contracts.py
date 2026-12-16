"""The divider only paints when two images are uploaded and a valid content
rect exists — never on empty or partial state.

Dogma source: docs/dev/rendering/render-pass-contract.md (``should_paint()``
gates data availability per pass; export-vs-interactive policy is
``visibility``, not a pass-local mode branch).
"""

from __future__ import annotations
from types import SimpleNamespace

import pytest

from ui.canvas_infra.scene.registry import get_canvas_registry
import tabs.image_compare.canvas.features as image_compare_features

get_canvas_registry("image_compare").register_package(image_compare_features)


def _build_ctx(*, show_divider: bool, thickness: int, images_uploaded, content_rect):
    return SimpleNamespace(
        widget=SimpleNamespace(width=lambda: 100, height=lambda: 100, runtime_state=None),
        images_uploaded=list(images_uploaded),
        canvas_width=100,
        canvas_height=100,
        canvas_offset_x=0.0,
        canvas_offset_y=0.0,
        scene_frame=SimpleNamespace(
            feature_payloads={
                "show_divider": show_divider,
                "divider_thickness": thickness,
            },
            is_horizontal=False,
            content_rect_px=content_rect,
        ),
    )

def test_divider_does_not_paint_without_uploaded_images():
    from tabs.image_compare.canvas.features.divider.passes import DividerPass

    ctx = _build_ctx(
        show_divider=True,
        thickness=2,
        images_uploaded=[False, False],
        content_rect=(0, 0, 100, 100),
    )

    assert DividerPass().should_paint(ctx) is False

def test_divider_does_not_paint_without_valid_content_rect():
    from tabs.image_compare.canvas.features.divider.passes import DividerPass

    ctx = _build_ctx(
        show_divider=True,
        thickness=2,
        images_uploaded=[True, True],
        content_rect=None,
    )

    assert DividerPass().should_paint(ctx) is False

def test_divider_paints_only_with_two_images_and_content_rect():
    from tabs.image_compare.canvas.features.divider.passes import DividerPass

    ctx = _build_ctx(
        show_divider=True,
        thickness=2,
        images_uploaded=[True, True],
        content_rect=(0, 0, 100, 100),
    )

    assert DividerPass().should_paint(ctx) is True

def test_divider_scene_apply_does_not_write_canvas_runtime_split_line():
    from tabs.image_compare.canvas.features.divider.feature import apply_divider_object

    class CanvasWithoutLegacySplitLineApi:
        def set_split_line_params(self, *args, **kwargs):
            raise AssertionError("divider must render through its feature GL pass")

    context = SimpleNamespace(canvas=CanvasWithoutLegacySplitLineApi())
    scene = SimpleNamespace(find_first=lambda _kind: object())

    apply_divider_object(scene, context)

def test_divider_shader_keeps_solid_core_and_subpixel_coverage():
    """Divider line keeps a crisp solid core at >=1 logical px, and fades by
    box coverage when the content-space stroke is sub-pixel (zoomed out).

    The old screen-constant ``max(0.5, halfThicknessPx)`` floor painted a full
    1px hairline no matter how far the image was zoomed out; coverage replaces
    only that sub-pixel path, without a smoothstep feather.
    """
    from pathlib import Path
    from tabs.image_compare.canvas.features.divider import passes

    source = (Path(passes.__file__).parent / "shaders" / "divider.frag").read_text()
    assert "smoothstep" not in source
    assert "fragColor = color;" in source
    assert "max(0.5, halfThicknessPx)" not in source
    assert "fwidth" in source and "coverage" in source


def test_divider_is_discovered_as_qrhi_render_pass():
    from tabs.image_compare.canvas.features.divider.passes import DividerPass
    from ui.canvas_infra.scene.registry import get_canvas_registry

    render_passes = get_canvas_registry("image_compare").get_render_passes()
    assert any(isinstance(render_pass, DividerPass) for render_pass in render_passes)


def test_divider_position_from_transformed_content_rect():
    """Vertical spit line X = clip.x + clip.w * spit after camera transform."""
    from ui.canvas_infra.viewport.geometry import map_content_rect_through_view

    raw = (0.0, 100.0, 800.0, 400.0)
    clip = map_content_rect_through_view(
        raw,
        widget_width=800.0,
        widget_height=600.0,
        zoom_level=0.39,
        pan_offset_x=0.25,
        pan_offset_y=-0.6,
    )
    spit = 0.5
    position_px = clip[0] + clip[2] * spit
    # Must sit inside the transformed image AABB, not the fit-zoom letterbox.
    assert clip[1] < 100.0  # moved up from letterbox top
    assert clip[0] <= position_px <= clip[0] + clip[2]