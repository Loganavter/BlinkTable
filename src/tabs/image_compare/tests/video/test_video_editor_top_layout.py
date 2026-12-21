"""Video editor top-row layout: preview vs settings panel."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from sli_ui_toolkit.managers import UiScale

from tabs.image_compare.plugins.video_editor.dialog.tab_cursor import (
    VideoEditorTopTabHost,
)
from tabs.image_compare.plugins.video_editor.layout_geometry import (
    MIN_VIDEO_EDITOR_PREVIEW_WIDTH_PX,
    MIN_VIDEO_EDITOR_SETTINGS_WIDTH_PX,
    VIDEO_EDITOR_TOP_HORIZONTAL_SPACING_PX,
    VIDEO_EDITOR_TOP_MARGIN_PX,
    compute_minimum_dialog_width,
    compute_settings_panel_width,
)


@pytest.fixture(autouse=True)
def _scale_one():
    """The expectations below are design px; pin factor 1.0 (scaled == design)."""
    UiScale.get_instance().set_factor(1.0)
    yield
    UiScale.get_instance().set_factor(1.0)


def test_minimum_dialog_width_tracks_settings_width():
    settings_width = 430
    required = compute_minimum_dialog_width(settings_width)
    assert required == (
        VIDEO_EDITOR_TOP_MARGIN_PX
        + MIN_VIDEO_EDITOR_PREVIEW_WIDTH_PX
        + VIDEO_EDITOR_TOP_HORIZONTAL_SPACING_PX
        + settings_width
    )


def test_compute_settings_panel_width_uses_widest_section():
    dialog = SimpleNamespace(
        settings_static_container=SimpleNamespace(
            ensurePolished=lambda: None,
            adjustSize=lambda: None,
            sizeHint=lambda: SimpleNamespace(width=lambda: 360),
        ),
        tabs=SimpleNamespace(
            ensurePolished=lambda: None,
            count=lambda: 1,
            widget=lambda _index: SimpleNamespace(
                ensurePolished=lambda: None,
                adjustSize=lambda: None,
                sizeHint=lambda: SimpleNamespace(width=lambda: 510),
                findChild=lambda *_a, **_k: None,
            ),
            tabBar=lambda: SimpleNamespace(
                ensurePolished=lambda: None,
                sizeHint=lambda: SimpleNamespace(width=lambda: 320),
            ),
            parentWidget=lambda: None,
        ),
        btn_export=SimpleNamespace(
            ensurePolished=lambda: None,
            adjustSize=lambda: None,
            sizeHint=lambda: SimpleNamespace(width=lambda: 280),
        ),
    )

    # Page content 510 + content_layout margins (12+12); tab strip 320+24 loses.
    assert compute_settings_panel_width(dialog) == 534
    assert compute_minimum_dialog_width(534) >= MIN_VIDEO_EDITOR_SETTINGS_WIDTH_PX

def test_compute_settings_panel_width_includes_tab_parent_margins():
    from tabs.image_compare.plugins.video_editor.layout_geometry import (
        VIDEO_EDITOR_TABS_CONTENT_H_MARGINS_PX,
    )

    dialog = SimpleNamespace(
        settings_static_container=SimpleNamespace(
            ensurePolished=lambda: None,
            adjustSize=lambda: None,
            sizeHint=lambda: SimpleNamespace(width=lambda: 200),
        ),
        tabs=SimpleNamespace(
            ensurePolished=lambda: None,
            count=lambda: 0,
            widget=lambda _index: None,
            tabBar=lambda: SimpleNamespace(
                ensurePolished=lambda: None,
                sizeHint=lambda: SimpleNamespace(width=lambda: 400),
            ),
            parentWidget=lambda: None,
        ),
        btn_export=SimpleNamespace(
            ensurePolished=lambda: None,
            adjustSize=lambda: None,
            sizeHint=lambda: SimpleNamespace(width=lambda: 100),
        ),
    )

    assert compute_settings_panel_width(dialog) == (
        400 + VIDEO_EDITOR_TABS_CONTENT_H_MARGINS_PX
    )


def test_tab_host_chrome_insets_are_budgeted(qapp):
    """The panel budget must leave the bar its full required width.

    A real host takes one chrome pixel on each side out of the width the
    panel gives it. When the tab labels — not a page — set the width, leaving
    those two pixels out of the budget made the bar two pixels narrower than
    its strip, so the toolkit offered a horizontal scrollbar for tabs that
    fit (measured offscreen before the fix).
    """
    host = VideoEditorTopTabHost()
    # Labels are sized so required_width sits between the 350 px minimum and
    # the 650 px maximum panel budget on every host font: the font-less
    # offscreen platform paints every glyph ~12 px wide, which pushes the
    # full production labels past the cap and hides the chrome-budget rule.
    for label in (
        "Standard",
        "Manual CLI",
        "Output set",
        "Log View",
    ):
        host.addTab(QLabel("x"), label)
    outer = QWidget()
    outer_layout = QVBoxLayout(outer)
    outer_layout.setContentsMargins(12, 0, 12, 0)
    outer_layout.addWidget(host)

    class _Dialog:
        pass

    dialog = _Dialog()
    dialog.tabs = host
    dialog.settings_static_container = None
    dialog.btn_export = None

    budget = compute_settings_panel_width(dialog)
    host_margins = host.layout().contentsMargins()
    bar_width = budget - 24 - host_margins.left() - host_margins.right()
    assert bar_width >= host.tab_bar.required_width()

    outer.deleteLater()