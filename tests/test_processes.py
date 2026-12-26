"""`core/system_monitor.py`, `core/process_manager.py` ve `ui/views/processes_view.py` testleri."""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import psutil
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHeaderView, QTableView

from core.process_manager import (
    WINDOWS_RUN_DIALOG_CLSID,
    LaunchResult,
    ProcessManager,
    TerminationResult,
)
from core.system_monitor import (
    ProcessInfo,
    SystemMonitor,
    SystemSnapshot,
    classify_process_category,
)
from services.localization_service import LocalizationManager
from services.settings_service import DEFAULT_SETTINGS_FILE, SettingsManager
from ui.main_window import MainWindow
from ui.theme.tokens import DARK_TOKENS
from ui.views.processes_view import PROC_ROLE, ProcessesView


def test_run_task_dialog_removed_and_service_locales_cleaned() -> None:
    assert not Path("ui/widgets/run_task_dialog.py").exists()
    loc = LocalizationManager()
    for lang in ("tr", "en"):
        keys = loc.keys_for(lang)
        assert "processes.group.apps" in keys
        assert "processes.group.background" in keys
        assert "processes.group.windows_services" not in keys
        assert "processes.group.linux_services" not in keys
        assert not any(k.startswith("dialog.run_task.") for k in keys)


def test_classify_process_category_windows_and_linux() -> None:
    # Windows: visible GUI -> app; services and non-GUI -> background
    assert classify_process_category(500, "notepad.exe", visible_pids={500}, os_name="Windows") == "app"
    assert classify_process_category(600, "svchost.exe", visible_pids={600}, os_name="Windows") == "background"
    assert classify_process_category(700, "customsvc.exe", visible_pids=set(), os_name="Windows") == "background"
    assert classify_process_category(4, "System", visible_pids=set(), os_name="Windows") == "background"
    assert classify_process_category(800, "helper.exe", visible_pids=set(), os_name="Windows") == "background"

    # Linux: visible GUI -> app; daemons and non-GUI -> background
    assert classify_process_category(1200, "firefox", visible_pids={1200}, os_name="Linux") == "app"
    assert classify_process_category(1, "systemd", visible_pids=set(), os_name="Linux") == "background"
    assert classify_process_category(1500, "python3", visible_pids=set(), os_name="Linux") == "background"


def test_open_system_run_dialog_commands(tmp_path: Path) -> None:
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings.json")
    pm = ProcessManager(settings_manager=mgr)

    win_cmds: list[list[str]] = []
    res_win = pm.open_system_run_dialog(os_name="Windows", launcher=win_cmds.append)
    assert res_win.success is True
    assert win_cmds == [["explorer.exe", WINDOWS_RUN_DIALOG_CLSID]]

    linux_cmds: list[list[str]] = []
    res_linux = pm.open_system_run_dialog(os_name="Linux", launcher=linux_cmds.append)
    assert res_linux.success is True
    assert len(linux_cmds) == 1
    assert linux_cmds[0][0] == "krunner"


def test_system_monitor_snapshot_and_cache() -> None:
    mon = SystemMonitor()
    snap1 = mon.get_snapshot()
    assert isinstance(snap1, SystemSnapshot)
    assert snap1.process_count == len(snap1.processes)
    assert snap1.total_memory_gb > 0.0
    assert any(p.pid == os.getpid() for p in snap1.processes)
    assert all(p.category in ("app", "background") for p in snap1.processes)
    assert len(mon._proc_cache) > 0

    snap2 = mon.get_snapshot()
    assert snap2.process_count >= 1
    mon.clear_caches()
    assert len(mon._proc_cache) == 0


def test_process_manager_protection_rules(tmp_path: Path) -> None:
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings.json")
    mgr.set("security.protect_system_and_active_window", True)
    mgr.add_list_item("security.whitelist_apps", "my_safe_app.exe")
    pm = ProcessManager(settings_manager=mgr)

    assert pm.check_protection(os.getpid(), "python.exe") == (True, "self")
    assert pm.check_protection(5000, "csrss.exe", active_window_pid=9999) == (True, "critical_system")
    assert pm.check_protection(6000, "my_safe_app.exe", active_window_pid=9999) == (True, "whitelist")
    assert pm.check_protection(7000, "random.exe", active_window_pid=7000) == (True, "active_window")
    assert pm.check_protection(8000, "notepad.exe", active_window_pid=7000) == (False, "")

    mgr.set("security.protect_system_and_active_window", False)
    # Beyaz liste koruması protect_system_and_active_window kapalı olsa bile zorunludur
    assert pm.check_protection(6000, "my_safe_app.exe", active_window_pid=6000) == (True, "whitelist")
    assert pm.check_protection(7000, "random.exe", active_window_pid=7000) == (False, "")
    # Varsayılan beyaz listede olmayan kritik sistem süreci (winlogon.exe) korumasız kalır
    res = pm.terminate_process(5000, "winlogon.exe", allow_protected=False)
    assert res.error_code != "protected"


