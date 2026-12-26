"""`core/ai_ram_engine.py` kapsamlı birim testleri (`tests/test_ai_ram_engine.py`)."""

from __future__ import annotations

from pathlib import Path

from core.ai_ram_engine import AiRamEngine
from core.app_database import AppDatabase
from core.process_manager import TerminationResult
from core.system_monitor import ProcessInfo, SystemSnapshot
from services.settings_service import DEFAULT_SETTINGS_FILE, SettingsManager
from services.system_integration import TelemetryLogger


class _StubProcessManager:
    def __init__(self, settings: SettingsManager) -> None:
        self.settings = settings
        self.terminated: list[int] = []

    def check_protection(
        self,
        pid: int,
        name: str,
        *,
        active_window_pid: int | None = None,
    ) -> tuple[bool, str]:
        name_low = (name or "").strip().lower()
        if name_low in {"csrss.exe", "svchost.exe", "system"}:
            return (True, "critical_system")
        wl = self.settings.get("security.whitelist_apps", [])
        if isinstance(wl, list) and name_low in {str(x).strip().lower() for x in wl}:
            return (True, "whitelist")
        if bool(self.settings.get("security.protect_system_and_active_window", True)):
            if active_window_pid is not None and pid == active_window_pid:
                return (True, "active_window")
        return (False, "")

    def terminate_process(
        self,
        pid: int,
        name: str = "",
        *,
        force: bool = False,
        allow_protected: bool = False,
        active_window_pid: int | None = None,
    ) -> TerminationResult:
        prot, reason = self.check_protection(pid, name, active_window_pid=active_window_pid)
        if prot and not allow_protected:
            return TerminationResult(success=False, pid=pid, error_code="protected", protection_reason=reason)
        self.terminated.append(pid)
        return TerminationResult(success=True, pid=pid, method_used="kill" if force else "terminate")


def _make_snapshot(ram_pct: float, procs: list[ProcessInfo]) -> SystemSnapshot:
    return SystemSnapshot(
        processes=procs,
        total_cpu_percent=12.0,
        total_memory_percent=ram_pct,
        used_memory_gb=round(16.0 * ram_pct / 100.0, 2),
        total_memory_gb=16.0,
        process_count=len(procs),
    )


def _sample_procs() -> list[ProcessInfo]:
    return [
        ProcessInfo(101, "csrss.exe", "Microsoft", "running", 0.2, 40.0, 0.2, ""),
        ProcessInfo(102, "vgc.exe", "Riot Games", "running", 0.2, 55.0, 0.3, ""),
        ProcessInfo(103, "Code.exe", "Microsoft", "running", 1.0, 600.0, 3.7, ""),
        ProcessInfo(104, "GoogleUpdate.exe", "Google", "running", 0.1, 80.0, 0.5, ""),
        ProcessInfo(105, "jusched.exe", "Oracle", "running", 0.0, 30.0, 0.2, ""),
        ProcessInfo(106, "my_bloat.exe", "", "running", 0.1, 150.0, 0.9, ""),
        ProcessInfo(107, "safe_user.exe", "", "running", 0.1, 120.0, 0.7, ""),
    ]


