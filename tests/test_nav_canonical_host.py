"""Focused canonical host declaration tests (dialogs, escape, shell order)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from sli_ui_toolkit.managers import NavigationManager


def _qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_message_dialog_declares_title_then_body_and_escape_rejects(qtbot):
    from core.nav_surfaces import iter_node_controls
    from shared_toolkit.ui.message_dialog import AppMessageDialog, MessageKind

    dialog = AppMessageDialog(
        None,
        kind=MessageKind.WARNING,
        title="Watch out",
        text="Something happened.",
        checkbox_text="Remember",
        cancel_text="Cancel",
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)

    layers = list(NavigationManager.get_instance().layers)
    node = next(node for node in layers if node.owner is dialog)
    region_ids = [region.id for region in node.regions]
    assert region_ids == ["title-bar", "message"], region_ids
    controls = [c.widget for _r, c in iter_node_controls(node)]
    assert dialog._ok_button in controls
    assert dialog._checkbox in controls

    dialog._checkbox.setFocus(Qt.FocusReason.OtherFocusReason)
    qtbot.waitUntil(lambda: QApplication.focusWidget() is dialog._checkbox, timeout=2000)
    qtbot.keyClick(dialog._checkbox, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=2000)


def test_dialog_rows_walk_with_canonical_regions(qtbot):
    from shared_toolkit.ui.text_input_dialog import AppTextInputDialog

    dialog = AppTextInputDialog(None, title="Rename", prompt="New name", text="old")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog._line_edit.setFocus(Qt.FocusReason.OtherFocusReason)
    qtbot.waitUntil(
        lambda: QApplication.focusWidget() is dialog._line_edit, timeout=2000
    )
    qtbot.keyClick(dialog._line_edit, Qt.Key.Key_Down)
    qtbot.waitUntil(
        lambda: QApplication.focusWidget() in (dialog._cancel_button, dialog._ok_button),
        timeout=2000,
    )
