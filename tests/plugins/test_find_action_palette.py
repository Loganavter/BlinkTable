"""Find Action palette — construction and selection smoke."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt

from core.actions.types import ActionDescriptor
from sli_ui_toolkit.widgets import SurfaceScrollArea
from ui.actions.palette.dialog import FindActionDialog
from ui.actions.registry import get_action_registry, reset_action_registry_for_tests


@pytest.fixture
def dark_theme(qapp):
    """Dark palette + registered palettes (Window #1e1e1e vs dialog.background #2b2b2b)."""
    from core.theme import DARK_THEME_PALETTE, LIGHT_THEME_PALETTE
    from sli_ui_toolkit.managers import ThemeManager

    tm = ThemeManager.get_instance()
    tm.register_palettes(LIGHT_THEME_PALETTE, DARK_THEME_PALETTE)
    tm.set_theme("dark", qapp, await_ripples=False)
    tm._flush_pending_theme()  # type: ignore[attr-defined]
    return tm


def test_find_action_rows_match_viewport_with_scrollbar_gutter(qtbot):
    """Rows must not stay wider than the viewport once the overlay bar reserves its gutter.

    The toolkit applies viewport margins asynchronously after show (overflow
    detection); the row layout used to miss that shrink, leaving the right
    chrome (run/learn) clipped until the first manual resize.
    """
    reset_action_registry_for_tests()
    registry = get_action_registry()
    for i in range(40):
        registry.register(
            ActionDescriptor(
                action_id=f"probe.row.{i:02d}",
                label_key="menu.settings",
                run=lambda: None,
            )
        )

    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    qtbot.wait(300)

    viewport_width = dialog._scroll.viewport().width()
    assert dialog._list_host.width() == viewport_width
    assert dialog._rows, "expected overflow rows for the gutter case"
    for row in dialog._rows:
        assert row.width() == dialog._list_host.width()
        for rect in row._controller.rects.values():
            assert rect.right() <= viewport_width + 0.5


def test_find_action_dialog_is_non_modal_window(qtbot):
    """Non-modal port: Window flag + NonModal, never blocks the owner."""
    from PySide6.QtWidgets import QWidget

    reset_action_registry_for_tests()
    registry = get_action_registry()
    registry.register(
        ActionDescriptor(
            action_id="a.first",
            label_key="menu.settings",
            run=lambda: None,
        )
    )

    owner = QWidget()
    qtbot.addWidget(owner)
    owner.show()
    qtbot.waitExposed(owner)

    dialog = FindActionDialog(owner, query="")
    # Not qtbot.addWidget: the owner (already added above) owns the C++ object —
    # registering both makes qtbot teardown touch an already-deleted child.

    # Plain Qt.Window, never Dialog/Popup/Tool hints. The type hints share
    # the Window bit (Dialog == 0x3), so `flags & Dialog` is truthy even
    # for a plain window — compare the low type nibble (Window == 0x1).
    flags = dialog.windowFlags()
    assert (int(flags) & 0x0F) == 0x01
    # NonModal: never blocks the owner.
    assert not dialog.isModal()
    assert dialog.windowModality() == Qt.WindowModality.NonModal
    # Transient parent carried for xdg-activation.
    assert dialog.parent() is owner

    # Flags survive decorate_dialog (ctor re-asserts after CSD chrome).
    from shared_toolkit.ui.decorate_dialog import decorate_dialog

    decorate_dialog(dialog, title="Find Action", resizable=True)
    dialog._apply_non_modal_window_flags()
    assert (int(dialog.windowFlags()) & 0x0F) == 0x01
    assert dialog.windowModality() == Qt.WindowModality.NonModal

    # Esc closes without running; Enter runs; arrows move.
    ran: list[str] = []
    reset_action_registry_for_tests()
    registry = get_action_registry()
    registry.register(
        ActionDescriptor(
            action_id="a.first",
            label_key="menu.settings",
            run=lambda: ran.append("run"),
        )
    )
    registry.register(
        ActionDescriptor(
            action_id="b.second",
            label_key="menu.show_help",
            run=lambda: None,
        )
    )
    dialog2 = FindActionDialog(None, query="")
    qtbot.addWidget(dialog2)
    dialog2.show()
    qtbot.waitExposed(dialog2)
    dialog2.activateWindow()
    from PySide6.QtWidgets import QApplication

    qtbot.waitUntil(lambda: QApplication.focusWidget() is dialog2._search, timeout=2000)
    assert dialog2._current_index == 0
    assert QApplication.focusWidget() is dialog2._search
    qtbot.keyClick(dialog2._search, Qt.Key.Key_Down)
    QApplication.processEvents()
    assert QApplication.focusWidget() is dialog2._rows[0]
    assert dialog2._current_index == 0
    qtbot.keyClick(dialog2._rows[0], Qt.Key.Key_Down)
    QApplication.processEvents()
    assert QApplication.focusWidget() is dialog2._rows[1]
    assert dialog2._current_index == 1
    qtbot.keyClick(dialog2._rows[1], Qt.Key.Key_Up)
    QApplication.processEvents()
    assert QApplication.focusWidget() is dialog2._rows[0]
    assert dialog2._current_index == 0
    qtbot.keyClick(dialog2._rows[0], Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: ran == ["run"], timeout=1000)
    assert not dialog2.isVisible()

    dialog3 = FindActionDialog(None, query="")
    qtbot.addWidget(dialog3)
    dialog3.show()
    qtbot.waitExposed(dialog3)
    qtbot.keyClick(dialog3._search, Qt.Key.Key_Escape)
    assert not dialog3.isVisible()


def test_find_action_dialog_lists_filters_and_runs(qtbot):
    reset_action_registry_for_tests()
    registry = get_action_registry()
    ran: list[str] = []

    registry.register(
        ActionDescriptor(
            action_id="platform.settings",
            label_key="menu.settings",
            breadcrumb=("menu.file", "menu.settings"),
            run=lambda: ran.append("settings"),
        )
    )
    registry.register(
        ActionDescriptor(
            action_id="platform.help",
            label_key="menu.show_help",
            breadcrumb=("menu.help",),
            shortcut="F1",
            run=lambda: ran.append("help"),
        )
    )

    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert isinstance(dialog._scroll, SurfaceScrollArea)
    assert {a.action_id for a in dialog._actions} == {
        "platform.settings",
        "platform.help",
    }
    assert dialog._current_index == 0
    assert dialog._rows[0].is_current

    dialog._search.setText("help")
    # Typing debounces the rebuild so fast typing doesn't rebuild every row
    # on each keystroke — wait for it instead of expecting it synchronously.
    qtbot.wait(150)
    assert [a.action_id for a in dialog._actions] == ["platform.help"]
    assert dialog._current_index == 0

    qtbot.keyClick(dialog._search, Qt.Key.Key_Return)
    # _run_action_id defers accept()+run until the row's click ripple
    # finishes (get_ripple_duration_ms(), currently 280ms) — wait it out
    # instead of a fixed short delay, or the pending QTimer fires during a
    # later test and crashes against an already-deleted dialog.
    qtbot.waitUntil(lambda: ran == ["help"], timeout=1000)


def test_find_action_row_plate_click_reveals_not_runs(qtbot, monkeypatch):
    from core.actions.types import ActionTarget
    from ui.actions import reveal

    reset_action_registry_for_tests()
    registry = get_action_registry()
    target = object()
    ran: list[str] = []
    revealed: list[object] = []

    registry.register(
        ActionDescriptor(
            action_id="probe.plate",
            label_key="menu.settings",
            owner_tab=None,
            run=lambda: ran.append("run"),
            target=ActionTarget(widget=target),
        )
    )
    monkeypatch.setattr(
        reveal,
        "reveal_action_target",
        lambda t, **kwargs: revealed.append(getattr(t, "widget", None)),
    )

    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    row = dialog._rows[0]
    row.regionClicked.emit("_main")
    qtbot.wait(20)
    assert revealed == [target]
    assert ran == []


def test_find_action_row_run_icon_runs(qtbot):
    reset_action_registry_for_tests()
    registry = get_action_registry()
    ran: list[str] = []
    registry.register(
        ActionDescriptor(
            action_id="probe.run_icon",
            label_key="menu.settings",
            owner_tab=None,
            run=lambda: ran.append("run"),
        )
    )
    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    dialog._rows[0].regionClicked.emit("run")
    qtbot.waitUntil(lambda: ran == ["run"], timeout=1000)


def test_find_action_dialog_empty_state(qtbot):
    reset_action_registry_for_tests()
    dialog = FindActionDialog(None, query="zzzz-no-match")
    qtbot.addWidget(dialog)
    assert not dialog._empty.isHidden()
    assert dialog._scroll.isHidden()
    assert dialog._actions == []
    assert dialog._rows == []


def test_find_action_dialog_arrow_keys_move_focus(qtbot):
    from PySide6.QtWidgets import QApplication

    reset_action_registry_for_tests()
    registry = get_action_registry()
    registry.register(
        ActionDescriptor(
            action_id="a.first",
            label_key="menu.settings",
            run=lambda: None,
        )
    )
    registry.register(
        ActionDescriptor(
            action_id="b.second",
            label_key="menu.show_help",
            run=lambda: None,
        )
    )
    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.activateWindow()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is dialog._search, timeout=2000)
    assert dialog._current_index == 0
    assert QApplication.focusWidget() is dialog._search
    qtbot.keyClick(dialog._search, Qt.Key.Key_Down)
    QApplication.processEvents()
    assert QApplication.focusWidget() is dialog._rows[0]
    assert getattr(dialog._rows[0], "_keyboard_focus", False) is True
    assert dialog._current_index == 0
    assert dialog._rows[0].is_current
    qtbot.keyClick(dialog._rows[0], Qt.Key.Key_Down)
    QApplication.processEvents()
    assert QApplication.focusWidget() is dialog._rows[1]
    assert dialog._current_index == 1
    assert dialog._rows[1].is_current
    assert not dialog._rows[0].is_current
    qtbot.keyClick(dialog._rows[1], Qt.Key.Key_Up)
    QApplication.processEvents()
    assert QApplication.focusWidget() is dialog._rows[0]
    assert dialog._current_index == 0
    qtbot.keyClick(dialog._rows[0], Qt.Key.Key_Up)
    QApplication.processEvents()
    assert QApplication.focusWidget() is dialog._search
    assert dialog._current_index == 0


