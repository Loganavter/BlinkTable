"""Scene mode apply: export mode omits interactive magnifier payloads while
interactive mode keeps them; the mode service no longer gates hidden selection.

Dogma source: docs/dev/rendering/render-pass-contract.md (SceneVisibility /
RenderPhase; interactive-only payloads are suppressed in feature ``apply()``).
"""

from __future__ import annotations
from types import SimpleNamespace

def _make_store():
    return SimpleNamespace(
        viewport=SimpleNamespace(
            view_state=SimpleNamespace(),
            render_config=SimpleNamespace(),
            interaction_state=SimpleNamespace(is_dragging_overlay_handle=True),
        )
    )

def _make_canvas(store):
    return SimpleNamespace(
        runtime_state=SimpleNamespace(
            _store=store,
            _render_scene=SimpleNamespace(feature_overrides={}),
            _dynamic_feature_overrides={},
        ),
        set_overlay_coords=lambda *args, **kwargs: None,
    )

def _make_scene():
    from domain.types import Point
    from tabs.image_compare.canvas.features.magnifier.scene.objects import (
        MagnifierCircle,
        MagnifierSceneObject,
    )

    hidden_obj = MagnifierSceneObject(
        id="hidden",
        kind="magnifier",
        visible=False,
        capture_center=Point(10.0, 20.0),
        capture_radius=15.0,
        circles=(MagnifierCircle(center=Point(30.0, 40.0), radius=25.0, role="left"),),
    )
    active_obj = MagnifierSceneObject(
        id="active",
        kind="magnifier",
        visible=True,
        capture_center=Point(50.0, 60.0),
        capture_radius=20.0,
        circles=(MagnifierCircle(center=Point(70.0, 80.0), radius=35.0, role="left"),),
        interactive_circle_index=0,
        capture_color=None,
    )
    objects = (active_obj, hidden_obj)
    return SimpleNamespace(
        active_object_id="active",
        iter_objects=lambda kind=None: tuple(obj for obj in objects if kind is None or obj.kind == kind),
        get_object=lambda object_id: next((obj for obj in objects if obj.id == object_id), None),
    )

def test_apply_magnifier_objects_omits_interactive_payloads_in_export(monkeypatch):
    from tabs.image_compare.canvas.features.magnifier.feature import apply_magnifier_objects
    from ui.canvas_infra.scene.context import CanvasSceneApplyContext
    from ui.canvas_infra.scene.pass_contract import SceneVisibility

    store = _make_store()
    canvas = _make_canvas(store)
    scene = _make_scene()

    monkeypatch.setattr(
        "tabs.image_compare.canvas.features.magnifier.scene.apply.get_magnifier_widget_state",
        lambda view_state: SimpleNamespace(intersection_highlight_enabled=True),
    )
    monkeypatch.setattr(
        "tabs.image_compare.canvas.features.magnifier.scene.apply.registry",
        lambda: SimpleNamespace(
            get_feature_command_by_alias=lambda alias: (
                lambda view_state: SimpleNamespace(color=SimpleNamespace(r=255, g=255, b=255, a=255))
            )
            if alias == "capture.widget_state"
            else None
        ),
    )

    apply_magnifier_objects(
        scene,
        CanvasSceneApplyContext(
            canvas=canvas,
            geometry_state=SimpleNamespace(),
            use_quick_overlay=False,
            scene_visibility=SceneVisibility.EXPORT,
        ),
    )

    overrides = canvas.runtime_state._dynamic_feature_overrides
    assert overrides["capture_circles"]
    assert overrides["hidden_capture_circles"] == []
    assert overrides["hidden_magnifier_circles"] == []
    assert overrides["occluded_capture_arcs"] == []

def test_apply_magnifier_objects_keeps_interactive_payloads_in_interactive(monkeypatch):
    from tabs.image_compare.canvas.features.magnifier.feature import apply_magnifier_objects
    from ui.canvas_infra.scene.context import CanvasSceneApplyContext
    from ui.canvas_infra.scene.pass_contract import SceneVisibility

    store = _make_store()
    canvas = _make_canvas(store)
    scene = _make_scene()

    monkeypatch.setattr(
        "tabs.image_compare.canvas.features.magnifier.scene.apply.get_magnifier_widget_state",
        lambda view_state: SimpleNamespace(intersection_highlight_enabled=True),
    )
    monkeypatch.setattr(
        "tabs.image_compare.canvas.features.magnifier.scene.apply.registry",
        lambda: SimpleNamespace(
            get_feature_command_by_alias=lambda alias: (
                lambda view_state: SimpleNamespace(color=SimpleNamespace(r=255, g=255, b=255, a=255))
            )
            if alias == "capture.widget_state"
            else None
        ),
    )
    monkeypatch.setattr(
        "tabs.image_compare.canvas.features.magnifier.scene.apply.compute_occluded_capture_arcs",
        lambda all_magnifiers, visible_magnifiers, active_object_id: [("arc", 1)],
    )

    apply_magnifier_objects(
        scene,
        CanvasSceneApplyContext(
            canvas=canvas,
            geometry_state=SimpleNamespace(),
            use_quick_overlay=False,
            scene_visibility=SceneVisibility.INTERACTIVE,
        ),
    )

    overrides = canvas.runtime_state._dynamic_feature_overrides
    assert overrides["hidden_capture_circles"]
    assert overrides["hidden_magnifier_circles"]
    assert overrides["occluded_capture_arcs"] == [("arc", 1)]


