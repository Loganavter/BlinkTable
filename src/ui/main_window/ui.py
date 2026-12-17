import logging
import time

from PySide6.QtWidgets import (
    QStackedWidget,
    QWidget,
)

from resources.translations import tr
from ui.host_debug import (
    workspace_transition_debug,
    workspace_transition_debug_enabled,
)
from ui.icon_manager import AppIcon
from ui.main_window.layouts import LayoutComposer
from ui.widgets.workspace_tab_strip import WorkspaceTabStrip
from core.log_names import APP_LOGGER_NAME

logger = logging.getLogger(APP_LOGGER_NAME)


def _widget_in_content_subtree(widget, content) -> bool:
    """True when ``widget`` renders inside the below-strip content area.

    Toast anchors must be tab-owned canvas widgets (inside
    ``workspace_content_widget``), never the window itself: a window-level
    anchor would let toasts overlap the tab strip. Fail-open (True) for
    non-widget doubles and when the content host is not built yet.
    """
    if content is None or not hasattr(content, "parentWidget"):
        return True
    if widget is None or not hasattr(widget, "parentWidget"):
        return True
    node = widget
    for _ in range(100):
        if node is content:
            return True
        try:
            node = node.parentWidget()
        except RuntimeError:
            return False
        if node is None:
            return False
    return False


def enable_workspace_tab_reordering(strip) -> bool:
    """Turn on drag-to-reorder for the workspace tab strip. Default ON.

    Tab reordering is a basic tab-strip affordance, so the app switches it on
    unconditionally (no setting, no "enable" step) — ``AdaptiveTabStrip`` ships
    it off so that a host which never asks keeps a click-only strip.

    Guarded on purpose: the app may run against a released ``sli-ui-toolkit``
    that predates ``setMovable``. Then the strip keeps exactly today's
    click-only behaviour instead of raising at startup. Returns True when the
    strip accepted the call.
    """
    if strip is None or not hasattr(strip, "setMovable"):
        logger.debug(
            "workspace tab strip: %s has no setMovable — drag reorder stays off",
            type(strip).__name__,
        )
        return False
    try:
        strip.setMovable(True)
    except Exception:
        logger.debug(
            "workspace tab strip: setMovable(True) failed", exc_info=True
        )
        return False
    return True


