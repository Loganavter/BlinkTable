"""The MC canvas marks registered glass HUD displays dirty in its own update()."""

from __future__ import annotations

from tabs.multi_compare.ui.canvas_widget import MultiCompareCanvasWidget


class _Display:
    def __init__(self) -> None:
        self.updates = 0

    def update(self) -> None:
        self.updates += 1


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
