"""``UI_NAV_DEBUG`` diagnostics survive a hard reset via flush + fsync."""

from __future__ import annotations

import logging
import os

import pytest

from core import nav_debug
from core.log_names import APP_LOGGER_NAME


@pytest.fixture
def isolated_nav_logging(monkeypatch):
    nav_logger = logging.getLogger(f"{APP_LOGGER_NAME}.nav")
    app_logger = logging.getLogger(APP_LOGGER_NAME)
    saved = (
        app_logger.handlers[:],
        app_logger.level,
        app_logger.propagate,
        nav_logger.handlers[:],
        nav_logger.level,
        nav_logger.propagate,
    )
    app_logger.handlers = []
    nav_logger.handlers = []
    app_logger.setLevel(logging.WARNING)
    nav_logger.setLevel(logging.WARNING)
    app_logger.propagate = False
    nav_logger.propagate = True
    handlers: list[logging.Handler] = []
    try:
        yield app_logger, handlers
    finally:
        for handler in handlers:
            try:
                handler.close()
            except Exception:
                pass
        (
            app_logger.handlers,
            app_logger.level,
            app_logger.propagate,
            nav_logger.handlers,
            nav_logger.level,
            nav_logger.propagate,
        ) = saved


def _sample_trace() -> dict:
    from sli_ui_toolkit.ui.managers.navigation_trace import new_trace

    return new_trace(
        "key",
        1,
        key={"name": "Key_Down", "code": 0, "modifiers": "NoModifier", "auto_repeat": False},
        focus_before=None,
        focus_after=None,
        layer=None,
        steps=[],
        result="consumed",
        miss_reason=None,
        selection=None,
    )


def test_nav_debug_flushes_and_fsyncs_file_handler(
    isolated_nav_logging, monkeypatch, tmp_path
):
    app_logger, handlers = isolated_nav_logging
    handler = logging.FileHandler(tmp_path / "nav.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(message)s"))
    app_logger.addHandler(handler)
    handlers.append(handler)
    monkeypatch.setenv("UI_NAV_DEBUG", "1")
    synced: list[int] = []
    real_fsync = os.fsync
    monkeypatch.setattr(
        nav_debug.os, "fsync", lambda fd: (synced.append(fd), real_fsync(fd))
    )

    nav_debug.nav_debug("[nav-test] one")
    assert handler.stream.fileno() in synced
    handler.stream.flush()
    text = (tmp_path / "nav.log").read_text(encoding="utf-8")
    assert "[nav-test] one" in text

    synced.clear()
    nav_debug._log_navigation_trace(_sample_trace())
    assert handler.stream.fileno() in synced
    handler.stream.flush()
    text = (tmp_path / "nav.log").read_text(encoding="utf-8")
    assert "[nav-trace] key" in text


def test_nav_debug_without_flag_does_not_fsync(
    isolated_nav_logging, monkeypatch, tmp_path
):
    app_logger, handlers = isolated_nav_logging
    handler = logging.FileHandler(tmp_path / "nav.log", encoding="utf-8")
    app_logger.addHandler(handler)
    handlers.append(handler)
    monkeypatch.delenv("UI_NAV_DEBUG", raising=False)
    calls: list[int] = []
    monkeypatch.setattr(nav_debug.os, "fsync", lambda fd: calls.append(fd))

    nav_debug.nav_debug("[nav-test] silent")
    nav_debug._log_navigation_trace(_sample_trace())

    assert calls == []


class _NonFileStream:
    def flush(self):
        pass

    def fileno(self):
        raise OSError("not a real file")


class _FakeStream:
    def __init__(self) -> None:
        self.flushed = 0

    def flush(self):
        self.flushed += 1

    def fileno(self):
        return 99


class _StreamHandler(logging.Handler):
    def __init__(self, stream):
        super().__init__()
        self.stream = stream

    def emit(self, record):
        pass


def test_nav_debug_fsync_swallows_non_file_streams_and_fsync_errors(
    isolated_nav_logging, monkeypatch
):
    app_logger, handlers = isolated_nav_logging
    app_logger.addHandler(_StreamHandler(_NonFileStream()))
    fake = _FakeStream()
    app_logger.addHandler(_StreamHandler(fake))
    app_logger.addHandler(_StreamHandler(None))
    handlers.extend(app_logger.handlers)
    monkeypatch.setenv("UI_NAV_DEBUG", "1")

    def _boom(fd):
        raise OSError("disk gone")

    monkeypatch.setattr(nav_debug.os, "fsync", _boom)
    nav_debug.nav_debug("[nav-test] errors swallowed")
    assert fake.flushed == 1

    monkeypatch.setattr(nav_debug.os, "fsync", lambda fd: None)
    nav_debug.nav_debug("[nav-test] still alive")
    assert fake.flushed == 2
