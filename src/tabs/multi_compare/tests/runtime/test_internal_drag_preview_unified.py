"""Multi Compare slot drag preview comes from the shared image ghost center."""

from __future__ import annotations

from types import SimpleNamespace

from PIL import Image
from PySide6.QtCore import QPoint, QRect, Qt

from tabs.multi_compare.canvas import interaction as canvas_interaction
from tabs.multi_compare.models import CompareSlot, LeafNode, MultiCompareState
from ui.widgets.image_ghost_center import IMAGE_GHOST_EDGE


class _DragRecorder:
    instances: list["_DragRecorder"] = []

    def __init__(self, parent):
        self.parent = parent
        self.mime = None
        self.pixmap = None
        self.hotspot = None
        self.exec_action = None
        _DragRecorder.instances.append(self)

    def setMimeData(self, mime):
        self.mime = mime

    def setPixmap(self, pixmap):
        self.pixmap = pixmap

    def setHotSpot(self, point):
        self.hotspot = point

    def exec(self, action):
        self.exec_action = action
        return Qt.DropAction.IgnoreAction


def test_slot_drag_preview_uses_unified_edge_and_center_hotspot(
    qapp, tmp_path, monkeypatch
):
    path = tmp_path / "slot.png"
    path.write_bytes(b"placeholder")
    leaf = LeafNode(1)
    state = MultiCompareState(
        slots=[CompareSlot(id=1, path=path, label="A")],
        root=leaf,
    )
    widget = SimpleNamespace(
        state=state,
        _leaf_rects=lambda: [(leaf, QRect(0, 0, 200, 200))],
    )
    _DragRecorder.instances = []
    monkeypatch.setattr(canvas_interaction, "QDrag", _DragRecorder)
    monkeypatch.setattr(
        canvas_interaction,
        "_source_for",
        lambda _widget, _slot: Image.new("RGB", (400, 300), (255, 0, 0)),
    )

    canvas_interaction.start_internal_drag(widget, 1)

    drag = _DragRecorder.instances[-1]
    assert drag.exec_action == Qt.DropAction.MoveAction
    assert drag.pixmap is not None and not drag.pixmap.isNull()
    assert (drag.pixmap.width(), drag.pixmap.height()) == (IMAGE_GHOST_EDGE, 84)
    assert drag.hotspot == QPoint(IMAGE_GHOST_EDGE // 2, 42)
