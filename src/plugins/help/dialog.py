"""Hierarchical help dialog: hubs, back bar, host-composed document pages.

The page body is ``Text(mode="rich")``; the scroll area, the "On this
page" TOC card and the figure lightbox are host-owned chrome around it (the
toolkit ``Text`` never scrolls itself and owns no TOC/lightbox — see
``sli-ui-toolkit docs/dev/TEXT_UNIFICATION.md`` §4/§7).
"""
# Audit-Meta: pattern=qdialog-wiring reason="one Help QDialog — HelpDocumentView + search wiring"

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QSize, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)
from plugins.help import topic_search
from plugins.help.back_bar import HelpBackBar
from plugins.help.hub_page import HelpHubPage
from plugins.help.labels import node_title
from plugins.help.layout_geometry import (
    HELP_SIDEBAR_DEFAULT_WIDTH,
    HELP_SIDEBAR_MAX_WIDTH,
    HELP_SIDEBAR_MIN_WIDTH,
    apply_help_dialog_geometry,
)
from plugins.help.navigator import HelpNavigator
from plugins.help.tree import (
    HelpNode,
    get_help_tree,
    read_help_page_markdown,
    resolve_help_asset,
    resolve_help_body_path,
)
from resources.translations import tr
from shared_toolkit.ui.layout_sizing import (
    defer_dialog_geometry,
    handle_application_font_change,
    install_dialog_geometry_lifecycle,
)
from shared_toolkit.ui.themed_dialog import ThemedDialog

from .image_lightbox import HelpImageLightbox
from sli_ui_toolkit.managers import scaled_px
from sli_ui_toolkit.ui.managers import connect_ui_metrics
from sli_ui_toolkit.ui.managers.ui_metrics import AXIS_SCALE
from sli_ui_toolkit.ui.managers.ui_font import ui_font
from sli_ui_toolkit.ui.widgets.composite.help_sections import (
    normalize_help_language,
    toc_title_for_language,
)
from sli_ui_toolkit.ui.widgets.text.engine.markdown import (
    HeadingBlock,
    HelpBlock,
    collect_heading_anchors,
    parse_help_blocks,
)
from sli_ui_toolkit.ui.widgets.helpers import unregister_hover_widget
from sli_ui_toolkit.widgets import (
    Button,
    CustomLineEdit,
    SidebarDialogShell,
    SurfaceScrollArea,
    Text,
)
from ui.icon_manager import AppIcon, get_app_icon
from ui.layout_spacing import sidebar_header_host
from ui.theming import try_resolve_theme_color
from core.log_names import APP_LOGGER_NAME

logger = logging.getLogger(APP_LOGGER_NAME)


def _current_theme_name() -> str:
    """Toolkit theme name (``light``/``dark``) that figures variant on.

    Same source as the rest of the app (``ThemeManager``); read at resolve
    time so a theme switch applies on the next page render. An uninitialised
    manager (headless imports/tests) degrades to the toolkit default.
    """
    try:
        from sli_ui_toolkit.theme import ThemeManager

        return str(ThemeManager.get_instance().get_current_theme()).strip().lower()
    except Exception:  # never let theming break help rendering
        logger.debug("Help: theme manager unavailable, using light asset variants")
        return "light"


#: "On this page" card metrics (design px, resolved through ``scaled_px``).
_TOC_TITLE_PX = 13
_TOC_LINK_PX = 14
_TOC_LINK_H = 20
_TOC_PAD_X = 12
_TOC_PAD_Y = 10
_TOC_SPACING = 4
_TOC_RADIUS = 8
#: Page padding around the document body + TOC (was ``HelpDocumentView``'s
#: root layout: 20/16/20/24 with 10 px between TOC and body).
_DOC_PAGE_MARGIN_X = 20
_DOC_PAGE_MARGIN_TOP = 16
_DOC_PAGE_MARGIN_BOTTOM = 24
_DOC_PAGE_SPACING = 10


def _theme_manager():
    from sli_ui_toolkit.theme import ThemeManager

    return ThemeManager.get_instance()


def _toc_accent_color() -> QColor | None:
    """Accent token for TOC links (``None`` when the palette has no accent)."""
    color = try_resolve_theme_color(_theme_manager(), "accent")
    return QColor(color) if color is not None and color.isValid() else None


def _toc_border_color() -> QColor | None:
    """TOC card border: ``help.separator`` with a ``dialog.border`` fallback."""
    manager = _theme_manager()
    color = try_resolve_theme_color(manager, "help.separator")
    if color is None or not color.isValid():
        color = try_resolve_theme_color(manager, "dialog.border")
    return QColor(color) if color is not None and color.isValid() else None


def _toc_link_button(title: str, parent: QWidget) -> Button:
    """One TOC row: ghost ``Button`` (painter pipeline) painted as an accent link.

    ``HelpDocumentView``'s private ``_LinkLabel`` (a ``Label`` subclass with a
    hand-painted focus ring) is gone with the old host; a ghost button already
    carries hover/pressed/focus/Return-Space activation from the toolkit.
    """
    button = Button(
        text=title,
        variant="ghost",
        # ``size`` is design px already — the toolkit applies the scale factor.
        size=(0, _TOC_LINK_H),
        content_padding=(_TOC_PAD_X, 0, _TOC_PAD_X, 0),
        content_align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        parent=parent,
    )
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    font = QFont(ui_font())
    font.setPixelSize(scaled_px(_TOC_LINK_PX))
    button.setFont(font)
    _apply_toc_link_color(button)
    return button


def _apply_toc_link_color(button: Button) -> None:
    accent = _toc_accent_color()
    if accent is not None:
        button.setForegroundColor(accent)


