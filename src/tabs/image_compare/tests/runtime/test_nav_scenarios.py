"""Real Image Compare widgets exercised through the host nav scenarios.

The Image Compare page, magnifier settings flyout and interpolation options
list are built from production classes and driven with toolkit ``NavProbe`` /
``NavScenario`` / ``NavMonkey`` via ``devtools.nav_scenarios``. Production
interpolation row order is Nearest Neighbor, Bilinear, Bicubic, Lanczos, EWA
Lanczos (``AppConstants.INTERPOLATION_METHODS_MAP``). Runs offscreen; the
supervisor replays ``run_live_sweep`` on a live display.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.constants import AppConstants
from core.nav_surfaces import (
    NavRegion,
    declare_surface_region,
    undeclare,
)
from tabs.host_helpers import declare_container_navigation
from devtools import nav_scenarios
from resources.translations import add_i18n_root
from sli_ui_toolkit.devtools.nav_monkey import NavMonkey
from sli_ui_toolkit.devtools.nav_layout import LayoutMap
from sli_ui_toolkit.devtools.nav_probe import NavProbe
from sli_ui_toolkit.managers import bind_group_flyout
from sli_ui_toolkit.ui.managers.nav_rows import accepts_navigation_focus, is_scroll_pane
from sli_ui_toolkit.widgets import Button, ButtonGroup, ScrollableComboBox
from tabs.image_compare.ui.layout import ImageCompareLayoutBuilder
from tabs.image_compare.ui.magnifier_settings_flyout import MagnifierSettingsFlyout
from tabs.image_compare.ui.primitives import ImageComparePrimitivesFactory
from tabs.image_compare.ui.transient_interpolation import InterpolationFlyoutController
from tabs.image_compare.ui.transient_magnifier_settings import (
    MagnifierSettingsHoverController,
)
import tabs.image_compare.ui.transient_magnifier_settings as transient_settings
from ui.widgets.slider_hint import ValueSlider

_REPO = Path(__file__).resolve().parents[5]


def _ensure_i18n() -> None:
    add_i18n_root(_REPO / "src/tabs/image_compare/canvas/features/magnifier/resources/i18n")
    add_i18n_root(_REPO / "src/tabs/image_compare/resources/i18n")


def _build_ic_page(qtbot, qapp):
    page = QWidget()
    page.resize(1000, 700)
    qtbot.addWidget(page)
    ui = SimpleNamespace(_current_language=lambda: "en")
    ImageComparePrimitivesFactory(ui, ui).build(page)
    ImageCompareLayoutBuilder(ui, ui).build_into(page)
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
    for _ in range(5):
        qapp.processEvents()
    return page, ui, handle


def test_image_compare_canvas_click_arrows_scenario(qtbot, qapp):
    page, ui, handle = _build_ic_page(qtbot, qapp)
    try:
        assert ui.edit_layout_widget.isHidden()
        outcome = nav_scenarios.run_image_compare_canvas_scenario(
            qapp, page, ui, Qt, QTest
        )
        assert outcome.ok, outcome.as_dict()
        by_name = {check.name: check for check in outcome.checks}
        for name in ("down-top", "down-lower", "up"):
            assert by_name[f"{name}/target"].ok, by_name[f"{name}/target"].detail
            assert by_name[f"{name}/ring"].ok
            assert by_name[f"{name}/not-pane"].ok
            assert by_name[f"{name}/click-origin"].ok
            assert by_name[f"{name}/focus-changed"].ok
        assert by_name["up/spatial"].ok
        assert by_name["left/no-move"].ok, by_name["left/no-move"].detail
        assert by_name["right/no-move"].ok, by_name["right/no-move"].detail
        assert by_name["discovery.no-pane"].ok
    finally:
        handle.unregister()
        page.close()


class _MagnifierHost(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.resize(900, 520)
        outer = QVBoxLayout(self)
        outer.addStretch(1)
        row = QWidget(self)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(8)
        self.checkbox_widget = row
        self.btn_before = Button("before", parent=row)
        self.btn_magnifier = Button("magnifier", parent=row)
        self.btn_guides = Button("guides", parent=row)
        self.btn_after = Button("after", parent=row)
        self.magnifier_group_container = ButtonGroup(
            [self.btn_magnifier, self.btn_guides], label="лупа", parent=row
        )
        row_layout.addWidget(self.btn_before)
        row_layout.addWidget(self.magnifier_group_container)
        row_layout.addWidget(self.btn_after)
        outer.addWidget(row)
        outer.addStretch(1)
        panel = QWidget(self)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(4, 4, 4, 4)
        self.slider_size = ValueSlider(Qt.Orientation.Horizontal, panel)
        self.slider_capture = ValueSlider(Qt.Orientation.Horizontal, panel)
        self.slider_speed = ValueSlider(Qt.Orientation.Horizontal, panel)
        self.combo_interpolation = ScrollableComboBox(parent=panel)
        self.combo_interpolation.updateState(
            len(AppConstants.INTERPOLATION_METHODS_MAP),
            0,
            "Nearest Neighbor",
            list(AppConstants.INTERPOLATION_METHODS_MAP.values()),
        )
        for widget in (
            self.slider_size,
            self.slider_capture,
            self.slider_speed,
            self.combo_interpolation,
        ):
            panel_layout.addWidget(widget)
        self.magnifier_settings_panel = panel
        self.magnifier_settings_flyout = MagnifierSettingsFlyout(self, panel)
        self.parent_widget = self
        self._interp_flyout = None
        self._interp_popup_open = False
        self.main_controller = None
        self.store = SimpleNamespace(
            settings=SimpleNamespace(current_language="en"),
            viewport=SimpleNamespace(
                render_config=SimpleNamespace(interpolation_method="NEAREST")
            ),
        )
        self._magnifier_settings_hover = None
        self.open_magnifier_settings_flyout = self._open_settings

    def _open_settings(self) -> None:
        self.magnifier_settings_flyout.show_for_group(self.magnifier_group_container)


def _build_magnifier_host(qtbot, qapp, monkeypatch):
    _ensure_i18n()
    host = _MagnifierHost()
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    qapp.processEvents()
    bind_group_flyout(host.magnifier_group_container, host.magnifier_settings_flyout, side="below")
    controller = MagnifierSettingsHoverController(host)
    host._magnifier_settings_hover = controller
    toolbar_buttons = [host.btn_before, host.btn_magnifier, host.btn_guides, host.btn_after]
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
    interpolation = InterpolationFlyoutController(SimpleNamespace(host=host), host)
    far = host.mapToGlobal(QPoint(8000, 8000))
    monkeypatch.setattr(transient_settings.QCursor, "pos", staticmethod(lambda: far))
    qapp.processEvents()
    return host, controller, handle, interpolation


def _cleanup_magnifier_host(host, controller, handle, interpolation):
    try:
        interpolation.close()
    except Exception:
        pass
    try:
        if host._interp_flyout is not None:
            host._interp_flyout.hide()
    except Exception:
        pass
    undeclare(host.checkbox_widget)
    undeclare(host.magnifier_settings_flyout)
    try:
        handle.unregister()
    except Exception:
        pass
    controller.deleteLater()
    host.magnifier_settings_flyout.hide()
    host.close()
    host.deleteLater()
    QApplication.processEvents()


def test_magnifier_settings_and_interpolation_rows_scenario(qtbot, qapp, monkeypatch):
    host, controller, handle, interpolation = _build_magnifier_host(
        qtbot, qapp, monkeypatch
    )
    try:
        outcome = nav_scenarios.run_magnifier_scenario(
            qapp, host, interpolation, Qt, QTest, group_button=host.btn_guides
        )
        assert outcome.ok, outcome.as_dict()
        by_name = {check.name: check for check in outcome.checks}
        assert by_name["settings/down-0/row"].ok
        assert by_name["settings/down-1/row"].ok
        assert by_name["settings/down-2/row"].ok
        assert by_name["settings/down-3/row"].ok
        assert by_name["interpolation.order"].ok
        assert by_name["interpolation.row-2/ring"].ok
        assert by_name["interpolation.walk-ok"].ok
        assert by_name["interpolation.pane-excluded"].ok
        rows = host._interp_flyout.rows()
        assert tuple(type(row).__name__ for row in rows) == ("_SimpleRow",) * 5
        assert tuple(row.text for row in rows) == nav_scenarios.INTERPOLATION_OPTIONS
        assert host._interp_flyout._scroll_area.focusPolicy() == Qt.FocusPolicy.NoFocus
    finally:
        _cleanup_magnifier_host(host, controller, handle, interpolation)


def test_strong_focus_scroll_area_excluded_by_navigation_focus_predicate(qtbot, qapp):
    """A synthetic StrongFocus pane is never a probe/nav discovery target."""
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(360, 260)
    layout = QVBoxLayout(host)
    pane = QScrollArea()
    pane.setObjectName("strong_pane")
    pane.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    pane.setFixedHeight(120)
    pane.setWidget(QWidget())
    layout.addWidget(pane)
    button = Button("action", parent=host)
    layout.addWidget(button)
    host.show()
    qtbot.waitExposed(host)
    QApplication.setActiveWindow(host)
    qapp.processEvents()
    probe = NavProbe(qapp, host, Qt, QTest)
    probe.quiesce()
    try:
        assert accepts_navigation_focus(pane) is False
        assert is_scroll_pane(pane) is True
        assert LayoutMap(host, host).box(pane) is None
        assert pane not in NavMonkey(probe, root=host).discover_targets()
        assert probe.entry_of(host) is button
        report = probe.walk(host, probe.entry_of(host), budget=12)
        assert report.total == 1 and report.ok, report.summary()
    finally:
        host.close()


def test_strong_focus_pane_in_options_flyout_stays_out_of_walk(qtbot, qapp, monkeypatch):
    """Old StrongFocus options scroll area is excluded by the shared predicate."""
    host, controller, handle, interpolation = _build_magnifier_host(
        qtbot, qapp, monkeypatch
    )
    try:
        interpolation.show()
        for _ in range(20):
            qapp.processEvents()
        flyout = host._interp_flyout
        assert flyout is not None and flyout.isVisible()
        pane = flyout._scroll_area
        pane.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        qapp.processEvents()
        assert accepts_navigation_focus(pane) is False
        assert is_scroll_pane(pane) is True
        probe = NavProbe(qapp, host, Qt, QTest)
        probe.quiesce()
        assert pane not in NavMonkey(probe, root=host).discover_targets()
        report = probe.walk(flyout, probe.entry_of(flyout), budget=100)
        assert report.total == 5, report.summary()
        assert report.ok, report.summary()
    finally:
        _cleanup_magnifier_host(host, controller, handle, interpolation)
