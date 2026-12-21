from __future__ import annotations

import os
import re
from pathlib import Path

from domain.types import Color
from plugins.export.models import ExportDialogState
from shared.image_processing.pil_save import next_available_path


class ExportStateCoordinator:
    def __init__(self, store, main_controller, main_window_app, get_view_state=None):
        self.store = store
        self.main_controller = main_controller
        self.main_window_app = main_window_app
        # Late-bound zero-arg callable returning the canvas
        # ``(zoom, pan_x, pan_y)`` (the presenter resolves it through the tab's
        # canvas geometry provider at call time). Unset → "save view" cannot be
        # offered on quick save and options stay exactly as before.
        self._get_view_state = get_view_state

    def get_os_default_downloads(self) -> str:
        # Single source: this module's default_downloads_dir (Qt-resolved);
        # the dead ``_get_os_default_downloads`` probe is gone for good.
        return default_downloads_dir()

    def get_unique_filepath(
        self,
        directory: str,
        base_name: str,
        extension: str,
    ) -> str:
        # Single source: shared/image_processing/pil_save.py:45 next_available_path
        candidate = Path(directory) / f"{base_name}{extension}"
        return str(next_available_path(candidate, style="paren"))

    def color_from_tuple(self, color_tuple):
        if color_tuple is None:
            return Color(255, 255, 255, 255)
        return Color(*color_tuple)

    def default_bg_color(self):
        return Color(255, 255, 255, 255)

    def resolve_quick_save_output_dir(self) -> str:
        settings = self.store.settings
        if (
            getattr(settings, "export_use_default_dir", True)
            and getattr(settings, "export_default_dir", None)
        ):
            return settings.export_default_dir

        favorite_dir = getattr(settings, "export_favorite_dir", None)
        if favorite_dir:
            return favorite_dir

        default_dir = getattr(settings, "export_default_dir", None)
        if default_dir:
            return default_dir

        return self.get_os_default_downloads()

    def build_export_dialog_state(self) -> ExportDialogState:
        settings = self.store.settings
        return ExportDialogState(
            current_language=settings.current_language,
            output_dir=(
                getattr(settings, "export_default_dir", None)
                or self.get_os_default_downloads()
            ),
            favorite_dir=getattr(settings, "export_favorite_dir", None),
            last_format=(getattr(settings, "export_last_format", "PNG") or "PNG"),
            quality=int(getattr(settings, "export_quality", 95) or 95),
            png_compress_level=int(
                getattr(settings, "export_png_compress_level", 9) or 9
            ),
            fill_background=bool(getattr(settings, "export_fill_background", False)),
            crop_to_image=bool(
                getattr(settings, "export_crop_to_image", True)
            ),
            # Remembered checkbox state. The dialog hides the option when the
            # tab cannot report a view rect, so a stale True is inert.
            save_view=bool(getattr(settings, "export_save_view", False)),
            background_color=getattr(settings, "export_background_color", None),
            comment_text=getattr(settings, "export_comment_text", "") or "",
            comment_keep_default=bool(
                getattr(settings, "export_comment_keep_default", False)
            ),
            resolution_scale=float(
                getattr(settings, "export_resolution_scale", 1.0) or 1.0
            ),
        )

    def set_export_favorite_dir(self, path: str) -> None:
        from core.state_management.actions import SetExportFavoriteDirAction

        self.store.get_dispatcher().dispatch(SetExportFavoriteDirAction(path))
        if (
            self.main_controller is not None
            and self.main_controller.settings_manager is not None
        ):
            self.main_controller.settings_manager._save_setting(
                "export_favorite_dir",
                path,
            )

    def build_suggested_export_filename(self) -> str:
        name1 = (self.get_current_display_name(1) or "image1").strip()
        name2 = (self.get_current_display_name(2) or "image2").strip()
        base_name = (
            f"{self.sanitize_export_name(name1)}_"
            f"{self.sanitize_export_name(name2)}"
        )
        out_dir = self.store.settings.export_default_dir or self.get_os_default_downloads()
        fmt = (self.store.settings.export_last_format or "PNG").upper()
        ext = "." + fmt.lower().replace("jpeg", "jpg")
        unique_full_path = self.get_unique_filepath(out_dir, base_name, ext)
        return os.path.splitext(os.path.basename(unique_full_path))[0]

    def sanitize_export_name(self, value: str) -> str:
        return re.sub(r'[\\/*?:"<>|]', "_", value)[:80]

    def persist_export_settings(self, export_opts: dict) -> None:
        settings = self.store.settings
        settings.export_last_format = export_opts.get("format", "PNG")
        settings.export_quality = int(export_opts.get("quality", 95))
        # Do not wipe the user's fill preference when the checkbox was forced
        # off because the canvas was still unit-bounded (no virtual pads).
        if bool(export_opts.get("fill_background_editable", True)):
            settings.export_fill_background = bool(
                export_opts.get("fill_background", False)
            )
        bg_color = export_opts.get("background_color")
        settings.export_background_color = (
            self.color_from_tuple(bg_color) if bg_color else self.default_bg_color()
        )
        settings.export_last_filename = export_opts["file_name"]
        settings.export_default_dir = export_opts["output_dir"]
        settings.export_png_compress_level = int(
            export_opts.get("png_compress_level", 9)
        )
        if bool(export_opts.get("comment_keep_default", False)):
            settings.export_comment_text = export_opts.get("comment_text", "")
            settings.export_comment_keep_default = True
        else:
            settings.export_comment_text = ""
            settings.export_comment_keep_default = False

        scale = export_opts.get("resolution_scale")
        if scale is not None:
            try:
                settings.export_resolution_scale = max(0.05, float(scale))
            except (TypeError, ValueError):
                pass

        # "Crop to images" is a dispatched settings scalar (the no-direct-
        # settings-mutation ratchet pins it). Dispatch last: one settings
        # emit carries every field written above, and the reducer's replace
        # copies those legacy direct writes into the state the save reads.
        from core.state_management.actions import SetExportCropToImageAction

        self.store.get_dispatcher().dispatch(
            SetExportCropToImageAction(bool(export_opts.get("crop_to_image", False))),
            scope="settings",
        )
        # Same dispatched-scalar path for "save view": the dialog owns the
        # choice, quick save and the next dialog read it back from settings.
        # Dispatched (not assigned) on purpose — the direct-write ratchet pins
        # the legacy assignments above by line number.
        from core.state_management.actions import SetExportSaveViewAction

        self.store.get_dispatcher().dispatch(
            SetExportSaveViewAction(bool(export_opts.get("save_view", False))),
            scope="settings",
        )

        if self.main_controller and hasattr(self.main_controller, "settings_manager"):
            self.main_controller.settings_manager.save_all_settings(self.store)

    def build_quick_export_options(self, native_size=None) -> dict:
        bg_color = getattr(
            self.store.settings,
            "export_background_color",
            self.default_bg_color(),
        )
        bg_color_tuple = (bg_color.r, bg_color.g, bg_color.b, bg_color.a)
        name1 = (self.get_current_display_name(1) or "image1").strip()
        name2 = (self.get_current_display_name(2) or "image2").strip()
        base_name = (
            f"{self.sanitize_export_name(name1)}_"
            f"{self.sanitize_export_name(name2)}"
        )

        options = {
            "output_dir": self.resolve_quick_save_output_dir(),
            "file_name": base_name,
            "format": self.store.settings.export_last_format or "PNG",
            "quality": self.store.settings.export_quality or 95,
            "fill_background": getattr(
                self.store.settings,
                "export_fill_background",
                False,
            ),
            # Image Compare content crop is automatic (single Save view
            # checkbox, Multi Compare design); _apply_save_view_option turns
            # it off when a visible-view snapshot applies.
            "crop_to_image": True,
            "background_color": bg_color_tuple,
            "png_compress_level": getattr(
                self.store.settings,
                "export_png_compress_level",
                9,
            ),
            "png_optimize": True,
            "include_metadata": bool(
                getattr(self.store.settings, "export_comment_keep_default", False)
            ),
            "comment_text": (
                getattr(self.store.settings, "export_comment_text", "")
                if getattr(self.store.settings, "export_comment_keep_default", False)
                else ""
            ),
            "is_quick_save": True,
        }

        # Persisted "save view": a quick save writes what the canvas shows.
        # The rect is snapshotted HERE, at the moment the save was asked for
        # (there is no dialog to hold a snapshot across user zooming).
        options = self._apply_save_view_option(options, native_size)
        return options

    def _apply_save_view_option(self, options: dict, native_size) -> dict:
        """Add ``save_view``/``view_rect`` when the persisted setting is on.

        Fail-open: no setting, no canvas size or no live accessor leaves the
        options byte-identical to before this option existed.
        """
        if not bool(getattr(self.store.settings, "export_save_view", False)):
            return options
        if self._get_view_state is None or not native_size:
            return options
        from tabs.image_compare.services.image_export.view_snapshot import (
            resolve_view_snapshot,
        )

        try:
            zoom_pan = self._get_view_state()
        except Exception:
            return options
        snapshot = resolve_view_snapshot(native_size[0], native_size[1], zoom_pan)
        if snapshot is None or not snapshot.cropped:
            return options
        # crop_to_image off: the view rect lives in the FULL composition's
        # canvas, so the pair must be the full one (ExportSaveContext.select
        # applies the same rule for the dialog path).
        options["save_view"] = True
        options["view_rect"] = snapshot.rect
        options["crop_to_image"] = False
        options["width"], options["height"] = snapshot.size
        return options

    def get_current_display_name(self, image_number: int) -> str:
        document = self.store.get_session_state_slot("document")
        target_list, index = (
            (document.image_list1, document.current_index1)
            if image_number == 1
            else (document.image_list2, document.current_index2)
        )
        if 0 <= index < len(target_list):
            return target_list[index].display_name
        return ""


def default_downloads_dir() -> str:
    """The OS Downloads folder, as Qt resolves it.

    Qt answers from the platform profile, so a redirected (OneDrive) or
    localised Downloads folder is honoured; ``~/Downloads`` is only the
    fallback when the platform reports no standard location at all.
    """
    from PySide6.QtCore import QStandardPaths

    downloads = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.DownloadLocation
    )
    if not downloads:
        # Single fallback for the whole export stack — keep it the only
        # literal of its kind (tests/plugins/test_export_default_downloads.py).
        downloads = str(Path.home() / "Downloads")
    try:
        return str(Path(downloads).resolve())
    except OSError:
        return str(downloads)
