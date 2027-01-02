"""Keyboard navigation in the session picker (Phase 3 of the keyboard plan).

Two layers:
- direct unit checks of the navigation helpers, and
- end-to-end checks that push *real* Qt key events through the widget tree
  (focused card → event filters → handlers), because the cards live inside a
  QAbstractScrollArea whose viewport event filter would otherwise swallow
  arrow keys before the page/panel handlers ever run.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from services.io.recent_projects import RecentProjectRecord, VIEW_GRID
from tabs.session_picker.recent.panel import RecentProjectsPanel
from tabs.session_picker.widget import SessionPickerWidget

_PANEL = "tabs.session_picker.recent.panel"


def _tr(key: str, default: str = "", *args, **kwargs) -> str:
    return default or key


class _PickerSession:
    def __init__(self) -> None:
        self.id = "picker-session"


class _Context:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self._session = _PickerSession()

    def _tr(self, key: str, default: str = "") -> str:
        return default or key

    def call_service(self, name: str, *args, **kwargs):
        self.calls.append((name, args, kwargs))
        if name == "list_session_blueprints":
            return ()
        return None

    def get_active_session(self):
        return self._session


def _records(tmp_path, n: int = 4) -> list[RecentProjectRecord]:
    out: list[RecentProjectRecord] = []
    for i in range(n):
        path = tmp_path / f"kb{i}.imgsli"
        path.write_text("{}")
        out.append(
            RecentProjectRecord(
                path=str(path),
                display_name=f"kb{i}",
                opened_at="2026-01-01T00:00:00+00:00",
                session_types=("image_compare",),
            )
        )
    return out


def _build_page_with_recent(qapp, tmp_path, monkeypatch, n=4):
    """SessionPickerWidget whose recent shelf is populated with ``n`` records."""
    records = _records(tmp_path, n)
    monkeypatch.setattr(f"{_PANEL}.list_recent_projects", lambda **kwargs: list(records))
    monkeypatch.setattr(
        f"{_PANEL}.sort_recent_projects",
        lambda recs, **kwargs: list(recs),
    )
    monkeypatch.setattr(f"{_PANEL}.get_recent_view_mode", lambda **kwargs: VIEW_GRID)
    widget = SessionPickerWidget(context=_Context())
    widget.show()
    QTest.qWait(60)
    widget._recent_panel._items._grid_columns = 2
    return widget, records


def _open_calls(widget):
    return [
        c for c in widget._context.calls if c[0] == "replace_workspace_session"
    ]


# --- create-cards: real key events --------------------------------------


def test_create_card_arrows_move_focus_via_real_key_events(qapp, monkeypatch):
    from core.navigation import NavigationManager
    from core.nav_surfaces import undeclare
    from core.navigation_sections import register_picker_page_surface

    widget = SessionPickerWidget(context=_Context())
    widget.show()
    QTest.qWait(50)
    entries = widget._card_entries()
    assert len(entries) >= 2

    NavigationManager.get_instance()
    register_picker_page_surface(widget, root=widget.window() or widget)
    try:
        entries[0][1].setFocus(Qt.FocusReason.OtherFocusReason)
        QTest.qWait(20)
        QTest.keyClick(entries[0][1], Qt.Key.Key_Down)
        QTest.qWait(20)
        assert QApplication.focusWidget() is entries[1][1]

        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Up)
        QTest.qWait(20)
        assert QApplication.focusWidget() is entries[0][1]
    finally:
        undeclare(widget)
        if widget._recent_panel is not None:
            undeclare(widget._recent_panel._header)
            undeclare(widget._recent_panel._items)
        NavigationManager._instance = None
        widget.close()
        widget.deleteLater()


def test_create_card_enter_creates_via_real_key_event(qapp, monkeypatch):
    widget = SessionPickerWidget(context=_Context())
    widget.show()
    QTest.qWait(50)
    entries = widget._card_entries()
    assert entries

    # Focus the second card directly
    entries[1][1].setFocus(Qt.FocusReason.OtherFocusReason)
    QTest.qWait(20)
    QTest.keyClick(entries[1][1], Qt.Key.Key_Return)
    # Create cards use DEFER_CLICK_AWAIT_RIPPLE (~280 ms) before `clicked`.
    QTest.qWait(400)

    replace = _open_calls(widget)
    assert replace
    assert replace[0][1][0] == entries[1][0]
    widget.close()
    widget.deleteLater()


# --- recent shelf: real key events --------------------------------------


def test_recent_arrows_move_focus_via_real_key_events(
    qapp, tmp_path, monkeypatch
):
    from core.nav_surfaces import undeclare
    from core.navigation_sections import register_picker_page_surface

    widget, records = _build_page_with_recent(qapp, tmp_path, monkeypatch)
    panel = widget._recent_panel
    first = panel._items._cards_by_path.get(records[0].path)
    second = panel._items._cards_by_path.get(records[1].path)
    assert first is not None and second is not None
    register_picker_page_surface(widget, root=widget.window() or widget)
    try:
        first.setFocus(Qt.FocusReason.OtherFocusReason)
        QTest.qWait(20)
        assert QApplication.focusWidget() is first

        QTest.keyClick(first, Qt.Key.Key_Right)
        QTest.qWait(20)
        assert QApplication.focusWidget() is second
    finally:
        undeclare(widget)
        undeclare(panel._header)
        undeclare(panel._items)
        widget.close()
        widget.deleteLater()


def test_recent_enter_opens_focused_card(qapp, tmp_path, monkeypatch):
    records = _records(tmp_path, 3)
    monkeypatch.setattr(f"{_PANEL}.list_recent_projects", lambda **kwargs: list(records))
    monkeypatch.setattr(
        f"{_PANEL}.sort_recent_projects",
        lambda recs, **kwargs: list(recs),
    )
    monkeypatch.setattr(f"{_PANEL}.get_recent_view_mode", lambda **kwargs: VIEW_GRID)

    opened: list[str] = []
    panel = RecentProjectsPanel(translate=_tr)
    panel.set_open_project_handler(lambda path: opened.append(path))
    panel.resize(700, 800)
    panel.show()
    panel.refresh()
    QTest.qWait(60)
    panel._items._grid_columns = 2

    card = panel._items._cards_by_path.get(records[1].path)
    assert card is not None
    card.setFocus(Qt.FocusReason.OtherFocusReason)
    QTest.qWait(20)
    assert QApplication.focusWidget() is card

    QTest.keyClick(card, Qt.Key.Key_Return)
    QTest.qWait(100)
    assert opened == [records[1].path]
    panel.deleteLater()


# --- boundary handoff between create-cards and recent shelf -------------


def test_down_from_last_create_card_focuses_first_header_button(
    qapp, tmp_path, monkeypatch
):
    """Down from last create-card focuses the first header button on the shelf."""
    from core.navigation import NavigationManager
    from core.nav_surfaces import undeclare
    from core.navigation_sections import register_picker_page_surface

    widget, records = _build_page_with_recent(qapp, tmp_path, monkeypatch)
    entries = widget._card_entries()
    header = widget._recent_panel._header
    first_btn = next(
        b for b in (header.sort_button, header.sort_order_button, header.view_button)
        if b.isVisible()
    )

    NavigationManager.get_instance()
    register_picker_page_surface(widget, root=widget.window() or widget)
    try:
        entries[-1][1].setFocus(Qt.FocusReason.OtherFocusReason)
        QTest.qWait(20)
        QTest.keyClick(entries[-1][1], Qt.Key.Key_Down)
        QTest.qWait(20)
        assert QApplication.focusWidget() is first_btn
    finally:
        undeclare(widget)
        undeclare(header)
        undeclare(widget._recent_panel._items)
        NavigationManager._instance = None
        widget.close()
        widget.deleteLater()


def test_up_from_first_recent_item_reaches_header(
    qapp, qtbot, tmp_path, monkeypatch
):
    from core.navigation import NavigationManager
    from core.nav_surfaces import undeclare
    from core.navigation_sections import register_picker_page_surface

    widget, records = _build_page_with_recent(qapp, tmp_path, monkeypatch)
    entries = widget._card_entries()
    first_recent = widget._recent_panel._items._cards_by_path.get(records[0].path)
    assert first_recent is not None

    NavigationManager.get_instance()
    register_picker_page_surface(widget, root=widget.window() or widget)
    try:
        first_recent.setFocus(Qt.FocusReason.OtherFocusReason)
        qtbot.waitUntil(
            lambda: widget.focusWidget() is first_recent, timeout=1000
        )

        QTest.keyClick(first_recent, Qt.Key.Key_Up)
        header = widget._recent_panel._header
        first_visible_btn = next(
            b for b in (header.sort_button, header.sort_order_button, header.view_button)
            if b.isVisible()
        )
        qtbot.waitUntil(
            lambda: widget.focusWidget() is first_visible_btn, timeout=1000
        )
    finally:
        undeclare(widget)
        undeclare(header)
        undeclare(widget._recent_panel._items)
        NavigationManager._instance = None
        widget.close()
        widget.deleteLater()


def test_header_arrows_navigate_between_controls(qapp, tmp_path, monkeypatch):
    from core.nav_surfaces import undeclare
    from core.navigation_sections import register_picker_page_surface

    widget, records = _build_page_with_recent(qapp, tmp_path, monkeypatch)
    header = widget._recent_panel._header
    btns = [
        b for b in (header.sort_button, header.sort_order_button, header.view_button)
        if b.isVisible()
    ]
    assert len(btns) >= 2
    register_picker_page_surface(widget, root=widget.window() or widget)
    try:
        btns[0].setFocus(Qt.FocusReason.OtherFocusReason)
        QTest.qWait(20)
        QTest.keyClick(btns[0], Qt.Key.Key_Right)
        QTest.qWait(20)
        assert QApplication.focusWidget() is btns[1]

        QTest.keyClick(btns[1], Qt.Key.Key_Left)
        QTest.qWait(20)
        assert QApplication.focusWidget() is btns[0]
    finally:
        undeclare(widget)
        undeclare(header)
        undeclare(widget._recent_panel._items)
        widget.close()
        widget.deleteLater()


def test_down_from_last_header_enters_recent_items(qapp, qtbot, tmp_path, monkeypatch):
    from core.nav_surfaces import undeclare
    from core.navigation_sections import register_picker_page_surface

    widget, records = _build_page_with_recent(qapp, tmp_path, monkeypatch)
    header = widget._recent_panel._header
    btns = [
        b for b in (header.sort_button, header.sort_order_button, header.view_button)
        if b.isVisible()
    ]
    first_recent = widget._recent_panel._items._cards_by_path.get(records[0].path)
    assert first_recent is not None
    assert btns
    register_picker_page_surface(widget, root=widget.window() or widget)
    live_cards = set(widget._recent_panel._items._cards_by_path.values())
    try:
        btns[-1].setFocus(Qt.FocusReason.OtherFocusReason)
        qtbot.waitUntil(
            lambda: widget.focusWidget() is btns[-1], timeout=1000
        )
        QTest.keyClick(btns[-1], Qt.Key.Key_Down)
        qtbot.waitUntil(
            lambda: widget.focusWidget() in live_cards, timeout=1000
        )
    finally:
        undeclare(widget)
        undeclare(header)
        undeclare(widget._recent_panel._items)
        widget.close()
        widget.deleteLater()


# --- click-origin on title/subtitle Text and blank background ------------


def _click_point(widget, local):
    from PySide6.QtCore import QPoint

    QTest.mouseClick(
        widget,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        local,
    )
    QApplication.processEvents()
    return local


def test_title_text_click_then_arrow_reaches_create_card(qapp):
    from core.control.nav_state import owner_of
    from core.nav_surfaces import undeclare, widget_region_id
    from core.navigation_sections import register_picker_page_surface
    from sli_ui_toolkit.managers import NavigationManager

    widget = SessionPickerWidget(context=_Context())
    widget.resize(1040, 784)
    widget.show()
    QTest.qWait(60)
    QApplication.setActiveWindow(widget)
    manager = NavigationManager.get_instance()
    register_picker_page_surface(widget, root=widget.window() or widget)
    cards = [card for _type, card in widget._card_entries()]
    try:
        title = widget._title_label
        assert title.focusPolicy() == Qt.FocusPolicy.NoFocus
        _click_point(title, QPoint(10, title.height() // 2))
        assert manager.click_origin() is not None
        assert manager._realign.realign_pending is True

        QTest.keyClick(QApplication.focusWidget() or widget, Qt.Key.Key_Down)
        qapp.processEvents()
        focused = QApplication.focusWidget()
        assert focused is cards[0], (
            "Down after clicking title Text must reach the first create card, "
            f"got {focused!r}"
        )
        assert widget_region_id(focused) == "session-picker"
        assert owner_of(manager, focused) == "session-picker"
        assert getattr(focused, "_keyboard_focus", False) is True
    finally:
        undeclare(widget)
        if widget._recent_panel is not None:
            undeclare(widget._recent_panel._header)
            undeclare(widget._recent_panel._items)
        NavigationManager._instance = None
        widget.close()
        widget.deleteLater()


def test_subtitle_text_click_then_down_reaches_first_create_card(qapp):
    from core.control.nav_state import owner_of
    from core.nav_surfaces import undeclare, widget_region_id
    from core.navigation_sections import register_picker_page_surface
    from sli_ui_toolkit.managers import NavigationManager

    widget = SessionPickerWidget(context=_Context())
    widget.resize(1040, 784)
    widget.show()
    QTest.qWait(60)
    QApplication.setActiveWindow(widget)
    manager = NavigationManager.get_instance()
    register_picker_page_surface(widget, root=widget.window() or widget)
    cards = [card for _type, card in widget._card_entries()]
    try:
        subtitle = widget._subtitle_label
        assert subtitle.focusPolicy() == Qt.FocusPolicy.NoFocus
        _click_point(subtitle, QPoint(10, subtitle.height() // 2))
        assert manager.click_origin() is not None
        assert manager._realign.realign_pending is True

        QTest.keyClick(QApplication.focusWidget() or widget, Qt.Key.Key_Down)
        qapp.processEvents()
        focused = QApplication.focusWidget()
        assert focused is cards[0], (
            "Down after clicking subtitle Text must reach the first create card, "
            f"got {focused!r}"
        )
        assert widget_region_id(focused) == "session-picker"
        assert owner_of(manager, focused) == "session-picker"
        assert getattr(focused, "_keyboard_focus", False) is True
    finally:
        undeclare(widget)
        if widget._recent_panel is not None:
            undeclare(widget._recent_panel._header)
            undeclare(widget._recent_panel._items)
        NavigationManager._instance = None
        widget.close()
        widget.deleteLater()


def _geometry_picker_points(widget, cards):
    from PySide6.QtCore import QPoint
    content = widget._page_content
    first, second = cards[0], cards[1]
    c1 = first.mapTo(content, QPoint(0, 0))
    c2 = second.mapTo(content, QPoint(0, 0))
    title, subtitle = widget._title_label, widget._subtitle_label
    bottom = max(
        title.mapTo(content, QPoint(0, title.height())).y(),
        subtitle.mapTo(content, QPoint(0, subtitle.height())).y(),
    )
    top = c1.y()
    assert top - bottom >= 2, (top, bottom)
    cx = c1.x() + first.width() // 2
    blank = QPoint(cx, (bottom + top) // 2)
    container = widget._cards_container
    cc = container.mapTo(content, QPoint(0, 0))
    gap_global = QPoint(cx, (c1.y() + first.height() + c2.y()) // 2)
    gap = QPoint(gap_global.x() - cc.x(), gap_global.y() - cc.y())
    left = QPoint(max(1, c1.x() - 12), c1.y() + first.height() // 2)
    upper = QPoint(first.width() // 2, first.height() // 4)
    lower = QPoint(first.width() // 2, first.height() * 3 // 4)
    return {
        "title": (title, QPoint(10, title.height() // 2)),
        "subtitle": (subtitle, QPoint(10, subtitle.height() // 2)),
        "blank": (content, blank),
        "gap": (container, gap),
        "left": (content, left),
        "upper": (first, upper),
        "lower": (first, lower),
    }


def _focus_transitions(app, action):
    events = []

    def _on_focus(_old, new):
        if new is not None:
            events.append(new)

    app.focusChanged.connect(_on_focus)
    try:
        action()
    finally:
        app.focusChanged.disconnect(_on_focus)
    return events


def test_geometry_derived_clicks_land_expected_cards(qapp, monkeypatch):
    from core.control.nav_state import owner_of
    from core.nav_surfaces import refresh_surface, undeclare, widget_region_id
    from core.navigation_sections import register_picker_page_surface
    from sli_ui_toolkit.managers import NavigationManager

    monkeypatch.setattr(f"{_PANEL}.list_recent_projects", lambda **kwargs: [])
    monkeypatch.setattr(f"{_PANEL}.sort_recent_projects", lambda recs, **kwargs: list(recs))
    monkeypatch.setattr(f"{_PANEL}.get_recent_view_mode", lambda **kwargs: "grid")
    for width, height in ((1040, 784), (1920, 1200)):
        widget = SessionPickerWidget(context=_Context())
        widget.resize(width, height)
        widget.show()
        QTest.qWait(60)
        QApplication.setActiveWindow(widget)
        qapp.processEvents()
        manager = NavigationManager.get_instance()
        register_picker_page_surface(widget, root=widget.window() or widget)
        qapp.processEvents()
        cards = [card for _type, card in widget._card_entries() if card.isVisible()]
        assert len(cards) >= 2
        pts = _geometry_picker_points(widget, cards)
        try:
            for name, expected_index, key in (
                ("title", 0, Qt.Key.Key_Down),
                ("subtitle", 0, Qt.Key.Key_Down),
                ("blank", 0, Qt.Key.Key_Down),
                ("gap", 1, Qt.Key.Key_Down),
                ("upper", 1, Qt.Key.Key_Down),
                ("lower", 1, Qt.Key.Key_Down),
                ("left", 0, Qt.Key.Key_Right),
            ):
                target, local = pts[name]
                if name == "lower":
                    assert local.y() > cards[0].height() // 2
                if name == "upper":
                    assert local.y() < cards[0].height() // 2
                QTest.mouseClick(target, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, local)
                qapp.processEvents()
                assert manager.click_origin() is not None
                assert manager._realign.realign_pending is True
                expected = cards[expected_index]
                before_key = QApplication.focusWidget()
                focused_events = _focus_transitions(
                    qapp, lambda: QTest.keyClick(QApplication.focusWidget() or widget, key)
                )
                qapp.processEvents()
                focused = QApplication.focusWidget()
                assert focused is expected, (width, name, focused, expected)
                assert all(event is expected for event in focused_events), (
                    width, name, focused_events
                )
                if before_key is expected:
                    assert focused_events == [], (width, name, focused_events)
                else:
                    assert focused_events.count(expected) == 1, (width, name, focused_events)
                    assert len(focused_events) == 1, (width, name, focused_events)
                assert widget_region_id(focused) == "session-picker"
                assert owner_of(manager, focused) == "session-picker"
                assert getattr(focused, "_keyboard_focus", False) is True
            # First click after an explicit surface refresh keeps the same geometry.
            target, local = pts["blank"]
            QTest.mouseClick(target, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, local)
            qapp.processEvents()
            refresh_surface(widget.window() or widget)
            qapp.processEvents()
            QTest.keyClick(QApplication.focusWidget() or widget, Qt.Key.Key_Down)
            qapp.processEvents()
            assert QApplication.focusWidget() is cards[0]
        finally:
            undeclare(widget)
            if widget._recent_panel is not None:
                undeclare(widget._recent_panel._header)
                undeclare(widget._recent_panel._items)
            NavigationManager._instance = None
            widget.close()
            widget.deleteLater()
            qapp.processEvents()


def test_blank_background_click_then_arrow_reaches_create_card(qapp):
    from core.control.nav_state import owner_of
    from core.nav_surfaces import undeclare, widget_region_id
    from core.navigation_sections import register_picker_page_surface
    from sli_ui_toolkit.managers import NavigationManager

    widget = SessionPickerWidget(context=_Context())
    widget.resize(1040, 784)
    widget.show()
    QTest.qWait(60)
    QApplication.setActiveWindow(widget)
    manager = NavigationManager.get_instance()
    register_picker_page_surface(widget, root=widget.window() or widget)
    cards = [card for _type, card in widget._card_entries()]
    try:
        content = widget._page_content
        _target, blank = _geometry_picker_points(widget, cards)["blank"]
        _click_point(content, blank)
        assert manager.click_origin() is not None
        assert manager._realign.realign_pending is True

        QTest.keyClick(QApplication.focusWidget() or widget, Qt.Key.Key_Down)
        qapp.processEvents()
        focused = QApplication.focusWidget()
        assert focused is cards[0]
        assert widget_region_id(focused) == "session-picker"
        assert owner_of(manager, focused) == "session-picker"
        assert getattr(focused, "_keyboard_focus", False) is True
    finally:
        undeclare(widget)
        if widget._recent_panel is not None:
            undeclare(widget._recent_panel._header)
            undeclare(widget._recent_panel._items)
        NavigationManager._instance = None
        widget.close()
        widget.deleteLater()


def test_create_card_click_left_right_stays_in_picker_band(qapp, monkeypatch):
    """User repro: clicking a create card then Left/Right never jumps to tab-strip."""
    from PySide6.QtWidgets import QPushButton, QWidget

    from core.nav_surfaces import NavRegion, declare_surface_region, undeclare, widget_region_id
    from core.navigation_sections import register_picker_page_surface
    from sli_ui_toolkit.managers import NavigationManager

    monkeypatch.setattr(f"{_PANEL}.list_recent_projects", lambda **kwargs: [])
    monkeypatch.setattr(f"{_PANEL}.sort_recent_projects", lambda recs, **kwargs: list(recs))
    monkeypatch.setattr(f"{_PANEL}.get_recent_view_mode", lambda **kwargs: "grid")

    host = QWidget()
    host.resize(1040, 860)
    strip = QWidget(host)
    strip.setGeometry(0, 0, 1040, 40)
    tab_button = QPushButton("Open Session Picker", strip)
    tab_button.setGeometry(600, 6, 140, 28)
    tab_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    widget = SessionPickerWidget(context=_Context())
    widget.setParent(host)
    widget.setGeometry(0, 40, 1040, 784)
    host.show()
    widget.show()
    QTest.qWait(60)
    QApplication.setActiveWindow(host)
    qapp.processEvents()
    NavigationManager.get_instance()
    register_picker_page_surface(widget, root=host)
    strip_handle = declare_surface_region(
        host,
        NavRegion(
            id="tab-strip",
            owner=strip,
            rows=lambda: [[tab_button]],
            edges={"left": "wrap", "right": "wrap"},
        ),
    )
    cards = [card for _type, card in widget._card_entries() if card.isVisible()]
    try:
        assert len(cards) >= 2
        card = cards[0]
        for key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            QTest.mouseClick(card, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, card.rect().center())
            qapp.processEvents()
            QTest.keyClick(QApplication.focusWidget() or widget, key)
            qapp.processEvents()
            focused = QApplication.focusWidget()
            assert focused is card, (key, focused)
            assert widget_region_id(focused) == "session-picker"
    finally:
        strip_handle.unregister()
        undeclare(widget)
        if widget._recent_panel is not None:
            undeclare(widget._recent_panel._header)
            undeclare(widget._recent_panel._items)
        host.close()
        host.deleteLater()
        qapp.processEvents()
