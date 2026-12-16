"""Shared delivery and tab interaction for tab-content image paths.

Audit-Meta: pattern=thin-owner reason="single host path-drop router: shared strip hover/dwell, delivery and active-canvas helpers for every path gesture"

One router for every path-drop gesture: gallery cards and Multi Compare slots
(QDrag on the strip), double-list row drags (``DragAndDropService``), and
context-menu Move / Image Carry (``ImageCarryService``). Each gesture supplies
``(paths, global_pos, source_session_id)``; target resolution and delivery
live here only:

* tab strip hover + hold-to-open dwell switch on ``WorkspaceTabStrip``
  (``update_drag_tab_hover`` / ``clear_drag_tab_hover``), shared by every
  in-window path drag;
* tab strip delivery: ``tab_bar.mapFromGlobal → tabAt → tabData → session →
  accepts_drop → session switch → deferred pending insert``;
* active canvas fallback: the active tab accepts the paths and the topmost
  widget under the cursor belongs to that tab's page.

A drop that lands back on the drag-source tab (target == active when the
active session is the source, or a source-less QDrag whose source tab stays
active for the whole gesture) is IGNORED, never re-routed: the strip has no
per-card target and the origin tab owns its own intra-tab drop path. A target
tab that declines (``accepts_drop`` False) or an unknown session is ignored +
logged.

The strip (``ui/widgets/workspace_tab_strip.py``) stays a thin owner: it
only claims the path-drag mime on enter/move and delegates drop events here
via ``set_qdrag_drop_handler``. Nothing here is gallery-specific: the wire is
``shared.drag_mime.WORKSPACE_TAB_PATHS_MIME`` + URLs, and every producer
(gallery card, Multi Compare slot) speaks both.

Platform-isolation note: this file is host code, so it never names a
concrete tab and never imports past ``tabs.registry`` (contracts:
``test_platform_isolation``, ``test_ui_tab_sandbox``). The mime constant is
imported from ``shared/drag_mime.py`` — the one definition both sides use,
so there is no mirror to keep in sync. Session types are only ever
read off live session objects, never written here.

    Wiring: ``MainWindowComposer.compose`` installs one bound handler via
    ``install_tab_strip_drop`` (single call site — it already holds
    ``main_window`` + ``store``).

    Position sourcing (Wayland correctness): ``QCursor.pos()`` is FROZEN for
    the whole ``QDrag.exec`` on this stack (proven by move-trace), so the
    drop position always comes from the drop event itself —
    ``receiver.mapToGlobal(event.position())`` is pure geometry math and
    stays correct mid-drag. Never ``QCursor`` here.
    """

from __future__ import annotations

import logging
from pathlib import Path

from core.log_names import APP_LOGGER_NAME
from shared.drag_mime import WORKSPACE_TAB_PATHS_MIME

logger = logging.getLogger(APP_LOGGER_NAME)

#: Path-drag mime claimed on the strip (single definition in
#: ``shared/drag_mime.py``; host code may not import the tab-side aliases).
#: Producers: gallery cards and multi-compare canvas slots — the strip cannot
#: tell them apart, and does not need to: the payload is paths.
TAB_PATHS_MIME = WORKSPACE_TAB_PATHS_MIME


def has_card_mime(mime) -> bool:
    """True when *mime* carries paths dragged out of tab content."""
    try:
        return bool(mime is not None and mime.hasFormat(TAB_PATHS_MIME))
    except Exception:
        return False


