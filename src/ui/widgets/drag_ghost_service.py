"""Unified in-window drag ghost lifecycle (image carry, row-drag, future flows).

Image flows build/place their ghosts through
``ui.widgets.image_ghost_center`` (preview composition, center hotspot,
window overlay scope and source dimming); this service owns only the
widget lifecycle: overlay parent resolution, widget creation, per-move
raise + ``ensure_visible``, and ``deleteLater`` cleanup. Delivery
semantics (click-to-deliver vs drop targets) stay entirely with callers —
this class never sees paths, slots, or targets.

Deliberately not QRhi and not QDrag: the ghost lives in a QWidget overlay
layer where an RHI texture cannot be cheaply composited, and these flows
are in-window only (no OS drop targets), so a real ``QDrag`` would buy
nothing.

``"window"`` is the default scope: parent to the window overlay host so
the ghost can cross the tab strip and hover workspace tabs. ``"content"``
remains an opt-in scope for a caller that explicitly needs clamping to
the content layer below the strip.
"""

from __future__ import annotations

import logging

import shiboken6 as sip
from PySide6.QtCore import QPoint, QPointF
from PySide6.QtGui import QPixmap
from ui.widgets.image_ghost_center import image_ghost_hotspot
from core.log_names import APP_LOGGER_NAME

logger = logging.getLogger(APP_LOGGER_NAME)

def hotspot_center(pixmap: QPixmap) -> QPointF:
    """Backward-compatible alias of image_ghost_center.image_ghost_hotspot."""
    return image_ghost_hotspot(pixmap)


def _resolve_parent(anchor, *, scope: str = "window"):
    """(parent_widget, overlay|None) for a ghost anchored at ``anchor``.

    ``scope="window"`` (default; every image flow) parents to the window
    overlay host, which includes the tab strip, so the ghost can cross tabs.
    ``scope="content"`` is an opt-in clamp to the content layer below the
    strip. Both fall back to the anchor's window (startup/test widgets
    without a layer), ``None`` when nothing can host (caller fails soft).
    """
    overlay = None
    try:
        if scope == "window":
            from shared_toolkit.ui.overlay_layer import get_overlay_layer

            overlay = get_overlay_layer(anchor)
        else:
            from shared_toolkit.ui.overlay_layer import get_content_overlay_layer

            overlay = get_content_overlay_layer(anchor)
    except Exception:
        overlay = None
    if overlay is not None:
        try:
            return overlay.host, overlay
        except Exception:
            pass
    try:
        window = anchor.window() if anchor is not None else None
    except Exception:
        window = None
    parent = window if window is not None else anchor
    return parent, None


class GhostService:
    """Owns one floating ghost widget: show → move* → hide. Never raises."""

    def __init__(self, *, opacity: float = 1.0, scope: str = "window"):
        self._opacity = max(0.0, min(1.0, float(opacity)))
        self._scope = "window" if scope == "window" else "content"
        self._widget = None
        self._layer = None
        self._hotspot = QPointF()

    @property
    def is_showing(self) -> bool:
        try:
            return self._widget is not None and bool(sip.isValid(self._widget))
        except Exception:
            return False

    def show(
        self,
        pixmap: QPixmap,
        global_pos,
        *,
        anchor=None,
        hotspot: QPointF | None = None,
    ) -> bool:
        """Show the ghost; ``False`` (no widget, no raise) on any failure."""
        try:
            self.hide()
        except Exception:
            pass
        try:
            if pixmap is None or pixmap.isNull():
                return False
            parent, overlay = _resolve_parent(anchor, scope=self._scope)
            if parent is None:
                return False
            from ui.widgets.drag_ghost_widget import DragGhostWidget

            widget = DragGhostWidget(parent)
            widget.set_pixmap(pixmap)
            widget.setOpacity(self._opacity)
            self._widget = widget
            self._layer = overlay
            self._hotspot = (
                QPointF(hotspot) if hotspot is not None
                else image_ghost_hotspot(pixmap)
            )
            self._place(global_pos)
            widget.show()
            widget.raise_()
            self._ensure_visible()
            return True
        except Exception as exc:
            logger.debug("GhostService.show failed: %s", exc)
            try:
                self.hide()
            except Exception:
                pass
            return False

    def move(self, global_pos) -> None:
        """Reposition at ``global_pos`` (QPoint or QPointF); no-op when hidden."""
        if not self.is_showing:
            return
        try:
            self._place(global_pos)
            self._widget.raise_()
            self._ensure_visible()
        except RuntimeError:
            pass
        except Exception as exc:
            logger.debug("GhostService.move failed: %s", exc)

    def hide(self) -> None:
        """Destroy the widget; safe to call anytime (idempotent)."""
        widget, self._widget = self._widget, None
        self._layer = None
        if widget is not None:
            try:
                if sip.isValid(widget):
                    widget.deleteLater()
            except RuntimeError:
                pass
            except Exception as exc:
                logger.debug("GhostService.hide failed: %s", exc)

    # -- internals --

    @staticmethod
    def _to_point(global_pos) -> QPoint:
        if isinstance(global_pos, QPoint):
            return global_pos
        try:
            return global_pos.toPoint()
        except Exception:
            pass
        try:
            return QPoint(int(global_pos.x()), int(global_pos.y()))
        except Exception:
            return QPoint()

    def _place(self, global_pos) -> None:
        top_left = self._to_point(global_pos) - self._hotspot.toPoint()
        self._widget.move(top_left)

    def _ensure_visible(self) -> None:
        layer = self._layer
        if layer is None or not self.is_showing:
            return
        try:
            layer.ensure_visible(self._widget)
        except RuntimeError:
            pass
