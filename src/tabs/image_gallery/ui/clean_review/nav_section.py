"""Clean Review (S3) keyboard navigation — three real rows, modal edge.

The overlay is a navigation **section** while it is visible, and the section is
a ``ToolbarRowsSection`` (``sli_ui_toolkit/ui/managers/navigation_sections.py``)
over the three rows the overlay already has, in visual top-to-bottom order:

============  =========================================================
row           controls (``owns`` = the row container)
============  =========================================================
header        close button (objectName clean_review_close, the header's
              only focusable control, so the row *is* that button —
              title/subtitle carry no focus; no inert container)
item strip    per-item Restore buttons (objectName clean_review_restore)
              and the informational more tile (clean_review_filmstrip_more)
action bar    Restore all, Cancel and Move (clean_review_restore_all,
              clean_review_cancel, clean_review_move)
============  =========================================================

``↑``/``↓`` cross rows, ``←``/``→`` step inside the current row (the toolkit
section's own row-local step), and Enter/Space are never claimed here — the
focused toolkit ``Button`` activates itself
(``widgets/buttons/events.py::_activate_via_keyboard`` → the same ``clicked``
path a mouse click takes). At the first/last row the vertical edge **wraps
inside the overlay** (``↑`` on the header hands the ring to the action bar,
``↓`` on the action bar back to the header) instead of yielding: a modal must
not walk the ring onto the gallery grid behind the veil. The toolkit
``NavigationManager``'s modal-edge consume stays the safety net for anything
the wrap does not claim.

The strip is rebuilt by ``populate.py`` on every repopulate (per-item
``↩ Restore``, a triage flip, a reopen), so :func:`rows` re-reads the current
containers on every call — it never caches a widget list. A rebuild that drops
the focused widget hands the ring back to the strip
(:func:`restore_after_rebuild`).

``extra_keys`` stays empty on purpose: ``←``/``→`` are not intercepted by the
manager and are re-delivered to the section by the overlay's own
``keyPressEvent``. That is the same row step — the section is still the single
owner — and it keeps the legacy modal contract (the manager only sees arrows,
Tab/Backtab and ``extra_keys`` for this section).

Register/unregister ride the overlay's show/close lifecycle
(``clean_review/__init__.py``: registration at the end of ``show_for`` after
``show_overlay()``; unregistration first thing in every close path — ``hide``,
``hideEvent``, ``closeEvent``). Both are idempotent and fail-open. The close
path hands the ring back to the widget that opened S3
(:func:`remember_opener` / :func:`restore_opener_focus`, the Quick Look
``focus_restore`` idiom), so a keyboard reader does not land back at the
window's first focusable widget.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QWidget

from sli_ui_toolkit.managers import NavigationManager, ToolbarRowsSection
from sli_ui_toolkit.ui.managers.nav_graph import focus_reason

#: Overlay attribute holding the registered section (idempotent register).
SECTION_ATTR = "_clean_review_nav_section"

#: Overlay attribute holding the widget that opened S3 (return-focus half).
OPENER_ATTR = "_clean_review_opener"

#: Overlay attribute disarming the return-focus until the next open.
RESTORED_ATTR = "_clean_review_focus_restored"


def rows(overlay) -> list:
    """The overlay's navigable rows, top to bottom — re-read, never cached.

    ``_strip_row`` is replaced by every ``populate`` (the old strip is
    destroyed), so a cached list would point at deleted widgets after the
    first per-item restore.
    """
    return [
        getattr(overlay, "_close_btn", None),
        getattr(overlay, "_strip_row", None),
        getattr(overlay, "_action_bar", None),
    ]


def focused_widget(overlay):
    """The focus widget of the overlay's window, or ``None``.

    ``QApplication.focusWidget()`` reports ``None`` while the window is not
    OS-active (the control channel drives the app that way), so ask the
    overlay's own window first — the Quick Look ``focused_widget`` idiom.
    """
    try:
        focused = overlay.focusWidget()
        if focused is not None:
            return focused
    except Exception:
        pass
    try:
        return QApplication.focusWidget()
    except Exception:
        return None


def layer_regions(overlay):
    """Canonical navigation regions for S3's header / strip / action rows."""
    from core.nav_surfaces import controls_for_container
    from sli_ui_toolkit.managers import NavigationRegion

    def _rows():
        from sli_ui_toolkit.managers import ControlCapability, NavigationControl

        result = []
        close_btn = getattr(overlay, "_close_btn", None)
        strip_row = getattr(overlay, "_strip_row", None)
        action_bar = getattr(overlay, "_action_bar", None)

        def _close_caret(key: int) -> bool:
            key_int = int(key)
            if key_int not in (int(Qt.Key.Key_Left), int(Qt.Key.Key_Right)):
                return False
            controls = controls_for_container(strip_row) if strip_row is not None else []
            if not controls:
                return False
            target = controls[0].widget if key_int == int(Qt.Key.Key_Right) else controls[-1].widget
            try:
                target.setFocus(focus_reason())
                return True
            except Exception:
                return False

        if close_btn is not None and close_btn.isVisible():
            result.append(
                [
                    NavigationControl(
                        close_btn,
                        capabilities={ControlCapability.CARET},
                        on_caret=_close_caret,
                    )
                ]
            )
        if strip_row is not None and strip_row.isVisible():
            controls = controls_for_container(strip_row)
            if controls:
                result.append(controls)
        if action_bar is not None and action_bar.isVisible():
            controls = controls_for_container(action_bar)
            if controls:
                result.append(controls)
        return result

    return (
        NavigationRegion(
            layout="rows",
            id="clean-review",
            rows=_rows,
            edges={
                "up": "wrap",
                "down": "wrap",
                "left": "consume",
                "right": "consume",
            },
        ),
    )


