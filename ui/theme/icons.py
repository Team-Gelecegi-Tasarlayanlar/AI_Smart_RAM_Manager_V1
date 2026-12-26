"""Saf QPainter tabanlı ince çizgili (`16×16px`) sistem ikon üreticisi.

Harici ikon dosyasına veya SVG eklentisine ihtiyaç duymadan her platformda
keskin HiDPI monokrom ikonlar üretir.
"""

from __future__ import annotations

from functools import lru_cache
import sys

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap, QPolygonF

from core.paths import get_assets_dir

ASSETS_DIR = get_assets_dir()
APP_LOGO_PNG = (ASSETS_DIR / "logo.png").resolve()
APP_LOGO_ICO = (ASSETS_DIR / "logo.ico").resolve()


@lru_cache(maxsize=256)
def render_icon_pixmap(
    name: str,
    color: str = "#F3F3F3",
    size: int = 16,
    scale: int = 2,
) -> QPixmap:
    """Belirtilen ada ve renge göre keskin bir `QPixmap` çizer."""
    px = size * scale
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(float(scale))

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    stroke = QColor(color)
    pen = QPen(stroke, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if name == "app_logo":
        painter.setBrush(QColor(color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(1.5, 1.5, 13.0, 13.0), 3.0, 3.0)
        painter.setPen(QPen(QColor("#111111"), 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolyline(
            QPolygonF(
                [
                    QPointF(3.5, 9.5),
                    QPointF(5.8, 9.5),
                    QPointF(7.2, 5.2),
                    QPointF(9.0, 11.0),
                    QPointF(10.5, 8.0),
                    QPointF(12.5, 8.0),
                ]
            )
        )
    elif name == "menu":
        for y in (4.5, 8.0, 11.5):
            painter.drawLine(QPointF(2.5, y), QPointF(13.5, y))
    elif name == "processes":
        painter.drawRoundedRect(QRectF(2.5, 2.5, 4.5, 4.5), 1.0, 1.0)
        painter.drawRoundedRect(QRectF(9.0, 2.5, 4.5, 4.5), 1.0, 1.0)
        painter.drawRoundedRect(QRectF(2.5, 9.0, 4.5, 4.5), 1.0, 1.0)
        painter.drawRoundedRect(QRectF(9.0, 9.0, 4.5, 4.5), 1.0, 1.0)
    elif name == "performance":
        painter.drawRoundedRect(QRectF(2.0, 2.5, 12.0, 11.0), 1.5, 1.5)
        painter.drawPolyline(
            QPolygonF(
                [
                    QPointF(3.8, 9.5),
                    QPointF(6.0, 9.5),
                    QPointF(7.5, 5.5),
                    QPointF(9.2, 11.0),
                    QPointF(10.7, 8.2),
                    QPointF(12.2, 8.2),
                ]
            )
        )
    elif name == "ai":
        # 4-köşeli ince çizgili AI kıvılcımı + yardımcı yıldız
        painter.drawPolygon(
            QPolygonF(
                [
                    QPointF(7.5, 2.0),
                    QPointF(9.0, 6.2),
                    QPointF(13.2, 7.7),
                    QPointF(9.0, 9.2),
                    QPointF(7.5, 13.4),
                    QPointF(6.0, 9.2),
                    QPointF(1.8, 7.7),
                    QPointF(6.0, 6.2),
                ]
            )
        )
        painter.drawLine(QPointF(12.8, 2.2), QPointF(12.8, 4.4))
        painter.drawLine(QPointF(11.7, 3.3), QPointF(13.9, 3.3))
    elif name == "startup":
        painter.drawArc(QRectF(2.5, 3.0, 11.0, 11.0), -20 * 16, 220 * 16)
        painter.drawLine(QPointF(8.0, 8.5), QPointF(11.0, 5.5))
        painter.drawEllipse(QPointF(8.0, 8.8), 1.0, 1.0)
    elif name == "settings":
        painter.drawEllipse(QPointF(8.0, 8.0), 2.3, 2.3)
        painter.drawEllipse(QPointF(8.0, 8.0), 5.0, 5.0)
        for pt in (
            (8.0, 1.8, 8.0, 3.0),
            (8.0, 13.0, 8.0, 14.2),
            (1.8, 8.0, 3.0, 8.0),
            (13.0, 8.0, 14.2, 8.0),
            (3.6, 3.6, 4.5, 4.5),
            (11.5, 11.5, 12.4, 12.4),
            (12.4, 3.6, 11.5, 4.5),
            (4.5, 11.5, 3.6, 12.4),
        ):
            painter.drawLine(QPointF(pt[0], pt[1]), QPointF(pt[2], pt[3]))
    elif name == "search":
        painter.drawEllipse(QPointF(6.8, 6.8), 4.0, 4.0)
        painter.drawLine(QPointF(9.9, 9.9), QPointF(13.2, 13.2))
    elif name in ("close_small", "close"):
        pad = 4.6 if name == "close_small" else 4.0
        painter.drawLine(QPointF(pad, pad), QPointF(16.0 - pad, 16.0 - pad))
        painter.drawLine(QPointF(16.0 - pad, pad), QPointF(pad, 16.0 - pad))
    elif name == "minimize":
        painter.drawLine(QPointF(4.0, 8.5), QPointF(12.0, 8.5))
    elif name == "maximize":
        painter.drawRect(QRectF(4.0, 4.0, 8.0, 8.0))
    elif name == "restore":
        painter.drawRect(QRectF(3.5, 5.5, 7.0, 7.0))
        painter.drawPolyline(
            QPolygonF([QPointF(5.5, 5.5), QPointF(5.5, 3.5), QPointF(12.5, 3.5), QPointF(12.5, 10.5), QPointF(10.5, 10.5)])
        )
    elif name == "plus":
        painter.drawLine(QPointF(8.0, 3.0), QPointF(8.0, 13.0))
        painter.drawLine(QPointF(3.0, 8.0), QPointF(13.0, 8.0))
    elif name == "stop":
        painter.drawRoundedRect(QRectF(3.2, 3.2, 9.6, 9.6), 1.6, 1.6)
    elif name == "chevron_down":
        painter.drawPolyline(QPolygonF([QPointF(4.0, 6.2), QPointF(8.0, 10.2), QPointF(12.0, 6.2)]))
    elif name == "chevron_up":
        painter.drawPolyline(QPolygonF([QPointF(4.0, 10.2), QPointF(8.0, 6.2), QPointF(12.0, 10.2)]))
    elif name == "globe":
        painter.drawEllipse(QPointF(8.0, 8.0), 5.3, 5.3)
        painter.drawEllipse(QPointF(8.0, 8.0), 2.3, 5.3)
        painter.drawLine(QPointF(2.8, 8.0), QPointF(13.2, 8.0))
        painter.drawLine(QPointF(3.8, 5.0), QPointF(12.2, 5.0))
        painter.drawLine(QPointF(3.8, 11.0), QPointF(12.2, 11.0))
    elif name == "palette":
        painter.drawEllipse(QRectF(2.5, 2.5, 11.0, 11.0))
        painter.drawEllipse(QPointF(6.0, 6.5), 0.7, 0.7)
        painter.drawEllipse(QPointF(10.0, 6.5), 0.7, 0.7)
        painter.drawEllipse(QPointF(6.2, 10.0), 0.7, 0.7)
    elif name == "sparkle":
        painter.drawPolygon(
            QPolygonF(
                [
                    QPointF(8.0, 2.0),
                    QPointF(9.6, 6.4),
                    QPointF(14.0, 8.0),
                    QPointF(9.6, 9.6),
                    QPointF(8.0, 14.0),
                    QPointF(6.4, 9.6),
                    QPointF(2.0, 8.0),
                    QPointF(6.4, 6.4),
                ]
            )
        )
    elif name == "accent":
        painter.drawEllipse(QPointF(8.0, 8.0), 5.0, 5.0)
        painter.setBrush(stroke)
        painter.drawEllipse(QPointF(8.0, 8.0), 2.2, 2.2)
    elif name == "ai_brain":
        painter.drawRoundedRect(QRectF(3.2, 3.2, 9.6, 9.6), 2.2, 2.2)
        painter.drawEllipse(QPointF(6.4, 6.8), 0.9, 0.9)
        painter.drawEllipse(QPointF(9.6, 6.8), 0.9, 0.9)
        painter.drawLine(QPointF(6.0, 10.0), QPointF(10.0, 10.0))
    elif name == "gauge":
        painter.drawArc(QRectF(2.2, 3.2, 11.6, 11.6), -15 * 16, 210 * 16)
        painter.drawLine(QPointF(8.0, 9.5), QPointF(11.4, 5.6))
    elif name == "shield":
        painter.drawPolygon(
            QPolygonF(
                [
                    QPointF(8.0, 2.2),
                    QPointF(13.0, 4.0),
                    QPointF(12.2, 9.6),
                    QPointF(8.0, 13.8),
                    QPointF(3.8, 9.6),
                    QPointF(3.0, 4.0),
                ]
            )
        )
    elif name == "sliders":
        for y, knob_x in ((4.5, 6.0), (8.0, 10.5), (11.5, 5.0)):
            painter.drawLine(QPointF(2.5, y), QPointF(13.5, y))
            painter.drawEllipse(QPointF(knob_x, y), 1.3, 1.3)
    elif name == "timer":
        painter.drawEllipse(QPointF(8.0, 8.8), 5.0, 5.0)
        painter.drawLine(QPointF(6.2, 2.2), QPointF(9.8, 2.2))
        painter.drawLine(QPointF(8.0, 8.8), QPointF(8.0, 6.0))
        painter.drawLine(QPointF(8.0, 8.8), QPointF(10.5, 9.6))
    elif name == "scan":
        painter.drawLine(QPointF(2.5, 5.5), QPointF(2.5, 2.5))
        painter.drawLine(QPointF(2.5, 2.5), QPointF(5.5, 2.5))
        painter.drawLine(QPointF(10.5, 2.5), QPointF(13.5, 2.5))
        painter.drawLine(QPointF(13.5, 2.5), QPointF(13.5, 5.5))
        painter.drawLine(QPointF(2.5, 10.5), QPointF(2.5, 13.5))
        painter.drawLine(QPointF(2.5, 13.5), QPointF(5.5, 13.5))
        painter.drawLine(QPointF(13.5, 10.5), QPointF(13.5, 13.5))
        painter.drawLine(QPointF(10.5, 13.5), QPointF(13.5, 13.5))
        painter.drawLine(QPointF(4.0, 8.0), QPointF(12.0, 8.0))
    elif name == "ban":
        painter.drawEllipse(QPointF(8.0, 8.0), 5.2, 5.2)
        painter.drawLine(QPointF(4.4, 4.4), QPointF(11.6, 11.6))
    elif name == "whitelist":
        painter.drawRoundedRect(QRectF(2.5, 2.5, 11.0, 11.0), 2.0, 2.0)
        painter.drawPolyline(QPolygonF([QPointF(5.2, 8.2), QPointF(7.2, 10.2), QPointF(11.0, 5.8)]))
    elif name == "lock":
        painter.drawRoundedRect(QRectF(3.5, 7.2, 9.0, 6.2), 1.4, 1.4)
        painter.drawArc(QRectF(5.2, 2.8, 5.6, 6.0), 0, 180 * 16)
    elif name == "power":
        painter.drawArc(QRectF(3.0, 3.8, 10.0, 10.0), 130 * 16, 280 * 16)
        painter.drawLine(QPointF(8.0, 2.2), QPointF(8.0, 7.8))
    elif name == "rocket":
        painter.drawPolygon(
            QPolygonF([QPointF(8.0, 2.2), QPointF(11.0, 6.2), QPointF(9.5, 11.0), QPointF(6.5, 11.0), QPointF(5.0, 6.2)])
        )
        painter.drawLine(QPointF(8.0, 11.0), QPointF(8.0, 13.8))
    elif name == "tray":
        painter.drawPolyline(
            QPolygonF([QPointF(2.5, 9.0), QPointF(2.5, 13.0), QPointF(13.5, 13.0), QPointF(13.5, 9.0)])
        )
        painter.drawLine(QPointF(8.0, 3.0), QPointF(8.0, 9.5))
        painter.drawPolyline(QPolygonF([QPointF(5.5, 7.2), QPointF(8.0, 9.7), QPointF(10.5, 7.2)]))
    elif name == "gamepad":
        painter.drawRoundedRect(QRectF(2.0, 4.5, 12.0, 7.2), 3.0, 3.0)
        painter.drawLine(QPointF(5.0, 6.8), QPointF(5.0, 9.4))
        painter.drawLine(QPointF(3.7, 8.1), QPointF(6.3, 8.1))
        painter.drawEllipse(QPointF(10.3, 7.3), 0.55, 0.55)
        painter.drawEllipse(QPointF(11.6, 8.8), 0.55, 0.55)
    elif name == "bell":
        painter.drawArc(QRectF(4.2, 2.8, 7.6, 7.8), 0, 180 * 16)
        painter.drawLine(QPointF(4.2, 6.8), QPointF(3.0, 11.0))
        painter.drawLine(QPointF(11.8, 6.8), QPointF(13.0, 11.0))
        painter.drawLine(QPointF(2.8, 11.0), QPointF(13.2, 11.0))
        painter.drawArc(QRectF(6.5, 11.0, 3.0, 2.2), 180 * 16, 180 * 16)
    elif name == "cloud":
        painter.drawArc(QRectF(2.5, 7.0, 4.5, 4.5), 90 * 16, 180 * 16)
        painter.drawArc(QRectF(5.0, 4.2, 6.2, 6.2), 15 * 16, 165 * 16)
        painter.drawArc(QRectF(9.0, 7.0, 4.5, 4.5), -90 * 16, 180 * 16)
        painter.drawLine(QPointF(4.6, 11.5), QPointF(11.4, 11.5))
    elif name == "sync":
        painter.drawArc(QRectF(3.0, 3.0, 10.0, 10.0), 25 * 16, 140 * 16)
        painter.drawArc(QRectF(3.0, 3.0, 10.0, 10.0), 205 * 16, 140 * 16)
        painter.drawPolyline(QPolygonF([QPointF(11.4, 4.0), QPointF(12.2, 6.2), QPointF(9.9, 6.2)]))
        painter.drawPolyline(QPolygonF([QPointF(4.6, 12.0), QPointF(3.8, 9.8), QPointF(6.1, 9.8)]))
    elif name == "telemetry":
        painter.drawLine(QPointF(2.5, 13.0), QPointF(13.5, 13.0))
        painter.drawRect(QRectF(3.8, 8.2, 2.0, 4.8))
        painter.drawRect(QRectF(7.0, 5.2, 2.0, 7.8))
        painter.drawRect(QRectF(10.2, 3.2, 2.0, 9.8))
    elif name == "history":
        painter.drawArc(QRectF(3.0, 3.0, 10.0, 10.0), -110 * 16, 290 * 16)
        painter.drawPolyline(QPolygonF([QPointF(3.0, 3.5), QPointF(3.0, 6.3), QPointF(5.8, 6.3)]))
        painter.drawLine(QPointF(8.0, 5.4), QPointF(8.0, 8.2))
        painter.drawLine(QPointF(8.0, 8.2), QPointF(10.4, 9.6))
    elif name == "reset":
        painter.drawArc(QRectF(3.0, 3.0, 10.0, 10.0), -30 * 16, 270 * 16)
        painter.drawPolyline(QPolygonF([QPointF(10.6, 3.0), QPointF(12.8, 5.4), QPointF(10.0, 6.2)]))
    elif name == "save":
        painter.drawRoundedRect(QRectF(2.5, 2.5, 11.0, 11.0), 1.5, 1.5)
        painter.drawRect(QRectF(5.0, 2.5, 5.5, 3.6))
        painter.drawRect(QRectF(4.8, 8.8, 6.4, 4.7))
    elif name == "folder":
        painter.drawPolygon(
            QPolygonF(
                [
                    QPointF(2.0, 4.2),
                    QPointF(6.3, 4.2),
                    QPointF(7.6, 5.7),
                    QPointF(14.0, 5.7),
                    QPointF(14.0, 12.6),
                    QPointF(2.0, 12.6),
                ]
            )
        )
    elif name == "app_generic":
        painter.drawRoundedRect(QRectF(2.2, 2.8, 11.6, 10.4), 1.8, 1.8)
        painter.drawLine(QPointF(2.4, 5.6), QPointF(13.6, 5.6))
        painter.drawEllipse(QPointF(4.6, 4.2), 0.5, 0.5)
        painter.drawEllipse(QPointF(6.6, 4.2), 0.5, 0.5)
    else:
        painter.drawEllipse(QPointF(8.0, 8.0), 4.0, 4.0)

    painter.end()
    return pixmap


def make_icon(name: str, color: str = "#F3F3F3", size: int = 16) -> QIcon:
    """Belirtilen ada ve renge göre `QIcon` oluşturur."""
    return QIcon(render_icon_pixmap(name, color=color, size=size))


@lru_cache(maxsize=1)
def _load_cropped_logo_image() -> QImage | None:
    """`assets/logo.png` görselini şeffaf boşluklardan kırpıp ortalanmış kare olarak döner."""
    if not APP_LOGO_PNG.is_file():
        return None
    raw = QImage(str(APP_LOGO_PNG)).convertToFormat(QImage.Format.Format_ARGB32)
    if raw.isNull():
        return None

    w, h = raw.width(), raw.height()
    min_x, min_y, max_x, max_y = w, h, -1, -1
    for y in range(h):
        for x in range(w):
            if raw.pixelColor(x, y).alpha() > 16:
                if x < min_x:
                    min_x = x
                if y < min_y:
                    min_y = y
                if x > max_x:
                    max_x = x
                if y > max_y:
                    max_y = y
    if max_x < min_x or max_y < min_y:
        return raw

    bw = max_x - min_x + 1
    bh = max_y - min_y + 1
    side = max(bw, bh)
    pad = max(1, int(round(side * 0.04)))
    canvas_side = side + pad * 2

    cropped = QImage(canvas_side, canvas_side, QImage.Format.Format_ARGB32)
    cropped.fill(Qt.GlobalColor.transparent)
    painter = QPainter(cropped)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    dx = (canvas_side - bw) // 2
    dy = (canvas_side - bh) // 2
    painter.drawImage(dx, dy, raw, min_x, min_y, bw, bh)
    painter.end()
    return cropped


@lru_cache(maxsize=32)
def load_app_logo_pixmap(
    size: int = 22,
    *,
    tint_color: str | None = None,
    scale: int = 2,
) -> QPixmap:
    """Resmi uygulama logosunu HiDPI ve `SmoothTransformation` ile ölçekleyip döndürür."""
    cropped = _load_cropped_logo_image()
    if cropped is None:
        return render_icon_pixmap("app_logo", color=tint_color or "#4CC24E", size=size, scale=scale)

    px = max(1, size * scale)
    scaled = cropped.scaled(
        px,
        px,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    canvas = QImage(px, px, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.GlobalColor.transparent)

    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    ox = (px - scaled.width()) // 2
    oy = (px - scaled.height()) // 2
    painter.drawImage(ox, oy, scaled)

    if tint_color:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(canvas.rect(), QColor(tint_color))
    painter.end()

    pixmap = QPixmap.fromImage(canvas)
    pixmap.setDevicePixelRatio(float(scale))
    return pixmap


def _render_badge_icon_pixmap(cropped: QImage, size: int) -> QPixmap:
    """`logo.png` görselinden görev çubuğu uyumlu beyaz yuvarlak kare rozetli kare üretir."""
    tile = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    tile.fill(Qt.GlobalColor.transparent)
    painter = QPainter(tile)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    inset = 0.5 if size <= 32 else 1.0
    radius = size * 0.22
    badge_rect = QRectF(inset, inset, size - inset * 2.0, size - inset * 2.0)
    painter.setBrush(QColor("#FFFFFF"))
    painter.setPen(QPen(QColor("#D4D4D4"), 1.0 if size <= 48 else max(1.0, size * 0.015)))
    painter.drawRoundedRect(badge_rect, radius, radius)

    inner_pad = size * 0.10
    art_size = max(1, int(round(size - inner_pad * 2.0)))
    scaled = cropped.scaled(
        art_size,
        art_size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    ax = (size - scaled.width()) / 2.0
    ay = (size - scaled.height()) / 2.0
    painter.drawImage(QRectF(ax, ay, scaled.width(), scaled.height()), scaled)
    painter.end()
    return QPixmap.fromImage(tile)


def load_app_icon() -> QIcon:
    """Pencere, görev çubuğu ve sistem tepsisi için `.ico` + `.png` çoklu boyutlu `QIcon`."""
    combined = QIcon()
    present_sizes: set[int] = set()

    if APP_LOGO_ICO.is_file():
        ico = QIcon(str(APP_LOGO_ICO))
        if not ico.isNull():
            for sz in ico.availableSizes():
                pm = ico.pixmap(sz)
                if not pm.isNull():
                    combined.addPixmap(pm)
                    present_sizes.add(sz.width())

    cropped = _load_cropped_logo_image()
    if cropped is not None:
        for s in (16, 20, 24, 32, 40, 48, 64, 128, 256):
            if s not in present_sizes:
                combined.addPixmap(_render_badge_icon_pixmap(cropped, s))
                present_sizes.add(s)

    if not combined.isNull():
        return combined

    return make_icon("app_logo", color="#4CC24E", size=32)


def _configure_win32_user32():
    import ctypes
    import ctypes.wintypes

    user32 = ctypes.windll.user32
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int

    user32.LoadImageW.argtypes = [
        ctypes.wintypes.HINSTANCE,
        ctypes.wintypes.LPCWSTR,
        ctypes.wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.wintypes.UINT,
    ]
    user32.LoadImageW.restype = ctypes.wintypes.HANDLE

    user32.SendMessageW.argtypes = [
        ctypes.wintypes.HWND,
        ctypes.wintypes.UINT,
        ctypes.c_size_t,
        ctypes.c_ssize_t,
    ]
    user32.SendMessageW.restype = ctypes.c_ssize_t

    user32.DestroyIcon.argtypes = [ctypes.wintypes.HANDLE]
    user32.DestroyIcon.restype = ctypes.wintypes.BOOL

    set_cls = getattr(user32, "SetClassLongPtrW", None)
    if set_cls is not None:
        set_cls.argtypes = [ctypes.wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        set_cls.restype = ctypes.c_void_p
    else:
        set_cls = user32.SetClassLongW
        set_cls.argtypes = [ctypes.wintypes.HWND, ctypes.c_int, ctypes.c_long]
        set_cls.restype = ctypes.c_ulong
    return user32, set_cls


def get_win32_window_icons(hwnd: int) -> tuple[int, int]:
    """Win32 `WM_GETICON` ile pencereye atanmış `(small, big)` `HICON` değerlerini döner."""
    if sys.platform != "win32" or hwnd <= 0:
        return (0, 0)
    try:
        user32, _set_cls = _configure_win32_user32()
        WM_GETICON = 0x007F
        ICON_SMALL = 0
        ICON_BIG = 1
        sm = int(user32.SendMessageW(hwnd, WM_GETICON, ICON_SMALL, 0) or 0)
        bg = int(user32.SendMessageW(hwnd, WM_GETICON, ICON_BIG, 0) or 0)
        return (sm, bg)
    except Exception:
        return (0, 0)


def apply_win32_window_icon(hwnd: int) -> tuple[int, int]:
    """`assets/logo.ico` ikonlarını `WM_SETICON` ve `SetClassLongPtrW` ile `HWND`'ye bağlar."""
    if sys.platform != "win32" or hwnd <= 0 or not APP_LOGO_ICO.is_file():
        return (0, 0)
    try:
        user32, set_cls = _configure_win32_user32()
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1
        ICON_SMALL2 = 2
        SM_CXICON = 11
        SM_CYICON = 12
        SM_CXSMICON = 49
        SM_CYSMICON = 50
        GCLP_HICON = -14
        GCLP_HICONSM = -34

        sm_w = max(16, int(user32.GetSystemMetrics(SM_CXSMICON) or 16))
        sm_h = max(16, int(user32.GetSystemMetrics(SM_CYSMICON) or 16))
        bg_w = max(32, int(user32.GetSystemMetrics(SM_CXICON) or 32))
        bg_h = max(32, int(user32.GetSystemMetrics(SM_CYICON) or 32))

        ico_path = str(APP_LOGO_ICO.resolve())
        h_small = int(user32.LoadImageW(None, ico_path, IMAGE_ICON, sm_w, sm_h, LR_LOADFROMFILE) or 0)
        h_big = int(user32.LoadImageW(None, ico_path, IMAGE_ICON, bg_w, bg_h, LR_LOADFROMFILE) or 0)

        if h_small:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, h_small)
            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL2, h_small)
            set_cls(hwnd, GCLP_HICONSM, h_small)
        if h_big:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, h_big)
            set_cls(hwnd, GCLP_HICON, h_big)

        return (h_small, h_big)
    except Exception:
        return (0, 0)


def destroy_win32_icons(handles: tuple[int, int]) -> None:
    """Daha önce `apply_win32_window_icon` ile yüklenen `HICON` nesnelerini temizler."""
    if sys.platform != "win32":
        return
    try:
        user32, _set_cls = _configure_win32_user32()
        for h in handles:
            if h:
                user32.DestroyIcon(h)
    except Exception:
        pass
