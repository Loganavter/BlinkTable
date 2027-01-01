"""Keyboard-navigation state + key delivery (``core.control.nav_state`` + ``nav_keys``).

The control channel must be able to answer "can a **keyboard** reach this
control?", and Qt focus cannot answer it: arrow keys belong to the toolkit's
canonical ``NavigationManager`` layers/regions, and whole surfaces (the Quick
Look overlay) handle keys in their own ``keyPressEvent`` while being owned by
no region. These tests pin the two tools that expose that model over a **real**
widget tree:

* ``ui_nav_state`` lists the live layers/regions, attributes the focused widget
  to its owning region, and reports an overlay's focusable children with
  ``owned_by_section: null`` — the honest "no region drives this" signal (the
  field name is the retained channel key);
* ``nav_key`` delivers a key to the widget a user's key would reach, focuses an
  ``anchor`` element first with the app's own focus reason, and reports the
  layer that took the key (``step:<region>`` / ``focus`` / ``unhandled``).

Falsification (written to be RED against a stub that reports Qt focus only):
* the owned assertion requires reading ``NavigationManager``'s canonical graph,
  so returning ``QApplication.focusWidget()`` alone fails;
* the overlay assertion requires the ownership walk — a tool that lists
  focusable children without ``owned_by_section`` fails;
* ``nav_key`` must move focus through the canonical key dispatch, so a
  re-implementation that focuses widgets itself fails the region verdict.

Runs offscreen only — no Xvfb (the supervisor runs the live proof).
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
from sli_ui_toolkit.widgets import Button

from core.control import nav_state
from core.control.nav_keys import NavMethodsMixin  # noqa: F401 (import check)
from core.control.handlers import ControlHandlers
from ui.actions.registry import ActionRegistry


class _TestOverlay(QWidget):
    """A visible in-window overlay with focusable children no region owns."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.first = Button(text="first", parent=self)
        self.second = Button(text="second", parent=self)
        layout.addWidget(self.first)
        layout.addWidget(self.second)


def _qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _pump(app: QApplication, seconds: float = 0.05) -> None:
    app.processEvents()
    app.processEvents()
    del seconds


def _handlers(window: QWidget) -> ControlHandlers:
    return ControlHandlers(window=window, app=QApplication.instance(), registry_provider=ActionRegistry)


def _elements_by_id(payload: dict) -> dict[str, dict]:
    return {row["id"]: row for row in payload["elements"]}


class _Harness:
    """A window with a region-owned row plus an unowned overlay."""

    def __init__(self, app: QApplication) -> None:
        self.window = QWidget()
        self.window.resize(320, 240)
        layout = QVBoxLayout(self.window)
        self.row = [Button(text=f"row{i}", parent=self.window) for i in range(2)]
        for button in self.row:
            layout.addWidget(button)
        self.overlay = _TestOverlay(self.window)
        self.overlay.show()
        self.window.show()
        self.manager = nav_state.nav_manager()
        from core.nav_surfaces import NavRegion, declare_surface_region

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

    def close(self) -> None:
        try:
            self.handle.unregister()
        except Exception:
            pass
        self.window.close()
        _pump(QApplication.instance())


def test_nav_state_reports_layers_regions_and_ownership() -> None:
    app = _qapp()
    harness = _Harness(app)
    try:
        handlers = _handlers(harness.window)
        state = handlers.ui_nav_state({})
        assert state["layers_count"] == len(state["layers"]) >= 1
        regions = [r["id"] for layer in state["layers"] for r in layer["regions"]]
        assert "main-rows" in regions, regions
        assert state["focus"] is not None
        assert state["owner_section"] == "main-rows"
        assert state["focus"]["owned_by_section"] == "main-rows"
        assert state["focus"]["focus_policy"] == "StrongFocus"
    finally:
        harness.close()


