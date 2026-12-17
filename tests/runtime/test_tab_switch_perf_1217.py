"""Tab-switch duplicate-work guards (measured 2026-12-17).

Live phase timings on the workspace switch path showed three repeat costs:

* ``on_store_state_changed(workspace)`` called ``sync_session_mode`` twice —
  ``sync_workspace_tabs`` already ends with it, then the handler called it
  again (duplicate host-session sync, floor/layout pass and toolbar refresh).
* ``Ui_ImageComparisonApp.sync_workspace_tabs`` re-applied every tab icon and
  rebuilt the close buttons on every sync, including a plain tab switch where
  nothing in the strip changed (measured ~1.0 ms of ~1.3 ms strip sync).
* a click on the tab strip dismissed transient flyouts before switching, and
  the synchronous workspace store-change handler dismissed them again for the
  same session.

Each test asserts the caller-visible behaviour is preserved while the
duplicate work is gone; the call-count assertions fail on the pre-fix tree.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QTabBar, QWidget

from ui.main_window.ui import Ui_ImageComparisonApp
from ui.widgets.workspace_tab_strip import WorkspaceTabStrip
from ui.icon_manager import AppIcon
from ui.presenters.main_window import state as state_mod
from ui.presenters.main_window import workspace as workspace_mod


APP = QApplication.instance() or QApplication([])


class _Chrome:
    def __init__(self, calls):
        self._calls = calls
        self.flush_calls = 0
        self.workspace_changed_calls = 0

    def flush_stale_workspace_language(self, presenter):
        self.flush_calls += 1

    def on_workspace_changed(self, presenter):
        self.workspace_changed_calls += 1
        self._calls.append("chrome")


def _workspace_presenter(*, active_id="s1", session_type="image_compare"):
    session = SimpleNamespace(
        id=active_id,
        session_type=session_type,
        title="Tab",
    )
    calls: list[str] = []
    chrome = _Chrome(calls)

    def _ui_tabs(sessions, active_session_id):
        calls.append("ui_tabs")

    def _ui_mode(session_type, session_title=None):
        calls.append("ui_mode")

    ui = SimpleNamespace(
        sync_workspace_tabs=_ui_tabs,
        sync_session_mode=_ui_mode,
        main_window=None,
    )
    presenter = SimpleNamespace(
        session_manager=SimpleNamespace(
            get_active_session=lambda: session,
            list_sessions=lambda: (session,),
        ),
        ui=ui,
        main_window_app=None,
        features=SimpleNamespace(toolbar=SimpleNamespace(chrome_sync=chrome)),
        _last_covered_session_id=None,
        _tab_switch_dismissed_session_id=None,
    )
    return presenter, calls


def test_workspace_store_change_syncs_session_mode_once(monkeypatch):
    presenter, calls = _workspace_presenter()
    monkeypatch.setattr(
        workspace_mod,
        "_dismiss_ordinary_flyouts_on_tab_change",
        lambda _presenter=None: calls.append("dismiss"),
    )

    state_mod.on_store_state_changed(presenter, "workspace")

    assert calls == ["dismiss", "ui_tabs", "ui_mode", "chrome"]
    assert calls.count("ui_mode") == 1


def test_ui_sync_workspace_tabs_skips_unchanged_chrome_on_switch():
    ui = Ui_ImageComparisonApp()
    ui.workspace_tabs = WorkspaceTabStrip(
        add_icon=AppIcon.ADD, close_icon=AppIcon.CLOSE
    )
    ui.main_window = SimpleNamespace(
        store=SimpleNamespace(
            settings=SimpleNamespace(current_language="en")
        )
    )

    pix = QPixmap(16, 16)
    pix.fill(QColor("#336699"))
    icon = QIcon(pix)
    ui._tab_registry = SimpleNamespace(
        get_tab=lambda _session_type: SimpleNamespace(icon=icon)
    )
    sessions = [
        SimpleNamespace(id="sp", title="sp-tab", session_type="session_picker"),
        SimpleNamespace(id="ic", title="ic-tab", session_type="image_compare"),
        SimpleNamespace(
            id="mc", title="mc-tab", session_type="multi_compare"
        ),
    ]
    ui.sync_workspace_tabs(sessions, "ic")

    strip = ui.workspace_tabs
    assert strip.count() == 3
    assert strip.currentIndex() == 1
    assert strip.tabButton(0, QTabBar.ButtonPosition.RightSide) is not None
    assert not strip.tabIcon(0).isNull()

    calls = {"set_icon": 0, "refresh_close": 0, "set_text": 0, "set_data": 0}
    original_set_icon = strip.setTabIcon
    original_refresh = strip.refresh_close_buttons
    original_set_text = strip.setTabText
    original_set_data = strip.setTabData

    def _count(name, original):
        def _wrapped(*args, **kwargs):
            calls[name] += 1
            return original(*args, **kwargs)

        return _wrapped

    strip.setTabIcon = _count("set_icon", original_set_icon)
    strip.refresh_close_buttons = _count("refresh_close", original_refresh)
    strip.setTabText = _count("set_text", original_set_text)
    strip.setTabData = _count("set_data", original_set_data)

    # Pure active-tab switch: nothing in the strip changed.
    ui.sync_workspace_tabs(sessions, "mc")
    assert strip.currentIndex() == 2
    assert calls == {"set_icon": 0, "refresh_close": 0, "set_text": 0, "set_data": 0}

    # Rename still updates text and refreshes close chrome.
    renamed = [
        sessions[0],
        sessions[1],
        SimpleNamespace(id="mc", title="Renamed tab", session_type="multi_compare"),
    ]
    ui.sync_workspace_tabs(renamed, "mc")
    assert strip.tabText(2) == "Renamed tab"
    assert calls["set_text"] == 1
    assert calls["refresh_close"] == 1

    # A newly added session still inserts and refreshes close chrome.
    sessions.append(
        SimpleNamespace(
            id="gal", title="gal-tab", session_type="image_gallery"
        )
    )
    before_add = calls["refresh_close"]
    ui.sync_workspace_tabs(sessions, "gal")
    assert strip.count() == 4
    assert strip.currentIndex() == 3
    assert calls["refresh_close"] > before_add
    assert strip.tabButton(3, QTabBar.ButtonPosition.RightSide) is not None


def _canvas_chrome_fixture():
    from tabs.image_compare.use_cases.chrome_sync import ImageCompareChromeSync

    widget = QWidget()
    store = SimpleNamespace(
        state_changed=SimpleNamespace(connect=lambda _fn: None)
    )
    chrome = ImageCompareChromeSync(widget, store, lambda: None)
    bluprints = {
        "image_compare": SimpleNamespace(
            resource_namespaces=(SimpleNamespace(namespace="comparison"),)
        ),
        "multi_compare": SimpleNamespace(resource_namespaces=()),
        "session_picker": SimpleNamespace(resource_namespaces=()),
    }
    active = {"session": SimpleNamespace(id="ic1", session_type="image_compare")}
    uploads: list[int] = []
    batches: list[list[str]] = []

    class _Sessions:
        def set_current_image(self, image_number, emit_signal=True):
            uploads.append(image_number)

    manager = SimpleNamespace(
        get_active_session=lambda: active["session"],
        get_session_blueprint=lambda st: bluprints.get(st),
    )
    presenter = SimpleNamespace(
        session_manager=manager,
        main_controller=SimpleNamespace(sessions=_Sessions()),
        ui_batcher=SimpleNamespace(
            schedule_batch_update=lambda batch: batches.append(list(batch))
        ),
        _last_active_session_id=None,
        _last_img_sig="sig",
        _last_mag_signature="mag",
        _last_bg_signature="bg",
        _last_label_dims="dims",
    )
    return chrome, presenter, active, uploads, batches


def test_chrome_skips_same_session_return_but_refreshes_distinct_sessions():
    chrome, presenter, active, uploads, batches = _canvas_chrome_fixture()
    chrome._is_visible = (
        lambda: active["session"].session_type == "image_compare"
    )

    # First entry still syncs the canvas (cold open path unchanged).
    chrome.on_workspace_changed(presenter)
    assert uploads == [1, 2]
    assert presenter._last_active_session_id == "ic1"
    assert batches

    # Round-trip through a non-comparison tab preserves the synced session id.
    active["session"] = SimpleNamespace(id="sp1", session_type="session_picker")
    batches.clear()
    chrome.on_workspace_changed(presenter)
    assert presenter._last_active_session_id == "ic1"
    assert uploads == [1, 2]
    assert batches == []

    active["session"] = SimpleNamespace(id="ic1", session_type="image_compare")
    batches.clear()
    chrome.on_workspace_changed(presenter)
    assert uploads == [1, 2], "same-session return must not re-upload the canvas"
    assert presenter._last_active_session_id == "ic1"
    assert batches, "visible workspace change still schedules chrome batch"

    # A different comparison session must still refresh the shared canvas.
    active["session"] = SimpleNamespace(id="ic2", session_type="image_compare")
    chrome.on_workspace_changed(presenter)
    assert uploads == [1, 2, 1, 2]
    assert presenter._last_active_session_id == "ic2"

    active["session"] = SimpleNamespace(id="ic1", session_type="image_compare")
    chrome.on_workspace_changed(presenter)
    assert uploads == [1, 2, 1, 2, 1, 2]
    assert presenter._last_active_session_id == "ic1"

    # Hidden path still marks render stale without scheduling a batch.
    chrome._render_stale = False
    batches.clear()
    active["session"] = SimpleNamespace(id="sp1", session_type="session_picker")
    chrome.on_workspace_changed(presenter)
    assert chrome._render_stale is True
    assert batches == []


def test_tab_click_dismisses_flyouts_once_across_store_change(monkeypatch):
    active = {"session": SimpleNamespace(id="s1", session_type="image_compare")}
    events: list[str] = []

    def _dismiss(_presenter=None):
        events.append("dismiss")

    monkeypatch.setattr(
        workspace_mod,
        "_dismiss_ordinary_flyouts_on_tab_change",
        _dismiss,
    )
    monkeypatch.setattr(
        workspace_mod,
        "_resolve_workspace_transition_mask",
        lambda _presenter: (None, None),
    )

    def _switch(session_id):
        active["session"] = SimpleNamespace(
            id=session_id, session_type="image_compare"
        )
        workspace_mod.cover_active_session_transition(presenter)
        return True

    ui = SimpleNamespace(
        workspace_tabs=SimpleNamespace(tabData=lambda _index: "s2"),
        main_window=None,
        _tab_registry=None,
    )
    presenter = SimpleNamespace(
        ui=ui,
        session_manager=SimpleNamespace(
            get_active_session=lambda: active["session"],
            list_sessions=lambda: (active["session"],),
        ),
        main_controller=SimpleNamespace(
            workspace=SimpleNamespace(switch_workspace_session=_switch)
        ),
        main_window_app=None,
        _last_covered_session_id="s1",
        _tab_switch_dismissed_session_id=None,
    )

    workspace_mod.on_workspace_tab_changed(presenter, 1)
    assert events == ["dismiss"]
    assert active["session"].id == "s2"

    # Programmatic switches (new tab / picker / Find Action) still dismiss.
    active["session"] = SimpleNamespace(id="s3", session_type="image_compare")
    workspace_mod.cover_active_session_transition(presenter)
    assert events == ["dismiss", "dismiss"]
