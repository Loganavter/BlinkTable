# Audit-Meta: pattern=qdialog-wiring reason="video editor dialog canonical navigation declaration"
"""Canonical keyboard navigation for the video editor dialog.

The dialog's logical rows are declared as canonical ``NavRegion`` entries on
the dialog's base surface: the settings form rows, the export tab bar, the
active export tab's field rows, the export button, the transport toolbar and
the timeline scroll area.  The toolkit manager owns row walking, tab-bar
caret/activation and edge consumption; explicit region-id overrides preserve
the declared row order where the visual geometry is not monotonic.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QWidget

from sli_ui_toolkit.managers import NavigationControl, ControlCapability

_TAB_ACTIVATE_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)


class TabBarKeyClaim(QObject):
    """Claim the export bar's activation keys at the ShortcutOverride stage."""

    def eventFilter(self, obj, event) -> bool:  # noqa: ANN001
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and event.key() in _TAB_ACTIVATE_KEYS
        ):
            event.accept()
            return True
        return False


def claim_tab_bar_keys(tab_bar) -> None:
    """Install the ShortcutOverride claim on *tab_bar* (idempotent)."""
    if getattr(tab_bar, "_video_editor_key_claim", None) is None:
        claim = TabBarKeyClaim()
        tab_bar._video_editor_key_claim = claim  # type: ignore[attr-defined]
        tab_bar.installEventFilter(claim)


def _nav_rows(dialog) -> list[QWidget]:
    """The dialog's nav rows in visual top→bottom order (dynamic per tab)."""
    rows = [dialog.res_row, dialog.fps_row, dialog.preview_row, dialog.tabs.tab_bar]
    tab_rows = getattr(dialog, "export_tab_rows", None) or []
    index = dialog.tabs.currentIndex()
    if 0 <= index < len(tab_rows):
        rows.extend(tab_rows[index])
    rows.extend([dialog.export_row, dialog.toolbar_frame, dialog.scroll_area])
    return rows


def _tab_bar_control(tab_bar) -> NavigationControl:
    def _selection_key(key: int) -> bool:
        key_int = int(key)
        if key_int == int(Qt.Key.Key_Left):
            return bool(tab_bar.move_cursor(-1))
        if key_int == int(Qt.Key.Key_Right):
            return bool(tab_bar.move_cursor(1))
        return False

    return NavigationControl(
        tab_bar,
        capabilities={
            ControlCapability.ACTIVATION,
            ControlCapability.SELECTION_CURSOR,
        },
        on_activate=lambda: tab_bar.activate_cursor(),
        on_caret=_selection_key,
    )


def _canonical_rows(dialog):
    from core.nav_surfaces import controls_for_container

    rows = []
    bar = dialog.tabs.tab_bar
    for row in _nav_rows(dialog):
        if row is bar:
            rows.append([_tab_bar_control(bar)])
        else:
            controls = controls_for_container(row)
            if controls:
                rows.append(controls)
    return rows


def _row_controls(row):
    from core.nav_surfaces import controls_for_container

    return controls_for_container(row)


def _region_rows(rows_fn):
    def _rows():
        controls = rows_fn()
        return [controls] if controls else []

    return _rows


def declare_editor_navigation(dialog) -> None:
    """Declare the dialog's canonical row regions (idempotent)."""
    try:
        from core.nav_surfaces import declare_surface_region
        from sli_ui_toolkit.managers import NavRegion
    except Exception:
        return
    try:
        rows = _nav_rows(dialog)
        if len(rows) < 7:
            return
        res_row, fps_row, preview_row, bar = rows[0], rows[1], rows[2], rows[3]
        field_rows = rows[4:-3]
        export_row, toolbar_frame, scroll_area = rows[-3], rows[-2], rows[-1]
        has_fields = any(_row_controls(row) for row in field_rows)
        tab_down = "video-editor" if has_fields else "video-editor-export"
        export_up = "video-editor" if has_fields else "video-editor-tab-bar"
        specs = [
            (
                "video-editor-res",
                res_row,
                _region_rows(lambda row=res_row: _row_controls(row)),
                {"up": "consume", "down": "video-editor-fps"},
            ),
            (
                "video-editor-fps",
                fps_row,
                _region_rows(lambda row=fps_row: _row_controls(row)),
                {"up": "video-editor-res", "down": "video-editor-preview"},
            ),
            (
                "video-editor-preview",
                preview_row,
                _region_rows(lambda row=preview_row: _row_controls(row)),
                {"up": "video-editor-fps", "down": "video-editor-tab-bar"},
            ),
            (
                "video-editor-tab-bar",
                bar,
                lambda: [[_tab_bar_control(bar)]],
                {"up": "video-editor-preview", "down": tab_down},
            ),
        ]
        if has_fields:
            specs.append(
                (
                    "video-editor",
                    dialog,
                    lambda: [_row_controls(row) for row in field_rows if _row_controls(row)],
                    {"up": "video-editor-tab-bar", "down": "video-editor-export"},
                )
            )
        specs.extend(
            [
                (
                    "video-editor-export",
                    export_row if has_fields else dialog,
                    _region_rows(lambda row=export_row: _row_controls(row)),
                    {"up": export_up, "down": "video-editor-toolbar"},
                ),
                (
                    "video-editor-toolbar",
                    toolbar_frame,
                    _region_rows(lambda row=toolbar_frame: _row_controls(row)),
                    {
                        "up": "video-editor-export",
                        "down": "video-editor-timeline",
                        "left": "consume",
                        "right": "consume",
                    },
                ),
                (
                    "video-editor-timeline",
                    scroll_area,
                    _region_rows(lambda row=scroll_area: _row_controls(row)),
                    {
                        "up": "video-editor-toolbar",
                        "down": "consume",
                        "left": "consume",
                        "right": "consume",
                    },
                ),
            ]
        )
        handles = []
        owners = []
        for region_id, owner, rows_fn, edges in specs:
            owners.append(owner)
            handles.append(
                declare_surface_region(
                    dialog,
                    NavRegion(
                        id=region_id,
                        owner=owner,
                        rows=rows_fn,
                        edges=edges,
                    ),
                )
            )
        dialog._video_editor_nav_owners = tuple(
            {id(owner): owner for owner in owners}.values()
        )
        dialog._nav_section = tuple(handles)
    except Exception:
        pass


def declare_editor_title_bar_edge(dialog, title_bar) -> None:
    """Add the title-bar Down edge into the dialog's first row region.

    The generic dialog title-bar region declares no cross-region edge; the
    right-aligned window controls do not share the first row's x-band, so the
    canonical panel-navigation override names the first row explicitly.
    """
    if title_bar is None:
        return
    try:
        from core.nav_surfaces import declare_surface_region
        from sli_ui_toolkit.managers import NavRegion

        declare_surface_region(
            dialog,
            NavRegion(
                id="title-bar",
                owner=title_bar,
                edges={"down": "video-editor-res"},
            ),
        )
    except Exception:
        pass


def undeclare_editor_navigation(dialog) -> None:
    """Drop the dialog's canonical regions (idempotent)."""
    owners = getattr(dialog, "_video_editor_nav_owners", None) or ()
    try:
        from core.nav_surfaces import undeclare

        for owner in owners:
            try:
                undeclare(owner)
            except Exception:
                continue
    except Exception:
        pass
    try:
        dialog._video_editor_nav_owners = None  # type: ignore[attr-defined]
        dialog._nav_section = None  # type: ignore[attr-defined]
    except Exception:
        pass