def test_overlay_children_are_listed_and_unowned() -> None:
    app = _qapp()
    harness = _Harness(app)
    try:
        handlers = _handlers(harness.window)
        state = handlers.ui_nav_state({})
        overlays = [
            row for row in state["overlays"] if row["widget"] == "_TestOverlay"
        ]
        assert overlays, [row["widget"] for row in state["overlays"]]
        overlay = overlays[0]
        assert overlay["children_total"] >= 2
        assert overlay["children"], "focusable children must be listed"
        for child in overlay["children"]:
            assert child["focus_policy"] != "NoFocus"
            assert child["owned_by_section"] is None, (
                f"{child['widget']} must read as unowned — no region drives it"
            )
    finally:
        harness.close()


def test_nav_key_delivers_through_the_owning_region() -> None:
    app = _qapp()
    harness = _Harness(app)
    try:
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
        assert result["count"] == 1
        step = result["steps"][0]
        assert step["handled"].startswith("section:"), step["handled"]
        assert step["focus_after"]["element_id"] == second, step["focus_after"]
        assert result["focus_is_ours"] is True
    finally:
        harness.close()


class _KeySink(QWidget):
    """A control whose own keyPressEvent accepts a key (the overlay pattern).

    Faster than a real overlay and pins the one case focus alone cannot show: a
    surface reacts *without* moving focus, so a verdict built only from focus
    and region ownership reports ``unhandled`` for a key that demonstrably did
    something.
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.hits = 0
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt name)
        if event.key() == Qt.Key.Key_Right:
            self.hits += 1
            event.accept()
            return
        super().keyPressEvent(event)


def test_nav_key_reports_a_surface_keypress_as_surface_not_unhandled() -> None:
    """A key a widget/surface itself handles must not read as 'lost'.

    Falsification: a verdict built from focus + region ownership alone returns
    ``unhandled`` here — the live Quick Look case (arrows walking the series
    while a lower control holds focus) was reported exactly that way before
    ``accepted`` was added.
    """
    from core.nav_surfaces import declare_surface_region, undeclare
    from sli_ui_toolkit.managers import NavRegion

    app = _qapp()
    harness = _Harness(app)
    sink = None
    try:
        sink = _KeySink(harness.window)
        sink.show()
        declare_surface_region(
            sink,
            NavRegion(
                id="key-sink",
                owner=sink,
                rows=[[sink]],
                edges={"right": "yield"},
            ),
        )
        sink.setFocus(Qt.FocusReason.OtherFocusReason)
        _pump(app)
        handlers = _handlers(harness.window)
        result = handlers.nav_key({"keys": "Right"})
        step = result["steps"][0]
        assert sink.hits == 1, "the surface's own handler must have run"
        assert step["accepted"] is True
        assert step["handled"] == "surface", step["handled"]
    finally:
        if sink is not None:
            undeclare(sink)
        harness.close()


def test_nav_key_on_an_unowned_widget_is_reported_unhandled() -> None:
    app = _qapp()
    harness = _Harness(app)
    try:
        handlers = _handlers(harness.window)
        elements = _elements_by_id(handlers.ui_elements({}))
        target = next(
            row["id"]
            for row in elements.values()
            if row["role"] == "button" and row["label"] == "first"
        )
        # Canonical root-owned surfaces bootstrap any descendant that has no
        # declared surface of its own; remove the window surface so the widget
        # is honestly unowned (as it was outside the old shadow anchor).
        harness.handle.unregister()
        result = handlers.nav_key({"keys": "Down", "anchor": target})
        step = result["steps"][0]
        assert step["owner_after"] is None
        assert step["handled"] in ("unhandled", "focus"), step["handled"]
    finally:
        harness.close()


def test_nav_key_rejects_an_unknown_element() -> None:
    app = _qapp()
    harness = _Harness(app)
    try:
        handlers = _handlers(harness.window)
        try:
            handlers.nav_key({"keys": "Down", "anchor": "nope@nowhere"})
        except Exception as exc:  # MethodError from resolve_element
            assert "nope@nowhere" in str(exc)
        else:  # pragma: no cover - the resolver must fail loudly
            raise AssertionError("an unknown anchor must fail, not silently focus nothing")
    finally:
        harness.close()
