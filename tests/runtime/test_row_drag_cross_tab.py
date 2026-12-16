"""List-row drag ghost across workspace tabs.

Guards the cross-tab row-drag gestures: the drag payload carries image paths,
the strip mirrors hover + arms dwell from global coordinates, a release over a
tab delivers through the strip router, a release over the active tab content
delivers through the shared active-canvas helper, and cleanup always drops the
strip hover. Also pins the dwell-switch case in the strip router: active ==
target is only drop-back when it is the drag-source session.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QWidget

from events.drag_drop_handler import DragAndDropService
from events.image_carry import ImageCarryService
from shared_toolkit.ui.overlay_layer import OverlayLayer


@pytest.fixture(autouse=True)
def _reset_singletons():
    DragAndDropService._instance = None
    ImageCarryService._instance = None
    yield
    DragAndDropService._instance = None
    ImageCarryService._instance = None


def _make_row():
    from ui.widgets.rating_item import RatingListItem

    return RatingListItem(
        index=1,
        text="b.png",
        rating=1,
        full_path="/tmp/b.png",
        list_num=1,
        get_rating=lambda *args, **kwargs: 1,
        increment_rating=lambda *args, **kwargs: None,
        decrement_rating=lambda *args, **kwargs: None,
        create_rating_gesture=lambda *args, **kwargs: None,
        on_update_drop_indicator=lambda *args, **kwargs: None,
        on_clear_drop_indicator=lambda: None,
        is_current=True,
    )


def _fake_event(global_pos: QPointF):
    return SimpleNamespace(
        globalPosition=lambda: global_pos, position=lambda: global_pos
    )


def _release(global_pos: QPointF):
    return QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(5, 5),
        global_pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


class _StripSpy:
    def __init__(self):
        self.hover_calls: list = []
        self.clear_calls = 0

    def set_drag_hover_from_global(self, global_pos):
        self.hover_calls.append(global_pos)
        return 1

    def clear_drag_hover(self):
        self.clear_calls += 1


def _host(tmp_path, paths: list[str] | None = None):
    host = QWidget()
    host.setGeometry(0, 0, 800, 600)
    host.overlay_layer = OverlayLayer(host)
    strip = _StripSpy()
    host.ui = SimpleNamespace(workspace_tabs=strip)
    host.show()

    paths = paths if paths is not None else [str(tmp_path / "a.png"), str(tmp_path / "b.png")]
    items = [SimpleNamespace(rating=0, path=p) for p in paths]
    document = SimpleNamespace(image_list1=items, image_list2=[])
    store = SimpleNamespace(
        workspace=SimpleNamespace(active_session_id="sess-ic"),
        get_session_state_slot=lambda _slot: document,
        get_active_workspace_session=lambda: None,
    )
    service = DragAndDropService(store, parent=host)
    row = _make_row()
    row.setParent(host)
    row.show()
    return host, strip, service, row


def test_source_data_carries_image_paths(qapp, tmp_path):
    host, _strip, service, row = _host(tmp_path)
    try:
        start_global = host.mapToGlobal(QPoint(50, 50))
        service.start_drag(row, _fake_event(QPointF(start_global)))
        assert service.is_dragging()
        assert service._source_data["paths"] == [Path(str(tmp_path / "b.png"))]
        assert service._source_session_id == "sess-ic"
    finally:
        service._cleanup()
        row.deleteLater()
        host.deleteLater()


def test_source_data_carries_all_dragged_indices_paths(qapp, tmp_path, monkeypatch):
    host, _strip, service, row = _host(tmp_path)
    monkeypatch.setattr(row, "drag_indices", lambda: [0, 1])
    try:
        start_global = host.mapToGlobal(QPoint(50, 50))
        service.start_drag(row, _fake_event(QPointF(start_global)))
        assert service._source_data["indices"] == [0, 1]
        assert service._source_data["paths"] == [
            Path(str(tmp_path / "a.png")),
            Path(str(tmp_path / "b.png")),
        ]
    finally:
        service._cleanup()
        row.deleteLater()
        host.deleteLater()


def test_paths_for_indices_dedups_and_skips_empty():
    items = [
        SimpleNamespace(path="/a.png"),
        SimpleNamespace(path=""),
        SimpleNamespace(path="/a.png"),
    ]
    assert DragAndDropService._paths_for_indices(items, [0, 1, 2]) == [
        Path("/a.png")
    ]
    assert DragAndDropService._paths_for_indices(items, [1]) == []
    assert DragAndDropService._paths_for_indices(items, [99]) == []


def test_move_updates_strip_hover_and_cleanup_clears_it(qapp, tmp_path):
    host, strip, service, row = _host(tmp_path)
    try:
        start_global = host.mapToGlobal(QPoint(50, 50))
        service.start_drag(row, _fake_event(QPointF(start_global)))
        move_global = host.mapToGlobal(QPoint(300, 20))
        service.update_drag_position(_fake_event(QPointF(move_global)))
        assert strip.hover_calls == [QPointF(move_global)]
        service._cleanup()
        assert strip.clear_calls == 1
    finally:
        row.deleteLater()
        host.deleteLater()


def test_release_over_strip_delivers_paths_and_unwinds(qapp, tmp_path, monkeypatch):
    import ui.main_window.tab_strip_drop as router

    host, _strip, service, row = _host(tmp_path)
    calls: list = []
    canvas_calls: list = []
    monkeypatch.setattr(
        router,
        "deliver_gallery_drop",
        lambda *a, **k: calls.append((a, k)) or True,
    )
    monkeypatch.setattr(
        router,
        "deliver_drop_to_active_canvas",
        lambda *a, **k: canvas_calls.append((a, k)) or True,
    )
    try:
        start_global = host.mapToGlobal(QPoint(50, 50))
        service.start_drag(row, _fake_event(QPointF(start_global)))
        release_global = host.mapToGlobal(QPoint(400, 20))
        service.finish_drag(_release(QPointF(release_global)))

        assert len(calls) == 1
        args, kwargs = calls[0]
        assert args[0] is host
        assert args[1] is service.store
        assert args[2] is host.ui.workspace_tabs
        assert args[3] == release_global
        assert args[4] == [Path(str(tmp_path / "b.png"))]
        assert kwargs == {"source_session_id": "sess-ic"}
        assert canvas_calls == []
        assert not service.is_dragging()
        assert not service._ghost.is_showing
    finally:
        row.deleteLater()
        host.deleteLater()


def test_release_over_active_canvas_uses_shared_helper(qapp, tmp_path, monkeypatch):
    import ui.main_window.tab_strip_drop as router

    host, _strip, service, row = _host(tmp_path)
    strip_calls: list = []
    canvas_calls: list = []
    monkeypatch.setattr(
        router,
        "deliver_gallery_drop",
        lambda *a, **k: strip_calls.append((a, k)) or False,
    )
    monkeypatch.setattr(
        router,
        "deliver_drop_to_active_canvas",
        lambda *a, **k: canvas_calls.append((a, k)) or True,
    )
    try:
        start_global = host.mapToGlobal(QPoint(50, 50))
        service.start_drag(row, _fake_event(QPointF(start_global)))
        release_global = host.mapToGlobal(QPoint(200, 300))
        service.finish_drag(_release(QPointF(release_global)))

        assert len(strip_calls) == 1
        assert len(canvas_calls) == 1
        args, _kwargs = canvas_calls[0]
        assert args == (
            service.store,
            release_global,
            [Path(str(tmp_path / "b.png"))],
        )
        assert not service.is_dragging()
    finally:
        row.deleteLater()
        host.deleteLater()


def test_release_without_paths_skips_cross_tab_delivery(qapp, monkeypatch):
    host = QWidget()
    host.overlay_layer = OverlayLayer(host)
    host.show()
    store = SimpleNamespace(get_session_state_slot=lambda _slot: SimpleNamespace(
        image_list1=[], image_list2=[]
    ))
    service = DragAndDropService(store, parent=host)
    row = _make_row()
    row.setParent(host)
    row.show()
    import ui.main_window.tab_strip_drop as router

    calls: list = []
    monkeypatch.setattr(router, "deliver_gallery_drop", lambda *a, **k: calls.append("strip"))
    monkeypatch.setattr(
        router, "deliver_drop_to_active_canvas", lambda *a, **k: calls.append("canvas")
    )
    try:
        start_global = host.mapToGlobal(QPoint(50, 50))
        service.start_drag(row, _fake_event(QPointF(start_global)))
        assert service._source_data["paths"] == []
        service.finish_drag(_release(QPointF(host.mapToGlobal(QPoint(200, 300)))))
        assert calls == []
        assert not service.is_dragging()
    finally:
        row.deleteLater()
        host.deleteLater()


def test_target_handled_drop_does_not_route_cross_tab(qapp, tmp_path, monkeypatch):
    import ui.main_window.tab_strip_drop as router

    host, _strip, service, row = _host(tmp_path)
    handled: list = []
    target = SimpleNamespace(
        can_accept_drop=lambda _data: True,
        handle_drop=lambda data, pos: handled.append(list(data["paths"])),
        clear_drop_indicator=lambda: None,
    )
    calls: list = []
    monkeypatch.setattr(router, "deliver_gallery_drop", lambda *a, **k: calls.append("strip"))
    monkeypatch.setattr(
        router, "deliver_drop_to_active_canvas", lambda *a, **k: calls.append("canvas")
    )
    try:
        start_global = host.mapToGlobal(QPoint(50, 50))
        service.start_drag(row, _fake_event(QPointF(start_global)))
        service._current_target = target
        service.finish_drag(_release(QPointF(host.mapToGlobal(QPoint(100, 100)))))
        assert handled == [[Path(str(tmp_path / "b.png"))]]
        assert calls == []
    finally:
        row.deleteLater()
        host.deleteLater()


class _FakeBar:
    _ORIGIN = QPoint(1000, 40)

    def mapFromGlobal(self, gp: QPoint) -> QPoint:
        return gp - self._ORIGIN

    def rect(self) -> QRect:
        return QRect(0, 0, 300, 30)

    def tabAt(self, pos: QPoint) -> int:
        if QRect(0, 0, 150, 30).contains(pos):
            return 0
        if QRect(150, 0, 150, 30).contains(pos):
            return 1
        return -1

    def set_hover_from_global(self, gp: QPoint) -> None:
        self.hover = (gp.x(), gp.y())


def _tab_pos(tab_index: int) -> QPoint:
    return _FakeBar._ORIGIN + QPoint(75 if tab_index == 0 else 225, 15)


class _FakeStrip:
    def __init__(self):
        self.tab_bar = _FakeBar()
        self._data = {0: "sess-ic", 1: "sess-gallery"}
        self.current: int | None = None

    def tabData(self, index: int):
        return self._data.get(index)

    def setCurrentIndex(self, index: int):
        self.current = index


class _FakeStore:
    def __init__(self, sessions: dict, active_id: str | None):
        self._sessions = sessions
        self.workspace = SimpleNamespace(active_session_id=active_id)
        self.switched: list = []

    def get_workspace_session(self, session_id):
        return self._sessions.get(session_id)

    def switch_workspace_session(self, session_id):
        self.switched.append(session_id)
        return True


@pytest.fixture()
def router_env(monkeypatch):
    from tabs.registry import TabRegistry

    tabs_by_type: dict = {}
    monkeypatch.setattr(TabRegistry, "get_tab", lambda self, st: tabs_by_type.get(st))
    import ui.main_window.tab_strip_drop as router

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
    return tabs_by_type, scheduled


def test_strip_router_delivers_to_dwell_switched_active_tab(router_env):
    from ui.main_window.tab_strip_drop import deliver_gallery_drop

    tabs_by_type, scheduled = router_env
    tabs_by_type["image_gallery"] = SimpleNamespace(accepts_drop=lambda ps: True)
    store = _FakeStore(
        {
            "sess-ic": SimpleNamespace(id="sess-ic", session_type="image_compare"),
            "sess-gallery": SimpleNamespace(id="sess-gallery", session_type="image_gallery"),
        },
        active_id="sess-gallery",  # dwell already switched away from the source
    )
    strip = _FakeStrip()
    assert deliver_gallery_drop(
        SimpleNamespace(presenter=None),
        store,
        strip,
        _tab_pos(1),
        [Path("/x/a.png")],
        source_session_id="sess-ic",
    ) is True
    assert strip.current is None  # already active — no second switch
    assert scheduled == [("image_gallery", [Path("/x/a.png")])]


def test_strip_router_still_ignores_drop_back_on_source_tab(router_env):
    from ui.main_window.tab_strip_drop import deliver_gallery_drop

    tabs_by_type, scheduled = router_env
    tabs_by_type["image_compare"] = SimpleNamespace(accepts_drop=lambda ps: True)
    store = _FakeStore(
        {"sess-ic": SimpleNamespace(id="sess-ic", session_type="image_compare")},
        active_id="sess-ic",
    )
    strip = _FakeStrip()
    assert deliver_gallery_drop(
        SimpleNamespace(presenter=None),
        store,
        strip,
        _tab_pos(0),
        [Path("/x/a.png")],
        source_session_id="sess-ic",
    ) is False
    assert scheduled == []


def test_active_canvas_delivery_requires_accept_and_owning_widget(router_env, monkeypatch):
    import ui.main_window.tab_strip_drop as router
    from PySide6.QtWidgets import QApplication

    tabs_by_type, _scheduled = router_env
    scheduled: list = []
    monkeypatch.setattr(
        router,
        "schedule_pending_insert",
        lambda st, ps: scheduled.append((st, list(ps))) or True,
    )
    session = SimpleNamespace(session_type="image_gallery")
    store = SimpleNamespace(get_active_workspace_session=lambda: session)
    tab = SimpleNamespace(
        accepts_drop=lambda ps: True,
        owns_widget=lambda w: getattr(w, "owned", False),
    )
    tabs_by_type["image_gallery"] = tab
    widget = SimpleNamespace(owned=True)
    monkeypatch.setattr(QApplication, "widgetAt", staticmethod(lambda _p: widget))

    assert router.deliver_drop_to_active_canvas(store, QPoint(10, 10), [Path("/x/a.png")]) is True
    assert scheduled == [("image_gallery", [Path("/x/a.png")])]

    scheduled.clear()
    tab.accepts_drop = lambda ps: False
    assert router.deliver_drop_to_active_canvas(store, QPoint(10, 10), [Path("/x/a.png")]) is False
    assert scheduled == []

    tab.accepts_drop = lambda ps: True
    monkeypatch.setattr(QApplication, "widgetAt", staticmethod(lambda _p: SimpleNamespace(owned=False)))
    assert router.deliver_drop_to_active_canvas(store, QPoint(10, 10), [Path("/x/a.png")]) is False
    assert scheduled == []


def _external_hover_strip(monkeypatch):
    fired: list = []

    class _CaptureQTimer:
        @staticmethod
        def singleShot(_ms, fn):
            fired.append(fn)

    # Patch the module binding local imports resolve, not the shared
    # QTimer.singleShot class attribute: the toolkit UiMetrics bus used to
    # schedule its coalesced flush through the same helper and a swallowed
    # callback left every later appearance test without a flush.
    monkeypatch.setattr("PySide6.QtCore.QTimer", _CaptureQTimer)
    from ui.widgets.workspace_tab_strip import WorkspaceTabStrip

    strip = WorkspaceTabStrip.__new__(WorkspaceTabStrip)
    strip.tab_bar = _FakeBar()
    strip.tab_bar.hover = None
    strip.currentIndex = lambda: 0
    strip._dwell_index = -1
    strip._tab_dwell_switch_handler = None
    switched: list = []
    strip.set_tab_dwell_switch_handler(switched.append)
    return strip, fired, switched


def test_external_drag_hover_highlights_and_dwell_switches(monkeypatch):
    strip, fired, switched = _external_hover_strip(monkeypatch)
    idx = strip.set_drag_hover_from_global(_tab_pos(1))
    assert idx == 1
    assert strip.tab_bar.hover == (1225, 55)
    assert len(fired) == 1
    fired[0]()
    assert switched == [1]


def test_external_drag_hover_clear_resets_hover_and_dwell(monkeypatch):
    strip, fired, switched = _external_hover_strip(monkeypatch)
    strip.set_drag_hover_from_global(_tab_pos(1))
    strip.clear_drag_hover()
    assert strip.tab_bar.hover == (-1000000, -1000000)
    fired[0]()  # armed timer callback is stale after clear
    assert switched == []
    assert strip._dwell_index == -1
