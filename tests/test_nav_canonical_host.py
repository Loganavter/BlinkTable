"""Focused canonical host declaration tests (dialogs, escape, shell order)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from sli_ui_toolkit.managers import NavigationManager


def _qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _surface_node(root):
    """Live canonical surface node owned by *root*, or ``None``."""
    for node in NavigationManager.get_instance().layers:
        if node.owner is root and getattr(node, "surface", None) is not None:
            return node
    return None


def test_message_dialog_declares_title_then_body_and_escape_rejects(qtbot):
    from core.nav_surfaces import iter_node_controls
    from shared_toolkit.ui.message_dialog import AppMessageDialog, MessageKind

    dialog = AppMessageDialog(
        None,
        kind=MessageKind.WARNING,
        title="Watch out",
        text="Something happened.",
        checkbox_text="Remember",
        cancel_text="Cancel",
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)

    layers = list(NavigationManager.get_instance().layers)
    node = next(node for node in layers if node.owner is dialog)
    region_ids = [region.id for region in node.regions]
    assert region_ids == ["title-bar", "message"], region_ids
    controls = [c.widget for _r, c in iter_node_controls(node)]
    assert dialog._ok_button in controls
    assert dialog._checkbox in controls

    dialog._checkbox.setFocus(Qt.FocusReason.OtherFocusReason)
    qtbot.waitUntil(lambda: QApplication.focusWidget() is dialog._checkbox, timeout=2000)
    qtbot.keyClick(dialog._checkbox, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=2000)


def test_dialog_rows_walk_with_canonical_regions(qtbot):
    from shared_toolkit.ui.text_input_dialog import AppTextInputDialog

    dialog = AppTextInputDialog(None, title="Rename", prompt="New name", text="old")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog._line_edit.setFocus(Qt.FocusReason.OtherFocusReason)
    qtbot.waitUntil(
        lambda: QApplication.focusWidget() is dialog._line_edit, timeout=2000
    )
    qtbot.keyClick(dialog._line_edit, Qt.Key.Key_Down)
    qtbot.waitUntil(
        lambda: QApplication.focusWidget() in (dialog._cancel_button, dialog._ok_button),
        timeout=2000,
    )


def _kbd_focus(widget) -> None:
    from PySide6.QtTest import QTest

    widget.clearFocus()
    QTest.keyClick(widget, Qt.Key.Key_F1)
    widget.setFocus(Qt.FocusReason.OtherFocusReason)
    QApplication.processEvents()


def test_containers_mode_splits_visual_bands_and_excludes_hidden_disabled(qtbot):
    """Containers mode follows visual rows, not x-order of all descendants."""
    from PySide6.QtWidgets import (
        QHBoxLayout,
        QLineEdit,
        QPushButton,
        QScrollArea,
        QVBoxLayout,
        QWidget,
    )

    from core.nav_surfaces import (
        NavRegion,
        container_control_rows,
        declare_surface_region,
        refresh_surface,
        undeclare,
    )

    host = QWidget()
    host.resize(400, 400)
    outer = QVBoxLayout(host)
    container = QWidget(host)
    col = QVBoxLayout(container)
    col.setContentsMargins(0, 0, 0, 0)
    col.setSpacing(8)
    top = QPushButton("top", container)
    middle = QPushButton("middle", container)
    bottom = QPushButton("bottom", container)
    for btn in (top, middle, bottom):
        col.addWidget(btn)

    pair_row = QWidget(container)
    pair_layout = QHBoxLayout(pair_row)
    pair_layout.setContentsMargins(0, 0, 0, 0)
    left = QPushButton("left", pair_row)
    right = QPushButton("right", pair_row)
    pair_layout.addWidget(left)
    pair_layout.addWidget(right)
    col.addWidget(pair_row)

    hidden = QPushButton("hidden", container)
    hidden.hide()
    disabled = QPushButton("disabled", container)
    disabled.setEnabled(False)
    hidden_edit = QLineEdit(container)
    hidden_edit.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    hidden_edit.hide()
    scroll = QScrollArea(container)
    scroll.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    outer.addWidget(container)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)

    declare_surface_region(
        host,
        NavRegion(
            id="bands-test",
            owner=host,
            rows=lambda: container_control_rows(container, host),
        ),
    )
    try:
        refresh_surface(host)
        layers = list(NavigationManager.get_instance().layers)
        node = next(
            n for n in layers if any(getattr(r, "id", None) == "bands-test" for r in n.regions)
        )
        rows = [[c.widget for c in row] for row in _grouped_rows(node)]
        assert rows == [
            [top],
            [middle],
            [bottom],
            [left, right],
        ], rows
        assert hidden not in [w for row in rows for w in row]
        assert disabled not in [w for row in rows for w in row]
        assert hidden_edit not in [w for row in rows for w in row]
        assert scroll not in [w for row in rows for w in row]
    finally:
        undeclare(host)


def _grouped_rows(node):
    rows = []
    for region in node.regions:
        source = region.rows
        raw = source() if callable(source) else source
        for item in raw or ():
            rows.append(list(item) if isinstance(item, (list, tuple)) else [item])
    return rows


def test_containers_mode_single_horizontal_row_stays_one_row(qtbot):
    from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

    from core.nav_surfaces import (
        NavRegion,
        container_control_rows,
        declare_surface_region,
        iter_node_controls,
        undeclare,
    )

    host = QWidget()
    host.resize(300, 100)
    row = QWidget(host)
    layout = QHBoxLayout(row)
    a = QPushButton("a", row)
    b = QPushButton("b", row)
    layout.addWidget(a)
    layout.addWidget(b)
    host.setLayout(QHBoxLayout())
    host.layout().addWidget(row)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    declare_surface_region(
        host,
        NavRegion(
            id="single-band",
            owner=host,
            rows=lambda: container_control_rows(row, host),
        ),
    )
    try:
        layers = list(NavigationManager.get_instance().layers)
        node = next(
            n for n in layers if any(getattr(r, "id", None) == "single-band" for r in n.regions)
        )
        controls = [c.widget for _r, c in iter_node_controls(node)]
        assert controls == [a, b], controls
        assert len(_grouped_rows(node)) == 1
        assert [c.widget for c in _grouped_rows(node)[0]] == [a, b]
    finally:
        undeclare(host)


def test_explicit_and_control_members_preserved(qtbot):
    from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

    from sli_ui_toolkit.managers import ControlCapability, NavigationControl

    from core.nav_surfaces import NavRegion, declare_surface_region, undeclare

    host = QWidget()
    host.resize(300, 100)
    row = QWidget(host)
    layout = QHBoxLayout(row)
    a = QPushButton("a", row)
    b = QPushButton("b", row)
    layout.addWidget(a)
    layout.addWidget(b)
    host.setLayout(QHBoxLayout())
    host.layout().addWidget(row)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)

    escaped = []
    control_a = NavigationControl(
        a,
        capabilities={ControlCapability.TEXT_CARET},
        on_escape=lambda: escaped.append("a") or True,
    )
    control_b = NavigationControl(b)
    try:
        declare_surface_region(
            host,
            NavRegion(
                id="explicit-ctl",
                owner=host,
                rows=lambda: [[control_a, control_b]],
            ),
        )
        layers = list(NavigationManager.get_instance().layers)
        node = next(
            n
            for n in layers
            if any(getattr(r, "id", None) == "explicit-ctl" for r in n.regions)
        )
        rows = _grouped_rows(node)
        assert len(rows) == 1, rows
        assert rows[0][0] is control_a
        assert rows[0][1] is control_b
        undeclare(host)
        assert control_a.on_escape() is True
        assert escaped == ["a"]
    finally:
        undeclare(host)


class _LinkedExtension(QWidget):
    def __init__(self, parent=None):
        from PySide6.QtWidgets import QPushButton

        super().__init__(parent)
        self._target = QPushButton("ext-child", self)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.entered = 0
        self.show()

    def focus_first_child(self) -> bool:
        self.entered += 1
        self._target.setFocus(Qt.FocusReason.OtherFocusReason)
        return True


def test_extension_entry_from_non_last_toolbar_row(qtbot):
    """Down from any toolbar member enters a side-linked extension."""
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

    from sli_ui_toolkit.managers import bind_group_flyout

    from core.nav_surfaces import (
        NavRegion,
        container_control_rows,
        declare_surface_region,
        undeclare,
    )

    host = QWidget()
    host.resize(400, 300)
    outer = QVBoxLayout(host)
    toolbar = QWidget(host)
    bar = QHBoxLayout(toolbar)
    bar.setContentsMargins(0, 0, 0, 0)
    button_a = QPushButton("a", toolbar)
    button_b = QPushButton("b", toolbar)
    bar.addWidget(button_a)
    bar.addWidget(button_b)
    below_row = QWidget(host)
    below_layout = QHBoxLayout(below_row)
    below_button = QPushButton("below", below_row)
    below_layout.addWidget(below_button)
    outer.addWidget(toolbar)
    outer.addWidget(below_row)

    ext = _LinkedExtension(host)
    ext_child = ext._target
    bind_group_flyout(toolbar, ext, side="below")

    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    assert ext.isVisible()
    declare_surface_region(
        host,
        NavRegion(
            id="ext-host",
            owner=host,
            rows=lambda: container_control_rows(toolbar, host)
            + container_control_rows(below_row, host),
        ),
    )
    try:
        _kbd_focus(button_a)
        assert QApplication.focusWidget() is button_a
        QTest.keyClick(button_a, Qt.Key.Key_Down)
        QApplication.processEvents()
        assert ext.entered == 1
        assert QApplication.focusWidget() is ext_child

        _kbd_focus(button_b)
        QTest.keyClick(button_b, Qt.Key.Key_Down)
        QApplication.processEvents()
        assert ext.entered == 2
        assert QApplication.focusWidget() is ext_child
    finally:
        undeclare(host)
        ext.deleteLater()


def test_extension_side_mapping_and_transient_layer_priority(qtbot):
    """Up/Down/Left/Right map to above/below/left/right; transient layer wins."""
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

    from sli_ui_toolkit.managers import (
        NavigationNode,
        NavigationRegion,
        bind_flyout,
    )

    from core.nav_surfaces import (
        NavRegion,
        container_control_rows,
        declare_surface_region,
        undeclare,
    )

    manager = NavigationManager.get_instance()
    host = QWidget()
    host.resize(400, 300)
    outer = QVBoxLayout(host)
    row = QWidget(host)
    layout = QHBoxLayout(row)
    anchor = QPushButton("anchor", row)
    layout.addWidget(anchor)
    other = QPushButton("other", row)
    layout.addWidget(other)
    outer.addWidget(row)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    declare_surface_region(
        host,
        NavRegion(
            id="side-host",
            owner=host,
            rows=lambda: container_control_rows(row, host),
        ),
    )

    ext = _LinkedExtension(host)
    child = ext._target
    flyout = QWidget()
    flyout.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    flyout_child = QPushButton("flyout-child", flyout)
    flyout.hide()
    transient = NavigationNode(
        flyout,
        "flyout",
        regions=(
            NavigationRegion(
                layout="rows",
                id="transient-flyout",
                rows=lambda: [[flyout_child]],
            ),
        ),
    )
    try:
        for key, side in (
            (Qt.Key.Key_Up, "above"),
            (Qt.Key.Key_Left, "left"),
            (Qt.Key.Key_Right, "right"),
            (Qt.Key.Key_Down, "below"),
        ):
            bind_flyout(anchor, ext, side=side)
            _kbd_focus(anchor)
            QTest.keyClick(anchor, key)
            QApplication.processEvents()
            assert QApplication.focusWidget() is child, (side, QApplication.focusWidget())

        # With a canonical transient layer on top, its keys are not bypassed.
        ext.entered = 0
        manager.push_layer(transient)
        flyout.show()
        QApplication.processEvents()
        flyout_child.setFocus(Qt.FocusReason.OtherFocusReason)
        QApplication.processEvents()
        assert QApplication.focusWidget() is flyout_child
        assert list(manager.layers)[-1] is transient
        assert manager.layers[-1].kind == "flyout"
        QTest.keyClick(flyout_child, Qt.Key.Key_Down)
        QApplication.processEvents()
        assert ext.entered == 0
    finally:
        if transient in list(manager.layers):
            manager.pop_layer(transient)
        undeclare(host)
        ext.deleteLater()


def _two_region_host(qtbot):
    from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout

    from core.nav_surfaces import NavRegion, declare_surface_region

    host = QWidget()
    host.resize(360, 200)
    outer = QVBoxLayout(host)
    region_a = QWidget(host)
    region_b = QWidget(host)
    a = QPushButton("a", region_a)
    b = QPushButton("b", region_b)
    region_a.setLayout(QHBoxLayout())
    region_a.layout().addWidget(a)
    region_b.setLayout(QHBoxLayout())
    region_b.layout().addWidget(b)
    outer.addWidget(region_a)
    outer.addWidget(region_b)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    declare_surface_region(
        host, NavRegion(id="reg-a", owner=region_a, rows=lambda: [[a]])
    )
    declare_surface_region(
        host, NavRegion(id="reg-b", owner=region_b, rows=lambda: [[b]])
    )
    return host, region_a, region_b, a, b


def test_value_pill_base_layer_keeps_host_node_and_sub_targets(qtbot, qapp, monkeypatch):
    """A visible scroll-value pill must not rebuild the host base surface."""
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout

    from core.nav_surfaces import (
        NavRegion,
        declare_surface_region,
        iter_node_controls,
        refresh_surface,
        undeclare,
        with_linked_extension_entry,
    )
    from ui.widgets.scroll_value_button import ScrollValueButton

    manager = NavigationManager.get_instance()
    host = QWidget()
    host.resize(320, 200)
    outer = QVBoxLayout(host)
    row = QWidget(host)
    row_layout = QHBoxLayout(row)
    row_layout.setContentsMargins(0, 0, 0, 0)
    button = ScrollValueButton(icon=None, min_value=0, max_value=10, start=4)
    sibling = QPushButton("sibling", row)
    row_layout.addWidget(button)
    row_layout.addWidget(sibling)
    outer.addWidget(row)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    declare_surface_region(
        host,
        NavRegion(
            id="pill-host",
            owner=host,
            rows=lambda b=button, s=sibling: [
                [with_linked_extension_entry(b)],
                [s],
            ],
        ),
    )
    node = _surface_node(host)
    assert node is not None
    left_calls: list[int] = []
    declares: list[object] = []
    original_declare = manager.declare_surface

    def _spy_declare(*args, **kwargs):
        declares.append(original_declare(*args, **kwargs))
        return declares[-1]

    monkeypatch.setattr(manager, "declare_surface", _spy_declare)
    try:
        _kbd_focus(button)
        qapp.processEvents()
        pill = button._flyout
        assert pill is not None and pill.isVisible()
        assert any(
            getattr(layer, "owner", None) is pill
            for layer in manager.layers
            if getattr(layer, "kind", "") == "base"
        )
        assert _surface_node(host) is node
        # Register the painted sub-target on the pill (the focus In filter keeps
        # the incoming widget's sub-targets; push_layer cleared earlier ones).
        manager._activate_sub_target(pill, "pill-probe", None, lambda: left_calls.append(1))
        declares.clear()

        QTest.keyClick(button, Qt.Key.Key_Up)
        qapp.processEvents()
        assert pill.hasFocus()
        assert _surface_node(host) is node
        assert declares == []
        assert id(pill) in manager._active_sub_targets
        assert left_calls == []

        before = button.get_value()
        QTest.keyClick(pill, Qt.Key.Key_Right)
        qapp.processEvents()
        assert button.get_value() == before + 1
        QTest.keyClick(pill, Qt.Key.Key_Down)
        qapp.processEvents()
        assert QApplication.focusWidget() is button
        assert _surface_node(host) is node
        assert declares == []

        manager._activate_sub_target(button, "btn-probe", None, lambda: left_calls.append(1))
        left_calls.clear()
        refresh_surface(host)
        qapp.processEvents()
        assert _surface_node(host) is node
        assert declares == []
        assert id(button) in manager._active_sub_targets
        assert left_calls == []
        assert any(layer is node for layer in manager.layers)

        sibling.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        assert _surface_node(host) is node
        assert declares == []
        assert button in [c.widget for _r, c in iter_node_controls(node)]
    finally:
        button._hide_flyout()
        manager._clear_active_sub_targets()
        undeclare(host)
        qapp.processEvents()


def test_show_hide_non_control_keeps_host_node_and_sub_targets(qtbot, qapp):
    """Showing/hiding a non-control child must not re-declare the host surface."""
    from PySide6.QtWidgets import QLabel

    from core.nav_surfaces import undeclare

    manager = NavigationManager.get_instance()
    host, region_a, _region_b, a, _b = _two_region_host(qtbot)
    node = _surface_node(host)
    assert node is not None
    decor = QLabel("decor", region_a)
    decor.hide()
    probe = QApplication.focusWidget() or a
    left_calls: list[int] = []
    declares: list[object] = []
    original_declare = manager.declare_surface

    def _spy_declare(*args, **kwargs):
        declares.append(original_declare(*args, **kwargs))
        return declares[-1]

    manager.declare_surface = _spy_declare
    manager._activate_sub_target(probe, "probe", None, lambda: left_calls.append(1))
    try:
        for visible in (True, False):
            decor.setVisible(visible)
            qapp.processEvents()
            assert _surface_node(host) is node
            assert declares == []
            assert id(probe) in manager._active_sub_targets
            assert left_calls == []
    finally:
        manager.declare_surface = original_declare
        manager._deactivate_sub_target(id(probe))
        undeclare(host)
        qapp.processEvents()


def test_hiding_and_showing_region_updates_controls_and_edges(qtbot, qapp):
    """Hiding a declared region drops its controls and geometry re-links regions."""
    from PySide6.QtTest import QTest

    from core.nav_surfaces import iter_node_controls, undeclare

    host, _region_a, region_b, a, b = _two_region_host(qtbot)
    first = _surface_node(host)
    assert first is not None
    assert [c.widget for _r, c in iter_node_controls(first)] == [a, b]
    try:
        region_b.hide()
        qapp.processEvents()
        second = _surface_node(host)
        assert second is not None
        assert [c.widget for _r, c in iter_node_controls(second)] == [a]
        a.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        QTest.keyClick(a, Qt.Key.Key_Down)
        qapp.processEvents()
        assert QApplication.focusWidget() is a

        region_b.show()
        qapp.processEvents()
        third = _surface_node(host)
        assert third is not None
        assert [c.widget for _r, c in iter_node_controls(third)] == [a, b]
        a.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        QTest.keyClick(a, Qt.Key.Key_Down)
        qapp.processEvents()
        assert QApplication.focusWidget() is b
    finally:
        undeclare(host)
        qapp.processEvents()


def test_live_provider_control_change_updates_surface(qtbot, qapp):
    """A control appearing/disappearing in the row provider resolves live."""
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton, QVBoxLayout

    from core.nav_surfaces import (
        NavRegion,
        declare_surface_region,
        iter_node_controls,
        undeclare,
    )

    host = QWidget()
    host.resize(300, 120)
    host.setLayout(QVBoxLayout())
    a = QPushButton("a", host)
    extra = QPushButton("extra", host)
    extra.hide()
    provider = lambda: [[a] + ([extra] if extra.isVisible() else [])]
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    declare_surface_region(
        host,
        NavRegion(id="live-provider", owner=host, rows=provider),
    )
    first = _surface_node(host)
    assert first is not None
    assert [c.widget for _r, c in iter_node_controls(first)] == [a]
    try:
        extra.show()
        QTest.qWait(10)
        qapp.processEvents()
        node = _surface_node(host)
        assert node is first
        assert [c.widget for _r, c in iter_node_controls(node)] == [a, extra]

        extra.hide()
        QTest.qWait(10)
        qapp.processEvents()
        assert _surface_node(host) is first
        assert [c.widget for _r, c in iter_node_controls(_surface_node(host))] == [a]
    finally:
        undeclare(host)
        qapp.processEvents()


def test_redeclare_updates_edges_and_rows_and_is_idempotent(qtbot, qapp):
    """Explicit re-declaration refreshes on change and stays stable otherwise."""
    from PySide6.QtWidgets import QHBoxLayout, QPushButton

    from core.nav_surfaces import (
        NavRegion,
        declare_surface_region,
        iter_node_controls,
        refresh_surface,
        undeclare,
        with_linked_extension_entry,
    )

    host = QWidget()
    host.resize(300, 120)
    row = QWidget(host)
    row.setLayout(QHBoxLayout())
    a = QPushButton("a", row)
    b = QPushButton("b", row)
    row.layout().addWidget(a)
    row.layout().addWidget(b)
    host.setLayout(QHBoxLayout())
    host.layout().addWidget(row)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    declare_surface_region(
        host,
        NavRegion(
            id="re-declare",
            owner=host,
            rows=lambda: [[a]],
            edges={"down": "consume"},
        ),
    )
    first = _surface_node(host)
    assert first is not None
    refresh_surface(host)
    assert _surface_node(host) is first
    try:
        declare_surface_region(
            host,
            NavRegion(
                id="re-declare",
                owner=host,
                rows=lambda: [[a, b]],
                edges={"up": "wrap", "down": "wrap"},
            ),
        )
        node = _surface_node(host)
        assert node is not first
        assert [c.widget for _r, c in iter_node_controls(node)] == [a, b]
        assert node.regions[0].edges["up"] == "wrap"
        assert node.regions[0].edges["down"] == "wrap"
    finally:
        undeclare(host)
        qapp.processEvents()


def test_exact_leaf_wins_over_later_container_base_ancestor(qtbot):
    """An exact leaf in host rows outranks a later container base's ancestor control."""
    from PySide6.QtWidgets import QHBoxLayout, QPushButton

    from core.nav_surfaces import (
        NavRegion,
        declare_surface_region,
        undeclare,
        widget_owner_node,
        widget_region_id,
    )

    host = QWidget()
    host.resize(320, 200)
    host.setLayout(QHBoxLayout())
    container = QWidget(host)
    container.setObjectName("scroll-like")
    container_layout = QHBoxLayout(container)
    container_layout.setContentsMargins(0, 0, 0, 0)
    leaf = QPushButton("leaf", container)
    container_layout.addWidget(leaf)
    host.layout().addWidget(container)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)

    declare_surface_region(
        host,
        NavRegion(id="host-rows", owner=host, rows=lambda: [[leaf]]),
    )
    host_node = _surface_node(host)
    declare_surface_region(
        container,
        NavRegion(
            id="container-region",
            owner=container,
            rows=lambda: [[container]],
        ),
    )
    try:
        assert widget_owner_node(leaf) is host_node
        assert widget_region_id(leaf) == "host-rows"
        assert widget_region_id(container) == "container-region"
    finally:
        undeclare(container)
        undeclare(host)
        QApplication.processEvents()