def test_dynamic_overlay_payloads_survive_a_render_scene_flush(monkeypatch):
    """A deferred ``_flush_render_scene`` must not erase the drag highlight.

    ``CanvasWidget._flush_render_scene`` replaces ``runtime_state._render_scene``
    with a freshly built scene at the next event-loop tick. When apply wrote
    its payload into the old scene's ``feature_overrides`` dict, every drag
    move's store emit scheduled that flush and dropped the occluded arcs until
    the drag stopped (visible only while the mouse was held still). The
    payloads belong to the runtime's dynamic override dict, which outlives the
    scene rebuild and is merged into the frame's ``feature_payloads``.
    """
    from tabs.image_compare.canvas.features.magnifier.feature import apply_magnifier_objects
    from ui.canvas_infra.scene.context import CanvasSceneApplyContext
    from ui.canvas_infra.scene.pass_contract import SceneVisibility

    store = _make_store()
    canvas = _make_canvas(store)
    scene = _make_scene()
    monkeypatch.setattr(
        "tabs.image_compare.canvas.features.magnifier.scene.apply.get_magnifier_widget_state",
        lambda view_state: SimpleNamespace(intersection_highlight_enabled=True),
    )
    monkeypatch.setattr(
        "tabs.image_compare.canvas.features.magnifier.scene.apply.registry",
        lambda: SimpleNamespace(
            get_feature_command_by_alias=lambda alias: (
                lambda view_state: SimpleNamespace(color=SimpleNamespace(r=255, g=255, b=255, a=255))
            )
            if alias == "capture.widget_state"
            else None
        ),
    )
    monkeypatch.setattr(
        "tabs.image_compare.canvas.features.magnifier.scene.apply.compute_occluded_capture_arcs",
        lambda all_magnifiers, visible_magnifiers, active_object_id: [("arc", 1)],
    )

    apply_magnifier_objects(
        scene,
        CanvasSceneApplyContext(
            canvas=canvas,
            geometry_state=SimpleNamespace(),
            use_quick_overlay=False,
            scene_visibility=SceneVisibility.INTERACTIVE,
        ),
    )
    assert canvas.runtime_state._dynamic_feature_overrides["occluded_capture_arcs"] == [("arc", 1)]

    # The flush replaces the render scene object, with a fresh static dict.
    canvas.runtime_state._render_scene = SimpleNamespace(
        feature_overrides={"show_divider": True}
    )
    assert canvas.runtime_state._dynamic_feature_overrides["occluded_capture_arcs"] == [("arc", 1)]
    static = dict(canvas.runtime_state._render_scene.feature_overrides)
    merged = {**static, **canvas.runtime_state._dynamic_feature_overrides}
    assert merged["occluded_capture_arcs"] == [("arc", 1)]
    assert merged["hidden_capture_circles"]


def test_clear_feature_overlay_gpu_drops_dynamic_overlay_payloads():
    from tabs.image_compare.canvas.feature_overlay_gpu import clear_feature_overlay_gpu
    from tabs.image_compare.canvas.state import CanvasRuntimeState

    runtime_state = CanvasRuntimeState()
    runtime_state._dynamic_feature_overrides = {
        "capture_circles": [(1, 2)],
        "hidden_capture_circles": [(3, 4)],
        "occluded_capture_arcs": [("arc", 1)],
        "hidden_magnifier_circles": [(5, 6)],
        "show_divider": True,
    }
    widget = SimpleNamespace(
        runtime_state=runtime_state,
        _request_update=lambda: None,
    )

    clear_feature_overlay_gpu(widget)

    for key in (
        "capture_circles",
        "hidden_capture_circles",
        "occluded_capture_arcs",
        "hidden_magnifier_circles",
    ):
        assert key not in runtime_state._dynamic_feature_overrides
    assert runtime_state._dynamic_feature_overrides["show_divider"] is True


def test_magnifier_mode_service_no_longer_exposes_hidden_selection_gate():
    from tabs.image_compare.canvas.features.magnifier.state.mode import MagnifierModeService

    assert not hasattr(MagnifierModeService, "should_show_hidden_selection")