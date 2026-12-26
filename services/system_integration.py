"""Sistem entegrasyonu: otomatik başlatma, yerel telemetri/log ve bildirim dağıtıcısı."""

from __future__ import annotations

import json
import os
import platform
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QSystemTrayIcon

from core.paths import get_launch_command, get_telemetry_log_path

DEFAULT_TELEMETRY_LOG_PATH = get_telemetry_log_path()
AUTOSTART_VALUE_NAME = "AISmartRAMManager"
LINUX_AUTOSTART_FILENAME = "ai-smart-ram-manager.desktop"
WINDOWS_RUN_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _parse_retention_seconds(retention: str | None) -> float | None:
    token = str(retention or "30d").strip().lower()
    if token == "unlimited":
        return None
    if token == "7d":
        return 7.0 * 86400.0
    if token == "30d":
        return 30.0 * 86400.0
    if token.endswith("d") and token[:-1].isdigit():
        return float(int(token[:-1])) * 86400.0
    return 30.0 * 86400.0


def _default_launch_command() -> str:
    return get_launch_command()


class AutostartManager:
    """Windows (`HKCU\\...\\Run`) ve Linux (`XDG Autostart`) otomatik başlatma yöneticisi."""

    def __init__(
        self,
        *,
        os_name: str | None = None,
        command: str | None = None,
        winreg_module: Any | None = None,
        autostart_dir: Path | None = None,
    ) -> None:
        self.os_name = (os_name or platform.system()).strip().lower()
        self.command = command or _default_launch_command()
        self._winreg = winreg_module
        self._autostart_dir = (
            Path(autostart_dir)
            if autostart_dir is not None
            else (Path.home() / ".config" / "autostart")
        )

    def _get_winreg(self) -> Any:
        if self._winreg is not None:
            return self._winreg
        import winreg

        return winreg

    def is_enabled(self) -> bool:
        if self.os_name == "windows":
            try:
                winreg = self._get_winreg()
                with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    WINDOWS_RUN_SUBKEY,
                    0,
                    winreg.KEY_READ,
                ) as key:
                    val, _ = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
                    return bool(str(val).strip())
            except (FileNotFoundError, PermissionError, OSError):
                return False

        if self.os_name == "linux":
            path = self._autostart_dir / LINUX_AUTOSTART_FILENAME
            return path.is_file()

        return False

    def set_enabled(self, enabled: bool) -> bool:
        if self.os_name == "windows":
            try:
                winreg = self._get_winreg()
                with winreg.CreateKeyEx(
                    winreg.HKEY_CURRENT_USER,
                    WINDOWS_RUN_SUBKEY,
                    0,
                    winreg.KEY_SET_VALUE,
                ) as key:
                    if enabled:
                        winreg.SetValueEx(
                            key, AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, self.command
                        )
                    else:
                        try:
                            winreg.DeleteValue(key, AUTOSTART_VALUE_NAME)
                        except FileNotFoundError:
                            pass
                return True
            except (PermissionError, OSError):
                return False

        if self.os_name == "linux":
            path = self._autostart_dir / LINUX_AUTOSTART_FILENAME
            try:
                if enabled:
                    self._autostart_dir.mkdir(parents=True, exist_ok=True)
                    content = (
                        "[Desktop Entry]\n"
                        "Type=Application\n"
                        "Name=AI Smart RAM Manager\n"
                        f"Exec={self.command}\n"
                        "X-GNOME-Autostart-enabled=true\n"
                    )
                    path.write_text(content, encoding="utf-8")
                elif path.exists():
                    path.unlink()
                return True
            except (PermissionError, OSError):
                return False

        return False


class TelemetryLogger:
    """Yerel JSONL telemetri / AI müdahale günlüğü ve saklama süresi temizleyicisi."""

    def __init__(
        self,
        settings_manager: Any | None = None,
        *,
        log_path: Path | str | None = None,
    ) -> None:
        self.settings = settings_manager
        self.log_path = (
            Path(log_path) if log_path is not None else DEFAULT_TELEMETRY_LOG_PATH
        )
        self._lock = threading.Lock()

    def _is_enabled(self) -> bool:
        if self.settings is None:
            return True
        return bool(self.settings.get("data.telemetry_enabled", True))

    def _retention(self) -> str:
        if self.settings is None:
            return "30d"
        return str(self.settings.get("data.local_log_retention", "30d"))

    def record_event(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        now: float | None = None,
    ) -> bool:
        if not self._is_enabled():
            return False
        ts = float(time.time() if now is None else now)
        entry = {
            "timestamp": ts,
            "event": event_type,
            "payload": payload,
        }
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        with self._lock:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write(line)
                return True
            except OSError:
                return False

    def read_events(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self.log_path.is_file():
                return []
            events: list[dict[str, Any]] = []
            try:
                for line in self.log_path.read_text(encoding="utf-8").splitlines():
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        parsed = json.loads(stripped)
                        if isinstance(parsed, dict):
                            events.append(parsed)
                    except json.JSONDecodeError:
                        continue
            except OSError:
                return []
            return events

    def prune_old_logs(
        self,
        retention: str | None = None,
        *,
        now: float | None = None,
    ) -> int:
        max_age = _parse_retention_seconds(retention if retention is not None else self._retention())
        if max_age is None:
            return 0
        cutoff = float(time.time() if now is None else now) - max_age
        with self._lock:
            if not self.log_path.is_file():
                return 0
            kept: list[str] = []
            removed = 0
            try:
                lines = self.log_path.read_text(encoding="utf-8").splitlines()
            except OSError:
                return 0

            for line in lines:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    parsed = json.loads(stripped)
                    ts = float(parsed.get("timestamp", 0.0))
                except (json.JSONDecodeError, TypeError, ValueError):
                    removed += 1
                    continue
                if ts >= cutoff:
                    kept.append(stripped)
                else:
                    removed += 1

            if removed == 0:
                return 0

            tmp_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    dir=self.log_path.parent,
                    prefix=f".{self.log_path.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as tmp_fh:
                    tmp_path = Path(tmp_fh.name)
                    if kept:
                        tmp_fh.write("\n".join(kept) + "\n")
                os.replace(tmp_path, self.log_path)
                tmp_path = None
            except OSError:
                if tmp_path is not None and tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
                return 0
            return removed

    def clear_logs(self) -> None:
        with self._lock:
            try:
                if self.log_path.exists():
                    self.log_path.unlink()
            except OSError:
                pass


class NotificationDispatcher(QObject):
    """`system.notification_preference` ayarına göre masaüstü / uygulama içi bildirim yönlendiricisi."""

    in_app_requested = Signal(str, str, str)  # (title, message, level)

    def __init__(
        self,
        settings_manager: Any,
        tray_icon: QSystemTrayIcon | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings = settings_manager
        self.tray_icon = tray_icon

    def set_tray_icon(self, tray_icon: QSystemTrayIcon | None) -> None:
        self.tray_icon = tray_icon

    def notify(
        self,
        title: str,
        message: str,
        *,
        level: str = "info",
        force: bool = False,
    ) -> str:
        pref = str(self.settings.get("system.notification_preference", "desktop_toast")).strip().lower()
        if pref == "silent" and not force:
            return "suppressed"

        if pref == "desktop_toast" and self.tray_icon is not None and self.tray_icon.isVisible():
            icon = (
                QSystemTrayIcon.MessageIcon.Warning
                if level == "warning"
                else QSystemTrayIcon.MessageIcon.Information
            )
            self.tray_icon.showMessage(title, message, icon, 4000)
            return "desktop_toast"

        self.in_app_requested.emit(title, message, level)
        return "in_app"
