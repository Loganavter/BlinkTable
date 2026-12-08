"""Help icons must survive a HiDPI paint device.

The hub card hands `resolve_help_icon()`'s QIcon to a region that the toolkit rasterises at the
painter's device ratio. The tint pass copies the source pixmap into a fresh one; if that canvas is
untagged while the source is a 2x pixmap, the glyph lands in the top-left quarter and the icon reads a
quarter of its slot and off-centre (measured 2026-12-08: a 40 px hub icon painted 33 device px at
+40,+18 on a 2x screen instead of 66 centred).
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPixmap

from plugins.help.icons import _mask_pixmap


def _solid(ratio: float) -> QPixmap:
    pixmap = QPixmap(int(64 * ratio), int(64 * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.fillRect(pixmap.rect(), QColor("#000000"))
    painter.end()
    return pixmap


def test_the_mask_canvas_carries_the_source_device_ratio(qapp):
    for ratio in (1.0, 2.0):
        source = _solid(ratio)
        masked = _mask_pixmap(source, QColor("#1f1f1f"))
        assert masked.devicePixelRatio() == ratio, f"{ratio}x source produced a {masked.devicePixelRatio()}x mask"
        assert masked.size() == source.size(), "the mask keeps the device pixel size"


def test_the_mask_fills_its_canvas_at_a_hidpi_ratio(qapp):
    """The glyph must reach the far corner, not hide in the top-left quarter."""
    masked = _mask_pixmap(_solid(2.0), QColor("#1f1f1f"))
    image = masked.toImage()
    for point in ((1, 1), (image.width() - 2, 1), (1, image.height() - 2),
                  (image.width() - 2, image.height() - 2)):
        colour = image.pixelColor(*point)
        assert colour.alpha() > 200, f"the mask is empty at {point}: {colour.name()}"