def test_find_action_focus_walk_activates_focused_row_and_escape_closes(qtbot):
    from PySide6.QtWidgets import QApplication

    reset_action_registry_for_tests()
    registry = get_action_registry()
    ran: list[str] = []
    registry.register(
        ActionDescriptor(
            action_id="a.first",
            label_key="menu.settings",
            run=lambda: ran.append("first"),
        )
    )
    registry.register(
        ActionDescriptor(
            action_id="b.second",
            label_key="menu.show_help",
            run=lambda: ran.append("second"),
        )
    )
    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.activateWindow()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is dialog._search, timeout=2000)
    assert QApplication.focusWidget() is dialog._search
    qtbot.keyClick(dialog._search, Qt.Key.Key_Down)
    QApplication.processEvents()
    assert QApplication.focusWidget() is dialog._rows[0]
    assert getattr(dialog._rows[0], "_keyboard_focus", False) is True
    qtbot.keyClick(dialog._rows[0], Qt.Key.Key_Down)
    QApplication.processEvents()
    assert QApplication.focusWidget() is dialog._rows[1]
    qtbot.keyClick(dialog._rows[1], Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: ran == ["second"], timeout=2000)
    assert not dialog.isVisible()

    dialog2 = FindActionDialog(None, query="")
    qtbot.addWidget(dialog2)
    dialog2.show()
    qtbot.waitExposed(dialog2)
    dialog2.activateWindow()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is dialog2._search, timeout=2000)
    assert QApplication.focusWidget() is dialog2._search
    qtbot.keyClick(dialog2._search, Qt.Key.Key_Down)
    QApplication.processEvents()
    assert QApplication.focusWidget() is dialog2._rows[0]
    qtbot.keyClick(dialog2._rows[0], Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not dialog2.isVisible(), timeout=2000)
    assert ran == ["second"]


