"""Single center for image drag / carry ghost previews and source chrome.

Every image-drag surface (AI Gallery card drag, Image Compare row drag,
Multi Compare slot drag, Image Carry/Move) showed its own preview: a
112-px gallery thumbnail + count badge, a grabbed list row or count-only
slot pill, a 112/160-px carry preview. This module owns the one look:

* fit the image into a square ``IMAGE_GHOST_EDGE`` box (aspect kept),
* add the blue count pill at the top-right when more than one image is
  dragged (single digit = circle, 10+ = capsule),
* neutral image placeholder when the bytes cannot be decoded, so a drag
  never disappears or falls back to a count-only box,
* one ghost placement policy (``IMAGE_GHOST_OPACITY``, window overlay
  scope, cursor hotspot at the preview center) shared by in-window ghosts,
  and QDrag hotspot coordinates for native drags,
* one managed source dimming effect (``IMAGE_GHOST_SOURCE_OPACITY``)
  shared by list rows, gallery cards and future image sources.

Callers keep only their domain source-order and drop/protocol logic.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QImageReader,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

from sli_ui_toolkit.managers import scaled_px, ui_font

from core.log_names import APP_LOGGER_NAME

logger = logging.getLogger(APP_LOGGER_NAME)

#: Preview edge in logical px, shared by every image drag/carry ghost.
IMAGE_GHOST_EDGE = 112
#: High-contrast count badge on any thumbnail (same as gallery cards).
IMAGE_GHOST_BADGE_COLOR = "#0096FF"
#: Opacity of the source item while a drag is in progress.
IMAGE_GHOST_SOURCE_OPACITY = 0.35
#: Opacity of every in-window image ghost widget (matches native QDrag previews).
IMAGE_GHOST_OPACITY = 1.0
#: Parent overlay scope for every in-window image ghost: the window host so
#: the ghost can cross the tab strip and hover workspace tabs.
IMAGE_GHOST_SCOPE = "window"

_DRAG_EFFECT_ATTR = "_image_ghost_drag_effect"


def image_ghost_hotspot(pixmap: QPixmap | None) -> QPointF:
    """Cursor anchor shared by every image ghost: the preview center."""
    try:
        return QPointF(float(pixmap.width()) / 2.0, float(pixmap.height()) / 2.0)
    except Exception:
        return QPointF()


def image_ghost_hotspot_point(pixmap: QPixmap | None) -> QPoint:
    """Integer anchor for ``QDrag.setHotSpot`` (floor of the center point)."""
    try:
        return QPoint(int(pixmap.width()) // 2, int(pixmap.height()) // 2)
    except Exception:
        return QPoint()


def create_image_ghost_service():
    """Create the shared in-window GhostService config for image ghosts."""
    from ui.widgets.drag_ghost_service import GhostService

    return GhostService(opacity=IMAGE_GHOST_OPACITY, scope=IMAGE_GHOST_SCOPE)


def show_image_ghost(ghost_service, pixmap: QPixmap, global_pos, *, anchor=None) -> bool:
    """Show *pixmap* on *ghost_service* at the shared center anchor."""
    try:
        return bool(
            ghost_service.show(
                pixmap,
                global_pos,
                anchor=anchor,
                hotspot=image_ghost_hotspot(pixmap),
            )
        )
    except Exception:
        return False


def _normalize_edge(edge: int) -> int:
    try:
        value = int(edge)
    except Exception:
        value = IMAGE_GHOST_EDGE
    return max(8, value)


def fit_image_ghost_preview(
    pixmap: QPixmap | None, *, edge: int = IMAGE_GHOST_EDGE
) -> QPixmap:
    """Scale *pixmap* to fit an ``edge`` box, keeping aspect ratio."""
    if pixmap is None:
        return QPixmap()
    try:
        if pixmap.isNull():
            return QPixmap()
        return pixmap.scaled(
            _normalize_edge(edge),
            _normalize_edge(edge),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    except Exception:
        return QPixmap()


def compose_image_ghost(
    base: QPixmap | None, count: int = 1, *, edge: int = IMAGE_GHOST_EDGE
) -> QPixmap | None:
    """Return the unified image ghost for *base* and *count* images.

    ``None`` for a null base mirrors the historical gallery helper contract;
    callers that need a guaranteed ghost use :func:`image_ghost_placeholder`
    or :func:`image_ghost_for_paths`.
    """
    scaled = fit_image_ghost_preview(base, edge=edge)
    if scaled.isNull():
        return None
    try:
        n = int(count or 0)
    except Exception:
        n = 0
    if n <= 1:
        return scaled

    # White on gallery-accent blue: max contrast for a small readout on any
    # thumbnail underneath. Single digit → circle; 10+ → capsule (so the
    # number fits). Right edge pinned half-outside the preview.
    font = ui_font(pixel_size=18, bold=True)
    badge_h = scaled_px(30)
    if len(str(n)) < 2:
        pill_w = badge_h
    else:
        pill_w = QFontMetrics(font).horizontalAdvance(str(n)) + scaled_px(20)
    badge_r = badge_h // 2
    overhang = badge_r
    out = QPixmap(scaled.width() + overhang, scaled.height() + badge_r)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    try:
        painter.drawPixmap(0, badge_r, scaled)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(IMAGE_GHOST_BADGE_COLOR))
        bx = scaled.width() + overhang - pill_w
        painter.drawRoundedRect(bx, 0, pill_w, badge_h, badge_r, badge_r)
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(
            bx,
            0,
            pill_w,
            badge_h,
            Qt.AlignmentFlag.AlignCenter,
            str(n),
        )
    finally:
        painter.end()
    return out


def image_ghost_placeholder(
    count: int = 1, *, edge: int = IMAGE_GHOST_EDGE
) -> QPixmap:
    """Neutral image placeholder used only when no source image decodes."""
    edge = _normalize_edge(edge)
    height = max(24, int(round(edge * 0.75)))
    base = QPixmap(edge, height)
    base.fill(Qt.GlobalColor.transparent)
    painter = QPainter(base)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = base.rect().adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, 8.0, 8.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(232, 234, 238))
        painter.drawPath(path)
        # Simple picture glyph: frame + sun + hills.
        inset = rect.adjusted(22, 16, -22, -16)
        painter.setPen(QColor(150, 156, 166))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(inset, 2.0, 2.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(150, 156, 166))
        sun_r = max(2, edge // 28)
        painter.drawEllipse(inset.left() + inset.width() // 4, inset.top() + inset.height() // 4, sun_r * 2, sun_r * 2)
        hill = QPainterPath()
        hill.moveTo(inset.left() + 2, inset.bottom() - 2)
        hill.lineTo(inset.left() + inset.width() // 2, inset.top() + inset.height() // 2)
        hill.lineTo(inset.right() - 2, inset.bottom() - 2)
        hill.closeSubpath()
        painter.drawPath(hill)
    finally:
        painter.end()
    composed = compose_image_ghost(base, count, edge=edge)
    return composed if composed is not None else base


def image_ghost_base_from_path(
    path: str | Path, *, edge: int = IMAGE_GHOST_EDGE
) -> QPixmap:
    """Decode *path* at preview size (QImageReader) with a QPixmap fallback."""
    edge = _normalize_edge(edge)
    path_str = str(path)
    try:
        reader = QImageReader(path_str)
        try:
            reader.setAutoTransform(True)
        except Exception:
            pass
        size = reader.size()
        if size.isValid() and max(size.width(), size.height()) > edge:
            reader.setScaledSize(
                size.scaled(
                    edge,
                    edge,
                    Qt.AspectRatioMode.KeepAspectRatio,
                )
            )
        image = reader.read()
        if not image.isNull():
            return QPixmap.fromImage(image)
    except Exception:
        pass
    try:
        pixmap = QPixmap(path_str)
        if not pixmap.isNull():
            return pixmap
    except Exception:
        pass
    return QPixmap()


def image_ghost_base_from_pixel_source(
    image, *, edge: int = IMAGE_GHOST_EDGE
) -> QPixmap:
    """QPixmap preview from a renderer pixel source (QImage/PIL/store)."""
    if image is None:
        return QPixmap()
    try:
        from engine.store.tiled_pixel_store import qimage_from_pixel_source

        qimg = qimage_from_pixel_source(image)
        if qimg is None or qimg.isNull():
            return QPixmap()
        return fit_image_ghost_preview(QPixmap.fromImage(qimg), edge=edge)
    except Exception:
        logger.debug("image_ghost_base_from_pixel_source failed", exc_info=True)
        return QPixmap()


def image_ghost_preview_for_path(
    path: str | Path, *, edge: int = IMAGE_GHOST_EDGE
) -> QPixmap:
    """Backward-compatible preview-only helper (fit to ``edge`` box)."""
    return fit_image_ghost_preview(
        image_ghost_base_from_path(path, edge=edge), edge=edge
    )


def image_ghost_preview_from_pixel_source(
    image, *, edge: int = IMAGE_GHOST_EDGE
) -> QPixmap:
    """Backward-compatible preview-only helper for pixel sources."""
    return fit_image_ghost_preview(
        image_ghost_base_from_pixel_source(image, edge=edge), edge=edge
    )


def image_ghost_for_path(
    path: str | Path, *, count: int = 1, edge: int = IMAGE_GHOST_EDGE
) -> QPixmap | None:
    base = image_ghost_base_from_path(path, edge=edge)
    if base.isNull():
        return None
    return compose_image_ghost(base, count, edge=edge)


def image_ghost_for_pixel_source(
    image, *, count: int = 1, edge: int = IMAGE_GHOST_EDGE
) -> QPixmap | None:
    base = image_ghost_base_from_pixel_source(image, edge=edge)
    if base.isNull():
        return None
    return compose_image_ghost(base, count, edge=edge)


def image_ghost_for_sources(
    paths,
    *,
    pixmap: QPixmap | None = None,
    image=None,
    count: int | None = None,
    edge: int = IMAGE_GHOST_EDGE,
) -> QPixmap:
    """Unified ghost from explicit pixmap / pixel source / path list.

    Precedence: explicit ``pixmap``, pixel ``image`` source, first decodable
    path in order, then the neutral placeholder. Every image drag/carry flow
    resolves its preview through this one function.
    """
    resolved = list(paths or [])
    n = max(1, len(resolved) if count is None else int(count))
    if pixmap is not None and not pixmap.isNull():
        composed = compose_image_ghost(pixmap, n, edge=edge)
        if composed is not None and not composed.isNull():
            return composed
    if image is not None:
        composed = image_ghost_for_pixel_source(image, count=n, edge=edge)
        if composed is not None and not composed.isNull():
            return composed
    for path in resolved:
        composed = image_ghost_for_path(path, count=n, edge=edge)
        if composed is not None and not composed.isNull():
            return composed
    return image_ghost_placeholder(n, edge=edge)


def image_ghost_for_paths(
    paths,
    *,
    count: int | None = None,
    edge: int = IMAGE_GHOST_EDGE,
) -> QPixmap:
    """Unified ghost for a path list: first decodable path, badge *count*."""
    return image_ghost_for_sources(paths, count=count, edge=edge)


def apply_source_dragging_visual(widget: QWidget | None, active: bool) -> None:
    """Set/clear the one managed dimming effect on a drag source widget."""
    if widget is None:
        return
    effect = getattr(widget, _DRAG_EFFECT_ATTR, None)
    if active:
        try:
            current = widget.graphicsEffect()
        except Exception:
            current = None
        if effect is None:
            if current is not None:
                return  # another owner already dims/effects this widget
            effect = QGraphicsOpacityEffect(widget)
            effect.setOpacity(IMAGE_GHOST_SOURCE_OPACITY)
            try:
                setattr(widget, _DRAG_EFFECT_ATTR, effect)
            except Exception:
                pass
        try:
            if widget.graphicsEffect() is not effect:
                widget.setGraphicsEffect(effect)
        except Exception:
            pass
        return
    if effect is not None:
        try:
            if widget.graphicsEffect() is effect:
                widget.setGraphicsEffect(None)
        except RuntimeError:
            pass
        except Exception:
            pass
        try:
            setattr(widget, _DRAG_EFFECT_ATTR, None)
        except Exception:
            pass


def set_drag_source_active(widget, active: bool, *, indices=None) -> None:
    """One call for every source's "being dragged" indicator.

    List panels/rows own a batch-aware ``set_batch_dragging_state`` or
    ``set_dragging_state`` contract; generic widgets (gallery cards, future
    panels) receive the shared opacity effect above. Never raises.
    """
    if widget is None:
        return
    active = bool(active)
    try:
        if indices is not None and hasattr(widget, "set_batch_dragging_state"):
            widget.set_batch_dragging_state(active, list(indices))
            return
        if hasattr(widget, "set_dragging_state"):
            widget.set_dragging_state(active)
            return
        apply_source_dragging_visual(widget, active)
    except RuntimeError:
        pass
    except Exception:
        logger.debug("set_drag_source_active failed for %r", type(widget).__name__, exc_info=True)
