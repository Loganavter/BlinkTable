"""Parking RHI focus must preserve the pending click-to-keyboard realign."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QRhiWidget, QVBoxLayout, QWidget

from sli_ui_toolkit.managers import (
    NavigationControl,
    NavigationManager,
    NavigationRegion,
)
from sli_ui_toolkit.widgets import Button

from ui.canvas_infra.rhi.rhi_focus import park_keyboard_focus_off_qrhi


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _build_surface():
    shell = QWidget()
    shell.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    shell.resize(400, 400)
    outer = QVBoxLayout(shell)
    outer.setContentsMargins(0, 0, 0, 0)
    container = QWidget(shell)
    container.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    inner = QVBoxLayout(container)
    inner.setContentsMargins(0, 0, 0, 0)
    inner.setSpacing(0)
    canvas = QRhiWidget(container)
    canvas.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    inner.addWidget(canvas, 1)
    below = QWidget(container)
    below.setFixedHeight(40)
    below.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    btn = Button(text="Save Result", parent=below)
    btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    row = QVBoxLayout(below)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(btn)
    inner.addWidget(below)
    outer.addWidget(container)

    mgr = NavigationManager.get_instance()
    mgr.declare_surface(
        shell,
        [NavigationRegion(rows=[[NavigationControl(btn)]], id="save-result")],
    )
    shell.show()
    shell.activateWindow()
    QApplication.processEvents()
    return shell, canvas, btn, mgr


def test_park_preserves_click_origin_and_first_down_realigns(qapp):
    shell, canvas, btn, mgr = _build_surface()
    try:
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, canvas.rect().center())
        QApplication.processEvents()
        assert mgr.click_origin() is not None
        assert mgr._realign.realign_pending is True

        canvas.setFocus(Qt.FocusReason.OtherFocusReason)
        QApplication.processEvents()
        assert isinstance(QApplication.focusWidget(), QRhiWidget)

        assert park_keyboard_focus_off_qrhi(canvas) is True
        QApplication.processEvents()
        assert QApplication.focusWidget() is shell
        assert mgr.click_origin() is not None
        assert mgr._realign.realign_pending is True

        QTest.keyClick(shell, Qt.Key.Key_Down)
        QApplication.processEvents()
        assert QApplication.focusWidget() is btn
        assert getattr(btn, "_keyboard_focus", False) is True
    finally:
        shell.close()
        shell.deleteLater()