def test_find_action_typeahead_focuses_search(qtbot):
    reset_action_registry_for_tests()
    registry = get_action_registry()
    registry.register(
        ActionDescriptor(
            action_id="platform.settings",
            label_key="menu.settings",
            run=lambda: None,
        )
    )
    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog._search.clearFocus()
    dialog.setFocus()
    assert dialog.focusWidget() is not dialog._search

    qtbot.keyClick(dialog, Qt.Key.Key_H)
    assert dialog.focusWidget() is dialog._search
    assert dialog._search.text() == "h"


def test_find_action_typeahead_from_focused_result_row(qtbot):
    """Typing while a result row holds focus jumps into the search field."""
    from PySide6.QtWidgets import QApplication

    reset_action_registry_for_tests()
    registry = get_action_registry()
    registry.register(
        ActionDescriptor(
            action_id="a.first",
            label_key="menu.settings",
            run=lambda: None,
        )
    )
    registry.register(
        ActionDescriptor(
            action_id="b.second",
            label_key="menu.show_help",
            run=lambda: None,
        )
    )
    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.activateWindow()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is dialog._search, timeout=2000)
    qtbot.keyClick(dialog._search, Qt.Key.Key_Down)
    QApplication.processEvents()
    assert QApplication.focusWidget() is dialog._rows[0]
    qtbot.keyClick(dialog._rows[0], Qt.Key.Key_H)
    QApplication.processEvents()
    assert QApplication.focusWidget() is dialog._search
    assert dialog._search.text() == "h"


