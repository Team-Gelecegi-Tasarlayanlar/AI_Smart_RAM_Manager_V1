"""Kalıp B: İki panelli canlı grafik ve telemetri görünümü (`ui/views/performance_view.py`).

`task-manager-design-skill` Kalıp B ve Windows 11 Görev Yöneticisi Performans
sekmesi düzenini saf siyah (Koyu) / saf beyaz (Açık) yüzeylerle uygular:
- Üst komut çubuğu: `Performans` başlığı + yerel Çalıştır penceresini açan `Yeni görev çalıştır` butonu.
- Sol kaynak listesi (`~204px`, dikey kaydırılabilir): `56×36px` keskin köşeli (`0px`) mini grafikli
  CPU, Bellek, Diskler, Ağ bağdaştırıcıları ve GPU kartları.
- Sağ detay paneli (dikey kaydırılabilir): Seçili kaynağın canlı grafikleri (`LiveGraphWidget`),
  Bellek Bileşimi çubuğu (`MemoryCompositionBar`), GPU 2×2 alt motor grafikleri + 2 tam genişlikli
  bellek grafiği ve 2 sütunlu büyük metrik / teknik bilgi tabloları.
"""

from __future__ import annotations

import platform
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QScrollArea,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.performance_monitor import (
    CpuTelemetry,
    DiskTelemetry,
    GpuTelemetry,
    MemoryTelemetry,
    NetworkTelemetry,
    PerformanceMonitor,
    PerformanceSnapshot,
    format_net_bitrate,
    format_throughput_bytes,
    format_uptime,
)
from core.process_manager import ProcessManager
from services.localization_service import LocalizationManager
from services.settings_service import SettingsManager
from ui.theme.icons import make_icon
from ui.theme.tokens import DARK_TOKENS, ThemeTokens
from ui.widgets.common import make_command_btn as _make_command_btn
from ui.widgets.live_graph import LiveGraphWidget, MemoryCompositionBar

# Kaynak renkleri (Görev Yöneticisi tutarlı renk kodlaması)
COLOR_CPU = "#117DBB"
COLOR_MEMORY = "#8B12AE"
COLOR_DISK = "#4CC24E"
COLOR_NETWORK = "#C75050"
COLOR_GPU = "#2B88D8"


class _SampleSignals(QObject):
    finished = Signal(int, object)


class _ResourceCard(QFrame):
    """Sol panelde tıklanabilir `56×36px` mini canlı grafikli kaynak seçici kartı."""

    clicked = Signal(str)

    def __init__(self, resource_id: str, line_color: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.resource_id = resource_id
        self.setObjectName("ResourceSelectorItem")
        self.setProperty("active", "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        row = QHBoxLayout(self)
        row.setContentsMargins(8, 7, 8, 7)
        row.setSpacing(10)

        self.spark = LiveGraphWidget(
            line_color=line_color,
            compact=True,
            max_value=100.0,
            parent=self,
        )
        self.spark.set_active_border(False)
        row.addWidget(self.spark)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)
        self.title_label = QLabel("")
        self.title_label.setObjectName("CardTitle")
        self.sub1_label = QLabel("")
        self.sub1_label.setObjectName("MutedLabel")
        self.sub2_label = QLabel("")
        self.sub2_label.setObjectName("MutedLabel")
        self.sub2_label.setVisible(False)
        text_col.addWidget(self.title_label)
        text_col.addWidget(self.sub1_label)
        text_col.addWidget(self.sub2_label)
        row.addLayout(text_col, 1)

    def set_active(self, active: bool) -> None:
        prop = "true" if active else "false"
        if self.property("active") != prop:
            self.setProperty("active", prop)
            self.style().unpolish(self)
            self.style().polish(self)
        self.spark.set_active_border(active)

    def set_texts(self, title: str, sub1: str, sub2: str = "") -> None:
        self.title_label.setText(title)
        self.sub1_label.setText(sub1)
        self.sub2_label.setText(sub2)
        self.sub2_label.setVisible(bool(sub2))

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self.spark.apply_theme(tokens)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.resource_id)
        super().mousePressEvent(event)


def _make_metric_cell(caption: str) -> tuple[QWidget, QLabel, QLabel]:
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 2, 16, 6)
    lay.setSpacing(1)
    cap = QLabel(caption)
    cap.setObjectName("PerfMetricCaption")
    val = QLabel("—")
    val.setObjectName("PerfMetricValue")
    lay.addWidget(cap)
    lay.addWidget(val)
    return (box, cap, val)


def _build_bottom_section() -> tuple[QGridLayout, QGridLayout, QWidget]:
    wrap = QWidget()
    outer = QHBoxLayout(wrap)
    outer.setContentsMargins(0, 12, 0, 8)
    outer.setSpacing(28)

    left_grid = QGridLayout()
    left_grid.setContentsMargins(0, 0, 0, 0)
    left_grid.setHorizontalSpacing(18)
    left_grid.setVerticalSpacing(6)
    outer.addLayout(left_grid, 3)

    right_grid = QGridLayout()
    right_grid.setContentsMargins(0, 0, 0, 0)
    right_grid.setHorizontalSpacing(14)
    right_grid.setVerticalSpacing(4)
    outer.addLayout(right_grid, 2)
    outer.addStretch(0)
    return (left_grid, right_grid, wrap)


