"""Özel HSV renk çarkı ve tema uyumlu renk seçme penceresi (`ColorWheelDialog`)."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ui.theme.tokens import ACCENT_PRESETS, DARK_TOKENS, ThemeTokens


class HSVColorWheel(QWidget):
    """Dairesel HSV renk çarkı (Hue açısal, Saturation yarıçap boyunca)."""

    color_changed = Signal(QColor)

    def __init__(
        self,
        initial_color: str = "#4CC24E",
        border_color: str = DARK_TOKENS.border_control,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setFixedSize(210, 210)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._border_color: str = border_color

        color = QColor(initial_color)
        if not color.isValid():
            color = QColor("#4CC24E")
        h, s, v, _ = color.getHsvF()
        self._hue: float = max(0.0, h)
        self._sat: float = max(0.0, min(1.0, s))
        self._val: float = max(0.1, min(1.0, v))

        self._wheel_image: QImage | None = None
        self._cached_val: float = -1.0
        self._cached_size: int = -1

    def current_color(self) -> QColor:
        return QColor.fromHsvF(self._hue % 1.0, self._sat, self._val)

    def set_color(self, color: QColor) -> None:
        if not color.isValid():
            return
        h, s, v, _ = color.getHsvF()
        if h >= 0.0:
            self._hue = h
        self._sat = max(0.0, min(1.0, s))
        self._val = max(0.05, min(1.0, v))
        self.update()

    def set_brightness(self, value_0_100: int) -> None:
        self._val = max(0.05, min(1.0, value_0_100 / 100.0))
        self.update()
        self.color_changed.emit(self.current_color())

    def brightness_percent(self) -> int:
        return int(round(self._val * 100))

    def _ensure_image(self) -> QImage:
        size = min(self.width(), self.height())
        if (
            self._wheel_image is not None
            and abs(self._cached_val - self._val) < 0.01
            and self._cached_size == size
        ):
            return self._wheel_image

        img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        cx = cy = size / 2.0
        radius = size / 2.0 - 4.0

        for y in range(size):
            dy = y - cy
            for x in range(size):
                dx = x - cx
                dist = math.hypot(dx, dy)
                if dist <= radius:
                    sat = dist / radius
                    angle = math.atan2(-dy, dx)
                    hue = (angle / (2.0 * math.pi)) % 1.0
                    c = QColor.fromHsvF(hue, sat, self._val)
                    img.setPixelColor(x, y, c)

        self._wheel_image = img
        self._cached_val = self._val
        self._cached_size = size
        return img

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        img = self._ensure_image()
        ox = (self.width() - img.width()) / 2.0
        oy = (self.height() - img.height()) / 2.0
        painter.drawImage(QPointF(ox, oy), img)

        cx = self.width() / 2.0
        cy = self.height() / 2.0
        radius = min(self.width(), self.height()) / 2.0 - 4.0

        # Dış çerçeve
        painter.setPen(QPen(QColor(self._border_color), 1.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(cx, cy), radius, radius)

        # Seçim göstergesi
        angle = self._hue * 2.0 * math.pi
        px = cx + math.cos(angle) * self._sat * radius
        py = cy - math.sin(angle) * self._sat * radius
        painter.setPen(QPen(QColor("#111111"), 3.0))
        painter.drawEllipse(QPointF(px, py), 6.5, 6.5)
        painter.setPen(QPen(QColor("#FFFFFF"), 1.6))
        painter.drawEllipse(QPointF(px, py), 6.5, 6.5)
        painter.end()

    def _pick_at(self, pos: QPointF) -> None:
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        radius = min(self.width(), self.height()) / 2.0 - 4.0
        dx = pos.x() - cx
        dy = pos.y() - cy
        dist = min(math.hypot(dx, dy), radius)
        self._sat = dist / max(1.0, radius)
        self._hue = (math.atan2(-dy, dx) / (2.0 * math.pi)) % 1.0
        self.update()
        self.color_changed.emit(self.current_color())

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pick_at(event.position())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._pick_at(event.position())
            event.accept()
            return
        super().mouseMoveEvent(event)


class ColorWheelDialog(QDialog):
    """HSV renk çarkı, parlaklık kaydırıcısı ve HEX girişli tema uyumlu pencere."""

    color_previewed = Signal(str)

    def __init__(
        self,
        initial_color: str = "#4CC24E",
        *,
        title: str = "Renk Seç",
        brightness_label: str = "Parlaklık",
        hex_label: str = "HEX",
        ok_text: str = "Uygula",
        cancel_text: str = "İptal",
        tokens: ThemeTokens = DARK_TOKENS,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ColorWheelDialog")
        self.setWindowTitle(title)
        self.setModal(True)
        self.setFixedSize(310, 415)

        start = QColor(initial_color)
        if not start.isValid():
            start = QColor("#4CC24E")
        self._selected_hex = start.name().upper()
        self._updating_hex = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        # Renk çarkı
        wheel_row = QHBoxLayout()
        wheel_row.addStretch(1)
        self.wheel = HSVColorWheel(self._selected_hex, border_color=tokens.border_control, parent=self)
        self.wheel.color_changed.connect(self._on_wheel_changed)
        wheel_row.addWidget(self.wheel)
        wheel_row.addStretch(1)
        layout.addLayout(wheel_row)

        # Parlaklık slider
        bright_row = QHBoxLayout()
        bright_lbl = QLabel(brightness_label)
        bright_lbl.setObjectName("MutedLabel")
        bright_row.addWidget(bright_lbl)
        self.brightness_slider = QSlider(Qt.Orientation.Horizontal)
        self.brightness_slider.setRange(10, 100)
        self.brightness_slider.setValue(self.wheel.brightness_percent())
        self.brightness_slider.valueChanged.connect(self.wheel.set_brightness)
        bright_row.addWidget(self.brightness_slider, 1)
        layout.addLayout(bright_row)

        # Önizleme ve HEX girişi
        hex_row = QHBoxLayout()
        hex_row.setSpacing(10)
        self.preview_swatch = QFrame()
        self.preview_swatch.setFixedSize(44, 28)
        hex_row.addWidget(self.preview_swatch)

        hex_lbl = QLabel(hex_label)
        hex_lbl.setObjectName("MutedLabel")
        hex_row.addWidget(hex_lbl)

        self.hex_input = QLineEdit(self._selected_hex)
        self.hex_input.setObjectName("SettingsInput")
        self.hex_input.setMaxLength(7)
        self.hex_input.textEdited.connect(self._on_hex_edited)
        hex_row.addWidget(self.hex_input, 1)
        layout.addLayout(hex_row)

        # Hızlı preset düğmeleri
        presets_row = QHBoxLayout()
        presets_row.setSpacing(8)
        presets_row.addStretch(1)
        for _name, hex_code in ACCENT_PRESETS:
            btn = QToolButton()
            btn.setFixedSize(22, 22)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(hex_code)
            btn.setStyleSheet(
                f"QToolButton {{ background-color: {hex_code}; border: 1px solid {tokens.border_control}; border-radius: 4px; }}"
            )
            btn.clicked.connect(lambda _c=False, h=hex_code: self.set_hex(h))
            presets_row.addWidget(btn)
        presets_row.addStretch(1)
        layout.addLayout(presets_row)

        # Butonlar
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)

        self.cancel_btn = QPushButton(cancel_text)
        self.cancel_btn.setObjectName("SecondaryButton")
        self.cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(self.cancel_btn)

        self.ok_btn = QPushButton(ok_text)
        self.ok_btn.setObjectName("PrimaryAccentButton")
        self.ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(self.ok_btn)
        layout.addLayout(btn_row)

        self._tokens = tokens
        self._update_swatch()
        hover_accent = QColor(tokens.accent_primary).lighter(112).name()
        self.setStyleSheet(
            f"QDialog#ColorWheelDialog {{ background-color: {tokens.settings_card}; border: 1px solid {tokens.border_control}; }}"
            f"QPushButton#PrimaryAccentButton {{ background-color: {tokens.accent_primary}; color: {tokens.accent_on_fill}; border: none; border-radius: 4px; padding: 6px 16px; font-weight: 600; }}"
            f"QPushButton#PrimaryAccentButton:hover {{ background-color: {hover_accent}; }}"
        )

    def selected_hex(self) -> str:
        return self._selected_hex

    def set_hex(self, hex_code: str) -> None:
        c = QColor(hex_code)
        if not c.isValid():
            return
        self._selected_hex = c.name().upper()
        self.wheel.set_color(c)
        self.brightness_slider.blockSignals(True)
        self.brightness_slider.setValue(self.wheel.brightness_percent())
        self.brightness_slider.blockSignals(False)
        self._updating_hex = True
        self.hex_input.setText(self._selected_hex)
        self._updating_hex = False
        self._update_swatch()
        self.color_previewed.emit(self._selected_hex)

    def _on_wheel_changed(self, color: QColor) -> None:
        self._selected_hex = color.name().upper()
        self._updating_hex = True
        self.hex_input.setText(self._selected_hex)
        self._updating_hex = False
        self._update_swatch()
        self.color_previewed.emit(self._selected_hex)

    def _on_hex_edited(self, text: str) -> None:
        if self._updating_hex:
            return
        candidate = text.strip()
        if not candidate.startswith("#") and len(candidate) == 6:
            candidate = "#" + candidate
        c = QColor(candidate)
        if c.isValid() and len(candidate) == 7:
            self._selected_hex = c.name().upper()
            self.wheel.set_color(c)
            self.brightness_slider.blockSignals(True)
            self.brightness_slider.setValue(self.wheel.brightness_percent())
            self.brightness_slider.blockSignals(False)
            self._update_swatch()
            self.color_previewed.emit(self._selected_hex)

    def _update_swatch(self) -> None:
        self.preview_swatch.setStyleSheet(
            f"background-color: {self._selected_hex}; border: 1px solid {self._tokens.border_control}; border-radius: 4px;"
        )