def test_find_action_typeahead_keeps_layout_text(qtbot):
    """First jump-in character must use event.text(), not Latin from key()."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    reset_action_registry_for_tests()
    registry = get_action_registry()
    registry.register(
        ActionDescriptor(
            action_id="platform.settings",
            label_key="menu.settings",
            run=lambda: None,
        )
    )
    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog._search.clearFocus()
    dialog.setFocus()

    # Same physical key as Latin 'A', but Russian layout text.
    event = QKeyEvent(
        QEvent.Type.KeyPress,
        Qt.Key.Key_A,
        Qt.KeyboardModifier.NoModifier,
        "ф",
    )
    QApplication.sendEvent(dialog, event)
    assert dialog.focusWidget() is dialog._search
    assert dialog._search.text() == "ф"


def test_find_action_typeahead_does_not_invent_latin(qtbot):
    """Empty text() + Key_A must not insert 'a' (breaks non-Latin layouts)."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    reset_action_registry_for_tests()
    registry = get_action_registry()
    registry.register(
        ActionDescriptor(
            action_id="platform.settings",
            label_key="menu.settings",
            run=lambda: None,
        )
    )
    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog._search.clearFocus()
    dialog.setFocus()

    event = QKeyEvent(
        QEvent.Type.KeyPress,
        Qt.Key.Key_A,
        Qt.KeyboardModifier.NoModifier,
        "",
    )
    QApplication.sendEvent(dialog, event)
    assert dialog.focusWidget() is dialog._search
    assert dialog._search.text() == ""


def test_find_action_shift_enter_reveals(qtbot, monkeypatch):
    from core.actions.types import ActionTarget
    from ui.actions import reveal

    reset_action_registry_for_tests()
    registry = get_action_registry()
    target = object()
    revealed: list[object] = []

    registry.register(
        ActionDescriptor(
            action_id="probe.reveal_target",
            label_key="action.image_compare.magnifier",
            owner_tab=None,
            topic="magnifier",
            run=lambda: None,
            target=ActionTarget(widget=target),
        )
    )

    monkeypatch.setattr(
        reveal,
        "reveal_action_target",
        lambda t, **kwargs: revealed.append(getattr(t, "widget", None)),
    )

    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert dialog._current_index == 0
    qtbot.keyClick(
        dialog._search,
        Qt.Key.Key_Return,
        modifier=Qt.KeyboardModifier.ShiftModifier,
    )
    qtbot.wait(20)
    assert revealed == [target]