def test_host_root_button_wins_over_toolkit_base_redeclaring_it(qtbot):
    """Host root surface outranks a non-host base layer with the same exact button."""
    from PySide6.QtWidgets import QHBoxLayout, QPushButton

    from sli_ui_toolkit.managers import NavigationRegion

    from core.nav_surfaces import (
        NavRegion,
        declare_surface_region,
        undeclare,
        widget_owner_node,
        widget_region_id,
    )

    manager = NavigationManager.get_instance()
    host = QWidget()
    host.resize(320, 200)
    host.setLayout(QHBoxLayout())
    bar = QWidget(host)
    bar_layout = QHBoxLayout(bar)
    bar_layout.setContentsMargins(0, 0, 0, 0)
    close = QPushButton("×", bar)
    bar_layout.addWidget(close)
    host.layout().addWidget(bar)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)

    declare_surface_region(
        host,
        NavRegion(id="title-bar", owner=host, rows=lambda: [[close]]),
    )
    host_node = _surface_node(host)
    toolkit_layer = manager.declare_surface(
        bar,
        (
            NavigationRegion(
                layout="rows",
                id="title-controls",
                rows=lambda: [[close]],
            ),
        ),
        kind="base",
    )
    try:
        assert widget_owner_node(close) is host_node
        assert widget_region_id(close) == "title-bar"
        popup_owner = QWidget()
        popup_owner.resize(100, 40)
        popup_owner.show()
        transient = manager.push_layer(
            popup_owner,
            regions=(NavigationRegion(layout="rows", id="popup-rows", rows=lambda: [[close]]),),
            kind="popup",
        )
        try:
            assert widget_owner_node(close) is transient
            assert widget_region_id(close) == "popup-rows"
        finally:
            manager.pop_layer(transient)
            popup_owner.hide()
            popup_owner.deleteLater()
    finally:
        stack = getattr(manager, "_navigation_layers", None)
        if stack is not None and toolkit_layer in stack:
            stack.remove(toolkit_layer)
        undeclare(host)
        QApplication.processEvents()


