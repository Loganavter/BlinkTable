"""Multi Compare export: Fill background is gated on real transparency.

Owner report 2026-12-19: in Multi Compare the export dialog's Fill background
was always enabled, because ``export_dialog_state_kwargs`` hard-coded
``virtual_canvas_active=True``. The option only makes sense when the composed
result has transparent/empty pixels (letterbox bands, gaps, alpha sources);
the dialog now gets that answer from the transparent preview it already
renders (``fill_background=False``) and composites Fill background itself.
"""

from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtGui import QColor, QImage, QPixmap

from tabs.multi_compare.use_cases import export as mc_export


def _pixmap(width=4, height=4, *, alpha=255, one_alpha=None) -> QPixmap:
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(10, 20, 30, alpha))
    if one_alpha is not None:
        image.setPixelColor(1, 1, QColor(10, 20, 30, one_alpha))
    return QPixmap.fromImage(image)


def test_an_opaque_preview_needs_no_background_fill():
    assert mc_export.preview_has_transparency(_pixmap(alpha=255)) is False
    assert mc_export.preview_has_transparency(_pixmap(alpha=255).toImage()) is False


def test_an_alpha_pixel_makes_the_fill_background_option_meaningful():
    assert mc_export.preview_has_transparency(_pixmap(alpha=0)) is True
    assert mc_export.preview_has_transparency(_pixmap(one_alpha=254)) is True
    assert mc_export.preview_has_transparency(_pixmap(alpha=0).toImage()) is True


def test_a_missing_or_foreign_preview_is_fail_closed():
    assert mc_export.preview_has_transparency(None) is False
    assert mc_export.preview_has_transparency(object()) is False
    assert mc_export.preview_has_transparency(QPixmap()) is False


def _state(camera: dict | None = None):
    base = dict(
        root=object(),
        slots=[],
        zoom=1.0,
        pan_x=0.0,
        pan_y=0.0,
        scene_zoom=1.0,
        scene_pan_x=0.0,
        scene_pan_y=0.0,
    )
    base.update(camera or {})
    return SimpleNamespace(**base)


def _settings(*, fill: bool):
    return SimpleNamespace(
        current_language="en",
        export_default_dir="/tmp",
        export_use_default_dir=True,
        export_favorite_dir=None,
        export_last_format="PNG",
        export_quality=90,
        export_png_compress_level=6,
        export_png_optimize=True,
        export_fill_background=fill,
        export_background_color=None,
        export_comment_text="",
        export_comment_keep_default=False,
        export_resolution_scale=1.0,
        export_save_view=False,
    )


def _run_save_request(monkeypatch, preview, *, fill_setting: bool):
    opened: list[dict] = []
    renders: list[dict] = []
    controller = SimpleNamespace(
        widget=SimpleNamespace(state=_state()),
        store=SimpleNamespace(settings=_settings(fill=fill_setting)),
        open_export_dialog=lambda **kw: opened.append(kw) or None,
        _native_canvas_size=lambda: (32, 24),
    )
    monkeypatch.setattr(mc_export, "slot_ids_in_tree", lambda _root: {1})
    monkeypatch.setattr(mc_export, "has_exportable_pixels", lambda _c: True)
    monkeypatch.setattr(mc_export, "build_suggested_export_filename", lambda _c: "out")
    monkeypatch.setattr(
        mc_export,
        "render_export_preview",
        lambda c, w, h, bg, fill: renders.append({"fill": fill}) or preview,
    )
    mc_export.on_save_requested(controller)
    assert len(opened) == 1
    assert len(renders) == 1
    return opened[0], renders[0]


def test_save_request_renders_a_transparent_preview_and_reports_no_fill_for_opaque(monkeypatch):
    opened, render = _run_save_request(
        monkeypatch, _pixmap(alpha=255), fill_setting=False
    )
    assert render["fill"] is False, "the dialog composites fill itself; preview must stay transparent"
    assert opened["dialog_state"]["virtual_canvas_active"] is False


def test_save_request_enables_fill_when_the_composition_has_transparency(monkeypatch):
    opened, render = _run_save_request(
        monkeypatch, _pixmap(alpha=0), fill_setting=True
    )
    assert render["fill"] is False
    assert opened["dialog_state"]["virtual_canvas_active"] is True
    assert opened["dialog_state"]["fill_background"] is True, (
        "the remembered preference stays available for the dialog to seed its checkbox"
    )
