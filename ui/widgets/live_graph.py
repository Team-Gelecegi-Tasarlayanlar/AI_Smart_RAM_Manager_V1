"""Kalıp B için 60 FPS `QPainter` tabanlı canlı grafik bileşenleri (`ui/widgets/live_graph.py`).

- `LiveGraphWidget`: Keskin köşeli (`0px`) ana ve mini (`56×36 px`) canlı grafik.
  - Birincil seri: düz çizgi + yarı saydam alan dolgusu.
  - İkincil seri (Disk Yazma / Ağ Gönder): kesikli çizgi (`Qt.PenStyle.DashLine`).
  - Dinamik kademeli veya sabit üst ölçek, sağ üst etiket ve altta `60 saniye` – `0`.
- `MemoryCompositionBar`: Keskin köşeli (`0px`), 3 bölümlü yatay bellek bileşimi çubuğu.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ui.theme.tokens import DARK_TOKENS, ThemeTokens

_AUTO_SCALE_STEPS = (
    100.0,
    500.0,
    1024.0,
    2560.0,
    5120.0,
    10240.0,
    25600.0,
    51200.0,
    102400.0,
    256000.0,
    512000.0,
    1048576.0,
)


def _pick_auto_ceiling(peak: float) -> float:
    if peak <= 0.0:
        return _AUTO_SCALE_STEPS[0]
    for step in _AUTO_SCALE_STEPS:
        if peak <= step * 0.92:
            return step
    # Çok yüksek hızlarda bir üst 2'nin katı
    val = _AUTO_SCALE_STEPS[-1]
    while peak > val * 0.92:
        val *= 2.0
    return val


class LiveGraphWidget(QWidget):
    """Kalıp B: Keskin köşeli (`0px`), çift serili `QPainter` canlı telemetri grafiği."""

    def __init__(
        self,
        line_color: str = "#117DBB",
        *,
        compact: bool = False,
        max_value: float | None = 100.0,
        auto_scale: bool = False,
        show_axis_labels: bool = True,
        time_axis_label: str = "60 saniye",
        scale_formatter: Callable[[float], str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._line_color = QColor(line_color)
        self._compact = compact
        self._fixed_max = max_value
        self._auto_scale = auto_scale
        self._show_axis_labels = show_axis_labels and not compact
        self._time_axis_label = time_axis_label
        self._scale_formatter = scale_formatter
        self._active_border = not compact
        self._tokens: ThemeTokens = DARK_TOKENS

        self._primary: list[float] = []
        self._secondary: list[float] | None = None
        self._top_label_override: str | None = None
        self._current_max: float = float(max_value if max_value and max_value > 0 else 100.0)

        self._axis_font = QFont()
        self._axis_font.setPointSizeF(8.5)

        if compact:
            self.setFixedSize(56, 36)
        else:
            self.setMinimumHeight(92)

    def set_line_color(self, hex_color: str) -> None:
        color = QColor(hex_color)
        if color.isValid() and color != self._line_color:
            self._line_color = color
            self.update()

    def set_active_border(self, active: bool) -> None:
        if active != self._active_border:
            self._active_border = active
            self.update()

    def set_time_axis_label(self, text: str) -> None:
        if text != self._time_axis_label:
            self._time_axis_label = text
            if self._show_axis_labels:
                self.update()

    def set_scale_formatter(self, formatter: Callable[[float], str] | None) -> None:
        self._scale_formatter = formatter
        self.update()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.update()

    def current_max_value(self) -> float:
        return self._current_max

    def set_series(
        self,
        primary: Sequence[float],
        secondary: Sequence[float] | None = None,
        *,
        max_value: float | None = None,
        top_label: str | None = None,
    ) -> None:
        self._primary = [float(v) for v in primary]
        self._secondary = [float(v) for v in secondary] if secondary is not None else None
        self._top_label_override = top_label

        if max_value is not None and max_value > 0.0:
            self._current_max = float(max_value)
        elif self._auto_scale:
            peak = max(self._primary, default=0.0)
            if self._secondary:
                peak = max(peak, max(self._secondary, default=0.0))
            self._current_max = _pick_auto_ceiling(peak)
        elif self._fixed_max is not None and self._fixed_max > 0.0:
            self._current_max = float(self._fixed_max)
        else:
            self._current_max = 100.0
        self.update()

    def _effective_top_label(self) -> str:
        if self._top_label_override is not None:
            return self._top_label_override
        if self._scale_formatter is not None:
            return self._scale_formatter(self._current_max)
        return f"%{int(round(self._current_max))}"

    def _build_paths(
        self,
        values: Sequence[float],
        plot_rect: QRectF,
        max_val: float,
    ) -> tuple[QPainterPath, QPainterPath]:
        line_path = QPainterPath()
        fill_path = QPainterPath()
        n = len(values)
        if n == 0 or max_val <= 0.0:
            return (line_path, fill_path)

        left = plot_rect.left()
        top = plot_rect.top()
        width = plot_rect.width()
        height = plot_rect.height()
        bottom = plot_rect.bottom()

        if n == 1:
            norm = max(0.0, min(1.0, values[0] / max_val))
            y = bottom - norm * height
            line_path.moveTo(left, y)
            line_path.lineTo(left + width, y)
            fill_path.moveTo(left, bottom)
            fill_path.lineTo(left, y)
            fill_path.lineTo(left + width, y)
            fill_path.lineTo(left + width, bottom)
            fill_path.closeSubpath()
            return (line_path, fill_path)

        step_x = width / float(n - 1)
        pts: list[QPointF] = []
        for idx, raw in enumerate(values):
            norm = max(0.0, min(1.0, raw / max_val))
            x = left + idx * step_x
            y = bottom - norm * height
            pts.append(QPointF(x, y))

        line_path.moveTo(pts[0])
        fill_path.moveTo(QPointF(pts[0].x(), bottom))
        fill_path.lineTo(pts[0])
        for pt in pts[1:]:
            line_path.lineTo(pt)
            fill_path.lineTo(pt)
        fill_path.lineTo(QPointF(pts[-1].x(), bottom))
        fill_path.closeSubpath()
        return (line_path, fill_path)

    def paintEvent(self, _event) -> None:
        w = self.width()
        h = self.height()
        if w <= 2 or h <= 2:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        # Üst/alt etiket alanlarını ayır
        top_margin = 16.0 if self._show_axis_labels else 0.0
        bottom_margin = 16.0 if self._show_axis_labels else 0.0
        plot_rect = QRectF(0.5, top_margin + 0.5, float(w) - 1.0, max(4.0, float(h) - top_margin - bottom_margin - 1.0))

        # Grafik zemini (saf siyah / saf beyaz)
        painter.fillRect(plot_rect, QColor(self._tokens.content))

        # İnce ızgara çizgileri
        grid_color = QColor(self._tokens.chart_grid)
        grid_pen = QPen(grid_color, 1.0)
        painter.setPen(grid_pen)
        h_divs = 2 if self._compact else 4
        v_divs = 3 if self._compact else 10
        for i in range(1, h_divs):
            y = plot_rect.top() + (plot_rect.height() * i) / h_divs
            painter.drawLine(QPointF(plot_rect.left(), y), QPointF(plot_rect.right(), y))
        for i in range(1, v_divs):
            x = plot_rect.left() + (plot_rect.width() * i) / v_divs
            painter.drawLine(QPointF(x, plot_rect.top()), QPointF(x, plot_rect.bottom()))

        # Veri serilerini çiz
        painter.save()
        painter.setClipRect(plot_rect.adjusted(0.5, 0.5, -0.5, -0.5))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self._primary:
            line_path, fill_path = self._build_paths(self._primary, plot_rect, self._current_max)
            fill_color = QColor(self._line_color)
            fill_color.setAlpha(46 if self._tokens.is_dark else 38)
            painter.fillPath(fill_path, fill_color)
            line_pen = QPen(self._line_color, 1.25 if self._compact else 1.5)
            painter.setPen(line_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(line_path)

        if self._secondary:
            sec_line, _sec_fill = self._build_paths(self._secondary, plot_rect, self._current_max)
            sec_color = QColor(self._line_color)
            sec_color.setAlpha(210)
            sec_pen = QPen(sec_color, 1.1 if self._compact else 1.35, Qt.PenStyle.DashLine)
            painter.setPen(sec_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(sec_line)

        painter.restore()

        # Keskin 0px dış kenarlık
        border_color = QColor(self._line_color) if self._active_border else QColor(self._tokens.border_control)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setPen(QPen(border_color, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(plot_rect)

        # Üst sağ ölçek ve alt zaman ekseni
        if self._show_axis_labels:
            painter.setFont(self._axis_font)
            painter.setPen(QColor(self._tokens.text_secondary))
            painter.drawText(
                QRectF(0.0, 0.0, float(w), top_margin - 2.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
                self._effective_top_label(),
            )
            painter.drawText(
                QRectF(0.0, plot_rect.bottom() + 2.0, float(w) * 0.6, bottom_margin - 2.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                self._time_axis_label,
            )
            painter.drawText(
                QRectF(float(w) * 0.6, plot_rect.bottom() + 2.0, float(w) * 0.4, bottom_margin - 2.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                "0",
            )

        painter.end()


class MemoryCompositionBar(QWidget):
    """Bellek bileşimini 3 yatay segmentte (`Kullanımda`, `Önbellek`, `Boş`) gösteren `0px` çubuk."""

    def __init__(self, accent_color: str = "#8B12AE", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QColor(accent_color)
        self._tokens: ThemeTokens = DARK_TOKENS
        self._in_use: float = 0.0
        self._cached: float = 0.0
        self._free: float = 1.0
        self.setFixedHeight(26)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.update()

    def set_composition(
        self,
        in_use_ratio: float,
        cached_ratio: float,
        free_ratio: float,
        tooltip_text: str = "",
    ) -> None:
        iu = max(0.0, min(1.0, float(in_use_ratio)))
        ca = max(0.0, min(1.0 - iu, float(cached_ratio)))
        fr = max(0.0, min(1.0, float(free_ratio)))
        if (iu, ca, fr) != (self._in_use, self._cached, self._free):
            self._in_use = iu
            self._cached = ca
            self._free = fr
            self.update()
        if tooltip_text:
            self.setToolTip(tooltip_text)

    def paintEvent(self, _event) -> None:
        w = float(self.width())
        h = float(self.height())
        if w <= 2.0 or h <= 2.0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        painter.fillRect(rect, QColor(self._tokens.content))

        inner_w = max(1.0, rect.width() - 1.0)
        use_w = inner_w * self._in_use
        cache_w = inner_w * self._cached

        if use_w > 0.5:
            c_use = QColor(self._color)
            c_use.setAlpha(185 if self._tokens.is_dark else 170)
            painter.fillRect(QRectF(rect.left() + 0.5, rect.top() + 0.5, use_w, rect.height() - 1.0), c_use)

        if cache_w > 0.5:
            c_cache = QColor(self._color)
            c_cache.setAlpha(72 if self._tokens.is_dark else 58)
            painter.fillRect(
                QRectF(rect.left() + 0.5 + use_w, rect.top() + 0.5, cache_w, rect.height() - 1.0),
                c_cache,
            )

        painter.setPen(QPen(self._color, 1.0))
        if use_w > 1.0:
            x = rect.left() + 0.5 + use_w
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        if cache_w > 1.0:
            x2 = rect.left() + 0.5 + use_w + cache_w
            painter.drawLine(QPointF(x2, rect.top()), QPointF(x2, rect.bottom()))

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect)
        painter.end()
