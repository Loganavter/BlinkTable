"""Scrollable grid/list of recent project cards (row-window virtualized)."""
# Audit-Meta: pattern=state-machine reason="single virtualized grid view — grid_columns/visible_window/acquire/place pipeline"

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QGridLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from sli_ui_toolkit.managers import UiScale, scaled_px
from sli_ui_toolkit.widgets import Button, MarqueeState, OverlayScrollArea

from services.io.recent_projects import (
    VIEW_GRID,
    VIEW_LIST,
    RecentProjectRecord,
)
from tabs.session_picker.recent.cards import (
    apply_fixed_card_size,
    apply_list_card_size,
    build_grid_card,
    build_list_card,
    update_grid_card,
    update_list_card,
)
from ui.widgets.shelf.corner_cover import (
    ViewportCornerCover,
    ViewportCornerCoverSync,
)
from ui.widgets.shelf.layout import (
    GRID_CARD_H,
    GRID_CARD_W,
    ITEMS_MARGIN,
    ITEMS_MARGIN_BOTTOM,
    ITEMS_MARGIN_RIGHT,
    ITEMS_MARGIN_TOP,
    ITEMS_SPACING,
    LIST_CARD_H,
    PANEL_RADIUS,
    VIRTUAL_ROW_BUFFER,
    content_height_for_rows,
    grid_columns_for_width,
    grid_row_count,
    row_stride,
    scroll_viewport_height,
    visible_row_window,
)
from tabs.session_picker.recent import marquee
from ui.widgets.shelf.selection import (
    apply_card_selected,
    selection_accent_color,
)
from ui.widgets.shelf import OpaqueFillHost, apply_opaque_widget_fill


def _restore_updates(owner: QWidget, was_updating: bool) -> None:
    """Never leave updates disabled after a visible layout pass.

    Nested callers used to restore ``False`` and punch CSD holes on tab return.
    """
    owner.setUpdatesEnabled(True if owner.isVisible() else was_updating)


