"""`AI_Smart_RAM_Manager_DataBase/app_database.json`, `core/app_database.py` ve `ui/views/ai_view.py` testleri."""

from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from core.app_database import (
    DEFAULT_APP_DB_PATH,
    VALID_CLASSIFICATIONS,
    AppDatabase,
)
from core.process_manager import TerminationResult
from core.system_monitor import ProcessInfo, SystemSnapshot
from services.localization_service import LocalizationManager
from services.settings_service import DEFAULT_SETTINGS_FILE, VALID_TABS, SettingsManager
from ui.main_window import MainWindow
from ui.views.ai_view import ENTRY_ROLE, AiView


def test_app_database_schema_uniqueness_and_coverage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert DEFAULT_APP_DB_PATH.is_absolute()
    assert DEFAULT_APP_DB_PATH.parent.name == "AI_Smart_RAM_Manager_DataBase"
    assert DEFAULT_APP_DB_PATH.name == "app_database.json"
    assert DEFAULT_APP_DB_PATH.is_file()
    assert not (DEFAULT_APP_DB_PATH.parent.parent / "data" / "app_database.json").exists()

    defaults = json.loads(DEFAULT_SETTINGS_FILE.read_text(encoding="utf-8"))
    assert defaults["data"]["app_database_path"] == "AI_Smart_RAM_Manager_DataBase/app_database.json"

    # Göreli yol farklı çalışma dizininden de proje köküne göre çözümlenmeli
    monkeypatch.chdir(tmp_path)
    assert AppDatabase("AI_Smart_RAM_Manager_DataBase/app_database.json").db_path == DEFAULT_APP_DB_PATH
    assert AppDatabase().db_path == DEFAULT_APP_DB_PATH

    raw = json.loads(DEFAULT_APP_DB_PATH.read_text(encoding="utf-8"))
    assert raw["schema_version"] == 1
    apps = raw["apps"]
    assert len(apps) >= 80

    seen_ids: set[str] = set()
    seen_procs: dict[str, str] = {}
    counts = {"untouchable": 0, "essential": 0, "unnecessary": 0}

    for entry in apps:
        eid = entry["id"]
        assert eid not in seen_ids, f"Duplicate id: {eid}"
        seen_ids.add(eid)
        assert entry["display_name"].strip()
        assert entry["company"].strip()
        assert entry["app_type"].strip()
        assert entry["classification"] in VALID_CLASSIFICATIONS
        assert entry["reason"].strip()
        assert entry["reason_tr"].strip()
        assert len(entry["process_names"]) >= 1
        assert len(entry["platforms"]) >= 1
        counts[entry["classification"]] += 1
        for pname in entry["process_names"]:
            key = pname.strip().lower()
            assert key not in seen_procs, f"Duplicate process name '{key}' in {seen_procs[key]} and {eid}"
            seen_procs[key] = eid

    assert len(seen_procs) >= 180
    assert counts["untouchable"] >= 20
    assert counts["essential"] >= 20
    assert counts["unnecessary"] >= 20


