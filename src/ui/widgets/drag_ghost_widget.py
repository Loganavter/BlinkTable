"""In-window drag ghost (host-owned; not part of sli-ui-toolkit)."""

from __future__ import annotations
from sli_ui_toolkit.ui.inspector.spec import InspectSpec, SpecField  # noqa: E402

from sli_ui_toolkit.ui.inspector.spec import InspectSpec  # noqa: E402

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget


class DragGhostWidget(QWidget):
    def __init__(self, parent=None):
        if parent is None:
            raise ValueError(
                "DragGhostWidget requires a parent overlay host (content "
                "layer below AdaptiveTabStrip or window overlay host); got None."
            )
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Widget)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._pixmap = QPixmap()
        self._opacity_effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._opacity_effect)
        self.setOpacity(1.0)

    def set_pixmap(self, pixmap: QPixmap):
        self._pixmap = pixmap
        self.setFixedSize(pixmap.size())
        self.update()

    def setOpacity(self, opacity):
        self._opacity_effect.setOpacity(max(0.0, min(1.0, float(opacity))))

    def move(self, pos):
        if isinstance(pos, QPoint) and self.parentWidget() is not None:
            return super().move(self.parentWidget().mapFromGlobal(pos))
        return super().move(pos)

    def paintEvent(self, event):
        if self._pixmap.isNull():
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        # The image ghost center already owns the preview's transparent
        # corners and the count-badge overhang; clipping the whole pixmap to
        # a rounded rect would shave the badge's outer edge.
        painter.drawPixmap(self.rect(), self._pixmap)

DragGhostWidget.inspect_spec = InspectSpec(
    family="DragGhostWidget",
    docs="docs/dev/widgets/drag_ghost_widget.md",
    regions=True,
    layers=True,
)

from sli_ui_toolkit.ui.widget_descriptor import InspectSection, WidgetDescriptor
DragGhostWidget.widget_descriptor = WidgetDescriptor(
    family=DragGhostWidget.inspect_spec.family,
    inspect=InspectSection(
        config=getattr(DragGhostWidget.inspect_spec, 'config', ()),
        state=DragGhostWidget.inspect_spec.state,
        token_family=getattr(DragGhostWidget.inspect_spec, 'token_family', ()),
        regions=getattr(DragGhostWidget.inspect_spec, 'regions', False),
        layers=getattr(DragGhostWidget.inspect_spec, 'layers', False),
        docs=getattr(DragGhostWidget.inspect_spec, 'docs', ''),
        preview_seed=getattr(DragGhostWidget.inspect_spec, 'preview_seed', None),
        apply_config_refresh=getattr(DragGhostWidget.inspect_spec, 'apply_config_refresh', None),
    ),
)
