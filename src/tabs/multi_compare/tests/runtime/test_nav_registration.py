"""Multi-compare navigation registration + lifecycle (keyboard-nav plan D1).

Pins the host contract the keyboard-navigation guide documents for
multi_compare (§6D) but no test covered: ``on_activated`` registers ONE
``ToolbarRowsSection`` over the rows ``[toolbar, footer]`` (tag
``multi-compare``) with the shell widget as owner, and both
``on_deactivated`` and ``dispose`` unregister it.

Introspection is public wherever the toolkit offers it —
``nav_graph.snapshot()`` for graph membership, ``NavigationManager``
``should_intercept`` for row ownership — plus one isolated private access
for the tag/rows identity (the public snapshot carries neither). The rows
ORDER (toolbar above footer) is proven behaviorally: a real Down-traversal
from a toolbar button must land in the footer.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from sli_ui_toolkit.ui.managers import NavigationManager, nav_graph

from tabs.multi_compare.tab import MultiCompareTab
from tabs.multi_compare.tests.runtime._session_harness import FakeCoreStore

from core.nav_surfaces import widget_owner_node, widget_region_id


class _FakeQSettings:
    """In-memory QSettings so session seeding never touches user config."""

    def __init__(self, *_args):
        self._mem: dict = {}

    def value(self, key, default=None):
        return self._mem.get(key, default)

    def setValue(self, key, value):
        self._mem[key] = value

    def sync(self):
        pass


def _memory_qsettings(monkeypatch):
    from tabs.use_cases import session_state as _mod

    fake = _FakeQSettings()
    monkeypatch.setattr(_mod, "QSettings", lambda *_a: fake)


def _context(core):
    return SimpleNamespace(
        store=core,
        _tr=lambda key, default=None: default or key,
        main_window=None,
        call_service=lambda *_a, **_k: None,
        settings=None,
    )


def _region_controls(region_id):
    from sli_ui_toolkit.managers import NavigationManager
    from core.nav_surfaces import iter_node_controls

    for node in NavigationManager.get_instance().layers:
        for region, control in iter_node_controls(node):
            if getattr(region, "id", None) == region_id:
                yield control.widget


def test_activation_registers_toolbar_and_footer_section(qapp, monkeypatch):
    _memory_qsettings(monkeypatch)
    core = FakeCoreStore(["mc-nav"])
    core.ensure_slot("mc-nav")
    tab = MultiCompareTab()
    page = tab.create_page(None, _context(core))
    tab.on_activated(_context(core))
    # The host shows the page when the tab becomes current; ownership lookups
    # (ToolbarRowsSection.owns) filter on row visibility, so mirror that.
    page.show()
    QTest.qWait(50)
    try:
        widget = tab._widget
        manager = NavigationManager.get_instance()

        assert widget_region_id(widget.toolbar) == "multi-compare"
        assert widget_region_id(widget.footer) == "multi-compare"
        assert widget_owner_node(widget.toolbar) is not None
        assert widget_owner_node(widget.toolbar.btn_add) is not None
        assert widget_owner_node(widget.footer.btn_save) is not None
        assert tab._nav_section is not None
        controls = list(_region_controls("multi-compare"))
        assert widget.toolbar.btn_add in controls
        assert widget.footer.btn_save in controls
    finally:
        tab.on_deactivated(_context(core))
        tab.dispose()


def test_section_rows_order_toolbar_above_footer(qapp, monkeypatch):
    """Rows order [toolbar, footer] proven by real traversal, not internals."""
    _memory_qsettings(monkeypatch)
    core = FakeCoreStore(["mc-nav"])
    core.ensure_slot("mc-nav")
    tab = MultiCompareTab()
    page = tab.create_page(None, _context(core))
    tab.on_activated(_context(core))
    page.show()
    QTest.qWait(50)
    try:
        widget = tab._widget
        NavigationManager.get_instance()

        widget.toolbar.btn_add.setFocus(Qt.FocusReason.OtherFocusReason)
        QTest.qWait(20)
        QTest.keyClick(widget.toolbar.btn_add, Qt.Key.Key_Down)
        QTest.qWait(20)
        assert QApplication.focusWidget() is widget.footer.btn_save

        QTest.keyClick(widget.footer.btn_save, Qt.Key.Key_Up)
        QTest.qWait(20)
        focused = QApplication.focusWidget()
        assert focused is not None
        assert focused is not widget.footer.btn_save
        assert widget.toolbar.isAncestorOf(focused)
    finally:
        tab.on_deactivated(_context(core))
        tab.dispose()


def test_deactivation_unregisters_section(qapp, monkeypatch):
    _memory_qsettings(monkeypatch)
    core = FakeCoreStore(["mc-nav"])
    core.ensure_slot("mc-nav")
    tab = MultiCompareTab()
    page = tab.create_page(None, _context(core))
    tab.on_activated(_context(core))
    page.show()
    QTest.qWait(50)
    widget = tab._widget
    manager = NavigationManager.get_instance()
    assert widget_region_id(widget.toolbar) == "multi-compare"  # precondition

    tab.on_deactivated(_context(core))
    assert widget_region_id(widget.toolbar) is None
    assert widget_region_id(widget.footer) is None
    tab.dispose()


def test_dispose_unregisters_section(qapp, monkeypatch):
    _memory_qsettings(monkeypatch)
    core = FakeCoreStore(["mc-nav"])
    core.ensure_slot("mc-nav")
    tab = MultiCompareTab()
    page = tab.create_page(None, _context(core))
    tab.on_activated(_context(core))
    page.show()
    QTest.qWait(50)
    widget = tab._widget
    manager = NavigationManager.get_instance()
    assert widget_region_id(widget.toolbar) == "multi-compare"  # precondition

    tab.dispose()
    assert widget_region_id(widget.toolbar) is None
    assert widget_region_id(widget.footer) is None