def test_app_database_matching_and_safety_precedence(tmp_path: Path) -> None:
    db = AppDatabase()
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings.json")
    mgr.set("security.blacklist_enabled", True)
    # Try to maliciously blacklist Riot Vanguard & CS2 -> MUST remain untouchable!
    mgr.add_list_item("security.blacklist_apps", "vgc.exe")
    mgr.add_list_item("security.blacklist_apps", "cs2.exe")
    # Blacklist a custom unknown app -> becomes unnecessary
    mgr.add_list_item("security.blacklist_apps", "mybloat.exe")
    # Whitelist an unnecessary updater -> becomes untouchable
    mgr.add_list_item("security.whitelist_apps", "jusched.exe")

    snap = SystemSnapshot(
        processes=[
            ProcessInfo(101, "vgc.exe", "Riot Games", "running", 0.2, 45.0, 0.3, ""),
            ProcessInfo(102, "cs2.exe", "Valve", "running", 35.0, 4200.0, 12.0, ""),
            ProcessInfo(103, "Code.exe", "Microsoft", "running", 3.0, 650.0, 2.0, ""),
            ProcessInfo(104, "GoogleUpdate.exe", "Google", "running", 0.1, 28.0, 0.1, ""),
            ProcessInfo(105, "jusched.exe", "Oracle", "running", 0.0, 15.0, 0.05, ""),
            ProcessInfo(106, "mybloat.exe", "", "running", 0.4, 92.0, 0.3, ""),
            ProcessInfo(107, "custom_unknown.exe", "", "running", 0.1, 20.0, 0.05, ""),
        ],
        total_cpu_percent=38.8,
        total_memory_percent=50.0,
        used_memory_gb=16.0,
        total_memory_gb=32.0,
        process_count=7,
    )

    summary = db.classify_snapshot(snap, settings_manager=mgr, lang="tr")
    by_pid = {it.pid: it for it in summary.items}

    # Anti-cheat and games are ALWAYS untouchable even if blacklisted
    assert by_pid[101].classification == "untouchable" and by_pid[101].can_terminate is False
    assert by_pid[102].classification == "untouchable" and by_pid[102].can_terminate is False
    # Essential dev tool
    assert by_pid[103].classification == "essential" and by_pid[103].can_terminate is True
    # Unnecessary updater
    assert by_pid[104].classification == "unnecessary" and by_pid[104].can_terminate is True
    # Whitelisted updater promoted to untouchable
    assert by_pid[105].classification == "untouchable" and by_pid[105].can_terminate is False
    # Blacklisted custom app
    assert by_pid[106].classification == "unnecessary" and by_pid[106].source == "blacklist"
    # Unknown process
    assert by_pid[107].classification == "unknown"

    assert summary.untouchable_count == 3
    assert summary.essential_count == 1
    assert summary.unnecessary_count == 2
    assert summary.unknown_count == 1
    assert summary.reclaimable_ram_mb == pytest.approx(120.0, abs=0.1)