def test_find_action_ctrl_enter_learns_more(qtbot, monkeypatch):
    reset_action_registry_for_tests()
    registry = get_action_registry()
    opened: list[tuple[str, str | None]] = []

    registry.register(
        ActionDescriptor(
            action_id="probe.help_page",
            label_key="action.image_compare.magnifier",
            owner_tab=None,
            topic="magnifier",
            help_page="magnifier",
            help_anchor="overview",
            run=lambda: None,
        )
    )

    monkeypatch.setattr(
        "ui.actions.palette.dialog.open_help_page",
        lambda page, anchor=None, **_kwargs: opened.append((page, anchor)),
    )

    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert dialog._rows[0].has_learn_more
    qtbot.keyClick(
        dialog._search,
        Qt.Key.Key_Return,
        modifier=Qt.KeyboardModifier.ControlModifier,
    )
    qtbot.wait(20)
    assert opened == [("magnifier", "overview")]


def test_find_action_row_learn_more_click(qtbot, monkeypatch):
    reset_action_registry_for_tests()
    registry = get_action_registry()
    opened: list[tuple[str, str | None]] = []

    registry.register(
        ActionDescriptor(
            action_id="probe.help_page",
            label_key="action.image_compare.magnifier",
            owner_tab=None,
            help_page="export",
            run=lambda: None,
        )
    )
    registry.register(
        ActionDescriptor(
            action_id="probe.no_help",
            label_key="menu.quit",
            owner_tab=None,
            run=lambda: None,
        )
    )

    monkeypatch.setattr(
        "ui.actions.palette.dialog.open_help_page",
        lambda page, anchor=None, **_kwargs: opened.append((page, anchor)),
    )

    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    help_row = next(r for r in dialog._rows if r.action_id == "probe.help_page")
    no_help_row = next(r for r in dialog._rows if r.action_id == "probe.no_help")
    assert help_row.has_learn_more
    assert {r.id for r in help_row.regions()} >= {"_main", "run", "learn"}
    assert not no_help_row.has_learn_more
    assert "learn" not in {r.id for r in no_help_row.regions()}

    help_row.regionClicked.emit("learn")
    qtbot.wait(20)
    assert opened == [("export", None)]


def test_find_action_auto_pulse_on_preselect(qtbot, monkeypatch):
    from core.actions.types import ActionTarget
    from ui.actions import widget_pulse

    reset_action_registry_for_tests()
    registry = get_action_registry()
    target = object()
    pulsed: list[object] = []

    registry.register(
        ActionDescriptor(
            action_id="probe.auto_pulse",
            label_key="action.image_compare.magnifier",
            owner_tab=None,
            topic="magnifier",
            run=lambda: None,
            target=ActionTarget(widget=target),
        )
    )
    monkeypatch.setattr(
        widget_pulse,
        "pulse_widget",
        lambda w, **kwargs: pulsed.append(w),
    )

    dialog = FindActionDialog(
        None,
        query="",
        preselect_action_id="probe.auto_pulse",
        auto_pulse=True,
    )
    qtbot.addWidget(dialog)
    qtbot.wait(20)
    assert pulsed == [target]


def test_reveal_menu_target_opens_strip_and_pulses_row(qtbot, monkeypatch):
    from core.actions.types import ActionTarget
    from sli_ui_toolkit.widgets import ContextMenuAction
    from ui.actions import widget_pulse
    from ui.actions.reveal import reveal_action_target
    from ui.main_window.csd_menu_strip import CsdMenuSpec, CsdMenuStrip

    pulsed: list[object] = []
    monkeypatch.setattr(
        widget_pulse,
        "pulse_widget",
        lambda w, **kwargs: pulsed.append(w),
    )

    strip = CsdMenuStrip(
        [
            CsdMenuSpec(
                label="File",
                entries=[
                    ContextMenuAction("file.settings", "Settings"),
                    ContextMenuAction("file.quit", "Quit"),
                ],
                on_triggered=lambda *_a: None,
            )
        ]
    )
    qtbot.addWidget(strip)
    strip.show()
    qtbot.waitExposed(strip)

    file_btn = strip.buttons()[0]
    reveal_action_target(
        ActionTarget(widget=file_btn, menu_action_id="file.settings"),
        delay_ms=0,
    )
    qtbot.wait(30)

    flyout = strip._flyouts.get(id(file_btn))
    assert flyout is not None
    assert flyout.isVisible()
    row = flyout.row_widget(0)
    assert row is not None
    assert getattr(row, "action_id", None) == "file.settings"
    assert pulsed == [row]


