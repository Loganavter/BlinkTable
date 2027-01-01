"""Tool/resource/prompt handlers for the BlinkTable MCP server.

Stdlib only — no third-party imports — so the server runs in any Python 3.11+
without installing the (optional) ``mcp`` SDK. Everything the app exposes
headlessly is reached the way a developer would: a ``python src/__main__.py``
subprocess with the launcher's startup flags, plus the devtools
(``devtools.capture_surface``, ``devtools.app_snapshot``).

Answering model (documented in ``README.md`` and ``docs/dev/MCP.md``):

- **live first** — when an instance is attached over the in-app control socket
  (``live.py``), *every* tool is proxied to it and the result is normalised into
  the shapes below. Results say ``source: "live"``.
- **fallback (Phase 1)** — with no live instance: reads boot a headless app
  snapshot (``--dump-app-snapshot``) and cache it briefly, ``--dump-ui-layout``
  boots for the widget tree, and the log/tracer are read from disk; mutations
  start a detached process (``--open-tab`` / ``--run-action``) or persist a
  scalar setting through the app's own QSettings keys. Results say
  ``source: "fallback"``. ``press_keys`` has no fallback and errors honestly.
- A transport failure while attached (``LiveUnavailable``) falls back for that
  call and pauses re-attaching briefly (``process_policy``/``live``); an
  app-reported failure (``LiveError``) is surfaced as a ``ToolError`` instead.
- **A death is reported as a death** — when the request was already on the wire
  and the app stopped answering, the tool that has no fallback (``press_keys``,
  the element/scene/job/wait verbs) answers with what happened to the process
  (a readable signal/exit status, or "not observable") and the request that was
  in flight; only a genuinely absent instance keeps "no live instance".

Fallback launches go through ``process_policy.launch_env`` — headless unless
``IMGSLI_MCP_DISPLAY`` opts in — and reuse a tab's live fallback process rather
than spawning a second window.

Security: local-only; ``run_action`` is allowlisted to ids present in the
ActionRegistry snapshot (the live app validates its own ids); ``open_folder``
accepts existing directories only; no arbitrary paths, no Python evaluation, and
no file *contents* are ever returned (only the app's own log/trace/catalog
artifacts).
"""

from __future__ import annotations

import difflib
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

from .catalog import (
    BATCH_TOOLS,
    MAX_BATCH_ACTIONS,
    MAX_BATCH_SETTLE_MS,
    MAX_BATCH_SETTLE_TOTAL_MS,
)
from .live import (
    APP_NAME,
    LEGACY_APP_DATA_DIR_NAME,
    LiveBackend,
    LiveError,
    LiveUnavailable,
    action_enabled,
    action_reason,
    evidence_sentence,
    prefer_existing,
    resolved_app_data_dir,
)
from .process_policy import (
    PRESERVED_LOG_NAME,
    ProcessRegistry,
    launch_env,
    preserve_live_log,
)

#: How long a headless app snapshot stays usable before a re-boot (seconds).
SNAPSHOT_TTL_S = 30.0

#: Subprocess wall-clock budget for a headless boot / capture (seconds).
DEFAULT_TIMEOUT_S = 120.0

#: ``wait_for`` bounds, mirrored in the catalog's input schema. The hard cap
#: keeps one MCP call from occupying the request/response channel for minutes.
DEFAULT_WAIT_TIMEOUT_MS = 5000
MAX_WAIT_TIMEOUT_MS = 60_000
DEFAULT_WAIT_POLL_MS = 100
MIN_WAIT_POLL_MS = 25

_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_LEVEL_RE = re.compile(r"-\s*\[(?P<level>[A-Z]+)\]\s*-\s*(?P<rest>.*)")


class ToolError(Exception):
    """A tool failure that becomes ``isError: true`` with an actionable hint."""

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


def app_data_dir() -> Path:
    """Per-OS app data dir holding ``log.txt`` / ``trace.jsonl``.

    Delegates to ``live.resolved_app_data_dir`` — one copy of the rule in this
    package (the MCP's discovery has to agree with the app, see
    ``live.control_dirs``). The current directory wins; while only the
    pre-rename one exists (an upgrade that has not booted the app yet) that one
    is read instead, because that is where the log actually is.
    """
    return resolved_app_data_dir()


