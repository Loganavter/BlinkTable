"""One running BlinkTable instance per user session, with explicit escape hatches.

BlinkTable had no application-level single-instance guard: every launcher/desktop start could open another full
window over the same settings and project-by-project state. `acquire()` locks a per-user `QLockFile` in the temp
directory; `alternative_allowed()` accepts the launch key `--allow-multiple`, an explicit `allow_multiple=True` from
the caller, or `BLINKTABLE_ALLOW_MULTIPLE=1` / `IMGSLI_ALLOW_MULTIPLE=1`. Headless test/probe platforms
(`QT_QPA_PLATFORM=offscreen|minimal`) skip the guard so the suite never collides with a live desktop window.
"""

from __future__ import annotations

import getpass
import os
import re

from PySide6.QtCore import QDir, QLockFile

ALLOW_FLAG = "--allow-multiple"
ENV_VARS = ("BLINKTABLE_ALLOW_MULTIPLE", "IMGSLI_ALLOW_MULTIPLE")
HEADLESS_PLATFORMS = ("offscreen", "minimal")


def _truthy(value) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def alternative_allowed(allow_flag: bool = False, env=None) -> bool:
    """True when the launch explicitly asks for another instance (CLI flag, caller flag or env override)."""
    if allow_flag:
        return True
    environ = os.environ if env is None else env
    return any(_truthy(environ.get(name, "")) for name in ENV_VARS)


def headless_session(env=None) -> bool:
    """Test/offscreen platforms must not fight a live desktop instance for the lock."""
    environ = os.environ if env is None else env
    return str(environ.get("QT_QPA_PLATFORM", "")).strip().lower() in HEADLESS_PLATFORMS


def lock_path() -> str:
    user = re.sub(r"[^A-Za-z0-9_.-]", "_", getpass.getuser() or "user") or "user"
    return QDir.tempPath() + f"/BlinkTable-{user}.lock"


def acquire(path: str | None = None) -> QLockFile | None:
    """Lock the instance file; return the held `QLockFile`, or None when another BlinkTable instance owns it."""
    lock = QLockFile(str(path) if path else lock_path())
    if lock.tryLock(100):
        return lock
    return None
