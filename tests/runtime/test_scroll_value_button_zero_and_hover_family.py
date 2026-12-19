"""Two owner-reported ScrollValueButton defects (2026-10-23):

1. At value 0 — the control's own "hidden" state (``zero_icon``) — the always-
   visible colour underline was still painted (the 1 px minimum of the ramp).
   Nothing on canvas corresponds to that line, so it must not be drawn.
2. On hover the digit's capsule resolved the IDLE background family while the
   button body was hovered: the value region is created *while* the pointer is
   already inside (the HoverCoordinator's app filter sees Enter before the
   widget's own ``enterEvent`` builds the split), and a region added to an
   already-hovered group used to start idle. The toolkit now restores the
   group's state on rebuild; the capsule then matches the body exactly.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF
from PySide6.QtGui import QColor, QEnterEvent
from PySide6.QtWidgets import QApplication

from core.theme import DARK_THEME_PALETTE, LIGHT_THEME_PALETTE
from sli_ui_toolkit.managers import ThemeManager
from ui.widgets.scroll_value_button import ScrollValueButton

LINE = QColor(229, 57, 53)


def _themed(qapp):
    # Palette only, no QSS: the pixel assertions describe the toolkit painter
    # output (the capsule is a painter mask), not whatever a stylesheet adds.
    tm = ThemeManager.get_instance()
    tm.register_palettes(LIGHT_THEME_PALETTE, DARK_THEME_PALETTE)
    tm.set_theme("light")
    return tm


def _button(qtbot, *, value: int, show_underline: bool = True) -> ScrollValueButton:
    button = ScrollValueButton(
        icon=None,
        show_underline=show_underline,
        min_value=0,
        max_value=10,
        zero_icon="divider_hidden",
    )
    button.setUnderlineColor(LINE)
    button.set_value(value, emit=False)
    button.resize(36, 36)
    # Park the widget away from the offscreen platform's default cursor
    # position near (0, 0): otherwise showing it delivers an asynchronous
    # Enter, the hover split's capsule masks the centre of the underline
    # (intended, so the digit stays readable), and these idle underline
    # assertions race the hover transition.
    button.move(200, 200)
    qtbot.addWidget(button)
    button.show()
    qtbot.waitExposed(button)
    button._mouse_hovered = False
    button._set_hover_split(False)
    QApplication.processEvents()
    return button


def _line_rows(button: ScrollValueButton) -> list[int]:
    """Rows at the bottom that carry the red indicator (>= 1/3 of the width)."""
    img = button.grab().toImage()
    width, height = img.width(), img.height()
    rows = []
    for y in range(max(0, height - 8), height):
        hits = sum(
            1
            for x in range(width)
            if (lambda c: c.red() > 150 and c.green() < 120)(img.pixelColor(x, y))
        )
        if hits > width // 3:
            rows.append(y)
    return rows


def _enter_through_app(button: ScrollValueButton) -> None:
    """Dispatch a real Enter so the HoverCoordinator filter runs first."""
    pos = QPoint(button.rect().center())
    local = QPointF(pos)
    QApplication.sendEvent(
        button, QEnterEvent(local, local, button.mapToGlobal(pos))
    )
    QApplication.processEvents()


def test_zero_state_paints_no_underline(qtbot, qapp):
    _themed(qapp)
    button = _button(qtbot, value=0)

    assert button._underline_visible is True  # the host asked for it
    assert button._show_underline is False  # …but the zero state has nothing to show
    assert _line_rows(button) == []


def test_nonzero_state_paints_the_underline(qtbot, qapp):
    _themed(qapp)
    button = _button(qtbot, value=4)

    assert _line_rows(button), "expected the divider-colour underline at value 4"


def test_crossing_zero_toggles_the_line(qtbot, qapp):
    _themed(qapp)
    button = _button(qtbot, value=3)
    assert _line_rows(button)

    button.set_value(0)
    QApplication.processEvents()
    assert _line_rows(button) == []

    button.set_value(6)
    QApplication.processEvents()
    assert _line_rows(button)


def test_hovered_value_region_resolves_the_hover_wash(qtbot, qapp):
    """The digit's capsule is resolved from the value region: it must carry
    the hover wash, not only the idle base (owner: "the digit looks painted
    outside the hover family")."""
    from PySide6.QtGui import QImage, QPainter

    from sli_ui_toolkit.ui.widgets.buttons.layers.background import BackgroundLayer
    from sli_ui_toolkit.ui.widgets.buttons.state import ButtonState

    tm = _themed(qapp)
    button = _button(qtbot, value=5)

    _enter_through_app(button)

    assert button._hovered_split is True
    assert button.region("value").hovered

    image = QImage(button.size(), QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    try:
        ctx = button._make_context(painter)
        scoped = next(c for c in button.iter_regions(ctx) if c.region_id == "value")
        layers, _border = BackgroundLayer._resolve(scoped, tm)
    finally:
        painter.end()

    assert ButtonState.HOVERED in scoped.effective_states
    assert len(layers) >= 2, (
        "value region resolved base only — the capsule would be the idle "
        f"colour on a hovered body: {[c.name() for c in layers]}"
    )


def test_click_to_hide_guides_drives_button_value_to_zero(qtbot, qapp):
    """A left click on the guides/lasers button must move BOTH the checked
    state and the numeric value to the hidden state.

    The native click flips ``checked``; the value is a separate projection
    that only the toolbar sync writes. The toggle command
    (``command_viewport_toggle_guides``) mutates the Store without emitting
    ``state_changed``, so the generic toolbar fanout does not run for this
    click. The binding's toggle hook itself must project the new state onto
    the button, or a hidden icon sits beside the stale digit 1.

    Everything below is reached through the generic discovery/registry APIs —
    no tab-internals import (root tests own host-level contracts only).
    """
    from types import SimpleNamespace

    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QVBoxLayout, QWidget

    from tabs.registry import TabRegistry
    from ui.canvas_infra.scene.registry import get_canvas_registry

    TabRegistry().discover(tier="bootstrap")
    registry = get_canvas_registry("image_compare")
    binding = registry.get_feature_toolbar_binding("guides.enabled")
    assert binding is not None and binding.on_toggled is not None
    assert binding.sync_state is not None

    host = QWidget()
    host.resize(240, 140)
    layout = QVBoxLayout(host)
    layout.setContentsMargins(20, 20, 20, 20)
    button = ScrollValueButton(
        icon="magnifier_guides",
        toggle=True,
        min_value=0,
        max_value=10,
        zero_icon="divider_hidden",
        show_underline=True,
        parent=host,
    )
    layout.addWidget(button)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)

    # Real GuidesWidgetState / real commands: a tiny store with no dispatcher
    # and no state_changed fanout, which is the path the toggle command takes.
    view_state = SimpleNamespace(canvas_widget_state={})
    state = registry.get_feature_command_by_alias("guides.widget_state")(view_state)
    state.enabled = True
    state.thickness = 1
    store = SimpleNamespace(
        viewport=SimpleNamespace(view_state=view_state),
        invalidate_render_cache=lambda: None,
        emit_state_change=lambda: None,
    )
    presenter = SimpleNamespace(
        store=store,
        widget=SimpleNamespace(
            btn_magnifier_guides=button,
            btn_magnifier_guides_simple=None,
            btn_magnifier_guides_width=None,
        ),
    )
    binding.sync_state(presenter)
    assert button.get_value() == 1
    assert button.isChecked() is False

    # The real wiring inverts `checked` when calling the toggle hook.
    button.toggled.connect(lambda checked: binding.on_toggled(presenter, not checked))
    # Enter through the app so the hover split exists: the value region
    # inspected below is created on hover. QTest.mouseMove alone does not
    # deliver an Enter reliably on the offscreen platform.
    _enter_through_app(button)
    QTest.mouseClick(
        button,
        Qt.MouseButton.LeftButton,
        pos=QPoint(button.rect().center().x(), button.rect().top() + 5),
    )
    qapp.processEvents()

    assert state.enabled is False
    assert button.isChecked() is True, "the hidden toggle icon must be latched"
    assert button.get_value() == 0, (
        "the click must drive the value to the hidden state too; "
        f"checked icon beside digit {button.get_value()} is a desync"
    )
    # Keep the press-opened pill assertions before _hide_flyout(): dismissing
    # the pill is the other path this task fixed and would hide the control
    # under test here.
    flyout = button._flyout
    assert flyout is not None and flyout.isVisible(), (
        "the press-opened value pill is still on screen after the click"
    )
    assert flyout._label.text() == "", (
        "the visible value pill kept the stale pre-toggle digit after the "
        "guides button was hidden"
    )
    assert not flyout._label.pixmap().isNull(), (
        "the visible pill must refresh to the zero/hidden icon instead of "
        "leaving the old value text"
    )
    button._hide_flyout()
    value_region = button.region("value")
    assert value_region is not None
    assert [
        getattr(row, "text", None)
        for row in (getattr(value_region, "rows", None) or [])
    ] == [], "at zero the value region shows zero_icon, not a stale digit"
    assert value_region.icon == "divider_hidden"
    assert button._show_underline is False
