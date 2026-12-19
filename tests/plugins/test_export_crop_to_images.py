"""Export dialog: Image Compare's content crop is automatic (one Save view checkbox).

Owner report 2026-12-19: Image Compare showed two competing checkboxes,
"Crop to images" and "Save view", while Multi Compare's design has only
"Save view". Image Compare now exports the images' cropped content by default
(no checkbox); tabs without a content rect (Multi Compare) keep the full
composition. Save view still overrides the crop and swaps the resolution base.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

from domain.types import Color
from plugins.export.dialog import ExportDialog
from plugins.export.models import ExportDialogState
from resources.translations import add_i18n_root


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _state(
    *,
    available: bool = True,
    crop: bool = False,
    native: tuple[int, int] | None = (1600, 1200),
    crop_size: tuple[int, int] | None = None,
    preview_image=None,
    view_available: bool = False,
    view_rect: tuple[int, int, int, int] | None = None,
) -> ExportDialogState:
    return ExportDialogState(
        current_language="en",
        output_dir="/tmp",
        favorite_dir=None,
        last_format="PNG",
        quality=95,
        png_compress_level=9,
        fill_background=False,
        background_color=Color(255, 255, 255, 255),
        comment_text="",
        comment_keep_default=False,
        resolution_scale=1.0,
        virtual_canvas_active=True,
        crop_to_image=crop,
        crop_to_image_available=available,
        crop_native_size=crop_size,
        crop_preview_image=preview_image,
        save_view_available=view_available,
        view_rect=view_rect,
        view_native_size=(view_rect[2], view_rect[3]) if view_rect else None,
    )


def _dialog(state, native=(1600, 1200), preview=None) -> ExportDialog:
    add_i18n_root(Path("src/plugins/export/resources/i18n"))
    dialog = ExportDialog(
        dialog_state=state,
        suggested_filename="out",
        preview_image=preview,
        native_size=native,
    )
    dialog.show()
    QApplication.processEvents()
    return dialog


def test_no_separate_crop_to_images_checkbox_exists(qapp):
    dialog = _dialog(_state(crop=True, crop_size=(1200, 400)))
    assert not hasattr(dialog, "checkbox_crop_to_image")
    assert dialog.checkbox_save_view.isVisible() is True


def test_a_tab_without_a_content_rect_is_not_cropped(qapp):
    dialog = _dialog(_state(available=False, crop=True))
    assert dialog.get_export_options()["crop_to_image"] is False
    assert (dialog.edit_width.text(), dialog.edit_height.text()) == ("1600", "1200")


def test_crop_is_automatic_even_when_the_stale_preference_was_off(qapp):
    dialog = _dialog(
        _state(crop=False, crop_size=(1200, 400)),
        native=(1600, 1200),
    )
    assert dialog.get_export_options()["crop_to_image"] is True
    # Fields follow the cropped base (initial scale 1.0 here).
    assert (dialog.edit_width.text(), dialog.edit_height.text()) == ("1200", "400")


def test_preview_uses_the_cropped_variant_by_default(qapp):
    source = QPixmap(100, 60)
    source.fill()
    cropped_source = QPixmap(60, 30)
    cropped_source.fill()
    dialog = _dialog(
        _state(crop=False, crop_size=(60, 30), preview_image=cropped_source),
        native=(100, 60),
        preview=source,
    )
    shown = dialog._effective_preview_source()
    assert (shown.width(), shown.height()) == (60, 30)


def test_save_view_overrides_the_automatic_crop_and_keeps_the_scale(qapp):
    dialog = _dialog(
        _state(
            crop_size=(1200, 400),
            view_available=True,
            view_rect=(400, 300, 800, 600),
        ),
        native=(1600, 1200),
    )
    assert (dialog.edit_width.text(), dialog.edit_height.text()) == ("1200", "400")
    # Half scale against the image area.
    dialog.edit_width.setText("600")
    dialog._on_width_edited()
    assert (dialog.edit_width.text(), dialog.edit_height.text()) == ("600", "200")

    dialog.checkbox_save_view.setChecked(True)
    QApplication.processEvents()
    # Same 0.5 scale, now against the visible view (800x600 canvas px).
    assert (dialog.edit_width.text(), dialog.edit_height.text()) == ("400", "300")
    options = dialog.get_export_options()
    assert options["save_view"] is True
    assert options["view_rect"] == (400, 300, 800, 600)

    dialog.checkbox_save_view.setChecked(False)
    QApplication.processEvents()
    assert (dialog.edit_width.text(), dialog.edit_height.text()) == ("600", "200")
    assert dialog.get_export_options()["save_view"] is False
    assert dialog.get_export_options()["view_rect"] is None