def test_platform_settings_and_help_carry_menu_targets():
    from ui.actions.platform import register_platform_actions
    from ui.actions.registry import ActionRegistry, reset_action_registry_for_tests

    reset_action_registry_for_tests()
    registry = ActionRegistry()
    file_btn = object()
    help_btn = object()
    register_platform_actions(
        show_settings=lambda: None,
        show_help=lambda: None,
        new_session=lambda: None,
        show_find_action=lambda: None,
        quit_app=lambda: None,
        file_menu_button=file_btn,
        help_menu_button=help_btn,
        registry=registry,
    )
    settings = registry.get("platform.settings")
    help_action = registry.get("platform.help")
    assert settings is not None and settings.target is not None
    assert settings.target.widget is file_btn
    assert settings.target.menu_action_id == "file.settings"
    assert help_action is not None and help_action.target is not None
    assert help_action.target.widget is help_btn
    assert help_action.target.menu_action_id == "help.show"


def test_settings_page_actions_carry_lazy_dialog_targets():
    from ui.actions.platform import register_platform_actions
    from ui.actions.registry import ActionRegistry, reset_action_registry_for_tests

    reset_action_registry_for_tests()
    registry = ActionRegistry()
    opened: list[str] = []
    rows: dict[str, object] = {}
    file_btn = object()

    register_platform_actions(
        show_settings=lambda: None,
        show_help=lambda: None,
        new_session=lambda: None,
        show_find_action=lambda: None,
        quit_app=lambda: None,
        show_settings_section=lambda sid: opened.append(sid),
        resolve_settings_sidebar=lambda sid: rows.setdefault(sid, object()),
        file_menu_button=file_btn,
        registry=registry,
    )
    page = registry.get("settings.page.builtin.general")
    assert page is not None and page.target is not None
    assert page.target.menu_action_id is None
    assert callable(page.target.ensure_visible)
    assert callable(page.target.resolve_widget)
    page.target.ensure_visible()
    assert opened == ["builtin.general"]
    assert page.target.resolve_widget() is rows["builtin.general"]

    platform = registry.get("platform.settings")
    assert platform is not None and platform.target is not None
    assert platform.target.widget is file_btn
    assert platform.target.menu_action_id == "file.settings"


def test_reveal_settings_page_ensure_visible_then_pulse(qtbot, monkeypatch):
    from core.actions.types import ActionTarget
    from PySide6.QtWidgets import QWidget
    from ui.actions import widget_pulse
    from ui.actions.reveal import reveal_action_target

    pulsed: list[object] = []
    ensured: list[str] = []
    row = QWidget()
    qtbot.addWidget(row)
    monkeypatch.setattr(
        widget_pulse,
        "pulse_widget",
        lambda w, **kwargs: pulsed.append(w),
    )

    reveal_action_target(
        ActionTarget(
            ensure_visible=lambda: ensured.append("settings"),
            resolve_widget=lambda: row,
        ),
        delay_ms=0,
    )
    qtbot.wait(350)
    assert ensured == ["settings"]
    assert pulsed == [row]


def test_settings_sidebar_row_button_resolves(qtbot):
    """Find Action page targets must resolve to the real nav-row Button."""
    from types import SimpleNamespace

    from plugins.settings.dialog import SettingsDialog
    from sli_ui_toolkit.widgets import IconListWidget

    sidebar = IconListWidget()
    qtbot.addWidget(sidebar)
    sidebar.set_items([("General", None), ("Interface", None)])
    dialog = SimpleNamespace(
        _active_sections=(
            SimpleNamespace(section_id="builtin.general"),
            SimpleNamespace(section_id="builtin.interface"),
        ),
        sidebar=sidebar,
    )
    btn = SettingsDialog.sidebar_row_widget_for(dialog, "builtin.interface")
    assert btn is sidebar.row_button(1)
    assert btn is not None