def parse_card_paths(mime) -> list[Path]:
    """Parse dragged card paths from the card mime (data + urls tolerant).

    Same wire rule the card drag source writes: newline-separated ``file://``
    URLs in ``data(mime)`` plus ``setUrls()``. Order-preserving, deduped.
    Never raises — corrupt payloads yield whatever parsed.
    """
    seen: set[str] = set()
    out: list[Path] = []

    def _take(candidate) -> None:
        try:
            s = str(candidate)
        except Exception:
            return
        if not s or s in seen:
            return
        seen.add(s)
        try:
            out.append(Path(s))
        except Exception:
            pass

    try:
        raw = bytes(mime.data(TAB_PATHS_MIME))
    except Exception:
        raw = b""
    if raw:
        try:
            from PySide6.QtCore import QUrl as _QUrl

            for line in raw.decode("utf-8", "replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    local = _QUrl(line).toLocalFile()
                except Exception:
                    local = ""
                _take(local or line)
        except Exception:
            pass
    try:
        for url in mime.urls():
            try:
                if url.isLocalFile():
                    _take(url.toLocalFile())
            except Exception:
                continue
    except Exception:
        pass
    return out


def schedule_pending_insert(session_type: str, paths: list[Path]) -> bool:
    """Deliver *paths* through the target tab's own ``handle_drop`` contract.

    No tab-specific insert service: ``route_drop`` checks ``accepts_drop`` and
    calls the tab's ``handle_drop`` with the position-less in-window hint
    ``{"pending_insert": True}``. Each tab owns its UX — Image Compare asks the
    placement side, Multi Compare auto-loads, Image Gallery opens the files.
    """
    from tabs.registry import TabRegistry

    registry = TabRegistry()
    try:
        return bool(
            registry.route_drop(
                session_type,
                list(paths),
                hint={"pending_insert": True},
            )
        )
    except Exception:
        logger.exception(
            "TabStripDrop: drop delivery failed for %s", session_type
        )
        return False


def _workspace_tabs(main_window):
    ui = getattr(main_window, "ui", None) if main_window is not None else None
    return getattr(ui, "workspace_tabs", None) if ui is not None else None


def update_drag_tab_hover(main_window, global_pos) -> int:
    """Highlight the tab under a path-drag cursor and arm its dwell switch.

    One strip interaction for QDrag strip events, list-row drags and Image
    Carry/Move: every in-window path drag mirrors the same hover highlight
    and hold-to-open dwell timer on ``WorkspaceTabStrip``. Returns the
    hovered tab index or -1 when no strip/hover API is available.
    """
    strip = _workspace_tabs(main_window)
    setter = getattr(strip, "set_drag_hover_from_global", None)
    if not callable(setter):
        return -1
    try:
        return int(setter(global_pos))
    except Exception:
        return -1


def clear_drag_tab_hover(main_window) -> None:
    """Drop the path-drag tab highlight and cancel its armed dwell timer."""
    strip = _workspace_tabs(main_window)
    clearer = getattr(strip, "clear_drag_hover", None)
    if not callable(clearer):
        return
    try:
        clearer()
    except Exception:
        pass


def deliver_drop_to_workspace(
    main_window,
    store,
    global_pos,
    paths,
    *,
    source_session_id: str | None = None,
) -> bool:
    """Route *paths* to the workspace tab strip first, then active canvas.

    The single destination chain for every path-drop gesture (QDrag strip
    drop, list-row drag and Image Carry/Move): tab strip delivery with
    drop-back rejection, falling back to the active tab's content surface.
    """
    try:
        point = global_pos.toPoint() if hasattr(global_pos, "toPoint") else global_pos
    except Exception:
        point = global_pos
    tabs = _workspace_tabs(main_window)
    if tabs is not None:
        try:
            if deliver_gallery_drop(
                main_window,
                store,
                tabs,
                point,
                paths,
                source_session_id=source_session_id,
            ):
                return True
        except Exception:
            logger.exception("TabStripDrop: tab-strip delivery failed")
    return deliver_drop_to_active_canvas(store, point, paths)


def deliver_gallery_drop(
    main_window,
    store,
    tabs,
    global_pos,
    paths,
    *,
    source_session_id: str | None = None,
) -> bool:
    """Deliver dragged *paths* at *global_pos* onto the tab strip.

    Returns True when a pending insert was scheduled on the target tab.
    Fail-closed everywhere else (no paths, unknown session, declining tab,
    drop-back onto the drag-source tab) with one log line on each silent
    branch — drops never vanish without a trace.

    ``source_session_id`` names the drag-source session when the caller
    knows it (row-drag, image carry). QDrag stays source-less: its source tab
    is active for the whole gesture, so target == active is drop-back. A
    caller that tracks its source still delivers when a dwell-switch made
    target == active while active is not the source.
    """
    try:
        if tabs is None or store is None:
            return False
        tab_bar = getattr(tabs, "tab_bar", None)
        if tab_bar is None:
            return False
        try:
            targets = [p if isinstance(p, Path) else Path(p) for p in (paths or [])]
        except Exception:
            return False
        if not targets:
            logger.debug("TabStripDrop: no paths — ignore")
            return False
        try:
            local = tab_bar.mapFromGlobal(global_pos)
        except Exception:
            return False
        try:
            inside = bool(tab_bar.rect().contains(local))
        except Exception:
            inside = False
        if not inside:
            return False
        try:
            index = int(tab_bar.tabAt(local))
        except Exception:
            return False
        if index < 0:
            return False
        try:
            session_id = tabs.tabData(index)
        except Exception:
            session_id = None
        if not session_id:
            return False

        try:
            session = store.get_workspace_session(session_id)
        except Exception:
            session = None
        if session is None:
            logger.debug("TabStripDrop: unknown session %r — ignore", session_id)
            return False
        session_type = getattr(session, "session_type", "") or ""

        from tabs.registry import TabRegistry

        registry = TabRegistry()
        tab = registry.get_tab(session_type)
        try:
            accepted = bool(tab is not None and tab.accepts_drop(list(targets)))
        except Exception:
            accepted = False
        if not accepted:
            logger.debug(
                "TabStripDrop: tab %r declined %d paths — ignore",
                session_type, len(targets),
            )
            return False

        try:
            active_id = getattr(getattr(store, "workspace", None), "active_session_id", None)
        except Exception:
            active_id = None
        if session_id == active_id:
            if source_session_id is None or active_id == source_session_id:
                # Drop-back: the QDrag source tab stays active for the whole
                # gesture, so target == active is the tab the cards came from.
                # Intra-tab moves belong to that tab's own drop path — the strip
                # has no per-card target to offer, so ignore + log.
                logger.debug(
                    "TabStripDrop: drop back on the drag-source tab — ignore",
                )
                return False
            # Row-drag that dwell-switched: active is the hovered target, not
            # the source tab — deliver to it without switching again.
            switched = True
        else:
            switched = _switch_session(main_window, store, tabs, session_id, index)
        if not switched:
            try:
                gone = store.get_workspace_session(session_id) is None
            except Exception:
                gone = False
            if gone:
                return False

        # Defer until tab page / controller are active after the switch.
        from PySide6.QtCore import QTimer

        pending = list(targets)
        QTimer.singleShot(
            0,
            lambda st=session_type, ps=pending: schedule_pending_insert(st, ps),
        )
        logger.debug(
            "TabStripDrop: delivered %d paths to %r (session %s)",
            len(pending), session_type, session_id,
        )
        return True
    except Exception:
        logger.exception("TabStripDrop: delivery failed")
        return False


def _switch_session(main_window, store, tabs, session_id: str, tab_index: int) -> bool:
    """Switch the active workspace session via controller, strip or store."""
    window = main_window
    presenter = getattr(window, "presenter", None) if window is not None else None
    controller = (
        getattr(presenter, "main_controller", None) if presenter is not None else None
    )
    workspace = getattr(controller, "workspace", None) if controller else None
    if workspace is not None and hasattr(workspace, "switch_workspace_session"):
        try:
            workspace.switch_workspace_session(session_id)
            return True
        except Exception:
            logger.exception("TabStripDrop: switch_workspace_session failed")
    # Fallback: drive the tab strip (emits currentChanged → same path).
    if tabs is not None and tab_index >= 0:
        try:
            tabs.setCurrentIndex(tab_index)
            return True
        except Exception:
            logger.exception("TabStripDrop: strip fallback switch failed")
    try:
        return bool(store.switch_workspace_session(session_id))
    except Exception:
        logger.exception("TabStripDrop: store switch failed")
        return False


def widget_belongs_to_active_canvas(tab, widget) -> bool:
    """True when *widget* belongs to *tab*'s page (not an overlay/flyout)."""
    if tab is None or widget is None:
        return False
    try:
        if hasattr(tab, "owns_widget") and tab.owns_widget(widget):
            return True
    except Exception:
        pass
    page = None
    try:
        from tabs.registry import TabRegistry

        page = TabRegistry().get_page(getattr(tab, "session_type", ""))
    except Exception:
        page = None
    if page is None:
        return False
    w = widget
    while w is not None:
        if w is page:
            return True
        w = w.parentWidget() if hasattr(w, "parentWidget") else None
    return False


def deliver_drop_to_active_canvas(store, global_pos, paths) -> bool:
    """Deliver *paths* onto the active tab's content surface under *global_pos*.

    Shared by image carry, the row-drag ghost and QDrag fallback: the active
    tab must accept the paths and the topmost widget under the cursor must
    belong to that tab's page (not a flyout/overlay or another tab's chrome).
    Returns True when the tab's pending-insert UX started.
    """
    try:
        if store is None:
            return False
        targets = [p if isinstance(p, Path) else Path(p) for p in (paths or [])]
        if not targets:
            return False
        try:
            session = store.get_active_workspace_session()
        except Exception:
            session = None
        if session is None:
            return False
        session_type = getattr(session, "session_type", "") or ""

        from tabs.registry import TabRegistry

        registry = TabRegistry()
        tab = registry.get_tab(session_type)
        try:
            accepted = bool(tab is not None and tab.accepts_drop(list(targets)))
        except Exception:
            accepted = False
        if not accepted:
            return False

        from PySide6.QtWidgets import QApplication

        try:
            widget_at = QApplication.widgetAt(global_pos)
        except Exception:
            widget_at = None
        if not widget_belongs_to_active_canvas(tab, widget_at):
            return False

        return bool(schedule_pending_insert(session_type, list(targets)))
    except Exception:
        logger.exception("TabStripDrop: active-canvas delivery failed")
        return False


def install_tab_dwell_switch(main_window, store) -> bool:
    """Bind the strip's hold-to-open hook (browser parity).

    Holding a drag (QDrag or row-drag) over a tab for the strip's dwell
    interval activates that tab, so the drop lands on the tab's own content
    surface (grid/canvas drop squares, same as files from the OS) instead of
    the strip router. Skips the already-active tab (drop-back). Idempotent.
    """
    try:
        ui = getattr(main_window, "ui", None)
        strip = getattr(ui, "workspace_tabs", None) if ui is not None else None
        if strip is None:
            return False
        setter = getattr(strip, "set_tab_dwell_switch_handler", None)
        if not callable(setter):
            return False

        def _on_dwell_switch(index: int) -> None:
            try:
                index = int(index)
            except Exception:
                return
            if index < 0:
                return
            try:
                session_id = strip.tabData(index)
            except Exception:
                return
            if not session_id:
                return
            try:
                active_id = getattr(getattr(store, "workspace", None), "active_session_id", None)
            except Exception:
                active_id = None
            if session_id == active_id:
                return
            _switch_session(main_window, store, strip, session_id, index)
            logger.debug("TabStripDrop: dwell-switched to session %s", session_id)

        try:
            setter(_on_dwell_switch)
        except Exception:
            return False
        return True
    except Exception:
        return False


def install_tab_strip_drop(main_window, store) -> bool:
    """Bind the strip's drop hook to :func:`deliver_gallery_drop` (idempotent).

    Returns True when a strip with ``set_qdrag_drop_handler`` was found and
    bound. The handler takes ``(event, receiving_widget)`` — the drop
    position is derived from the event (``mapToGlobal(event.position())``),
    never from ``QCursor`` (frozen mid-drag) — and settles the event, so the
    strip widget never imports store/registry code.
    """
    try:
        ui = getattr(main_window, "ui", None)
        strip = getattr(ui, "workspace_tabs", None) if ui is not None else None
        if strip is None:
            return False
        setter = getattr(strip, "set_qdrag_drop_handler", None)
        if not callable(setter):
            return False

        def _event_global_pos(event, receiving_widget):
            try:
                local = event.position()
                try:
                    local = local.toPoint()
                except Exception:
                    pass
                return receiving_widget.mapToGlobal(local)
            except Exception:
                return None

        def _on_strip_drop(event, receiving_widget=None) -> None:
            try:
                global_pos = _event_global_pos(
                    event, receiving_widget if receiving_widget is not None else strip
                )
            except Exception:
                global_pos = None
            if global_pos is None:
                try:
                    event.ignore()
                except Exception:
                    pass
                return
            try:
                dropped = parse_card_paths(event.mimeData())
            except Exception:
                dropped = []
            try:
                delivered = deliver_gallery_drop(
                    main_window, store, strip, global_pos, dropped
                )
            except Exception:
                delivered = False
                logger.exception("TabStripDrop: handler failed")
            try:
                if delivered:
                    event.accept()
                else:
                    event.ignore()
            except Exception:
                pass

        try:
            setter(_on_strip_drop)
        except Exception:
            return False
        return True
    except Exception:
        return False
