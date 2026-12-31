"""Canonical row data for the colour picker's recents chip grid.

The recents shelf wraps chips onto visual rows derived from live geometry.
``recents_rows`` publishes those rows as canonical ``NavigationControl`` rows
(one control per visible live chip); the picker's rows region includes them
between the value-fields row and the action row.
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from sli_ui_toolkit.managers import NavigationControl

__all__ = ["recents_rows"]


def recents_rows(row: QWidget) -> list[list[NavigationControl]]:
    """Visual chip rows (top→bottom, left→right) as canonical controls."""
    try:
        visual_rows = [list(r) for r in row.chip_rows()]
    except Exception:
        visual_rows = []
    out: list[list[NavigationControl]] = []
    for chips in visual_rows:
        controls = [
            NavigationControl(chip)
            for chip in chips
            if isinstance(chip, QWidget)
        ]
        if controls:
            out.append(controls)
    return out
