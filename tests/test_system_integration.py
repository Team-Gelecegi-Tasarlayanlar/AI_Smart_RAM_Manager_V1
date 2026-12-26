"""Sistem entegrasyonu, tepsi, otomatik başlatma, bildirim, telemetri, `main.py` ve Linux yol testleri."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

import main as app_main
from core.performance_monitor import PerformanceMonitor
from core.system_monitor import classify_process_category, get_visible_window_pids
from services.localization_service import LocalizationManager
from services.settings_service import DEFAULT_SETTINGS_FILE, SettingsManager
from services.system_integration import (
    AUTOSTART_VALUE_NAME,
    LINUX_AUTOSTART_FILENAME,
    AutostartManager,
    NotificationDispatcher,
    TelemetryLogger,
)
from ui.main_window import MainWindow


class _FakeRegKey:
    def __init__(self, store: dict[str, str]) -> None:
        self._store = store

    def __enter__(self) -> _FakeRegKey:
        return self

    def __exit__(self, *_args) -> None:
        return None


class _FakeWinreg:
    HKEY_CURRENT_USER = 1
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def OpenKey(self, *_args) -> _FakeRegKey:
        return _FakeRegKey(self.values)

    def CreateKeyEx(self, *_args) -> _FakeRegKey:
        return _FakeRegKey(self.values)

    def QueryValueEx(self, _key: _FakeRegKey, name: str) -> tuple[str, int]:
        if name not in self.values:
            raise FileNotFoundError(name)
        return (self.values[name], self.REG_SZ)

    def SetValueEx(self, _key: _FakeRegKey, name: str, _res: int, _t: int, val: str) -> None:
        self.values[name] = val

    def DeleteValue(self, _key: _FakeRegKey, name: str) -> None:
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]


def test_autostart_manager_windows_and_linux(tmp_path: Path) -> None:
    fake_reg = _FakeWinreg()
    win_auto = AutostartManager(
        os_name="Windows",
        command='"python.exe" "main.py"',
        winreg_module=fake_reg,
    )
    assert win_auto.is_enabled() is False
    assert win_auto.set_enabled(True) is True
    assert win_auto.is_enabled() is True
    assert fake_reg.values[AUTOSTART_VALUE_NAME] == '"python.exe" "main.py"'
    assert win_auto.set_enabled(False) is True
    assert win_auto.is_enabled() is False

    linux_dir = tmp_path / "autostart"
    linux_auto = AutostartManager(
        os_name="Linux",
        command='"/usr/bin/python3" "/app/main.py"',
        autostart_dir=linux_dir,
    )
    assert linux_auto.is_enabled() is False
    assert linux_auto.set_enabled(True) is True
    desktop_file = linux_dir / LINUX_AUTOSTART_FILENAME
    assert desktop_file.is_file()
    assert "X-GNOME-Autostart-enabled=true" in desktop_file.read_text(encoding="utf-8")
    assert linux_auto.is_enabled() is True
    assert linux_auto.set_enabled(False) is True
    assert not desktop_file.exists()


def test_telemetry_logger_enabled_retention_and_clear(tmp_path: Path) -> None:
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings.json")
    log_path = tmp_path / "logs" / "ai_events.jsonl"
    logger = TelemetryLogger(settings_manager=mgr, log_path=log_path)

    now = time.time()
    mgr.set("data.telemetry_enabled", False)
    assert logger.record_event("test", {"a": 1}, now=now) is False
    assert logger.read_events() == []

    mgr.set("data.telemetry_enabled", True)
    assert logger.record_event("old_40d", {"n": 1}, now=now - 40 * 86400) is True
    assert logger.record_event("mid_15d", {"n": 2}, now=now - 15 * 86400) is True
    assert logger.record_event("new_2d", {"n": 3}, now=now - 2 * 86400) is True
    assert len(logger.read_events()) == 3

    # unlimited keeps everything
    assert logger.prune_old_logs("unlimited", now=now) == 0
    assert len(logger.read_events()) == 3

    # 30d prunes 40d event
    assert logger.prune_old_logs("30d", now=now) == 1
    assert [e["event"] for e in logger.read_events()] == ["mid_15d", "new_2d"]

    # 7d prunes 15d event
    assert logger.prune_old_logs("7d", now=now) == 1
    assert [e["event"] for e in logger.read_events()] == ["new_2d"]

    logger.clear_logs()
    assert logger.read_events() == []
    assert not log_path.exists()


def test_notification_dispatcher_modes(tmp_path: Path) -> None:
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings.json")
    received: list[tuple[str, str, str]] = []
    dispatcher = NotificationDispatcher(mgr)
    dispatcher.in_app_requested.connect(lambda t, m, lv: received.append((t, m, lv)))

    # silent suppresses
    mgr.set("system.notification_preference", "silent")
    assert dispatcher.notify("Title", "Body") == "suppressed"
    assert received == []

    # in_app emits banner signal
    mgr.set("system.notification_preference", "in_app")
    assert dispatcher.notify("Title", "InApp Body", level="warning") == "in_app"
    assert received == [("Title", "InApp Body", "warning")]

    # desktop_toast without visible tray falls back to in_app
    received.clear()
    mgr.set("system.notification_preference", "desktop_toast")
    assert dispatcher.notify("Toast", "Fallback") == "in_app"
    assert received == [("Toast", "Fallback", "info")]

    # desktop_toast with visible tray calls showMessage
    shown: list[tuple[str, str]] = []

    class _FakeTray:
        def isVisible(self) -> bool:
            return True

        def showMessage(self, title: str, msg: str, *_args) -> None:
            shown.append((title, msg))

    dispatcher.set_tray_icon(_FakeTray())  # type: ignore[arg-type]
    assert dispatcher.notify("Hi", "Tray Msg") == "desktop_toast"
    assert shown == [("Hi", "Tray Msg")]


def test_main_window_tray_autostart_and_ai_reset_wiring(tmp_path: Path, qapp: QApplication) -> None:
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings.json")
    fake_reg = _FakeWinreg()
    fake_auto = AutostartManager(os_name="Windows", command="test.exe", winreg_module=fake_reg)
    logger = TelemetryLogger(settings_manager=mgr, log_path=tmp_path / "ai_events.jsonl")
    logger.record_event("sample", {"ok": True})

    win = MainWindow(
        settings_manager=mgr,
        localization=LocalizationManager(initial_language="tr"),
        initial_tab="settings",
        autostart_manager=fake_auto,
        telemetry_logger=logger,
        tray_available_override=False,
    )
    try:
        win.show()
        qapp.processEvents()

        # Autostart toggled via settings updates AutostartManager
        assert fake_auto.is_enabled() is False
        mgr.set("system.start_with_os", True)
        assert fake_auto.is_enabled() is True
        mgr.set("system.start_with_os", False)
        assert fake_auto.is_enabled() is False

        # AI data reset clears telemetry log and triggers banner/notification
        mgr.set("system.notification_preference", "in_app")
        mgr.request_ai_data_reset()
        qapp.processEvents()
        assert logger.read_events() == []
        assert win.in_app_banner.isVisible() is True
        assert "sıfırlandı" in win.banner_body_label.text()

        win.dismiss_banner()
        assert win.in_app_banner.isVisible() is False
    finally:
        win.force_close()
        qapp.processEvents()


def test_main_py_parse_args_and_startup_smoke(monkeypatch, qapp: QApplication) -> None:
    args = app_main.parse_args(["--tab", "ai"])
    assert args.tab == "ai"
    assert app_main.parse_args([]).tab is None

    created: dict[str, object] = {}

    class _FakeMainWindow:
        def __init__(self, **kwargs) -> None:
            created.update(kwargs)

        def show(self) -> None:
            created["shown"] = True

    monkeypatch.setattr(app_main, "MainWindow", _FakeMainWindow)
    monkeypatch.setattr(app_main, "set_windows_app_user_model_id", lambda: None)
    monkeypatch.setattr(QApplication, "exec", lambda _self: 0)
    monkeypatch.setattr(sys, "argv", ["main.py"])

    rc = app_main.main(["--tab", "performance"])
    assert rc == 0
    assert created["initial_tab"] == "performance"
    assert created["start_background_engine"] is True
    assert created["shown"] is True


def test_linux_system_and_performance_monitor_mocked_paths(monkeypatch) -> None:
    # 1. Linux visible window PIDs via wmctrl mock
    def fake_run(cmd, **_kw):
        if cmd[0] == "wmctrl":
            return SimpleNamespace(
                returncode=0,
                stdout="0x02000001  0 4242 host Firefox\n0x02000002 -1 1111 host Panel\n",
            )
        return SimpleNamespace(returncode=1, stdout="")

    monkeypatch.setattr(os, "name", "posix", raising=False)
    monkeypatch.setattr("core.system_monitor.platform.system", lambda: "Linux")
    monkeypatch.setattr("core.system_monitor.shutil.which", lambda name: "/usr/bin/wmctrl" if name == "wmctrl" else None)
    monkeypatch.setattr(subprocess, "run", fake_run)

    pids = get_visible_window_pids(os_name="Linux")
    assert 4242 in pids
    assert classify_process_category(4242, "firefox", visible_pids=pids, os_name="Linux") == "app"
    assert classify_process_category(1111, "systemd", visible_pids=pids, os_name="Linux") == "background"

    # 2. PerformanceMonitor Linux sample_once fallback contract
    mon = PerformanceMonitor(enable_async_static=False)
    try:
        snap = mon.sample_once()
        assert snap.cpu.physical_cores >= 1
        assert snap.memory.total_gb > 0.0
    finally:
        mon.close()
