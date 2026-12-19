from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from core.plugin_system import Plugin, plugin
from core.plugin_system.interfaces import ISessionPlugin
from core.session_blueprints import (
    SessionBlueprint,
    SessionResourceBlueprint,
    SessionSlotBlueprint,
)
from plugins.settings.events import SettingsChangeLanguageEvent
from tabs.image_compare.plugins.video_editor.dialog import VideoEditorDialog
from tabs.image_compare.plugins.video_editor.services.export import VideoExporterService
from tabs.image_compare.plugins.video_editor.services.export_flow import VideoExportFlow
from tabs.image_compare.plugins.video_editor.services.recorder import Recorder
from tabs.image_compare.plugins.video_editor.services.recording_flow import RecordingFlow
from core.log_names import APP_LOGGER_NAME

logger = logging.getLogger(APP_LOGGER_NAME)


def _transient_parent_for(main_window_app: Any) -> Any:
    """Resolve the transient parent: main window, else the active window."""
    if isinstance(main_window_app, QWidget):
        return main_window_app
    try:
        app = QApplication.instance()
        active = app.activeWindow() if app is not None else None
    except RuntimeError:
        active = None
    return active


@plugin(name="video_editor", version="1.0", startup_tier="deferred", startup_order=0)
class VideoEditorPlugin(Plugin, ISessionPlugin):
    def __init__(self):
        super().__init__()
        self._editor_dialog: VideoEditorDialog | None = None

    def initialize(self, context: Any) -> None:
        super().initialize(context)
        self.event_bus = getattr(context, "event_bus", None)
        self.thread_pool = getattr(context, "thread_pool", None)
        self.store = getattr(context, "store", None)
        if self.event_bus is not None:
            self.event_bus.subscribe(
                SettingsChangeLanguageEvent, self._on_language_changed
            )

    def open_editor(
        self, snapshots: list[Any], export_controller: Any, main_window_app: Any
    ) -> None:
        # Editor-zone gate: canonical predicate (umbrella retained; frozen).
        from tabs.image_compare.debug import ic_video_debug_enabled as _video_dbg_enabled
        _dbg = _video_dbg_enabled()
        if _dbg:
            logger.warning("[video-editor-debug] VideoEditorPlugin.open_editor snapshots=%s controller=%s existing_dialog=%s", bool(snapshots), bool(export_controller), self._editor_dialog is not None)
        if not snapshots or not export_controller:
            logger.warning(
                "VideoEditorPlugin.open_editor: snapshots or export_controller is None"
            )
            if _dbg:
                logger.warning("[video-editor-debug] open_editor abort snapshots=%s controller=%s", bool(snapshots), bool(export_controller))
            return

        try:
            if self._editor_dialog is not None:
                try:
                    existing = self._editor_dialog
                    if existing.can_reuse_for(snapshots, export_controller):
                        if existing.isMinimized():
                            existing.showNormal()
                        # Re-contribute: showEvent does not fire when already visible.
                        contribute = getattr(
                            existing, "_contribute_find_actions", None
                        )
                        if callable(contribute):
                            contribute()
                        existing.show()
                        existing.raise_()
                        existing.activateWindow()
                        return
                    # Different recording/controller: retire the hidden editor
                    # without letting its delayed destroyed signal clear the
                    # new dialog reference.
                    try:
                        existing.destroyed.disconnect(self._forget_editor)
                    except Exception:
                        pass
                    self._editor_dialog = None
                    existing.dispose()
                except RuntimeError:
                    self._editor_dialog = None

            dialog = VideoEditorDialog(
                snapshots,
                export_controller,
                main_window_app,
                # Transient-parent to the main window (Export dialog pattern):
                # an attached dialog of the focused window activates freely,
                # a parentless top-level mapped a turn later is denied.
                parent=_transient_parent_for(main_window_app),
            )
            self._editor_dialog = dialog
            dialog.destroyed.connect(
                lambda *_args, d=dialog: self._forget_editor(d)
            )
            dialog.readyToShow.connect(self._show_editor_dialog)
            dialog.show()
            # Belt-and-suspenders: ensure catalog is live even if showEvent was odd.
            contribute = getattr(dialog, "_contribute_find_actions", None)
            if callable(contribute):
                contribute()
        except Exception as e:
            logger.exception(
                f"VideoEditorPlugin.open_editor: Error creating/showing dialog: {e}"
            )
            raise

    def create_recording_services(
        self,
        *,
        store: Any,
        main_controller: Any | None,
        gpu_export_service: Any | None = None,
        extra_adapters: tuple[Any, ...] = (),
    ) -> tuple[Recorder, VideoExporterService]:
        recorder = Recorder(store, extra_adapters=extra_adapters)
        video_exporter = VideoExporterService(
            recorder,
            store,
            main_controller,
            gpu_export_service=gpu_export_service,
        )
        return recorder, video_exporter

    def create_control_flows(self, controller: Any) -> tuple[RecordingFlow, VideoExportFlow]:
        return RecordingFlow(controller), VideoExportFlow(controller)

    def _show_editor_dialog(self) -> None:
        dialog = self._editor_dialog
        if dialog is None:
            return
        try:
            if dialog.isMinimized():
                dialog.showNormal()
            dialog.show()
            if self._can_activate_deferred_dialog(dialog):
                dialog.raise_()
                dialog.activateWindow()
        except RuntimeError:
            self._editor_dialog = None

    @staticmethod
    def _can_activate_deferred_dialog(dialog) -> bool:
        app = QApplication.instance()
        if not isinstance(app, QApplication):
            return False
        if app.applicationState() != Qt.ApplicationState.ApplicationActive:
            return False
        active_window = app.activeWindow()
        return active_window is None or active_window is dialog

    def _forget_editor(self, dialog=None, *_args) -> None:
        # A retired dialog's delayed destroyed signal must not clear the
        # reference to its replacement.
        if dialog is not None and self._editor_dialog is not dialog:
            return
        if dialog is None:
            dialog = self._editor_dialog
        self._editor_dialog = None
        if dialog is not None:
            withdraw = getattr(dialog, "_withdraw_find_actions", None)
            if callable(withdraw):
                try:
                    withdraw()
                except Exception:
                    logger.debug(
                        "[find-action] withdraw on forget failed", exc_info=True
                    )

    def _on_language_changed(self, event: SettingsChangeLanguageEvent) -> None:
        if self._editor_dialog is not None:
            self._editor_dialog.update_language(event.lang_code)
    def get_session_blueprints(self) -> tuple[SessionBlueprint, ...]:
        return ()
