"""Workspace-specific tab strip behavior."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QTabBar, QWidget

from sli_ui_toolkit.ui.inspector.spec import InspectSpec, SpecField  # noqa: E402
from sli_ui_toolkit.ui.widgets.composite.adaptive_tab_strip import (
    AdaptiveTabStrip,
    CloseButtonPolicy,
)
from sli_ui_toolkit.widgets import ThemedWidget
from ui.theming import try_resolve_theme_color


class WorkspaceTabStrip(ThemedWidget, AdaptiveTabStrip):
    """Adaptive tabs with browser-like close interactions.

    Eats mouse presses that land on a tab's close-button slot so
    ``_AdaptiveTabBar`` does not activate the tab on press while the close
    button is being clicked.  Without this, clicking the X on an inactive
    tab briefly switches to that tab (currentChanged on press) before the
    close is processed on release, flashing the closed tab's page for one
    frame.

    The strip paints its own background from the ``button.toggle.background.normal``
    token (QSS retired; the tab bar above it paints the same token).
    """

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("close_policy", CloseButtonPolicy.ALL)
        self._strip_bg_color = QColor()
        self._qdrag_drop_handler = None
        super().__init__(*args, **kwargs)
        # The container is not a declared navigation control (only tab_bar and
        # add_button are); StrongFocus from AdaptiveTabStrip makes clicks on
        # the empty stretch and Tab land on an unowned widget.
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._read_strip_color()
        self.tab_bar.installEventFilter(self)
        # QDrag delivery of tab-content paths (gallery cards, Multi Compare
        # slots). The tab bar is the real drop surface (deepest widget under
        # the cursor); the strip itself accepts too so padding around the bar
        # still routes. Mime gating lives in _has_path_drag_mime — only the
        # tab-content mime is ever claimed, so file/URL drags keep flowing to
        # the window-level overlay.
        try:
            self.setAcceptDrops(True)
        except Exception:
            pass
        try:
            self.tab_bar.setAcceptDrops(True)
        except Exception:
            pass

    def set_qdrag_drop_handler(self, handler) -> None:
        """Duck-typed QDrag drop hook for tab-content path delivery.

        *handler* is ``callable(event, receiving_widget) -> None`` and
        settles the event itself (accept/ignore); the router lives in
        ``ui.main_window.tab_strip_drop`` so this widget never imports
        store/registry code. Fail-open: None (or any non-callable) leaves
        the strip accepting nothing new — drops are ignored, never
        misdelivered.
        """
        try:
            self._qdrag_drop_handler = handler if callable(handler) else None
        except Exception:
            pass

    def set_tab_dwell_switch_handler(self, handler) -> None:
        """Browser-like dwell switch: holding a drag (QDrag or row-drag)
        over a tab for ``TAB_DWELL_SWITCH_MS`` activates that tab, so the
        drop can land on the tab's own content surface (grid/canvas) instead
        of the strip router. ``callable(index)``; None disables. The strip
        never resolves sessions itself — the installed hook does.
        """
        try:
            self._tab_dwell_switch_handler = handler if callable(handler) else None
        except Exception:
            pass

    def _has_path_drag_mime(self, mime) -> bool:
        """True when *mime* carries paths dragged out of tab content.

        The wire format is ``shared.drag_mime.WORKSPACE_TAB_PATHS_MIME`` —
        the one definition shared by the producers (gallery cards, Multi
        Compare slots) and the host router. Claiming it here keeps OS
        file/URL drags flowing to the window-level overlay. Lazy so
        construction never pays for the imports.
        """
        try:
            from shared.drag_mime import WORKSPACE_TAB_PATHS_MIME
        except Exception:
            return False
        try:
            return bool(
                mime is not None and mime.hasFormat(WORKSPACE_TAB_PATHS_MIME)
            )
        except Exception:
            return False

    def _handle_strip_drag_move(self, event, receiving_widget=None) -> bool:
        """Claim enter/move for tab-content path drags only; True = consumed.

        Also mirrors the drag hover onto the tab bar: QDrag suppresses
        mouseMoveEvents, so without this the hovered tab never highlights.
        Position always comes from the event (QCursor is frozen mid-drag).
        """
        try:
            if self._has_path_drag_mime(event.mimeData()):
                try:
                    self._update_drag_hover(event, receiving_widget)
                except Exception:
                    pass
                event.acceptProposedAction()
                return True
        except Exception:
            pass
        return False

    def _update_drag_hover(self, event, receiving_widget=None) -> int:
        """Highlight the tab under a QDrag path drag; returns hovered index."""
        try:
            bar = self.tab_bar
        except Exception:
            return -1
        if not hasattr(bar, "set_hover_from_global"):
            return -1
        try:
            pos = event.position()
            try:
                pos = pos.toPoint()
            except Exception:
                pass
            recv = receiving_widget if receiving_widget is not None else self
            bar_pos = pos
            if recv is not bar:
                try:
                    bar_pos = bar.mapFrom(recv, pos)
                except Exception:
                    return -1
            return self._apply_drag_hover(bar_pos, bar.mapToGlobal(bar_pos))
        except Exception:
            return -1

    def _apply_drag_hover(self, bar_pos, global_pos) -> int:
        """Set the tab-bar hover and arm its dwell timer (one path)."""
        try:
            bar = self.tab_bar
        except Exception:
            return -1
        if not hasattr(bar, "set_hover_from_global"):
            return -1
        try:
            pos = global_pos
            if hasattr(pos, "toPoint"):
                pos = pos.toPoint()
            bar.set_hover_from_global(pos)
            idx = bar.tabAt(bar_pos)
            if not bar.rect().contains(bar_pos):
                idx = -1
        except Exception:
            return -1
        return self._arm_dwell_for_hovered(idx)

    def set_drag_hover_from_global(self, global_pos) -> int:
        """Highlight the tab under an in-window path drag and arm dwell.

        Same hover + hold-to-open behaviour as the QDrag path (both go
        through ``_apply_drag_hover``); QDrag carries its own events while
        row drags and Image Carry flow through the app-wide mouse override.
        Returns the hovered tab index (-1 when off the bar).
        """
        try:
            bar = self.tab_bar
        except Exception:
            return -1
        if not hasattr(bar, "set_hover_from_global"):
            return -1
        try:
            pos = global_pos
            if hasattr(pos, "toPoint"):
                pos = pos.toPoint()
            bar_pos = bar.mapFromGlobal(pos)
        except Exception:
            return -1
        return self._apply_drag_hover(bar_pos, pos)

    def _arm_dwell_for_hovered(self, idx: int) -> int:
        try:
            self._arm_dwell_switch(idx)
        except Exception:
            pass
        return idx

    def clear_drag_hover(self) -> None:
        """Drop drag hover (and any armed dwell switch) for the row-drag path."""
        self._clear_drag_hover()

    #: Hold-to-open delay for a tab-content drag hovering a tab (browser parity).
    TAB_DWELL_SWITCH_MS = 700

    def _arm_dwell_switch(self, index: int) -> None:
        """(Re)start the dwell timer while hovering a non-current tab."""
        try:
            try:
                current = self.currentIndex()
            except Exception:
                current = -2
            if index < 0 or index == current:
                self._cancel_dwell_switch()
                return
            if getattr(self, "_dwell_index", -1) == index:
                return  # timer already running for this tab
            self._cancel_dwell_switch()
            self._dwell_index = index
            from PySide6.QtCore import QTimer

            QTimer.singleShot(
                self.TAB_DWELL_SWITCH_MS,
                lambda idx=index: self._fire_dwell_switch(idx),
            )
        except Exception:
            pass

    def _fire_dwell_switch(self, index: int) -> None:
        """Open the tab if the drag still hovers it after the dwell."""
        try:
            if getattr(self, "_dwell_index", -1) != index:
                return
            self._dwell_index = -1
            try:
                if index == self.currentIndex():
                    return
            except Exception:
                pass
            handler = getattr(self, "_tab_dwell_switch_handler", None)
            if callable(handler):
                handler(index)
        except Exception:
            pass

    def _cancel_dwell_switch(self) -> None:
        try:
            self._dwell_index = -1
        except Exception:
            pass

    def _clear_drag_hover(self) -> None:
        """Drop the drag hover highlight (far-offscreen point ⇒ index -1)."""
        from PySide6.QtCore import QPoint

        try:
            self._cancel_dwell_switch()
        except Exception:
            pass
        try:
            bar = self.tab_bar
            if hasattr(bar, "set_hover_from_global"):
                bar.set_hover_from_global(QPoint(-1000000, -1000000))
        except Exception:
            pass

    def _handle_strip_drop(self, event, receiving_widget=None) -> bool:
        """Delegate tab-content path drops to the router hook; True = consumed."""
        try:
            if not self._has_path_drag_mime(event.mimeData()):
                return False
        except Exception:
            return False
        handler = getattr(self, "_qdrag_drop_handler", None)
        if not callable(handler):
            try:
                event.ignore()
            except Exception:
                pass
            return True
        try:
            try:
                handler(event, receiving_widget if receiving_widget is not None else self)
            except TypeError:
                # Legacy single-arg hook.
                handler(event)
        except Exception:
            try:
                event.ignore()
            except Exception:
                pass
        return True

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        # Strip padding outside the tab bar (the bar itself is covered by the
        # eventFilter branch below).
        if self._handle_strip_drag_move(event, self):
            return
        try:
            super().dragEnterEvent(event)
        except Exception:
            try:
                event.ignore()
            except Exception:
                pass

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if self._handle_strip_drag_move(event, self):
            return
        try:
            super().dragMoveEvent(event)
        except Exception:
            try:
                event.ignore()
            except Exception:
                pass

    def dropEvent(self, event) -> None:  # noqa: N802
        if self._handle_strip_drop(event, self):
            try:
                self._clear_drag_hover()
            except Exception:
                pass
            return
        try:
            super().dropEvent(event)
        except Exception:
            try:
                event.ignore()
            except Exception:
                pass

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        try:
            self._clear_drag_hover()
        except Exception:
            pass
        try:
            super().dragLeaveEvent(event)
        except Exception:
            pass

    def _read_strip_color(self) -> None:
        try:
            resolved = try_resolve_theme_color(
                self._theme_manager, "surface.list"
            )
        except Exception:
            resolved = None
        if resolved is not None and resolved.isValid():
            self._strip_bg_color = QColor(resolved)
        else:
            self._strip_bg_color = QColor(self.palette().window().color())

    def on_theme_changed(self) -> None:
        self._read_strip_color()
        super().on_theme_changed()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._strip_bg_color)
        painter.end()

    def _close_slot_at(self, pos):
        index = self.tab_bar.tabAt(pos)
        if index < 0:
            return None, -1
        slot = self.tab_bar.tabButton(index, QTabBar.ButtonPosition.RightSide)
        if slot is None or not slot.isVisible():
            return None, -1
        slot_rect = slot.geometry()
        if slot_rect.contains(pos):
            return slot, index
        return None, -1

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self.tab_bar:
            try:
                _t = event.type()
            except Exception:
                _t = None
            # The tab bar is the real QDrag surface — claim tab-content
            # path drags here so they never fall through to the window
            # file-drop overlay; other mimes propagate untouched.
            if _t == QEvent.Type.DragEnter or _t == QEvent.Type.DragMove:
                if self._handle_strip_drag_move(event, self.tab_bar):
                    return True
            elif _t == QEvent.Type.Drop:
                if self._handle_strip_drop(event, self.tab_bar):
                    return True
            elif _t == QEvent.Type.DragLeave:
                try:
                    self._clear_drag_hover()
                except Exception:
                    pass
            if event.type() == QEvent.Type.MouseButtonRelease:
                if event.button() == Qt.MouseButton.MiddleButton:
                    index = self.tab_bar.tabAt(event.pos())
                    if index >= 0:
                        self.tabCloseRequested.emit(index)
                        event.accept()
                        return True
            if (
                event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
            ):
                _slot, idx = self._close_slot_at(event.pos())
                if idx >= 0:
                    # The painted close glyph is handled by the bar itself
                    # (press on the glyph sets its pressed state without
                    # activating the tab, release emits the click). Only the
                    # legacy real-widget close slot needs the press eaten so
                    # its child button owns the gesture.
                    if isinstance(_slot, QWidget):
                        event.accept()
                        return True
        return super().eventFilter(watched, event)


WorkspaceTabStrip.inspect_spec = InspectSpec(
    family="WorkspaceTabStrip",
    state=(
        SpecField("tab_count", lambda w: w.count()),
        SpecField("current_index", lambda w: w.currentIndex()),
    ),
    docs="docs/dev/widgets/workspace_tab_strip.md",
)