# ---------------------------------------------------------------------------
# Click-origin integration on canonical host surfaces
# ---------------------------------------------------------------------------


def _click_manager():
    return NavigationManager.get_instance()


def _click_widget(widget, qapp, local=None) -> None:
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest

    QTest.mouseClick(
        widget,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        local if local is not None else widget.rect().center(),
    )
    qapp.processEvents()


def _press_key(widget, key, qapp) -> None:
    from PySide6.QtTest import QTest

    QTest.keyClick(widget, key)
    qapp.processEvents()


def _host_with_anchor(qtbot, qapp, size=(520, 320)):
    from core.nav_surfaces import undeclare

    host = QWidget()
    host.resize(*size)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    QApplication.setActiveWindow(host)
    qapp.processEvents()
    return host, None, lambda: undeclare(host)


def _nav_buttons(host, specs, **kw):
    from PySide6.QtWidgets import QPushButton

    from core.nav_surfaces import NavRegion, declare_surface_region

    buttons = []
    for name, x, y, w, h in specs:
        btn = QPushButton(name, host)
        btn.setGeometry(x, y, w, h)
        btn.show()
        buttons.append(btn)
    region = NavRegion(
        id=kw.get("tag", "nav-buttons"),
        owner=host,
        rows=lambda bs=buttons: [[b for b in bs]],
        edges=kw.get("edges") or {},
    )
    handle = declare_surface_region(host, region)
    return buttons, handle


