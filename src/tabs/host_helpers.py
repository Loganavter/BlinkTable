"""Platform-facing helpers exposed to tabs.

This module is the official seam through which tab code can access generic
host-side utilities (dialog decoration, app-wide styling hooks, etc.) without
importing platform-private modules (``shared_toolkit``, ``resources.*``,
``ui.*``). The tab-isolation contract test allows tabs to import from
``tabs.*``, so re-exporting these helpers here keeps the dependency direction
correct: tab → tabs.host_helpers → platform.

Only generic, tab-agnostic helpers belong here. Anything specific to a single
tab must live inside that tab's own package.
"""

from __future__ import annotations

from shared_toolkit.ui.decorate_dialog import (
    decorate_dialog,
    install_dialog_help_menu,
    register_dialog_title_bar_navigation,
    unregister_dialog_title_bar_navigation,
)
from shared_toolkit.ui.layout_sizing import (
    GeometryApplyPolicy,
    apply_dialog_geometry,
    handle_application_font_change,
)
from shared_toolkit.ui.message_dialog import AppMessageDialog, MessageKind
from shared_toolkit.ui.mode_picker import ModePicker
from shared_toolkit.ui.overlay_layer import get_overlay_layer
from shared_toolkit.ui.text_input_dialog import AppTextInputDialog
from shared_toolkit.ui.themed_dialog import ThemedDialog


def declare_container_navigation(
    owner,
    containers,
    *,
    tag: str,
    root=None,
    edges=None,
    kind: str = "base",
    scroll_containers=(),
    on_escape=None,
):
    """Declare *owner*'s canonical ``NavRegion`` over container visual rows.

    ``containers`` is a sequence or zero-argument provider of widgets; each is
    expanded live into its visible focusable rows (``container_control_rows``).
    ``on_escape`` is the region-level Escape hook, dispatched after the focused
    control's local Escape and before the surface-level fallback.
    """
    from core.nav_surfaces import container_control_rows, declare_surface_region
    from sli_ui_toolkit.managers import NavRegion

    target_root = root if root is not None else (owner.window() or owner)

    def _rows():
        items = containers() if callable(containers) else containers
        out = []
        for container in items or ():
            if container is None:
                continue
            out.extend(container_control_rows(container, owner))
        return out

    region = NavRegion(
        id=str(tag),
        owner=owner,
        rows=_rows,
        edges=dict(edges or {}),
        on_escape=on_escape,
    )
    return declare_surface_region(
        target_root,
        region,
        kind=kind,
        scroll_containers=scroll_containers,
    )


def undeclare_navigation(owner) -> None:
    """Drop *owner*'s canonical navigation region (idempotent)."""
    from core.nav_surfaces import undeclare

    undeclare(owner)


__all__ = [
    "AppMessageDialog",
    "AppTextInputDialog",
    "GeometryApplyPolicy",
    "MessageKind",
    "ModePicker",
    "ThemedDialog",
    "apply_dialog_geometry",
    "declare_container_navigation",
    "undeclare_navigation",
    "decorate_dialog",
    "get_overlay_layer",
    "handle_application_font_change",
    "install_dialog_help_menu",
    "register_dialog_title_bar_navigation",
    "unregister_dialog_title_bar_navigation",
]