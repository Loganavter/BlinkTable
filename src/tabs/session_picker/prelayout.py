"""Pre-layout width estimate owned by the Session Picker tab.

Tab-isolation rule: code under ``src/tabs/<tab>/`` must not import the
platform-level toolkit (see ``tests/contracts/test_tabs_isolation.py``).
The generic ``estimate_prelayout_width`` helper used to be reached through
the ``tabs.host_helpers`` seam; this module owns a local copy so the tab
depends only on its own package. Body and docstring semantics are kept
identical to the original helper in the platform layout-sizing module.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget


def estimate_prelayout_width(
    widget: QWidget,
    *,
    horizontal_chrome: int = 0,
    floor: int = 0,
) -> int:
    """Best-guess content width before the first layout pass.

    ``width()`` is the constructor placeholder (100) until sized; use ``Qt.WidgetAttribute.WA_Resized``. Prefer ``widget.window()`` minus
    ``horizontal_chrome`` (a restored window is already sized), but check
    maximized/fullscreen FIRST — geometry arrives in staggered frames, so use
    the screen width. Falls back to ``floor``. Full reason: the canonical
    ``estimate_prelayout_width`` in ``src/shared_toolkit/ui/layout_sizing.py``.
    """
    window = widget.window()
    if window is not None and (window.isMaximized() or window.isFullScreen()):
        screen = window.screen() if hasattr(window, "screen") else None
        if screen is None:
            screen = QApplication.primaryScreen()
        if screen is not None:
            screen_width = int(screen.availableGeometry().width())
            estimated = screen_width - int(horizontal_chrome)
            if estimated > 0:
                return estimated
    if widget.testAttribute(Qt.WidgetAttribute.WA_Resized):
        width = int(widget.width())
        if width > 0:
            return width
    if window is not None and window.testAttribute(Qt.WidgetAttribute.WA_Resized):
        estimated = int(window.width()) - int(horizontal_chrome)
        if estimated > 0:
            return estimated
    return max(0, int(floor))
