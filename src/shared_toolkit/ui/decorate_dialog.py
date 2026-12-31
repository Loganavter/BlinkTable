"""App-side wrapper around toolkit `decorate_dialog`.

Resolves AppIcon-named window-control icons before delegating to
``sli_ui_toolkit.decorate_dialog``.

Also installs an application-wide event filter that auto-decorates any
``QDialog`` / ``QMessageBox`` that's about to be shown for the first time —
otherwise error/warning popups would slip through with the OS native frame.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QMessageBox,
    QWidget,
)

from sli_ui_toolkit import CustomTitleBar, decorate_dialog as _toolkit_decorate_dialog
from sli_ui_toolkit.theme import ThemeManager
from sli_ui_toolkit.widgets import DEFER_CLICK_AWAIT_RIPPLE
from ui.theming import polish_themed_dialog, resolve_theme_color

CUSTOM_DECORATION_RESIZE_MARGIN = 8

#: Standard CSD window-control roles (the titlebarRole widget property). The
#: toolkit creates these mouse-only (``NoFocus``); a dialog whose title bar is
#: keyboard-navigable has to make them focus stops itself, otherwise the bar
#: section has nothing to land on.
_WINDOW_CONTROL_ROLES = frozenset({"min", "max", "close"})

_TITLE_BAR_NAV_HANDLE_ATTR = "_title_bar_nav_handle"


def _make_window_controls_focusable(title_bar: QWidget) -> None:
    """Turn the bar's mouse-only window controls into keyboard focus stops."""
    for control in title_bar.findChildren(QWidget):
        try:
            if control.property("titlebarRole") in _WINDOW_CONTROL_ROLES:
                control.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        except (RuntimeError, TypeError):
            continue


def register_dialog_title_bar_navigation(dialog: QDialog):
    """Declare a CSD-decorated dialog's title bar as its top canonical region.

    Idempotent.  Returns the canonical surface handle (or ``None`` when the
    dialog has no CSD bar).  The title bar region sits above the dialog's
    body regions (priority -100): Down from the bar enters the first body row,
    Up from the first row returns to the bar.
    """
    title_bar = getattr(dialog, "_csd_title_bar", None)
    if title_bar is None:
        return None

    handle = getattr(dialog, _TITLE_BAR_NAV_HANDLE_ATTR, None)
    if handle is not None:
        return handle
    _make_window_controls_focusable(title_bar)
    from ui.main_window.title_bar_navigation import declare_title_bar_surface

    on_escape = None
    if isinstance(dialog, QDialog):
        def _escape() -> bool:
            try:
                if dialog.isVisible():
                    dialog.reject()
                    return True
            except RuntimeError:
                return False
            return False
        on_escape = _escape
    handle = declare_title_bar_surface(
        title_bar, root=dialog, on_escape=on_escape
    )
    dialog._title_bar_nav_handle = handle  # type: ignore[attr-defined]
    dialog._title_bar_nav_section = handle  # type: ignore[attr-defined]
    return handle


def unregister_dialog_title_bar_navigation(dialog: QDialog) -> None:
    """Drop the dialog title-bar region (idempotent)."""
    handle = getattr(dialog, _TITLE_BAR_NAV_HANDLE_ATTR, None)
    if handle is None:
        return
    try:
        handle.unregister()
    except Exception:
        pass
    dialog._title_bar_nav_handle = None  # type: ignore[attr-defined]
    dialog._title_bar_nav_section = None  # type: ignore[attr-defined]


def register_dialog_auto_navigation(dialog: QWidget, rows, *, tag: str = "dialog-rows"):
    """Declare a dialog's controls as one canonical region (idempotent).

    Rows are the dialog's controls in visual order: Down/Up walk them,
    Left/Right move inside a row, Return/Enter activate the focused control.
    The title-bar region uses priority -100 and this body region priority 0 on
    the same dialog base surface, so Down from the bar enters the first row and
    Up from the first row returns to the bar.

    Implementation lives in ``shared_toolkit.ui.dialog_rows_navigation``
    (CSD decoration and row navigation are separate concerns — file-size
    policy); this entry point stays next to the title-bar helper it pairs
    with. See :func:`~shared_toolkit.ui.dialog_rows_navigation.
    register_dialog_auto_navigation` for the ``rows`` shape.
    """
    from shared_toolkit.ui.dialog_rows_navigation import (
        register_dialog_auto_navigation as _register,
    )

    return _register(dialog, rows, tag=tag)


