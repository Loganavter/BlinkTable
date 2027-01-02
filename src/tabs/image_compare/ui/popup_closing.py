from __future__ import annotations

import shiboken6 as sip
from PySide6.QtCore import QPoint, QPointF, QRect
from PySide6.QtWidgets import QApplication, QDialog, QWidget


def _transient_visible(obj) -> bool:
    if obj is None:
        return False
    try:
        if isinstance(obj, QWidget) and not sip.isValid(obj):
            return False
        return bool(obj.isVisible())
    except Exception:
        return False


def _transient_present(obj) -> bool:
    if obj is None:
        return False
    if isinstance(obj, QWidget):
        return bool(sip.isValid(obj))
    return True


def dismiss_image_compare_transients(widget) -> bool:
    """Dismiss every visible image-compare transient preview on *widget*.

    Region-level Escape hook: MagnifierSettingsFlyout, PanelVisibilityFlyout,
    both ColorSettingsButton previews, scroll-value pills and the magnifier
    instances value popup. Returns True iff at least one visible transient was
    dismissed. Never raises on partially assembled widgets.
    """
    if widget is None:
        return False
    origin_focus = None
    try:
        origin_focus = QApplication.focusWidget()
    except Exception:
        origin_focus = None
    dismissed = False

    def _resolve_presenter():
        try:
            window = widget.window() if isinstance(widget, QWidget) else None
            presenter = getattr(window, "presenter", None) if window is not None else None
            if presenter is None:
                context = getattr(widget, "_context", None)
                main_window = getattr(context, "main_window", None) if context is not None else None
                presenter = getattr(main_window, "presenter", None) if main_window is not None else None
            return presenter
        except Exception:
            return None

    presenter = _resolve_presenter()
    try:
        ui_manager = getattr(presenter, "ui_manager", None) if presenter is not None else None
    except Exception:
        ui_manager = None
    if ui_manager is None:
        try:
            ui_manager = getattr(widget, "ui_manager", None)
        except Exception:
            ui_manager = None
    try:
        transient = getattr(ui_manager, "transient", None) if ui_manager is not None else None
        services = getattr(transient, "_services", None) if transient is not None else None
    except Exception:
        services = None
    if not isinstance(services, dict):
        services = {}

    def _resolve_controller(attr: str, *extra_attrs: str):
        names = (
            *extra_attrs,
            f"_{attr}",
            f"{attr}_controller",
            f"_{attr}_controller",
            attr,
        )
        for name in names:
            try:
                controller = getattr(widget, name, None)
            except Exception:
                controller = None
            if controller is not None and callable(getattr(controller, "hide", None)):
                return controller
        controller = services.get(attr)
        if controller is not None and callable(getattr(controller, "hide", None)):
            return controller
        try:
            controller = (
                getattr(ui_manager, attr, None) if ui_manager is not None else None
            )
        except Exception:
            controller = None
        if controller is not None and callable(getattr(controller, "hide", None)):
            return controller
        return None

    def _hide_widget(obj) -> None:
        if not _transient_visible(obj):
            return
        try:
            hide = getattr(obj, "hide", None)
            if callable(hide):
                hide()
        except Exception:
            pass

    try:
        settings_flyout = getattr(widget, "magnifier_settings_flyout", None)
        settings_was_visible = _transient_visible(settings_flyout)
        if settings_was_visible:
            try:
                hide_magnifier_settings_flyout(widget)
            except Exception:
                pass
            if _transient_visible(settings_flyout):
                _hide_widget(settings_flyout)
            if not _transient_visible(settings_flyout):
                dismissed = True
    except Exception:
        pass

    visibility_controller = None
    visibility_host = None
    try:
        visibility_flyout = getattr(widget, "magnifier_visibility_flyout", None)
        if _transient_visible(visibility_flyout):
            visibility_controller = _resolve_controller(
                "panel_visibility", "_magnifier_visibility_controller"
            )
            if visibility_controller is not None:
                try:
                    visibility_host = getattr(
                        getattr(visibility_controller, "manager", None), "host", None
                    )
                except Exception:
                    visibility_host = None
                try:
                    try:
                        visibility_controller.hide(reason="escape")
                    except TypeError:
                        visibility_controller.hide()
                except Exception:
                    pass
            if _transient_visible(visibility_flyout):
                _hide_widget(visibility_flyout)
            if not _transient_visible(visibility_flyout):
                dismissed = True
    except Exception:
        pass
    for host_obj in (visibility_host, ui_manager):
        if host_obj is not None and hasattr(host_obj, "_magn_popup_open"):
            try:
                host_obj._magn_popup_open = False
            except Exception:
                pass

    for attr in ("btn_magnifier_color_settings", "btn_magnifier_color_settings_beginner"):
        try:
            button = getattr(widget, attr, None)
            flyout = getattr(button, "flyout", None) if button is not None else None
            if not _transient_visible(flyout):
                continue
            try:
                cancel = getattr(flyout, "cancel_auto_hide", None)
                if callable(cancel):
                    cancel()
            except Exception:
                pass
            _hide_widget(flyout)
            if not _transient_visible(flyout):
                dismissed = True
        except Exception:
            continue

    for attr in (
        "btn_magnifier_guides",
        "btn_magnifier_guides_width",
        "btn_magnifier_orientation",
        "btn_orientation",
        "btn_divider_width",
        "btn_magnifier_divider_width",
    ):
        try:
            button = getattr(widget, attr, None)
            if button is None:
                continue
            flyout = getattr(button, "_flyout", None)
            if not _transient_visible(flyout):
                continue
            hide_flyout = getattr(button, "_hide_flyout", None)
            dismiss = getattr(button, "_dismiss_preview", None)
            focused = False
            try:
                focused = bool(button.hasFocus())
            except Exception:
                focused = False
            previous_suppress = getattr(button, "_suppress_focus_preview", False)
            try:
                setattr(button, "_suppress_focus_preview", True)
                if focused and callable(dismiss):
                    dismiss()
                elif callable(hide_flyout):
                    hide_flyout()
                elif callable(dismiss):
                    dismiss()
                else:
                    _hide_widget(flyout)
            except Exception:
                _hide_widget(flyout)
            finally:
                try:
                    setattr(button, "_suppress_focus_preview", previous_suppress)
                except Exception:
                    pass
            if not _transient_visible(flyout):
                dismissed = True
        except Exception:
            continue

    try:
        from tabs.host_helpers import get_overlay_layer

        overlay_layer = get_overlay_layer(widget)
    except Exception:
        overlay_layer = None
    instances_controller = _resolve_controller(
        "panel_instances", "_magnifier_instances_controller"
    )
    instances_host = None
    if instances_controller is not None:
        try:
            instances_host = getattr(
                getattr(instances_controller, "manager", None), "host", None
            )
        except Exception:
            instances_host = None
    instances_popups = None
    instances_popup = None
    if overlay_layer is not None:
        try:
            instances_popups = getattr(overlay_layer, "_value_popups", None)
            if isinstance(instances_popups, dict):
                instances_popup = instances_popups.get("magnifier_instances_popup")
        except Exception:
            instances_popup = None
    instances_was_visible = _transient_visible(instances_popup)
    for host_obj in (instances_host, ui_manager, widget):
        if host_obj is not None and hasattr(host_obj, "_magn_instances_popup_open"):
            try:
                if bool(getattr(host_obj, "_magn_instances_popup_open", False)):
                    instances_was_visible = True
            except Exception:
                pass
    if instances_controller is not None:
        try:
            bubble = getattr(instances_controller, "_bubble", None)
            is_open = getattr(bubble, "is_open", None)
            if callable(is_open) and is_open():
                instances_was_visible = True
        except Exception:
            pass
    if instances_was_visible:
        if instances_controller is not None:
            try:
                instances_controller.hide()
            except Exception:
                pass
        if _transient_visible(instances_popup):
            _hide_widget(instances_popup)
        if overlay_layer is not None and _transient_present(instances_popup):
            try:
                overlay_layer.hide_popup("magnifier_instances_popup")
            except Exception:
                pass
        for host_obj in (instances_host, ui_manager, widget):
            if host_obj is not None and hasattr(host_obj, "_magn_instances_popup_open"):
                try:
                    host_obj._magn_instances_popup_open = False
                except Exception:
                    pass
        still_visible = _transient_visible(instances_popup)
        for host_obj in (instances_host, ui_manager, widget):
            if host_obj is not None and hasattr(host_obj, "_magn_instances_popup_open"):
                try:
                    if bool(getattr(host_obj, "_magn_instances_popup_open", False)):
                        still_visible = True
                except Exception:
                    pass
        if not still_visible:
            dismissed = True

    if dismissed:
        try:
            from sli_ui_toolkit.managers import NavigationManager

            manager = NavigationManager.get_instance()
            _ = manager.layers
            if (
                origin_focus is not None
                and isinstance(origin_focus, QWidget)
                and sip.isValid(origin_focus)
                and _transient_visible(origin_focus)
                and QApplication.focusWidget() is not origin_focus
                and callable(getattr(manager, "set_navigation_focus", None))
            ):
                manager.set_navigation_focus(
                    origin_focus, reason=manager.current_focus_reason()
                )
        except Exception:
            pass
    return dismissed


