"""AI Smart RAM Manager PySide6 ana pencere iskeleti (`MainWindow`).

Özellikler:
- `Qt.FramelessWindowHint` + `Qt.WA_TranslucentBackground` ile `14px` yuvarlak
  köşeli modern pencere (tam ekranda otomatik `0px`).
- Sağ üst pencere kontrol butonları üzerinde isteğe bağlı kırmızı (`#E81123`)
  ve mavi (`#3B82F6`) `2px` dış çerçeve vurgusu (`_WindowBorderOverlay`).
- `LocalizationManager` ile XML tabanlı anlık çoklu dil güncellemesi.
- `QPropertyAnimation` tabanlı akıcı sekme geçişi (`animations_enabled` ile
  tamamen kapatılabilir).
- Çerçevesiz pencerede özel başlık çubuğu sürükleme ve kenar/köşe boyutlandırma.
"""

from __future__ import annotations

import sys

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
)
from PySide6.QtGui import QAction, QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from core.ai_ram_engine import AiEngineDecision, AiRamEngine, AiRamEngineRunner
from core.app_database import AppDatabase
from core.db_updater import DatabaseUpdater
from core.performance_monitor import PerformanceMonitor
from core.process_manager import ProcessManager
from core.startup_manager import StartupManager
from core.system_monitor import SystemMonitor
from services.localization_service import LocalizationManager
from services.settings_service import SettingsManager
from services.system_integration import (
    AutostartManager,
    NotificationDispatcher,
    TelemetryLogger,
)
from ui.theme.icons import (
    apply_win32_window_icon,
    destroy_win32_icons,
    get_win32_window_icons,
    load_app_icon,
)
from ui.theme.stylesheet import build_stylesheet
from ui.theme.tokens import ThemeTokens, resolve_tokens
from ui.views.ai_view import AiView
from ui.views.performance_view import PerformanceView
from ui.views.processes_view import ProcessesView
from ui.views.settings_view import SettingsView
from ui.views.startup_view import StartupAppsView
from ui.widgets.ai_approval_dialog import AiApprovalDialog
from ui.widgets.sidebar import NavigationSidebar
from ui.widgets.title_bar import CustomTitleBar

SEARCH_ENABLED_TABS = frozenset({"processes", "ai", "startup"})


