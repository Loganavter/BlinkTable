"""Host surface for canonical navigation diagnostics (control channel + logs + graph).

Covers frozen contract v1 on the host side:
* ``nav_key`` steps carry the canonical toolkit key trace (or ``None``);
* ``ui_nav_state`` reports ``trace_count`` and optional ``traces=N``;
* ``nav_hit_test`` resolves a global point to the canonical claim/focus verdict;
* the host nav log sink emits ``[nav-trace]`` at WARNING only with
  ``UI_NAV_DEBUG`` set, and the legacy FOCUS/KEY and per-watched-object
  ``[kbd-route]`` flood is gone;
* ``devtools.nav_graph`` dumps regions/edges/rows/controls with geometry.

Runs offscreen only — no Xvfb (the supervisor runs the live proof).
"""

from __future__ import annotations

import json
import logging
import sys

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtGui import QFocusEvent, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from sli_ui_toolkit.widgets import Button

from core.control import nav_state
from core.control.discovery import MethodError
from core.control.handlers import METHODS, ControlHandlers
from core.log_names import APP_LOGGER_NAME
from core.nav_debug import install_navigation_trace_logging
from ui.actions.registry import ActionRegistry


def _qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _pump(app: QApplication) -> None:
    for _ in range(3):
        app.processEvents()


def _handlers(window: QWidget) -> ControlHandlers:
    return ControlHandlers(
        window=window, app=QApplication.instance(), registry_provider=ActionRegistry
    )


def _elements_by_id(payload: dict) -> dict[str, dict]:
    return {row["id"]: row for row in payload["elements"]}


class _RowHarness:
    """A window with a declared row region (two toolkit Buttons)."""

    def __init__(self, app: QApplication) -> None:
        from core.nav_surfaces import NavRegion, declare_surface_region

        self.window = QWidget()
        self.window.resize(320, 240)
        layout = QVBoxLayout(self.window)
        self.row = [Button(text=f"row{i}", parent=self.window) for i in range(2)]
        for button in self.row:
            layout.addWidget(button)
        self.window.show()
        self.handle = declare_surface_region(
            self.window,
            NavRegion(
                id="main-rows",
                owner=self.window,
                rows=lambda: [[self.row[0]], [self.row[1]]],
            ),
        )
        self.row[0].setFocus(Qt.FocusReason.OtherFocusReason)
        _pump(app)
        self.manager = nav_state.nav_manager()

    def close(self) -> None:
        try:
            self.handle.unregister()
        except Exception:
            pass
        self.window.close()
        _pump(QApplication.instance())


class _HitHarness:
    """Declared container (rows) plus an unowned free button/label outside it."""

    def __init__(self, app: QApplication) -> None:
        from core.nav_surfaces import NavRegion, declare_surface_region

        self.window = QWidget()
        self.window.resize(480, 360)
        self.container = QWidget(self.window)
        self.container.setGeometry(10, 10, 220, 150)
        layout = QVBoxLayout(self.container)
        self.row = [Button(text=f"owned{i}", parent=self.container) for i in range(2)]
        for button in self.row:
            layout.addWidget(button)
        self.free = QPushButton("free", self.window)
        self.free.setGeometry(260, 40, 120, 32)
        self.free.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.label = QLabel("just a label", self.window)
        self.label.setGeometry(260, 110, 140, 28)
        self.disabled = QPushButton("disabled", self.window)
        self.disabled.setGeometry(260, 170, 120, 32)
        self.disabled.setEnabled(False)
        self.window.show()
        self.handle = declare_surface_region(
            self.container,
            NavRegion(
                id="main-rows",
                owner=self.container,
                rows=lambda: [[self.row[0]], [self.row[1]]],
            ),
        )
        self.row[0].setFocus(Qt.FocusReason.OtherFocusReason)
        _pump(app)

    def close(self) -> None:
        try:
            self.handle.unregister()
        except Exception:
            pass
        self.window.close()
        _pump(QApplication.instance())


def _global_point(widget: QWidget) -> QPoint:
    return widget.mapToGlobal(widget.rect().center())


# --- nav_key step trace ------------------------------------------------------


