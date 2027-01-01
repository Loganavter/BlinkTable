"""Real Image Compare click-origin navigation from the blank canvas."""

from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget

from core.nav_surfaces import (
    widget_owner_node,
    widget_region_id,
)
from tabs.host_helpers import declare_container_navigation
from sli_ui_toolkit.managers import NavigationManager
from tabs.image_compare.ui.layout import ImageCompareLayoutBuilder
from tabs.image_compare.ui.primitives import ImageComparePrimitivesFactory
from tabs.image_compare.widget import ImageCompareWidget


def _build_page(qtbot, qapp):

    page = QWidget()
    page.resize(1000, 700)
    qtbot.addWidget(page)
    ui = SimpleNamespace(_current_language=lambda: "en")
    ImageComparePrimitivesFactory(ui, ui).build(page)
    ImageCompareLayoutBuilder(ui, ui).build_into(page)
    # Empty-state production page hides the caption edit row (finalize_host_page).
    ui.edit_layout_widget.setVisible(False)
    page.show()
    qtbot.waitExposed(page)
    QApplication.setActiveWindow(page)
    qapp.processEvents()
    rows = [
        getattr(ui, name)
        for name in (
            "selection_widget",
            "checkbox_widget",
            "footer_info_widget",
            "edit_layout_widget",
            "save_buttons_widget",
        )
    ]
    handle = declare_container_navigation(page, rows, tag="image-compare")
    qapp.processEvents()
    return page, ui, handle


def _click_canvas(canvas, qapp, local: QPoint):
    mgr = NavigationManager.get_instance()
    QTest.mouseClick(
        canvas,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        local,
    )
    qapp.processEvents()
    origin = mgr.click_origin()
    assert origin is not None and origin[1] is canvas
    assert mgr._realign.realign_pending is True
    return origin


def _arrow(key, qapp):
    focused = QApplication.focusWidget()
    QTest.keyClick(focused, key)
    qapp.processEvents()
    return QApplication.focusWidget()


def _toolbar_controls(qapp):
    mgr = NavigationManager.get_instance()
    node = mgr.layers[-1]
    return [
        hit.control.widget
        for hit in mgr.visible_control_hits(node)
        if hit.row_idx < 3
    ]


def test_canvas_top_click_then_down_focuses_save_result(qtbot, qapp):
    page, ui, handle = _build_page(qtbot, qapp)
    try:
        _click_canvas(ui.image_label, qapp, QPoint(500, 30))
        focused = _arrow(Qt.Key.Key_Down, qapp)
        assert focused is ui.btn_save
        assert widget_region_id(focused) == "image-compare"
        assert widget_owner_node(focused) is not None
        assert not isinstance(focused, QScrollArea)
    finally:
        handle.unregister()
        qapp.processEvents()


def test_canvas_top_click_then_up_reaches_toolbar(qtbot, qapp):
    page, ui, handle = _build_page(qtbot, qapp)
    try:
        _click_canvas(ui.image_label, qapp, QPoint(500, 30))
        focused = _arrow(Qt.Key.Key_Up, qapp)
        assert focused in _toolbar_controls(qapp)
        assert focused.mapToGlobal(focused.rect().center()).y() < ui.image_label.mapToGlobal(QPoint(0, 0)).y()
        assert widget_region_id(focused) == "image-compare"
        assert not isinstance(focused, QScrollArea)
    finally:
        handle.unregister()
        qapp.processEvents()


def test_lower_canvas_click_then_down_focuses_save_result(qtbot, qapp):
    page, ui, handle = _build_page(qtbot, qapp)
    try:
        _click_canvas(ui.image_label, qapp, QPoint(500, 400))
        focused = _arrow(Qt.Key.Key_Down, qapp)
        assert focused is ui.btn_save
        assert widget_region_id(focused) == "image-compare"
        assert not isinstance(focused, QScrollArea)
    finally:
        handle.unregister()
        qapp.processEvents()


def test_canvas_click_left_right_stay_off_band(qtbot, qapp):
    """Strict directional band: no toolbar control shares the canvas click y-band."""
    page, ui, handle = _build_page(qtbot, qapp)
    try:
        for key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            _click_canvas(ui.image_label, qapp, QPoint(500, 30))
            before = QApplication.focusWidget()
            focused = _arrow(key, qapp)
            assert focused is before, (
                "Left/Right from a blank canvas click must not jump off-band "
                f"(got {focused!r})"
            )
            assert focused not in _toolbar_controls(qapp)
    finally:
        handle.unregister()
        qapp.processEvents()


def _focus_events(qapp, action):
    events = []

    def _on_focus(_old, new):
        if new is not None:
            events.append(new)

    qapp.focusChanged.connect(_on_focus)
    try:
        action()
        qapp.processEvents()
    finally:
        qapp.focusChanged.disconnect(_on_focus)
    return events


