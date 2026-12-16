import logging
from pathlib import Path

import shiboken6 as sip
from PySide6.QtCore import QObject, QPointF, QTimer
from PySide6.QtWidgets import QApplication
from ui.widgets.drag_ghost_widget import make_count_slot_pixmap
from core.log_names import APP_LOGGER_NAME

logger = logging.getLogger(APP_LOGGER_NAME)


def _cancel_ripple(widget) -> None:
    """Cancel any in-flight ripple on a source row.

    Row widgets are toolkit ``Button`` subclasses: the press that started
    the drag also started the ripple wave, which is usually still mid-
    animation when the drag threshold is reached. Without cancelling it the
    ``grab()`` below would bake a half-finished ripple blob into the ghost.
    """
    ripples = []
    main_ripple = getattr(widget, "_ripple", None)
    if main_ripple is not None:
        ripples.append(main_ripple)
    region_ripples = getattr(widget, "_region_ripple", None)
    if isinstance(region_ripples, dict):
        ripples.extend(v for v in region_ripples.values() if v is not None)
    for ripple in ripples:
        try:
            if getattr(ripple, "is_active", lambda: False)():
                ripple.cancel()
        except Exception:
            pass

class DragAndDropService(QObject):
    _instance = None

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            raise RuntimeError(
                "DragAndDropService has not been initialized yet. Call DragAndDropService(store, parent) once."
            )
        return cls._instance

    def __init__(self, store, parent=None):
        if DragAndDropService._instance is not None:
            raise RuntimeError("This class is a singleton! Use get_instance().")
        super().__init__(parent)
        DragAndDropService._instance = self

        self.store = store
        self.main_window = parent

        self._is_dragging = False
        self._source_data = None
        from ui.widgets.drag_ghost_service import GhostService

        # Window overlay scope: the row ghost must be able to leave the tab
        # content and cross the tab strip for cross-tab delivery.
        self._ghost = GhostService(scope="window")
        self._drag_start_pos_global = QPointF()
        self._current_target = None
        self._source_widget = None
        self._source_session_id = None
        self._drop_targets = []

    def register_drop_target(self, target):
        if target not in self._drop_targets:
            self._drop_targets.append(target)

    def unregister_drop_target(self, target):
        if target in self._drop_targets:
            self._drop_targets.remove(target)

    def is_dragging(self):
        return self._is_dragging

    def start_drag(self, source_widget, event):
        if self._is_dragging:
            return

        # Symmetric precedence with ImageCarryService.begin (which cancels an
        # in-flight row-drag): starting a row-drag cancels an active carry so
        # carry can never starve row-drag initiation.
        try:
            from events.image_carry import ImageCarryService

            carry = ImageCarryService._instance
            if carry is not None and carry.is_active():
                carry.cancel()
        except Exception:
            pass

        try:
            from sli_ui_toolkit.ui.widgets.atomic.tooltips import PathTooltip

            PathTooltip.get_instance().hide_tooltip()
        except Exception:
            pass

        self._source_widget = source_widget

        list_num = getattr(source_widget, "list_num", None)
        if list_num not in (1, 2):
            list_num = getattr(source_widget, "image_number", None)
        if list_num not in (1, 2):
            owner_flyout = getattr(source_widget, "owner_flyout", None)
            list_num = getattr(owner_flyout, "image_number", None)
        index = getattr(source_widget, "index", -1)
        if list_num not in (1, 2) or index < 0:
            logger.warning(
                "[DragAndDrop] start_drag skipped for unsupported source widget: type=%s list_num=%r index=%r",
                type(source_widget).__name__,
                list_num,
                index,
            )
            self._source_widget = None
            return

        indices_fn = getattr(source_widget, "drag_indices", None)
        if callable(indices_fn):
            try:
                indices = [int(i) for i in indices_fn() if isinstance(i, int) and i >= 0]
            except Exception:
                indices = [index]
        else:
            indices = [index]
        if not indices:
            indices = [index]
        indices = sorted(set(indices))

        self._is_dragging = True

        document = self.store.get_session_state_slot("document")
        target_list = (
            document.image_list1 if list_num == 1 else document.image_list2
        )
        current_rating = 0
        if 0 <= index < len(target_list):
            current_rating = target_list[index].rating

        self._source_session_id = self._active_workspace_session_id()

        self._source_data = {
            "list_num": list_num,
            "index": index,
            "indices": indices,
            "rating_backup": current_rating,
            "paths": self._paths_for_indices(target_list, indices),
        }

        self._drag_start_pos_global = event.globalPosition()
        hotspot = event.position()

        if len(indices) > 1:
            pixmap = make_count_slot_pixmap(source_widget, len(indices))
            # Center hotspot on the badge slot.
            hotspot = QPointF(pixmap.width() / 2.0, pixmap.height() / 2.0)
        else:
            # The press that initiated the drag left the row's ripple wave
            # mid-animation; cancel it so the snapshot is clean.
            _cancel_ripple(source_widget)
            pixmap = source_widget.grab()

        anchor = source_widget if source_widget is not None else self.main_window
        if not self._ghost.show(pixmap, event.globalPosition(), anchor=anchor, hotspot=hotspot):
            self._is_dragging = False
            self._source_data = None
            self._source_widget = None
            return

        if hasattr(self._source_widget, "set_batch_dragging_state"):
            try:
                self._source_widget.set_batch_dragging_state(True, indices)
            except Exception:
                if hasattr(self._source_widget, "set_dragging_state"):
                    self._source_widget.set_dragging_state(True)
        elif hasattr(self._source_widget, "set_dragging_state"):
            self._source_widget.set_dragging_state(True)

    def update_drag_position(self, event):
        if not self._is_dragging:
            return

        current_pos_global = event.globalPosition()

        # No-op when the ghost never materialized (headless fakes drive
        # target resolution without a widget); target logic below still runs.
        self._ghost.move(current_pos_global)
        self._update_tab_strip_hover(current_pos_global)

        try:
            ui_manager = None
            if self.main_window and hasattr(self.main_window, "presenter"):
                ui_manager = self.main_window.presenter.ui_manager

            unified = ui_manager.unified_flyout if ui_manager else None

            if (
                unified
                and unified.isVisible()
                and unified.mode.name.startswith("SINGLE")
            ):
                parent_widget = unified.parent()
                if parent_widget:
                    local_pos = parent_widget.mapFromGlobal(
                        current_pos_global.toPoint()
                    )
                    unified_geom = unified.geometry()
                    contains = unified_geom.contains(local_pos)
                    if not contains:
                        unified.switchToDoubleMode()
        except Exception as e:
            logger.exception(
                f"[DragAndDrop] update_drag_position: исключение при проверке переключения в DOUBLE режим: {e}"
            )

        new_target = self._topmost_drop_target_at(current_pos_global)
        if new_target is None:
            new_target = self._registered_drop_target_at(current_pos_global)

        if self._current_target != new_target:
            if self._current_target and hasattr(
                self._current_target, "clear_drop_indicator"
            ):
                self._current_target.clear_drop_indicator()
            self._current_target = new_target

        if self._current_target and hasattr(self._current_target, "can_accept_drop"):
            can_accept = self._current_target.can_accept_drop(self._source_data)
            if can_accept:
                if hasattr(self._current_target, "update_drop_indicator"):
                    self._current_target.update_drop_indicator(current_pos_global)
            else:
                if hasattr(self._current_target, "clear_drop_indicator"):
                    self._current_target.clear_drop_indicator()

    def _topmost_drop_target_at(self, global_pos: QPointF):
        """Resolve the drop target by visual stacking (z-order), not by
        registration order.

        ``QApplication.widgetAt`` returns the topmost widget under the cursor;
        the first registered drop target found walking up its parent chain is
        the one the user actually sees on top. Dead targets are skipped, never
        selected. Returns ``None`` when no target is on top (e.g. headless —
        callers fall back to registration-order containment).
        """
        try:
            probe = QApplication.widgetAt(global_pos.toPoint())
        except Exception:
            return None
        widget = probe
        while widget is not None:
            try:
                if self._is_live_drop_target_registered(widget):
                    return widget
            except RuntimeError:
                pass
            try:
                widget = widget.parentWidget()
            except Exception:
                break
        return None

    def _registered_drop_target_at(self, global_pos: QPointF):
        """Legacy containment scan in registration order (fallback only)."""
        for target in reversed(self._drop_targets):
            try:
                if not target.isVisible():
                    continue
                local_pos = target.mapFromGlobal(global_pos.toPoint())
                if target.rect().contains(local_pos):
                    return target
            except RuntimeError:
                # Dead QObject target — skip, never select.
                continue
            except Exception:
                continue
        return None

    @staticmethod
    def _is_live_drop_target(candidate) -> bool:
        try:
            visible = candidate.isVisible()
        except RuntimeError:
            return False
        return bool(visible)

    def _is_live_drop_target_registered(self, candidate) -> bool:
        """Identity match against registered targets (dead-safe)."""
        for target in self._drop_targets:
            try:
                if target is candidate:
                    return self._is_live_drop_target(candidate)
            except RuntimeError:
                continue
        return False

    def finish_drag(self, event):
        """Commit the gesture on release: the target takes the drop, then unwind.

        The release half of the row-drag (router's MouseButtonRelease branch).
        Kept as a named method, not inlined into the router: the drop target is
        resolved here (``_current_target``), never re-resolved at release time.
        """
        if not self._is_dragging:
            return

        current_pos_global = event.globalPosition()
        final_target = self._current_target
        handled = False

        if (
            final_target
            and hasattr(final_target, "can_accept_drop")
            and final_target.can_accept_drop(self._source_data)
        ):
            if hasattr(final_target, "handle_drop"):
                final_target.handle_drop(self._source_data, current_pos_global)
                handled = True

        if not handled:
            self._deliver_paths_to_workspace(current_pos_global)

        self._cleanup()

    def cancel_drag(self):
        if not self._is_dragging:
            return

        self._cleanup()

    def _active_workspace_session_id(self):
        try:
            return getattr(
                getattr(self.store, "workspace", None),
                "active_session_id",
                None,
            )
        except Exception:
            return None

    @staticmethod
    def _paths_for_indices(target_list, indices) -> list[Path]:
        paths: list[Path] = []
        seen: set[str] = set()
        for index in indices:
            if not (0 <= index < len(target_list)):
                continue
            raw = getattr(target_list[index], "path", None)
            if not raw:
                continue
            try:
                path = Path(raw)
            except Exception:
                continue
            key = str(path)
            if key not in seen:
                seen.add(key)
                paths.append(path)
        return paths

    def _workspace_tab_strip(self):
        window = self.main_window
        ui = getattr(window, "ui", None) if window is not None else None
        return getattr(ui, "workspace_tabs", None) if ui is not None else None

    def _update_tab_strip_hover(self, global_pos) -> None:
        strip = self._workspace_tab_strip()
        setter = getattr(strip, "set_drag_hover_from_global", None)
        if callable(setter):
            try:
                setter(global_pos)
            except Exception:
                pass

    def _deliver_paths_to_workspace(self, global_pos) -> bool:
        source_data = self._source_data if isinstance(self._source_data, dict) else {}
        raw_paths = source_data.get("paths") or []
        paths = [
            p if isinstance(p, Path) else Path(p)
            for p in raw_paths
            if p
        ]
        if not paths:
            return False
        try:
            point = global_pos.toPoint() if hasattr(global_pos, "toPoint") else global_pos
        except Exception:
            return False

        strip = self._workspace_tab_strip()
        if strip is not None:
            try:
                from ui.main_window.tab_strip_drop import deliver_gallery_drop

                delivered = deliver_gallery_drop(
                    self.main_window,
                    self.store,
                    strip,
                    point,
                    paths,
                    source_session_id=self._source_session_id,
                )
                if delivered:
                    return True
            except Exception:
                logger.exception("[DragAndDrop] tab strip delivery failed")
        try:
            from ui.main_window.tab_strip_drop import deliver_drop_to_active_canvas

            return deliver_drop_to_active_canvas(self.store, point, paths)
        except Exception:
            logger.exception("[DragAndDrop] active-canvas delivery failed")
            return False

    def _cleanup(self):
        strip = self._workspace_tab_strip()
        clear_hover = getattr(strip, "clear_drag_hover", None)
        if callable(clear_hover):
            try:
                clear_hover()
            except Exception:
                pass

        self._ghost.hide()

        if self._source_widget and sip.isValid(self._source_widget):
            try:
                indices = []
                if isinstance(self._source_data, dict):
                    indices = list(self._source_data.get("indices") or [])
                if hasattr(self._source_widget, "set_batch_dragging_state"):
                    self._source_widget.set_batch_dragging_state(False, indices)
                elif hasattr(self._source_widget, "set_dragging_state"):
                    self._source_widget.set_dragging_state(False)
            except RuntimeError:
                pass

        if self._current_target and sip.isValid(self._current_target):
            try:
                if hasattr(self._current_target, "clear_drop_indicator"):
                    self._current_target.clear_drop_indicator()
            except RuntimeError:
                pass

        self._is_dragging = False
        self._source_data = None
        self._current_target = None
        self._source_widget = None
        self._source_session_id = None