def test_workspace_actions_carry_picker_reveal_targets():
    from core.actions.types import ActionTarget
    from core.session_blueprints import SessionBlueprint
    from ui.actions.platform import register_platform_actions
    from ui.actions.registry import ActionRegistry, reset_action_registry_for_tests

    reset_action_registry_for_tests()
    registry = ActionRegistry()
    add_btn = object()
    card = object()
    opened: list[str] = []

    def _target_for(session_type: str) -> ActionTarget:
        return ActionTarget(
            ensure_visible=lambda: opened.append(f"ensure_{session_type}"),
            resolve_widget=lambda: card,
        )

    register_platform_actions(
        show_settings=lambda: None,
        show_help=lambda: None,
        new_session=lambda: None,
        show_find_action=lambda: None,
        quit_app=lambda: None,
        open_session_picker=lambda: opened.append("open"),
        new_session_runner=lambda session_type: None,
        new_session_target_resolver=_target_for,
        session_blueprints=(
            SessionBlueprint(session_type="image_compare", plugin_name="image_compare"),
            SessionBlueprint(session_type="multi_compare", plugin_name="multi_compare"),
        ),
        open_session_picker_target=ActionTarget(widget=add_btn),
        registry=registry,
    )
    open_picker = registry.get("workspace.open_session_picker")
    new_ic = registry.get("workspace.new_image_compare")
    assert open_picker is not None and open_picker.target is not None
    assert open_picker.target.widget is add_btn
    assert new_ic is not None and new_ic.target is not None
    assert callable(new_ic.target.ensure_visible)
    assert new_ic.target.resolve_widget() is card


def test_reveal_ensure_visible_then_pulse(qtbot, monkeypatch):
    from core.actions.types import ActionTarget
    from ui.actions import widget_pulse
    from ui.actions.reveal import reveal_action_target

    pulsed: list[object] = []
    ensured: list[str] = []
    card = object()
    monkeypatch.setattr(
        widget_pulse,
        "pulse_widget",
        lambda w, **kwargs: pulsed.append(w),
    )

    reveal_action_target(
        ActionTarget(
            ensure_visible=lambda: ensured.append("ok"),
            resolve_widget=lambda: card,
        ),
        delay_ms=0,
    )
    qtbot.wait(350)
    assert ensured == ["ok"]
    assert pulsed == [card]


