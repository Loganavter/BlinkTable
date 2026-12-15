"""Gallery test isolation: process-wide Qt singletons + lingering top-levels.

The ``src/tabs/`` suites run under ``src/tabs/conftest.py`` only — the
hygiene fixtures in ``tests/conftest.py`` (top-level suite) never apply
here. Without them, gallery tests leak hidden top-levels whose widgets
stay connected to app-lifetime singleton signals (``ThemeManager``,
``UiFont``, ``UiScale``); a later test's theme flip then fires stale
slots, and a wrapper whose C++ address was reused crashes in the Qt
event loop (order-dependent red, ``self`` is a ``dict``/``QSpacerItem``).

Mirrors ``tests/conftest.py::_destroy_lingering_toplevels`` and
``::_reset_theme_manager`` (kept as local copies — harmless duplication
beats shared-import coupling across conftest scopes, per that file).

Also activates the secret-store sandbox (``secret_store_sandbox`` /
``secret_store_isolation`` / ``secret_store_keyring``). They live in
``tests/helpers/secret_store_isolation.py`` and are imported here rather
than copied: the guard and the fake ``secret-tool`` are the same mechanism
for both suites, and two copies would drift. The gallery suite needs them
most — its AI settings tests are exactly the ones that reached the host
keyring (see that module's docstring).
"""

from __future__ import annotations

import os
import sys

import pytest

# ``tests.helpers`` lives under the repo root; a gallery-only run
# (``pytest src/tabs/image_gallery/tests``) does not otherwise put it on
# ``sys.path``.
_REPO_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), os.pardir, os.pardir, os.pardir, os.pardir)
)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# Imported for pytest's fixture collection (they are used by the fixtures
# below the import, never called directly).
from tests.helpers.secret_store_isolation import (  # noqa: E402,F401
    secret_store_isolation,
    secret_store_keyring,
    secret_store_sandbox,
)


def _sweep_all_destroyed(widgets) -> bool:
    """Best-effort check the sweep really destroyed everything (debug aid).

    Never fails the suite: returns True unless a *live* widget remains.
    """
    import shiboken6
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    for w in widgets:
        try:
            if shiboken6.isValid(w) and app is not None and w in app.topLevelWidgets():
                return False
        except RuntimeError:
            continue
    return True


@pytest.fixture(autouse=True)
def _destroy_lingering_toplevels():
    """Deterministically destroy lingering top-levels at teardown.

    ``qtbot`` teardown (``close()`` + ``deleteLater()``) never delivers
    ``DeferredDelete`` on its own, so test windows outlive their test
    with stale singleton receivers installed. Close the leak: at teardown
    every top-level widget created during the test is closed and its
    ``DeferredDelete`` delivered synchronously, so C++ destruction (and
    the widgets' singleton-slot disconnects) happens deterministically
    while Python wrappers are still alive.

    Only widgets created *during* the test are destroyed (setup snapshot).
    """
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    # Strong refs: keep setup-time windows alive for the whole test so
    # the teardown below compares by identity, not id().
    before = list(app.topLevelWidgets()) if app is not None else []
    yield
    app = QApplication.instance()
    if app is None:
        return
    victims = [w for w in app.topLevelWidgets() if not any(w is b for b in before)]
    # Drop the setup refs first: widgets the test itself abandoned are
    # already half-torn-down or dead — only C++ destruction matters now.
    del before
    for w in victims:
        try:
            w.close()
        except RuntimeError:
            # Wrapper already dead (C++ gone with it) — nothing to do.
            pass
    for w in victims:
        try:
            w.deleteLater()
        except RuntimeError:
            pass
    for w in victims:
        try:
            QApplication.sendPostedEvents(w, QEvent.Type.DeferredDelete)
        except RuntimeError:
            pass
    # NOTE: no processEvents() here on purpose — pytest-qt's own
    # teardown hook drains the loop after all fixture finalizers, with
    # stale receivers already destroyed above.
    if not _sweep_all_destroyed(victims):
        import warnings

        warnings.warn(
            "lingering top-level widgets survived the teardown sweep; "
            "cross-test Qt state may leak",
            RuntimeWarning,
            stacklevel=2,
        )


@pytest.fixture(autouse=True)
def _reset_gallery_theme_manager():
    """ThemeManager is a process-wide singleton; isolate every test from it.

    Gallery theme tests register production palettes on the singleton and
    leave the last-flipped theme behind; bare-manager fallbacks are
    light-pinned, so the next test's construction-time token reads can
    observe the wrong theme. Snapshot-and-restore the singleton's mutable
    state around every test. Mirrors
    ``tests/conftest.py::_reset_theme_manager`` (palette/QSS/CSD parts
    omitted — gallery tests don't install app QSS or CSD filters).
    """
    from sli_ui_toolkit.managers import ThemeManager

    tm = ThemeManager.get_instance()
    saved = (
        tm._current_theme,
        tm._pending_theme,
        tm._light_palette,
        tm._dark_palette,
    )
    try:
        yield
    finally:
        tm._pending_theme = None
        tm._current_theme, tm._light_palette, tm._dark_palette = (
            saved[0],
            saved[2],
            saved[3],
        )


