"""Canonical NavigationManager layer/region/control tests.

The toolkit's single canonical model is the layer stack: ``declare_surface``
(base surfaces), ``push_layer``/``pop_layer`` (transient layers),
``NavigationRegion`` and ``NavigationControl``.  Legacy
``register``/``NavigationSection`` APIs were removed upstream; these tests
exercise the same navigation invariants through the live canonical stack.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from sli_ui_toolkit.managers import (
    ControlCapability,
    NavigationControl,
    NavigationManager,
    NavigationRegion,
    declare_control_capabilities,
)


_ARROWS = {Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_Left, Qt.Key.Key_Right}


class _Cell(QWidget):
    def __init__(
        self,
        name: str,
        parent: QWidget | None = None,
        *,
        policy: Qt.FocusPolicy = Qt.FocusPolicy.StrongFocus,
    ) -> None:
        super().__init__(parent)
        self.name = name
        self.key_presses: list[int] = []
        self.setFocusPolicy(policy)
        self._keyboard_focus = False
        self._last_focus_reason = None

    def keyPressEvent(self, event) -> None:  # noqa: N802
        self.key_presses.append(int(event.key()))
        event.ignore()


class _IdleCell(_Cell):
    pass


declare_control_capabilities(
    _IdleCell,
    capabilities={ControlCapability.DECLARED_KEYS},
    idle_keys={Qt.Key.Key_Left},
)


class _ValueCell(_Cell):
    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(name, parent)
        self.events: list[object] = []

    def beginEdit(self) -> None:  # noqa: N802
        self.events.append("begin")

    def adjust(self, direction: str) -> None:
        self.events.append(("adjust", direction))


class _CaretCell(_Cell):
    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(name, parent)
        self.caret_keys: list[int] = []

    def caret_command(self, key: int) -> bool:
        self.caret_keys.append(int(key))
        return True


@pytest.fixture(autouse=True)
def _isolate_manager(qapp):
    mgr = NavigationManager.get_instance()
    yield mgr
    while mgr.pop_layer():
        pass
    mgr._navigation_layers.clear()
    mgr.cancel_click_realign()
    mgr._uninstall_event_filter()
    NavigationManager._instance = None
    qapp.processEvents()


def _shown(qtbot, qapp, size=(480, 320)) -> QWidget:
    host = QWidget()
    host.resize(*size)
    qtbot.addWidget(host)
    host.show()
    try:
        qtbot.waitExposed(host)
    except Exception:
        pass
    QApplication.setActiveWindow(host)
    qapp.processEvents()
    return host


def _cell(host: QWidget, name: str, x: int, y: int, w: int = 80, h: int = 28, **kw) -> _Cell:
    widget = _Cell(name, host, **kw)
    widget.setGeometry(x, y, w, h)
    widget.show()
    return widget


def _declare(host: QWidget, *regions: NavigationRegion) -> NavigationManager:
    mgr = NavigationManager.get_instance()
    mgr.declare_surface(host, regions, kind="base")
    return mgr


def _click(widget: QWidget, qapp, local: QPoint | None = None) -> None:
    QTest.mouseClick(
        widget,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        local if local is not None else widget.rect().center(),
    )
    qapp.processEvents()


def _key_event(key: Qt.Key) -> QKeyEvent:
    return QKeyEvent(QEvent.Type.KeyPress, int(key), Qt.KeyboardModifier.NoModifier)


def _key(widget: QWidget, key: Qt.Key, qapp) -> None:
    QTest.keyClick(widget, key)
    qapp.processEvents()


def _kbd_focus(widget: QWidget, qapp) -> None:
    widget.clearFocus()
    QTest.keyClick(widget, Qt.Key.Key_F1)
    widget.setFocus(Qt.FocusReason.OtherFocusReason)
    qapp.processEvents()


class TestNavigationManager:
    def test_singleton(self):
        a = NavigationManager.get_instance()
        b = NavigationManager.get_instance()
        assert a is b

    def test_event_filter_ignores_non_keypress(self, _isolate_manager):
        assert _isolate_manager.eventFilter(None, QEvent(QEvent.Type.MouseButtonPress)) is False

    def test_event_filter_ignores_non_arrow_keys(self, qtbot, qapp):
        host = _shown(qtbot, qapp)
        a = _cell(host, "a", 10, 10)
        mgr = _declare(host, NavigationRegion(layout="rows", rows=[[NavigationControl(a)]]))
        _kbd_focus(a, qapp)
        assert mgr.eventFilter(a, _key_event(Qt.Key.Key_A)) is False
        assert QApplication.focusWidget() is a

    def test_event_filter_returns_false_when_no_focus(self, qapp, _isolate_manager):
        host = QWidget()
        _isolate_manager.declare_surface(
            host,
            [NavigationRegion(layout="rows", rows=[[NavigationControl(QPushButton("x", host))]])],
            kind="base",
        )
        assert QApplication.focusWidget() is None
        assert _isolate_manager.eventFilter(None, _key_event(Qt.Key.Key_Down)) is False

    def test_canonical_dispatch_moves_focus_with_ring(self, qtbot, qapp):
        host = _shown(qtbot, qapp)
        a = _cell(host, "a", 10, 10)
        b = _cell(host, "b", 120, 10)
        _declare(host, NavigationRegion(layout="rows", rows=[[NavigationControl(a), NavigationControl(b)]]))
        _kbd_focus(a, qapp)
        _key(a, Qt.Key.Key_Right, qapp)
        assert QApplication.focusWidget() is b
        assert b._keyboard_focus is True


class TestCrossSectionRouting:
    def test_down_at_last_item_yields_to_next_region(self, qtbot, qapp):
        host = _shown(qtbot, qapp)
        top = _cell(host, "top", 10, 10)
        bottom = _cell(host, "bottom", 10, 120)
        _declare(
            host,
            NavigationRegion(
                layout="rows",
                id="top",
                rows=[[NavigationControl(top)]],
                edges={"down": "bottom"},
            ),
            NavigationRegion(
                layout="rows",
                id="bottom",
                rows=[[NavigationControl(bottom)]],
                edges={"up": "top"},
            ),
        )
        _kbd_focus(top, qapp)
        _key(top, Qt.Key.Key_Down, qapp)
        assert QApplication.focusWidget() is bottom

    def test_up_at_first_item_yields_to_prev_region(self, qtbot, qapp):
        host = _shown(qtbot, qapp)
        top = _cell(host, "top", 10, 10)
        bottom = _cell(host, "bottom", 10, 120)
        _declare(
            host,
            NavigationRegion(
                layout="rows",
                id="top",
                rows=[[NavigationControl(top)]],
                edges={"down": "bottom"},
            ),
            NavigationRegion(
                layout="rows",
                id="bottom",
                rows=[[NavigationControl(bottom)]],
                edges={"up": "top"},
            ),
        )
        _kbd_focus(bottom, qapp)
        _key(bottom, Qt.Key.Key_Up, qapp)
        assert QApplication.focusWidget() is top

    def test_left_right_consumed_at_edge_without_neighbor(self, qtbot, qapp):
        host = _shown(qtbot, qapp)
        a = _cell(host, "a", 10, 10)
        _declare(host, NavigationRegion(layout="rows", rows=[[NavigationControl(a)]]))
        _kbd_focus(a, qapp)
        a.key_presses.clear()
        _key(a, Qt.Key.Key_Left, qapp)
        assert QApplication.focusWidget() is a
        assert a.key_presses == []


class TestClickToArrowRealign:
    def test_click_on_focusable_widget_realigns_directly(self, qtbot, qapp):
        host = _shown(qtbot, qapp)
        stale = _cell(host, "stale", 10, 10)
        clicked = _cell(host, "clicked", 140, 10)
        mgr = _declare(
            host,
            NavigationRegion(
                layout="rows", rows=[[NavigationControl(stale), NavigationControl(clicked)]]
            ),
        )
        _kbd_focus(stale, qapp)
        assert QApplication.focusWidget() is stale
        _click(clicked, qapp)
        assert mgr._realign.realign_pending is True
        assert mgr.click_origin() is not None
        _key(stale, Qt.Key.Key_Right, qapp)
        assert QApplication.focusWidget() is clicked
        assert mgr._realign.realign_pending is False

    def test_click_on_non_focusable_area_off_band_consumes_without_moving(
        self, qtbot, qapp
    ):
        host = _shown(qtbot, qapp)
        a = _cell(host, "a", 10, 10)
        b = _cell(host, "b", 140, 10)
        label = QLabel("padding", host)
        label.setGeometry(120, 60, 120, 30)
        label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        label.show()
        mgr = _declare(
            host,
            NavigationRegion(layout="rows", rows=[[NavigationControl(a), NavigationControl(b)]]),
        )
        _kbd_focus(a, qapp)
        _click(label, qapp, QPoint(10, 15))
        assert mgr._realign.realign_pending is True
        assert mgr.click_origin()[1] is label
        _key(a, Qt.Key.Key_Right, qapp)
        assert QApplication.focusWidget() is a
        assert mgr._realign.realign_pending is False, (
            "an off-band click point must consume with no focus move and no "
            "stale realign"
        )

    def test_click_outside_controls_off_band_consumes_without_moving(
        self, qtbot, qapp
    ):
        host = _shown(qtbot, qapp, (640, 320))
        a = _cell(host, "a", 10, 10)
        b = _cell(host, "b", 100, 10)
        outside = QLabel("undeclared", host)
        outside.setGeometry(10, 200, 100, 30)
        outside.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        outside.show()
        qapp.processEvents()
        mgr = _declare(
            host,
            NavigationRegion(layout="rows", rows=[[NavigationControl(a), NavigationControl(b)]]),
        )
        _kbd_focus(a, qapp)
        _click(outside, qapp)
        assert mgr.click_origin()[1] is outside
        assert mgr.click_origin()[2] == mgr.layers[0].layer_id
        _key(a, Qt.Key.Key_Right, qapp)
        assert QApplication.focusWidget() is a
        assert mgr._realign.realign_pending is False

    def test_keyboard_focus_change_clears_realign_pending(self, qtbot, qapp):
        host = _shown(qtbot, qapp)
        a = _cell(host, "a", 10, 10)
        b = _cell(host, "b", 140, 10)
        mgr = _declare(
            host,
            NavigationRegion(layout="rows", rows=[[NavigationControl(a), NavigationControl(b)]]),
        )
        _click(a, qapp)
        assert mgr._realign.realign_pending is True

        b.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        assert mgr._realign.realign_pending is False

    def test_first_press_after_click_also_steps(self, qtbot, qapp):
        host = _shown(qtbot, qapp)
        a = _cell(host, "a", 10, 10)
        b = _cell(host, "b", 120, 10)
        c = _cell(host, "c", 230, 10)
        _declare(
            host,
            NavigationRegion(
                layout="rows",
                rows=[[NavigationControl(a), NavigationControl(b), NavigationControl(c)]],
            ),
        )
        _click(a, qapp)
        _key(a, Qt.Key.Key_Right, qapp)
        assert QApplication.focusWidget() is b
        _key(b, Qt.Key.Key_Right, qapp)
        assert QApplication.focusWidget() is c

    def test_reclicking_the_already_focused_widget_restores_the_ring(self, qtbot, qapp):
        host = _shown(qtbot, qapp)
        a = _cell(host, "a", 10, 10)
        b = _cell(host, "b", 120, 10)
        _declare(
            host,
            NavigationRegion(layout="rows", rows=[[NavigationControl(a), NavigationControl(b)]]),
        )
        _kbd_focus(a, qapp)
        _key(a, Qt.Key.Key_Right, qapp)
        assert QApplication.focusWidget() is b
        _click(b, qapp)
        _key(b, Qt.Key.Key_Right, qapp)
        assert b._keyboard_focus is True

    def test_wide_control_right_edge_click_off_band_consumes_without_moving(
        self, qtbot, qapp
    ):
        host = _shown(qtbot, qapp, (560, 360))
        wide = _cell(host, "wide", 10, 90, 500, 30)
        near_click = _cell(host, "near", 340, 10, 100, 28)
        far_left = _cell(host, "far", 10, 290, 100, 28)
        mgr = _declare(
            host,
            NavigationRegion(
                layout="rows",
                id="main",
                rows=[[NavigationControl(wide)]],
                edges={"left": "left"},
            ),
            NavigationRegion(
                layout="rows",
                id="left",
                rows=[[NavigationControl(near_click)], [NavigationControl(far_left)]],
                edges={"right": "main"},
            ),
        )
        _click(wide, qapp, QPoint(wide.width() - 3, wide.height() // 2))
        assert mgr.click_origin()[1] is wide
        _key(wide, Qt.Key.Key_Left, qapp)
        assert QApplication.focusWidget() is wide, (
            "Left from a right-edge click must consume when no left candidate "
            "shares the click point's y band"
        )

    def test_click_off_band_does_not_pick_nearest_by_center(self, qtbot, qapp):
        host = _shown(qtbot, qapp)
        a = _cell(host, "a", 10, 10)
        b = _cell(host, "b", 140, 10)
        label = QLabel("gap", host)
        label.setGeometry(10, 70, 200, 24)
        label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        label.show()
        mgr = _declare(
            host,
            NavigationRegion(layout="rows", rows=[[NavigationControl(a), NavigationControl(b)]]),
        )
        _kbd_focus(a, qapp)
        _click(label, qapp, QPoint(150, 12))
        assert mgr.click_origin()[1] is label
        _key(label, Qt.Key.Key_Right, qapp)
        assert QApplication.focusWidget() is a, (
            "a click below the row must not jump to the nearest-by-centre control"
        )
        assert mgr._realign.realign_pending is False

    def test_cancel_click_realign_drops_pending_state(self, qtbot, qapp):
        host = _shown(qtbot, qapp)
        a = _cell(host, "a", 10, 10)
        b = _cell(host, "b", 140, 10)
        mgr = _declare(
            host,
            NavigationRegion(layout="rows", rows=[[NavigationControl(a), NavigationControl(b)]]),
        )
        _click(b, qapp)
        assert mgr._realign.realign_pending is True
        mgr.cancel_click_realign()
        assert mgr._realign.realign_pending is False
        assert mgr.click_origin() is None

    def test_visible_control_hits_and_idles(self, qtbot, qapp):
        host = _shown(qtbot, qapp)
        idle_events: list[int] = []
        idle = _IdleCell("idle", host)
        idle.setGeometry(10, 10, 80, 28)
        idle.show()
        value = _ValueCell("value", host)
        value.setGeometry(120, 10, 80, 28)
        value.show()
        caret = _CaretCell("caret", host)
        caret.setGeometry(230, 10, 80, 28)
        caret.show()
        click_only = _Cell("click", host, policy=Qt.FocusPolicy.ClickFocus)
        click_only.setGeometry(10, 90, 80, 28)
        click_only.show()
        mgr = _declare(
            host,
            NavigationRegion(
                layout="rows",
                rows=[
                    [
                        NavigationControl(
                            idle,
                            capabilities={ControlCapability.DECLARED_KEYS},
                            idle_keys={Qt.Key.Key_Left},
                            on_idle_key=lambda key: idle_events.append(int(key)),
                        ),
                        NavigationControl(value, capabilities={ControlCapability.VALUE_EDIT}),
                        NavigationControl(caret, capabilities={ControlCapability.TEXT_CARET}),
                    ],
                    [NavigationControl(click_only)],
                ],
            ),
        )
        node = mgr.layers[0]
        assert [hit.control.widget for hit in mgr.visible_control_hits(node)] == [
            idle,
            value,
            caret,
        ]
        _click(idle, qapp)
        _key(idle, Qt.Key.Key_Left, qapp)
        assert idle_events == [int(Qt.Key.Key_Left)]
        assert QApplication.focusWidget() is idle
        _click(value, qapp)
        _key(value, Qt.Key.Key_Return, qapp)
        assert "begin" in value.events
        _click(caret, qapp)
        _key(caret, Qt.Key.Key_Left, qapp)
        assert caret.caret_keys == [int(Qt.Key.Key_Left)]


class TestArrowKeySoleOwnership:
    """Arrow key consumption on QApplication is owned by NavigationManager."""

    def test_navigation_manager_is_singleton(self):
        a = NavigationManager.get_instance()
        b = NavigationManager.get_instance()
        assert a is b

    def test_no_other_event_filter_consumes_arrows(self, qapp):
        manager = NavigationManager.get_instance()
        for widget in qapp.topLevelWidgets():
            for key in _ARROWS:
                assert manager.eventFilter(widget, _key_event(key)) is False