def test_process_manager_terminate_modes_and_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings.json")
    pm = ProcessManager(settings_manager=mgr)

    prot_res = pm.terminate_process(5555, "explorer.exe", allow_protected=False)
    assert prot_res.success is False
    assert prot_res.requires_confirmation is True
    assert prot_res.error_code == "protected"

    events: list[str] = []

    class _FakeProcSlow:
        def __init__(self, pid: int) -> None:
            self.pid = pid

        def terminate(self) -> None:
            events.append("terminate")

        def kill(self) -> None:
            events.append("kill")

        def wait(self, timeout: float = 0) -> None:
            if "kill" not in events:
                raise psutil.TimeoutExpired(seconds=timeout, pid=self.pid)

    monkeypatch.setattr(psutil, "Process", _FakeProcSlow)
    mgr.set("security.termination_method", "graceful_then_kill")
    res_esc = pm.terminate_process(9123, "demo.exe", active_window_pid=1111)
    assert res_esc.success is True
    assert res_esc.method_used == "terminate_then_kill"
    assert events == ["terminate", "kill"]

    events.clear()
    mgr.set("security.termination_method", "direct_kill")
    res_kill = pm.terminate_process(9123, "demo.exe", active_window_pid=1111)
    assert res_kill.success is True
    assert res_kill.method_used == "kill"
    assert events == ["kill"]

    class _FakeAccessDenied:
        def __init__(self, _pid: int) -> None:
            raise psutil.AccessDenied(_pid)

    monkeypatch.setattr(psutil, "Process", _FakeAccessDenied)
    res_ad = pm.terminate_process(9124, "locked.exe", active_window_pid=1111)
    assert res_ad.success is False and res_ad.error_code == "access_denied"

    class _FakeMissing:
        def __init__(self, _pid: int) -> None:
            raise psutil.NoSuchProcess(_pid)

    monkeypatch.setattr(psutil, "Process", _FakeMissing)
    res_nf = pm.terminate_process(9125, "gone.exe", active_window_pid=1111)
    assert res_nf.success is False and res_nf.error_code == "not_found"


def test_process_manager_launch_and_terminate_real_child(tmp_path: Path) -> None:
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings.json")
    pm = ProcessManager(settings_manager=mgr)

    bad = pm.launch_task("definitely_nonexistent_app_xyz_999")
    assert bad.success is False
    assert bad.pid is None

    cmd = f'"{sys.executable}" -c "import time; time.sleep(30)"'
    launched = pm.launch_task(cmd)
    assert launched.success is True
    assert launched.pid is not None
    assert psutil.pid_exists(launched.pid)

    term = pm.terminate_process(launched.pid, "python.exe", active_window_pid=1)
    assert term.success is True
    assert not psutil.pid_exists(launched.pid)


class _FakeMonitor:
    def __init__(self, procs: list[ProcessInfo]) -> None:
        self.procs = procs

    def get_snapshot(self) -> SystemSnapshot:
        return SystemSnapshot(
            processes=list(self.procs),
            total_cpu_percent=18.5,
            total_memory_percent=42.0,
            used_memory_gb=6.7,
            total_memory_gb=16.0,
            process_count=len(self.procs),
            total_disk_mb_s=12.4,
            total_network_mbps=4.8,
            total_gpu_percent=7.5,
        )