class RecentItemsView(QWidget):
    """Owns the scroll area + virtualized card window without shelf chrome.

    Only cards in the scroll viewport (+ ``VIRTUAL_ROW_BUFFER`` rows) are live
    ``Button`` widgets. Host height stays full-content so the scrollbar range
    is correct. Card identity for the live window is keyed by project path.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("RecentItemsView")
        self._records: list[RecentProjectRecord] = []
        self._view_mode = VIEW_GRID
        self._grid_columns = 1
        self._cards_by_path: dict[str, Button] = {}
        self._pool: list[Button] = []
        self._window: tuple[int, int] = (0, -1)
        self._tr: Callable[..., str] | None = None
        self._context = None
        self._on_activate: Callable[..., None] | None = None
        self._on_context_menu: Callable[[RecentProjectRecord], None] | None = None
        self._on_empty_context_menu: Callable[[object], None] | None = None
        self._content_width_provider: Callable[[], int] = lambda: 0
        self._max_viewport_height_provider: Callable[[], int] = lambda: 0
        self._on_viewport_height_changed: Callable[[], None] | None = None
        self._updates_owner: QWidget | None = None
        self._selection_paths: Callable[[], set[str]] = lambda: set()
        self._on_marquee_commit: Callable[[set[str], bool], None] | None = None
        self._on_marquee_preview: Callable[[set[str], bool], None] | None = None
        self._marquee_gesture: MarqueeState | None = None
        self._marquee_additive = False
        self._marquee_base: set[str] = set()
        self._selection_accent = selection_accent_color()
        self._keyboard_handoff = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        scroll = OverlayScrollArea(self)
        scroll.setObjectName("recent-scroll-area")
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        scroll.setFixedHeight(
            scroll_viewport_height(content_rows=1, card_h=GRID_CARD_H)
        )
        scroll.set_reserve_scrollbar_space(False)
        scroll.set_corner_radius(0)
        scroll.setAcceptDrops(True)
        scroll.setVisible(False)
        root.addWidget(scroll)
        self.scroll_area = scroll

        self.items_host = OpaqueFillHost()
        self.items_host.setObjectName("recent-items-host")
        self.items_host.setAcceptDrops(True)
        self.items_host.setMouseTracking(True)
        self.items_host.installEventFilter(self)
        scroll.setWidget(self.items_host)
        self.items_layout = QGridLayout()
        self.items_layout.setContentsMargins(
            scaled_px(ITEMS_MARGIN),
            scaled_px(ITEMS_MARGIN_TOP),
            scaled_px(ITEMS_MARGIN_RIGHT),
            scaled_px(ITEMS_MARGIN_BOTTOM),
        )
        self.items_layout.setHorizontalSpacing(scaled_px(ITEMS_SPACING))
        self.items_layout.setVerticalSpacing(scaled_px(ITEMS_SPACING))
        self.items_layout.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )

        self.corner_cover = ViewportCornerCover(scroll, radius=PANEL_RADIUS)
        self._corner_sync = ViewportCornerCoverSync(scroll, self.corner_cover)

        bar = scroll.verticalScrollBar()
        bar.valueChanged.connect(self._on_scroll_value_changed)

    def configure(
        self,
        *,
        translate: Callable[..., str],
        context,
        on_activate: Callable[..., None],
        on_context_menu: Callable[[RecentProjectRecord], None],
        content_width_provider: Callable[[], int],
        max_viewport_height_provider: Callable[[], int] | None = None,
        on_viewport_height_changed: Callable[[], None] | None = None,
        selection_paths: Callable[[], set[str]] | None = None,
        on_marquee_commit: Callable[[set[str], bool], None] | None = None,
        on_marquee_preview: Callable[[set[str], bool], None] | None = None,
        on_empty_context_menu: Callable[[object], None] | None = None,
    ) -> None:
        self._tr = translate
        self._context = context
        self._on_activate = on_activate
        self._on_context_menu = on_context_menu
        self._on_empty_context_menu = on_empty_context_menu
        self._content_width_provider = content_width_provider
        if max_viewport_height_provider is not None:
            self._max_viewport_height_provider = max_viewport_height_provider
        self._on_viewport_height_changed = on_viewport_height_changed
        if selection_paths is not None:
            self._selection_paths = selection_paths
        self._on_marquee_commit = on_marquee_commit
        self._on_marquee_preview = on_marquee_preview
        self._selection_accent = selection_accent_color(
            getattr(self, "_theme_manager", None)
        )

    @property
    def grid_columns(self) -> int:
        return self._grid_columns

    @property
    def live_card_count(self) -> int:
        return len(self._cards_by_path)

    def card_for(self, path: str) -> Button | None:
        return self._cards_by_path.get(path)

    def _ordered_live_cards(self) -> list[tuple[int, Button]]:
        """Live cards in record order (grid position = index → row/col)."""
        return [
            (index, card)
            for index, record in enumerate(self._records)
            if (card := self._cards_by_path.get(record.path)) is not None
        ]

    def _ensure_index_visible(self, index: int) -> None:
        """Scroll so the row containing ``index`` is inside the viewport.
        The scrollbar's valueChanged handler materializes the card window
        synchronously, so the target card becomes live before we focus it."""
        if not self._records or index < 0 or index >= len(self._records):
            return
        columns = max(1, self._grid_columns)
        row = index // columns
        stride = row_stride(self._card_h())
        top = max(0, row * stride)
        scroll = self.scroll_area.verticalScrollBar()
        current = scroll.value()
        viewport_h = max(1, self.scroll_area.viewport().height())
        if top < current:
            scroll.setValue(top)
        elif top + stride > current + viewport_h:
            scroll.setValue(max(0, top + stride - viewport_h))

    def navigate_focus(self, step: int) -> bool:
        """Move keyboard focus ``step`` cards forward (or backward if negative),
        wrapping, materializing the target row if it is off-screen.

        Moving upward/leftward past the first item invokes
        ``_keyboard_handoff`` (set by the session picker to hand focus back
        to the create-cards) instead of wrapping.
        """
        cards = self._ordered_live_cards()
        if not cards or len(self._records) < 1:
            return False
        from PySide6.QtWidgets import QApplication

        focused = QApplication.focusWidget()
        current = next(
            (index for index, card in cards if card is focused),
            None,
        )
        if current is None:
            target = 0 if step > 0 else len(self._records) - 1
        else:
            target = current + step
            if target < 0 and self._keyboard_handoff is not None:
                columns = max(1, self._grid_columns)
                return self._keyboard_handoff(current % columns)
            target %= len(self._records)
        self._ensure_index_visible(target)
        record = self._records[target]
        card = self._cards_by_path.get(record.path)
        if card is None:
            return False
        card.setFocus(Qt.FocusReason.OtherFocusReason)
        return True

    def activate_focused_card(self) -> bool:
        """Open the currently focused recent card (keyboard Enter)."""
        from PySide6.QtWidgets import QApplication

        focused = QApplication.focusWidget()
        for card in self._cards_by_path.values():
            if card is focused and self._on_activate is not None:
                self._on_activate(card._recent_record, card._recent_missing)
                return True
        return False

    def apply_selection(self, selected: set[str] | None = None) -> None:
        """Sync accent fill on live cards to ``selected`` (or provider)."""
        paths = self._selection_paths() if selected is None else selected
        accent = self._selection_accent
        for path, card in self._cards_by_path.items():
            apply_card_selected(card, path in paths, accent=accent)

    def refresh_selection_accent(self) -> None:
        from ui.widgets.shelf.marquee_plumbing import refresh_accent

        refresh_accent(
            self,
            selection_accent_color(getattr(self, "_theme_manager", None)),
        )
        self.apply_selection()

    def apply_surface_colors(self, *, content_bg: QColor, shelf_bg: QColor) -> None:
        apply_opaque_widget_fill(self.items_host, content_bg)
        apply_opaque_widget_fill(self.scroll_area.viewport(), content_bg)
        apply_opaque_widget_fill(self.scroll_area, content_bg)
        self.corner_cover.set_color(shelf_bg)
        self._corner_sync.sync()

    def resync_corner_cover(self) -> None:
        """Re-align the viewport corner cover after the host layout settles.

        Belt-and-suspenders alongside the scroll/viewport event filter in
        ``ViewportCornerCoverSync`` — called from ``RecentProjectsPanel.
        resizeEvent`` once Qt has finished laying out this frame, so a
        reflow that doesn't cleanly round-trip through the filtered Resize
        events still leaves the cover correctly positioned.
        """
        self._corner_sync.sync()

    def set_visible_for_content(self, has_items: bool) -> None:
        self.items_host.setVisible(has_items)
        self.scroll_area.setVisible(has_items)
        self.setVisible(has_items)

    def resolve_grid_columns(self) -> int:
        width = max(0, int(self._content_width_provider()))
        factor = UiScale.get_instance().factor()
        if factor != 1.0:
            width = int(width / factor)
        return grid_columns_for_width(width)

    def sizeHint(self) -> QSize:  # noqa: N802
        """Report the scroll's height so the parent layout never sizes this
        view shorter than the scroll (the scroll's own sizeHint is invalid).
        Without this, a stale hint lets the panel layout hand the slack to the
        header bar, which then feeds back into the viewport height calc."""
        base = super().sizeHint()
        return QSize(base.width(), self.scroll_area.height())

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if marquee.event_filter(self, watched, event):
            return True
        # FM background menu: right-click on empty host opens Sort by / View.
        try:
            from PySide6.QtGui import QMouseEvent as _QMouseEvent

            host = getattr(self, "items_host", None)
            if (
                host is not None
                and watched is host
                and event.type() == QEvent.Type.MouseButtonPress
                and isinstance(event, _QMouseEvent)
                and event.button() == Qt.MouseButton.RightButton
            ):
                try:
                    pos = event.position().toPoint()
                except Exception:
                    pos = None
                try:
                    child = host.childAt(pos) if pos is not None else None
                except Exception:
                    child = None
                if child is None and callable(getattr(self, "_on_empty_context_menu", None)):
                    try:
                        global_pos = host.mapToGlobal(pos) if pos is not None else None
                    except Exception:
                        global_pos = None
                    self._on_empty_context_menu(global_pos)
                    return True
        except Exception:
            pass
        return super().eventFilter(watched, event)

    def rebuild(
        self,
        *,
        records: list[RecentProjectRecord],
        view_mode: str,
        updates_owner: QWidget,
    ) -> None:
        self.sync(
            records=records,
            view_mode=view_mode,
            updates_owner=updates_owner,
        )

    def sync(
        self,
        *,
        records: list[RecentProjectRecord],
        view_mode: str,
        updates_owner: QWidget,
    ) -> None:
        was_updating = updates_owner.updatesEnabled()
        updates_owner.setUpdatesEnabled(False)
        try:
            self._updates_owner = updates_owner
            mode_changed = view_mode != self._view_mode
            now_empty = not records
            self._records = list(records)
            self._view_mode = view_mode
            self.set_visible_for_content(not now_empty)

            if now_empty:
                self._destroy_all_cards()
                self._clear_pool()
                self._window = (0, -1)
                self.sync_scroll_viewport_height()
                return

            if mode_changed:
                # Capture focus before the teardown so it can land on the
                # nearest rebuilt card instead of resetting to the top.
                doomed_focus = self._focused_record_index()
                self._destroy_all_cards()
                self._clear_pool()
                self._window = (0, -1)
            else:
                doomed_focus = None

            if self._view_mode == VIEW_LIST:
                self._grid_columns = 1
            else:
                self._grid_columns = self.resolve_grid_columns()

            self.sync_scroll_viewport_height()
            self._refresh_visible_window(force=True)
            if doomed_focus is not None:
                self._restore_focus_after_recycle(doomed_focus)
        finally:
            _restore_updates(updates_owner, was_updating)

    def retranslate_cards(self) -> None:
        if not self._records or self._tr is None:
            return
        updater = (
            update_list_card if self._view_mode == VIEW_LIST else update_grid_card
        )
        for record in self._records:
            card = self._cards_by_path.get(record.path)
            if card is None:
                continue
            updater(
                card,
                record,
                translate=self._tr,
                context=self._context,
            )

    def reflow_columns_now(self) -> bool:
        """Re-place grid cards for the CURRENT width in this frame.

        The resize path deferred the whole relayout by one event-loop turn, so
        the frame right after a window resize painted the OLD column count into
        the NEW width — the extra column clipped at the right edge ("part of the
        buttons is missing") and then every card moved on the next frame
        ("the position changes afterwards"). The column count needs only the
        width, which is already final inside ``resizeEvent``; the viewport
        HEIGHT still depends on the page layout, so that stays deferred.
        """
        if self._view_mode != VIEW_GRID or not self._records:
            return False
        columns = self.resolve_grid_columns()
        if columns == self._grid_columns:
            return False
        self._grid_columns = columns
        self._refresh_visible_window(force=True)
        return True

    def relayout_grid_if_needed(self, *, updates_owner: QWidget) -> bool:
        if self._view_mode != VIEW_GRID or not self._records:
            return False
        columns = self.resolve_grid_columns()
        columns_changed = columns != self._grid_columns
        was_updating = updates_owner.updatesEnabled()
        updates_owner.setUpdatesEnabled(False)
        try:
            self._updates_owner = updates_owner
            if columns_changed:
                self._grid_columns = columns
            # Re-sync the viewport height even when the column count is stable:
            # it depends on the available window space, which changes on resize.
            self.sync_scroll_viewport_height()
            self._refresh_visible_window(force=columns_changed)
            return True
        finally:
            _restore_updates(updates_owner, was_updating)

    def relayout_list_if_needed(self, *, updates_owner: QWidget) -> bool:
        if self._view_mode != VIEW_LIST or not self._records:
            return False
        was_updating = updates_owner.updatesEnabled()
        updates_owner.setUpdatesEnabled(False)
        try:
            self._updates_owner = updates_owner
            self.sync_scroll_viewport_height()
            self._refresh_visible_window(force=True)
            return True
        finally:
            _restore_updates(updates_owner, was_updating)

    def reapply_scaled_geometry(self, *, updates_owner: QWidget) -> None:
        """Re-apply scale-dependent geometry after a live UiScale change.

        Layout margins/spacings and the scroll/card sizes are captured at
        build time through ``scaled_px``; when the factor changes at runtime
        those plain px go stale (the cards themselves resize via ``Button.
        on_scale_changed``, but the grid columns, scroll height, and host
        size would stay frozen at the old factor until the next app start).
        No updates toggling here: the scale fan-out already suspends
        top-level paints, and toggling would re-enable this subtree
        mid-freeze (see ``_restore_updates``).
        """
        self.items_layout.setContentsMargins(
            scaled_px(ITEMS_MARGIN),
            scaled_px(ITEMS_MARGIN_TOP),
            scaled_px(ITEMS_MARGIN_RIGHT),
            scaled_px(ITEMS_MARGIN_BOTTOM),
        )
        self.items_layout.setHorizontalSpacing(scaled_px(ITEMS_SPACING))
        self.items_layout.setVerticalSpacing(scaled_px(ITEMS_SPACING))
        self._updates_owner = updates_owner
        if not self._records:
            return
        if self._view_mode == VIEW_LIST:
            self._grid_columns = 1
        else:
            self._grid_columns = self.resolve_grid_columns()
        self.sync_scroll_viewport_height()
        self._refresh_visible_window(force=True)

    def sync_scroll_viewport_height(self) -> None:
        count = len(self._records)
        if count <= 0:
            self.scroll_area.setVisible(False)
            self.items_host.setMinimumHeight(0)
            self.items_host.resize(self.items_host.width(), 0)
            return
        if self._view_mode == VIEW_LIST:
            rows = count
            card_h = LIST_CARD_H
        else:
            columns = max(1, self._grid_columns)
            rows = grid_row_count(count, columns)
            card_h = GRID_CARD_H
        needed = content_height_for_rows(rows, card_h=card_h)
        viewport = scroll_viewport_height(
            content_rows=rows,
            card_h=card_h,
            max_height=self._max_viewport_height_provider(),
        )
        width = max(self.scroll_area.viewport().width(), self._content_width_provider())
        self.items_host.setMinimumSize(max(1, int(width)), needed)
        self.items_host.resize(max(1, int(width)), needed)
        prev_h = self.scroll_area.height()
        self.scroll_area.setFixedHeight(viewport)
        if prev_h != viewport and self._on_viewport_height_changed is not None:
            self._on_viewport_height_changed()

    def _on_scroll_value_changed(self, _value: int) -> None:
        self._refresh_visible_window(force=False)

    def _card_h(self) -> int:
        return LIST_CARD_H if self._view_mode == VIEW_LIST else GRID_CARD_H

    def _total_rows(self) -> int:
        count = len(self._records)
        if count <= 0:
            return 0
        if self._view_mode == VIEW_LIST:
            return count
        return grid_row_count(count, max(1, self._grid_columns))

    def _compute_window(self) -> tuple[int, int]:
        return visible_row_window(
            self.scroll_area.verticalScrollBar().value(),
            self.scroll_area.viewport().height(),
            row_stride_px=row_stride(self._card_h()),
            total_rows=self._total_rows(),
            buffer=VIRTUAL_ROW_BUFFER,
        )

    def _paths_for_window(self, first_row: int, last_row: int) -> list[str]:
        if last_row < first_row or not self._records:
            return []
        columns = max(1, self._grid_columns)
        if self._view_mode == VIEW_LIST:
            start = first_row
            end = last_row + 1
        else:
            start = first_row * columns
            end = (last_row + 1) * columns
        end = min(end, len(self._records))
        start = max(0, start)
        return [self._records[i].path for i in range(start, end)]

    def _refresh_visible_window(self, *, force: bool) -> None:
        if not self._records:
            return
        first, last = self._compute_window()
        if not force and (first, last) == self._window:
            self._place_live_cards(first, last)
            self.apply_selection()
            return
        self._window = (first, last)
        wanted = set(self._paths_for_window(first, last))
        # Focus-preserving recycle: if the focused card scrolls out, remember
        # its record index so focus moves to the nearest still-live card —
        # never teleports to index 0 and never drops to no-focus.
        focused_index = self._focused_record_index()

        for path in list(self._cards_by_path):
            if path not in wanted:
                self._recycle_card(path)

        records_by_path = {r.path: r for r in self._records}
        for path in wanted:
            record = records_by_path.get(path)
            if record is None:
                continue
            card = self._cards_by_path.get(path)
            if card is None:
                card = self._acquire_card(record)
                self._cards_by_path[path] = card
            else:
                self._update_card(card, record)
            card.show()

        self._place_live_cards(first, last)
        self.apply_selection()
        self._restore_focus_after_recycle(focused_index)

    def _focused_record_index(self) -> int | None:
        """Record index of the currently focused live card, if any."""
        try:
            from PySide6.QtWidgets import QApplication

            focused = QApplication.focusWidget()
        except Exception:
            return None
        if focused is None:
            return None
        for index, record in enumerate(self._records):
            card = self._cards_by_path.get(record.path)
            if card is not None and card is focused:
                return index
        return None

    def _restore_focus_after_recycle(self, focused_index: int | None) -> None:
        """Move focus to the nearest live card when recycling stole it."""
        if focused_index is None:
            return
        try:
            from PySide6.QtWidgets import QApplication

            focused = QApplication.focusWidget()
        except Exception:
            return
        live = set(self._cards_by_path.values())
        if focused is not None and focused in live:
            return  # focus survived on a live card — nothing to do
        # Nearest live record to the old index (outward search, not 0).
        total = len(self._records)
        for step in range(total):
            for candidate in (focused_index + step, focused_index - step):
                if 0 <= candidate < total:
                    card = self._cards_by_path.get(self._records[candidate].path)
                    if card is not None:
                        try:
                            card.setFocus(Qt.FocusReason.OtherFocusReason)
                        except Exception:
                            pass
                        return
        # No live cards at all — leave focus alone.

    def _place_live_cards(self, first_row: int, last_row: int) -> None:
        if last_row < first_row:
            return
        card_h = self._card_h()
        stride = row_stride(card_h)
        columns = max(1, self._grid_columns)
        host_w = max(self.items_host.width(), self._content_width_provider())
        list_right_inset = scaled_px(ITEMS_MARGIN) + self.scroll_area.overlay_scrollbar_inset()
        list_w = max(1, int(host_w) - scaled_px(ITEMS_MARGIN) - list_right_inset)

        for index, record in enumerate(self._records):
            card = self._cards_by_path.get(record.path)
            if card is None:
                continue
            if self._view_mode == VIEW_LIST:
                row = index
                x = scaled_px(ITEMS_MARGIN)
                w = list_w
                apply_list_card_size(card, LIST_CARD_H)
            else:
                row, col = divmod(index, columns)
                x = scaled_px(ITEMS_MARGIN + col * (GRID_CARD_W + ITEMS_SPACING))
                w = scaled_px(GRID_CARD_W)
                apply_fixed_card_size(card, GRID_CARD_W, GRID_CARD_H)
            if row < first_row or row > last_row:
                continue
            y = scaled_px(ITEMS_MARGIN_TOP) + row * stride
            card.setGeometry(x, y, w, scaled_px(card_h))
            card.raise_()

    def _card_kwargs(self) -> dict:
        return {
            "parent": self.items_host,
            "translate": self._tr,
            "context": self._context,
            "on_activate": self._on_activate,
            "on_context_menu": self._on_context_menu,
        }

    def _recycle_card(self, path: str) -> None:
        card = self._cards_by_path.pop(path, None)
        if card is None:
            return
        apply_card_selected(card, False, accent=self._selection_accent)
        card.hide()
        if len(self._pool) < 24:
            card.setParent(self)
            self._pool.append(card)
        else:
            self._discard_card_widget(card)

    def _acquire_card(self, record: RecentProjectRecord) -> Button:
        if self._pool:
            card = self._pool.pop()
            card.setParent(self.items_host)
            self._update_card(card, record)
            return card
        builder = (
            build_list_card if self._view_mode == VIEW_LIST else build_grid_card
        )
        return builder(record, **self._card_kwargs())

    def _update_card(self, card: Button, record: RecentProjectRecord) -> None:
        updater = (
            update_list_card if self._view_mode == VIEW_LIST else update_grid_card
        )
        updater(
            card,
            record,
            translate=self._tr,
            context=self._context,
        )

    def _destroy_all_cards(self) -> None:
        for path in list(self._cards_by_path):
            self._discard_card_widget(self._cards_by_path.pop(path))
        self._cards_by_path.clear()

    def _clear_pool(self) -> None:
        for card in self._pool:
            self._discard_card_widget(card)
        self._pool.clear()

    @staticmethod
    def _discard_card_widget(widget: QWidget) -> None:
        widget.hide()
        widget.setParent(None)
        widget.deleteLater()


def request_window_chrome_refresh(widget: QWidget) -> None:
    """Re-apply CSD bottom clip after the shelf height changes in-place."""
    win = widget.window()
    if win is None:
        return
    apply_mask = getattr(win, "_apply_rounded_mask", None)

    def _refresh() -> None:
        # The singleShot is not parented: the window may be destroyed before
        # it fires (teardown after a shelf-height change), and touching a
        # deleted C++ object raises inside the event loop — poisoning every
        # later test's loop. Guard the window explicitly.
        try:
            import shiboken6

            if not shiboken6.Shiboken.isValid(win):
                return
        except Exception:
            pass
        if callable(apply_mask):
            try:
                apply_mask()
            except Exception:
                pass
        win.update()

    QTimer.singleShot(0, _refresh)
