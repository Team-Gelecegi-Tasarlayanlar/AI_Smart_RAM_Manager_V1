"""AI Uygulama Sınıflandırma ve Akıllı Temizleme görünümü (`ui/views/ai_view.py`).

`task-manager-design-skill` Kalıp A kuralları ve saf siyah/beyaz tema ile:
- `AI_Smart_RAM_Manager_DataBase/app_database.json` üzerinden çalışan süreçleri **Dokunulmaz**,
  **Gerekli**, **Gereksiz (Önerilen)** ve **Bilinmeyen** olarak sınıflandırır.
- `settings.json` içindeki `ai.intervention_mode` (`ask_user`, `auto`,
  `never_close`) ayarına göre toplu temizleme ve onay davranışlarını yönetir.
- `Çalışan Süreçler` (canlı eşleştirme) ve `Veritabanı` (katalog tarayıcı)
  görünümleri arasında anında geçiş sağlar.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

from PySide6.QtCore import QObject, QPoint, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.ai_ram_engine import AiRamEngine
from core.app_database import (
    AiAnalysisSummary,
    AppDatabase,
    AppRecord,
    ClassifiedProcess,
)
from core.db_updater import GITHUB_REPO_URL, DatabaseUpdater, DbUpdateResult
from core.process_manager import ProcessManager
from core.system_monitor import SystemMonitor, SystemSnapshot
from services.localization_service import LocalizationManager
from services.settings_service import SettingsManager, normalize_intervention_mode
from ui.theme.icons import make_icon
from ui.theme.tokens import DARK_TOKENS, ThemeTokens
from ui.widgets.common import (
    make_command_btn as _make_command_btn,
    normalize_search as _normalize_search,
)

ENTRY_ROLE = Qt.ItemDataRole.UserRole
SORT_ROLE = Qt.ItemDataRole.UserRole + 1

_CLASS_RANK = {
    "unnecessary": 0,
    "essential": 1,
    "unknown": 2,
    "untouchable": 3,
}


class _SortableItem(QTableWidgetItem):
    def __init__(self, text: str = "", sort_key: object = None) -> None:
        super().__init__(text)
        if sort_key is not None:
            self.setData(SORT_ROLE, sort_key)

    def __lt__(self, other: QTableWidgetItem) -> bool:
        a = self.data(SORT_ROLE)
        b = other.data(SORT_ROLE)
        if a is not None and b is not None:
            try:
                return a < b
            except TypeError:
                return str(a) < str(b)
        return self.text().lower() < other.text().lower()


class _SummaryCard(QFrame):
    clicked = Signal(str)

    def __init__(self, category_key: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.category_key = category_key
        self.setObjectName("AiSummaryCard")
        self.setProperty("active", "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(2)

        self.title_label = QLabel("")
        self.title_label.setObjectName("PerfMetricCaption")
        self.count_label = QLabel("0")
        self.count_label.setObjectName("PerfMetricValue")
        self.sub_label = QLabel("")
        self.sub_label.setObjectName("MutedLabel")
        self.sub_label.setVisible(False)
        lay.addWidget(self.title_label)
        lay.addWidget(self.count_label)
        lay.addWidget(self.sub_label)

    def set_active(self, active: bool) -> None:
        prop = "true" if active else "false"
        if self.property("active") != prop:
            self.setProperty("active", prop)
            self.style().unpolish(self)
            self.style().polish(self)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.category_key)
        super().mousePressEvent(event)


class _ScanSignals(QObject):
    finished = Signal(int, object)
    failed = Signal(int, str)


class _DbUpdateSignals(QObject):
    finished = Signal(object)


class AiView(QWidget):
    """AI uygulama sınıflandırma, katalog görüntüleme ve kontrollü temizleme sekmesi."""

    db_update_started = Signal()
    db_update_finished = Signal(object)

    def __init__(
        self,
        settings_manager: SettingsManager | None = None,
        localization: LocalizationManager | None = None,
        *,
        app_database: AppDatabase | None = None,
        db_updater: DatabaseUpdater | None = None,
        auto_download_missing: bool = True,
        system_monitor: SystemMonitor | None = None,
        process_manager: ProcessManager | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ContentPage")
        self.settings = settings_manager
        self.loc = localization if localization is not None else LocalizationManager(parent=self)
        if app_database is not None:
            self.db = app_database
        else:
            configured_db = self.settings.get("data.app_database_path") if self.settings is not None else None
            self.db = AppDatabase(db_path=configured_db)
        self.db_updater = (
            db_updater if db_updater is not None else DatabaseUpdater(db_path=self.db.db_path)
        )
        self._auto_download_missing: bool = bool(auto_download_missing)
        self._auto_download_attempted: bool = False
        self._update_was_missing: bool = False
        self._db_missing_retry_error: bool = False
        self.monitor = system_monitor if system_monitor is not None else SystemMonitor()
        self.process_manager = (
            process_manager if process_manager is not None else ProcessManager(settings_manager=self.settings)
        )
        self._tokens: ThemeTokens = DARK_TOKENS
        self._engine: AiRamEngine | None = None
        self._view_mode: str = "live"  # "live" | "catalog" | "history"
        self._category_filter: str = "all"  # "all" | "untouchable" | "essential" | "unnecessary"
        self._search_text: str = ""
        self._feedback_message: str = ""
        self._feedback_is_warning: bool = False
        self._last_summary: AiAnalysisSummary | None = None
        self._cmd_buttons: list[QToolButton] = []

        # Arka plan tarama ve veritabanı güncelleme durumu
        self._scan_signals = _ScanSignals(self)
        self._scan_signals.finished.connect(self._on_scan_finished, Qt.ConnectionType.QueuedConnection)
        self._scan_signals.failed.connect(self._on_scan_failed, Qt.ConnectionType.QueuedConnection)
        self._scan_done_event = threading.Event()
        self._scan_done_event.set()
        self._scan_in_progress: bool = False
        self._scan_generation: int = 0

        self._update_signals = _DbUpdateSignals(self)
        self._update_signals.finished.connect(
            self._on_db_update_finished, Qt.ConnectionType.QueuedConnection
        )
        self._update_done_event = threading.Event()
        self._update_done_event.set()
        self._update_in_progress: bool = False
        self._last_update_state: tuple[str, int, str] = ("idle", 0, "")
        self._shutting_down: bool = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Üst Komut Çubuğu
        cmd_bar = QFrame(self)
        cmd_bar.setObjectName("CommandBar")
        cmd_bar.setFixedHeight(52)
        cmd_layout = QHBoxLayout(cmd_bar)
        cmd_layout.setContentsMargins(24, 0, 16, 0)
        cmd_layout.setSpacing(8)

        self.title_label = QLabel()
        self.title_label.setObjectName("PageTitle")
        cmd_layout.addWidget(self.title_label)

        self.mode_badge = QLabel()
        self.mode_badge.setObjectName("AiModeBadge")
        cmd_layout.addWidget(self.mode_badge)
        cmd_layout.addStretch(1)

        self.clean_btn = _make_command_btn("", "whitelist", enabled=True)
        self.clean_btn.clicked.connect(lambda _c=False: self.clean_recommended(ask_confirmation=True))
        cmd_layout.addWidget(self.clean_btn)

        self.end_selected_btn = _make_command_btn("", "stop", enabled=False)
        self.end_selected_btn.clicked.connect(lambda _c=False: self.end_selected_process())
        cmd_layout.addWidget(self.end_selected_btn)

        self.update_db_btn = _make_command_btn("", "cloud", enabled=True)
        self.update_db_btn.clicked.connect(lambda _c=False: self.check_for_db_update())
        cmd_layout.addWidget(self.update_db_btn)

        self.refresh_btn = _make_command_btn("", "sync", enabled=True)
        self.refresh_btn.clicked.connect(self._on_manual_refresh)
        cmd_layout.addWidget(self.refresh_btn)

        self._cmd_buttons = [
            self.clean_btn,
            self.end_selected_btn,
            self.update_db_btn,
            self.refresh_btn,
        ]
        layout.addWidget(cmd_bar)

        # Özet Kartları + Görünüm Geçiş Şeridi
        strip = QWidget(self)
        strip_lay = QVBoxLayout(strip)
        strip_lay.setContentsMargins(24, 12, 24, 8)
        strip_lay.setSpacing(10)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(8)
        self._cards: dict[str, _SummaryCard] = {}
        for key in ("all", "untouchable", "essential", "unnecessary"):
            card = _SummaryCard(key, strip)
            card.clicked.connect(self.set_category_filter)
            self._cards[key] = card
            cards_row.addWidget(card, 1)
        strip_lay.addLayout(cards_row)

        sub_row = QHBoxLayout()
        sub_row.setSpacing(8)
        self.live_mode_btn = QToolButton(strip)
        self.live_mode_btn.setObjectName("AiViewToggleBtn")
        self.live_mode_btn.setCheckable(True)
        self.live_mode_btn.setChecked(True)
        self.live_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.live_mode_btn.clicked.connect(lambda _c=False: self.set_view_mode("live"))
        sub_row.addWidget(self.live_mode_btn)

        self.catalog_mode_btn = QToolButton(strip)
        self.catalog_mode_btn.setObjectName("AiViewToggleBtn")
        self.catalog_mode_btn.setCheckable(True)
        self.catalog_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.catalog_mode_btn.clicked.connect(lambda _c=False: self.set_view_mode("catalog"))
        sub_row.addWidget(self.catalog_mode_btn)

        self.history_mode_btn = QToolButton(strip)
        self.history_mode_btn.setObjectName("AiViewToggleBtn")
        self.history_mode_btn.setCheckable(True)
        self.history_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.history_mode_btn.clicked.connect(lambda _c=False: self.set_view_mode("history"))
        sub_row.addWidget(self.history_mode_btn)

        sub_row.addStretch(1)

        self.reclaimed_badge = QLabel()
        self.reclaimed_badge.setObjectName("AiModeBadge")
        sub_row.addWidget(self.reclaimed_badge)

        self.db_status_label = QLabel()
        self.db_status_label.setObjectName("DbStatusBadge")
        self.db_status_label.setProperty("state", "idle")
        sub_row.addWidget(self.db_status_label)

        strip_lay.addLayout(sub_row)

        self.status_label = QLabel()
        self.status_label.setObjectName("MutedLabel")
        strip_lay.addWidget(self.status_label)
        layout.addWidget(strip)

        # Kalıp A Veri Tablosu
        self.table = QTableWidget(0, 6, self)
        self.table.setObjectName("DataTable")
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setSortingEnabled(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.horizontalHeader().setSortIndicatorShown(True)
        self.table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.table.itemSelectionChanged.connect(self._update_action_states)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        layout.addWidget(self.table, 1)

        if self.settings is not None:
            self.settings.ai_config_changed.connect(
                lambda _cfg: (self._update_mode_badge(), self._update_action_states())
            )
            self.settings.security_config_changed.connect(lambda _cfg: self._reclassify_last())

        self.set_category_filter("all")
        self.retranslate_ui(self.loc)
        self.apply_theme(DARK_TOKENS)

    # --- Dış API ---
    def intervention_mode(self) -> str:
        if self.settings is None:
            return "ask_user"
        return normalize_intervention_mode(self.settings.get("ai.intervention_mode", "ask_user"))

    def bind_engine(self, engine: AiRamEngine) -> None:
        self._engine = engine
        self.refresh_intervention_history()

    def refresh_intervention_history(self) -> None:
        self._update_reclaimed_badge()
        if self._view_mode == "history":
            self._populate_table()
            self._update_summary_text()

    def _update_reclaimed_badge(self) -> None:
        if self._engine is None:
            freed_mb = 0.0
            count = 0
        else:
            freed_mb = self._engine.total_freed_mb()
            count = len(self._engine.interventions())
        self.reclaimed_badge.setText(
            self.loc.t("ai.reclaimed.badge").format(mb=f"{freed_mb:.1f}", count=count)
        )

    def view_mode(self) -> str:
        return self._view_mode

    def set_view_mode(self, mode: str) -> None:
        if mode not in ("live", "catalog", "history"):
            return
        self._view_mode = mode
        self.live_mode_btn.setChecked(mode == "live")
        self.catalog_mode_btn.setChecked(mode == "catalog")
        self.history_mode_btn.setChecked(mode == "history")
        self._configure_table_columns()
        self._populate_table()
        self._update_summary_text()
        self._update_action_states()

    def set_category_filter(self, category: str) -> None:
        if category not in ("all", "untouchable", "essential", "unnecessary"):
            category = "all"
        self._category_filter = category
        for key, card in self._cards.items():
            card.set_active(key == category)
        self._apply_filter()

    def set_filter_text(self, text: str) -> None:
        self._search_text = _normalize_search(text).strip()
        self._apply_filter()

    def selected_live_item(self) -> ClassifiedProcess | None:
        if self._view_mode != "live":
            return None
        row = self.table.currentRow()
        if row < 0:
            return None
        cell = self.table.item(row, 0)
        data = cell.data(ENTRY_ROLE) if cell is not None else None
        return data if isinstance(data, ClassifiedProcess) else None

    def _on_manual_refresh(self) -> None:
        self._feedback_message = ""
        self._feedback_is_warning = False
        self.refresh_analysis()

    def refresh_analysis(self, *, synchronous: bool = False) -> None:
        if self._shutting_down:
            return
        if synchronous:
            snap = self.monitor.get_snapshot()
            self._apply_snapshot(snap)
            return
        if self._scan_in_progress:
            return
        self._scan_in_progress = True
        self._scan_done_event.clear()
        gen = self._scan_generation
        threading.Thread(
            target=self._run_scan_worker,
            args=(gen,),
            name="AiScanWorker",
            daemon=True,
        ).start()

    def _run_scan_worker(self, generation: int) -> None:
        try:
            snap = self.monitor.get_snapshot()
        except Exception as exc:
            self._scan_done_event.set()
            try:
                self._scan_signals.failed.emit(generation, str(exc))
            except RuntimeError:
                pass
            return
        self._scan_done_event.set()
        try:
            self._scan_signals.finished.emit(generation, snap)
        except RuntimeError:
            pass

    def _on_scan_finished(self, generation: int, snapshot: object) -> None:
        if generation != self._scan_generation or self._shutting_down:
            return
        self._scan_in_progress = False
        if isinstance(snapshot, SystemSnapshot):
            self._apply_snapshot(snapshot)

    def _on_scan_failed(self, generation: int, message: str) -> None:
        if generation != self._scan_generation or self._shutting_down:
            return
        self._scan_in_progress = False
        self._feedback_message = message
        self._feedback_is_warning = True
        self._update_summary_text()

    def wait_for_scan(self, timeout_ms: int = 3000) -> bool:
        deadline = time.monotonic() + (max(1, int(timeout_ms)) / 1000.0)
        app = QApplication.instance()
        while time.monotonic() < deadline:
            remaining = max(0.001, deadline - time.monotonic())
            done = self._scan_done_event.wait(min(0.05, remaining))
            if app is not None:
                app.processEvents()
            if done and not self._scan_in_progress:
                return True
        return not self._scan_in_progress

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._shutting_down:
            if not self._auto_download_attempted and (self.db.is_missing() or self.db.is_empty()):
                self.ensure_database_async()
            if self._last_summary is None:
                self.refresh_analysis()

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)

    def ensure_database_async(self) -> bool:
        """Yerel `app_database.json` eksik veya boşsa tek dosya olarak arka planda indirir."""
        if self._shutting_down or not self._auto_download_missing or self._update_in_progress:
            return False
        if self.db.is_missing() or self.db.is_empty():
            self._auto_download_attempted = True
            return self.check_for_db_update(is_initial_download=True)
        return False

    def check_for_db_update(self, *, is_initial_download: bool = False) -> bool:
        """Arka plan thread'inde SHA-256 tabanlı veritabanı indirme / güncelleme denetimi başlatır."""
        if self._shutting_down or self._update_in_progress:
            return False
        self._update_in_progress = True
        self._update_done_event.clear()
        self._update_was_missing = bool(is_initial_download or self.db.is_missing() or self.db.is_empty())
        active_status = "downloading" if self._update_was_missing else "checking"
        self._last_update_state = (active_status, 0, "")
        if self._update_was_missing:
            self._db_missing_retry_error = False
            self._feedback_message = self.loc.t("db.update.msg.downloading")
            self._feedback_is_warning = False
            self._update_summary_text()
        self.update_db_btn.setEnabled(False)
        self._refresh_cmd_icons()
        self._refresh_db_status_badge()
        self.db_update_started.emit()
        threading.Thread(
            target=self._run_db_update_worker,
            name="DbUpdateWorker",
            daemon=True,
        ).start()
        return True

    def _run_db_update_worker(self) -> None:
        try:
            result = self.db_updater.check_and_update(app_database=None)
        except Exception as exc:
            result = DbUpdateResult(
                status="network_error",
                updated=False,
                local_sha256=None,
                remote_sha256=None,
                error_detail=str(exc),
            )
        self._update_done_event.set()
        try:
            self._update_signals.finished.emit(result)
        except RuntimeError:
            pass

    def _on_db_update_finished(self, result: object) -> None:
        if self._shutting_down:
            return
        self._update_in_progress = False
        self.update_db_btn.setEnabled(True)
        self._refresh_cmd_icons()
        if not isinstance(result, DbUpdateResult):
            return
        if result.updated:
            self._db_missing_retry_error = False
            self._feedback_message = ""
            self._feedback_is_warning = False
            self.db.reload()
            result.record_count = len(self.db.all_records())
            self._reclassify_last() if self._last_summary is not None else self._populate_table()
            self._update_summary_text()
        elif (self.db.is_missing() or self.db.is_empty()) and result.status in (
            "network_error",
            "hash_mismatch",
            "invalid_data",
            "write_error",
        ):
            self._db_missing_retry_error = True
            self._feedback_message = self.loc.t("db.update.msg.download_failed_retry")
            self._feedback_is_warning = True
            self._update_summary_text()
        elif self._update_was_missing and self._feedback_message == self.loc.t("db.update.msg.downloading"):
            self._feedback_message = ""
            self._feedback_is_warning = False
            self._update_summary_text()
        self._update_was_missing = False
        self._last_update_state = (result.status, result.record_count, result.error_detail)
        self._refresh_db_status_badge()
        self.db_update_finished.emit(result)

    def wait_for_db_update(self, timeout_ms: int = 3000) -> bool:
        deadline = time.monotonic() + (max(1, int(timeout_ms)) / 1000.0)
        app = QApplication.instance()
        while time.monotonic() < deadline:
            remaining = max(0.001, deadline - time.monotonic())
            done = self._update_done_event.wait(min(0.05, remaining))
            if app is not None:
                app.processEvents()
            if done and not self._update_in_progress:
                return True
        return not self._update_in_progress

    def _refresh_db_status_badge(self) -> None:
        status, count, detail = self._last_update_state
        t = self.loc.t
        if status == "updated":
            text = t("db.update.status.updated").format(count=count)
            badge_state = "updated"
        elif status == "up_to_date":
            text = t("db.update.status.up_to_date")
            badge_state = "up_to_date"
        elif status == "checking":
            text = t("db.update.status.checking")
            badge_state = "checking"
        elif status == "downloading":
            text = t("db.update.status.downloading")
            badge_state = "checking"
        elif status in ("network_error", "hash_mismatch", "invalid_data", "write_error"):
            text = t(f"db.update.status.{status}")
            badge_state = "error"
        else:
            text = t("db.update.status.idle")
            badge_state = "idle"

        self.db_status_label.setText(text)
        source_tip = t("db.update.tooltip.source").format(url=GITHUB_REPO_URL)
        self.db_status_label.setToolTip(f"{source_tip}\n{detail}" if detail else source_tip)
        if self.db_status_label.property("state") != badge_state:
            self.db_status_label.setProperty("state", badge_state)
            self.db_status_label.style().unpolish(self.db_status_label)
            self.db_status_label.style().polish(self.db_status_label)

    def shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        self._scan_generation += 1
        self._scan_done_event.wait(1.0)
        self._scan_in_progress = False
        self._update_done_event.wait(1.0)
        self._update_in_progress = False

    # --- Temizleme & Kapatma Aksiyonları ---
    def recommended_targets(self) -> list[ClassifiedProcess]:
        if self._last_summary is None:
            return []
        return [
            it
            for it in self._last_summary.items
            if it.classification == "unnecessary" and it.can_terminate
        ]

    def clean_recommended(self, *, ask_confirmation: bool = True) -> int:
        """Aktif AI müdahale moduna göre gereksiz (kapatılabilir) süreçleri temizler."""
        t = self.loc.t
        mode = self.intervention_mode()
        if mode == "never_close":
            self._feedback_message = t("ai.msg.never_close_hint")
            self._feedback_is_warning = True
            self._update_summary_text()
            return 0

        targets = self.recommended_targets()
        if not targets:
            self._feedback_message = t("ai.msg.none_recommended")
            self._feedback_is_warning = False
            self._update_summary_text()
            return 0

        total_mb = round(sum(max(0.0, it.memory_mb) for it in targets), 1)
        if mode == "ask_user" and ask_confirmation:
            preview_names = "\n".join(
                f"• {it.display_name} ({it.process_name}, {it.memory_mb:.1f} MB)"
                for it in targets[:10]
            )
            if len(targets) > 10:
                preview_names += f"\n• ... (+{len(targets) - 10})"
            reply = QMessageBox.question(
                self,
                t("ai.dialog.confirm_clean.title"),
                t("ai.dialog.confirm_clean.body").format(
                    count=len(targets),
                    mb=f"{total_mb:.1f}",
                    names=preview_names,
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return 0

        closed_count = 0
        failed_count = 0
        freed_mb = 0.0
        for item in targets:
            if item.classification == "untouchable" or not item.can_terminate:
                continue
            res = self.process_manager.terminate_process(
                item.pid,
                item.process_name,
                force=False,
                allow_protected=False,
            )
            if res.success:
                closed_count += 1
                freed_mb += max(0.0, item.memory_mb)
            else:
                failed_count += 1

        if failed_count > 0:
            self._feedback_message = t("ai.msg.cleaned_partial").format(
                count=closed_count,
                mb=f"{freed_mb:.1f}",
                failed=failed_count,
            )
            self._feedback_is_warning = True
        else:
            self._feedback_message = t("ai.msg.cleaned").format(
                count=closed_count,
                mb=f"{freed_mb:.1f}",
            )
            self._feedback_is_warning = False
        self._update_summary_text()
        self.refresh_analysis()
        return closed_count

    def end_selected_process(self) -> bool:
        item = self.selected_live_item()
        if item is None:
            return False
        t = self.loc.t
        if item.classification == "untouchable" or not item.can_terminate:
            self._feedback_message = t("ai.msg.untouchable_blocked").format(name=item.display_name)
            self._feedback_is_warning = True
            self._update_summary_text()
            return False

        res = self.process_manager.terminate_process(
            item.pid,
            item.process_name,
            force=False,
            allow_protected=False,
        )
        if not res.success:
            if res.message_key:
                self._feedback_message = t(res.message_key).format(**res.message_params)
            else:
                self._feedback_message = res.message
            self._feedback_is_warning = True
            self._update_summary_text()
            return False

        self._feedback_message = t("ai.msg.terminated").format(name=item.display_name, pid=item.pid)
        self._feedback_is_warning = False
        self._update_summary_text()
        self.refresh_analysis()
        return True

    # --- İç Tablo Yardımcıları ---
    def _apply_snapshot(self, snapshot: SystemSnapshot) -> None:
        self._last_snapshot_raw = snapshot
        lang = self.loc.current_language()
        self._last_summary = self.db.classify_snapshot(
            snapshot,
            settings_manager=self.settings,
            lang=lang,
        )
        self._update_cards()
        self._populate_table()
        self._update_summary_text()
        self._update_action_states()

    def _reclassify_last(self) -> None:
        raw = getattr(self, "_last_snapshot_raw", None)
        if isinstance(raw, SystemSnapshot):
            self._apply_snapshot(raw)

    def _class_label(self, cls_name: str) -> str:
        return self.loc.t(f"ai.class.{cls_name}")

    def _class_style(self, cls_name: str) -> tuple[QColor, QColor | None]:
        t = self._tokens
        if cls_name == "untouchable":
            return (
                QColor("#F87171" if t.is_dark else "#B91C1C"),
                QColor(239, 68, 68, 34 if t.is_dark else 24),
            )
        if cls_name == "essential":
            return (
                QColor("#60A5FA" if t.is_dark else "#1D4ED8"),
                QColor(59, 130, 246, 28 if t.is_dark else 20),
            )
        if cls_name == "unnecessary":
            acc = QColor(t.accent_primary)
            return (
                QColor(t.accent_link if t.is_dark else t.accent_primary),
                QColor(acc.red(), acc.green(), acc.blue(), 34 if t.is_dark else 24),
            )
        return (QColor(t.text_disabled), None)

    def _configure_table_columns(self) -> None:
        t = self.loc.t
        header = self.table.horizontalHeader()
        if self._view_mode == "live":
            self.table.setColumnCount(6)
            cols = (
                (t("ai.col.app"), Qt.AlignmentFlag.AlignLeft, QHeaderView.ResizeMode.Interactive, 200),
                (t("ai.col.pid"), Qt.AlignmentFlag.AlignRight, QHeaderView.ResizeMode.Fixed, 76),
                (t("ai.col.company"), Qt.AlignmentFlag.AlignLeft, QHeaderView.ResizeMode.Interactive, 155),
                (t("ai.col.classification"), Qt.AlignmentFlag.AlignLeft, QHeaderView.ResizeMode.Fixed, 155),
                (t("ai.col.memory"), Qt.AlignmentFlag.AlignRight, QHeaderView.ResizeMode.Fixed, 105),
                (t("ai.col.reason"), Qt.AlignmentFlag.AlignLeft, QHeaderView.ResizeMode.Stretch, 260),
            )
        elif self._view_mode == "history":
            self.table.setColumnCount(5)
            cols = (
                (t("ai.history.col.time"), Qt.AlignmentFlag.AlignLeft, QHeaderView.ResizeMode.Fixed, 145),
                (t("ai.history.col.trigger"), Qt.AlignmentFlag.AlignLeft, QHeaderView.ResizeMode.Fixed, 130),
                (t("ai.history.col.processes"), Qt.AlignmentFlag.AlignLeft, QHeaderView.ResizeMode.Stretch, 280),
                (t("ai.history.col.freed"), Qt.AlignmentFlag.AlignRight, QHeaderView.ResizeMode.Fixed, 110),
                (t("ai.history.col.status"), Qt.AlignmentFlag.AlignLeft, QHeaderView.ResizeMode.Fixed, 125),
            )
        else:
            self.table.setColumnCount(5)
            cols = (
                (t("ai.col.app"), Qt.AlignmentFlag.AlignLeft, QHeaderView.ResizeMode.Interactive, 195),
                (t("ai.col.process_names"), Qt.AlignmentFlag.AlignLeft, QHeaderView.ResizeMode.Interactive, 220),
                (t("ai.col.company"), Qt.AlignmentFlag.AlignLeft, QHeaderView.ResizeMode.Interactive, 150),
                (t("ai.col.classification"), Qt.AlignmentFlag.AlignLeft, QHeaderView.ResizeMode.Fixed, 155),
                (t("ai.col.reason"), Qt.AlignmentFlag.AlignLeft, QHeaderView.ResizeMode.Stretch, 260),
            )
        for col, (label, align, mode, width) in enumerate(cols):
            hi = QTableWidgetItem(label)
            hi.setTextAlignment(align | Qt.AlignmentFlag.AlignVCenter)
            self.table.setHorizontalHeaderItem(col, hi)
            header.setSectionResizeMode(col, mode)
            if mode != QHeaderView.ResizeMode.Stretch:
                self.table.setColumnWidth(col, width)

    def _populate_table(self) -> None:
        self.table.setSortingEnabled(False)
        if self._view_mode == "history":
            t = self.loc.t
            records = self._engine.interventions() if self._engine is not None else []
            self.table.setRowCount(len(records))
            for row, rec in enumerate(records):
                ts_text = datetime.fromtimestamp(rec.timestamp).strftime("%Y-%m-%d %H:%M:%S")
                time_cell = _SortableItem(ts_text, rec.timestamp)
                time_cell.setForeground(QBrush(QColor(self._tokens.text_secondary)))
                self.table.setItem(row, 0, time_cell)

                trig_text = t(f"ai.history.trigger.{rec.trigger}")
                trig_cell = _SortableItem(trig_text, rec.trigger)
                if rec.trigger == "oom_critical":
                    trig_cell.setForeground(QBrush(QColor("#F87171" if self._tokens.is_dark else "#B91C1C")))
                else:
                    trig_cell.setForeground(QBrush(QColor(self._tokens.accent_link if self._tokens.is_dark else self._tokens.accent_primary)))
                self.table.setItem(row, 1, trig_cell)

                procs_text = ", ".join(rec.closed_names) if rec.closed_names else "—"
                procs_cell = _SortableItem(procs_text, procs_text.lower())
                procs_cell.setToolTip(procs_text)
                self.table.setItem(row, 2, procs_cell)

                freed_cell = _SortableItem(f"{rec.freed_mb:.1f} MB", rec.freed_mb)
                freed_cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, 3, freed_cell)

                if rec.failed_count > 0:
                    st_text = t("ai.history.status.partial").format(failed=rec.failed_count)
                    st_color = "#FBBF24" if self._tokens.is_dark else "#92400E"
                else:
                    st_text = t("ai.history.status.ok")
                    st_color = self._tokens.text_primary
                st_cell = _SortableItem(st_text, rec.failed_count)
                st_cell.setForeground(QBrush(QColor(st_color)))
                self.table.setItem(row, 4, st_cell)
            self.table.setSortingEnabled(True)
            self.table.sortItems(0, Qt.SortOrder.DescendingOrder)
            self._apply_filter()
            return
        if self._view_mode == "live":
            items = self._last_summary.items if self._last_summary is not None else []
            self.table.setRowCount(len(items))
            for row, it in enumerate(items):
                tip = f"{it.display_name} ({it.process_name})\n{it.reason}"
                app_cell = _SortableItem(it.display_name, it.display_name.lower())
                app_cell.setData(ENTRY_ROLE, it)
                app_cell.setToolTip(tip)
                self.table.setItem(row, 0, app_cell)

                pid_cell = _SortableItem(str(it.pid), it.pid)
                pid_cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                pid_cell.setForeground(QBrush(QColor(self._tokens.text_secondary)))
                pid_cell.setToolTip(tip)
                self.table.setItem(row, 1, pid_cell)

                co_cell = _SortableItem(it.company or "—", (0, it.company.lower()) if it.company else (1, ""))
                co_cell.setForeground(
                    QBrush(QColor(self._tokens.text_primary if it.company else self._tokens.text_disabled))
                )
                co_cell.setToolTip(tip)
                self.table.setItem(row, 2, co_cell)

                fg, bg = self._class_style(it.classification)
                cls_cell = _SortableItem(
                    self._class_label(it.classification),
                    (_CLASS_RANK.get(it.classification, 9), -it.memory_mb),
                )
                cls_cell.setForeground(QBrush(fg))
                if bg is not None:
                    cls_cell.setBackground(QBrush(bg))
                cls_cell.setToolTip(tip)
                self.table.setItem(row, 3, cls_cell)

                mem_cell = _SortableItem(f"{it.memory_mb:.1f} MB", it.memory_mb)
                mem_cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                mem_cell.setToolTip(tip)
                self.table.setItem(row, 4, mem_cell)

                rs_cell = _SortableItem(it.reason, it.reason.lower())
                rs_cell.setForeground(QBrush(QColor(self._tokens.text_secondary)))
                rs_cell.setToolTip(tip)
                self.table.setItem(row, 5, rs_cell)
        else:
            records = self.db.all_records()
            lang = self.loc.current_language()
            self.table.setRowCount(len(records))
            for row, rec in enumerate(records):
                names_str = ", ".join(rec.process_names)
                reason = rec.localized_reason(lang)
                tip = f"{rec.display_name}\n{names_str}\n{reason}"

                app_cell = _SortableItem(rec.display_name, rec.display_name.lower())
                app_cell.setData(ENTRY_ROLE, rec)
                app_cell.setToolTip(tip)
                self.table.setItem(row, 0, app_cell)

                pn_cell = _SortableItem(names_str, names_str.lower())
                pn_cell.setForeground(QBrush(QColor(self._tokens.text_secondary)))
                pn_cell.setToolTip(tip)
                self.table.setItem(row, 1, pn_cell)

                co_cell = _SortableItem(rec.company or "—", rec.company.lower())
                co_cell.setToolTip(tip)
                self.table.setItem(row, 2, co_cell)

                fg, bg = self._class_style(rec.classification)
                cls_cell = _SortableItem(
                    self._class_label(rec.classification),
                    (_CLASS_RANK.get(rec.classification, 9), rec.display_name.lower()),
                )
                cls_cell.setForeground(QBrush(fg))
                if bg is not None:
                    cls_cell.setBackground(QBrush(bg))
                cls_cell.setToolTip(tip)
                self.table.setItem(row, 3, cls_cell)

                rs_cell = _SortableItem(reason, reason.lower())
                rs_cell.setForeground(QBrush(QColor(self._tokens.text_secondary)))
                rs_cell.setToolTip(tip)
                self.table.setItem(row, 4, rs_cell)

        self.table.setSortingEnabled(True)
        self.table.sortItems(3, Qt.SortOrder.AscendingOrder)
        self._apply_filter()

    def _apply_filter(self) -> None:
        cat = self._category_filter
        needle = self._search_text
        for row in range(self.table.rowCount()):
            cell = self.table.item(row, 0)
            obj = cell.data(ENTRY_ROLE) if cell is not None else None
            if obj is None:
                self.table.setRowHidden(row, False)
                continue
            if isinstance(obj, ClassifiedProcess):
                cls_ok = (cat == "all") or (obj.classification == cat)
                hay = f"{obj.display_name} {obj.process_name} {obj.company} {obj.reason} {obj.pid}"
            elif isinstance(obj, AppRecord):
                cls_ok = (cat == "all") or (obj.classification == cat)
                hay = f"{obj.display_name} {' '.join(obj.process_names)} {obj.company} {obj.reason} {obj.reason_tr}"
            else:
                cls_ok, hay = True, ""
            txt_ok = (not needle) or (needle in _normalize_search(hay))
            self.table.setRowHidden(row, not (cls_ok and txt_ok))

    def _update_cards(self) -> None:
        t = self.loc.t
        if self._view_mode == "history":
            records = self._engine.interventions() if self._engine is not None else []
            if not records:
                self.status_label.setText(t("ai.history.empty"))
            else:
                freed = self._engine.total_freed_mb() if self._engine is not None else 0.0
                self.status_label.setText(
                    t("ai.reclaimed.badge").format(mb=f"{freed:.1f}", count=len(records))
                )
        elif self._view_mode == "catalog":
            recs = self.db.all_records()
            u_n = sum(1 for r in recs if r.classification == "untouchable")
            e_n = sum(1 for r in recs if r.classification == "essential")
            x_n = sum(1 for r in recs if r.classification == "unnecessary")
            self._cards["all"].count_label.setText(str(len(recs)))
            self._cards["untouchable"].count_label.setText(str(u_n))
            self._cards["essential"].count_label.setText(str(e_n))
            self._cards["unnecessary"].count_label.setText(str(x_n))
            self._cards["unnecessary"].sub_label.setVisible(False)
            return

        s = self._last_summary
        if s is None:
            for c in self._cards.values():
                c.count_label.setText("0")
            self._cards["unnecessary"].sub_label.setVisible(False)
            return
        self._cards["all"].count_label.setText(str(len(s.items)))
        self._cards["untouchable"].count_label.setText(str(s.untouchable_count))
        self._cards["essential"].count_label.setText(str(s.essential_count))
        self._cards["unnecessary"].count_label.setText(str(s.unnecessary_count))
        self._cards["unnecessary"].sub_label.setText(
            t("ai.card.reclaimable").format(mb=f"{s.reclaimable_ram_mb:.1f}")
        )
        self._cards["unnecessary"].sub_label.setVisible(True)

    def _update_mode_badge(self) -> None:
        t = self.loc.t
        mode = self.intervention_mode()
        self.mode_badge.setText(f"{t('ai.mode.label')}: {t(f'ai.mode.{mode}')}")

    def _update_summary_text(self) -> None:
        self._update_cards()
        if self._feedback_message:
            self.status_label.setText(self._feedback_message)
            color = (
                ("#FBBF24" if self._tokens.is_dark else "#92400E")
                if self._feedback_is_warning
                else self._tokens.text_secondary
            )
            self.status_label.setStyleSheet(f"color: {color};")
            return

        t = self.loc.t
        if self._view_mode == "history":
            records = self._engine.interventions() if self._engine is not None else []
            if not records:
                self.status_label.setText(t("ai.history.empty"))
            else:
                freed = self._engine.total_freed_mb() if self._engine is not None else 0.0
                self.status_label.setText(
                    t("ai.reclaimed.badge").format(mb=f"{freed:.1f}", count=len(records))
                )
        elif self._view_mode == "catalog":
            recs = self.db.all_records()
            self.status_label.setText(
                t("ai.summary.catalog").format(
                    total=len(recs),
                    untouchable=sum(1 for r in recs if r.classification == "untouchable"),
                    essential=sum(1 for r in recs if r.classification == "essential"),
                    unnecessary=sum(1 for r in recs if r.classification == "unnecessary"),
                )
            )
        elif self._last_summary is not None:
            s = self._last_summary
            self.status_label.setText(
                t("ai.summary").format(
                    total=len(s.items),
                    untouchable=s.untouchable_count,
                    essential=s.essential_count,
                    unnecessary=s.unnecessary_count,
                    mb=f"{s.reclaimable_ram_mb:.1f}",
                )
            )
        else:
            self.status_label.setText("")
        self.status_label.setStyleSheet(f"color: {self._tokens.text_secondary};")

    def _update_action_states(self) -> None:
        item = self.selected_live_item()
        can_end = item is not None and item.can_terminate and item.classification != "untouchable"
        self.end_selected_btn.setEnabled(can_end)
        self.clean_btn.setEnabled(self._view_mode == "live" and self.intervention_mode() != "never_close")
        self._refresh_cmd_icons()

    def _show_context_menu(self, pos: QPoint) -> None:
        index = self.table.indexAt(pos)
        if index.isValid():
            self.table.selectRow(index.row())
        menu = QMenu(self)
        t = self.loc.t
        item = self.selected_live_item()
        can_end = item is not None and item.can_terminate and item.classification != "untouchable"
        act_end = menu.addAction(t("ai.action.end_selected"))
        act_end.setEnabled(can_end)
        act_end.setIcon(
            make_icon("stop", color=self._tokens.text_primary if can_end else self._tokens.text_disabled, size=16)
        )
        act_end.triggered.connect(self.end_selected_process)
        menu.addSeparator()
        act_ref = menu.addAction(t("ai.action.refresh"))
        act_ref.setIcon(make_icon("sync", color=self._tokens.text_primary, size=16))
        act_ref.triggered.connect(self._on_manual_refresh)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _refresh_cmd_icons(self) -> None:
        for btn in self._cmd_buttons:
            iname = btn.property("icon_name")
            if iname:
                c = self._tokens.text_primary if btn.isEnabled() else self._tokens.text_disabled
                btn.setIcon(make_icon(str(iname), color=c, size=16))

    # --- Tema & Lokalizasyon ---
    def retranslate_ui(self, loc: LocalizationManager | None = None) -> None:
        if loc is not None:
            self.loc = loc
        t = self.loc.t
        self.title_label.setText(t("ai.title"))
        self.clean_btn.setText(t("ai.action.clean_recommended"))
        self.end_selected_btn.setText(t("ai.action.end_selected"))
        self.update_db_btn.setText(t("ai.action.update_db"))
        self.refresh_btn.setText(t("ai.action.refresh"))
        self.live_mode_btn.setText(t("ai.view.live"))
        self.catalog_mode_btn.setText(t("ai.view.catalog"))
        self.history_mode_btn.setText(t("ai.view.history"))
        self._update_reclaimed_badge()
        self._cards["all"].title_label.setText(t("ai.filter.all"))
        self._cards["untouchable"].title_label.setText(t("ai.class.untouchable"))
        self._cards["essential"].title_label.setText(t("ai.class.essential"))
        self._cards["unnecessary"].title_label.setText(t("ai.class.unnecessary"))
        if self._db_missing_retry_error:
            self._feedback_message = t("db.update.msg.download_failed_retry")
            self._feedback_is_warning = True
        elif self._update_in_progress and self._update_was_missing:
            self._feedback_message = t("db.update.msg.downloading")
            self._feedback_is_warning = False
        self._update_mode_badge()
        self._refresh_db_status_badge()
        self._configure_table_columns()
        self._reclassify_last() if self._last_summary is not None else self._populate_table()
        self._update_summary_text()
        self._update_action_states()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self._refresh_cmd_icons()
        self._refresh_db_status_badge()
        self._populate_table()
        self._update_summary_text()
