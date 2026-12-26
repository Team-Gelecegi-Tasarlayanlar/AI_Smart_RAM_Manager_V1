"""`task-manager-design-skill` uyumlu sol dikey gezinme çubuğu (`224px`).

Özellikler:
- Sekmeler arası geçişte sol kenardaki `3×16px` dikey vurgu çubuğu
  (`_ActiveIndicatorPill`) eski sekmeden yeni sekmeye akıcı biçimde kayar.
- `NavItem` arka plan tonu `bg_alpha` özelliğiyle yumuşak geçiş yapar.
- `animations_enabled` kapatıldığında tüm geçişler anında (0 ms) gerçekleşir.
- `Ayarlar` öğesi esnek dikey boşlukla her zaman en alta sabitlenir.
"""

from __future__ import annotations

from PySide6.QtCore import Property, QEasingCurve, QPoint, QPropertyAnimation, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from ui.theme.icons import make_icon, render_icon_pixmap
from ui.theme.tokens import DARK_TOKENS, ThemeTokens


class _ActiveIndicatorPill(QWidget):
    """Sol kenar boyunca aktif sekmeden yeni sekmeye kayan `3×16px` vurgu çubuğu."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(3, 16)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._color: str = DARK_TOKENS.accent_primary

    def set_color(self, hex_color: str) -> None:
        self._color = hex_color
        self.update()

    def color(self) -> str:
        return self._color

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(QColor(self._color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(0.0, 0.0, float(self.width()), float(self.height())), 1.5, 1.5)
        painter.end()


class NavItem(QWidget):
    """Tek bir sol menü sekme satırı (`38px` yükseklik, `4px` köşe)."""

    clicked = Signal(str)

    def __init__(
        self,
        key: str,
        label: str,
        icon_name: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.key = key
        self.label_text = label
        self.icon_name = icon_name
        self._active = False
        self._hovered = False
        self._collapsed = False
        self._animations_enabled = True
        self._tokens: ThemeTokens = DARK_TOKENS
        self._bg_alpha: float = 0.0

        self.setObjectName("NavItem")
        self.setFixedHeight(38)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(label)
        self.setProperty("active", "false")
        self.setProperty("hovered", "false")

        self._bg_anim = QPropertyAnimation(self, b"bg_alpha", self)
        self._bg_anim.setDuration(160)
        self._bg_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(12)

        self.icon_label = QLabel()
        self.icon_label.setFixedSize(16, 16)
        self.icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.text_label = QLabel(label)
        self.text_label.setObjectName("NavItemLabel")
        self.text_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.text_label, 1, Qt.AlignmentFlag.AlignVCenter)

        self._refresh_visuals()

    def _get_bg_alpha(self) -> float:
        return self._bg_alpha

    def _set_bg_alpha(self, val: float) -> None:
        self._bg_alpha = max(0.0, min(1.0, float(val)))
        self.update()

    bg_alpha = Property(float, _get_bg_alpha, _set_bg_alpha)

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        if not self._animations_enabled and self._bg_anim.state() == QPropertyAnimation.State.Running:
            self._bg_anim.stop()
            self._bg_alpha = self._target_bg_alpha()
            self.update()

    def _target_bg_alpha(self) -> float:
        if self._active:
            return 1.0
        if self._hovered:
            return 0.8
        return 0.0

    def _animate_bg(self) -> None:
        target = self._target_bg_alpha()
        self._bg_anim.stop()
        if not self._animations_enabled or not self.isVisible():
            self._bg_alpha = target
            self.update()
            return
        self._bg_anim.setStartValue(self._bg_alpha)
        self._bg_anim.setEndValue(target)
        self._bg_anim.start()

    def is_active(self) -> bool:
        return self._active

    def set_active(self, active: bool) -> None:
        self._active = active
        self.setProperty("active", "true" if active else "false")
        self._refresh_visuals()
        self._animate_bg()

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = collapsed
        self.text_label.setVisible(not collapsed)
        if collapsed:
            self.layout().setContentsMargins(0, 0, 0, 0)
            self.layout().setAlignment(self.icon_label, Qt.AlignmentFlag.AlignCenter)
        else:
            self.layout().setContentsMargins(12, 0, 12, 0)
            self.layout().setAlignment(self.icon_label, Qt.AlignmentFlag.AlignVCenter)
        self.update()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self._refresh_visuals()
        self.update()

    def _refresh_visuals(self) -> None:
        icon_color = self._tokens.accent_primary if self._active else self._tokens.text_primary
        self.icon_label.setPixmap(render_icon_pixmap(self.icon_name, color=icon_color, size=16))
        self.text_label.setStyleSheet(f"color: {self._tokens.text_primary}; background: transparent;")

    def indicator_color(self) -> str | None:
        return self._tokens.accent_primary if self._active else None

    def paintEvent(self, _event) -> None:
        if self._bg_alpha > 0.005:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            bg = QColor(self._tokens.hover_sidebar)
            bg.setAlphaF(min(1.0, self._bg_alpha))
            painter.setBrush(bg)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(QRectF(0.0, 0.0, float(self.width()), float(self.height())), 4.0, 4.0)
            painter.end()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.setProperty("hovered", "true")
        self._animate_bg()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.setProperty("hovered", "false")
        self._animate_bg()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.key)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class NavigationSidebar(QFrame):
    """Sol dikey gezinme çubuğu; üstte `☰`, altta sabitlenmiş `Ayarlar`."""

    tab_selected = Signal(str)

    EXPANDED_WIDTH = 224
    # NOT: Daraltılmış genişlik skill'de gözlemlenmediği için proje kararı olarak 56px seçildi.
    COLLAPSED_WIDTH = 56

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setMinimumWidth(self.EXPANDED_WIDTH)
        self.setMaximumWidth(self.EXPANDED_WIDTH)
        self._collapsed = False
        self._animations_enabled = True
        self._tokens: ThemeTokens = DARK_TOKENS
        self._items: dict[str, NavItem] = {}
        self._active_key: str | None = None

        self._width_anim_min = QPropertyAnimation(self, b"minimumWidth", self)
        self._width_anim_min.setDuration(180)
        self._width_anim_min.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._width_anim_max = QPropertyAnimation(self, b"maximumWidth", self)
        self._width_anim_max.setDuration(180)
        self._width_anim_max.setEasingCurve(QEasingCurve.Type.OutCubic)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 8, 6, 8)
        layout.setSpacing(4)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(6, 0, 0, 4)
        self.toggle_btn = QToolButton()
        self.toggle_btn.setObjectName("SidebarToggleBtn")
        self.toggle_btn.setFixedSize(32, 32)
        self.toggle_btn.setIconSize(QSize(16, 16))
        self.toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_btn.setToolTip("Menüyü daralt / genişlet")
        self.toggle_btn.clicked.connect(self.toggle_collapsed)
        top_row.addWidget(self.toggle_btn)
        top_row.addStretch(1)
        layout.addLayout(top_row)

        for key, label, icon_name in (
            ("processes", "İşlemler", "processes"),
            ("performance", "Performans", "performance"),
            ("ai", "AI", "ai"),
            ("startup", "Başlangıç Uygulamaları", "startup"),
        ):
            item = NavItem(key, label, icon_name, self)
            item.clicked.connect(self.tab_selected.emit)
            self._items[key] = item
            layout.addWidget(item)

        layout.addStretch(1)

        self.settings_item = NavItem("settings", "Ayarlar", "settings", self)
        self.settings_item.clicked.connect(self.tab_selected.emit)
        self._items["settings"] = self.settings_item
        layout.addWidget(self.settings_item)

        # Kayan 3×16px dikey vurgu çubuğu (tüm NavItem'ların üstünde yüzer)
        self.indicator_pill = _ActiveIndicatorPill(self)
        self._indicator_anim = QPropertyAnimation(self.indicator_pill, b"pos", self)
        self._indicator_anim.setDuration(220)
        self._indicator_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.indicator_pill.raise_()

        self.apply_theme(DARK_TOKENS)

    def items(self) -> dict[str, NavItem]:
        return self._items

    def is_collapsed(self) -> bool:
        return self._collapsed

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = bool(enabled)
        for item in self._items.values():
            item.set_animations_enabled(self._animations_enabled)
        if not self._animations_enabled:
            self._width_anim_min.stop()
            self._width_anim_max.stop()
            self._indicator_anim.stop()
            target = self.COLLAPSED_WIDTH if self._collapsed else self.EXPANDED_WIDTH
            self.setFixedWidth(target)
            self._sync_indicator(animate=False)

    def retranslate_ui(self, loc) -> None:
        self.toggle_btn.setToolTip(loc.t("sidebar.toggle_tooltip"))
        label_keys = {
            "processes": "nav.processes",
            "performance": "nav.performance",
            "ai": "nav.ai",
            "startup": "nav.startup",
            "settings": "nav.settings",
        }
        for key, item in self._items.items():
            text = loc.t(label_keys[key])
            item.label_text = text
            item.text_label.setText(text)
            item.setToolTip(text)

    def toggle_collapsed(self) -> None:
        self._collapsed = not self._collapsed
        target = self.COLLAPSED_WIDTH if self._collapsed else self.EXPANDED_WIDTH
        for item in self._items.values():
            item.set_collapsed(self._collapsed)

        self._width_anim_min.stop()
        self._width_anim_max.stop()
        if not self._animations_enabled or not self.isVisible():
            self.setFixedWidth(target)
            self._sync_indicator(animate=False)
            return

        current = self.width()
        self._width_anim_min.setStartValue(current)
        self._width_anim_min.setEndValue(target)
        self._width_anim_max.setStartValue(current)
        self._width_anim_max.setEndValue(target)
        self._width_anim_min.start()
        self._width_anim_max.start()

    def _indicator_target_pos(self, tab_key: str) -> QPoint | None:
        item = self._items.get(tab_key)
        if item is None:
            return None
        top_left = item.mapTo(self, QPoint(0, 0))
        y = top_left.y() + (item.height() - self.indicator_pill.height()) // 2
        return QPoint(top_left.x(), y)

    def _sync_indicator(self, *, animate: bool = False) -> None:
        if self._active_key is None:
            self.indicator_pill.hide()
            return
        target = self._indicator_target_pos(self._active_key)
        if target is None:
            return
        self.indicator_pill.show()
        self.indicator_pill.raise_()

        self._indicator_anim.stop()
        if not animate or not self._animations_enabled or not self.isVisible():
            self.indicator_pill.move(target)
            return

        self._indicator_anim.setStartValue(self.indicator_pill.pos())
        self._indicator_anim.setEndValue(target)
        self._indicator_anim.start()

    def set_active_tab(self, tab_key: str, *, animate: bool = True) -> None:
        prev_key = self._active_key
        self._active_key = tab_key
        for key, item in self._items.items():
            item.set_active(key == tab_key)
        self._sync_indicator(animate=animate and prev_key is not None and prev_key != tab_key)

    def active_tab(self) -> str | None:
        return self._active_key

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_indicator(animate=False)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_indicator(animate=False)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.toggle_btn.setIcon(make_icon("menu", color=tokens.text_primary, size=16))
        self.indicator_pill.set_color(tokens.accent_primary)
        for item in self._items.values():
            item.apply_theme(tokens)
