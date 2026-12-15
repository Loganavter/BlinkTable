"""Glass HUD repaint must not be driven by QRhiWidget.frameSubmitted.

QRhiWidget::frameSubmitted is emitted from QWidgetRepaintManager::flush's
compose-status pass for every texture child on *every* top-level flush, not
only when the target rendered. Connecting the HUD display's update() to it
made every flush schedule another flush (measured 2026-12-16: one core at
~100% and a new Wayland SHM buffer per flush while the ZoomIndicator was
visible). The canvas marks registered displays dirty in its own update()
instead, so canvas render + HUD repaint share one backingstore flush.
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from engine.gpu.glass_panel import GlassPanelRegistry
from tabs.multi_compare.ui.canvas_widget import MultiCompareCanvasWidget
from ui.widgets.glass_hud.target_watch import watch_target


class _Display:
    def __init__(self) -> None:
        self.updates = 0
        self.source = None

    def set_source(self, source, key) -> None:
        self.source = (source, key)
        self.update()

    def update(self) -> None:
        self.updates += 1


class _Target(QWidget):
    frameSubmitted = Signal()
    glass_panels = GlassPanelRegistry()


class _Hud(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._target_widget = None
        self._display = _Display()

    def _debug_frame_submitted(self) -> None:  # pragma: no cover - debug only
        pass


def test_frame_submitted_does_not_repaint_glass_display(qapp):
    target = _Target()
    hud = _Hud()
    try:
        watch_target(hud, target)
        hud._display.updates = 0
        target.frameSubmitted.emit()
        assert hud._display.updates == 0
    finally:
        target.deleteLater()
        hud.deleteLater()


def test_registry_update_displays_tracks_register_and_unregister(qapp):
    registry = GlassPanelRegistry()
    display = _Display()
    registry.register_display(7, display)
    registry.update_displays()
    assert display.updates == 1
    registry.unregister(7)
    registry.update_displays()
    assert display.updates == 1


def test_canvas_update_marks_registered_glass_display_dirty(qapp):
    canvas = MultiCompareCanvasWidget()
    display = _Display()
    try:
        canvas.glass_panels.register_display(11, display)
        canvas.update()
        assert display.updates == 1
        canvas.glass_panels.unregister(11)
        canvas.update()
        assert display.updates == 1
    finally:
        canvas.deleteLater()