def resolve_csd_band(window) -> int:
    """Effective CSD outer-band inset for ``window``.

    The frameless surface carries a transparent outer band (resize-grab
    margin) beyond the visible body. Maximized/fullscreen windows cannot be
    edge-resized, so the band (and everything inset by it — the painted
    body, the root-layout content) must collapse to 0 there; otherwise an
    invisible strip remains around the window that window-capture tools
    include (painted with the window background once the body fills the
    surface).
    """
    if window.isMaximized() or window.isFullScreen():
        return 0
    try:
        return int(window.property("_csd_outer_band") or 0)
    except Exception:
        return 0


_MSGBOX_TITLE_BY_ICON = {
    QMessageBox.Icon.Critical: "Error",
    QMessageBox.Icon.Warning: "Warning",
    QMessageBox.Icon.Information: "Information",
    QMessageBox.Icon.Question: "Confirm",
}


def _resolve_dialog_title(dialog: QDialog) -> str:
    title = dialog.windowTitle() or ""
    if title:
        return title
    if isinstance(dialog, QMessageBox):
        return _MSGBOX_TITLE_BY_ICON.get(dialog.icon(), "Message")
    return ""


#: Standard *host* dialogues that keep the native close-only chrome: a file
#: chooser may be a platform-native window whose own frame owns the controls,
#: and a message box is a modal notification, not a workspace. Handing them a
#: CSD minimize/maximize pair would either duplicate the OS buttons or invite
#: the user to maximize an error popup.
_CLOSE_ONLY_DIALOG_TYPES = (QFileDialog, QMessageBox)


#: The window flags every app-owned (non-main) window declares — the set the
#: video editor already had. Owner rule, 2026-10-28: "give the export dialog the
#: same flags as the video editor, and ideally every window that is not the main
#: one". Eight dialog classes each declared their own subset (Export/Settings/
#: Help/Properties: close-only; video editor: all four), so platform code that
#: reads the hints (Windows native frames, Qt's own state bookkeeping) saw eight
#: different answers. The CSD draws the buttons from its own config, so this is
#: about declaring one capability set, not about drawing.
_DIALOG_WINDOW_FLAGS = (
    Qt.WindowType.Window
    | Qt.WindowType.WindowTitleHint
    | Qt.WindowType.WindowCloseButtonHint
    | Qt.WindowType.WindowMaximizeButtonHint
    | Qt.WindowType.WindowMinimizeButtonHint
)


def _normalize_dialog_window_flags(dialog: QDialog) -> None:
    """Give an app dialog the uniform flag set (idempotent, keeps extra flags).

    Qt's own ``QFileDialog``/``QMessageBox`` are skipped: their frame can be
    platform-native, where forcing hints either duplicates the OS buttons or
    silently de-natives the dialog. Every other app window — including the
    compact ``_csd_opt_out`` prompts, where the hints change nothing because the
    CSD still shows a close-only row — gets the same four hints as the editor.
    """
    if isinstance(dialog, _CLOSE_ONLY_DIALOG_TYPES):
        return
    flags = dialog.windowFlags()
    wanted = (flags & ~Qt.WindowType.WindowType_Mask) | _DIALOG_WINDOW_FLAGS
    if wanted == flags:
        return
    was_visible = False
    try:
        was_visible = dialog.isVisible()
    except RuntimeError:
        return
    dialog.setWindowFlags(wanted)
    if was_visible:
        # setWindowFlags hides a visible widget; re-show so the Polish-path
        # decoration of a dialog that is already up does not make it vanish.
        dialog.show()


