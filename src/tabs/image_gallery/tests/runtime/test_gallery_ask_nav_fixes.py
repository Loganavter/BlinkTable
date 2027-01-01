"""Regression tests for gallery grid scroll-pane ownership and Ask AI flyout layers.

Falsification: before the fix ``grid_navigation_rows`` appended the scroll pane
as the last chained row with a caret that always focused the first card, so
walking Down from the bottom card landed on the pane and the next Down looped
to the top card. ``AskAiFlyout`` also declared a priority-40 base region on the
host root in addition to its canonical popup layer, duplicating the same
controls across two live canonical nodes.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from core.nav_surfaces import (
    undeclare,
    widget_owner_node,
    widget_region_id,
)
from tabs.image_gallery.models import GalleryItem
from tabs.image_gallery.services import ask_log
from tabs.image_gallery.services.ask_context import AskScope
from tabs.image_gallery.ui import ask_nav
from tabs.image_gallery.ui.grid_view.nav_section import declare_grid_navigation
from tabs.image_gallery.widget import ImageGalleryWidget

_SCOPE_PATH = Path("/gallery/nav_fix.png")


@pytest.fixture(autouse=True)
def _isolated_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("IMGSLI_PROJECT_CACHE", str(tmp_path / "cache"))
    return tmp_path


def _shown_widget(qtbot, n: int = 20) -> tuple[ImageGalleryWidget, object, list[GalleryItem]]:
    w = ImageGalleryWidget()
    qtbot.addWidget(w)
    w.resize(1000, 700)
    w.show()
    qtbot.waitExposed(w)
    items = [
        GalleryItem(path=Path(f"/gallery/navfix{i}.png"), mtime_ns=i + 1)
        for i in range(n)
    ]
    w.rebuild_grid(items)
    QTest.qWait(20)
    return w, w._grid_view, items


def _anchor(qtbot) -> QWidget:
    anchor = QWidget()
    qtbot.addWidget(anchor)
    anchor.resize(160, 90)
    anchor.show()
    qtbot.waitExposed(anchor)
    return anchor


def _focused(widget):
    try:
        return widget.focusWidget() or QApplication.focusWidget()
    except Exception:
        return QApplication.focusWidget()


def test_grid_scroll_pane_owns_control_without_bechaining_cards(qtbot) -> None:
    w, gv, items = _shown_widget(qtbot, 20)
    handle = declare_grid_navigation(gv)
    try:
        assert widget_owner_node(gv.scroll_area) is not None
        first = gv.card_for(items[0].path)
        last = gv.card_for(items[-1].path)
        assert first is not None and last is not None

        # Explicit focus on the scroll pane keeps its caret semantics:
        # Down reaches the last card, Up reaches the first card.
        gv.scroll_area.setFocus(Qt.FocusReason.MouseFocusReason)
        QTest.qWait(10)
        QTest.keyClick(gv.scroll_area, Qt.Key.Key_Down)
        QTest.qWait(20)
        assert gv.focused_card() is last

        gv.scroll_area.setFocus(Qt.FocusReason.MouseFocusReason)
        QTest.qWait(10)
        QTest.keyClick(gv.scroll_area, Qt.Key.Key_Up)
        QTest.qWait(20)
        assert gv.focused_card() is first

        # Walking Down from the bottom card must never land on the scroll pane
        # and must never loop back to the first card.
        assert gv.focus_card(last)
        QTest.keyClick(last, Qt.Key.Key_Down)
        QTest.qWait(20)
        focused = _focused(w)
        assert focused is not gv.scroll_area
        assert gv.focused_card() is not first
        assert gv.focused_card() is last
        assert focused is last
    finally:
        scroll_handle = getattr(gv, "_nav_scroll_section", None)
        if scroll_handle is not None:
            scroll_handle.unregister()
        handle.unregister()
        undeclare(gv)


def test_flyout_canonical_layer_owns_question_field_and_escape_restores(qtbot) -> None:
    ask_log.append_answer(
        scope_kind="selection",
        scope_label="Selection",
        paths=[str(_SCOPE_PATH)],
        question="question 0",
        answer="answer 0",
        model="openai/gpt-4o",
        base_url="https://api.example.test/v1",
        cache_hit=False,
    )
    widget = _shown_widget(qtbot, 6)[0]
    from tabs.host_helpers import declare_container_navigation

    toolbar_handle = declare_container_navigation(
        widget, lambda: [widget.toolbar, widget.stats_strip], tag="image-gallery"
    )
    grid_handle = declare_grid_navigation(widget._grid_view)
    scope = AskScope(kind="selection", paths=(_SCOPE_PATH,), label="Selection")
    anchor = _anchor(qtbot)
    widget.open_ask_ai(anchor, scope)
    flyout = widget._ensure_ask_ai_flyout()
    qtbot.waitUntil(lambda: flyout.isVisible(), timeout=5000)
    qtbot.wait(350)
    surface = widget._ask_ai_surface
    assert surface is not None

    assert widget_region_id(flyout) == "ask-rows"
    assert widget_owner_node(surface._edit) is not None
    assert widget_region_id(surface._edit) == "ask-rows"
    assert widget_region_id(surface.question_row) == "ask-rows"
    assert widget_region_id(surface.history_row_buttons()[0]) == "ask-rows"

    QApplication.setActiveWindow(widget)
    surface._edit.setFocus(Qt.FocusReason.OtherFocusReason)
    QTest.qWait(10)
    QTest.keyClick(surface._edit, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not flyout.isVisible(), timeout=5000)
    from sli_ui_toolkit.managers import NavigationManager

    assert not any(
        node.owner is flyout for node in NavigationManager.get_instance().layers
    )
    assert widget_region_id(flyout) != "ask-rows"
    assert widget_region_id(widget._ask_ai_sidebar) != "gallery-ask"
    restored = _focused(widget)
    assert restored is not None
    assert not flyout.isAncestorOf(restored)
    QTest.keyClick(restored, Qt.Key.Key_Down)
    QTest.qWait(20)
    landed = QApplication.focusWidget()
    assert widget_region_id(landed) == "image-gallery-grid"
    assert (
        widget._grid_view.focused_card() is not None
        or widget._grid_view.focused_header() is not None
    )

    widget.set_ask_sidebar_visible(True)
    sidebar = widget._ask_ai_sidebar
    assert sidebar is not None and sidebar.isVisible()
    assert widget_region_id(sidebar) == "gallery-ask"
    assert widget_region_id(sidebar._close_btn) == "gallery-ask"
    assert widget_region_id(widget._ask_ai_surface._edit) == "gallery-ask"
    widget.set_ask_sidebar_visible(False)
    scroll_handle = getattr(widget._grid_view, "_nav_scroll_section", None)
    if scroll_handle is not None:
        scroll_handle.unregister()
    toolbar_handle.unregister()
    grid_handle.unregister()
    undeclare(widget._grid_view)


def test_scroll_region_declared_before_page_is_shown(qtbot) -> None:
    """Real activation order declares nav regions before the page is visible.

    ``ImageGalleryTab.on_activated`` calls ``_register_nav_section`` on the
    page switch before ``scroll_area.isVisible()`` becomes True, so gating the
    scroll region on visibility dropped it for the whole session.
    """
    w = ImageGalleryWidget()
    qtbot.addWidget(w)
    w.resize(1000, 700)
    items = [
        GalleryItem(path=Path(f"/gallery/late_show{i}.png"), mtime_ns=i + 1)
        for i in range(20)
    ]
    w.rebuild_grid(items)
    gv = w._grid_view
    assert not gv.scroll_area.isVisible()

    handle = declare_grid_navigation(gv)
    try:
        assert gv._nav_scroll_section is not None

        w.show()
        qtbot.waitExposed(w)
        QTest.qWait(20)
        assert widget_owner_node(gv.scroll_area) is not None
        assert widget_region_id(gv.scroll_area) == "image-gallery-grid-scroll"
        first = gv.card_for(items[0].path)
        last = gv.card_for(items[-1].path)
        assert first is not None and last is not None

        gv.scroll_area.setFocus(Qt.FocusReason.MouseFocusReason)
        QTest.qWait(10)
        QTest.keyClick(gv.scroll_area, Qt.Key.Key_Down)
        QTest.qWait(20)
        assert gv.focused_card() is last

        gv.scroll_area.setFocus(Qt.FocusReason.MouseFocusReason)
        QTest.qWait(10)
        QTest.keyClick(gv.scroll_area, Qt.Key.Key_Up)
        QTest.qWait(20)
        assert gv.focused_card() is first
    finally:
        scroll_handle = getattr(gv, "_nav_scroll_section", None)
        if scroll_handle is not None:
            scroll_handle.unregister()
        handle.unregister()
        undeclare(gv)