def test_host_label_click_then_arrow_originates_at_click_point(qtbot, qapp):
    """Click a real QLabel sibling then one arrow: origin is the click, not stale focus."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QLabel

    manager = _click_manager()
    host, _state, cleanup = _host_with_anchor(qtbot, qapp)
    (b1, b2, b3, b4), handle = _nav_buttons(
        host,
        [
            ("b1", 20, 20, 80, 28),
            ("b2", 180, 20, 80, 28),
            ("b3", 20, 110, 80, 28),
            ("b4", 180, 110, 80, 28),
        ],
        tag="click-origin-host",
    )
    label = QLabel("scope label", host)
    label.setGeometry(40, 22, 220, 24)
    label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    label.show()
    qapp.processEvents()
    try:
        node = _surface_node(host)
        assert node is not None and node.owner is host
        hits = manager.visible_control_hits(node)
        assert [h.control.widget for h in hits] == [b1, b2, b3, b4]

        b4.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        assert QApplication.focusWidget() is b4

        _click_widget(label, qapp, QPoint(10, 12))
        origin = manager.click_origin()
        assert origin is not None
        assert origin[1] is label
        assert origin[2] == node.layer_id
        assert manager._realign.realign_pending is True

        _press_key(QApplication.focusWidget() or host, Qt.Key.Key_Right, qapp)
        assert QApplication.focusWidget() is b2, (
            "click a label in the top row band then Right must originate at the "
            "click point and step there, not from stale focus on b4"
        )
    finally:
        handle.unregister()
        cleanup()
        qapp.processEvents()


def test_host_nonzero_window_origin_click_still_maps_spatial_neighbors(qtbot, qapp):
    """Window-local rects and click conversion survive a moved top-level window."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QLabel

    manager = _click_manager()
    host, state, cleanup = _host_with_anchor(qtbot, qapp)
    host.move(360, 240)
    qapp.processEvents()
    assert host.pos() != QPoint(0, 0)
    (b1, b2, b3, b4), handle = _nav_buttons(
        host,
        [
            ("b1", 20, 20, 80, 28),
            ("b2", 180, 20, 80, 28),
            ("b3", 20, 110, 80, 28),
            ("b4", 180, 110, 80, 28),
        ],
        tag="moved-window-origin",
    )
    label = QLabel("scope label", host)
    label.setGeometry(50, 22, 220, 24)
    label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    label.show()
    qapp.processEvents()
    try:
        assert _surface_node(host) is not None
        _click_widget(label, qapp, QPoint(10, 12))
        assert manager.click_origin()[1] is label
        _press_key(QApplication.focusWidget() or host, Qt.Key.Key_Right, qapp)
        assert QApplication.focusWidget() is b2

        _click_widget(label, qapp, QPoint(10, 12))
        _press_key(QApplication.focusWidget() or host, Qt.Key.Key_Down, qapp)
        assert QApplication.focusWidget() is b3
    finally:
        handle.unregister()
        cleanup()
        qapp.processEvents()