def _stat_reports_change_time(root: str) -> bool:
    """True when the filesystem's ``st_ctime_ns`` moves when a file is rewritten.

    On POSIX it is the inode CHANGE time, so it answers "these bytes are not
    the previous bytes". On Windows ``st_ctime`` is the CREATION time, so a
    same-size rewrite (with the mtime restored, as ``unzip`` / ``cp -p`` do)
    leaves every stat field identical. That difference decides which content
    identity the gallery's stat-keyed digest index is able to provide.
    """
    import os

    probe = os.path.join(root, "change-time-probe.bin")
    try:
        with open(probe, "wb") as handle:
            handle.write(b"first-bytes")
        before = os.stat(probe).st_ctime_ns
        with open(probe, "wb") as handle:
            handle.write(b"other-bytes")  # same length
        os.utime(probe, ns=(1700000000000000000, 1700000000000000000))
        return os.stat(probe).st_ctime_ns != before
    finally:
        try:
            os.unlink(probe)
        except OSError:
            pass


@pytest.fixture
def requires_change_time(tmp_path):
    """Skip the stat-index content tests where no change time exists.

    Those tests rewrite a file with the SAME size and a restored mtime and
    expect the digest index to notice. That is exactly what ``st_ctime_ns``
    buys on POSIX; on Windows nothing in ``stat`` moves, so the only way to
    notice would be to re-read every file on every cache lookup.

    Restored by: a change-time source on that platform (NTFS file-basic-info
    ChangeTime or the USN journal), or by making the index read the bytes on
    every hit (which gives up the whole point of the index).
    """
    if not _stat_reports_change_time(str(tmp_path)):
        pytest.skip(
            "st_ctime_ns is creation time here, not change time: a same-size "
            "rewrite with a restored mtime is invisible to stat"
        )
    yield


def _script_tool_runs(root: str) -> bool:
    """True when a ``#!/usr/bin/env python3`` file named ``secret-tool`` executes.

    Every keyring test here fakes the backend with a POSIX script on ``PATH``
    because the product's keyring backend IS ``secret-tool`` (libsecret). That
    mechanism needs a platform that (a) resolves an extension-less executable
    on ``PATH`` and (b) honours a shebang; Windows does neither.
    """
    import os
    import shutil
    import subprocess

    tool = os.path.join(root, "secret-tool")
    try:
        with open(tool, "w", encoding="utf-8", newline="\n") as handle:
            handle.write('#!/usr/bin/env python3\nprint("ok")\n')
        os.chmod(tool, 0o755)
    except OSError:
        return False
    found = shutil.which("secret-tool", path=root)
    if not found:
        return False
    try:
        done = subprocess.run([found], capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0 and done.stdout.strip() == b"ok"


@pytest.fixture
def requires_script_keyring(tmp_path):
    """Skip keyring-backend tests where the script keyring cannot run.

    The tests fake ``secret-tool`` with a ``#!/usr/bin/env python3`` file. That
    is the same mechanism a Linux desktop provides, but it is not a portable
    one: Windows cannot execute it, and the product has no Windows keyring
    backend either (the AI key degrades to the encrypted-file backend, or to
    memory when ``cryptography`` is absent). The rest of the suite covers those
    backends without a keyring.

    Restored by: a Windows secret backend (DPAPI / Credential Manager) in
    ``core.secret_store`` plus a Windows-runnable fake, or by injecting the
    keyring call as a Python seam instead of exec'ing a binary.
    """
    if not _script_tool_runs(str(tmp_path)):
        pytest.skip(
            "the fake keyring is a POSIX script on PATH; this platform cannot "
            "execute it and has no secret-tool backend"
        )
    yield


def _windows_offscreen_without_rhi() -> bool:
    """True on a Windows host whose QPA platform cannot present QRhi widgets.

    The Quick Look preview is a ``QRhiWidget``. Under ``QT_QPA_PLATFORM=offscreen``
    on Windows it never gets a device (``QRhiWidget: No QRhi``,
    ``renderFailed ... actual=Direct3D11``), so the overlay renders no preview
    and its report column is laid out narrow (measured: 329 px against a
    591 px content hint, metric value labels elided to the ellipsis).
    """
    if sys.platform != "win32":
        return False
    try:
        from PySide6.QtGui import QGuiApplication

        return (QGuiApplication.platformName() or "").lower() == "offscreen"
    except Exception:
        return False


@pytest.fixture
def requires_rendered_overlay():
    """Skip overlay pixel/geometry assertions where the RHI canvas cannot render.

    Restored by: running on a Windows host with a live graphics session
    (``QT_QPA_PLATFORM=windows``), or by decoupling the report column's width
    from the preview canvas so the assertions hold without a presentable
    surface.
    """
    if _windows_offscreen_without_rhi():
        pytest.skip(
            "the Quick Look preview is a QRhiWidget and cannot present under "
            "the Windows offscreen platform (No QRhi / Direct3D11); these "
            "assertions read painted pixels and the column layout that "
            "depends on it"
        )
    yield
