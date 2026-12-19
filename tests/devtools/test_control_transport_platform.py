"""The control channel's platform branches, driven from a POSIX test host.

The channel is one logical endpoint with two spellings: a unix socket path on
POSIX and a named pipe on Windows, where ``socket.AF_UNIX`` does not exist at
all (measured on the 2026-12-11 Windows run: ``AttributeError: module 'socket'
has no attribute 'AF_UNIX'`` in Python 3.13). Before this file, the app's
server bound a socket path, ``peer_uid_ok`` refused every peer because
``SO_PEERCRED`` is absent, ``_is_private_dir``/``runtime_dir`` called
``os.getuid`` (absent on Windows) and the pointer could not be written — so the
platform had no control surface to attach to.

Platform is a module seam (``_IS_WINDOWS``), not ``os.name``: these tests inject
the Windows arm and leave the real OS untouched. Falsification — each test fails
against the pre-change tree:

* the endpoint rule returns a path on both platforms (no pipe spelling);
* ``peer_uid_ok`` answers ``False`` for every descriptor on the Windows arm
  (``SO_PEERCRED`` absent) and ``_is_private_dir`` raises ``AttributeError``
  when ``os.getuid`` is missing;
* ``write_pointer`` raises on ``os.getuid()`` and cannot carry a ``null`` uid;
* the client can only build a unix-socket connection, so a pointer naming a
  pipe yields a traceback (``AttributeError: AF_UNIX``) instead of
  ``LiveUnavailable``.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import types
from pathlib import Path

import pytest

from core.control import discovery

REPO_ROOT = Path(__file__).resolve().parents[2]
MCP_DIR = REPO_ROOT / "mcp-server"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

from app import live  # noqa: E402

#: What ``\\.\pipe\<name>`` is built from on Windows.
_PIPE_PREFIX = "\\\\.\\pipe\\"


def _no_getuid(*_args, **_kwargs):
    raise AssertionError("os.getuid must never be called on the Windows arm")


@pytest.fixture
def posix(monkeypatch):
    """Pin both sides to the POSIX arm (the ambient platform, made explicit)."""
    monkeypatch.setattr(discovery, "_IS_WINDOWS", False)
    monkeypatch.setattr(live, "_IS_WINDOWS", False)


@pytest.fixture
def windows(monkeypatch):
    """Inject the Windows arm into both sides — no ``os.name`` is touched."""
    monkeypatch.setattr(discovery, "_IS_WINDOWS", True)
    monkeypatch.setattr(live, "_IS_WINDOWS", True)


@pytest.fixture
def qapp():
    """A live ``QApplication`` — ``ControlServer`` needs one for its handlers."""
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


# --------------------------------------------------------------------------
# the endpoint rule: one logical endpoint, one spelling per platform
# --------------------------------------------------------------------------


def test_the_endpoint_rule_spells_the_channel_per_platform(tmp_path):
    """Same instance dir → socket path on POSIX, pipe name on Windows."""
    directory = tmp_path / "run"

    assert discovery.control_endpoint(directory, windows=False) == str(
        directory / "control.sock"
    )
    pipe = discovery.control_endpoint(directory, windows=True)

    assert pipe != str(directory / "control.sock")
    # A backslash terminates a Windows pipe name, so a path can never be one.
    assert "\\" not in pipe and "/" not in pipe
    assert pipe.startswith(f"{discovery.APP_NAME}-control-")
    # Two instances (the current build vs a still-running pre-rename one) get
    # different endpoints — the directory digest is the instance identity.
    assert pipe != discovery.control_endpoint(tmp_path / "legacy-run", windows=True)


def test_the_platform_rule_is_the_same_on_both_sides(tmp_path):
    """The app and the stdlib-only client derive ONE endpoint (pinned).

    Falsification: a second spelling that drifts makes the client look for a
    pipe the app never created — the same failure mode the duplicated
    directory rule already produced once (2026-10-21).
    """
    directory = tmp_path / "run"

    for windows in (False, True):
        assert live.control_endpoint(
            directory, windows=windows
        ) == discovery.control_endpoint(directory, windows=windows)

    assert live.control_endpoint(directory, windows=False) == str(
        discovery.socket_path(directory)
    )


def test_the_pipe_device_path_is_the_one_the_client_opens():
    r"""``\\.\pipe\<name>`` is built from the name, idempotently."""
    assert (
        discovery.pipe_device_path("BlinkTable-control-abc")
        == _PIPE_PREFIX + "BlinkTable-control-abc"
    )
    assert live.pipe_device_path("BlinkTable-control-abc") == discovery.pipe_device_path(
        "BlinkTable-control-abc"
    )
    device = _PIPE_PREFIX + "BlinkTable-control-abc"
    assert discovery.pipe_device_path(device) == device, "a pointer may already spell it"


def test_the_client_transport_follows_the_platform(monkeypatch):
    monkeypatch.setattr(live, "_IS_WINDOWS", False)
    assert live.default_transport() == live.UNIX_SOCKET
    assert live.UNIX_SOCKET != live.NAMED_PIPE

    monkeypatch.setattr(live, "_IS_WINDOWS", True)
    assert live.default_transport() == live.NAMED_PIPE


# --------------------------------------------------------------------------
# peer identity: the pipe DACL stands in for SO_PEERCRED — fail-closed elsewhere
# --------------------------------------------------------------------------


def test_the_windows_peer_check_trusts_the_pipe_dacl(windows, monkeypatch):
    """No uid exists on Windows: the OS already filtered the connection."""
    monkeypatch.setattr(os, "getuid", _no_getuid, raising=False)

    assert discovery.peer_uid_ok(123) is True
    assert discovery.peer_uid_ok(-1) is False, "INVALID_HANDLE_VALUE is not a peer"
    assert discovery.peer_uid_ok(0) is False, "a null handle is not a peer"
    assert discovery.peer_uid_ok("not-a-handle") is False


@pytest.mark.skipif(
    not hasattr(socket, "SO_PEERCRED"), reason="SO_PEERCRED is Linux-only"
)
def test_the_posix_peer_check_still_refuses_a_foreign_uid(posix, monkeypatch):
    mine = os.getuid()
    left, right = socket.socketpair()
    try:
        assert discovery.peer_uid_ok(left.fileno()) is True, "self is admitted"
        monkeypatch.setattr(discovery.os, "getuid", lambda: mine + 1)
        assert discovery.peer_uid_ok(left.fileno()) is False, "a foreign uid is refused"
    finally:
        left.close()
        right.close()


# --------------------------------------------------------------------------
# privacy: no POSIX mode bits on Windows — and no fiction about them
# --------------------------------------------------------------------------


def test_the_windows_privacy_check_never_asks_for_a_uid(windows, tmp_path, monkeypatch):
    monkeypatch.setattr(os, "getuid", _no_getuid, raising=False)

    directory = tmp_path / "run"
    directory.mkdir()
    assert discovery._is_private_dir(directory) is True

    plain = tmp_path / "not-a-dir"
    plain.write_text("", encoding="utf-8")
    assert discovery._is_private_dir(plain) is False
    assert discovery._is_private_dir(tmp_path / "missing") is False


def test_the_windows_runtime_dir_publishes_without_posix_modes(
    windows, tmp_path, monkeypatch
):
    """``runtime_dir`` works where ``os.getuid``/``0o700`` mean nothing.

    The boundary on that platform is the pipe's ``UserAccessOption`` DACL, so a
    writable directory is the honest rule — a ``0o700`` check would refuse every
    directory there (``stat`` reports ``0o777`` whatever the ACL says).
    """
    monkeypatch.setattr(os, "getuid", _no_getuid, raising=False)

    override = tmp_path / "ctrl"
    monkeypatch.setenv("IMGSLI_CONTROL_DIR", str(override))
    assert discovery.runtime_dir() == override and override.is_dir()

    monkeypatch.delenv("IMGSLI_CONTROL_DIR")
    # The app-data base is XDG_DATA_HOME on Linux and APPDATA on Windows;
    # point both at the same throwaway dir so the assertion is platform-neutral.
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "data"))
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    assert discovery.runtime_dir() == tmp_path / "data" / "BlinkTable" / "run"

    shared = tmp_path / "xdg"
    shared.mkdir()
    os.chmod(shared, 0o755)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(shared))
    assert discovery.runtime_dir() == shared, "writable is the Windows rule"


# --------------------------------------------------------------------------
# the pointer: uid null where there is no uid, accepted by the reader
# --------------------------------------------------------------------------


def test_the_pointer_records_no_uid_on_windows_and_still_round_trips(
    windows, tmp_path, monkeypatch
):
    monkeypatch.setattr(os, "getuid", _no_getuid, raising=False)
    monkeypatch.setenv("IMGSLI_CONTROL_DIR", str(tmp_path / "ctrl"))

    endpoint = discovery.control_endpoint()
    discovery.write_pointer(pid=os.getpid(), socket=endpoint, version="9.9-test")

    data = discovery.read_pointer()
    assert data is not None
    assert data["uid"] is None, "there is no uid to publish on Windows"
    assert data["socket"] == endpoint
    assert not endpoint.startswith("/"), "the pointer names the pipe, not a path"


def test_the_client_treats_a_uidless_pointer_as_not_stated(posix, tmp_path, monkeypatch):
    """Missing/null uid is not a mismatch; a foreign uid still is (POSIX)."""
    if not hasattr(os, "getuid"):
        # POSIX-arm test running on a Windows host: give os the uid it lacks.
        monkeypatch.setattr(os, "getuid", lambda: 4242, raising=False)
    directory = tmp_path / "run"
    directory.mkdir()
    pointer = directory / live.INSTANCE_POINTER_NAME
    socket_path = directory / live.CONTROL_SOCKET_NAME

    pointer.write_text(
        json.dumps({"pid": os.getpid(), "socket": str(socket_path)}), encoding="utf-8"
    )
    assert live._pointer_socket(directory) == (socket_path, False)

    pointer.write_text(
        json.dumps({"pid": os.getpid(), "socket": str(socket_path), "uid": None}),
        encoding="utf-8",
    )
    assert live._pointer_socket(directory) == (socket_path, False)

    pointer.write_text(
        json.dumps(
            {"pid": os.getpid(), "socket": str(socket_path), "uid": os.getuid() + 1}
        ),
        encoding="utf-8",
    )
    assert live._pointer_socket(directory) == (None, True)


# --------------------------------------------------------------------------
# the client: a pipe on Windows, a socket on POSIX, LiveUnavailable on absence
# --------------------------------------------------------------------------


class _FakePipe:
    """The one handle call a client request makes (write, then one read)."""

    def __init__(self, reply: bytes) -> None:
        self.reply = reply
        self.written = b""
        self.closed = False

    def write(self, data) -> int:
        self.written += bytes(data)
        return len(data)

    def read(self, size: int) -> bytes:
        reply, self.reply = self.reply, b""
        return reply

    def fileno(self) -> int:
        return 0

    def close(self) -> None:
        self.closed = True


def test_the_client_finds_a_windows_pointer_and_speaks_over_its_pipe(
    windows, tmp_path, monkeypatch
):
    r"""Pointer → derived pipe name → ``\\.\pipe\<name>`` → the frozen protocol."""
    monkeypatch.setattr(os, "getuid", _no_getuid, raising=False)
    directory = tmp_path / "run"
    directory.mkdir()
    endpoint = discovery.control_endpoint(directory, windows=True)
    (directory / live.INSTANCE_POINTER_NAME).write_text(
        json.dumps({"pid": os.getpid(), "socket": endpoint, "uid": None}),
        encoding="utf-8",
    )

    opened: list[str] = []
    handles: list[_FakePipe] = []

    def _fake_open(device: str):
        opened.append(device)
        handle = _FakePipe(b'{"id": 1, "ok": true, "result": {"pong": true}}\n')
        handles.append(handle)
        return handle

    monkeypatch.setattr(live, "_open_pipe", _fake_open)

    found = live.discover_socket({"IMGSLI_CONTROL_DIR": str(directory)})
    assert found == directory / live.CONTROL_SOCKET_NAME, (
        "the returned path is the control-dir spelling; Path.parent is the dir"
    )

    assert live.LiveClient(found).call("ping") == {"pong": True}
    device = _PIPE_PREFIX + endpoint
    assert opened and set(opened) == {device}, "only the derived pipe is opened"
    last = handles[-1]
    assert last.written.endswith(b"\n") and b'"method": "ping"' in last.written
    assert last.closed is True


def test_a_missing_pipe_is_live_unavailable_not_a_traceback(windows, tmp_path):
    """No Windows host here: the open genuinely fails — and must stay honest."""
    client = live.LiveClient(tmp_path / "run" / live.CONTROL_SOCKET_NAME)

    with pytest.raises(live.LiveUnavailable) as exc:
        client.call("ping")

    device = discovery.pipe_device_path(
        discovery.control_endpoint(tmp_path / "run", windows=True)
    )
    assert "no control pipe" in exc.value.message
    assert device in exc.value.message
    assert exc.value.sent is False, "nothing left this process"


def test_a_missing_socket_is_live_unavailable_on_posix(posix, tmp_path):
    client = live.LiveClient(tmp_path / "absent.sock")

    with pytest.raises(live.LiveUnavailable) as exc:
        client.call("ping")

    assert "no control socket" in exc.value.message
    assert exc.value.sent is False


# --------------------------------------------------------------------------
# the server binds the platform endpoint and publishes it
# --------------------------------------------------------------------------


class _FakeLocalServer:
    """The ``QLocalServer`` surface ``ControlServer.start`` touches."""

    SocketOption = types.SimpleNamespace(UserAccessOption=1)

    def __init__(self) -> None:
        self.listened: list[str] = []
        self.socket_option = None
        self.newConnection = types.SimpleNamespace(connect=lambda _cb: None)

    def setSocketOptions(self, option) -> None:
        self.socket_option = option

    def listen(self, name) -> bool:
        self.listened.append(str(name))
        return True

    def errorString(self) -> str:
        return "fake"

    def isListening(self) -> bool:
        return bool(self.listened)

    def close(self) -> None:
        self.listened = []

    def deleteLater(self) -> None:  # pragma: no cover - only on failure
        pass

    @staticmethod
    def removeServer(name) -> None:  # noqa: N802 - Qt spelling (called on the class)
        pass


def test_the_server_binds_the_platform_endpoint_and_publishes_it(
    windows, tmp_path, monkeypatch, qapp
):
    """Qt is handed the pipe name, not a path, and the pointer repeats it."""
    from core.control import server as control_server

    monkeypatch.setattr(os, "getuid", _no_getuid, raising=False)
    monkeypatch.setattr(control_server, "QLocalServer", _FakeLocalServer)
    monkeypatch.setenv("IMGSLI_CONTROL_DIR", str(tmp_path / "ctrl"))

    server = control_server.ControlServer(window=types.SimpleNamespace(), app=qapp)
    try:
        assert server.start() is True
        assert server.is_running() is True

        endpoint = discovery.control_endpoint()
        assert not endpoint.startswith("/"), "a Windows endpoint is a pipe name"
        assert server._server.listened == [endpoint], "Qt binds the platform endpoint"
        assert server._server.socket_option == _FakeLocalServer.SocketOption.UserAccessOption

        data = discovery.read_pointer()
        assert data is not None
        assert data["socket"] == endpoint, "the pointer names the endpoint Qt bound"
        assert data["uid"] is None
    finally:
        server.stop()

    assert discovery.read_pointer() is None
    assert server.is_running() is False
