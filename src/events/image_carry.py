"""Move an image under the cursor (DragGhost) for delivery to another tab.

Path-based Move gesture. Presentation is owned by
``ui.widgets.image_ghost_center`` and workspace routing by
``ui.main_window.tab_strip_drop`` — the same shared owners used by row-drag and
QDrag drops. This module only owns gesture lifecycle (arming, cursor tracking,
tab-hint teardown) and delegates delivery to that one router.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, Qt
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
        self._hint_enabled = True
        self._arm_origin = QPoint()
        self._paths: list[Path] = []
        self._source_session_id: str | None = None
        from ui.widgets.image_ghost_center import create_image_ghost_service

        # Shared image-ghost look: center hotspot, window scope, opacity 1.0.
        self._ghost = create_image_ghost_service()
        self._tab_hint = None

    def is_active(self) -> bool:
        return self._active

    def begin(
        self,
        paths: list[str | Path],
        *,
        pixmap: QPixmap | None = None,
        image=None,
        tab_hint: bool = True,
    ) -> bool:
        """Start Move mode. Returns False if paths/preview are unusable.

        *tab_hint* toggles the workspace-tab wiggle that advertises which
        tabs accept the drop. Image Compare passes ``False``: its Move action
        must not decorate the tab strip (owner decision 2026-10-25) — the
        gesture stays identical, delivery still works on a tab click.
        """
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
        self._hint_enabled = bool(tab_hint)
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
        if self._hint_enabled:
            self._start_tab_hint()
        return True

    def update_position(self, event) -> None:
        if not self._active:
            return
        global_pos = event.globalPosition().toPoint()
        if not self._armed:
            delta = global_pos - self._arm_origin
            threshold = QApplication.startDragDistance()
            if delta.manhattanLength() >= threshold:
                self._armed = True
        self._ghost.move(global_pos)
        if self._tab_hint is not None:
            self._tab_hint.update_hover(global_pos)

    def finish(self, event) -> None:
        if not self._active:
            return
        # Swallow the mouse-release that closes the context menu so we do not
        # immediately drop onto the canvas under the menu.
        if not self._armed:
            return
        global_pos = event.globalPosition().toPoint()
        delivered = self._try_deliver(global_pos)
        if delivered:
            self._cleanup()
        # Non-target click keeps the ghost so the user can try again.

    def cancel(self) -> None:
        if not self._active:
            return
        self._cleanup()

    def _start_tab_hint(self) -> None:
        try:
            from ui.main_window.workspace_tab_carry_hint import WorkspaceTabCarryHint

            hint = WorkspaceTabCarryHint()
            hint.start(self.main_window, self.store, list(self._paths))
            self._tab_hint = hint
        except Exception:
            logger.exception("ImageCarry: tab hint failed to start")
            self._tab_hint = None

    def _try_deliver(self, global_pos: QPoint) -> bool:
        from ui.main_window.tab_strip_drop import (
            deliver_drop_to_active_canvas,
            deliver_gallery_drop,
        )

        window = self.main_window
        ui = getattr(window, "ui", None) if window is not None else None
        tabs = getattr(ui, "workspace_tabs", None) if ui is not None else None
        paths = list(self._paths)
        if tabs is not None and deliver_gallery_drop(
            window,
            self.store,
            tabs,
            global_pos,
            paths,
            source_session_id=self._source_session_id,
        ):
            return True
        return deliver_drop_to_active_canvas(self.store, global_pos, paths)

    def _cleanup(self) -> None:
        if self._tab_hint is not None:
            try:
                self._tab_hint.stop()
            except Exception:
                pass
            self._tab_hint = None
        try:
            self._ghost.hide()
        except Exception:
            pass
        self._active = False
        self._armed = False
        self._arm_origin = QPoint()
        self._paths = []
        self._source_session_id = None
        self._hint_enabled = True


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
    tab_hint: bool = True,
) -> bool:
    """Convenience entry for context menus (resolves the singleton).

    *tab_hint* reaches :meth:`ImageCarryService.begin`; ``False`` keeps the
    workspace tab strip undecorated for the caller's Move action.
    """
    try:
        service = ImageCarryService.get_instance()
    except RuntimeError:
        logger.warning("ImageCarryService unavailable")
        return False
    return service.begin(paths, pixmap=pixmap, image=image, tab_hint=tab_hint)
