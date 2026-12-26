"""Cross-platform uygulama başlatma ve güvenli süreç yönetimi servisi (`core/process_manager.py`).

Özellikler:
- `launch_task()`: Kullanıcı komutu veya dosya yolunu arayüzü dondurmadan başlatır.
- `check_protection()`: `settings.json` içindeki `security.protect_system_and_active_window`
  ve `security.whitelist_apps` kurallarına göre kritik süreçleri denetler.
- `terminate_process()`: `security.termination_method` (`graceful_then_kill` veya
  `direct_kill`) ayarına uyarak güvenli sonlandırma yapar ve `AccessDenied` /
  `NoSuchProcess` hatalarını temiz biçimde raporlar.
"""

from __future__ import annotations

import os
import platform
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

from core.system_monitor import get_active_window_pid

WINDOWS_RUN_DIALOG_CLSID = "shell:::{2559a1f3-21d7-11d4-bdaf-00c04f60b9f0}"
LINUX_RUN_LAUNCHERS: tuple[list[str], ...] = (
    ["krunner"],
    ["gmrun"],
    ["rofi", "-show", "run"],
    ["wofi", "--show", "run"],
    ["xfce4-appfinder", "--collapsed"],
    ["dmenu_run"],
)

CRITICAL_SYSTEM_PROCESSES = frozenset(
    {
        # Windows
        "system",
        "system idle process",
        "registry",
        "memory compression",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "services.exe",
        "lsass.exe",
        "winlogon.exe",
        "svchost.exe",
        "dwm.exe",
        "explorer.exe",
        # Linux
        "systemd",
        "init",
        "kthreadd",
        "xorg",
        "wayland",
        "gnome-shell",
        "plasmashell",
        "kwin_wayland",
        "kwin_x11",
        "dbus-daemon",
    }
)


@dataclass(slots=True)
class LaunchResult:
    """Yeni görev başlatma işleminin sonucu."""

    success: bool
    pid: int | None = None
    message: str = ""
    message_key: str = ""
    message_params: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class TerminationResult:
    """Süreç sonlandırma işleminin sonucu."""

    success: bool
    pid: int
    method_used: str = ""
    message: str = ""
    requires_confirmation: bool = False
    protection_reason: str = ""
    error_code: str = ""  # "" | "protected" | "access_denied" | "not_found" | "error"
    message_key: str = ""
    message_params: dict[str, Any] = field(default_factory=dict)


def _parse_launch_command(command: str) -> list[str]:
    raw = os.path.expanduser(os.path.expandvars((command or "").strip()))
    if not raw:
        return []

    # Doğrudan var olan bir dosya yolu (boşluklu tırnaksız yollar dahil)
    unquoted = raw.strip('"')
    try:
        if Path(unquoted).exists():
            return [unquoted]
    except OSError:
        pass

    is_windows = os.name == "nt"
    try:
        parts = shlex.split(raw, posix=not is_windows)
    except ValueError:
        parts = [unquoted]

    if is_windows:
        parts = [p.strip('"') for p in parts if p.strip('"')]
    if not parts:
        return []

    exe = parts[0]
    try:
        if not Path(exe).exists():
            resolved = shutil.which(exe)
            if resolved:
                parts[0] = resolved
    except OSError:
        pass
    return parts


