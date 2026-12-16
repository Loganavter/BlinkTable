"""One image-ghost center: every image drag/carry uses the same preview + source dim."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

from events.drag_drop_handler import DragAndDropService
from events.image_carry import ImageCarryService
from ui.widgets.image_ghost_center import (
    IMAGE_GHOST_EDGE,
    IMAGE_GHOST_OPACITY,
    IMAGE_GHOST_SCOPE,
    IMAGE_GHOST_SOURCE_OPACITY,
    image_ghost_for_sources,
    image_ghost_hotspot,
    image_ghost_hotspot_point,
    set_drag_source_active,
)
from ui.widgets.rating_item import RatingListItem


@pytest.fixture(autouse=True)
def _reset_singletons():
    DragAndDropService._instance = None
    ImageCarryService._instance = None
    yield
    DragAndDropService._instance = None
    ImageCarryService._instance = None


def _png(tmp_path: Path, name: str, width: int, height: int, color: str) -> Path:
    path = tmp_path / name
    pix = QPixmap(width, height)
    pix.fill(QColor(color))
    assert pix.save(str(path), "PNG")
    return path


def _row(path: Path, *, index: int = 0, list_num: int = 1) -> RatingListItem:
    return RatingListItem(
        index=index,
        text=path.name,
        rating=1,
        full_path=str(path),
        list_num=list_num,
        get_rating=lambda *args, **kwargs: 1,
        increment_rating=lambda *args, **kwargs: None,
        decrement_rating=lambda *args, **kwargs: None,
        create_rating_gesture=lambda *args, **kwargs: None,
        on_update_drop_indicator=lambda *args, **kwargs: None,
        on_clear_drop_indicator=lambda: None,
        is_current=True,
    )


def _event(global_pos: QPointF):
    return SimpleNamespace(
        globalPosition=lambda: global_pos, position=lambda: global_pos
    )


def _dnd_service(host: QWidget, paths: list[Path]):
    items = [SimpleNamespace(path=str(p), rating=0) for p in paths]
    document = SimpleNamespace(image_list1=items, image_list2=[])
    store = SimpleNamespace(
        workspace=SimpleNamespace(active_session_id="sess-ic", sessions=[]),
        get_session_state_slot=lambda _slot: document,
        get_active_workspace_session=lambda: None,
        get_workspace_session=lambda _sid: None,
    )
    return DragAndDropService(store, parent=host)


def _has_count_badge(pix: QPixmap) -> bool:
    img = pix.toImage()
    blue = 0
    for x in range(max(0, pix.width() - 24), pix.width()):
        for y in range(min(24, pix.height())):
            c = img.pixelColor(x, y)
            if c.blue() > 150 and c.red() < 120 and c.green() < 190:
                blue += 1
    return blue > 12


def test_row_drag_ghost_is_gallery_thumbnail_and_dims_source(qapp, tmp_path, monkeypatch):
    p1 = _png(tmp_path, "a.png", 400, 300, "#ff0000")
    p2 = _png(tmp_path, "b.png", 400, 300, "#00ff00")
    host = QWidget()
    host.setGeometry(0, 0, 800, 600)
    host.show()
    service = _dnd_service(host, [p1, p2])
    row = _row(p1)
    row.setParent(host)
    row.setGeometry(0, 0, 320, 36)
    row.show()
    try:
        service.start_drag(row, _event(host.mapToGlobal(QPointF(20, 20))))
        assert service.is_dragging()
        pix = service._ghost._widget._pixmap
        assert (pix.width(), pix.height()) == (IMAGE_GHOST_EDGE, 84)
        assert service._ghost._opacity == IMAGE_GHOST_OPACITY
        assert service._ghost._scope == IMAGE_GHOST_SCOPE
        assert service._ghost._hotspot == image_ghost_hotspot(pix)
        effect = row.graphicsEffect()
        assert isinstance(effect, QGraphicsOpacityEffect)
        assert effect.opacity() == pytest.approx(IMAGE_GHOST_SOURCE_OPACITY)
        service._cleanup()
        assert row.graphicsEffect() is None
    finally:
        service._cleanup()
        row.deleteLater()
        host.deleteLater()


def test_row_drag_multi_ghost_shows_thumbnail_with_count_badge(
    qapp, tmp_path, monkeypatch
):
    p1 = _png(tmp_path, "a.png", 400, 300, "#ff0000")
    p2 = _png(tmp_path, "b.png", 400, 300, "#00ff00")
    host = QWidget()
    host.setGeometry(0, 0, 800, 600)
    host.show()
    service = _dnd_service(host, [p1, p2])
    row = _row(p1)
    row.setParent(host)
    row.setGeometry(0, 0, 320, 36)
    row.show()
    monkeypatch.setattr(row, "drag_indices", lambda: [0, 1])
    try:
        service.start_drag(row, _event(host.mapToGlobal(QPointF(20, 20))))
        pix = service._ghost._widget._pixmap
        assert (pix.width(), pix.height()) == (IMAGE_GHOST_EDGE + 15, 84 + 15)
        assert _has_count_badge(pix)
    finally:
        service._cleanup()
        row.deleteLater()
        host.deleteLater()


def test_image_carry_multi_ghost_uses_same_composed_preview(qapp, tmp_path):
    p1 = _png(tmp_path, "a.png", 400, 300, "#ff0000")
    p2 = _png(tmp_path, "b.png", 200, 100, "#00ff00")
    window = QWidget()
    window.setGeometry(0, 0, 800, 600)
    window.show()
    store = SimpleNamespace(
        workspace=SimpleNamespace(active_session_id="s1", sessions=[]),
        get_workspace_session=lambda _sid: None,
        get_active_workspace_session=lambda: None,
        switch_workspace_session=lambda _sid: False,
    )
    service = ImageCarryService(store, window)
    try:
        assert service.begin([p1]) is True
        single = service._ghost._widget._pixmap
        assert (single.width(), single.height()) == (IMAGE_GHOST_EDGE, 84)
        assert service._ghost._opacity == IMAGE_GHOST_OPACITY
        assert service._ghost._scope == IMAGE_GHOST_SCOPE
        assert service._ghost._hotspot == image_ghost_hotspot(single)
        service.cancel()

        assert service.begin([p1, p2]) is True
        multi = service._ghost._widget._pixmap
        assert (multi.width(), multi.height()) == (IMAGE_GHOST_EDGE + 15, 84 + 15)
        assert service._ghost._hotspot == image_ghost_hotspot(multi)
        assert _has_count_badge(multi)
    finally:
        service.cancel()
        window.deleteLater()


def test_drag_source_active_uses_one_managed_opacity_effect(qapp):
    widget = QWidget()
    try:
        set_drag_source_active(widget, True)
        effect = widget.graphicsEffect()
        assert isinstance(effect, QGraphicsOpacityEffect)
        assert effect.opacity() == pytest.approx(IMAGE_GHOST_SOURCE_OPACITY)
        set_drag_source_active(widget, False)
        assert widget.graphicsEffect() is None
    finally:
        widget.deleteLater()


def test_image_ghost_hotspot_is_center_for_ghost_and_qdrag(qapp):
    pix = QPixmap(400, 300)
    pix.fill(QColor("#ff0000"))
    assert image_ghost_hotspot(pix) == QPointF(200.0, 150.0)
    assert image_ghost_hotspot_point(pix).x() == 200
    assert image_ghost_hotspot_point(pix).y() == 150


def test_image_ghost_for_sources_precedence_and_fallback(qapp, tmp_path):
    pix = QPixmap(40, 40)
    pix.fill(QColor("#ff0000"))
    green = QImage(40, 40, QImage.Format.Format_RGB32)
    green.fill(QColor("#00ff00"))
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    good = _png(tmp_path, "good.png", 40, 40, "#0000ff")

    explicit = image_ghost_for_sources([good], pixmap=pix, image=green)
    assert explicit.toImage().pixelColor(0, 0).red() > 200

    pixel_first = image_ghost_for_sources([good], image=green)
    assert pixel_first.toImage().pixelColor(0, 0).green() > 200

    path_fallback = image_ghost_for_sources([bad, good], count=1)
    assert path_fallback.toImage().pixelColor(0, 0).blue() > 200

    placeholder = image_ghost_for_sources([bad], count=2)
    assert not placeholder.isNull()
    assert placeholder.width() > IMAGE_GHOST_EDGE