def default_artifacts_dir() -> Path:
    """Where headless artifacts (layout dumps, captures) are written."""
    override = os.environ.get("IMGSLI_MCP_ARTIFACTS")
    if override:
        return Path(override).expanduser()
    base = Path(os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache"))
    return prefer_existing(
        base / APP_NAME / "mcp", base / LEGACY_APP_DATA_DIR_NAME / "mcp"
    )


def _count_nodes(node: dict) -> int:
    total = 1
    for child in node.get("children") or []:
        if isinstance(child, dict):
            total += _count_nodes(child)
    return total


def _read_level(line: str) -> str | None:
    match = _LEVEL_RE.search(line)
    return match.group("level") if match else None


def _edit_may_have_completed(exc: LiveUnavailable) -> ToolError:
    """A mutation whose request was written but never answered (plan P2).

    The app may already have applied the edit, so the caller must not treat
    this as "nothing happened": the message says so explicitly and the hint
    steers to re-reading state instead of retrying the edit.
    """
    return ToolError(
        f"{exc.message} — the operation may have completed",
        "the request was sent before the timeout; re-read state to confirm "
        "instead of retrying the edit",
    )


class AppBackend:
    """Handlers behind the MCP tools/resources/prompts.

    Every external effect is injectable (``snapshot_runner``,
    ``launcher``, ``settings_writer``, ``artifacts_dir``, ``python``,
    ``live_backend``, ``process_registry``) so the test-suite exercises the
    wiring without a GUI, a display, a subprocess, or the user's real QSettings.
    """

    def __init__(
        self,
        repo_root: Path | str,
        *,
        python: str | None = None,
        artifacts_dir: Path | str | None = None,
        data_dir: Path | str | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        snapshot_ttl_s: float = SNAPSHOT_TTL_S,
        snapshot_runner: Callable[[str | None], dict] | None = None,
        launcher: Callable[[list[str]], int] | None = None,
        settings_writer: Callable[[str, str], None] | None = None,
        live_backend: LiveBackend | None = None,
        process_registry: ProcessRegistry | None = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self._python = python
        self.artifacts_dir = Path(artifacts_dir) if artifacts_dir else default_artifacts_dir()
        self.data_dir = Path(data_dir) if data_dir else app_data_dir()
        self.timeout_s = timeout_s
        self.snapshot_ttl_s = snapshot_ttl_s
        self._snapshot_runner = snapshot_runner
        self._launcher = launcher
        self._settings_writer = settings_writer
        self._snaps: dict[str, tuple[dict, float]] = {}
        #: Live-instance adapter; ``client_if_alive`` gates every tool call.
        self.live = live_backend if live_backend is not None else LiveBackend()
        #: Fallback launches keyed by tab, so ``open_tab`` never spawns twice.
        self.processes = process_registry if process_registry is not None else ProcessRegistry()

    # -- paths / process plumbing ------------------------------------------

    @property
    def python(self) -> str:
        """Interpreter that can import the app (venv when present)."""
        if self._python:
            return self._python
        for candidate in (
            self.repo_root / "venv" / "bin" / "python",
            self.repo_root / "venv" / "Scripts" / "python.exe",
        ):
            if candidate.is_file():
                return str(candidate)
        return sys.executable

    @property
    def log_path(self) -> Path:
        return self.data_dir / "log.txt"

    @property
    def trace_path(self) -> Path:
        return self.data_dir / "trace.jsonl"

    def _app_env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        """Environment inheriting the session, plus the app's import path."""
        return self._with_import_path(dict(os.environ), extra)

    def _with_import_path(
        self, env: dict[str, str], extra: dict[str, str] | None = None
    ) -> dict[str, str]:
        src = str(self.repo_root / "src")
        env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
        if extra:
            env.update(extra)
        return env

    def _probe_env(self) -> dict[str, str]:
        """Headless env for read-only probe boots (see ``process_policy``)."""
        return self._with_import_path(launch_env(visible=False))

    def _launch_env(self) -> dict[str, str]:
        """Env for a detached fallback launch: headless unless ``IMGSLI_MCP_DISPLAY``."""
        return self._with_import_path(launch_env(visible=True))

    def _preserve_log_if_live(self) -> str | None:
        """Keep the running instance's log before a boot rewrites ``log.txt``.

        The app truncates ``log.txt`` on every start, so a fallback boot wipes
        the live app's log; ``read_log`` then serves the preserved copy while a
        live instance is attached (defect 3, ``process_policy``).
        """
        if self.live.client_if_alive() is None:
            return None
        return preserve_live_log(self.artifacts_dir, source=self.log_path)

    def _run_app(
        self,
        args: list[str],
        *,
        timeout: float | None = None,
    ) -> tuple[int, str, str]:
        """Blocking headless app run (used by the read-only probe flags)."""
        self._preserve_log_if_live()
        env = self._probe_env()
        cmd = [self.python, str(self.repo_root / "src" / "__main__.py"), *args]
        try:
            proc = subprocess.run(
                cmd,
                env=env,
                cwd=str(self.repo_root),
                capture_output=True,
                text=True,
                timeout=timeout or self.timeout_s,
            )
        except subprocess.TimeoutExpired:
            raise ToolError(
                f"the app did not finish within {int(timeout or self.timeout_s)}s",
                "try a narrower request (e.g. dump_ui_layout without a tab) or "
                "raise IMGSLI_MCP_TIMEOUT in the server environment",
            )
        return proc.returncode, proc.stdout or "", proc.stderr or ""

    def _launch(self, args: list[str]) -> int:
        """Detached app launch (mutating tools) — returns the child pid."""
        self._preserve_log_if_live()
        if self._launcher is not None:
            return self._launcher(args)
        proc = subprocess.Popen(
            [self.python, str(self.repo_root / "src" / "__main__.py"), *args],
            env=self._launch_env(),
            cwd=str(self.repo_root),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return int(proc.pid)

    # -- snapshot ----------------------------------------------------------

    def snapshot(self, *, tab: str | None = None, refresh: bool = False) -> dict:
        """Headless app snapshot (cached per opened tab), or raise ``ToolError``.

        ``tab`` opens that workspace tab before the dump so its own actions
        register — the reason ``list_actions(owner_tab=...)`` can see tab
        catalogs at all (without a tab only the host actions exist).
        """
        now = time.monotonic()
        key = tab or ""
        cached = self._snaps.get(key)
        if not refresh and cached is not None and now - cached[1] < self.snapshot_ttl_s:
            return cached[0]
        if self._snapshot_runner is not None:
            try:
                data = self._snapshot_runner(tab)
            except ToolError:
                raise
            except Exception as exc:  # pragma: no cover - defensive
                raise ToolError(f"snapshot probe failed: {exc}", "run './launcher.sh install'")
        else:
            data = self._boot_snapshot(tab)
        if not isinstance(data, dict) or "actions" not in data:
            raise ToolError(
                "the app snapshot was malformed",
                "check the app log (read_log) for a startup failure",
            )
        self._snaps[key] = (data, now)
        return data

    def _boot_snapshot(self, tab: str | None) -> dict:
        name = f"app-snapshot-{tab}.json" if tab else "app-snapshot.json"
        target = self.artifacts_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.unlink(missing_ok=True)
        args = ["--open-tab", tab] if tab else []
        code, _out, err = self._run_app([*args, "--dump-app-snapshot", str(target)])
        if code != 0 or not target.is_file():
            detail = err.strip().splitlines()[-1] if err.strip() else f"exit {code}"
            raise ToolError(
                f"headless app snapshot failed ({detail})",
                "run './launcher.sh install' to build the venv, then retry",
            )
        try:
            return json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ToolError(f"could not parse the app snapshot: {exc}", "retry list_actions")

    def _invalidate_snapshot(self) -> None:
        self._snaps.clear()

    def _actions(self, tab: str | None = None) -> list[dict]:
        return list(self.snapshot(tab=tab).get("actions") or [])

    # -- live / fallback routing -------------------------------------------

    def _live_or_fallback(
        self, proxy: str, fallback: Callable[[], dict], *, mutating: bool = False, **params: Any
    ) -> dict:
        """Answer from the live app when attached, else from the Phase-1 path.

        A transport failure (``LiveUnavailable``) falls back for this call and
        parks re-attaching briefly; an app-reported failure (``LiveError``) is
        the live app's honest answer and is surfaced, not papered over.

        A *mutation* whose request already timed out on the wire is the one
        exception: the app may have applied it, so falling back would risk
        double-applying the edit — it fails with an explicit "may have
        completed" error instead (plan P2).
        """
        client = self.live.client_if_alive()
        if client is not None:
            try:
                return getattr(self.live, proxy)(client=client, **params)
            except LiveUnavailable as exc:
                if mutating and exc.timeout:
                    raise _edit_may_have_completed(exc)
                self.live.note_failure()
            except LiveError as exc:
                raise ToolError(exc.message, exc.hint)
        return fallback()

    def _preserved_log_path(self) -> Path | None:
        candidate = self.artifacts_dir / PRESERVED_LOG_NAME
        return candidate if candidate.is_file() else None

    # -- read-only tools ---------------------------------------------------

    def list_actions(self, *, query: str | None = None, owner_tab: str | None = None) -> dict:
        return self._live_or_fallback(
            "list_actions",
            lambda: self._fallback_list_actions(query=query, owner_tab=owner_tab),
            query=query,
            owner_tab=owner_tab,
        )

    def _fallback_list_actions(
        self, *, query: str | None = None, owner_tab: str | None = None
    ) -> dict:
        from . import catalog

        # A tab catalog only exists once that tab is created, so filter by a
        # tab we know how to open ⇒ boot with it open.
        boot_tab = owner_tab if owner_tab in catalog.TAB_KINDS else None
        needle = (query or "").strip().lower()
        rows = []
        for action in self._actions(boot_tab):
            if owner_tab and action.get("owner_tab") != owner_tab:
                continue
            if needle:
                haystack = " ".join(
                    str(action.get(field) or "")
                    for field in ("action_id", "label", "label_key")
                ).lower()
                if needle not in haystack:
                    continue
            rows.append(action)
        rows.sort(key=lambda row: (row.get("owner_tab") or "", row.get("action_id") or ""))
        return {
            "count": len(rows),
            "actions": [
                {
                    "action_id": row.get("action_id"),
                    "label": row.get("label"),
                    "owner_tab": row.get("owner_tab"),
                    "topic": row.get("topic"),
                    "shortcut": row.get("shortcut"),
                    "enabled": action_enabled(row),
                    "reason": action_reason(row),
                }
                for row in rows
            ],
            "source": "fallback",
        }

    def list_sessions(self) -> dict:
        return self._live_or_fallback("list_sessions", self._fallback_list_sessions)

    def _fallback_list_sessions(self) -> dict:
        sessions = list(self.snapshot().get("sessions") or [])
        return {"count": len(sessions), "sessions": sessions, "source": "fallback"}

    def get_state(self, *, path: str | None = None) -> dict:
        return self._live_or_fallback(
            "get_state", lambda: self._fallback_get_state(path=path), path=path
        )

    def _fallback_get_state(self, *, path: str | None = None) -> dict:
        state = self.snapshot().get("state") or {}
        if not path:
            return {"path": None, "state": state, "source": "fallback"}
        current: Any = state
        for part in str(path).split("."):
            if part == "":
                continue
            if isinstance(current, dict) and part in current:
                current = current[part]
            elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
                current = current[int(part)]
            else:
                raise ToolError(
                    f"no state at path {path!r}",
                    "call get_state without a path to see the available keys",
                )
        return {"path": path, "state": current, "source": "fallback"}

    def get_canvas_scene(self, *, tab: str | None = None) -> dict:
        """The live canvas scene (panes/dividers/loupes/transform) — read-only."""
        return self._live_only(
            "get_canvas_scene", self._scene_need_live(), mutating=False, tab=tab
        )

    def read_log(self, *, n: int = 200, level: str | None = None) -> dict:
        client = self.live.client_if_alive()
        if client is not None:
            preserved = self._preserved_log_path()
            if preserved is not None:
                # defect 3: a fallback boot rewrote log.txt, so the copy taken
                # just before it is the running instance's log — serve that.
                return self._read_log_file(preserved, n=n, level=level)
            try:
                return self.live.read_log(client=client, n=n, level=level)
            except LiveUnavailable:
                self.live.note_failure()
            except LiveError as exc:
                raise ToolError(exc.message, exc.hint)
        return self._read_log_file(self.log_path, n=n, level=level)

    def _read_log_file(self, path: Path, *, n: int, level: str | None) -> dict:
        if not path.is_file():
            raise ToolError(
                f"no log file at {path}",
                "start the app once (./launcher.sh run) so it writes a log",
            )
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as exc:
            raise ToolError(f"cannot read the log: {exc}", "check file permissions")
        threshold = _LEVELS.index(level) if level in _LEVELS else None
        selected = []
        for index, line in enumerate(lines):
            severity = _read_level(line)
            if threshold is not None and severity not in _LEVELS:
                continue
            if threshold is not None and _LEVELS.index(severity) < threshold:
                continue
            selected.append({"n": index + 1, "level": severity, "text": line})
        tail = selected[-int(n) :] if n else selected
        return {
            "path": str(path),
            "total_lines": len(lines),
            "returned": len(tail),
            "lines": tail,
            "source": "fallback",
        }

    def query_trace(self, *, filter: str | None = None, n: int = 100) -> dict:
        return self._live_or_fallback(
            "query_trace", lambda: self._fallback_query_trace(filter=filter, n=n), filter=filter, n=n
        )

    def _fallback_query_trace(self, *, filter: str | None = None, n: int = 100) -> dict:
        path = self.trace_path
        if not path.is_file():
            raise ToolError(
                f"no tracer file at {path}",
                "run './launcher.sh run --debug' (IMGSLI_TRACE=1) to record a chain first",
            )
        needle = (filter or "").lower()
        records: list[dict] = []
        total = 0
        try:
            handle = path.open("r", encoding="utf-8", errors="replace")
        except OSError as exc:
            raise ToolError(f"cannot read the tracer file: {exc}", "check file permissions")
        with handle:
            for index, line in enumerate(handle):
                line = line.strip()
                if not line:
                    continue
                if needle and needle not in line.lower():
                    continue
                total += 1
                try:
                    record = json.loads(line)
                except ValueError:
                    record = {"raw": line}
                if isinstance(record, dict):
                    record.setdefault("_line", index + 1)
                    records.append(record)
        newest = list(reversed(records))[: int(n)] if n else []
        return {
            "path": str(path),
            "total_records": total,
            "returned": len(newest),
            "records": newest,
            "source": "fallback",
        }

    def dump_ui_layout(self, *, tab: str | None = None, out: str | None = None) -> dict:
        return self._live_or_fallback(
            "dump_ui_layout",
            lambda: self._fallback_dump_ui_layout(tab=tab, out=out),
            tab=tab,
            out=out,
        )

    def _fallback_dump_ui_layout(self, *, tab: str | None = None, out: str | None = None) -> dict:
        if out:
            target = Path(out).expanduser()
        else:
            name = f"ui-layout-{tab}.json" if tab else "ui-layout.json"
            target = self.artifacts_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.unlink(missing_ok=True)
        args = ["--dump-ui-layout", str(target)]
        if tab:
            args = ["--open-tab", tab, *args]
        code, _stdout, err = self._run_app(args)
        if code != 0 or not target.is_file():
            detail = err.strip().splitlines()[-1] if err.strip() else f"exit {code}"
            raise ToolError(
                f"widget-tree dump failed ({detail})",
                "retry without tab, or check the app log (read_log)",
            )
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ToolError(f"could not parse the layout dump: {exc}", "retry dump_ui_layout")
        windows = data.get("windows") or []
        nodes = sum(_count_nodes(win) for win in windows if isinstance(win, dict))
        return {
            "path": str(target),
            "tab": tab,
            "windows": len(windows),
            "node_count": nodes,
            "source": "fallback",
        }

    def list_surfaces(self) -> dict:
        return self._live_or_fallback("list_surfaces", self._fallback_list_surfaces)

    def _fallback_list_surfaces(self) -> dict:
        surfaces = self._capture_surfaces()
        rows = [
            {
                "name": name,
                "description": data.get("description", ""),
                "isolated": bool(data.get("isolated")),
                # Devtool demo surfaces are headless fallbacks: the capture
                # devtool can render them, the live app did not advertise them
                # and no live window exists to grab.
                "live": False,
                "capturable": False,
            }
            for name, data in surfaces.items()
        ]
        rows.sort(key=lambda row: row["name"])
        return {"count": len(rows), "surfaces": rows, "source": "fallback"}

    def _capture_surfaces(self) -> dict[str, dict]:
        try:
            src = str(self.repo_root / "src")
            if src not in sys.path:
                sys.path.insert(0, src)
            from devtools.capture_surface import SURFACES

            return {
                name: {"description": surface.description, "isolated": surface.isolated}
                for name, surface in SURFACES.items()
            }
        except Exception as exc:
            raise ToolError(
                f"cannot enumerate capture surfaces: {exc}",
                "ensure PySide6 is installed (./launcher.sh install)",
            )

    # -- mutating tools ----------------------------------------------------

    def open_tab(self, *, tab: str) -> dict:
        return self._live_or_fallback(
            "open_tab", lambda: self._fallback_open_tab(tab=tab), mutating=True, tab=tab
        )

    def _fallback_open_tab(self, *, tab: str) -> dict:
        from . import catalog

        if tab not in catalog.TAB_KINDS:
            raise ToolError(
                f"unknown tab {tab!r}",
                "use one of: " + ", ".join(catalog.TAB_KINDS),
            )
        existing = self.processes.live_pid(tab)
        if existing is not None:
            return {
                "launched": False,
                "pid": existing,
                "tab": tab,
                "reused": True,
                "source": "fallback",
            }
        pid = self._launch(["--open-tab", tab])
        self.processes.adopt(tab, pid)
        return {"launched": True, "pid": pid, "tab": tab, "source": "fallback"}

    def run_action(
        self,
        *,
        action_id: str,
        params: dict | None = None,
        expect: dict | None = None,
        tab: str | None = None,
    ) -> dict:
        return self._live_or_fallback(
            "run_action",
            lambda: self._fallback_run_action(
                action_id=action_id, params=params, expect=expect, tab=tab
            ),
            mutating=True,
            action_id=action_id,
            params=params,
            expect=expect,
            tab=tab,
        )

    def set_scene_commands(
        self,
        *,
        commands: list[dict],
        verify: bool = True,
        tab: str | None = None,
    ) -> dict:
        """Set a canvas scene by command (live-only: the scene exists in the app)."""
        return self._live_only(
            "set_scene_commands",
            self._scene_need_live(),
            mutating=True,
            commands=commands,
            verify=bool(verify),
            tab=tab,
        )

    def _fallback_run_action(
        self,
        *,
        action_id: str,
        params: dict | None = None,
        expect: dict | None = None,
        tab: str | None = None,
    ) -> dict:
        from . import catalog

        if params is not None or expect is not None:
            # No headless analogue: a scene command changes a rendered scene and
            # is verified by re-reading it — both need the running app.
            raise ToolError(
                f"{action_id!r} was given params but no live instance is attached",
                "scene commands are live-only (see set_scene_commands); "
                "run one Find Action without params, or start the app with the "
                "control socket enabled",
            )

        # Tab-scoped ids (``image_compare.*``) only exist once the tab is
        # created; infer the tab from the id so validation can succeed.
        boot_tab = tab
        if boot_tab is None:
            prefix = action_id.split(".", 1)[0]
            if prefix in catalog.TAB_KINDS:
                boot_tab = prefix
        known = {row.get("action_id") for row in self._actions(boot_tab)}
        if action_id not in known:
            close = difflib.get_close_matches(action_id, sorted(known), n=3, cutoff=0.5)
            hint = "call list_actions to see valid ids"
            if close:
                hint = "did you mean: " + ", ".join(close) + "? (" + hint + ")"
            raise ToolError(f"{action_id!r} is not a registered Find Action", hint)
        args = ["--run-action", action_id]
        if boot_tab:
            args = ["--open-tab", boot_tab, *args]
        pid = self._launch(args)
        if boot_tab:
            self.processes.adopt(boot_tab, pid)
        return {
            "launched": True,
            "pid": pid,
            "action_id": action_id,
            "tab": boot_tab,
            "source": "fallback",
        }

    def open_folder(
        self,
        *,
        path: str,
        tab: str | None = None,
        slot: int | None = None,
        side: str | None = None,
    ) -> dict:
        return self._live_or_fallback(
            "open_folder",
            lambda: self._fallback_open_folder(path=path, tab=tab),
            mutating=True,
            path=path,
            tab=tab,
            slot=slot,
            side=side,
        )

    def _fallback_open_folder(self, *, path: str, tab: str | None = None) -> dict:
        target = Path(path).expanduser()
        if not target.is_dir():
            raise ToolError(
                f"{target} is not an existing directory",
                "pass an absolute (or ~-prefixed) path to a folder of images",
            )
        # A booted process has no control channel to inject images through,
        # so the folder is never routed here -- 'routed': false stays the
        # honest answer, with the requested tab opened so a human can drop
        # the folder on it.
        pid = self._launch(["--open-tab", str(tab or "image_gallery")])
        self.processes.adopt(str(tab or "image_gallery"), pid)
        return {
            "launched": True,
            "pid": pid,
            "path": str(target),
            "routed": False,
            "tab": str(tab or "image_gallery"),
            "source": "fallback",
        }

    def open_file(
        self,
        *,
        path: str,
        tab: str | None = None,
        slot: int | None = None,
        side: str | None = None,
    ) -> dict:
        return self._live_or_fallback(
            "open_file",
            lambda: self._fallback_open_file(path=path),
            mutating=True,
            path=path,
            tab=tab,
            slot=slot,
            side=side,
        )

    def _fallback_open_file(self, *, path: str) -> dict:
        """Validate the file, then refuse: routing needs a running tab.

        A headless boot has no control channel to hand a file to (the same
        reason ``open_folder`` reports ``routed: false``), so answering
        "opened" here would be a lie. The path is validated first, so bad input
        fails identically on both paths. A ``slot``/``side`` hint is accepted by
        the live path only and never fabricates a receiver here.
        """
        target = Path(path).expanduser()
        if not target.is_file():
            raise ToolError(
                f"{target} is not an existing file",
                "pass an absolute (or ~-prefixed) path to an image file",
            )
        raise ToolError(
            "no live instance; open_file routes a file into a running tab",
            "start the app with the control socket enabled (see docs/dev/MCP.md), then retry",
        )

    def open_properties(self, *, path: str) -> dict:
        return self._live_or_fallback(
            "open_properties",
            lambda: self._fallback_open_properties(path=path),
            mutating=True,
            path=path,
        )

    def _fallback_open_properties(self, *, path: str) -> dict:
        """Validate the file, then refuse: the dialog lives in the running app."""
        target = Path(path).expanduser()
        if not target.is_file():
            raise ToolError(
                f"{target} is not an existing file",
                "pass an absolute (or ~-prefixed) path to an existing image",
            )
        raise ToolError(
            "no live instance; the image-properties dialog needs a running app",
            "start the app with the control socket enabled (see docs/dev/MCP.md), then retry",
        )

    def set_theme(self, *, theme: str) -> dict:
        return self._live_or_fallback(
            "set_theme",
            lambda: self._fallback_persist("theme", theme, "theme"),
            mutating=True,
            theme=theme,
        )

    def set_language(self, *, language: str) -> dict:
        return self._live_or_fallback(
            "set_language",
            lambda: self._fallback_persist("language", language, "language"),
            mutating=True,
            language=language,
        )

    def set_setting(self, *, key: str, value: str) -> dict:
        return self._live_or_fallback(
            "set_setting",
            lambda: self._fallback_set_setting(key=key, value=value),
            mutating=True,
            key=key,
            value=value,
        )

    def _fallback_set_setting(self, *, key: str, value: str) -> dict:
        """Persist one whitelisted scalar for the next start — no live store.

        The whitelist and the value vocabulary are re-validated here (a client
        that skips the live path must not reach a wider write surface), and
        ``previous`` is ``null``: nothing in this process holds the current
        value, and a plausible default would be an invention.
        """
        from . import catalog

        if key in catalog.DEDICATED_SETTING_VERBS:
            verb = catalog.DEDICATED_SETTING_VERBS[key]
            raise ToolError(
                f"{key!r} has its own verb — set_setting does not write it",
                f"call {verb} instead; set_setting writes: "
                + ", ".join(catalog.SETTING_WHITELIST),
            )
        if key not in catalog.SETTING_WHITELIST:
            raise ToolError(
                f"{key!r} is not a settable key",
                "settable keys: "
                + ", ".join(catalog.SETTING_WHITELIST)
                + " (theme/language use set_theme/set_language)",
            )
        value = str(value).strip()
        if key == "rhi_backend":
            value = value.lower()
            if value not in catalog.RHI_BACKENDS:
                raise ToolError(
                    f"unknown rhi_backend {value!r}",
                    "use one of: " + ", ".join(catalog.RHI_BACKENDS),
                )
        try:
            if self._settings_writer is not None:
                self._settings_writer(key, value)
            else:
                self._write_setting(key, value)
        except Exception as exc:
            raise ToolError(
                f"could not persist {key}={value!r}: {exc}",
                "check that the app config directory is writable",
            )
        self._invalidate_snapshot()
        return {
            "key": key,
            "value": value,
            "applied": False,
            "persisted": True,
            "previous": None,
            "source": "fallback",
        }

    def press_keys(self, *, keys: str, target: str | None = None) -> dict:
        """Inject keyboard input into the live app — live-only, never faked.

        ``target`` (an element id) aims the keys at that widget: the only way
        a canvas -- not in the window's focus chain -- receives its own
        zoom/pan shortcuts. There is no headless analogue: without a running
        instance this answers an honest error instead of simulating the keys.
        An instance that dies *under* the keys is reported as a death (with the
        request that was in flight), never as a missing instance.
        """
        client = self.live.client_if_alive()
        if client is None:
            raise self._missing_instance(self._keys_need_live())
        try:
            return self.live.press_keys(client=client, keys=keys, target=target)
        except LiveUnavailable as exc:
            self.live.note_failure()
            raise self._transport_error(exc, self._keys_need_live())
        except LiveError as exc:
            raise ToolError(exc.message, exc.hint)

    @staticmethod
    def _keys_need_live() -> ToolError:
        return ToolError(
            "no live instance; keyboard input needs a running app",
            "start the app with the control socket enabled (see docs/dev/MCP.md), then retry",
        )

    # -- transport failures -------------------------------------------------

    def _missing_instance(self, error: ToolError) -> ToolError:
        """*error*, extended with the app's own death evidence when there is any.

        "No live instance" describes an app that was never started; it is the
        wrong answer for one that died a second ago. The app records the request
        it is handling, so a leftover note lets this answer say which happened,
        and when it happened.
        """
        evidence = self.live.death_evidence()
        if not evidence:
            return error
        return ToolError(
            f"{error.message} — {evidence_sentence(evidence)}", error.hint
        )

    def _death_error(self, exc: LiveUnavailable) -> ToolError:
        """A request that died on the wire: name it, and the process if possible.

        The exception already carries the method, the redacted request digest
        and the process report (``live.LiveClient._explain_transport``). Nothing
        is retried and nothing is faked: the app may or may not have applied the
        request before dying, so the hint steers to a re-read.
        """
        if exc.app_alive:
            return ToolError(
                exc.message,
                "the app's process is still running — the control channel was "
                "interrupted; retry once it re-attaches, and re-read state before "
                "repeating the request",
            )
        return ToolError(
            exc.message,
            "the app is no longer answering — restart it with the control socket "
            "enabled (see docs/dev/MCP.md), then re-read state instead of assuming "
            "the request did nothing",
        )

    def _transport_error(
        self, exc: LiveUnavailable, fallback: ToolError, *, mutating: bool = True
    ) -> ToolError:
        """Map a live transport failure to the honest answer for this tool.

        Four distinguishable cases (plan P2 kept intact):

        * timeout, mutation → the request was sent and may have landed;
        * timeout, read → the app is slow; never "no live instance";
        * sent, then the socket closed → the app died under the request;
        * not sent → the instance is absent; keep *fallback* (which may name a
          recorded death from :meth:`_missing_instance`).
        """
        if exc.timeout:
            if mutating:
                return _edit_may_have_completed(exc)
            return ToolError(
                exc.message, "the app did not answer in time; retry once it responds"
            )
        if exc.sent:
            return self._death_error(exc)
        return self._missing_instance(fallback)

    def _live_only(self, proxy: str, error: ToolError, *, mutating: bool = True, **params: Any) -> dict:
        """Proxy a tool with no headless analogue — live-only, never faked.

        Follows the ``press_keys`` pattern: a missing instance (or a transport
        fault mid-call) answers ``error`` honestly instead of simulating the
        action; an app-reported failure keeps the app's own message and hint.
        A mutation's ``timeout`` is the exception — the request was on the wire,
        so the edit may have landed and is reported as such (plan P2); a read
        (``mutating=False``) keeps the plain honest error. A mid-call death is
        reported as a death either way (``_transport_error``).
        """
        client = self.live.client_if_alive()
        if client is None:
            raise self._missing_instance(error)
        try:
            return getattr(self.live, proxy)(client=client, **params)
        except LiveUnavailable as exc:
            self.live.note_failure()
            raise self._transport_error(exc, error, mutating=mutating)
        except LiveError as exc:
            raise ToolError(exc.message, exc.hint)

    @staticmethod
    def _scene_need_live() -> ToolError:
        return ToolError(
            "no live instance; the canvas scene exists only in the running app",
            "start the app with the control socket enabled (see docs/dev/MCP.md), then retry",
        )

    @staticmethod
    def _elements_need_live() -> ToolError:
        return ToolError(
            "no live instance; element targeting needs a running app",
            "start the app with the control socket enabled (see docs/dev/MCP.md), then retry",
        )

    # -- element targeting (live-only) --------------------------------------

    def ui_elements(
        self,
        *,
        scope: str | None = None,
        include_disabled: bool | None = None,
        role: str | None = None,
        label: str | None = None,
        properties: dict | None = None,
        limit: int | None = None,
    ) -> dict:
        return self._live_only(
            "ui_elements",
            self._elements_need_live(),
            mutating=False,
            scope=scope,
            include_disabled=include_disabled,
            role=role,
            label=label,
            properties=properties,
            limit=limit,
        )

    def ui_click(self, *, id: str, button: str | None = None, count: int | None = None) -> dict:
        return self._live_only(
            "ui_click", self._elements_need_live(), id=id, button=button, count=count
        )

    def ui_hover(self, *, id: str) -> dict:
        return self._live_only("ui_hover", self._elements_need_live(), id=id)

    def ui_focus(self, *, id: str) -> dict:
        return self._live_only("ui_focus", self._elements_need_live(), id=id)

    def ui_wheel(
        self,
        *,
        id: str,
        delta: int = 120,
        phase: str = "none",
        count: int = 1,
        raw: bool = False,
        ctrl: bool = False,
        shift: bool = False,
        alt: bool = False,
    ) -> dict:
        """Wheel one element — live-only, never faked.

        The catalog declared ``ui_wheel`` without a backend method, so the tool
        answered "has no handler" through MCP while working over the raw socket
        (catalog/backend mismatch is a server bug).
        """
        return self._live_only(
            "ui_wheel",
            self._elements_need_live(),
            id=id,
            delta=delta,
            phase=phase,
            count=count,
            raw=raw,
            ctrl=ctrl,
            shift=shift,
            alt=alt,
        )

    def ui_press(
        self, *, id: str, hold_ms: int | None = None, release: bool | None = None
    ) -> dict:
        """Press one element (optionally holding it) — live-only, never faked.

        No element exists without a running window, so the fallback is the
        named "needs a running app" refusal rather than a simulated press.
        """
        return self._live_or_fallback(
            "ui_press",
            self._refuse_press,
            mutating=True,
            id=id,
            hold_ms=hold_ms,
            release=release,
        )

    @staticmethod
    def _refuse_press() -> dict:
        """The honest fallback: there is nothing to press without a window."""
        raise ToolError(
            "no live instance; pressing an element needs a running app",
            "start the app with the control socket enabled (see docs/dev/MCP.md), then retry",
        )

    # -- keyboard navigation (live-only) -------------------------------------

    def ui_nav_state(self, *, traces: int | None = None) -> dict:
        """The live navigation model — sections, focus, overlays, recent traces (read)."""
        return self._live_only(
            "ui_nav_state", self._nav_need_live(), mutating=False, traces=traces
        )

    def nav_key(self, *, keys: str, anchor: str | None = None) -> dict:
        """Deliver keys through the app's own navigation (see MCP.md)."""
        return self._live_only(
            "nav_key", self._nav_need_live(), keys=keys, anchor=anchor
        )

    def nav_hit_test(self, *, point: Any) -> dict:
        """Canonical hit-test for one global point — read-only, live-only."""
        return self._live_only(
            "nav_hit_test", self._nav_need_live(), mutating=False, point=point
        )

    @staticmethod
    def _nav_need_live() -> ToolError:
        return ToolError(
            "no live instance; keyboard navigation needs a running app",
            "start the app with the control socket enabled (see docs/dev/MCP.md), then retry",
        )

    @staticmethod
    def _jobs_need_live() -> ToolError:
        return ToolError(
            "no live instance; job state needs a running app",
            "start the app with the control socket enabled (see docs/dev/MCP.md), then retry",
        )

    # -- batches -----------------------------------------------------------

    def ui_batch(
        self,
        *,
        actions: list[dict],
        stop_on_error: bool = True,
        settle_ms: int = 0,
    ) -> dict:
        """Run an ordered list of already-exposed tools as ONE call.

        Why a batch exists: an agent building a stand paid one round trip and
        one context turn per click. The batch is a loop over published verbs,
        not a second dispatch surface — every item goes through the same bound
        method the single tool uses, so live/fallback routing, argument
        validation and error shapes stay in one place (``BATCH_TOOLS`` is the
        explicit whitelist; ``ui_batch`` is not in it, so nesting is refused).

        Semantics are those of a script, not a transaction: items run in
        order, earlier items stay applied when a later one fails (there is no
        rollback and no undo), and the per-item results say exactly what ran.
        ``stop_on_error`` (default) stops at the first failure; ``false`` runs
        the rest and reports every failure. ``settle_ms`` pauses between items
        for animations — the accumulated budget is capped so one call cannot
        occupy the request channel for minutes.
        """
        if not isinstance(actions, list) or not actions:
            raise ToolError(
                "ui_batch needs a non-empty actions list",
                "pass [{tool, arguments}, ...]; see the ui_batch schema",
            )
        if len(actions) > MAX_BATCH_ACTIONS:
            raise ToolError(
                f"ui_batch accepts at most {MAX_BATCH_ACTIONS} actions per call",
                f"split into ceil({len(actions)} / {MAX_BATCH_ACTIONS}) calls",
            )
        if not isinstance(settle_ms, int) or isinstance(settle_ms, bool):
            raise ToolError("ui_batch settle_ms must be an integer", "omit it or pass milliseconds")
        if settle_ms < 0 or settle_ms > MAX_BATCH_SETTLE_MS:
            raise ToolError(
                f"ui_batch settle_ms must be 0..{MAX_BATCH_SETTLE_MS}",
                "prefer wait_for inside the batch when the expectation is observable",
            )
        planned_settle = settle_ms * max(0, len(actions) - 1)
        if planned_settle > MAX_BATCH_SETTLE_TOTAL_MS:
            raise ToolError(
                f"ui_batch would sleep {planned_settle} ms in one call "
                f"(cap {MAX_BATCH_SETTLE_TOTAL_MS} ms)",
                "lower settle_ms, split the batch, or use wait_for for the one expectation that matters",
            )

        results: list[dict] = []
        first_error: dict | None = None
        for index, item in enumerate(actions):
            row: dict = {"index": index, "tool": "", "ok": False, "result": None, "error": None}
            results.append(row)
            tool = item.get("tool") if isinstance(item, dict) else None
            row["tool"] = str(tool or "")

            def fail(kind: str, message: str, hint: str | None = None) -> dict:
                error = {
                    "index": index,
                    "tool": row["tool"],
                    "kind": kind,
                    "message": message,
                    "hint": hint,
                }
                row["error"] = error
                return error

            if not isinstance(item, dict):
                error = fail(
                    "invalid_item",
                    f"batch item {index} is not an object",
                    "each item is {tool, arguments}",
                )
            elif tool not in BATCH_TOOLS:
                error = fail(
                    "invalid_item",
                    f"unknown batch tool {tool!r}",
                    f"allowed: {', '.join(sorted(BATCH_TOOLS))}",
                )
            else:
                args = item.get("arguments")
                if args is None:
                    args = {}
                required, allowed = BATCH_TOOLS[tool]
                if not isinstance(args, dict):
                    error = fail(
                        "invalid_item",
                        f"{tool} arguments must be an object",
                        f"pass the same object the tool takes alone; allowed keys: {', '.join(sorted(allowed))}",
                    )
                elif missing := sorted(required - set(args)):
                    error = fail(
                        "invalid_item",
                        f"{tool} is missing required argument(s): {', '.join(missing)}",
                        f"allowed keys: {', '.join(sorted(allowed))}",
                    )
                elif unknown := sorted(set(args) - allowed):
                    error = fail(
                        "invalid_item",
                        f"{tool} does not take: {', '.join(unknown)}",
                        f"allowed keys: {', '.join(sorted(allowed))}",
                    )
                else:
                    try:
                        result = getattr(self, tool)(**args)
                    except ToolError as exc:
                        error = fail("tool_error", exc.message, exc.hint)
                    except Exception as exc:  # noqa: BLE001 - reported, never re-raised
                        error = fail(
                            "crashed",
                            f"{type(exc).__name__}: {exc}",
                            "report a server bug",
                        )
                    else:
                        row["ok"] = True
                        row["result"] = result
                        if settle_ms and index < len(actions) - 1:
                            time.sleep(settle_ms / 1000.0)
                        continue

            if first_error is None:
                first_error = error
            if stop_on_error:
                break

        ok_count = sum(1 for row in results if row["ok"])
        sources = {
            row["result"].get("source")
            for row in results
            if row["ok"] and isinstance(row["result"], dict)
        }
        sources.discard(None)
        source = next(iter(sources)) if len(sources) == 1 else ("mixed" if sources else None)
        return {
            "ok": first_error is None,
            "count": len(results),
            "ok_count": ok_count,
            "results": results,
            "stopped_at": first_error["index"] if first_error is not None else None,
            "error": first_error,
            "settle_ms": settle_ms,
            "source": source,
        }

    # -- long work (live-only) ----------------------------------------------

    def jobs_list(self) -> dict:
        """Read in-flight long passes from the running app — live-only.

        The headless fallback has no running passes, so an empty list there
        would read as "nothing is running" while the user's app is busy; it
        answers an honest error instead (like the element tools).
        """
        return self._live_only("jobs_list", self._jobs_need_live(), mutating=False)

    def jobs_cancel(self, *, id: str) -> dict:
        """Cancel one running job by id — the real cancel, or a named refusal."""
        return self._live_only("jobs_cancel", self._jobs_need_live(), id=id)

    # -- waiting for an asynchronous expectation (live-only) -----------------

    def wait_for(
        self,
        *,
        timeout_ms: int | None = None,
        poll_ms: int | None = None,
        element: str | None = None,
        role: str | None = None,
        label: str | None = None,
        job_settled: bool | None = None,
        job_kind: str | None = None,
    ) -> dict:
        """Wait for one asynchronous expectation, returning the last state.

        The single-call replacement for hand-written "poll ui_elements /
        jobs_list until ..." loops. It observes only what the live-only read
        tools already observe — ``ui_elements`` (the same inventory the
        ``ui_*`` tools resolve ids against) and ``jobs_list`` — so it mutates
        nothing and invents neither a second resolver nor a second job view.

        Exactly one selector is required: ``element``, ``role``+``label``, or
        ``job_settled``. The predicate is evaluated on every observation,
        including the first and the one at the deadline. A miss is a *normal*
        result (``ok: false, reason: "timeout"``) carrying the last observed
        row, never a tool error, so the caller can read why without a second
        call. Sleeps are clamped to the remaining budget.
        """
        predicate = self._wait_predicate(
            element=element,
            role=role,
            label=label,
            job_settled=job_settled,
            job_kind=job_kind,
        )
        timeout = self._wait_timeout(timeout_ms)
        interval = self._wait_poll(poll_ms)
        client = self.live.client_if_alive()
        if client is None:
            raise self._missing_instance(self._wait_need_live())
        start = time.monotonic()
        deadline = start + timeout / 1000.0
        while True:
            try:
                observed, matched, seen = self._wait_observe(client, predicate)
            except LiveUnavailable as exc:
                self.live.note_failure()
                raise self._transport_error(
                    exc, self._wait_need_live(), mutating=False
                )
            except LiveError as exc:
                raise ToolError(exc.message, exc.hint)
            if matched:
                return {
                    "ok": True,
                    "reason": None,
                    "waited_ms": self._elapsed_ms(start),
                    "predicate": predicate,
                    "observed": observed,
                    "hint": None,
                    "source": "live",
                }
            now = time.monotonic()
            if now >= deadline:
                return {
                    "ok": False,
                    "reason": "timeout",
                    "waited_ms": max(self._elapsed_ms(start), timeout),
                    "predicate": predicate,
                    "observed": observed,
                    "hint": self._wait_timeout_hint(predicate, observed, seen),
                    "source": "live",
                }
            time.sleep(min(interval / 1000.0, deadline - now))

    @staticmethod
    def _elapsed_ms(start: float) -> int:
        # Round up: ``waited_ms`` must cover every observation it reports, and
        # a truncated millisecond would understate the window a caller sees.
        return int(math.ceil((time.monotonic() - start) * 1000))

    @staticmethod
    def _wait_timeout(value: int | None) -> int:
        if value is None:
            return DEFAULT_WAIT_TIMEOUT_MS
        if isinstance(value, bool) or not isinstance(value, int):
            raise ToolError(
                "wait_for timeout_ms must be an integer",
                "pass a millisecond budget, e.g. 5000",
            )
        if value < 1:
            raise ToolError("wait_for timeout_ms must be >= 1", "pass a positive millisecond budget")
        if value > MAX_WAIT_TIMEOUT_MS:
            raise ToolError(
                f"wait_for timeout_ms must be <= {MAX_WAIT_TIMEOUT_MS}",
                "split longer waits into several calls (or raise the cap deliberately)",
            )
        return value

    @staticmethod
    def _wait_poll(value: int | None) -> int:
        if value is None:
            return DEFAULT_WAIT_POLL_MS
        if isinstance(value, bool) or not isinstance(value, int) or value < MIN_WAIT_POLL_MS:
            raise ToolError(
                f"wait_for poll_ms must be an integer >= {MIN_WAIT_POLL_MS}",
                "keep the default 100 ms unless finer polling is genuinely needed",
            )
        return value

    @staticmethod
    def _wait_predicate(
        *,
        element: str | None,
        role: str | None,
        label: str | None,
        job_settled: bool | None,
        job_kind: str | None,
    ) -> dict:
        from . import catalog

        if job_settled is not None and not isinstance(job_settled, bool):
            raise ToolError(
                "wait_for job_settled must be a boolean",
                "pass true, or omit it and use element/role+label",
            )
        if job_settled is False:
            raise ToolError(
                "wait_for job_settled must be true",
                "false would wait for a job to start, which no selector describes",
            )
        if job_kind is not None and job_settled is None:
            raise ToolError(
                "wait_for job_kind only applies with job_settled=true",
                "either add job_settled=true or drop job_kind",
            )
        if job_kind is not None and job_kind not in catalog.JOB_KINDS:
            raise ToolError(
                f"wait_for job_kind must be one of: {', '.join(catalog.JOB_KINDS)}",
                "read jobs_list to see the kinds currently in flight",
            )
        if (role is None) != (label is None):
            raise ToolError(
                "wait_for role and label must be passed together",
                "both are exact matches against ui_elements rows",
            )
        if element is not None and (not isinstance(element, str) or not element.strip()):
            raise ToolError(
                "wait_for element must be a non-empty element id",
                "call ui_elements and pass one of the returned ids verbatim",
            )
        selected = [
            name
            for name, chosen in (
                ("element", element is not None),
                ("role_label", role is not None or label is not None),
                ("job_settled", job_settled is True),
            )
            if chosen
        ]
        if len(selected) != 1:
            raise ToolError(
                "wait_for needs exactly one predicate selector "
                "(element | role+label | job_settled)",
                "pass one of: element=<id>, role=<role> with label=<label>, or "
                "job_settled=true",
            )
        return {
            "selector": selected[0],
            "element": element,
            "role": role,
            "label": label,
            "job_kind": job_kind,
        }

    def _wait_observe(
        self, client: Any, predicate: dict
    ) -> tuple[Any, bool, list[str]]:
        """One observation: ``(observed row(s), predicate held, seen ids)``."""
        selector = predicate["selector"]
        if selector == "job_settled":
            listing = self.live.jobs_list(client=client)
            rows = [row for row in listing.get("jobs") or [] if isinstance(row, dict)]
            kind = predicate.get("job_kind")
            if kind:
                rows = [row for row in rows if row.get("kind") == kind]
            # ``jobs_list`` only lists non-idle passes, so "no row" is exactly
            # "settled" — no invented percentage or second job view.
            return rows, not rows, []
        inventory = self.live.ui_elements(client=client, include_disabled=True)
        rows = [row for row in inventory.get("elements") or [] if isinstance(row, dict)]
        seen = [str(row.get("id")) for row in rows if row.get("id") is not None]
        if selector == "element":
            row = next(
                (candidate for candidate in rows if candidate.get("id") == predicate["element"]),
                None,
            )
            ready = row is not None and bool(row.get("visible")) and bool(row.get("enabled"))
            return row, ready, seen
        matches = [
            row
            for row in rows
            if row.get("role") == predicate["role"] and row.get("label") == predicate["label"]
        ]
        return (matches[-1] if matches else None), bool(matches), seen

    @staticmethod
    def _wait_timeout_hint(predicate: dict, observed: Any, seen: list[str]) -> str:
        if predicate["selector"] == "element":
            if isinstance(observed, dict):
                return (
                    "the element is present but visible="
                    f"{str(bool(observed.get('visible'))).lower()} and enabled="
                    f"{str(bool(observed.get('enabled'))).lower()}; wait for the "
                    "state change that shows/enables it, then call wait_for again"
                )
            close = difflib.get_close_matches(
                str(predicate["element"]), seen, n=3, cutoff=0.5
            )
            hint = "call ui_elements to list the current ids and pass one verbatim"
            if close:
                hint = "did you mean: " + ", ".join(close) + "? (" + hint + ")"
            return hint
        if predicate["selector"] == "role_label":
            return (
                "no element with role "
                f"{predicate['role']!r} and label {predicate['label']!r} was seen; "
                "call ui_elements to list the current role/label pairs"
            )
        kind = predicate.get("job_kind")
        scope = f" of kind {kind!r}" if kind else ""
        return (
            f"a job{scope} was still listed as running/paused; call jobs_list for "
            "its progress, or jobs_cancel where a safe cancel exists"
        )

    @staticmethod
    def _wait_need_live() -> ToolError:
        return ToolError(
            "no live instance; waiting for app state needs a running app",
            "start the app with the control socket enabled (see docs/dev/MCP.md), then retry",
        )

    def _fallback_persist(self, key: str, value: str, label: str) -> dict:
        try:
            if self._settings_writer is not None:
                self._settings_writer(key, value)
            else:
                self._write_setting(key, value)
        except Exception as exc:
            raise ToolError(
                f"could not persist {label}={value!r}: {exc}",
                "check that the app config directory is writable",
            )
        self._invalidate_snapshot()
        return {
            label: value,
            "persisted": True,
            "applies_on": "next app start",
            "source": "fallback",
        }

    def _write_setting(self, key: str, value: str) -> None:
        """Persist one scalar via the app's own QSettings scope (org/app keys)."""
        script = (
            "import sys\n"
            "from PySide6.QtCore import QSettings\n"
            f"settings = QSettings({APP_NAME!r}, {APP_NAME!r})\n"
            "settings.setValue(sys.argv[1], sys.argv[2])\n"
            "settings.sync()\n"
        )
        subprocess.run(
            [self.python, "-c", script, key, str(value)],
            env=self._app_env(),
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )

    # -- capture -----------------------------------------------------------

    def capture_surface(
        self, *, surface: str | None = None, theme: str | None = None, out: str | None = None
    ) -> dict:
        return self._live_or_fallback(
            "capture_surface",
            lambda: self._fallback_capture_surface(surface=surface, theme=theme, out=out),
            mutating=True,
            surface=surface,
            theme=theme,
            out=out,
        )

    def _fallback_capture_surface(
        self, *, surface: str | None = None, theme: str | None = None, out: str | None = None
    ) -> dict:
        """Headless devtool capture — the only path that needs a surface name.

        Omitting ``surface`` is a live-active-window request, so with no live
        instance there is nothing to grab: refuse and name the missing piece
        rather than capturing some other surface the caller did not ask for.
        """
        if not surface:
            raise ToolError(
                "surface is required when no live instance is attached",
                "omit 'surface' only to capture a live active window; otherwise pass a "
                "list_surfaces name (or start the app to attach)",
            )
        surfaces = self._capture_surfaces()
        if surface not in surfaces:
            close = difflib.get_close_matches(surface, sorted(surfaces), n=3, cutoff=0.5)
            hint = "call list_surfaces to see valid names"
            if close:
                hint = "did you mean: " + ", ".join(close) + "? (" + hint + ")"
            raise ToolError(f"unknown surface {surface!r}", hint)
        chosen_theme = theme or "dark"
        out_dir = Path(out).expanduser() if out else self.artifacts_dir / "captures"
        out_dir.mkdir(parents=True, exist_ok=True)
        # The devtool boots a real app (which truncates log.txt): keep the
        # running instance's log first (defect 3).
        self._preserve_log_if_live()
        cmd = [
            self.python,
            str(self.repo_root / "src" / "devtools" / "capture_surface.py"),
            surface,
            "--out",
            str(out_dir),
            "--theme",
            chosen_theme,
        ]
        try:
            proc = subprocess.run(
                cmd,
                env=self._app_env(),
                cwd=str(self.repo_root),
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
            )
        except subprocess.TimeoutExpired:
            raise ToolError(
                f"capture of {surface!r} timed out",
                "check DISPLAY points at a private Xvfb (docs/dev/SCREENSHOTS.md)",
            )
        if proc.returncode != 0:
            raise ToolError(
                f"capture of {surface!r} failed (exit {proc.returncode})",
                "start a private Xvfb and export DISPLAY (docs/dev/SCREENSHOTS.md)",
            )
        saved = self._parse_saved_path(proc.stdout, out_dir, surface)
        if saved is None:
            raise ToolError(
                f"capture of {surface!r} produced no PNG",
                "re-run with a display and check the app log",
            )
        width_height = self._parse_saved_size(proc.stdout)
        applied = [name for name, value in (("theme", theme), ("out", out)) if value]
        return {
            "surface": surface,
            "what": surface,
            "path": str(saved),
            "method": None,
            "size": width_height,
            "rhi_layers": None,
            "theme": chosen_theme,
            "source": "fallback",
            "options_applied": applied,
            "unavailable": ["method", "rhi_layers"],
        }

    @staticmethod
    def _parse_saved_size(stdout: str) -> list[int] | None:
        """``[w, h]`` from the devtool's ``saved <path> <w>x<h>`` line, else None."""
        for line in stdout.splitlines():
            parts = line.strip().split()
            if len(parts) >= 3 and parts[0] == "saved":
                match = re.fullmatch(r"(\d+)x(\d+)", parts[-1])
                if match:
                    return [int(match.group(1)), int(match.group(2))]
        return None

    @staticmethod
    def _parse_saved_path(stdout: str, out_dir: Path, surface: str) -> Path | None:
        for line in stdout.splitlines():
            line = line.strip()
            if line.startswith("saved "):
                candidate = Path(line[len("saved ") :].split(" ")[0])
                if candidate.is_file():
                    return candidate
        fallback = out_dir / f"{surface}.png"
        return fallback if fallback.is_file() else None

    # -- resources ---------------------------------------------------------

    def read_resource(self, uri: str) -> dict:
        """Return ``{uri, mimeType, text}`` for a concrete resource URI."""
        text = self._resource_text(uri)
        mime = "text/plain" if uri == "app://log" else "application/json"
        return {"uri": uri, "mimeType": mime, "text": text}

    def _resource_text(self, uri: str) -> str:
        from . import catalog

        if uri == "app://actions":
            return json.dumps({"actions": self._actions()}, ensure_ascii=False, indent=2)
        if uri == "app://state":
            return json.dumps(self.snapshot().get("state") or {}, ensure_ascii=False, indent=2)
        if uri == "app://sessions":
            return json.dumps({"sessions": self.list_sessions()["sessions"]}, ensure_ascii=False, indent=2)
        if uri == "app://theme":
            snap = self.snapshot()
            return json.dumps(
                {
                    "theme": snap.get("theme"),
                    "language": snap.get("language"),
                    "ui_scale_factor": snap.get("ui_scale_factor"),
                    "note": (
                        "Read from a headless snapshot; the set_theme/set_language tools "
                        "restyle a live instance immediately and otherwise apply on next start."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
        if uri == "app://log":
            tail = self.read_log(n=200)
            return "\n".join(line["text"] for line in tail["lines"])
        if uri == "app://ui-layout":
            return self._read_artifact(self.artifacts_dir / "ui-layout.json")
        if uri.startswith("app://action/"):
            action_id = uri[len("app://action/") :]
            prefix = action_id.split(".", 1)[0]
            tab = prefix if prefix in catalog.TAB_KINDS else None
            for row in self._actions(tab) or self._actions():
                if row.get("action_id") == action_id:
                    return json.dumps(row, ensure_ascii=False, indent=2)
            raise ToolError(
                f"no action with id {action_id!r}",
                "read app://actions for the host catalog, or list_actions(owner_tab=...) for a tab",
            )
        match = re.fullmatch(r"app://tab/(?P<name>[^/]+)/layout", uri)
        if match:
            name = match.group("name")
            if name not in catalog.TAB_KINDS:
                raise ToolError(
                    f"unknown tab {name!r}",
                    "use one of: " + ", ".join(catalog.TAB_KINDS),
                )
            return self._read_artifact(self.artifacts_dir / f"ui-layout-{name}.json")
        raise ToolError(
            f"unknown resource {uri!r}",
            "list resources via resources/list",
        )

    def _read_artifact(self, path: Path) -> str:
        if not path.is_file():
            raise ToolError(
                f"no artifact at {path.name} yet",
                "call dump_ui_layout first (with the matching tab) to produce it",
            )
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise ToolError(f"cannot read {path.name}: {exc}", "retry the producing tool")

    # -- prompts -----------------------------------------------------------

    def get_prompt(self, name: str, arguments: dict | None = None) -> dict:
        args = arguments or {}
        if name == "diagnose_gallery":
            symptom = args.get("symptom") or "(symptom not given)"
            body = (
                "Investigate an Image Gallery issue in BlinkTable.\n\n"
                f"Symptom: {symptom}\n\n"
                "Follow the diagnosis ladder, cheapest first:\n"
                "1. read_log (level=WARNING) — recent app errors/lifecycle.\n"
                "2. dump_ui_layout (tab=image_gallery) — geometry, visibility, "
                "colors of the gallery chrome; look for invisible overlays or "
                "zero-size cells.\n"
                "3. list_actions (owner_tab=image_gallery) then run_action for a "
                "harmless toggle to compare states.\n"
                "4. query_trace for the dispatch/render chain around the fault.\n"
                "5. capture_surface surface=gallery-populated for a visual check.\n\n"
                "Diff each probe against the nearest working path before forming "
                "a mechanism hypothesis; do not stack more than two live probes "
                "without a narrowed layer."
            )
            return {"description": "Diagnose an Image Gallery issue.", "text": body}
        if name == "capture_and_inspect":
            surface = args.get("surface") or "(surface not given)"
            body = (
                "Capture and inspect a BlinkTable surface.\n\n"
                f"Surface: {surface}\n\n"
                "1. list_surfaces — confirm the exact name and whether it is "
                "isolated (QRhi/GL surfaces render blank).\n"
                "2. capture_surface with the name and a theme.\n"
                "3. dump_ui_layout for the same tab — geometry/color facts to "
                "cross-check the screenshot.\n"
                "4. Summarize deltas: what moved, what changed color, what is "
                "missing versus the expected layout.\n\n"
                "Remember the live canvas is not capturable headlessly; only "
                "chrome is meaningful for those surfaces."
            )
            return {"description": "Capture and inspect a surface.", "text": body}
        raise ToolError(f"unknown prompt {name!r}", "list prompts via prompts/list")