def _wants_window_controls(dialog: QDialog) -> bool:
    """Default answer to "does this dialog get minimize **and** maximize?".

    The app-wide rule: every app-owned window carries the same three
    functional controls (minimize / maximize-restore / close). The exceptions
    are deliberate, not accidental, and are the two checks below:

    * ``_csd_opt_out`` — the dialog manages its own chrome and presents
      itself as a *compact prompt* (``AppMessageDialog`` /
      ``AppTextInputDialog`` set it before calling :func:`decorate_dialog`
      themselves); those keep the close button only, matching the
      ``WindowCloseButtonHint``-only window flags they declare.
    * :data:`_CLOSE_ONLY_DIALOG_TYPES` — Qt's own ``QFileDialog`` /
      ``QMessageBox``.

    Callers can still force either way per call site by passing
    ``show_minimize=`` / ``show_maximize=`` explicitly — the predicate only
    fills the default. Covered by
    ``tests/plugins/test_dialog_window_controls.py``.
    """
    if bool(getattr(dialog, "_csd_opt_out", False)):
        return False
    if isinstance(dialog, _CLOSE_ONLY_DIALOG_TYPES):
        return False
    return True


def decorate_dialog(
    dialog: QDialog,
    *,
    title: str = "",
    # None -> ask _wants_window_controls (app dialogs: all three controls;
    # compact prompts / Qt standard dialogs: close only).
    show_minimize: bool | None = None,
    show_maximize: bool | None = None,
    show_close: bool = True,
    resizable: bool = True,
    # Closing a dialog can do real work (session save, plugin teardown) —
    # let the close button's press ripple finish first by default. Pass
    # None to opt a specific dialog out and keep the sync (instant) click.
    defer_close_click: object = DEFER_CLICK_AWAIT_RIPPLE,
) -> CustomTitleBar | None:
    existing = getattr(dialog, "_csd_title_bar", None)
    if existing is not None:
        return existing if isinstance(existing, CustomTitleBar) else None
    # polish_themed_dialog can re-enter via the app Polish interceptor and
    # stack a second CustomTitleBar.HEIGHT onto the layout top margin.
    if bool(getattr(dialog, "_csd_decorating", False)):
        return None

    _normalize_dialog_window_flags(dialog)

    if show_minimize is None or show_maximize is None:
        wants_controls = _wants_window_controls(dialog)
        if show_minimize is None:
            show_minimize = wants_controls
        if show_maximize is None:
            show_maximize = wants_controls

    from ui.icon_manager import AppIcon

    dialog._csd_decorating = True  # type: ignore[attr-defined]  # dynamic attr
    try:
        theme_manager = ThemeManager.get_instance()
        polish_themed_dialog(theme_manager, dialog)

        title_bar = _toolkit_decorate_dialog(
            dialog,
            title=title,
            minimize_icon=AppIcon.MINIMIZE,
            maximize_icon=AppIcon.MAXIMIZE,
            restore_icon=AppIcon.RESTORE,
            close_icon=AppIcon.WINDOW_CLOSE,
            show_minimize=show_minimize,
            show_maximize=show_maximize,
            show_close=show_close,
            resizable=resizable,
            resize_margin=CUSTOM_DECORATION_RESIZE_MARGIN,
            defer_close_click=defer_close_click,
        )
        if title_bar is not None:
            register_dialog_title_bar_navigation(dialog)
        return title_bar
    finally:
        dialog._csd_decorating = False  # type: ignore[attr-defined]  # dynamic attr


