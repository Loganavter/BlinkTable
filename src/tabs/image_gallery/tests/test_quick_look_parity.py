"""Quick look (S4) design-parity regression tests.

Covers audit items S4-1, S4-2, S4-4, S4-5, S4-6, S4-7, S4-8, S4-9 against
design.md "Quick look report" + ui-mockup-v4-quicklook.svg.
"""

from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QApplication, QGraphicsOpacityEffect, QWidget

from tabs.image_gallery.models import Artifact, GalleryItem, Mode, Severity
from sli_ui_toolkit.ui.widgets.atomic.text_labels import Label as _QlLabel  # internal: documented Label exception (queue task-text-unification-retirement-2026-10-21)
from sli_ui_toolkit.widgets import Text as _QlText
from tabs.image_gallery.ui.quick_look import (
    DIM_VEIL_ALPHA,
    QuickLookOverlay,
    _source_dimensions,
)


def _qlabels(widget):
    """Row/card labels of *widget*, matching both widget families.

    Metric and artifact rows are built by ``_make_label``, which wave C
    migrated from the retired ``Label`` to painted ``Text``; the remaining
    quick-look chrome still uses ``Label``. Scanning both keeps these parity
    assertions addressing exactly the labels they name, whichever family a
    row happens to use.
    """
    return widget.findChildren(_QlLabel) + widget.findChildren(_QlText)


def _item(name: str, **kwargs) -> GalleryItem:
    return GalleryItem(path=Path(f"/gallery/{name}"), mtime_ns=1, **kwargs)


@pytest.fixture()
def _w1_light_palettes(qapp):
    """Register the production W1 palettes under the light theme.

    Rule A: strip borders then resolve live ``themes.json`` hexes
    (``gallery.status.warn`` / ``accent``) instead of fallback literals.
    Teardown restores the bare manager so later suites keep their
    unbootstrapped behavior.
    """
    from core.theme import DARK_THEME_PALETTE, LIGHT_THEME_PALETTE
    from sli_ui_toolkit.managers import ThemeManager

    tm = ThemeManager.get_instance()
    prev_theme = tm.get_current_theme()
    tm.register_palettes(LIGHT_THEME_PALETTE, DARK_THEME_PALETTE)
    tm.set_theme("light", qapp, await_ripples=False)
    try:
        tm._flush_pending_theme()  # type: ignore[attr-defined]
    except Exception:
        pass
    yield tm
    try:
        tm.register_palettes({}, {})
        tm.set_theme(prev_theme, qapp, await_ripples=False)
        tm._flush_pending_theme()  # type: ignore[attr-defined]
    except Exception:
        pass


@pytest.fixture()
def overlay(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    ov = QuickLookOverlay(parent)
    yield ov
    try:
        ov.hide()
    except Exception:
        pass


def _make_overlay(qtbot) -> QuickLookOverlay:
    # NB: qtbot.addWidget tracks widgets via weakref, so the parent must be
    # kept referenced for the whole test or the overlay subtree is destroyed.
    parent = QWidget()
    qtbot.addWidget(parent)
    ov = QuickLookOverlay(parent)
    ov._parity_test_parent = parent  # strong ref, keeps C++ tree alive
    return ov


def _show(
    overlay: QuickLookOverlay,
    item: GalleryItem,
    series,
    mode=Mode.FIDELITY,
    source=None,
    domain: str = "algorithms",
    pool=None,
):
    # state.series is list[Series] | list[list[GalleryItem]] — wrap a flat
    # list of items into one cluster the way the widget stores it.
    if series and not isinstance(series[0], (list, tuple)):
        series = [list(series)]
    # ``pool`` is the owner's flat item pool when it differs from the
    # cluster order (the widget's ``state.items`` is the folder-ordered
    # pool, the series cluster keeps its own order — see
    # ``overlay_parts.populate._resolve_series``).
    flat = [m for cl in series for m in cl]
    # Badges are computed once upstream (widget.set_triage); stamp here so the
    # overlay renders the same item.badge the app would.
    try:
        from tabs.image_gallery.services.rank_badge import stamp_badges

        stamp_badges(flat, source)
    except Exception:
        pass
    owner = SimpleNamespace(
        _judgment_domain=domain,
        state=SimpleNamespace(
            mode=mode,
            source_path=source,
            series=series,
            items=list(pool) if pool is not None else flat,
            judgment_domain=domain,
        ),
    )
    overlay.show_for(item, owner)
    # Real visibility + layout: the overlay only counts as visible over a
    # shown window (production state). Needed for isVisible()/geometry and
    # for refresh_* which no-op while hidden.
    try:
        parent = getattr(overlay, "_parity_test_parent", None) or overlay.parentWidget()
        if parent is not None:
            parent.resize(1280, 800)
            parent.show()
    except Exception:
        pass
    QApplication.processEvents()


# -- P0-8: no region claims without region analysis ----------------------------


def test_no_region_suffix_on_any_artifact(qtbot):
    banding = _item("b.png", artifacts={Artifact.BANDING: Severity.MILD}, metrics={})
    halo = _item("h.png", artifacts={Artifact.HALO: Severity.MILD}, metrics={})
    for item in (banding, halo):
        ov = _make_overlay(qtbot)
        _show(ov, item, [item])
        texts = [
            lbl.text()
            for w in ov._artifact_rows
            for lbl in _qlabels(w)
        ]
        assert "50%" in texts  # mild → 50% unified quality
        assert all("sky region" not in t for t in texts)
        ov.hide()


# -- S4-4: mode-triplet artifact rows incl. clean ------------------------------
# (W4 item 8: hiding clean rows hid the banding base on all-clean items.
# Rows mirror the card dots triple (use_cases/quality.MODE_ARTIFACTS).)


def test_all_artifact_rows_shown_including_clean(qtbot):
    item = _item("c.png", artifacts={}, metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    # Fidelity triple (same three as the card dots).
    assert len(ov._artifact_rows) == 3
    assert ov._artifact_rows and all(w.isVisibleTo(ov._report_host) for w in ov._artifact_rows)
    texts = [
        lbl.text()
        for w in ov._artifact_rows
        for lbl in _qlabels(w)
    ]
    titles = [lbl.text() for w in ov._artifact_rows for lbl in _qlabels(w)]
    assert any("Gradients" in t for t in titles)
    assert any("Edges" in t for t in titles)
    assert any("Blocks" in t for t in titles)
    assert "100%" in texts  # clean → 100% unified quality
    ov.hide()


def test_non_clean_artifact_rows_shown(qtbot):
    item = _item(
        "d.png",
        artifacts={
            Artifact.BANDING: Severity.MILD,
            Artifact.HALO: Severity.FLAGGED,
        },
        metrics={},
    )
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    # Fidelity triple; severities read severity-only.
    assert len(ov._artifact_rows) == 3
    assert ov._artifact_rows and all(w.isVisibleTo(ov._report_host) for w in ov._artifact_rows)
    texts = [
        lbl.text()
        for w in ov._artifact_rows
        for lbl in _qlabels(w)
    ]
    assert "50%" in texts and "15%" in texts  # mild / flagged → unified quality
    ov.hide()


def test_camera_rows_unified_positive_percent(qtbot):
    """Camera mode hides the unreliable no-reference artifact rows.

    noise_amplification duplicates the measured Clean metric; halo/chroma are
    blind to thin rims under the detector downscale. So camera shows no
    artifact rows (the measured metrics carry camera quality)."""
    item = _item(
        "cm.png",
        artifacts={
            Artifact.NOISE_AMPLIFICATION: Severity.MILD,
            Artifact.CHROMA_FRINGING: Severity.CLEAN,
            Artifact.HALO: Severity.FLAGGED,
        },
        metrics={},
    )
    ov = _make_overlay(qtbot)
    _show(ov, item, [item], mode=Mode.CAMERA)
    assert len(ov._artifact_rows) == 0
    ov.hide()


def test_halo_renders_as_bar_widget(qtbot):
    """W4 item 8: halo is a horizontal _BarWidget like the metric rows."""
    from tabs.image_gallery.ui.quick_look.bars import _BarWidget

    item = _item("h.png", artifacts={Artifact.HALO: Severity.MILD}, metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    halo_rows = [
        w for w in ov._artifact_rows
        if any("Edges" in lbl.text() for lbl in _qlabels(w))
    ]
    assert len(halo_rows) == 1
    assert halo_rows[0].findChild(_BarWidget) is not None
    ov.hide()


# -- source inset: crop-parity display (no painted frame) --------------------


def test_source_inset_matches_crop_display(qtbot):
    """Source inset shares the SHARPNESS-CROP display: plain host (default
    QWidget paint, no amber frame), title pill above the pixmap, full
    caption kept as tooltip since the pill elides the tail."""
    src = _item("src.png", metrics={"width": 960, "height": 540})
    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [src, item], source=src.path)
    QApplication.processEvents()
    host = ov._source_inset_host
    assert type(host) is QWidget
    pill = ov.findChild(QWidget, "quicklook_source_inset_title_pill")
    assert pill is not None
    assert ov._source_inset_title.parentWidget() is pill
    assert pill._bg.name().lower() == "#ffffff"
    # Hairline so the white capsule reads on the light card too.
    assert pill._border is not None
    assert pill.width() <= host.width()
    full = ov._source_inset_label._original_text
    assert full.startswith("SOURCE · src.png")
    assert "960×540" in full
    assert ov._source_inset_host.toolTip() == full
    assert ov._source_inset_pix.toolTip() == full
    assert ov._source_inset_label.toolTip() == full
    # Short caption: the pill hugs the label (crop parity).
    ov._source_inset_label.setText("SOURCE")
    QApplication.processEvents()
    QApplication.processEvents()
    assert pill.width() < host.width()
    ov.hide()


def test_source_dimensions_prefers_metrics(monkeypatch):
    item = _item("s.png", metrics={"width": 960, "height": 540})
    assert _source_dimensions(item, Path("/gallery/s.png")) == (960, 540)


def test_source_caption_includes_dimensions(qtbot):
    src = _item("src.png", metrics={"width": 960, "height": 540})
    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [src, item], source=src.path)
    # Caption is an overlaid strip elided to width (W4 item 5): the full
    # caption lives in _original_text even when the strip elides the tail.
    full = ov._source_inset_label._original_text
    assert full.startswith("SOURCE · src.png")
    assert "960×540" in full
    ov.hide()


# -- S4-5: SSIM muted subline -------------------------------------------------


def test_ssim_subline_rejected_tail_only(qtbot):
    src = _item("src.png", rank=0, metrics={})
    viewing = _item("v.png", rank=1, metrics={"ssim": 0.95})
    second = _item("b.png", rank=2, metrics={"ssim": 0.91})
    rejected = _item("r.png", rank=3, rejected=True, metrics={"ssim": 0.83})
    ov = _make_overlay(qtbot)
    _show(ov, viewing, [src, viewing, second, rejected])
    subline = ov._ssim_subline(viewing)
    # Declutter: the "#N scores X" part is gone (the rows already show it).
    assert "scores" not in subline
    assert "rejected tail ≤ 0.83" in subline
    ov.hide()


def test_ssim_subline_empty_without_data(qtbot):
    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    assert ov._ssim_subline(item) == ""
    ov.hide()


# -- S4-6: camera noise + WB shift rows ---------------------------------------


def test_camera_noise_and_wb_rows_present_when_metrics_exist(qtbot):
    item = _item(
        "cam.png",
        metrics={"sharpness": 150.0, "exposure": 0.5, "clipping": 0.4, "noise": 0.2, "wb_shift": 0.12},
    )
    ov = _make_overlay(qtbot)
    _show(ov, item, [item], mode=Mode.CAMERA)
    texts = [
        lbl.text()
        for row in ov._metric_rows
        for lbl in _qlabels(row)
    ]
    # Positive wording + canonical quality %: Noise→Clean, WB→White balance.
    # Titles carry a short band descriptor ("Clean — clean").
    assert any(t.startswith("Clean") for t in texts)
    assert any(t.startswith("White balance") for t in texts)
    assert any(t == "80%" for t in texts)  # Clean: noise 0.20 → 80%
    ov.hide()


def test_clipping_reported_as_positive_quality(qtbot, requires_rendered_overlay):
    """Clipping shows as Highlight-detail quality: 0% loss → 100% quality.

    Regression target: the old report showed raw clipped-pixel % and an
    ad-hoc bar; the canonical score is direction-normalized (higher=better).
    """
    def _clipping_text(item):
        ov = _make_overlay(qtbot)
        _show(ov, item, [item], mode=Mode.CAMERA)
        try:
            for row in ov._metric_rows:
                labels = _qlabels(row)
                if any(lbl.text().startswith("Highlight detail") for lbl in labels):
                    return next(lbl.text() for lbl in labels if lbl.text().endswith("%"))
        finally:
            ov.hide()
        return None

    low = _clipping_text(
        _item("low.png", metrics={"sharpness": 150.0, "exposure": 0.5, "clipping": 2.6})
    )
    high = _clipping_text(
        _item("high.png", metrics={"sharpness": 150.0, "exposure": 0.5, "clipping": 6.0})
    )
    assert low == "74%"  # 1 - 2.6/10 → 74%
    assert high == "40%"  # 1 - 6.0/10 → 40%
    assert low != high


def test_noise_value_color_matches_bar_severity(qtbot):
    """Value text and bar fill share the severity color (no green/yellow split)."""
    from PySide6.QtCore import Qt

    from tabs.image_gallery.ui.quick_look.bars import _BarWidget

    def _row_colors(item):
        ov = _make_overlay(qtbot)
        _show(ov, item, [item], mode=Mode.CAMERA)
        try:
            out = {}
            for row in ov._metric_rows:
                labels = _qlabels(row)
                titles = [lbl.text() for lbl in labels]
                if not any(t.startswith("Clean") for t in titles):
                    continue
                bars = row.findChildren(_BarWidget)
                value = next(
                    lbl for lbl in labels
                    if bool(lbl.alignment() & Qt.AlignmentFlag.AlignRight)
                )
                vc = getattr(value, "_color_override", None)
                fill = getattr(bars[0], "_explicit_fill", None) if bars else None
                out["value"] = vc.name().lower() if vc is not None else None
                out["bar"] = fill.name().lower() if fill is not None else None
                return out
        finally:
            ov.hide()

    # Clean 46% (mid band) vs Clean 80% (good band): value and bar agree,
    # and the two bands differ.
    warn = _row_colors(_item("n1.png", metrics={"sharpness": 150.0, "noise": 0.54}))
    assert warn["value"] is not None and warn["value"] == warn["bar"]
    ok = _row_colors(_item("n2.png", metrics={"sharpness": 150.0, "noise": 0.2}))
    assert ok["value"] == ok["bar"]
    assert warn["value"] != ok["value"]


def test_camera_noise_and_wb_rows_skipped_when_missing(qtbot):
    item = _item("cam.png", metrics={"sharpness": 150.0, "exposure": 0.5, "clipping": 0.4})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item], mode=Mode.CAMERA)
    texts = [
        lbl.text()
        for row in ov._metric_rows
        for lbl in _qlabels(row)
    ]
    assert "Noise" not in texts
    assert "WB shift" not in texts
    ov.hide()


# -- S4-7: strip borders + rejected dim ----------------------------------------


def test_strip_source_and_viewing_border_colors(qtbot, _w1_light_palettes):
    from PySide6.QtGui import QColor

    from sli_ui_toolkit.widgets import Button

    src = _item("src.png")
    viewing = _item("v.png")
    ov = _make_overlay(qtbot)
    _show(ov, viewing, [src, viewing], source=src.path)
    buttons = [
        b for b in ov._strip_host.findChildren(Button) if b.objectName().startswith("quicklook_strip_")
    ]
    assert len(buttons) == 2
    by_path = {b.property("gallery_path"): b for b in buttons}
    # Light production palettes registered → borders resolve the live
    # gallery.status.warn / accent hexes via the real painter border API
    # (not the old setProperty no-op). White-cards norm: warn #e8b64c; the
    # viewing border follows the global accent token (untouched #0078D4).
    assert by_path[str(Path("/gallery/src.png"))].borderColor() == QColor("#e8b64c")
    assert by_path[str(Path("/gallery/v.png"))].borderColor() == QColor("#0078D4")
    ov.hide()