def test_processes_view_2_groups_native_run_and_flat_sort(tmp_path: Path, qapp: QApplication) -> None:
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings.json")
    mgr.set("ai.scan_interval_seconds", 2)
    loc = LocalizationManager(initial_language="tr")

    exe_a = tmp_path / "heavy.exe"
    exe_a.write_bytes(b"\x00" * 128)
    procs = [
        ProcessInfo(
            101, "ZetaApp.exe", "Acme Corp", "running", 25.4, 512.0, 18.0, str(exe_a),
            category="app", disk_mb_s=12.4, network_mbps=None, gpu_percent=30.0,
        ),
        ProcessInfo(
            102, "AlphaApp.exe", "Acme Corp", "running", 4.0, 220.0, 6.0, str(exe_a),
            category="app", disk_mb_s=0.05, network_mbps=1.5, gpu_percent=0.0,
        ),
        ProcessInfo(
            202, "BetaHelper.exe", "Contoso", "sleeping", 1.2, 64.5, 1.5, "",
            category="background", disk_mb_s=0.0, network_mbps=None, gpu_percent=None,
        ),
        ProcessInfo(
            303, "svchost.exe", "Microsoft", "running", 0.5, 48.0, 1.0, "",
            category="background", disk_mb_s=0.0, network_mbps=None, gpu_percent=0.0,
        ),
    ]
    fake_mon = _FakeMonitor(procs)
    run_dialog_calls = {"count": 0}
    launched_cmds: list[str] = []

    class _FakePM:
        def open_system_run_dialog(self, **_kw):
            run_dialog_calls["count"] += 1
            return LaunchResult(success=True, message="ok")

        def launch_task(self, cmd: str):
            launched_cmds.append(cmd)
            return LaunchResult(success=True, pid=404, message=f"{cmd} ok")

        def terminate_process(self, pid: int, name: str = "", *, force: bool = False, allow_protected: bool = False, **_kw):
            if pid == 303 and not allow_protected:
                return TerminationResult(
                    success=False,
                    pid=pid,
                    requires_confirmation=True,
                    protection_reason="critical_system",
                    error_code="protected",
                    message="Korumalı",
                )
            return TerminationResult(success=True, pid=pid, method_used="kill" if force else "terminate", message="ok")

    win = MainWindow(
        settings_manager=mgr,
        localization=loc,
        initial_tab="processes",
        system_monitor=fake_mon,  # type: ignore[arg-type]
        process_manager=_FakePM(),  # type: ignore[arg-type]
    )
    win.show()
    pv = win.processes_view
    assert pv.wait_for_scan() is True
    qapp.processEvents()

    assert isinstance(pv.table, QTableView)

    # 1. 8 columns (NO Status in Processes; includes Disk/Network/GPU; Status remains in StartupAppsView)
    proc_headers = [
        pv.model.headerData(c, Qt.Orientation.Horizontal)
        for c in range(pv.model.columnCount())
    ]
    assert proc_headers == ["Ad", "PID", "Yayımcı", "CPU", "Bellek", "Disk", "Ağ", "GPU"]
    assert "Disk: 12.4 MB/s" in pv.status_label.text()
    assert "Ağ: 4.8 Mbps" in pv.status_label.text()
    assert "GPU: %7.5" in pv.status_label.text()
    startup_headers = [
        win.startup_view.table.horizontalHeaderItem(c).text()
        for c in range(win.startup_view.table.columnCount())
    ]
    assert "Durum" in startup_headers

    # 2. Clicking "Yeni Görev Çalıştır" invokes native system Run dialog
    pv.new_task_btn.click()
    qapp.processEvents()
    assert run_dialog_calls["count"] == 1

    # 3. Default Name sort -> ONLY 2 groups: Apps + Background Processes (including svchost.exe)
    assert pv.is_grouped_mode() is True
    g_headers = pv.group_header_rows()
    assert [g[1] for g in g_headers] == ["app", "background"]
    assert g_headers[0][2] == "Uygulamalar (2)"
    assert g_headers[1][2] == "Arka Plan İşlemleri (2)"
    assert pv.model.rowCount() == 6  # 2 headers + 4 processes
    assert pv.model.index(1, 0).data(PROC_ROLE).name == "AlphaApp.exe"
    assert pv.model.index(2, 0).data(PROC_ROLE).name == "ZetaApp.exe"
    assert pv.model.index(4, 0).data(PROC_ROLE).name == "BetaHelper.exe"
    assert pv.model.index(5, 0).data(PROC_ROLE).name == "svchost.exe"

    # Heatmap check (CPU, Memory, Disk, GPU)
    zeta_row = pv._find_row_by_pid(101)
    assert (
        pv.model.index(zeta_row, ProcessesView.COL_CPU)
        .data(Qt.ItemDataRole.BackgroundRole)
        .color()
        .name()
        == DARK_TOKENS.heatmap_high.lower()
    )
    assert (
        pv.model.index(zeta_row, ProcessesView.COL_MEMORY)
        .data(Qt.ItemDataRole.BackgroundRole)
        .color()
        .name()
        == DARK_TOKENS.heatmap_high.lower()
    )
    assert (
        pv.model.index(zeta_row, ProcessesView.COL_DISK)
        .data(Qt.ItemDataRole.BackgroundRole)
        .color()
        .name()
        == DARK_TOKENS.heatmap_high.lower()
    )
    assert (
        pv.model.index(zeta_row, ProcessesView.COL_GPU)
        .data(Qt.ItemDataRole.BackgroundRole)
        .color()
        .name()
        == DARK_TOKENS.heatmap_high.lower()
    )
    assert pv.model.index(zeta_row, ProcessesView.COL_DISK).data(Qt.ItemDataRole.DisplayRole) == "12.4 MB/s"
    assert pv.model.index(zeta_row, ProcessesView.COL_NETWORK).data(Qt.ItemDataRole.DisplayRole) == "—"
    assert pv.model.index(zeta_row, ProcessesView.COL_GPU).data(Qt.ItemDataRole.DisplayRole) == "%30.0"

    alpha_row = pv._find_row_by_pid(102)
    assert pv.model.index(alpha_row, ProcessesView.COL_DISK).data(Qt.ItemDataRole.DisplayRole) == "51 KB/s"
    assert pv.model.index(alpha_row, ProcessesView.COL_NETWORK).data(Qt.ItemDataRole.DisplayRole) == "1.5 Mbps"

    # 4. Collapse/expand group header survives refresh
    pv._on_cell_clicked(0, 0)
    assert pv.model.rowCount() == 4
    pv.refresh_processes()
    assert pv.wait_for_scan() is True
    assert pv.model.rowCount() == 4
    pv._on_cell_clicked(0, 0)
    assert pv.model.rowCount() == 6

    # 5. Memory / CPU / PID / Disk / Network / GPU sort -> flat list (0 headers)
    for col in (
        ProcessesView.COL_MEMORY,
        ProcessesView.COL_CPU,
        ProcessesView.COL_PID,
        ProcessesView.COL_DISK,
        ProcessesView.COL_NETWORK,
        ProcessesView.COL_GPU,
    ):
        pv.sort_by_column(col, Qt.SortOrder.DescendingOrder)
        assert pv.group_header_rows() == []
        assert pv.model.rowCount() == 4
        if col == ProcessesView.COL_GPU:
            assert pv.model.index(0, 0).data(PROC_ROLE).pid == 101
            assert pv.model.index(3, 0).data(PROC_ROLE).pid == 202
        if col == ProcessesView.COL_NETWORK:
            assert pv.model.index(0, 0).data(PROC_ROLE).pid == 102

    # 6. Return to Name sort -> 2 groups restored
    pv.sort_by_column(ProcessesView.COL_NAME, Qt.SortOrder.AscendingOrder)
    assert [g[1] for g in pv.group_header_rows()] == ["app", "background"]

    # 7. Localization (EN)
    mgr.set("app.language", "en")
    qapp.processEvents()
    assert pv.group_header_rows()[0][2] == "Apps (2)"
    assert pv.group_header_rows()[1][2] == "Background Processes (2)"

    win.close()
    win.deleteLater()