class ProcessManager:
    """Uygulama başlatma ve güvenli süreç sonlandırma yöneticisi."""

    def __init__(self, settings_manager: Any | None = None) -> None:
        self.settings = settings_manager
        self._self_pid = os.getpid()
        self._launched_procs: dict[int, subprocess.Popen[Any]] = {}

    def _reap_finished_procs(self) -> None:
        finished = [pid for pid, proc in self._launched_procs.items() if proc.poll() is not None]
        for pid in finished:
            self._launched_procs.pop(pid, None)

    def _reap_proc_by_pid(self, pid: int) -> None:
        proc = self._launched_procs.pop(pid, None)
        if proc is None:
            return
        try:
            proc.wait(timeout=1.0)
        except (subprocess.TimeoutExpired, OSError):
            pass

    def _get_setting(self, key_path: str, default: Any) -> Any:
        if self.settings is None:
            return default
        return self.settings.get(key_path, default)

    def open_system_run_dialog(
        self,
        *,
        os_name: str | None = None,
        launcher: Any | None = None,
    ) -> LaunchResult:
        """İşletim sisteminin yerel Çalıştır (Run) penceresini bloklamadan açar."""
        target_os = (os_name or platform.system()).strip().lower()

        if target_os == "windows":
            cmd = ["explorer.exe", WINDOWS_RUN_DIALOG_CLSID]
            try:
                if launcher is not None:
                    launcher(cmd)
                    return LaunchResult(success=True, message="Windows Çalıştır penceresi açıldı.")
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                )
                return LaunchResult(
                    success=True,
                    pid=int(proc.pid),
                    message="Windows Çalıştır penceresi açıldı.",
                )
            except Exception:
                try:
                    import ctypes

                    rc = ctypes.windll.shell32.ShellExecuteW(
                        None, "open", "explorer.exe", WINDOWS_RUN_DIALOG_CLSID, None, 1
                    )
                    if rc > 32:
                        return LaunchResult(success=True, message="Windows Çalıştır penceresi açıldı.")
                    return LaunchResult(
                        success=False,
                        message=f"Windows Çalıştır penceresi açılamadı (kod: {rc}).",
                    )
                except Exception as exc:
                    return LaunchResult(
                        success=False,
                        message=f"Windows Çalıştır penceresi açılamadı: {exc}",
                    )

        if target_os == "linux":
            for candidate in LINUX_RUN_LAUNCHERS:
                if launcher is not None or shutil.which(candidate[0]):
                    try:
                        if launcher is not None:
                            launcher(candidate)
                            return LaunchResult(success=True, message=f"{candidate[0]} başlatıldı.")
                        proc = subprocess.Popen(
                            candidate,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            stdin=subprocess.DEVNULL,
                            start_new_session=True,
                            close_fds=True,
                        )
                        return LaunchResult(
                            success=True,
                            pid=int(proc.pid),
                            message=f"{candidate[0]} başlatıldı.",
                        )
                    except OSError:
                        continue
            return LaunchResult(success=False, message="no_linux_launcher")

        return LaunchResult(success=False, message="Desteklenmeyen işletim sistemi.")

    def launch_task(self, command: str) -> LaunchResult:
        """Girilen komut veya dosya yolunu bloklamadan yeni bir süreç olarak başlatır."""
        cleaned = (command or "").strip()
        if not cleaned:
            return LaunchResult(success=False, message="Lütfen bir program adı veya komut girin.")

        args = _parse_launch_command(cleaned)
        if not args:
            return LaunchResult(success=False, message=f"Geçersiz komut: {cleaned}")

        kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "stdin": subprocess.DEVNULL,
        }
        if platform.system().lower() != "windows":
            kwargs["start_new_session"] = True
            kwargs["close_fds"] = True

        try:
            self._reap_finished_procs()
            proc = subprocess.Popen(args, **kwargs)
            self._launched_procs[int(proc.pid)] = proc
            return LaunchResult(
                success=True,
                pid=int(proc.pid),
                message=f"{cleaned} başlatıldı (PID {proc.pid}).",
            )
        except FileNotFoundError:
            return LaunchResult(
                success=False,
                message=f"'{args[0]}' bulunamadı. Program adını veya dosya yolunu kontrol edin.",
            )
        except PermissionError:
            return LaunchResult(
                success=False,
                message=f"'{args[0]}' çalıştırmak için erişim izni yok.",
            )
        except OSError as exc:
            return LaunchResult(
                success=False,
                message=f"Görev başlatılamadı: {exc}",
            )

    def check_protection(
        self,
        pid: int,
        name: str,
        *,
        active_window_pid: int | None = None,
    ) -> tuple[bool, str]:
        """Sürecin koruma altında olup olmadığını `(korumalı_mı, neden_kodu)` olarak döner.

        Beyaz liste (`security.whitelist_apps`) koruması, `protect_system_and_active_window`
        kapalı olsa dahi **her zaman** zorunlu olarak uygulanır.
        """
        if pid == self._self_pid:
            return (True, "self")
        if pid <= 4 and platform.system().lower() == "windows":
            return (True, "critical_system")

        name_lower = (name or "").strip().lower()
        protect_enabled = bool(self._get_setting("security.protect_system_and_active_window", True))

        if protect_enabled and name_lower in CRITICAL_SYSTEM_PROCESSES:
            return (True, "critical_system")

        # Beyaz liste koruması her koşulda zorunludur
        whitelist = self._get_setting("security.whitelist_apps", [])
        if isinstance(whitelist, list):
            wl_lower = {str(entry).strip().lower() for entry in whitelist if str(entry).strip()}
            if name_lower in wl_lower:
                return (True, "whitelist")

        if protect_enabled:
            fg_pid = active_window_pid if active_window_pid is not None else get_active_window_pid()
            if fg_pid is not None and pid == fg_pid:
                return (True, "active_window")

        return (False, "")

    def terminate_process(
        self,
        pid: int,
        name: str = "",
        *,
        force: bool = False,
        allow_protected: bool = False,
        timeout_seconds: float = 2.0,
        active_window_pid: int | None = None,
    ) -> TerminationResult:
        """Belirtilen PID'yi ayar kurallarına uyarak güvenli biçimde sonlandırır."""
        display_name = name or f"PID {pid}"

        is_protected, reason = self.check_protection(
            pid,
            name,
            active_window_pid=active_window_pid,
        )
        if is_protected and not allow_protected:
            return TerminationResult(
                success=False,
                pid=pid,
                message=f"{display_name} korumalı bir süreçtir ({reason}).",
                requires_confirmation=True,
                protection_reason=reason,
                error_code="protected",
            )

        configured_method = str(
            self._get_setting("security.termination_method", "graceful_then_kill")
        ).strip().lower()
        use_direct_kill = force or configured_method == "direct_kill"

        try:
            proc = psutil.Process(pid)
            if use_direct_kill:
                proc.kill()
                proc.wait(timeout=max(0.2, min(timeout_seconds, 2.0)))
                self._reap_proc_by_pid(pid)
                return TerminationResult(
                    success=True,
                    pid=pid,
                    method_used="kill",
                    message=f"{display_name} (PID {pid}) sonlandırıldı.",
                    message_key="pm.msg.terminated",
                    message_params={"name": display_name, "pid": pid},
                )

            proc.terminate()
            try:
                proc.wait(timeout=max(0.1, float(timeout_seconds)))
                self._reap_proc_by_pid(pid)
                return TerminationResult(
                    success=True,
                    pid=pid,
                    method_used="terminate",
                    message=f"{display_name} (PID {pid}) sonlandırıldı.",
                    message_key="pm.msg.terminated",
                    message_params={"name": display_name, "pid": pid},
                )
            except psutil.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=1.0)
                except psutil.TimeoutExpired:
                    pass
                self._reap_proc_by_pid(pid)
                return TerminationResult(
                    success=True,
                    pid=pid,
                    method_used="terminate_then_kill",
                    message=f"{display_name} (PID {pid}) zorla sonlandırıldı.",
                    message_key="pm.msg.force_terminated",
                    message_params={"name": display_name, "pid": pid},
                )
        except psutil.NoSuchProcess:
            self._reap_proc_by_pid(pid)
            return TerminationResult(
                success=False,
                pid=pid,
                message=f"{display_name} (PID {pid}) artık çalışmıyor.",
                error_code="not_found",
                message_key="pm.msg.not_found",
                message_params={"name": display_name, "pid": pid},
            )
        except psutil.AccessDenied:
            return TerminationResult(
                success=False,
                pid=pid,
                message=(
                    f"{display_name} (PID {pid}) sonlandırılamadı: "
                    "Erişim reddedildi (yönetici izni gerekebilir)."
                ),
                error_code="access_denied",
                message_key="pm.msg.access_denied",
                message_params={"name": display_name, "pid": pid},
            )
        except OSError as exc:
            return TerminationResult(
                success=False,
                pid=pid,
                message=f"{display_name} (PID {pid}) sonlandırılamadı: {exc}",
                error_code="error",
                message_key="pm.msg.error",
                message_params={"name": display_name, "pid": pid, "error": str(exc)},
            )
