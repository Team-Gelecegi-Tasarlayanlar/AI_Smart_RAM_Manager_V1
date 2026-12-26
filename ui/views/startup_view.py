"""Kalıp A: Başlangıç Uygulamaları görünümü (`ui/views/startup_view.py`).

`core/startup_manager.py` servisini `task-manager-design-skill` Kalıp A (Tablo
Görünümü) kurallarıyla bağlar:
- Üst başlık çubuğundaki arama kutusuyla anlık filtreleme (Ad, Yayımcı, Komut)
- Dinamik komut çubuğu: Etkinleştir / Devre Dışı Bırak, Dosya Konumunu Aç, Yenile
- Sabit (sticky) başlıklı, sıralanabilir, `30px` kompakt satırlı ve tooltip'li tablo
- Komut çubuğuyla birebir eşleşen sağ tık bağlam menüsü (`QMenu`)
- Saf siyah (Koyu) / saf beyaz (Açık) tema ve aktif `accent_color` desteği
"""

from __future__ import annotations

import os
import platform
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QFileInfo, QObject, QPoint, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileIconProvider,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.startup_manager import StartupItem, StartupManager
from services.localization_service import LocalizationManager
from ui.theme.icons import make_icon
from ui.theme.tokens import DARK_TOKENS, ThemeTokens
from ui.widgets.common import make_command_btn as _make_command_btn

ITEM_ROLE = Qt.ItemDataRole.UserRole
SORT_ROLE = Qt.ItemDataRole.UserRole + 1

_IMPACT_RANK = {
    "high": 3,
    "medium": 2,
    "low": 1,
    "none": 0,
}

FileLauncher = Callable[[list[str]], object]


def _default_file_launcher(cmd: list[str]) -> None:
    subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=(platform.system() != "Windows"),
    )


def open_file_location(
    path: str,
    *,
    os_name: str | None = None,
    launcher: FileLauncher | None = None,
) -> tuple[bool, str]:
    """Hedef dosyayı işletim sisteminin dosya yöneticisinde seçili olarak açar."""
    cleaned = (path or "").strip()
    if not cleaned:
        return (False, "")

    target = Path(cleaned)
    if not target.exists():
        return (False, "")

    target_os = (os_name or platform.system()).strip().lower()
    run_cmd = launcher if launcher is not None else _default_file_launcher

    try:
        if target_os == "windows":
            norm = os.path.normpath(str(target))
            run_cmd(["explorer", "/select,", norm])
            return (True, norm)

        if target_os == "linux":
            uri = target.resolve().as_uri()
            if launcher is not None:
                run_cmd(["xdg-open", str(target.parent)])
                return (True, str(target.parent))
            try:
                proc = subprocess.Popen(
                    [
                        "dbus-send",
                        "--session",
                        "--dest=org.freedesktop.FileManager1",
                        "--type=method_call",
                        "/org/freedesktop/FileManager1",
                        "org.freedesktop.FileManager1.ShowItems",
                        f"array:string:{uri}",
                        "string:",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                )
                if proc.poll() in (None, 0):
                    return (True, str(target))
            except OSError:
                pass
            run_cmd(["xdg-open", str(target.parent)])
            return (True, str(target.parent))

        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.parent)))
        return (True, str(target.parent))
    except Exception as exc:
        return (False, str(exc))


class _SortableTableItem(QTableWidgetItem):
    """`SORT_ROLE` anahtarına göre mantıksal sıralama yapan tablo hücresi."""

    def __init__(self, text: str = "", sort_key: object = None) -> None:
        super().__init__(text)
        if sort_key is not None:
            self.setData(SORT_ROLE, sort_key)

    def __lt__(self, other: QTableWidgetItem) -> bool:
        my_key = self.data(SORT_ROLE)
        other_key = other.data(SORT_ROLE)
        if my_key is not None and other_key is not None:
            try:
                return my_key < other_key
            except TypeError:
                return str(my_key) < str(other_key)
        return self.text().lower() < other.text().lower()


class _StartupScanSignals(QObject):
    finished = Signal(int, object)
    failed = Signal(int, str)


