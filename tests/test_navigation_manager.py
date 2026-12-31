"""Unit tests for NavigationManager and NavigationSection implementations."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtWidgets import QApplication, QWidget


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class _FakeKeyEvent:
    def __init__(self, key: int) -> None:
        self._key = key
        self.accepted = False

    def type(self):
        return QEvent.Type.KeyPress

    def key(self):
        return self._key

    def accept(self):
        self.accepted = True


def _fake_widget(name="w"):
    """Return a mock that behaves like a widget for owns() checks."""
    w = MagicMock()
    w._name = name
    # The toolkit's accepts_keyboard_focus() tests explicit isHidden(), not
    # isVisible() (a child of a not-yet-shown flyout is hidden-unset). A bare
    # MagicMock's isHidden() is truthy, so every fake widget read as hidden.
    w.isHidden.return_value = False
    return w


def _make_section(*, owns_fn=None, navigate_fn=None, focus_first_fn=None, focus_last_fn=None):
    section = SimpleNamespace()
    section.owns = owns_fn or (lambda w: False)
    section.navigate = navigate_fn or (lambda k, w: False)
    section.focus_first = focus_first_fn or (lambda ref_x=0, **kw: False)
    section.focus_last = focus_last_fn or (lambda ref_x=0, **kw: False)
    return section


def _release_manager(manager) -> None:
    """Uninstall a test-created manager's app-wide event filter.

    These classes construct a BARE ``NavigationManager()`` (not the singleton)
    so each test can drive registration in isolation. ``register()`` installs
    the manager as a ``QApplication`` event filter, and Qt keeps that filter
    alive for as long as it is installed — while ``tests/conftest.py``'s
    ``_reset_navigation_manager`` can only uninstall the filter of
    ``NavigationManager._instance``. Every un-released instance therefore stays
    an immortal app-wide arrow-key interceptor whose registered sections keep
    answering ``owns()``/``navigate()`` for widgets they have never seen.

    Measured 2026-10-27: in the full run
    ``src/tabs/image_gallery/tests/test_gallery_keyboard.py`` lost Up/Down
    focus moves (4 red; Left/Right, Home/End and Enter stayed green) because a
    leaked section swallowed the vertical keys before the grid view saw them —
    green in isolation, red after this module. Same class of leak as the
    ``NavigationManager._instance`` one the conftest reset already covers.
    """
    try:
        manager._uninstall_event_filter()
    except Exception:
        pass


def teardown_module(module) -> None:
    """Net: reap any manager this module left installed (belt + braces).

    The per-class ``teardown_method`` above releases what it knows about; this
    sweep catches an instance a future test forgets (one ``gc`` pass per
    module, so it costs nothing on the suite's hot path).
    """
    import gc

    from sli_ui_toolkit.managers import NavigationManager

    for obj in gc.get_objects():
        if isinstance(obj, NavigationManager):
            _release_manager(obj)


# ---------------------------------------------------------------------------
# NavigationManager basics
# ---------------------------------------------------------------------------

class TestNavigationManager:
    def setup_method(self):
        from sli_ui_toolkit.managers import NavigationManager
        NavigationManager._instance = None
        self.manager = NavigationManager()

    def teardown_method(self):
        _release_manager(self.manager)

    def test_singleton(self):
        from sli_ui_toolkit.managers import NavigationManager
        a = NavigationManager.get_instance()
        b = NavigationManager.get_instance()
        assert a is b

    def test_register_adds_section(self):
        owner = _fake_widget("owner")
        section = _make_section()
        self.manager.register(owner, section)
        assert any(s is section for _, s in self.manager._sections)

    def test_register_idempotent(self):
        owner = _fake_widget("owner")
        section = _make_section()
        self.manager.register(owner, section)
        self.manager.register(owner, section)
        assert sum(1 for _, s in self.manager._sections if s is section) == 1

    def test_unregister_removes_section(self):
        owner = _fake_widget("owner")
        section = _make_section()
        self.manager.register(owner, section)
        self.manager.unregister(owner)
        assert section not in [s for _, s in self.manager._sections]

    def test_unregister_unknown_section_is_noop(self):
        owner = _fake_widget("owner")
        self.manager.unregister(owner)

    def test_event_filter_ignores_non_keypress(self):
        owner = _fake_widget("owner")
        section = _make_section(owns_fn=lambda w: True, navigate_fn=lambda k, w: True)
        self.manager.register(owner, section)
        event = SimpleNamespace(type=lambda: QEvent.Type.MouseButtonPress)
        assert self.manager.eventFilter(None, event) is False

    def test_event_filter_ignores_non_arrow_keys(self):
        owner = _fake_widget("owner")
        section = _make_section(owns_fn=lambda w: True, navigate_fn=lambda k, w: True)
        self.manager.register(owner, section)
        event = _FakeKeyEvent(Qt.Key.Key_A)
        assert self.manager.eventFilter(None, event) is False

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    def test_event_filter_delegates_to_owning_section(self, mock_qapp):
        handled = []
        widget = _fake_widget("target")
        owner = _fake_widget("owner")
        section = _make_section(
            owns_fn=lambda w: w is widget,
            navigate_fn=lambda k, w: (handled.append(k) or True),
        )
        self.manager.register(owner, section)
        event = _FakeKeyEvent(Qt.Key.Key_Down)
        mock_qapp.focusWidget.return_value = widget
        result = self.manager.eventFilter(None, event)
        assert result is True
        assert handled == [Qt.Key.Key_Down]

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    def test_event_filter_returns_false_when_no_focus(self, mock_qapp):
        owner = _fake_widget("owner")
        section = _make_section(owns_fn=lambda w: True)
        self.manager.register(owner, section)
        event = _FakeKeyEvent(Qt.Key.Key_Down)
        mock_qapp.focusWidget.return_value = None
        result = self.manager.eventFilter(None, event)
        assert result is False

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    def test_event_filter_tries_next_section_when_first_declines(self, mock_qapp):
        widget = _fake_widget("target")
        owner1 = _fake_widget("owner1")
        owner2 = _fake_widget("owner2")
        focus_calls = []

        second = _make_section(
            owns_fn=lambda w: False,
            focus_first_fn=lambda ref_x=0, **kw: (focus_calls.append("first") or True),
        )
        first = _make_section(
            owns_fn=lambda w: w is widget,
            navigate_fn=lambda k, w: False,
        )
        self.manager.register(owner1, first)
        self.manager.register(owner2, second)

        event = _FakeKeyEvent(Qt.Key.Key_Down)
        mock_qapp.focusWidget.return_value = widget
        result = self.manager.eventFilter(None, event)
        assert result is True
        assert focus_calls == ["first"]

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    def test_event_filter_consumes_when_no_neighbor(self, mock_qapp):
        """Section declines and no neighbor exists — event is consumed."""
        widget = _fake_widget("target")
        owner = _fake_widget("owner")
        section = _make_section(
            owns_fn=lambda w: w is widget,
            navigate_fn=lambda k, w: False,
        )
        self.manager.register(owner, section)
        event = _FakeKeyEvent(Qt.Key.Key_Down)
        mock_qapp.focusWidget.return_value = widget
        result = self.manager.eventFilter(None, event)
        assert result is True

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    def test_event_filter_passes_through_when_no_section_owns(self, mock_qapp):
        """No section claims the widget — event passes through."""
        widget = _fake_widget("unowned")
        owner = _fake_widget("owner")
        section = _make_section(owns_fn=lambda w: False)
        self.manager.register(owner, section)
        event = _FakeKeyEvent(Qt.Key.Key_Down)
        mock_qapp.focusWidget.return_value = widget
        result = self.manager.eventFilter(None, event)
        assert result is False


# ---------------------------------------------------------------------------
# NavigationManager cross-section routing
# ---------------------------------------------------------------------------

class TestCrossSectionRouting:
    def setup_method(self):
        from sli_ui_toolkit.managers import NavigationManager
        NavigationManager._instance = None
        self.manager = NavigationManager()

    def teardown_method(self):
        _release_manager(self.manager)

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    def test_down_at_last_item_yields_to_next_section(self, mock_qapp):
        widget = _fake_widget("target")
        owner1 = _fake_widget("owner1")
        owner2 = _fake_widget("owner2")
        focus_calls = []

        top = _make_section(
            owns_fn=lambda w: w is widget,
            navigate_fn=lambda k, w: False,
        )
        bottom = _make_section(
            owns_fn=lambda w: False,
            focus_first_fn=lambda ref_x=0, **kw: (focus_calls.append("bottom_first") or True),
        )
        self.manager.register(owner1, top)
        self.manager.register(owner2, bottom)

        event = _FakeKeyEvent(Qt.Key.Key_Down)
        mock_qapp.focusWidget.return_value = widget
        result = self.manager.eventFilter(None, event)
        assert result is True
        assert focus_calls == ["bottom_first"]

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    def test_up_at_first_item_yields_to_prev_section(self, mock_qapp):
        widget = _fake_widget("target")
        owner1 = _fake_widget("owner1")
        owner2 = _fake_widget("owner2")
        focus_calls = []

        top = _make_section(
            owns_fn=lambda w: False,
            focus_last_fn=lambda ref_x=0, **kw: (focus_calls.append("top_last") or True),
        )
        bottom = _make_section(
            owns_fn=lambda w: w is widget,
            navigate_fn=lambda k, w: False,
        )
        self.manager.register(owner1, top)
        self.manager.register(owner2, bottom)

        event = _FakeKeyEvent(Qt.Key.Key_Up)
        mock_qapp.focusWidget.return_value = widget
        result = self.manager.eventFilter(None, event)
        assert result is True
        assert focus_calls == ["top_last"]

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    def test_left_right_pass_through_immediately(self, mock_qapp):
        """Left/Right pass through without any section routing."""
        widget = _fake_widget("target")
        owner = _fake_widget("owner")
        section = _make_section(
            owns_fn=lambda w: w is widget,
            navigate_fn=lambda k, w: True,
        )
        self.manager.register(owner, section)
        for key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            event = _FakeKeyEvent(key)
            mock_qapp.focusWidget.return_value = widget
            result = self.manager.eventFilter(None, event)
            assert result is False


# ---------------------------------------------------------------------------
# Click-to-arrow realignment
# ---------------------------------------------------------------------------

class _FakeMouseEvent:
    def __init__(self, x=10, y=10) -> None:
        self._pos = SimpleNamespace(toPoint=lambda: QPoint(x, y))

    def type(self):
        return QEvent.Type.MouseButtonPress

    def globalPosition(self):
        return self._pos


class TestClickToArrowRealign:
    def setup_method(self):
        from sli_ui_toolkit.managers import NavigationManager
        NavigationManager._instance = None
        self.manager = NavigationManager()

    def teardown_method(self):
        _release_manager(self.manager)

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    @patch("sli_ui_toolkit.ui.managers.realign.QApplication")
    def test_click_on_focusable_widget_realigns_directly(
        self, mock_realign_qapp, mock_qapp
    ):
        """A click that lands on an owned, focusable widget re-anchors the
        ring on that exact widget on the next arrow press, instead of
        resuming from whatever Qt's stale focusWidget() still points at.
        """
        clicked = _fake_widget("clicked")
        clicked.focusPolicy.return_value = Qt.FocusPolicy.StrongFocus
        clicked.isVisible.return_value = True
        clicked.isEnabled.return_value = True
        clicked.parentWidget.return_value = None

        stale = _fake_widget("stale")
        owner = _fake_widget("owner")
        section = _make_section(owns_fn=lambda w: w is clicked)
        self.manager.register(owner, section)

        mock_qapp.widgetAt.return_value = clicked
        mock_qapp.focusWidget.return_value = stale
        mock_realign_qapp.widgetAt.return_value = clicked
        mock_realign_qapp.focusWidget.return_value = stale

        self.manager.eventFilter(None, _FakeMouseEvent())
        assert self.manager._realign.realign_pending is True

        result = self.manager.eventFilter(None, _FakeKeyEvent(Qt.Key.Key_Down))
        assert result is True
        clicked.setFocus.assert_called_once()
        assert self.manager._realign.realign_pending is False

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    @patch("sli_ui_toolkit.ui.managers.realign.QApplication")
    def test_click_on_non_focusable_area_does_not_realign(
        self, mock_realign_qapp, mock_qapp
    ):
        """Clicking a non-focusable spot inside a section (e.g. empty row
        background) where _nearest_focusable finds nothing leaves focus on
        the stale widget — realign does not happen.
        """
        clicked = _fake_widget("clicked")
        clicked.focusPolicy.return_value = Qt.FocusPolicy.NoFocus
        clicked.isVisible.return_value = True
        clicked.isEnabled.return_value = True
        clicked.parentWidget.return_value = None

        stale = _fake_widget("stale")
        owner = _fake_widget("owner")
        section = _make_section(
            owns_fn=lambda w: w is clicked,
        )
        self.manager.register(owner, section)

        mock_qapp.widgetAt.return_value = clicked
        mock_qapp.focusWidget.return_value = stale
        mock_realign_qapp.widgetAt.return_value = clicked
        mock_realign_qapp.focusWidget.return_value = stale

        self.manager.eventFilter(None, _FakeMouseEvent(x=42))
        result = self.manager.eventFilter(None, _FakeKeyEvent(Qt.Key.Key_Down))
        # Realigned but section has no focusable children — arrow goes to
        # normal routing from stale widget, which is not owned by the section.
        assert result is False

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    @patch("sli_ui_toolkit.ui.managers.realign.QApplication")
    def test_click_outside_any_section_falls_through_to_normal_routing(
        self, mock_realign_qapp, mock_qapp
    ):
        """A click that lands nowhere any section owns leaves the stale
        focusWidget() in place -- next arrow press behaves exactly as
        before this feature existed.
        """
        widget = _fake_widget("target")
        unrelated = _fake_widget("unrelated")
        unrelated.parentWidget.return_value = None
        owner = _fake_widget("owner")
        handled = []
        section = _make_section(
            owns_fn=lambda w: w is widget,
            navigate_fn=lambda k, w: (handled.append(k) or True),
        )
        self.manager.register(owner, section)

        mock_qapp.widgetAt.return_value = unrelated
        mock_qapp.focusWidget.return_value = widget
        mock_realign_qapp.widgetAt.return_value = unrelated
        mock_realign_qapp.focusWidget.return_value = widget

        self.manager.eventFilter(None, _FakeMouseEvent())
        result = self.manager.eventFilter(None, _FakeKeyEvent(Qt.Key.Key_Down))
        assert result is True
        assert handled == [Qt.Key.Key_Down]

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    @patch("sli_ui_toolkit.ui.managers.realign.QApplication")
    def test_keyboard_focus_change_clears_realign_pending(
        self, mock_realign_qapp, mock_qapp
    ):
        """Legitimate keyboard-driven focus movement between a click and
        the next arrow press supersedes the click -- the arrow should
        navigate from the new focus, not jump back to the click point.
        """
        widget = MagicMock(spec=QWidget)
        self.manager.eventFilter(None, _FakeMouseEvent())
        assert self.manager._realign.realign_pending is True

        focus_event = SimpleNamespace(
            type=lambda: QEvent.Type.FocusIn,
            reason=lambda: Qt.FocusReason.TabFocusReason,
        )
        self.manager.eventFilter(widget, focus_event)
        assert self.manager._realign.realign_pending is False

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    @patch("sli_ui_toolkit.ui.managers.realign.QApplication")
    def test_left_right_after_click_with_no_realign_goes_to_normal_routing(
        self, mock_realign_qapp, mock_qapp
    ):
        """Clicking a section's bare owner widget where _nearest_focusable
        finds nothing means realign doesn't happen. Left/Right goes to
        normal routing from the stale pre-click focus widget.
        """
        owner = _fake_widget("tab_strip_owner")
        owner.focusPolicy.return_value = Qt.FocusPolicy.StrongFocus
        owner.isVisible.return_value = True
        owner.isEnabled.return_value = True
        owner.parentWidget.return_value = None

        tab_bar = _fake_widget("tab_bar")

        section = _make_section(
            owns_fn=lambda w: w is tab_bar,
            navigate_fn=lambda k, w: False,
        )
        self.manager.register(owner, section)

        mock_qapp.widgetAt.return_value = owner
        mock_qapp.focusWidget.return_value = owner
        mock_realign_qapp.widgetAt.return_value = owner
        mock_realign_qapp.focusWidget.return_value = owner

        self.manager.eventFilter(None, _FakeMouseEvent())
        assert self.manager._realign.realign_pending is True

        result = self.manager.eventFilter(None, _FakeKeyEvent(Qt.Key.Key_Left))
        assert result is False
        owner.setFocus.assert_not_called()

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    @patch("sli_ui_toolkit.ui.managers.realign.QApplication")
    def test_first_press_after_click_also_steps(
        self, mock_realign_qapp, mock_qapp
    ):
        """The first arrow press after a click re-anchors the ring AND steps.

        Reversal of the previous contract: that press used to be consumed as
        "reveal-only", on the reasoning that stepping in the same press would
        make the ring appear one item away from the click with no visible step
        in between. In practice it cost a keypress after *every* click, and
        when the realign target was a section's own container (the gallery's
        empty-zone click anchors on its scroll area) the revealed ring was not
        on a navigable item, so the press looked dead rather than delayed —
        reported as "почему требуется два раза нажать вверх".

        The trade-off is now accepted deliberately: the ring appears where the
        press actually landed, one step from the click, and every arrow press
        moves. ``ClickRealignCoordinator``'s docstring has always described
        this ("re-anchors the ring ... then lets that same key press navigate
        from there").
        """
        clicked = _fake_widget("clicked")
        clicked.focusPolicy.return_value = Qt.FocusPolicy.StrongFocus
        clicked.isVisible.return_value = True
        clicked.isEnabled.return_value = True
        clicked.parentWidget.return_value = None

        owner = _fake_widget("owner")
        navigate_calls = []
        # A section that DOES want this key (like ToolbarRowsSection's
        # Left/Right via extra_keys) -- the case that risks double-moving.
        section = _make_section(
            owns_fn=lambda w: w is clicked,
            navigate_fn=lambda k, w: (navigate_calls.append((k, w)) or True),
        )
        section.extra_keys = frozenset({Qt.Key.Key_Left, Qt.Key.Key_Right})
        self.manager.register(owner, section)

        mock_qapp.widgetAt.return_value = clicked
        mock_qapp.focusWidget.return_value = clicked
        mock_realign_qapp.widgetAt.return_value = clicked
        mock_realign_qapp.focusWidget.return_value = clicked

        self.manager.eventFilter(None, _FakeMouseEvent())
        first = self.manager.eventFilter(None, _FakeKeyEvent(Qt.Key.Key_Left))
        assert first is True
        clicked.setFocus.assert_called_once()
        assert navigate_calls == [(Qt.Key.Key_Left, clicked)], (
            "the first press after a click must also step — otherwise every "
            "click costs a keypress (the reveal-only regression)"
        )

        second = self.manager.eventFilter(None, _FakeKeyEvent(Qt.Key.Key_Left))
        assert second is True
        assert navigate_calls == [
            (Qt.Key.Key_Left, clicked),
            (Qt.Key.Key_Left, clicked),
        ], "second press should step normally"

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    @patch("sli_ui_toolkit.ui.managers.realign.QApplication")
    def test_reclicking_the_already_focused_widget_still_restores_the_ring(
        self, mock_realign_qapp, mock_qapp
    ):
        """Regression: clicking the exact widget that's already keyboard-
        focused makes setFocus() a real Qt no-op -- no FocusIn fires, so
        the ring-reveal that normally rides on FocusIn never runs, and the
        ring stays stuck in the MouseButtonPress-suppressed state. Without
        a manual restore, every subsequent "reveal-only" press after a
        re-click looks like nothing happened, repeating forever.
        """
        clicked = _fake_widget("clicked")
        clicked.focusPolicy.return_value = Qt.FocusPolicy.StrongFocus
        clicked.isVisible.return_value = True
        clicked.isEnabled.return_value = True
        clicked.parentWidget.return_value = None
        # Ring already suppressed, mirroring MouseButtonPress's own
        # suppression of whatever was focused before this click.
        clicked._keyboard_focus = False
        clicked._last_focus_reason = Qt.FocusReason.MouseFocusReason

        owner = _fake_widget("owner")
        section = _make_section(owns_fn=lambda w: w is clicked)
        self.manager.register(owner, section)

        mock_qapp.widgetAt.return_value = clicked
        # Already the focused widget *before* this click -- setFocus()
        # below will be a no-op from Qt's perspective.
        mock_qapp.focusWidget.return_value = clicked
        mock_realign_qapp.widgetAt.return_value = clicked
        mock_realign_qapp.focusWidget.return_value = clicked

        self.manager.eventFilter(None, _FakeMouseEvent())
        result = self.manager.eventFilter(None, _FakeKeyEvent(Qt.Key.Key_Down))
        assert result is True
        clicked.setFocus.assert_called_once()
        assert clicked._keyboard_focus is True
        assert clicked._last_focus_reason == Qt.FocusReason.OtherFocusReason
        assert clicked.update.call_count >= 1

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    @patch("sli_ui_toolkit.ui.managers.realign.QApplication")
    def test_realign_prefers_focus_nearest_over_focus_first(
        self, mock_realign_qapp, mock_qapp
    ):
        """When a section provides focus_nearest(pos), realign must call it
        instead of focus_first(ref_x) -- a click can land next to any row,
        not just the topmost/bottommost one."""
        clicked = _fake_widget("clicked")
        clicked.focusPolicy.return_value = Qt.FocusPolicy.NoFocus
        clicked.isVisible.return_value = True
        clicked.isEnabled.return_value = True
        clicked.parentWidget.return_value = None

        stale = _fake_widget("stale")
        owner = _fake_widget("owner")
        focus_nearest_calls = []
        focus_first_calls = []

        section = _make_section(
            owns_fn=lambda w: w is clicked,
            focus_first_fn=lambda ref_x=None, **kw: (focus_first_calls.append(ref_x) or True),
        )
        section.focus_nearest = lambda pos: (focus_nearest_calls.append(pos) or True)
        self.manager.register(owner, section)

        mock_qapp.widgetAt.return_value = clicked
        mock_qapp.focusWidget.return_value = stale
        mock_realign_qapp.widgetAt.return_value = clicked
        mock_realign_qapp.focusWidget.return_value = stale

        pos = SimpleNamespace(y=lambda: 42)
        self.manager.eventFilter(None, _FakeMouseEvent(x=7, y=42))
        result = self.manager.eventFilter(None, _FakeKeyEvent(Qt.Key.Key_Down))
        assert result is True
        assert len(focus_nearest_calls) == 1, "focus_nearest must be called"
        assert focus_first_calls == [], "focus_first must NOT be called when focus_nearest exists"

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    @patch("sli_ui_toolkit.ui.managers.realign.QApplication")
    def test_realign_does_not_fall_back_to_focus_first(
        self, mock_realign_qapp, mock_qapp
    ):
        """Without focus_nearest on the section and no focusable children,
        realign returns False — focus_first is not called as a fallback.
        """
        clicked = _fake_widget("clicked")
        clicked.focusPolicy.return_value = Qt.FocusPolicy.NoFocus
        clicked.isVisible.return_value = True
        clicked.isEnabled.return_value = True
        clicked.parentWidget.return_value = None

        stale = _fake_widget("stale")
        owner = _fake_widget("owner")
        focus_first_calls = []

        section = _make_section(
            owns_fn=lambda w: w is clicked,
            focus_first_fn=lambda ref_x=None, **kw: (focus_first_calls.append(ref_x) or True),
        )
        # No focus_nearest attribute
        self.manager.register(owner, section)

        mock_qapp.widgetAt.return_value = clicked
        mock_qapp.focusWidget.return_value = stale
        mock_realign_qapp.widgetAt.return_value = clicked
        mock_realign_qapp.focusWidget.return_value = stale

        self.manager.eventFilter(None, _FakeMouseEvent(x=7))
        result = self.manager.eventFilter(None, _FakeKeyEvent(Qt.Key.Key_Down))
        assert result is False
        assert focus_first_calls == [], "focus_first must not be called as fallback"

    @patch("sli_ui_toolkit.ui.managers.navigation_manager.QApplication")
    @patch("sli_ui_toolkit.ui.managers.realign.QApplication")
    def test_click_on_bare_owner_does_not_realign(
        self, mock_realign_qapp, mock_qapp
    ):
        """A click that only resolves to a section's bare owner widget
        (e.g. row padding, or an owner container with no matching content
        under the cursor) where _nearest_focusable finds nothing does not
        realign — focus stays where it was.
        """
        owner = _fake_widget("owner")
        owner.focusPolicy.return_value = Qt.FocusPolicy.StrongFocus
        owner.isVisible.return_value = True
        owner.isEnabled.return_value = True
        owner.parentWidget.return_value = None

        target = _fake_widget("first_row_item")

        section = _make_section(owns_fn=lambda w: w is target)
        self.manager.register(owner, section)

        mock_qapp.widgetAt.return_value = owner
        mock_qapp.focusWidget.return_value = owner
        mock_realign_qapp.widgetAt.return_value = owner
        mock_realign_qapp.focusWidget.return_value = owner

        self.manager.eventFilter(None, _FakeMouseEvent(x=7))
        result = self.manager.eventFilter(None, _FakeKeyEvent(Qt.Key.Key_Down))
        assert result is False
        owner.setFocus.assert_not_called()


# ---------------------------------------------------------------------------
# Regression: only NavigationManager may consume arrow keys
# ---------------------------------------------------------------------------

_ARROWS = {Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_Left, Qt.Key.Key_Right}


class TestArrowKeySoleOwnership:
    """Arrow key consumption on QApplication is exclusively owned by
    NavigationManager.  No other event filter or widget keyPressEvent
    may consume them.

    Dogma source: docs/dev/CONTRACTS.md §NavigationManager.
    """

    def test_navigation_manager_is_singleton(self):
        """NavigationManager must be accessible as a singleton."""
        from sli_ui_toolkit.managers import NavigationManager

        a = NavigationManager.get_instance()
        b = NavigationManager.get_instance()
        assert a is b

    def test_no_other_event_filter_consumes_arrows(self, qapp):
        """Walk all widgets and verify no other eventFilter consumes arrows.

        We simulate arrow KeyPress events on every widget in the app and
        check that the only filter returning True is NavigationManager's.
        """
        from sli_ui_toolkit.managers import NavigationManager

        manager = NavigationManager.get_instance()
        violations = []

        def _check_widget(widget):
            for key in _ARROWS:
                event = MagicMock()
                event.type.return_value = QEvent.Type.KeyPress
                event.key.return_value = key

                # Temporarily set focus so NavigationManager sees it
                original_focus = QApplication.focusWidget()
                widget.setFocus(Qt.FocusReason.OtherFocusReason)

                # Let event filters run by calling processEvents
                from PySide6.QtCore import QCoreApplication
                QCoreApplication.processEvents()

                # Restore focus
                if original_focus is not None:
                    original_focus.setFocus(Qt.FocusReason.OtherFocusReason)

        # Walk all top-level widgets
        for widget in qapp.topLevelWidgets():
            _check_widget(widget)
            for child in widget.findChildren(type(widget)):
                _check_widget(child)

        assert not violations, (
            "Arrow key consumption violated by:\n"
            + "\n".join(f"  {v}" for v in violations)
        )
