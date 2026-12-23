"""Multi Compare toolbar gestures resolve through the shared IC/MC definition.

The controls shared with Image Compare must resolve primary, right-click
secondary, middle-click Find Action topic and divider sync through
``ui.widgets.toolbar_gestures`` — not through tab-local lambdas.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor

from tabs.multi_compare.ui import divider_sync
from tabs.multi_compare.ui import toolbar as mc_toolbar
from tabs.multi_compare.widget import MultiCompareWidget
from ui.widgets import toolbar_gestures


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


_EXPECTED_TOPICS = {
    "btn_divider_visible": "divider",
    "btn_divider_color": "divider",
    "btn_divider_width": "divider",
    "btn_text_settings": "labels",
    "btn_quick_save": "export",
}


@pytest.fixture
def mc_gesture_widget(qtbot, monkeypatch):
    widget = MultiCompareWidget()
    qtbot.addWidget(widget)
    calls: list[tuple] = []
    palettes: list[str] = []
    widget.add_requested.connect(lambda: calls.append(("add",)))
    widget.toolbar.text_settings_clicked.connect(lambda: calls.append(("text_settings",)))
    widget.quick_save_requested.connect(lambda: calls.append(("quick_save",)))
    widget.divider_color_picker_requested.connect(lambda: calls.append(("divider.color",)))
    widget.toolbar.divider_visible_toggled.connect(
        lambda visible: calls.append(("divider.visible", visible))
    )
    widget.toolbar.divider_width_changed.connect(
        lambda width: calls.append(("divider.width", width))
    )
    monkeypatch.setattr(
        "ui.actions.palette.show_command_palette",
        lambda *, topic, parent=None: palettes.append(topic),
    )
    return widget, calls, palettes


def test_mc_primary_gestures_route_through_shared_definition(mc_gesture_widget):
    widget, calls, _ = mc_gesture_widget
    toolbar = widget.toolbar

    toolbar.btn_divider_visible.toggled.emit(False)
    toolbar.btn_divider_color.clicked.emit()
    toolbar.btn_divider_width.valueChanged.emit(6)
    toolbar.btn_text_settings.clicked.emit()
    toolbar.btn_quick_save.clicked.emit()

    assert calls == [
        ("divider.visible", True),
        ("divider.color",),
        ("divider.width", 6),
        ("text_settings",),
        ("quick_save",),
    ]


def test_mc_right_click_secondary_action_is_expert_gated(mc_gesture_widget):
    widget, calls, _ = mc_gesture_widget
    toolbar = widget.toolbar

    toolbar.btn_divider_width.rightClicked.emit()
    assert calls == []

    toolbar.apply_ui_mode("expert")
    toolbar.btn_divider_width.rightClicked.emit()

    assert calls == [("divider.color",)]


def test_mc_middle_click_topics_match_shared_matrix(mc_gesture_widget):
    widget, _, palettes = mc_gesture_widget

    for attr, topic in _EXPECTED_TOPICS.items():
        getattr(widget.toolbar, attr).middleClicked.emit()

    assert palettes == list(_EXPECTED_TOPICS.values())


def test_mc_and_ic_resolve_the_same_gesture_definition(mc_gesture_widget, monkeypatch):
    """Both tab owners call the single shared binder, with no duplicate table."""
    from tabs.image_compare.presenters.toolbar import connections as ic_connections

    binds: list[str] = []
    original = toolbar_gestures.bind_toolbar_gestures

    def _spy(widget, dispatch, **kwargs):
        binds.append("shared")
        return original(widget, dispatch, **kwargs)

    monkeypatch.setattr(toolbar_gestures, "bind_toolbar_gestures", _spy)
    monkeypatch.setattr(mc_toolbar, "bind_toolbar_gestures", _spy)
    monkeypatch.setattr(ic_connections, "bind_toolbar_gestures", _spy)

    mc_toolbar.MultiCompareToolbar()
    ic_connections._connect_shared_gestures(
        SimpleNamespace(
            widget=SimpleNamespace(
                **{attr: None for attr in toolbar_gestures.SHARED_TOOLBAR_ATTRS}
            ),
            store=SimpleNamespace(
                settings=SimpleNamespace(ui_mode="beginner")
            ),
        )
    )

    assert binds == ["shared", "shared"]
    assert set(toolbar_gestures.SHARED_TOOLBAR_ATTRS) == set(_EXPECTED_TOPICS)


def test_mc_toolbar_has_no_tab_local_gesture_connect():
    path = Path(__file__).resolve().parents[2] / "ui" / "toolbar.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))

    shared_attrs = set(toolbar_gestures.SHARED_TOOLBAR_ATTRS)
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in shared_attrs:
            hits.append((node.lineno, node.attr))
    # Only widget construction/grouping may name these attrs, never .connect.
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "connect":
                receiver = ast.unparse(node.func.value)
                if any(f"self.{attr}" in receiver for attr in shared_attrs):
                    hits.append((node.lineno, receiver))

    assert hits == [], f"tab-local signal wiring for shared controls: {hits}"


def test_mc_divider_sync_uses_shared_divider_sync(qapp, monkeypatch):
    widget = MultiCompareWidget()
    calls: list[dict] = []
    original = toolbar_gestures.sync_divider_controls

    def _spy(target, **kwargs):
        calls.append(kwargs)
        return original(target, **kwargs)

    monkeypatch.setattr(toolbar_gestures, "sync_divider_controls", _spy)
    monkeypatch.setattr(divider_sync, "sync_divider_controls", _spy)

    widget.apply_divider_color(QColor(20, 40, 60, 220))

    assert calls
    assert calls[-1]["visible"] is True
    assert widget.toolbar.btn_divider_visible.isChecked() is False
    assert widget.toolbar.btn_divider_color._underline_config_color == QColor(
        20, 40, 60, 220
    )
