"""Özel çizimli koyu/açık tema uyumlu, animasyonlu Toggle Switch bileşeni."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QWidget

from ui.theme.tokens import DARK_TOKENS, ThemeTokens


class ToggleSwitch(QAbstractButton):
    """`40×20px` boyutunda, vurgu rengine ve animasyon ayarına duyarlı anahtar."""

    def __init__(
        self,
        checked: bool = False,
        animations_enabled: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(40, 20)

        self._tokens: ThemeTokens = DARK_TOKENS
        self._animations_enabled: bool = animations_enabled
        self._knob_pos: float = 1.0 if checked else 0.0

        self._anim = QPropertyAnimation(self, b"knob_position", self)
        self._anim.setDuration(130)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self.setChecked(checked)
        self.toggled.connect(self._animate_to_checked)

    def _get_knob_position(self) -> float:
        return self._knob_pos

    def _set_knob_position(self, value: float) -> None:
        self._knob_pos = float(value)
        self.update()

    knob_position = Property(float, _get_knob_position, _set_knob_position)

    def sizeHint(self) -> QSize:
        return QSize(40, 20)

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        if not self._animations_enabled and self._anim.state() == QPropertyAnimation.State.Running:
            self._anim.stop()
            self._knob_pos = 1.0 if self.isChecked() else 0.0
            self.update()

    def setChecked(self, checked: bool) -> None:
        was_blocked = self.signalsBlocked()
        super().setChecked(checked)
        if was_blocked or not self._animations_enabled:
            self._anim.stop()
            self._knob_pos = 1.0 if checked else 0.0
            self.update()

    def _animate_to_checked(self, checked: bool) -> None:
        target = 1.0 if checked else 0.0
        if not self._animations_enabled or not self.isVisible():
            self._anim.stop()
            self._knob_pos = target
            self.update()
            return
        self._anim.stop()
        self._anim.setStartValue(self._knob_pos)
        self._anim.setEndValue(target)
        self._anim.start()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.update()

    def set_accent_color(self, color: str) -> None:
        self._tokens = replace(self._tokens, accent_primary=color)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(1.0, 1.0, float(self.width()) - 2.0, float(self.height()) - 2.0)
        radius = rect.height() / 2.0

        if not self.isEnabled():
            track_color = QColor(self._tokens.control_bg)
            border_color = QColor(self._tokens.border_subtle)
            thumb_color = QColor(self._tokens.text_disabled)
            painter.setBrush(track_color)
            painter.setPen(QPen(border_color, 1.0))
            painter.drawRoundedRect(rect, radius, radius)
        elif self.isChecked():
            track_color = QColor(self._tokens.accent_primary)
            thumb_color = QColor(self._tokens.accent_on_fill)
            painter.setBrush(track_color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, radius, radius)
        else:
            track_color = QColor(self._tokens.control_bg)
            border_color = QColor(self._tokens.border_control)
            thumb_color = QColor(self._tokens.text_secondary)
            painter.setBrush(track_color)
            painter.setPen(QPen(border_color, 1.0))
            painter.drawRoundedRect(rect, radius, radius)

        knob_d = 12.0
        y = (float(self.height()) - knob_d) / 2.0
        min_x = 4.0
        max_x = float(self.width()) - knob_d - 4.0
        x = min_x + (max_x - min_x) * max(0.0, min(1.0, self._knob_pos))

        painter.setBrush(thumb_color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(x, y, knob_d, knob_d))
        painter.end()