def test_nav_key_step_carries_canonical_key_trace() -> None:
    app = _qapp()
    harness = _RowHarness(app)
    try:
        if harness.manager is not None:
            harness.manager.clear_navigation_traces()
        handlers = _handlers(harness.window)
        elements = _elements_by_id(handlers.ui_elements({}))
        first = next(
            row["id"]
            for row in elements.values()
            if row["role"] == "button" and row["label"] == "row0"
        )
        second = next(
            row["id"]
            for row in elements.values()
            if row["role"] == "button" and row["label"] == "row1"
        )
        result = handlers.nav_key({"keys": "Down", "anchor": first})
        step = result["steps"][0]
        trace = step["trace"]
        assert isinstance(trace, dict), step
        assert trace["kind"] == "key"
        assert trace["key"]["name"] == "Key_Down"
        assert trace["result"] in ("consumed", "yielded", "unhandled")
        assert trace["focus_before"] is not None
        assert trace["focus_after"] is not None
        stages = {item.get("stage") for item in trace["steps"]}
        assert {"layer_select", "locate", "route", "focus"} <= stages, stages
        assert step["focus_after"]["element_id"] == second
        json.dumps(result)
    finally:
        harness.close()


def test_nav_key_step_reports_geometry_miss_in_trace() -> None:
    app = _qapp()
    from core.nav_surfaces import NavRegion, declare_surface_region

    host = QWidget()
    host.resize(460, 320)
    source = QPushButton("source", host)
    source.setGeometry(10, 10, 80, 28)
    source.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    far = QPushButton("far", host)
    far.setGeometry(320, 220, 80, 28)
    far.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    host.show()
    handle = declare_surface_region(
        host,
        NavRegion(
            id="main",
            owner=host,
            rows=lambda: [[source], [far]],
        ),
    )
    source.setFocus(Qt.FocusReason.OtherFocusReason)
    _pump(app)
    try:
        manager = nav_state.nav_manager()
        if manager is not None:
            manager.clear_navigation_traces()
        handlers = _handlers(host)
        elements = _elements_by_id(handlers.ui_elements({}))
        anchor = next(
            row["id"]
            for row in elements.values()
            if row["role"] == "button" and row["label"] == "source"
        )
        result = handlers.nav_key({"keys": "Down", "anchor": anchor})
        trace = result["steps"][0]["trace"]
        assert trace is not None
        assert trace["kind"] == "key"
        assert trace["miss_reason"], trace
        assert "off_band" in trace["miss_reason"] or (
            trace.get("selection") and "off_band" in (trace["selection"].get("reason") or "")
        ), trace
        selection = trace.get("selection")
        assert selection is not None
        verdicts = {c.get("verdict") for c in selection.get("candidates") or []}
        assert "off_band" in verdicts, verdicts
        json.dumps(result)
    finally:
        handle.unregister()
        host.close()
        _pump(app)


# --- ui_nav_state trace_count / traces --------------------------------------


def test_ui_nav_state_trace_count_and_recent_traces() -> None:
    app = _qapp()
    harness = _RowHarness(app)
    try:
        manager = harness.manager
        assert manager is not None
        manager.clear_navigation_traces()
        handlers = _handlers(harness.window)
        state = handlers.ui_nav_state({})
        assert state["trace_count"] == 0
        assert "traces" not in state
        elements = _elements_by_id(handlers.ui_elements({}))
        first = next(
            row["id"]
            for row in elements.values()
            if row["role"] == "button" and row["label"] == "row0"
        )
        handlers.nav_key({"keys": "Down", "anchor": first})
        handlers.nav_key({"keys": "Up", "anchor": first})
        state = handlers.ui_nav_state({"traces": 5})
        assert state["trace_count"] >= 2
        traces = state["traces"]
        assert isinstance(traces, list) and traces
        assert len(traces) <= 5
        seqs = [trace["seq"] for trace in traces]
        assert seqs == sorted(seqs), "traces must be oldest to newest"
        assert traces[-1]["kind"] == "key"
        assert traces[-1]["key"]["name"] == "Key_Up"
        json.dumps(state)

        clamps = handlers.ui_nav_state({"traces": -3})
        assert "traces" not in clamps
        assert clamps["trace_count"] == state["trace_count"]
        capped = handlers.ui_nav_state({"traces": 999})
        assert len(capped["traces"]) <= 100
        numeric_string = handlers.ui_nav_state({"traces": "2"})
        assert len(numeric_string["traces"]) <= 2

        for bad in ("abc", True, [1], {"n": 1}):
            with pytest.raises(MethodError):
                handlers.ui_nav_state({"traces": bad})
    finally:
        harness.close()


