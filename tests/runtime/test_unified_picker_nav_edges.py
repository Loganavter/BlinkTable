"""Top-edge Up resolution for the unified list picker's left panel.

The picker shares the main window's navigation root with many priority-ordered
regions (title bar -100, tab strip -50, toolbar 0, grid 10, ask 40, picker 60).
A generic ``up: "prev"`` resolves by priority to whatever region happens to sit
just below the picker — a grid/ask control behind the open overlay — instead of
the toolbar that owns the picker's opener anchors.  The left panel's Up edge
must target the canonical region owning the anchors when one exists, while the
right panel consumes Up and Left/Right continue to hand focus across panels.

Falsification (RED against the pre-change tree): with ``up: "prev"`` declared
on ``unified-left``, Up from the top-left cell lands on ``background-grid``
(priority 10) rather than the opener region's anchor button.

Runs offscreen only — no Xvfb (the supervisor runs the live proof).
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from core.nav_surfaces import declare_rows_surface, undeclare_all_for_root, widget_region_id
from ui.widgets.rating_item import RatingListItem
from ui.widgets.unified_list_picker import UnifiedListPicker


@pytest.fixture
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pump(qapp, rounds: int = 4) -> None:
    for _ in range(rounds):
        qapp.processEvents()


def _button(host: QWidget, name: str, x: int, y: int) -> QPushButton:
    button = QPushButton(name, host)
    button.setObjectName(name)
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    button.setGeometry(x, y, 160, 30)
    button.show()
    return button


def _rows(panel) -> list[RatingListItem]:
    return [
        widget
        for widget in panel.content_widget.findChildren(RatingListItem)
        if widget.isVisible()
    ]


def _kbd_focus(widget: QWidget, qapp) -> None:
    QTest.keyClick(widget, Qt.Key.Key_F1)
    widget.setFocus(Qt.FocusReason.OtherFocusReason)
    _pump(qapp)


@pytest.fixture
def picker_with_root_regions(qapp):
    host = QWidget()
    host.resize(900, 700)
    left_anchor = _button(host, "opener-left", 50, 60)
    right_anchor = _button(host, "opener-right", 450, 60)
    grid = _button(host, "background-grid", 50, 120)
    ask = _button(host, "background-ask", 450, 120)
    host.show()
    _pump(qapp)

    declare_rows_surface(
        host,
        [[left_anchor, right_anchor]],
        tag="host-toolbar",
        mode="explicit",
        root=host,
        priority=0,
    )
    declare_rows_surface(
        grid, lambda w=grid: [[w]], tag="main-grid", mode="explicit", root=host, priority=10
    )
    declare_rows_surface(
        ask, lambda w=ask: [[w]], tag="main-ask", mode="explicit", root=host, priority=40
    )

    picker = UnifiedListPicker.create_double_list(
        host,
        left_anchor,
        right_anchor,
        left_items=["Alpha", "Beta", "Gamma", "Delta"],
        right_items=["One", "Two", "Three"],
    )
    picker.set_list_anchors(left_anchor, right_anchor)
    picker.showAsSingle(1, left_anchor)
    _pump(qapp)
    picker.switchToDoubleMode()
    _pump(qapp, rounds=5)

    yield host, picker, (left_anchor, right_anchor), (grid, ask)

    try:
        picker.hide()
    except RuntimeError:
        pass
    undeclare_all_for_root(host)
    picker.deleteLater()
    host.close()
    host.deleteLater()
    _pump(qapp)


def test_up_from_top_left_lands_on_opener_not_background_regions(
    qapp, picker_with_root_regions
):
    _host, picker, anchors, background = picker_with_root_regions
    left_anchor, right_anchor = anchors
    grid, ask = background
    assert widget_region_id(left_anchor) == "host-toolbar"
    assert widget_region_id(right_anchor) == "host-toolbar"
    assert widget_region_id(grid) == "main-grid"
    assert widget_region_id(ask) == "main-ask"

    left_rows = _rows(picker.panel_left)
    top_left = left_rows[0]
    _kbd_focus(top_left, qapp)
    QTest.keyClick(top_left, Qt.Key.Key_Up)
    _pump(qapp)
    focused = QApplication.focusWidget()
    assert focused is not None
    assert focused not in background, (
        "Up from the top-left cell escaped to a background region behind the picker"
    )
    assert focused is left_anchor or focused is right_anchor, (
        "Up from the top-left cell must land in the opener's host region, "
        f"got {focused.objectName() or type(focused).__name__}"
    )


def test_up_from_top_right_and_steppers_stays_in_picker(qapp, picker_with_root_regions):
    _host, picker, _anchors, background = picker_with_root_regions
    left_rows = _rows(picker.panel_left)
    right_rows = _rows(picker.panel_right)

    top_right = right_rows[0]
    _kbd_focus(top_right, qapp)
    QTest.keyClick(top_right, Qt.Key.Key_Up)
    _pump(qapp)
    assert QApplication.focusWidget() is top_right, (
        "the right panel consumes Up at its top row"
    )

    for cell in (right_rows[0].btn_minus, right_rows[0].btn_plus):
        _kbd_focus(cell, qapp)
        QTest.keyClick(cell, Qt.Key.Key_Up)
        _pump(qapp)
        assert QApplication.focusWidget() is cell

    # Left-panel row steppers share the left panel's opener Up edge.
    for cell in (left_rows[0].btn_minus, left_rows[0].btn_plus):
        _kbd_focus(cell, qapp)
        QTest.keyClick(cell, Qt.Key.Key_Up)
        _pump(qapp)
        focused = QApplication.focusWidget()
        assert focused is not None and focused not in background
        assert picker.panel_left.isAncestorOf(focused) or focused.objectName().startswith(
            "opener-"
        )


def test_left_right_handoff_between_panels_intact(qapp, picker_with_root_regions):
    _host, picker, _anchors, _background = picker_with_root_regions
    left_row = _rows(picker.panel_left)[0]
    right_row = _rows(picker.panel_right)[0]

    _kbd_focus(left_row, qapp)
    QTest.keyClick(left_row, Qt.Key.Key_Right)
    assert QApplication.focusWidget() is left_row.btn_minus
    QTest.keyClick(left_row.btn_minus, Qt.Key.Key_Right)
    assert QApplication.focusWidget() is left_row.btn_plus
    QTest.keyClick(left_row.btn_plus, Qt.Key.Key_Right)
    assert _rows(picker.panel_right)[0] is right_row
    assert QApplication.focusWidget() is right_row

    QTest.keyClick(right_row, Qt.Key.Key_Left)
    assert QApplication.focusWidget() is left_row.btn_plus


def test_fallback_prev_when_no_region_owns_the_anchors(qapp):
    host = QWidget()
    host.resize(900, 700)
    left_anchor = QWidget(host)
    left_anchor.setGeometry(50, 200, 220, 34)
    right_anchor = QWidget(host)
    right_anchor.setGeometry(450, 200, 220, 34)
    host.show()
    _pump(qapp)

    toolbar = _button(host, "fallback-toolbar", 50, 60)
    grid = _button(host, "fallback-grid", 50, 120)
    declare_rows_surface(
        toolbar,
        lambda w=toolbar: [[w]],
        tag="fallback-toolbar",
        mode="explicit",
        root=host,
        priority=0,
    )
    declare_rows_surface(
        grid, lambda w=grid: [[w]], tag="fallback-grid", mode="explicit", root=host, priority=10
    )

    picker = UnifiedListPicker.create_double_list(
        host,
        left_anchor,
        right_anchor,
        left_items=["Alpha", "Beta"],
        right_items=["One", "Two"],
    )
    picker.set_list_anchors(left_anchor, right_anchor)
    picker.showAsSingle(1, left_anchor)
    _pump(qapp)
    picker.switchToDoubleMode()
    _pump(qapp, rounds=5)
    try:
        top_left = _rows(picker.panel_left)[0]
        _kbd_focus(top_left, qapp)
        QTest.keyClick(top_left, Qt.Key.Key_Up)
        _pump(qapp)
        assert QApplication.focusWidget() is grid, (
            "with no anchor-owning region, the generic prev fallback remains"
        )
    finally:
        try:
            picker.hide()
        except RuntimeError:
            pass
        undeclare_all_for_root(host)
        picker.deleteLater()
        host.close()
        host.deleteLater()
        _pump(qapp)
