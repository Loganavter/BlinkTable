"""Canonical keyboard ownership for the Ask AI surface (flyout and sidebar).

The surface's chrome rows, question row and history row buttons are declared
as canonical ``NavRegion`` rows with wrapping vertical edges; the toolkit
manager owns key routing.  A docked sidebar owns a base-surface region; the
flyout owns a canonical popup layer through ``_navigation_layer_regions`` and
never declares a second base region.
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

__all__ = [
    "SECTION_ATTR",
    "layer_regions",
    "mark_layer_owner",
    "register",
    "rows",
    "section_of",
    "unregister",
]

SECTION_ATTR = "_ask_nav_section"
_LAYER_OWNER = object()


def mark_layer_owner(host) -> None:
    """Record canonical popup-layer ownership for a flyout host."""
    if host is not None:
        try:
            setattr(host, SECTION_ATTR, _LAYER_OWNER)
        except Exception:
            pass


def _chrome_rows(host) -> list:
    provider = getattr(host, "nav_chrome_rows", None)
    if not callable(provider):
        return []
    try:
        return [row for row in provider() if row is not None]
    except Exception:
        return []


def rows(host, surface) -> list:
    """The ask surface's navigable rows, visual top to bottom."""
    out = _chrome_rows(host)
    question_row = getattr(surface, "question_row", None)
    if question_row is not None:
        out.append(question_row)
    try:
        out.extend(surface.history_row_buttons())
    except Exception:
        pass
    return out


def _canonical_rows(host, surface):
    from core.nav_surfaces import container_control_rows

    result = []
    for row in rows(host, surface):
        if row is None:
            continue
        result.extend(container_control_rows(row, host))
    return result


def layer_regions(host, surface):
    """Canonical popup-layer regions for the Ask flyout rows."""
    from sli_ui_toolkit.managers import NavRegion

    return (
        NavRegion(
            layout="rows",
            id="ask-rows",
            owner=host,
            rows=lambda: _canonical_rows(host, surface),
            edges={
                "up": "wrap",
                "down": "wrap",
                "left": "consume",
                "right": "consume",
            },
        ).to_navigation_region(),
    )


def section_of(host):
    return getattr(host, SECTION_ATTR, None)


def register(host, surface) -> None:
    """Declare the visible ask host's canonical rows region (idempotent)."""
    if host is None or surface is None:
        return
    try:
        from core.nav_surfaces import declare_surface_region
        from sli_ui_toolkit.managers import NavRegion

        handle = declare_surface_region(
            host.window() or host,
            NavRegion(
                id="gallery-ask",
                owner=host,
                rows=lambda: _canonical_rows(host, surface),
                edges={"up": "wrap", "down": "wrap"},
            ),
        )
        setattr(host, SECTION_ATTR, handle)
    except Exception:
        return


def unregister(host) -> None:
    if host is None:
        return
    if getattr(host, SECTION_ATTR, None) is _LAYER_OWNER:
        try:
            setattr(host, SECTION_ATTR, None)
        except Exception:
            pass
        return
    try:
        from core.nav_surfaces import undeclare

        undeclare(host)
    except Exception:
        pass
    try:
        setattr(host, SECTION_ATTR, None)
    except Exception:
        pass