def hide_magnifier_settings_flyout(widget, *, clear_focus: bool = False) -> None:
    """Dismiss the tab's magnifier settings flyout and its canonical layer."""
    try:
        flyout = getattr(widget, "magnifier_settings_flyout", None)
        if flyout is None:
            return
        try:
            visible = bool(flyout.isVisible())
        except RuntimeError:
            return
        if not visible:
            return
        controller = getattr(widget, "_magnifier_settings_hover", None)
        hide_preview = getattr(controller, "_hide_preview", None)
        if callable(hide_preview):
            hide_preview()
        try:
            visible = bool(flyout.isVisible())
        except RuntimeError:
            return
        if visible:
            flyout.hide()
        if clear_focus:
            focused = QApplication.focusWidget()
            if isinstance(focused, QWidget) and widget is not None:
                try:
                    if focused is widget or widget.isAncestorOf(focused):
                        focused.clearFocus()
                except RuntimeError:
                    pass
    except RuntimeError:
        pass
    except Exception:
        pass


class ImageComparePopupClosing:
    def __init__(self, manager, widget):
        self.manager = manager
        self.widget = widget

    def close_at_pointer(self, global_pos: QPointF) -> bool:
        host = self.manager.host
        if not self._visible(host.unified_flyout):
            return False
        self._close_unified_flyout_if_needed(global_pos)
        return True

    def hide_same_window(self) -> None:
        host = self.manager.host
        try:
            flyout = host.unified_flyout
            if self._visible(flyout):
                flyout.start_closing_animation()
                self.widget.combo_image1.setFlyoutOpen(False)
                self.widget.combo_image2.setFlyoutOpen(False)
        except RuntimeError:
            pass
        except Exception:
            pass
        try:
            if host._magn_popup_open and self.widget.magnifier_visibility_flyout is not None:
                self.manager.panel_visibility.hide(reason="hide_transient_same_window_ui")
        except Exception:
            pass
        try:
            if host._magn_instances_popup_open:
                self.manager.panel_instances.hide()
        except Exception:
            pass
        hide_magnifier_settings_flyout(self.widget)

    def has_focus_inside(self, new_widget) -> bool:
        host = self.manager.host
        # Rename / properties open a modal dialog; focus leaves the flyout but
        # the list must stay up for the duration of that prompt.
        app = QApplication.instance()
        if isinstance(app, QApplication) and app.activeModalWidget() is not None:
            return True
        if new_widget is not None and sip.isValid(new_widget):
            try:
                window = new_widget.window()
            except RuntimeError:
                window = None
            if isinstance(window, QDialog) and window.isModal():
                return True
        unified = host.unified_flyout
        if self._visible(unified):
            if getattr(unified, "_is_refreshing", False):
                return True
            if new_widget is not None and sip.isValid(new_widget):
                parent = new_widget.parent()
                while parent is not None:
                    if parent is unified:
                        return True
                    parent = parent.parent()
        magnifier_flyout = self.widget.magnifier_visibility_flyout
        if self._visible(magnifier_flyout) and new_widget is not None:
            parent = new_widget
            while parent is not None:
                if parent is magnifier_flyout:
                    return True
                parent = parent.parent()
        return False

    def _visible(self, widget) -> bool:
        if widget is None or not sip.isValid(widget):
            return False
        try:
            return bool(widget.isVisible())
        except RuntimeError:
            return False

    def _close_unified_flyout_if_needed(self, global_pos: QPointF):
        host = self.manager.host
        flyout = host.unified_flyout
        if not self._visible(flyout):
            return
        local_pos = host.parent_widget.mapFromGlobal(global_pos.toPoint())
        flyout_rect_local = flyout.geometry()
        button_rects = []
        for btn in (self.widget.combo_image1, self.widget.combo_image2):
            rect = btn.rect()
            rect.moveTo(btn.mapTo(host.parent_widget, rect.topLeft()))
            button_rects.append(rect)
        is_click_on_any_button = any(r.contains(local_pos) for r in button_rects)
        is_click_inside_flyout = flyout_rect_local.contains(local_pos)
        is_click_on_flyout_child = self._is_click_on_widget_or_children(
            flyout, global_pos.toPoint()
        )
        if hasattr(flyout, "panel_left"):
            for panel in [flyout.panel_left, flyout.panel_right]:
                if hasattr(panel, "list_view") and hasattr(
                    panel.list_view, "custom_v_scrollbar"
                ):
                    scrollbar = panel.list_view.custom_v_scrollbar
                    if self._visible(scrollbar):
                        scrollbar_global_rect = QRect(
                            scrollbar.mapToGlobal(QPoint(0, 0)), scrollbar.size()
                        )
                        if scrollbar_global_rect.contains(global_pos.toPoint()):
                            return
        if (
            not is_click_on_any_button
            and not is_click_inside_flyout
            and not is_click_on_flyout_child
        ):
            flyout.start_closing_animation()
            self.widget.combo_image1.setFlyoutOpen(False)
            self.widget.combo_image2.setFlyoutOpen(False)

    def _is_click_on_widget_or_children(self, widget, global_pos_point):
        if not self._visible(widget):
            return False
        local_pos_for_widget = widget.mapFromGlobal(global_pos_point)
        return widget.rect().contains(local_pos_for_widget)
