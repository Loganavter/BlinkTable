"""Move an image under the cursor (DragGhost) for delivery to another tab.

Path-based Move gesture. Presentation is owned by
``ui.widgets.image_ghost_center``; workspace-tab interaction (hover highlight,
dwell switch, drop-back and session switch) by ``ui.main_window.tab_strip_drop``;
and registered in-window drop targets by ``events.drag_drop_handler`` — the same
shared owners used by row-drag and QDrag. This module only owns gesture
lifecycle (arming and cursor tracking).
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, QPoint
from PySide6.QtGui import QCursor, QPixmap
from PySide6.QtWidgets import QApplication
from core.log_names import APP_LOGGER_NAME

logger = logging.getLogger(APP_LOGGER_NAME)

_PREVIEW_WIDTH = 112


class ImageCarryService(QObject):
    _instance: "ImageCarryService | None" = None

    @classmethod
    def get_instance(cls) -> "ImageCarryService":
        if cls._instance is None:
            raise RuntimeError(
                "ImageCarryService has not been initialized. "
                "Call ImageCarryService(store, parent) once during compose."
            )
        return cls._instance

    def __init__(self, store, parent=None):
        if ImageCarryService._instance is not None:
            raise RuntimeError("ImageCarryService is a singleton; use get_instance().")
        super().__init__(parent)
        ImageCarryService._instance = self
        self.store = store
        self.main_window = parent
        self._active = False
        self._armed = False
        self._arm_origin = QPoint()
        self._paths: list[Path] = []
        self._source_session_id: str | None = None
        from ui.widgets.image_ghost_center import create_image_ghost_service

        # Shared image-ghost look: center hotspot, window scope, opacity 1.0.
        self._ghost = create_image_ghost_service()

    def is_active(self) -> bool:
        return self._active

    def begin(
        self,
        paths: list[str | Path],
        *,
        pixmap: QPixmap | None = None,
        image=None,
    ) -> bool:
        """Start Move mode. Returns False if paths/preview are unusable."""
        if self._active:
            self.cancel()

        resolved = [Path(p) for p in paths if p]
        resolved = [p for p in resolved if p.is_file()]
        if not resolved:
            logger.warning("ImageCarryService.begin: no existing file paths")
            return False

        from ui.widgets.image_ghost_center import (
            image_ghost_for_sources,
            show_image_ghost,
        )

        preview = image_ghost_for_sources(
            resolved, pixmap=pixmap, image=image, count=len(resolved)
        )
        if preview is None or preview.isNull():
            logger.warning("ImageCarryService.begin: could not build preview")
            return False

        try:
            from events.drag_drop_handler import DragAndDropService

            dnd = DragAndDropService.get_instance()
            if dnd.is_dragging():
                dnd.cancel_drag()
        except Exception:
            pass

        self._paths = resolved
        self._active = True
        self._armed = False
        cursor = QCursor.pos()
        self._arm_origin = QPoint(cursor)
        if not show_image_ghost(
            self._ghost, preview, cursor, anchor=self.main_window
        ):
            self._active = False
            self._paths = []
            return False
        try:
            self._source_session_id = getattr(
                getattr(self.store, "workspace", None),
                "active_session_id",
                None,
            )
        except Exception:
            self._source_session_id = None
        return True

    def update_position(self, event) -> None:
        if not self._active:
            return
        global_pos_f = event.globalPosition()
        global_pos = global_pos_f.toPoint()
        if not self._armed:
            delta = global_pos - self._arm_origin
            threshold = QApplication.startDragDistance()
            if delta.manhattanLength() >= threshold:
                self._armed = True
        self._ghost.move(global_pos)
        from ui.main_window.tab_strip_drop import update_drag_tab_hover

        update_drag_tab_hover(self.main_window, global_pos_f)
        self._update_registered_target(global_pos_f)

    def finish(self, event) -> None:
        if not self._active:
            return
        # Swallow the mouse-release that closes the context menu so we do not
        # immediately drop onto the canvas under the menu.
        if not self._armed:
            return
        delivered = self._try_deliver(event.globalPosition())
        if delivered:
            self._cleanup()
        # Non-target click keeps the ghost so the user can try again.

    def cancel(self) -> None:
        if not self._active:
            return
        self._cleanup()

    def _drop_payload(self) -> dict:
        return {"paths": list(self._paths)}

    def _drag_drop_service(self):
        try:
            from events.drag_drop_handler import DragAndDropService

            return DragAndDropService.get_instance()
        except Exception:
            return None

    def _update_registered_target(self, global_pos) -> None:
        dnd = self._drag_drop_service()
        if dnd is None:
            return
        try:
            dnd.update_path_drop_target(self._drop_payload(), global_pos)
        except Exception:
            logger.exception("ImageCarry: drop target update failed")

    def _try_deliver(self, global_pos) -> bool:
        payload = self._drop_payload()
        dnd = self._drag_drop_service()
        if dnd is not None:
            try:
                if dnd.finish_path_drop_target(payload, global_pos):
                    return True
            except Exception:
                logger.exception("ImageCarry: drop target finish failed")
        from ui.main_window.tab_strip_drop import deliver_drop_to_workspace

        return deliver_drop_to_workspace(
            self.main_window,
            self.store,
            global_pos,
            list(self._paths),
            source_session_id=self._source_session_id,
        )

    def _cleanup(self) -> None:
        dnd = self._drag_drop_service()
        if dnd is not None:
            try:
                dnd.clear_path_drop_target()
            except Exception:
                pass
        try:
            from ui.main_window.tab_strip_drop import clear_drag_tab_hover

            clear_drag_tab_hover(self.main_window)
        except Exception:
            pass
        try:
            self._ghost.hide()
        except Exception:
            pass
        self._active = False
        self._armed = False
        self._arm_origin = QPoint()
        self._paths = []
        self._source_session_id = None


def preview_pixmap_for_path(path: Path, *, width: int = _PREVIEW_WIDTH) -> QPixmap:
    from ui.widgets.image_ghost_center import image_ghost_preview_for_path

    return image_ghost_preview_for_path(path, edge=width)


def preview_pixmap_from_pixel_source(image, *, width: int = _PREVIEW_WIDTH) -> QPixmap:
    from ui.widgets.image_ghost_center import image_ghost_preview_from_pixel_source

    return image_ghost_preview_from_pixel_source(image, edge=width)


def begin_image_carry(
    paths: list[str | Path],
    *,
    image=None,
    pixmap: QPixmap | None = None,
) -> bool:
    """Convenience entry for context menus (resolves the singleton)."""
    try:
        service = ImageCarryService.get_instance()
    except RuntimeError:
        logger.warning("ImageCarryService unavailable")
        return False
    return service.begin(paths, pixmap=pixmap, image=image)
