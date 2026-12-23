"""Multi Compare export: Fill background is gated on real transparency.

The dialog's Fill background option is only meaningful when the composition
actually has non-opaque pixels to paint and the chosen format keeps alpha.
Multi Compare supplies that answer from the transparent preview it already
renders (``fill_background=False``); the shared dialog composites the chosen
colour under that alpha so toggling the checkbox or colour updates the preview
without a re-render.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication

from domain.types import Color
from plugins.export.dialog import ExportDialog
from plugins.export.models import ExportDialogState
from resources.translations import add_i18n_root
from shared.image_processing.format_capability import formats_with_alpha, writable_formats
from tabs.multi_compare.services import gpu_export as gpu_export_module
from tabs.multi_compare.services.image_export import save_composite
from tabs.multi_compare.use_cases import export as mc_export
from ui.canvas_presentation.composition import CompositionPlan, LayerNode


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _pixmap(width=4, height=4, *, alpha=255, one_alpha=None) -> QPixmap:
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(10, 20, 30, alpha))
    if one_alpha is not None:
        image.setPixelColor(1, 1, QColor(10, 20, 30, one_alpha))
    return QPixmap.fromImage(image)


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


def test_an_opaque_preview_needs_no_background_fill(qapp):
    assert mc_export.preview_has_transparency(_pixmap(alpha=255)) is False
    assert mc_export.preview_has_transparency(_pixmap(alpha=255).toImage()) is False


def test_an_alpha_pixel_makes_the_fill_background_option_meaningful(qapp):
    assert mc_export.preview_has_transparency(_pixmap(alpha=0)) is True
    assert mc_export.preview_has_transparency(_pixmap(one_alpha=254)) is True
    assert mc_export.preview_has_transparency(_pixmap(alpha=0).toImage()) is True


def test_a_missing_or_foreign_preview_is_fail_closed(qapp):
    assert mc_export.preview_has_transparency(None) is False
    assert mc_export.preview_has_transparency(object()) is False
    assert mc_export.preview_has_transparency(QPixmap()) is False


def test_export_dialog_state_kwargs_fails_closed_by_default():
    fields = mc_export.export_dialog_state_kwargs(
        SimpleNamespace(store=SimpleNamespace(settings=_settings(fill=True)))
    )
    assert fields["virtual_canvas_active"] is False
    assert fields["fill_background"] is True


def test_export_dialog_state_kwargs_forwards_computed_availability():
    controller = SimpleNamespace(store=SimpleNamespace(settings=_settings(fill=True)))
    assert (
        mc_export.export_dialog_state_kwargs(
            controller, virtual_canvas_active=True
        )["virtual_canvas_active"]
        is True
    )
    assert (
        mc_export.export_dialog_state_kwargs(
            controller, virtual_canvas_active=False
        )["virtual_canvas_active"]
        is False
    )


def test_save_request_renders_a_transparent_preview_and_reports_no_fill_for_opaque(
    monkeypatch, qapp
):
    opened, render = _run_save_request(
        monkeypatch, _pixmap(alpha=255), fill_setting=False
    )
    assert render["fill"] is False, (
        "the dialog composites the fill colour itself; the preview must stay transparent"
    )
    assert opened["dialog_state"]["virtual_canvas_active"] is False


def test_save_request_enables_fill_when_the_composition_has_transparency(
    monkeypatch, qapp
):
    opened, render = _run_save_request(monkeypatch, _pixmap(alpha=0), fill_setting=True)
    assert render["fill"] is False
    assert opened["dialog_state"]["virtual_canvas_active"] is True
    assert opened["dialog_state"]["fill_background"] is True, (
        "the remembered preference stays available for the dialog to seed its checkbox"
    )


@pytest.mark.parametrize(
    ("alpha", "expected_enabled", "expected_checked", "expected_fill"),
    ((255, False, False, False), (0, True, True, True)),
    ids=("opaque-composition", "transparent-composition"),
)
def test_export_dialog_gate_reaches_the_shared_checkbox(
    qapp, alpha, expected_enabled, expected_checked, expected_fill
):
    add_i18n_root(Path("src/plugins/export/resources/i18n"))
    preview = _pixmap(alpha=alpha)
    controller = SimpleNamespace(store=SimpleNamespace(settings=_settings(fill=True)))
    fields = mc_export.export_dialog_state_kwargs(
        controller,
        virtual_canvas_active=mc_export.preview_has_transparency(preview),
    )
    state = ExportDialogState(
        **{k: v for k, v in fields.items() if k in ExportDialogState.__dataclass_fields__}
    )
    dialog = ExportDialog(
        dialog_state=state,
        preview_image=preview,
        suggested_filename="out",
        native_size=(4, 4),
    )
    dialog.show()
    qapp.processEvents()

    assert dialog.checkbox_fill_bg.isEnabled() is expected_enabled
    assert dialog.checkbox_fill_bg.isChecked() is expected_checked
    opts = dialog.get_export_options()
    assert opts["fill_background"] is expected_fill
    assert opts["fill_background_editable"] is expected_enabled
    assert (dialog._preview_fill_color() is not None) is expected_fill


class _FakeExportWidget:
    """Offscreen stand-in whose framebuffer clear uses the exporter's clear colour."""

    def __init__(self, width: int, height: int) -> None:
        self._width = width
        self._height = height
        self._allow_transparent_clear = True
        self._theme_background_color = QColor(0, 0, 0, 0)
        self._mc_overlay_debug = False
        self._export_canvas_viewport = None

    def rhi(self):
        return object()

    def devicePixelRatioF(self) -> float:  # noqa: N802
        return 1.0

    def update(self) -> None:
        pass

    def grabFramebuffer(self) -> QImage:  # noqa: N802
        image = QImage(self._width, self._height, QImage.Format.Format_RGBA8888)
        image.fill(self._theme_background_color)
        content = QColor(200, 40, 40, 255)
        for y in range(self._height):
            for x in range(self._width // 2):
                image.setPixelColor(x, y, content)
        return image


def _exporter_with_fake_widget(monkeypatch, size=(16, 8)):
    widget = _FakeExportWidget(*size)
    captured: dict = {}
    monkeypatch.setattr(
        gpu_export_module,
        "apply_canvas_render_plan",
        lambda _widget, plan: captured.update(plan=plan),
    )
    monkeypatch.setattr(
        gpu_export_module,
        "export_surface_size",
        lambda _widget, target: target,
    )
    monkeypatch.setattr(gpu_export_module, "resize_offscreen_widget", lambda *_a: None)
    monkeypatch.setattr(gpu_export_module, "show_offscreen_widget", lambda *_a: None)
    monkeypatch.setattr(gpu_export_module, "render_widget_frame", lambda *_a: None)
    monkeypatch.setattr(
        "ui.canvas_infra.rhi.rhi_backend.query_max_texture_size", lambda _rhi: 4096
    )
    exporter = gpu_export_module.MultiCompareGpuExporter()
    monkeypatch.setattr(exporter, "_ensure_widget", lambda: widget)
    composition = CompositionPlan(
        root=LayerNode(layer_id=1, image=None, zoom=1.0),
        canvas_w=size[0],
        canvas_h=size[1],
    )
    return exporter, widget, composition, captured


def _composed_export(monkeypatch, *, fill_background: bool, size=(16, 8)):
    """Run compose_export_image through the real MC GPU-exporter clear path."""
    exporter, widget, composition, captured = _exporter_with_fake_widget(
        monkeypatch, size=size
    )
    controller = SimpleNamespace(
        widget=SimpleNamespace(state=_state()),
        store=SimpleNamespace(settings=_settings(fill=fill_background)),
        _gpu_exporter=exporter,
        _compose_image=lambda w, h, background_color=None, fill_background=False: (
            exporter.render_to_qimage(
                composition,
                output_w=w,
                output_h=h,
                background_color=background_color,
                fill_background=fill_background,
            )
        ),
    )
    options = {
        "width": size[0],
        "height": size[1],
        "fill_background": fill_background,
        "background_color": (12, 34, 56, 255),
    }
    pil_image = mc_export.compose_export_image(controller, options)
    return pil_image, widget, captured


def _read_saved_rgba(output: str, fmt: str) -> Image.Image:
    """Read a saved alpha format back as RGBA.

    Pillow has no JXL plugin on the app venv, so JXL uses the same
    ``imagecodecs`` readback as ``test_mc_jxl_export.py``; readback is skipped
    only when neither decoder can open the file.
    """
    if fmt != "JXL":
        with Image.open(output) as saved:
            return saved.convert("RGBA")
    with open(output, "rb") as handle:
        assert handle.read(2) == b"\xff\x0a", "not a JXL codestream"
    try:
        import imagecodecs
        import numpy as np
    except ImportError:
        try:
            with Image.open(output) as saved:
                return saved.convert("RGBA")
        except Exception:
            pytest.skip("no JXL decoder available for readback")
    try:
        array = np.asarray(imagecodecs.imread(output))
    except Exception:
        pytest.skip("no JXL decoder available for readback")
    if array.ndim != 3 or array.shape[2] < 3:
        pytest.fail(f"unexpected decoded JXL shape: {array.shape}")
    if array.shape[2] == 3:
        return Image.fromarray(array, mode="RGB").convert("RGBA")
    return Image.fromarray(array[..., :4], mode="RGBA")


@pytest.mark.parametrize(
    "fmt", sorted(set(formats_with_alpha()) & set(writable_formats()))
)
def test_compose_and_save_keep_alpha_when_fill_is_off(monkeypatch, tmp_path, fmt):
    pil_image, widget, captured = _composed_export(monkeypatch, fill_background=False)
    gap = (12, 4)
    assert widget._theme_background_color.alpha() == 0
    assert captured["plan"].fill_rgba is None
    assert pil_image.getpixel(gap)[3] == 0
    assert pil_image.getpixel((2, 4)) == (200, 40, 40, 255)

    options = {
        "output_dir": str(tmp_path),
        "file_name": f"unfilled_{fmt.lower()}",
        "format": fmt,
        "quality": 95,
        "background_color": (12, 34, 56, 255),
    }
    output = save_composite(pil_image, options)
    rgba = _read_saved_rgba(output, fmt)
    assert rgba.getpixel(gap)[3] == 0
    assert all(
        abs(a - b) <= 8
        for a, b in zip(rgba.getpixel((2, 4))[:3], (200, 40, 40))
    )


@pytest.mark.parametrize(
    "fmt", sorted(set(formats_with_alpha()) & set(writable_formats()))
)
def test_compose_and_save_fill_the_gap_with_the_chosen_color(monkeypatch, tmp_path, fmt):
    pil_image, widget, captured = _composed_export(monkeypatch, fill_background=True)
    gap = (12, 4)
    assert widget._theme_background_color == QColor(12, 34, 56, 255)
    assert captured["plan"].fill_rgba == (12, 34, 56, 255)
    assert pil_image.getpixel(gap) == (12, 34, 56, 255)
    assert pil_image.getpixel((2, 4)) == (200, 40, 40, 255)

    options = {
        "output_dir": str(tmp_path),
        "file_name": f"filled_{fmt.lower()}",
        "format": fmt,
        "quality": 95,
        "background_color": (12, 34, 56, 255),
    }
    output = save_composite(pil_image, options)
    pixel = _read_saved_rgba(output, fmt).getpixel(gap)
    assert all(abs(a - b) <= 8 for a, b in zip(pixel[:3], (12, 34, 56)))
    assert pixel[3] == 255
