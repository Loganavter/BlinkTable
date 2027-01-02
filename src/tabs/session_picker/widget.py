# Audit-Meta: pattern=thin-owner reason="session_picker page — thin owner delegating to SessionPickerWidget + RecentProjectsPanel"
"""Home-page style new-session picker."""

from __future__ import annotations

import logging
from functools import partial
from typing import Callable

from PySide6.QtCore import QLineF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QVBoxLayout, QWidget
from sli_ui_toolkit.i18n import translatable_callback
from sli_ui_toolkit.icons import lazy_icon
from sli_ui_toolkit.managers import scaled_px
from sli_ui_toolkit.ui.managers import connect_ui_metrics
from sli_ui_toolkit.ui.widgets.buttons import ButtonRow
from sli_ui_toolkit.widgets import (
    Button,
    ButtonRegion,
    DEFER_CLICK_AWAIT_RIPPLE,
    HorizontalSplit,
    OverlayScrollArea,
    Text,
    ThemedWidget,
)

from core.plugin_system.discovery_scan import iter_tab_entry_points
from core.session_blueprints import SessionBlueprint
from tabs.session_picker.geometry import (
    SESSION_PICKER_PAGE_MIN_HEIGHT,
    SESSION_PICKER_PAGE_MIN_WIDTH,
    SESSION_PICKER_WINDOW_MIN_HEIGHT,
    SESSION_PICKER_WINDOW_MIN_WIDTH,
)
from tabs.session_picker.icons import Icon as SessionPickerIcon, get_icon as get_session_picker_icon
from tabs.session_picker.recent.panel import RecentProjectsPanel
from ui.theming import resolve_theme_color, try_resolve_theme_color
from core.log_names import APP_LOGGER_NAME

logger = logging.getLogger(APP_LOGGER_NAME)

HIDDEN_SESSION_TYPES = frozenset({"session_picker"})

_TOKEN_WINDOW = "Window"
_TOKEN_SURFACE_BG = "surface.background"


def _themed_or_fallback(manager, token: str, fallback: QColor | str) -> QColor:
    """Resolve theme token with hardcoded fallback to preserve visual."""
    try:
        if manager is not None:
            resolved = try_resolve_theme_color(manager, token)
            if resolved is not None and resolved.isValid():
                return QColor(resolved)
    except Exception:
        pass
    return QColor(fallback) if not isinstance(fallback, QColor) else QColor(fallback)


def _get_theme_manager_or_none():
    try:
        from sli_ui_toolkit.theme import ThemeManager

        return ThemeManager.get_instance()
    except Exception:
        return None


def _fallback_window_color(manager=None) -> QColor:
    tm = manager if manager is not None else _get_theme_manager_or_none()
    # surface.background is the page background (pre-alias "Window" reads
    # resolved to it); fallback preserves light visual #ffffff
    return _themed_or_fallback(tm, _TOKEN_SURFACE_BG, "#ffffff")


def _fallback_surface_color(manager=None) -> QColor:
    tm = manager if manager is not None else _get_theme_manager_or_none()
    return _themed_or_fallback(tm, _TOKEN_SURFACE_BG, "#ffffff")


