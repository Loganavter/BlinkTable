"""``UI_NAV_DEBUG``-gated tracing for host-shell keyboard navigation.

One flag for the whole nav stream, never a fork. The explicit flag emits at
``WARNING`` (hybrid convention, like ``ui/host_debug.py``) so a requested
trace is visible without ``--debug``; unset means completely silent even when
the global level is DEBUG. No import-time logger level mutation.

Prefixes (embedded by callers):
    [nav-titlebar] / [nav-tabstrip] / [nav-picker] — app-shell section
        registration (``core/app_shell_navigation.py``).
    [nav-card] / [nav-tab] — per-key section routing
        (``core/navigation_sections.py``).
    [nav-trace] — canonical toolkit decision traces (key/click/focus) echoed
        by the listener installed with :func:`install_navigation_trace_logging`.

Usage:
    from core.nav_debug import nav_debug
    nav_debug("[nav-card] navigate key=%s widget=%s", key, label)
"""

from __future__ import annotations

import logging
import os

from shared.debug_flags import env_flag as _env_flag
from core.log_names import APP_LOGGER_NAME

logger = logging.getLogger(f"{APP_LOGGER_NAME}.nav")

_FLAG = "UI_NAV_DEBUG"


def _fsync_nav_log_streams() -> None:
    """Flush and fsync every real file stream on the app logger chain."""
    if not _env_flag(_FLAG):
        return
    try:
        nodes = []
        seen_nodes = set()

        def _add_chain(node):
            while node is not None and id(node) not in seen_nodes:
                seen_nodes.add(id(node))
                nodes.append(node)
                node = node.parent

        _add_chain(logger)
        _add_chain(logging.getLogger(APP_LOGGER_NAME))
    except Exception:
        return
    seen_fds: set[int] = set()
    for node in nodes:
        try:
            handlers = list(node.handlers)
        except Exception:
            continue
        for handler in handlers:
            try:
                stream = getattr(handler, "stream", None)
                if stream is None:
                    continue
                fileno = getattr(stream, "fileno", None)
                if not callable(fileno):
                    continue
                fd = fileno()
                if not isinstance(fd, int) or fd in seen_fds:
                    continue
                seen_fds.add(fd)
                flush = getattr(stream, "flush", None)
                if callable(flush):
                    flush()
                else:
                    handler_flush = getattr(handler, "flush", None)
                    if callable(handler_flush):
                        handler_flush()
                os.fsync(fd)
            except (OSError, ValueError, AttributeError, TypeError):
                continue


def nav_debug_enabled() -> bool:
    return _env_flag(_FLAG)


def nav_debug(msg: str, *args, **kwargs) -> None:
    """Emit ``msg`` (already carrying its bracketed prefix) when the flag is set."""
    if _env_flag(_FLAG):
        logger.warning(msg, *args, **kwargs)
        _fsync_nav_log_streams()


def _log_navigation_trace(trace: dict) -> None:
    """Toolkit trace listener: echo one compact ``[nav-trace]`` line when enabled."""
    if not nav_debug_enabled() or not isinstance(trace, dict):
        return
    try:
        from sli_ui_toolkit.ui.managers.navigation_trace import format_trace

        line = format_trace(trace)
    except Exception:
        return
    if not isinstance(line, str) or not line:
        return
    line = line.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    logger.warning("%s", line)
    _fsync_nav_log_streams()


def install_navigation_trace_logging() -> bool:
    """Register the host nav-trace listener on the toolkit manager (idempotent).

    The listener itself re-checks ``UI_NAV_DEBUG`` at call time, so installing
    at startup never emits anything unless the flag is set for the run. Safe
    when the toolkit API is unavailable; the toolkit deduplicates the same
    callback, so calling this repeatedly registers exactly one listener.
    """
    try:
        from sli_ui_toolkit.managers import NavigationManager

        manager = NavigationManager.get_instance()
        manager.add_navigation_trace_listener(_log_navigation_trace)
    except Exception:
        return False
    return True