# --- nav_hit_test ------------------------------------------------------------


def test_nav_hit_test_owned_unowned_nonfocusable_and_outside() -> None:
    app = _qapp()
    harness = _HitHarness(app)
    try:
        handlers = _handlers(harness.window)

        owned = _global_point(harness.row[1])
        result = handlers.nav_hit_test({"point": [owned.x(), owned.y()]})
        assert result["source"] == "live"
        assert result["point"] == [owned.x(), owned.y()]
        assert result["hit"] is not None
        assert result["claim"] is not None
        assert result["claim"]["owned"] is True
        assert result["claim"]["region_id"] == "main-rows"
        assert result["claim"]["control_name"]
        assert result["claim"]["layer_kind"] == "base"
        assert result["focusable"] is True
        assert result["would_focus"] is True
        assert result["why"].startswith("owned by main-rows/")
        assert "focusable" in result["why"]
        assert result["parent_chain"] and len(result["parent_chain"]) <= 8
        for entry in result["parent_chain"]:
            assert {"widget", "object_name", "owned_by_layer", "owned_by_section"} <= set(entry)
        json.dumps(result)

        free = _global_point(harness.free)
        unowned = handlers.nav_hit_test({"point": {"x": free.x(), "y": free.y()}})
        assert unowned["hit"]["widget"] == "QPushButton"
        assert unowned["claim"] is None
        assert unowned["focusable"] is True
        assert unowned["would_focus"] is True
        assert "not declared in any canonical layer" in unowned["why"]
        assert "focusable StrongFocus" in unowned["why"]

        label = _global_point(harness.label)
        label_hit = handlers.nav_hit_test({"point": f"{label.x()},{label.y()}"})
        assert label_hit["hit"]["widget"] == "QLabel"
        assert label_hit["focusable"] is False
        assert label_hit["would_focus"] is False
        assert "not focusable" in label_hit["why"]
        assert "NoFocus" in label_hit["why"]

        disabled = _global_point(harness.disabled)
        disabled_hit = handlers.nav_hit_test({"point": [disabled.x() + 0.4, disabled.y() + 0.4]})
        if disabled_hit["hit"] is not None:
            assert disabled_hit["enabled"] is False
            assert disabled_hit["focusable"] is False
            assert "hidden or disabled" in disabled_hit["why"]
        else:
            assert disabled_hit["why"] == "no widget at point"

        outside = handlers.nav_hit_test({"point": [50000, 50000]})
        assert outside["hit"] is None
        assert outside["claim"] is None
        assert outside["focusable"] is False
        assert outside["would_focus"] is False
        assert outside["why"] == "no widget at point"
        assert outside["parent_chain"] == []
        json.dumps(outside)
    finally:
        harness.close()


def test_nav_hit_test_rejects_malformed_point() -> None:
    app = _qapp()
    harness = _HitHarness(app)
    try:
        handlers = _handlers(harness.window)
        for params in ({}, {"point": None}, {"point": [1]}, {"point": {"x": 1}},
                       {"point": "abc"}, {"point": [True, 2]}, {"point": [float("nan"), 1]}):
            with pytest.raises(MethodError) as exc:
                handlers.nav_hit_test(params)
            assert exc.value.hint
    finally:
        harness.close()