def test_canvas_click_arrow_is_one_focus_transition(qtbot, qapp):
    page, ui, handle = _build_page(qtbot, qapp)
    try:
        assert ui.edit_layout_widget.isHidden()
        for local in (QPoint(500, 30), QPoint(500, 400)):
            _click_canvas(ui.image_label, qapp, local)
            events = _focus_events(
                qapp,
                lambda: QTest.keyClick(
                    QApplication.focusWidget() or page, Qt.Key.Key_Down
                ),
            )
            assert QApplication.focusWidget() is ui.btn_save
            assert events == [ui.btn_save], (local, events)

        _click_canvas(ui.image_label, qapp, QPoint(500, 30))
        events = _focus_events(
            qapp,
            lambda: QTest.keyClick(
                QApplication.focusWidget() or page, Qt.Key.Key_Up
            ),
        )
        focused = QApplication.focusWidget()
        assert focused in _toolbar_controls(qapp)
        assert focused is not ui.edit_layout_widget
        assert events == [focused], events
    finally:
        handle.unregister()
        qapp.processEvents()


def test_canvas_chord_forwarding_is_unchanged(qtbot, qapp):
    from PySide6.QtGui import QKeyEvent

    shell = ImageCompareWidget(None, None)
    qtbot.addWidget(shell)
    seen: list[int] = []

    class _StubCanvas(QWidget):
        def keyPressEvent(self, event):
            seen.append(int(event.key()))
            event.accept()

    canvas = _StubCanvas(shell)
    shell.image_label = canvas
    event = QKeyEvent(QEvent.Type.KeyPress, int(Qt.Key.Key_Plus), Qt.KeyboardModifier.NoModifier)
    assert shell._forward_key_to_canvas(event, "keyPressEvent") is True
    assert seen == [int(Qt.Key.Key_Plus)]


def _build_max_page(qtbot, qapp):
    """Maximized-size page under a canonical title-bar region with Minimize."""
    from PySide6.QtWidgets import QPushButton

    from core.nav_surfaces import NavRegion, declare_surface_region

    host = QWidget()
    host.resize(2000, 1440)
    qtbot.addWidget(host)
    bar = QWidget(host)
    bar.setGeometry(0, 0, 2000, 40)
    minimize = QPushButton("Minimize", bar)
    minimize.setObjectName("titlebar_minimize")
    minimize.setGeometry(1950, 2, 40, 36)
    minimize.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    bar.show()
    minimize.show()
    page = QWidget(host)
    page.setGeometry(0, 40, 2000, 1400)
    ui = SimpleNamespace(_current_language=lambda: "en")
    ImageComparePrimitivesFactory(ui, ui).build(page)
    ImageCompareLayoutBuilder(ui, ui).build_into(page)
    ui.edit_layout_widget.setVisible(False)
    host.show()
    page.show()
    qtbot.waitExposed(host)
    QApplication.setActiveWindow(host)
    qapp.processEvents()
    rows = [
        getattr(ui, name)
        for name in (
            "selection_widget",
            "checkbox_widget",
            "footer_info_widget",
            "edit_layout_widget",
            "save_buttons_widget",
        )
    ]
    toolbar = declare_container_navigation(page, rows, tag="image-compare")
    title = declare_surface_region(
        host,
        NavRegion(id="title-bar", owner=bar, rows=lambda: [[minimize]]),
    )
    qapp.processEvents()
    return host, page, ui, minimize, (toolbar, title)


def test_maximized_canvas_click_strict_band_repro(qtbot, qapp):
    """User repro: maximized empty-canvas click never picks off-band chrome."""
    host, page, ui, minimize, handles = _build_max_page(qtbot, qapp)
    toolbar, title = handles
    try:
        canvas = ui.image_label
        for local in (QPoint(1000, 700), QPoint(1800, 700)):
            click = canvas.mapTo(host, local)
            _click_canvas(canvas, qapp, local)
            down = _arrow(Qt.Key.Key_Down, qapp)
            assert down is ui.btn_save
            assert widget_region_id(down) == "image-compare"

            _click_canvas(canvas, qapp, local)
            up = _arrow(Qt.Key.Key_Up, qapp)
            assert up is not minimize, "Up must never reach the title bar Minimize"
            assert widget_region_id(up) == "image-compare"
            top_left = up.mapTo(host, QPoint(0, 0))
            assert top_left.x() <= click.x() < top_left.x() + up.width(), (
                "Up must land on an aligned toolbar control, not an off-band one"
            )

            for key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                _click_canvas(canvas, qapp, local)
                before = QApplication.focusWidget()
                focused = _arrow(key, qapp)
                assert focused is before, "Left/Right on an empty band must not move"
                assert focused is not minimize
    finally:
        title.unregister()
        toolbar.unregister()
        host.close()
        qapp.processEvents()