def test_engine_normal_warning_sensitivity_and_idle(tmp_path: Path) -> None:
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings.json")
    mgr.set("ai.ram_warning_percent", 75)
    mgr.set("ai.ram_critical_oom_percent", 90)
    mgr.set("ai.background_idle_minutes", 10)
    mgr.set("ai.sensitivity_mode", "conservative")
    mgr.set("ai.intervention_mode", "ask_user")
    mgr.add_list_item("security.whitelist_apps", "safe_user.exe")
    mgr.add_list_item("security.blacklist_apps", "my_bloat.exe")
    mgr.set("security.blacklist_enabled", True)

    db = AppDatabase()
    pm = _StubProcessManager(mgr)
    engine = AiRamEngine(mgr, db, pm, fullscreen_detector=lambda: False)  # type: ignore[arg-type]

    snap_low = _make_snapshot(55.0, _sample_procs())
    d_norm = engine.evaluate_snapshot(snap_low, now=1000.0, active_window_pid=104)
    assert d_norm.trigger == "normal"
    assert d_norm.candidates == []

    # At t=1000, idle time is 0 -> conservative only includes blacklisted non-protected candidate
    snap_warn = _make_snapshot(80.0, _sample_procs())
    d_warn = engine.evaluate_snapshot(snap_warn, now=1000.0, active_window_pid=104)
    assert d_warn.trigger == "warning"
    assert [c.process.pid for c in d_warn.candidates] == [106]

    # After 11 minutes idle, active foreground window (104) MUST be skipped while blacklisted (106) stays
    d_idle_fg = engine.evaluate_snapshot(snap_warn, now=1000.0 + 660.0, active_window_pid=104)
    assert [c.process.pid for c in d_idle_fg.candidates] == [106]
    # Once 104 is no longer foreground, GoogleUpdate (80MB >= 40MB) joins; jusched (30MB < 40MB) stays out
    engine._last_prompt_at = -1e9
    d_idle = engine.evaluate_snapshot(snap_warn, now=1700.0, active_window_pid=999)
    pids = [c.process.pid for c in d_idle.candidates]
    assert 106 in pids and 104 in pids
    assert 105 not in pids  # < 40MB in conservative
    assert 101 not in pids and 102 not in pids and 103 not in pids and 107 not in pids

    # Aggressive mode lowers threshold to 10MB -> jusched included
    engine._last_prompt_at = -1e9
    mgr.set("ai.sensitivity_mode", "aggressive")
    d_agg = engine.evaluate_snapshot(snap_warn, now=1710.0, active_window_pid=999)
    assert 105 in [c.process.pid for c in d_agg.candidates]

    # Approve candidates closes only safe selected targets
    closed, failed, freed = engine.approve_candidates(d_agg.candidates, active_window_pid=999)
    assert set(closed) == {104, 105, 106}
    assert failed == []
    assert freed == 260.0


def test_engine_never_close_gaming_defer_auto_and_oom_override(tmp_path: Path) -> None:
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings.json")
    mgr.set("ai.ram_warning_percent", 75)
    mgr.set("ai.ram_critical_oom_percent", 90)
    mgr.set("ai.background_idle_minutes", 0)
    mgr.set("system.gaming_fullscreen_mode", True)

    logger = TelemetryLogger(settings_manager=mgr, log_path=tmp_path / "ai_events.jsonl")
    db = AppDatabase()
    pm = _StubProcessManager(mgr)
    engine = AiRamEngine(
        mgr,
        db,
        pm,  # type: ignore[arg-type]
        fullscreen_detector=lambda: True,
        telemetry_logger=logger,
    )

    # 1. never_close at warning RAM -> no prompt, no termination
    mgr.set("ai.intervention_mode", "never_close")
    d_never = engine.evaluate_snapshot(_make_snapshot(82.0, _sample_procs()), now=100.0)
    assert d_never.trigger == "warning"
    assert d_never.candidates == []
    assert d_never.closed_pids == []

    # 2. auto mode while fullscreen game is active -> deferred
    mgr.set("ai.intervention_mode", "auto")
    d_defer = engine.evaluate_snapshot(_make_snapshot(82.0, _sample_procs()), now=200.0)
    assert d_defer.deferred_fullscreen is True
    assert d_defer.closed_pids == []
    assert pm.terminated == []

    # 3. Critical OOM overrides BOTH never_close AND gaming_fullscreen_mode, yet NEVER touches untouchable/whitelist/essential
    mgr.set("ai.intervention_mode", "never_close")
    mgr.add_list_item("security.whitelist_apps", "safe_user.exe")
    d_oom = engine.evaluate_snapshot(_make_snapshot(94.0, _sample_procs()), now=300.0, active_window_pid=999)
    assert d_oom.trigger == "oom_critical"
    assert set(d_oom.closed_pids) == {104, 105}
    assert 101 not in d_oom.closed_pids
    assert 102 not in d_oom.closed_pids
    assert 103 not in d_oom.closed_pids
    assert 107 not in d_oom.closed_pids
    assert len(logger.read_events()) == 1

    # 4. Reset clears history, idle tracker, and telemetry log
    engine.reset_ai_data()
    assert engine.history() == []
    assert logger.read_events() == []


