"""Divider thickness is authored in canvas/content px and scales with the image.

The old live path drew the setting's value directly in widget logical px, so a
3px divider stayed ~3px on screen even at 10% zoom (where the image occupies
1/10 of the viewport and 3 content px is 0.3 widget px).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor

from tabs.image_compare.canvas.features.divider.overlay_model import (
    resolve_divider_spec,
)


def _ctx(*, zoom: float, canvas_to_view: float = 1.0, thickness: int = 3):
    return SimpleNamespace(
        width=100,
        height=100,
        canvas_width=100,
        canvas_height=100,
        canvas_offset_x=0.0,
        canvas_offset_y=0.0,
        zoom_level=zoom,
        render_metrics=SimpleNamespace(
            canvas_to_view=canvas_to_view,
            view_to_screen=zoom,
        ),
        scene_frame=SimpleNamespace(
            feature_payloads={
                "show_divider": True,
                "divider_thickness": thickness,
                "divider_color": QColor(255, 0, 0, 255),
            },
            is_horizontal=False,
            split_position_visual=0.5,
            split_override=None,
        ),
    )


_WIDGET_NO_RUNTIME = SimpleNamespace(runtime_state=None)


def test_divider_thickness_scales_with_camera_zoom():
    base = resolve_divider_spec(
        _ctx(zoom=1.0, canvas_to_view=1.0, thickness=3), _WIDGET_NO_RUNTIME
    )
    zoomed_out = resolve_divider_spec(
        _ctx(zoom=0.1, canvas_to_view=1.0, thickness=3), _WIDGET_NO_RUNTIME
    )
    zoomed_in = resolve_divider_spec(
        _ctx(zoom=2.0, canvas_to_view=1.0, thickness=3), _WIDGET_NO_RUNTIME
    )

    assert base.thickness_px == pytest.approx(3.0)
    # 10% zoom: 3 content px = 0.3 widget px, not a clipped 1px screen line.
    assert zoomed_out.thickness_px == pytest.approx(0.3)
    # 200% zoom: twice the 100% stroke.
    assert zoomed_in.thickness_px == pytest.approx(6.0)
    assert zoomed_in.thickness_px / base.thickness_px == pytest.approx(2.0)


def test_divider_thickness_uses_fit_to_widget_scale_into_current_zoom():
    # A 2880px-wide image fit into a 720px content rect: canvas->view = 0.25.
    at_fit = resolve_divider_spec(
        _ctx(zoom=1.0, canvas_to_view=0.25, thickness=3), _WIDGET_NO_RUNTIME
    )
    at_10pct = resolve_divider_spec(
        _ctx(zoom=0.1, canvas_to_view=0.25, thickness=3), _WIDGET_NO_RUNTIME
    )

    assert at_fit.thickness_px == pytest.approx(0.75)
    assert at_10pct.thickness_px == pytest.approx(0.075)
