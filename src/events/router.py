from __future__ import annotations

import logging

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent

from tabs.registry import get_shared_tab_registry
from core.log_names import APP_LOGGER_NAME
from core.nav_debug import nav_debug

# Routing decision lines are emitted through the env-gated host nav stream
# (``core.nav_debug``): silent unless UI_NAV_DEBUG is set, WARNING when set so
# the explicit trace is visible without --debug. No import-time level changes.
logger = logging.getLogger(f"{APP_LOGGER_NAME}.nav")


def _kbd_key_fields(event: QEvent) -> tuple[object, str]:
    if not isinstance(event, QKeyEvent):
        return "?", "?"
    try:
        code = event.key()
    except Exception:
        return "?", "?"
    try:
        name = Qt.Key(code).name
        if name.startswith("Key_"):
            name = name[4:]
    except Exception:
        name = ""
    if not name:
        try:
            from PySide6.QtGui import QKeySequence

            name = QKeySequence(code).toString(
                QKeySequence.SequenceFormat.PortableText
            )
        except Exception:
            name = ""
    return code, name or str(code)


def _log_kbd_route(event_handler, event: QEvent, branch: str, *args) -> None:
    """Log one Press decision per physical event, never KeyRelease.

    The same event object reaches every installed filter target; the routing
    decisions still run for each call, only the line is deduplicated by event
    identity pinned on ``event_handler`` (strong ref, never ``id()``).
    """
    try:
        if event.type() != QEvent.Type.KeyPress:
            return
        if getattr(event_handler, "_last_kbd_route_event", None) is event:
            return
        event_handler._last_kbd_route_event = event
    except Exception:
        return
    try:
        nav_debug("[kbd-route] Press -> " + branch, *args)
    except Exception:
        pass


def _belongs_to_canvas(event_handler, watched_obj) -> bool:
    tab = get_shared_tab_registry().get_active_tab()
    if tab is None:
        return False
    if not tab.consumes_canvas_key_events():
        return False
    return tab.owns_widget(watched_obj)

def _cancel_carry_quiet() -> None:
    """Best-effort carry unwind for the row-drag Escape path (fail-open)."""
    try:
        from events.image_carry import ImageCarryService

        carry = ImageCarryService._instance
        if carry is not None and carry.is_active():
            carry.cancel()
    except Exception:
        pass


def _cancel_drag_quiet(dnd_service) -> None:
    """Best-effort row-drag unwind for the carry Escape path (fail-open)."""
    try:
        if dnd_service is not None and dnd_service.is_dragging():
            dnd_service.cancel_drag()
    except Exception:
        pass


def route_drag_and_drop_override(event_handler, event: QEvent, dnd_service) -> bool:
    event_type = event.type()

    from events.image_carry import ImageCarryService

    carry = ImageCarryService._instance
    carry_active = carry is not None and carry.is_active()

    if dnd_service.is_dragging():
        # Symmetric precedence: an established row-drag keeps the gesture
        # (a newly-begun carry can never hijack it mid-drag — begin already
        # cancels drags, and start_drag now cancels carries).
        if event_type == QEvent.Type.MouseMove:
            dnd_service.update_drag_position(event)
            logger.debug("[dnd-override] dnd=dragging MouseMove -> update_drag_position")
            return True
        if event_type == QEvent.Type.MouseButtonRelease:
            dnd_service.finish_drag(event)
            logger.debug("[dnd-override] dnd=dragging Release -> finish_drag")
            return True
        if (
            event_type == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and event.key() == Qt.Key.Key_Escape
        ):
            dnd_service.cancel_drag()
            _cancel_carry_quiet()
            logger.debug("[dnd-override] dnd=dragging Escape -> cancel_drag (+carry)")
            return True
        if event_type in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.Enter,
            QEvent.Type.Leave,
        ):
            logger.debug("[dnd-override] dnd=dragging %s -> swallow", event_type.name)
            return True
        return False

    if carry_active:
        if event_type == QEvent.Type.MouseMove:
            carry.update_position(event)
            logger.debug("[dnd-override] carry=active MouseMove -> update_position")
            return True
        if event_type == QEvent.Type.MouseButtonRelease and isinstance(event, QMouseEvent):
            if event.button() == Qt.MouseButton.LeftButton:
                carry.finish(event)
                logger.debug("[dnd-override] carry=active LeftRelease -> finish")
                return True
            if event.button() == Qt.MouseButton.RightButton:
                carry.cancel()
                logger.debug("[dnd-override] carry=active RightRelease -> cancel")
                return True
        if (
            event_type == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and event.key() == Qt.Key.Key_Escape
        ):
            carry.cancel()
            _cancel_drag_quiet(dnd_service)
            logger.debug("[dnd-override] carry=active Escape -> cancel (+drag)")
            return True
        if event_type in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.Enter,
            QEvent.Type.Leave,
        ):
            logger.debug("[dnd-override] carry=active %s -> swallow", event_type.name)
            return True

    return False

def route_global_keyboard_event(event_handler, watched_obj, event: QEvent) -> bool:
    event_type = event.type()
    if event_type not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        return False
    if _belongs_to_canvas(event_handler, watched_obj):
        if event_type == QEvent.Type.KeyPress:
            event_handler.canvas_keyboard_press_event_signal.emit(event)
        else:
            event_handler.canvas_keyboard_release_event_signal.emit(event)
        key_code, key_name = _kbd_key_fields(event)
        _log_kbd_route(
            event_handler,
            event,
            "CANVAS (watched=%s owns_widget=True key=%s %s)",
            type(watched_obj).__name__,
            key_code,
            key_name,
        )
        return True
    # A chord the ACTIVE TAB's shortcut binder installed is the tab's, not the
    # global handler's — even when the focused widget is not tab-owned (null
    # focus, a toolbar button, a foreign popup). Without this, Image Compare's
    # divider-visibility chord was swallowed here as an overlay-movement key
    # before the shortcut map could fire it — and that action then had to move
    # off the canvas family, because an action chord outranks a fixed key by
    # construction (tests/contracts/test_canvas_key_reservation.py).
    from events.app_event.keyboard import active_tab_shortcut_owns_event

    if active_tab_shortcut_owns_event(event):
        key_code, key_name = _kbd_key_fields(event)
        _log_kbd_route(
            event_handler,
            event,
            "TAB_SHORTCUT (watched=%s binder owns key=%s %s)",
            type(watched_obj).__name__,
            key_code,
            key_name,
        )
        return False
    if not event_handler.keyboard_handler.should_route_globally(event, watched_obj):
        key_code, key_name = _kbd_key_fields(event)
        _log_kbd_route(
            event_handler,
            event,
            "CONSUMED_BY_TAB (watched=%s key=%s %s should_route_globally=False)",
            type(watched_obj).__name__,
            key_code,
            key_name,
        )
        return False
    if event_type == QEvent.Type.KeyPress:
        event_handler.global_keyboard_press_event_signal.emit(event)
    else:
        event_handler.global_keyboard_release_event_signal.emit(event)
    key_code, key_name = _kbd_key_fields(event)
    _log_kbd_route(
        event_handler,
        event,
        "GLOBAL (watched=%s key=%s %s)",
        type(watched_obj).__name__,
        key_code,
        key_name,
    )
    return True
