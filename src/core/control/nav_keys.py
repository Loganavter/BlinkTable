"""Key delivery through the app's own keyboard navigation (write side).

A key the *user* presses reaches the window that holds OS focus and then travels
through the app's own filters, where the toolkit ``NavigationManager`` routes
canonical layers/regions/controls and each surface's ``keyPressEvent`` decides
what it means. ``press_keys`` does none of that: it aims one event at one
widget (right for a canvas, whose shortcuts are not in the focus chain), so
"the key reached the control" and "the key went nowhere" look identical to a
client.

This module is the write half: it delivers keys the way the running app receives
a real press and reports what happened, per key. It also owns the direct
one-widget path (``press_keys_into``), because the rule that decides whether a
key can reach the app at all — the window must hold OS focus — is the same one
both paths need.

* the anchor is the widget a user's key would reach — the window's focus widget,
  or the element named by ``anchor`` (focused first, with the app's own
  focus-reason policy, so the keyboard ring behaves as it would for a human);
* the **window** is the anchor's own top-level window, not always the main one:
  a dialog (Settings, Help) declares its own base surface and keeps its own
  focus chain, so measuring its routing requires driving *its* window
  (``window_source`` in the result says which one was driven);
* the window is made OS-active first (``activated`` in the result): an inactive
  window receives no keys from a real keyboard at all, and the manager's filter
  is inert without that;
* every step reports the layer that took the key — ``section:<region-id>`` (the
  historical wire label for the canonical region/layer that acted), ``focus``
  (Qt moved focus, no declared region), ``surface`` (the widget/surface's own
  handler took it without moving focus), ``unhandled`` (the key was lost) — plus
  Qt's own ``accepted`` bit and the focus/owner change.

The model being measured is described in :mod:`core.control.nav_state`.
Live-only, GUI-thread only.
"""

from __future__ import annotations

import warnings
from typing import Any

from PySide6.QtCore import QEvent, QEventLoop, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QWidget

from .discovery import MethodError, parse_key_sequence
from .elements.inventory import Element
from .elements.resolve import focus_target, key_target, resolve_element
from .nav_state import element_map, focus_widget, nav_manager, owner_of, widget_row


def _alive(widget: Any) -> bool:
    """True while *widget* is a live Qt object (shiboken validity guard)."""
    if widget is None:
        return False
    try:
        import shiboken6

        return bool(shiboken6.isValid(widget))
    except Exception:
        return True


def _surviving_focus(window: Any, app: Any = None) -> QWidget | None:
    """Focus on *window*, or on the active/main window when *window* was destroyed.

    A key can legitimately close and delete the window it was delivered to
    (Escape closing a dialog with WA_DeleteOnClose); reading focus from the dead
    window afterwards raised RuntimeError. Fall back to the still-live active
    window and finally QApplication.focusWidget().
    """
    inst = app if app is not None else QApplication.instance()
    active = None
    if inst is not None:
        try:
            active = inst.activeWindow()
        except Exception:
            active = None
    for candidate in (window, active):
        if not isinstance(candidate, QWidget) or not _alive(candidate):
            continue
        try:
            child = candidate.focusWidget()
        except RuntimeError:
            child = None
        if isinstance(child, QWidget) and _alive(child):
            return child
    try:
        focus = QApplication.focusWidget()
    except Exception:
        focus = None
    return focus if isinstance(focus, QWidget) and _alive(focus) else None


def _activate_window(app: Any, window: Any) -> bool:
    """Make the app believe *window* holds OS focus — what a user's key implies.

    A real key can only reach the active window; the control channel drives an
    app that may be in the background, where Qt reports no focus widget and the
    navigation manager's filter goes inert (its KeyPress branch returns early on
    ``QApplication.focusWidget() is None``). ``QApplication.setActiveWindow`` is
    the only in-process seam that flips that (deprecated, still the documented
    one); when it is unavailable the honest ``activated: false`` stays in the
    result, because then a real keyboard could not reach the app either.
    """
    inst = app if app is not None else QApplication.instance()
    if not isinstance(window, QWidget) or inst is None:
        return False
    if hasattr(QApplication, "setActiveWindow"):
        try:
            with warnings.catch_warnings():
                # Deprecated in Qt, but the only in-process seam for this.
                warnings.simplefilter("ignore", DeprecationWarning)
                QApplication.setActiveWindow(window)
        except Exception:
            pass
    try:
        # Guard, never a bare kick: an xdg-activation on an already-active
        # window costs a frame of busy-cursor feedback (contract
        # tests/contracts/test_no_unconditional_activation.py).
        if not window.isActiveWindow():
            window.activateWindow()
    except Exception:
        pass
    try:
        inst.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
    except Exception:
        pass
    try:
        return QApplication.focusWidget() is not None
    except Exception:
        return False


