"""Magnifier settings / visibility flyouts are keyboard-reachable without focus bounce.

Real toolkit widgets, a canonical host navigation region and real ``QTest`` key
presses throughout, so the app-wide ``NavigationManager`` filter decides — the
same idiom ``test_scroll_value_button_keyboard_flyout.py`` uses for the
anchor→pill handoff.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QHBoxLayout, QVBoxLayout, QWidget

from sli_ui_toolkit.managers import NavigationManager, bind_group_flyout
from sli_ui_toolkit.widgets import Button, ButtonGroup, ComboBox, Slider

import tabs.image_compare.ui.transient_magnifier as transient_magnifier
import tabs.image_compare.ui.transient_magnifier_settings as transient_settings
from core.nav_surfaces import (
    NavRegion,
    declare_surface_region,
    iter_node_controls,
    undeclare,
    widget_owner_node,
)
from shared_toolkit.ui.overlay_layer import OverlayLayer, get_overlay_layer
from tabs.image_compare.ui.magnifier_color_controls import ColorSettingsButton
from tabs.image_compare.ui.magnifier_settings_flyout import MagnifierSettingsFlyout
from ui.widgets.panel_visibility_flyout import PanelVisibilityFlyout
from ui.widgets.scroll_value_button import ScrollValueButton


def _kbd_focus(widget: QWidget) -> None:
    """Grant keyboard (arrow-style) focus: modality is decided by the last
    input device, not by the FocusReason."""
    widget.clearFocus()
    QTest.keyClick(widget, Qt.Key.Key_F1)
    widget.setFocus(Qt.FocusReason.OtherFocusReason)


class _MagnifierHost(QWidget):
    """Toolbar stand: a NoFocus ButtonGroup between two sibling toolbar buttons."""

    def __init__(self) -> None:
        super().__init__()
        self.resize(900, 420)
        outer = QVBoxLayout(self)
        outer.addStretch(1)

        row = QWidget(self)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(8)
        self.checkbox_widget = row
        self.btn_before = Button("before", parent=row)
        self.btn_after = Button("after", parent=row)
        self.btn_magnifier = Button("magnifier", parent=row)
        self.btn_guides = Button("guides", parent=row)
        self.btn_freeze = Button("freeze", parent=row)
        self.magnifier_group_container = ButtonGroup(
            [self.btn_magnifier, self.btn_guides, self.btn_freeze],
            label="лупа",
            parent=row,
        )
        row_layout.addWidget(self.btn_before)
        row_layout.addWidget(self.magnifier_group_container)
        row_layout.addWidget(self.btn_after)
        outer.addWidget(row)
        outer.addStretch(1)

        panel = QWidget(self)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(4, 4, 4, 4)
        self.slider_size = Slider(parent=panel)
        self.slider_capture = Slider(parent=panel)
        self.slider_speed = Slider(parent=panel)
        self.combo_interpolation = ComboBox(parent=panel)
        for widget in (
            self.slider_size,
            self.slider_capture,
            self.slider_speed,
            self.combo_interpolation,
        ):
            panel_layout.addWidget(widget)
        self.magnifier_settings_panel = panel
        self.magnifier_settings_flyout = MagnifierSettingsFlyout(self, panel)

        self.magnifier_visibility_flyout = PanelVisibilityFlyout(
            self, slot_icon="visibility"
        )


@pytest.fixture
def magnifier_host(qtbot):
    host = _MagnifierHost()
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    QApplication.processEvents()

    bind_group_flyout(
        host.magnifier_group_container, host.magnifier_settings_flyout, side="below"
    )
    controller = transient_settings.MagnifierSettingsHoverController(host)
    toolbar_buttons = [host.btn_before, host.btn_magnifier, host.btn_guides, host.btn_freeze, host.btn_after]
    from core.nav_surfaces import with_linked_extension_entry

    handle = declare_surface_region(
        host,
        NavRegion(
            id="magnifier-flyout-nav-test",
            owner=host.checkbox_widget,
            rows=lambda: [
                [with_linked_extension_entry(b) for b in toolbar_buttons]
            ],
        ),
    )
    try:
        yield host, controller
    finally:
        undeclare(host.checkbox_widget)
        undeclare(host.magnifier_settings_flyout)
        undeclare(host.magnifier_visibility_flyout)
        controller.deleteLater()
        host.magnifier_settings_flyout.hide()
        host.magnifier_visibility_flyout.hide()
        handle.unregister()


def _panel_controls(host: _MagnifierHost):
    return (
        host.slider_size,
        host.slider_capture,
        host.slider_speed,
        host.combo_interpolation,
    )


def test_down_from_group_button_enters_visible_settings_panel(
    qapp, magnifier_host, monkeypatch
):
    host, _controller = magnifier_host
    far = host.mapToGlobal(QPoint(8000, 8000))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: far))

    _kbd_focus(host.btn_guides)
    qapp.processEvents()
    assert host.magnifier_settings_flyout.isVisible()
    assert QApplication.focusWidget() is host.btn_guides

    QTest.keyClick(host.btn_guides, Qt.Key.Key_Down)
    qapp.processEvents()

    assert host.magnifier_settings_flyout.isVisible(), "Down must keep the panel open"
    assert QApplication.focusWidget() in _panel_controls(host), (
        f"Down must enter a panel control, got {type(QApplication.focusWidget()).__name__}"
    )
    assert QApplication.focusWidget() is host.slider_size


def test_arrow_keys_walk_panel_rows_while_panel_stays_visible(
    qapp, magnifier_host, monkeypatch
):
    host, _controller = magnifier_host
    far = host.mapToGlobal(QPoint(8000, 8000))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: far))

    _kbd_focus(host.btn_magnifier)
    qapp.processEvents()
    QTest.keyClick(host.btn_magnifier, Qt.Key.Key_Down)
    qapp.processEvents()
    assert QApplication.focusWidget() is host.slider_size

    QTest.keyClick(host.slider_size, Qt.Key.Key_Down)
    qapp.processEvents()
    assert QApplication.focusWidget() is host.slider_capture
    QTest.keyClick(host.slider_capture, Qt.Key.Key_Down)
    qapp.processEvents()
    assert QApplication.focusWidget() is host.slider_speed
    QTest.keyClick(host.slider_speed, Qt.Key.Key_Down)
    qapp.processEvents()
    assert QApplication.focusWidget() is host.combo_interpolation
    assert host.magnifier_settings_flyout.isVisible()

    QTest.keyClick(host.combo_interpolation, Qt.Key.Key_Up)
    qapp.processEvents()
    assert QApplication.focusWidget() is host.slider_speed
    assert host.magnifier_settings_flyout.isVisible()


def test_escape_from_panel_returns_to_group_button_not_nofocus_group(
    qapp, magnifier_host, monkeypatch
):
    host, _controller = magnifier_host
    far = host.mapToGlobal(QPoint(8000, 8000))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: far))

    _kbd_focus(host.btn_guides)
    qapp.processEvents()
    QTest.keyClick(host.btn_guides, Qt.Key.Key_Down)
    qapp.processEvents()
    assert QApplication.focusWidget() is host.slider_size

    QTest.keyClick(host.slider_size, Qt.Key.Key_Escape)
    qapp.processEvents()

    assert not host.magnifier_settings_flyout.isVisible()
    assert QApplication.focusWidget() is host.btn_guides, (
        f"Escape must return to the group button, got {type(QApplication.focusWidget()).__name__}"
    )


def test_hover_preview_does_not_steal_focus_or_hijack_toolbar_arrows(
    qapp, magnifier_host, monkeypatch
):
    host, _controller = magnifier_host
    far = host.mapToGlobal(QPoint(8000, 8000))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: far))

    _kbd_focus(host.btn_before)
    qapp.processEvents()
    assert not host.magnifier_settings_flyout.isVisible()

    # Mouse hover over the group opens the preview without touching focus.
    in_zone = host.magnifier_group_container.mapToGlobal(QPoint(10, 10))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: in_zone))
    qapp.notify(
        host.magnifier_group_container, QEvent(QEvent.Type.HoverEnter)
    )
    qapp.processEvents()
    assert host.magnifier_settings_flyout.isVisible()
    assert QApplication.focusWidget() is host.btn_before

    # Left/Right still walk the toolbar buttons while the hover preview is up.
    QTest.keyClick(host.btn_before, Qt.Key.Key_Right)
    qapp.processEvents()
    assert QApplication.focusWidget() is host.btn_magnifier
    QTest.keyClick(host.btn_magnifier, Qt.Key.Key_Right)
    qapp.processEvents()
    assert QApplication.focusWidget() is host.btn_guides
    assert host.magnifier_settings_flyout.isVisible()


def test_left_right_walk_toolbar_with_settings_flyout_visible(
    qapp, magnifier_host, monkeypatch
):
    """Horizontal toolbar continuation: Left/Right walk the toolbar band and
    the attached settings flyout stays visible without stealing focus."""
    host, _controller = magnifier_host
    far = host.mapToGlobal(QPoint(8000, 8000))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: far))

    _kbd_focus(host.btn_guides)
    qapp.processEvents()
    assert host.magnifier_settings_flyout.isVisible()
    assert QApplication.focusWidget() is host.btn_guides

    QTest.keyClick(host.btn_guides, Qt.Key.Key_Left)
    qapp.processEvents()
    assert QApplication.focusWidget() is host.btn_magnifier
    assert host.magnifier_settings_flyout.isVisible()

    QTest.keyClick(host.btn_magnifier, Qt.Key.Key_Left)
    qapp.processEvents()
    assert QApplication.focusWidget() is host.btn_before
    assert host.magnifier_settings_flyout.isVisible()

    QTest.keyClick(host.btn_before, Qt.Key.Key_Right)
    qapp.processEvents()
    assert QApplication.focusWidget() is host.btn_magnifier
    QTest.keyClick(host.btn_magnifier, Qt.Key.Key_Right)
    qapp.processEvents()
    assert QApplication.focusWidget() is host.btn_guides
    assert QApplication.focusWidget() not in _panel_controls(host)
    assert host.magnifier_settings_flyout.isVisible()


def test_slider_edit_escape_reverts_then_second_escape_closes(
    qapp, magnifier_host, monkeypatch
):
    """Enter edit -> Right adjust -> Escape reverts and keeps the flyout open;
    the next Escape pops the layer and returns to the group button."""
    host, _controller = magnifier_host
    far = host.mapToGlobal(QPoint(8000, 8000))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: far))
    slider = host.slider_size
    slider.setRange(0, 100)
    slider.setValue(50)
    entry = slider.value()

    _kbd_focus(host.btn_guides)
    qapp.processEvents()
    assert host.magnifier_settings_flyout.isVisible()
    QTest.keyClick(host.btn_guides, Qt.Key.Key_Down)
    qapp.processEvents()
    assert QApplication.focusWidget() is slider
    assert host.magnifier_settings_flyout.isVisible()

    QTest.keyClick(slider, Qt.Key.Key_Return)
    qapp.processEvents()
    assert slider.is_editing() is True

    QTest.keyClick(slider, Qt.Key.Key_Right)
    qapp.processEvents()
    assert slider.is_editing() is True
    assert slider.value() != entry
    assert QApplication.focusWidget() is slider

    QTest.keyClick(slider, Qt.Key.Key_Escape)
    qapp.processEvents()
    assert slider.is_editing() is False
    assert slider.value() == entry, "first Escape must revert the local value edit"
    assert host.magnifier_settings_flyout.isVisible(), (
        "local-mode Escape must not close the enclosing flyout"
    )
    assert QApplication.focusWidget() is slider

    QTest.keyClick(slider, Qt.Key.Key_Escape)
    qapp.processEvents()
    assert not host.magnifier_settings_flyout.isVisible()
    assert QApplication.focusWidget() is host.btn_guides, (
        "second Escape must close the flyout and restore the group button"
    )


class _VisibilityHost(QObject):
    def __init__(self, parent_widget):
        super().__init__(parent_widget)
        self.store = SimpleNamespace()
        self.parent_widget = parent_widget
        self._magn_popup_open = False
        self._magn_popup_last_open_ts = 0.0

    def eventFilter(self, _watched, _event) -> bool:  # noqa: N802 - Qt override
        return False


def _visibility_controller(qapp, monkeypatch, host):
    monkeypatch.setattr(
        transient_magnifier, "_query_overlay", lambda _store, _cap, default=None: True
    )
    manager = SimpleNamespace(host=_VisibilityHost(host), panel_instances=SimpleNamespace(hide=lambda: None))
    controller = transient_magnifier.MagnifierVisibilityController(manager, host)
    return controller


def _toggle_in_canonical_model(flyout) -> bool:
    manager = NavigationManager.get_instance()
    return any(
        control.widget is flyout.btn_left
        for layer in manager.layers
        for _region, control in iter_node_controls(layer)
    )


def test_panel_visibility_keyboard_show_exposes_toggles_and_up_returns(
    qapp, magnifier_host, monkeypatch
):
    host, settings_controller = magnifier_host
    far = host.mapToGlobal(QPoint(8000, 8000))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: far))
    settings_controller._hide_preview()

    controller = _visibility_controller(qapp, monkeypatch, host)
    flyout = host.magnifier_visibility_flyout
    try:
        _kbd_focus(host.btn_magnifier)
        qapp.processEvents()
        QTest.keyClick(host.btn_magnifier, Qt.Key.Key_F1)
        controller.show(reason="keyboard")
        qapp.processEvents()

        assert flyout.isVisible()
        assert _toggle_in_canonical_model(flyout), (
            "keyboard-driven show must register the panel's canonical layer"
        )
        assert QApplication.focusWidget() is host.btn_magnifier

        QTest.keyClick(host.btn_magnifier, Qt.Key.Key_Down)
        qapp.processEvents()
        assert QApplication.focusWidget() in flyout.buttons
        first = QApplication.focusWidget()

        QTest.keyClick(first, Qt.Key.Key_Right)
        qapp.processEvents()
        assert QApplication.focusWidget() in flyout.buttons
        assert QApplication.focusWidget() is not first

        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Up)
        qapp.processEvents()
        assert QApplication.focusWidget() is host.btn_magnifier
    finally:
        controller.teardown()


def test_panel_visibility_hover_show_stays_preview_only(
    qapp, magnifier_host, monkeypatch
):
    host, settings_controller = magnifier_host
    far = host.mapToGlobal(QPoint(8000, 8000))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: far))
    settings_controller._hide_preview()

    controller = _visibility_controller(qapp, monkeypatch, host)
    flyout = host.magnifier_visibility_flyout
    try:
        _kbd_focus(host.btn_before)
        qapp.processEvents()
        controller.show(reason="hover")
        qapp.processEvents()

        assert flyout.isVisible()
        assert _toggle_in_canonical_model(flyout), (
            "a content-bearing hover preview keeps its canonical attached layer "
            "(shared band, no focus steal)"
        )
        assert QApplication.focusWidget() is host.btn_before

        QTest.keyClick(host.btn_before, Qt.Key.Key_Right)
        qapp.processEvents()
        assert QApplication.focusWidget() is host.btn_magnifier
    finally:
        controller.teardown()


def test_real_overlay_layer_construction_survives_early_hide(qtbot, monkeypatch):
    """OverlayLayer.attach() calls hide() inside BaseFlyout.__init__.

    A real host with overlay_layer reproduces image_compare tab assembly; the
    old _MagnifierHost stand had no overlay_layer so attach_in_window_widget
    returned None and the early hide never ran.
    """
    import sli_ui_toolkit.config as toolkit_config

    monkeypatch.setattr(toolkit_config, "_overlay_resolver", get_overlay_layer)
    overlay_host = QWidget()
    qtbot.addWidget(overlay_host)
    overlay_host.resize(900, 420)
    overlay_host.overlay_layer = OverlayLayer(overlay_host)
    # The real tab's flyout parent is a child of the overlay host, so
    # OverlayLayer.attach() reparents it and calls hide() during super().__init__.
    host = QWidget(overlay_host)
    panel = QWidget(host)
    panel_layout = QVBoxLayout(panel)
    panel_layout.addWidget(Slider(parent=panel))
    panel_layout.addWidget(ComboBox(parent=panel))

    flyout = MagnifierSettingsFlyout(host, panel)
    assert not flyout.isVisible()
    assert flyout.parentWidget() is overlay_host
    assert flyout.content_layout.itemAt(0).widget() is panel


def test_visibility_event_filter_without_flyout_returns_false(qapp, monkeypatch):
    """A partially assembled widget must not raise on every dispatched event."""
    host = QWidget()
    btn = Button("magnifier", parent=host)
    partial_widget = SimpleNamespace(btn_magnifier=btn)
    controller = _visibility_controller(qapp, monkeypatch, host)
    controller.widget = partial_widget
    try:
        assert controller.event_filter(btn, QEvent(QEvent.Type.HoverEnter)) is False
        assert controller.event_filter(btn, QEvent(QEvent.Type.FocusIn)) is False
        assert controller.event_filter(btn, QEvent(QEvent.Type.FocusOut)) is False
        assert controller.event_filter(btn, QEvent(QEvent.Type.Wheel)) is False
    finally:
        controller.teardown()


def _settings_region_active() -> bool:
    manager = NavigationManager.get_instance()
    return any(
        getattr(region, "id", None) == "magnifier-settings"
        for layer in manager.layers
        for region, _control in iter_node_controls(layer)
    )


def _gallery_like_last_card(host, qtbot):
    last_card = Button("last gallery card", parent=host)
    host.layout().insertWidget(2, last_card)
    qtbot.addWidget(last_card)
    handle = declare_surface_region(
        host,
        NavRegion(
            id="gallery-like-grid",
            owner=last_card,
            rows=lambda: [[last_card]],
            edges={"up": "consume", "down": "consume", "left": "consume", "right": "consume"},
        ),
    )
    return last_card, handle


def test_settings_flyout_dismissed_on_tab_deactivation(qapp, qtbot, magnifier_host, monkeypatch):
    """A tab switch must not leave the magnifier settings region in the window."""
    from tabs.contract import TabContext
    from tabs.image_compare.tab import ImageCompareTab

    host, controller = magnifier_host
    host._magnifier_settings_hover = controller
    last_card, gallery_handle = _gallery_like_last_card(host, qtbot)
    far = host.mapToGlobal(QPoint(8000, 8000))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: far))

    tab = ImageCompareTab()
    tab._widget = host
    try:
        _kbd_focus(host.btn_guides)
        qapp.processEvents()
        assert host.magnifier_settings_flyout.isVisible()
        assert _settings_region_active()
        assert widget_owner_node(host.combo_interpolation) is not None

        tab.on_deactivated(TabContext())
        qapp.processEvents()

        assert not host.magnifier_settings_flyout.isVisible()
        assert not _settings_region_active()
        focused = QApplication.focusWidget()
        assert focused is None or not host.isAncestorOf(focused)

        _kbd_focus(last_card)
        qapp.processEvents()
        QTest.keyClick(last_card, Qt.Key.Key_Down)
        qapp.processEvents()
        assert QApplication.focusWidget() is last_card
    finally:
        gallery_handle.unregister()


class _PreviewHost(QWidget):
    """Toolbar stand with settings, visibility, color and scroll previews."""

    def __init__(self) -> None:
        super().__init__()
        self.resize(1000, 560)
        outer = QVBoxLayout(self)
        outer.addStretch(1)
        row = QWidget(self)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(8)
        self.checkbox_widget = row
        self.btn_before = Button("before", parent=row)
        self.btn_magnifier = Button("magnifier", parent=row)
        self.btn_magnifier_guides = ScrollValueButton(
            icon=None, min_value=0, max_value=10, start=4, parent=row
        )
        self.btn_magnifier_color_settings = ColorSettingsButton(
            parent=row, current_language="en"
        )
        self.btn_freeze = Button("freeze", parent=row)
        self.btn_after = Button("after", parent=row)
        self.magnifier_group_container = ButtonGroup(
            [
                self.btn_magnifier,
                self.btn_magnifier_guides,
                self.btn_magnifier_color_settings,
                self.btn_freeze,
            ],
            label="лупа",
            parent=row,
        )
        for widget in (
            self.btn_before,
            self.magnifier_group_container,
            self.btn_after,
        ):
            row_layout.addWidget(widget)
        outer.addWidget(row)
        outer.addStretch(1)
        self.selection_widget = None
        self.footer_info_widget = None
        self.edit_layout_widget = None
        self.save_buttons_widget = None

        panel = QWidget(self)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(4, 4, 4, 4)
        self.slider_size = Slider(parent=panel)
        self.slider_capture = Slider(parent=panel)
        self.slider_speed = Slider(parent=panel)
        self.combo_interpolation = ComboBox(parent=panel)
        for widget in (
            self.slider_size,
            self.slider_capture,
            self.slider_speed,
            self.combo_interpolation,
        ):
            panel_layout.addWidget(widget)
        self.magnifier_settings_panel = panel
        self.magnifier_settings_flyout = MagnifierSettingsFlyout(self, panel)
        self.magnifier_visibility_flyout = PanelVisibilityFlyout(
            self, slot_icon="visibility"
        )
        self.parent_widget = self
        self.store = SimpleNamespace(
            viewport=SimpleNamespace(view_state=SimpleNamespace())
        )

    def base_controls(self):
        return (
            self.btn_before,
            self.btn_magnifier,
            self.btn_magnifier_guides,
            self.btn_magnifier_color_settings,
            self.btn_freeze,
            self.btn_after,
        )


class _DispatchingVisibilityHost(QObject):
    def __init__(self, parent_widget):
        super().__init__(parent_widget)
        self.store = SimpleNamespace()
        self.parent_widget = parent_widget
        self._magn_popup_open = False
        self._magn_popup_last_open_ts = 0.0
        self.controller = None

    def eventFilter(self, watched, event):  # noqa: N802 - Qt override
        if self.controller is not None:
            return bool(self.controller.event_filter(watched, event))
        return False


@pytest.fixture
def preview_host(qtbot, qapp, monkeypatch):
    from sli_ui_toolkit.managers import FlyoutManager, GroupShowPolicy

    flyout_manager = FlyoutManager.get_instance()
    previous_policy = flyout_manager.show_policy()
    previous_stack = flyout_manager.layer_stack()
    previous_registered = set(getattr(flyout_manager, "_registered_flyouts", ()))
    previous_active = getattr(flyout_manager, "_active_flyout", None)
    policy = GroupShowPolicy()
    for group in (
        "canvas_feature_settings",
        "toggle",
        "actions",
        "scroll_value",
        "default",
    ):
        policy.configure_group(group, dismisses=(), claim_active=False)
    flyout_manager.set_show_policy(policy)
    monkeypatch.setattr(
        transient_magnifier, "_query_overlay", lambda _store, _cap, default=None: True
    )
    host = _PreviewHost()
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    QApplication.processEvents()
    bind_group_flyout(
        host.magnifier_group_container, host.magnifier_settings_flyout, side="below"
    )
    settings_controller = transient_settings.MagnifierSettingsHoverController(host)
    host._magnifier_settings_hover = settings_controller
    vis_host = _DispatchingVisibilityHost(host)
    manager = SimpleNamespace(
        host=vis_host, panel_instances=SimpleNamespace(hide=lambda: None)
    )
    vis_controller = transient_magnifier.MagnifierVisibilityController(manager, host)
    vis_host.controller = vis_controller
    far = host.mapToGlobal(QPoint(8000, 8000))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: far))
    from tabs.image_compare.tab import ImageCompareTab

    tab = ImageCompareTab()
    tab._widget = host
    tab._register_nav_section()
    try:
        yield host, tab, settings_controller, vis_controller, vis_host
    finally:
        try:
            if tab._nav_section is not None:
                tab._nav_section.unregister()
        except Exception:
            pass
        undeclare(host)
        undeclare(host.magnifier_settings_flyout)
        undeclare(host.magnifier_visibility_flyout)
        vis_controller.teardown()
        settings_controller.deleteLater()
        try:
            host.magnifier_visibility_flyout.hide()
        except Exception:
            pass
        try:
            host.magnifier_settings_flyout.hide()
        except Exception:
            pass
        try:
            host.btn_magnifier_guides._hide_flyout()
        except Exception:
            pass
        try:
            host.btn_magnifier_color_settings.flyout.hide()
        except Exception:
            pass
        flyout_manager.set_show_policy(previous_policy)
        flyout_manager.set_layer_stack(previous_stack)
        flyout_manager._registered_flyouts = previous_registered
        flyout_manager._active_flyout = previous_active


def _preview_flyouts(host: _PreviewHost):
    return (
        host.magnifier_settings_flyout,
        host.magnifier_visibility_flyout,
        host.btn_magnifier_color_settings.flyout,
        host.btn_magnifier_guides._flyout,
    )


def test_escape_on_base_control_dismisses_all_previews_and_second_does_not_reopen(
    qapp, preview_host
):
    host, _tab, settings, visibility, _vis_host = preview_host
    settings._show()
    visibility.show(reason="keyboard")
    host.btn_magnifier_color_settings._show_preview()
    host.btn_magnifier_guides._show_flyout()
    qapp.processEvents()
    for flyout in _preview_flyouts(host):
        assert flyout is not None and flyout.isVisible(), type(flyout).__name__

    _kbd_focus(host.btn_freeze)
    qapp.processEvents()
    assert QApplication.focusWidget() is host.btn_freeze

    QTest.keyClick(host.btn_freeze, Qt.Key.Key_Escape)
    qapp.processEvents()
    for flyout in _preview_flyouts(host):
        assert not flyout.isVisible(), f"{type(flyout).__name__} stayed open"
    focused = QApplication.focusWidget()
    assert focused in host.base_controls(), (
        f"Escape left focus on {type(focused).__name__}, not a base control"
    )
    manager = NavigationManager.get_instance()
    previews = set(map(id, _preview_flyouts(host)))
    assert not any(id(layer.owner) in previews for layer in manager.layers), (
        "preview layers must pop with the previews"
    )

    QTest.qWait(250)
    qapp.processEvents()
    for flyout in _preview_flyouts(host):
        assert not flyout.isVisible(), "FocusIn timer re-opened a dismissed preview"

    QTest.keyClick(focused, Qt.Key.Key_Escape)
    qapp.processEvents()
    QTest.qWait(250)
    qapp.processEvents()
    for flyout in _preview_flyouts(host):
        assert not flyout.isVisible(), "a second Escape re-opened a preview"


def test_escape_on_base_control_dismisses_color_preview_and_settings(
    qapp, preview_host
):
    host, _tab, settings, _visibility, _vis_host = preview_host
    settings._show()
    host.btn_magnifier_color_settings._show_preview()
    qapp.processEvents()
    color_flyout = host.btn_magnifier_color_settings.flyout
    assert color_flyout.isVisible()
    assert host.magnifier_settings_flyout.isVisible()

    _kbd_focus(host.btn_freeze)
    qapp.processEvents()
    QTest.keyClick(host.btn_freeze, Qt.Key.Key_Escape)
    qapp.processEvents()

    assert not color_flyout.isVisible()
    assert not host.magnifier_settings_flyout.isVisible()
    assert QApplication.focusWidget() in host.base_controls()
    QTest.qWait(250)
    qapp.processEvents()
    assert not color_flyout.isVisible()
    assert not host.magnifier_settings_flyout.isVisible()


def test_focus_out_from_btn_magnifier_hides_visibility_flyout(qapp, preview_host):
    host, _tab, settings, visibility, vis_host = preview_host
    settings._suppress_focus_show = True
    settings._hide_preview()
    _kbd_focus(host.btn_magnifier)
    qapp.processEvents()
    visibility.show(reason="keyboard")
    qapp.processEvents()
    flyout = host.magnifier_visibility_flyout
    assert flyout.isVisible()
    assert QApplication.focusWidget() is host.btn_magnifier

    host.btn_after.setFocus(Qt.FocusReason.TabFocusReason)
    qapp.processEvents()
    assert not flyout.isVisible()
    assert QApplication.focusWidget() is host.btn_after
    assert vis_host._magn_popup_open is False

    QTest.qWait(250)
    qapp.processEvents()
    assert not flyout.isVisible(), "visibility preview re-opened after FocusOut"


def test_escape_on_focused_visibility_button_does_not_reopen_via_focus_in(
    qapp, preview_host
):
    host, _tab, settings, visibility, _vis_host = preview_host
    settings._suppress_focus_show = True
    settings._hide_preview()
    _kbd_focus(host.btn_magnifier)
    qapp.processEvents()
    visibility.show(reason="keyboard")
    qapp.processEvents()
    flyout = host.magnifier_visibility_flyout
    assert flyout.isVisible()

    QTest.keyClick(host.btn_magnifier, Qt.Key.Key_Down)
    qapp.processEvents()
    assert QApplication.focusWidget() in flyout.buttons

    QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Escape)
    qapp.processEvents()
    assert not flyout.isVisible()
    assert QApplication.focusWidget() is host.btn_magnifier

    QTest.qWait(250)
    qapp.processEvents()
    assert not flyout.isVisible(), (
        "focus restored by the layer pop re-opened the visibility preview"
    )


def test_focused_scroll_value_button_escape_dismisses_only_its_pill_first(
    qapp, preview_host
):
    host, _tab, settings, _visibility, _vis_host = preview_host
    settings._suppress_focus_show = True
    settings._hide_preview()
    settings._show()
    _kbd_focus(host.btn_magnifier_guides)
    qapp.processEvents()
    guides = host.btn_magnifier_guides
    pill = guides._flyout
    assert pill is not None and pill.isVisible()
    assert host.magnifier_settings_flyout.isVisible()

    QTest.keyClick(guides, Qt.Key.Key_Escape)
    qapp.processEvents()
    assert not pill.isVisible()
    assert host.magnifier_settings_flyout.isVisible(), (
        "focused ScrollValueButton local Escape must only dismiss its own pill"
    )

    QTest.keyClick(guides, Qt.Key.Key_Escape)
    qapp.processEvents()
    assert not host.magnifier_settings_flyout.isVisible(), (
        "second Escape must reach the region hook and close remaining previews"
    )


def test_settings_flyout_dismissed_by_popup_closing_hide_same_window(
    qapp, qtbot, magnifier_host, monkeypatch
):
    """The same-window transient hide sweep also dismisses the settings panel."""
    from tabs.image_compare.ui.popup_closing import ImageComparePopupClosing

    host, controller = magnifier_host
    host._magnifier_settings_hover = controller
    last_card, gallery_handle = _gallery_like_last_card(host, qtbot)
    far = host.mapToGlobal(QPoint(8000, 8000))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: far))

    closing_host = SimpleNamespace(
        unified_flyout=None,
        _magn_popup_open=False,
        _magn_instances_popup_open=False,
    )
    closing = ImageComparePopupClosing(SimpleNamespace(host=closing_host), host)
    try:
        _kbd_focus(host.btn_magnifier)
        qapp.processEvents()
        assert host.magnifier_settings_flyout.isVisible()
        assert _settings_region_active()

        closing.hide_same_window()
        qapp.processEvents()

        assert not host.magnifier_settings_flyout.isVisible()
        assert not _settings_region_active()

        _kbd_focus(last_card)
        qapp.processEvents()
        QTest.keyClick(last_card, Qt.Key.Key_Down)
        qapp.processEvents()
        assert QApplication.focusWidget() is last_card
    finally:
        gallery_handle.unregister()
