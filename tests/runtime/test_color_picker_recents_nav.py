"""Keyboard model of the colour picker's recents shelf as a canonical grid.

The recents chips wrap onto visual rows derived from live geometry;
``recents_rows`` publishes them as canonical rows inside the picker's region,
so Down/Up walk rows and Left/Right stay row-local without custom key code.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from sli_ui_toolkit.managers import UiScale
from ui.widgets.color.recents import RecentColorsRow, _RecentColorChip
from ui.widgets.color.recents_nav import recents_rows

_COLORS = [f"#{i + 1:02X}{i:02X}00" for i in range(12)]


@pytest.fixture
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _factor_one():
    UiScale.get_instance().set_factor(1.0)
    yield
    UiScale.get_instance().set_factor(1.0)


def _focus(widget: QWidget) -> None:
    widget.setFocus(Qt.FocusReason.OtherFocusReason)
    QApplication.instance().processEvents()
    assert QApplication.focusWidget() is widget


def _row(width: int = 340) -> RecentColorsRow:
    row = RecentColorsRow(caption="Recent")
    row.resize(width, 400)
    row.set_colors(_COLORS)
    row.show()
    QTest.qWaitForWindowExposed(row)
    QApplication.instance().processEvents()
    return row


def _grid(row: RecentColorsRow):
    from core.nav_surfaces import NavRegion, declare_surface_region

    handle = declare_surface_region(
        row.window() or row,
        NavRegion(
            id="picker-recents",
            owner=row,
            rows=lambda: recents_rows(row),
        ),
    )
    return handle, row.live_chips()


def _press(qapp, widget: QWidget, key) -> QWidget:
    _focus(widget)
    QTest.keyClick(widget, key)
    qapp.processEvents()
    return QApplication.focusWidget()


def test_setup_wraps_chips_into_three_visual_rows(qapp):
    row = _row()
    try:
        assert [len(r) for r in row.chip_rows()] == [4, 4, 4]
    finally:
        row.close()
        row.deleteLater()


def test_down_moves_to_the_first_chip_of_the_next_visual_row(qapp):
    row = _row()
    try:
        handle, chips = _grid(row)
        assert _press(qapp, chips[0], Qt.Key.Key_Down) is chips[4]
        handle.unregister()
    finally:
        row.close()
        row.deleteLater()


def test_right_at_visual_row_end_declines_without_wrapping(qapp):
    row = _row()
    try:
        handle, chips = _grid(row)
        last_of_first_row = row.chip_rows()[0][-1]
        assert _press(qapp, last_of_first_row, Qt.Key.Key_Right) is last_of_first_row
        first_of_row = row.chip_rows()[1][0]
        assert _press(qapp, first_of_row, Qt.Key.Key_Left) is first_of_row
        handle.unregister()
    finally:
        row.close()
        row.deleteLater()


def test_up_lands_on_the_nearest_x_chip_of_the_previous_row(qapp):
    row = _row()
    try:
        handle, chips = _grid(row)
        assert _press(qapp, chips[5], Qt.Key.Key_Up) is chips[1]
        handle.unregister()
    finally:
        row.close()
        row.deleteLater()


def test_up_from_top_row_and_down_from_bottom_row_decline(qapp):
    row = _row()
    try:
        handle, chips = _grid(row)
        assert _press(qapp, chips[0], Qt.Key.Key_Up) is chips[0]
        bottom = row.chip_rows()[-1]
        assert _press(qapp, bottom[0], Qt.Key.Key_Down) is bottom[0]
        handle.unregister()
    finally:
        row.close()
        row.deleteLater()


def test_arrows_follow_the_new_wrap_after_a_resize(qapp):
    row = _row()
    try:
        handle, chips = _grid(row)
        assert [len(r) for r in row.chip_rows()] == [4, 4, 4]
        row.resize(590, 400)
        QApplication.instance().processEvents()
        assert [len(r) for r in row.chip_rows()] == [7, 5]
        assert _press(qapp, chips[4], Qt.Key.Key_Down) is chips[11]
        assert _press(qapp, chips[11], Qt.Key.Key_Up) is chips[4]
        assert _press(qapp, chips[6], Qt.Key.Key_Down) is chips[6], (
            "no chip lies in column 6 of the new second row; strict band "
            "consumes instead of jumping to a nearest-by-centre chip"
        )
        handle.unregister()
    finally:
        row.close()
        row.deleteLater()


def test_enter_and_space_on_a_focused_chip_still_activate(qapp):
    row = _row()
    try:
        picked: list[QColor] = []
        row.recentPicked.connect(picked.append)
        chip = row.live_chips()[0]
        _focus(chip)
        QTest.keyClick(chip, Qt.Key.Key_Return)
        QTest.keyClick(chip, Qt.Key.Key_Space)
        assert picked == [QColor(chip._color), QColor(chip._color)]
    finally:
        row.close()
        row.deleteLater()


def test_owns_only_live_chips(qapp):
    row = _row()
    try:
        from core.nav_surfaces import NavRegion, declare_surface_region, widget_region_id

        handle = declare_surface_region(
            row.window() or row,
            NavRegion(
                id="picker-recents",
                owner=row,
                rows=lambda: recents_rows(row),
            ),
        )
        chips = row.live_chips()
        assert widget_region_id(row) == "picker-recents"
        assert widget_region_id(row.content_host()) == "picker-recents"
        assert all(widget_region_id(chip) == "picker-recents" for chip in chips)
        stale = chips[0]
        row.set_colors(_COLORS[:3])
        QApplication.instance().processEvents()
        from PySide6.QtCore import QCoreApplication, QEvent

        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QApplication.instance().processEvents()
        assert widget_region_id(stale) is None
        assert all(
            widget_region_id(chip) == "picker-recents"
            for chip in row.live_chips()
        )
        handle.unregister()
    finally:
        row.close()
        row.deleteLater()


def test_focus_ring_gutter_is_reserved_and_scales(qapp):
    chip = _RecentColorChip("#FF8800")
    try:
        gutter = (chip.width() - chip.content_rect().width()) / 2
        assert gutter >= 2
        pixmap = QPixmap(chip.size())
        painter = QPainter(pixmap)
        try:
            assert chip._focus_ctx(painter).rect == chip.content_rect()
        finally:
            painter.end()
        pixmap = None
        UiScale.get_instance().set_factor(2.0)
        chip.apply_metrics()
        scaled_gutter = (chip.width() - chip.content_rect().width()) / 2
        assert scaled_gutter == 2 * gutter
    finally:
        UiScale.get_instance().set_factor(1.0)
        chip.deleteLater()


def test_wired_picker_rows_leave_the_block_vertically(qapp):
    from core.nav_surfaces import NavRegion, controls_for_container, declare_surface_region

    host = QWidget()
    host.setWindowFlags(Qt.WindowType.Dialog)
    host.resize(400, 420)
    root = QVBoxLayout(host)
    root.setContentsMargins(16, 14, 16, 14)
    root.setSpacing(12)

    fields = QWidget(host)
    fields_row = QHBoxLayout(fields)
    fields_row.setContentsMargins(0, 0, 0, 0)
    field_button = QPushButton("FIELD", fields)
    fields_row.addWidget(field_button)
    root.addWidget(fields)

    recents = RecentColorsRow(host)
    recents.set_colors(_COLORS)
    root.addWidget(recents)

    actions = QWidget(host)
    actions_row = QHBoxLayout(actions)
    actions_row.setContentsMargins(0, 0, 0, 0)
    action_button = QPushButton("OK", actions)
    actions_row.addWidget(action_button)
    root.addWidget(actions)

    host.show()
    handle = None
    try:
        QTest.qWaitForWindowExposed(host)
        QApplication.instance().processEvents()

        def _rows():
            rows = [controls_for_container(fields)]
            rows.extend(recents_rows(recents))
            rows.append(controls_for_container(actions))
            return rows

        handle = declare_surface_region(
            host,
            NavRegion(id="stub-picker", owner=host, rows=_rows),
        )
        QApplication.instance().processEvents()

        chips = recents.live_chips()
        assert [len(r) for r in recents.chip_rows()] == [4, 4, 4]

        assert _press(qapp, chips[3], Qt.Key.Key_Right) is chips[3]
        assert _press(qapp, chips[11], Qt.Key.Key_Down) is action_button
        after_up = _press(qapp, action_button, Qt.Key.Key_Up)
        assert after_up in chips
        assert _press(qapp, chips[0], Qt.Key.Key_Up) is field_button
    finally:
        if handle is not None:
            handle.unregister()
        host.close()
        host.deleteLater()
