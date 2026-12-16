"""Image carry / Move (DragGhost under cursor) for cross-tab delivery."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent, QPixmap
from PySide6.QtWidgets import QWidget


@pytest.fixture
def carry_service(qapp, monkeypatch, tmp_path):
    import events.image_carry as carry_mod
    from events.drag_drop_handler import DragAndDropService

    monkeypatch.setattr(carry_mod.ImageCarryService, "_instance", None)
    monkeypatch.setattr(DragAndDropService, "_instance", None)
    window = QWidget()
    store = SimpleNamespace(
        workspace=SimpleNamespace(active_session_id="s1", sessions=[]),
        get_workspace_session=lambda _sid: None,
        get_active_workspace_session=lambda: None,
        switch_workspace_session=lambda _sid: False,
    )
    service = carry_mod.ImageCarryService(store, window)
    img = tmp_path / "shot.png"
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.red)
    pix.save(str(img), "PNG")
    yield service, img, window
    service.cancel()
    window.deleteLater()


def test_begin_requires_existing_file(carry_service):
    service, img, _window = carry_service
    assert service.begin([img]) is True
    assert service.is_active()
    service.cancel()
    assert not service.is_active()
    assert service.begin([Path("/no/such/file.png")]) is False


def test_begin_uses_centered_shared_ghost_chrome(carry_service):
    service, img, _window = carry_service
    assert service.begin([img]) is True
    pixmap = service._ghost._widget._pixmap
    hotspot = service._ghost._hotspot
    assert hotspot == QPointF(pixmap.width() / 2.0, pixmap.height() / 2.0)
    assert service._ghost._opacity == 1.0
    assert service._ghost._scope == "window"
    service.cancel()


def test_finish_ignored_until_armed(carry_service, monkeypatch):
    service, img, window = carry_service
    assert service.begin([img]) is True
    assert not service._armed

    delivered: list[bool] = []
    monkeypatch.setattr(
        service, "_try_deliver", lambda _pos: delivered.append(True) or True
    )

    release = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(10, 10),
        QPointF(window.mapToGlobal(QPoint(10, 10))),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    service.finish(release)
    assert delivered == []
    assert service.is_active()

    service._armed = True
    service.finish(release)
    assert delivered == [True]
    assert not service.is_active()


def test_schedule_pending_insert_routes_through_tab_handle_drop(monkeypatch):
    import tabs.registry as registry_mod
    from ui.main_window.tab_strip_drop import schedule_pending_insert

    calls: list[tuple] = []

    class FakeRegistry:
        def create_service_for(self, *_a, **_k):
            raise AssertionError("no tab-specific insert service should be used")

        def route_drop(self, session_type, paths, hint=None):
            calls.append((session_type, list(paths), hint))
            return True

    monkeypatch.setattr(registry_mod, "TabRegistry", FakeRegistry)

    assert schedule_pending_insert("image_compare", [Path("/tmp/a.png")])
    assert calls == [
        ("image_compare", [Path("/tmp/a.png")], {"pending_insert": True})
    ]


def test_router_forwards_carry_before_flyout_dnd(qapp, monkeypatch):
    from events import router
    from events.image_carry import ImageCarryService

    monkeypatch.setattr(ImageCarryService, "_instance", None)
    window = QWidget()
    store = SimpleNamespace()
    carry = ImageCarryService(store, window)
    carry._active = True
    carry._armed = True
    moved: list[int] = []
    finished: list[int] = []
    monkeypatch.setattr(carry, "update_position", lambda _e: moved.append(1))
    monkeypatch.setattr(carry, "finish", lambda _e: finished.append(1))

    dnd = SimpleNamespace(is_dragging=lambda: False)
    move = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(1, 1),
        QPointF(1, 1),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    assert router.route_drag_and_drop_override(None, move, dnd) is True
    assert moved == [1]

    release = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(1, 1),
        QPointF(1, 1),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    assert router.route_drag_and_drop_override(None, release, dnd) is True
    assert finished == [1]
    carry.cancel()
    window.deleteLater()


def test_carry_routes_delivery_through_shared_strip_and_canvas_router(
    carry_service, monkeypatch
):
    import ui.main_window.tab_strip_drop as router

    service, img, window = carry_service
    strip = SimpleNamespace(tab_bar=object())
    window.ui = SimpleNamespace(workspace_tabs=strip)
    pos = QPoint(40, 30)
    strip_calls: list = []
    canvas_calls: list = []
    strip_delivers = {"ok": False}

    def _strip(*args, **kwargs):
        strip_calls.append((args, kwargs))
        return strip_delivers["ok"]

    def _canvas(*args, **kwargs):
        canvas_calls.append((args, kwargs))
        return True

    monkeypatch.setattr(router, "deliver_gallery_drop", _strip)
    monkeypatch.setattr(router, "deliver_drop_to_active_canvas", _canvas)
    assert service.begin([img]) is True

    assert service._try_deliver(pos) is True
    assert strip_calls == [
        ((window, service.store, strip, pos, [img]), {"source_session_id": "s1"})
    ]
    assert canvas_calls == [((service.store, pos, [img]), {})]

    strip_calls.clear()
    canvas_calls.clear()
    strip_delivers["ok"] = True
    assert service._try_deliver(pos) is True
    assert strip_calls == [
        ((window, service.store, strip, pos, [img]), {"source_session_id": "s1"})
    ]
    assert canvas_calls == []


def test_carry_release_over_source_tab_is_drop_back_and_other_tab_delivers(
    carry_service, monkeypatch
):
    import ui.main_window.tab_strip_drop as router
    from tabs.registry import TabRegistry

    class _Bar:
        ORIGIN = QPoint(1000, 40)

        def mapFromGlobal(self, gp):
            return gp - self.ORIGIN

        def rect(self):
            return QRect(0, 0, 300, 30)

        def tabAt(self, pos):
            if QRect(0, 0, 150, 30).contains(pos):
                return 0
            if QRect(150, 0, 150, 30).contains(pos):
                return 1
            return -1

    class _Strip:
        def __init__(self):
            self.tab_bar = _Bar()
            self.current = None

        def tabData(self, index):
            return {0: "s1", 1: "s2"}.get(index)

        def setCurrentIndex(self, index):
            self.current = index

    service, img, window = carry_service
    strip = _Strip()
    window.ui = SimpleNamespace(workspace_tabs=strip)
    sessions = {
        "s1": SimpleNamespace(id="s1", session_type="image_gallery"),
        "s2": SimpleNamespace(id="s2", session_type="image_compare"),
    }
    monkeypatch.setattr(
        service.store, "get_workspace_session", lambda sid: sessions.get(sid)
    )
    monkeypatch.setattr(
        TabRegistry,
        "get_tab",
        lambda self, _st: SimpleNamespace(accepts_drop=lambda ps: True),
    )
    class _StubQTimer:
        @staticmethod
        def singleShot(_ms, fn):
            fn()

    monkeypatch.setattr("PySide6.QtCore.QTimer", _StubQTimer)
    scheduled: list = []
    monkeypatch.setattr(
        router,
        "schedule_pending_insert",
        lambda st, ps: scheduled.append((st, list(ps))) or True,
    )

    def _release(pos):
        return QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            QPointF(5, 5),
            QPointF(pos),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )

    assert service.begin([img]) is True
    service._armed = True
    service.finish(_release(_Bar.ORIGIN + QPoint(75, 15)))
    assert service.is_active()
    assert scheduled == []
    assert strip.current is None

    service.finish(_release(_Bar.ORIGIN + QPoint(225, 15)))
    assert not service.is_active()
    assert strip.current == 1
    assert scheduled == [("image_compare", [img])]


def test_carry_move_uses_shared_strip_hover_and_clears_on_unwind(carry_service):
    service, img, window = carry_service
    calls: list = []
    strip = SimpleNamespace(
        set_drag_hover_from_global=lambda pos: calls.append(("hover", pos)) or -1,
        clear_drag_hover=lambda: calls.append(("clear",)),
    )
    window.ui = SimpleNamespace(workspace_tabs=strip)

    assert service.begin([img]) is True
    pos = QPointF(40, 30)
    service.update_position(SimpleNamespace(globalPosition=lambda: pos))
    assert calls == [("hover", pos)]
    service.cancel()
    assert calls[-1] == ("clear",)


def test_carry_uses_registered_path_drop_target(carry_service, monkeypatch):
    from events.drag_drop_handler import DragAndDropService
    from PySide6.QtWidgets import QApplication

    service, img, window = carry_service
    record: list = []
    target = SimpleNamespace(
        isVisible=lambda: True,
        mapFromGlobal=lambda _p: QPoint(1, 1),
        rect=lambda: QRect(0, 0, 10, 10),
        can_accept_drop=lambda payload: "paths" in payload,
        update_drop_indicator=lambda pos: record.append(("update", pos)),
        clear_drop_indicator=lambda: record.append(("clear",)),
        handle_drop=lambda payload, pos: record.append(
            ("drop", list(payload["paths"]), pos)
        ),
    )
    dnd = DragAndDropService(SimpleNamespace(), window)
    dnd._drop_targets = [target]
    monkeypatch.setattr(QApplication, "widgetAt", staticmethod(lambda _p: None))

    assert service.begin([img]) is True
    pos = QPointF(40, 30)
    service.update_position(SimpleNamespace(globalPosition=lambda: pos))
    assert any(entry[0] == "update" for entry in record)

    service._armed = True
    release = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(5, 5),
        pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    service.finish(release)
    assert not service.is_active()
    assert [entry for entry in record if entry[0] == "drop"] == [
        ("drop", [img], pos)
    ]
    assert ("clear",) in record
    dnd._cleanup()
