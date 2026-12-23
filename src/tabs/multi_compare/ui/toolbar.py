"""Toolbar for multi-compare tab."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QWidget
from sli_ui_toolkit.i18n import translatable_text, translatable_tooltip
from sli_ui_toolkit.theme import ThemeManager
from sli_ui_toolkit.widgets import DEFER_CLICK_AWAIT_RIPPLE, Button, ThemedWidget
from ui.widgets.scroll_value_button import ScrollValueButton
from ui.widgets.toolbar_gestures import bind_toolbar_gestures

from sli_ui_toolkit.i18n import tr
from sli_ui_toolkit.managers import scaled_px
from ui.layout_spacing import control_edge_padding
from tabs.multi_compare.ui.layout_manager import MultiCompareLayoutManager
from tabs.multi_compare.icons import Icon
from ui.theming import resolve_theme_color


def _tr_with_default(key: str, default: str):
    def _resolve(_key: str, lang: str) -> str:
        result = tr(_key, lang)
        return result if result != _key else default

    return _resolve


class MultiCompareToolbar(ThemedWidget, QWidget):
    """Top toolbar: add image, quick-save, divider controls, label settings."""

    add_clicked = Signal()
    text_settings_clicked = Signal()
    quick_save_clicked = Signal()
    settings_clicked = Signal()
    help_clicked = Signal()

    divider_visible_toggled = Signal(bool)
    divider_width_changed = Signal(int)
    divider_color_clicked = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        text: str = "Add images",
    ):
        super().__init__(parent)
        self.setFixedHeight(scaled_px(44))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(control_edge_padding(), scaled_px(4), control_edge_padding(), scaled_px(4))
        layout.setSpacing(scaled_px(8))
        self._layout = layout
        self._ui_mode = "beginner"

        accent = QColor(resolve_theme_color(ThemeManager.get_instance(), "accent"))

        self.btn_divider_visible = Button(
            icon=(Icon.DIVIDER_VISIBLE, Icon.DIVIDER_HIDDEN),
            toggle=True,
            parent=self,
        )
        translatable_tooltip(
            self.btn_divider_visible,
            "tooltip.toggle_divider_visibility",
            tr_func=_tr_with_default(
                "tooltip.toggle_divider_visibility", "Toggle divider visibility"
            ),
            defer_when_hidden=True,
        )
        self.btn_divider_color = Button(
            Icon.DIVIDER_COLOR,
            show_underline=True,
            parent=self,
            # divider_color_clicked -> controller opens the themed
            # ColorPickerDialog (non-modal) -- ripple must finish first.
            defer_click=DEFER_CLICK_AWAIT_RIPPLE,
        )
        self.btn_divider_color.setObjectName("mc_btn_divider_color")
        translatable_tooltip(
            self.btn_divider_color,
            "tooltip.divider_color",
            tr_func=_tr_with_default("tooltip.divider_color", "Divider color"),
            defer_when_hidden=True,
        )
        self.btn_divider_width = ScrollValueButton(
            icon=Icon.GRID,
            min_value=0,
            max_value=10,
            zero_icon=Icon.DIVIDER_HIDDEN,
            parent=self,
        )
        self.btn_divider_width.setObjectName("mc_btn_divider_width")
        translatable_tooltip(
            self.btn_divider_width,
            "multi_compare.action.divider_width_desc",
            tr_func=_tr_with_default(
                "multi_compare.action.divider_width_desc",
                "Grid line width, color (right-click), and visibility (set to zero)",
            ),
            defer_when_hidden=True,
        )
        self.btn_add = Button(
            Icon.PHOTO,
            text=text,
            variant="surface",
            parent=self,
            # add_clicked -> QFileDialog.getOpenFileNames (native, modal).
            defer_click=DEFER_CLICK_AWAIT_RIPPLE,
        )
        translatable_text(
            self.btn_add,
            "add_images",
            tr_func=_tr_with_default("add_images", "Add images"),
            defer_when_hidden=True,
        )
        translatable_tooltip(
            self.btn_add,
            "tooltip.multi_compare_add_images",
            tr_func=_tr_with_default(
                "tooltip.multi_compare_add_images", "Add images to the comparison grid"
            ),
            defer_when_hidden=True,
        )
        self.btn_add.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.btn_add.clicked.connect(self.add_clicked)

        self.btn_text_settings = Button(
            Icon.TEXT_FILENAME,
            variant="default",
            parent=self,
        )
        translatable_tooltip(
            self.btn_text_settings,
            "tooltip.multi_compare_text_settings",
            tr_func=_tr_with_default(
                "tooltip.multi_compare_text_settings",
                "Change labels drawn over grid images",
            ),
            defer_when_hidden=True,
        )
        self.btn_quick_save = Button(
            Icon.QUICK_SAVE,
            variant="surface",
            background_color=accent,
            parent=self,
            # quick_save starts the export, so the ripple still has to settle
            # first (the button must not look pressed after the click).
            defer_click=DEFER_CLICK_AWAIT_RIPPLE,
        )
        self.btn_quick_save.setIconSizePx(24)
        translatable_tooltip(
            self.btn_quick_save,
            "tooltip.quick_save_image",
            tr_func=_tr_with_default(
                "tooltip.quick_save_image",
                "Save immediately using the last export location",
            ),
            defer_when_hidden=True,
        )
        # Host title bar owns app Settings/Help — keep widgets for wiring compat but hide.
        self.btn_settings = Button(
            Icon.SETTINGS, variant="surface", background_color=accent, parent=self
        )
        self.btn_settings.hide()
        self.help_button = Button(
            Icon.HELP, variant="surface", background_color=accent, parent=self
        )
        self.help_button.setIconSizePx(24)
        self.help_button.hide()

        self.line_group_container = self._button_group(
            [self.btn_divider_visible, self.btn_divider_color, self.btn_divider_width],
        )
        self.label_group_container = self._button_group(
            [self.btn_text_settings],
        )
        self.action_group_container = self._button_group(
            [self.btn_quick_save],
        )

        layout.addWidget(self.line_group_container)
        layout.addWidget(self.label_group_container)
        layout.addWidget(self.btn_add, 1)
        layout.addWidget(self.action_group_container)
        self.layout_manager = MultiCompareLayoutManager(self)
        self._bind_gestures()

    def _dispatch_gesture(self, action: str, *args) -> None:
        {
            "divider.visible": self.divider_visible_toggled.emit,
            "divider.color": self.divider_color_clicked.emit,
            "divider.width": self.divider_width_changed.emit,
            "text_settings": self.text_settings_clicked.emit,
            "quick_save": self.quick_save_clicked.emit,
        }[action](*args)

    def _bind_gestures(self) -> None:
        bind_toolbar_gestures(
            self,
            self._dispatch_gesture,
            get_ui_mode=lambda: self._ui_mode,
        )

    def _button_group(self, buttons) -> QWidget:
        container = QWidget(self)
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(scaled_px(8))
        for button in buttons:
            layout.addWidget(button)
        return container

    def apply_ui_mode(self, mode: str) -> None:
        self._ui_mode = (
            mode if mode in {"beginner", "advanced", "expert"} else "beginner"
        )
        self.btn_divider_width.setShowUnderline(self._ui_mode == "expert")
        self.layout_manager.apply_mode(mode)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._bg_color)
        painter.end()

    def on_theme_changed(self) -> None:
        self._bg_color = QColor(resolve_theme_color(self._theme_manager, "surface.background"))
        super().on_theme_changed()