class _WindowBorderOverlay(QWidget):
    """Tüm alt bileşenlerin üzerinde çizilen, fareye geçirgen yuvarlak pencere çerçevesi."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self._color: str = "#2A2A2A"
        self._width: float = 1.0
        self._radius: float = 14.0

    def border_color(self) -> str:
        return self._color

    def border_width(self) -> float:
        return self._width

    def corner_radius(self) -> float:
        return self._radius

    def set_border_style(self, color: str, width: float) -> None:
        self._color = color
        self._width = float(width)
        self.update()

    def set_corner_radius(self, radius: float) -> None:
        self._radius = max(0.0, float(radius))
        self.update()

    def paintEvent(self, _event) -> None:
        if self._width <= 0.0 or self.width() <= 0 or self.height() <= 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(QColor(self._color), self._width)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        inset = self._width / 2.0
        rect = QRectF(
            inset,
            inset,
            float(self.width()) - self._width,
            float(self.height()) - self._width,
        )
        if self._radius > 0.0:
            painter.drawRoundedRect(rect, self._radius, self._radius)
        else:
            painter.drawRect(rect)
        painter.end()


class MainWindow(QMainWindow):
    """Yuvarlak köşeli, koyu/açık temalı görev yöneticisi tarzında ana pencere."""

    RESIZE_MARGIN = 7
    NORMAL_CORNER_RADIUS = 14.0
    HOVER_BORDER_CLOSE_COLOR = "#E81123"
    HOVER_BORDER_ACTION_COLOR = "#3B82F6"

    def __init__(
        self,
        settings_manager: SettingsManager | None = None,
        localization: LocalizationManager | None = None,
        initial_tab: str | None = None,
        startup_manager: StartupManager | None = None,
        system_monitor: SystemMonitor | None = None,
        process_manager: ProcessManager | None = None,
        performance_monitor: PerformanceMonitor | None = None,
        app_database: AppDatabase | None = None,
        db_updater: DatabaseUpdater | None = None,
        autostart_manager: AutostartManager | None = None,
        telemetry_logger: TelemetryLogger | None = None,
        start_background_engine: bool = False,
        tray_available_override: bool | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings = settings_manager if settings_manager is not None else SettingsManager(parent=self)
        self.loc = localization if localization is not None else LocalizationManager(
            initial_language=str(self.settings.get("app.language", "tr")),
            parent=self,
        )

        self._page_anim: QPropertyAnimation | None = None
        self._anim_target: QWidget | None = None
        self._is_maximized_state: bool = False
        self._restore_geometry: QRect = QRect()
        self._pre_minimize_geometry: QRect | None = None
        self._window_anim: QPropertyAnimation | QParallelAnimationGroup | None = None
        self._window_anim_target_geom: QRect | None = None
        self._pending_minimize: bool = False
        self._last_qss: str = ""
        self._theme_update_pending: bool = False
        self._retranslate_pending: bool = False
        self._active_hover_control: str = ""
        self._checking_os_accent: bool = False
        self._force_quit: bool = False
        self._tray_available_override = tray_available_override
        self._pending_approval: AiEngineDecision | None = None
        self._approval_dialog: AiApprovalDialog | None = None
        self._last_start_with_os: bool = bool(self.settings.get("system.start_with_os", False))
        self._last_log_retention: str = str(self.settings.get("data.local_log_retention", "30d"))

        self.autostart_manager = (
            autostart_manager if autostart_manager is not None else AutostartManager()
        )
        self.telemetry_logger = (
            telemetry_logger
            if telemetry_logger is not None
            else TelemetryLogger(settings_manager=self.settings)
        )
        self.telemetry_logger.prune_old_logs()
        self.notifier = NotificationDispatcher(self.settings, parent=self)

        self._app_icon = load_app_icon()
        self._win32_hicons: tuple[int, int] = (0, 0)
        self._win32_icon_hwnd: int = 0

        app_name = self.loc.t("app.title")
        self.setWindowTitle(app_name)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowSystemMenuHint
        )
        self.setWindowIcon(self._app_icon)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(960, 640)
        self.resize(1180, 760)
        self._restore_geometry = QRect(self.geometry())
        self.setMouseTracking(True)
        self.setWindowOpacity(1.0)

        shell = QFrame(self)
        shell.setObjectName("MainShell")
        shell.setProperty("is_max", "false")
        shell.setMouseTracking(True)
        shell.installEventFilter(self)
        self._shell = shell
        self.setCentralWidget(shell)

        root_layout = QVBoxLayout(shell)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.title_bar = CustomTitleBar(app_name=app_name, parent=shell)
        root_layout.addWidget(self.title_bar)

        body_layout = QHBoxLayout()
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        self.sidebar = NavigationSidebar(parent=shell)
        body_layout.addWidget(self.sidebar)

        self.content_stack = QStackedWidget(shell)
        self.content_stack.setObjectName("ContentStack")
        self.content_stack.setProperty("is_max", "false")

        self.processes_view = ProcessesView(
            settings_manager=self.settings,
            localization=self.loc,
            system_monitor=system_monitor,
            process_manager=process_manager,
            parent=self,
        )
        self.performance_view = PerformanceView(
            localization=self.loc,
            settings_manager=self.settings,
            performance_monitor=performance_monitor,
            process_manager=self.processes_view.process_manager,
            parent=self,
        )
        self.ai_view = AiView(
            settings_manager=self.settings,
            localization=self.loc,
            app_database=app_database,
            db_updater=db_updater,
            system_monitor=self.processes_view.monitor,
            process_manager=self.processes_view.process_manager,
            parent=self,
        )
        self.startup_view = StartupAppsView(
            startup_manager=startup_manager,
            localization=self.loc,
            parent=self,
        )
        self.settings_view = SettingsView(self.settings, localization=self.loc, parent=self)

        self._views: dict[str, QWidget] = {
            "processes": self.processes_view,
            "performance": self.performance_view,
            "ai": self.ai_view,
            "startup": self.startup_view,
            "settings": self.settings_view,
        }
        for view in self._views.values():
            self.content_stack.addWidget(view)

        # Sağ ana sütun: isteğe bağlı uygulama içi bildirim/onay bandı + içerik yığını
        right_col = QWidget(shell)
        right_layout = QVBoxLayout(right_col)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        self.in_app_banner = QFrame(right_col)
        self.in_app_banner.setObjectName("InAppBanner")
        self.in_app_banner.setProperty("level", "info")
        self.in_app_banner.setVisible(False)
        banner_lay = QHBoxLayout(self.in_app_banner)
        banner_lay.setContentsMargins(16, 8, 12, 8)
        banner_lay.setSpacing(10)

        banner_text_col = QVBoxLayout()
        banner_text_col.setSpacing(1)
        self.banner_title_label = QLabel("")
        self.banner_title_label.setObjectName("InAppBannerTitle")
        self.banner_body_label = QLabel("")
        self.banner_body_label.setObjectName("InAppBannerBody")
        self.banner_body_label.setWordWrap(True)
        banner_text_col.addWidget(self.banner_title_label)
        banner_text_col.addWidget(self.banner_body_label)
        banner_lay.addLayout(banner_text_col, 1)

        self.banner_details_btn = QPushButton("")
        self.banner_details_btn.setObjectName("SecondaryButton")
        self.banner_details_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.banner_details_btn.setVisible(False)
        self.banner_details_btn.clicked.connect(self._on_banner_details)
        banner_lay.addWidget(self.banner_details_btn)

        self.banner_approve_btn = QPushButton("")
        self.banner_approve_btn.setObjectName("SecondaryButton")
        self.banner_approve_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.banner_approve_btn.setVisible(False)
        self.banner_approve_btn.clicked.connect(self._on_banner_approve)
        banner_lay.addWidget(self.banner_approve_btn)

        self.banner_close_btn = QPushButton("")
        self.banner_close_btn.setObjectName("SecondaryButton")
        self.banner_close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.banner_close_btn.clicked.connect(self.dismiss_banner)
        banner_lay.addWidget(self.banner_close_btn)

        right_layout.addWidget(self.in_app_banner)
        right_layout.addWidget(self.content_stack, 1)

        body_layout.addWidget(right_col, 1)
        root_layout.addLayout(body_layout, 1)

        # AI RAM & OOM Motoru
        self.ai_engine = AiRamEngine(
            settings_manager=self.settings,
            app_database=self.ai_view.db,
            process_manager=self.processes_view.process_manager,
            telemetry_logger=self.telemetry_logger,
        )
        self.ai_engine_runner = AiRamEngineRunner(
            engine=self.ai_engine,
            monitor=self.processes_view.monitor,
            settings_manager=self.settings,
            lang_provider=self.loc.current_language,
            parent=self,
        )
        self.ai_view.bind_engine(self.ai_engine)

        # Sistem Tepsisi (Tray Icon)
        self._setup_system_tray()

        # Üst katman dış çerçeve çizici (tüm köşelerin üzerinde net 1px / 2px çerçeve)
        self.border_overlay = _WindowBorderOverlay(shell)
        self.border_overlay.setGeometry(shell.rect())
        self.border_overlay.raise_()

        # Bağlantılar
        self.sidebar.tab_selected.connect(self.switch_tab)
        self.title_bar.search_text_changed.connect(self._on_search_text_changed)
        self.title_bar.control_hover_changed.connect(self._on_window_control_hover)
        self.settings_view.db_update_requested.connect(self.ai_view.check_for_db_update)
        self.ai_view.db_update_started.connect(
            lambda: self.settings_view.set_db_update_state(
                "downloading" if (self.ai_view.db.is_missing() or self.ai_view.db.is_empty()) else "checking"
            )
        )
        self.ai_view.db_update_finished.connect(
            lambda res: self.settings_view.set_db_update_state(
                res.status, res.record_count, res.error_detail
            )
        )
        self.settings.appearance_changed.connect(self._request_theme_update)
        self.settings.window_hover_border_changed.connect(lambda _enabled: self._update_window_border())
        self.settings.animations_changed.connect(lambda _enabled: self.apply_animations_setting())
        self.settings.language_changed.connect(self.loc.set_language)
        self.loc.language_changed.connect(lambda _lang: self._request_retranslate())
        self.settings.system_integration_changed.connect(self._on_system_integration_changed)
        self.settings.setting_changed.connect(self._on_setting_changed)
        self.settings.telemetry_changed.connect(self._on_telemetry_changed)
        self.settings.ai_data_reset_requested.connect(self._on_ai_data_reset_requested)
        self.notifier.in_app_requested.connect(self.show_in_app_banner)
        self.ai_engine_runner.decision_ready.connect(self._on_ai_decision)
        self.ai_engine_runner.approval_requested.connect(self._on_ai_approval_requested)

        self._current_tokens: ThemeTokens = resolve_tokens()
        self.apply_theme()
        self.apply_animations_setting()
        self.retranslate_ui()
        if initial_tab is not None and initial_tab in self._views:
            resolved_tab = initial_tab
        else:
            candidate_tab = self.settings.resolve_startup_tab()
            resolved_tab = candidate_tab if candidate_tab in self._views else "processes"
        self.switch_tab(resolved_tab, animate=False, persist=False)
        self._sync_window_corner_state()
        self.ai_view.ensure_database_async()
        if start_background_engine:
            self.ai_engine_runner.start()

    def current_tab(self) -> str | None:
        return self.sidebar.active_tab()

    def current_tokens(self) -> ThemeTokens:
        return self._current_tokens

    def _on_window_control_hover(self, control_kind: str) -> None:
        self._active_hover_control = control_kind
        self._update_window_border()

    def _update_window_border(self) -> None:
        if self.isMaximized():
            self.border_overlay.set_border_style(self._current_tokens.window_border, 0.0)
            self.border_overlay.raise_()
            return
        enabled = bool(self.settings.get("appearance.window_hover_border_enabled", True))
        if enabled and self._active_hover_control == "close":
            self.border_overlay.set_border_style(self.HOVER_BORDER_CLOSE_COLOR, 2.0)
        elif enabled and self._active_hover_control == "window_action":
            self.border_overlay.set_border_style(self.HOVER_BORDER_ACTION_COLOR, 2.0)
        else:
            self.border_overlay.set_border_style(self._current_tokens.window_border, 1.0)
        self.border_overlay.raise_()

    def _sync_window_corner_state(self) -> None:
        is_max = self.isMaximized()
        prop_val = "true" if is_max else "false"
        radius = 0.0 if is_max else self.NORMAL_CORNER_RADIUS

        self.border_overlay.set_corner_radius(radius)
        self.title_bar.set_maximized_corners(is_max)
        self.title_bar.update_maximize_icon()

        for widget in (
            self._shell,
            self.sidebar,
            self.content_stack,
            self.processes_view,
            self.performance_view,
            self.ai_view,
            self.startup_view,
            self.settings_view.scroll_area,
            self.settings_view.scroll_content,
        ):
            widget.setProperty("is_max", prop_val)
            widget.style().unpolish(widget)
            widget.style().polish(widget)

        self.border_overlay.setGeometry(self._shell.rect())
        self._update_window_border()
        if self.isVisible():
            self.ensure_taskbar_icon(force=False)

    def ensure_taskbar_icon(self, *, force: bool = False) -> None:
        """Görev çubuğu ve pencere ikonunu Qt + Win32 (`WM_SETICON`) düzeyinde korur."""
        if force or self.windowIcon().isNull():
            self.setWindowIcon(self._app_icon)
        if sys.platform != "win32" or not self.isVisible():
            return
        try:
            hwnd = int(self.winId())
        except Exception:
            return
        if hwnd <= 0:
            return
        cur_sm, cur_bg = get_win32_window_icons(hwnd)
        if force or hwnd != self._win32_icon_hwnd or not cur_sm or not cur_bg:
            old_handles = self._win32_hicons
            new_handles = apply_win32_window_icon(hwnd)
            if new_handles != (0, 0):
                self._win32_hicons = new_handles
                self._win32_icon_hwnd = hwnd
                if old_handles != (0, 0):
                    destroy_win32_icons(old_handles)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.ensure_taskbar_icon(force=True)

    def _clear_page_animation(self) -> None:
        if self._page_anim is not None:
            self._page_anim.stop()
            self._page_anim.deleteLater()
            self._page_anim = None
        if self._anim_target is not None:
            self._anim_target.setGraphicsEffect(None)
            self._anim_target = None

    def isMaximized(self) -> bool:
        return bool(self._is_maximized_state or super().isMaximized())

    def _available_screen_geometry(self) -> QRect:
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            return QRect(screen.availableGeometry())
        return QRect(0, 0, 1280, 720)

    def _stop_window_anim(self, *, snap_to_target: bool = False) -> None:
        if self._window_anim is not None:
            self._window_anim.stop()
            self._window_anim.deleteLater()
            self._window_anim = None
        if snap_to_target and self._window_anim_target_geom is not None and self._window_anim_target_geom.isValid():
            self.setGeometry(self._window_anim_target_geom)
        self._window_anim_target_geom = None
        self._pending_minimize = False
        self.setWindowOpacity(1.0)

    def _on_maximize_restore_finished(self, target: QRect) -> None:
        self._window_anim = None
        self._window_anim_target_geom = None
        self.setGeometry(target)
        self.setWindowOpacity(1.0)
        self._sync_window_corner_state()

    def _finish_minimize(self, start_rect: QRect) -> None:
        self._window_anim = None
        self._window_anim_target_geom = None
        self._pending_minimize = False
        self.setGeometry(start_rect)
        self.setWindowOpacity(1.0)
        super().showMinimized()

    def animated_maximize(self) -> None:
        """Pencereyi `OutCubic` geometri animasyonuyla ekran kullanılabilir alanına büyütür."""
        if self.isMaximized():
            return
        self._stop_window_anim(snap_to_target=False)
        self._restore_geometry = QRect(self.geometry())
        target = self._available_screen_geometry()

        self._is_maximized_state = True
        self._sync_window_corner_state()

        animations_on = bool(self.settings.get("appearance.animations_enabled", True))
        if animations_on and self.isVisible():
            anim = QPropertyAnimation(self, b"geometry", self)
            anim.setDuration(190)
            anim.setStartValue(QRect(self.geometry()))
            anim.setEndValue(target)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._window_anim = anim
            self._window_anim_target_geom = QRect(target)
            anim.finished.connect(lambda t=QRect(target): self._on_maximize_restore_finished(t))
            anim.start()
        else:
            self.setGeometry(target)
            self._sync_window_corner_state()

    def animated_restore(self) -> None:
        """Pencereyi `OutCubic` geometri animasyonuyla önceki normal boyutuna döndürür."""
        if not self.isMaximized():
            return
        self._stop_window_anim(snap_to_target=False)
        start_geom = QRect(self.geometry())
        if super().isMaximized():
            super().showNormal()
            self.setGeometry(start_geom)

        avail = self._available_screen_geometry()
        if (
            self._restore_geometry.isValid()
            and self._restore_geometry.width() >= self.minimumWidth()
            and self._restore_geometry.height() >= self.minimumHeight()
            and self._restore_geometry != avail
        ):
            target = QRect(self._restore_geometry)
        else:
            w = min(1180, avail.width() - 40)
            h = min(760, avail.height() - 40)
            x = avail.x() + (avail.width() - w) // 2
            y = avail.y() + (avail.height() - h) // 2
            target = QRect(x, y, w, h)

        self._is_maximized_state = False
        self._sync_window_corner_state()

        animations_on = bool(self.settings.get("appearance.animations_enabled", True))
        if animations_on and self.isVisible():
            anim = QPropertyAnimation(self, b"geometry", self)
            anim.setDuration(190)
            anim.setStartValue(start_geom)
            anim.setEndValue(target)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._window_anim = anim
            self._window_anim_target_geom = QRect(target)
            anim.finished.connect(lambda t=QRect(target): self._on_maximize_restore_finished(t))
            anim.start()
        else:
            self.setGeometry(target)
            self._sync_window_corner_state()

    def toggle_maximize(self) -> None:
        if self.isMaximized():
            self.animated_restore()
        else:
            self.animated_maximize()

    def animated_minimize(self) -> None:
        """Pencereyi hafif aşağı kayma ve fade-out ile simge durumuna küçültür."""
        self._stop_window_anim(snap_to_target=False)
        start_rect = QRect(self.geometry())
        self._pre_minimize_geometry = QRect(start_rect)

        animations_on = bool(self.settings.get("appearance.animations_enabled", True))
        if not animations_on or not self.isVisible():
            super().showMinimized()
            return

        # minimumSize kısıtıyla çakışmamak için yalnızca nazik aşağı kayma + inset
        shrink_w = min(40, max(0, start_rect.width() - self.minimumWidth()))
        shrink_h = min(24, max(0, start_rect.height() - self.minimumHeight()))
        end_rect = QRect(
            start_rect.x() + shrink_w // 2,
            start_rect.y() + 36,
            start_rect.width() - shrink_w,
            start_rect.height() - shrink_h,
        )

        group = QParallelAnimationGroup(self)
        geom_anim = QPropertyAnimation(self, b"geometry", group)
        geom_anim.setDuration(170)
        geom_anim.setStartValue(start_rect)
        geom_anim.setEndValue(end_rect)
        geom_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        op_anim = QPropertyAnimation(self, b"windowOpacity", group)
        op_anim.setDuration(170)
        op_anim.setStartValue(1.0)
        op_anim.setEndValue(0.0)
        op_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        group.addAnimation(geom_anim)
        group.addAnimation(op_anim)
        self._pending_minimize = True
        self._window_anim = group
        self._window_anim_target_geom = QRect(start_rect)
        group.finished.connect(lambda sr=QRect(start_rect): self._finish_minimize(sr))
        group.start()

    def showNormal(self) -> None:
        self._stop_window_anim(snap_to_target=False)
        self._is_maximized_state = False
        super().showNormal()
        self._sync_window_corner_state()

    def apply_animations_setting(self) -> None:
        enabled = bool(self.settings.get("appearance.animations_enabled", True))
        self.sidebar.set_animations_enabled(enabled)
        self.settings_view.set_animations_enabled(enabled)
        if not enabled:
            self._clear_page_animation()
            self._stop_window_anim(snap_to_target=True)

    def switch_tab(self, tab_key: str, *, animate: bool = True, persist: bool = True) -> None:
        """Aktif sekmeyi değiştirir; animasyon açıksa yumuşak geçiş uygular."""
        if tab_key not in self._views:
            return
        target_view = self._views[tab_key]
        prev_view = self.content_stack.currentWidget()

        self.sidebar.set_active_tab(tab_key, animate=animate)
        search_visible = tab_key in SEARCH_ENABLED_TABS
        self.title_bar.set_search_visible(search_visible)
        if search_visible and hasattr(target_view, "set_filter_text"):
            target_view.set_filter_text(self.title_bar.search_box.text())

        if persist and self.settings.get("app.last_active_tab") != tab_key:
            self.settings.set("app.last_active_tab", tab_key)

        if target_view is prev_view:
            self.content_stack.setCurrentWidget(target_view)
            return

        if prev_view is not None and hasattr(prev_view, "clear_search_focus"):
            prev_view.clear_search_focus()
        if not search_visible:
            self.title_bar.search_box.line_edit.clearFocus()

        self._clear_page_animation()
        self.content_stack.setCurrentWidget(target_view)

        animations_on = bool(self.settings.get("appearance.animations_enabled", True))
        if animate and animations_on and self.isVisible():
            effect = QGraphicsOpacityEffect(target_view)
            effect.setOpacity(0.0)
            target_view.setGraphicsEffect(effect)

            anim = QPropertyAnimation(effect, b"opacity", self)
            anim.setDuration(180)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._page_anim = anim
            self._anim_target = target_view
            anim.finished.connect(self._clear_page_animation)
            anim.start()
        self.border_overlay.raise_()

    def _on_search_text_changed(self, text: str) -> None:
        current = self.content_stack.currentWidget()
        if hasattr(current, "set_filter_text"):
            current.set_filter_text(text)

    def _request_theme_update(self) -> None:
        if QApplication.activePopupWidget() is not None:
            if not self._theme_update_pending:
                self._theme_update_pending = True
                QTimer.singleShot(0, self._run_deferred_theme_update)
            return
        self.apply_theme()

    def _run_deferred_theme_update(self) -> None:
        self._theme_update_pending = False
        if QApplication.activePopupWidget() is not None:
            self._theme_update_pending = True
            QTimer.singleShot(16, self._run_deferred_theme_update)
            return
        self.apply_theme()

    def _request_retranslate(self) -> None:
        if QApplication.activePopupWidget() is not None:
            if not self._retranslate_pending:
                self._retranslate_pending = True
                QTimer.singleShot(0, self._run_deferred_retranslate)
            return
        self.retranslate_ui()

    def _run_deferred_retranslate(self) -> None:
        self._retranslate_pending = False
        if QApplication.activePopupWidget() is not None:
            self._retranslate_pending = True
            QTimer.singleShot(16, self._run_deferred_retranslate)
            return
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.loc.t("app.title"))
        self.title_bar.retranslate_ui(self.loc)
        self.sidebar.retranslate_ui(self.loc)
        self.processes_view.retranslate_ui(self.loc)
        self.performance_view.retranslate_ui(self.loc)
        self.ai_view.retranslate_ui(self.loc)
        self.startup_view.retranslate_ui(self.loc)
        self.settings_view.retranslate_ui()
        self.banner_details_btn.setText(self.loc.t("ai.dialog.approval.details_btn"))
        self.banner_approve_btn.setText(self.loc.t("ai.engine.approve"))
        self.banner_close_btn.setText(
            self.loc.t("ai.engine.dismiss")
            if self._pending_approval is not None
            else self.loc.t("notify.close")
        )
        self._retranslate_tray()

    def _tray_available(self) -> bool:
        if self._tray_available_override is not None:
            return bool(self._tray_available_override)
        return QSystemTrayIcon.isSystemTrayAvailable()

    def _setup_system_tray(self) -> None:
        self.tray_icon: QSystemTrayIcon | None = None
        self.tray_menu: QMenu | None = None
        self.tray_show_action: QAction | None = None
        self.tray_hide_action: QAction | None = None
        self.tray_quit_action: QAction | None = None

        if not self._tray_available():
            return

        tray = QSystemTrayIcon(self._app_icon, self)
        menu = QMenu(self)
        act_show = QAction("", menu)
        act_hide = QAction("", menu)
        act_quit = QAction("", menu)
        act_show.triggered.connect(self.restore_from_tray)
        act_hide.triggered.connect(self.hide)
        act_quit.triggered.connect(self.force_close)
        menu.addAction(act_show)
        menu.addAction(act_hide)
        menu.addSeparator()
        menu.addAction(act_quit)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)

        self.tray_icon = tray
        self.tray_menu = menu
        self.tray_show_action = act_show
        self.tray_hide_action = act_hide
        self.tray_quit_action = act_quit
        self.notifier.set_tray_icon(tray)
        if bool(self.settings.get("system.minimize_to_tray", True)):
            tray.show()

    def _retranslate_tray(self) -> None:
        if self.tray_icon is None:
            return
        self.tray_icon.setToolTip(self.loc.t("app.title"))
        if self.tray_show_action is not None:
            self.tray_show_action.setText(self.loc.t("tray.show"))
        if self.tray_hide_action is not None:
            self.tray_hide_action.setText(self.loc.t("tray.hide"))
        if self.tray_quit_action is not None:
            self.tray_quit_action.setText(self.loc.t("tray.quit"))

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.restore_from_tray()

    def restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def force_close(self) -> None:
        self._force_quit = True
        self.close()

    def show_in_app_banner(self, title: str, message: str, level: str = "info") -> None:
        self._pending_approval = None
        self.banner_details_btn.setVisible(False)
        self.banner_approve_btn.setVisible(False)
        self.banner_close_btn.setText(self.loc.t("notify.close"))
        self.banner_title_label.setText(title)
        self.banner_body_label.setText(message)
        self.in_app_banner.setProperty("level", level)
        self.in_app_banner.style().unpolish(self.in_app_banner)
        self.in_app_banner.style().polish(self.in_app_banner)
        self.in_app_banner.setVisible(True)

    def dismiss_banner(self) -> None:
        self._pending_approval = None
        self.banner_details_btn.setVisible(False)
        self.banner_approve_btn.setVisible(False)
        self.in_app_banner.setVisible(False)

    def open_approval_dialog(self, decision: AiEngineDecision) -> AiApprovalDialog:
        if self._approval_dialog is not None:
            try:
                self._approval_dialog.close()
                self._approval_dialog.deleteLater()
            except RuntimeError:
                pass
            self._approval_dialog = None
        dlg = AiApprovalDialog(decision, self.loc, tokens=self._current_tokens, parent=self)
        dlg.approved.connect(self._apply_approved_decision)
        dlg.dismissed.connect(self.dismiss_banner)
        self._approval_dialog = dlg
        dlg.show()
        return dlg

    def _on_banner_details(self) -> None:
        if self._pending_approval is not None:
            self.open_approval_dialog(self._pending_approval)

    def _apply_approved_decision(self, decision: AiEngineDecision) -> None:
        self.dismiss_banner()
        self._approval_dialog = None
        if not decision.candidates:
            return
        closed, failed, freed = self.ai_engine.approve_candidates(decision.candidates)
        if failed:
            msg = self.loc.t("ai.msg.cleaned_partial").format(
                count=len(closed), mb=f"{freed:.1f}", failed=len(failed)
            )
            level = "warning"
        else:
            msg = self.loc.t("ai.msg.cleaned").format(count=len(closed), mb=f"{freed:.1f}")
            level = "info"
        self.notifier.notify(self.loc.t("ai.title"), msg, level=level)
        self.ai_view.refresh_intervention_history()
        if closed:
            self.ai_view.refresh_analysis()

    def _on_banner_approve(self) -> None:
        decision = self._pending_approval
        if decision is None:
            self.dismiss_banner()
            return
        self._apply_approved_decision(decision)

    def _on_ai_decision(self, decision: object) -> None:
        if not isinstance(decision, AiEngineDecision):
            return
        if decision.closed_pids:
            if decision.trigger == "oom_critical":
                title = self.loc.t("ai.engine.oom_title")
                body = self.loc.t("ai.engine.oom_body").format(
                    count=len(decision.closed_pids), mb=f"{decision.freed_mb:.1f}"
                )
                self.notifier.notify(title, body, level="warning")
            elif decision.mode == "auto":
                title = self.loc.t("ai.engine.auto_title")
                body = self.loc.t("ai.engine.auto_body").format(
                    count=len(decision.closed_pids), mb=f"{decision.freed_mb:.1f}"
                )
                self.notifier.notify(title, body, level="info")
            self.ai_view.refresh_intervention_history()
            self.ai_view.refresh_analysis()

    def _on_ai_approval_requested(self, decision: object) -> None:
        if not isinstance(decision, AiEngineDecision) or not decision.candidates:
            return
        total_mb = sum(max(0.0, c.process.memory_mb) for c in decision.candidates)
        title = self.loc.t("ai.engine.prompt_title")
        body = self.loc.t("ai.engine.prompt_body").format(
            ram=f"{decision.ram_percent:.0f}",
            count=len(decision.candidates),
            mb=f"{total_mb:.1f}",
        )
        pref = str(self.settings.get("system.notification_preference", "desktop_toast")).strip().lower()
        if pref == "silent":
            return
        self._pending_approval = decision
        self.banner_title_label.setText(title)
        self.banner_body_label.setText(body)
        self.banner_details_btn.setText(self.loc.t("ai.dialog.approval.details_btn"))
        self.banner_approve_btn.setText(self.loc.t("ai.engine.approve"))
        self.banner_close_btn.setText(self.loc.t("ai.engine.dismiss"))
        self.banner_details_btn.setVisible(True)
        self.banner_approve_btn.setVisible(True)
        self.in_app_banner.setProperty("level", "warning")
        self.in_app_banner.style().unpolish(self.in_app_banner)
        self.in_app_banner.style().polish(self.in_app_banner)
        self.in_app_banner.setVisible(True)
        if pref == "desktop_toast" and self.tray_icon is not None and self.tray_icon.isVisible():
            self.tray_icon.showMessage(title, body, QSystemTrayIcon.MessageIcon.Warning, 5000)

    def _on_system_integration_changed(self, cfg: dict) -> None:
        new_start = bool(cfg.get("start_with_os", False))
        if new_start != self._last_start_with_os:
            self._last_start_with_os = new_start
            self.autostart_manager.set_enabled(new_start)
        if self.tray_icon is not None:
            want_tray = bool(cfg.get("minimize_to_tray", True))
            if want_tray and not self.tray_icon.isVisible():
                self.tray_icon.show()
            elif not want_tray and self.tray_icon.isVisible():
                self.tray_icon.hide()

    def _on_setting_changed(self, key_path: str, value: object) -> None:
        if key_path == "data.local_log_retention":
            retention = str(value)
            if retention != self._last_log_retention:
                self._last_log_retention = retention
                self.telemetry_logger.prune_old_logs(retention)

    def _on_telemetry_changed(self, enabled: bool) -> None:
        if enabled:
            self.telemetry_logger.prune_old_logs()

    def _on_ai_data_reset_requested(self) -> None:
        self.ai_engine.reset_ai_data()
        self.ai_view.refresh_intervention_history()
        self.dismiss_banner()
        self.notifier.notify(
            self.loc.t("ai.title"),
            self.loc.t("settings.reset_ai_done"),
            level="info",
            force=True,
        )

    def _on_os_accent_changed(self) -> None:
        """Sistem vurgu rengi arka planda değiştiğinde güncel OS rengini yeniden okur."""
        if self._checking_os_accent:
            return
        if str(self.settings.get("appearance.accent_source", "")).strip().lower() != "system_auto":
            return
        self._checking_os_accent = True
        try:
            self.settings.refresh_system_accent(force_emit=False)
        finally:
            self._checking_os_accent = False

    def nativeEvent(self, event_type, message):
        if sys.platform == "win32" and message is not None:
            try:
                import ctypes.wintypes

                msg = ctypes.wintypes.MSG.from_address(int(message))
                # WM_DWMCOLORIZATIONCOLORCHANGED (0x0320), WM_SETTINGCHANGE (0x001A)
                if msg.message in (0x0320, 0x001A):
                    if str(self.settings.get("appearance.accent_source", "")).strip().lower() == "system_auto":
                        QTimer.singleShot(50, self._on_os_accent_changed)
            except Exception:
                pass
        return super().nativeEvent(event_type, message)

    def apply_theme(self) -> None:
        theme_mode = str(self.settings.get("appearance.theme_mode", "dark"))
        accent_color = str(self.settings.get("appearance.accent_color", "#4CC24E"))

        tokens = resolve_tokens(
            theme_mode=theme_mode,
            accent_color=accent_color,
        )
        self._current_tokens = tokens

        qss = build_stylesheet(tokens)
        if qss != self._last_qss:
            self._last_qss = qss
            self.setStyleSheet(qss)

        self.title_bar.apply_theme(tokens)
        self.sidebar.apply_theme(tokens)
        self.processes_view.apply_theme(tokens)
        self.performance_view.apply_theme(tokens)
        self.ai_view.apply_theme(tokens)
        self.startup_view.apply_theme(tokens)
        self.settings_view.apply_theme(tokens)

        self.setWindowOpacity(1.0)
        self._update_window_border()

    def closeEvent(self, event) -> None:
        active = self.current_tab()
        if active in self._views and self.settings.get("app.last_active_tab") != active:
            self.settings.set("app.last_active_tab", active)

        if (
            not self._force_quit
            and bool(self.settings.get("system.minimize_to_tray", True))
            and self.tray_icon is not None
            and self.tray_icon.isVisible()
        ):
            event.ignore()
            self.hide()
            self.notifier.notify(
                self.loc.t("tray.minimized_title"),
                self.loc.t("tray.minimized_body"),
                level="info",
            )
            return

        self.ai_engine_runner.shutdown()
        self.processes_view.shutdown()
        self.performance_view.shutdown()
        self.ai_view.shutdown()
        self.startup_view.shutdown()
        if self.tray_icon is not None:
            self.tray_icon.hide()
        super().closeEvent(event)
        if self._win32_hicons != (0, 0):
            destroy_win32_icons(self._win32_hicons)
            self._win32_hicons = (0, 0)
            self._win32_icon_hwnd = 0

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ApplicationPaletteChange and hasattr(self, "settings"):
            self._on_os_accent_changed()
        return super().event(event)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "border_overlay"):
            old_state = event.oldState()
            was_minimized = bool(old_state & Qt.WindowState.WindowMinimized)
            now_minimized = self.isMinimized()

            # Görev çubuğundan geri getirildiğinde akıcı fade-in + yukarı kayma
            if was_minimized and not now_minimized and self._pre_minimize_geometry is not None:
                target = QRect(self._pre_minimize_geometry)
                animations_on = bool(self.settings.get("appearance.animations_enabled", True))
                if animations_on and self.isVisible():
                    self._stop_window_anim(snap_to_target=False)
                    start_rect = QRect(target.x(), target.y() + 24, target.width(), target.height())
                    self.setGeometry(start_rect)
                    self.setWindowOpacity(0.0)

                    group = QParallelAnimationGroup(self)
                    geom_anim = QPropertyAnimation(self, b"geometry", group)
                    geom_anim.setDuration(160)
                    geom_anim.setStartValue(start_rect)
                    geom_anim.setEndValue(target)
                    geom_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

                    op_anim = QPropertyAnimation(self, b"windowOpacity", group)
                    op_anim.setDuration(160)
                    op_anim.setStartValue(0.0)
                    op_anim.setEndValue(1.0)
                    op_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

                    group.addAnimation(geom_anim)
                    group.addAnimation(op_anim)
                    self._window_anim = group
                    self._window_anim_target_geom = QRect(target)
                    group.finished.connect(lambda t=QRect(target): self._on_maximize_restore_finished(t))
                    group.start()
                else:
                    self.setWindowOpacity(1.0)
                    self.setGeometry(target)

            # Dışarıdan (Win+Up / doğrudan showMaximized) tetiklenen state değişimini senkronla
            if super().isMaximized() != self._is_maximized_state and not now_minimized:
                if self._window_anim is None:
                    self._is_maximized_state = super().isMaximized()
            self._sync_window_corner_state()
        elif hasattr(self, "title_bar"):
            self.title_bar.update_maximize_icon()

    def _edge_at(self, pos: QPoint) -> Qt.Edge:
        if self.isMaximized():
            return Qt.Edge(0)
        m = self.RESIZE_MARGIN
        edges = Qt.Edge(0)
        if pos.x() <= m:
            edges |= Qt.Edge.LeftEdge
        elif pos.x() >= self.width() - m:
            edges |= Qt.Edge.RightEdge
        if pos.y() <= m:
            edges |= Qt.Edge.TopEdge
        elif pos.y() >= self.height() - m:
            edges |= Qt.Edge.BottomEdge
        return edges

    @staticmethod
    def _cursor_for_edges(edges: Qt.Edge) -> Qt.CursorShape:
        if edges in (Qt.Edge.LeftEdge | Qt.Edge.TopEdge, Qt.Edge.RightEdge | Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeFDiagCursor
        if edges in (Qt.Edge.RightEdge | Qt.Edge.TopEdge, Qt.Edge.LeftEdge | Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeBDiagCursor
        if edges in (Qt.Edge.LeftEdge, Qt.Edge.RightEdge):
            return Qt.CursorShape.SizeHorCursor
        if edges in (Qt.Edge.TopEdge, Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeVerCursor
        return Qt.CursorShape.ArrowCursor

    def eventFilter(self, obj, event) -> bool:
        if obj is getattr(self, "_shell", None):
            if event.type() == QEvent.Type.Resize:
                self.border_overlay.setGeometry(self._shell.rect())
                self.border_overlay.raise_()
            elif event.type() == QEvent.Type.MouseMove:
                edges = self._edge_at(event.position().toPoint())
                if edges:
                    self.setCursor(self._cursor_for_edges(edges))
                else:
                    self.unsetCursor()
            elif event.type() == QEvent.Type.Leave:
                self.unsetCursor()
            elif event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                edges = self._edge_at(event.position().toPoint())
                if edges and self.windowHandle() is not None:
                    if self.windowHandle().startSystemResize(edges):
                        return True
        return super().eventFilter(obj, event)
