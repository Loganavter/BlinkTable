"""The Windows secret backend: user-scoped DPAPI behind the same interface.

``core.secret_store`` used to speak only ``secret-tool`` (libsecret), so on
Windows the AI provider key degraded to the machine-bound encrypted file — and,
without ``cryptography``, to memory only. Windows has a first-party per-user
store: ``CryptProtectData``/``CryptUnprotectData``; this suite pins the plumbing
around it.

Runs on Linux by construction: ``ctypes.windll`` does not exist here, so the
module reaches DPAPI through its ``_windll()`` seam and the platform through the
existing ``sys_platform()`` seam. The stand-in below is windll-shaped and mimics
the DPAPI contract (a token out, the same token back, ``0`` for anything else),
which is enough to prove the blob plumbing, the user-scope flags and the error
path. What a real Windows host must still confirm: that ``crypt32`` exports both
symbols with the ``DATA_BLOB`` layout used here, and that a blob written by one
Windows account does not decrypt under another (the user-scope claim).
"""

from __future__ import annotations

import ctypes
import logging
import os
import stat
import types

import pytest

from core import secret_store

KEY = "sk-live-0123456789abcdef"


class _FakeCrypt32:
    """Windll-shaped DPAPI stand-in: tokens out, the same tokens back."""

    def __init__(self) -> None:
        self.flags_seen: list[int] = []
        self.freed: list[object] = []
        self.fail_protect = False
        self.fail_unprotect = False
        self._blobs: dict[bytes, bytes] = {}
        self._counter = 0
        self._keepalive: list[object] = []

    def _out(self, p_out, payload: bytes) -> None:
        buffer = ctypes.create_string_buffer(payload, len(payload))
        self._keepalive.append(buffer)  # outlives the call, like a real LocalAlloc
        blob = p_out._obj
        blob.cbData = len(payload)
        blob.pbData = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))

    def CryptProtectData(
        self, p_in, description, entropy, reserved, prompt, flags, p_out
    ) -> int:
        self.flags_seen.append(flags)
        if self.fail_protect:
            return 0
        data = ctypes.string_at(p_in._obj.pbData, p_in._obj.cbData)
        self._counter += 1
        token = b"fake-dpapi-%08d" % self._counter
        self._blobs[token] = data
        self._out(p_out, token)
        return 1

    def CryptUnprotectData(
        self, p_in, description, entropy, reserved, prompt, flags, p_out
    ) -> int:
        if self.fail_unprotect:
            return 0
        token = ctypes.string_at(p_in._obj.pbData, p_in._obj.cbData)
        data = self._blobs.get(token)
        if data is None:
            return 0
        self._out(p_out, data)
        return 1


@pytest.fixture
def dpapi_env(tmp_path, monkeypatch):
    """A Windows-shaped process with a working fake DPAPI and throwaway app data."""
    fake = _FakeCrypt32()
    freed: list[object] = []
    monkeypatch.setattr(secret_store, "sys_platform", lambda: "windows")
    monkeypatch.setattr(
        secret_store,
        "_windll",
        lambda: types.SimpleNamespace(
            crypt32=fake,
            kernel32=types.SimpleNamespace(LocalFree=lambda pointer: freed.append(pointer)),
        ),
    )
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    fake.freed = freed
    secret_store.reset_backend_probe()
    secret_store.forget_session_cache()
    yield fake
    secret_store.forget_session_cache()
    secret_store.reset_backend_probe()


def _plaintext_on_disk(root) -> list[str]:
    """Every file under *root* whose bytes contain the key in the clear."""
    hits = []
    for path in root.rglob("*"):
        if path.is_file() and KEY.encode("utf-8") in path.read_bytes():
            hits.append(str(path))
    return hits


def test_store_and_load_round_trip_through_the_dpapi_file(dpapi_env, tmp_path) -> None:
    assert secret_store.store(KEY) == secret_store.MODE_DPAPI

    blob_path = secret_store._dpapi_value_path()
    assert blob_path.is_file()
    # NTFS has no POSIX permission bits: os.chmod(0o600) on Windows yields
    # 0o666 in st_mode. The DPAPI blob's protection is user-scoped encryption +
    # the ACL of the per-user AppData directory, not the POSIX mode field.
    if os.name != "nt":
        assert stat.S_IMODE(blob_path.stat().st_mode) == 0o600
    assert KEY.encode("utf-8") not in blob_path.read_bytes()
    assert _plaintext_on_disk(tmp_path) == []

    secret_store.forget_session_cache()  # as if this were the next launch
    assert secret_store.load() == KEY


