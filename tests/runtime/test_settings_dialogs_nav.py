"""Regressions for Settings sidebar Down and CSD title-bar navigation.

Audit findings 6 and 7: the settings sidebar's ``down`` edge was ``consume``,
so Down from the last category dead-ended instead of reaching OK/Cancel; and
``decorate_dialog`` built ``_csd_title_bar`` without registering the title-bar
navigation region, leaving four CSD dialogs' window buttons unreachable by
keyboard.

Real dialogs, real ``QTest`` key presses and the process-wide
``NavigationManager`` throughout.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from core.nav_surfaces import refresh_surface, widget_owner_node, widget_region_id
from resources.translations import add_i18n_root
from sli_ui_toolkit.managers import NavigationManager


def _pump(rounds: int = 3) -> None:
    app = QApplication.instance()
    for _ in range(rounds):
        app.processEvents()


def _kbd_focus(widget: QWidget) -> None:
    widget.setFocus(NavigationManager.get_instance().current_focus_reason())
    _pump()


def _settings_dialog():
    add_i18n_root(Path(__file__).resolve().parents[2] / "src/plugins/settings/resources/i18n")
    from plugins.settings.dialog import SettingsDialog

    dialog = SettingsDialog(
        current_language="en",
        current_theme="dark",
        current_max_length=30,
        min_limit=1,
        max_limit=200,
        debug_mode_enabled=False,
        system_notifications_enabled=True,
        active_tab="image_compare",
    )
    dialog.show()
    _pump(6)
    return dialog


def test_settings_sidebar_down_reaches_action_bar(qapp):
    """Down from the last visible sidebar category lands in OK/Cancel."""
    dialog = _settings_dialog()
    try:
        refresh_surface(dialog)
        count = int(dialog.sidebar.count() or 0)
        assert count > 0
        last_button = dialog.sidebar.row_button(count - 1)
        assert last_button is not None
        assert widget_region_id(last_button) == "settings-sidebar"

        _kbd_focus(last_button)
        assert QApplication.focusWidget() is last_button
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Down)
        _pump()
        focused = QApplication.focusWidget()
        assert focused in (dialog.ok_button, dialog.cancel_button), (
            "Down from the last sidebar category must chain to the action bar, "
            f"got {type(focused).__name__}({focused.objectName()!r})"
        )
        assert widget_region_id(focused) == "settings-actions"
    finally:
        dialog.close()
        dialog.deleteLater()
        _pump()


def _find_action_dialog():
    from core.actions.types import ActionDescriptor
    from ui.actions.palette.dialog import FindActionDialog
    from ui.actions.registry import get_action_registry, reset_action_registry_for_tests

    reset_action_registry_for_tests()
    get_action_registry().register(
        ActionDescriptor(
            action_id="probe.titlebar.nav",
            label_key="menu.settings",
            run=lambda: None,
        )
    )
    return FindActionDialog(None, query="")


def _export_dialog():
    add_i18n_root(Path(__file__).resolve().parents[2] / "src/plugins/export/resources/i18n")
    from domain.types import Color
    from plugins.export.dialog import ExportDialog
    from plugins.export.models import ExportDialogState

    state = ExportDialogState(
        current_language="en",
        output_dir="/tmp",
        favorite_dir=None,
        last_format="PNG",
        quality=95,
        png_compress_level=9,
        fill_background=True,
        background_color=Color(255, 255, 255, 255),
        comment_text="",
        comment_keep_default=False,
        resolution_scale=1.0,
        virtual_canvas_active=True,
    )
    return ExportDialog(dialog_state=state, suggested_filename="out")


def _image_properties_dialog():
    from plugins.image_properties.dialog import ImagePropertiesDialog
    from plugins.image_properties.service import (
        ImageProperties,
        ImagePropertyRow,
        ImagePropertySection,
    )

    properties = ImageProperties(
        title="Properties",
        sections=(
            ImagePropertySection(
                "section_0",
                "Section 0",
                (ImagePropertyRow("row_0", "Name", "value_0.png"),),
            ),
        ),
    )
    return ImagePropertiesDialog(properties, current_language="en")


def _unclean_shutdown_dialog():
    from plugins.diagnostics.dialog import DiagnosticsDialog
    from plugins.diagnostics.report import DiagnosticsReport

    return DiagnosticsDialog(
        DiagnosticsReport(payload={"app": {"version": "test"}}, text="line\n" * 5),
        current_language="en",
    )


def _title_bar_button(bar: QWidget) -> QWidget:
    controls = [
        child
        for child in bar.findChildren(QWidget)
        if child.property("titlebarRole") in ("min", "max", "close")
    ]
    assert controls, "the CSD title bar has no window-control buttons"
    return controls[-1]


@pytest.mark.parametrize(
    "builder",
    (
        _find_action_dialog,
        _export_dialog,
        _image_properties_dialog,
        _unclean_shutdown_dialog,
    ),
    ids=(
        "FindActionDialog",
        "ExportDialog",
        "ImagePropertiesDialog",
        "UncleanShutdownDialog",
    ),
)
def test_csd_title_bar_navigable_and_down_enters_body(qapp, builder):
    """decorate_dialog registers the title bar and chains Down into the body."""
    dialog = builder()
    dialog.show()
    _pump(6)
    try:
        bar = getattr(dialog, "_csd_title_bar", None)
        assert bar is not None, "the dialog must be CSD-decorated"
        refresh_surface(dialog)
        assert widget_owner_node(bar) is not None, (
            "the CSD title bar has no canonical navigation region"
        )
        assert any(
            region.id == "title-bar"
            for node in NavigationManager.get_instance().layers
            if node.owner is dialog
            for region in node.regions
        ), "the dialog base surface has no title-bar region"

        button = _title_bar_button(bar)
        _kbd_focus(button)
        assert QApplication.focusWidget() is button
        QTest.keyClick(button, Qt.Key.Key_Down)
        _pump()
        focused = QApplication.focusWidget()
        assert focused is not None and focused is not button
        assert not bar.isAncestorOf(focused), (
            "Down from the title bar must leave the bar into a body control"
        )
        assert widget_owner_node(focused) is not None, (
            "Down from the title bar landed on an orphan"
        )
    finally:
        dialog.close()
        dialog.deleteLater()
        _pump()
