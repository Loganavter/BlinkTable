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
        declare_rows_surface,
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

    declare_rows_surface(host, [container], tag="bands-test", mode="containers")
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

    from core.nav_surfaces import declare_rows_surface, iter_node_controls, undeclare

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
    declare_rows_surface(host, [row], tag="single-band", mode="containers")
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

    from core.nav_surfaces import declare_rows_surface, undeclare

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
        capabilities={ControlCapability.CARET},
        on_escape=lambda: escaped.append("a") or True,
    )
    control_b = NavigationControl(b)
    try:
        for tag, mode in (("explicit-ctl", "explicit"), ("containers-ctl", "containers")):
            declare_rows_surface(host, [(control_a, control_b)], tag=tag, mode=mode)
            layers = list(NavigationManager.get_instance().layers)
            node = next(
                n for n in layers if any(getattr(r, "id", None) == tag for r in n.regions)
            )
            rows = _grouped_rows(node)
            assert len(rows) == 1, (tag, rows)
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

    from core.nav_surfaces import declare_rows_surface, undeclare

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
    declare_rows_surface(host, [toolbar, below_row], tag="ext-host", mode="containers")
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

    from core.nav_surfaces import declare_rows_surface, undeclare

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
    declare_rows_surface(host, [row], tag="side-host", mode="containers")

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

    from core.nav_surfaces import declare_rows_surface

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
    declare_rows_surface(region_a, [[a]], tag="reg-a", root=host, mode="explicit")
    declare_rows_surface(region_b, [[b]], tag="reg-b", root=host, mode="explicit")
    return host, region_a, region_b, a, b


def test_value_pill_base_layer_keeps_host_node_and_sub_targets(qtbot, qapp, monkeypatch):
    """A visible scroll-value pill must not rebuild the host base surface."""
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout

    from core.nav_surfaces import (
        _reassert_surfaces,
        _root_state,
        declare_rows_surface,
        iter_node_controls,
        refresh_surface,
        undeclare,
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
    declare_rows_surface(host, ([button], [sibling]), tag="pill-host", mode="explicit")
    state = _root_state(host, create=False)
    assert state is not None
    node = state.node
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
        assert state.node is node
        # Register the painted sub-target on the pill (the focus In filter keeps
        # the incoming widget's sub-targets; push_layer cleared earlier ones).
        manager._activate_sub_target(pill, "pill-probe", None, lambda: left_calls.append(1))
        declares.clear()

        QTest.keyClick(button, Qt.Key.Key_Up)
        qapp.processEvents()
        assert pill.hasFocus()
        assert state.node is node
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
        assert state.node is node
        assert declares == []

        manager._activate_sub_target(button, "btn-probe", None, lambda: left_calls.append(1))
        left_calls.clear()
        _reassert_surfaces()
        refresh_surface(host)
        qapp.processEvents()
        assert state.node is node
        assert declares == []
        assert id(button) in manager._active_sub_targets
        assert left_calls == []
        assert any(layer is node for layer in manager.layers)

        sibling.setFocus(Qt.FocusReason.OtherFocusReason)
        qapp.processEvents()
        assert state.node is node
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

    from core.nav_surfaces import _root_state, undeclare

    manager = NavigationManager.get_instance()
    host, region_a, _region_b, a, _b = _two_region_host(qtbot)
    state = _root_state(host, create=False)
    node = state.node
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
            assert state.node is node
            assert declares == []
            assert id(probe) in manager._active_sub_targets
            assert left_calls == []
    finally:
        manager.declare_surface = original_declare
        manager._deactivate_sub_target(id(probe))
        undeclare(host)
        qapp.processEvents()


def test_hiding_and_showing_region_updates_controls_and_edges(qtbot, qapp):
    """Hiding a declared region drops its controls and re-links up/down edges."""
    from core.nav_surfaces import _root_state, iter_node_controls, undeclare

    host, _region_a, region_b, a, b = _two_region_host(qtbot)
    state = _root_state(host, create=False)
    first = state.node
    assert [c.widget for _r, c in iter_node_controls(first)] == [a, b]
    assert first.regions[0].edges["down"] == "reg-b"
    assert first.regions[1].edges["up"] == "reg-a"
    try:
        region_b.hide()
        qapp.processEvents()
        second = state.node
        assert second is not first
        assert [c.widget for _r, c in iter_node_controls(second)] == [a]
        assert second.regions[0].edges["down"] == "consume"

        region_b.show()
        qapp.processEvents()
        third = state.node
        assert third is not second
        assert [c.widget for _r, c in iter_node_controls(third)] == [a, b]
        assert third.regions[0].edges["down"] == "reg-b"
        assert third.regions[1].edges["up"] == "reg-a"
    finally:
        undeclare(host)
        qapp.processEvents()


def test_live_provider_control_change_updates_surface(qtbot, qapp):
    """A control appearing/disappearing in the row provider rebuilds the node."""
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton, QVBoxLayout

    from core.nav_surfaces import (
        _root_state,
        declare_rows_surface,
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
    declare_rows_surface(host, provider, tag="live-provider", mode="explicit")
    state = _root_state(host, create=False)
    first = state.node
    assert [c.widget for _r, c in iter_node_controls(first)] == [a]
    try:
        extra.show()
        QTest.qWait(10)
        qapp.processEvents()
        second = state.node
        assert second is not first
        assert [c.widget for _r, c in iter_node_controls(second)] == [a, extra]

        extra.hide()
        QTest.qWait(10)
        qapp.processEvents()
        assert state.node is not second
        assert [c.widget for _r, c in iter_node_controls(state.node)] == [a]
    finally:
        undeclare(host)
        qapp.processEvents()


def test_redeclare_updates_edges_and_rows_and_is_idempotent(qtbot, qapp):
    """Explicit re-declaration refreshes on change and stays stable otherwise."""
    from PySide6.QtWidgets import QHBoxLayout, QPushButton

    from core.nav_surfaces import (
        _root_state,
        declare_rows_surface,
        iter_node_controls,
        refresh_surface,
        undeclare,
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
    declare_rows_surface(
        host, [[a]], tag="re-declare", mode="explicit", root=host, edges={"down": "consume"}
    )
    state = _root_state(host, create=False)
    first = state.node
    refresh_surface(host)
    assert state.node is first
    try:
        declare_rows_surface(
            host,
            [[a, b]],
            tag="re-declare",
            mode="explicit",
            root=host,
            wrap=True,
        )
        assert state.node is not first
        assert [c.widget for _r, c in iter_node_controls(state.node)] == [a, b]
        assert state.node.regions[0].edges["up"] == "wrap"
        assert state.node.regions[0].edges["down"] == "wrap"
    finally:
        undeclare(host)
        qapp.processEvents()


def test_exact_leaf_wins_over_later_container_base_ancestor(qtbot):
    """An exact leaf in host rows outranks a later container base's ancestor control."""
    from PySide6.QtWidgets import QHBoxLayout, QPushButton

    from core.nav_surfaces import (
        _root_state,
        declare_rows_surface,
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

    declare_rows_surface(host, [[leaf]], tag="host-rows", mode="explicit", root=host)
    host_node = _root_state(host, create=False).node
    declare_rows_surface(
        container,
        [[container]],
        tag="container-region",
        mode="explicit",
        root=container,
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
        _root_state,
        declare_rows_surface,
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

    declare_rows_surface(host, [[close]], tag="title-bar", mode="explicit", root=host)
    host_node = _root_state(host, create=False).node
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
