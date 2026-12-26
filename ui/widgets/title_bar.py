"""`task-manager-design-skill` uyumlu özel başlık çubuğu (`44px`).

Arama kutusu yalnızca Kalıp A (tablo/liste) görünümlerinde gösterilir;
Kalıp B (grafik/telemetri) ve Kalıp C (Ayarlar) görünümlerinde gizlenir.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QToolButton,
    QWidget,
)

from ui.theme.icons import load_app_logo_pixmap, make_icon, render_icon_pixmap
from ui.theme.tokens import DARK_TOKENS, ThemeTokens


class SearchBox(QFrame):
    """Başlık çubuğu içi `380×32px` canlı arama kutusu."""

    text_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SearchContainer")
        self.setFixedSize(380, 32)
        self.setProperty("focused", "false")
        self._tokens: ThemeTokens = DARK_TOKENS

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 6, 0)
        layout.setSpacing(6)

        self.icon_label = QLabel()
        self.icon_label.setFixedSize(16, 16)
        layout.addWidget(self.icon_label)

        self.line_edit = QLineEdit()
        self.line_edit.setObjectName("SearchLineEdit")
        self.line_edit.setPlaceholderText("Ad, yayımcı veya PID yazarak arayın")
        self.line_edit.setToolTip("Listeyi ada, yayımcıya veya PID numarasına göre filtreler")
        self.line_edit.installEventFilter(self)
        self.line_edit.textChanged.connect(self._on_text_changed)
        layout.addWidget(self.line_edit, 1)

        self.clear_btn = QToolButton()
        self.clear_btn.setObjectName("SearchClearBtn")
        self.clear_btn.setFixedSize(22, 22)
        self.clear_btn.setIconSize(QSize(12, 12))
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.setToolTip("")
        self.clear_btn.setVisible(False)
        self.clear_btn.clicked.connect(self.clear)
        layout.addWidget(self.clear_btn)

        self.apply_theme(DARK_TOKENS)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.line_edit:
            if event.type() == QEvent.Type.FocusIn:
                self._set_focused(True)
            elif event.type() == QEvent.Type.FocusOut:
                self._set_focused(False)
        return super().eventFilter(obj, event)

    def _set_focused(self, focused: bool) -> None:
        self.setProperty("focused", "true" if focused else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def _on_text_changed(self, text: str) -> None:
        self.clear_btn.setVisible(bool(text))
        self.text_changed.emit(text)

    def clear(self) -> None:
        self.line_edit.clear()
        self.line_edit.clearFocus()
        self.text_changed.emit("")

    def text(self) -> str:
        return self.line_edit.text()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.icon_label.setPixmap(render_icon_pixmap("search", color=tokens.text_secondary, size=16))
        self.clear_btn.setIcon(make_icon("close_small", color=tokens.text_secondary, size=12))

    def retranslate_ui(self, loc) -> None:
        self.line_edit.setPlaceholderText(loc.t("titlebar.search_placeholder"))
        self.line_edit.setToolTip(loc.t("titlebar.search_tooltip"))
        self.clear_btn.setToolTip(loc.t("titlebar.search_clear"))


class CustomTitleBar(QFrame):
    """Pencere simgesi, adı, bağlamsal arama kutusu ve pencere düğmeleri."""

    search_text_changed = Signal(str)
    control_hover_changed = Signal(str)  # "close" | "window_action" | ""

    def __init__(self, app_name: str = "AI Smart RAM Manager", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TitleBar")
        self.setFixedHeight(44)
        self.setProperty("is_max", "false")

        self._tokens: ThemeTokens = DARK_TOKENS
        self._drag_pos: QPoint | None = None
        self._press_global_pos: QPoint | None = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 0, 0, 0)
        layout.setSpacing(0)

        # Sol: Uygulama ikonu + adı
        left_box = QWidget()
        left_layout = QHBoxLayout(left_box)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)

        self.logo_label = QLabel()
        self.logo_label.setFixedSize(22, 22)
        self.logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left_layout.addWidget(self.logo_label)

        self.app_name_label = QLabel(app_name)
        self.app_name_label.setObjectName("TitleBarAppName")
        left_layout.addWidget(self.app_name_label)
        layout.addWidget(left_box, 0, Qt.AlignmentFlag.AlignVCenter)

        layout.addStretch(1)

        # Orta: Bağlamsal arama kutusu
        self.search_box = SearchBox(self)
        self.search_box.text_changed.connect(self.search_text_changed.emit)
        layout.addWidget(self.search_box, 0, Qt.AlignmentFlag.AlignCenter)

        layout.addStretch(1)

        # Sağ: Standart pencere kontrol düğmeleri (46×32px)
        controls = QWidget()
        controls_layout = QHBoxLayout(controls)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.setSpacing(0)

        self.min_btn = QToolButton()
        self.min_btn.setObjectName("WindowControlBtn")
        self.min_btn.setFixedSize(46, 32)
        self.min_btn.setIconSize(QSize(14, 14))
        self.min_btn.setToolTip("Simge durumuna küçült")
        self.min_btn.clicked.connect(self._on_minimize)
        controls_layout.addWidget(self.min_btn)

        self.max_btn = QToolButton()
        self.max_btn.setObjectName("WindowControlBtn")
        self.max_btn.setFixedSize(46, 32)
        self.max_btn.setIconSize(QSize(14, 14))
        self.max_btn.setToolTip("Ekranı kapla / Geri yükle")
        self.max_btn.clicked.connect(self._on_maximize_restore)
        controls_layout.addWidget(self.max_btn)

        self.close_btn = QToolButton()
        self.close_btn.setObjectName("WindowCloseBtn")
        self.close_btn.setProperty("is_max", "false")
        self.close_btn.setFixedSize(46, 32)
        self.close_btn.setIconSize(QSize(14, 14))
        self.close_btn.setToolTip("Kapat")
        self.close_btn.clicked.connect(self._on_close)
        controls_layout.addWidget(self.close_btn)

        for btn in (self.min_btn, self.max_btn, self.close_btn):
            btn.installEventFilter(self)

        layout.addWidget(controls, 0, Qt.AlignmentFlag.AlignTop)

        self.apply_theme(DARK_TOKENS)

    def set_search_visible(self, visible: bool) -> None:
        self.search_box.setVisible(visible)

    def is_search_visible(self) -> bool:
        return self.search_box.isVisible()

    def clear_search(self) -> None:
        self.search_box.clear()

    def update_maximize_icon(self) -> None:
        window = self.window()
        icon_name = "restore" if window is not None and window.isMaximized() else "maximize"
        self.max_btn.setIcon(make_icon(icon_name, color=self._tokens.text_primary, size=14))

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.logo_label.setPixmap(load_app_logo_pixmap(size=22, tint_color=tokens.text_primary))
        self.min_btn.setIcon(make_icon("minimize", color=tokens.text_primary, size=14))
        self.update_maximize_icon()
        self.close_btn.setIcon(make_icon("close", color=tokens.text_primary, size=14))
        self.search_box.apply_theme(tokens)

    def retranslate_ui(self, loc) -> None:
        self.app_name_label.setText(loc.t("app.title"))
        self.min_btn.setToolTip(loc.t("titlebar.minimize"))
        self.max_btn.setToolTip(loc.t("titlebar.maximize"))
        self.close_btn.setToolTip(loc.t("titlebar.close"))
        self.search_box.retranslate_ui(loc)

    def eventFilter(self, obj, event) -> bool:
        if obj in (self.min_btn, self.max_btn, self.close_btn):
            if event.type() == QEvent.Type.Enter:
                self.control_hover_changed.emit(
                    "close" if obj is self.close_btn else "window_action"
                )
            elif event.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
                self.control_hover_changed.emit("")
        return super().eventFilter(obj, event)

    def set_maximized_corners(self, maximized: bool) -> None:
        val = "true" if maximized else "false"
        for widget in (self, self.close_btn):
            widget.setProperty("is_max", val)
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    def _on_minimize(self) -> None:
        self.control_hover_changed.emit("")
        window = self.window()
        if window is None:
            return
        if hasattr(window, "animated_minimize"):
            window.animated_minimize()
        else:
            window.showMinimized()

    def _on_maximize_restore(self) -> None:
        self.control_hover_changed.emit("")
        window = self.window()
        if window is None:
            return
        if hasattr(window, "toggle_maximize"):
            window.toggle_maximize()
        elif window.isMaximized():
            window.showNormal()
        else:
            window.showMaximized()
        self.update_maximize_icon()

    def _on_close(self) -> None:
        self.control_hover_changed.emit("")
        if self.window() is not None:
            self.window().close()

    def _is_interactive_child(self, pos: QPoint) -> bool:
        child = self.childAt(pos)
        return child is not None and (
            child in (self.min_btn, self.max_btn, self.close_btn)
            or child is self.search_box
            or self.search_box.isAncestorOf(child)
        )

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._is_interactive_child(event.position().toPoint()):
                super().mouseDoubleClickEvent(event)
                return
            self._press_global_pos = None
            self._drag_pos = None
            self._on_maximize_restore()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._is_interactive_child(event.position().toPoint()):
                super().mousePressEvent(event)
                return
            window = self.window()
            if window is not None:
                # Windows'ta startSystemMove() burada çağrılırsa ilk tıklama modal SC_MOVE
                # döngüsüne girer ve çift tıklayarak ekranı kaplama olayını yutar.
                self._press_global_pos = event.globalPosition().toPoint()
                self._drag_pos = self._press_global_pos - window.frameGeometry().topLeft()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            window = self.window()
            if window is not None:
                global_pos = event.globalPosition().toPoint()
                if self._press_global_pos is not None:
                    threshold = max(4, QApplication.startDragDistance())
                    if (global_pos - self._press_global_pos).manhattanLength() < threshold:
                        event.accept()
                        return
                    self._press_global_pos = None
                    if window.isMaximized() and hasattr(window, "animated_restore"):
                        ratio = event.position().x() / max(1, self.width())
                        window.animated_restore()
                        if hasattr(window, "_stop_window_anim"):
                            window._stop_window_anim(snap_to_target=True)
                        self._drag_pos = QPoint(
                            int(window.width() * ratio),
                            int(event.position().y()),
                        )
                    elif window.windowHandle() is not None and window.windowHandle().startSystemMove():
                        self._drag_pos = None
                        event.accept()
                        return
                window.move(global_pos - self._drag_pos)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._press_global_pos = None
        self._drag_pos = None
        super().mouseReleaseEvent(event)
