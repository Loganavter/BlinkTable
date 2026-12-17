"""The loupe has ONE interpolation — no hidden movement-only state.

Owner report 2026-10-26: the toolbar panel showed "Ближайший сосед" (Nearest)
and the loupe still looked bicubic *while being dragged*. The movement had its
own filter (`interactive_movement_interpolation_method`) applied only while the
pointer interacted, and that value was visible nowhere in the panel.

The split was removed because the filter is only a per-record sampler uniform
(`MagnifierPass`): tiles, LOD level selection and uploads are unchanged, so the
"optimisation" bought no frame time. The removed fields must not come back.
"""

from __future__ import annotations

from core.state_management.appearance_actions import SetInterpolationMethodAction
from core.store_viewport import RenderConfig
from tabs.image_compare.state.reducers import ImageRenderConfigReducer


def test_setting_the_main_method_is_the_only_filter():
    reduced = ImageRenderConfigReducer.reduce(
        RenderConfig(interpolation_method="LANCZOS"),
        SetInterpolationMethodAction(method="NEAREST"),
    )
    assert reduced.interpolation_method == "NEAREST"
    assert not hasattr(reduced, "movement_interpolation_method")
    assert not hasattr(reduced, "interactive_movement_interpolation_method")
    # Live zoom has no filter knob at all: it is nearest-neighbour by
    # construction (owner decision 2026-11-04), so there is nothing here that
    # could stay behind.
    assert not hasattr(reduced, "zoom_interpolation_method")