def test_clear_removes_the_dpapi_blob(dpapi_env, secret_store_keyring) -> None:
    """``clear()`` drops the blob; the (sandboxed) keyring clear is opted in."""
    secret_store.store(KEY)
    secret_store.clear()

    assert not secret_store._dpapi_value_path().exists()
    secret_store.forget_session_cache()
    assert secret_store.load() == ""


def test_the_blob_is_user_scoped_not_local_machine(dpapi_env) -> None:
    """``CRYPTPROTECT_LOCAL_MACHINE`` must stay off: per-user, not per-box."""
    secret_store.store(KEY)

    assert dpapi_env.flags_seen, "CryptProtectData was never called"
    assert all(
        flag & secret_store._DPAPI_LOCAL_MACHINE == 0 for flag in dpapi_env.flags_seen
    )
    assert all(flag & secret_store._DPAPI_UI_FORBIDDEN for flag in dpapi_env.flags_seen)
    assert dpapi_env.freed, "the DPAPI-allocated blob was not freed"


def test_the_selector_prefers_dpapi_on_windows(dpapi_env, monkeypatch) -> None:
    """Even a ``secret-tool`` on PATH must not win on Windows."""
    monkeypatch.setattr(secret_store, "_secret_tool", lambda: "/usr/bin/secret-tool")
    monkeypatch.setenv(secret_store.SANDBOX_MARKER_ENV, "1")

    assert secret_store.keyring_available() is False
    assert secret_store.active_mode() == secret_store.MODE_DPAPI


def test_the_selector_never_takes_dpapi_on_posix(tmp_path, monkeypatch) -> None:
    """A working crypt32 stand-in does not make a POSIX host use the Windows path."""
    fake = _FakeCrypt32()
    monkeypatch.setattr(
        secret_store,
        "_windll",
        lambda: types.SimpleNamespace(
            crypt32=fake, kernel32=types.SimpleNamespace(LocalFree=lambda pointer: None)
        ),
    )
    monkeypatch.setattr(secret_store, "sys_platform", lambda: "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(secret_store, "_secret_tool", lambda: "/usr/bin/secret-tool")
    monkeypatch.setenv(secret_store.SANDBOX_MARKER_ENV, "1")
    written: list[str] = []
    monkeypatch.setattr(secret_store, "_keyring_store", lambda value: written.append(value) or True)
    dpapi_calls: list[bytes] = []
    monkeypatch.setattr(
        secret_store, "_dpapi_protect", lambda data: dpapi_calls.append(data) or b""
    )
    secret_store.reset_backend_probe()
    secret_store.forget_session_cache()

    assert secret_store.active_mode() == secret_store.MODE_KEYRING
    assert secret_store.store(KEY) == secret_store.MODE_KEYRING
    assert written == [KEY]
    assert dpapi_calls == []


def test_dpapi_reports_unavailable_off_windows(monkeypatch) -> None:
    monkeypatch.setattr(
        secret_store,
        "_windll",
        lambda: types.SimpleNamespace(
            crypt32=_FakeCrypt32(),
            kernel32=types.SimpleNamespace(LocalFree=lambda pointer: None),
        ),
    )
    monkeypatch.setattr(secret_store, "sys_platform", lambda: "linux")

    assert secret_store.dpapi_available() is False


def test_a_refused_protect_falls_back_and_never_writes_plaintext(
    dpapi_env, tmp_path, monkeypatch
) -> None:
    dpapi_env.fail_protect = True

    mode = secret_store.store(KEY)

    assert mode in (secret_store.MODE_ENCRYPTED_FILE, secret_store.MODE_SESSION)
    assert not secret_store._dpapi_value_path().exists()
    assert _plaintext_on_disk(tmp_path) == []


def test_an_undecryptable_blob_fails_closed(dpapi_env, caplog) -> None:
    """Wrong account, tampered file, foreign machine: "unset", with a line."""
    blob_path = secret_store._dpapi_value_path()
    blob_path.parent.mkdir(parents=True, exist_ok=True)
    blob_path.write_bytes(b"not a dpapi blob")

    with caplog.at_level(logging.WARNING, logger="core.secret_store"):
        assert secret_store.load() == ""

    assert "could not be decrypted" in caplog.text


def test_a_raising_dpapi_answers_empty_instead_of_escaping(dpapi_env, monkeypatch) -> None:
    """A missing export/ABI surprise is "no secret", never an exception upward."""

    class _Exploding:
        def __getattr__(self, name):
            def _raise(*args, **kwargs):
                raise OSError("crypt32 refused")

            return _raise

    monkeypatch.setattr(
        secret_store,
        "_windll",
        lambda: types.SimpleNamespace(
            crypt32=_Exploding(),
            kernel32=types.SimpleNamespace(LocalFree=lambda pointer: None),
        ),
    )

    assert secret_store._dpapi_protect(b"payload") == b""
    assert secret_store._dpapi_unprotect(b"blob") == b""