def test_host_wide_button_right_edge_click_off_band_consumes_without_moving(qtbot, qapp):
    """Off-band neighbours are not chosen by a centre/nearest fallback."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QPushButton

    from core.nav_surfaces import NavRegion, declare_surface_region

    manager = _click_manager()
    host, _state, cleanup = _host_with_anchor(qtbot, qapp, (600, 360))
    main_owner = QWidget(host)
    main_owner.setGeometry(0, 80, 520, 50)
    main_owner.show()
    wide = QPushButton("wide", main_owner)
    wide.setGeometry(10, 10, 500, 30)
    wide.show()
    left_owner = QWidget(host)
    left_owner.setGeometry(0, 0, 520, 320)
    left_owner.show()
    near_click = QPushButton("near", left_owner)
    near_click.setGeometry(340, 10, 100, 28)
    near_click.show()
    far_left = QPushButton("far", left_owner)
    far_left.setGeometry(10, 290, 100, 28)
    far_left.show()
    main_owner.raise_()
    qapp.processEvents()
    main_handle = declare_surface_region(
        host,
        NavRegion(
            id="wide-main",
            owner=main_owner,
            rows=lambda: [[wide]],
            edges={"left": "wide-left"},
        ),
    )
    left_handle = declare_surface_region(
        host,
        NavRegion(
            id="wide-left",
            owner=left_owner,
            rows=lambda: [[near_click], [far_left]],
            edges={"right": "wide-main"},
        ),
    )
    qapp.processEvents()
    try:
        _click_widget(wide, qapp, QPoint(wide.width() - 3, wide.height() // 2))
        assert manager.click_origin()[1] is wide
        _press_key(wide, Qt.Key.Key_Left, qapp)
        assert QApplication.focusWidget() is wide, (
            "Left from a right-edge click must consume when no control lies in "
            "the click point's perpendicular band (strict directional band, no "
            "nearest-by-centre fallback)"
        )
    finally:
        left_handle.unregister()
        main_handle.unregister()
        cleanup()
        qapp.processEvents()


def test_host_clickfocus_only_widget_never_chosen_as_realign_target(qtbot, qapp):
    from PySide6.QtWidgets import QPushButton

    from core.nav_surfaces import NavRegion, declare_surface_region

    manager = _click_manager()
    host, state, cleanup = _host_with_anchor(qtbot, qapp)
    click_only = QPushButton("click-only", host)
    click_only.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
    click_only.setGeometry(20, 20, 100, 28)
    click_only.show()
    tab_focus = QPushButton("tab-focus", host)
    tab_focus.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    tab_focus.setGeometry(180, 20, 100, 28)
    tab_focus.show()
    declare_surface_region(
        host,
        NavRegion(
            id="focus-policy-host",
            owner=host,
            rows=lambda: [[click_only], [tab_focus]],
        ),
    )
    qapp.processEvents()
    try:
        node = _surface_node(host)
        assert [h.control.widget for h in manager.visible_control_hits(node)] == [tab_focus]
        _click_widget(click_only, qapp)
        assert QApplication.focusWidget() is click_only
        _press_key(click_only, Qt.Key.Key_Right, qapp)
        assert QApplication.focusWidget() is not click_only
        assert QApplication.focusWidget() is tab_focus
    finally:
        cleanup()
        qapp.processEvents()


def test_host_transient_label_click_then_dismiss_cancels_realign(qtbot, qapp):
    """Popup label click, then popup hidden before arrow: no base control steals focus."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QLabel, QPushButton

    from sli_ui_toolkit.managers import NavigationRegion

    manager = _click_manager()
    host, _state, cleanup = _host_with_anchor(qtbot, qapp, (560, 320))
    (a, b, c), base_handle = _nav_buttons(
        host,
        [
            ("a", 20, 20, 80, 28),
            ("b", 140, 20, 80, 28),
            ("c", 260, 20, 80, 28),
        ],
        tag="base-under-popup",
    )
    c.setFocus(Qt.FocusReason.OtherFocusReason)
    qapp.processEvents()
    assert QApplication.focusWidget() is c

    popup = QWidget(host)
    popup.setGeometry(0, 0, 160, 100)
    label = QLabel("popup label", popup)
    label.setGeometry(20, 20, 120, 40)
    label.show()
    p1 = QPushButton("p1", popup)
    p1.setGeometry(10, 70, 50, 24)
    p1.show()
    p2 = QPushButton("p2", popup)
    p2.setGeometry(90, 70, 60, 24)
    p2.show()
    popup.show()
    qapp.processEvents()

    transient = manager.push_layer(
        popup,
        kind="popup",
        opener=c,
        regions=[
            NavigationRegion(
                layout="rows",
                id="pop",
                rows=[[p1, p2]],
            )
        ],
        on_close=popup.hide,
    )
    try:
        _click_widget(label, qapp, QPoint(40, 20))
        origin = manager.click_origin()
        assert origin is not None and origin[1] is label
        assert origin[2] == transient.layer_id
        assert manager._realign.realign_pending is True

        assert manager.pop_layer(transient) is True
        assert manager._realign.realign_pending is False
        assert manager.click_origin() is None
        assert QApplication.focusWidget() is c

        _press_key(c, Qt.Key.Key_Right, qapp)
        assert QApplication.focusWidget() is c, (
            "click realign on a dismissed popup must not re-anchor onto a base "
            "control revealed under the old click point"
        )
    finally:
        if transient in list(manager.layers):
            manager.pop_layer(transient)
        base_handle.unregister()
        cleanup()
        qapp.processEvents()


