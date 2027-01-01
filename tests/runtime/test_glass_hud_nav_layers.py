"""Pinned glass HUDs must never push canonical navigation layers.

``GlassHUD`` (``InfoHUD``, ``ZoomIndicator``) is purely informational: its
labels are read-only and ``ZoomIndicator``'s reset button is NoFocus. Its
declared ``SurfacePolicy`` (pinned, ``SurfaceFocus.NONE``) makes the surface
core skip focus grab and canonical navigation-layer registration, so a
visible HUD never sits above the base controls and steals their arrow keys.
Real ``QTest.keyClick`` presses drive the app-wide ``NavigationManager``
filter exactly as in the running app.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from core.nav_surfaces import NavRegion, declare_surface_region, undeclare
from engine.gpu.glass_panel import GlassPanelRegistry
from sli_ui_toolkit.managers import NavigationManager
from sli_ui_toolkit.ui.widgets.atomic.text_labels import Label
from ui.widgets.glass_hud import InfoHUD, ZoomIndicator


class _Target(QWidget):
    glass_panels = GlassPanelRegistry()


@pytest.fixture
def hud_host(qtbot):
    """Visible host with a canonical base surface of two focusable buttons."""

    host = QWidget()
    host.resize(640, 480)
    vbox = QVBoxLayout(host)
    vbox.setContentsMargins(16, 16, 16, 16)

    row = QWidget(host)
    row_layout = QHBoxLayout(row)
    row_layout.setContentsMargins(0, 0, 0, 0)
    first = QPushButton("First", row)
    second = QPushButton("Second", row)
    row_layout.addWidget(first)
    row_layout.addWidget(second)
    vbox.addWidget(row)

    target = _Target(host)
    target.setGeometry(16, 60, 600, 400)
    vbox.addWidget(target)

    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    handle = declare_surface_region(
        host,
        NavRegion(
            id="hud-host",
            owner=host,
            rows=lambda a=first, b=second: [[a, b]],
        ),
    )
    try:
        yield host, target, first, second
    finally:
        undeclare(host)
        handle.unregister()


def test_glass_hud_declares_focusless_pinned_surface_policy():
    """The HUD posture is data on the class, not an init-time flag override."""
    from sli_ui_toolkit.ui.surfaces import SurfaceFocus

    from ui.widgets.glass_hud.hud import GlassHUD

    policy = GlassHUD.surface_policy
    assert policy is not None
    assert policy.pinned is True
    assert policy.focus is SurfaceFocus.NONE


def _layers():
    return list(NavigationManager.get_instance().layers)


def _layer_owners():
    return [getattr(layer, "owner", None) for layer in _layers()]


def test_glass_huds_push_no_nav_layers_and_arrows_stay_on_base(qtbot, hud_host, qapp):
    host, target, first, second = hud_host
    info = InfoHUD(host, corner="left")
    info.add_label(Label("1920x1080", pixel_size=12))
    zoom = ZoomIndicator(host, target_widget=target)
    qtbot.addWidget(info)
    qtbot.addWidget(zoom)

    baseline = _layers()
    baseline_owners = _layer_owners()
    assert baseline, "the host declares a canonical base surface"

    info.show_on(target)
    zoom.update_zoom(1.5)
    qapp.processEvents()
    qtbot.wait(20)

    assert info.isVisible() and zoom.isVisible()
    assert _layers() == baseline, "showing the HUDs must not push any nav layer"
    assert all(owner is not info and owner is not zoom for owner in _layer_owners())

    # Real arrow navigation from the base control: focus moves between the
    # two base buttons, never to a HUD owner or the HUD widget itself.
    first.clearFocus()
    QTest.keyClick(first, Qt.Key.Key_F1)
    first.setFocus(Qt.FocusReason.OtherFocusReason)
    qapp.processEvents()
    assert QApplication.focusWidget() is first

    QTest.keyClick(first, Qt.Key.Key_Right)
    qapp.processEvents()
    assert QApplication.focusWidget() is second, "Right moves among base controls"

    QTest.keyClick(second, Qt.Key.Key_Down)
    qapp.processEvents()
    assert QApplication.focusWidget() in (first, second), (
        "Down must not hand focus to a HUD owner"
    )
    assert QApplication.focusWidget() not in (info, zoom, info.container, zoom.container)

    # Re-showing an already-visible HUD (the routine resync path) must not
    # push a layer either.
    info.show_on(target)
    zoom.update_zoom(2.0)
    qapp.processEvents()
    assert _layers() == baseline
    assert QApplication.focusWidget() in (first, second)


def test_glass_hud_hide_show_after_zoom_changes_adds_no_layer(qtbot, hud_host, qapp):
    host, target, first, second = hud_host
    zoom = ZoomIndicator(host, target_widget=target)
    qtbot.addWidget(zoom)
    baseline = _layers()

    zoom.update_zoom(1.5)
    qapp.processEvents()
    assert zoom.isVisible()
    assert _layers() == baseline

    zoom.update_zoom(1.0)
    qapp.processEvents()
    assert not zoom.isVisible()
    assert _layers() == baseline

    zoom.update_zoom(2.5)
    qapp.processEvents()
    qtbot.wait(20)
    assert zoom.isVisible()
    assert _layers() == baseline
    assert not getattr(zoom, "_nav_section_registered", False)
    assert getattr(zoom, "_navigation_layer", None) is None

    # Base focus survives the whole hide/show cycle.
    first.setFocus(Qt.FocusReason.OtherFocusReason)
    qapp.processEvents()
    QTest.keyClick(first, Qt.Key.Key_Right)
    qapp.processEvents()
    assert QApplication.focusWidget() is second
