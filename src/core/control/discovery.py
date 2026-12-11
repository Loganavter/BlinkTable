# Audit-Meta: pattern=single-owner reason="one discovery vocabulary: the endpoint rule, the runtime directory, the pointer, the peer check, the press_keys grammar and the live surface listing must agree, and the two sides of the channel already drifted once when they kept their own copy of the directory rule; splitting these would recreate that."
r"""Local primitives + discovery artifacts for the in-app control channel.

A running app publishes where to reach it, and the host MCP server finds it
without any registry service: an endpoint plus a small JSON pointer
(``instance.json``) in a **private** runtime directory. The channel is
local-only — no TCP, no network code anywhere in ``core.control``.

One endpoint, two platform spellings (:func:`control_endpoint`):

* POSIX — a unix socket ``<runtime dir>/control.sock``;
* Windows — a named-pipe **name** (Qt's ``QLocalServer`` is a user-scoped pipe
  there; ``\\.\pipe\<name>`` resolves to it, see :func:`pipe_device_path`).
  A filesystem path cannot be a pipe name: a backslash terminates it.

``mcp-server/app/live.py`` derives the same endpoint and pins the two
derivations to each other in ``tests/devtools/``.

Security is discovery-level and best-effort, and *what* protects the channel
differs by platform (each site says so where it is decided):
* POSIX — the runtime directory is created/enforced ``0o700``, the socket and
  pointer are chmodded ``0o600``, and every inbound connection's peer uid
  (``SO_PEERCRED``) must equal ``os.getuid()``; a foreign uid is refused before
  a byte is read;
* Windows — ``UserAccessOption`` on the pipe names this user in its DACL, so
  the kernel filters clients (there is no uid to compare — see
  :func:`peer_uid_ok`), and the runtime directory lives in the per-user
  profile tree instead of carrying POSIX mode bits (see
  :func:`_is_private_dir`).

The pointer carries the owning pid so a *stale* pointer (crashed app) can be
detected and cleaned by the next starter (:func:`stale_pointer_alive`), and
``read_pointer``/``clear_pointer`` are what the MCP server side polls.

Directory precedence: ``IMGSLI_CONTROL_DIR`` (tests / explicit override) →
``$XDG_RUNTIME_DIR`` when it exists, is writable, and is private → the app data
dir's ``run/`` subdirectory (``~/.local/share/BlinkTable/run``).

The directory name is ``core.log_names.APP_NAME``, never spelled again here: the
per-user paths (and the fallback rule for the pre-rename tree) live in
``core.control.app_paths`` and are re-exported below. The pre-rename build
published in ``<XDG_DATA_HOME>/<LEGACY_APP_DATA_DIR_NAME>/run`` and a process
from that build may still be serving, so the *client* keeps probing the legacy
run dir after the current one (``mcp-server/app/live.py`` builds that probe
list); this side only ever *writes* to the current one, and nothing moves or
deletes the legacy tree.

The MCP server re-derives the same dir with its own copy of the rule
(``mcp-server/app/live.py`` — its ``_is_private_dir`` and its control_dirs
list; that package is stdlib-only and cannot import this one, which pulls in
PySide6).
Two copies of one rule drifted once already (a ``0755`` runtime dir was refused
here but accepted there, so the client silently fell back to headless):
``tests/devtools/test_control_discovery.py`` pins both sides to the same answer
over an env matrix. Change one, change the other.

This module also owns the small host-side primitives the transport and the
handlers share, so neither has to import the other: the request error type
(``MethodError``), the ``press_keys`` allowlist + parser, the artifacts-dir
convention, the live surface listing, and the live window grab.

The ``press_keys`` grammar is unchanged — ``+`` joins a combo, ``,`` separates
combos — but both are real app keys (``Ctrl+,``, ``+``), so they are nameable
as ``comma`` / ``plus`` or escaped as ``\,`` / ``\+``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import stat
import string
import struct
import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from shared.debug_flags import env_value as _env_value
from .app_paths import (  # noqa: F401 — re-exported for handlers/tests
    APP_NAME,
    LEGACY_APP_DATA_DIR_NAME,
    app_data_dir,
    artifacts_dir,
    legacy_app_data_dir,
    prefer_existing,
)
from .surfaces import (  # noqa: F401 — re-exported for handlers/tests
    devtool_surfaces,
    live_surfaces,
)

#: Socket filename inside the runtime directory.
SOCKET_NAME = "control.sock"

#: Pointer filename inside the runtime directory.
POINTER_NAME = "instance.json"

#: Private mode we enforce on our runtime directory.
_DIR_MODE = 0o700

#: Owner-only mode for the socket and the pointer.
_FILE_MODE = 0o600

#: Platform seam for the pid-liveness probe (tests drive either arm).
_IS_WINDOWS = os.name == "nt"
_QUERY_LIMITED = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
_STILL_ACTIVE = 259  # GetExitCodeProcess value while the process runs
_ERROR_ACCESS_DENIED = 5  # OpenProcess: it exists, we may not query it

#: Name prefix of the Windows named pipe; the directory digest keeps instances
#: apart (the current build vs a still-running pre-rename one).
_PIPE_LABEL = "control"
_PIPE_DIGEST_CHARS = 16

#: Windows namespace every named pipe lives in.
_PIPE_NAMESPACE = "\\\\.\\pipe\\"


def _current_uid() -> int | None:
    """This process's uid, or ``None`` on a platform that has none.

    ``os.getuid`` does not exist on Windows and there is no uid to report. The
    pointer then records ``null``, and a reader must treat an absent uid as
    "not stated" — never as a mismatch (``mcp-server/app/live.py`` does).

    The platform decision is ``_IS_WINDOWS``, not the *presence* of
    ``os.getuid``: on a POSIX host running the Windows arm (tests pin the arm),
    a shimmed ``getuid`` must not be consulted at all — the arm has no uid to
    report, whatever the host's module happens to carry.
    """
    if _IS_WINDOWS:
        return None
    getuid = getattr(os, "getuid", None)
    return int(getuid()) if callable(getuid) else None


def _is_private_dir(path: Path) -> bool:
    """True iff *path* is a directory this user may publish the channel in.

    POSIX: owned by ``getuid()`` with no group/other access — the mode bits
    *are* the boundary there (any local user could otherwise talk to the socket
    inside the dir).

    Windows: there is no equivalent check, and claiming one would be worse than
    saying so. ``os.getuid`` does not exist, ``stat`` exposes no owner
    (``st_uid`` is always ``0``) and the mode bits are a synthesized read-only
    flag (a directory reads back ``0o777``), so a "``0o700``" test would refuse
    every directory on the platform. What actually protects the channel is the
    OS object, not the directory: the pipe is created with
    ``QLocalServer.SocketOption.UserAccessOption``, whose DACL admits this user
    only (see :func:`peer_uid_ok`). This check therefore requires a directory
    this process can write — and :func:`runtime_dir` puts it under the user's
    own profile tree, where the inherited ACLs are what keep other users out.
    """
    try:
        info = path.stat()
    except OSError:
        return False
    if not stat.S_ISDIR(info.st_mode):
        return False
    if _IS_WINDOWS:
        return os.access(path, os.W_OK)
    if info.st_uid != os.getuid():
        return False
    return stat.S_IMODE(info.st_mode) & 0o077 == 0


def _ensure_private_dir(path: Path) -> Path:
    """Create *path* (and parents) and enforce ``0o700`` where that exists.

    Raises ``OSError`` when the directory cannot be created or its mode cannot
    be tightened — the caller (:meth:`ControlServer.start`) treats that as
    "control channel unavailable" rather than crashing the app.

    Windows: there are no POSIX mode bits to enforce (``stat`` reports a
    directory as ``0o777`` whatever its ACL says, and ``os.chmod`` only toggles
    the read-only attribute), and the ACL that matters is inherited from the
    per-user profile — not settable from the stdlib. The one real check is
    writability; the pipe's ``UserAccessOption`` DACL, not the directory mode,
    is the channel's boundary (see :func:`_is_private_dir`).
    """
    path.mkdir(parents=True, exist_ok=True)
    if _IS_WINDOWS:
        if not os.access(path, os.W_OK):
            raise OSError(f"control runtime dir is not writable: {path}")
        return path
    current = stat.S_IMODE(path.stat().st_mode)
    if current & 0o077:
        os.chmod(path, _DIR_MODE)
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise OSError(f"control runtime dir is not private: {path}")
    return path


def control_endpoint(
    directory: Path | str | None = None, *, windows: bool | None = None
) -> str:
    r"""The one endpoint string the control channel is addressed by, per platform.

    POSIX: ``<directory>/control.sock`` — the unix socket path, byte-identical
    to what ``QLocalServer.listen``, a client's ``connect`` and the pointer's
    ``socket`` field have always used.

    Windows: Qt's ``QLocalServer`` is a named pipe there, so the endpoint is a
    **pipe name**, not a filesystem path — a backslash terminates a pipe name,
    so no path can be one. Qt creates ``\\.\pipe\<name>`` for the ``<name>``
    handed to ``listen`` (:func:`pipe_device_path` is the client's spelling of
    that device path). The name is derived from the runtime *directory*, so
    both sides reach the same endpoint without a node to stat: the directory is
    the instance identity, ``APP_NAME`` names the product, and a short digest
    of its normalized absolute form keeps two instances (the current build vs a
    still-running pre-rename one) apart.

    ``windows`` injects the platform for tests; production reads ``_IS_WINDOWS``.
    """
    win = _IS_WINDOWS if windows is None else bool(windows)
    base = Path(directory) if directory is not None else runtime_dir()
    if not win:
        return str(base / SOCKET_NAME)
    key = os.path.normcase(os.path.abspath(str(base)))
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:_PIPE_DIGEST_CHARS]
    return f"{APP_NAME}-{_PIPE_LABEL}-{digest}"


def pipe_device_path(endpoint: str) -> str:
    r"""The ``\\.\pipe\<name>`` device path a Windows client opens.

    Idempotent (a value that already is a device path is returned unchanged),
    so a pointer written by either side is usable as-is. Never called on POSIX,
    where the endpoint already is a filesystem path.
    """
    text = str(endpoint)
    return text if text.startswith("\\\\") else _PIPE_NAMESPACE + text


def runtime_dir() -> Path:
    """Private runtime directory holding the endpoint + pointer.

    ``IMGSLI_CONTROL_DIR`` wins unconditionally (tests / explicit override);
    otherwise ``$XDG_RUNTIME_DIR`` is used when it exists, is writable, and is
    already private; otherwise the app data dir's ``run/`` subdir is created.
    On Windows this directory holds the pointer and is what the pipe name is
    derived from (:func:`control_endpoint`) — the pipe itself lives in the OS
    namespace, not here.

    The env override is checked first and stays authoritative across the rename:
    every live proof (``live-lease``) exports it, so it must keep winning over
    both the current and the legacy default.
    """
    override = (_env_value("IMGSLI_CONTROL_DIR", "") or "").strip()
    if override:
        return _ensure_private_dir(Path(override).expanduser())

    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if xdg:
        candidate = Path(xdg)
        if candidate.is_dir() and os.access(candidate, os.W_OK) and _is_private_dir(
            candidate
        ):
            return candidate

    return _ensure_private_dir(app_data_dir() / "run")


def socket_path(dir: Path | str | None = None) -> Path:
    """Path of the control unix socket (``<dir>/control.sock``).

    The POSIX node *and* the endpoint's directory spelling on every platform:
    on Windows no such file exists and this is only where the endpoint
    (:func:`control_endpoint`) is derived from, so callers must not treat it as
    an openable object there.
    """
    return Path(dir) / SOCKET_NAME if dir is not None else runtime_dir() / SOCKET_NAME


def pointer_path(dir: Path | str | None = None) -> Path:
    """Path of the discovery pointer (``<dir>/instance.json``)."""
    return Path(dir) / POINTER_NAME if dir is not None else runtime_dir() / POINTER_NAME


def write_pointer(*, pid: int, socket: Path | str, version: str) -> Path:
    """Atomically publish the discovery pointer; returns its path.

    Written to a sibling temp file then ``os.replace``-d, so a concurrent
    reader sees either the previous pointer or the complete new one — never a
    half-written JSON document.

    ``socket`` is the platform endpoint (:func:`control_endpoint`): the socket
    path on POSIX, the pipe name on Windows. ``uid`` is ``null`` where the
    platform has no uid (Windows) — a reader must accept it missing, and a
    POSIX pointer naming another uid still means "not a live instance".
    """
    target = pointer_path()
    payload = {
        "pid": int(pid),
        "socket": str(socket),
        "version": str(version or ""),
        "uid": _current_uid(),
    }
    tmp = target.with_name(target.name + f".tmp.{os.getpid()}")
    try:
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        if not _IS_WINDOWS:
            # No POSIX mode bits on Windows; the file's ACL there is inherited
            # from the per-user runtime directory, which is what restricts it.
            os.chmod(tmp, _FILE_MODE)
        os.replace(tmp, target)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return target


def read_pointer() -> dict[str, Any] | None:
    """Read the discovery pointer, or ``None`` when absent/unreadable/corrupt."""
    try:
        raw = pointer_path().read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def clear_pointer() -> None:
    """Remove the discovery pointer; missing is a no-op."""
    try:
        pointer_path().unlink(missing_ok=True)
    except OSError:
        pass


def peer_uid_ok(socket_descriptor: int) -> bool:
    r"""True iff the connected peer is allowed to talk to this channel.

    Linux: the peer's ``SO_PEERCRED`` uid must equal ``os.getuid()``. The
    descriptor is *wrapped, not owned*: ``detach()`` is mandatory so garbage
    collection cannot close Qt's own socket fd.

    Windows: ``SO_PEERCRED`` does not exist and a pipe handle carries no peer
    uid. The identity guarantee there is the object the OS already made — the
    server creates the pipe with ``QLocalServer.SocketOption.UserAccessOption``
    (``core.control.server.ControlServer.start``), whose DACL admits this
    user's processes only, so a connection that got here was filtered by the
    kernel before a byte was read (see :func:`pipe_peer_ok` for exactly what
    that covers and what it does not).

    Any other platform (macOS/BSD: no ``SO_PEERCRED``, no user-scoped pipe
    option) is **fail-closed**. Any failure returns ``False`` — refuse, never
    raise.
    """
    if _IS_WINDOWS:
        return pipe_peer_ok(socket_descriptor)
    if not hasattr(socket, "SO_PEERCRED"):
        return False  # pragma: no cover - non-Linux POSIX
    try:
        wrapper = socket.socket(fileno=int(socket_descriptor))
    except Exception:
        return False
    try:
        raw = wrapper.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
        )
        _pid, uid, _gid = struct.unpack("3i", raw)
        return uid == os.getuid()
    except Exception:
        return False
    finally:
        try:
            wrapper.detach()
        except Exception:
            pass


def pipe_peer_ok(socket_descriptor: int) -> bool:
    """Windows peer check: the pipe DACL already admitted this user only.

    What protects the channel: ``UserAccessOption`` on the ``QLocalServer``
    (set in ``ControlServer.start``) — the pipe's DACL names this user, so
    another user's process cannot open it, and the server decides that before
    reading a request, like the POSIX uid check it stands in for.

    What does not: a pipe handle exposes no uid, so nothing is compared here;
    and this protects the *server* only. Windows pipes are first-come, so a
    client that trusts a pipe *name* could be answered by another process that
    created that name first. The client's protection is that the name is
    derived from a per-user directory it located itself
    (``mcp-server/app/live.py``'s ``control_endpoint``), not from a shared
    registry. A descriptor the platform will not hand back is a refusal.
    """
    try:
        return int(socket_descriptor) > 0
    except (TypeError, ValueError):
        return False


def is_pid_alive(pid: int | None) -> bool:
    """True iff ``pid`` names a live process — a probe, never a signal.

    POSIX: ``kill(pid, 0)``; ``ProcessLookupError`` is gone, ``PermissionError``
    is alive. Windows: ``os.kill`` is *not* a probe — CPython lowers any signal
    other than CTRL_C_EVENT / CTRL_BREAK_EVENT to TerminateProcess, so
    ``os.kill(pid, 0)`` kills the target (exit code 0). Probe with
    ``OpenProcess`` + ``GetExitCodeProcess``; a failed open is life only for
    ``ERROR_ACCESS_DENIED``. ``ctypes`` is imported lazily (no POSIX cost) and
    ``_IS_WINDOWS`` is module-level, so the seam is testable from POSIX
    (``tests/devtools/test_control_discovery.py``).
    """
    try:
        candidate = int(pid)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    if candidate <= 0:
        return False
    if _IS_WINDOWS:
        import ctypes  # noqa: PLC0415 - Windows-only import cost

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(_QUERY_LIMITED, False, candidate)
        if not handle:
            return kernel32.GetLastError() == _ERROR_ACCESS_DENIED
        try:
            code = ctypes.c_ulong(0)
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == _STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(candidate, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def stale_pointer_alive() -> bool:
    """True iff the pointer names a live pid (liveness only, no handshake).

    ``False`` when there is no pointer, it is corrupt, or the pid is dead (see
    :func:`is_pid_alive`) — callers then clean it up / reuse the socket.
    """
    data = read_pointer()
    if not data:
        return False
    try:
        pid = int(data.get("pid"))
    except (TypeError, ValueError):
        return False
    return is_pid_alive(pid)


#: Max key combos a single ``press_keys`` request may inject.
_MAX_KEY_COMBOS = 32

#: Key names accepted by ``press_keys`` → ``Qt.Key`` attribute (lowercased).
_KEY_ALIASES = {
    "up": "Key_Up",
    "down": "Key_Down",
    "left": "Key_Left",
    "right": "Key_Right",
    "home": "Key_Home",
    "end": "Key_End",
    "pageup": "Key_PageUp",
    "pagedown": "Key_PageDown",
    "tab": "Key_Tab",
    "enter": "Key_Return",
    "return": "Key_Return",
    "escape": "Key_Escape",
    "esc": "Key_Escape",
    "space": "Key_Space",
    "backspace": "Key_Backspace",
    "delete": "Key_Delete",
    "del": "Key_Delete",
    "menu": "Key_Menu",
    "comma": "Key_Comma",
    "plus": "Key_Plus",
}

#: Punctuation → Qt key, so a client can type a *path* or any other text
#: field keystroke by keystroke (``/,t,m,p,/,a,.,p,n,g``). Qt names these
#: keys, so without this map a path is untransmittable -- the one gap that
#: made headless file dialogs undriveable. ``','`` and ``'+'`` are absent on
#: purpose: they are the separators (see ``_ESCAPED_SEPARATORS``).
_PUNCTUATION_KEYS = {
    "/": "Key_Slash",
    ".": "Key_Period",
    "-": "Key_Minus",
    "_": "Key_Underscore",
    "~": "Key_AsciiTilde",
    "=": "Key_Equal",
    ":": "Key_Colon",
    ";": "Key_Semicolon",
    "(": "Key_ParenLeft",
    ")": "Key_ParenRight",
    "[": "Key_BracketLeft",
    "]": "Key_BracketRight",
    "@": "Key_At",
    "#": "Key_NumberSign",
    "$": "Key_Dollar",
    "%": "Key_Percent",
    "!": "Key_Exclam",
    "?": "Key_Question",
    "*": "Key_Asterisk",
    "\\": "Key_Backslash",
}

#: The separator characters as *keys*: ``\,`` / ``\+`` are rewritten to these.
_ESCAPED_SEPARATORS = {",": "comma", "+": "plus"}

#: Modifier names accepted by ``press_keys`` → ``Qt.KeyboardModifier``.
_MODIFIERS = {
    "ctrl": Qt.KeyboardModifier.ControlModifier,
    "control": Qt.KeyboardModifier.ControlModifier,
    "shift": Qt.KeyboardModifier.ShiftModifier,
    "alt": Qt.KeyboardModifier.AltModifier,
    "meta": Qt.KeyboardModifier.MetaModifier,
}


class MethodError(Exception):
    """A client-visible failure ⇒ ``{"ok": false, "error", "hint"}``.

    Defined here (the channel's primitive module) so both the transport and the
    handlers share one error type without a circular import.
    """

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


def valid_key_names() -> list[str]:
    """Every key name ``press_keys`` accepts (for an actionable hint)."""
    names = sorted(_KEY_ALIASES)
    names += [f"f{i}" for i in range(1, 13)]
    names += list(string.ascii_lowercase) + list(string.digits)
    names += sorted(_PUNCTUATION_KEYS)
    names += [f"\\{char}" for char in sorted(_ESCAPED_SEPARATORS)]
    return names


def _resolve_key(name: str) -> Any:
    if name in _KEY_ALIASES:
        return getattr(Qt, _KEY_ALIASES[name])
    if name in _PUNCTUATION_KEYS:
        return getattr(Qt, _PUNCTUATION_KEYS[name])
    if len(name) == 1 and name.isalpha():
        return getattr(Qt, "Key_" + name.upper())
    if len(name) == 1 and name.isdigit():
        return getattr(Qt, "Key_" + name)
    if re.fullmatch(r"f(?:[1-9]|1[0-2])", name):
        return getattr(Qt, "Key_F" + name[1:])
    raise MethodError(
        f"unknown key {name!r}", "valid names: " + ", ".join(valid_key_names())
    )


def parse_key_sequence(keys: str | None) -> list[tuple[Any, Any, str]]:
    """Parse ``'ctrl+shift+p'`` / ``'Down,Down,Enter'`` → (key, modifiers, label).

    The separators are also real keys, so a key is written ``comma`` / ``plus``
    or escaped (``ctrl+\\,`` / ``ctrl+\\+``); the escape is rewritten to the
    name first, leaving the split rule untouched. Raises ``MethodError`` (with
    the valid-name list) on any unknown key or modifier, so the client learns
    the allowlist instead of silently typing.
    """
    if not isinstance(keys, str) or not keys.strip():
        raise MethodError(
            "press_keys needs a non-empty 'keys' string",
            "e.g. keys='Down,Down,Enter' or keys='ctrl+shift+p'",
        )
    for char, name in _ESCAPED_SEPARATORS.items():
        keys = keys.replace("\\" + char, name)
    combos = [part.strip() for part in keys.split(",") if part.strip()]
    if not combos:
        raise MethodError("press_keys got no key combos", "e.g. keys='Enter'")
    if len(combos) > _MAX_KEY_COMBOS:
        raise MethodError(
            f"too many key combos ({len(combos)} > {_MAX_KEY_COMBOS})",
            f"send at most {_MAX_KEY_COMBOS} combos",
        )
    parsed: list[tuple[Any, Any, str]] = []
    for combo in combos:
        parts = [part.strip().lower() for part in combo.split("+") if part.strip()]
        if not parts:
            raise MethodError(f"empty key combo {combo!r}", "plus key: 'plus' or '\\+'")
        modifiers = Qt.KeyboardModifier.NoModifier
        for modifier in parts[:-1]:
            flag = _MODIFIERS.get(modifier)
            if flag is None:
                raise MethodError(
                    f"unknown modifier {modifier!r}", "modifiers: ctrl, shift, alt, meta"
                )
            modifiers |= flag
        parsed.append((_resolve_key(parts[-1]), modifiers, combo))
    return parsed


def resolve_capture_target(app: Any, window: Any, what: Any) -> tuple[Any, str]:
    """The widget ``capture_live`` grabs: a named tab page, else the active window."""
    from PySide6.QtWidgets import QApplication, QWidget

    if what:
        label = str(what)
        try:
            from tabs.registry import TabRegistry

            registry = TabRegistry()
            page = registry.get_page(label)
        except Exception:
            registry, page = None, None
        if page is None:
            # A name the client saw in ``list_surfaces`` is KNOWN but may simply
            # not be open yet — saying "unknown surface" there is a lie the
            # client cannot act on (live proof 2026-10-17: the list advertises
            # every registered kind, while a page only exists once opened).
            known_kind = False
            try:
                known_kind = bool(registry is not None and label in set(registry.registered_types))
            except Exception:
                known_kind = False
            if known_kind:
                raise MethodError(
                    f"surface {label!r} is not open in the live app",
                    "open it first (open_tab) or omit 'what' to capture the active window",
                )
            raise MethodError(
                f"unknown surface {label!r}",
                "call list_surfaces to see live surface names (only rows with capturable=true "
                "can be grabbed right now)",
            )
        return page, label
    active = None
    instance = app or QApplication.instance()
    if instance is not None:
        try:
            active = instance.activeWindow()
        except Exception:
            active = None
    if active is None and isinstance(window, QWidget):
        active = window
    label = ""
    if active is not None:
        # ``objectName`` is a *method* on PySide6 widgets, not an attribute.
        getter = getattr(active, "objectName", None)
        label = getter() if callable(getter) else str(getter or "")
        if not label:
            label = type(active).__name__
    return active, label or "window"
