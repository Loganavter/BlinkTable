"""Magnifier divider/outline strokes are content-space, not short-edge du.

The main Image Compare divider was moved to content/source px (scaled once by
canvas_to_view * zoom). The magnifier kept resolving its divider and outline
through ``resolve_relative_px(raw, short_edge_px=canvas_short_edge)``: on a
2000 px image the same 3 px setting became 6 canvas px, on a 500 px image 1.5,
so the line did not match the main divider or the export and its thickness
depended on image resolution. The combined-lens divider shader also used a
hard ``dist < thickness`` threshold, snapping sub-pixel strokes to a full
opacity one-pixel hairline.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from domain.types import Color, Point
from tabs.image_compare.canvas.features.magnifier.geometry.layout_plan import (
    build_magnifier_layout,
)
from tabs.image_compare.canvas.features.magnifier.state.models import MagnifierModel


def _layout(monkeypatch, *, width: int, height: int, divider: int, border: int):
    import tabs.image_compare.canvas.features.magnifier.geometry.layout_plan as layout_plan

    model = MagnifierModel(
        id="m1",
        position=Point(0.5, 0.5),
        border_color=Color(255, 255, 255, 255),
        divider_color=Color(255, 255, 255, 255),
        size_relative=0.4,
        capture_size_relative=0.2,
        divider_thickness=divider,
        border_thickness=border,
        visible_left=True,
        visible_center=False,
        visible_right=False,
        spacing_relative=0.05,
        offset_relative=Point(0.0, 0.0),
    )
    monkeypatch.setattr(layout_plan, "iter_magnifier_models", lambda v, r: [model])
    monkeypatch.setattr(layout_plan, "active_magnifier_id", lambda v: "m1")
    monkeypatch.setattr(
        layout_plan,
        "read_canvas_feature_color_by_setting_key",
        lambda s, v, k: Color(255, 50, 100, 230),
    )
    monkeypatch.setattr(
        layout_plan,
        "active_or_default_border_color",
        lambda v: Color(255, 255, 255, 248),
    )
    vp = SimpleNamespace(
        view_state=SimpleNamespace(
            diff_mode="off", channel_view_mode="RGB", canvas_widget_state={}
        ),
        render_config=SimpleNamespace(interpolation_method="NEAREST"),
    )
    return build_magnifier_layout(
        vp,
        width=width,
        height=height,
        canvas_width=width,
        canvas_height=height,
        divider_thickness_px=divider,
        border_width=2.0,
        display_scale=0.5,
    )


def test_magnifier_strokes_are_content_px_independent_of_canvas_short_edge(monkeypatch):
    for size in (500, 2000):
        layout = _layout(monkeypatch, width=size, height=size, divider=3, border=4)
        assert layout is not None and layout.slots
        slot = layout.slots[0]
        # Full divider stroke in canvas px = 2 * half-width-uv * diameter.
        stroke_canvas_px = 2.0 * slot.divider_thickness_uv * (slot.radius * 2.0)
        assert stroke_canvas_px == pytest.approx(3.0), (size, stroke_canvas_px)
        assert slot.border_width == pytest.approx(4.0), (size, slot.border_width)
        assert layout.border_width == pytest.approx(2.0), (size, layout.border_width)


def test_magnifier_combined_divider_shader_has_subpixel_coverage():
    shader = (
        Path(__file__).resolve().parents[2]
        / "canvas/features/magnifier/shaders/qrhi/mag.frag"
    ).read_text()
    assert "fwidth" in shader and "coverage" in shader
    assert "if (dist < combDividerThickness) {" not in shader


def test_content_disk_stays_inside_outline_at_subpixel_border_width():
    from tabs.image_compare.canvas.features.magnifier.render.magnifier_pass import (
        _content_radius_px,
    )

    assert _content_radius_px(50.0, 0.5) == pytest.approx(49.5)
    assert _content_radius_px(50.0, 2.0) == pytest.approx(48.0)
    assert _content_radius_px(1.0, 2.0) == pytest.approx(1.0)
