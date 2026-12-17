"""Startup first-display cost: keep canvas-feature preload off the pre-paint path.

Measured on the startup trace (2026-12-17): ``SettingsManager.load_all_settings``
calls ``_load_canvas_feature_settings``, which imports every canvas feature's
widget/settings modules (hundreds of ms), and ``SettingsPlugin.initialize``
binds those same feature command handlers before the first frame. The initial
window is the session picker — it owns no canvas feature state — so both are
deferred to the existing after-first-frame startup block while scalar settings
(still loaded before UI construction) and the tab canvas-feature read happen
once the window is presented.

Falsifiable contracts:
* ``load_settings_without_canvas_features`` skips both canvas reads,
  while the default ``load_all_settings`` path keeps the full-pass behavior;
* bootstrap withholds the settings plugin from the immediate coordinator
  start, and ``start_post_first_frame_bootstrap_plugins`` starts it once;
* the deferred startup block starts that plugin and binds it to the presenter
  before loading canvas features / deferred plugins.
"""

from __future__ import annotations

from types import SimpleNamespace

from core.bootstrap import ApplicationContext
from core.plugin_system.event_bus import EventBus
from core.plugin_system.plugin import Plugin, PluginState
from core.store import Store
from plugins.settings.manager import SettingsManager
from ui.main_window.startup import MainWindowStartupRuntime


class _FakeSettings:
    def __init__(self) -> None:
        self.values: dict = {}

    def allKeys(self):  # noqa: N802 - QSettings API
        return list(self.values)

    def contains(self, key):
        return key in self.values

    def value(self, key, default=None):
        return self.values.get(key, default)

    def fileName(self):  # noqa: N802 - QSettings API
        return ""

    def setValue(self, key, value):  # noqa: N802 - QSettings API
        self.values[key] = value


def test_load_all_settings_can_skip_canvas_feature_reads(monkeypatch):
    manager = object.__new__(SettingsManager)
    manager.settings = _FakeSettings()
    manager._read_session = None
    manager._backup_path = ""
    store = Store()
    canvas_passes: list[int] = []
    tab_passes: list[int] = []

    monkeypatch.setattr(
        SettingsManager,
        "_iter_all_canvas_feature_properties",
        lambda self: canvas_passes.append(1) or iter(()),
    )
    import tabs.registry as tab_registry_mod

    monkeypatch.setattr(
        tab_registry_mod,
        "TabRegistry",
        lambda: tab_passes.append(1)
        or SimpleNamespace(
            discover=lambda **kwargs: None,
            create_service=lambda *args, **kwargs: None,
        ),
    )

    manager.load_settings_without_canvas_features(store)
    assert canvas_passes == [], (
        "pre-first-frame settings load must not read canvas feature settings"
    )
    assert tab_passes == [], (
        "pre-first-frame settings load must not run the tab feature service pass"
    )
    # Scalar settings still load before UI construction.
    assert store.settings.theme == "auto"
    assert store.settings.current_language == "en"

    manager.load_all_settings(store)
    assert canvas_passes == [1] and tab_passes == [1], (
        "the default SettingsManager full pass must keep loading canvas features"
    )


def test_bootstrap_defers_settings_plugin_until_post_first_frame():
    class _SpyPlugin(Plugin):
        def __init__(self, name: str) -> None:
            super().__init__()
            self._plugin_meta = {
                "name": name,
                "startup_tier": "bootstrap",
                "startup_order": 0,
            }
            self.initialized_with: list = []

        def initialize(self, context) -> None:
            super().initialize(context)
            self.initialized_with.append(context)

    ctx = ApplicationContext()
    ctx.store = Store()
    ctx.event_bus = EventBus()
    other = _SpyPlugin("other")
    settings = _SpyPlugin("settings")
    ctx.plugin_registry = SimpleNamespace(
        discover_plugins=lambda *, tier="bootstrap": [other, settings]
    )

    ctx._initialize_plugins()

    assert other.initialized_with == [ctx]
    assert other._state is PluginState.ACTIVE
    assert ctx.plugin_coordinator.get_plugin("other") is other
    assert ctx.plugin_coordinator.get_plugin("settings") is None, (
        "settings plugin must not initialize before the first frame"
    )
    assert settings.initialized_with == []

    started = ctx.start_post_first_frame_bootstrap_plugins()
    assert started == ("settings",)
    assert ctx.plugin_coordinator.get_plugin("settings") is settings
    assert settings.initialized_with == [ctx]
    assert settings._state is PluginState.ACTIVE
    assert ctx.start_post_first_frame_bootstrap_plugins() == ()


def test_deferred_startup_block_starts_and_binds_settings_before_canvas_load(
    monkeypatch,
):
    events: list = []

    class _SettingsPlugin:
        def bind_window_shell(self, presenter) -> None:
            events.append(("bind", presenter))

        def register_canvas_feature_bindings(self, tab_registry) -> None:
            events.append(("bindings", tab_registry))

    class _Coordinator:
        def get_plugin(self, name):
            events.append(("get_plugin", name))
            return settings_plugin if name == "settings" else None

    class _MainController:
        def refresh_runtime_bindings(self) -> None:
            events.append("refresh_bindings")

        def attach_deferred_plugins(self, presenter) -> None:
            events.append(("attach_deferred", presenter))

    class _SettingsManager:
        def _load_canvas_feature_settings(self, viewport_state) -> None:
            events.append(("canvas_load", viewport_state))

    class _FakeTabRegistry:
        def discover(self, *, tier=None) -> None:
            events.append(("discover", tier))

    import tabs.registry as tab_registry_mod

    monkeypatch.setattr(tab_registry_mod, "TabRegistry", _FakeTabRegistry)

    settings_plugin = _SettingsPlugin()
    presenter = object()
    main_controller = _MainController()
    viewport = object()
    ctx = SimpleNamespace(
        start_post_first_frame_bootstrap_plugins=lambda: events.append("start_plugins"),
        plugin_coordinator=_Coordinator(),
        load_deferred_plugins=lambda: events.append("load_deferred_plugins"),
        settings_manager=_SettingsManager(),
        store=SimpleNamespace(viewport=viewport),
    )
    window = SimpleNamespace(
        _deferred_startup_loaded=False,
        app_context=ctx,
        ui=None,
        main_controller=main_controller,
        presenter=presenter,
        menu_controller=None,
    )
    runtime = MainWindowStartupRuntime(window)

    runtime._load_deferred_startup_modules()

    assert window._deferred_startup_loaded is True
    assert events == [
        "start_plugins",
        ("get_plugin", "settings"),
        ("bind", presenter),
        "refresh_bindings",
        "load_deferred_plugins",
        ("discover", "deferred"),
        ("attach_deferred", presenter),
        ("get_plugin", "settings"),
        ("bindings", events[8][1]),
        ("canvas_load", viewport),
    ], f"deferred bootstrap ordering changed: {events}"