def test_engine_auto_mode_closes_when_not_fullscreen(tmp_path: Path) -> None:
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings.json")
    mgr.set("ai.ram_warning_percent", 75)
    mgr.set("ai.ram_critical_oom_percent", 92)
    mgr.set("ai.background_idle_minutes", 0)
    mgr.set("ai.intervention_mode", "auto")
    mgr.set("system.gaming_fullscreen_mode", True)

    db = AppDatabase()
    pm = _StubProcessManager(mgr)
    engine = AiRamEngine(mgr, db, pm, fullscreen_detector=lambda: False)  # type: ignore[arg-type]

    d = engine.evaluate_snapshot(_make_snapshot(76.0, _sample_procs()), now=50.0, active_window_pid=999)
    assert d.trigger == "warning"
    assert d.mode == "auto"
    assert 104 in d.closed_pids
    assert 101 not in d.closed_pids and 102 not in d.closed_pids


def test_oom_sorts_highest_ram_first_and_end_to_end_ui_history(tmp_path: Path, qapp) -> None:
    from services.localization_service import LocalizationManager
    from services.system_integration import AutostartManager
    from ui.main_window import MainWindow

    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings.json")
    mgr.set("ai.ram_warning_percent", 75)
    mgr.set("ai.ram_critical_oom_percent", 90)
    mgr.set("ai.background_idle_minutes", 0)
    mgr.set("ai.intervention_mode", "never_close")
    mgr.set("system.notification_preference", "in_app")
    mgr.add_list_item("security.whitelist_apps", "safe_user.exe")

    db = AppDatabase()
    pm = _StubProcessManager(mgr)
    engine = AiRamEngine(mgr, db, pm, fullscreen_detector=lambda: True)  # type: ignore[arg-type]

    # OOM: 104 (80MB) and 105 (30MB) -> highest RAM first; even if 104 is foreground, OOM closes it
    # while untouchable (102), system (101), essential (103), whitelist (107) stay untouched
    snap_oom = _make_snapshot(95.0, _sample_procs())
    d_oom = engine.evaluate_snapshot(snap_oom, now=500.0, active_window_pid=104)
    assert d_oom.trigger == "oom_critical"
    assert [c.process.pid for c in d_oom.candidates[:2]] == [104, 105]
    assert d_oom.closed_pids == [104, 105]
    assert engine.total_freed_mb() == 110.0
    assert len(engine.interventions()) == 1

    # MainWindow approval dialog + live history + rescued badge
    loc = LocalizationManager(initial_language="tr")
    win = MainWindow(
        settings_manager=mgr,
        localization=loc,
        initial_tab="ai",
        app_database=db,
        process_manager=pm,  # type: ignore[arg-type]
        autostart_manager=AutostartManager(os_name="Linux", autostart_dir=tmp_path / "auto"),
        telemetry_logger=TelemetryLogger(mgr, log_path=tmp_path / "ai_events.jsonl"),
        tray_available_override=False,
    )
    try:
        win.show()
        qapp.processEvents()
        win.ai_engine = engine
        win.ai_view.bind_engine(engine)
        win.ai_view.set_view_mode("history")
        qapp.processEvents()
        assert win.ai_view.table.rowCount() == 1
        assert "110.0 MB" in win.ai_view.reclaimed_badge.text()

        # Ask-user approval dialog flow (disable gaming fullscreen deferral for this step)
        mgr.set("system.gaming_fullscreen_mode", False)
        mgr.set("ai.intervention_mode", "ask_user")
        engine._last_prompt_at = -1e9
        d_ask = engine.evaluate_snapshot(_make_snapshot(82.0, _sample_procs()), now=900.0, active_window_pid=999)
        assert d_ask.candidates
        win._on_ai_approval_requested(d_ask)
        qapp.processEvents()
        assert win.in_app_banner.isVisible() is True
        assert win.banner_details_btn.isVisible() is True

        dlg = win.open_approval_dialog(d_ask)
        qapp.processEvents()
        assert dlg.table.rowCount() == len(d_ask.candidates)
        dlg.approve_btn.click()
        qapp.processEvents()
        assert len(engine.interventions()) == 2
        assert win.ai_view.table.rowCount() == 2

        # Reset clears history and badge
        mgr.request_ai_data_reset()
        qapp.processEvents()
        assert win.ai_view.table.rowCount() == 0
        assert "0.0 MB" in win.ai_view.reclaimed_badge.text()
    finally:
        win.force_close()
        qapp.processEvents()