def test_host_hidden_transient_cancels_realign_on_arrow(qtbot, qapp):
    """Popup hidden without pop_layer: arrow validation cancels instead of base steal."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QLabel, QPushButton

    from sli_ui_toolkit.managers import NavigationRegion

    manager = _click_manager()
    host, _state, cleanup = _host_with_anchor(qtbot, qapp)
    (a, b), base_handle = _nav_buttons(
        host,
        [("a", 20, 20, 80, 28), ("b", 140, 20, 80, 28)],
        tag="base-under-hidden-popup",
    )
    a.setFocus(Qt.FocusReason.OtherFocusReason)
    qapp.processEvents()
    assert QApplication.focusWidget() is a

    popup = QWidget(host)
    popup.setGeometry(0, 0, 180, 100)
    label = QLabel("pop", popup)
    label.setGeometry(20, 20, 120, 40)
    label.show()
    p1 = QPushButton("p1", popup)
    p1.setGeometry(10, 70, 50, 24)
    p1.show()
    popup.show()
    qapp.processEvents()

    transient = manager.push_layer(
        popup,
        kind="popup",
        regions=[NavigationRegion(layout="rows", id="pop", rows=[[p1]])],
    )
    try:
        _click_widget(label, qapp, QPoint(40, 20))
        assert manager.click_origin() is not None
        popup.hide()
        qapp.processEvents()
        before = QApplication.focusWidget()

        assert manager._realign.realign_to_last_click(manager, direction="right") is False
        assert manager._realign.realign_pending is False
        assert manager.click_origin() is None
        assert QApplication.focusWidget() is before
    finally:
        if transient in list(manager.layers):
            manager.pop_layer(transient)
        base_handle.unregister()
        cleanup()
        qapp.processEvents()


def test_host_region_hide_show_cancels_stale_click_realign(qtbot, qapp):
    """Re-declaring host rows keeps click realign; hiding the host root cancels it."""
    from core.nav_surfaces import NavRegion, declare_surface_region

    manager = _click_manager()
    host, _state, cleanup = _host_with_anchor(qtbot, qapp)
    (a, b), handle = _nav_buttons(
        host,
        [("a", 20, 20, 80, 28), ("b", 140, 20, 80, 28)],
        tag="replaceable-host",
    )
    qapp.processEvents()
    try:
        _click_widget(b, qapp)
        assert manager._realign.realign_pending is True
        node = _surface_node(host)
        assert manager.click_origin()[2] == node.layer_id

        declare_surface_region(
            host,
            NavRegion(
                id="replaceable-host",
                owner=host,
                rows=lambda: [[a], [b]],
            ),
        )
        qapp.processEvents()
        new_node = _surface_node(host)
        assert new_node is not node
        assert manager._realign.realign_pending is True
        assert manager.click_origin() is not None
        assert manager.click_origin()[2] == new_node.layer_id

        _press_key(QApplication.focusWidget() or host, Qt.Key.Key_Right, qapp)
        assert QApplication.focusWidget() == b

        # Hiding the whole host root drops its surface; a later arrow must not
        # jump back to a stale click point.
        _click_widget(a, qapp)
        assert manager._realign.realign_pending is True
        host.hide()
        qapp.processEvents()
        assert manager._realign.realign_pending is False
        assert manager.click_origin() is None
    finally:
        host.show()
        handle.unregister()
        cleanup()
        qapp.processEvents()


def test_first_entry_extension_arrow_sets_keyboard_modality_and_ring(qtbot, qapp):
    """First Down into a linked extension must leave keyboard modality and ring on."""
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

    from sli_ui_toolkit.managers import bind_group_flyout
    from sli_ui_toolkit.widgets import Button

    from core.nav_surfaces import (
        NavRegion,
        container_control_rows,
        declare_surface_region,
        undeclare,
    )

    manager = _click_manager()
    host = QWidget()
    host.resize(420, 300)
    outer = QVBoxLayout(host)
    toolbar = QWidget(host)
    bar = QHBoxLayout(toolbar)
    bar.setContentsMargins(0, 0, 0, 0)
    anchor = Button(parent=toolbar)
    bar.addWidget(anchor)
    below_row = QWidget(host)
    below_layout = QHBoxLayout(below_row)
    below_button = Button(parent=below_row)
    below_layout.addWidget(below_button)
    outer.addWidget(toolbar)
    outer.addWidget(below_row)

    ext = _LinkedExtension(host)
    ext_child = Button(parent=ext)
    ext._target = ext_child
    bind_group_flyout(toolbar, ext, side="below")

    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    QApplication.setActiveWindow(host)
    declare_surface_region(
        host,
        NavRegion(
            id="ring-ext-host",
            owner=host,
            rows=lambda: container_control_rows(toolbar, host)
            + container_control_rows(below_row, host),
        ),
    )
    qapp.processEvents()
    try:
        _kbd_focus(anchor)
        assert QApplication.focusWidget() is anchor
        manager._last_input_keyboard = False
        anchor._keyboard_focus = False
        qapp.processEvents()

        QTest.keyClick(anchor, Qt.Key.Key_Down)
        qapp.processEvents()
        assert ext.entered == 1
        assert QApplication.focusWidget() is ext_child
        assert manager.last_input_was_keyboard() is True
        assert ext_child._keyboard_focus is True
    finally:
        undeclare(host)
        ext.deleteLater()
        qapp.processEvents()


def test_explicit_region_owner_ancestor_claims_label_region(qtbot, qapp):
    """An explicit entry whose owner is an ancestor of a label claims its region."""
    from PySide6.QtWidgets import QLabel, QVBoxLayout

    from sli_ui_toolkit.widgets import Button

    from core.nav_surfaces import (
        NavRegion,
        declare_surface_region,
        undeclare,
        widget_owner_node,
        widget_region_id,
    )

    host = QWidget()
    host.resize(360, 240)
    host.setLayout(QVBoxLayout())
    content = QWidget(host)
    content_layout = QVBoxLayout(content)
    title = QLabel("Create a workspace", content)
    title.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    subtitle = QLabel("Pick a session type to begin", content)
    subtitle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    card = Button(parent=content)
    content_layout.addWidget(title)
    content_layout.addWidget(subtitle)
    content_layout.addWidget(card)
    host.layout().addWidget(content)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    qapp.processEvents()
    declare_surface_region(
        host,
        NavRegion(id="session-picker", owner=content, rows=lambda: [[card]]),
    )
    try:
        node = _surface_node(host)
        assert widget_region_id(card) == "session-picker"
        assert widget_owner_node(card) is node
        assert widget_region_id(title) == "session-picker"
        assert widget_owner_node(title) is node
        assert widget_region_id(subtitle) == "session-picker"
        assert widget_owner_node(content) is node
    finally:
        undeclare(content)
        qapp.processEvents()
