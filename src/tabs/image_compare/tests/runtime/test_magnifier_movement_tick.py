"""Interactive magnifier pump: unchanged ticks must not spam the update gate."""

from __future__ import annotations

from types import SimpleNamespace

from domain.types import Point


def test_tick_with_no_state_change_does_not_spam_canvas_updates(monkeypatch):
    """Holding a magnifier drag still must not rebuild the canvas at 125 Hz.

    The 8 ms interactive-movement pump runs for the whole drag; while nothing
    changes it must not call the full update gate twice per tick (an earlier
    hold-still capture drag burned ~28% of the main thread doing exactly
    that). Position changes from mouse drags still reach the gate through the
    magnifier signature.
    """
    import tabs.image_compare.canvas.features.magnifier.input.keyboard_movement as km

    class _Clock:
        def __init__(self):
            self.t = 0

        def elapsed(self):
            self.t += 10
            return self.t

    handler = SimpleNamespace(
        get_offset=lambda: Point(0.0, 0.0),
        get_spacing=lambda: 0.0,
        get_internal_split=lambda: 0.5,
        set_offset=lambda _offset: None,
        set_spacing=lambda _spacing: None,
        emit_combined_state=lambda **_kwargs: None,
    )
    monkeypatch.setattr(km, "_get_movement_handler", lambda _store: handler)
    updates: list = []
    monkeypatch.setattr(km, "emit_update_request", lambda _p: updates.append("emit"))
    monkeypatch.setattr(
        km, "schedule_image_canvas_update", lambda _p: updates.append("schedule")
    )

    store = SimpleNamespace(
        viewport=SimpleNamespace(
            view_state=SimpleNamespace(
                optimize_interactive_movement=True,
                showing_single_image_mode=0,
                overlay_enabled=True,
                split_position=0.5,
                split_position_visual=0.5,
            ),
            interaction_state=SimpleNamespace(
                is_interactive_mode=True,
                pressed_keys=set(),
                is_dragging_split_line=False,
                is_dragging_overlay_handle=True,
                is_dragging_overlay_split=False,
                is_dragging_any_slider=False,
                last_horizontal_movement_key=None,
                last_vertical_movement_key=None,
                last_spacing_movement_key=None,
                interactive_offset_relative_visual=Point(0.0, 0.0),
                interactive_spacing_relative_visual=0.0,
                interactive_internal_split_visual=0.5,
            ),
        )
    )
    sig = [("pos-1",)]
    presenter = SimpleNamespace(
        overlay=SimpleNamespace(get_signature=lambda: sig[0])
    )
    controller = km.InteractiveMovementController(store, lambda: presenter)
    controller.movement_elapsed_timer = _Clock()

    controller.handle_timer_tick()
    after_first = len(updates)
    controller.handle_timer_tick()
    assert len(updates) == after_first, (
        "an unchanged tick scheduled another canvas update "
        f"({len(updates) - after_first} call(s)); the 8 ms pump must stay quiet"
    )
    assert after_first <= 1, (
        f"one changed tick scheduled {after_first} canvas updates; the two "
        "request paths target the same canvas and must not both fire"
    )

    sig[0] = ("pos-2",)
    controller.handle_timer_tick()
    assert len(updates) == after_first + 1