def test_system_monitor_persistent_pid_and_publisher_caching(monkeypatch: pytest.MonkeyPatch) -> None:
    pe_calls: list[str] = []

    def _fake_pe(path: str) -> tuple[str, str]:
        pe_calls.append(path)
        return ("Mock Publisher", "Mock App")

    monkeypatch.setattr("core.system_monitor.read_pe_version_info", _fake_pe)

    mon = SystemMonitor()
    mon._is_windows = True  # Test PE caching regardless of host OS
    my_pid = os.getpid()

    snap1 = mon.get_snapshot()
    assert any(p.pid == my_pid for p in snap1.processes)
    assert my_pid in mon._proc_cache
    first_proc_obj = mon._proc_cache[my_pid].proc
    first_pe_count = len(pe_calls)

    # Insert a bogus dead PID to verify stale cache pruning
    mon._proc_cache[999_999_991] = mon._proc_cache[my_pid]

    snap2 = mon.get_snapshot()
    assert any(p.pid == my_pid for p in snap2.processes)
    assert mon._proc_cache[my_pid].proc is first_proc_obj
    assert len(pe_calls) == first_pe_count
    assert 999_999_991 not in mon._proc_cache


def test_processes_view_async_scan_off_ui_thread_and_no_overlap(qapp: QApplication) -> None:
    main_tid = threading.get_ident()
    started = threading.Event()
    release = threading.Event()
    worker_tids: list[int] = []
    call_count = 0

    class _SlowMonitor:
        def get_snapshot(self) -> SystemSnapshot:
            nonlocal call_count
            call_count += 1
            worker_tids.append(threading.get_ident())
            started.set()
            release.wait(timeout=2.0)
            return SystemSnapshot(
                processes=[
                    ProcessInfo(42, "Demo.exe", "Acme", "running", 1.5, 50.0, 0.5, "", category="app")
                ],
                total_cpu_percent=1.5,
                total_memory_percent=10.0,
                used_memory_gb=1.6,
                total_memory_gb=16.0,
                process_count=1,
            )

    pv = ProcessesView(system_monitor=_SlowMonitor())  # type: ignore[arg-type]
    assert started.wait(timeout=2.0)
    assert pv.is_scan_in_progress() is True

    # Rapid overlapping calls while scan is running must be skipped
    pv.refresh_processes()
    pv.refresh_processes()
    pv.refresh_processes()
    assert call_count == 1

    release.set()
    assert pv.wait_for_scan(timeout_ms=3000) is True
    assert pv.is_scan_in_progress() is False
    assert worker_tids == [worker_tids[0]]
    assert worker_tids[0] != main_tid
    assert pv.model.row_for_pid(42) >= 0

    pv.shutdown()
    pv.close()
    pv.deleteLater()


