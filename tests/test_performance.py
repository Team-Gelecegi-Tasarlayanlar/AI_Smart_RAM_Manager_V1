"""`core/performance_monitor.py`, `ui/widgets/live_graph.py` ve `ui/views/performance_view.py` testleri."""

from __future__ import annotations

import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from core.performance_monitor import (
    HISTORY_LEN,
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
from core.process_manager import LaunchResult
from services.localization_service import LocalizationManager
from services.settings_service import DEFAULT_SETTINGS_FILE, SettingsManager
from ui.main_window import MainWindow
from ui.theme.tokens import DARK_TOKENS, LIGHT_TOKENS
from ui.views.performance_view import (
    COLOR_CPU,
    COLOR_DISK,
    COLOR_GPU,
    COLOR_MEMORY,
    COLOR_NETWORK,
    PerformanceView,
)
from ui.widgets.live_graph import LiveGraphWidget, MemoryCompositionBar


def test_formatting_helpers() -> None:
    assert format_uptime(0) == "0:00:00:00"
    assert format_uptime(90061) == "1:01:01:01"
    assert format_throughput_bytes(5.4) == "5.4 KB/sn"
    assert format_throughput_bytes(42.8) == "43 KB/sn"
    assert format_throughput_bytes(2048.0) == "2.0 MB/sn"
    assert format_net_bitrate(8.2) == "8.2 Kb/sn"
    assert format_net_bitrate(250.0) == "250 Kb/sn"
    assert format_net_bitrate(1500.0) == "1.5 Mb/sn"


def test_performance_monitor_60s_window_and_contract() -> None:
    mon = PerformanceMonitor(enable_async_static=False)
    try:
        s1 = mon.sample_once()
        s2 = mon.sample_once()
        assert isinstance(s1, PerformanceSnapshot)
        assert isinstance(s2, PerformanceSnapshot)
        assert len(s2.cpu.history) == HISTORY_LEN
        assert len(s2.memory.history) == HISTORY_LEN
        assert 0.0 <= s2.cpu.utilization_percent <= 100.0
        assert s2.memory.total_gb > 0.0
        assert abs((s2.memory.in_use_ratio + s2.memory.cached_ratio + s2.memory.free_ratio) - 1.0) < 0.02
        assert s2.cpu.physical_cores >= 1
        assert s2.cpu.logical_processors >= s2.cpu.physical_cores
        for d in s2.disks:
            assert len(d.active_history) == HISTORY_LEN
            assert len(d.read_history) == HISTORY_LEN
            assert len(d.write_history) == HISTORY_LEN
        for n in s2.networks:
            assert len(n.recv_history) == HISTORY_LEN
            assert len(n.send_history) == HISTORY_LEN
        for g in s2.gpus:
            assert len(g.util_history) == HISTORY_LEN
            assert len(g.history_3d) == HISTORY_LEN
            assert len(g.dedicated_history) == HISTORY_LEN
    finally:
        mon.close()


def test_live_graph_and_memory_composition_widgets(qapp: QApplication) -> None:
    graph = LiveGraphWidget(COLOR_DISK, auto_scale=True)
    graph.resize(520, 180)
    graph.show()
    try:
        primary = [float(i * 40) for i in range(60)]
        secondary = [float(i * 20) for i in range(60)]
        graph.set_series(primary, secondary)
        assert graph.current_max_value() >= max(primary)

        t0 = time.perf_counter()
        graph.repaint()
        paint_ms = (time.perf_counter() - t0) * 1000.0
        assert paint_ms < 16.0

        graph.apply_theme(LIGHT_TOKENS)
        graph.repaint()
        graph.apply_theme(DARK_TOKENS)
        graph.repaint()
    finally:
        graph.close()
        graph.deleteLater()

    mini = LiveGraphWidget(COLOR_CPU, compact=True)
    try:
        assert mini.width() == 56 and mini.height() == 36
        mini.set_series([10.0, 20.0, 40.0, 30.0])
        mini.set_active_border(True)
    finally:
        mini.close()
        mini.deleteLater()

    bar = MemoryCompositionBar(COLOR_MEMORY)
    bar.resize(400, 26)
    bar.show()
    try:
        bar.set_composition(0.45, 0.25, 0.30, "test tooltip")
        bar.repaint()
        bar.apply_theme(LIGHT_TOKENS)
        bar.repaint()
    finally:
        bar.close()
        bar.deleteLater()


def _make_fake_snapshot() -> PerformanceSnapshot:
    hist = [float(i % 60) for i in range(HISTORY_LEN)]
    return PerformanceSnapshot(
        timestamp=time.time(),
        cpu=CpuTelemetry(
            model_name="Intel Core i7-14700K",
            utilization_percent=34.0,
            current_ghz=4.65,
            base_ghz=3.40,
            processes=280,
            threads=4200,
            handles=120000,
            uptime_seconds=90061,
            sockets=1,
            physical_cores=20,
            logical_processors=28,
            virtualization="enabled",
            history=hist,
        ),
        memory=MemoryTelemetry(
            total_gb=32.0,
            used_gb=14.2,
            available_gb=17.8,
            percent=44.4,
            committed_gb=18.5,
            commit_limit_gb=48.0,
            cached_gb=6.1,
            paged_pool_mb=512.0,
            nonpaged_pool_mb=320.0,
            in_use_ratio=0.44,
            cached_ratio=0.19,
            free_ratio=0.37,
            speed_mts=6400,
            slots_used=2,
            form_factor="DIMM",
            history=hist,
        ),
        disks=[
            DiskTelemetry(
                disk_id="disk:PhysicalDrive0",
                index=0,
                display_label="Disk 0 (C:)",
                drive_letters="C:",
                model_name="MSI M450 1TB V1",
                disk_type="NVMe",
                capacity_gb=931.5,
                formatted_gb=930.0,
                is_system_disk=True,
                active_percent=12.0,
                read_kb_s=4096.0,
                write_kb_s=1024.0,
                active_history=hist,
                read_history=[v * 100.0 for v in hist],
                write_history=[v * 50.0 for v in hist],
            )
        ],
        networks=[
            NetworkTelemetry(
                nic_id="net:Wi-Fi",
                name="Wi-Fi",
                adapter_name="Intel Wi-Fi 6E AX211",
                connection_type="Wi-Fi",
                send_kbps=450.0,
                recv_kbps=2400.0,
                ipv4="192.168.1.100",
                ipv6="fe80::1",
                ssid="HomeFiber5G",
                signal_percent=88,
                link_speed_mbps=573,
                recv_history=[v * 40.0 for v in hist],
                send_history=[v * 10.0 for v in hist],
            )
        ],
        gpus=[
            GpuTelemetry(
                gpu_id="gpu:0",
                index=0,
                name="NVIDIA GeForce RTX 4060",
                utilization_percent=18.0,
                engine_3d=18.0,
                engine_copy=2.0,
                engine_encode=0.0,
                engine_decode=5.0,
                dedicated_used_gb=2.4,
                dedicated_total_gb=8.0,
                shared_used_gb=0.3,
                shared_total_gb=16.0,
                temperature_c=46.0,
                driver_version="32.0.16.1692",
                driver_date="04.09.2026",
                util_history=hist,
                history_3d=hist,
                history_copy=[v * 0.1 for v in hist],
                history_encode=[0.0] * HISTORY_LEN,
                history_decode=[v * 0.2 for v in hist],
                dedicated_history=[2.4] * HISTORY_LEN,
                shared_history=[0.3] * HISTORY_LEN,
            )
        ],
    )


def test_performance_view_navigation_run_dialog_and_locales(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    snap = _make_fake_snapshot()

    class _FakePerfMon:
        def sample_once(self) -> PerformanceSnapshot:
            return snap

        def close(self) -> None:
            return None

    run_calls = {"count": 0}

    class _FakePM:
        def open_system_run_dialog(self, **_kw):
            run_calls["count"] += 1
            return LaunchResult(success=True, message="ok")

    settings_path = tmp_path / "settings.json"
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, settings_path)
    loc = LocalizationManager(initial_language="tr")
    win = MainWindow(
        settings_manager=mgr,
        localization=loc,
        initial_tab="performance",
        performance_monitor=_FakePerfMon(),  # type: ignore[arg-type]
        process_manager=_FakePM(),  # type: ignore[arg-type]
    )
    try:
        win.show()
        pv = win.performance_view
        assert isinstance(pv, PerformanceView)
        assert pv.wait_for_sample() is True
        qapp.processEvents()

        # Search box MUST be hidden on Kalıp B
        assert win.title_bar.is_search_visible() is False
        assert pv.title_label.text() == "Performans"
        assert pv.new_task_btn.isEnabled() is True

        # Clicking "Yeni görev çalıştır" invokes native OS Run dialog
        pv.new_task_btn.click()
        assert run_calls["count"] == 1

        # All 5 resource cards present with expected colors
        assert pv.resource_ids() == ["cpu", "memory", "disk:PhysicalDrive0", "net:Wi-Fi", "gpu:0"]
        assert pv._cards["cpu"].spark._line_color.name().upper() == COLOR_CPU
        assert pv._cards["memory"].spark._line_color.name().upper() == COLOR_MEMORY
        assert pv._cards["disk:PhysicalDrive0"].spark._line_color.name().upper() == COLOR_DISK
        assert pv._cards["net:Wi-Fi"].spark._line_color.name().upper() == COLOR_NETWORK
        assert pv._cards["gpu:0"].spark._line_color.name().upper() == COLOR_GPU

        # Switch across every resource card (first layout + steady-state < 16 ms)
        targets = (
            ("cpu", "Intel Core i7-14700K"),
            ("memory", "32.0 GB"),
            ("disk:PhysicalDrive0", "MSI M450 1TB V1"),
            ("net:Wi-Fi", "Intel Wi-Fi 6E AX211"),
            ("gpu:0", "NVIDIA GeForce RTX 4060"),
        )
        for rid, expected_model in targets:
            pv.select_resource(rid)
            assert pv.header_model_label.text() == expected_model

        for rid, expected_model in targets:
            t0 = time.perf_counter()
            pv.select_resource(rid)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            assert elapsed_ms < 16.0
            assert pv.header_model_label.text() == expected_model

        # Wi-Fi SSID and signal visible; GPU temp visible
        pv.select_resource("net:Wi-Fi")
        assert pv._net_s_vals["ssid"].text() == "HomeFiber5G"
        assert pv._net_s_vals["signal"].text() == "%88"

        pv.select_resource("gpu:0")
        assert pv._gpu_m_vals["temperature"].text() == "46 °C"
        assert pv._gpu_s_vals["driver_version"].text() == "32.0.16.1692"

        # Localization TR -> EN
        mgr.set("app.language", "en")
        qapp.processEvents()
        assert pv.title_label.text() == "Performance"
        assert pv._gpu_m_caps["temperature"].text() == "GPU Temperature"

        # Theme toggle Dark -> Light -> Dark
        mgr.set("appearance.theme_mode", "light")
        qapp.processEvents()
        mgr.set("appearance.theme_mode", "dark")
        qapp.processEvents()
    finally:
        win.close()
        win.deleteLater()