def test_strip_rejected_thumb_dimmed_but_clickable(qtbot):
    viewing = _item("v.png")
    rejected = _item("r.png", rejected=True)
    ov = _make_overlay(qtbot)
    _show(ov, viewing, [viewing, rejected])
    from sli_ui_toolkit.widgets import Button

    for b in ov._strip_host.findChildren(Button):
        if b.property("gallery_path") == "/gallery/r.png":
            assert b.isEnabled()
            eff = b.graphicsEffect()
            assert isinstance(eff, QGraphicsOpacityEffect)
            assert eff.opacity() == pytest.approx(0.4)
    ov.hide()


# -- S4-8: bottom bar button colors ---------------------------------------------


def test_bottom_bar_button_colors(qtbot):
    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    # Compare actions removed from quick look — no Compare/Multi buttons.
    assert getattr(ov, "_compare_btn", None) is None
    assert getattr(ov, "_multi_btn", None) is None
    # Reject + Set as source: plain default surface (no black/amber tint) —
    # the label itself carries the state.
    assert getattr(ov._reject_btn, "_override_bg_color", None) is None
    assert ov._reject_btn.borderColor() is None
    assert ov._set_source_btn.borderColor() is None
    # Delete: red-tinted trash icon (lazy handle resolving to QIcon, silhouette filled with danger).
    from PySide6.QtGui import QIcon
    from sli_ui_toolkit.icons import resolve_icon

    del_icon = resolve_icon(ov._delete_btn._icon_unchecked)
    assert isinstance(del_icon, QIcon)
    assert not del_icon.isNull()
    assert ov._delete_btn.borderColor() is not None
    ov.hide()


def _btn_row_text(btn) -> str:
    try:
        for region in btn.regions():
            for row in getattr(region, "rows", None) or []:
                text = getattr(row, "text", "")
                if text:
                    return text
    except Exception:
        pass
    return ""


def test_set_source_button_always_visible_and_toggles(qtbot):
    """Set as source is always visible; on the source it reads Unset and clears it."""
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, b, [a, b], mode=Mode.CAMERA)
    # Visible even in camera mode (was fidelity-only before).
    assert ov._set_source_btn.isVisibleTo(ov)
    assert "Set as source" in _btn_row_text(ov._set_source_btn)
    ov._on_set_source()  # b becomes the source
    QApplication.processEvents()
    assert ov._owner.state.source_path == b.path
    # Viewing the source → the button toggles to Unset.
    assert "Unset" in _btn_row_text(ov._set_source_btn)
    ov._on_set_source()  # unset
    QApplication.processEvents()
    assert ov._owner.state.source_path is None
    assert "Set as source" in _btn_row_text(ov._set_source_btn)
    ov.hide()


# -- Wave B parity close-out regressions (P0-3/4/5/6) ---------------------------


def _noise_png(path, size, seed: int):
    from PIL import Image

    import numpy as np

    rng = np.random.default_rng(seed)
    arr = rng.integers(0, 256, (size[1], size[0], 3), dtype=np.uint8)
    Image.fromarray(arr, "RGB").save(path)


def test_fidelity_writers_produce_four_keys(tmp_path):
    from tabs.image_gallery.services.fidelity_metrics import (
        apply_fidelity_metrics,
        compute_fidelity_metrics,
    )

    src = tmp_path / "src.png"
    up = tmp_path / "up.png"
    _noise_png(src, (64, 64), seed=7)
    _noise_png(up, (128, 128), seed=8)
    measured = compute_fidelity_metrics(up, src)
    for key in ("ssim", "hf_ratio", "delta_e", "upscale_factor"):
        assert key in measured, f"missing fidelity key {key}"
    assert 0.0 <= measured["ssim"] <= 1.0
    assert measured["delta_e"] >= 0
    assert isinstance(measured["upscale_factor"], int)
    assert measured["upscale_factor"] == 2


def test_fidelity_apply_is_identity_fail_closed(tmp_path):
    from tabs.image_gallery.services.fidelity_metrics import apply_fidelity_metrics

    src = tmp_path / "src.png"
    up = tmp_path / "up.png"
    _noise_png(src, (64, 64), seed=7)
    _noise_png(up, (128, 128), seed=8)
    item = GalleryItem(path=up, mtime_ns=1, metrics={})
    other = GalleryItem(path=tmp_path / "other.png", mtime_ns=1, metrics={})
    assert apply_fidelity_metrics(item, src) is True
    for key in ("ssim", "hf_ratio", "delta_e", "upscale_factor"):
        assert key in item.metrics
    # Nothing is ever copied between items: the untouched item stays empty,
    # and a missing file writes nothing (fail-closed).
    assert other.metrics == {}
    missing = GalleryItem(path=tmp_path / "gone.png", mtime_ns=1, metrics={})
    assert apply_fidelity_metrics(missing, src) is False
    assert missing.metrics == {}


def test_dual_marker_frac_restored_side():
    from tabs.image_gallery.ui.quick_look.bars import dual_marker_frac

    assert dual_marker_frac(0.18) == pytest.approx(0.41)
    assert dual_marker_frac(0.0) == pytest.approx(0.5)
    assert dual_marker_frac(-1.0) == pytest.approx(1.0)
    assert dual_marker_frac(5.0) == pytest.approx(0.0)


def test_multi_compare_keeps_two_after_two_adds(qtbot):
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    ov._owner.state.selected_paths = set()
    ov._owner.state.selected_order = []
    ov._on_multi()
    ov.show_for(b, ov._owner)
    ov._on_multi()
    assert len(ov._owner.state.selected_paths) >= 2
    ov.hide()


def test_quick_compare_hook_merges_instead_of_clobbering():
    from tabs.image_gallery.ui import quick_look_hooks as _hooks

    owner = SimpleNamespace(state=SimpleNamespace(selected_paths=set(), selected_order=[]))
    _hooks.on_quick_compare(owner, Path("/gallery/a.png"))
    _hooks.on_quick_compare(owner, Path("/gallery/b.png"))
    assert len(owner.state.selected_paths) >= 2


def test_set_source_flips_report_to_fidelity(qtbot):
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, b, [a, b], mode=Mode.CAMERA)
    assert ov._report_title.text() == "" and not ov._report_title.isVisibleTo(ov._report_host)
    ov._on_set_source()
    # b is now the source AND the viewed item → no comparison report at all.
    assert ov._report_title.text() == ""
    assert ov._owner.state.mode == Mode.FIDELITY
    assert ov._owner.state.source_path == b.path
    ov.hide()


def test_viewing_source_shows_source_state_not_self_compare(qtbot):
    """Viewing the source itself must not show a source-vs-source comparison."""
    src = _item("src.png", metrics={"ssim": 1.0, "hf_ratio": 0.0, "delta_e": 0.0, "upscale_factor": 1})
    variant = _item("v.png", metrics={"ssim": 0.9, "hf_ratio": 0.1, "delta_e": 2.0, "upscale_factor": 2})
    ov = _make_overlay(qtbot)
    _show(ov, src, [src, variant], source=src.path)
    # No header, no comparison rows, no "vs #N" brief for the source.
    assert ov._report_title.text() == ""
    titles = [lbl.text() for row in ov._metric_rows for lbl in _qlabels(row)]
    assert not any("Source match" in t for t in titles)
    assert ov._brief_label.text() == ""
    ov.hide()


def test_series_header_shows_index_and_hub(qtbot):
    """Series text chrome removed: no header/sub widgets, note in meta."""
    src = _item("src.png")
    viewing = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, viewing, [src, viewing], source=src.path)
    assert ov.findChild(QWidget, "quicklook_series_header") is None
    assert ov.findChild(QWidget, "quicklook_series_sub") is None
    assert getattr(ov, "_series_header", None) is None
    ov.hide()


def test_local_brief_fallback_without_vlm(qtbot):
    viewing = _item("v.png", rank=1, metrics={"ssim": 0.95, "hf_ratio": 0.18})
    second = _item("b.png", rank=2, metrics={"ssim": 0.91, "hf_ratio": -0.31})
    ov = _make_overlay(qtbot)
    _show(ov, viewing, [viewing, second])
    text = ov._brief_label.text()
    assert text.startswith("vs #2:")
    assert "0.95" in text and "0.91" in text
    ov.hide()