def activate_window_for_keys(app: Any, window: Any) -> tuple[bool, Any]:
    """Make *window* OS-active and report ``(activated_now, active_window)``.

    A real key only reaches the OS-active window: Qt accepts an event injected
    at a background window, the window system drops it, and the caller reads
    "delivered" for a key nobody saw (complaint mcp-c-015, live 2026-10-22 —
    ``press_keys {"keys": "ctrl+shift+p"}`` answered ``ok`` on a display without
    a window manager until the window was focused by hand, which cost a
    shortcut sweep two false "dead chord" verdicts). Activation is the same
    seam ``nav_key`` uses (``_activate_window``), not a second mechanism.

    *activated_now* says this call had to bring the window forward (``False``:
    it already held focus, nothing moved), so a client can see that a sweep
    changed the desktop; ``None`` for *active_window* is the honest "this key
    would go nowhere" state.
    """
    inst = app if app is not None else QApplication.instance()
    already = False
    if isinstance(window, QWidget):
        try:
            already = bool(window.isActiveWindow())
        except Exception:
            already = False
    _activate_window(app, window)
    try:
        active = inst.activeWindow() if inst is not None else None
    except Exception:
        active = None
    if not isinstance(active, QWidget):
        active = None
    return (active is not None and not already), active


def press_keys_into(
    *, registry: Any, app: Any, window: Any, keys: str | None, target_id: Any = None
) -> dict[str, Any]:
    """Type *keys* into one widget and say whether the window could take them.

    ``target_id`` (an id from ``ui_elements``) aims them at that widget — a
    canvas is not in the window's focus chain, so keys aimed at the focus widget
    never reach it. Without one the window's focus widget receives them.

    The window the widget lives in is made OS-active first, with the same seam
    ``nav_key`` uses; when the app still reports no active window the call
    **refuses** instead of answering ``ok``: Qt accepts an injected key at a
    background window and the window system drops it, so ``ok`` was read as a
    dead chord in a shortcut sweep (complaint mcp-c-015, live 2026-10-22 —
    ``press_keys {"keys": "ctrl+shift+p"}`` answered ``ok`` and no Find Action
    window appeared until ``xdotool windowfocus <main>``). *activated* says
    this call had to bring the window forward; *focus_is_ours* says the key
    went to the window that holds OS focus — the two fields ``nav_key`` reports
    for the same question.
    """
    from PySide6.QtTest import QTest

    sequence = parse_key_sequence(keys)
    target = key_target(registry, target_id, fallback=focus_target(app, window))
    if target is None:
        raise MethodError(
            "no live window to receive keys",
            "focus a window first (e.g. run_action platform.settings)",
        )
    window = target.window() if isinstance(target, QWidget) else window
    activated, active_window = activate_window_for_keys(app, window)
    if active_window is None:
        raise MethodError(
            "the app window is not the OS-active window, so the key would be dropped",
            "activate it first (xdotool windowfocus <window-id>, or focus it in your "
            "window manager), then retry; nav_key reports the same state as "
            "activated=false",
        )
    for key, modifiers, _label in sequence:
        QTest.keyClick(target, key, modifiers)
    return {
        "pressed": [label for _key, _mods, label in sequence],
        "count": len(sequence),
        "target": type(target).__name__,
        "activated": activated,
        "focus_is_ours": active_window is window,
    }


def _anchor_window(element: Element | None, fallback: Any) -> tuple[Any, str]:
    """The window a key aimed at *element* must be measured in.

    A dialog is its own top-level window: its base surface and regions are
    declared against it and its focus chain is its own. Delivering to the
    injected main window instead made a dialog-anchored key report the *main*
    window's region (live 2026-10-20: a Down anchored at the Settings dialog's
    keyboard-page filter was handled by the main window's session-picker
    region, so the routing half of ``spec.nav.coverage`` could not be measured
    on a dialog).

    Returns ``(window, source)`` where ``source`` is ``"anchor"`` (the anchor's
    own top-level), ``"main"`` (no anchor — the historical delivery target) or
    ``"main-fallback"`` (an anchor whose top-level window vanished mid-call).
    """
    if element is None:
        return fallback, "main"
    try:
        top = element.widget.window()
    except Exception:
        top = None
    if isinstance(top, QWidget):
        return top, "anchor"
    return fallback, "main-fallback"


