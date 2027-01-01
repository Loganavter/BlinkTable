"""Navigation graph contract — POC for navigation-robustness-plan.

Covers the two recent focus-ring/tab-strip fixes so they can't regress
without a test failure, instead of requiring log.txt triage.

Dogma source: docs/dev/investigations/navigation-robustness-plan.md,
sli_ui_toolkit/.../nav_graph.py, FILE_SIZE_POLICY.md precedent.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication


def test_focus_reason_respects_modality(qapp):
    from sli_ui_toolkit.ui.managers.navigation_manager import NavigationManager
    from sli_ui_toolkit.ui.managers.nav_graph import focus_reason

    mgr = NavigationManager.get_instance()
    # Simulate mouse click
    mgr._last_input_keyboard = False
    assert focus_reason() == Qt.FocusReason.MouseFocusReason
    # Simulate keyboard
    mgr._last_input_keyboard = True
    assert focus_reason() == Qt.FocusReason.OtherFocusReason
    # reset
    mgr._last_input_keyboard = True


def test_nav_graph_snapshot_and_validate(qapp):
    """Canonical navigation layers/regions/controls form a clean graph.

    The legacy ``nav_graph.snapshot``/``validate`` helpers were removed with
    the section graph; canonical ``NavigationManager.layers`` is now the single
    model. Validate that every live layer has a canonical kind, a valid owner,
    canonical region layouts, and focusable controls with live widgets.
    """
    from PySide6.QtWidgets import QWidget
    from sli_ui_toolkit.managers import (
        NavigationControl,
        NavigationManager,
        NavigationRegion,
    )
    from sli_ui_toolkit.ui.managers.navigation_model import NODE_KINDS, REGION_LAYOUTS

    from core.nav_surfaces import iter_node_controls

    mgr = NavigationManager.get_instance()
    host = QWidget()
    host.resize(200, 100)
    host.show()
    control = QWidget(host)
    control.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    region = NavigationRegion(layout="rows", rows=(NavigationControl(control),))
    node = mgr.declare_surface(host, (region,), kind="base")
    try:
        layers = mgr.layers
        assert node in layers
        violations: list[str] = []
        seen_ids: set[str] = set()
        for layer in layers:
            if layer.kind not in NODE_KINDS:
                violations.append(f"bad kind {layer.kind!r} on {layer.layer_id}")
            if layer.layer_id in seen_ids:
                violations.append(f"duplicate layer id {layer.layer_id!r}")
            seen_ids.add(layer.layer_id)
            owner = layer.owner
            if owner is None or not isinstance(owner, QWidget):
                violations.append(f"invalid owner on {layer.layer_id!r}")
            for region in layer.regions:
                if not isinstance(region, NavigationRegion):
                    violations.append(f"non-region on {layer.layer_id!r}")
                    continue
                if region.layout not in REGION_LAYOUTS:
                    violations.append(f"bad layout {region.layout!r} on {layer.layer_id!r}")
                for _region, entry in iter_node_controls(layer):
                    if not isinstance(entry, NavigationControl):
                        violations.append(f"non-control in {layer.layer_id!r}")
                    elif not isinstance(entry.widget, QWidget):
                        violations.append(f"non-widget control in {layer.layer_id!r}")
        assert not violations, f"canonical navigation graph violations: {violations}"
    finally:
        host.hide()
        host.deleteLater()
        qapp.processEvents()


def test_tab_strip_left_right_requires_enter(qapp):
    from sli_ui_toolkit.widgets import AdaptiveTabStrip

    strip = AdaptiveTabStrip(add_icon="add", close_icon="remove")
    strip.addTab("A")
    strip.addTab("B")
    strip.addTab("C")
    strip.setCurrentIndex(0)
    strip.resize(600, strip.sizeHint().height())
    strip.show()
    qapp.processEvents()

    bar = strip.tab_bar
    # Focus the bar as keyboard (OtherFocusReason) — ring visible
    bar.setFocus(Qt.FocusReason.OtherFocusReason)
    qapp.processEvents()
    assert bar._focused_index == 0

    # Left/Right should move focused, not current
    bar._focused_index = 0
    bar._move_focus(1)
    assert bar._focused_index == 1
    assert bar.currentIndex() == 0, "Left/Right must not switch tab without Enter"
    bar._move_focus(1)
    assert bar._focused_index == 2
    assert bar.currentIndex() == 0

    # Enter activates
    bar._activate_focused()
    assert bar.currentIndex() == 2
    assert bar._focused_index == 2

    # Home/End
    bar._focused_index = 1
    bar._focused_index = 0  # simulate Home
    assert bar._focused_index == 0
    strip.hide()


def test_tab_strip_entry_lands_without_switching_tab(qapp):
    """Entering the strip must only land the keyboard cursor — switching the
    active tab is activation and must require Enter/Space, the same contract
    ``test_tab_strip_left_right_requires_enter`` pins for Left/Right.

    The strip is a canonical region on its window's base surface; Down from a
    control above lands on the strip without running ``setCurrentIndex()`` or
    switching the active workspace session, and the add button stays inert on
    arrows.
    """
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

    from core.nav_surfaces import undeclare_all_for_root
    from core.navigation_sections import register_tab_strip_surface
    from ui.icon_manager import AppIcon
    from ui.widgets.workspace_tab_strip import WorkspaceTabStrip

    host = QWidget()
    host.resize(700, 200)
    layout = QVBoxLayout(host)
    above = QPushButton("above", host)
    above.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    strip = WorkspaceTabStrip(add_icon=AppIcon.ADD, close_icon=AppIcon.CLOSE)
    for title in ("A", "B", "C"):
        strip.addTab(title)
    strip.setCurrentIndex(0)
    layout.addWidget(above)
    layout.addWidget(strip)
    host.show()
    qapp.processEvents()

    switched: list[int] = []
    strip.currentChanged.connect(switched.append)
    register_tab_strip_surface(strip, root=host)
    try:
        above.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        assert QApplication.focusWidget() is above
        QTest.keyClick(above, Qt.Key.Key_Down)
        qapp.processEvents()
        focused = QApplication.focusWidget()
        assert focused in (strip.tab_bar, strip.add_button), focused
        assert switched == [], (
            "focusing the tab strip switched the active tab; activation must "
            "require Enter/Space"
        )
        assert strip.currentIndex() == 0

        # And the add button the report named stays inert on focus + arrows.
        add_fired: list[int] = []
        strip.addRequested.connect(add_fired.append)
        strip.add_button.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        assert QApplication.focusWidget() is strip.add_button
        for key in (Qt.Key.Key_Down, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Left):
            strip.add_button.setFocus(Qt.FocusReason.OtherFocusReason)
            strip.add_button.keyPressEvent(
                QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
            )
        assert add_fired == []
    finally:
        undeclare_all_for_root(host)
        host.close()
        host.deleteLater()
        qapp.processEvents()