def _nav_layer(overlay):
    node = getattr(overlay, "_navigation_layer", None)
    if node is not None:
        return node
    try:
        from sli_ui_toolkit.managers import NavigationManager

        for layer in NavigationManager.get_instance().layers:
            if layer.owner is overlay:
                return layer
    except Exception:
        pass
    return None


def section_of(overlay):
    """The canonical layer for *overlay* while visible, or ``None``."""
    return _nav_layer(overlay) if getattr(overlay, SECTION_ATTR, None) is not None else None


def focus_strip(overlay) -> bool:
    strip_row = getattr(overlay, "_strip_row", None)
    if strip_row is not None:
        from core.nav_surfaces import controls_for_container

        controls = controls_for_container(strip_row)
        if controls:
            try:
                controls[0].widget.setFocus(focus_reason())
                return True
            except Exception:
                pass
    close_btn = getattr(overlay, "_close_btn", None)
    if close_btn is not None:
        try:
            close_btn.setFocus(focus_reason())
            return True
        except Exception:
            pass
    return False


def remember_opener(overlay) -> None:
    """Remember who opened S3 and re-arm the close-time return-focus.

    The opener is captured as a widget (S3 opens from a toolbar action or a
    card that stays alive for the overlay's lifetime). A focus already inside
    another in-window overlay (S3 re-shown after Quick Look closes) is not an
    opener — the original one is kept, but the restore is still re-armed for
    the next close.
    """
    try:
        setattr(overlay, RESTORED_ATTR, False)
    except Exception:
        return
    opener = focused_widget(overlay)
    if opener is None or opener is overlay:
        return
    try:
        if overlay.isAncestorOf(opener):
            return
    except Exception:
        return
    if _inside_other_overlay(opener, overlay):
        return
    try:
        setattr(overlay, OPENER_ATTR, opener)
    except Exception:
        pass


def _inside_other_overlay(widget, overlay) -> bool:
    """True when *widget* lives inside a different ``TopLevelInWindowOverlay``."""
    try:
        from sli_ui_toolkit.widgets import TopLevelInWindowOverlay
    except Exception:
        return False
    node = widget
    while node is not None:
        try:
            if node is not overlay and isinstance(node, TopLevelInWindowOverlay):
                return True
            node = node.parentWidget()
        except Exception:
            return False
    return False


def restore_opener_focus(overlay) -> bool:
    """Hand the keyboard cursor back to the opener. Once per open."""
    try:
        if bool(getattr(overlay, RESTORED_ATTR, False)):
            return False
        setattr(overlay, RESTORED_ATTR, True)
    except Exception:
        return False
    opener = getattr(overlay, OPENER_ATTR, None)
    if opener is None:
        return False
    # A hand-off close (S3 hides because a card opened Quick Look) leaves the
    # ring to the overlay that just took it — restoring here would pull focus
    # back out of Quick Look (the overlay sets ``_ql_return`` before hiding).
    if getattr(overlay, "_ql_return", None) is not None:
        return False
    try:
        if not opener.isVisible() or not opener.isEnabled():
            return False
        opener.setFocus(focus_reason())
        return True
    except Exception:
        return False


def restore_after_rebuild(overlay) -> bool:
    """Keep the ring inside S3 after ``populate`` replaced the strip.

    A rebuild destroys the focused ``↩ Restore`` button, which would leave the
    ring on the bare overlay — and a bare-overlay arrow is consumed at the
    modal edge without moving anything. Only rescues a LOST ring: a user who
    has meanwhile moved to the header or action bar stays there.
    """
    if section_of(overlay) is None:
        return False
    try:
        if not overlay.isVisible():
            return False
    except Exception:
        return False
    focused = focused_widget(overlay)
    if focused is not None and focused is not overlay:
        return False
    return focus_strip(overlay)


def register(overlay) -> None:
    """Mark the overlay visible to navigation and focus its header close."""
    if overlay is None:
        return
    setattr(overlay, SECTION_ATTR, True)
    close_btn = getattr(overlay, "_close_btn", None)
    if close_btn is not None:
        try:
            close_btn.setFocus(focus_reason())
        except Exception:
            pass
    QTimer.singleShot(0, lambda: _enter_if_unfocused(overlay))


def _enter_if_unfocused(overlay) -> None:
    if section_of(overlay) is None:
        return
    focused = focused_widget(overlay)
    if focused is None or focused is overlay:
        close_btn = getattr(overlay, "_close_btn", None)
        try:
            if close_btn is not None:
                close_btn.setFocus(focus_reason())
        except Exception:
            pass


def unregister(overlay) -> None:
    """Drop the marker and restore the opener (idempotent, fail-open)."""
    if overlay is None:
        return
    try:
        setattr(overlay, SECTION_ATTR, None)
    except Exception:
        pass
    restore_opener_focus(overlay)


__all__ = [
    "OPENER_ATTR",
    "RESTORED_ATTR",
    "SECTION_ATTR",
    "focused_widget",
    "register",
    "remember_opener",
    "restore_after_rebuild",
    "restore_opener_focus",
    "rows",
    "section_of",
    "unregister",
]