class StartupAppsView(QWidget):
    """Kalıp A: Gerçek `StartupManager` verisiyle çalışan Başlangıç Uygulamaları ekranı."""

    COL_NAME = 0
    COL_PUBLISHER = 1
    COL_STATUS = 2
    COL_IMPACT = 3

    def __init__(
        self,
        startup_manager: StartupManager | None = None,
        localization: LocalizationManager | None = None,
        parent: QWidget | None = None,
        *,
        file_launcher: FileLauncher | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ContentPage")
        self.manager = startup_manager if startup_manager is not None else StartupManager()
        self.loc = localization if localization is not None else LocalizationManager(parent=self)
        self._file_launcher = file_launcher
        self._tokens: ThemeTokens = DARK_TOKENS
        self._icon_provider: QFileIconProvider | None = None
        self._icon_cache: dict[str, QIcon] = {}
        self._icon_miss_cache: set[str] = set()
        self._pending_icon_refs: list[tuple[str, str]] = []
        self._icon_timer = QTimer(self)
        self._icon_timer.setSingleShot(True)
        self._icon_timer.setInterval(12)
        self._icon_timer.timeout.connect(self._process_icon_batch)
        self._items: list[StartupItem] = []
        self._filter_text: str = ""
        self._feedback_message: str = ""
        self._feedback_is_warning: bool = False
        self._cmd_buttons: list[QToolButton] = []

        # Arka plan ve tembel tarama durumu
        self._scan_signals = _StartupScanSignals(self)
        self._scan_signals.finished.connect(
            self._on_scan_finished, Qt.ConnectionType.QueuedConnection
        )
        self._scan_signals.failed.connect(
            self._on_scan_failed, Qt.ConnectionType.QueuedConnection
        )
        self._scan_done_event = threading.Event()
        self._scan_done_event.set()
        self._scan_in_progress: bool = False
        self._scan_generation: int = 0
        self._loaded_once: bool = False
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
        cmd_layout.addStretch(1)

        self.toggle_btn = _make_command_btn("", "ban", enabled=False)
        self.toggle_btn.clicked.connect(self.toggle_selected_item)
        cmd_layout.addWidget(self.toggle_btn)

        self.open_location_btn = _make_command_btn("", "folder", enabled=False)
        self.open_location_btn.clicked.connect(self.open_selected_location)
        cmd_layout.addWidget(self.open_location_btn)

        self.refresh_btn = _make_command_btn("", "sync", enabled=True)
        self.refresh_btn.clicked.connect(self.reload_items)
        cmd_layout.addWidget(self.refresh_btn)

        self._cmd_buttons = [self.toggle_btn, self.open_location_btn, self.refresh_btn]
        layout.addWidget(cmd_bar)

        # Özet / Geri bildirim satırı
        self.status_label = QLabel()
        self.status_label.setObjectName("MutedLabel")
        self.status_label.setStyleSheet("padding: 8px 24px 8px 24px;")
        layout.addWidget(self.status_label)

        # Kalıp A Veri Tablosu
        self.table = QTableWidget(0, 4, self)
        self.table.setObjectName("DataTable")
        for col in range(4):
            h_item = QTableWidgetItem("")
            h_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.table.setHorizontalHeaderItem(col, h_item)

        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(False)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setIconSize(QSize(16, 16))
        self.table.setSortingEnabled(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        header = self.table.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(self.COL_NAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.COL_PUBLISHER, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(self.COL_STATUS, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(self.COL_IMPACT, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(self.COL_PUBLISHER, 220)
        self.table.setColumnWidth(self.COL_STATUS, 125)
        self.table.setColumnWidth(self.COL_IMPACT, 150)

        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        layout.addWidget(self.table, 1)

        self.retranslate_ui(self.loc)
        self.apply_theme(DARK_TOKENS)

    # --- Dış API ---
    def selected_item(self) -> StartupItem | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        name_cell = self.table.item(row, self.COL_NAME)
        if name_cell is None:
            return None
        data = name_cell.data(ITEM_ROLE)
        return data if isinstance(data, StartupItem) else None

    def _resolve_openable_path(self, item: StartupItem | None) -> str:
        if item is None:
            return ""
        for candidate in (item.executable_path, item.file_path):
            if candidate:
                try:
                    if Path(candidate).exists():
                        return candidate
                except OSError:
                    continue
        return ""

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._shutting_down and not self._loaded_once and not self._scan_in_progress:
            self.reload_items()

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)

    def shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        self._scan_generation += 1
        self._icon_timer.stop()
        self._pending_icon_refs.clear()
        self._scan_done_event.wait(1.0)
        self._scan_in_progress = False

    def reload_items(self, *, synchronous: bool = False) -> None:
        """Başlangıç öğelerini `StartupManager` üzerinden arka planda (veya senkron) tarar."""
        if self._shutting_down:
            return
        self._feedback_message = ""
        self._feedback_is_warning = False

        if synchronous:
            self._loaded_once = True
            items = self.manager.list_startup_items()
            self._apply_scanned_items(items)
            return

        if self._scan_in_progress:
            return
        self._scan_in_progress = True
        self._scan_done_event.clear()
        self._loaded_once = True
        gen = self._scan_generation
        self.refresh_btn.setEnabled(False)
        self._refresh_cmd_icons()
        if not self._items:
            self.status_label.setText(self.loc.t("startup.loading"))
        threading.Thread(
            target=self._run_scan_worker,
            args=(gen,),
            name="StartupScanWorker",
            daemon=True,
        ).start()

    def _run_scan_worker(self, generation: int) -> None:
        try:
            items = self.manager.list_startup_items()
        except Exception as exc:
            self._scan_done_event.set()
            try:
                self._scan_signals.failed.emit(generation, str(exc))
            except RuntimeError:
                pass
            return
        self._scan_done_event.set()
        try:
            self._scan_signals.finished.emit(generation, items)
        except RuntimeError:
            pass

    def _on_scan_finished(self, generation: int, items: object) -> None:
        if generation != self._scan_generation or self._shutting_down:
            return
        self._scan_in_progress = False
        self.refresh_btn.setEnabled(True)
        self._refresh_cmd_icons()
        if isinstance(items, list):
            self._apply_scanned_items(items)

    def _on_scan_failed(self, generation: int, message: str) -> None:
        if generation != self._scan_generation or self._shutting_down:
            return
        self._scan_in_progress = False
        self.refresh_btn.setEnabled(True)
        self._refresh_cmd_icons()
        self._feedback_message = message
        self._feedback_is_warning = True
        self._update_summary_label()

    def _apply_scanned_items(self, items: list[StartupItem]) -> None:
        selected = self.selected_item()
        prev_id = selected.id if selected is not None else None
        self._items = list(items)
        self._populate_table(preserve_id=prev_id)
        self._schedule_missing_icons()
        self._update_summary_label()
        self._update_action_states()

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

    def set_filter_text(self, text: str) -> None:
        """Ad, yayımcı veya komut içinde anlık filtreleme uygular."""
        self._filter_text = (text or "").strip().lower()
        self._apply_filter()

    def toggle_selected_item(self) -> None:
        item = self.selected_item()
        if item is None:
            return

        result = self.manager.set_enabled(item, not item.enabled)
        if not result.success:
            if result.requires_admin:
                self._feedback_message = self.loc.t("startup.admin_required_hint")
            elif result.message_key:
                self._feedback_message = self.loc.t(result.message_key).format(**result.message_params)
            else:
                self._feedback_message = result.message
            self._feedback_is_warning = True
            self._update_summary_label()
            return

        if result.message_key:
            self._feedback_message = self.loc.t(result.message_key).format(**result.message_params)
        else:
            self._feedback_message = result.message
        self._feedback_is_warning = False
        row = self._find_row_by_id(item.id)
        if row >= 0:
            self._update_row_cells(row, item)
        self._update_summary_label()
        self._update_action_states()

    def open_selected_location(self) -> bool:
        item = self.selected_item()
        path = self._resolve_openable_path(item)
        if not path:
            self._feedback_message = self.loc.t("startup.no_file_location")
            self._feedback_is_warning = True
            self._update_summary_label()
            return False

        ok, detail = open_file_location(path, launcher=self._file_launcher)
        if not ok:
            self._feedback_message = detail or self.loc.t("startup.no_file_location")
            self._feedback_is_warning = True
            self._update_summary_label()
            return False
        self._feedback_message = ""
        self._feedback_is_warning = False
        self._update_summary_label()
        return True

    def build_context_menu(self, item: StartupItem | None) -> QMenu:
        """Komut çubuğuyla birebir eşleşen sağ tık bağlam menüsünü oluşturur."""
        menu = QMenu(self)
        t = self.loc.t

        if item is not None and not item.enabled:
            toggle_text = t("startup.enable")
            toggle_icon_name = "whitelist"
        else:
            toggle_text = t("startup.disable")
            toggle_icon_name = "ban"

        toggle_action = menu.addAction(toggle_text)
        toggle_action.setEnabled(item is not None)
        toggle_action.setIcon(
            make_icon(
                toggle_icon_name,
                color=self._tokens.text_primary if item is not None else self._tokens.text_disabled,
                size=16,
            )
        )
        toggle_action.triggered.connect(self.toggle_selected_item)

        has_location = bool(self._resolve_openable_path(item))
        open_action = menu.addAction(t("startup.open_location"))
        open_action.setEnabled(has_location)
        open_action.setIcon(
            make_icon(
                "folder",
                color=self._tokens.text_primary if has_location else self._tokens.text_disabled,
                size=16,
            )
        )
        open_action.triggered.connect(self.open_selected_location)

        menu.addSeparator()

        refresh_action = menu.addAction(t("startup.refresh"))
        refresh_action.setIcon(make_icon("sync", color=self._tokens.text_primary, size=16))
        refresh_action.triggered.connect(self.reload_items)
        return menu

    # --- İç Yardımcılar ---
    def _fallback_app_icon(self) -> QIcon:
        return make_icon("app_generic", color=self._tokens.text_secondary, size=16)

    def _resolve_item_icon(self, item: StartupItem, *, allow_provider: bool = False) -> QIcon:
        icon_ref = item.icon or item.executable_path or item.file_path
        if not icon_ref:
            return self._fallback_app_icon()

        cached = self._icon_cache.get(icon_ref)
        if cached is not None:
            return cached
        if icon_ref in self._icon_miss_cache:
            return self._fallback_app_icon()
        if not allow_provider:
            return self._fallback_app_icon()

        icon = QIcon()
        try:
            p = Path(icon_ref)
            if p.is_file():
                if p.suffix.lower() in (".png", ".ico", ".jpg", ".jpeg", ".bmp", ".svg"):
                    icon = QIcon(str(p))
                if icon.isNull():
                    if self._icon_provider is None:
                        self._icon_provider = QFileIconProvider()
                    icon = self._icon_provider.icon(QFileInfo(str(p)))
        except Exception:
            icon = QIcon()

        if icon.isNull() and platform.system().lower() == "linux" and item.icon:
            try:
                icon = QIcon.fromTheme(item.icon)
            except Exception:
                icon = QIcon()

        if icon.isNull():
            self._icon_miss_cache.add(icon_ref)
            return self._fallback_app_icon()

        self._icon_cache[icon_ref] = icon
        return icon

    def _schedule_missing_icons(self) -> None:
        if self._shutting_down:
            return
        queued = {item_id for item_id, _ref in self._pending_icon_refs}
        for item in self._items:
            ref = item.icon or item.executable_path or item.file_path
            if not ref or ref in self._icon_cache or ref in self._icon_miss_cache or item.id in queued:
                continue
            self._pending_icon_refs.append((item.id, ref))
        if self._pending_icon_refs and not self._icon_timer.isActive():
            self._icon_timer.start()

    def _process_icon_batch(self) -> None:
        if self._shutting_down or not self._pending_icon_refs:
            return
        by_id = {it.id: it for it in self._items}
        batch = self._pending_icon_refs[:6]
        del self._pending_icon_refs[:6]
        for item_id, _ref in batch:
            item = by_id.get(item_id)
            if item is None:
                continue
            icon = self._resolve_item_icon(item, allow_provider=True)
            row = self._find_row_by_id(item_id)
            if row >= 0:
                cell = self.table.item(row, self.COL_NAME)
                if cell is not None:
                    cell.setIcon(icon)
        if self._pending_icon_refs and not self._shutting_down:
            self._icon_timer.start()

    def _build_tooltip(self, item: StartupItem) -> str:
        t = self.loc.t
        lines = [item.name]
        if item.publisher:
            lines.append(item.publisher)
        lines.append(f"{t('startup.tooltip.source')}: {item.source}")
        cmd_display = item.executable_path or item.command or item.file_path
        if cmd_display:
            lines.append(f"{t('startup.tooltip.command')}: {cmd_display}")
        if item.command and item.executable_path and item.command != item.executable_path:
            lines.append(item.command)
        return "\n".join(lines)

    def _impact_style(self, impact: str) -> tuple[QColor, QColor | None]:
        """`(metin_rengi, opsiyonel_arka_plan_tint)` döner; saf siyah/beyaz uyumludur."""
        t = self._tokens
        if impact == "high":
            fg = QColor("#F87171" if t.is_dark else "#B91C1C")
            bg = QColor(239, 68, 68, 36 if t.is_dark else 26)
            return (fg, bg)
        if impact == "medium":
            fg = QColor("#FBBF24" if t.is_dark else "#92400E")
            bg = QColor(245, 158, 11, 32 if t.is_dark else 24)
            return (fg, bg)
        if impact == "low":
            accent = QColor(t.accent_primary)
            fg = QColor(t.accent_link if t.is_dark else t.accent_primary)
            bg = QColor(accent.red(), accent.green(), accent.blue(), 32 if t.is_dark else 24)
            return (fg, bg)
        return (QColor(t.text_disabled), None)

    def _status_text(self, enabled: bool) -> str:
        return self.loc.t("startup.status.enabled" if enabled else "startup.status.disabled")

    def _impact_text(self, impact: str) -> str:
        key = impact if impact in _IMPACT_RANK else "none"
        return self.loc.t(f"startup.impact.{key}")

    def _update_row_cells(self, row: int, item: StartupItem) -> None:
        tooltip = self._build_tooltip(item)

        name_item = self.table.item(row, self.COL_NAME)
        if name_item is None:
            name_item = _SortableTableItem()
            self.table.setItem(row, self.COL_NAME, name_item)
        name_item.setText(item.name)
        name_item.setData(ITEM_ROLE, item)
        name_item.setData(SORT_ROLE, item.name.lower())
        name_item.setIcon(self._resolve_item_icon(item))
        name_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        name_item.setToolTip(tooltip)

        pub_item = self.table.item(row, self.COL_PUBLISHER)
        if pub_item is None:
            pub_item = _SortableTableItem()
            self.table.setItem(row, self.COL_PUBLISHER, pub_item)
        pub_text = item.publisher or "—"
        pub_sort = (0, item.publisher.lower()) if item.publisher else (1, "")
        pub_item.setText(pub_text)
        pub_item.setData(SORT_ROLE, pub_sort)
        pub_item.setForeground(
            QBrush(QColor(self._tokens.text_primary if item.publisher else self._tokens.text_disabled))
        )
        pub_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        pub_item.setToolTip(tooltip)

        status_item = self.table.item(row, self.COL_STATUS)
        if status_item is None:
            status_item = _SortableTableItem()
            self.table.setItem(row, self.COL_STATUS, status_item)
        status_item.setText(self._status_text(item.enabled))
        status_item.setData(SORT_ROLE, (0 if item.enabled else 1, item.name.lower()))
        status_item.setForeground(
            QBrush(QColor(self._tokens.text_primary if item.enabled else self._tokens.text_secondary))
        )
        status_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        status_item.setToolTip(tooltip)

        impact_item = self.table.item(row, self.COL_IMPACT)
        if impact_item is None:
            impact_item = _SortableTableItem()
            self.table.setItem(row, self.COL_IMPACT, impact_item)
        impact_item.setText(self._impact_text(item.impact))
        impact_item.setData(SORT_ROLE, (_IMPACT_RANK.get(item.impact, 0), item.name.lower()))
        fg, bg = self._impact_style(item.impact)
        impact_item.setForeground(QBrush(fg))
        impact_item.setBackground(QBrush(bg) if bg is not None else QBrush(Qt.BrushStyle.NoBrush))
        impact_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        impact_item.setToolTip(tooltip)

    def _populate_table(self, *, preserve_id: str | None = None) -> None:
        header = self.table.horizontalHeader()
        sort_col = header.sortIndicatorSection()
        sort_order = header.sortIndicatorOrder()

        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self._items))
        for row, item in enumerate(self._items):
            self._update_row_cells(row, item)
        self.table.setSortingEnabled(True)

        if 0 <= sort_col < self.table.columnCount():
            self.table.sortItems(sort_col, sort_order)

        self._apply_filter()

        if preserve_id is not None:
            target_row = self._find_row_by_id(preserve_id)
            if target_row >= 0 and not self.table.isRowHidden(target_row):
                self.table.selectRow(target_row)

    def _find_row_by_id(self, item_id: str) -> int:
        for row in range(self.table.rowCount()):
            cell = self.table.item(row, self.COL_NAME)
            data = cell.data(ITEM_ROLE) if cell is not None else None
            if isinstance(data, StartupItem) and data.id == item_id:
                return row
        return -1

    def _apply_filter(self) -> None:
        needle = self._filter_text
        for row in range(self.table.rowCount()):
            cell = self.table.item(row, self.COL_NAME)
            item = cell.data(ITEM_ROLE) if cell is not None else None
            if not needle or not isinstance(item, StartupItem):
                self.table.setRowHidden(row, False)
                continue
            haystack = " ".join(
                part.lower()
                for part in (item.name, item.publisher, item.command, item.executable_path)
                if part
            )
            self.table.setRowHidden(row, needle not in haystack)

    def _update_summary_label(self) -> None:
        if self._feedback_message:
            self.status_label.setText(self._feedback_message)
            color = (
                ("#FBBF24" if self._tokens.is_dark else "#92400E")
                if self._feedback_is_warning
                else self._tokens.text_secondary
            )
            self.status_label.setStyleSheet(f"padding: 8px 24px 8px 24px; color: {color};")
            return

        total = len(self._items)
        if total == 0:
            self.status_label.setText(self.loc.t("startup.empty"))
        else:
            enabled_count = sum(1 for it in self._items if it.enabled)
            disabled_count = total - enabled_count
            self.status_label.setText(
                self.loc.t("startup.summary").format(
                    total=total,
                    enabled=enabled_count,
                    disabled=disabled_count,
                )
            )
        self.status_label.setStyleSheet(
            f"padding: 8px 24px 8px 24px; color: {self._tokens.text_secondary};"
        )

    def _update_action_states(self) -> None:
        item = self.selected_item()
        has_sel = item is not None
        self.toggle_btn.setEnabled(has_sel)
        if item is not None and not item.enabled:
            self.toggle_btn.setText(self.loc.t("startup.enable"))
            self.toggle_btn.setProperty("icon_name", "whitelist")
        else:
            self.toggle_btn.setText(self.loc.t("startup.disable"))
            self.toggle_btn.setProperty("icon_name", "ban")

        self.open_location_btn.setEnabled(bool(self._resolve_openable_path(item)))
        self._refresh_cmd_icons()

    def _on_selection_changed(self) -> None:
        self._update_action_states()

    def _show_context_menu(self, pos: QPoint) -> None:
        index = self.table.indexAt(pos)
        if index.isValid():
            self.table.selectRow(index.row())
        menu = self.build_context_menu(self.selected_item())
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _refresh_cmd_icons(self) -> None:
        for btn in self._cmd_buttons:
            icon_name = btn.property("icon_name")
            if icon_name:
                color = self._tokens.text_primary if btn.isEnabled() else self._tokens.text_disabled
                btn.setIcon(make_icon(str(icon_name), color=color, size=16))

    # --- Tema & Lokalizasyon ---
    def retranslate_ui(self, loc: LocalizationManager | None = None) -> None:
        if loc is not None:
            self.loc = loc
        t = self.loc.t
        self.title_label.setText(t("startup.title"))
        self.open_location_btn.setText(t("startup.open_location"))
        self.refresh_btn.setText(t("startup.refresh"))

        header_keys = (
            "startup.col.name",
            "startup.col.publisher",
            "startup.col.status",
            "startup.col.impact",
        )
        for col, key in enumerate(header_keys):
            h_item = self.table.horizontalHeaderItem(col)
            if h_item is not None:
                h_item.setText(t(key))

        for row in range(self.table.rowCount()):
            cell = self.table.item(row, self.COL_NAME)
            data = cell.data(ITEM_ROLE) if cell is not None else None
            if isinstance(data, StartupItem):
                self._update_row_cells(row, data)

        self._update_summary_label()
        self._update_action_states()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self._refresh_cmd_icons()
        for row in range(self.table.rowCount()):
            cell = self.table.item(row, self.COL_NAME)
            data = cell.data(ITEM_ROLE) if cell is not None else None
            if isinstance(data, StartupItem):
                self._update_row_cells(row, data)
        self._update_summary_label()
