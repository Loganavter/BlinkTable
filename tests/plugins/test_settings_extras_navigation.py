"""Regression: tab-contributed settings extras are reachable by keyboard.

``build_image_perf_extras`` used to add widgets straight to the layout via
``add_layout()`` — they never entered the page's navigation rows and were
permanently unreachable by Up/Down.  Extras now return nav-row widgets that
integrate with the canonical ``NavigationRegion``/``NavigationControl``
declaration of the settings surface.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from PySide6.QtWidgets import QWidget

from sli_ui_toolkit.managers import (
    NavigationControl,
    NavigationManager,
    NavigationRegion,
)
from tabs.image_compare.ui.settings_performance import build_image_perf_extras


def _make_dialog():
    """Minimal mock dialog满足 build_image_perf_extras 的需求."""
    dialog = MagicMock()
    dialog._perf_layout = MagicMock()
    dialog.current_language = "en"
    dialog._tr = lambda text, *a, **kw: text
    return dialog


def _make_prefs(**overrides):
    """Minimal mock preferences context."""
    defaults = dict(
        optimize_magnifier_movement=False,
        optimize_laser_smoothing=False,
        magnifier_intersection_highlight_enabled=False,
        magnifier_auto_color_new_instances=False,
        current_video_fps=60,
        store=None,
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_extras_return_nav_rows(qtbot):
    """build_image_perf_extras must return a non-empty list of QWidgets."""
    dialog = _make_dialog()
    p = _make_prefs()
    rows = build_image_perf_extras(dialog, p)
    assert isinstance(rows, list)
    assert len(rows) > 0, (
        "extras should return at least one nav row — the old add_layout() "
        "path returned None and silently dropped rows from navigation"
    )
    for row in rows:
        assert isinstance(row, QWidget), f"expected QWidget, got {type(row)}"


def test_extras_rows_integrate_with_canonical_navigation_region(qtbot):
    """Rows from extras, declared in a canonical region, stay in visual order."""
    dialog = _make_dialog()
    p = _make_prefs()
    extra_rows = build_image_perf_extras(dialog, p)

    host = QWidget()
    qtbot.addWidget(host)
    before = QWidget(host)
    after = QWidget(host)
    row_widgets = [before, *extra_rows, after]
    region = NavigationRegion(
        layout="rows",
        rows=tuple((NavigationControl(widget),) for widget in row_widgets),
        id="test-extras",
    )
    manager = NavigationManager.get_instance()
    node = manager.declare_surface(host, (region,), kind="base")
    try:
        declared = [
            control.widget
            for row in node.regions[0].rows
            for control in (row if isinstance(row, (list, tuple)) else (row,))
            if isinstance(control, NavigationControl)
        ]
        # The extras rows must be sandwiched between `before` and `after`.
        assert declared[0] is before
        assert declared[-1] is after
        # All extras rows appear in the region, in their original order.
        assert declared[1:-1] == extra_rows
    finally:
        host.hide()
        host.deleteLater()
        qtbot.wait(10)
