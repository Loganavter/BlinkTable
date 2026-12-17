from __future__ import annotations

from dataclasses import dataclass
import os

from PySide6.QtWidgets import QApplication

from core.main_controller import MainController
from events.app_event_handler import EventHandler
from shared_toolkit.ui.managers.ui_resource_manager import UIResourceManager
from ui.managers.tray_manager import TrayManager
from ui.presenters.main_window.features import build_main_window_features
from ui.presenters.main_window.presenter import MainWindowPresenter
from utils.geometry import GeometryManager

@dataclass(slots=True)
class MainWindowComponents:
    geometry_manager: GeometryManager
    tray_manager: TrayManager | None
    main_controller: MainController
    event_handler: EventHandler
    presenter: MainWindowPresenter
    ui_resource_manager: UIResourceManager

class MainWindowComposer:
    def __init__(self, context):
        self.context = context

    def _should_enable_system_tray(self) -> bool:
        override = os.environ.get("IMPROVE_ENABLE_TRAY")
        if override is not None:
            return override == "1"
        return True

    def compose(self, window) -> MainWindowComponents:
        from core.startup_trace import startup_mark

        startup_mark("compose.begin")
        geometry_manager = GeometryManager(
            window,
            self.context.settings_manager.settings,
            self.context.store,
        )
        ui_resource_manager = UIResourceManager(window)
        window.ui_resource_manager = ui_resource_manager

        from events.drag_drop_handler import DragAndDropService
        from events.image_carry import ImageCarryService

        if DragAndDropService._instance is None:
            DragAndDropService._instance = DragAndDropService(self.context.store, window)
        if ImageCarryService._instance is None:
            ImageCarryService._instance = ImageCarryService(self.context.store, window)

        # Wave C: gallery-card QDrag onto workspace tabs (strip delegates,
        # router in ui.main_window.tab_strip_drop). Best-effort — the gallery
        # and window drops keep working without it.
        try:
            from ui.main_window.tab_strip_drop import (
                install_tab_dwell_switch,
                install_tab_strip_drop,
            )

            install_tab_strip_drop(window, self.context.store)
            install_tab_dwell_switch(window, self.context.store)
        except Exception:
            pass

        tray_manager = None
        if self._should_enable_system_tray():
            tray_manager = TrayManager(
                window,
                current_language=self.context.store.settings.current_language,
                resource_manager=ui_resource_manager,
            )
            tray_manager.toggle_visibility_requested.connect(
                window.action_registry.toggle_main_window_visibility
            )
            tray_manager.open_last_file_requested.connect(
                window.action_registry.open_last_saved_file
            )
            tray_manager.open_last_folder_requested.connect(
                window.action_registry.open_last_saved_folder
            )
            app = QApplication.instance()
            if app is not None:
                tray_manager.quit_requested.connect(app.quit)
        startup_mark("compose.tray")

        main_controller = MainController(self.context)
        event_handler = EventHandler(self.context.store, None)
        image_canvas = self._create_tab_owned_feature(
            "image_canvas",
            on_resolved=lambda canvas: canvas.connect_event_handler_signals(
                event_handler
            ),
            store=self.context.store,
            main_controller=main_controller,
            ui=window.ui,
            main_window_app=window,
        )
        features = build_main_window_features(
            store=self.context.store,
            main_controller=main_controller,
            ui=window.ui,
            main_window_app=window,
            image_canvas=image_canvas,
        )
        presenter = MainWindowPresenter(
            window,
            window.ui,
            self.context.store,
            main_controller,
            features=features,
        )
        event_handler.presenter = presenter
        main_controller.attach_window_shell(presenter)
        presenter.connect_event_handler_signals(event_handler)

        self.context.notification_service.set_tray_icon(
            tray_manager.tray_icon if tray_manager is not None else None
        )
        startup_mark("compose.presenter")

        return MainWindowComponents(
            geometry_manager=geometry_manager,
            tray_manager=tray_manager,
            main_controller=main_controller,
            event_handler=event_handler,
            presenter=presenter,
            ui_resource_manager=ui_resource_manager,
        )

    def _create_tab_owned_feature(self, feature_id: str, **kwargs):
        """Return a lazily-resolved tab-owned legacy-shell feature.

        Not resolved until first access (`LazyTabService`) — the owning
        tab's page need not exist yet at shell-build time. See
        docs/dev/investigations/lazy-legacy-shell-plan.md.
        """
        from tabs.registry import LazyTabService

        return LazyTabService(
            feature_id, probe_method="create_main_window_feature", **kwargs
        )