def test_nav_hit_test_is_dispatchable_and_in_mcp_read_surface() -> None:
    app = _qapp()
    harness = _HitHarness(app)
    try:
        assert "nav_hit_test" in METHODS
        handlers = _handlers(harness.window)
        point = _global_point(harness.row[0])
        result = handlers.handle("nav_hit_test", {"point": [point.x(), point.y()]})
        assert result["source"] == "live"

        repo_root = __import__("pathlib").Path(__file__).resolve().parents[2]
        mcp_dir = repo_root / "mcp-server"
        if str(mcp_dir) not in sys.path:
            sys.path.insert(0, str(mcp_dir))
        from app import catalog
        from app.live import LiveBackend

        assert "nav_hit_test" in LiveBackend.READ_METHODS
        tool = next(entry for entry in catalog.TOOLS if entry["name"] == "nav_hit_test")
        assert tool["annotations"]["readOnlyHint"] is True
        assert tool["inputSchema"]["required"] == ["point"]
        assert "point" in tool["outputSchema"]["properties"]
        ui_nav = next(entry for entry in catalog.TOOLS if entry["name"] == "ui_nav_state")
        assert "traces" in ui_nav["inputSchema"]["properties"]
        assert "trace_count" in ui_nav["outputSchema"]["properties"]
        nav_key = next(entry for entry in catalog.TOOLS if entry["name"] == "nav_key")
        step_props = nav_key["outputSchema"]["properties"]["steps"]["items"]["properties"]
        assert "trace" in step_props
    finally:
        harness.close()


class _StubClient:
    def __init__(self, answer: dict) -> None:
        self.answer = dict(answer)
        self.calls: list[tuple[str, dict]] = []

    def alive(self) -> bool:
        return True

    def call(self, method, params=None, *, retry_on_timeout=False):
        self.calls.append((method, dict(params or {})))
        return dict(self.answer)


def test_mcp_adapter_passes_traces_and_hit_test_point() -> None:
    repo_root = __import__("pathlib").Path(__file__).resolve().parents[2]
    mcp_dir = repo_root / "mcp-server"
    if str(mcp_dir) not in sys.path:
        sys.path.insert(0, str(mcp_dir))
    from app.live import LiveBackend

    client = _StubClient({"trace_count": 3, "traces": []})
    adapter = LiveBackend(client=client)
    result = adapter.ui_nav_state(client=client, traces=4)
    assert result["source"] == "live"
    assert client.calls[-1] == ("ui_nav_state", {"traces": 4})

    client2 = _StubClient({"source": "live", "why": "no widget at point"})
    adapter2 = LiveBackend(client=client2)
    result2 = adapter2.nav_hit_test(client=client2, point=[10, 20])
    assert result2["source"] == "live"
    assert client2.calls == [("nav_hit_test", {"point": [10, 20]})]


# --- host nav log sink + quiet legacy logging --------------------------------


def test_nav_trace_sink_silent_without_flag_and_one_warning_key_line_with_flag(
    monkeypatch, caplog
) -> None:
    app = _qapp()
    harness = _RowHarness(app)
    try:
        monkeypatch.delenv("UI_NAV_DEBUG", raising=False)
        monkeypatch.delenv("SLI_NAV_DEBUG", raising=False)
        monkeypatch.delenv("SLI_TOOLKIT_DEBUG", raising=False)
        assert install_navigation_trace_logging() is True
        manager = harness.manager
        assert manager is not None
        assert manager._nav_trace_listeners.count(
            __import__("core.nav_debug", fromlist=["_log_navigation_trace"])._log_navigation_trace
        ) == 1
        handlers = _handlers(harness.window)
        elements = _elements_by_id(handlers.ui_elements({}))
        first = next(
            row["id"]
            for row in elements.values()
            if row["role"] == "button" and row["label"] == "row0"
        )
        manager.clear_navigation_traces()
        caplog.clear()
        with caplog.at_level(logging.DEBUG, logger=APP_LOGGER_NAME):
            handlers.nav_key({"keys": "Down", "anchor": first})
        host_messages = [
            record.getMessage()
            for record in caplog.records
            if record.name == f"{APP_LOGGER_NAME}.nav"
        ]
        assert not any("[nav-trace]" in msg for msg in host_messages), host_messages
        assert not any("[nav] FocusIn" in msg for msg in host_messages), host_messages

        monkeypatch.setenv("UI_NAV_DEBUG", "1")
        assert install_navigation_trace_logging() is True
        assert manager._nav_trace_listeners.count(
            __import__("core.nav_debug", fromlist=["_log_navigation_trace"])._log_navigation_trace
        ) == 1
        manager.clear_navigation_traces()
        caplog.clear()
        # WARNING level only: the trace must be visible without --debug.
        with caplog.at_level(logging.WARNING, logger=APP_LOGGER_NAME):
            handlers.nav_key({"keys": "Down", "anchor": first})
        host_records = [
            record for record in caplog.records if record.name == f"{APP_LOGGER_NAME}.nav"
        ]
        key_lines = [
            record for record in host_records
            if "[nav-trace] key" in record.getMessage()
        ]
        assert len(key_lines) == 1, [r.getMessage() for r in host_records]
        assert key_lines[0].levelno == logging.WARNING
        for record in host_records:
            message = record.getMessage()
            assert "\n" not in message and "\r" not in message
    finally:
        harness.close()