class _HelpToc(QWidget):
    """Host-owned "On this page" card (border painted, never QSS).

    Replaces the TOC frame ``HelpDocumentView`` used to build internally: the
    toolkit ``Text`` deliberately exposes no TOC surface (TEXT_UNIFICATION §4),
    so the list, its title and its chrome live here. ``anchorActivated`` carries
    the heading id; the dialog maps it through ``Text.scroll_to_anchor``.
    """

    anchorActivated = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HelpDocumentToc")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._title_text = ""
        self._items: tuple[tuple[str, str], ...] = ()
        self._rows: list[Button] = []
        self._layout = QVBoxLayout(self)
        self._layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._apply_metrics()
        self._title = Text(
            "",
            mode="plain",
            variant="caption",
            bold=True,
            pixel_size=_TOC_TITLE_PX,
            parent=self,
        )
        self._layout.addWidget(self._title, 0, Qt.AlignmentFlag.AlignTop)
        self.hide()
        _theme_manager().theme_changed.connect(self._on_theme_changed)
        connect_ui_metrics(
            self, self._on_metrics_changed, axes=frozenset({AXIS_SCALE})
        )

    # -- geometry ----------------------------------------------------------

    def _apply_metrics(self) -> None:
        self._layout.setContentsMargins(
            scaled_px(_TOC_PAD_X),
            scaled_px(_TOC_PAD_Y),
            scaled_px(_TOC_PAD_X),
            scaled_px(_TOC_PAD_Y),
        )
        self._layout.setSpacing(scaled_px(_TOC_SPACING))

    def _on_metrics_changed(self, *_args: object) -> None:
        # Row height/font are design px resolved at build time; rebuild.
        self.set_items(self._title_text, self._items)
        self._apply_metrics()
        self.updateGeometry()

    def _on_theme_changed(self, *_args: object) -> None:
        for row in self._rows:
            _apply_toc_link_color(row)
        self.update()

    # -- content -----------------------------------------------------------

    def set_items(
        self, title: str, items: tuple[tuple[str, str], ...]
    ) -> None:
        """Rebuild the card; hidden when there are fewer than two sections."""
        self._title_text = str(title)
        self._items = tuple(items)
        self._title.setText(self._title_text)
        self._dispose_rows()
        for anchor, text in self._items:
            row = _toc_link_button(text, self)
            row.clicked.connect(lambda a=anchor: self.anchorActivated.emit(a))
            self._layout.addWidget(row, 0, Qt.AlignmentFlag.AlignTop)
            self._rows.append(row)
        self.setVisible(len(self._items) >= 2)

    def _dispose_rows(self) -> None:
        for row in self._rows:
            try:
                unregister_hover_widget(row)
            except Exception:
                pass
            row.hide()
            row.setParent(None)
            row.deleteLater()
        self._rows = []

    # -- chrome ------------------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        del event
        color = _toc_border_color()
        if color is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(color, 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(
            self.rect().adjusted(0, 0, -1, -1), _TOC_RADIUS, _TOC_RADIUS
        )
        painter.end()


class _HelpMouseNavFilter(QObject):
    """App-wide mouse back/forward filter owned by ``HelpDialog``.

    Must not be the dialog itself: if ``HelpDialog`` is the installed filter,
    ``deleteLater`` leaves a dangling app filter and theme/paint storms then
    blow up with ``HelpDialog already deleted`` inside ``eventFilter``.
    A child ``QObject`` is destroyed with the dialog and Qt removes it from the
    application filter list automatically.
    """

    def __init__(self, dialog: HelpDialog) -> None:
        super().__init__(dialog)
        self._dialog = dialog

    def eventFilter(self, watched, event) -> bool:
        dialog = self._dialog
        try:
            from shiboken6 import isValid

            if not isValid(dialog) or not isValid(self):
                return False
        except ImportError:
            pass
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and dialog.isVisible()
            and isinstance(watched, QWidget)
            and (watched is dialog or dialog.isAncestorOf(watched))
            and isinstance(event, QMouseEvent)
        ):
            button = event.button()
            if button == Qt.MouseButton.BackButton and dialog._nav.can_go_back():
                dialog._go_back()
                return True
            if button == Qt.MouseButton.ForwardButton and dialog._nav.can_go_forward():
                dialog._go_forward()
                return True
        return False