def test_performance_rename_ai_tab_persistence_and_modes(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    assert "ai" in VALID_TABS

    snap = SystemSnapshot(
        processes=[
            ProcessInfo(201, "vgc.exe", "Riot Games", "running", 0.1, 40.0, 0.2, ""),
            ProcessInfo(202, "Discord.exe", "Discord", "running", 1.2, 320.0, 1.0, ""),
            ProcessInfo(203, "steamwebhelper.exe", "Valve", "running", 0.8, 410.0, 1.3, ""),
            ProcessInfo(204, "AdobeUpdateService.exe", "Adobe", "running", 0.1, 60.0, 0.2, ""),
        ],
        total_cpu_percent=2.2,
        total_memory_percent=20.0,
        used_memory_gb=6.4,
        total_memory_gb=32.0,
        process_count=4,
    )

    terminated_pids: list[int] = []

    class _FakeMon:
        def get_snapshot(self) -> SystemSnapshot:
            return snap

    class _FakePM:
        def open_system_run_dialog(self, **_kw):
            return None

        def terminate_process(self, pid: int, name: str = "", **_kw):
            terminated_pids.append(pid)
            return TerminationResult(success=True, pid=pid, method_used="terminate", message="ok")

    settings_path = tmp_path / "settings.json"
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, settings_path)
    loc = LocalizationManager(initial_language="tr")

    win = MainWindow(
        settings_manager=mgr,
        localization=loc,
        initial_tab="ai",
        system_monitor=_FakeMon(),  # type: ignore[arg-type]
        process_manager=_FakePM(),  # type: ignore[arg-type]
    )
    try:
        win.show()
        qapp.processEvents()

        # 1. Performans renamed (no "& AI") and AI tab present
        assert win.sidebar.items()["performance"].label_text == "Performans"
        assert "ai" in win.sidebar.items()
        assert win.sidebar.items()["ai"].label_text == "AI"
        assert win.title_bar.is_search_visible() is True

        ai_view = win.ai_view
        assert isinstance(ai_view, AiView)
        assert ai_view.wait_for_scan() is True
        qapp.processEvents()
        assert ai_view.table.rowCount() == 4

        # 2. Category filter cards
        ai_view.set_category_filter("unnecessary")
        visible_unnec = [
            ai_view.table.item(r, 0).data(ENTRY_ROLE).pid
            for r in range(ai_view.table.rowCount())
            if not ai_view.table.isRowHidden(r)
        ]
        assert set(visible_unnec) == {203, 204}
        ai_view.set_category_filter("all")

        # 3. Search filters live processes and database catalog
        win.title_bar.search_box.line_edit.setText("steam")
        qapp.processEvents()
        visible_search = [
            ai_view.table.item(r, 0).data(ENTRY_ROLE).pid
            for r in range(ai_view.table.rowCount())
            if not ai_view.table.isRowHidden(r)
        ]
        assert visible_search == [203]
        win.title_bar.search_box.line_edit.setText("")

        # Switch to catalog view and verify search
        ai_view.set_view_mode("catalog")
        assert ai_view.table.rowCount() >= 80
        ai_view.set_filter_text("vanguard")
        visible_cat = [
            ai_view.table.item(r, 0).data(ENTRY_ROLE).id
            for r in range(ai_view.table.rowCount())
            if not ai_view.table.isRowHidden(r)
        ]
        assert "ac_riot_vanguard" in visible_cat
        ai_view.set_filter_text("")
        ai_view.set_view_mode("live")

        # 4. Untouchable cannot be ended manually
        for r in range(ai_view.table.rowCount()):
            if ai_view.table.item(r, 0).data(ENTRY_ROLE).pid == 201:
                ai_view.table.selectRow(r)
                break
        assert ai_view.end_selected_btn.isEnabled() is False
        assert ai_view.end_selected_process() is False
        assert terminated_pids == []

        # 5. Intervention modes: never_close (and legacy "manual") -> no close, no prompt, button disabled
        mgr.set("ai.intervention_mode", "never_close")
        qapp.processEvents()
        assert "Hiç Kapatma" in ai_view.mode_badge.text()
        assert ai_view.clean_btn.isEnabled() is False
        assert ai_view.clean_recommended(ask_confirmation=True) == 0
        assert terminated_pids == []

        mgr.set("ai.intervention_mode", "manual")
        qapp.processEvents()
        assert ai_view.intervention_mode() == "never_close"
        assert mgr.get("ai.intervention_mode") == "never_close"
        assert ai_view.clean_btn.isEnabled() is False
        assert ai_view.clean_recommended(ask_confirmation=True) == 0
        assert terminated_pids == []

        # Legacy "automatic" normalizes to "auto" -> closes only unnecessary
        mgr.set("ai.intervention_mode", "automatic")
        qapp.processEvents()
        assert ai_view.intervention_mode() == "auto"
        assert mgr.get("ai.intervention_mode") == "auto"
        assert ai_view.clean_btn.isEnabled() is True
        assert "Otomatik" in ai_view.mode_badge.text()
        assert ai_view.clean_recommended(ask_confirmation=False) == 2
        assert set(terminated_pids) == {203, 204}
        assert 201 not in terminated_pids and 202 not in terminated_pids

        # 6. Localization TR -> EN
        mgr.set("app.language", "en")
        qapp.processEvents()
        assert win.sidebar.items()["performance"].label_text == "Performance"
        assert ai_view.clean_btn.text() == "Clean Recommended"
        assert "Automatic" in ai_view.mode_badge.text()
        mgr.set("ai.intervention_mode", "never_close")
        qapp.processEvents()
        assert "Never Close" in ai_view.mode_badge.text()

        # 7. last_active_tab persistence for "ai"
        win.switch_tab("ai", animate=False, persist=True)
        assert mgr.get("app.last_active_tab") == "ai"
    finally:
        win.close()
        win.deleteLater()

    mgr2 = SettingsManager(DEFAULT_SETTINGS_FILE, settings_path)
    assert mgr2.resolve_startup_tab() == "ai"
