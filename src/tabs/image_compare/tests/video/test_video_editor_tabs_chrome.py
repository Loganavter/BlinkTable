"""Video editor export tabs use toolkit TopTabHost (not QTabWidget)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel

from sli_ui_toolkit.managers import UiScale
from sli_ui_toolkit.widgets import TopTabHost

from tabs.image_compare.plugins.video_editor.dialog.shell import VideoEditorDialog


class _FakePresenter:
    main_controller = None


class _FakeExportController:
    store = None
    presenter = _FakePresenter()


def test_top_tab_host_api_matches_video_editor_usage(qapp):
    host = TopTabHost()
    host.setObjectName("VideoEditorTabs")

    pages = [QLabel(name) for name in ("standard", "manual", "output", "log")]
    for page, title in zip(pages, ("Standard", "Manual", "Output", "Log"), strict=True):
        host.addTab(page, title)

    assert host.objectName() == "VideoEditorTabs"
    assert host.count() == 4
    assert host.currentIndex() == 0
    assert host.indexOf(pages[3]) == 3

    host.setCurrentWidget(pages[3])
    assert host.currentIndex() == 3
    assert host.currentWidget() is pages[3]

    host.setTabText(1, "CLI")
    assert host.tabText(1) == "CLI"
    host.deleteLater()


def test_fit_content_button_hides_when_unavailable(qapp):
    """Nothing to uncrop means the control is gone, not just dimmed.

    The fit-content button used to stay visible but disabled (opacity 0.4)
    whenever the canvas never padded the frame. It must disappear and come
    back enabled, with the resolution row reflowing around it.
    """
    UiScale.get_instance().set_factor(1.0)
    dialog = VideoEditorDialog([], _FakeExportController(), None)
    try:
        dialog.show()
        QApplication.processEvents()
        button = dialog.btn_fit_content
        lock = dialog.btn_lock_ratio
        assert button.isVisible()

        dialog._on_fit_content_available_changed(False)
        QApplication.processEvents()
        assert not button.isVisible()
        assert not button.isEnabled()
        assert lock.isVisible()
        assert dialog.res_row.isVisible()

        dialog._on_fit_content_available_changed(True)
        QApplication.processEvents()
        assert button.isVisible()
        assert button.isEnabled()
    finally:
        if dialog.isVisible():
            dialog.close()
        QApplication.processEvents()
        UiScale.get_instance().set_factor(1.0)