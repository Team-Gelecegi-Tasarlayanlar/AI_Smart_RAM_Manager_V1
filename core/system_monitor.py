"""Cross-platform sistem ve canlı süreç izleme servisi (`core/system_monitor.py`).

`psutil` kullanarak Windows ve Linux üzerinde çalışan süreçlerin PID, Ad,
Yayımcı/Şirket (Windows'ta PE Version Info önbellekli), kategori (`app`,
`background`), Durum, CPU %, Bellek (MB / %) ve çalıştırılabilir
dosya yolu bilgilerini düşük gecikmeyle toplar.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import platform
import re
import shutil
import struct
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import psutil

from core.startup_manager import read_pe_version_info

WINDOWS_SERVICE_PROCESSES = frozenset(
    {
        "svchost.exe",
        "services.exe",
        "lsass.exe",
        "wininit.exe",
        "smss.exe",
        "csrss.exe",
        "winlogon.exe",
        "system",
        "system idle process",
        "registry",
        "memory compression",
        "spoolsv.exe",
        "dwm.exe",
        "fontdrvhost.exe",
        "audiodg.exe",
        "searchindexer.exe",
        "securityhealthservice.exe",
        "msmpeng.exe",
        "tiworker.exe",
        "trustedinstaller.exe",
        "wudfhost.exe",
        "taskhostw.exe",
        "sihost.exe",
        "dllhost.exe",
    }
)

LINUX_SERVICE_PROCESSES = frozenset(
    {
        "systemd",
        "init",
        "kthreadd",
        "dbus-daemon",
        "networkmanager",
        "systemd-journald",
        "systemd-udevd",
        "systemd-logind",
        "systemd-resolved",
        "systemd-timesyncd",
        "cron",
        "crond",
        "sshd",
        "rsyslogd",
        "cupsd",
        "bluetoothd",
        "polkitd",
        "avahi-daemon",
        "pipewire",
        "wireplumber",
        "pulseaudio",
        "gdm",
        "gdm3",
        "sddm",
        "lightdm",
        "xorg",
        "wayland",
    }
)

_LINUX_SYSTEM_USERS = frozenset(
    {
        "root",
        "systemd-network",
        "systemd-resolve",
        "messagebus",
        "daemon",
        "syslog",
    }
)

_XPROP_PID_RE = re.compile(r"_NET_WM_PID\(\w+\)\s*=\s*(\d+)")
_XPROP_HEX_RE = re.compile(r"0x[0-9a-fA-F]+")
_PDH_PID_RE = re.compile(r"pid_(\d+)_", re.IGNORECASE)


@dataclass(slots=True)
class ProcessInfo:
    """Tek bir çalışan işletim sistemi sürecinin anlık özeti."""

    pid: int
    name: str
    publisher: str
    status: str
    cpu_percent: float
    memory_mb: float
    memory_percent: float
    executable_path: str
    is_protected: bool = False
    category: str = "background"  # "app" | "background"
    disk_mb_s: float = 0.0
    network_mbps: float | None = None
    gpu_percent: float | None = None


@dataclass(slots=True)
class SystemSnapshot:
    """Sistem geneli kaynak kullanımı ve süreç listesi anlık görüntüsü."""

    processes: list[ProcessInfo]
    total_cpu_percent: float
    total_memory_percent: float
    used_memory_gb: float
    total_memory_gb: float
    process_count: int
    total_disk_mb_s: float = 0.0
    total_network_mbps: float = 0.0
    total_gpu_percent: float | None = None


def get_active_window_pid() -> int | None:
    """Windows üzerinde aktif odaktaki pencerenin PID değerini döndürür."""
    if platform.system().lower() != "windows":
        return None
    try:
        import ctypes
        import ctypes.wintypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = ctypes.wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) if pid.value > 0 else None
    except Exception:
        return None


def _get_windows_visible_window_pids() -> set[int]:
    pids: set[int] = set()
    try:
        import ctypes
        import ctypes.wintypes

        user32 = ctypes.windll.user32
        try:
            dwmapi = ctypes.windll.dwmapi
        except Exception:
            dwmapi = None

        GW_OWNER = 4
        GWL_EXSTYLE = -20
        WS_EX_TOOLWINDOW = 0x00000080
        DWMWA_CLOAKED = 14

        WNDENUMPROC = ctypes.WINFUNCTYPE(
            ctypes.c_bool,
            ctypes.wintypes.HWND,
            ctypes.wintypes.LPARAM,
        )

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                if user32.GetWindowTextLengthW(hwnd) <= 0:
                    return True
                if user32.GetWindow(hwnd, GW_OWNER):
                    return True
                ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                if ex_style & WS_EX_TOOLWINDOW:
                    return True
                if dwmapi is not None:
                    cloaked = ctypes.c_int(0)
                    hr = dwmapi.DwmGetWindowAttribute(
                        hwnd,
                        DWMWA_CLOAKED,
                        ctypes.byref(cloaked),
                        ctypes.sizeof(cloaked),
                    )
                    if hr == 0 and cloaked.value != 0:
                        return True
                pid = ctypes.wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value > 0:
                    pids.add(int(pid.value))
            except Exception:
                pass
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
    except Exception:
        return set()
    return pids


def _get_linux_visible_window_pids() -> set[int]:
    pids: set[int] = set()
    if shutil.which("wmctrl"):
        try:
            out = subprocess.check_output(
                ["wmctrl", "-lp"],
                stderr=subprocess.DEVNULL,
                timeout=1.5,
                text=True,
            )
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 3 and parts[2].isdigit():
                    val = int(parts[2])
                    if val > 0:
                        pids.add(val)
            return pids
        except Exception:
            pass

    if shutil.which("xprop"):
        try:
            root_out = subprocess.check_output(
                ["xprop", "-root", "_NET_CLIENT_LIST"],
                stderr=subprocess.DEVNULL,
                timeout=1.5,
                text=True,
            )
            for wid in _XPROP_HEX_RE.findall(root_out):
                try:
                    w_out = subprocess.check_output(
                        ["xprop", "-id", wid, "_NET_WM_PID"],
                        stderr=subprocess.DEVNULL,
                        timeout=0.5,
                        text=True,
                    )
                    m = _XPROP_PID_RE.search(w_out)
                    if m:
                        pids.add(int(m.group(1)))
                except Exception:
                    continue
        except Exception:
            pass
    return pids


def get_visible_window_pids(*, os_name: str | None = None) -> set[int]:
    """Görünür masaüstü penceresine sahip süreç PID kümesini döndürür."""
    target = (os_name or platform.system()).strip().lower()
    if target == "windows":
        return _get_windows_visible_window_pids()
    if target == "linux":
        return _get_linux_visible_window_pids()
    return set()


def get_windows_service_pids() -> set[int]:
    """Çalışan Windows hizmetlerinin PID kümesini döndürür."""
    if platform.system().lower() != "windows":
        return set()
    pids: set[int] = set()
    try:
        for svc in psutil.win_service_iter():
            try:
                spid = svc.pid()
                if spid:
                    pids.add(int(spid))
            except Exception:
                continue
    except (PermissionError, OSError, psutil.Error):
        return set()
    return pids


def classify_process_category(
    pid: int,
    name: str,
    *,
    ppid: int | None = None,
    visible_pids: set[int] | frozenset[int] = frozenset(),
    service_pids: set[int] | frozenset[int] = frozenset(),
    os_name: str | None = None,
    username: str = "",
) -> str:
    """Süreci `'app'` (açık penceresi olanlar) veya `'background'` olarak sınıflandırır."""
    del ppid, service_pids, username
    target = (os_name or platform.system()).strip().lower()
    name_lower = (name or "").strip().lower()

    if target == "windows":
        if pid in visible_pids and name_lower not in WINDOWS_SERVICE_PROCESSES:
            return "app"
        return "background"

    if target == "linux":
        if pid in visible_pids and name_lower not in LINUX_SERVICE_PROCESSES:
            return "app"
        return "background"

    return "app" if pid in visible_pids else "background"


def normalize_executable_path(exe: str) -> str:
    """Windows sürücü harfsiz (`\\Windows\\...`) yollarını mevcut sürücüyle tamamlar."""
    raw = (exe or "").strip()
    if not raw:
        return ""
    if platform.system().lower() == "windows" and raw.startswith("\\") and not raw.startswith("\\\\"):
        sys_drive = os.environ.get("SystemDrive", "C:").rstrip("\\")
        candidate = sys_drive + raw
        try:
            if Path(candidate).exists():
                return candidate
        except OSError:
            pass
    return raw


@dataclass(slots=True)
class _CachedProcEntry:
    """PID bazlı yeniden kullanılan `psutil.Process` ve sabit üst veri önbelleği."""

    proc: psutil.Process
    create_time: float
    name: str
    executable_path: str
    publisher: str
    last_cpu_ticks: int = 0
    last_io_bytes: int = 0


_WIN_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WIN_SYSTEM_PROCESS_INFORMATION = 5
_WIN_STATUS_INFO_LENGTH_MISMATCH = 0xC0000004
_WIN_SYSINFO_INIT_SIZE = 1024 * 1024
_WIN_SYSINFO_MAX_SIZE = 32 * 1024 * 1024

_WIN_NT_INITIALIZED = False
_WIN_NTDLL = None
_WIN_KERNEL32 = None


def _ensure_win_native_apis() -> bool:
    global _WIN_NT_INITIALIZED, _WIN_NTDLL, _WIN_KERNEL32
    if _WIN_NT_INITIALIZED:
        return _WIN_NTDLL is not None and _WIN_KERNEL32 is not None
    _WIN_NT_INITIALIZED = True
    if platform.system().lower() != "windows" or ctypes.sizeof(ctypes.c_void_p) != 8:
        return False
    try:
        ntdll = ctypes.windll.ntdll
        ntdll.NtQuerySystemInformation.argtypes = [
            ctypes.c_ulong,
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong),
        ]
        ntdll.NtQuerySystemInformation.restype = ctypes.c_long

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        _WIN_NTDLL = ntdll
        _WIN_KERNEL32 = kernel32
        return True
    except Exception:
        return False


def _query_windows_exe_path(pid: int) -> str:
    """`QueryFullProcessImageNameW` ile korumasız/sınırlı yetkili süreç `.exe` yolunu okur."""
    if pid <= 4 or not _ensure_win_native_apis():
        return ""
    handle = _WIN_KERNEL32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if _WIN_KERNEL32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        if size.value > 1024 and size.value <= 32768:
            buf2 = ctypes.create_unicode_buffer(size.value + 1)
            size2 = wintypes.DWORD(size.value + 1)
            if _WIN_KERNEL32.QueryFullProcessImageNameW(handle, 0, buf2, ctypes.byref(size2)):
                return buf2.value
        return ""
    except Exception:
        return ""
    finally:
        _WIN_KERNEL32.CloseHandle(handle)


def _query_windows_system_processes(
    buf_holder: list[ctypes.Array],
) -> list[tuple[int, str, int, int, int, int]] | None:
    """Tek `NtQuerySystemInformation(SystemProcessInformation)` çağrısıyla tüm süreçleri döner.

    Dönen öğe: `(pid, name, create_time_ticks, total_cpu_ticks_100ns, rss_bytes, io_bytes)`.
    """
    if not _ensure_win_native_apis():
        return None

    if not buf_holder:
        buf_holder.append(ctypes.create_string_buffer(_WIN_SYSINFO_INIT_SIZE))

    ret_len = ctypes.c_ulong(0)
    status = -1
    for _ in range(6):
        buf = buf_holder[0]
        status = int(
            _WIN_NTDLL.NtQuerySystemInformation(
                _WIN_SYSTEM_PROCESS_INFORMATION,
                buf,
                len(buf),
                ctypes.byref(ret_len),
            )
        )
        if status == 0:
            break
        if (status & 0xFFFFFFFF) != _WIN_STATUS_INFO_LENGTH_MISMATCH:
            return None
        needed = max(len(buf) * 2, int(ret_len.value) + 65536)
        if needed > _WIN_SYSINFO_MAX_SIZE:
            return None
        buf_holder[0] = ctypes.create_string_buffer(needed)

    if status != 0:
        return None

    buf = buf_holder[0]
    total_len = int(ret_len.value) or len(buf)
    if total_len < 0xF8:
        return None
    raw = buf.raw[:total_len]

    results: list[tuple[int, str, int, int, int, int]] = []
    offset = 0
    raw_len = len(raw)
    while offset + 0xF8 <= raw_len:
        next_off = struct.unpack_from("<I", raw, offset)[0]
        ctime, utime, ktime = struct.unpack_from("<qqq", raw, offset + 0x20)
        img_len, _img_max, img_ptr = struct.unpack_from("<HH4xQ", raw, offset + 0x38)
        pid = int(struct.unpack_from("<Q", raw, offset + 0x50)[0])
        rss_bytes = int(struct.unpack_from("<Q", raw, offset + 0x90)[0])
        read_bytes, write_bytes = struct.unpack_from("<qq", raw, offset + 0xE8)
        io_bytes = max(0, int(read_bytes)) + max(0, int(write_bytes))

        if img_ptr and 0 < img_len <= 1024:
            try:
                name = ctypes.wstring_at(img_ptr, img_len // 2).strip()
            except Exception:
                name = ""
        else:
            name = ""
        if not name:
            name = "System Idle Process" if pid == 0 else f"PID {pid}"

        results.append((pid, name, int(ctime), int(utime + ktime), rss_bytes, io_bytes))
        if next_off == 0:
            break
        offset += next_off
    return results


class _GpuSampler:
    """2 saniye TTL önbellekli, arka plan thread güvenli GPU kullanım okuyucusu."""

    _TTL_SECONDS = 2.0
    _PDH_FMT_DOUBLE = 0x00000200

    def __init__(self) -> None:
        self._is_windows = platform.system().lower() == "windows"
        self._last_sample_time: float = 0.0
        self._cached_total: float | None = None
        self._cached_per_pid: dict[int, float] = {}
        self.has_per_pid: bool = False

        # Windows PDH durumu
        self._pdh_init_done: bool = False
        self._pdh_available: bool = False
        self._pdh_primed: bool = False
        self._pdh = None
        self._pdh_query = ctypes.c_void_p()
        self._pdh_counter = ctypes.c_void_p()
        self._pdh_item_cls = None

        # Yedek GPU okuyucu durumu (pynvml / nvidia-smi)
        self._fallback_mode: str | None = None  # None | "pynvml" | "nvidia-smi" | "disabled"
        self._nvml = None
        self._nvml_handles: list = []

    def _init_pdh(self) -> bool:
        if self._pdh_init_done:
            return self._pdh_available
        self._pdh_init_done = True
        if not self._is_windows or ctypes.sizeof(ctypes.c_void_p) != 8:
            return False
        try:
            class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
                _fields_ = [
                    ("CStatus", wintypes.DWORD),
                    ("_pad", wintypes.DWORD),
                    ("doubleValue", ctypes.c_double),
                ]

            class _PDH_FMT_COUNTERVALUE_ITEM_W(ctypes.Structure):
                _fields_ = [
                    ("szName", wintypes.LPCWSTR),
                    ("FmtValue", _PDH_FMT_COUNTERVALUE),
                ]

            pdh = ctypes.windll.pdh
            pdh.PdhOpenQueryW.argtypes = [
                wintypes.LPCWSTR,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            ]
            pdh.PdhOpenQueryW.restype = ctypes.c_long
            pdh.PdhAddEnglishCounterW.argtypes = [
                ctypes.c_void_p,
                wintypes.LPCWSTR,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            ]
            pdh.PdhAddEnglishCounterW.restype = ctypes.c_long
            pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
            pdh.PdhCollectQueryData.restype = ctypes.c_long
            pdh.PdhGetFormattedCounterArrayW.argtypes = [
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.POINTER(wintypes.DWORD),
                ctypes.POINTER(wintypes.DWORD),
                ctypes.c_void_p,
            ]
            pdh.PdhGetFormattedCounterArrayW.restype = ctypes.c_long
            pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]
            pdh.PdhCloseQuery.restype = ctypes.c_long

            q = ctypes.c_void_p()
            c = ctypes.c_void_p()
            if pdh.PdhOpenQueryW(None, None, ctypes.byref(q)) != 0:
                return False
            if (
                pdh.PdhAddEnglishCounterW(
                    q,
                    r"\GPU Engine(*)\Utilization Percentage",
                    None,
                    ctypes.byref(c),
                )
                != 0
            ):
                pdh.PdhCloseQuery(q)
                return False

            pdh.PdhCollectQueryData(q)
            self._pdh = pdh
            self._pdh_query = q
            self._pdh_counter = c
            self._pdh_item_cls = _PDH_FMT_COUNTERVALUE_ITEM_W
            self._pdh_available = True
            self._pdh_primed = True
            self.has_per_pid = True
            return True
        except Exception:
            self._pdh_available = False
            return False

    def _sample_pdh(self) -> tuple[float | None, dict[int, float]]:
        if not self._init_pdh():
            return (None, {})
        pdh = self._pdh
        if pdh.PdhCollectQueryData(self._pdh_query) != 0:
            return (None, {})

        buf_size = wintypes.DWORD(0)
        item_count = wintypes.DWORD(0)
        pdh.PdhGetFormattedCounterArrayW(
            self._pdh_counter,
            self._PDH_FMT_DOUBLE,
            ctypes.byref(buf_size),
            ctypes.byref(item_count),
            None,
        )
        if buf_size.value == 0 or item_count.value == 0:
            return (0.0, {})

        buf = ctypes.create_string_buffer(buf_size.value)
        status = pdh.PdhGetFormattedCounterArrayW(
            self._pdh_counter,
            self._PDH_FMT_DOUBLE,
            ctypes.byref(buf_size),
            ctypes.byref(item_count),
            buf,
        )
        if status != 0:
            return (0.0, {})

        items = (self._pdh_item_cls * item_count.value).from_buffer(buf)
        eng_totals: dict[str, float] = {}
        pid_eng: dict[int, dict[str, float]] = {}

        for i in range(item_count.value):
            it = items[i]
            if it.FmtValue.CStatus != 0:
                continue
            val = float(it.FmtValue.doubleValue)
            if val <= 0.0:
                continue
            name = it.szName or ""
            eng = name.rsplit("_engtype_", 1)[-1] if "_engtype_" in name else "other"
            eng_totals[eng] = eng_totals.get(eng, 0.0) + val
            m = _PDH_PID_RE.search(name)
            if m:
                pid = int(m.group(1))
                emap = pid_eng.get(pid)
                if emap is None:
                    pid_eng[pid] = {eng: val}
                else:
                    emap[eng] = emap.get(eng, 0.0) + val

        total_gpu = round(min(100.0, max(eng_totals.values(), default=0.0)), 1)
        per_pid = {
            pid: round(min(100.0, max(emap.values())), 1)
            for pid, emap in pid_eng.items()
        }
        return (total_gpu, per_pid)

    def _sample_fallback(self) -> float | None:
        if self._fallback_mode == "disabled":
            return None

        if self._fallback_mode is None:
            try:
                import pynvml  # type: ignore[import-not-found]

                pynvml.nvmlInit()
                count = pynvml.nvmlDeviceGetCount()
                self._nvml_handles = [pynvml.nvmlDeviceGetHandleByIndex(i) for i in range(count)]
                if self._nvml_handles:
                    self._nvml = pynvml
                    self._fallback_mode = "pynvml"
            except Exception:
                self._fallback_mode = "nvidia-smi" if shutil.which("nvidia-smi") else "disabled"

        if self._fallback_mode == "pynvml" and self._nvml is not None:
            try:
                vals = [float(self._nvml.nvmlDeviceGetUtilizationRates(h).gpu) for h in self._nvml_handles]
                return round(max(0.0, min(100.0, max(vals, default=0.0))), 1)
            except Exception:
                self._fallback_mode = "disabled"
                return None

        if self._fallback_mode == "nvidia-smi":
            creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                proc = subprocess.run(
                    ["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                    capture_output=True,
                    text=True,
                    timeout=1.0,
                    creationflags=creationflags,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    vals = [
                        float(line.strip())
                        for line in proc.stdout.splitlines()
                        if line.strip()
                    ]
                    if vals:
                        return round(max(0.0, min(100.0, max(vals))), 1)
            except (FileNotFoundError, subprocess.TimeoutExpired, OSError, ValueError):
                self._fallback_mode = "disabled"
        return None

    def sample(self) -> tuple[float | None, dict[int, float]]:
        now = time.monotonic()
        if self._last_sample_time > 0.0 and (now - self._last_sample_time) < self._TTL_SECONDS:
            return (self._cached_total, self._cached_per_pid)

        self._last_sample_time = now
        if self._is_windows:
            total, per_pid = self._sample_pdh()
            if total is not None:
                self._cached_total = total
                self._cached_per_pid = per_pid
                return (total, per_pid)

        self.has_per_pid = False
        fallback_total = self._sample_fallback()
        self._cached_total = fallback_total
        self._cached_per_pid = {}
        return (fallback_total, {})

    def reset_cache(self) -> None:
        self._last_sample_time = 0.0
        self._cached_total = None
        self._cached_per_pid = {}

    def close(self) -> None:
        if self._pdh is not None and self._pdh_query.value:
            try:
                self._pdh.PdhCloseQuery(self._pdh_query)
            except Exception:
                pass
            self._pdh_query = ctypes.c_void_p()
            self._pdh_available = False
        if self._nvml is not None:
            try:
                self._nvml.nvmlShutdown()
            except Exception:
                pass
            self._nvml = None


class SystemMonitor:
    """`psutil` süreç önbellekli, iş parçacığı güvenli ve PE yayımcı önbellekli sistem izleyici."""

    _SERVICE_CACHE_TTL = 5.0

    def __init__(self) -> None:
        self._cpu_count = max(1, psutil.cpu_count(logical=True) or 1)
        self._proc_cache: dict[int, _CachedProcEntry] = {}
        self._publisher_cache: dict[str, str] = {}
        self._normalized_path_cache: dict[str, str] = {}
        self._service_pids_cache: set[int] = set()
        self._service_cache_time: float = 0.0
        self._win_sysinfo_buf: list[ctypes.Array] = []
        self._last_win_wall_ns: int = 0
        self._last_psutil_wall: float = 0.0
        self._last_net_bytes: int | None = None
        self._last_net_time: float = 0.0
        self._gpu_sampler = _GpuSampler()
        self._is_windows = platform.system().lower() == "windows"
        self._is_win64 = self._is_windows and (ctypes.sizeof(ctypes.c_void_p) == 8)
        self._is_linux = platform.system().lower() == "linux"
        self._lock = threading.Lock()
        try:
            psutil.cpu_percent(interval=None)
        except Exception:
            pass

    def _sample_total_network_mbps(self) -> float:
        try:
            counters = psutil.net_io_counters()
            if counters is None:
                return 0.0
            total_bytes = int(counters.bytes_sent) + int(counters.bytes_recv)
        except Exception:
            return 0.0
        now = time.monotonic()
        if self._last_net_bytes is None or self._last_net_time <= 0.0:
            self._last_net_bytes = total_bytes
            self._last_net_time = now
            return 0.0
        dt = max(0.05, now - self._last_net_time)
        delta_bytes = max(0, total_bytes - self._last_net_bytes)
        self._last_net_bytes = total_bytes
        self._last_net_time = now
        return round((delta_bytes * 8.0) / dt / 1_000_000.0, 2)

    def _normalize_exe_cached(self, raw_exe: str) -> str:
        if not raw_exe:
            return ""
        cached = self._normalized_path_cache.get(raw_exe)
        if cached is not None:
            return cached
        normalized = normalize_executable_path(raw_exe)
        self._normalized_path_cache[raw_exe] = normalized
        return normalized

    def _lookup_publisher(self, exe_path: str) -> str:
        if not exe_path or not self._is_windows:
            return ""
        cached = self._publisher_cache.get(exe_path)
        if cached is not None:
            return cached
        company, _desc = read_pe_version_info(exe_path)
        publisher = company.strip()
        self._publisher_cache[exe_path] = publisher
        return publisher

    def _get_service_pids(self) -> set[int]:
        if not self._is_windows:
            return set()
        now = time.monotonic()
        if (now - self._service_cache_time) >= self._SERVICE_CACHE_TTL:
            self._service_pids_cache = get_windows_service_pids()
            self._service_cache_time = now
        return self._service_pids_cache

    def clear_caches(self) -> None:
        with self._lock:
            self._proc_cache.clear()
            self._publisher_cache.clear()
            self._normalized_path_cache.clear()
            self._service_pids_cache.clear()
            self._service_cache_time = 0.0
            self._last_win_wall_ns = 0
            self._last_psutil_wall = 0.0
            self._last_net_bytes = None
            self._last_net_time = 0.0
            self._gpu_sampler.reset_cache()

    def close(self) -> None:
        with self._lock:
            self._gpu_sampler.close()

    def _get_snapshot_windows_fast(
        self,
        total_mem_bytes: float,
        total_mem_pct: float,
        used_gb: float,
        total_gb: float,
        visible_pids: set[int],
    ) -> SystemSnapshot | None:
        rows = _query_windows_system_processes(self._win_sysinfo_buf)
        if rows is None:
            return None

        now_ns = time.monotonic_ns()
        has_prev_wall = self._last_win_wall_ns > 0
        delta_wall_100ns = max(1, (now_ns - self._last_win_wall_ns) // 100) if has_prev_wall else 1
        delta_sec = max(0.05, (now_ns - self._last_win_wall_ns) / 1_000_000_000.0) if has_prev_wall else 1.0
        denom = float(delta_wall_100ns * self._cpu_count)

        total_gpu, pid_gpu_map = self._gpu_sampler.sample()
        has_pid_gpu = self._gpu_sampler.has_per_pid
        total_net_mbps = self._sample_total_network_mbps()
        total_disk_mb_s = 0.0

        current_pids: set[int] = set()
        processes: list[ProcessInfo] = []

        for pid, name, ctime, cpu_ticks, rss_bytes, io_bytes in rows:
            current_pids.add(pid)
            entry = self._proc_cache.get(pid)
            if entry is not None and entry.create_time == float(ctime):
                if has_prev_wall and cpu_ticks >= entry.last_cpu_ticks:
                    cpu_pct = max(0.0, min(100.0, ((cpu_ticks - entry.last_cpu_ticks) / denom) * 100.0))
                else:
                    cpu_pct = 0.0
                if has_prev_wall and io_bytes >= entry.last_io_bytes:
                    disk_mb_s = ((io_bytes - entry.last_io_bytes) / delta_sec) / (1024.0 * 1024.0)
                else:
                    disk_mb_s = 0.0
                entry.last_cpu_ticks = cpu_ticks
                entry.last_io_bytes = io_bytes
            else:
                raw_exe = _query_windows_exe_path(pid)
                exe_path = self._normalize_exe_cached(raw_exe)
                publisher = self._lookup_publisher(exe_path)
                entry = _CachedProcEntry(
                    proc=psutil.Process(pid),
                    create_time=float(ctime),
                    name=name,
                    executable_path=exe_path,
                    publisher=publisher,
                    last_cpu_ticks=cpu_ticks,
                    last_io_bytes=io_bytes,
                )
                self._proc_cache[pid] = entry
                cpu_pct = 0.0
                disk_mb_s = 0.0

            total_disk_mb_s += disk_mb_s
            mem_mb = rss_bytes / (1024.0 * 1024.0)
            mem_pct = max(0.0, min(100.0, (rss_bytes / total_mem_bytes) * 100.0))
            gpu_val = pid_gpu_map.get(pid, 0.0) if has_pid_gpu else None
            category = classify_process_category(
                pid,
                entry.name,
                visible_pids=visible_pids,
            )
            processes.append(
                ProcessInfo(
                    pid=pid,
                    name=entry.name,
                    publisher=entry.publisher,
                    status="running",
                    cpu_percent=round(cpu_pct, 1),
                    memory_mb=round(mem_mb, 1),
                    memory_percent=round(mem_pct, 1),
                    executable_path=entry.executable_path,
                    category=category,
                    disk_mb_s=round(disk_mb_s, 3),
                    network_mbps=None,
                    gpu_percent=gpu_val,
                )
            )

        for dead_pid in list(self._proc_cache):
            if dead_pid not in current_pids:
                self._proc_cache.pop(dead_pid, None)

        self._last_win_wall_ns = now_ns

        try:
            total_cpu = max(0.0, min(100.0, float(psutil.cpu_percent(interval=None))))
        except Exception:
            total_cpu = 0.0

        return SystemSnapshot(
            processes=processes,
            total_cpu_percent=round(total_cpu, 1),
            total_memory_percent=round(total_mem_pct, 1),
            used_memory_gb=round(used_gb, 1),
            total_memory_gb=round(total_gb, 1),
            process_count=len(processes),
            total_disk_mb_s=round(total_disk_mb_s, 1),
            total_network_mbps=total_net_mbps,
            total_gpu_percent=total_gpu,
        )

    def _create_cached_entry(self, pid: int) -> tuple[_CachedProcEntry, float, float, int] | None:
        """Yeni bir PID için `psutil.Process` ve sabit üst verileri tek `oneshot()` içinde okur."""
        proc = psutil.Process(pid)
        with proc.oneshot():
            try:
                create_time = float(proc.create_time() or 0.0)
            except (psutil.AccessDenied, OSError):
                create_time = 0.0
            try:
                name = str(proc.name() or f"PID {pid}").strip()
            except (psutil.AccessDenied, OSError):
                name = f"PID {pid}"
            try:
                raw_exe = str(proc.exe() or "").strip()
            except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess, OSError):
                raw_exe = ""
            raw_cpu = proc.cpu_percent(interval=None)
            mem_info = proc.memory_info()
            try:
                ioc = proc.io_counters()
                io_bytes = max(0, int(getattr(ioc, "read_bytes", 0) or 0)) + max(
                    0, int(getattr(ioc, "write_bytes", 0) or 0)
                )
            except (psutil.AccessDenied, AttributeError, OSError):
                io_bytes = 0

        exe_path = self._normalize_exe_cached(raw_exe)
        publisher = self._lookup_publisher(exe_path)
        entry = _CachedProcEntry(
            proc=proc,
            create_time=create_time,
            name=name,
            executable_path=exe_path,
            publisher=publisher,
            last_io_bytes=io_bytes,
        )
        rss_bytes = float(getattr(mem_info, "rss", 0) or 0)
        return entry, float(raw_cpu), rss_bytes, io_bytes

    def get_snapshot(self) -> SystemSnapshot:
        """Çalışan tüm süreçlerin ve toplam CPU/RAM/Disk/Ağ/GPU kullanımının anlık görüntüsünü alır."""
        with self._lock:
            try:
                vm = psutil.virtual_memory()
                total_mem_bytes = max(1.0, float(vm.total))
                total_mem_pct = max(0.0, min(100.0, float(vm.percent)))
                used_gb = float(vm.used) / (1024.0 ** 3)
                total_gb = float(vm.total) / (1024.0 ** 3)
            except Exception:
                total_mem_bytes = 1.0
                total_mem_pct = 0.0
                used_gb = 0.0
                total_gb = 0.0

            visible_pids = get_visible_window_pids()

            if self._is_win64:
                fast_snap = self._get_snapshot_windows_fast(
                    total_mem_bytes,
                    total_mem_pct,
                    used_gb,
                    total_gb,
                    visible_pids,
                )
                if fast_snap is not None:
                    return fast_snap

            now_wall = time.monotonic()
            has_prev = self._last_psutil_wall > 0.0
            delta_sec = max(0.05, now_wall - self._last_psutil_wall) if has_prev else 1.0
            total_gpu, pid_gpu_map = self._gpu_sampler.sample()
            has_pid_gpu = self._gpu_sampler.has_per_pid
            total_net_mbps = self._sample_total_network_mbps()
            total_disk_mb_s = 0.0

            pids = psutil.pids()
            current_pids = set(pids)
            processes: list[ProcessInfo] = []

            for pid in pids:
                try:
                    entry = self._proc_cache.get(pid)
                    raw_cpu: float
                    rss_bytes: float
                    disk_mb_s: float = 0.0

                    if entry is not None:
                        if not entry.proc.is_running():
                            self._proc_cache.pop(pid, None)
                            entry = None

                    if entry is not None:
                        with entry.proc.oneshot():
                            raw_cpu = float(entry.proc.cpu_percent(interval=None))
                            mem_info = entry.proc.memory_info()
                            try:
                                ioc = entry.proc.io_counters()
                                io_bytes = max(0, int(getattr(ioc, "read_bytes", 0) or 0)) + max(
                                    0, int(getattr(ioc, "write_bytes", 0) or 0)
                                )
                            except (psutil.AccessDenied, AttributeError, OSError):
                                io_bytes = entry.last_io_bytes
                        rss_bytes = float(getattr(mem_info, "rss", 0) or 0)
                        if has_prev and io_bytes >= entry.last_io_bytes:
                            disk_mb_s = ((io_bytes - entry.last_io_bytes) / delta_sec) / (1024.0 * 1024.0)
                        entry.last_io_bytes = io_bytes
                    else:
                        created = self._create_cached_entry(pid)
                        if created is None:
                            continue
                        entry, raw_cpu, rss_bytes, _io_bytes = created
                        self._proc_cache[pid] = entry

                    total_disk_mb_s += disk_mb_s
                    cpu_norm = max(0.0, min(100.0, raw_cpu / self._cpu_count))
                    mem_mb = rss_bytes / (1024.0 * 1024.0)
                    mem_pct = max(0.0, min(100.0, (rss_bytes / total_mem_bytes) * 100.0))
                    gpu_val = pid_gpu_map.get(pid, 0.0) if has_pid_gpu else None

                    category = classify_process_category(
                        pid,
                        entry.name,
                        visible_pids=visible_pids,
                    )

                    processes.append(
                        ProcessInfo(
                            pid=pid,
                            name=entry.name,
                            publisher=entry.publisher,
                            status="running",
                            cpu_percent=round(cpu_norm, 1),
                            memory_mb=round(mem_mb, 1),
                            memory_percent=round(mem_pct, 1),
                            executable_path=entry.executable_path,
                            category=category,
                            disk_mb_s=round(disk_mb_s, 3),
                            network_mbps=None,
                            gpu_percent=gpu_val,
                        )
                    )
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
                    self._proc_cache.pop(pid, None)
                    continue

            for dead_pid in list(self._proc_cache):
                if dead_pid not in current_pids:
                    self._proc_cache.pop(dead_pid, None)

            self._last_psutil_wall = now_wall

            try:
                total_cpu = max(0.0, min(100.0, float(psutil.cpu_percent(interval=None))))
            except Exception:
                total_cpu = 0.0

            return SystemSnapshot(
                processes=processes,
                total_cpu_percent=round(total_cpu, 1),
                total_memory_percent=round(total_mem_pct, 1),
                used_memory_gb=round(used_gb, 1),
                total_memory_gb=round(total_gb, 1),
                process_count=len(processes),
                total_disk_mb_s=round(total_disk_mb_s, 1),
                total_network_mbps=total_net_mbps,
                total_gpu_percent=total_gpu,
            )
