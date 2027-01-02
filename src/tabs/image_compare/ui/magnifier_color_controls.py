from __future__ import annotations

import shiboken6 as sip

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QWidget

from core.nav_surfaces import attach_continuation_surface

from core.constants import AppConstants
from domain.qt_adapters import ensure_visible_qcolor
from tabs.image_compare.canvas.registry import registry
from tabs.image_compare.icons import Icon

from sli_ui_toolkit.i18n import tr
from sli_ui_toolkit.widgets import (
    Button,
    IconAction,
    IconActionFlyout,
)


class MagnifierColorOptionsFlyout(IconActionFlyout):
    _nearest_focus = True  # Up→ближайший к якорю, а не всегда capture слева

    def __init__(self, parent=None, current_language: str = "en", store=None):
        self.current_language = current_language
        self.store = store
        super().__init__(
            parent,
            actions=self._build_actions(),
        )
        self.update_state()

    def _build_actions(self):
        return [
            IconAction(
                "capture",
                Icon.CAPTURE_AREA_COLOR,
                tr("image_compare.magnifier.capture_ring", self.current_language),
                visible=self._is_capture_active(),
            ),
            IconAction(
                "laser",
                Icon.MAGNIFIER_GUIDES,
                tr("image_compare.label.guides", self.current_language),
                visible=self._is_laser_active(),
            ),
            IconAction(
                "border",
                Icon.MAGNIFIER_BORDER_COLOR,
                tr("image_compare.label.border", self.current_language),
                visible=self._is_magnifier_active(),
            ),
            IconAction(
                "divider",
                Icon.VERTICAL_SPLIT,
                tr("image_compare.ui.choose_magnifier_divider_line_color", self.current_language),
                visible=self._is_divider_active(),
            ),
        ]

    def _is_magnifier_active(self):
        if not self.store:
            return False
        cmd = registry().get_feature_command_by_alias("overlay.enabled")
        return bool(cmd(self.store)) if cmd is not None else False

    def _is_capture_active(self):
        if not self._is_magnifier_active():
            return False
        return getattr(
            self.store.viewport.render_config,
            "show_capture_area_on_main_image",
            True,
        )

    def _is_laser_active(self):
        return self._is_magnifier_active()

    def _is_divider_active(self):
        if not self._is_magnifier_active():
            return False
        cmd = registry().get_feature_command_by_alias("overlay.active_combined")
        return bool(cmd(self.store)) if cmd is not None else False

    def has_visible_actions(self) -> bool:
        return self._is_magnifier_active()

    def update_language(self, lang_code: str):
        self.current_language = lang_code
        self.set_actions(self._build_actions())

    def update_state(self):
        if not sip.isValid(self):  # type: ignore[attr-defined]
            return
        # h_layout may already be deleted during shutdown (see icon_action_flyout fix)
        h_layout = getattr(self, "h_layout", None)
        if h_layout is not None and not sip.isValid(h_layout):  # type: ignore[attr-defined]
            return
        is_active = self._is_magnifier_active()
        try:
            self.set_action_state("capture", visible=self._is_capture_active())
            self.set_action_state("laser", visible=self._is_laser_active())
            self.set_action_state("border", visible=is_active)
            self.set_action_state("divider", visible=self._is_divider_active())
        except RuntimeError:
            return
        try:
            super().update_state()
        except RuntimeError:
            return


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
                id="magnifier-color-options-rows",
                rows=_rows,
                container=self,
            ),
        )