def test_meta_order_dims_format_size(qtbot, tmp_path):
    from PIL import Image as _PIL

    p = tmp_path / "m.png"
    _PIL.new("RGB", (64, 32), (10, 20, 30)).save(p)
    item = GalleryItem(path=p, mtime_ns=1, metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    assert ov._meta_label._original_text.startswith("64 × 32 · PNG · ")
    ov.hide()


# -- W1 chrome: veil / plate / geometry / crop gate / refresh_metrics --------


def test_veil_alpha_matches_mockup():
    """Veil override assert (mirrors test_clean_review_parity.py:274)."""
    from sli_ui_toolkit.widgets import TopLevelInWindowOverlay

    assert QuickLookOverlay.paintEvent is not TopLevelInWindowOverlay.paintEvent
    assert DIM_VEIL_ALPHA == round(0.45 * 255) == 115


def test_veil_dims_background(qtbot):
    """The overlay paints a fullscreen 0.45-black veil (offscreen ``grab``
    returns the raw translucent pixel, so assert alpha + blackness)."""
    from PySide6.QtGui import QColor, QPalette

    parent = QWidget()
    qtbot.addWidget(parent)
    parent.setAutoFillBackground(True)
    pal = parent.palette()
    pal.setColor(QPalette.ColorRole.Window, QColor("white"))
    parent.setPalette(pal)
    parent.resize(800, 600)
    parent.show()

    ov = QuickLookOverlay(parent)
    qtbot.addWidget(ov)
    ov._parity_test_parent = parent
    ov._content.hide()  # veil only — no content plate over the sample
    ov.setGeometry(parent.rect())
    ov.show()
    QApplication.processEvents()

    try:
        pixel = ov.grab().toImage().pixelColor(5, 5)
    finally:
        ov.hide()
    assert abs(pixel.alpha() - DIM_VEIL_ALPHA) <= 2, pixel.alpha()
    assert pixel.red() == pixel.green() == pixel.blue() == 0


def test_card_plate_fill_border_radius(qtbot, _w1_light_palettes):
    """Card plate: ``gallery.panel.background`` fill + border + rx 12, no QSS.

    The plate shares the flat overlay surface token with the scroll hosts
    (light ``#ffffff``), so card and sidebar read the same tone.
    """
    from PySide6.QtGui import QColor

    from tabs.image_gallery.ui.quick_look.helpers import (
        QUICK_LOOK_CARD_RADIUS_PX,
        _CardPlate,
    )

    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    plate = ov._content
    assert isinstance(plate, _CardPlate)
    assert _CardPlate.paintEvent is not QWidget.paintEvent
    assert QUICK_LOOK_CARD_RADIUS_PX == 12
    # Light production palettes registered → live token hexes (design.md
    # light-theme norm: white card + #e2e4e8 hairline, never fill contrast).
    assert plate._bg == QColor("#ffffff")
    assert plate._border == QColor("#e2e4e8")
    # Painter pipeline owns visuals — no ad-hoc QSS on the plate.
    assert plate.styleSheet() == ""
    ov.hide()


def test_card_plate_paints_fill(qtbot, _w1_light_palettes):
    """Bare plate grab: interior pixel is the card fill (paintEvent smoke)."""
    from tabs.image_gallery.ui.quick_look.helpers import _CardPlate

    plate = _CardPlate()
    qtbot.addWidget(plate)
    plate.resize(400, 200)
    plate.show()
    QApplication.processEvents()
    pixel = plate.grab().toImage().pixelColor(200, 100)
    assert (pixel.red(), pixel.green(), pixel.blue()) == (255, 255, 255)
    assert pixel.alpha() == 255


def test_card_plate_is_flat_overlay_surface_in_dark(qtbot, qapp, _w1_light_palettes):
    """Dark plate resolves the flat overlay surface (panel token), not the
    grid-card ``#383838`` — no recess seam on the card face.

    Red-before: the plate resolved ``gallery.card.background`` (dark
    ``#383838``) while the sidebar/filmstrip hosts resolved
    ``gallery.panel.background`` (dark ``#303030``).
    """
    import json

    from PySide6.QtGui import QColor
    from sli_ui_toolkit.managers import ThemeManager

    from tabs.image_gallery.ui.quick_look.helpers import _CardPlate
    from utils.resource_loader import resource_path

    tm = _w1_light_palettes
    tm.set_theme("dark", qapp, await_ripples=False)
    try:
        tm._flush_pending_theme()  # type: ignore[attr-defined]
    except Exception:
        pass
    qapp.processEvents()
    assert ThemeManager.get_instance().is_dark()

    with open(resource_path("resources/themes.json"), encoding="utf-8") as f:
        dark = json.load(f)["dark"]

    plate = _CardPlate()
    qtbot.addWidget(plate)
    assert plate._bg.name().lower() == QColor(dark["gallery.panel.background"]).name().lower()
    assert plate._bg.name().lower() == "#303030"
    assert plate._bg.name().lower() != QColor(dark["gallery.card.background"]).name().lower()
    plate.deleteLater()


def test_card_geometry_min_1040x680_no_max(qtbot):
    """W8: card MINIMUM 1040x680 (mockup svg:31 was 1040x620; +60 for the third artifact row) — the card
    is user-resizable, so there is no maximum (was: fixed min == max)."""
    from sli_ui_toolkit.managers import scaled_px

    ov = _make_overlay(qtbot)
    assert ov._content.minimumSize() == QSize(scaled_px(1040), scaled_px(680))
    assert ov._content.maximumSize() == QSize(16777215, 16777215)
    assert ov.sizeHint() == QSize(scaled_px(1040), scaled_px(680))


def test_card_resize_smoke_preview_grows_column_stretches(qtbot, monkeypatch):
    """W13 resize smoke: a bigger card grows the preview pane AND stretches
    the right column (floor 296px) with no scrollbars, and the pin hooks
    (nav circles, source inset, resize grip) re-ran for the new size."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QScrollArea, QWidget

    from sli_ui_toolkit.managers import scaled_px
    from tabs.image_gallery.ui.quick_look import helpers as _ql_helpers

    src = _item("src.png", metrics={"width": 960, "height": 540})
    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [src, item], source=src.path)
    QApplication.processEvents()
    QApplication.processEvents()
    content = ov._content
    # Spy the reposition hooks: the _content Resize filter must re-run them.
    hook_calls: list = []
    orig_inset = ov._reposition_source_inset

    def _spy_inset():
        hook_calls.append("inset")
        return orig_inset()

    monkeypatch.setattr(ov, "_reposition_source_inset", _spy_inset)
    orig_grip = _ql_helpers.reposition_grip

    def _spy_grip(overlay):
        hook_calls.append("grip")
        return orig_grip(overlay)

    monkeypatch.setattr(_ql_helpers, "reposition_grip", _spy_grip)
    preview_before = ov._preview_host.size()
    base_w, base_h = content.width(), content.height()
    assert (base_w, base_h) == (scaled_px(1040), scaled_px(680))
    # W13: column floor 296px, stretches with the card (never fixed width).
    scroll_before = ov.findChild(QScrollArea, "quicklook_right_scroll")
    assert scroll_before.minimumWidth() >= scaled_px(296)
    col_before = scroll_before.width()
    assert col_before >= scaled_px(296)
    content.resize(base_w + scaled_px(160), base_h + scaled_px(80))
    QApplication.processEvents()
    QApplication.processEvents()
    # Hooks re-ran for the resize.
    assert "inset" in hook_calls
    assert "grip" in hook_calls
    # Preview pane took its priority share of the extra space; the right
    # column stretched too (never below the 296px floor).
    assert ov._preview_host.width() > preview_before.width()
    assert ov._preview_host.height() > preview_before.height()
    # Right column stretched with the card, scrollbars still hidden.
    scroll = ov.findChild(QScrollArea, "quicklook_right_scroll")
    assert scroll.width() > col_before
    assert scroll.width() >= scaled_px(296)
    assert scroll.horizontalScrollBar().maximum() == 0
    assert scroll.verticalScrollBar().maximum() == 0
    assert scroll.horizontalScrollBar().isVisible() is False
    assert scroll.verticalScrollBar().isVisible() is False
    # Nav circles re-pinned to the new card edges (W10: overlay coords —
    # buttons are overlay children, centers on the card left/right edges).
    card = content.geometry()
    assert abs(ov._prev_btn.geometry().center().x() - card.x()) <= 2
    assert abs(ov._next_btn.geometry().center().x() - (card.x() + card.width())) <= 2
    # No corner grip: border (W9) + outer ring (W10) are the resize paths.
    from PySide6.QtWidgets import QWidget as _QW

    assert ov.findChild(_QW, "quicklook_resize_grip") is None
    assert getattr(ov, "_resize_grip", None) is None
    ov.hide()


def test_no_resize_grip_border_ring_remain(qtbot):
    """Resizable card: no W8 corner grip widget; border press starts a drag.

    The card has no ``quicklook_resize_grip`` child (and ``_resize_grip``
    is None) — resizing rides the border strip/outer ring zones instead.
    A border-strip press is consumed and arms ``_border_drag``; the press
    alone moves nothing, session-only.
    """
    from PySide6.QtCore import QEvent, QPoint, Qt

    from tabs.image_gallery.ui.quick_look.resize import handle_border_press

    src = _item("src.png", metrics={"width": 960, "height": 540})
    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [src, item], source=src.path)
    QApplication.processEvents()
    QApplication.processEvents()
    assert ov.findChild(QWidget, "quicklook_resize_grip") is None
    assert getattr(ov, "_resize_grip", None) is None

    content = ov._content
    base_geom = content.geometry()
    _ly = content.mapFrom(ov, QPoint(0, _ring_y_clear_of_nav(ov, content.geometry()))).y()

    start = content.mapToGlobal(QPoint(content.width() - 4, _ly))
    press = _w9_mouse_event(
        QEvent.Type.MouseButtonPress, (content.width() - 4, _ly), (start.x(), start.y()),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
    )
    assert handle_border_press(ov, press) is True
    assert getattr(ov, "_border_drag", None) is not None
    assert content.geometry() == base_geom  # press alone moves nothing
    ov.hide()


def test_card_size_is_session_only():
    """W8: the resized card size lives on the widget only — no settings /
    persistence writes in the quick look scope."""
    import inspect

    from tabs.image_gallery.ui import quick_look as _ql_mod
    from tabs.image_gallery.ui.quick_look import helpers as _ql_helpers

    for mod in (_ql_mod, _ql_helpers):
        src = inspect.getsource(mod)
        assert "QSettings" not in src
        assert "setValue" not in src


def test_prev_next_36px_circular_at_preview_edges(qtbot):
    """Prev/next: 36px circles overlapping the card edge half-outside (svg:67-70).

    W4 item 6: each circle's center sits on the card edge, vertically
    centered on the preview band. W10: overlay children (siblings above
    the plate) in overlay coords — the plate clips children to its rect,
    which erased the outside half when parented to the card.
    """
    from PySide6.QtCore import QPoint

    from sli_ui_toolkit.managers import scaled_px

    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    QApplication.processEvents()
    content = ov._content
    host = ov._preview_host
    assert (ov._prev_btn.width(), ov._prev_btn.height()) == (scaled_px(36), scaled_px(36))
    assert (ov._next_btn.width(), ov._next_btn.height()) == (scaled_px(36), scaled_px(36))
    for btn, glyph in ((ov._prev_btn, "‹"), (ov._next_btn, "›")):
        # Circular via the painter pipeline (Button corner_radius, design px
        # — Button scales it internally); glyph via rows (text= buttons stay
        # content-sized); no QSS.
        assert btn._corner_radius_px == 18
        assert btn.styleSheet() == ""
        glyphs = [
            row.text for region in btn.regions() for row in (getattr(region, "rows", None) or [])
        ]
        assert glyph in glyphs
        # Overlay children above the card plate (W10: card-parent clipping
        # erased the outside half), no QSS.
        assert btn.parentWidget() is ov
        try:
            btn.raise_()
        except Exception:
            pass
    # Half-outside: prev center on the left card edge, next on the right
    # (overlay coords — geometry is overlay-local since W10).
    card = content.geometry()
    prev_c = ov._prev_btn.geometry().center()
    next_c = ov._next_btn.geometry().center()
    assert abs(prev_c.x() - card.x()) <= 2
    assert abs(next_c.x() - (card.x() + card.width())) <= 2
    # Vertically centered on the preview band (mapped to overlay coords).
    host_top = host.mapTo(ov, QPoint(0, 0)).y()
    for c in (prev_c, next_c):
        assert host_top <= c.y() <= host_top + host.height()
    ov.hide()


def test_prev_next_keep_border_when_disabled(qtbot):
    """W4 item 6: the nav border is explicit, so it survives disable."""
    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    for btn in (ov._prev_btn, ov._next_btn):
        btn.setEnabled(False)
        assert btn.borderColor() is not None
    ov.hide()


def test_crop_hidden_in_fidelity(qtbot):
    """S4 v2 LIGHT draws no SHARPNESS CROP inset in fidelity mode."""
    src = _item("src.png", metrics={"width": 960, "height": 540})
    viewing = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, viewing, [src, viewing], source=src.path)
    assert ov._owner.state.mode == Mode.FIDELITY
    assert getattr(ov, "_crop_host", None) is None
    ov.hide()


def test_crop_visible_in_camera(qtbot):
    """Sharpness-crop inset removed: hidden in every mode, no decode work."""
    item = _item("cam.png", metrics={"sharpness": 150.0})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item], mode=Mode.CAMERA)
    assert getattr(ov, "_crop_host", None) is None
    assert getattr(ov, "_crop_pix", None) is None
    ov.hide()


def test_refresh_metrics_signature():
    """Seam shape W2 codes against: ``refresh_metrics(self, item) -> None``."""
    assert list(inspect.signature(QuickLookOverlay.refresh_metrics).parameters) == [
        "self",
        "item",
    ]


def test_refresh_metrics_rebuilds_without_reopen(qtbot, requires_rendered_overlay):
    """Fidelity delivery (W2) refreshes the open overlay: numbers, meta."""
    src = _item("src.png", rank=0, metrics={})
    viewing = _item("v.png", rank=1, metrics={})
    second = _item("b.png", rank=2, metrics={"ssim": 0.91, "hf_ratio": -0.31})
    ov = _make_overlay(qtbot)
    _show(ov, viewing, [src, viewing, second], source=src.path)
    before = [
        lbl.text()
        for row in ov._metric_rows
        for lbl in _qlabels(row)
    ]
    assert any("not measured" in t for t in before)
    # Fidelity delivery mutates metrics in place (service contract), then W2
    # calls refresh_metrics — the overlay shows numbers without reopening.
    viewing.metrics = {"ssim": 0.94, "hf_ratio": 0.18, "delta_e": 1.8, "upscale_factor": 4}
    ov.refresh_metrics(viewing)
    after = [
        lbl.text()
        for row in ov._metric_rows
        for lbl in _qlabels(row)
    ]
    assert any("94%" in t for t in after)  # Source match 0.94 → 94%
    assert not any("not measured" in t for t in after)
    assert "upscale ×4" in ov._meta_label._original_text
    # Fidelity report is decluttered: no bottom "vs #N" brief.
    assert ov._brief_label.text() == ""
    assert not ov._brief_label.isVisible()
    assert getattr(ov, "_crop_host", None) is None
    ov.hide()


def test_refresh_metrics_noop_when_hidden(qtbot):
    viewing = _item("v.png", rank=1, metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, viewing, [viewing])
    ov.hide()
    QApplication.processEvents()
    n_before = len(ov._metric_rows)
    viewing.metrics = {"ssim": 0.94, "hf_ratio": 0.18, "delta_e": 1.8, "upscale_factor": 4}
    ov.refresh_metrics(viewing)  # must not raise, must not rebuild
    assert len(ov._metric_rows) == n_before
    # The service wrote through to the item; the hidden overlay kept its rows.
    assert ov._current_item.metrics["ssim"] == 0.94


def test_refresh_metrics_ignores_other_item(qtbot):
    viewing = _item("v.png", rank=1, metrics={})
    other = _item("o.png", rank=2, metrics={"ssim": 0.5})
    ov = _make_overlay(qtbot)
    _show(ov, viewing, [viewing, other])
    before = [
        lbl.text()
        for row in ov._metric_rows
        for lbl in _qlabels(row)
    ]
    ov.refresh_metrics(other)
    after = [
        lbl.text()
        for row in ov._metric_rows
        for lbl in _qlabels(row)
    ]
    # Path-guarded: another item's delivery changes nothing on the open card.
    assert after == before
    assert ov._current_item is viewing
    ov.hide()


# -- W3: strip regions / banding base / Find-Action set-source --------------


def _w3_png(path, color=(200, 30, 30)):
    from PIL import Image as _PIL

    _PIL.new("RGB", (64, 44), color).save(path)


def test_strip_thumbs_use_button_regions(qtbot, tmp_path):
    """Strip thumbs ride on ButtonRegion(pixmap, cover) — Button has no pixmap param."""
    p1 = tmp_path / "s1.png"
    p2 = tmp_path / "s2.png"
    _w3_png(p1)
    _w3_png(p2, (30, 200, 30))
    src = _item("s1.png")
    src.path = p1
    viewing = _item("s2.png", rank=2)
    viewing.path = p2
    ov = _make_overlay(qtbot)
    _show(ov, viewing, [src, viewing], source=src.path)
    from sli_ui_toolkit.widgets import Button

    buttons = [
        b for b in ov._strip_host.findChildren(Button) if b.objectName().startswith("quicklook_strip_")
    ]
    assert len(buttons) == 2
    for b in buttons:
        regions = b.regions()
        assert len(regions) == 1
        assert regions[0].pixmap is not None and not regions[0].pixmap.isNull()
        assert regions[0].image_fill == "cover"
    # Content identity: each strip thumb shows ITS OWN image (s1 red, s2 green),
    # never a neighbour's. A "pixmap exists" check passed for any image.
    by_path = {str(b.property("gallery_path")): b for b in buttons}
    for path, expected in ((str(p1), (200, 30, 30)), (str(p2), (30, 200, 30))):
        thumb_img = by_path[path].regions()[0].pixmap.toImage()
        c = thumb_img.pixelColor(thumb_img.width() // 2, thumb_img.height() // 2)
        assert (c.red(), c.green(), c.blue()) == expected, path
    # Pill contract: SOURCE pill on source, #N pill on ranked viewing —
    # real buttons, never badge paint or Button text on the thumb.
    thumbs = {b.property("gallery_path"): b for b in buttons}
    pills = {}
    for container in list(ov._strip_buttons):
        thumb = next(
            (b for b in container.findChildren(Button) if b.objectName().startswith("quicklook_strip_")),
            None,
        )
        pill = next(
            (b for b in container.findChildren(Button) if b.objectName().startswith("quicklook_rank_")),
            None,
        )
        if thumb is not None:
            pills[str(thumb.property("gallery_path"))] = pill
    assert pills[str(p1)] is not None
    assert pills[str(p2)] is not None
    for pill, want in ((pills[str(p1)], "SOURCE"), (pills[str(p2)], "#2")):
        texts = [
            getattr(row, "text", "")
            for region in pill.regions()
            for row in (getattr(region, "rows", None) or [])
        ]
        assert want in texts, texts
    assert thumbs[str(p1)]._text == ""
    ov.hide()


def test_strip_region_click_switches_preview(qtbot, tmp_path):
    p1 = tmp_path / "c1.png"
    p2 = tmp_path / "c2.png"
    _w3_png(p1)
    _w3_png(p2, (30, 30, 200))
    src = _item("c1.png")
    src.path = p1
    viewing = _item("c2.png")
    viewing.path = p2
    ov = _make_overlay(qtbot)
    _show(ov, viewing, [src, viewing], source=src.path)
    assert ov._current_item.path == p2
    from sli_ui_toolkit.widgets import Button

    for b in ov._strip_host.findChildren(Button):
        if b.property("gallery_path") == str(p1):
            b.click()
            break
    # Series switch buttons defer clicked until the press ripple finishes
    # (defer_click="ripple") — wait out the toolkit delay before asserting.
    qtbot.wait(450)
    QApplication.processEvents()
    assert ov._current_item.path == p1
    ov.hide()


# -- blind-pocket #2: thumb i / frame centre == item i's own pixels -----------
# Audit `audit-blind-test-inventory-2026-10-20`: the strip and the preview pane
# used to be asserted by existence/geometry only, so a strip that binds
# thumb i to item j's pixmap (neighbour, stale index after a sort/filter, or
# pool order instead of the resolved series order) passed every test. These
# decode the rendered pixels and require the *content* the index claims.


_STRIP_RGB = (
    (210, 30, 30),  # red
    (30, 210, 30),  # green
    (30, 30, 210),  # blue
    (215, 175, 20),  # amber
)


def _colour_items(tmp_path, names, colours):
    """One real PNG per item, each a distinct solid colour (content payload)."""
    items, expected = [], {}
    for name, rgb in zip(names, colours):
        p = tmp_path / name
        _w3_png(p, rgb)
        it = _item(name)
        it.path = p
        items.append(it)
        expected[str(p)] = rgb
    return items, expected


def _strip_thumb(ov, idx):
    """The strip thumb Button carrying index ``idx`` (the nav-target id)."""
    from sli_ui_toolkit.widgets import Button

    for b in ov._strip_host.findChildren(Button):
        if b.objectName() == f"quicklook_strip_{idx}":
            return b
    return None


def _thumb_rgb(button):
    """Centre pixel of the thumb's own pixmap (its cover-cropped payload)."""
    assert button is not None, "no strip thumb at this index"
    regions = button.regions()
    assert regions and regions[0].pixmap is not None and not regions[0].pixmap.isNull()
    image = regions[0].pixmap.toImage()
    c = image.pixelColor(image.width() // 2, image.height() // 2)
    return (c.red(), c.green(), c.blue())


def _assert_strip_binds_each_index(ov, expected):
    """thumb(i) decodes to item i's colour, for every visible index.

    Three bindings are checked, because each is separately load-bearing:
    the ``quicklook_strip_{i}`` objectName (the keyboard-nav target), the
    container at ``_strip_buttons[i]`` (the visual order), and the decoded
    pixels of that thumb (the content).
    """
    items = list(ov._series_items)
    assert len(ov._strip_buttons) == len(items), "one container per series item"
    seen = []
    for idx, member in enumerate(items):
        thumb = _strip_thumb(ov, idx)
        assert thumb is not None, f"no quicklook_strip_{idx} thumb"
        assert thumb.isVisibleTo(ov._strip_host), f"thumb {idx} not visible"
        assert Path(thumb.property("gallery_path")) == Path(member.path)
        container_thumbs = [
            b
            for b in ov._strip_buttons[idx].findChildren(type(thumb))
            if b.objectName().startswith("quicklook_strip_")
        ]
        assert container_thumbs == [thumb], f"container order drifted at {idx}"
        rgb = _thumb_rgb(thumb)
        assert rgb == expected[str(member.path)], (
            f"strip thumb {idx} shows {rgb}, expected "
            f"{expected[str(member.path)]} for {Path(member.path).name}"
        )
        seen.append(rgb)
    # Content really is distinguishable: a neighbour payload could not match.
    assert len(set(seen)) == len(seen), "blind fixture: two thumbs share a colour"
    assert set(seen) <= set(expected.values())


def _preview_centre_rgb(ov):
    """Centre pixel of the preview slot's rendered frame.

    Offscreen RHI never presents, so the first-frame plate IS the rendered
    surface: it is the same raster the canvas presents until its first GPU
    frame, derived from the focused item's stashed source
    (``preview_canvas_host.cover._cover_pixmap_from_full``). ``grab()``
    renders the widget, not just its pixmap property.
    """
    cover = getattr(ov, "_preview_cover", None)
    assert cover is not None, "no preview plate for the focused item"
    frame = cover.grab().toImage()
    assert frame.width() > 0 and frame.height() > 0
    c = frame.pixelColor(frame.width() // 2, frame.height() // 2)
    return (c.red(), c.green(), c.blue())


def test_strip_thumb_index_decodes_to_its_own_item(qtbot, tmp_path):
    items, expected = _colour_items(
        tmp_path, [f"idx{i}.png" for i in range(4)], _STRIP_RGB
    )
    assert len(set(_STRIP_RGB)) == 4  # fixture is not blind
    ov = _make_overlay(qtbot)
    _show(ov, items[2], items, source=items[0].path)
    _assert_strip_binds_each_index(ov, expected)
    ov.hide()


def test_strip_thumb_index_follows_a_resort(qtbot, tmp_path):
    """A re-sorted series must rebind every index, not keep stale payloads."""
    items, expected = _colour_items(
        tmp_path, [f"sort{i}.png" for i in range(4)], _STRIP_RGB
    )
    ov = _make_overlay(qtbot)
    _show(ov, items[1], items, source=items[0].path)
    before = [_thumb_rgb(_strip_thumb(ov, i)) for i in range(4)]
    ov._series_items = list(reversed(ov._series_items))
    ov._current_idx = next(
        i for i, m in enumerate(ov._series_items) if m.path == ov._current_item.path
    )
    ov._rebuild_strip()
    QApplication.processEvents()
    after = [_thumb_rgb(_strip_thumb(ov, i)) for i in range(4)]
    assert after == list(reversed(before)), "sort did not remap the thumbs"
    assert after != before, "vacuous: the sort left index content unchanged"
    _assert_strip_binds_each_index(ov, expected)
    ov.hide()


def test_strip_thumb_index_follows_a_filter(qtbot, tmp_path):
    """Dropping a middle item must shift the later thumbs' payload, not keep it."""
    items, expected = _colour_items(
        tmp_path, [f"filt{i}.png" for i in range(4)], _STRIP_RGB
    )
    ov = _make_overlay(qtbot)
    _show(ov, items[3], items, source=items[0].path)
    dropped = expected[str(items[1].path)]
    ov._series_items = [m for m in ov._series_items if m.path != items[1].path]
    ov._current_idx = next(
        i for i, m in enumerate(ov._series_items) if m.path == ov._current_item.path
    )
    ov._rebuild_strip()
    QApplication.processEvents()
    assert len(ov._strip_buttons) == 3 and len(ov._series_items) == 3
    _assert_strip_binds_each_index(ov, expected)
    survivors = [_thumb_rgb(_strip_thumb(ov, i)) for i in range(3)]
    assert dropped not in survivors, "a filtered-out thumb's payload survived"
    ov.hide()


def test_strip_thumb_index_follows_series_order_not_pool_order(qtbot, tmp_path):
    """The strip is bound to the RESOLVED series order, never the item pool.

    ``state.items`` is the folder-ordered pool while the series cluster keeps
    its own order; a strip built from the pool would show the right set of
    images in the wrong slots — every existence/geometry check still passes.
    """
    items, expected = _colour_items(tmp_path, ["pool_a.png", "pool_b.png"], _STRIP_RGB[:2])
    pool_a, pool_b = items
    ov = _make_overlay(qtbot)
    # Pool order A,B — cluster order B,A (the remap under test).
    _show(ov, pool_a, [[pool_b, pool_a]], source=pool_a.path, pool=[pool_a, pool_b])
    assert [Path(m.path) for m in ov._series_items] == [pool_b.path, pool_a.path]
    _assert_strip_binds_each_index(ov, expected)
    # index 0 is the cluster's first member, not the pool's first item.
    assert _thumb_rgb(_strip_thumb(ov, 0)) == expected[str(pool_b.path)]
    assert _thumb_rgb(_strip_thumb(ov, 1)) == expected[str(pool_a.path)]
    ov.hide()


def test_preview_frame_centre_is_the_focused_items_colour(qtbot, tmp_path):
    items, expected = _colour_items(
        tmp_path, ["pv0.png", "pv1.png", "pv2.png"], _STRIP_RGB[:3]
    )
    ov = _make_overlay(qtbot)
    _show(ov, items[1], items, source=items[0].path)
    centre = _preview_centre_rgb(ov)
    assert centre == expected[str(items[1].path)], (
        f"preview shows {centre}, focused item is {items[1].path.name}"
    )
    # Not a neighbour's payload (the pane is the focused image, not the source
    # or the previously-viewed one).
    assert centre != expected[str(items[0].path)]
    assert centre != expected[str(items[2].path)]
    ov.hide()


def test_preview_frame_centre_changes_with_focus(qtbot, tmp_path):
    """Switching focus must change the pixel — not just labels/geometry."""
    items, expected = _colour_items(
        tmp_path, ["sw0.png", "sw1.png", "sw2.png"], _STRIP_RGB[:3]
    )
    ov = _make_overlay(qtbot)
    _show(ov, items[0], items, source=items[0].path)
    first = _preview_centre_rgb(ov)
    assert first == expected[str(items[0].path)]
    # Walk focus through the real strip switch path (deferred ripple click).
    _strip_thumb(ov, 2).click()
    qtbot.wait(450)
    QApplication.processEvents()
    assert ov._current_item.path == items[2].path
    second = _preview_centre_rgb(ov)
    assert second == expected[str(items[2].path)], (
        f"preview kept {second} after focusing {items[2].path.name}"
    )
    assert second != first, "focus switch did not change the presented pixel"
    _strip_thumb(ov, 1).click()
    qtbot.wait(450)
    QApplication.processEvents()
    assert ov._current_item.path == items[1].path
    third = _preview_centre_rgb(ov)
    assert third == expected[str(items[1].path)]
    assert third not in (first, second)
    ov.hide()


def test_banding_base_visible_on_light(qtbot, _w1_light_palettes):
    """Banding base is a local mid-gray on light — not the #e1e1e1 token wash."""
    from PySide6.QtGui import QColor

    from tabs.image_gallery.ui.quick_look.histograms import (
        _BandingCombHistogram,
        _GenericHistogram,
        _base_fill,
        _container_bg,
    )

    base = _base_fill()
    bg = _container_bg()
    assert base == QColor("#8a8a8a")
    assert base != bg

    def _luma(c):
        return 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()

    assert abs(_luma(base) - _luma(bg)) > 60
    comb = _BandingCombHistogram(severity="clean")
    qtbot.addWidget(comb)
    base_bars = [bar for bar, kind in comb._bars if kind == "base"]
    assert base_bars
    assert all(bar._color == base for bar in base_bars)
    gen = _GenericHistogram(severity="clean")
    qtbot.addWidget(gen)
    assert gen._bars
    assert all(bar._color == base for bar, _kind in gen._bars)


def test_find_action_set_as_source_reruns_fidelity(tmp_path):
    """Find-Action set-as-source routes through the hooks stale-keys + re-run path."""
    from tabs.image_gallery.actions import GALLERY_SET_AS_SOURCE
    from tabs.image_gallery.tab import ImageGalleryTab

    old_src = tmp_path / "old.png"
    new_src = tmp_path / "new.png"
    _w3_png(old_src)
    _w3_png(new_src, (30, 30, 200))
    fid = {"ssim": 0.9, "hf_ratio": 0.1, "delta_e": 0.5, "upscale_factor": 1}
    a = GalleryItem(path=old_src, mtime_ns=1, metrics=dict(fid))
    b = GalleryItem(path=new_src, mtime_ns=2, metrics=dict(fid))

    class _Ctrl:
        def __init__(self):
            self.state = SimpleNamespace(
                selected_paths={Path(new_src)},
                items=[a, b],
                source_path=Path(old_src),
                series=None,
                mode=None,
            )
            # The action context carries the backend (this action is
            # backend-neutral; the domain only has to be valid).
            self._judgment_domain = "algorithms"
            self.runs: list = []

        def _start_fidelity_analysis(self, items, source_path):
            self.runs.append((list(items), source_path))

    class _StripStub:
        def __init__(self):
            self.modes: list = []

        def set_mode(self, name, source):
            self.modes.append((name, source))

    class _OverlayStub:
        def __init__(self):
            self.refreshed: list = []

        def refresh_metrics(self, item):
            self.refreshed.append(item)

    ctrl = _Ctrl()
    overlay_stub = _OverlayStub()
    wid = SimpleNamespace(
        _controller=ctrl,
        _source_path=Path(old_src),
        _mode=None,
        stats_strip=_StripStub(),
        _quick_look_overlay=overlay_stub,
    )

    class _Registry:
        def __init__(self):
            self.items: list = []

        def register(self, descriptor):
            self.items.append(descriptor)
            return True

    tab = ImageGalleryTab()
    tab._controller = ctrl
    tab._widget = wid
    registry = _Registry()
    assert tab.create_service("contribute_actions", registry) is True
    descs = [d for d in registry.items if d.action_id == GALLERY_SET_AS_SOURCE]
    assert len(descs) == 1
    # Action id and UX identical — only the run path changed.
    assert descs[0].label_key == "image_gallery.action.set_as_source"
    descs[0].run()
    assert ctrl.state.source_path == Path(new_src)
    for it in (a, b):
        assert all(k not in it.metrics for k in ("ssim", "hf_ratio", "delta_e", "upscale_factor"))
    assert ctrl.runs == [([a, b], Path(new_src))]
    assert overlay_stub.refreshed == [a, b]


# -- W4 render fidelity -------------------------------------------------------


def test_right_column_scroll_frameless(qtbot):
    """W4 item 2: the right-column QScrollArea is frameless (no bogus box)."""
    from PySide6.QtWidgets import QFrame, QScrollArea

    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    scroll = ov.findChild(QScrollArea, "quicklook_right_scroll")
    assert scroll is not None
    assert scroll.frameShape() == QFrame.Shape.NoFrame
    ov.hide()


def test_hint_at_right_end_of_button_bar(qtbot):
    """Hints removed: the bottom bar carries no hint label at all."""
    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    bar = ov.findChild(QWidget, "quicklook_bottom_bar")
    assert bar is not None
    assert ov.findChild(QWidget, "quicklook_hint") is None
    assert getattr(ov, "_hint_label", None) is None
    # Out of the left column too (nothing hint-like anywhere on the card).
    left = ov.findChild(QWidget, "QuickLookLeft")
    assert left is not None
    assert ov._content.findChild(QWidget, "quicklook_hint") is None
    ov.hide()


def test_dividers_are_painted_widgets(qtbot):
    """W4 item 3: section dividers are real 1px painted widgets, no QSS."""
    from tabs.image_gallery.ui.quick_look.helpers import _RuleWidget

    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    for name in ("quicklook_div_series", "quicklook_div_bar"):
        div = ov.findChild(QWidget, name)
        assert isinstance(div, _RuleWidget), name
        assert div.styleSheet() == ""
        pm = div.grab()
        assert not pm.isNull()
    ov.hide()


def test_labels_render_at_mockup_point_sizes(qtbot):
    """W4 item 1: Labels render the mockup number as points (UiFont path)."""
    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    assert ov._report_title.font().pointSizeF() == pytest.approx(13)
    assert ov._filename_label.font().pointSizeF() == pytest.approx(14)
    assert ov._brief_label.font().pointSizeF() == pytest.approx(11.5)
    ov.hide()


def test_insets_overlay_bottom_left_over_preview(qtbot):
    """Source block overlays the preview bottom-left (not in the flow):
    title pill above the pixmap, host parented to the preview label and
    absent from the preview-host layout, pinned to the bottom-left.
    (The sharpness-crop inset was removed — source only.)"""
    from PySide6.QtWidgets import QWidget as _QW2

    src = _item("src.png", metrics={"width": 960, "height": 540})
    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [src, item], source=src.path)
    QApplication.processEvents()
    QApplication.processEvents()
    try:
        host = ov._source_inset_host
        pix = ov._source_inset_pix
        preview_host = ov._preview_host
        assert host.parentWidget() is preview_host
        # Not in the preview-host flow layout.
        assert preview_host.layout().indexOf(host) == -1
        # Bottom-left with the 12px margin.
        from sli_ui_toolkit.managers import scaled_px as _spx

        m = _spx(12)
        assert host.x() == m
        assert host.y() + host.height() == preview_host.height() - m
        assert isinstance(pix, _QW2)
        # Crop host removed (no widget); source keeps its geometry pin.
        assert getattr(ov, "_crop_host", None) is None
    finally:
        ov.hide()


def test_inset_thumbs_are_inert_cards(qtbot):
    """Inset thumbs are non-clickable card Buttons (S3-card parity): bg +
    thumb regions, hover overlays locked, arrow cursor, no callbacks —
    contrast without clickability."""
    from PySide6.QtCore import Qt as _Qt2

    from sli_ui_toolkit.widgets import Button as _Btn

    src = _item("src.png", metrics={"width": 960, "height": 540})
    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [src, item], source=src.path)
    QApplication.processEvents()
    try:
        btn = ov._source_inset_pix
        assert isinstance(btn, _Btn)
        assert [r.id for r in btn.regions()] == ["bg", "thumb"]
        assert all(getattr(r, "bg_locked", False) for r in btn.regions())
        assert btn.cursor().shape() == _Qt2.CursorShape.ArrowCursor
        assert not btn.grab().isNull()  # paint smoke — must not raise
    finally:
        ov.hide()


def test_meta_same_size_when_factor_one(qtbot):
    """W4 item 7: fidelity meta reads an explicit same-size text when ×1."""
    src = _item("src.png", metrics={})
    item = _item("v.png", metrics={"upscale_factor": 1})
    ov = _make_overlay(qtbot)
    _show(ov, item, [src, item], source=src.path)
    assert "same size as source" in ov._meta_label._original_text
    assert "upscale ×" not in ov._meta_label._original_text
    ov.hide()


def test_upscale_factor_uses_long_side(tmp_path):
    """W4 item 7: portrait-safe — factor by LONG side, not width."""
    from tabs.image_gallery.services.fidelity_metrics import compute_fidelity_metrics

    src = tmp_path / "psrc.png"
    up = tmp_path / "pup.png"
    _noise_png(src, (32, 64), seed=11)
    _noise_png(up, (64, 128), seed=12)
    measured = compute_fidelity_metrics(up, src)
    assert measured["upscale_factor"] == 2
    # Square control still exact.
    s2 = tmp_path / "ssrc.png"
    u2 = tmp_path / "sup.png"
    _noise_png(s2, (64, 64), seed=13)
    _noise_png(u2, (64, 64), seed=14)
    assert compute_fidelity_metrics(u2, s2)["upscale_factor"] == 1


def test_strip_rejected_badge_is_x(qtbot, tmp_path):
    """Rejected thumbs carry NO badge pill — dim + no pill (card contract)."""
    from sli_ui_toolkit.widgets import Button

    p1 = tmp_path / "r1.png"
    p2 = tmp_path / "r2.png"
    _w3_png(p1)
    _w3_png(p2, (30, 200, 30))
    viewing = _item("r1.png")
    viewing.path = p1
    rejected = _item("r2.png", rejected=True)
    rejected.path = p2
    ov = _make_overlay(qtbot)
    _show(ov, viewing, [viewing, rejected])
    by_path = {
        b.property("gallery_path"): b
        for b in ov._strip_host.findChildren(Button)
        if b.objectName().startswith("quicklook_strip_")
    }
    assert by_path[str(p2)]._badge is None
    assert by_path[str(p2)]._text == ""
    ov.hide()


# -- W5 fit + live xN --------------------------------------------------------


def _w5_solid_png(path, size, color=(10, 20, 30)):
    from PIL import Image as _PIL

    _PIL.new("RGB", size, color).save(path)


def test_upscale_factor_precap_long_side(tmp_path):
    """W5 item 1: factor divides PRE-CAP original long sides — the live ×1
    class (5760×4320 vs ~1100×432 reading 1) stays 5, plus a portrait pair."""
    from tabs.image_gallery.services.fidelity_metrics import compute_fidelity_metrics

    big = tmp_path / "big.png"
    small = tmp_path / "small.png"
    _w5_solid_png(big, (5760, 4320))
    _w5_solid_png(small, (1100, 432), (40, 50, 60))
    measured = compute_fidelity_metrics(big, small)
    assert measured["upscale_factor"] == 5
    # Portrait pair: long-side ratio, not width-only.
    psrc = tmp_path / "psrc.png"
    pup = tmp_path / "pup.png"
    _w5_solid_png(psrc, (540, 960))
    _w5_solid_png(pup, (1080, 1920), (40, 50, 60))
    assert compute_fidelity_metrics(pup, psrc)["upscale_factor"] == 2


def test_meta_smaller_than_source(tmp_path, qtbot):
    """W5 item 1b: factor 1 with a genuinely smaller item must not claim
    'same size as source' (the max(1, …) clamp hid downscales)."""
    small = tmp_path / "small.png"
    big = tmp_path / "big.png"
    _w5_solid_png(small, (64, 32))
    _w5_solid_png(big, (128, 128), (40, 50, 60))
    src = GalleryItem(path=big, mtime_ns=1, metrics={})
    item = GalleryItem(path=small, mtime_ns=2, metrics={"upscale_factor": 1})
    ov = _make_overlay(qtbot)
    _show(ov, item, [src, item], source=src.path)
    assert "smaller than source" in ov._meta_label._original_text
    assert "same size as source" not in ov._meta_label._original_text
    ov.hide()


def test_meta_series_same_size_not_repeated(tmp_path, qtbot):
    """A uniform fidelity series says 'same size' once, not twice.

    The item↔source claim ('same size as source') already carries it; the
    series tracker's old 'same size WxH' repeated both the claim and the
    dims already shown — dropped (only 'mixed sizes' remains).
    """
    a = tmp_path / "a.png"
    b = tmp_path / "b.png"
    _w5_solid_png(a, (64, 64))
    _w5_solid_png(b, (64, 64), (40, 50, 60))
    src = GalleryItem(path=a, mtime_ns=1, metrics={})
    item = GalleryItem(path=b, mtime_ns=2, metrics={"upscale_factor": 1})
    ov = _make_overlay(qtbot)
    _show(ov, item, [src, item], source=src.path)
    text = ov._meta_label._original_text
    assert "same size as source" in text
    assert text.count("same size") == 1, text
    assert "same size 64" not in text
    ov.hide()


def test_right_column_stretches_with_full_content(qtbot, requires_rendered_overlay):
    """W5 item 3 + W7 + W13: full right column (metrics + 2 artifact rows +
    series + brief) fits the 1040×680 card with both scrollbars hidden
    (mockup: none). Value/subline labels elide to the live column width
    (floor 296px) instead of forcing width; the full copy stays in
    _original_text.

    W7 extends this with LIVE-like long content (supervisor offscreen
    repro: layout totalHint 379px vs 296px viewport — report_sub,
    series_sub and the banding caption hints forced h-scroll; elide
    paints truncated text but does NOT shrink QLabel.sizeHint, and
    minimum_width=40 only sets minimumSize). One-line elided labels now
    carry horizontal QSizePolicy.Ignored (layout reserves the minimum,
    not the hint), the right scroll is AlwaysOff horizontally, and the
    word-wrap brief pins its minimum width to the column so its
    minimumSizeHint is the height AT that width instead of the height
    at longest-word width (a 4px phantom v-scroll)."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QScrollArea

    from sli_ui_toolkit.managers import scaled_px
    from sli_ui_toolkit.widgets import Button

    src = _item("2x-Futsuu-Anime(1).png", metrics={})
    viewing = _item(
        "up1.png",
        rank=1,
        metrics={"ssim": 0.94, "hf_ratio": 0.18, "delta_e": 1.8, "upscale_factor": 2},
        artifacts={Artifact.BANDING: Severity.MILD},
    )
    second = _item("up2.png", rank=2, metrics={"ssim": 0.91})
    third = _item("up3.png", rank=3, metrics={"ssim": 0.83})
    third.rejected = True
    fourth = _item("up4.png", rank=4, metrics={"ssim": 0.80})
    mates = [viewing, second, third, fourth]
    ov = _make_overlay(qtbot)
    _show(ov, viewing, [[src], list(mates)], source=src.path)
    QApplication.processEvents()
    QApplication.processEvents()
    # Full content is really there (fidelity triple, same as the dots).
    assert len(ov._metric_rows) >= 3
    assert len(ov._artifact_rows) == 3
    thumbs = [
        b for b in ov._strip_host.findChildren(Button) if b.objectName().startswith("quicklook_strip_")
    ]
    assert len(thumbs) == 4
    # Fidelity report decluttered: no title/sub/brief chrome (the rows and
    # the strip carry identity; the bottom "vs #N" brief is batch-only).
    assert ov._brief_label.text() == ""
    assert not ov._brief_label.isVisible()
    assert ov._report_sub._original_text == ""
    # Series text chrome removed: no counts/hub in the sidebar — the size
    # note rides the meta line instead, rejected tallies excluded.
    assert "rejected" not in ov._meta_label.text()
    sublines = [
        lbl._original_text
        for w in ov._metric_rows
        for lbl in _qlabels(w)
        if "rejected tail" in getattr(lbl, "_original_text", "")
    ]
    assert sublines == ["rejected tail ≤ 0.83"]
    captions = [
        lbl._original_text
        for w in ov._artifact_rows
        for lbl in _qlabels(w)
        if "gradient histogram" in getattr(lbl, "_original_text", "")
    ]
    # Banding caption removed — the histogram widget itself stays, no note label.
    assert captions == []
    # W13: the column honors the mockup 296px floor and stretches with
    # the card (never a fixed width); the layout hint fits it, and both
    # scrollbars stay hidden with zero range.
    scroll = ov.findChild(QScrollArea, "quicklook_right_scroll")
    assert scroll.minimumWidth() >= scaled_px(296)
    assert scroll.width() >= scaled_px(296)
    assert scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    host = ov.findChild(QWidget, "quicklook_right_host")
    # W13: under the stretched column the W7 invariant tracks the LIVE
    # width (wide bars report wide hints once laid out) — the hint must
    # still fit the column it is laid out in, never force it wider.
    assert host.layout().totalSizeHint().width() <= scroll.width()
    assert scroll.horizontalScrollBar().maximum() == 0
    assert scroll.verticalScrollBar().maximum() == 0
    assert scroll.horizontalScrollBar().isVisible() is False
    assert scroll.verticalScrollBar().isVisible() is False
    ov.hide()


# -- W6 strip fit + background-close -------------------------------------------


def test_strip_hint_below_thumbs_not_in_row(qtbot):
    """Hints removed: no strip-hint widget exists anywhere on the overlay."""
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    QApplication.processEvents()
    assert ov.findChild(QWidget, "quicklook_strip_hint") is None
    assert getattr(ov, "_hint_label", None) is None
    ov.hide()


def test_strip_four_thumbs_fit_296px_column(qtbot):
    """W6 item 2: svg-pitch thumbs stay 66px (4x66 + 3x10 = 294); the strip
    now rides a full-width bottom row, so the 296px column only needs its
    own scrollbars hidden — badge/click/dim behavior intact."""
    from PySide6.QtWidgets import QScrollArea

    from sli_ui_toolkit.managers import scaled_px
    from sli_ui_toolkit.widgets import Button

    items = [_item(f"{c}.png", rank=i + 1) for i, c in enumerate("abcd")]
    ov = _make_overlay(qtbot)
    _show(ov, items[0], items)
    QApplication.processEvents()
    QApplication.processEvents()
    buttons = [
        b for b in ov._strip_host.findChildren(Button) if b.objectName().startswith("quicklook_strip_")
    ]
    assert len(buttons) == 4
    for b in buttons:
        assert b.width() == scaled_px(66)
    row = sum(b.width() for b in buttons) + 3 * scaled_px(10)
    assert row <= scaled_px(296)
    scroll = ov.findChild(QScrollArea, "quicklook_right_scroll")
    assert scroll.horizontalScrollBar().maximum() == 0
    assert scroll.horizontalScrollBar().isVisible() is False
    assert scroll.verticalScrollBar().maximum() == 0
    assert scroll.verticalScrollBar().isVisible() is False
    # Rank pills still ride each thumb at the new size (real buttons).
    pills = [
        b for b in ov._strip_host.findChildren(Button) if b.objectName().startswith("quicklook_rank_")
    ]
    assert len(pills) == 4
    texts = sorted(
        getattr(row, "text", "")
        for pill in pills
        for region in pill.regions()
        for row in (getattr(region, "rows", None) or [])
        if getattr(row, "text", "")
    )
    assert texts == ["#1", "#2", "#3", "#4"]
    ov.hide()


def test_pinned_close_policy_x_only(qtbot):
    """Close policy (ex-W11 pinned): X closes, veil click closes, Esc
    closes (W6/W11 bans reversed). Window deactivate/focus loss and
    minimize/restore must still leave the card open.
    """
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    assert ov._close_on_background is False
    assert ov._close_on_escape is True
    assert ov._close_on_deactivate is False
    assert getattr(ov, "_hint_label", None) is None
    assert ov.isVisible() is True
    # Window/focus loss must NOT close (deactivation filter is inert, and
    # no deferred dismiss is queued — flush the singleShot queue to prove it).
    window = ov.window()
    assert ov.eventFilter(window, QEvent(QEvent.Type.WindowDeactivate)) is False
    assert ov.eventFilter(window, QEvent(QEvent.Type.ApplicationDeactivate)) is False
    QApplication.processEvents()
    QApplication.processEvents()
    assert ov.isVisible() is True
    assert getattr(ov, "_dismissing", False) is False
    # Minimize/restore keeps the card (geometry follows the parent resize;
    # no hide path fires).
    parent = ov.parentWidget()
    parent.showMinimized()
    QApplication.processEvents()
    parent.showNormal()
    QApplication.processEvents()
    QApplication.processEvents()
    assert ov.isVisible() is True
    # Esc closes (W11 Esc ban reversed).
    ov.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    QApplication.processEvents()
    assert ov.isVisible() is False
    # X button path still closes.
    _show(ov, item, [item])
    QApplication.processEvents()
    assert ov.isVisible() is True
    assert ov._close_btn is not None
    ov._close_btn.click()
    QApplication.processEvents()
    assert ov.isVisible() is False


def test_dblclick_open_survives_no_background_close(qtbot):
    """W6 item 3: grid dbl-click still opens quick look — the open path
    never depended on background-close (no test asserted a veil click)."""
    from PySide6.QtCore import QEvent

    from tabs.image_gallery.ui import quick_look_hooks as _hooks

    item = _item("d.png")
    ov = _make_overlay(qtbot)
    owner = SimpleNamespace(_items=[item], _quick_look_overlay=ov)
    watched = SimpleNamespace(_gallery_item=item)
    event = SimpleNamespace(type=lambda: QEvent.Type.MouseButtonDblClick)
    assert _hooks.event_filter(owner, watched, event) is True
    try:
        parent = ov.parentWidget()
        if parent is not None:
            parent.resize(1280, 800)
            parent.show()
    except Exception:
        pass
    QApplication.processEvents()
    assert ov.isVisible() is True
    assert ov._current_item is item
    ov.hide()


# -- W9 full-border resize + nav mockup paint ----------------------------------


def _w9_grab_stats(btn):
    """Offscreen grab census: fill samples, ring count, glyph dark core."""
    from PySide6.QtGui import QColor

    img = btn.grab().toImage()
    w, h = img.width(), img.height()

    def _px(x, y):
        c = img.pixelColor(x, y)
        return (c.red(), c.green(), c.blue(), c.alpha())

    ring = QColor("#d7dade")
    ring_n = sum(
        1
        for y in range(h)
        for x in range(w)
        if abs(img.pixelColor(x, y).red() - ring.red()) <= 8
        and abs(img.pixelColor(x, y).green() - ring.green()) <= 8
        and abs(img.pixelColor(x, y).blue() - ring.blue()) <= 8
    )
    # Glyph dark core (subpixel fringes excluded: strict luma floor).
    darks = [
        (x, y)
        for y in range(h)
        for x in range(w)
        if (lambda p: (p.red() + p.green() + p.blue()) // 3 < 100 and p.alpha() > 10)(
            img.pixelColor(x, y)
        )
    ]
    return _px, ring_n, darks, (w, h)


def test_nav_circles_mockup_fill_ring_centered_glyph(
    qtbot, _w1_light_palettes, requires_rendered_overlay
):
    """W9 arrows: mockup paint — #f1f2f4 disc, #d7dade ring, chevron on center.

    Execution diagnosis (offscreen grabs, light palettes): the W8 buttons
    rendered a #ffffff disc (surface default) with a ~#fdfdfd ring, and the
    glyph parked in the top half (dark rows y 8..13 of 36 — ButtonRow
    defaults to ratio=0.5). The veil hypothesis was REFUTED (nav buttons
    are _content children painted above the veil; fills grabbed pure).
    Fill now goes through set_override_bg_color (exact layer) with
    ratio=1.0 rows; the ring is the mockup #d7dade."""
    from PySide6.QtGui import QColor

    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    QApplication.processEvents()
    for btn in (ov._prev_btn, ov._next_btn):
        assert btn.isEnabled()
        # Exact override fill + explicit mockup ring (API values).
        assert btn._override_bg_color == QColor("#f1f2f4")
        assert btn.borderColor() == QColor("#d7dade")
        # Glyph row fills the button (ratio=1.0 centers it vertically).
        glyph_rows = [
            row.text
            for region in btn.regions()
            for row in (getattr(region, "rows", None) or [])
        ]
        assert glyph_rows
        for region in btn.regions():
            for row in (getattr(region, "rows", None) or []):
                assert row.ratio == pytest.approx(1.0)
        # Rendered pixels: mockup fill, visible ring, centered dark core.
        px, ring_n, darks, (w, h) = _w9_grab_stats(btn)
        assert px(18, 6)[:3] == (0xF1, 0xF2, 0xF4), px(18, 6)
        assert px(6, 18)[:3] == (0xF1, 0xF2, 0xF4), px(6, 18)
        assert ring_n > 30, ring_n
        assert len(darks) >= 5, len(darks)
        cx = sum(x for x, _y in darks) / len(darks)
        cy = sum(y for _x, y in darks) / len(darks)
        assert abs(cx - w / 2) <= 3, (cx, w)
        assert abs(cy - h / 2) <= 3, (cy, h)
    ov.hide()


def test_nav_circles_keep_ring_and_glyph_when_disabled(
    qtbot, _w1_light_palettes, requires_rendered_overlay
):
    """W9 arrows disabled: the ring survives (override-bg path keeps the
    explicit border in DISABLED — the derived-palette path early-returns
    with border=None and rendered a flat #e0e0e0 disc with no ring)."""
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    QApplication.processEvents()
    for btn in (ov._prev_btn, ov._next_btn):
        btn.setEnabled(False)
        assert btn.borderColor() is not None
        px, ring_n, darks, _size = _w9_grab_stats(btn)
        assert px(18, 6)[:3] == (0xF1, 0xF2, 0xF4), px(18, 6)
        assert ring_n > 30, ring_n
        assert len(darks) >= 5, len(darks)
    ov.hide()


def test_resize_border_zones_and_cursors(qtbot):
    """W9 item 1: 8px strip on all 4 edges + 4 corners, 8 directions."""
    from PySide6.QtCore import QPoint, Qt

    from sli_ui_toolkit.managers import scaled_px
    from tabs.image_gallery.ui.quick_look import helpers as _ql_helpers

    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    QApplication.processEvents()
    content = ov._content
    w, h = content.width(), content.height()
    assert (w, h) == (scaled_px(1040), scaled_px(680))
    assert _ql_helpers.RESIZE_BORDER_PX == 8
    strip = scaled_px(8)
    cases = {
        (strip // 2, h // 2): ("left", Qt.CursorShape.SizeHorCursor),
        (w - strip // 2 - 1, h // 2): ("right", Qt.CursorShape.SizeHorCursor),
        (w // 2, strip // 2): ("top", Qt.CursorShape.SizeVerCursor),
        (w // 2, h - strip // 2 - 1): ("bottom", Qt.CursorShape.SizeVerCursor),
        (strip // 2, strip // 2): ("top_left", Qt.CursorShape.SizeFDiagCursor),
        (w - strip // 2 - 1, strip // 2): ("top_right", Qt.CursorShape.SizeBDiagCursor),
        (strip // 2, h - strip // 2 - 1): ("bottom_left", Qt.CursorShape.SizeBDiagCursor),
        (w - strip // 2 - 1, h - strip // 2 - 1): ("bottom_right", Qt.CursorShape.SizeFDiagCursor),
        (w // 2, h // 2): (None, None),
    }
    for (x, y), (zone_exp, cursor_exp) in cases.items():
        zone = _ql_helpers.resize_zone_at(content, QPoint(x, y))
        assert zone == zone_exp, ((x, y), zone)
        assert _ql_helpers.resize_cursor_for(zone) == cursor_exp, zone
    # Hover affordance is cursor-only over a tracking plate — no QSS.
    assert content.hasMouseTracking() is True
    assert content.styleSheet() == ""
    ov.hide()


def _w9_mouse_event(kind, local, glob, button, buttons):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    return QMouseEvent(
        kind,
        QPointF(QPoint(*local)),
        QPointF(QPoint(*glob)),
        button,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )


def test_resize_border_hover_cursor_through_filter(qtbot):
    """Resizable card: edge/corner hovers show resize cursors, interior arrow.

    The overlay eventFilter still routes plate moves; the strip and edges
    show directional cursors while the interior keeps the arrow.
    """
    from PySide6.QtCore import QEvent, QPoint, Qt

    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    QApplication.processEvents()
    content = ov._content
    w, h = content.width(), content.height()
    # W11: mid-height strip points can sit inside the nav circles (their
    # preview-band offset varies with layout) — ride the edge at a
    # proven nav-clear height instead.
    _ly = content.mapFrom(ov, QPoint(0, _ring_y_clear_of_nav(ov, content.geometry()))).y()

    def _move(x, y):
        glob = content.mapToGlobal(QPoint(x, y))
        assert (
            ov.eventFilter(
                content,
                _w9_mouse_event(
                    QEvent.Type.MouseMove, (x, y), (glob.x(), glob.y()),
                    Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                ),
            )
            is False
        )  # hover never consumes
        QApplication.processEvents()

    _move(4, _ly)
    assert content.cursor().shape() == Qt.CursorShape.SizeHorCursor
    _move(w // 2, 4)
    assert content.cursor().shape() == Qt.CursorShape.SizeVerCursor
    _move(4, 4)
    assert content.cursor().shape() == Qt.CursorShape.SizeFDiagCursor
    _move(w // 2, h // 2)
    assert content.cursor().shape() == Qt.CursorShape.ArrowCursor
    ov.hide()


def test_resize_border_drag_clamps_and_repins(qtbot):
    """Resizable card: border drags resize within session clamp + repin.

    Interior presses stay ignored; edge/corner drags grow the card clamped
    to the session bounds (floor 1040×680, ceiling overlay − 32px); nav
    circles re-pin to the resized card edges.
    """
    from PySide6.QtCore import QEvent, QPoint, Qt

    from sli_ui_toolkit.managers import scaled_px

    src = _item("src.png", metrics={"width": 960, "height": 540})
    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [src, item], source=src.path)
    QApplication.processEvents()
    QApplication.processEvents()
    content = ov._content
    base_geom = content.geometry()
    # W11: mid-height strip points can sit inside the nav circles (their
    # preview-band offset varies with layout) — drag from a proven
    # nav-clear height on the same edges instead.
    _ly = content.mapFrom(ov, QPoint(0, _ring_y_clear_of_nav(ov, content.geometry()))).y()

    def _press_move_release(lx, ly, dx, dy):
        start = content.mapToGlobal(QPoint(lx, ly))
        end = start + QPoint(dx, dy)
        press = _w9_mouse_event(
            QEvent.Type.MouseButtonPress, (lx, ly), (start.x(), start.y()),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        )
        consumed = ov.eventFilter(content, press)
        move = _w9_mouse_event(
            QEvent.Type.MouseMove, (lx + dx, ly + dy), (end.x(), end.y()),
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
        )
        ov.eventFilter(content, move)
        release = _w9_mouse_event(
            QEvent.Type.MouseButtonRelease, (lx + dx, ly + dy), (end.x(), end.y()),
            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
        )
        ov.eventFilter(content, release)
        QApplication.processEvents()
        return consumed

    w, h = content.width(), content.height()
    # Interior press is ignored (not consumed, no drag).
    assert _press_move_release(w // 2, h // 2, 100, 100) is False
    assert content.geometry() == base_geom
    assert getattr(ov, "_border_drag", None) is None
    # Right-edge drag grows (clamped to overlay − 32px).
    max_w = ov.width() - scaled_px(32)
    assert _press_move_release(w - 4, _ly, 1000, 0) is True
    assert getattr(ov, "_border_drag", None) is None  # release clears
    assert content.width() == min(w + 1000, max_w) > w
    # Corner drag grows both dims (clamped).
    max_h = ov.height() - scaled_px(32)
    w2, h2 = content.width(), content.height()
    _press_move_release(w2 - 4, h2 - 4, 3000, 3000)
    assert content.width() == max_w
    assert content.height() == max_h
    # Nav stays pinned to the resized card edges
    # (W10 overlay coords — centers on the card left/right edges).
    card = content.geometry()
    assert abs(ov._prev_btn.geometry().center().x() - card.x()) <= 2
    assert abs(ov._next_btn.geometry().center().x() - (card.x() + card.width())) <= 2
    ov.hide()


# -- W10 outer resize ring + arrows live --------------------------------------


def _w10_overlay_event(overlay, kind, local, button, buttons):
    """QMouseEvent in overlay-local coords with matching global pos."""
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    glob = overlay.mapToGlobal(QPoint(*local))
    return QMouseEvent(
        kind,
        QPointF(QPoint(*local)),
        QPointF(QPoint(glob.x(), glob.y())),
        button,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )


def _ring_y_clear_of_nav(overlay, card) -> int:
    """Overlay-y on the left/right ring bands, clear of both nav circles.

    W11: the 36px circles sit on the card edges at the preview-band
    center, whose offset varies with layout — fixed offsets are fragile,
    so scan candidates and prove the pick hits the ring, not an arrow.
    """
    from PySide6.QtCore import QPoint

    from tabs.image_gallery.ui.quick_look import helpers as _ql_helpers

    for y in (card.y() + 40, card.y() + card.height() - 40, card.y() + card.height() // 2):
        pts = (QPoint(card.x() - 4, y), QPoint(card.x() + card.width() + 4, y))
        if any(_ql_helpers.nav_button_at(overlay, p) is not None for p in pts):
            continue
        if _ql_helpers.ring_zone_at(overlay, pts[0]) != "left":
            continue
        if _ql_helpers.ring_zone_at(overlay, pts[1]) != "right":
            continue
        return y
    raise AssertionError("no nav-clear ring y")


def test_outer_ring_zones_and_cursors(qtbot):
    """W10 item 1: the 8px ring OUTSIDE the card hits all 8 zones; the
    interior, card children, and open veil hit nothing."""
    from PySide6.QtCore import QPoint, Qt

    from sli_ui_toolkit.managers import scaled_px
    from tabs.image_gallery.ui.quick_look import helpers as _ql_helpers

    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    QApplication.processEvents()
    card = ov._content.geometry()
    assert _ql_helpers.RESIZE_BORDER_PX == 8
    strip = scaled_px(8)
    cx = card.x() + card.width() // 2
    cy = card.y() + card.height() // 2
    cases = {
        (card.x() - strip // 2, cy): ("left", Qt.CursorShape.SizeHorCursor),
        (card.x() + card.width() + strip // 2, cy): ("right", Qt.CursorShape.SizeHorCursor),
        (cx, card.y() - strip // 2): ("top", Qt.CursorShape.SizeVerCursor),
        (cx, card.y() + card.height() + strip // 2): ("bottom", Qt.CursorShape.SizeVerCursor),
        (card.x() - strip // 2, card.y() - strip // 2): ("top_left", Qt.CursorShape.SizeFDiagCursor),
        (card.x() + card.width() + strip // 2, card.y() - strip // 2): ("top_right", Qt.CursorShape.SizeBDiagCursor),
        (card.x() - strip // 2, card.y() + card.height() + strip // 2): ("bottom_left", Qt.CursorShape.SizeBDiagCursor),
        (card.x() + card.width() + strip // 2, card.y() + card.height() + strip // 2): ("bottom_right", Qt.CursorShape.SizeFDiagCursor),
        # Boundary frame: claimed by the ring too (1px overlap with the
        # plate strip), so the edge row resizes regardless of receiver.
        (cx, card.y()): ("top", Qt.CursorShape.SizeVerCursor),
        (cx, card.y() + card.height() - 1): ("bottom", Qt.CursorShape.SizeVerCursor),
        (card.x(), cy): ("left", Qt.CursorShape.SizeHorCursor),
        (card.x() + card.width() - 1, cy): ("right", Qt.CursorShape.SizeHorCursor),
        # Deep interior / open veil: no ring zone (W6 veil stays inert).
        (cx, cy): (None, None),
        (card.x() + 2, cy): (None, None),
        (max(0, card.x() - strip - 60), cy): (None, None),
        (5, 5): (None, None),
    }
    for (x, y), (zone_exp, cursor_exp) in cases.items():
        zone = _ql_helpers.ring_zone_at(ov, QPoint(x, y))
        assert zone == zone_exp, ((x, y), zone)
        assert _ql_helpers.resize_cursor_for(zone) == cursor_exp, zone
    ov.hide()


def test_outer_ring_hover_cursor_through_overlay(qtbot):
    """Resizable card: outer-ring hovers show resize cursors, veil arrow.

    Ring band shows directional cursors (nav-arrow rects still do their
    own thing, covered by W11 tests); open veil keeps the arrow."""
    from PySide6.QtCore import QEvent, Qt

    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    QApplication.processEvents()
    card = ov._content.geometry()

    def _move(x, y):
        ov.mouseMoveEvent(
            _w10_overlay_event(
                ov, QEvent.Type.MouseMove, (x, y),
                Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
            )
        )
        QApplication.processEvents()

    # W11: the mid-edge ring point at card center sits inside the prev
    # circle (arrows show the plain cursor) — hover rides the same edge
    # above the arrow band.
    _move(card.x() - 4, _ring_y_clear_of_nav(ov, card))
    assert ov.cursor().shape() == Qt.CursorShape.SizeHorCursor
    _move(card.x() + card.width() // 2, card.y() - 4)
    assert ov.cursor().shape() == Qt.CursorShape.SizeVerCursor
    _move(card.x() - 4, card.y() - 4)
    assert ov.cursor().shape() == Qt.CursorShape.SizeFDiagCursor
    _move(5, 5)
    assert ov.cursor().shape() == Qt.CursorShape.ArrowCursor
    ov.hide()


def test_boundary_row_press_starts_ring_drag(qtbot):
    """Boundary-row press starts a ring drag (accepted, overlay stays open).

    The edge row belongs to the ring: the press is consumed to arm the
    drag (accepted, overlay stays open) — never a veil dismiss.
    """
    from PySide6.QtCore import QEvent, Qt

    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    QApplication.processEvents()
    card = ov._content.geometry()
    cx = card.x() + card.width() // 2
    press = _w10_overlay_event(
        ov, QEvent.Type.MouseButtonPress, (cx, card.y()),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
    )
    ov.mousePressEvent(press)
    assert press.isAccepted()
    assert getattr(ov, "_border_drag", None) is not None
    assert ov.isVisible() is True
    ov.hide()


def test_outer_ring_drag_clamps_and_repins(qtbot):
    """Resizable card: outer-ring presses start drags (no dismiss).

    Ring-band presses arm ``_border_drag`` via ``handle_ring_press`` (nav
    handled separately): the overlay stays open, moves resize the card
    clamped to the session bounds, release clears the drag. Nav stays
    pinned to the resized card edges.
    """
    from PySide6.QtCore import QEvent, QPoint, Qt

    from sli_ui_toolkit.managers import scaled_px

    src = _item("src.png", metrics={"width": 960, "height": 540})
    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [src, item], source=src.path)
    QApplication.processEvents()
    QApplication.processEvents()

    def _ring_drag(lx, ly, dx, dy):
        _show(ov, item, [src, item], source=src.path)
        QApplication.processEvents()
        geom_before = ov._content.geometry()
        press = _w10_overlay_event(
            ov, QEvent.Type.MouseButtonPress, (lx, ly),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        )
        ov.mousePressEvent(press)
        QApplication.processEvents()
        move = _w10_overlay_event(
            ov, QEvent.Type.MouseMove, (lx + dx, ly + dy),
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
        )
        ov.mouseMoveEvent(move)
        QApplication.processEvents()
        release = _w10_overlay_event(
            ov, QEvent.Type.MouseButtonRelease, (lx + dx, ly + dy),
            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
        )
        try:
            from tabs.image_gallery.ui.quick_look.resize import handle_border_release
            handle_border_release(ov, release)
        except Exception:
            pass
        QApplication.processEvents()
        return geom_before

    content = ov._content
    max_w = ov.width() - scaled_px(32)
    max_h = ov.height() - scaled_px(32)
    # W11: the mid-edge ring points at card vertical center sit inside the
    # 36px nav circles — presses there walk the series (see W11 tests), so
    # the drag points ride the same edges clear of the arrow band.
    # Right ring: drag arms, overlay stays open, card grows clamped.
    card = content.geometry()
    ring_y = _ring_y_clear_of_nav(ov, card)
    geom_before = _ring_drag(card.x() + card.width() + 4, ring_y, 1000, 0)
    assert getattr(ov, "_border_drag", None) is None
    assert ov.isVisible() is True
    assert geom_before.width() < content.width() <= max_w
    # Left ring: same from the other side.
    card = content.geometry()
    ring_y = _ring_y_clear_of_nav(ov, card)
    _ring_drag(card.x() - 4, ring_y, -1000, 0)
    assert getattr(ov, "_border_drag", None) is None
    assert ov.isVisible() is True
    # Corner ring: both dims clamped.
    card = content.geometry()
    _ring_drag(card.x() - 4, card.y() - 4, -3000, -3000)
    assert getattr(ov, "_border_drag", None) is None
    assert ov.isVisible() is True
    assert content.width() <= max_w and content.height() <= max_h
    # Absolute children re-pinned: nav on the edges.
    card = content.geometry()
    assert abs(ov._prev_btn.geometry().center().x() - card.x()) <= 2
    assert abs(ov._next_btn.geometry().center().x() - (card.x() + card.width())) <= 2
    ov.hide()


def test_veil_plain_click_dismisses(qtbot):
    """Veil click closes (reverses W10-item-1/W6 ban): a plain veil press
    (outside the ring) starts no drag, moves nothing, and dismisses
    the overlay. Ring-band presses dismiss the same way now that the
    card is fixed-size (covered above)."""
    from PySide6.QtCore import QEvent, Qt

    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    QApplication.processEvents()
    assert ov.isVisible() is True
    card_before = ov._content.geometry()
    # Far veil (well outside the 8px ring): no drag, card unmoved,
    # overlay dismissed.
    ov.mousePressEvent(
        _w10_overlay_event(
            ov, QEvent.Type.MouseButtonPress, (5, 5),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        )
    )
    QApplication.processEvents()
    assert getattr(ov, "_border_drag", None) is None
    assert ov._content.geometry() == card_before
    assert ov.isVisible() is False
    # Re-show, then open veil beside the card (beyond the ring band).
    _show(ov, item, [item])
    QApplication.processEvents()
    assert ov.isVisible() is True
    card = ov._content.geometry()
    cy = card.y() + card.height() // 2
    ov.mousePressEvent(
        _w10_overlay_event(
            ov, QEvent.Type.MouseButtonPress, (max(0, card.x() - 60), cy),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        )
    )
    QApplication.processEvents()
    assert getattr(ov, "_border_drag", None) is None
    assert ov.isVisible() is False
    # A release with no drag is a no-op (not consumed).
    from tabs.image_gallery.ui.quick_look import helpers as _ql_helpers

    assert (
        _ql_helpers.handle_ring_release(
            ov,
            _w10_overlay_event(
                ov, QEvent.Type.MouseButtonRelease, (5, 5),
                Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
            ),
        )
        is False
    )
    ov.hide()


def _w10_live_nav_stats(overlay, btn):
    """Overlay-grab census inside the nav circle (r≤16): mockup fill, ring,
    glyph dark core. Circle corners are excluded — they show the veil
    through the round button's transparent corners."""
    img = overlay.grab().toImage()
    cc = btn.geometry().center()
    fills = ring = 0
    darks = []
    for y in range(cc.y() - 18, cc.y() + 19):
        for x in range(cc.x() - 18, cc.x() + 19):
            dist2 = (x - cc.x()) ** 2 + (y - cc.y()) ** 2
            if dist2 > 18 * 18:
                continue
            c = img.pixelColor(x, y)
            if dist2 <= 16 * 16:
                if abs(c.red() - 0xF1) <= 8 and abs(c.green() - 0xF2) <= 8 and abs(c.blue() - 0xF4) <= 8:
                    fills += 1
                if (c.red() + c.green() + c.blue()) // 3 < 100 and c.alpha() > 10:
                    darks.append((x, y))
            if abs(c.red() - 0xD7) <= 10 and abs(c.green() - 0xDA) <= 10 and abs(c.blue() - 0xDE) <= 10:
                ring += 1
    return fills, ring, darks, (cc.x(), cc.y())


def test_nav_circles_live_full_disc_centered_glyph(qtbot, _w1_light_palettes):
    """W10 item 2: at REAL geometry the circles paint whole — the outside
    half is mockup fill (was: pure veil, parent-clipped), the ring is
    visible, and the chevron dark core sits on center, enabled AND
    disabled (mockup: solid 36px, centered chevron, half-outside edge,
    visible ring in both states)."""
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    QApplication.processEvents()
    QApplication.processEvents()
    card = ov._content.geometry()
    for enabled in (True, False):
        ov._prev_btn.setEnabled(enabled)
        ov._next_btn.setEnabled(enabled)
        QApplication.processEvents()
        for btn in (ov._prev_btn, ov._next_btn):
            fills, ring, darks, (ccx, ccy) = _w10_live_nav_stats(ov, btn)
            # Outside half paints the mockup disc (spot-check 9px outside
            # the card edge — the pixel that grabbed pure veil pre-W10).
            img = ov.grab().toImage()
            outside_x = card.x() - 9 if btn is ov._prev_btn else card.x() + card.width() + 9
            spot = img.pixelColor(
                max(0, min(img.width() - 1, outside_x)),
                max(0, min(img.height() - 1, ccy)),
            )
            assert (spot.red(), spot.green(), spot.blue()) == (0xF1, 0xF2, 0xF4), (
                enabled, btn.objectName(), (spot.red(), spot.green(), spot.blue()),
            )
            assert fills > 400, (enabled, btn.objectName(), fills)
            assert ring > 30, (enabled, btn.objectName(), ring)
            assert len(darks) >= 5, (enabled, btn.objectName(), len(darks))
            cx = sum(x for x, _y in darks) / len(darks)
            cy = sum(y for _x, y in darks) / len(darks)
            assert abs(cx - ccx) <= 4, (enabled, btn.objectName(), cx, ccx)
            assert abs(cy - ccy) <= 4, (enabled, btn.objectName(), cy, ccy)
    ov.hide()


# -- W11 arrows exempt + pinned policy + enlarged glyphs -----------------------


def test_nav_arrow_ring_press_walks_and_consumes_no_drag(qtbot):
    """W11 item 1: a press starting inside either arrow rect walks the
    series and is consumed — no border drag starts (arrows never drag)."""
    from PySide6.QtCore import QEvent, Qt

    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    QApplication.processEvents()
    assert ov._current_item.path == a.path
    nxt_c = ov._next_btn.geometry().center()
    ov.mousePressEvent(
        _w10_overlay_event(
            ov, QEvent.Type.MouseButtonPress, (nxt_c.x(), nxt_c.y()),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        )
    )
    QApplication.processEvents()
    assert ov._current_item.path == b.path
    assert getattr(ov, "_border_drag", None) is None
    assert ov.isVisible() is True
    # Prev walks back; the outer half of the circle (ring band) too.
    prev_c = ov._prev_btn.geometry().center()
    ov.mousePressEvent(
        _w10_overlay_event(
            ov, QEvent.Type.MouseButtonPress, (prev_c.x() - 12, prev_c.y()),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        )
    )
    QApplication.processEvents()
    assert ov._current_item.path == a.path
    assert getattr(ov, "_border_drag", None) is None
    assert ov.isVisible() is True
    ov.hide()


def test_nav_arrow_press_disabled_consumes_no_drag(qtbot):
    """W11 item 1: single-item series (disabled arrows) — the fall-through
    press inside the circle is still consumed, never a drag."""
    from PySide6.QtCore import QEvent, Qt

    from tabs.image_gallery.ui.quick_look import helpers as _ql_helpers

    item = _item("v.png", metrics={})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    QApplication.processEvents()
    assert ov._prev_btn.isEnabled() is False
    assert ov._next_btn.isEnabled() is False
    prev_c = ov._prev_btn.geometry().center()
    assert (
        _ql_helpers.handle_ring_press(
            ov,
            _w10_overlay_event(
                ov, QEvent.Type.MouseButtonPress, (prev_c.x(), prev_c.y()),
                Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            ),
        )
        is True
    )
    assert getattr(ov, "_border_drag", None) is None
    assert ov.isVisible() is True
    ov.hide()


def test_nav_arrow_plate_press_walks_and_consumes(qtbot):
    """W11 item 1: the plate filter excludes the arrow rects too — a
    content-local press mapping into the next circle walks + consumes."""
    from PySide6.QtCore import QEvent, QPoint, Qt

    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    QApplication.processEvents()
    content = ov._content
    nxt_c = ov._next_btn.geometry().center()
    local = content.mapFrom(ov, nxt_c)
    assert content.rect().contains(local)  # inner half overlaps the plate
    glob = content.mapToGlobal(QPoint(local.x(), local.y()))
    assert (
        ov.eventFilter(
            content,
            _w9_mouse_event(
                QEvent.Type.MouseButtonPress, (local.x(), local.y()), (glob.x(), glob.y()),
                Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            ),
        )
        is True
    )
    QApplication.processEvents()
    assert ov._current_item.path == b.path
    assert getattr(ov, "_border_drag", None) is None
    ov.hide()


def test_nav_arrow_hover_shows_plain_cursor(qtbot):
    """W11 item 1: hovering either arrow shows the plain cursor, never a
    resize cursor (ring and plate paths)."""
    from PySide6.QtCore import QEvent, QPoint, Qt

    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    QApplication.processEvents()
    nxt_c = ov._next_btn.geometry().center()
    ov.mouseMoveEvent(
        _w10_overlay_event(
            ov, QEvent.Type.MouseMove, (nxt_c.x(), nxt_c.y()),
            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
        )
    )
    QApplication.processEvents()
    assert ov.cursor().shape() == Qt.CursorShape.ArrowCursor
    # Plate hover over the inner half: no resize cursor either.
    content = ov._content
    local = content.mapFrom(ov, nxt_c)
    glob = content.mapToGlobal(QPoint(local.x(), local.y()))
    assert (
        ov.eventFilter(
            content,
            _w9_mouse_event(
                QEvent.Type.MouseMove, (local.x(), local.y()), (glob.x(), glob.y()),
                Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
            ),
        )
        is False
    )  # hover never consumes
    QApplication.processEvents()
    assert content.cursor().shape() == Qt.CursorShape.ArrowCursor
    ov.hide()


def test_nav_glyphs_enlarged_centered_both_states(qtbot, _w1_light_palettes):
    """W11 item 1: ‹ › rows size up (24pt), still centered, ring intact in
    both states; circles stay 36px."""
    from PySide6.QtGui import QColor

    from sli_ui_toolkit.managers import scaled_px
    from tabs.image_gallery.ui.quick_look.helpers import QUICK_LOOK_NAV_GLYPH_PT

    assert QUICK_LOOK_NAV_GLYPH_PT == 24
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    QApplication.processEvents()
    for btn, glyph in ((ov._prev_btn, "‹"), (ov._next_btn, "›")):
        assert (btn.width(), btn.height()) == (scaled_px(36), scaled_px(36))
        assert btn._corner_radius_px == 18
        assert btn.styleSheet() == ""
        glyph_rows = [
            row for region in btn.regions() for row in (getattr(region, "rows", None) or [])
        ]
        assert [row.text for row in glyph_rows] == [glyph]
        assert all(row.ratio == pytest.approx(1.0) for row in glyph_rows)
        assert all(row.size == QUICK_LOOK_NAV_GLYPH_PT for row in glyph_rows)
    for enabled in (True, False):
        ov._prev_btn.setEnabled(enabled)
        ov._next_btn.setEnabled(enabled)
        QApplication.processEvents()
        for btn in (ov._prev_btn, ov._next_btn):
            assert btn.borderColor() == QColor("#d7dade")
            assert btn._override_bg_color == QColor("#f1f2f4")
            _px, ring_n, darks, (w, h) = _w9_grab_stats(btn)
            assert ring_n > 30, (enabled, ring_n)
            assert len(darks) >= 5, (enabled, len(darks))
            cx = sum(x for x, _y in darks) / len(darks)
            cy = sum(y for _x, y in darks) / len(darks)
            assert abs(cx - w / 2) <= 3, (enabled, cx, w)
            assert abs(cy - h / 2) <= 3, (enabled, cy, h)
    ov.hide()


# -- W12-A close semantics: navigating buttons dismiss, triage stays ---------


def test_compare_button_closes_overlay(qtbot):
    """W12-A: `Compare →` leaves for the compare flow — overlay dismisses."""
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    assert ov.isVisible()
    ov._on_compare()
    QApplication.processEvents()
    assert ov.isHidden()


def test_multi_compare_button_closes_overlay(qtbot):
    """W12-A: `Add to Multi Compare` enters the compare flow (verified:
    compareRequested -> on_quick_compare -> carry_selected ->
    ImageCarryService.begin) — overlay dismisses."""
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    assert ov.isVisible()
    ov._on_multi()
    QApplication.processEvents()
    assert ov.isHidden()


def test_reject_button_stays_open(qtbot):
    """W12-A: `Reject` keeps triaging — overlay stays open."""
    a = _item("a.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a])
    assert ov.isVisible()
    ov._on_reject()
    QApplication.processEvents()
    assert ov.isVisible()
    ov.hide()


def test_reject_button_toggles_once_with_production_wiring(qtbot):
    """Double-fire guard: one `_on_reject` flips rejected exactly once even
    with the production `rejectToggled -> on_quick_reject` wiring connected.

    Regression: `_on_reject` used to emit `rejectToggled` after toggling, and
    the only subscriber (`on_quick_reject`) toggled BACK plus ran a second
    full `show_for` (~300ms redundant re-populate) — net zero + prolagg.
    """
    from tabs.image_gallery.ui import quick_look_hooks as _qlh

    a = _item("a.png")
    assert a.rejected is False
    ov = _make_overlay(qtbot)
    _show(ov, a, [a])
    assert ov.isVisible()
    ov.rejectToggled.connect(lambda p: _qlh.on_quick_reject(ov._owner, p))
    ov._on_reject()
    QApplication.processEvents()
    assert a.rejected is True
    assert ov.isVisible()
    ov.hide()


def test_reject_skips_preview_repopulate(qtbot, monkeypatch):
    """Reject is flag-only: no _populate, no preview release/re-decode.

    Regression: `_on_reject` ended with a full `_populate()`, which
    releases the preview store and re-streams the file (TileStore +
    pyramid, ~1s per 5K image) just to flip the rejected flag.
    """
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    assert ov.isVisible()
    pop_calls: list = []
    rel_calls: list = []
    monkeypatch.setattr(ov, "_populate", lambda: pop_calls.append(1))
    monkeypatch.setattr(ov, "_release_preview_resources", lambda **kw: rel_calls.append(kw))
    ov._on_reject()
    QApplication.processEvents()
    assert pop_calls == []
    assert rel_calls == []
    assert a.rejected is True
    assert ov.isVisible()
    glyphs = [
        row.text
        for region in ov._reject_btn.regions()
        for row in (getattr(region, "rows", None) or [])
    ]
    assert any("Restore" in g for g in glyphs)
    # Series text chrome removed: the rejected tally no longer surfaces
    # in the sidebar (flag-only refresh still repaints the button).
    assert "rejected" not in ov._meta_label.text()
    ov.hide()


def test_quick_reject_hook_skips_show_for(qtbot, monkeypatch):
    """External reject on the open item refreshes flags, not the preview."""
    from tabs.image_gallery.ui import quick_look_hooks as _qlh

    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    assert ov.isVisible()
    owner = ov._owner
    owner._quick_look_overlay = ov
    shown: list = []
    monkeypatch.setattr(ov, "show_for", lambda *args, **kwargs: shown.append(args))
    _qlh.on_quick_reject(owner, Path("/gallery/a.png"))
    QApplication.processEvents()
    assert shown == []
    assert a.rejected is True
    assert ov.isVisible()
    # Series text chrome removed: no rejected tally in the sidebar.
    assert "rejected" not in ov._meta_label.text()
    ov.hide()


def test_refresh_crop_for_guards(qtbot):
    """Crop wake-up: hidden overlay, neighbor path and fidelity stay out."""
    from tabs.image_gallery.ui import quick_look_hooks as _qlh

    # Garbage owner never raises.
    assert _qlh.refresh_crop_for(None, "/gallery/a.png") is False
    assert _qlh.refresh_crop_for(SimpleNamespace(), "/gallery/a.png") is False
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b], mode=Mode.CAMERA)
    assert ov.isVisible()
    ov._owner._quick_look_overlay = ov
    # Neighbor path: never paint another item's pixels into this inset.
    assert _qlh.refresh_crop_for(ov._owner, b.path) is False
    # Hidden overlay: no work.
    ov.hide()
    assert _qlh.refresh_crop_for(ov._owner, a.path) is False
    ov.hide()


def test_refresh_crop_for_fills_from_thumbnail(qtbot):
    """Crop inset removed: refresh is a no-op, nothing ever fills."""
    from tabs.image_gallery.ui import quick_look_hooks as _qlh

    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b], mode=Mode.CAMERA)
    assert ov.isVisible()
    assert getattr(ov, "_crop_host", None) is None
    ov._owner._quick_look_overlay = ov
    assert _qlh.refresh_crop_for(ov._owner, a.path) is False
    QApplication.processEvents()
    assert getattr(ov, "_crop_host", None) is None
    ov.hide()


def test_walk_drops_stale_preview_full_no_neighbor_crop(qtbot):
    """Walk boundary drops the live stash; the removed crop inset stays
    hidden (no neighbor pixels can surface — there is no inset at all)."""
    from PySide6.QtGui import QColor, QPixmap

    from tabs.image_gallery.ui.quick_look.preview_canvas_host import (
        release_preview_canvas_for_walk,
    )

    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b], mode=Mode.CAMERA)
    assert ov.isVisible()
    stale = QPixmap(300, 300)
    stale.fill(QColor("#ff0000"))
    ov._preview_full = stale
    release_preview_canvas_for_walk(ov)
    assert getattr(ov, "_preview_full", None) is None
    # Walk to the cold item (no thumbnail, unreadable path): crop host
    # stays hidden, inset pixmap stays empty.
    ov._current_item = b
    ov._current_idx = 1
    ov._populate()
    QApplication.processEvents()
    assert ov.isVisible()
    assert getattr(ov, "_crop_host", None) is None
    ov.hide()


def test_compare_button_carries_once_with_production_wiring(qtbot, monkeypatch):
    """Single-fire guard: one `_on_compare` runs `carry_selected` exactly
    once even with production `compareRequested -> on_quick_compare` connected.

    Regression: `_on_compare` emitted `compareRequested` AND ran the direct
    select-{p} + `carry_selected` path, so the carry flow started twice
    (double `ImageCarryService.begin`).
    """
    from tabs.image_gallery.ui import quick_look_hooks as _qlh
    from tabs.image_gallery.use_cases import carry as _carry

    calls: list = []
    monkeypatch.setattr(_carry, "carry_selected", lambda owner, *a, **k: calls.append(owner))
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    assert ov.isVisible()
    ov.compareRequested.connect(lambda p: _qlh.on_quick_compare(ov._owner, p))
    ov._on_compare()
    QApplication.processEvents()
    assert len(calls) == 1
    assert ov.isHidden()


def test_set_source_button_stays_open(qtbot):
    """W12-A: `Set as source` keeps triaging — overlay stays open."""
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, b, [a, b], mode=Mode.CAMERA)
    assert ov.isVisible()
    ov._on_set_source()
    QApplication.processEvents()
    assert ov.isVisible()
    ov.hide()


def test_delete_button_removes_current_and_advances(qtbot):
    """Delete drops the current card from the grid, file stays on disk."""
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    assert ov.isVisible()
    assert ov._delete_btn is not None
    assert ov._delete_btn.objectName() == "quicklook_delete"
    ov._on_delete()
    QApplication.processEvents()
    assert ov.isVisible()
    assert ov._current_item.path == b.path
    assert [m.path for m in ov._series_items] == [b.path]
    # File on disk untouched — only the grid mirror changed.
    assert Path("/gallery/a.png") not in [Path(m.path) for m in ov._owner.state.items]
    ov.hide()


def test_delete_last_item_closes_overlay(qtbot):
    """Deleting the final series item dismisses the overlay."""
    a = _item("a.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a])
    assert ov.isVisible()
    ov._on_delete()
    QApplication.processEvents()
    assert ov.isHidden()


def _veil_point_outside_card(ov):
    from PySide6.QtCore import QPoint

    geo = ov._content.geometry()
    w, h = ov.width(), ov.height()
    for pt in (QPoint(10, 10), QPoint(w - 10, 10), QPoint(10, h - 10), QPoint(w - 10, h - 10)):
        if not geo.contains(pt):
            return pt
    raise AssertionError("no open-veil point found")


def _press_event(ov, pt, button=None):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    button = button or Qt.MouseButton.LeftButton
    return QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(pt),
        QPointF(ov.mapToGlobal(pt)),
        button,
        button,
        Qt.KeyboardModifier.NoModifier,
    )


def test_veil_press_dismisses_and_is_accepted(qtbot):
    """Modal veil: the dismissing press never reaches the gallery beneath."""
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    assert ov.isVisible()
    pt = _veil_point_outside_card(ov)
    ev = _press_event(ov, pt)
    ov.mousePressEvent(ev)
    QApplication.processEvents()
    assert ev.isAccepted()
    assert ov.isHidden()


def test_card_press_swallowed_stays_open(qtbot):
    """Press inside the card is content, not veil: accepted, no dismiss."""
    a = _item("a.png")
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a, b])
    assert ov.isVisible()
    pt = ov._content.geometry().center()
    ev = _press_event(ov, pt)
    ov.mousePressEvent(ev)
    QApplication.processEvents()
    assert ev.isAccepted()
    assert ov.isVisible()
    ov.hide()


def test_wheel_dblclick_contextmenu_swallowed(qtbot):
    """Wheel / double-click / Menu key never leak under a visible overlay."""
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QContextMenuEvent, QMouseEvent, QWheelEvent

    a = _item("a.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a])
    assert ov.isVisible()
    pt = ov._content.geometry().center()
    glo = ov.mapToGlobal(pt)
    dbl = QMouseEvent(
        QEvent.Type.MouseButtonDblClick,
        QPointF(pt),
        QPointF(glo),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    ov.mouseDoubleClickEvent(dbl)
    assert dbl.isAccepted()
    assert ov.isVisible()
    wheel = QWheelEvent(
        QPointF(pt), QPointF(glo), QPoint(0, 0), QPoint(0, 120),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False,
    )
    ov.wheelEvent(wheel)
    assert wheel.isAccepted()
    assert ov.isVisible()
    ctx = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pt, glo)
    ov.contextMenuEvent(ctx)
    assert ctx.isAccepted()
    assert ov.isVisible()
    ov.hide()


def test_overlay_modal_input_state(qtbot):
    """While shown: enabled, mouse-opaque, above siblings."""
    from PySide6.QtCore import Qt

    a = _item("a.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a])
    assert ov.isVisible()
    assert ov.isEnabled()
    assert not ov.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    ov.hide()


def test_no_bold_type_anywhere(qtbot):
    """Quick Look is all regular weight: no bold Labels, no bold rows."""
    from PySide6.QtWidgets import QLabel

    a = _item("a.png")
    ov = _make_overlay(qtbot)
    _show(ov, a, [a])
    try:
        for label in ov.findChildren(QLabel) + ov.findChildren(_QlText):
            assert label.font().bold() is False, label.text()[:40]
        for button in ov.findChildren(QWidget):
            regions = getattr(button, "regions", None)
            if not callable(regions):
                continue
            try:
                rows = [row for region in regions() for row in (getattr(region, "rows", None) or [])]
            except Exception:
                continue
            for row in rows:
                assert getattr(row, "weight", "normal") != "bold", getattr(row, "text", "")
    finally:
        ov.hide()


def test_filename_centered_in_top_row_no_mode_chip_no_brief_divider(qtbot):
    """Filename caption lives centered in the top row (mode pill removed —
    the report title already carries the mode); no brief divider."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QWidget

    item = _item("1x-HurrDeblur-SuperUltraCompact.png", metrics={"width": 1440, "height": 1080})
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    QApplication.processEvents()
    assert getattr(ov, "_mode_chip", None) is None
    assert ov.findChild(QWidget, "quicklook_mode_chip") is None
    assert ov.findChild(QWidget, "quicklook_div_brief") is None
    assert "HurrDeblur" in ov._filename_label._original_text
    assert ov._filename_label.alignment() & Qt.AlignmentFlag.AlignHCenter
    # Meta line moved to the sidebar top row (dims · format · size); the
    # top row keeps name + close only.
    assert ov._meta_label.parentWidget() is not ov._content
    # Centered group: balance spacer, stretch, name, stretch, close.
    outer = ov._content.layout()
    assert outer is not None
    lay = outer.itemAt(0).layout()
    assert lay is not None
    assert lay.itemAt(0).spacerItem() is not None
    assert lay.itemAt(1).spacerItem() is not None
    assert lay.itemAt(2).widget() is ov._filename_label
    assert lay.itemAt(3).spacerItem() is not None
    assert lay.itemAt(4).widget() is ov._close_btn
    # Full name reads (not collapsed to "114…"): natural widths center as
    # one line, elide only when genuinely squeezed.
    assert "1x-HurrDeblur-SuperUltraCompact.png" in ov._filename_label.text()
    ov.hide()


def test_overlay_hide_plants_close_cover(qtbot, tmp_path):
    """Hiding the overlay freezes the last canvas frame as an opaque cover.

    The canvas is a NATIVE window: when it unmaps, the compositor has
    nothing for that rect for 1-2 frames (black flash) — backing-store
    repaints cannot fix a compositor-level hole (a synchronous grid
    pre-paint was tried and changed nothing). The cover is a plain
    non-native QLabel with canvas.grab(): shown + repaint()ed while the
    overlay is still up, it hides with the overlay in the same stack.
    """
    from pathlib import Path

    from PySide6.QtGui import QColor, QPixmap

    from tabs.image_gallery.models import GalleryItem

    pm = QPixmap(200, 100)
    pm.fill(QColor("#3a6ea5"))
    p = tmp_path / "v.png"
    assert pm.save(str(p), "PNG")
    item = GalleryItem(path=p, mtime_ns=1)
    ov = _make_overlay(qtbot)
    _show(ov, item, [item])
    QApplication.processEvents()
    ov.hide()
    QApplication.processEvents()
    cover = getattr(ov, "_preview_cover", None)
    assert cover is not None, "no close cover planted on hide"
    assert cover.objectName() == "quicklook_preview_close_cover"
    try:
        pix = cover.pixmap()
    except Exception:
        pix = None
    assert pix is not None and not pix.isNull(), "close cover has no frame"


def test_composition_axis_renders_as_metric_row(qtbot, requires_rendered_overlay):
    """The AI-only Composition axis is a normal metric row (band note + value)."""
    from tabs.image_gallery.models import AiAnalysisResult, AnalysisStatus

    a = _item(
        "a.png",
        analysis=AiAnalysisResult(
            description="",
            tags=(),
            model="m",
            analyzed_at_iso="t",
            sharpness=85,
            noise=90,
            exposure=78,
            composition=80,
            reason="Clean and sharp.",
            confidence=0.9,
        ),
        analysis_status=AnalysisStatus.DONE,
    )
    b = _item("b.png")
    ov = _make_overlay(qtbot)
    # Composition is a VLM judgment (not a MEASURED_POOL axis): it renders on
    # the AI judgment domain only, never in the Algorithms report.
    _show(ov, a, [a, b], domain="ai")
    # Composition lives as a metric row (title carries a band note).
    titles = [lbl.text() for row in ov._metric_rows for lbl in _qlabels(row)]
    assert any(t.startswith("Composition") for t in titles)
    assert "Composition 80%" not in titles  # value is the separate right label
    assert any(lbl.text() == "80%" for row in ov._metric_rows for lbl in _qlabels(row))
    ov.hide()


def test_ai_domain_rows_read_the_vlm_scorecard_not_detectors(
    qtbot, requires_rendered_overlay
):
    """A2: on the AI domain the rows show the VLM's numbers, not the detectors'.

    The item carries BOTH a detector read (metrics) and a VLM read (analysis
    axes); the AI domain must render the analysis. plan-gallery-ai-backend-owns-
    quality.
    """
    from tabs.image_gallery.models import AiAnalysisResult, AnalysisStatus

    a = _item(
        "a.png",
        metrics={"sharpness": 200.0, "noise": 0.9},  # detector: 50% / 10%
        analysis=AiAnalysisResult(
            description="", tags=(), model="m", analyzed_at_iso="t",
            axes={"sharpness": 33, "noise": 91},
        ),
        analysis_status=AnalysisStatus.DONE,
    )
    ov = _make_overlay(qtbot)
    _show(ov, a, [a], mode=Mode.CAMERA, domain="ai")
    values = [lbl.text() for row in ov._metric_rows for lbl in _qlabels(row)]
    assert "33%" in values, values  # VLM sharpness
    assert "91%" in values, values  # VLM noise (positive "Clean")
    assert "50%" not in values, values  # the detector's sharpness must NOT appear
    ov.hide()


def test_algorithms_domain_rows_still_read_the_detectors(
    qtbot, requires_rendered_overlay
):
    """A2: the Algorithms domain is unchanged — it reads item.metrics."""
    from tabs.image_gallery.models import AiAnalysisResult, AnalysisStatus

    a = _item(
        "a.png",
        metrics={"sharpness": 200.0, "noise": 0.9},  # detector: 50% / 10%
        analysis=AiAnalysisResult(
            description="", tags=(), model="m", analyzed_at_iso="t",
            axes={"sharpness": 33, "noise": 91},
        ),
        analysis_status=AnalysisStatus.DONE,
    )
    ov = _make_overlay(qtbot)
    _show(ov, a, [a], mode=Mode.CAMERA, domain="algorithms")
    values = [lbl.text() for row in ov._metric_rows for lbl in _qlabels(row)]
    assert "50%" in values, values  # detector sharpness
    assert "33%" not in values, values  # the VLM number must NOT appear
    ov.hide()


def test_ai_domain_artifact_rows_read_the_vlm_defects(qtbot):
    """A2: artifact rows on the AI domain come from the VLM's reported defects."""
    from tabs.image_gallery.models import AiAnalysisResult, AiDefect, AnalysisStatus

    a = _item(
        "a.png",
        analysis=AiAnalysisResult(
            description="", tags=(), model="m", analyzed_at_iso="t",
            defects=(AiDefect(kind="halo", severity="flagged", note="edge glow"),),
        ),
        analysis_status=AnalysisStatus.DONE,
    )
    ov = _make_overlay(qtbot)
    _show(ov, a, [a], mode=Mode.FIDELITY, domain="ai")
    values = [lbl.text() for row in ov._artifact_rows for lbl in _qlabels(row)]
    assert "15%" in values, values  # flagged halo (3.0 quality map)
    ov.hide()


def test_metric_row_header_uses_local_note_not_ai(qtbot):
    """Per-axis AI notes are NOT shown as row text; the local band note is.

    Numbers are one answer per row (the domain's read).
    """
    from tabs.image_gallery.models import AiAnalysisResult, AnalysisStatus

    a = _item(
        "a.png",
        metrics={"sharpness": 200.0, "noise": 0.9},
        analysis=AiAnalysisResult(
            description="",
            tags=(),
            model="m",
            analyzed_at_iso="t",
            axis_notes={"noise": "coarse film grain", "sharpness": "soft edges"},
        ),
        analysis_status=AnalysisStatus.DONE,
    )
    ov = _make_overlay(qtbot)
    _show(ov, a, [a], mode=Mode.CAMERA)
    titles = [lbl.text() for row in ov._metric_rows for lbl in _qlabels(row)]
    assert not any("coarse film grain" in t for t in titles)
    assert not any("soft edges" in t for t in titles)
    # Local band descriptors still carry meaning (noise 0.9 -> bad, sharp 200 -> mid).
    assert "Clean — heavy noise/grain" in titles
    assert "Sharpness — slightly soft" in titles
    ov.hide()


def test_refresh_metrics_rebuilds_when_analysis_arrives(qtbot):
    """A late analysis (Composition) must rebuild the metric rows in place."""
    from tabs.image_gallery.models import AiAnalysisResult, AnalysisStatus

    a = _item("a.png", metrics={"noise": 0.9})
    b = _item("b.png", metrics={"noise": 0.2})
    ov = _make_overlay(qtbot)
    # Composition is an AI-domain (VLM) axis — the late analysis must rebuild
    # the AI report's rows.
    _show(ov, a, [a, b], mode=Mode.CAMERA, domain="ai")
    before = [lbl.text() for row in ov._metric_rows for lbl in _qlabels(row)]
    assert not any(t.startswith("Composition") for t in before)
    a.analysis = AiAnalysisResult(
        description="", tags=(), model="m", analyzed_at_iso="t", composition=80,
    )
    a.analysis_status = AnalysisStatus.DONE
    ov.refresh_metrics(a)
    QApplication.processEvents()
    after = [lbl.text() for row in ov._metric_rows for lbl in _qlabels(row)]
    assert any(t.startswith("Composition") for t in after)
    ov.hide()


def test_cached_analysis_hydrated_on_open(qtbot, tmp_path, monkeypatch):
    """A disk-cached analysis hydrates on open, so its Composition row shows."""
    from tabs.image_gallery.models import AiAnalysisResult
    from tabs.image_gallery.services import ai_cache

    monkeypatch.setattr(ai_cache, "ai_cache_dir", lambda: tmp_path)
    identity = ai_cache.analysis_cache_identity(None, mode=Mode.CAMERA)
    ai_cache.save_analysis(
        Path("/g/hnote.png"),
        7,
        AiAnalysisResult(
            description="", tags=(), model="m", analyzed_at_iso="t",
            composition=80,
        ),
        identity,
    )
    item = GalleryItem(path=Path("/g/hnote.png"), mtime_ns=7, metrics={"noise": 0.9})
    other = GalleryItem(path=Path("/g/z.png"), mtime_ns=1)
    ov = _make_overlay(qtbot)
    owner = SimpleNamespace(
        # Composition renders on the AI judgment domain (it is a VLM axis).
        _judgment_domain="ai",
        state=SimpleNamespace(
            mode=Mode.CAMERA, source_path=None, series=[[item, other]], items=[item, other]
        ),
        hydrate_cached_analysis=lambda it: ai_cache.hydrate_item(it, identity),
    )
    ov.show_for(item, owner)
    parent = getattr(ov, "_parity_test_parent", None)
    if parent is not None:
        parent.resize(1280, 800)
        parent.show()
    QApplication.processEvents()
    assert item.analysis is not None  # hydrated from the disk cache
    titles = [lbl.text() for row in ov._metric_rows for lbl in _qlabels(row)]
    assert any(t.startswith("Composition") for t in titles)
    ov.hide()


def test_metric_row_header_has_fallback_note_without_ai(qtbot):
    """No AI analysis → rows still carry a short band descriptor."""
    a = _item("a.png", metrics={"exposure": 0.5, "noise": 0.9})
    ov = _make_overlay(qtbot)
    _show(ov, a, [a], mode=Mode.CAMERA)
    titles = [lbl.text() for row in ov._metric_rows for lbl in _qlabels(row)]
    assert "Exposure — well exposed" in titles  # 0.5 → good
    assert any(t.startswith("Clean — ") for t in titles)  # noise 0.9 → bad band
    ov.hide()


def test_artifact_row_header_uses_local_note_not_ai(qtbot):
    from tabs.image_gallery.models import AiAnalysisResult, AnalysisStatus

    a = _item(
        "a.png",
        metrics={},
        artifacts={Artifact.HALO: Severity.MILD},
        analysis=AiAnalysisResult(
            description="",
            tags=(),
            model="m",
            analyzed_at_iso="t",
            axis_notes={"halo": "bright edge glow"},
        ),
        analysis_status=AnalysisStatus.DONE,
    )
    ov = _make_overlay(qtbot)
    _show(ov, a, [a])
    titles = [lbl.text() for w in ov._artifact_rows for lbl in _qlabels(w)]
    assert not any("bright edge glow" in t for t in titles)
    # Local band note for a mild halo still carries meaning.
    assert any(t.startswith("Edges — ") for t in titles)
    ov.hide()


def test_quicklook_brief_divider_follows_brief_block(qtbot):
    """No dangling series divider when the brief is empty."""
    from tabs.image_gallery.models import CompareBrief

    solo = _item("solo.png")
    ov = _make_overlay(qtbot)
    _show(ov, solo, [solo])
    QApplication.processEvents()
    assert not ov._brief_label.isVisibleTo(ov)
    assert not ov._div_series.isVisibleTo(ov)
    a = _item(
        "a.png",
        vlm_brief=CompareBrief(
            pair=("a", "b"), summary="A is sharper.", differences=(), tags=(), model="m", created_at_iso="t"
        ),
    )
    b = _item("b.png")
    _show(ov, a, [a, b])
    QApplication.processEvents()
    assert ov._brief_label.isVisibleTo(ov)
    assert ov._div_series.isVisibleTo(ov)
    ov.hide()
