"""Closing the video editor hides it for reuse; dispose() tears it down safely.

Owner traceback (2026-10-28)::

    Error calling Python override of QDialog::closeEvent()
    shell.closeEvent -> presenter.cleanup -> SettleGate.cancel
      -> self._timer.stop()
    RuntimeError: libshiboken: Internal C++ object (PySide6.QtCore.QTimer)
    already deleted

Mechanism: the coordinators own ``SettleGate``s parented to the presenter
(``timer_parent=self`` in ``VideoEditorPresenter``), and a gate owns its
``QTimer`` as a QObject child. ``presenter.cleanup()`` and the
``view.destroyed`` handler (``_on_view_destroyed``) both end with
``deleteLater()`` on that presenter, so once Qt processes the deletion the
presenter's children - the gates and their timers - are gone while the Python
wrappers still answer attribute lookups. A later teardown re-entry
(``closeEvent`` after the presenter already tore itself down) then calls into
dead C++ objects.

Lifecycle contract (2026-12-19): closing the window only hides it and keeps
the same recording's presenter/timeline/GPU strip alive for instant reuse;
the plugin calls ``dispose()`` when a different recording replaces it.
``dispose()`` must still clean up safely even when the presenter's C++ object
is already gone.
"""

from __future__ import annotations

import shiboken6
import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from sli_ui_toolkit.managers import UiScale
from tabs.image_compare.plugins.video_editor.dialog.shell import VideoEditorDialog


class _FakePresenter:
    main_controller = None


class _FakeExportController:
    store = None
    presenter = _FakePresenter()


@pytest.fixture(autouse=True)
def _scale_one(qapp):
    UiScale.get_instance().set_factor(1.0)
    yield
    UiScale.get_instance().set_factor(1.0)


def _open_editor(qapp) -> VideoEditorDialog:
    dialog = VideoEditorDialog([], _FakeExportController(), None)
    dialog.show()
    for _ in range(4):
        qapp.processEvents()
    return dialog


def _flush_deferred_deletes(qapp) -> None:
    qapp.processEvents()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()


def _destroy(dialog) -> None:
    try:
        if shiboken6.isValid(dialog):
            dialog.dispose()
    except RuntimeError:
        pass
    _flush_deferred_deletes(QApplication.instance())


def _kill_presenter(dialog) -> None:
    """Reach the field state: presenter (and its child timers) C++-deleted."""
    presenter = dialog.presenter
    shiboken6.delete(presenter)
    # Sanity: this is the state the crash needs - not a mock of it.
    assert not shiboken6.isValid(presenter)


def test_close_event_survives_a_presenter_that_already_tore_down(qapp):
    """``closeEvent`` hides without re-entering a dead presenter."""
    from PySide6.QtGui import QCloseEvent

    dialog = _open_editor(qapp)
    try:
        _kill_presenter(dialog)

        dialog.closeEvent(QCloseEvent())  # pre-fix: RuntimeError from cancel()
        assert not dialog.isVisible()
    finally:
        _destroy(dialog)


def test_close_hides_and_keeps_presenter_for_reuse(qapp):
    dialog = _open_editor(qapp)
    presenter = dialog.presenter
    timeline = dialog.timeline
    try:
        assert dialog.isVisible()
        dialog.close()
        for _ in range(3):
            qapp.processEvents()

        assert shiboken6.isValid(dialog)
        assert not dialog.isVisible()
        assert shiboken6.isValid(presenter)
        assert shiboken6.isValid(timeline)
        assert dialog.can_reuse_for(dialog.snapshots, dialog.export_controller)

        dialog.show()
        for _ in range(3):
            qapp.processEvents()
        assert dialog.isVisible()
        assert dialog.presenter is presenter
        assert dialog.timeline is timeline
    finally:
        _destroy(dialog)


def test_dispose_tears_the_presenter_down_and_deletes_the_dialog(qapp):
    dialog = _open_editor(qapp)
    presenter = dialog.presenter
    try:
        dialog.dispose()
        for _ in range(4):
            _flush_deferred_deletes(qapp)

        # The explicit teardown path still cleans the presenter + dialog.
        assert not shiboken6.isValid(presenter)
        assert not shiboken6.isValid(dialog)
    finally:
        _destroy(dialog)


def test_can_reuse_for_requires_the_same_recording_and_controller(qapp):
    dialog = _open_editor(qapp)
    try:
        assert dialog.can_reuse_for(dialog.snapshots, dialog.export_controller)
        assert not dialog.can_reuse_for([], dialog.export_controller)
        assert not dialog.can_reuse_for(dialog.snapshots, object())
    finally:
        _destroy(dialog)


class _Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def disconnect(self, slot):
        if slot in self.slots:
            self.slots.remove(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class _FakeEditorDialog:
    def __init__(self, snapshots, export_controller, main_window_app, parent=None):
        self.snapshots = snapshots
        self.export_controller = export_controller
        self.destroyed = _Signal()
        self.readyToShow = _Signal()
        self.disposed = False
        self.contributed = 0

    def can_reuse_for(self, snapshots, export_controller):
        return self.snapshots is snapshots and self.export_controller is export_controller

    def isMinimized(self):
        return False

    def _contribute_find_actions(self):
        self.contributed += 1

    def show(self):
        pass

    def raise_(self):
        pass

    def activateWindow(self):
        pass

    def dispose(self):
        self.disposed = True
        self.destroyed.emit(self)


def test_plugin_reuses_hidden_editor_and_retires_it_for_new_recording(qapp, monkeypatch):
    from tabs.image_compare.plugins.video_editor import plugin as plugin_module

    monkeypatch.setattr(plugin_module, "VideoEditorDialog", _FakeEditorDialog)
    plugin = plugin_module.VideoEditorPlugin()
    snaps1, exp1 = [object()], object()
    snaps2, exp2 = [object()], object()

    plugin.open_editor(snaps1, exp1, None)
    first = plugin._editor_dialog
    assert first is not None
    plugin.open_editor(snaps1, exp1, None)
    assert plugin._editor_dialog is first
    assert first.disposed is False

    plugin.open_editor(snaps2, exp2, None)
    second = plugin._editor_dialog
    assert first.disposed is True
    assert second is not first
    # A late destroyed() from the retired dialog must not clear the new one.
    first.destroyed.emit(first)
    assert plugin._editor_dialog is second
