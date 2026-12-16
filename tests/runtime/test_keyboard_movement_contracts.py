"""Keyboard movement owns received WASD/QE signals symmetrically.

Dogma source: docs/dev/CONTRACTS.md §Viewport & Interaction.
"""

from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import Qt

from events.app_event.keyboard import GlobalKeyboardHandler
from events.canvas_input.owner_ids import KEYBOARD_MOVE_OWNER
from events.image_label.keyboard import ImageLabelKeyboardHandler
from events.keyboard_state_service import KeyboardStateService


class _KeyEvent:
    def __init__(self, key):
        self._key = key
        self.accepted = False

    def key(self):
        return self._key

    def modifiers(self):
        return Qt.KeyboardModifier.NoModifier

    def isAutoRepeat(self):
        return False

    def accept(self):
        self.accepted = True


class _InputSession:
    def __init__(self):
        self.active: set[str] = set()
        self.calls: list[tuple[str, str]] = []

    def activate(self, owner: str):
        self.calls.append(("activate", owner))
        self.active.add(owner)

    def deactivate(self, owner: str):
        self.calls.append(("deactivate", owner))
        self.active.discard(owner)


def _store(*, overlay_enabled: bool):
    return SimpleNamespace(
        emit_count=0,
        emit_viewport_change=lambda *_args, **_kwargs: None,
        viewport=SimpleNamespace(
            view_state=SimpleNamespace(overlay_enabled=overlay_enabled),
            interaction_state=SimpleNamespace(
                pressed_keys=set(),
                space_bar_pressed=False,
                last_horizontal_movement_key=None,
                last_vertical_movement_key=None,
                last_spacing_movement_key=None,
            ),
        ),
    )


def _image_keyboard(store, session):
    return ImageLabelKeyboardHandler(
        SimpleNamespace(
            store=store,
            keyboard_state_service=KeyboardStateService(store),
            event_bus=None,
            preview=SimpleNamespace(
                is_active=False,
                log_preview_debug=lambda *_args, **_kwargs: None,
                restore=lambda: None,
            ),
            input_session=session,
        )
    )


def test_canvas_wasdqe_press_activates_keyboard_owner_even_when_overlay_disabled():
    store = _store(overlay_enabled=False)
    session = _InputSession()
    keyboard = _image_keyboard(store, session)

    keyboard.handle_key_press(_KeyEvent(Qt.Key.Key_W))

    assert KEYBOARD_MOVE_OWNER in session.active
    assert session.calls == [("activate", KEYBOARD_MOVE_OWNER)]


def test_canvas_wasdqe_release_deactivates_keyboard_owner_even_when_overlay_disabled():
    store = _store(overlay_enabled=True)
    session = _InputSession()
    keyboard = _image_keyboard(store, session)

    keyboard.handle_key_press(_KeyEvent(Qt.Key.Key_W))
    store.viewport.view_state.overlay_enabled = False
    keyboard.handle_key_release(_KeyEvent(Qt.Key.Key_W))

    assert KEYBOARD_MOVE_OWNER not in session.active
    assert session.calls == [
        ("activate", KEYBOARD_MOVE_OWNER),
        ("deactivate", KEYBOARD_MOVE_OWNER),
    ]


def test_canvas_keyboard_owner_stays_active_until_last_wasdqe_release():
    store = _store(overlay_enabled=True)
    session = _InputSession()
    keyboard = _image_keyboard(store, session)

    keyboard.handle_key_press(_KeyEvent(Qt.Key.Key_A))
    keyboard.handle_key_press(_KeyEvent(Qt.Key.Key_D))
    keyboard.handle_key_release(_KeyEvent(Qt.Key.Key_D))

    assert KEYBOARD_MOVE_OWNER in session.active

    keyboard.handle_key_release(_KeyEvent(Qt.Key.Key_A))

    assert KEYBOARD_MOVE_OWNER not in session.active


def test_global_wasdqe_release_stops_movement_after_overlay_is_disabled():
    store = _store(overlay_enabled=True)
    store.invalidate_render_cache = lambda: None
    movement_calls: list[str] = []
    movement = SimpleNamespace(
        start=lambda: movement_calls.append("start"),
        stop=lambda: movement_calls.append("stop"),
    )
    keyboard = GlobalKeyboardHandler(
        store,
        presenter_provider=lambda: None,
        movement_controller=movement,
        keyboard_state=KeyboardStateService(store),
    )

    keyboard.handle_key_press(_KeyEvent(Qt.Key.Key_W))
    store.viewport.view_state.overlay_enabled = False
    keyboard.handle_key_release(_KeyEvent(Qt.Key.Key_W))

    assert movement_calls == ["start", "stop"]


def test_tick_with_no_state_change_does_not_spam_canvas_updates(monkeypatch):
    """Holding a magnifier drag still must not rebuild the canvas at 125 Hz.

    The 8 ms interactive-movement pump runs for the whole drag; while nothing
    changes it must not call the full update gate twice per tick (an earlier
    hold-still capture drag burned ~28% of the main thread doing exactly
    that). Position changes from mouse drags still reach the gate through the
    magnifier signature.
    """
    from domain.types import Point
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