def test_nav_trace_sink_emits_click_and_focus_lines(monkeypatch, caplog) -> None:
    app = _qapp()
    harness = _RowHarness(app)
    try:
        monkeypatch.setenv("UI_NAV_DEBUG", "1")
        assert install_navigation_trace_logging() is True
        manager = harness.manager
        assert manager is not None
        manager.clear_navigation_traces()
        harness.row[0].setFocus(Qt.FocusReason.OtherFocusReason)
        _pump(app)
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger=APP_LOGGER_NAME):
            QTest.mouseClick(
                harness.row[1],
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                harness.row[1].rect().center(),
            )
            _pump(app)
        host_records = [
            record for record in caplog.records
            if record.name == f"{APP_LOGGER_NAME}.nav"
        ]
        messages = [record.getMessage() for record in host_records]
        assert any("[nav-trace] click" in msg for msg in messages), messages
        assert any("[nav-trace] focus" in msg for msg in messages), messages
        for record in host_records:
            assert record.levelno == logging.WARNING
            assert "\n" not in record.getMessage() and "\r" not in record.getMessage()
    finally:
        harness.close()


def test_event_handler_no_longer_logs_focus_or_key_spam(monkeypatch, caplog) -> None:
    from types import SimpleNamespace

    from events.app_event_handler import EventHandler
    from events.drag_drop_handler import DragAndDropService

    app = _qapp()
    monkeypatch.delenv("UI_NAV_DEBUG", raising=False)
    doc = SimpleNamespace(image_list1=[], image_list2=[])
    dnd_service = DragAndDropService(
        SimpleNamespace(get_session_state_slot=lambda _slot: doc), parent=None
    )
    try:
        store = SimpleNamespace(
            viewport=SimpleNamespace(
                view_state=SimpleNamespace(showing_single_image_mode=0),
                interaction_state=SimpleNamespace(
                    pressed_keys=set(),
                    space_bar_pressed=False,
                    last_horizontal_movement_key=None,
                    last_vertical_movement_key=None,
                    last_spacing_movement_key=None,
                ),
            ),
            emit_viewport_change=lambda *_a, **_k: None,
        )
        presenter = SimpleNamespace(main_window_app=None, image_label_handler=None)
        handler = EventHandler(store, presenter)
        style_object = QObject()
        focus_in = QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.OtherFocusReason)
        focus_out = QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.OtherFocusReason)
        key_press = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier
        )
        caplog.clear()
        with caplog.at_level(logging.DEBUG, logger=APP_LOGGER_NAME):
            handler.eventFilter(style_object, focus_in)
            handler.eventFilter(style_object, focus_out)
            handler.eventFilter(style_object, key_press)
        messages = [record.getMessage() for record in caplog.records]
        assert not any("FOCUS →" in msg or "FOCUS ←" in msg for msg in messages), messages
        assert not any(msg.strip().startswith("KEY ") for msg in messages), messages
    finally:
        DragAndDropService._instance = None
        dnd_service.deleteLater()
        del app


