"""Shared gesture contract for toolbar controls present in both comparison tabs.

One definition owns the primary signal, right-click secondary action,
middle-click Find Action topic and divider state sync for identical controls.
Each tab supplies a single ``dispatch(action, *args)`` callable instead of
per-control lambdas; tab-only controls can still use
:func:`bind_topic_palette_entry_points` for their middle-click topics.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtGui import QColor


@dataclass(frozen=True, slots=True)
class ToolbarGestureSpec:
    attr: str
    primary_signal: str
    action: str
    invert_checked: bool = False
    secondary_action: str | None = None
    secondary_mode: str | None = None
    middle_click_topic: str | None = None
    sync_group: str | None = None


TOOLBAR_GESTURES: tuple[ToolbarGestureSpec, ...] = (
    ToolbarGestureSpec(
        "btn_divider_visible",
        "toggled",
        "divider.visible",
        invert_checked=True,
        middle_click_topic="divider",
        sync_group="divider",
    ),
    ToolbarGestureSpec(
        "btn_divider_color",
        "clicked",
        "divider.color",
        middle_click_topic="divider",
        sync_group="divider",
    ),
    ToolbarGestureSpec(
        "btn_divider_width",
        "valueChanged",
        "divider.width",
        secondary_action="divider.color",
        secondary_mode="expert",
        middle_click_topic="divider",
        sync_group="divider",
    ),
    ToolbarGestureSpec(
        "btn_text_settings",
        "clicked",
        "text_settings",
        middle_click_topic="labels",
    ),
    ToolbarGestureSpec(
        "btn_quick_save",
        "clicked",
        "quick_save",
        middle_click_topic="export",
    ),
)

GESTURES_BY_ATTR: dict[str, ToolbarGestureSpec] = {
    spec.attr: spec for spec in TOOLBAR_GESTURES
}
SHARED_TOOLBAR_ATTRS: tuple[str, ...] = tuple(GESTURES_BY_ATTR)


def _palette_parent(widget):
    window = getattr(widget, "window", None)
    if window is None:
        return None
    try:
        return window()
    except RuntimeError:
        return None


def open_topic_palette(topic: str, parent=None) -> None:
    from ui.actions.palette import show_command_palette

    show_command_palette(topic=topic, parent=parent)


def bind_toolbar_gestures(
    widget,
    dispatch: Callable[..., None],
    *,
    track: Callable[[object, Callable], object] | None = None,
    open_palette: Callable[[str], None] | None = None,
    get_ui_mode: Callable[[], str] | None = None,
) -> list:
    """Connect every shared control's primary/secondary/middle-click channel.

    ``track`` optionally records each ``QMetaObject.Connection`` (the
    image_compare presenter's disconnect ledger). Returns the list of
    connection records.
    """
    connect = track if track is not None else lambda signal, slot: signal.connect(slot)
    palette = open_palette or (
        lambda topic: open_topic_palette(topic, _palette_parent(widget))
    )
    ui_mode = get_ui_mode or (lambda: "beginner")
    records: list = []

    for spec in TOOLBAR_GESTURES:
        button = getattr(widget, spec.attr, None)
        if button is None:
            continue
        primary = getattr(button, spec.primary_signal, None)
        if primary is not None:
            if spec.primary_signal == "toggled":
                def _on_toggled(checked, _action=spec.action, _invert=spec.invert_checked):
                    dispatch(_action, (not checked) if _invert else bool(checked))

                slot = _on_toggled
            elif spec.primary_signal == "valueChanged":
                def _on_value(value, _action=spec.action):
                    dispatch(_action, int(value))

                slot = _on_value
            else:
                def _on_click(_action=spec.action):
                    dispatch(_action)

                slot = _on_click
            records.append(connect(primary, slot))

        secondary = getattr(button, "rightClicked", None)
        if spec.secondary_action and secondary is not None:
            def _on_right(
                _action=spec.secondary_action,
                _mode=spec.secondary_mode,
                _mode_fn=ui_mode,
            ):
                if _mode is not None and _mode_fn() != _mode:
                    return
                dispatch(_action)

            records.append(connect(secondary, _on_right))

        middle = getattr(button, "middleClicked", None)
        if spec.middle_click_topic and middle is not None:
            def _on_middle(_topic=spec.middle_click_topic):
                palette(_topic)

            records.append(connect(middle, _on_middle))

    return records


def bind_topic_palette_entry_points(
    widget,
    topics: dict[str, str],
    *,
    track: Callable[[object, Callable], object] | None = None,
    open_palette: Callable[[str], None] | None = None,
) -> list:
    """Middle-click Find Action topics for controls unique to one tab."""
    connect = track if track is not None else lambda signal, slot: signal.connect(slot)
    palette = open_palette or (
        lambda topic: open_topic_palette(topic, _palette_parent(widget))
    )
    records: list = []
    for attr, topic in topics.items():
        button = getattr(widget, attr, None)
        middle = getattr(button, "middleClicked", None)
        if middle is not None:
            def _on_middle(_topic=topic):
                palette(_topic)

            records.append(connect(middle, _on_middle))
    return records


def sync_divider_controls(
    widget, *, visible: bool, thickness: int, color: QColor | None
) -> None:
    """Push divider state to the three shared divider controls quietly."""
    visible_btn = getattr(widget, "btn_divider_visible", None)
    if visible_btn is not None:
        visible_btn.blockSignals(True)
        try:
            visible_btn.setChecked(not visible)
        finally:
            visible_btn.blockSignals(False)
    width_btn = getattr(widget, "btn_divider_width", None)
    if width_btn is not None and hasattr(width_btn, "set_value"):
        ui_value = thickness if visible else 0
        if width_btn.get_value() != ui_value:
            width_btn.set_value(ui_value, emit=False)
    if color is not None:
        for attr in ("btn_divider_color", "btn_divider_width"):
            btn = getattr(widget, attr, None)
            if btn is not None and hasattr(btn, "setUnderlineColor"):
                btn.setUnderlineColor(color)