class Ui_ImageComparisonApp:
    """Owns widget construction and exposes the update API used by the presenter.

    Layout assembly is delegated to LayoutComposer (ui/main_window/layouts.py).
    """

    def setupUi(self, main_window: QWidget):
        self.main_window = main_window
        from resources.translations import emit_language_changed

        emit_language_changed(self._current_language())
        self._create_static_widgets(main_window)
        self._layout = LayoutComposer(self)
        self._layout.build(main_window)
        from ui.main_window.translations import install_translations

        install_translations(self)

    def _create_static_widgets(self, main_window: QWidget):
        self.workspace_tabs = WorkspaceTabStrip(
            add_icon=AppIcon.ADD,
            close_icon=AppIcon.CLOSE,
            parent=main_window,
        )
        self.btn_new_session = self.workspace_tabs.add_button
        enable_workspace_tab_reordering(self.workspace_tabs)
        self.workspace_stack = QStackedWidget(main_window)
        self._tab_registry = None
        self.legacy_tab_widgets: dict = {}
        # True while ``sync_workspace_tabs`` restores the saved order: those
        # programmatic ``moveTab`` calls must not be reported as a user drag
        # (see ``ui.presenters.main_window.workspace_tab_order``).
        self._restoring_tab_order = False

    def _current_language(self) -> str:
        try:
            store = getattr(self.main_window, "store", None)
            if store is None:
                return "en"
            return store.settings.current_language
        except AttributeError:
            return "en"

    def sync_workspace_tabs(self, sessions, active_session_id):
        debug = workspace_transition_debug_enabled()
        t0 = time.perf_counter() if debug else 0.0
        tabs = self.workspace_tabs
        language = self._current_language()
        # Restoring the saved order is not a user drag: while this flag is set
        # the ``tabMoved`` persistence hook leaves the store alone, so a
        # rebuild can never write an intermediate strip order back.
        self._restoring_tab_order = True
        tabs.blockSignals(True)
        try:
            sessions = list(sessions)
            desired_ids = [getattr(session, "id", None) for session in sessions]
            structure_changed = self._drop_stale_workspace_tabs(
                tabs, desired_ids
            )
            text_changed = False

            active_index = -1
            for position, session in enumerate(sessions):
                tab_text = self._localized_session_title(session, language)
                # Identity, not position: the strip and the store may disagree
                # after a close/create, and a tab must never be renamed into
                # another session just because it sits at the same index.
                index = self._workspace_tab_index(tabs, session.id)
                if index < 0:
                    tabs.insertTab(position, tab_text)
                    index = position
                    structure_changed = True
                elif index != position:
                    # Restore the persisted order (saved in the session list
                    # order, which is what a project file writes/reads).
                    tabs.moveTab(index, position)
                    structure_changed = True
                if tabs.tabText(index) != tab_text:
                    tabs.setTabText(index, tab_text)
                    text_changed = True
                if tabs.tabData(index) != session.id:
                    tabs.setTabData(index, session.id)
                if hasattr(tabs, "setTabIcon"):
                    icon = self._icon_for_session_type(
                        getattr(session, "session_type", "")
                    )
                    if icon is not None:
                        current_icon = None
                        if hasattr(tabs, "tabIcon"):
                            try:
                                current_icon = tabs.tabIcon(index)
                            except Exception:
                                current_icon = None
                        if (
                            current_icon is None
                            or current_icon.cacheKey() != icon.cacheKey()
                        ):
                            tabs.setTabIcon(index, icon)
                if session.id == active_session_id:
                    active_index = position

            if active_index >= 0 and tabs.currentIndex() != active_index:
                tabs.setCurrentIndex(active_index)
            if (
                structure_changed
                or text_changed
                or not getattr(self, "_workspace_tabs_synced", False)
            ):
                tabs.refresh_close_buttons()
                self._workspace_tabs_synced = True
        finally:
            tabs.blockSignals(False)
            self._restoring_tab_order = False
        if debug:
            workspace_transition_debug(
                "ui.sync_workspace_tabs timing sessions=%d total_ms=%.2f",
                len(sessions),
                (time.perf_counter() - t0) * 1000.0,
            )

    def _icon_for_session_type(self, session_type: str):
        registry = getattr(self, "_tab_registry", None)
        if registry is None or not session_type:
            return None
        try:
            tab = registry.get_tab(session_type)
        except Exception:
            return None
        if tab is None:
            return None
        try:
            return getattr(tab, "icon", None)
        except Exception:
            return None

    def refresh_workspace_tab_icons(self) -> None:
        """Re-resolve themed tab icons after a live theme switch."""
        tabs = getattr(self, "workspace_tabs", None)
        if tabs is None or not hasattr(tabs, "setTabIcon"):
            return
        store = getattr(self.main_window, "store", None)
        if store is None:
            return
        for index in range(tabs.count()):
            session_id = tabs.tabData(index)
            if not session_id:
                continue
            try:
                session = store.get_workspace_session(session_id)
            except Exception:
                session = None
            if session is None:
                continue
            icon = self._icon_for_session_type(
                getattr(session, "session_type", "")
            )
            if icon is not None:
                tabs.setTabIcon(index, icon)

    @staticmethod
    def _workspace_tab_index(tabs, session_id) -> int:
        """Index of the tab that owns *session_id* (``-1`` when absent)."""
        if not session_id:
            return -1
        for index in range(tabs.count()):
            if tabs.tabData(index) == session_id:
                return index
        return -1

    @staticmethod
    def _drop_stale_workspace_tabs(tabs, desired_ids) -> bool:
        """Remove tabs whose session is gone.

        A closed session's tab must disappear instead of being reused for
        whatever session lands on the same index next.
        """
        wanted = {session_id for session_id in desired_ids if session_id}
        removed = False
        for index in range(tabs.count() - 1, -1, -1):
            if tabs.tabData(index) not in wanted:
                tabs.removeTab(index)
                removed = True
        return removed

    def _localized_session_title(self, session, language: str) -> str:
        from domain.workspace import WorkspaceState

        title = getattr(session, "title", "") or ""
        session_type = getattr(session, "session_type", "")
        if not WorkspaceState.is_auto_title(title, session_type):
            return title
        return self._localized_session_type_label(session_type, language)

    def _localized_session_type_label(self, session_type: str, language: str) -> str:
        tab_registry = getattr(self, "_tab_registry", None)
        if tab_registry is not None:
            tab = tab_registry.get_tab(session_type)
            if tab is not None:
                localized = tab.localized_display_name(language)
                if localized and localized != session_type:
                    return localized
        key = f"workspace.session_types.{session_type}"
        translated = tr(key, language)
        return session_type if translated == key else translated

    def sync_session_mode(self, session_type: str, session_title: str | None = None):
        debug = workspace_transition_debug_enabled()
        t0 = time.perf_counter() if debug else 0.0
        if self._tab_registry:
            self._tab_registry.activate(session_type)
        t1 = time.perf_counter() if debug else 0.0
        activate_ms = (t1 - t0) * 1000.0 if debug else 0.0
        set_ms = appearance_ms = toast_ms = 0.0
        tab_page = (
            self._tab_registry.get_page(session_type) if self._tab_registry else None
        )
        if tab_page is not None:
            self.workspace_stack.setCurrentWidget(tab_page)
            t_set = time.perf_counter() if debug else 0.0
            if debug:
                set_ms = (t_set - t1) * 1000.0
            if self._tab_registry:
                # Theme may have flipped while this page was hidden.
                main_window = self.workspace_stack.window()
                self._tab_registry.flush_stale_appearance(main_window)
                t_app = time.perf_counter() if debug else 0.0
                if debug:
                    appearance_ms = (t_app - t_set) * 1000.0
                # Toasts are one shared host-owned manager; repoint it at
                # the newly active tab's own canvas instead of leaving it
                # anchored to whichever tab last claimed it.
                toast_manager = getattr(main_window, "toast_manager", None)
                if toast_manager is not None:
                    anchor = self._tab_registry.create_service("toast_anchor_widget")
                    if anchor is not None:
                        # Content-below-strip: the anchor comes only from the
                        # active tab's own canvas via create_service — never
                        # window-parented. Refuse anything outside the
                        # below-strip content subtree so toasts can't cover
                        # the tab strip.
                        content = getattr(
                            self, "workspace_content_widget", None
                        )
                        if _widget_in_content_subtree(anchor, content):
                            toast_manager.set_anchor(anchor)
                        else:
                            logger.warning(
                                "sync_session_mode(%r): toast anchor outside "
                                "workspace content — keeping previous anchor "
                                "(anchor=%r)",
                                session_type,
                                type(anchor).__name__,
                            )
                if debug:
                    toast_ms = (time.perf_counter() - t_app) * 1000.0
        t_host = time.perf_counter() if debug else 0.0
        handled = (
            self._tab_registry.apply_host_session_mode(
                session_type,
                self,
                session_title=session_title,
            )
            if self._tab_registry
            else False
        )
        if debug:
            t_end = time.perf_counter()
            workspace_transition_debug(
                "ui.sync_session_mode timing session_type=%r activate_ms=%.2f "
                "set_ms=%.2f appearance_ms=%.2f toast_ms=%.2f host_mode_ms=%.2f "
                "total_ms=%.2f",
                session_type,
                activate_ms,
                set_ms,
                appearance_ms,
                toast_ms,
                (t_end - t_host) * 1000.0,
                (t_end - t0) * 1000.0,
            )
        if not handled:
            # Not a fault: a tab may legitimately have no host chrome to apply
            # (``TabContract.apply_host_session_mode`` defaults to False). Keep
            # it at debug so a normal session does not log a WARNING on every
            # open/switch.
            logger.debug(
                "sync_session_mode(%r): no tab claimed apply_host_session_mode",
                session_type,
            )