def _add_spec_row(grid: QGridLayout, row: int, key_text: str) -> tuple[QLabel, QLabel]:
    k_lbl = QLabel(key_text)
    k_lbl.setObjectName("PerfSpecKey")
    v_lbl = QLabel("—")
    v_lbl.setObjectName("PerfSpecValue")
    v_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    grid.addWidget(k_lbl, row, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    grid.addWidget(v_lbl, row, 1, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    return (k_lbl, v_lbl)


class PerformanceView(QWidget):
    """Kalıp B: Canlı grafikli ve çok kaynaklı Performans & AI ekranı."""

    def __init__(
        self,
        localization: LocalizationManager | None = None,
        settings_manager: SettingsManager | None = None,
        *,
        performance_monitor: PerformanceMonitor | None = None,
        process_manager: ProcessManager | None = None,
        os_name: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ContentPage")
        self.loc = localization if localization is not None else LocalizationManager(parent=self)
        self.settings = settings_manager
        self.monitor = (
            performance_monitor if performance_monitor is not None else PerformanceMonitor()
        )
        self.process_manager = (
            process_manager if process_manager is not None else ProcessManager(settings_manager=self.settings)
        )
        self._os_lower = (os_name or platform.system()).strip().lower()
        self._tokens: ThemeTokens = DARK_TOKENS
        self._last_snapshot: PerformanceSnapshot | None = None
        self._selected_id: str = "cpu"
        self._resource_ids: list[str] = []
        self._cards: dict[str, _ResourceCard] = {}
        self._all_graphs: list[LiveGraphWidget] = []

        # Arka plan örnekleme durumu
        self._sample_signals = _SampleSignals(self)
        self._sample_signals.finished.connect(
            self._on_sample_finished,
            Qt.ConnectionType.QueuedConnection,
        )
        self._sample_done_event = threading.Event()
        self._sample_done_event.set()
        self._sample_in_progress: bool = False
        self._sample_generation: int = 0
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

        self.new_task_btn = _make_command_btn("", "plus", enabled=True)
        self.new_task_btn.clicked.connect(lambda _checked=False: self._open_system_run_dialog())
        cmd_layout.addWidget(self.new_task_btn)
        layout.addWidget(cmd_bar)

        # İki panelli gövde
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        # Sol kaynak seçici paneli (~204px)
        self.left_scroll = QScrollArea(self)
        self.left_scroll.setObjectName("PerfLeftScroll")
        self.left_scroll.setFixedWidth(204)
        self.left_scroll.setWidgetResizable(True)
        self.left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._left_content = QWidget(self.left_scroll)
        self._left_content.setObjectName("PerfLeftContent")
        self._left_layout = QVBoxLayout(self._left_content)
        self._left_layout.setContentsMargins(8, 10, 8, 10)
        self._left_layout.setSpacing(4)
        self._left_layout.addStretch(1)
        self.left_scroll.setWidget(self._left_content)
        body.addWidget(self.left_scroll)

        # Sağ detay paneli (kaydırılabilir)
        self.detail_scroll = QScrollArea(self)
        self.detail_scroll.setObjectName("PerfDetailScroll")
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        detail_container = QWidget(self.detail_scroll)
        detail_container.setObjectName("PerfDetailContent")
        detail_outer = QVBoxLayout(detail_container)
        detail_outer.setContentsMargins(24, 16, 24, 20)
        detail_outer.setSpacing(10)

        # Ortak kaynak üst başlığı (solda ad 22px, sağda model 14px)
        hdr_row = QHBoxLayout()
        hdr_row.setContentsMargins(0, 0, 0, 4)
        hdr_row.setSpacing(12)
        self.header_title_label = QLabel("CPU")
        self.header_title_label.setObjectName("PerfHeaderTitle")
        self.header_model_label = QLabel("—")
        self.header_model_label.setObjectName("PerfModelLabel")
        self.header_model_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        hdr_row.addWidget(self.header_title_label)
        hdr_row.addStretch(1)
        hdr_row.addWidget(self.header_model_label)
        detail_outer.addLayout(hdr_row)

        self.detail_stack = QStackedWidget(detail_container)
        self._page_cpu = self._build_cpu_page()
        self._page_memory = self._build_memory_page()
        self._page_disk = self._build_disk_page()
        self._page_network = self._build_network_page()
        self._page_gpu = self._build_gpu_page()

        self.detail_stack.addWidget(self._page_cpu)
        self.detail_stack.addWidget(self._page_memory)
        self.detail_stack.addWidget(self._page_disk)
        self.detail_stack.addWidget(self._page_network)
        self.detail_stack.addWidget(self._page_gpu)
        detail_outer.addWidget(self.detail_stack, 1)

        self.detail_scroll.setWidget(detail_container)
        body.addWidget(self.detail_scroll, 1)
        layout.addLayout(body, 1)

        # 1 saniyelik canlı örnekleme zamanlayıcısı (yalnızca görünürken aktif)
        self._sample_timer = QTimer(self)
        self._sample_timer.setInterval(1000)
        self._sample_timer.timeout.connect(self.refresh_telemetry)

        self.retranslate_ui(self.loc)
        self.apply_theme(DARK_TOKENS)

    # --- Detay Sayfa Oluşturucuları ---
    def _build_cpu_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self.cpu_graph = LiveGraphWidget(COLOR_CPU, max_value=100.0, parent=page)
        self.cpu_graph.setMinimumHeight(230)
        self.cpu_graph.setMaximumHeight(280)
        self._all_graphs.append(self.cpu_graph)
        lay.addWidget(self.cpu_graph)

        lgrid, rgrid, bottom = _build_bottom_section()
        self._cpu_m_caps: dict[str, QLabel] = {}
        self._cpu_m_vals: dict[str, QLabel] = {}
        for idx, key in enumerate(("utilization", "speed", "processes", "threads", "handles", "uptime")):
            box, cap, val = _make_metric_cell("")
            self._cpu_m_caps[key] = cap
            self._cpu_m_vals[key] = val
            lgrid.addWidget(box, idx // 2, idx % 2)
        lgrid.setRowStretch(3, 1)

        self._cpu_s_keys: dict[str, QLabel] = {}
        self._cpu_s_vals: dict[str, QLabel] = {}
        for row, key in enumerate(("base_speed", "sockets", "cores", "logical", "virtualization")):
            k_lbl, v_lbl = _add_spec_row(rgrid, row, "")
            self._cpu_s_keys[key] = k_lbl
            self._cpu_s_vals[key] = v_lbl
        rgrid.setRowStretch(5, 1)

        lay.addWidget(bottom)
        lay.addStretch(1)
        return page

    def _build_memory_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self.mem_graph = LiveGraphWidget(COLOR_MEMORY, max_value=100.0, parent=page)
        self.mem_graph.setMinimumHeight(205)
        self.mem_graph.setMaximumHeight(250)
        self._all_graphs.append(self.mem_graph)
        lay.addWidget(self.mem_graph)

        self.mem_comp_caption = QLabel()
        self.mem_comp_caption.setObjectName("PerfMetricCaption")
        self.mem_comp_caption.setStyleSheet("margin-top: 4px;")
        lay.addWidget(self.mem_comp_caption)

        self.mem_comp_bar = MemoryCompositionBar(COLOR_MEMORY, parent=page)
        lay.addWidget(self.mem_comp_bar)

        lgrid, rgrid, bottom = _build_bottom_section()
        self._mem_m_caps: dict[str, QLabel] = {}
        self._mem_m_vals: dict[str, QLabel] = {}
        for idx, key in enumerate(("in_use", "available", "committed", "cached", "paged_pool", "nonpaged_pool")):
            box, cap, val = _make_metric_cell("")
            self._mem_m_caps[key] = cap
            self._mem_m_vals[key] = val
            lgrid.addWidget(box, idx // 2, idx % 2)
        lgrid.setRowStretch(3, 1)

        self._mem_s_keys: dict[str, QLabel] = {}
        self._mem_s_vals: dict[str, QLabel] = {}
        for row, key in enumerate(("speed", "slots", "form_factor", "total_capacity")):
            k_lbl, v_lbl = _add_spec_row(rgrid, row, "")
            self._mem_s_keys[key] = k_lbl
            self._mem_s_vals[key] = v_lbl
        rgrid.setRowStretch(4, 1)

        lay.addWidget(bottom)
        lay.addStretch(1)
        return page

    def _build_disk_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self.disk_active_title = QLabel()
        self.disk_active_title.setObjectName("PerfSubChartTitle")
        lay.addWidget(self.disk_active_title)

        self.disk_active_graph = LiveGraphWidget(COLOR_DISK, max_value=100.0, parent=page)
        self.disk_active_graph.setMinimumHeight(170)
        self.disk_active_graph.setMaximumHeight(210)
        self._all_graphs.append(self.disk_active_graph)
        lay.addWidget(self.disk_active_graph)

        self.disk_rate_title = QLabel()
        self.disk_rate_title.setObjectName("PerfSubChartTitle")
        self.disk_rate_title.setStyleSheet("margin-top: 4px;")
        lay.addWidget(self.disk_rate_title)

        self.disk_rate_graph = LiveGraphWidget(
            COLOR_DISK,
            max_value=None,
            auto_scale=True,
            scale_formatter=lambda v: format_throughput_bytes(
                v,
                unit_kb=self.loc.t("performance.unit.kb_s"),
                unit_mb=self.loc.t("performance.unit.mb_s"),
            ),
            parent=page,
        )
        self.disk_rate_graph.setMinimumHeight(115)
        self.disk_rate_graph.setMaximumHeight(140)
        self._all_graphs.append(self.disk_rate_graph)
        lay.addWidget(self.disk_rate_graph)

        lgrid, rgrid, bottom = _build_bottom_section()
        self._disk_m_caps: dict[str, QLabel] = {}
        self._disk_m_vals: dict[str, QLabel] = {}
        for idx, key in enumerate(("active_time", "read_speed", "write_speed")):
            box, cap, val = _make_metric_cell("")
            self._disk_m_caps[key] = cap
            self._disk_m_vals[key] = val
            lgrid.addWidget(box, idx // 2, idx % 2)
        lgrid.setRowStretch(2, 1)

        self._disk_s_keys: dict[str, QLabel] = {}
        self._disk_s_vals: dict[str, QLabel] = {}
        for row, key in enumerate(("capacity", "formatted", "system_disk", "type")):
            k_lbl, v_lbl = _add_spec_row(rgrid, row, "")
            self._disk_s_keys[key] = k_lbl
            self._disk_s_vals[key] = v_lbl
        rgrid.setRowStretch(4, 1)

        lay.addWidget(bottom)
        lay.addStretch(1)
        return page

    def _build_network_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self.net_graph = LiveGraphWidget(
            COLOR_NETWORK,
            max_value=None,
            auto_scale=True,
            scale_formatter=lambda v: format_net_bitrate(
                v,
                unit_kb=self.loc.t("performance.unit.kbit_s"),
                unit_mb=self.loc.t("performance.unit.mbit_s"),
            ),
            parent=page,
        )
        self.net_graph.setMinimumHeight(230)
        self.net_graph.setMaximumHeight(280)
        self._all_graphs.append(self.net_graph)
        lay.addWidget(self.net_graph)

        lgrid, rgrid, bottom = _build_bottom_section()
        self._net_m_caps: dict[str, QLabel] = {}
        self._net_m_vals: dict[str, QLabel] = {}
        for idx, key in enumerate(("send", "receive")):
            box, cap, val = _make_metric_cell("")
            self._net_m_caps[key] = cap
            self._net_m_vals[key] = val
            lgrid.addWidget(box, 0, idx)
        lgrid.setRowStretch(1, 1)

        self._net_s_keys: dict[str, QLabel] = {}
        self._net_s_vals: dict[str, QLabel] = {}
        for row, key in enumerate(("adapter", "conn_type", "ipv4", "ipv6", "ssid", "signal")):
            k_lbl, v_lbl = _add_spec_row(rgrid, row, "")
            self._net_s_keys[key] = k_lbl
            self._net_s_vals[key] = v_lbl
        rgrid.setRowStretch(6, 1)

        lay.addWidget(bottom)
        lay.addStretch(1)
        return page

    def _build_gpu_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        # Üst 2×2 Alt Motor Grafikleri
        grid_2x2 = QGridLayout()
        grid_2x2.setContentsMargins(0, 0, 0, 0)
        grid_2x2.setHorizontalSpacing(14)
        grid_2x2.setVerticalSpacing(10)

        self._gpu_eng_titles: dict[str, QLabel] = {}
        self._gpu_eng_pcts: dict[str, QLabel] = {}
        self._gpu_eng_graphs: dict[str, LiveGraphWidget] = {}

        for idx, key in enumerate(("3d", "copy", "encode", "decode")):
            cell = QWidget()
            c_lay = QVBoxLayout(cell)
            c_lay.setContentsMargins(0, 0, 0, 0)
            c_lay.setSpacing(2)
            head = QHBoxLayout()
            t_lbl = QLabel()
            t_lbl.setObjectName("PerfSubChartTitle")
            p_lbl = QLabel("—")
            p_lbl.setObjectName("PerfSubChartTitle")
            p_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            head.addWidget(t_lbl)
            head.addStretch(1)
            head.addWidget(p_lbl)
            c_lay.addLayout(head)

            g = LiveGraphWidget(COLOR_GPU, max_value=100.0, show_axis_labels=False, parent=cell)
            g.setFixedHeight(112)
            self._all_graphs.append(g)
            c_lay.addWidget(g)

            self._gpu_eng_titles[key] = t_lbl
            self._gpu_eng_pcts[key] = p_lbl
            self._gpu_eng_graphs[key] = g
            grid_2x2.addWidget(cell, idx // 2, idx % 2)
        lay.addLayout(grid_2x2)

        # Alt 2 tam genişlikli GPU bellek grafiği
        self.gpu_ded_title = QLabel()
        self.gpu_ded_title.setObjectName("PerfSubChartTitle")
        lay.addWidget(self.gpu_ded_title)
        self.gpu_ded_graph = LiveGraphWidget(
            COLOR_GPU,
            max_value=8.0,
            scale_formatter=lambda v: f"{v:.1f} GB",
            parent=page,
        )
        self.gpu_ded_graph.setFixedHeight(96)
        self._all_graphs.append(self.gpu_ded_graph)
        lay.addWidget(self.gpu_ded_graph)

        self.gpu_shared_title = QLabel()
        self.gpu_shared_title.setObjectName("PerfSubChartTitle")
        lay.addWidget(self.gpu_shared_title)
        self.gpu_shared_graph = LiveGraphWidget(
            COLOR_GPU,
            max_value=16.0,
            scale_formatter=lambda v: f"{v:.1f} GB",
            parent=page,
        )
        self.gpu_shared_graph.setFixedHeight(96)
        self._all_graphs.append(self.gpu_shared_graph)
        lay.addWidget(self.gpu_shared_graph)

        lgrid, rgrid, bottom = _build_bottom_section()
        self._gpu_m_caps: dict[str, QLabel] = {}
        self._gpu_m_vals: dict[str, QLabel] = {}
        for idx, key in enumerate(("utilization", "dedicated", "shared", "temperature")):
            box, cap, val = _make_metric_cell("")
            self._gpu_m_caps[key] = cap
            self._gpu_m_vals[key] = val
            lgrid.addWidget(box, idx // 2, idx % 2)
        lgrid.setRowStretch(2, 1)

        self._gpu_s_keys: dict[str, QLabel] = {}
        self._gpu_s_vals: dict[str, QLabel] = {}
        for row, key in enumerate(("driver_version", "driver_date")):
            k_lbl, v_lbl = _add_spec_row(rgrid, row, "")
            self._gpu_s_keys[key] = k_lbl
            self._gpu_s_vals[key] = v_lbl
        rgrid.setRowStretch(2, 1)

        lay.addWidget(bottom)
        lay.addStretch(1)
        return page

    # --- Dış API & Yaşam Döngüsü ---
    def selected_resource_id(self) -> str:
        return self._selected_id

    def resource_ids(self) -> list[str]:
        return list(self._resource_ids)

    def select_resource(self, resource_id: str) -> None:
        if not resource_id:
            return
        self._selected_id = resource_id
        for rid, card in self._cards.items():
            card.set_active(rid == resource_id)
        if self._last_snapshot is not None:
            self._update_detail_panel(self._last_snapshot)

    def _open_system_run_dialog(self) -> None:
        res = self.process_manager.open_system_run_dialog(os_name=self._os_lower)
        if not res.success and res.message == "no_linux_launcher":
            cmd, ok = QInputDialog.getText(
                self,
                self.loc.t("processes.run_fallback.title"),
                self.loc.t("processes.run_fallback.prompt"),
            )
            if ok and cmd.strip():
                self.process_manager.launch_task(cmd.strip())

    def refresh_telemetry(self, *, synchronous: bool = False) -> None:
        if self._shutting_down:
            return
        if synchronous:
            snap = self.monitor.sample_once()
            self._last_snapshot = snap
            self._apply_snapshot(snap)
            return
        if self._sample_in_progress:
            return

        self._sample_in_progress = True
        self._sample_done_event.clear()
        generation = self._sample_generation
        threading.Thread(
            target=self._run_sample_worker,
            args=(generation,),
            name="PerfTelemetryWorker",
            daemon=True,
        ).start()

    def _run_sample_worker(self, generation: int) -> None:
        try:
            snap = self.monitor.sample_once()
        except Exception:
            self._sample_done_event.set()
            return
        self._sample_done_event.set()
        try:
            self._sample_signals.finished.emit(generation, snap)
        except RuntimeError:
            pass

    def _on_sample_finished(self, generation: int, snapshot: object) -> None:
        if generation != self._sample_generation or self._shutting_down:
            return
        self._sample_in_progress = False
        if isinstance(snapshot, PerformanceSnapshot):
            self._last_snapshot = snapshot
            self._apply_snapshot(snapshot)

    def wait_for_sample(self, timeout_ms: int = 3000) -> bool:
        deadline = time.monotonic() + (max(1, int(timeout_ms)) / 1000.0)
        app = QApplication.instance()
        while time.monotonic() < deadline:
            remaining = max(0.001, deadline - time.monotonic())
            done = self._sample_done_event.wait(min(0.05, remaining))
            if app is not None:
                app.processEvents()
            if done and not self._sample_in_progress:
                return True
        return not self._sample_in_progress

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._shutting_down:
            return
        if not self._sample_timer.isActive():
            self._sample_timer.start()
        if not self._sample_in_progress and self._last_snapshot is None:
            self.refresh_telemetry()

    def hideEvent(self, event) -> None:
        if self._sample_timer.isActive():
            self._sample_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)

    def shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        self._sample_generation += 1
        if self._sample_timer.isActive():
            self._sample_timer.stop()
        self._sample_done_event.wait(1.0)
        if hasattr(self.monitor, "close"):
            try:
                self.monitor.close()
            except Exception:
                pass
        self._sample_in_progress = False

    # --- Kart & Detay Güncelleme ---
    def _rebuild_cards(self, snap: PerformanceSnapshot) -> None:
        desired: list[tuple[str, str]] = [("cpu", COLOR_CPU), ("memory", COLOR_MEMORY)]
        for d in snap.disks:
            desired.append((d.disk_id, COLOR_DISK))
        for n in snap.networks:
            desired.append((n.nic_id, COLOR_NETWORK))
        for g in snap.gpus:
            desired.append((g.gpu_id, COLOR_GPU))

        desired_ids = [rid for rid, _c in desired]
        if desired_ids == self._resource_ids:
            return

        # Eski kartları temizle
        while self._left_layout.count() > 0:
            item = self._left_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._cards.clear()
        self._resource_ids = desired_ids

        for rid, color in desired:
            card = _ResourceCard(rid, color, self._left_content)
            card.apply_theme(self._tokens)
            card.clicked.connect(self.select_resource)
            self._cards[rid] = card
            self._left_layout.addWidget(card)
        self._left_layout.addStretch(1)

        if self._selected_id not in self._cards:
            self._selected_id = "cpu"
        for rid, card in self._cards.items():
            card.set_active(rid == self._selected_id)

    def _apply_snapshot(self, snap: PerformanceSnapshot) -> None:
        self._rebuild_cards(snap)
        t = self.loc.t
        unit_kb = t("performance.unit.kbit_s")
        unit_mb = t("performance.unit.mbit_s")

        # Sol kartları yerinde güncelle
        cpu_card = self._cards.get("cpu")
        if cpu_card is not None:
            ghz = f"{snap.cpu.current_ghz:.2f} GHz" if snap.cpu.current_ghz is not None else "—"
            cpu_card.spark.set_series(snap.cpu.history, max_value=100.0)
            cpu_card.set_texts(t("performance.resource.cpu"), f"%{snap.cpu.utilization_percent:.0f} {ghz}")

        mem_card = self._cards.get("memory")
        if mem_card is not None:
            mem_card.spark.set_series(snap.memory.history, max_value=100.0)
            mem_card.set_texts(
                t("performance.resource.memory"),
                f"{snap.memory.used_gb:.1f}/{snap.memory.total_gb:.1f} GB (%{snap.memory.percent:.0f})",
            )

        for d in snap.disks:
            dcard = self._cards.get(d.disk_id)
            if dcard is not None:
                dcard.spark.set_series(d.active_history, max_value=100.0)
                sub = t("performance.disk.mini_summary").format(
                    type=d.disk_type,
                    pct=f"{d.active_percent:.0f}",
                )
                dcard.set_texts(d.display_label, sub)

        for n in snap.networks:
            ncard = self._cards.get(n.nic_id)
            if ncard is not None:
                ncard.spark.set_series(n.recv_history, n.send_history)
                s_str = format_net_bitrate(n.send_kbps, unit_kb=unit_kb, unit_mb=unit_mb)
                r_str = format_net_bitrate(n.recv_kbps, unit_kb=unit_kb, unit_mb=unit_mb)
                ncard.set_texts(n.name, f"G: {s_str}  A: {r_str}")

        for g in snap.gpus:
            gcard = self._cards.get(g.gpu_id)
            if gcard is not None:
                gcard.spark.set_series(g.util_history, max_value=100.0)
                u_str = f"%{g.utilization_percent:.0f}" if g.utilization_percent is not None else "—"
                temp_str = f" ({g.temperature_c:.0f}°C)" if g.temperature_c is not None else ""
                title = f"GPU {g.index}" if len(snap.gpus) > 1 else t("performance.resource.gpu")
                gcard.set_texts(title, f"{u_str}{temp_str}")

        self._update_detail_panel(snap)

    def _update_detail_panel(self, snap: PerformanceSnapshot) -> None:
        rid = self._selected_id
        if rid == "cpu":
            self._show_cpu(snap.cpu)
        elif rid == "memory":
            self._show_memory(snap.memory)
        elif rid.startswith("disk:"):
            disk = next((d for d in snap.disks if d.disk_id == rid), None)
            if disk is not None:
                self._show_disk(disk)
        elif rid.startswith("net:"):
            nic = next((n for n in snap.networks if n.nic_id == rid), None)
            if nic is not None:
                self._show_network(nic)
        elif rid.startswith("gpu:"):
            gpu = next((g for g in snap.gpus if g.gpu_id == rid), None)
            if gpu is not None:
                self._show_gpu(gpu, len(snap.gpus))

    def _show_cpu(self, cpu: CpuTelemetry) -> None:
        t = self.loc.t
        self.header_title_label.setText(t("performance.resource.cpu"))
        self.header_model_label.setText(cpu.model_name or "—")
        self.cpu_graph.set_series(cpu.history, max_value=100.0, top_label="%100")

        self._cpu_m_vals["utilization"].setText(f"%{cpu.utilization_percent:.0f}")
        self._cpu_m_vals["speed"].setText(f"{cpu.current_ghz:.2f} GHz" if cpu.current_ghz is not None else "—")
        self._cpu_m_vals["processes"].setText(str(cpu.processes))
        self._cpu_m_vals["threads"].setText(str(cpu.threads) if cpu.threads is not None else "—")
        self._cpu_m_vals["handles"].setText(str(cpu.handles) if cpu.handles is not None else "—")
        self._cpu_m_vals["uptime"].setText(format_uptime(cpu.uptime_seconds))

        self._cpu_s_vals["base_speed"].setText(f"{cpu.base_ghz:.2f} GHz" if cpu.base_ghz is not None else "—")
        self._cpu_s_vals["sockets"].setText(str(cpu.sockets))
        self._cpu_s_vals["cores"].setText(str(cpu.physical_cores))
        self._cpu_s_vals["logical"].setText(str(cpu.logical_processors))
        self._cpu_s_vals["virtualization"].setText(t(f"performance.virt.{cpu.virtualization}"))
        self.detail_stack.setCurrentWidget(self._page_cpu)

    def _show_memory(self, mem: MemoryTelemetry) -> None:
        t = self.loc.t
        self.header_title_label.setText(t("performance.resource.memory"))
        self.header_model_label.setText(f"{mem.total_gb:.1f} GB")
        self.mem_graph.set_series(mem.history, max_value=100.0, top_label=f"{mem.total_gb:.1f} GB")

        free_gb = max(0.0, mem.total_gb - mem.used_gb - (mem.cached_gb or 0.0))
        tip = t("performance.mem.composition_tooltip").format(
            used=f"{mem.used_gb:.1f}",
            cached=f"{mem.cached_gb:.1f}" if mem.cached_gb is not None else "0.0",
            free=f"{free_gb:.1f}",
        )
        self.mem_comp_bar.set_composition(mem.in_use_ratio, mem.cached_ratio, mem.free_ratio, tip)

        self._mem_m_vals["in_use"].setText(f"{mem.used_gb:.1f} GB")
        self._mem_m_vals["available"].setText(f"{mem.available_gb:.1f} GB")
        if mem.committed_gb is not None and mem.commit_limit_gb is not None:
            self._mem_m_vals["committed"].setText(f"{mem.committed_gb:.1f}/{mem.commit_limit_gb:.1f} GB")
        else:
            self._mem_m_vals["committed"].setText("—")
        self._mem_m_vals["cached"].setText(f"{mem.cached_gb:.1f} GB" if mem.cached_gb is not None else "—")
        self._mem_m_vals["paged_pool"].setText(f"{mem.paged_pool_mb:.0f} MB" if mem.paged_pool_mb is not None else "—")
        self._mem_m_vals["nonpaged_pool"].setText(
            f"{mem.nonpaged_pool_mb:.0f} MB" if mem.nonpaged_pool_mb is not None else "—"
        )

        self._mem_s_vals["speed"].setText(f"{mem.speed_mts} MT/s" if mem.speed_mts else "—")
        self._mem_s_vals["slots"].setText(str(mem.slots_used) if mem.slots_used is not None else "—")
        self._mem_s_vals["form_factor"].setText(mem.form_factor or "—")
        self._mem_s_vals["total_capacity"].setText(f"{mem.total_gb:.1f} GB")
        self.detail_stack.setCurrentWidget(self._page_memory)

    def _show_disk(self, disk: DiskTelemetry) -> None:
        t = self.loc.t
        ukb = t("performance.unit.kb_s")
        umb = t("performance.unit.mb_s")
        self.header_title_label.setText(disk.display_label)
        self.header_model_label.setText(disk.model_name or "—")

        self.disk_active_graph.set_series(disk.active_history, max_value=100.0, top_label="%100")
        self.disk_rate_graph.set_series(disk.read_history, disk.write_history)

        self._disk_m_vals["active_time"].setText(f"%{disk.active_percent:.0f}")
        self._disk_m_vals["read_speed"].setText(format_throughput_bytes(disk.read_kb_s, unit_kb=ukb, unit_mb=umb))
        self._disk_m_vals["write_speed"].setText(format_throughput_bytes(disk.write_kb_s, unit_kb=ukb, unit_mb=umb))

        self._disk_s_vals["capacity"].setText(f"{disk.capacity_gb:.0f} GB" if disk.capacity_gb else "—")
        self._disk_s_vals["formatted"].setText(f"{disk.formatted_gb:.0f} GB" if disk.formatted_gb else "—")
        if disk.is_system_disk is None:
            sys_txt = "—"
        else:
            sys_txt = t("performance.bool.yes" if disk.is_system_disk else "performance.bool.no")
        self._disk_s_vals["system_disk"].setText(sys_txt)
        self._disk_s_vals["type"].setText(disk.disk_type or "—")
        self.detail_stack.setCurrentWidget(self._page_disk)

    def _show_network(self, nic: NetworkTelemetry) -> None:
        t = self.loc.t
        ukb = t("performance.unit.kbit_s")
        umb = t("performance.unit.mbit_s")
        self.header_title_label.setText(nic.name)
        self.header_model_label.setText(nic.adapter_name or "—")
        self.net_graph.set_series(nic.recv_history, nic.send_history)

        self._net_m_vals["send"].setText(format_net_bitrate(nic.send_kbps, unit_kb=ukb, unit_mb=umb))
        self._net_m_vals["receive"].setText(format_net_bitrate(nic.recv_kbps, unit_kb=ukb, unit_mb=umb))

        self._net_s_vals["adapter"].setText(nic.adapter_name or "—")
        self._net_s_vals["conn_type"].setText(nic.connection_type or "—")
        self._net_s_vals["ipv4"].setText(nic.ipv4 or "—")
        self._net_s_vals["ipv6"].setText(nic.ipv6 or "—")
        is_wifi = nic.connection_type == "Wi-Fi"
        self._net_s_keys["ssid"].setVisible(is_wifi)
        self._net_s_vals["ssid"].setVisible(is_wifi)
        self._net_s_keys["signal"].setVisible(is_wifi)
        self._net_s_vals["signal"].setVisible(is_wifi)
        if is_wifi:
            self._net_s_vals["ssid"].setText(nic.ssid or "—")
            self._net_s_vals["signal"].setText(f"%{nic.signal_percent}" if nic.signal_percent is not None else "—")
        self.detail_stack.setCurrentWidget(self._page_network)

    def _show_gpu(self, gpu: GpuTelemetry, gpu_count: int) -> None:
        t = self.loc.t
        title = f"GPU {gpu.index}" if gpu_count > 1 else t("performance.resource.gpu")
        self.header_title_label.setText(title)
        self.header_model_label.setText(gpu.name or "—")

        eng_map = (
            ("3d", gpu.engine_3d, gpu.history_3d),
            ("copy", gpu.engine_copy, gpu.history_copy),
            ("encode", gpu.engine_encode, gpu.history_encode),
            ("decode", gpu.engine_decode, gpu.history_decode),
        )
        for key, val, hist in eng_map:
            self._gpu_eng_pcts[key].setText(f"%{val:.0f}" if val is not None else "—")
            self._gpu_eng_graphs[key].set_series(hist, max_value=100.0)

        ded_max = max(1.0, float(gpu.dedicated_total_gb or 8.0))
        sh_max = max(1.0, float(gpu.shared_total_gb or 16.0))
        self.gpu_ded_graph.set_series(
            gpu.dedicated_history,
            max_value=ded_max,
            top_label=f"{gpu.dedicated_total_gb:.1f} GB" if gpu.dedicated_total_gb else "—",
        )
        self.gpu_shared_graph.set_series(
            gpu.shared_history,
            max_value=sh_max,
            top_label=f"{gpu.shared_total_gb:.1f} GB" if gpu.shared_total_gb else "—",
        )

        self._gpu_m_vals["utilization"].setText(
            f"%{gpu.utilization_percent:.0f}" if gpu.utilization_percent is not None else "—"
        )
        if gpu.dedicated_used_gb is not None and gpu.dedicated_total_gb is not None:
            self._gpu_m_vals["dedicated"].setText(f"{gpu.dedicated_used_gb:.1f}/{gpu.dedicated_total_gb:.1f} GB")
        elif gpu.dedicated_used_gb is not None:
            self._gpu_m_vals["dedicated"].setText(f"{gpu.dedicated_used_gb:.1f} GB")
        else:
            self._gpu_m_vals["dedicated"].setText("—")

        if gpu.shared_used_gb is not None and gpu.shared_total_gb is not None:
            self._gpu_m_vals["shared"].setText(f"{gpu.shared_used_gb:.1f}/{gpu.shared_total_gb:.1f} GB")
        else:
            self._gpu_m_vals["shared"].setText("—")

        self._gpu_m_vals["temperature"].setText(
            f"{gpu.temperature_c:.0f} °C" if gpu.temperature_c is not None else "—"
        )
        self._gpu_s_vals["driver_version"].setText(gpu.driver_version or "—")
        self._gpu_s_vals["driver_date"].setText(gpu.driver_date or "—")
        self.detail_stack.setCurrentWidget(self._page_gpu)

    # --- Tema & Lokalizasyon ---
    def retranslate_ui(self, loc: LocalizationManager | None = None) -> None:
        if loc is not None:
            self.loc = loc
        t = self.loc.t
        self.title_label.setText(t("performance.title"))
        self.new_task_btn.setText(t("processes.new_task"))

        time_lbl = t("performance.time_60s")
        for g in self._all_graphs:
            g.set_time_axis_label(time_lbl)

        for key, lbl in self._cpu_m_caps.items():
            lbl.setText(t(f"performance.cpu.{key}"))
        for key, lbl in self._cpu_s_keys.items():
            lbl.setText(f"{t(f'performance.cpu.{key}')}:")

        self.mem_comp_caption.setText(t("performance.mem.composition"))
        for key, lbl in self._mem_m_caps.items():
            if key in ("in_use", "available"):
                lbl.setText(t(f"performance.metric.{key}"))
            else:
                lbl.setText(t(f"performance.mem.{key}"))
        for key, lbl in self._mem_s_keys.items():
            lbl.setText(f"{t(f'performance.mem.{key}')}:")

        self.disk_active_title.setText(t("performance.disk.active_time"))
        self.disk_rate_title.setText(t("performance.disk.transfer_rate"))
        for key, lbl in self._disk_m_caps.items():
            lbl.setText(t(f"performance.disk.{key}"))
        for key, lbl in self._disk_s_keys.items():
            lbl.setText(f"{t(f'performance.disk.{key}')}:")

        for key, lbl in self._net_m_caps.items():
            lbl.setText(t(f"performance.net.{key}"))
        for key, lbl in self._net_s_keys.items():
            lbl.setText(f"{t(f'performance.net.{key}')}:")

        for key, lbl in self._gpu_eng_titles.items():
            lbl.setText(t(f"performance.gpu.{key}"))
        self.gpu_ded_title.setText(t("performance.gpu.dedicated"))
        self.gpu_shared_title.setText(t("performance.gpu.shared"))
        for key, lbl in self._gpu_m_caps.items():
            lbl.setText(t(f"performance.gpu.{key}"))
        for key, lbl in self._gpu_s_keys.items():
            lbl.setText(f"{t(f'performance.gpu.{key}')}:")

        if self._last_snapshot is not None:
            self._apply_snapshot(self._last_snapshot)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.new_task_btn.setIcon(make_icon("plus", color=tokens.text_primary, size=16))
        for g in self._all_graphs:
            g.apply_theme(tokens)
        self.mem_comp_bar.apply_theme(tokens)
        for card in self._cards.values():
            card.apply_theme(tokens)