def test_processes_view_in_place_update_and_icon_negative_cache(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    missing_icon_exe = tmp_path / "null_icon.exe"
    missing_icon_exe.write_bytes(b"\x00" * 64)

    procs = [
        ProcessInfo(101, "Alpha.exe", "Acme", "running", 2.0, 100.0, 1.0, str(missing_icon_exe), category="app"),
        ProcessInfo(202, "Beta.exe", "Contoso", "running", 1.0, 50.0, 0.5, "", category="background"),
    ]
    fake_mon = _FakeMonitor(procs)

    icon_calls: list[str] = []

    def _fake_extractor(exe_path: str):
        icon_calls.append(exe_path)
        return None

    pv = ProcessesView(system_monitor=fake_mon, icon_extractor=_fake_extractor)  # type: ignore[arg-type]
    pv.show()
    assert pv.wait_for_scan() is True
    qapp.processEvents()

    # data(DecorationRole) must return fallback immediately without blocking UI
    t0 = time.perf_counter()
    _ = pv.model._icon_for_path(str(missing_icon_exe))
    _ = pv.model._icon_for_path(str(missing_icon_exe))
    _ = pv.model._icon_for_path(str(missing_icon_exe))
    assert (time.perf_counter() - t0) * 1000.0 < 5.0
    assert pv.wait_for_icons() is True

    # Negative cache: extractor called at most once per exe_path
    assert icon_calls == [str(missing_icon_exe)]
    assert pv.model._icon_cache[str(missing_icon_exe)] is None

    # Steady-state refresh must update in-place without modelReset and keep selection/scroll
    reset_count = 0

    def _inc_reset() -> None:
        nonlocal reset_count
        reset_count += 1

    pv.model.modelReset.connect(_inc_reset)

    target_row = pv.model.row_for_pid(101)
    pv.table.selectRow(target_row)
    pv.table.verticalScrollBar().setValue(0)
    fake_mon.procs = [
        ProcessInfo(101, "Alpha.exe", "Acme", "running", 33.3, 250.0, 5.0, str(missing_icon_exe), category="app"),
        ProcessInfo(202, "Beta.exe", "Contoso", "running", 4.4, 80.0, 0.8, "", category="background"),
    ]
    pv.refresh_processes()
    assert pv.wait_for_scan() is True
    qapp.processEvents()

    assert reset_count == 0
    assert pv.model.reset_count == 0
    assert pv.last_perf_metrics.update_kind == "inplace"
    assert pv.selected_process() is not None
    assert pv.selected_process().pid == 101
    assert pv.selected_process().cpu_percent == 33.3
    assert pv.model.index(target_row, ProcessesView.COL_CPU).data(Qt.ItemDataRole.DisplayRole) == "%33.3"

    pv.shutdown()
    pv.close()
    pv.deleteLater()


def test_processes_view_300_unique_exes_stress_under_16ms(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    from PySide6.QtGui import QImage
    from ui.theme.stylesheet import build_stylesheet

    exes: list[str] = []
    for i in range(300):
        p = tmp_path / f"stress_app_{i:03d}.exe"
        p.write_bytes(b"MZ")
        exes.append(str(p))

    base_procs = [
        ProcessInfo(
            pid=1000 + i,
            name=f"App{i:03d}.exe",
            publisher=f"Vendor {i % 10}",
            status="running",
            cpu_percent=round((i % 25) * 1.2, 1),
            memory_mb=round(40.0 + i * 1.5, 1),
            memory_percent=round((i % 15) * 0.4, 1),
            executable_path=exes[i],
            category="app" if i < 20 else "background",
            disk_mb_s=round((i % 12) * 0.5, 2),
            network_mbps=None,
            gpu_percent=round((i % 10) * 1.5, 1),
        )
        for i in range(300)
    ]
    fake_mon = _FakeMonitor(list(base_procs))

    small_img = QImage(16, 16, QImage.Format.Format_ARGB32)
    small_img.fill(0xFF4CC24E)
    extract_calls: list[str] = []

    def _fast_extractor(path: str):
        extract_calls.append(path)
        return small_img

    pv = ProcessesView(system_monitor=fake_mon, icon_extractor=_fast_extractor)  # type: ignore[arg-type]
    pv.setStyleSheet(build_stylesheet(DARK_TOKENS))
    pv.resize(1100, 700)
    pv.show()
    try:
        assert pv.wait_for_scan() is True
        qapp.processEvents()

        # 1. Initial load (< 16 ms, 0 resets)
        assert pv.model.rowCount() == 302  # 2 headers + 300 processes
        assert pv.model.reset_count == 0
        assert pv.last_perf_metrics.ui_update_ms < 16.0

        # Select a surviving process inside background group
        sel_row = pv.model.row_for_pid(1050)
        pv.table.selectRow(sel_row)
        assert pv.selected_process() is not None and pv.selected_process().pid == 1050

        # 2. Steady-state tick (inplace, < 16 ms, 0 resets)
        fake_mon.procs = [
            ProcessInfo(
                pid=p.pid,
                name=p.name,
                publisher=p.publisher,
                status=p.status,
                cpu_percent=round(p.cpu_percent + 0.3, 1),
                memory_mb=round(p.memory_mb + 1.0, 1),
                memory_percent=p.memory_percent,
                executable_path=p.executable_path,
                category=p.category,
                disk_mb_s=p.disk_mb_s,
                network_mbps=p.network_mbps,
                gpu_percent=p.gpu_percent,
            )
            for p in base_procs
        ]
        pv.refresh_processes()
        assert pv.wait_for_scan() is True
        assert pv.last_perf_metrics.update_kind == "inplace"
        assert pv.last_perf_metrics.ui_update_ms < 16.0
        assert pv.model.reset_count == 0
        assert pv.selected_process() is not None and pv.selected_process().pid == 1050

        # 3. Churn tick (remove 5 PIDs, add 5 new PIDs -> incremental, < 16 ms, 0 resets)
        churned = [p for p in fake_mon.procs if p.pid not in (1002, 1005, 1100, 1150, 1200)]
        for j in range(5):
            churned.append(
                ProcessInfo(
                    pid=9000 + j,
                    name=f"NewSpawn{j}.exe",
                    publisher="NewCo",
                    status="running",
                    cpu_percent=1.0,
                    memory_mb=20.0,
                    memory_percent=0.2,
                    executable_path=exes[j],
                    category="background",
                )
            )
        fake_mon.procs = churned
        pv.refresh_processes()
        assert pv.wait_for_scan() is True
        assert pv.last_perf_metrics.update_kind == "incremental"
        assert pv.last_perf_metrics.ui_update_ms < 16.0
        assert pv.model.reset_count == 0
        assert pv.selected_process() is not None and pv.selected_process().pid == 1050

        # 4. CPU-sort reorder tick (layout, < 16 ms, 0 resets, selection follows PID 1050)
        pv.sort_by_column(ProcessesView.COL_CPU, Qt.SortOrder.DescendingOrder)
        assert pv.model.reset_count == 0
        assert pv.selected_process() is not None and pv.selected_process().pid == 1050

        fake_mon.procs = [
            ProcessInfo(
                pid=p.pid,
                name=p.name,
                publisher=p.publisher,
                status=p.status,
                cpu_percent=round(99.0 - p.cpu_percent, 1),
                memory_mb=p.memory_mb,
                memory_percent=p.memory_percent,
                executable_path=p.executable_path,
                category=p.category,
                disk_mb_s=p.disk_mb_s,
                network_mbps=p.network_mbps,
                gpu_percent=p.gpu_percent,
            )
            for p in churned
        ]
        pv.refresh_processes()
        assert pv.wait_for_scan() is True
        assert pv.last_perf_metrics.update_kind == "layout"
        assert pv.last_perf_metrics.ui_update_ms < 16.0
        assert pv.model.reset_count == 0
        assert pv.selected_process() is not None and pv.selected_process().pid == 1050

        # 5. Scroll stress across 300 rows (model update & paint stay responsive)
        sb = pv.table.verticalScrollBar()
        steps = list(range(0, max(1, sb.maximum()), 150))[:25] or [0]
        t_scroll = time.perf_counter()
        for pos in steps:
            sb.setValue(pos)
            pv.table.viewport().repaint()
        avg_frame_ms = ((time.perf_counter() - t_scroll) * 1000.0) / len(steps)
        assert avg_frame_ms < 25.0

        assert pv.wait_for_icons() is True
        assert len(extract_calls) > 0
        assert pv.model.reset_count == 0
    finally:
        pv.shutdown()
        pv.close()
        pv.deleteLater()


def test_processes_view_resizable_columns_and_persistence(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    settings_path = tmp_path / "settings.json"
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, settings_path)
    fake_mon = _FakeMonitor([])

    pv1 = ProcessesView(settings_manager=mgr, system_monitor=fake_mon)  # type: ignore[arg-type]
    try:
        header1 = pv1.table.horizontalHeader()
        assert header1.stretchLastSection() is False
        for col in range(ProcessesView.COLUMN_COUNT):
            assert header1.sectionResizeMode(col) == QHeaderView.ResizeMode.Interactive

        custom_widths = {
            ProcessesView.COL_NAME: 310,
            ProcessesView.COL_PID: 95,
            ProcessesView.COL_PUBLISHER: 220,
            ProcessesView.COL_CPU: 105,
            ProcessesView.COL_MEMORY: 165,
            ProcessesView.COL_DISK: 118,
            ProcessesView.COL_NETWORK: 122,
            ProcessesView.COL_GPU: 98,
        }
        for col, w in custom_widths.items():
            header1.resizeSection(col, w)
        pv1.save_column_widths()
    finally:
        pv1.shutdown()
        pv1.close()
        pv1.deleteLater()

    mgr2 = SettingsManager(DEFAULT_SETTINGS_FILE, settings_path)
    pv2 = ProcessesView(settings_manager=mgr2, system_monitor=fake_mon)  # type: ignore[arg-type]
    try:
        header2 = pv2.table.horizontalHeader()
        assert header2.sectionSize(ProcessesView.COL_NAME) == 310
        assert header2.sectionSize(ProcessesView.COL_PID) == 95
        assert header2.sectionSize(ProcessesView.COL_PUBLISHER) == 220
        assert header2.sectionSize(ProcessesView.COL_CPU) == 105
        assert header2.sectionSize(ProcessesView.COL_MEMORY) == 165
        assert header2.sectionSize(ProcessesView.COL_DISK) == 118
        assert header2.sectionSize(ProcessesView.COL_NETWORK) == 122
        assert header2.sectionSize(ProcessesView.COL_GPU) == 98
    finally:
        pv2.shutdown()
        pv2.close()
        pv2.deleteLater()


def test_system_monitor_disk_network_and_gpu_fields() -> None:
    mon = SystemMonitor()
    try:
        snap1 = mon.get_snapshot()
        snap2 = mon.get_snapshot()
        for snap in (snap1, snap2):
            assert snap.total_disk_mb_s >= 0.0
            assert snap.total_network_mbps >= 0.0
            assert snap.total_gpu_percent is None or (0.0 <= snap.total_gpu_percent <= 100.0)
            for p in snap.processes:
                assert p.disk_mb_s >= 0.0
                assert p.network_mbps is None or p.network_mbps >= 0.0
                assert p.gpu_percent is None or (0.0 <= p.gpu_percent <= 100.0)
    finally:
        mon.close()


def test_processes_view_group_header_prominence_and_movable_columns(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    from ui.theme.tokens import LIGHT_TOKENS

    procs = [
        ProcessInfo(
            101, "ZetaApp.exe", "Acme Corp", "running", 25.0, 512.0, 18.0, "",
            category="app", disk_mb_s=12.0, gpu_percent=30.0,
        ),
        ProcessInfo(
            202, "BetaHelper.exe", "Contoso", "running", 1.2, 64.0, 1.5, "",
            category="background", disk_mb_s=0.0, gpu_percent=0.0,
        ),
    ]
    fake_mon = _FakeMonitor(procs)
    settings_path = tmp_path / "settings.json"
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, settings_path)

    pv1 = ProcessesView(settings_manager=mgr, system_monitor=fake_mon)  # type: ignore[arg-type]
    try:
        pv1.resize(1200, 640)
        pv1.show()
        assert pv1.wait_for_scan() is True
        qapp.processEvents()

        # 1. Prominent group header row height (38px) vs process row (29px) & high-contrast font
        assert pv1.table.rowHeight(0) == 38
        assert pv1.table.rowHeight(1) == 29
        assert pv1.table.rowHeight(2) == 38
        hdr_font = pv1.model.index(0, 0).data(Qt.ItemDataRole.FontRole)
        assert hdr_font.pixelSize() >= 15
        assert hdr_font.bold() is True
        assert pv1.model.index(0, 0).data(Qt.ItemDataRole.ForegroundRole).color().name().lower() == "#ffffff"
        assert pv1.model.index(0, 0).data(Qt.ItemDataRole.BackgroundRole).color().name().lower() == "#161616"

        pv1.apply_theme(LIGHT_TOKENS)
        assert pv1.model.index(0, 0).data(Qt.ItemDataRole.ForegroundRole).color().name().lower() == "#111111"
        assert pv1.model.index(0, 0).data(Qt.ItemDataRole.BackgroundRole).color().name().lower() == "#f0f0f0"
        pv1.apply_theme(DARK_TOKENS)

        # 2. Movable columns enabled including first section
        h1 = pv1.table.horizontalHeader()
        assert h1.sectionsMovable() is True
        assert h1.isFirstSectionMovable() is True

        # Move logical col 0 (Name) -> visual 3, logical col 4 (Memory) -> visual 1
        h1.moveSection(h1.visualIndex(ProcessesView.COL_NAME), 3)
        h1.moveSection(h1.visualIndex(ProcessesView.COL_MEMORY), 1)
        h1.resizeSection(ProcessesView.COL_CPU, 111)
        qapp.processEvents()

        expected_order = [h1.logicalIndex(v) for v in range(ProcessesView.COLUMN_COUNT)]
        anchor = h1.logicalIndex(0)
        span_rect = pv1.table.visualRect(pv1.model.index(0, anchor))
        assert span_rect.x() == 0
        assert span_rect.width() >= 700
        assert pv1.model.index(0, anchor).data(Qt.ItemDataRole.DisplayRole) == "Uygulamalar (1)"

        # Logical-column heatmap & sorting still accurate after move
        zeta_row = pv1._find_row_by_pid(101)
        assert (
            pv1.model.index(zeta_row, ProcessesView.COL_CPU)
            .data(Qt.ItemDataRole.BackgroundRole)
            .color()
            .name()
            == DARK_TOKENS.heatmap_high.lower()
        )
        pv1.sort_by_column(ProcessesView.COL_GPU, Qt.SortOrder.DescendingOrder)
        assert pv1.group_header_rows() == []
        assert pv1.model.process_at(0).pid == 101

        pv1.save_column_layout()
    finally:
        pv1.shutdown()
        pv1.close()
        pv1.deleteLater()

    # 3. Reload into fresh ProcessesView -> exact order & widths restored
    mgr2 = SettingsManager(DEFAULT_SETTINGS_FILE, settings_path)
    pv2 = ProcessesView(settings_manager=mgr2, system_monitor=fake_mon)  # type: ignore[arg-type]
    try:
        h2 = pv2.table.horizontalHeader()
        restored_order = [h2.logicalIndex(v) for v in range(ProcessesView.COLUMN_COUNT)]
        assert restored_order == expected_order
        assert h2.sectionSize(ProcessesView.COL_CPU) == 111
        assert pv2.model._group_anchor_col == h2.logicalIndex(0)
    finally:
        pv2.shutdown()
        pv2.close()
        pv2.deleteLater()
