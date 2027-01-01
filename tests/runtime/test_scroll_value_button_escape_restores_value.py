"""Escape on the value pill must restore the button's own digit.

Regression: while the pill holds keyboard focus (Up moved the keyboard into
it), the Escape that dismisses it used to bypass ``ScrollValueButton
._hide_flyout()`` and leave ``_is_scrolling`` True, so the button's "value"
region kept painting its suppressed/empty rows after the flyout was gone — the
digit vanished instead of reappearing.

Both exits now route through the canonical ``navigation_escape`` hooks on the
button and pill (no widget keyPressEvent), so the same repair path runs for a
focused pill and a focus-less wheel preview.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from core.nav_surfaces import (
    NavRegion,
    declare_surface_region,
    undeclare,
    with_linked_extension_entry,
)
from ui.widgets.scroll_value_button import ScrollValueButton


@pytest.fixture
def host_button(qtbot, qapp):
    host = QWidget()
    host.resize(240, 140)
    layout = QVBoxLayout(host)
    layout.setContentsMargins(24, 24, 24, 24)
    button = ScrollValueButton(icon=None, min_value=0, max_value=10, start=5)
    layout.addWidget(button)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    declare_surface_region(
        host,
        NavRegion(
            id="svb-escape-test",
            owner=host,
            rows=lambda b=button: [[with_linked_extension_entry(b)]],
        ),
    )
    try:
        yield host, button
    finally:
        undeclare(host)


def _value_rows_text(button: ScrollValueButton):
    region = button.region("value")
    if region is None:
        return None
    return [getattr(row, "text", None) for row in (getattr(region, "rows", None) or [])]


def _open_value_pill(button: ScrollValueButton) -> None:
    # Hover split so the "value" region exists (that is where the digit lives).
    button._set_hover_split(True)
    button._show_flyout()
    assert button._flyout is not None and button._flyout.isVisible()
    assert button._is_scrolling is True
    # While the flyout mirrors the value, the in-button digit is suppressed.
    assert _value_rows_text(button) == []


def _kbd_focus(button: ScrollValueButton) -> None:
    button.clearFocus()
    QTest.keyClick(button, Qt.Key.Key_F1)
    button.setFocus(Qt.FocusReason.OtherFocusReason)


def test_escape_on_value_flyout_restores_button_digit(host_button, qapp):
    _, button = host_button
    _kbd_focus(button)
    qapp.processEvents()
    pill = button._flyout
    assert pill is not None and pill.isVisible()

    # Up puts the keyboard on the pill, so Escape lands there.
    QTest.keyClick(button, Qt.Key.Key_Up)
    qapp.processEvents()
    assert pill.hasFocus()

    QTest.keyClick(pill, Qt.Key.Key_Escape)
    qapp.processEvents()

    assert not pill.isVisible()
    assert _value_rows_text(button) == ["5"], (
        "the button's own digit must return after Esc dismisses the pill"
    )
    assert button._is_scrolling is False
    assert QApplication.focusWidget() is button


def test_escape_on_button_still_restores_digit(host_button, qapp):
    """Working sibling: when Escape reaches the button itself (the wheel/click
    preview never steals focus), the same canonical local Escape resets the
    digit."""
    _, button = host_button
    _kbd_focus(button)
    qapp.processEvents()
    pill = button._flyout
    assert pill is not None and pill.isVisible()
    assert button.hasFocus()

    QTest.keyClick(button, Qt.Key.Key_Escape)
    qapp.processEvents()

    assert not pill.isVisible()
    assert _value_rows_text(button) == ["5"]
    assert button._is_scrolling is False
