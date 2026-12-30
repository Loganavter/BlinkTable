"""Keyboard ownership for the Ask AI surface (flyout and sidebar hosts).

The surface is not a single control column: the question row (field +
include-images toggle) sits above a one-button-per-exchange history list. The
section models exactly that shape with the toolkit's row primitives:

* rows, visual top to bottom = the host's chrome rows (the sidebar's ✕), the
  question row, then every live history row button;
* ``←``/``→`` stay inside the question row (field ↔ toggle, with the toolkit's
  caret-at-boundary yield so the caret is never stolen mid-text);
* ``↓``/``↑`` step question row ↔ history entry ↔ history entry;
* edges **wrap inside the ask surface** instead of yielding — the flyout is a
  popup over the gallery grid, so yielding would hand the ring to a card behind
  it while the flyout stays up.

One section per visible host: ``AskAiFlyout`` registers itself on show and
drops on hide; ``AskAiSidebar`` does the same. ``register`` is idempotent and
takes ownership away from a previously visible host (the same surface cannot be
claimed twice — see ``docs/dev/CONTRACTS.md`` "One owner per section").
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

__all__ = [
    "SECTION_ATTR",
    "layer_regions",
    "register",
    "rows",
    "section_of",
    "unregister",
]

SECTION_ATTR = "_ask_nav_section"
_ACTIVE_OWNER = None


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


def layer_regions(host, surface):
    from core.nav_surfaces import controls_for_container
    from sli_ui_toolkit.managers import NavigationRegion

    def _canonical():
        result = []
        for row in rows(host, surface):
            if row is None:
                continue
            controls = controls_for_container(row) if isinstance(row, QWidget) else []
            if controls:
                result.append(controls)
        return result

    return (
        NavigationRegion(
            layout="rows",
            id="ask-rows",
            rows=_canonical,
            edges={
                "up": "wrap",
                "down": "wrap",
                "left": "consume",
                "right": "consume",
            },
        ),
    )


def section_of(host):
    return getattr(host, SECTION_ATTR, None)


def register(host, surface) -> None:
    """Declare the visible ask host's canonical rows region (idempotent)."""
    global _ACTIVE_OWNER
    if host is None or surface is None:
        return
    if _ACTIVE_OWNER is not None and _ACTIVE_OWNER is not host:
        unregister(_ACTIVE_OWNER)
    try:
        from core.nav_surfaces import declare_rows_surface

        handle = declare_rows_surface(
            host,
            lambda: [r for r in rows(host, surface)],
            tag="gallery-ask",
            mode="containers",
            root=host.window() or host,
            priority=40,
            edges={"up": "wrap", "down": "wrap"},
        )
        setattr(host, SECTION_ATTR, handle)
        _ACTIVE_OWNER = host
    except Exception:
        return


def unregister(host) -> None:
    global _ACTIVE_OWNER
    if host is None:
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
    if _ACTIVE_OWNER is host:
        _ACTIVE_OWNER = None