def _focus_anchor(
    *, app: Any, window: Any, element: Element | None, manager
) -> tuple[QWidget | None, bool]:
    """Where a user's key would land; *element* (already resolved) is focused first.

    Returns ``(widget, focused_by_us)``.
    """
    if element is not None:
        reason = Qt.FocusReason.OtherFocusReason
        try:
            if manager is not None:
                reason = manager.current_focus_reason()
        except Exception:
            pass
        try:
            element.widget.setFocus(reason)
        except Exception as exc:
            raise MethodError(
                f"could not focus {element.id!r}: {exc}",
                "the element may not accept keyboard focus (check its focus policy)",
            )
        if app is not None:
            try:
                app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
            except Exception:
                pass
        return element.widget, True
    focused = focus_widget(window)
    if focused is not None:
        return focused, False
    try:
        if manager is not None:
            last = manager.last_keyboard_focus()
            if last is not None:
                return last, False
    except Exception:
        pass
    return (window if isinstance(window, QWidget) else None), False


def _snapshot(
    manager, elements: dict[int, Element], window: Any, *, accepted: bool = False
) -> dict[str, Any]:
    focus = _surviving_focus(window)
    last = None
    try:
        last = manager.last_keyboard_focus() if manager is not None else None
    except Exception:
        last = None
    return {
        "focus": focus,
        "focus_row": widget_row(focus, elements, manager) if _alive(focus) else None,
        "last_keyboard_focus": last,
        "owner": owner_of(manager, focus) if _alive(focus) else None,
        "accepted": bool(accepted),
    }


def _verdict(before: dict[str, Any], after: dict[str, Any]) -> str:
    """Which layer took the key — derived, never guessed.

    ``section:<region-id>`` — a canonical declared region acted (the owning
    region id changed, or the keyboard-granted widget moved through the
    manager's row walk; the prefix is the wire label kept for compatibility);
    ``focus`` — Qt moved focus without a declared region (Qt's own traversal);
    ``surface`` — the receiving widget/surface accepted the key without a focus
    change (its own ``keyPressEvent`` ran: a button activating on Enter);
    ``unhandled`` — the key was ignored and nothing changed, i.e. a real key
    here would be lost.
    """
    if after["owner"] != before["owner"]:
        return f"section:{after['owner'] or before['owner'] or 'none'}"
    moved = after["last_keyboard_focus"] is not before["last_keyboard_focus"]
    if moved and after["owner"]:
        return f"section:{after['owner']}"
    if after["focus"] is not before["focus"] or moved:
        return "focus"  # Qt moved focus, yet no section owns either end
    if after.get("accepted"):
        return "surface"
    return "unhandled"


def _latest_key_trace(manager, since_seq: int | None) -> dict[str, Any] | None:
    """Latest canonical key trace produced after *since_seq*, or ``None``."""
    if manager is None or since_seq is None:
        return None
    try:
        traces = manager.navigation_traces(limit=50, since_seq=since_seq)
    except Exception:
        return None
    keys = [t for t in traces if isinstance(t, dict) and t.get("kind") == "key"]
    return keys[-1] if keys else None

def _last_trace_seq(manager) -> int | None:
    try: return int(manager.last_trace_seq()) if manager is not None else None
    except Exception: return None


