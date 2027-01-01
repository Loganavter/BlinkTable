"""Host-owned panel-visibility flyout.

Generic ``IndexedToggleFlyout`` with 3 slots (left/center/right). The icon
is required from the caller — this widget has NO dependency on any tab
package or knowledge of which feature it's toggling.
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from sli_ui_toolkit.widgets import IndexedToggleFlyout


class PanelVisibilityFlyout(IndexedToggleFlyout):
    _nearest_focus = True  # Up→ближайший к якорю, не всегда левый
    _nav_side = "above"  # visual side metadata; canonical attachment drives enter/return

    def __init__(self, parent_widget: QWidget, *, slot_icon: str):
        super().__init__(parent_widget, slot_count=3, slot_icon=slot_icon)
        self.btn_left = self.buttons[0]
        self.btn_center = self.buttons[1]
        self.btn_right = self.buttons[2]
        self.btn_laser = None

    def _navigation_layer_regions(self):
        from sli_ui_toolkit.ui.managers.nav_rows import (
            accepts_navigation_focus,
            group_visual_rows,
        )
        from sli_ui_toolkit.ui.managers.navigation_model import (
            NavigationControl,
            NavigationRegion,
        )

        def _rows():
            try:
                children = [
                    child
                    for child in self.findChildren(QWidget)
                    if accepts_navigation_focus(child) and child.isVisible()
                ]
            except RuntimeError:
                return []
            return [
                [NavigationControl(widget) for widget in row]
                for row in group_visual_rows(children)
            ]

        return (
            NavigationRegion(
                layout="rows",
                id="panel-visibility-rows",
                rows=_rows,
                container=self,
            ),
        )

    def set_mode_and_states(
        self,
        show_center: bool,
        left_on: bool,
        center_on: bool,
        right_on: bool,
        laser_on: bool = True,
    ):

        active_states = [left_on, center_on, right_on]
        display_numbers = [1, 2, 3]
        self.set_slots(active_states, display_numbers=display_numbers)
        self.btn_center.setVisible(show_center)
        if show_center:
            self.btn_right.set_display_number(3)
        else:
            self.btn_right.set_display_number(2)
