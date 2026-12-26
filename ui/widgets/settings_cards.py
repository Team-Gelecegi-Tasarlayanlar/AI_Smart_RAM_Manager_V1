"""Kalıp C (Ayarlar) için animasyonlu kart ve kontrol bileşenleri."""

from __future__ import annotations

from PySide6.QtCore import Property, QEasingCurve, QPointF, QPropertyAnimation, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ui.theme.icons import make_icon, render_icon_pixmap
from ui.theme.tokens import ACCENT_PRESETS, DARK_TOKENS, ThemeTokens
from ui.widgets.toggle_switch import ToggleSwitch

_QWIDGETSIZE_MAX = 16777215


class StyledComboBox(QComboBox):
    """Tekerlek kaydırmasını yok sayan, özel chevronlu ve animasyonlu açılır liste."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tokens: ThemeTokens = DARK_TOKENS
        self._animations_enabled: bool = True
        self._highlight_progress: float = 0.0
        self._popup_anim: QPropertyAnimation | None = None

        self._highlight_anim = QPropertyAnimation(self, b"highlight_progress", self)
        self._highlight_anim.setDuration(240)
        self._highlight_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.currentIndexChanged.connect(self._on_index_changed_anim)

    def _get_highlight(self) -> float:
        return self._highlight_progress

    def _set_highlight(self, val: float) -> None:
        self._highlight_progress = max(0.0, min(1.0, float(val)))
        self.update()

    highlight_progress = Property(float, _get_highlight, _set_highlight)

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        if not self._animations_enabled:
            self._highlight_anim.stop()
            self._highlight_progress = 0.0
            self._stop_popup_anim(restore_opacity=True)
            self.update()

    def _on_index_changed_anim(self) -> None:
        if not self._animations_enabled or not self.isVisible() or self.signalsBlocked():
            return
        self._highlight_anim.stop()
        self._highlight_anim.setStartValue(1.0)
        self._highlight_anim.setEndValue(0.0)
        self._highlight_anim.start()

    def _stop_popup_anim(self, *, restore_opacity: bool = True) -> None:
        if self._popup_anim is not None:
            self._popup_anim.stop()
            self._popup_anim.deleteLater()
            self._popup_anim = None
        if restore_opacity:
            popup = self.view().window() if self.view() is not None else None
            if popup is not None:
                popup.setMaximumHeight(_QWIDGETSIZE_MAX)
                popup.setWindowOpacity(1.0)

    def showPopup(self) -> None:
        self._stop_popup_anim(restore_opacity=True)
        super().showPopup()
        popup = self.view().window() if self.view() is not None else None
        if popup is None:
            return
        # Popup yüksekliğini asla 0'a kilitleme; Win32 odak/boyut donmasını önle.
        popup.setMaximumHeight(_QWIDGETSIZE_MAX)
        if not self._animations_enabled:
            popup.setWindowOpacity(1.0)
            return

        popup.setWindowOpacity(0.0)
        anim = QPropertyAnimation(popup, b"windowOpacity", self)
        anim.setDuration(110)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.finished.connect(lambda: self._on_popup_anim_finished(popup))
        self._popup_anim = anim
        anim.start()

    def _on_popup_anim_finished(self, popup: QWidget) -> None:
        if popup is not None:
            popup.setWindowOpacity(1.0)
        self._popup_anim = None

    def hidePopup(self) -> None:
        self._stop_popup_anim(restore_opacity=True)
        super().hidePopup()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.update()

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self._highlight_progress > 0.01:
            accent = QColor(self._tokens.accent_primary)
            accent.setAlphaF(self._highlight_progress * 0.85)
            painter.setPen(QPen(accent, 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(1.0, 1.0, float(self.width()) - 2.0, float(self.height()) - 2.0), 4.0, 4.0)

        color = self._tokens.text_secondary if self.isEnabled() else self._tokens.text_disabled
        pix = render_icon_pixmap("chevron_down", color=color, size=12)
        x = self.width() - 26 + (26 - 12) // 2
        y = (self.height() - 12) // 2
        painter.drawPixmap(x, y, pix)
        painter.end()


class StyledSpinBox(QSpinBox):
    """Tekerlek kaydırmasını yok sayan, kompakt ve özel oklu sayı kutusu."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tokens: ThemeTokens = DARK_TOKENS
        self.setFixedWidth(78)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.update()

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = self._tokens.text_secondary if self.isEnabled() else self._tokens.text_disabled
        up_pix = render_icon_pixmap("chevron_up", color=color, size=10)
        down_pix = render_icon_pixmap("chevron_down", color=color, size=10)
        x = self.width() - 20 + (20 - 10) // 2
        half = self.height() // 2
        up_y = max(1, (half - 10) // 2 + 1)
        down_y = half + max(0, (self.height() - half - 10) // 2 - 1)
        painter.drawPixmap(x, up_y, up_pix)
        painter.drawPixmap(x, down_y, down_pix)
        painter.end()


class NoWheelSlider(QSlider):
    """Sayfa kaydırılırken yanlışlıkla değer değiştirmeyen kaydırıcı."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()


class AnimatedSlider(NoWheelSlider):
    """Tıklama ve dış güncellemede tutamaç/dolgu çubuğunu akıcı kaydıran slider."""

    def __init__(self, orientation: Qt.Orientation = Qt.Orientation.Horizontal, parent: QWidget | None = None) -> None:
        super().__init__(orientation, parent)
        self._tokens: ThemeTokens = DARK_TOKENS
        self._animations_enabled: bool = True
        self._visual_value: float = float(self.value())
        self._dragging: bool = False
        self.setFixedHeight(22)

        self._glide_anim = QPropertyAnimation(self, b"visual_value", self)
        self._glide_anim.setDuration(160)
        self._glide_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.valueChanged.connect(self._on_value_changed)

    def _get_visual_value(self) -> float:
        return self._visual_value

    def _set_visual_value(self, val: float) -> None:
        self._visual_value = float(val)
        self.update()

    visual_value = Property(float, _get_visual_value, _set_visual_value)

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        if not self._animations_enabled and self._glide_anim.state() == QPropertyAnimation.State.Running:
            self._glide_anim.stop()
            self._visual_value = float(self.value())
            self.update()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.update()

    def _on_value_changed(self, value: int) -> None:
        if self._dragging or not self._animations_enabled or not self.isVisible():
            self._glide_anim.stop()
            self._visual_value = float(value)
            self.update()
            return
        self._glide_anim.stop()
        self._glide_anim.setStartValue(self._visual_value)
        self._glide_anim.setEndValue(float(value))
        self._glide_anim.start()

    def _value_from_x(self, x: float) -> int:
        margin = 8.0
        usable = max(1.0, float(self.width()) - 2.0 * margin)
        ratio = max(0.0, min(1.0, (x - margin) / usable))
        return int(round(self.minimum() + ratio * (self.maximum() - self.minimum())))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            new_val = self._value_from_x(event.position().x())
            if new_val != self.value():
                self.setValue(new_val)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._dragging = True
            new_val = self._value_from_x(event.position().x())
            self.setValue(new_val)
            self._visual_value = float(new_val)
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._dragging = False
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        margin = 8.0
        usable = max(1.0, float(self.width()) - 2.0 * margin)
        span = max(1.0, float(self.maximum() - self.minimum()))
        ratio = max(0.0, min(1.0, (self._visual_value - self.minimum()) / span))
        handle_x = margin + ratio * usable
        cy = float(self.height()) / 2.0

        # İz (track)
        track_h = 4.0
        track_rect = QRectF(margin, cy - track_h / 2.0, usable, track_h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._tokens.border_control))
        painter.drawRoundedRect(track_rect, 2.0, 2.0)

        # Dolu kısım
        fill_color = QColor(self._tokens.accent_primary if self.isEnabled() else self._tokens.text_disabled)
        fill_rect = QRectF(margin, cy - track_h / 2.0, max(0.0, handle_x - margin), track_h)
        painter.setBrush(fill_color)
        painter.drawRoundedRect(fill_rect, 2.0, 2.0)

        # Tutamaç (handle)
        painter.setBrush(fill_color)
        painter.setPen(QPen(QColor(self._tokens.settings_card), 2.0))
        painter.drawEllipse(QPointF(handle_x, cy), 7.0, 7.0)
        painter.end()


class SectionHeader(QLabel):
    """Ayar bölümü başlığı (`14px` SemiBold)."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("SettingsSectionHeader")


class SettingsCard(QFrame):
    """Standart ayar kartı (`7px` köşe). Toggle içeren kartlarda tüm satır tıklanabilir."""

    def __init__(
        self,
        icon_name: str,
        title: str,
        description: str,
        right_widget: QWidget | None = None,
        toggle_target: ToggleSwitch | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsCard")
        self._icon_name = icon_name
        self._tokens: ThemeTokens = DARK_TOKENS
        self._toggle_target: ToggleSwitch | None = toggle_target or (
            right_widget if isinstance(right_widget, ToggleSwitch) else None
        )

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(14)

        self.icon_label = QLabel()
        self.icon_label.setFixedSize(18, 18)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignVCenter)

        text_box = QVBoxLayout()
        text_box.setContentsMargins(0, 0, 0, 0)
        text_box.setSpacing(2)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("CardTitle")
        text_box.addWidget(self.title_label)

        self.description_label = QLabel(description)
        self.description_label.setObjectName("CardDescription")
        self.description_label.setWordWrap(True)
        text_box.addWidget(self.description_label)

        layout.addLayout(text_box, 1)

        if right_widget is not None:
            layout.addWidget(
                right_widget, 0, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
            )

        if self._toggle_target is not None:
            self.setProperty("clickable", "true")
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.description_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.apply_theme(DARK_TOKENS)

    def set_texts(self, title: str, description: str) -> None:
        self.title_label.setText(title)
        self.description_label.setText(description)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        if (
            self._toggle_target is not None
            and event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(pos)
        ):
            child = self.childAt(pos)
            if child is self._toggle_target or (
                isinstance(child, QAbstractButton) and child is not self._toggle_target
            ):
                super().mouseReleaseEvent(event)
                return
            if self._toggle_target.isEnabled() and self.isEnabled():
                self._toggle_target.click()
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        color = tokens.text_secondary if self.isEnabled() else tokens.text_disabled
        self.icon_label.setPixmap(render_icon_pixmap(self._icon_name, color=color, size=16))


class SliderSpinControl(QWidget):
    """Senkronize `AnimatedSlider` + `StyledSpinBox` yüzde kontrolü."""

    value_changed = Signal(int)

    def __init__(
        self,
        minimum: int = 0,
        maximum: int = 100,
        value: int = 75,
        suffix: str = "%",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._updating = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.slider = AnimatedSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(minimum, maximum)
        self.slider.setValue(value)
        self.slider.setFixedWidth(136)
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.slider)

        self.spinbox = StyledSpinBox()
        self.spinbox.setRange(minimum, maximum)
        self.spinbox.setValue(value)
        self.spinbox.setSuffix(suffix)
        self.spinbox.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.spinbox)

        self.slider.valueChanged.connect(self._on_slider_changed)
        self.spinbox.valueChanged.connect(self._on_spin_changed)

    def set_animations_enabled(self, enabled: bool) -> None:
        self.slider.set_animations_enabled(enabled)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self.slider.apply_theme(tokens)
        self.spinbox.apply_theme(tokens)

    def value(self) -> int:
        return self.spinbox.value()

    def set_value(self, value: int) -> None:
        self._updating = True
        try:
            self.slider.setValue(value)
            self.spinbox.setValue(value)
        finally:
            self._updating = False

    def _on_slider_changed(self, value: int) -> None:
        if self._updating:
            return
        self._updating = True
        try:
            self.spinbox.setValue(value)
        finally:
            self._updating = False
        self.value_changed.emit(value)

    def _on_spin_changed(self, value: int) -> None:
        if self._updating:
            return
        self._updating = True
        try:
            self.slider.setValue(value)
        finally:
            self._updating = False
        self.value_changed.emit(value)


class AccentColorPicker(QWidget):
    """Önceden tanımlanmış vurgu renkleri arasından seçim yaptıran renk paleti."""

    color_selected = Signal(str)

    def __init__(self, selected_color: str = "#4CC24E", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._selected = selected_color.upper()
        self._tokens: ThemeTokens = DARK_TOKENS
        self._buttons: dict[str, QToolButton] = {}

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        for label, hex_code in ACCENT_PRESETS:
            btn = QToolButton()
            btn.setFixedSize(24, 24)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(f"{label} ({hex_code})")
            btn.clicked.connect(lambda _checked=False, c=hex_code: self._on_clicked(c))
            self._buttons[hex_code.upper()] = btn
            layout.addWidget(btn)

        self._refresh_styles()

    def selected_color(self) -> str:
        return self._selected

    def set_selected_color(self, hex_code: str) -> None:
        self._selected = hex_code.upper()
        self._refresh_styles()

    def set_tooltips(self, labels_by_hex: dict[str, str]) -> None:
        for hex_code, btn in self._buttons.items():
            label = labels_by_hex.get(hex_code.upper(), hex_code)
            btn.setToolTip(f"{label} ({hex_code})")

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self._refresh_styles()

    def _on_clicked(self, hex_code: str) -> None:
        self._selected = hex_code.upper()
        self._refresh_styles()
        self.color_selected.emit(hex_code)

    def _refresh_styles(self) -> None:
        border_unselected = self._tokens.border_control
        border_selected = self._tokens.text_primary
        for hex_code, btn in self._buttons.items():
            is_sel = hex_code == self._selected
            border = f"2px solid {border_selected}" if is_sel else f"1px solid {border_unselected}"
            btn.setStyleSheet(
                f"QToolButton {{ background-color: {hex_code}; border: {border}; border-radius: 4px; }}"
                f"QToolButton:hover {{ border: 2px solid {border_selected}; }}"
            )


class _ClickableHeader(QWidget):
    """Başlığa tıklandığında akordeonu açıp kapatan satır kapsayıcısı."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AccordionHeader")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class AccordionListCard(QFrame):
    """Kara/Beyaz liste yönetimi için animasyonlu genişletilebilir akordeon kartı."""

    item_added = Signal(str)
    item_removed = Signal(str)
    toggled_enabled = Signal(bool)

    def __init__(
        self,
        icon_name: str,
        title: str,
        description: str,
        placeholder: str = "",
        with_enable_toggle: bool = False,
        expanded: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsCard")
        self._icon_name = icon_name
        self._expanded = expanded
        self._animations_enabled = True
        self._tokens: ThemeTokens = DARK_TOKENS
        self._items: list[str] = []

        self._add_text = ""
        self._remove_text = ""
        self._empty_text = ""
        self._count_template = "({count} öğe)"

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.header = _ClickableHeader(self)
        self.header.clicked.connect(self.toggle_expanded)
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(16, 14, 16, 14)
        header_layout.setSpacing(14)

        self.icon_label = QLabel()
        self.icon_label.setFixedSize(18, 18)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        header_layout.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignVCenter)

        text_box = QVBoxLayout()
        text_box.setContentsMargins(0, 0, 0, 0)
        text_box.setSpacing(2)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("CardTitle")
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        text_box.addWidget(self.title_label)

        self.description_label = QLabel(description)
        self.description_label.setObjectName("CardDescription")
        self.description_label.setWordWrap(True)
        self.description_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        text_box.addWidget(self.description_label)

        header_layout.addLayout(text_box, 1)

        self.count_label = QLabel(self._count_template.format(count=0))
        self.count_label.setObjectName("AccordionCountLabel")
        self.count_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        header_layout.addWidget(self.count_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.enable_toggle: ToggleSwitch | None = None
        if with_enable_toggle:
            self.enable_toggle = ToggleSwitch(checked=True, parent=self.header)
            self.enable_toggle.toggled.connect(self.toggled_enabled.emit)
            header_layout.addWidget(self.enable_toggle, 0, Qt.AlignmentFlag.AlignVCenter)

        self.chevron_btn = QToolButton(self.header)
        self.chevron_btn.setFixedSize(24, 24)
        self.chevron_btn.setStyleSheet("QToolButton { background: transparent; border: none; }")
        self.chevron_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chevron_btn.clicked.connect(self.toggle_expanded)
        header_layout.addWidget(self.chevron_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        root.addWidget(self.header)

        self.body = QWidget(self)
        self.body.setVisible(self._expanded)
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(16, 0, 16, 12)
        body_layout.setSpacing(0)

        top_divider = QFrame()
        top_divider.setObjectName("CardDivider")
        body_layout.addWidget(top_divider)

        add_row = QHBoxLayout()
        add_row.setContentsMargins(0, 12, 0, 10)
        add_row.setSpacing(8)

        self.add_input = QLineEdit()
        self.add_input.setObjectName("SettingsInput")
        self.add_input.setPlaceholderText(placeholder)
        self.add_input.returnPressed.connect(self._on_add_clicked)
        add_row.addWidget(self.add_input, 1)

        self.add_btn = QPushButton(self._add_text)
        self.add_btn.setObjectName("SecondaryButton")
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.clicked.connect(self._on_add_clicked)
        add_row.addWidget(self.add_btn)
        body_layout.addLayout(add_row)

        self.list_container = QWidget(self.body)
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(0)
        body_layout.addWidget(self.list_container)

        root.addWidget(self.body)

        self._height_anim = QPropertyAnimation(self.body, b"maximumHeight", self)
        self._height_anim.setDuration(200)
        self._height_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._height_anim.finished.connect(self._on_anim_finished)

        self.set_items([])
        self.apply_theme(DARK_TOKENS)

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        if self.enable_toggle is not None:
            self.enable_toggle.set_animations_enabled(self._animations_enabled)
        if not self._animations_enabled and self._height_anim.state() == QPropertyAnimation.State.Running:
            self._height_anim.stop()
            self.body.setMaximumHeight(_QWIDGETSIZE_MAX)
            self.body.setVisible(self._expanded)

    def set_texts(
        self,
        *,
        title: str,
        description: str,
        placeholder: str,
        add_text: str,
        remove_text: str,
        empty_text: str,
        count_template: str,
    ) -> None:
        self.title_label.setText(title)
        self.description_label.setText(description)
        self.add_input.setPlaceholderText(placeholder)
        self._add_text = add_text
        self._remove_text = remove_text
        self._empty_text = empty_text
        self._count_template = count_template
        self.add_btn.setText(add_text)
        self.set_items(self._items, force=True)

    def is_expanded(self) -> bool:
        return self._expanded

    def toggle_expanded(self) -> None:
        self.set_expanded(not self._expanded, animate=True)

    def set_expanded(self, expanded: bool, animate: bool = False) -> None:
        if self._expanded == expanded and self._height_anim.state() != QPropertyAnimation.State.Running:
            return
        self._expanded = expanded
        self._update_chevron()
        self._height_anim.stop()

        if not animate or not self._animations_enabled or not self.isVisible():
            self.body.setMaximumHeight(_QWIDGETSIZE_MAX)
            self.body.setVisible(expanded)
            return

        if expanded:
            self.body.setMaximumHeight(_QWIDGETSIZE_MAX)
            self.body.setVisible(True)
            self.body.layout().activate()
            target_h = max(self.body.sizeHint().height(), 60)
            self.body.setMaximumHeight(0)
            self._height_anim.setStartValue(0)
            self._height_anim.setEndValue(target_h)
            self._height_anim.start()
        else:
            start_h = self.body.height() if self.body.height() > 0 else self.body.sizeHint().height()
            self._height_anim.setStartValue(start_h)
            self._height_anim.setEndValue(0)
            self._height_anim.start()

    def _on_anim_finished(self) -> None:
        if not self._expanded:
            self.body.setVisible(False)
        self.body.setMaximumHeight(_QWIDGETSIZE_MAX)

    def set_toggle_checked(self, checked: bool) -> None:
        if self.enable_toggle is not None:
            self.enable_toggle.blockSignals(True)
            self.enable_toggle.setChecked(checked)
            self.enable_toggle.blockSignals(False)

    def set_items(self, items: list[str], *, force: bool = False) -> None:
        new_items = list(items)
        if not force and new_items == self._items and self.list_layout.count() > 0:
            return
        self._items = new_items
        self.count_label.setText(self._count_template.format(count=len(self._items)))

        while self.list_layout.count():
            child = self.list_layout.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

        if not self._items:
            empty_label = QLabel(self._empty_text)
            empty_label.setObjectName("CardDescription")
            empty_label.setContentsMargins(0, 8, 0, 4)
            self.list_layout.addWidget(empty_label)
            return

        for idx, name in enumerate(self._items):
            if idx > 0:
                divider = QFrame()
                divider.setObjectName("CardDivider")
                self.list_layout.addWidget(divider)
            row = QWidget()
            row.setObjectName("AccordionListRow")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 8, 0, 8)
            row_layout.setSpacing(8)

            label = QLabel(name)
            label.setObjectName("AccordionItemText")
            row_layout.addWidget(label, 1)

            remove_btn = QPushButton(self._remove_text)
            remove_btn.setObjectName("RowRemoveButton")
            remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            remove_btn.clicked.connect(lambda _checked=False, app=name: self.item_removed.emit(app))
            row_layout.addWidget(remove_btn)

            self.list_layout.addWidget(row)

    def _on_add_clicked(self) -> None:
        text = self.add_input.text().strip()
        if not text:
            return
        self.add_input.clear()
        self.item_added.emit(text)

    def _update_chevron(self) -> None:
        icon_name = "chevron_up" if self._expanded else "chevron_down"
        self.chevron_btn.setIcon(make_icon(icon_name, color=self._tokens.text_secondary, size=14))

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.icon_label.setPixmap(render_icon_pixmap(self._icon_name, color=tokens.text_secondary, size=16))
        if self.enable_toggle is not None:
            self.enable_toggle.apply_theme(tokens)
        self._update_chevron()
