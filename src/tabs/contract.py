"""Tab contract — interface that every workspace tab must implement."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QWidget

from ui.canvas_infra.viewport.contract import CanvasGeometryProvider


@dataclass(frozen=True)
class TabTransitionHint:
    """How the workspace shell should mask intermediate paint glitches when
    activating this tab.

    The shell guarantees the mask stays visible for at least ``min_duration_ms``
    after the swap starts, and is hidden no later than ``max_duration_ms`` even
    if the tab never reports readiness. Tabs that want to drop the mask earlier
    can call the ``workspace.transition_mask`` service's ``release()`` once
    their first valid frame is painted.
    """

    cover_on_enter: bool = True
    min_duration_ms: int = 50
    max_duration_ms: int = 300


_DEFAULT_TRANSITION_HINT = TabTransitionHint()

StartupTier = Literal["bootstrap", "deferred"]
"""Valid ``TabContract.startup_tier`` values (mirrors discovery_scan.StartupTier)."""

_VALID_STARTUP_TIERS = frozenset({"bootstrap", "deferred"})


class TabContract(ABC):
    """
    Base class for workspace tabs.

    Each tab is a self-contained mini-app that owns:
    - its own widget tree (page)
    - its own resources (icons, stylesheets)
    - its own translations (i18n keys under its namespace)
    - its own controller/state

    The host shell provides:
    - a slot in QStackedWidget
    - session lifecycle signals
    - drop routing
    """

    @property
    @abstractmethod
    def session_type(self) -> str:
        """Unique session type identifier, e.g. 'multi_compare'."""

    @property
    @abstractmethod
    def display_name(self) -> str:
        """Human-readable tab name for menus and tooltips."""

    def localized_display_name(self, language: str) -> str:
        """Localized tab name. Default falls back to ``display_name``.

        Override to look up a translation key — tabs that own their i18n
        should not require host-side hardcoded mappings.
        """
        return self.display_name

    #: Placement-hint key this tab reads on a drop (``"slot"`` / ``"side"``).
    #:
    #: A *class* attribute on purpose: the control surface must be able to ask
    #: "does this tab read this hint?" without touching a widget (the sync-boundary
    #: contract forbids widget I/O on that path), and the answer has to live with
    #: the tab, not in a table of tab names inside ``core/`` (platform isolation).
    #: ``None`` = the tab takes no placement hint.
    drop_hint_key: str | None = None

    @property
    def icon(self) -> QIcon | None:
        """Optional icon for the new-session menu."""
        return None

    @property
    def is_bootstrap_default(self) -> bool:
        """True only for the tab that owns the pre-session workspace window.

        This role is **reserved exclusively for ``session_picker``** — the
        tab whose session ``core.store.INITIAL_WORKSPACE_SESSION_TYPE`` names
        as the app's initial workspace session. ``TabRegistry.activate_default``
        seeds ``_active_session_type`` from it for the narrow window before
        the first real ``sync_session_mode()`` reconciles it, and
        ``bootstrap_default_tab()`` resolves to it.

        No other tab may claim it: ``TabRegistry._bootstrap_default_tab()``
        raises if a non-``session_picker`` tab returns True here. Legacy
        main-window shell construction is *not* routed through this flag —
        it goes to the shell-host session type hardcoded in ``TabRegistry``.
        """
        return False

    startup_tier: StartupTier = "deferred"
    """When ``TabRegistry.discover(tier=...)`` imports this tab: ``bootstrap`` or ``deferred``."""

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        # Contract-level validation: a typo ("bootstarp") must fail loud at
        # import time, not silently degrade to deferred discovery. Only the
        # subclass's own assignment is checked — inheriting the default or a
        # parent's valid tier is always fine.
        tier = cls.__dict__.get("startup_tier", "deferred")
        if tier not in _VALID_STARTUP_TIERS:
            raise TypeError(
                f"{cls.__name__}.startup_tier={tier!r} is invalid: "
                "expected 'bootstrap' or 'deferred'"
            )

    @property
    def resources_dir(self) -> Path | None:
        """Path to tab-owned resources (icons, qss, etc). None if no resources."""
        return None

    @property
    def i18n_namespace(self) -> str | None:
        """
        Translation namespace prefix, e.g. 'multi_compare'.
        Tab translations live at <app_i18n_root>/<lang>/tabs/<namespace>.json
        or are embedded alongside the tab package.
        """
        return None

    @abstractmethod
    def create_page(self, parent: QWidget, context: TabContext) -> QWidget:
        """
        Create and return the root widget for this tab's page.
        Called once during app startup. The returned widget is added to workspace_stack.
        """

    def transition_hint(self) -> TabTransitionHint:
        """How the shell should cover paint glitches when entering this tab.

        Override in tabs with complex first-paint layouts to extend the mask
        window (or disable it). The default keeps a ~50 ms mask, capped at
        300 ms in case the tab never signals readiness.
        """
        return _DEFAULT_TRANSITION_HINT

    def on_activated(self, context: TabContext) -> None:
        """Called when this tab's session becomes the active workspace session."""

    def on_deactivated(self, context: TabContext) -> None:
        """Called when switching away from this tab's session."""

    def accepts_drop(self, paths: list[Path]) -> bool:
        """Return True if this tab can handle the given file drop."""
        return False

    def handle_drop(
        self, paths: list[Path], hint: dict | None = None
    ) -> None:
        """Process dropped files. Only called if accepts_drop returned True.

        ``hint`` carries host-side context (e.g. ``{"is_left_area": bool}``
        from mouse position) so the tab can route the drop without the host
        embedding tab-specific concepts. ``{"pending_insert": True}`` marks a
        path drop with no canvas position (in-window strip/canvas delivery):
        the tab owns its insertion UX (e.g. Image Compare's side chooser).
        """

    def apply_appearance(self, host_window) -> None:
        """Repaint tab-owned widgets when the theme changes."""

    def on_window_shutdown(self, host_window) -> None:
        """Tear down tab-owned timers / threads when the host window closes."""

    def on_resize_settled(self, viewport_state) -> None:
        """Called after the window resize settles.  Tabs can update
        overlays, placeholders, etc. here instead of the host reaching
        into tab-specific widgets."""

    def on_host_revealed(self) -> None:
        """Called when the host window becomes visible after startup.
        Tabs can refresh opaque fills, sync recent panels, etc."""

    def on_session_created(self, session_id: str, context: TabContext) -> None:
        """Called when a new session of this tab's type is created."""

    def on_session_closed(self, session_id: str, context: TabContext) -> None:
        """Called when a session of this tab's type is closed."""

    def can_close_session(self, session_id: str, context: TabContext) -> bool:
        """Pre-close dirty gate: return False to veto closing *session_id*.

        Verdict: this hook is the gate, but host close paths
        (``SessionManager.close_session`` → ``Store.close_workspace_session``)
        currently notify post-facto via ``on_session_closed`` and do not
        consult it yet — wiring the consult through the registry is future
        work. Rationale for adding the hook now rather than deferring it:
        tabs already hold losable in-memory edits (video-editor keyframe
        channels), so the contract must name the veto point before the
        host can route through it. Default True (fail-open): tabs without
        unsaved state close exactly as before.
        """
        return True

    def on_active_session_changed(self, session_id: str, context: TabContext) -> None:
        """Called when the active workspace session id changes while this tab's
        page is visible (same ``session_type``, different ``session_id``)."""

    def on_quick_save(self, context: TabContext) -> None:
        """Handle the cross-tab quick-save button when this tab is active."""

    def create_main_window_feature(self, feature_id: str, **kwargs: Any) -> Any:
        """Create a tab-owned feature still hosted by the legacy main presenter.

        This is a transition hook for code that has not yet moved fully into
        the tab page. The host may request a named feature through the tab
        registry, but must not import tab internals directly.
        """
        return None

    def create_service(self, service_id: str, *args: Any, **kwargs: Any) -> Any:
        """Create a tab-owned service requested through the tab registry."""
        return None

    def assemble_host_page(self, ui: Any) -> bool:
        """Assemble legacy host-owned primitives into this tab's page.

        Transitional hook: tabs that still receive primitive widgets from the
        host can finish page assembly without the host importing or naming the
        tab directly.
        """
        return False

    def finalize_host_page(self, ui: Any) -> None:
        """One-time cosmetic pass over this tab's own chrome once the host
        finishes building the workspace shell (initial visibility, icon
        sizing). Called once per registered tab; no-op unless overridden.
        """

    def apply_host_session_mode(self, ui: Any, session_title: str | None = None) -> bool:
        """Apply host chrome state for this tab when it becomes active."""
        return False

    def get_canvas_geometry_provider(self) -> CanvasGeometryProvider | None:
        """Return this tab's `CanvasGeometryProvider`, or `None` if it has
        no canvas concept.

        This is the *only* growth point for canvas coordinate-math/hit-test
        needs — see `ui.canvas_infra.viewport.contract.CanvasGeometryProvider`
        for the full method set. Do not add more single-purpose canvas
        methods directly on `TabContract`; extend the provider protocol
        instead, so tabs without a canvas never have to stub anything.
        """
        return None

    def owns_widget(self, candidate: Any) -> bool:
        """True if `candidate` belongs to this tab's canvas. Forwards to
        `get_canvas_geometry_provider()`; do not override directly.
        """
        provider = self.get_canvas_geometry_provider()
        return provider is not None and provider.owns_widget(candidate)

    def consumes_canvas_key_events(self) -> bool:
        """True if this tab handles canvas key events via
        `EventHandler.canvas_keyboard_press_event_signal` /
        `canvas_keyboard_release_event_signal` (see `events/router.py`'s
        `route_global_keyboard_event`).

        When True, key presses/releases targeting a widget this tab
        `owns_widget()` are swallowed by the app-wide event filter and
        re-emitted as those signals instead of being delivered to the
        widget's own `keyPressEvent`/`keyReleaseEvent` — so the tab must
        connect to them (see `image_compare`'s
        `CanvasLifecycleCoordinator.connect_event_handler_signals`).

        Default False: key events reach the owned widget's own
        `keyPressEvent`/`keyReleaseEvent` through normal Qt delivery, which
        is what tabs that never wired the signal-based path expect.
        """
        return False

    def get_canvas_size(self) -> tuple[int, int] | None:
        provider = self.get_canvas_geometry_provider()
        return provider.get_size() if provider is not None else None

    def map_global_to_canvas_local(self, global_pos: Any) -> Any | None:
        provider = self.get_canvas_geometry_provider()
        return provider.map_global_to_local(global_pos) if provider is not None else None

    def get_canvas_content_rect_px(self) -> tuple[int, int, int, int] | None:
        provider = self.get_canvas_geometry_provider()
        return provider.get_content_rect_px() if provider is not None else None

    def get_canvas_zoom_pan(self) -> tuple[float, float, float]:
        provider = self.get_canvas_geometry_provider()
        return provider.get_zoom_pan() if provider is not None else (1.0, 0.0, 0.0)

    def register_canvas_features(self) -> None:
        """Register tab-owned canvas feature packages with the host canvas shell.

        The host owns generic canvas contracts and registries, but must not
        import tab internals. Tabs that provide canvas features register their
        package here during tab discovery.
        """

    def extra_i18n_roots(self) -> list[Path]:
        """Directories with translation JSON beyond `resources_dir`'s i18n.

        `TabRegistry.discover` auto-registers `<tab>/resources/i18n`, but a
        tab with nested subpackages (each owning their own i18n folder) can't
        reach the host's i18n registration itself without importing
        `resources.translations` — forbidden by the tab isolation contract.
        Override to list those extra directories; the registry registers
        each one that exists.
        """
        return []

    def create_default_session_data(self) -> Any:
        """Return a fresh `core.store_viewport.SessionData` for a new session
        of this tab's type, or `None` to use the generic default.

        Called once per `create_workspace_session()` via a factory registered
        during tab discovery (see `TabRegistry.discover`). Override when a tab
        needs its own session-scoped state shape instead of the comparison-tab
        default (`ImageSessionState`/`RenderCacheState`) that `core` falls
        back to.
        """
        return None

    def serialize_session(self, session_id: str, context: TabContext) -> dict[str, Any] | None:
        """Return a JSON-serializable snapshot of this session for project
        save, or `None` if this tab does not support project persistence.

        Include only state that is cheap/safe to persist — source paths,
        layout, per-session settings. Do NOT include runtime-only state
        (decoded pixel buffers, GPU handles, thread pools, derived caches);
        those must be regenerated from the persisted paths/settings on load.
        """
        return None

    def collect_pixel_cache_sources(
        self, session_id: str, context: TabContext
    ) -> dict[str, Any]:
        """Map absolute source path -> live, open ``TiledPixelStore`` for this
        session, for tabs that support embedding a decode-skip cache in
        project saves. Default: no sources (opt-in per tab)."""
        return {}

    def deserialize_session(
        self, session_id: str, data: dict[str, Any], context: TabContext
    ) -> None:
        """Restore session-scoped state from a snapshot produced by
        `serialize_session`, into the session identified by `session_id`.

        Called after the session has been created (so its `state_slots`
        already hold blueprint defaults) — implementations should overwrite
        those defaults with `data`, not assume slots are empty.
        """

    def rehydrate_session(self, session_id: str, context: TabContext) -> None:
        """Reload runtime media (decoded pixels, GPU caches) from persisted
        paths after ``deserialize_session``. No-op unless overridden."""

    def duplicate_session(
        self, source_session_id: str, context: TabContext
    ) -> dict[str, Any] | None:
        """Return a snapshot suitable for cloning ``source_session_id``."""
        return self.serialize_session(source_session_id, context)

    def dispose(self) -> None:
        """Cleanup when the tab is being unloaded."""