class _OpaqueFillWidget(QWidget):
    """Plain container that paints its background explicitly.

    ``setPalette`` + ``setAutoFillBackground(True)`` is unreliable for bare
    leaf widgets in this app (see docs/dev/KNOWN_BUGS.md) — the background
    can silently keep the pre-switch color across a live theme change.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._fill = _fallback_surface_color()
        self._fill.setAlpha(255)

    def set_fill(self, color: QColor) -> None:
        fill = QColor(color)
        fill.setAlpha(255)
        self._fill = fill
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(event.rect(), self._fill)
        painter.end()


class _SeamlessHorizontalSplit(HorizontalSplit):
    def compute(self, rect: QRectF, regions: list[ButtonRegion]) -> list[QRectF]:
        rects = super().compute(rect, regions)
        for region_rect in rects[1:]:
            region_rect.setLeft(region_rect.left() - 1.0)
        return rects

    def dividers(self, rects: list[QRectF]) -> list[QLineF]:
        return []


class SessionPickerWidget(ThemedWidget, QWidget):
    def __init__(self, parent=None, *, context):
        super().__init__(parent)
        self._context = context
        self._cards_container: QWidget | None = None
        self._cards_layout: QVBoxLayout | None = None
        self._title_label: Text | None = None
        self._subtitle_label: Text | None = None
        self._recent_panel: RecentProjectsPanel | None = None
        self._page_scroll: OverlayScrollArea | None = None
        self._page_content: QWidget | None = None
        self._populated = False
        self._shelf_verify_armed = False
        self._cards_by_type: dict[str, Button] = {}
        self.setObjectName("SessionPickerPage")
        # The page is a container, not a declared navigation control: a
        # ClickFocus here stole focus from the click-origin scroll-pane
        # redirect and bounced back to an unowned container. Only the
        # canonical cards/header/items controls take focus.
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMinimumSize(
            scaled_px(SESSION_PICKER_PAGE_MIN_WIDTH),
            scaled_px(SESSION_PICKER_PAGE_MIN_HEIGHT),
        )
        # CSD translucent windows punch through clear children — keep this page
        # an opaque surface for the whole stack (scroll → content → recent).
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self._build()

    def window_minimum_size(self) -> tuple[int, int]:
        """Main-window floor while this page is the active workspace content.

        Deliberately **not** scaled: this floor is the main window's minimum
        size (``apply_main_window_minimum`` → ``setMinimumSize``), and a
        scaled floor (e.g. 840 px at 1.5x instead of 560) can exceed the
        user's saved window height and force the window taller — a short
        window is fine, the page scrolls its content.
        """
        return (
            SESSION_PICKER_WINDOW_MIN_WIDTH,
            SESSION_PICKER_WINDOW_MIN_HEIGHT,
        )

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        fallback = _fallback_window_color(getattr(self, "_theme_manager", None))
        bg = QColor(getattr(self, "_bg_color", fallback))
        if not bg.isValid() or bg.alpha() == 0:
            bg = QColor(fallback)
        bg.setAlpha(255)
        painter.fillRect(self.rect(), bg)
        painter.end()

    def on_theme_changed(self) -> None:
        self._bg_color = QColor(resolve_theme_color(self._theme_manager, "surface.background"))
        if not self._bg_color.isValid():
            self._bg_color = QColor(_fallback_window_color(self._theme_manager))
        self._bg_color.setAlpha(255)
        self._sync_opaque_page_fills()
        # Create-card icons are lazy handles resolved at paint time, so a
        # repaint is enough. ThemedWidget calls this from __init__ before
        # _populated exists.
        if getattr(self, "_populated", False):
            self.sync_icons()
        super().on_theme_changed()

    @staticmethod
    def _apply_opaque_fill(widget: QWidget | None, color: QColor) -> None:
        if widget is None:
            return
        fill = QColor(color)
        fill.setAlpha(255)
        set_fill = getattr(widget, "set_fill", None)
        if callable(set_fill):
            set_fill(fill)
            return
        widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        widget.setAutoFillBackground(True)
        palette = widget.palette()
        palette.setColor(widget.backgroundRole(), fill)
        widget.setPalette(palette)
        widget.update()

    def _sync_opaque_page_fills(self) -> None:
        fallback = _fallback_surface_color(getattr(self, "_theme_manager", None))
        bg = QColor(getattr(self, "_bg_color", fallback))
        bg.setAlpha(255)
        self._apply_opaque_fill(self, bg)
        scroll = getattr(self, "_page_scroll", None)
        if scroll is not None:
            self._apply_opaque_fill(scroll, bg)
            self._apply_opaque_fill(scroll.viewport(), bg)
        self._apply_opaque_fill(getattr(self, "_page_content", None), bg)
        self._apply_opaque_fill(getattr(self, "_cards_container", None), bg)

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = OverlayScrollArea(self)
        # Click-only focus keeps the pane out of the initial/Tab chain (a
        # StrongFocus pane became the unowned initial landing); a background
        # click still focuses the pane so the canonical scroll-pane redirect
        # selects the nearest declared control.
        scroll.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        # Page fills the CSD content host; a 1-bit viewport mask here punches
        # black wedges into the bottom window corners when the recent shelf
        # grows and the scroll content reflows.
        scroll.set_corner_radius(0)
        # No reserved gutter: the reserve appears while the hidden page is
        # momentarily scrollable during build, then drops after show — a 10px
        # rightward jump of every card. Overlay bar rides the 48px page margin.
        scroll.set_reserve_scrollbar_space(False)
        outer.addWidget(scroll)
        self._page_scroll = scroll

        content = _OpaqueFillWidget()
        scroll.setWidget(content)
        self._page_content = content

        layout = QVBoxLayout(content)
        layout.setContentsMargins(
            scaled_px(48), scaled_px(40), scaled_px(48), scaled_px(40)
        )
        layout.setSpacing(scaled_px(20))

        self._title_label = Text(
            self._context._tr("title", "Create a workspace"),
            mode="plain",
            pixel_size=26,
            bold=True,
        )
        layout.addWidget(self._title_label)
        self._subtitle_label = Text(
            self._context._tr("subtitle", "Pick a session type to begin"),
            mode="plain",
            pixel_size=14,
        )
        layout.addWidget(self._subtitle_label)

        self._cards_container = _OpaqueFillWidget()
        self._cards_layout = QVBoxLayout(self._cards_container)
        self._cards_layout.setContentsMargins(0, 0, 0, 0)
        self._cards_layout.setSpacing(scaled_px(10))
        layout.addWidget(self._cards_container)

        self._recent_panel = RecentProjectsPanel(
            self,
            translate=self._context._tr,
            context=self._context,
        )
        layout.addWidget(self._recent_panel)
        layout.addStretch(1)
        self._sync_opaque_page_fills()
        # Build create-cards + recent shelf before the first visible paint so
        # the page does not stagger (empty recent → cards → recent items).
        # Do not wrap in setUpdatesEnabled(False): this page uses
        # WA_OpaquePaintEvent, and a skipped update punches CSD holes.
        self.refresh()
        if self._recent_panel is not None:
            # First paint: no filesystem work (see refresh.verify_disk_now).
            self._recent_panel.refresh(verify_disk=False)
            self._recent_panel.recover_opaque_surface()

        translatable_callback(
            self, lambda _lang: self._retranslate(), defer_when_hidden=True
        )
        # Page geometry derives from the scale (and card text from the font) —
        # one unified subscription, not scale alone.
        connect_ui_metrics(self, self._on_ui_metrics_changed)

    def _on_ui_metrics_changed(self) -> None:
        """Re-apply scale-dependent page geometry after a live metrics change.

        The page layout margins/spacing, the create-cards spacing, and the
        minimum size are plain px captured at build time; without this pass
        they keep the old factor until the next app start (the create-cards
        and other toolkit children resize themselves via their own
        metrics-channel handlers).
        """
        self.setMinimumSize(
            scaled_px(SESSION_PICKER_PAGE_MIN_WIDTH),
            scaled_px(SESSION_PICKER_PAGE_MIN_HEIGHT),
        )
        content = getattr(self, "_page_content", None)
        layout = content.layout() if content is not None else None
        if layout is not None:
            layout.setContentsMargins(
                scaled_px(48), scaled_px(40), scaled_px(48), scaled_px(40)
            )
            layout.setSpacing(scaled_px(20))
        if self._cards_layout is not None:
            self._cards_layout.setSpacing(scaled_px(10))
        if self._recent_panel is not None:
            self._recent_panel.recover_opaque_surface()
        self.update()

    def set_open_project_handler(self, handler: Callable[[str], None] | None) -> None:
        if self._recent_panel is not None:
            self._recent_panel.set_open_project_handler(handler)

    def refresh_recent(self) -> None:
        if self._recent_panel is not None:
            self._recent_panel.refresh()

    def showEvent(self, event) -> None:  # noqa: N802
        from core.startup_trace import startup_mark

        startup_mark("shelf.show_event.begin")
        super().showEvent(event)
        # Idempotent: _build already populated; soft-refresh recent on return.
        # Always recover the shelf surface after show — soft-refresh can no-op
        # while the OpaqueFillHost still needs a post-CSD paint.
        self.refresh()
        self._sync_opaque_page_fills()
        if self._recent_panel is not None:
            self._recent_panel.on_page_shown()
            self._recent_panel.recover_opaque_surface()
        self._arm_deferred_shelf_verify()
        self.update()
        startup_mark("shelf.show_event")

    def _arm_deferred_shelf_verify(self) -> None:
        """Release the shelf's one disk pass after the first presented frame.

        ``refresh(verify_disk=False)`` arms the pass at page construction, and
        ``showEvent`` runs before that frame: a 0-timer from either point was
        fired by the startup drain in ``MainWindowStartupController.show()``
        (four ``processEvents`` passes), i.e. the ``os.stat`` walk sat on the
        first-paint path. Ride the main window's first-frame gate instead —
        the same boundary the deferred startup block uses.
        """
        if self._shelf_verify_armed:
            return
        self._shelf_verify_armed = True
        window = self.window()
        runtime = getattr(window, "startup_runtime", None)
        after_first_frame = getattr(runtime, "after_first_frame", None)
        if callable(after_first_frame):
            after_first_frame(self._release_deferred_shelf_verify)
            return
        # Standalone page (tests, a detached host): no window gate to ride.
        QTimer.singleShot(0, self._release_deferred_shelf_verify)

    def _release_deferred_shelf_verify(self) -> None:
        # The first-frame queue lives on the window's runtime, so this callback
        # can be released AFTER the page is gone (a test case that ends between
        # arm and frame 1, a tab closed before the first paint). A destroyed C++
        # object needs no disk pass: forget it instead of raising into the event
        # loop — the same rule as ``core/control/live_verbs._is_alive``. Without
        # this guard a stale release crashed an unrelated later test with
        # "Internal C++ object (SessionPickerWidget) already deleted".
        from shiboken6 import isValid

        if not isValid(self):
            return
        panel = self._recent_panel
        if panel is None or not isValid(panel):
            return
        from tabs.session_picker.recent.use_cases import refresh as refresh_use_cases

        try:
            refresh_use_cases.verify_disk_if_pending(panel)
        except RuntimeError:
            return

    def refresh(self) -> None:
        """Build create-cards once from a filesystem scan of tab packages.

        Deferred plugins (e.g. multi_compare) register SessionBlueprints after
        bootstrap, but card buttons must not flicker in later — package names
        under ``tabs/`` are known up front via ``iter_tab_entry_points``.
        """
        if self._populated or self._cards_layout is None:
            return
        blueprints = {
            bp.session_type: bp for bp in self._registered_blueprints()
        }
        for session_type in self._creatable_session_types():
            self._cards_layout.addWidget(
                self._build_card(session_type, blueprints.get(session_type))
            )
        self._populated = True

    def sync_icons(self) -> None:
        """Repaint create-card icons after deferred tabs register / theme change.

        Icon art is a lazy handle resolved at paint time, so a repaint is enough
        (no eager re-resolve). Deferred tabs register after bootstrap; the lazy
        provider then resolves their real icon on the next paint.
        """
        if not getattr(self, "_populated", False):
            return
        for card in self._cards_by_type.values():
            card.update()

    def _retranslate(self) -> None:
        if self._title_label is not None:
            self._title_label.setText(self._context._tr("title", "Create a workspace"))
        if self._subtitle_label is not None:
            self._subtitle_label.setText(
                self._context._tr("subtitle", "Pick a session type to begin")
            )
        # Update create-cards in place. Destroy/rebuild collapses the page
        # layout under WA_OpaquePaintEvent and leaves a CSD see-through hole
        # where the recent shelf used to sit.
        if self._populated:
            self._retranslate_cards()
        self._sync_opaque_page_fills()
        self.update()
        if self._recent_panel is not None:
            # Panel has its own language callback; recover paints after our
            # sibling text updates in case layout still nudged the shelf.
            self._recent_panel.recover_opaque_surface()

    def card_for(self, session_type: str) -> Button | None:
        """Return the live create-card for ``session_type``, building cards if needed."""
        if not self._populated:
            self.refresh()
        return self._cards_by_type.get(session_type)

    def _card_entries(self) -> list[tuple[str, Button]]:
        # dict preserves insertion order = create-cards' visual (layout) order.
        return list(self._cards_by_type.items())

    def _retranslate_cards(self) -> None:
        blueprints = {
            bp.session_type: bp for bp in self._registered_blueprints()
        }
        for session_type, card in self._cards_by_type.items():
            title = self._label_for(session_type, blueprints.get(session_type))
            description = self._context._tr(
                f"descriptions.{session_type}",
                "",
            )
            rows = [
                ButtonRow(
                    text=title,
                    size=15,
                    weight="bold",
                    h_align=Qt.AlignmentFlag.AlignLeft,
                )
            ]
            if description:
                rows.append(
                    ButtonRow(
                        text=description,
                        size=12,
                        h_align=Qt.AlignmentFlag.AlignLeft,
                    )
                )
            card.update_region("text", rows=rows)

    def _icon_for_session_type(self, session_type: str):
        try:
            icon = self._context.call_service("get_tab_icon", session_type)
        except RuntimeError:
            icon = None
        if icon is not None and not icon.isNull():
            return icon
        return get_session_picker_icon(SessionPickerIcon.ADD)

    def _build_card(
        self, session_type: str, blueprint: SessionBlueprint | None
    ) -> Button:
        title = self._label_for(session_type, blueprint)
        description = self._context._tr(
            f"descriptions.{session_type}",
            "",
        )
        icon = lazy_icon(partial(self._icon_for_session_type, session_type))

        rows = [
            ButtonRow(
                text=title,
                size=15,
                weight="bold",
                h_align=Qt.AlignmentFlag.AlignLeft,
            )
        ]
        if description:
            rows.append(
                ButtonRow(
                    text=description,
                    size=12,
                    h_align=Qt.AlignmentFlag.AlignLeft,
                )
            )

        card = Button(
            regions=[
                ButtonRegion(
                    id="icon",
                    icon=icon,
                    icon_size_px=32,
                    weight=1.0,
                    group="card",
                    corner_radii=(10, 0, 0, 10),
                ),
                ButtonRegion(
                    id="text",
                    rows=rows,
                    weight=6.0,
                    group="card",
                    corner_radii=(0, 10, 10, 0),
                ),
            ],
            split=_SeamlessHorizontalSplit(),
            variant="default",
            size=(0, 76),
            corner_radius=10,
            # Creating a workspace tab is heavy — finish the ripple first.
            defer_click=DEFER_CLICK_AWAIT_RIPPLE,
            parent=self._cards_container,
        )
        card.regionClicked.connect(lambda _id, st=session_type: self._create(st))
        # Keyboard Enter/Space on a focused card activates via the main
        # ``clicked`` signal (multi-region cards only emit ``regionClicked``
        # on mouse clicks) — without this the card is unfocusable-by-keyboard.
        card.clicked.connect(lambda _st=session_type: self._create(_st))
        self._cards_by_type[session_type] = card
        return card

    def _creatable_session_types(self) -> tuple[str, ...]:
        """Session types offered on the picker, without waiting for plugins.

        Package name under ``tabs/`` matches ``TabContract.session_type`` for
        every shipped tab. Blueprints registered outside that convention are
        appended so dynamic session plugins still appear.
        """
        seen: list[str] = []
        for entry in iter_tab_entry_points():
            name = entry.package_name
            if name in HIDDEN_SESSION_TYPES or name in seen:
                continue
            seen.append(name)
        for blueprint in self._registered_blueprints():
            name = blueprint.session_type
            if name in HIDDEN_SESSION_TYPES or name in seen:
                continue
            seen.append(name)
        return tuple(seen)

    def _registered_blueprints(self) -> list[SessionBlueprint]:
        try:
            blueprints = self._context.call_service("list_session_blueprints")
        except RuntimeError:
            return []
        return [
            bp
            for bp in blueprints
            if bp.session_type not in HIDDEN_SESSION_TYPES
        ]

    def _label_for(
        self, session_type: str, blueprint: SessionBlueprint | None
    ) -> str:
        key = f"types.{session_type}"
        fallback = (
            (blueprint.resolved_title() if blueprint is not None else None)
            or session_type.replace("_", " ").title()
        )
        return self._context._tr(key, fallback)

    def _create(self, session_type: str) -> None:
        picker_session = self._context.get_active_session()
        # One atomic store change (create + close the picker session), so the
        # tab strip never holds both tabs for an intermediate frame — the
        # picker tab is replaced in place, like a browser tab navigates.
        self._context.call_service(
            "replace_workspace_session",
            session_type,
            closing_session_id=picker_session.id if picker_session is not None else None,
        )