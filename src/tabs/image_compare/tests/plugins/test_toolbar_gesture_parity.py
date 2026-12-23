"""Image Compare toolbar gestures resolve through the shared IC/MC definition.

The five controls shared with Multi Compare (``btn_divider_visible``,
``btn_divider_color``, ``btn_divider_width``, ``btn_text_settings``,
``btn_quick_save``) must not carry tab-local gesture lambdas: primary
signal, right-click secondary action, middle-click Find Action topic and
divider sync are owned by ``ui.widgets.toolbar_gestures`` and consumed by
both tabs.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget
from sli_ui_toolkit.widgets import Button

from tabs.image_compare.presenters.toolbar import connections
from ui.widgets.scroll_value_button import ScrollValueButton
from ui.widgets import toolbar_gestures


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def ic_gesture_host(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    widget = SimpleNamespace(
        btn_divider_visible=Button(toggle=True, parent=parent),
        btn_divider_color=Button(show_underline=True, parent=parent),
        btn_divider_width=ScrollValueButton(
            icon=None, min_value=0, max_value=10, zero_icon=object(), parent=parent
        ),
        btn_text_settings=Button(parent=parent),
        btn_quick_save=Button(parent=parent),
        btn_orientation=ScrollValueButton(icon=None, parent=parent),
        btn_file_names=Button(toggle=True, parent=parent),
        btn_freeze=Button(toggle=True, parent=parent),
        btn_save=Button(parent=parent),
        btn_record=Button(toggle=True, parent=parent),
    )
    flyout_calls: list[object] = []
    quick_save_calls: list[bool] = []
    presenter = SimpleNamespace(
        widget=widget,
        store=SimpleNamespace(settings=SimpleNamespace(ui_mode="beginner")),
        main_window_app=None,
        event_bus=None,
        main_controller=None,
        ui_manager=SimpleNamespace(
            transient=SimpleNamespace(
                toggle_font_settings_flyout=lambda anchor_widget: flyout_calls.append(
                    anchor_widget
                )
            )
        ),
    )
    bindings: list[tuple] = []
    palettes: list[str] = []

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(
        connections,
        "_invoke_toolbar_binding",
        lambda control_id, hook_name, _presenter, *args: bindings.append(
            (control_id, hook_name, args)
        ),
    )
    monkeypatch.setattr(
        "ui.actions.palette.show_command_palette",
        lambda *, topic, parent=None: palettes.append(topic),
    )
    monkeypatch.setattr(
        "tabs.image_compare.presenters.toolbar.state._get_window_presenter",
        lambda _presenter: SimpleNamespace(
            get_feature=lambda name: SimpleNamespace(
                quick_save=lambda: quick_save_calls.append(True)
            )
            if name == "export"
            else None
        ),
    )
    connections._connect_shared_gestures(presenter)
    yield (
        widget,
        bindings,
        palettes,
        flyout_calls,
        quick_save_calls,
        presenter,
    )
    monkeypatch.undo()


_EXPECTED_TOPICS = {
    "btn_divider_visible": "divider",
    "btn_divider_color": "divider",
    "btn_divider_width": "divider",
    "btn_text_settings": "labels",
    "btn_quick_save": "export",
}


def test_ic_primary_gestures_route_through_shared_definition(ic_gesture_host):
    widget, bindings, palettes, flyout_calls, quick_save_calls, _ = ic_gesture_host

    widget.btn_divider_visible.toggled.emit(False)
    widget.btn_divider_color.clicked.emit()
    widget.btn_divider_width.valueChanged.emit(6)
    widget.btn_text_settings.clicked.emit()
    widget.btn_quick_save.clicked.emit()

    assert bindings == [
        ("divider.visible", "on_toggled", (True,)),
        ("divider.color", "on_right_clicked", ()),
        ("divider.width", "on_value_changed", (6,)),
    ]
    assert flyout_calls == [widget.btn_text_settings]
    assert quick_save_calls == [True]
    assert palettes == []


def test_ic_right_click_secondary_action_is_expert_gated(ic_gesture_host):
    widget, bindings, _, _, _, presenter = ic_gesture_host

    widget.btn_divider_width.rightClicked.emit()
    assert bindings == []

    presenter.store.settings.ui_mode = "expert"
    widget.btn_divider_width.rightClicked.emit()

    assert bindings == [("divider.color", "on_right_clicked", ())]


def test_ic_middle_click_topics_match_shared_matrix(ic_gesture_host):
    widget, _, palettes, _, _, _ = ic_gesture_host

    for attr, topic in _EXPECTED_TOPICS.items():
        getattr(widget, attr).middleClicked.emit()

    assert palettes == list(_EXPECTED_TOPICS.values())


def test_ic_middle_click_topics_are_tracked_for_disconnect(ic_gesture_host):
    _, _, _, _, _, presenter = ic_gesture_host

    conns = getattr(presenter, connections._CONNS_ATTR, [])

    assert len(conns) >= len(_EXPECTED_TOPICS) * 3
    assert connections.disconnect_signals(presenter) == len(conns)


def test_ic_shared_connections_have_no_duplicate_lambda_wiring():
    path = (
        Path(__file__).resolve().parents[2]
        / "presenters"
        / "toolbar"
        / "connections.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"))

    shared_attrs = set(toolbar_gestures.SHARED_TOOLBAR_ATTRS)
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "connect":
                receiver = ast.unparse(node.func.value)
                if any(f"ui.{attr}" in receiver for attr in shared_attrs):
                    hits.append((node.lineno, receiver))
    assert hits == [], f"tab-local signal wiring for shared controls: {hits}"


def test_ic_divider_sync_uses_shared_divider_sync(qapp, monkeypatch):
    parent = QWidget()
    widget = SimpleNamespace(
        btn_orientation=ScrollValueButton(icon=None, min_value=0, max_value=10, parent=parent),
        btn_divider_visible=Button(toggle=True, parent=parent),
        btn_divider_color=Button(show_underline=True, parent=parent),
        btn_divider_width=ScrollValueButton(
            icon=None, min_value=0, max_value=10, parent=parent
        ),
    )
    state = SimpleNamespace(
        visible=True, thickness=4, color=QColor(11, 22, 33)
    )
    view_state = SimpleNamespace(is_horizontal=False)
    presenter = SimpleNamespace(
        widget=widget,
        store=SimpleNamespace(
            settings=SimpleNamespace(ui_mode="beginner"),
            viewport=SimpleNamespace(view_state=view_state),
        ),
    )
    monkeypatch.setattr(
        "tabs.image_compare.canvas.features.divider.toolbar.bindings.get_divider_widget_state",
        lambda _vs: state,
    )
    calls: list[dict] = []
    original = toolbar_gestures.sync_divider_controls

    def _spy(target, **kwargs):
        calls.append(kwargs)
        return original(target, **kwargs)

    monkeypatch.setattr(toolbar_gestures, "sync_divider_controls", _spy)
    from tabs.image_compare.canvas.features.divider.toolbar.bindings import sync_toolbar_state

    sync_toolbar_state(presenter)

    assert calls == [{"visible": True, "thickness": 4, "color": state.color}]
    assert widget.btn_divider_visible.isChecked() is False
    assert widget.btn_divider_width.get_value() == 4
