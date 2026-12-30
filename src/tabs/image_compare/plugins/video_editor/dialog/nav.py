# Audit-Meta: pattern=qdialog-wiring reason="video editor dialog canonical navigation declaration"
"""Canonical keyboard navigation for the video editor dialog.

The dialog's rows are declared as one canonical region on the dialog's base
surface: the settings form rows, the export tab bar, the active export tab's
field rows, the export button, the transport toolbar and the timeline scroll
area.  The toolkit manager owns row walking, tab-bar caret/activation and
edge consumption (the dialog surface stays topmost while it is open).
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
    def _caret(key: int) -> bool:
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
            ControlCapability.CARET,
        },
        on_activate=lambda: tab_bar.activate_cursor(),
        on_caret=_caret,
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


def declare_editor_navigation(dialog) -> None:
    """Declare the dialog's canonical rows region (idempotent)."""
    try:
        from core.nav_surfaces import declare_rows_surface

        handle = declare_rows_surface(
            dialog,
            lambda: _canonical_rows(dialog),
            tag="video-editor",
            mode="explicit",
            root=dialog,
            priority=0,
            edges={
                "up": "consume",
                "down": "consume",
                "left": "consume",
                "right": "consume",
            },
        )
        dialog._nav_section = handle  # type: ignore[attr-defined]
    except Exception:
        pass


def undeclare_editor_navigation(dialog) -> None:
    """Drop the dialog's navigation region (idempotent)."""
    try:
        from core.nav_surfaces import undeclare

        undeclare(dialog)
    except Exception:
        pass
    try:
        dialog._nav_section = None  # type: ignore[attr-defined]
    except Exception:
        pass
