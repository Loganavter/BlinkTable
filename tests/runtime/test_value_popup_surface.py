"""Value popup surface: ``_PopupBubble`` paints the flyout tokens itself —
the retired ``#ValuePopupContainer`` QSS rule (base.qss) replaced by code."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QWidget

from core.theme import DARK_THEME_PALETTE, LIGHT_THEME_PALETTE
from shared_toolkit.ui.overlay_layer import OverlayLayer, _PopupBubble
from sli_ui_toolkit.theme import ThemeManager


@pytest.fixture
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def theme_manager(qapp):
    tm = ThemeManager.get_instance()
    tm.register_palettes(LIGHT_THEME_PALETTE, DARK_THEME_PALETTE)
    # Apply synchronously: the default set_theme defers via a ripple-timer
    # when a button ripple is active anywhere, leaving get_color on the old
    # theme while the popup already cached its surface color (flaky).
    tm.set_theme("dark", qapp, await_ripples=False)
    qapp.processEvents()
    yield tm


def _make_popup(theme_manager, host):
    popup = _PopupBubble(host)
    popup.set_content(text="42")
    popup.move(50, 50)
    popup.show()
    return popup


def _rgb(color) -> tuple[int, int, int]:
    return (color.red(), color.green(), color.blue())


def test_popup_center_is_flyout_background(qapp, theme_manager):
    host = QWidget()
    host.resize(400, 300)
    host.show()
    popup = _make_popup(theme_manager, host)
    # Let the child popup show and paint before grabbing: an immediate
    # grab offscreen can catch the first (empty) frame.
    qapp.processEvents()
    qapp.processEvents()

    img = popup.grab().toImage()
    center = img.pixelColor(img.width() // 2, img.height() // 2)
    expected = QColor(theme_manager.get_color("flyout.background"))
    assert _rgb(center) == _rgb(expected)
    assert center.alpha() == 255


def test_popup_container_has_no_styled_background(qapp, theme_manager):
    host = QWidget()
    host.resize(400, 300)
    host.show()
    popup = _make_popup(theme_manager, host)

    assert not popup.container.testAttribute(Qt.WidgetAttribute.WA_StyledBackground)


def test_popup_retints_on_theme_change(qapp, theme_manager):
    host = QWidget()
    host.resize(400, 300)
    host.show()
    popup = _make_popup(theme_manager, host)

    theme_manager.set_theme("light", qapp, await_ripples=False)
    qapp.processEvents()
    qapp.processEvents()
    img = popup.grab().toImage()
    center = img.pixelColor(img.width() // 2, img.height() // 2)
    expected = QColor(theme_manager.get_color("flyout.background"))
    assert _rgb(center) == _rgb(expected)


def test_popup_is_in_window_child_not_native_tooltip(qapp, theme_manager):
    host = QWidget()
    host.resize(400, 300)
    host.show()
    qapp.processEvents()
    popup = _make_popup(theme_manager, host)

    assert popup.parentWidget() is not None
    assert popup.parentWidget() is host
    assert popup.isWindow() is False
    assert not (popup.windowFlags() & Qt.WindowType.ToolTip)
    assert not (popup.windowFlags() & Qt.WindowType.FramelessWindowHint)
    assert popup.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert popup.focusPolicy() == Qt.FocusPolicy.NoFocus


def test_overlay_show_popup_adds_no_top_level_widget(qapp, theme_manager):
    host = QWidget()
    host.resize(400, 300)
    host.setGeometry(20, 30, 400, 300)
    host.show()
    qapp.processEvents()
    layer = OverlayLayer(host)
    host.overlay_layer = layer
    anchor = QWidget(host)
    anchor.setGeometry(40, 60, 80, 24)
    anchor.show()
    qapp.processEvents()
    before = list(QApplication.topLevelWidgets())
    try:
        layer.show_popup(
            "probe", anchor, text="7", size=QSize(40, 30), timeout_ms=0
        )
        qapp.processEvents()
        popup = layer._value_popups["probe"]
        assert popup.isVisible()
        assert popup.parentWidget() is host.window()
        assert popup.isWindow() is False
        assert not (popup.windowFlags() & Qt.WindowType.ToolTip)
        assert all(w in before for w in QApplication.topLevelWidgets()), (
            "show_popup must not create a new top-level window"
        )
    finally:
        layer.hide_all_popups()