def test_router_kbd_route_press_only_and_single_line(monkeypatch, caplog) -> None:
    from events.router import route_global_keyboard_event

    monkeypatch.setenv("UI_NAV_DEBUG", "1")

    class _Signal:
        def __init__(self):
            self.events = []

        def emit(self, event):
            self.events.append(event)

    class _KeyboardHandler:
        def __init__(self, result=True):
            self.calls = 0
            self.result = result

        def should_route_globally(self, event, watched):
            self.calls += 1
            return self.result

    class _Handler:
        def __init__(self):
            self.keyboard_handler = _KeyboardHandler(True)
            self.global_keyboard_press_event_signal = _Signal()
            self.global_keyboard_release_event_signal = _Signal()
            self.canvas_keyboard_press_event_signal = _Signal()
            self.canvas_keyboard_release_event_signal = _Signal()

    handler = _Handler()
    watched = [QObject(), QObject(), QObject()]

    release = QKeyEvent(
        QEvent.Type.KeyRelease, Qt.Key.Key_W, Qt.KeyboardModifier.NoModifier
    )
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=APP_LOGGER_NAME):
        for obj in watched:
            assert route_global_keyboard_event(handler, obj, release) is True
    assert not any(
        "[kbd-route]" in record.getMessage()
        for record in caplog.records
        if record.name == f"{APP_LOGGER_NAME}.nav"
    )
    assert handler.keyboard_handler.calls == len(watched), "routing still runs per call"

    press = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_W, Qt.KeyboardModifier.NoModifier
    )
    handler.keyboard_handler.calls = 0
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=APP_LOGGER_NAME):
        for obj in watched:
            assert route_global_keyboard_event(handler, obj, press) is True
    lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == f"{APP_LOGGER_NAME}.nav"
        and "[kbd-route]" in record.getMessage()
    ]
    assert len(lines) == 1, lines
    assert "Press -> GLOBAL" in lines[0]
    assert handler.keyboard_handler.calls == len(watched)
    assert handler.global_keyboard_press_event_signal.events == [press] * len(watched)


# --- nav_graph detail dump ---------------------------------------------------


def test_nav_graph_snapshot_and_json_include_regions_rows_controls(
    monkeypatch, capsys
) -> None:
    from devtools import nav_graph

    app = _qapp()
    host = QWidget()
    host.resize(420, 260)
    first = QPushButton("first", host)
    first.setGeometry(20, 20, 100, 30)
    first.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    second = QPushButton("second", host)
    second.setGeometry(20, 80, 100, 30)
    second.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    host.show()
    from core.nav_surfaces import NavRegion, declare_surface_region

    handle = declare_surface_region(
        host,
        NavRegion(
            id="graph-rows",
            owner=host,
            rows=lambda: [[first], [second]],
            edges={"down": "graph-rows"},
        ),
    )
    first.setFocus(Qt.FocusReason.OtherFocusReason)
    _pump(app)
    try:
        manager = nav_state.nav_manager()
        if manager is not None:
            manager.clear_navigation_traces()
        graph = nav_graph.snapshot(traces=5)
        assert graph.nodes
        assert graph.focus is not None
        assert "focus_reason" in graph.modality
        assert graph.trace_count == 0
        node = next(
            node for node in graph.nodes if "graph-rows" in node.regions
        )
        assert "graph-rows" in node.regions
        assert any(edge.startswith("graph-rows.down=") for edge in node.edges)
        region = next(
            item for item in node.region_details if item.get("id") == "graph-rows"
        )
        assert region["layout"]
        assert region["edges"].get("down") == "graph-rows"
        rows = region["rows"]
        assert len(rows) == 2
        controls = [control for row in rows for control in row]
        assert [c["widget"] for c in controls] == ["QPushButton", "QPushButton"]
        for control in controls:
            assert {
                "widget",
                "object_name",
                "name",
                "capabilities",
                "visible",
                "enabled",
                "focus_policy",
                "window_rect",
            } <= set(control)
            assert control["focus_policy"] == "StrongFocus"
            assert isinstance(control["window_rect"], list)
            assert len(control["window_rect"]) == 4

        monkeypatch.setattr(sys, "argv", ["nav_graph.py", "--dump", "--json", "--traces", "2"])
        code = nav_graph.main()
        assert code == 0
        out = capsys.readouterr().out
        data = json.loads(out)
        assert "focus" in data and "modality" in data and "trace_count" in data
        assert "traces" in data
        json_node = next(n for n in data["nodes"] if "graph-rows" in n["regions"])
        json_region = next(
            item for item in json_node["region_details"]
            if item.get("id") == "graph-rows"
        )
        assert json_region["rows"]
        assert json_region["edges"].get("down") == "graph-rows"

        monkeypatch.setattr(sys, "argv", ["nav_graph.py", "--dump"])
        code = nav_graph.main()
        assert code == 0
        human = capsys.readouterr().out
        assert "region graph-rows" in human
        assert "row 0: QPushButton" in human
        assert "rect=[" in human
    finally:
        handle.unregister()
        host.close()
        _pump(app)