def install_dialog_help_menu(
    dialog: QDialog,
    *,
    page: str | None = None,
    anchor: str | None = None,
    title_bar: CustomTitleBar | None = None,
) -> object | None:
    """Install the main-window Help menu (label + dropdown) on a dialog title bar.

    Same entries as the host Help menu: Show Help and Find Action. Leading
    zone, left of the title — mirrors ``MainWindowMenuController`` Help.
    Idempotent; no-op when decorations are off / title bar missing.
    """
    existing = getattr(dialog, "_csd_help_menu_strip", None)
    if existing is not None:
        return existing

    bar = title_bar if title_bar is not None else getattr(dialog, "_csd_title_bar", None)
    if bar is None:
        return None
    set_leading = getattr(bar, "set_leading", None)
    if not callable(set_leading):
        return None

    from resources.translations import get_current_language, tr
    from sli_ui_toolkit.widgets import ContextMenuAction, ContextMenuSeparator
    from ui.actions.palette.dialog import open_help_page
    from ui.main_window.csd_menu_strip import CsdMenuSpec, CsdMenuStrip

    lang = get_current_language() or "en"

    def _tr(key: str, fallback: str) -> str:
        text = tr(key, lang)
        return fallback if text == key else text

    def _on_triggered(action_id: str, _data: object) -> None:
        if action_id == "help.show":
            open_help_page(page or "workspace.export", anchor)
            return
        if action_id == "help.find_action":
            from ui.actions.palette import show_command_palette

            owner = getattr(dialog, "_find_action_owner_tab", None)
            show_command_palette(parent=dialog, active_tab=owner)

    try:
        from ui.icon_manager import themed_icon as _themed_icon
    except Exception:
        _themed_icon = None  # type: ignore[assignment]

    def _icon(name: str):
        try:
            return _themed_icon(name) if _themed_icon is not None else None
        except Exception:
            return None

    strip = CsdMenuStrip(
        [
            CsdMenuSpec(
                label=_tr("menu.help", "Help"),
                entries=[
                    ContextMenuAction(
                        "help.show",
                        _tr("menu.show_help", "Show Help"),
                        icon=_icon("help.svg"),
                    ),
                    ContextMenuSeparator(),
                    ContextMenuAction(
                        "help.find_action",
                        _tr("menu.find_action", "Find Action"),
                        icon=_icon("magnifier.svg"),
                        shortcut="Ctrl+Shift+P",
                    ),
                ],
                on_triggered=_on_triggered,
            )
        ],
        parent=bar,
    )
    set_leading(strip)
    dialog._csd_help_menu_strip = strip  # type: ignore[attr-defined]  # dynamic attr
    return strip


# Back-compat alias used by early call sites / tests.
install_dialog_help_button = install_dialog_help_menu


def configure_custom_decoration_resize_margin() -> None:
    """Widen toolkit frameless resize hit target for custom-decorated dialogs."""
    from sli_ui_toolkit.ui.windows import frameless

    frameless.RESIZE_MARGIN = CUSTOM_DECORATION_RESIZE_MARGIN


class _DialogDecorationInterceptor(QObject):
    """Catch every top-level QDialog at Polish-time and decorate it.

    Polish fires once during widget setup, before the window is mapped onto
    the screen — calling :func:`decorate_dialog` here means the frameless flag
    is applied while the QWindow is still hidden, so there is no visible
    flicker. Dialogs that already carry ``_csd_title_bar`` (i.e. explicitly
    decorated by their authors) are skipped. Set ``_csd_opt_out = True`` on a
    dialog instance to bypass this filter entirely (the compact prompts do
    that and decorate themselves).

    The control set is not a second decision point: the call passes no
    ``show_minimize`` / ``show_maximize``, so :func:`_wants_window_controls`
    decides — app dialogs made here get all three controls, while Qt's
    ``QFileDialog`` / ``QMessageBox`` stay close-only.
    """

    def eventFilter(self, watched, event):
        try:
            if event.type() != QEvent.Type.Polish:
                return False
            if not isinstance(watched, QDialog):
                return False
            if not watched.isWindow():
                return False
            if getattr(watched, "_csd_title_bar", None) is not None:
                return False
            if bool(getattr(watched, "_csd_decorating", False)):
                return False
            if bool(getattr(watched, "_csd_opt_out", False)):
                return False
            decorate_dialog(watched, title=_resolve_dialog_title(watched))
        except (RuntimeError, AttributeError, TypeError):
            return False
        except Exception:
            pass
        return False


def install_application_dialog_decorations(app: QApplication | None) -> None:
    """Install the app-wide auto-decoration filter (idempotent)."""
    if app is None or getattr(app, "_csd_filter_installed", False):
        return
    interceptor = _DialogDecorationInterceptor(app)
    app.installEventFilter(interceptor)
    app._csd_filter_installed = True  # type: ignore[attr-defined]  # dynamic attr
    app._csd_filter = interceptor  # type: ignore[attr-defined]  # dynamic attr