class HelpDialog(ThemedDialog):
    def __init__(self, current_language: str, app_name: str, parent=None):
        super().__init__(parent)
        self.current_language = current_language
        self.app_name = app_name
        self._tree = get_help_tree()
        self._nav = HelpNavigator(self._tree)
        self._pending_anchor: str | None = None
        self._pending_video_url: str | None = None
        self._pending_learn_more_url: str | None = None
        self._current_body_file = None
        #: Host-owned TOC title (retranslated on language change; the toolkit
        #: ``Text`` deliberately owns no TOC — TEXT_UNIFICATION §4).
        self._toc_title = toc_title_for_language(current_language)
        #: Markdown the current page was rendered from (the host keeps it: the
        #: ``Text`` facade clears ``source_markdown`` on ``set_blocks``, and
        #: copy-as-Markdown must still map a selection back to the page source).
        self._document_source_markdown = ""
        self._lightbox: HelpImageLightbox | None = None
        self._syncing_sidebar = False
        self._search_mode = False
        self._mouse_nav_filter: _HelpMouseNavFilter | None = None
        #: Bumped whenever the host scrolls the content to a position the user
        #: asked for; deferred focus restores scheduled by an earlier render
        #: compare against it and retire instead of revealing a row over it.
        self._content_scroll_generation = 0

        title = tr("help.help", language=current_language)
        self.setWindowTitle(title)
        self.setWindowIcon(get_app_icon(AppIcon.HELP))
        self.setObjectName("HelpDialog")
        self._external_prev_focus = None
        self._external_prev_window = None
        # Independent top-level window (not transient-for the main shell), so
        # opening Help from Video Editor / Export does not bury those windows.
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowMinimizeButtonHint
        )
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setSizeGripEnabled(True)
        self.resize(scaled_px(880), scaled_px(620))

        self._build_ui()
        self.install_dialog_geometry(self._apply_dialog_geometry)
        # ThemedDialog already reconnects geometry on theme_changed; do not pass
        # theme_manager here — a bare lambda would outlive deleteLater'd dialogs.
        install_dialog_geometry_lifecycle(self, self._apply_dialog_geometry)
        self.mark_theme_ui_ready()

        from shared_toolkit.ui.decorate_dialog import (
            decorate_dialog,
            register_dialog_title_bar_navigation,
        )

        decorate_dialog(self, title=title)
        # Topmost section: Down from the bar enters the back bar, Up from the
        # back bar returns here. Registered before the help row sections.
        register_dialog_title_bar_navigation(self)
        self._setup_topic_search()
        self._setup_help_navigation()
        self._render_current()

    def _setup_help_navigation(self) -> None:
        """Wire keyboard navigation for Help: back bar → sidebar (search+list) ↔ content."""
        try:
            from sli_ui_toolkit.managers import NavigationManager
            from sli_ui_toolkit.ui.managers.navigation_sections import (
                AutoNavigationSection,
                ToolbarRowsSection,
            )

            if getattr(self, "_help_navigation_installed", None):
                return
            self._help_navigation_installed = True

            # Back bar (top) — single row with back + crumbs
            back_section = ToolbarRowsSection(
                lambda: [self._back_bar] if self._back_bar.isVisible() else [],
                tag="help-backbar",
            )

            # Sidebar column (search field + nav list) — auto-discovers both.
            sidebar_column = getattr(self.shell, "sidebar_column", None)
            sidebar_owner = sidebar_column if sidebar_column is not None else self.nav_widget
            sidebar_section = AutoNavigationSection(
                sidebar_owner, tag="help-sidebar"
            )

            def _focus_content() -> bool:
                host = getattr(self, "_content_host", None)
                if host is None:
                    return False
                return NavigationManager.get_instance().focus_section_for_owner(host)

            def _focus_sidebar() -> bool:
                # Сохраняем выбранный ряд, а не search (как в _restore)
                try:
                    btn = self.nav_widget.current_row_button()
                    if btn is not None:
                        from shiboken6 import isValid as _isValid

                        if _isValid(btn) and btn.isVisible():
                            btn.setFocus(Qt.FocusReason.OtherFocusReason)
                            return True
                except Exception:
                    pass
                return NavigationManager.get_instance().focus_section_for_owner(
                    sidebar_owner
                )

            sidebar_section._on_exit_right = lambda reason=None: _focus_content()  # type: ignore[attr-defined]
            content_host = getattr(self, "_content_host", None)
            content_section = None
            if content_host is not None:
                content_section = AutoNavigationSection(
                    content_host, tag="help-content"
                )
                content_section._on_exit_left = lambda reason=None: _focus_sidebar()  # type: ignore[attr-defined]

            mgr = NavigationManager.get_instance()
            mgr.register(self._back_bar, back_section)
            mgr.register(sidebar_owner, sidebar_section)
            if content_host is not None and content_section is not None:
                mgr.register(content_host, content_section)

            self._help_back_section = back_section
            self._help_sidebar_section = sidebar_section
            self._help_content_section = content_section
        except Exception:
            logger.exception("help navigation setup failed")

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._install_mouse_nav_filter()
        # Сохраняем внешний фокус до того как _focus_help_container его перетянет
        try:
            from PySide6.QtWidgets import QApplication
            from shiboken6 import isValid as _isValid

            fw = QApplication.focusWidget()
            # Ищем топ-левел вне диалога
            if fw is not None and _isValid(fw) and not self.isAncestorOf(fw):
                self._external_prev_focus = fw
                # Запоминаем окно для activate
                self._external_prev_window = fw.window()
            else:
                # Фолбэк — активное окно приложения (MainWindow)
                aw = QApplication.activeWindow()
                if aw is not None and aw is not self:
                    self._external_prev_window = aw
                # Пробуем NavigationManager.last_keyboard_focus
                try:
                    from sli_ui_toolkit.managers import NavigationManager

                    kbd = NavigationManager.get_instance().last_keyboard_focus()
                    if kbd is not None and _isValid(kbd) and not self.isAncestorOf(kbd):
                        self._external_prev_focus = kbd
                except Exception:
                    pass
        except Exception:
            pass
        QTimer.singleShot(0, self._focus_help_container)
        QTimer.singleShot(60, self._focus_help_container)

    def _focus_is_in_title_bar(self, focused: QWidget | None) -> bool:
        """True when *focused* is the CSD title bar or a control inside it.

        The bar is a navigation section of its own
        (``register_dialog_title_bar_navigation``), so focus resting in it is a
        real stop — a deferred focus grant must never take it away. Both grants
        fire late (0 and 60 ms after show / after a page render), and on a slow
        runner that lands *between* two key presses: a keyboard walk
        bar -> back bar -> bar loses its middle hop to the timer and the dialog
        then looks like it resolved Up into another section (measured
        2026-10-28: ``Button -> HelpHubPage -> help-content-host`` 200 ms after
        focusing the close button, while the same keys walk ``Button ->
        WindowControlsCluster -> CustomTitleBar`` once the timers have fired).
        Quarantined as
        ``tests/runtime/test_dialog_title_bar_nav.py::test_help_dialog_title_bar_is_navigable``;
        it is a late timer, not layout geometry.
        """
        bar = getattr(self, "_csd_title_bar", None)
        if bar is None or focused is None:
            return False
        try:
            from shiboken6 import isValid

            if not isValid(bar):
                return False
            return focused is bar or bar.isAncestorOf(focused)
        except (RuntimeError, TypeError):
            return False

    def _focus_help_container(self) -> None:
        try:
            from shiboken6 import isValid

            if not isValid(self) or not self.isVisible():
                return
            # A deferred restore must not steal focus (and therefore the scroll
            # position) from a widget the user already focused inside the
            # content: the 60 ms timer can fire after a TOC-row click, focus
            # the first content row and scroll the area back to the top
            # (measured: click -> 1196, timer -> 8).
            focused = QApplication.focusWidget()
            if focused is not None and (
                focused is self._content_host
                or self._content_host.isAncestorOf(focused)
            ):
                return
            if self._focus_is_in_title_bar(focused):
                # Title-bar focus is a legitimate stop (its section owns Up);
                # this timer repairs "nothing focused yet", it does not take
                # focus back from the chrome.
                return
            # Modality comes from the input device, never from this dialog:
            # forcing ``_last_input_keyboard = True`` here made a MOUSE-opened
            # help window grant ``OtherFocusReason`` to the section bootstrap
            # (``focus_first``), which paints the keyboard ring on the first
            # content card ("About"). Same policy as every other programmatic
            # setFocus: ``current_focus_reason()`` (mouse → no ring).
            from sli_ui_toolkit.managers import NavigationManager

            reason = NavigationManager.get_instance().current_focus_reason()
            # Prefer the sidebar column (search+list) when visible — like main
            # window, keep focus on the container before first arrow, not on an
            # invisible Button. Down from the container will land on the first
            # visible row (search field) with a visible ring.
            sidebar_column = getattr(self.shell, "sidebar_column", None)
            if sidebar_column is not None and sidebar_column.isVisible():
                sidebar_column.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                sidebar_column.setFocus(reason)
                return
            if self.nav_widget.isVisible() and self.nav_widget.count() > 0:
                self.nav_widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                self.nav_widget.setFocus(reason)
                return
            if self._back_bar.isVisible():
                self._back_bar.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                self._back_bar.setFocus(reason)
                return
            host = getattr(self, "_content_host", None)
            if host is not None and isValid(host):
                host.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                host.setFocus(reason)
        except Exception:
            pass

    def hideEvent(self, event) -> None:
        self._remove_mouse_nav_filter()
        # Возвращаем фокус наружу, чтобы не остаться в None (сценарий 23:42:16:980)
        try:
            from PySide6.QtWidgets import QApplication
            from shiboken6 import isValid as _isValid

            # Если фокус всё ещё внутри диалога или уже потерян (None), вернём наружу
            fw = QApplication.focusWidget()
            inside = fw is not None and _isValid(fw) and self.isAncestorOf(fw)
            lost = fw is None or (fw is not None and not _isValid(fw))
            if inside or lost:
                # Returning focus must follow the input device, not a hard-coded
                # OtherFocusReason: a mouse-driven close would otherwise paint
                # the keyboard ring on the restored widget (same class as
                # inv-flyout-focus-mouse; policy: current_focus_reason()).
                reason = Qt.FocusReason.OtherFocusReason
                try:
                    from sli_ui_toolkit.managers import NavigationManager

                    reason = NavigationManager.get_instance().current_focus_reason()
                except Exception:
                    pass
                target = getattr(self, "_external_prev_focus", None)
                win = getattr(self, "_external_prev_window", None)
                if target is not None and _isValid(target) and target.isVisible():
                    target.setFocus(reason)
                elif win is not None and _isValid(win):
                    # Widget-level setFocus only — no request_window_activation:
                    # a hide-time activation tick lands a turn after the user
                    # gesture, its xdg token is stale, and the compositor
                    # parks the host as demanding-attention instead.
                    try:
                        from sli_ui_toolkit.managers import NavigationManager

                        kbd = NavigationManager.get_instance().last_keyboard_focus()
                        if kbd is not None and _isValid(kbd) and kbd.isVisible() and win.isAncestorOf(kbd):
                            kbd.setFocus(reason)
                        else:
                            win.setFocus(reason)
                    except Exception:
                        win.setFocus(reason)
                else:
                    # Последний фолбэк — первое topLevel MainWindow (setFocus —
                    # виджетный фокус без токена активации, без тиков).
                    for w in QApplication.topLevelWidgets():  # ALLOWED: focus-fallback — generic top-level MainWindow activation, not tab-specific
                        if w.isVisible() and (w.objectName() == "MainWindow" or "ImageComparisonApp" in type(w).__name__):
                            w.setFocus(reason)
                            break
                    else:
                        aw = QApplication.activeWindow()
                        if aw is not None and _isValid(aw):
                            aw.setFocus(reason)
        except Exception:
            pass
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        # close → hide уже вернёт фокус, но на случай прямого close без hide
        try:
            from PySide6.QtWidgets import QApplication
            from shiboken6 import isValid as _isValid

            fw = QApplication.focusWidget()
            if fw is not None and _isValid(fw) and self.isAncestorOf(fw):
                # Тот же возврат что в hideEvent, но до super().closeEvent
                target = getattr(self, "_external_prev_focus", None)
                if target is not None and _isValid(target) and target.isVisible():
                    from sli_ui_toolkit.managers import NavigationManager

                    target.setFocus(
                        NavigationManager.get_instance().current_focus_reason()
                    )
        except Exception:
            pass
        self._remove_mouse_nav_filter()
        super().closeEvent(event)

    def deleteLater(self) -> None:
        self._remove_mouse_nav_filter()
        self._unregister_help_navigation()
        super().deleteLater()

    def _unregister_help_navigation(self) -> None:
        """Withdraw this dialog's sections from the shared NavigationManager.

        Sections hold strong refs to dialog-owned widgets; without an
        explicit unregister a destroyed dialog leaves stale owners in the
        global registry (focus can be routed into dead widgets).
        Idempotent — safe to call from both close and destroy paths.
        """
        from shared_toolkit.ui.decorate_dialog import (
            unregister_dialog_title_bar_navigation,
        )

        unregister_dialog_title_bar_navigation(self)
        if not getattr(self, "_help_navigation_installed", None):
            return
        self._help_navigation_installed = False
        try:
            from sli_ui_toolkit.managers import NavigationManager

            mgr = NavigationManager.get_instance()
        except Exception:
            return
        owners = [
            getattr(self, "_back_bar", None),
            getattr(getattr(self, "shell", None), "sidebar_column", None)
            or getattr(self, "nav_widget", None),
            getattr(self, "_content_host", None),
        ]
        for owner in owners:
            if owner is None:
                continue
            try:
                mgr.unregister(owner)
            except Exception:
                pass

    def _install_mouse_nav_filter(self) -> None:
        if self._mouse_nav_filter is not None:
            return
        app = QApplication.instance()
        if app is None:
            return
        filt = _HelpMouseNavFilter(self)
        app.installEventFilter(filt)
        self._mouse_nav_filter = filt

    def _remove_mouse_nav_filter(self) -> None:
        filt = self._mouse_nav_filter
        if filt is None:
            return
        app = QApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(filt)
            except RuntimeError:
                pass
        self._mouse_nav_filter = None
        try:
            filt.deleteLater()
        except RuntimeError:
            pass

    def eventFilter(self, watched, event) -> bool:
        # Tests call this directly for mouse back/forward; delegate to the
        # dedicated filter object when present.
        filt = self._mouse_nav_filter
        if filt is not None:
            return filt.eventFilter(watched, event)
        return False

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._back_bar = HelpBackBar(self)
        self._back_bar.backRequested.connect(self._go_back)
        self._back_bar.segmentActivated.connect(self._on_crumb)
        root.addWidget(self._back_bar)

        self._search_field = CustomLineEdit()
        self._search_field.setObjectName("HelpSearchField")
        self._search_field.setPlaceholderText(
            tr("help.search_placeholder", language=self.current_language)
        )
        self._search_field.setClearButtonEnabled(True)
        # The sidebar can shrink to HELP_SIDEBAR_MIN_WIDTH — keep the field's
        # own minimum well below that so it never blocks the drag.
        self._search_field.setMinimumWidth(scaled_px(1))

        self.shell = SidebarDialogShell(
            sidebar_width=HELP_SIDEBAR_DEFAULT_WIDTH,
            content_margins=(0, 0, 0, 0),
            content_spacing=0,
            sidebar_header=sidebar_header_host(self._search_field),
        )
        self.nav_widget = self.shell.sidebar
        self.nav_widget.enable_minimal_scrollbar()
        self.nav_widget.setObjectName("help-nav-list")
        self.nav_widget.setMinimumWidth(scaled_px(HELP_SIDEBAR_MIN_WIDTH))
        self.nav_widget.setMaximumWidth(scaled_px(HELP_SIDEBAR_MAX_WIDTH))
        if self.shell.sidebar_column is not None:
            # The shell pins the whole column to sidebar_width (280); lower
            # it to the same minimum as the nav list so the splitter can
            # actually shrink the sidebar (the field's own minimum is ~0).
            self.shell.sidebar_column.setObjectName("help-sidebar-column")
            self.shell.sidebar_column.setMinimumWidth(
                scaled_px(HELP_SIDEBAR_MIN_WIDTH)
            )
        self.nav_widget.currentRowChanged.connect(self._on_sidebar_row)
        self._install_sidebar_splitter()

        # Help owns its content column; drop the unused pages stack so it cannot
        # leave a zero-size scroll sibling / compete for layout space.
        unused_stack = self.shell.pages_stack
        self.shell.content_layout.removeWidget(unused_stack)
        unused_stack.setParent(None)
        unused_stack.deleteLater()

        content_col = QWidget(self.shell.content_area)
        content_col.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        content_layout = QVBoxLayout(content_col)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        self._scroll = SurfaceScrollArea(content_col)
        # QScrollArea can report sizeHint(0,0); without a floor, stretch=1 still
        # allocates zero height and the hub looks like a blank white pane.
        self._scroll.setMinimumSize(0, 1)
        self._scroll.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        content_layout.addWidget(self._scroll, 1)

        self._content_host = QWidget()
        self._content_host.setObjectName("help-content-host")
        self._content_host.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self._content_layout = QVBoxLayout(self._content_host)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(0)
        self._scroll.setWidget(self._content_host)

        self._hub_page = HelpHubPage(self._content_host)
        self._hub_page.childActivated.connect(self._open_node)
        # Host-owned document page: page padding + TOC card + the painted text
        # body. The toolkit ``Text`` never scrolls itself (the outer
        # ``SurfaceScrollArea`` does) and owns no TOC/lightbox chrome.
        self._document_page = QWidget(self._content_host)
        self._document_page.setObjectName("help-document-page")
        self._document_page.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        page_layout = QVBoxLayout(self._document_page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(0)
        self._document_page_layout = page_layout
        self._apply_document_page_metrics()

        self._toc = _HelpToc(self._document_page)
        self._toc.anchorActivated.connect(self._scroll_to_anchor)
        self._document = Text(
            mode="rich",
            parent=self._document_page,
            resolve_asset=self._resolve_asset,
            open_external_links=False,
        )
        self._document.set_panel_fill(True)
        self._document.linkActivated.connect(self._on_document_link)
        self._document.imageActivated.connect(self._on_document_image)
        self._document.textContextMenuRequested.connect(self._on_text_context_menu)
        page_layout.addWidget(self._toc, 0, Qt.AlignmentFlag.AlignTop)
        page_layout.addWidget(self._document, 1)
        connect_ui_metrics(
            self, self._on_document_page_metrics_changed, axes=frozenset({AXIS_SCALE})
        )

        self._content_layout.addWidget(self._hub_page)
        self._content_layout.addWidget(self._document_page)
        self._hub_page.hide()
        self._hide_document()

        self.shell.content_layout.addWidget(content_col, 1)
        root.addWidget(self.shell, 1)

    def _install_sidebar_splitter(self) -> None:
        """Replace the shell HBox with a draggable sidebar | content splitter."""
        layout = self.shell.main_layout
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)

        # With a sidebar header (search field) the splitter owns the whole
        # sidebar column, not the bare nav list.
        sidebar_widget = (
            self.shell.sidebar_column
            if self.shell.sidebar_column is not None
            else self.shell.sidebar
        )
        self._splitter = QSplitter(Qt.Orientation.Horizontal, self.shell)
        self._splitter.setObjectName("HelpSidebarSplitter")
        self._splitter.setChildrenCollapsible(False)
        self._splitter.setHandleWidth(scaled_px(6))
        self._splitter.addWidget(sidebar_widget)
        self._splitter.addWidget(self.shell.content_area)
        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)
        self._splitter.setSizes(
            [
                scaled_px(HELP_SIDEBAR_DEFAULT_WIDTH),
                max(
                    scaled_px(400),
                    scaled_px(880) - scaled_px(HELP_SIDEBAR_DEFAULT_WIDTH),
                ),
            ]
        )
        layout.addWidget(self._splitter)

    def _set_sidebar_expanded(self, expanded: bool) -> None:
        splitter = getattr(self, "_splitter", None)
        if splitter is None:
            self.nav_widget.setVisible(expanded)
            return
        total = max(1, sum(splitter.sizes()) or self.width())
        if expanded:
            self.nav_widget.setMinimumWidth(scaled_px(HELP_SIDEBAR_MIN_WIDTH))
            self.nav_widget.setMaximumWidth(scaled_px(HELP_SIDEBAR_MAX_WIDTH))
            self.nav_widget.setVisible(True)
            if self.shell.sidebar_column is not None:
                self.shell.sidebar_column.setVisible(True)
            left = splitter.sizes()[0] if splitter.sizes() else 0
            if left < scaled_px(HELP_SIDEBAR_MIN_WIDTH):
                left = scaled_px(HELP_SIDEBAR_DEFAULT_WIDTH)
            splitter.setSizes([left, max(1, total - left)])
        else:
            # Collapse the whole sidebar column — nav list *and* the search
            # header: at hubs (no siblings) the root/main section owns the
            # full width, so the search field is not shown there.
            self.nav_widget.setVisible(False)
            if self.shell.sidebar_column is not None:
                self.shell.sidebar_column.setVisible(False)
            splitter.setSizes([0, total])

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            if getattr(self, "_search_mode", False):
                self.clear_topic_search()
            event.accept()
            return
        super().keyPressEvent(event)

    def _apply_dialog_geometry(self) -> None:
        apply_help_dialog_geometry(self)

    def changeEvent(self, event: QEvent) -> None:
        handle_application_font_change(self, event)
        super().changeEvent(event)

    def on_dialog_theme_changed(self) -> None:
        # Hub cards store eager QIcons; same freeze as session_picker had.
        self.setWindowIcon(get_app_icon(AppIcon.HELP))
        self._hub_page.sync_icons()

    def update_language(self, new_language: str) -> None:
        self.current_language = new_language
        self.setWindowTitle(tr("help.help", language=self.current_language))
        self._toc_title = toc_title_for_language(self.current_language)
        self._search_field.setPlaceholderText(
            tr("help.search_placeholder", language=self.current_language)
        )
        if self._search_mode:
            # Re-run the live search so result rows match the new language.
            self._apply_topic_search()
        self._render_current()
        defer_dialog_geometry(self, self._apply_dialog_geometry)

    def navigate_to(
        self,
        slug: str,
        anchor: str | None = None,
        *,
        video_url: str | None = None,
        learn_more_url: str | None = None,
    ) -> None:
        """Open a topic by dotted help path (``help://``-style page key)."""
        try:
            node_id = self._tree.resolve_path(slug)
        except KeyError:
            logger.warning("Help navigate_to: unknown page %r", slug)
            self._render_missing_page(slug)
            return
        self._pending_anchor = anchor
        self._pending_video_url = video_url
        self._pending_learn_more_url = learn_more_url
        self._nav.push(node_id)
        self._render_current()

    def _render_missing_page(self, slug: str) -> None:
        """Web-canon 404: render a placeholder without touching the nav stack."""
        self._current_body_file = None
        self._render_document(f"## Missing page\n\nNo help topic `{slug}`.\n")

    def _open_node(self, node_id: str) -> None:
        self._pending_anchor = None
        self._pending_video_url = None
        self._pending_learn_more_url = None
        self._nav.push(node_id)
        self._render_current()

    def _go_back(self) -> None:
        self._pending_anchor = None
        self._pending_video_url = None
        self._pending_learn_more_url = None
        self._nav.pop()
        self._render_current()

    def _go_forward(self) -> None:
        self._pending_anchor = None
        self._pending_video_url = None
        self._pending_learn_more_url = None
        if not self._nav.can_go_forward():
            return
        self._nav.go_forward()
        self._render_current()

    def _on_crumb(self, node_id: str) -> None:
        self._pending_anchor = None
        self._pending_video_url = None
        self._pending_learn_more_url = None
        self._nav.pop_to(node_id)
        self._render_current()

    def _on_sidebar_row(self, row: int) -> None:
        if self._syncing_sidebar or row < 0:
            return
        if self._search_mode:
            self._on_search_result_activated(row)
            return
        siblings = self._sidebar_sibling_ids()
        if row >= len(siblings):
            return
        target = siblings[row]
        if target == self._nav.current_id:
            return
        self._pending_anchor = None
        self._nav.replace_sibling(target)
        self._render_current()

    # ---- topic search (matches titles + page content, ranked) ----
    # Logic lives in plugins/help/topic_search.py — see docs/dev/CODE_PATTERNS.md.

    def _setup_topic_search(self) -> None:
        topic_search._setup_topic_search(self)

    def _on_search_text_changed(self, _text: str) -> None:
        topic_search._on_search_text_changed(self, _text)

    def _apply_topic_search(self) -> None:
        topic_search._apply_topic_search(self)

    def _rank_topic_matches(self, query: str) -> list[tuple[str, int, bool]]:
        return topic_search._rank_topic_matches(self, query)

    def _on_search_result_activated(self, row: int) -> None:
        topic_search._on_search_result_activated(self, row)

    def clear_topic_search(self) -> None:
        topic_search.clear_topic_search(self)

    def _sidebar_sibling_ids(self) -> list[str]:
        current = self._nav.current_id
        if current == self._tree.root_id:
            return []
        return [n.node_id for n in self._tree.siblings_of(current)]

    def _save_prev_focus(self) -> None:
        try:
            from PySide6.QtWidgets import QApplication
            from shiboken6 import isValid
            fw = QApplication.focusWidget()
            if fw is not None and isValid(fw) and self.isAncestorOf(fw):
                # Remember which section + exact left sub-target (search vs list)
                self._prev_focus_was_content = self._content_host.isAncestorOf(fw) or fw is self._content_host
                self._prev_focus_was_search = fw is self._search_field or self._search_field.isAncestorOf(fw)
                self._prev_focus_was_left = self.nav_widget.isAncestorOf(fw) or fw is self.nav_widget or self._prev_focus_was_search or self._back_bar.isAncestorOf(fw)
            else:
                self._prev_focus_was_content = False
                self._prev_focus_was_search = False
                self._prev_focus_was_left = False
        except Exception:
            self._prev_focus_was_content = False
            self._prev_focus_was_search = False
            self._prev_focus_was_left = False

    def _render_current(self) -> None:
        # Save where focus was before window change for UX: keep it in same column
        try:
            self._save_prev_focus()
        except Exception:
            pass
        node = self._nav.current_node()
        lang = self.current_language
        crumbs = tuple(
            (nid, node_title(self._tree.require(nid), lang))
            for nid in self._nav.stack
        )
        self._back_bar.set_breadcrumb(crumbs)
        self._back_bar.set_can_go_back(self._nav.can_go_back())
        self._sync_sidebar()

        open_topic = tr("help.open_topic", language=lang)
        if open_topic == "help.open_topic":
            open_topic = "Open topic"
        self._hub_page.set_language(lang, open_topic_label=open_topic)
        self._hub_page.set_icon_resolvers(self._tree.icon_resolvers)

        if node.kind == "hub":
            children = self._tree.children_of(node.node_id)
            self._hub_page.set_hub(node, children)
            self._hub_page.show()
            self._hide_document()
            self._current_body_file = None
        else:
            body = node.body or ""
            body_path = resolve_help_body_path(
                lang, body, body_root=node.body_root
            )
            self._current_body_file = body_path if body_path.is_file() else None
            md = read_help_page_markdown(
                lang, body, body_root=node.body_root
            )
            # Append per-action external links (video/learn_more) if provided
            # via navigate_to. This keeps the descriptor optional and
            # reuses existing markdown link rendering (no new block type).
            extra_parts: list[str] = []
            if self._pending_video_url:
                extra_parts.append(f"[Video]({self._pending_video_url})")
            if self._pending_learn_more_url:
                extra_parts.append(f"[Learn more]({self._pending_learn_more_url})")
            if extra_parts:
                md = md.rstrip() + "\n\n" + " — ".join(extra_parts) + "\n"
            self._render_document(md)
            if self._pending_anchor:
                anchor = self._pending_anchor
                self._pending_anchor = None
                QTimer.singleShot(0, lambda a=anchor: self._scroll_to_anchor(a))

        defer_dialog_geometry(self, self._apply_dialog_geometry)
        # Both deferred restores belong to THIS render: they must retire
        # themselves if the content gets scrolled before they fire (see
        # ``_scroll_to_document_y``), otherwise the 60 ms one focuses the
        # first content row and the scroll area reveals it — over a TOC
        # anchor scroll the user asked for in between.
        generation = self._content_scroll_generation
        QTimer.singleShot(
            0, lambda: self._restore_focus_after_window_change(generation)
        )
        QTimer.singleShot(
            60, lambda: self._restore_focus_after_window_change(generation)
        )

    def _restore_focus_after_window_change(self, generation: int | None = None) -> None:
        """Декларативный рестейт фокуса после перестройки hub/document.

        Заменяет 116-строчный императивный обход с ручным findChildren-сортировкой
        на 15-строчный вызов через NavigationManager (Phase 5 plan_navigation_simplification).
        Идея как в Settings: секции уже зарегистрированы (help-sidebar/help-content),
        их AutoNavigationSection._auto_rows() уже сканирует StrongFocus + сортировку.
        """
        if generation is not None and generation != self._content_scroll_generation:
            # The host moved the content (TOC row, in-page anchor, search hit)
            # after this restore was scheduled. The user's scroll owns the
            # content: re-focusing a content row here would reveal it through
            # the scroll area and drag the bar off the anchor (measured: TOC
            # click -> 1150, this deferred restore -> 8).
            return
        try:
            from shiboken6 import isValid
            from PySide6.QtWidgets import QApplication

            if not isValid(self) or not self.isVisible():
                return
            focused = QApplication.focusWidget()
            if self._focus_is_in_title_bar(focused):
                # The CSD title bar is not one of the columns this restore
                # repairs, and it owns its own section: focus resting there is
                # live keyboard focus, so a 60 ms restore must not move it (see
                # ``_focus_is_in_title_bar``; without this the bar -> back bar
                # -> bar sequence lost its first hop to a late timer).
                return
            if focused is not None and isValid(focused) and self.isAncestorOf(focused) and focused.isVisible():
                if focused.objectName() in ("HelpBackBar", "HelpSearchField", "HelpDialog"):
                    pass
                elif self._content_host.isAncestorOf(focused) or self.nav_widget.isAncestorOf(focused) or self._back_bar.isAncestorOf(focused) or focused is self._search_field:
                    # Навигабельный виджет всё ещё жив — не трогаем (как в Settings)
                    if focused.objectName() not in ("HelpBackBar",):
                        return
            from sli_ui_toolkit.managers import NavigationManager

            # Modality policy (never forced): a page re-render triggered by a
            # mouse click must not give the restored widget a keyboard ring.
            _reason = NavigationManager.get_instance().current_focus_reason()
            was_left = getattr(self, "_prev_focus_was_left", False)
            was_search = getattr(self, "_prev_focus_was_search", False)
            # Декларативно: фокус в ту колонку где был до навигации, без ручного findChildren
            # Для левой колонки сохраняем точную позицию: search → search, список → текущий ряд
            try:
                from sli_ui_toolkit.managers import NavigationManager as _NM

                mgr = _NM.get_instance()
                sidebar_owner = getattr(self.shell, "sidebar_column", None) or self.nav_widget
                if was_left:
                    if was_search and self._search_field.isVisible():
                        self._search_field.setFocus(_reason)
                        return
                    # Список: предпочитаем current_row_button, а не первый StrongFocus (search)
                    try:
                        btn = self.nav_widget.current_row_button()
                        if btn is not None:
                            from shiboken6 import isValid as _isValid

                            if _isValid(btn) and btn.isVisible():
                                btn.setFocus(_reason)
                                return
                    except Exception:
                        pass
                    if mgr.focus_section_for_owner(sidebar_owner):
                        return
                    if mgr.focus_section_for_owner(self._content_host):
                        return
                else:
                    if mgr.focus_section_for_owner(self._content_host):
                        return
                    if mgr.focus_section_for_owner(sidebar_owner):
                        return
            except Exception:
                pass
            # Fallback — прямые setFocus
            if self._search_field.isVisible():
                self._search_field.setFocus(_reason)
                return
            if self._back_bar.isVisible():
                self._back_bar.setFocus(_reason)
        except Exception:
            pass

    # ---- document page (host-owned chrome around Text) ----

    def _apply_document_page_metrics(self) -> None:
        """Page padding in design px, re-resolved on a live UI-scale change."""
        self._document_page_layout.setContentsMargins(
            scaled_px(_DOC_PAGE_MARGIN_X),
            scaled_px(_DOC_PAGE_MARGIN_TOP),
            scaled_px(_DOC_PAGE_MARGIN_X),
            scaled_px(_DOC_PAGE_MARGIN_BOTTOM),
        )
        self._document_page_layout.setSpacing(scaled_px(_DOC_PAGE_SPACING))

    def _on_document_page_metrics_changed(self, *_args: object) -> None:
        self._apply_document_page_metrics()
        self._document_page.updateGeometry()
        self._document.updateGeometry()

    @staticmethod
    def _toc_items(blocks: tuple[HelpBlock, ...]) -> tuple[tuple[str, str], ...]:
        """``(anchor, title)`` for the page's ``###`` sections (the old rule)."""
        return tuple(
            (anchor, title)
            for anchor, title in collect_heading_anchors(blocks)
            if any(
                isinstance(block, HeadingBlock)
                and block.level == 3
                and block.anchor == anchor
                for block in blocks
            )
        )

    def _render_document(self, markdown: str) -> None:
        """Render one page: parse once, feed ``Text`` blocks + the host TOC."""
        self._document_source_markdown = markdown
        blocks = parse_help_blocks(markdown)
        self._document.set_blocks(blocks)
        self._toc.set_items(self._toc_title, self._toc_items(blocks))
        self._show_document()

    def _show_document(self) -> None:
        self._document_page.show()
        self._document.show()
        self._hub_page.hide()

    def _hide_document(self) -> None:
        # Clear the painted page on hub navigation (the old host cleared its
        # canvas too); the next page re-renders blocks + TOC.
        self._document.set_blocks(())
        self._toc.set_items(self._toc_title, ())
        self._document.hide()
        self._document_page.hide()

    def _document_scroll_target(self, y: int) -> int:
        """Scroll-area value that puts document-space ``y`` at the viewport top.

        ``Text`` reports content-space y; the body sits below the page padding
        and the TOC card inside the same scroll content, so the host maps it
        through the page (the old host's ``ensureWidgetVisible(marker, 0, 24)``
        did the same mapping implicitly).
        """
        content_y = self._document.mapTo(self._content_host, QPoint(0, int(y))).y()
        return max(0, content_y)

    def _scroll_to_document_y(self, y: int) -> None:
        """Scroll the outer area so document-space ``y`` lands at the top.

        Scrolling the content is the host's decision, so it also retires the
        deferred focus restores of the render that preceded it: a restore's
        ``focus_first`` reveals its row through this same scroll area and
        would otherwise undo the scroll the user just asked for.
        """
        self._content_scroll_generation += 1
        bar = self._scroll.verticalScrollBar()
        bar.setValue(self._document_scroll_target(y))

    def _scroll_to_anchor(self, anchor: str) -> None:
        # ``Text.scroll_to_anchor`` returns a widget-space y (the old host
        # returned a QWidget for ``ensureWidgetVisible`` — that contract is
        # gone by design; the host scroll area owns scrolling).
        y = self._document.scroll_to_anchor(anchor)
        if y is None:
            return
        self._scroll_to_document_y(y)
        # The same click that asked for this anchor also handed focus to the
        # TOC row it hit, so a focus-reveal may follow it inside this very
        # turn. The anchor owns the outcome: re-assert it once on the next
        # event-loop turn, after that focus handoff (same ordering rule as
        # the guard in ``_focus_help_container``).
        QTimer.singleShot(0, lambda a=anchor: self._reassert_anchor_scroll(a))

    def _reassert_anchor_scroll(self, anchor: str) -> None:
        """Re-apply ``anchor`` once, after the click's focus handoff.

        Re-resolves the anchor rather than replaying a cached value: the page
        may have been re-rendered in the meantime, and a gone anchor is a
        no-op instead of a scroll into stale geometry.
        """
        y = self._document.scroll_to_anchor(anchor)
        if y is not None:
            self._scroll_to_document_y(y)

    def _on_document_image(self, path: str) -> None:
        """Host-owned lightbox (``Text`` must never open a popup itself)."""
        pixmap = self._load_full_pixmap(path)
        if pixmap is None or pixmap.isNull():
            return
        host = self.window() if self.window() is not None else self
        if self._lightbox is None or self._lightbox.parent() is not host:
            if self._lightbox is not None:
                self._lightbox.hide()
                self._lightbox.deleteLater()
            self._lightbox = HelpImageLightbox(host)
        self._lightbox.show_pixmap(pixmap)

    def _load_full_pixmap(self, path: str) -> QPixmap | None:
        resolved: str | Path | QPixmap | None = path
        if self._resolve_asset is not None:
            resolved = self._resolve_asset(path)
        if resolved is None:
            return None
        if isinstance(resolved, QPixmap):
            return resolved
        file_path = Path(resolved)
        if not file_path.is_file():
            return None
        pix = QPixmap(str(file_path))
        return pix if not pix.isNull() else None

    def _sync_sidebar(self) -> None:
        if self._search_mode:
            # A live search owns the sidebar; navigation must not rebuild the
            # sibling tree under it. clear_topic_search() restores the tree.
            return
        self._syncing_sidebar = True
        try:
            self.nav_widget.clear()
            siblings = self._sidebar_sibling_ids()
            current = self._nav.current_id
            current_row = -1
            lang = self.current_language
            for index, sid in enumerate(siblings):
                title = node_title(self._tree.require(sid), lang)
                item = self.nav_widget.add_item(title)
                item.setSizeHint(QSize(0, scaled_px(35)))
                if sid == current:
                    current_row = index
            if current_row >= 0:
                self.nav_widget.setCurrentRow(current_row)
            self._set_sidebar_expanded(bool(siblings))
        finally:
            self._syncing_sidebar = False

    def _resolve_asset(self, rel_path: str):
        return resolve_help_asset(
            rel_path,
            self._current_body_file,
            locale=self.current_language,
            theme=_current_theme_name(),
        )

    def _on_text_context_menu(self, global_pos) -> None:
        from plugins.help.text_context_menu import open_help_text_context_menu

        open_help_text_context_menu(
            dialog=self,
            document=self._document,
            global_pos=global_pos,
            language=self.current_language,
            source_markdown=self._document_source_markdown,
        )

    def _on_document_link(self, href: str) -> None:
        if not href:
            return
        if href.startswith("#"):
            self._scroll_to_anchor(href[1:])
            return
        if href.startswith("help://"):
            rest = href[len("help://") :]
            page, _, anchor = rest.partition("#")
            self.navigate_to(page, anchor or None)
            return
        if href.startswith(("http://", "https://")):
            QDesktopServices.openUrl(QUrl(href))