def deliver_nav_keys(
    *,
    registry: Any,
    app: Any,
    window: Any,
    keys: str | None,
    element_id: str | None = None,
) -> dict[str, Any]:
    """Send *keys* the way the running app receives a real key press.

    The event goes to the widget that holds what a user's key would reach — the
    window's focus widget (or the element named by ``element_id``, which is
    focused first) — and travels through the app's own event filters, so
    ``NavigationManager``'s canonical layers/regions and each surface's
    ``keyPressEvent`` take part in the decision exactly as they do for a human.
    Nothing is aimed at a single widget behind the routing (that is
    ``press_keys target=``).

    An anchored key is delivered to the anchor's **own** top-level window (a
    dialog has its own base surface and focus chain); ``window_source`` in the
    result says which window was driven — ``"anchor"``, ``"main"`` (no anchor:
    the historical target) or ``"main-fallback"`` (the anchor's window vanished).
    """
    sequence = parse_key_sequence(keys)
    manager = nav_manager()
    elements = element_map(registry)
    # Resolve first: an id from another process/instance must fail exactly as it
    # always has, rather than falling back to the main window.
    element = resolve_element(registry, element_id) if element_id else None
    window, window_source = _anchor_window(element, window)
    activated = _activate_window(app, window)
    anchor, focused_by_us = _focus_anchor(
        app=app,
        window=window,
        element=element,
        manager=manager,
    )
    if anchor is None:
        raise MethodError(
            "no live widget to receive keys",
            "focus a window first (e.g. open a tab), then retry",
        )
    anchor_row = widget_row(anchor, elements, manager) if _alive(anchor) else None
    steps: list[dict[str, Any]] = []
    for key, modifiers, label in sequence:
        before = _snapshot(manager, elements, window)
        delivered_row = widget_row(anchor, elements, manager) if _alive(anchor) else None
        trace_seq = _last_trace_seq(manager)
        press = QKeyEvent(QEvent.Type.KeyPress, key, modifiers)
        try:
            QApplication.sendEvent(anchor, press)
            if _alive(anchor):
                QApplication.sendEvent(anchor, QKeyEvent(QEvent.Type.KeyRelease, key, modifiers))
        except Exception as exc:
            raise MethodError(
                f"could not deliver {label!r}: {exc}",
                "the live window may be shutting down",
            )
        if app is not None:
            try:
                app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
            except Exception:
                pass
        # ``isAccepted`` is Qt's own "a handler took this key" bit — the only
        # way to see a surface's own keyPressEvent act without moving focus
        # (an overlay walking its series, a button activating on Enter).
        accepted = bool(press.isAccepted())
        after = _snapshot(manager, elements, window, accepted=accepted)
        steps.append(
            {
                "key": label,
                "delivered_to": delivered_row,
                "handled": _verdict(before, after),
                "accepted": after["accepted"],
                "focus_before": before["focus_row"],
                "focus_after": after["focus_row"],
                "owner_before": before["owner"],
                "owner_after": after["owner"],
                "window_closed": not _alive(window),
                "trace": _latest_key_trace(manager, trace_seq),
            }
        )
    window_alive = _alive(window)
    focus = _surviving_focus(window, app)
    return {
        "source": "live",
        "keys": [label for _key, _mods, label in sequence],
        "count": len(sequence),
        "anchor": anchor_row,
        # Which window was driven, and why that one — a dialog-anchored key must
        # be readable as the dialog's, not silently the main window's.
        "window": widget_row(window, elements, manager) if window_alive else None,
        "window_source": window_source,
        "closed": not window_alive,
        "activated": activated,
        "focus_is_ours": focused_by_us,
        "focus_after": widget_row(focus, elements, manager) if _alive(focus) else None,
        "steps": steps,
    }


class NavMethodsMixin:
    """``ui_nav_state`` / ``nav_key`` / ``nav_hit_test``, mixed into ``ControlHandlers``."""

    def ui_nav_state(self, params: dict[str, Any]) -> dict[str, Any]:
        from .nav_state import nav_state_payload

        return nav_state_payload(
            registry=self._registry(), app=getattr(self, "_app", None),  # type: ignore[attr-defined]
            window=getattr(self, "_window", None), traces=_parse_traces(params.get("traces")),
        )

    def nav_key(self, params: dict[str, Any]) -> dict[str, Any]:
        return deliver_nav_keys(
            registry=self._registry(), app=getattr(self, "_app", None),  # type: ignore[attr-defined]
            window=getattr(self, "_window", None), keys=params.get("keys"),
            element_id=params.get("anchor") or params.get("from") or params.get("element_id"),
        )

    def nav_hit_test(self, params: dict[str, Any]) -> dict[str, Any]:
        from .nav_state import nav_hit_test_payload

        try:
            return nav_hit_test_payload(
                registry=self._registry(), app=getattr(self, "_app", None),  # type: ignore[attr-defined]
                window=getattr(self, "_window", None), point=params.get("point"),
            )
        except ValueError as exc:
            raise MethodError(
                str(exc), "pass point as [x, y], {'x': x, 'y': y} or 'x,y' in global coords"
            ) from None


def _parse_traces(raw: Any) -> int:
    """Parse and clamp ``ui_nav_state {traces}`` to 0..100 (MethodError on junk)."""
    hint = "pass traces=5 for the five most recent traces"
    if raw is None:
        return 0
    if isinstance(raw, bool):
        raise MethodError("ui_nav_state traces must be an integer between 0 and 100", hint)
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, float) and raw.is_integer():
        value = int(raw)
    elif isinstance(raw, str):
        try: value = int(raw.strip())
        except ValueError:
            raise MethodError(f"ui_nav_state traces must be an integer, got {raw!r}", hint) from None
    elif isinstance(raw, float):
        raise MethodError("ui_nav_state traces must be an integer between 0 and 100", hint)
    else:
        raise MethodError(f"ui_nav_state traces must be an integer, got {raw!r}", hint)
    return max(0, min(100, value))

__all__ = [
    "NavMethodsMixin",
    "activate_window_for_keys",
    "deliver_nav_keys",
    "press_keys_into",
]