class TabContext:
    """
    Context object passed to tabs — provides access to app services
    without importing app internals.
    """

    def __init__(
        self,
        store: Any = None,
        event_bus: Any = None,
        thread_pool: Any = None,
        main_window: Any = None,
        settings: Any = None,
        services: dict[str, Any] | None = None,
    ):
        self.store = store
        self.event_bus = event_bus
        self.thread_pool = thread_pool
        self.main_window = main_window
        # Fallback only when there is no store (tests). Prefer ``settings``
        # property — Redux replaces ``store.settings`` on every settings
        # action, so a captured reference goes stale after language change.
        self._settings_fallback = settings
        self.services = dict(services or {})

    @property
    def settings(self) -> Any:
        store = self.store
        if store is not None:
            live = getattr(store, "settings", None)
            if live is not None:
                return live
        return self._settings_fallback

    def get_active_session(self) -> Any:
        if self.store:
            return self.store.get_active_workspace_session()
        return None

    def _tr(self, key: str, default: str | None = None) -> str:
        """Translate a key using the app's i18n system."""
        try:
            from resources.translations import get_current_language, tr

            settings = self.settings
            language = getattr(settings, "current_language", None) if settings else None
            if not language:
                language = get_current_language() or "en"
            result = tr(key, language, default=default)
            return result if result != key else (default or key)
        except Exception:
            return default or key

    def _tr_lang(self, key: str, language: str) -> str:
        """Translate *key* for an EXPLICIT *language* — the toolkit Translator contract.
        `(key, language) -> str`; returns `key` on a miss/error. Mirrors `_tr`'s live
        language, but honors the language the caller passes (used by the toolkit
        `install_translator` fan-out)."""
        try:
            from resources.translations import tr

            result = tr(key, language or None)
            return result if result != key else key
        except Exception:
            return key

    def call_service(self, service_id: str, *args, **kwargs) -> Any:
        """Call a host capability without importing host implementation details."""
        service = self.services.get(service_id)
        if not callable(service):
            raise RuntimeError(f"Tab host service is unavailable: {service_id}")
        return service(*args, **kwargs)