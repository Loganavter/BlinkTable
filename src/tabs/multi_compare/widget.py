"""Main widget for multi-compare tab — composes toolbar + GL grid + footer."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QPainter,
)
from PySide6.QtWidgets import QVBoxLayout, QWidget

from sli_ui_toolkit.widgets import Switch

from tabs.multi_compare.context_menu import MultiCompareContextMenuProvider
from tabs.multi_compare.models import MultiCompareState
from tabs.multi_compare.scene import MultiCompareStore, actions
from tabs.multi_compare.ui import chrome, divider_sync, drag_drop, font_settings_sync
from tabs.multi_compare.ui.canvas_widget import MultiCompareCanvasWidget
from tabs.multi_compare.ui.footer import MultiCompareFooter
from tabs.multi_compare.ui.toolbar import MultiCompareToolbar
from tabs.multi_compare.icons import Icon
from tabs.multi_compare.use_cases import placement
from ui.context_menu.manager import install_context_menu_provider
from ui.widgets.font_settings_flyout import FontSettingsFlyout
from ui.widgets.startup_placeholder import StartupPlaceholder
from ui.widgets.glass_hud import ZoomIndicator

FOCUS_DIM_COLOR = QColor(0, 0, 0, 235)


class _FocusDimOverlay(QWidget):
    """Translucent-black chrome dimmer shown while a slot is focused.

    Paints directly (no ``setStyleSheet`` -- disallowed outside theme infra,
    see ``tests/contracts/test_no_manual_theming.py``) so it stays a plain
    always-on-top rect regardless of the active theme/palette. Swallows any
    click landing on it and reports it via ``on_click`` (used to exit focus),
    rather than passing through to the toolbar/footer widgets underneath.
    """

    def __init__(self, parent: QWidget, *, on_click) -> None:
        super().__init__(parent)
        self._on_click = on_click

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), FOCUS_DIM_COLOR)
        painter.end()

    def mousePressEvent(self, event) -> None:
        self._on_click()
        event.accept()


class MultiCompareFontSettingsFlyout(FontSettingsFlyout):
    """Multi-compare subset of the shared filename text flyout.

    Adds the multi-compare-only master switch (``Show text``) and drops the
    image-compare placement radios. The switch is a *model* toggle: it
    dispatches ``label_settings.visible``, so live and export hide the labels
    together (single ``CompositionPlan``), and the styling below stays put for
    a later re-enable.
    """

    labels_visibility_changed = Signal(bool)

    def __init__(self, parent: QWidget, *, translate) -> None:
        self._translate = translate
        super().__init__(parent)
        self._placement_label.hide()
        for radio in self._pos_radios.values():
            radio.hide()

        self.show_text_switch = Switch(parent=self)
        # Model default is "labels on"; the open path re-syncs the restored
        # value (``sync_font_settings_flyout`` -> ``set_labels_visible``).
        self.show_text_switch.setChecked(True)
        self._show_text_label = self.add_row(
            "", self.show_text_switch, label_pixel_size=14
        )
        # Master toggle belongs at the top: the rest of the rows only style
        # what it shows.
        row = self._show_text_label.parentWidget()
        self.content_layout.removeWidget(row)
        self.content_layout.insertWidget(0, row)
        self.show_text_switch.checkedChanged.connect(self.labels_visibility_changed)
        self._show_text_label.setText(self._tr("label.show_text"))
        # Base ``__init__`` tagged chrome before this switch existed; re-tag
        # so Find Action can resolve/pulse every visible row of this flyout.
        self._tag_find_action_chrome()

    def _tag_find_action_chrome(self) -> None:
        from ui.widgets.font_settings_search import tag_font_settings_flyout

        tag_font_settings_flyout(
            self, include_placement=False, include_visibility=True
        )

    def _tr(self, key: str) -> str:
        return self._translate(key, key.rsplit(".", 1)[-1].replace("_", " ").title())

    def _retranslate(self) -> None:
        super()._retranslate()
        label = getattr(self, "_show_text_label", None)
        if label is not None:
            label.setText(self._tr("label.show_text"))

    def set_labels_visible(self, visible: bool) -> None:
        blocker = QSignalBlocker(self.show_text_switch)
        try:
            self.show_text_switch.setChecked(bool(visible))
        finally:
            del blocker

    def labels_visible(self) -> bool:
        return self.show_text_switch.isChecked()


class MultiCompareWidget(QWidget):
    """Composite widget: toolbar + GL grid + footer + smart DnD.

    State lives in a local Redux-style ``MultiCompareStore``. UI changes go
    through ``self.store.dispatch(...)``; the widget re-pushes the new state
    into the canvas via the store subscription.
    """

    images_dropped = Signal(list, object, object)
    add_requested = Signal()
    save_requested = Signal()
    quick_save_requested = Signal()
    settings_requested = Signal()
    help_requested = Signal()
    divider_color_picker_requested = Signal()

    def __init__(
        self,
        parent=None,
        *,
        translate=None,
        lang_provider=None,
        context=None,
    ):
        super().__init__(parent)
        # Bound facade over the core Dispatcher + active session slot; the
        # session slot is the single source of truth (state-unification-plan, private
        # improve-imgsli-internal-docs repo).
        core_store = getattr(context, "store", None) if context is not None else None
        self.store = MultiCompareStore(core_store=core_store)
        self._context = context

        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(400, 300)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.toolbar = MultiCompareToolbar(self)
        self._canvas_container = QWidget(self)
        canvas_container_layout = QVBoxLayout(self._canvas_container)
        canvas_container_layout.setContentsMargins(0, 0, 0, 0)
        canvas_container_layout.setSpacing(0)
        self.canvas = MultiCompareCanvasWidget(self._canvas_container, translate=translate)
        self.canvas._ffd_primary = True
        canvas_container_layout.addWidget(self.canvas)
        self.footer = MultiCompareFooter(self)

        # Dims everything outside the canvas (toolbar/footer) while a slot is
        # focused (single-click on a leaf, see drag_drop_overlay's
        # end_slot_press) -- the canvas itself already shows just that one
        # image full-size via composition_builder's focused_slot_id handling,
        # so only the surrounding chrome needs the translucent-black cue.
        self._focus_dim_toolbar = _FocusDimOverlay(self, on_click=self._exit_focus)
        self._focus_dim_footer = _FocusDimOverlay(self, on_click=self._exit_focus)
        self._focus_dim_toolbar.hide()
        self._focus_dim_footer.hide()

        self._translate = translate or (lambda _key, default=None: default or _key)
        self._pending_duplicate_source: int | None = None
        self._pending_paste_paths: list[Path] | None = None
        self._divider_toolbar_sync_pending = False
        self._context_menu_provider = install_context_menu_provider(
            MultiCompareContextMenuProvider(self)
        )
        self.font_settings_flyout = MultiCompareFontSettingsFlyout(
            self,
            translate=self._translate,
        )
        self.font_settings_flyout.hide()
        self._font_popup_open = False

        layout.addWidget(self.toolbar)
        layout.addWidget(self._canvas_container, 1)
        layout.addWidget(self.footer)

        self.canvas.set_dispatch(self.store.dispatch)
        self.canvas.set_state(self.store.state)
        self.store.subscribe(self._on_store_change)
        self.toolbar.add_clicked.connect(self.add_requested)
        self.toolbar.text_settings_clicked.connect(self._toggle_font_settings_flyout)
        self.toolbar.quick_save_clicked.connect(self.quick_save_requested)
        self.toolbar.settings_clicked.connect(self.settings_requested)
        self.toolbar.help_clicked.connect(self.help_requested)
        self.toolbar.divider_visible_toggled.connect(self._on_divider_visible_toggled)
        self.toolbar.divider_width_changed.connect(self._on_divider_width_changed)
        self.toolbar.divider_color_clicked.connect(self.divider_color_picker_requested)
        self.footer.save_clicked.connect(self.save_requested)
        self._sync_divider_toolbar()

        self._startup_placeholder = StartupPlaceholder(
            self, target_widget=self._canvas_container
        )
        self._startup_placeholder.set_background_color(
            self.canvas._theme_or_palette_bg()
        )
        self._startup_placeholder.raise_()
        self.canvas.firstFrameRendered.connect(self._on_first_frame)

        from tabs.multi_compare.first_frame_debug import mc_first_frame_debug

        mc_first_frame_debug(self.canvas, "startup placeholder raised")

        self.zoom_indicator = ZoomIndicator(
            self._canvas_container,
            lang_provider=lang_provider or (lambda: "en"),
            target_widget=self.canvas,
            reset_icon=Icon.SYNC,
        )
        self.zoom_indicator.btn_zoom_reset.clicked.connect(
            lambda: self.store.dispatch(actions.reset_view())
        )
        self._sync_zoom_indicator()
        self.font_settings_flyout.settings_changed.connect(
            self._on_font_settings_changed
        )
        self.font_settings_flyout.labels_visibility_changed.connect(
            self._on_labels_visibility_changed
        )
        self.font_settings_flyout.closed.connect(self._on_font_settings_closed)
        drag_drop.install_in_window_drop_target(self)
        self.destroyed.connect(self._on_destroyed_drop_target)

    def _on_destroyed_drop_target(self, *_args) -> None:
        drag_drop.remove_in_window_drop_target(self)

    def _sync_zoom_indicator(self) -> None:
        chrome.sync_zoom_indicator(self)

    def _on_first_frame(self) -> None:
        chrome.on_first_frame(self)

    def _release_transition_mask(self) -> None:
        chrome.release_transition_mask(self)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        chrome.resize_event(self, event)

    def _exit_focus(self) -> None:
        chrome.exit_focus(self)

    def _sync_focus_dim_overlays(self) -> None:
        chrome.sync_focus_dim_overlays(self)

    def hideEvent(self, event):
        super().hideEvent(event)
        chrome.hide_event(self, event)

    def showEvent(self, event):
        super().showEvent(event)
        chrome.show_event(self, event)
        try:
            canvas = getattr(self, "canvas", None)
            if canvas is not None and hasattr(canvas, "flush_stale_composition"):
                canvas.flush_stale_composition()
        except Exception:
            pass

    @property
    def state(self) -> MultiCompareState:
        return self.store.state

    def refresh_from_session(self) -> None:
        """Re-read the active session's slot and push it to the canvas.

        Called on session switch / restore: with the slot authoritative, no
        ``replace_state`` round-trip is needed — just re-render from the
        bound session's current state.
        """
        self._on_store_change(None, self.store.state)

    def _on_store_change(self, _action, new_state: MultiCompareState) -> None:
        divider_sync.on_store_change(self, _action, new_state)

    def sync_divider_toolbar(self) -> None:
        divider_sync.sync_divider_toolbar(self)

    def _sync_divider_toolbar(self) -> None:
        divider_sync._sync_divider_toolbar(self)

    def _on_divider_visible_toggled(self, visible: bool) -> None:
        divider_sync.on_divider_visible_toggled(self, visible)

    def _on_divider_width_changed(self, width: int) -> None:
        divider_sync.on_divider_width_changed(self, width)

    def apply_divider_color(self, color: QColor) -> None:
        divider_sync.apply_divider_color(self, color)

    def _sync_font_settings_flyout(self) -> None:
        font_settings_sync.sync_font_settings_flyout(self)

    def _toggle_font_settings_flyout(self) -> None:
        font_settings_sync.toggle_font_settings_flyout(self)

    def show_font_settings_flyout(self) -> None:
        """Open the text flyout without toggle-close (Find Action reveal/run)."""
        font_settings_sync.show_font_settings_flyout(self)

    def _on_font_settings_closed(self) -> None:
        font_settings_sync.on_font_settings_closed(self)

    def _on_font_settings_changed(
        self,
        size: int,
        weight: int,
        color: QColor,
        bg_color: QColor,
        draw_bg: bool,
        _placement: str,
        opacity: int,
    ) -> None:
        font_settings_sync.on_font_settings_changed(
            self, size, weight, color, bg_color, draw_bg, _placement, opacity
        )

    def _on_labels_visibility_changed(self, visible: bool) -> None:
        font_settings_sync.on_labels_visibility_changed(self, visible)

    def add_image_auto(
        self, path: Path, label: str = "",
        *, leaf_entries=None,
    ) -> int | None:
        """Append an image by splitting the largest leaf along its longer axis."""
        return placement.add_image_auto(self, path, label, leaf_entries=leaf_entries)

    def add_image_at(
        self,
        path: Path,
        label: str,
        target_path: tuple[int, ...] | None,
        side: str | None,
        target_root: bool,
        *,
        leaf_entries=None,
    ) -> int | None:
        return placement.add_image_at(
            self, path, label, target_path, side, target_root,
            leaf_entries=leaf_entries,
        )

    def _pick_auto_target(self, leaf_entries=None) -> tuple[tuple[int, ...], str]:
        """Pick the existing leaf with the largest rect; split along its longer axis."""
        return placement.pick_auto_target(self, leaf_entries=leaf_entries)

    def remove_slot(self, slot_id: int) -> None:
        """Remove a slot, preferring the controller's cancel-aware path.

        ``controller.remove_slot`` aborts inflight preview/full decodes
        first (``preview_decode.remove_slot_with_cancel``); the direct
        ``placement.remove_slot`` dispatch below is the headless/fake
        fallback (no controller bound yet) — same end state, no cancel.
        """
        try:
            ctrl = getattr(self, "_controller", None)
        except Exception:
            ctrl = None
        remove = getattr(ctrl, "remove_slot", None)
        if callable(remove):
            try:
                remove(slot_id)
                return
            except Exception:
                pass
        placement.remove_slot(self, slot_id)

    def reset_view(self) -> None:
        placement.reset_view(self)

    def can_accept_drop(self, payload: dict) -> bool:
        """In-window row-drag target protocol (``DragAndDropService``)."""
        return drag_drop.in_window_drop_accepts(self, payload)

    def update_drop_indicator(self, global_pos) -> None:
        drag_drop.update_in_window_drop_preview(self, global_pos)

    def clear_drop_indicator(self) -> None:
        drag_drop.clear_in_window_drop_preview(self)

    def handle_drop(self, payload: dict, global_pos) -> None:
        drag_drop.finish_in_window_drop(self, payload, global_pos)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        drag_drop.drag_enter_event(self, event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        drag_drop.drag_move_event(self, event)

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        drag_drop.drag_leave_event(self, event)

    def dropEvent(self, event: QDropEvent) -> None:
        drag_drop.drop_event(self, event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and drag_drop.has_pending_placement(self):
            drag_drop.cancel_pending_placements(self)
            event.accept()
            return
        self.canvas.keyPressEvent(event)

    def begin_pending_duplicate(self, source_slot_id: int) -> None:
        drag_drop.begin_pending_duplicate(self, source_slot_id)

    def begin_pending_paste(self, paths: list[Path]) -> None:
        """Enter external DnD placement: highlight under cursor, click to drop."""
        drag_drop.begin_pending_paste(self, paths)

    def eventFilter(self, watched, event) -> bool:
        return drag_drop.event_filter(self, watched, event)

    def _finalize_pending_paste(
        self,
        target_path: tuple[int, ...] | None,
        side: str | None,
        target_root: bool,
    ) -> None:
        drag_drop.finalize_pending_paste(self, target_path, side, target_root)