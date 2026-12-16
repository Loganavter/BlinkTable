"""Gallery card drag: source card dims through the shared ghost center."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

from tabs.image_gallery.ui.grid_view.drag_source import maybe_start_card_drag
from ui.widgets.image_ghost_center import IMAGE_GHOST_SOURCE_OPACITY


def test_maybe_start_card_drag_dims_card_during_exec(qapp):
    card = QWidget()
    seen: dict[str, object] = {}

    class _Drag:
        def exec(self, action):
            effect = card.graphicsEffect()
            seen["effect"] = effect
            seen["opacity"] = (
                effect.opacity() if isinstance(effect, QGraphicsOpacityEffect) else None
            )
            return 0

    class _View:
        def build_card_drag(self, _card, _pos):
            return _Drag()

        def clear_card_press(self):
            seen["cleared"] = True

    try:
        assert maybe_start_card_drag(_View(), card, QPoint(10, 10)) is True
        assert isinstance(seen["effect"], QGraphicsOpacityEffect)
        assert seen["opacity"] == pytest.approx(IMAGE_GHOST_SOURCE_OPACITY)
        assert seen["cleared"] is True
        assert card.graphicsEffect() is None
    finally:
        card.deleteLater()
