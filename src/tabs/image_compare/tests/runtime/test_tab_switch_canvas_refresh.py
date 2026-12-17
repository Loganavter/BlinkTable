"""Image-compare chrome canvas refresh across workspace tab switches.

``ImageCompareChromeSync._refresh_active_session_canvas`` re-syncs the active
session's images into the shared comparison canvas. Non-comparison tabs do not
own that canvas, so a round-trip back to the same image_compare session must not
re-run ``set_current_image`` (measured ~72-174 ms live on 2026-12-17); a
distinct comparison session still refreshes, and visible/hidden workspace
handling still marks stale / schedules the chrome batch.
"""

from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtWidgets import QWidget

from tabs.image_compare.use_cases.chrome_sync import ImageCompareChromeSync


def _canvas_chrome_fixture():
    widget = QWidget()
    store = SimpleNamespace(
        state_changed=SimpleNamespace(connect=lambda _fn: None)
    )
    chrome = ImageCompareChromeSync(widget, store, lambda: None)
    blueprints = {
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
        get_session_blueprint=lambda st: blueprints.get(st),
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


def test_non_comparison_round_trip_skips_same_session_upload(qapp):
    chrome, presenter, active, uploads, batches = _canvas_chrome_fixture()
    chrome._is_visible = lambda: active["session"].session_type == "image_compare"

    # First entry still syncs the canvas (cold-open path unchanged).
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


def test_distinct_comparison_sessions_refresh_canvas(qapp):
    chrome, presenter, active, uploads, _batches = _canvas_chrome_fixture()
    chrome._is_visible = lambda: True

    chrome.on_workspace_changed(presenter)
    assert uploads == [1, 2]
    assert presenter._last_active_session_id == "ic1"

    active["session"] = SimpleNamespace(id="ic2", session_type="image_compare")
    chrome.on_workspace_changed(presenter)
    assert uploads == [1, 2, 1, 2]
    assert presenter._last_active_session_id == "ic2"

    active["session"] = SimpleNamespace(id="ic1", session_type="image_compare")
    chrome.on_workspace_changed(presenter)
    assert uploads == [1, 2, 1, 2, 1, 2]
    assert presenter._last_active_session_id == "ic1"


def test_hidden_workspace_change_marks_stale_without_batch(qapp):
    chrome, presenter, active, uploads, batches = _canvas_chrome_fixture()
    chrome._is_visible = lambda: False
    chrome._render_stale = False

    active["session"] = SimpleNamespace(id="sp1", session_type="session_picker")
    chrome.on_workspace_changed(presenter)

    assert chrome._render_stale is True
    assert uploads == []
    assert batches == []