def test_find_action_scroll_surface_paints_dialog_background(qapp, qtbot, dark_theme):
    """Scroll surface must be dialog.background, not the near-black Window role.

    Stock QScrollArea viewports auto-fill Window (#1e1e1e dark); the palette
    list sits on the SurfaceScrollArea token fill (#2b2b2b). Sample the
    viewport below the rows (the list host's trailing stretch pad).
    """
    reset_action_registry_for_tests()
    registry = get_action_registry()
    registry.register(
        ActionDescriptor(action_id="a.first", label_key="menu.settings", run=lambda: None)
    )
    registry.register(
        ActionDescriptor(action_id="b.second", label_key="menu.show_help", run=lambda: None)
    )

    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    dialog.show()
    qapp.processEvents()

    img = dialog._scroll.viewport().grab().toImage()
    assert img.width() > 0 and img.height() > 0
    pixel = img.pixelColor(img.width() // 2, img.height() - 25)
    assert pixel.name() == "#2b2b2b"
    assert pixel.name() != "#1e1e1e"


def test_find_action_scroll_surface_survives_polish(qapp, qtbot, dark_theme):
    """QStyle::polish at show() resets palettes — the token fill must persist."""
    reset_action_registry_for_tests()
    registry = get_action_registry()
    registry.register(
        ActionDescriptor(action_id="a.first", label_key="menu.settings", run=lambda: None)
    )

    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    dialog.show()
    qapp.processEvents()
    dialog._scroll.style().unpolish(dialog._scroll)
    dialog._scroll.style().polish(dialog._scroll)
    qapp.processEvents()

    img = dialog._scroll.viewport().grab().toImage()
    pixel = img.pixelColor(img.width() // 2, img.height() - 25)
    assert pixel.name() == "#2b2b2b"


def test_find_action_scroll_re_tints_on_theme_switch(qapp, qtbot, dark_theme):
    reset_action_registry_for_tests()
    registry = get_action_registry()
    registry.register(
        ActionDescriptor(action_id="a.first", label_key="menu.settings", run=lambda: None)
    )

    dialog = FindActionDialog(None, query="")
    qtbot.addWidget(dialog)
    dialog.show()
    qapp.processEvents()

    dark_theme.set_theme("light", qapp, await_ripples=False)
    dark_theme._flush_pending_theme()  # type: ignore[attr-defined]
    qapp.processEvents()

    img = dialog._scroll.viewport().grab().toImage()
    pixel = img.pixelColor(img.width() // 2, img.height() - 25)
    assert pixel.name() == "#ffffff"


def test_palette_chrome_hover_clips_to_row_capsule():
    """Chrome wash fills the region but must follow the shared row rounding."""
    import inspect

    from ui.actions.palette.row import ChromeHoverLayer

    source = inspect.getsource(ChromeHoverLayer.draw)
    assert "rounded_rect_path" in source
    assert "setClipPath" in source
    assert "drawRoundedRect" not in source
    assert "IntersectClip" in source


def test_palette_learn_region_reaches_button_right_edge(qtbot):
    """Right inset applies to Enter-only rows; Learn more spans to the edge."""
    from core.actions.types import ActionDescriptor
    from ui.actions.palette.row import ActionPaletteRow

    reset_action_registry_for_tests()
    with_help = ActionDescriptor(
        action_id="probe.learn_edge",
        label_key="menu.settings",
        run=lambda: None,
        help_page="overview",
    )
    without_help = ActionDescriptor(
        action_id="probe.run_only",
        label_key="menu.show_help",
        run=lambda: None,
    )

    row_learn = ActionPaletteRow(with_help)
    row_run = ActionPaletteRow(without_help)
    qtbot.addWidget(row_learn)
    qtbot.addWidget(row_run)
    row_learn.resize(400, 48)
    row_run.resize(400, 48)
    row_learn._controller.recompute_rects()
    row_run._controller.recompute_rects()

    learn = row_learn._controller.rects["learn"]
    assert abs(learn.right() - row_learn.width()) < 0.5

    run = row_run._controller.rects["run"]
    assert run.right() < row_run.width() - 5.0


def test_palette_plate_checked_mirrors_across_group(qtbot):
    """Title + shortcut share group=plate; CHECKED must light both regions."""
    from core.actions.types import ActionDescriptor
    from sli_ui_toolkit.ui.widgets.buttons.state import ButtonState
    from ui.actions.palette.row import ActionPaletteRow

    reset_action_registry_for_tests()
    action = ActionDescriptor(
        action_id="probe.plate_checked",
        label_key="menu.settings",
        shortcut="Ctrl+Shift+P",
        run=lambda: None,
    )
    row = ActionPaletteRow(action)
    qtbot.addWidget(row)
    row.resize(400, 48)
    row._controller.recompute_rects()

    assert "shortcut" in row._controller.rects
    row.setRegionChecked("_main", True)
    assert ButtonState.CHECKED in row.region_states("_main")
    assert ButtonState.CHECKED in row.region_states("shortcut")
    assert ButtonState.CHECKED not in row.region_states("run")


def test_palette_chrome_and_ripple_layers_cover_press_states():
    import inspect

    from ui.actions.palette.row import ChromeHoverLayer, PaletteRippleLayer

    chrome = inspect.getsource(ChromeHoverLayer.applies)
    assert "PRESSED" in chrome
    assert "CHECKED" in chrome

    ripple = inspect.getsource(PaletteRippleLayer.draw)
    assert "row_capsule_rect" in ripple
    assert "rounded_rect_path" in ripple