class ColorSettingsButton(Button):
    smartColorSetRequested = Signal()
    colorOptionClicked = Signal(str)
    elementHovered = Signal(str)
    elementHoverEnded = Signal()

    def __init__(self, parent=None, current_language: str = "en", store=None):
        super().__init__(
            Icon.DIVIDER_COLOR,
            show_underline=True,
            underline_thickness=2.0,
            parent=parent,
        )
        self.current_language = current_language
        self.store = store
        self.flyout = MagnifierColorOptionsFlyout(
            parent,
            current_language=current_language,
            store=store,
        )
        self._hide_timer = None
        self._suppress_focus_show = False
        self.clicked.connect(self.smartColorSetRequested.emit)
        self.flyout.actionTriggered.connect(self.colorOptionClicked.emit)
        try:
            self.flyout.installEventFilter(self)
        except Exception:
            pass
        # Canonical side metadata for the DRILL_IN entry; hover is a host
        # pointer hint and the flyout layer is an attached continuation.
        try:
            from sli_ui_toolkit.managers import bind_flyout

            bind_flyout(self, self.flyout, side="above")
        except Exception:
            pass
        if self.store:
            self.store.state_changed.connect(self._on_store_state_changed)
            self._update_underline_colors()
        # A store signal must never reach a destroyed widget: PySide6 keeps
        # this Python wrapper alive through the bound-method connection, so
        # without this the handler would fire after the C++ widget (and its
        # flyout buttons) are gone and crash with "Internal C++ object
        # (Button) already deleted" (icon_action_flyout.set_action_state).
        self.destroyed.connect(self._on_destroyed)

    def _on_destroyed(self):
        store = getattr(self, "store", None)
        if store is None:
            return
        try:
            store.state_changed.disconnect(self._on_store_state_changed)
        except Exception:
            pass

    def refresh_visual_state(self):
        flyout = getattr(self, "flyout", None)
        if flyout is not None and not sip.isValid(flyout):  # type: ignore[attr-defined]
            return
        try:
            self._update_underline_colors()
        except RuntimeError:
            return
        if flyout is not None:
            try:
                flyout.update_state()
            except RuntimeError:
                return

    def update_language(self, lang_code: str):
        self.current_language = lang_code
        self.flyout.update_language(lang_code)

    def set_store(self, store):
        if self.store:
            try:
                self.store.state_changed.disconnect(self._on_store_state_changed)
            except Exception:
                pass
        self.store = store
        self.flyout.store = store
        if self.store:
            self.store.state_changed.connect(self._on_store_state_changed)
            self.refresh_visual_state()

    def _update_underline_colors(self):
        if not self.store:
            return

        enabled_cmd = registry().get_feature_command_by_alias("overlay.enabled")
        use_mag = bool(enabled_cmd(self.store)) if enabled_cmd is not None else False
        if not use_mag:
            self.setShowUnderline(False)
            return
        self.setShowUnderline(True)

        state_cmd = registry().get_feature_command_by_alias("overlay.active_state")
        active_state = state_cmd(self.store) if state_cmd is not None else None

        capture_cmd = registry().get_feature_command_by_alias("capture.widget_state")
        vp = self.store.viewport
        capture_state = capture_cmd(vp.view_state) if capture_cmd is not None else None

        guides_cmd = registry().get_feature_command_by_alias("guides.widget_state")
        guides_state = guides_cmd(vp.view_state) if guides_cmd is not None else None

        def _dict_col(key, fallback: QColor, default_alpha=255):
            col = active_state.get(key) if active_state is not None else None
            c = (
                ensure_visible_qcolor(col)
                if hasattr(col, "r")
                else ensure_visible_qcolor(fallback)
            )
            c.setAlpha(max(1, int(default_alpha)))
            return c

        def _dict_col_with_state_fallback(key, state_color, default_alpha=255):
            col = active_state.get(key) if active_state is not None else None
            if hasattr(col, "r"):
                c = ensure_visible_qcolor(col)
            elif state_color is not None and hasattr(state_color, "r"):
                c = ensure_visible_qcolor(state_color)
            else:
                c = QColor(255, 255, 255, 255)
            c.setAlpha(max(1, int(default_alpha)))
            return c

        capture_color = (
            getattr(capture_state, "color", None) if capture_state is not None else None
        )
        guides_color = (
            getattr(guides_state, "color", None) if guides_state is not None else None
        )

        col_capture = _dict_col_with_state_fallback("capture_color", capture_color, 230)
        col_laser = _dict_col_with_state_fallback("guides_color", guides_color, 230)
        col_border = _dict_col("border_color", QColor(255, 255, 255), 230)
        col_divider = _dict_col("divider_color", QColor(255, 255, 255), 230)

        combined_cmd = registry().get_feature_command_by_alias("overlay.active_combined")
        is_combined = bool(combined_cmd(self.store)) if combined_cmd is not None else False

        show_lasers = active_state is not None
        show_divider = bool(
            is_combined
            and active_state is not None
            and active_state.get("divider_visible", False)
            and active_state.get("divider_thickness", 0) > 0
        )

        zones = [
            (True, col_capture),
            (show_lasers, col_laser),
            (True, col_border),
            (show_divider, col_divider),
        ]
        self.setUnderlineColor([color for condition, color in zones if condition])

    def _on_store_state_changed(self, domain: str):
        # Shutdown guard: wrapper can outlive C++ (bound-method connection)
        # — same class as toolkit 4.1.0/4.2.1 stale-widget fix. Without this,
        # a viewport emission during app close reaches a half-deleted flyout
        # and crashes in h_layout.invalidate() (QHBoxLayout already deleted).
        if not sip.isValid(self):  # type: ignore[attr-defined]
            try:
                store = getattr(self, "store", None)
                if store is not None and hasattr(store, "state_changed"):
                    store.state_changed.disconnect(self._on_store_state_changed)
            except Exception:
                pass
            return
        flyout = getattr(self, "flyout", None)
        if flyout is not None and not sip.isValid(flyout):  # type: ignore[attr-defined]
            return
        if domain == "settings" or domain == "viewport" or domain.startswith("viewport."):
            try:
                self.refresh_visual_state()
            except RuntimeError:
                return
            try:
                if flyout is not None and flyout.isVisible():
                    if flyout.has_visible_actions():
                        self._show_preview()
                    else:
                        flyout.hide()
            except RuntimeError:
                return

    def _attach_flyout_layer(self) -> None:
        attach_continuation_surface(
            self.flyout,
            self,
            side="above",
            enter_policy="optional",
            on_enter=lambda: QApplication.focusWidget() is self,
            opener=self,
        )

    def _show_preview(self):
        """Preview без кражи фокуса — Up входит через canonical DRILL_IN."""
        self.flyout.show_aligned(
            self, "top-center", "bottom-center", toggle=False, grab_focus=False, animation="none"
        )
        self._attach_flyout_layer()

    def _show_interactive(self):
        """Enter/Click — с захватом фокуса у первого действия."""
        self.flyout.show_aligned(self, "top-center", "bottom-center", toggle=False, animation="none")
        self._attach_flyout_layer()

    def activate(self) -> None:
        """Canonical ACTIVATION (Enter/Space): open the interactive options flyout."""
        self.flyout.update_state()
        if self.flyout.has_visible_actions():
            self._show_interactive()
            self.flyout.cancel_auto_hide()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.elementHovered.emit("magnifier")
        self.flyout.update_state()
        if self.flyout.has_visible_actions():
            self._show_preview()
            self.flyout.cancel_auto_hide()

    def leaveEvent(self, event):
        self.elementHoverEnded.emit()
        self.flyout.schedule_auto_hide(AppConstants.TRANSIENT_AUTO_HIDE_DELAY_MS)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.button() == event.button().LeftButton:
            self.flyout.update_state()
            if self.flyout.has_visible_actions():
                self._show_interactive()
                self.flyout.cancel_auto_hide()

    def _clear_focus_show_suppression(self) -> None:
        self._suppress_focus_show = False

    def eventFilter(self, watched, event):
        flyout = getattr(self, "flyout", None)
        if watched is flyout and event.type() == QEvent.Type.Hide:
            self._suppress_focus_show = True
            QTimer.singleShot(0, self._clear_focus_show_suppression)
        return super().eventFilter(watched, event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        flyout = getattr(self, "flyout", None)
        if flyout is None or getattr(self, "_suppress_focus_show", False):
            return
        if getattr(flyout, "_finishing_hide", False):
            return
        reason = getattr(event, "reason", lambda: None)()
        is_keyboard = reason not in (Qt.FocusReason.MouseFocusReason, Qt.FocusReason.MenuBarFocusReason)
        if is_keyboard and getattr(self, "_keyboard_focus", False):
            flyout.update_state()
            if flyout.has_visible_actions():
                self._show_preview()
                flyout.cancel_auto_hide()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.elementHoverEnded.emit()
        try:
            flyout = getattr(self, "flyout", None)
            if flyout is None or not flyout.isVisible():
                return
            target = QApplication.focusWidget()
            if target is not None:
                if target is flyout or flyout.isAncestorOf(target):
                    return
            flyout.hide()
        except Exception:
            pass
