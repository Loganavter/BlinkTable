"""In-window row drags drive Multi Compare's live drop overlay."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QPoint, QPointF, QRect

from tabs.multi_compare.models import CompareSlot, LeafNode, MultiCompareState
from tabs.multi_compare.scene.store import reduce as mc_reduce
from tabs.multi_compare.ui import drag_drop


class _Store:
    def __init__(self):
        self.state = MultiCompareState(
            slots=[CompareSlot(id=1, path=Path("/tmp/a.png"), label="a")],
            root=LeafNode(1),
        )
        self.dispatched: list = []

    def dispatch(self, action):
        self.dispatched.append(action)
        self.state = mc_reduce(self.state, action)


class _Canvas:
    def __init__(self):
        self.resolve_calls: list[QPoint] = []

    def mapFrom(self, _widget, pos):
        return pos - QPoint(0, 100)

    def compute_drop_target(self, pos, include_center=False):
        self.resolve_calls.append(pos)
        return ((0,), "left", False, None)


class _Widget:
    def __init__(self):
        self.store = _Store()
        self.canvas = _Canvas()
        self._visible = True
        self.emitted: list = []

    @property
    def state(self):
        return self.store.state

    @property
    def images_dropped(self):
        return SimpleNamespace(emit=lambda *args: self.emitted.append(args))

    def isVisible(self):
        return self._visible

    def rect(self):
        return QRect(0, 0, 400, 300)

    def mapFromGlobal(self, point):
        return point - QPoint(100, 50)


def _png(tmp_path: Path) -> Path:
    path = tmp_path / "a.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    return path


def test_in_window_drag_preview_sets_and_clears_the_live_overlay(tmp_path):
    widget = _Widget()
    assert drag_drop.in_window_drop_accepts(
        widget, {"paths": [_png(tmp_path)]}
    ) is True

    drag_drop.update_in_window_drop_preview(widget, QPointF(210, 270))

    assert widget.canvas.resolve_calls == [QPoint(110, 120)]
    assert widget.state.drag_active is True
    assert widget.state.drag_target_path == (0,)
    assert widget.state.drag_target_side == "left"
    assert widget.state.drag_target_root is False

    drag_drop.clear_in_window_drop_preview(widget)
    assert widget.state.drag_active is False


def test_in_window_drop_accepts_rejects_non_images_and_hidden_widget(tmp_path):
    widget = _Widget()
    txt = tmp_path / "b.txt"
    txt.write_text("nope")
    assert drag_drop.in_window_drop_accepts(widget, {"paths": [txt]}) is False
    assert drag_drop.in_window_drop_accepts(widget, {"paths": []}) is False
    assert drag_drop.in_window_drop_accepts(widget, None) is False
    widget._visible = False
    assert drag_drop.in_window_drop_accepts(
        widget, {"paths": [_png(tmp_path)]}
    ) is False


def test_in_window_drop_finalizes_at_cursor_and_emits_images_dropped(tmp_path):
    widget = _Widget()
    real = _png(tmp_path)
    missing = tmp_path / "gone.png"
    txt = tmp_path / "c.txt"
    txt.write_text("nope")
    drag_drop.update_in_window_drop_preview(widget, QPointF(210, 270))

    drag_drop.finish_in_window_drop(
        widget,
        {"paths": [real, missing, txt]},
        QPointF(210, 270),
    )

    assert widget.state.drag_active is False
    assert widget.emitted == [
        ([real], ((0,), False), "left"),
    ]


def test_multi_compare_widget_registers_as_in_window_drop_target(qapp, monkeypatch):
    from sli_ui_toolkit.config import configure_toolkit
    from tabs.multi_compare import widget as widget_mod

    svc = SimpleNamespace(
        registered=[], unregistered=[],
        register_drop_target=lambda target: svc.registered.append(target),
        unregister_drop_target=lambda target: svc.unregistered.append(target),
    )
    configure_toolkit(dragdrop_service_getter=lambda: svc)
    widget = widget_mod.MultiCompareWidget()
    try:
        assert svc.registered == [widget]
        calls: list = []
        monkeypatch.setattr(
            drag_drop,
            "in_window_drop_accepts",
            lambda _w, payload: calls.append(("accept", payload)) or payload,
        )
        monkeypatch.setattr(
            drag_drop,
            "update_in_window_drop_preview",
            lambda w, pos: calls.append(("preview", w, pos)),
        )
        monkeypatch.setattr(
            drag_drop,
            "clear_in_window_drop_preview",
            lambda w: calls.append(("clear", w)),
        )
        monkeypatch.setattr(
            drag_drop,
            "finish_in_window_drop",
            lambda w, p, pos: calls.append(("finish", w, p, pos)),
        )
        payload = {"paths": [Path("/tmp/a.png")]}
        assert widget.can_accept_drop(payload) is payload
        widget.update_drop_indicator(QPointF(1, 2))
        widget.clear_drop_indicator()
        widget.handle_drop(payload, QPointF(3, 4))
        assert calls == [
            ("accept", payload),
            ("preview", widget, QPointF(1, 2)),
            ("clear", widget),
            ("finish", widget, payload, QPointF(3, 4)),
        ]
        widget._on_destroyed_drop_target()
        assert svc.unregistered == [widget]
    finally:
        widget.deleteLater()


def test_drag_overlay_hint_elides_for_narrow_side_zone(qapp):
    from PySide6.QtGui import QFontMetrics
    from sli_ui_toolkit.managers import ui_font

    from tabs.multi_compare.scene.passes.drag_overlay import DragDropOverlaySource

    source = DragDropOverlaySource()
    font = ui_font(pixel_size=12, bold=True)
    hint = source._fit_hint_text(font, "Drop image here", 72)
    assert hint
    assert hint != "Drop image here"
    assert QFontMetrics(font).horizontalAdvance(hint) <= 72
    assert source._fit_hint_text(font, "Drop image here", 400) == "Drop image here"
    assert source._fit_hint_text(font, "Drop image here", 0) == ""
