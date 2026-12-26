"""Cross-platform arka plan performans ve donanım telemetrisi servisi (`core/performance_monitor.py`).

Özellikler:
- Her kaynak için son **60 saniyelik** kayan pencere (`collections.deque(maxlen=60)`).
- Statik donanım bilgileri (CPU modeli, RAM hızı/yuva/form faktörü, disk modeli/türü/kapasite,
  GPU sürücü sürümü/tarihi, ağ bağdaştırıcı adı) uygulama başlangıcında arka planda yalnızca
  **1 kez** okunup önbelleklenir; 1 saniyelik döngüde yalnızca hafif canlı metrikler toplanır.
- Windows üzerinde `psapi.GetPerformanceInfo()`, `psutil.disk_io_counters(perdisk=True)`,
  `psutil.net_io_counters(pernic=True)`, PDH `GPU Engine` / `GPU Adapter Memory` sayaçları ve
  `pynvml` / `nvidia-smi` fallback kullanılır.
- Linux üzerinde `/proc/cpuinfo`, `/proc/meminfo`, `/sys/block/*/queue/rotational`,
  `iwgetid` / `/proc/net/wireless` ve `pynvml` / `nvidia-smi` desteklenir.
- Erişilemeyen alanlar UI'yi dondurmadan `None` / `"—"` olarak döner.
"""

from __future__ import annotations

import collections
import ctypes
import ctypes.wintypes as wintypes
import json
import logging
import platform
import re
import shutil
import socket
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil

logger = logging.getLogger(__name__)

HISTORY_LEN = 60
_PDH_FMT_DOUBLE = 0x00000200
_PDH_FMT_LARGE = 0x00000400
_PDH_PID_RE = re.compile(r"pid_(\d+)_", re.IGNORECASE)
_WIN_DATE_RE = re.compile(r"/Date\((\d+)\)/")
_FORM_FACTOR_MAP = {
    8: "DIMM",
    12: "SODIMM",
    13: "ROW",
}


def format_uptime(seconds: float) -> str:
    """Saniye cinsinden çalışma süresini `G:SS:DD:sn` biçimine çevirir."""
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{days}:{hours:02d}:{minutes:02d}:{secs:02d}"


def format_throughput_bytes(
    kb_s: float,
    *,
    unit_kb: str = "KB/sn",
    unit_mb: str = "MB/sn",
) -> str:
    """`KB/sn` değerini okunabilir `KB/sn` veya `MB/sn` metnine çevirir."""
    val = max(0.0, float(kb_s))
    if val >= 1024.0:
        return f"{val / 1024.0:.1f} {unit_mb}"
    return f"{val:.0f} {unit_kb}" if val >= 10.0 else f"{val:.1f} {unit_kb}"


def format_net_bitrate(
    kbps: float,
    *,
    unit_kb: str = "Kb/sn",
    unit_mb: str = "Mb/sn",
) -> str:
    """`Kb/sn` değerini okunabilir `Kb/sn` veya `Mb/sn` metnine çevirir."""
    val = max(0.0, float(kbps))
    if val >= 1000.0:
        return f"{val / 1000.0:.1f} {unit_mb}"
    return f"{val:.0f} {unit_kb}" if val >= 10.0 else f"{val:.1f} {unit_kb}"


def _zero_deque() -> collections.deque[float]:
    return collections.deque([0.0] * HISTORY_LEN, maxlen=HISTORY_LEN)


def _parse_wmi_date(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return "—"
    m = _WIN_DATE_RE.search(text)
    if m:
        try:
            ms = int(m.group(1))
            dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
            return dt.strftime("%d.%m.%Y")
        except (ValueError, OSError):
            pass
    if len(text) >= 8 and text[:8].isdigit():
        return f"{text[6:8]}.{text[4:6]}.{text[0:4]}"
    return text


def _normalize_nic_key(name: str) -> str:
    return (name or "").strip().lower()


def _detect_connection_type(name: str, adapter_desc: str = "") -> str:
    hay = f"{name} {adapter_desc}".lower()
    if any(tok in hay for tok in ("wi-fi", "wifi", "wireless", "wlan", "802.11", "wlp")):
        return "Wi-Fi"
    return "Ethernet"


def _is_ignored_nic(name: str) -> bool:
    low = (name or "").strip().lower()
    if not low:
        return True
    if low == "lo" or low.startswith("loopback"):
        return True
    if any(tok in low for tok in ("teredo", "isatap", "miniport", "kernel debug")):
        return True
    return False


# --- Veri Modelleri ---
@dataclass(slots=True)
class CpuTelemetry:
    model_name: str = "—"
    utilization_percent: float = 0.0
    current_ghz: float | None = None
    base_ghz: float | None = None
    processes: int = 0
    threads: int | None = None
    handles: int | None = None
    uptime_seconds: float = 0.0
    sockets: int = 1
    physical_cores: int = 1
    logical_processors: int = 1
    virtualization: str = "unknown"  # "enabled" | "disabled" | "unknown"
    history: list[float] = field(default_factory=list)


@dataclass(slots=True)
class MemoryTelemetry:
    total_gb: float = 0.0
    used_gb: float = 0.0
    available_gb: float = 0.0
    percent: float = 0.0
    committed_gb: float | None = None
    commit_limit_gb: float | None = None
    cached_gb: float | None = None
    paged_pool_mb: float | None = None
    nonpaged_pool_mb: float | None = None
    in_use_ratio: float = 0.0
    cached_ratio: float = 0.0
    free_ratio: float = 1.0
    speed_mts: int | None = None
    slots_used: int | None = None
    form_factor: str = "—"
    history: list[float] = field(default_factory=list)


@dataclass(slots=True)
class DiskTelemetry:
    disk_id: str
    index: int
    display_label: str
    drive_letters: str
    model_name: str
    disk_type: str  # "NVMe" | "SSD" | "HDD" | "—"
    capacity_gb: float | None
    formatted_gb: float | None
    is_system_disk: bool | None
    active_percent: float
    read_kb_s: float
    write_kb_s: float
    active_history: list[float] = field(default_factory=list)
    read_history: list[float] = field(default_factory=list)
    write_history: list[float] = field(default_factory=list)


@dataclass(slots=True)
class NetworkTelemetry:
    nic_id: str
    name: str
    adapter_name: str
    connection_type: str  # "Wi-Fi" | "Ethernet"
    send_kbps: float
    recv_kbps: float
    ipv4: str
    ipv6: str
    ssid: str
    signal_percent: int | None
    link_speed_mbps: int | None
    recv_history: list[float] = field(default_factory=list)
    send_history: list[float] = field(default_factory=list)


@dataclass(slots=True)
class GpuTelemetry:
    gpu_id: str
    index: int
    name: str
    utilization_percent: float | None
    engine_3d: float | None
    engine_copy: float | None
    engine_encode: float | None
    engine_decode: float | None
    dedicated_used_gb: float | None
    dedicated_total_gb: float | None
    shared_used_gb: float | None
    shared_total_gb: float | None
    temperature_c: float | None
    driver_version: str
    driver_date: str
    util_history: list[float] = field(default_factory=list)
    history_3d: list[float] = field(default_factory=list)
    history_copy: list[float] = field(default_factory=list)
    history_encode: list[float] = field(default_factory=list)
    history_decode: list[float] = field(default_factory=list)
    dedicated_history: list[float] = field(default_factory=list)
    shared_history: list[float] = field(default_factory=list)


@dataclass(slots=True)
class PerformanceSnapshot:
    timestamp: float
    cpu: CpuTelemetry
    memory: MemoryTelemetry
    disks: list[DiskTelemetry]
    networks: list[NetworkTelemetry]
    gpus: list[GpuTelemetry]


# --- Windows `GetPerformanceInfo` ---
class _WIN_PERFORMANCE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("CommitTotal", ctypes.c_size_t),
        ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t),
        ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t),
        ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t),
        ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t),
        ("PageSize", ctypes.c_size_t),
        ("HandleCount", wintypes.DWORD),
        ("ProcessCount", wintypes.DWORD),
        ("ThreadCount", wintypes.DWORD),
    ]


def _read_windows_perf_info() -> dict[str, Any] | None:
    try:
        psapi = ctypes.windll.psapi
        psapi.GetPerformanceInfo.argtypes = [ctypes.POINTER(_WIN_PERFORMANCE_INFORMATION), wintypes.DWORD]
        psapi.GetPerformanceInfo.restype = wintypes.BOOL
        pi = _WIN_PERFORMANCE_INFORMATION()
        pi.cb = ctypes.sizeof(pi)
        if not psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb):
            return None
        page = float(pi.PageSize or 4096)
        gb = 1024.0 ** 3
        mb = 1024.0 ** 2
        return {
            "processes": int(pi.ProcessCount),
            "threads": int(pi.ThreadCount),
            "handles": int(pi.HandleCount),
            "committed_gb": (float(pi.CommitTotal) * page) / gb,
            "commit_limit_gb": (float(pi.CommitLimit) * page) / gb,
            "cached_gb": (float(pi.SystemCache) * page) / gb,
            "paged_pool_mb": (float(pi.KernelPaged) * page) / mb,
            "nonpaged_pool_mb": (float(pi.KernelNonpaged) * page) / mb,
        }
    except Exception:
        return None


def _read_linux_meminfo() -> dict[str, float]:
    out: dict[str, float] = {}
    p = Path("/proc/meminfo")
    if not p.is_file():
        return out
    try:
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ":" not in line:
                continue
            k, rest = line.split(":", 1)
            parts = rest.strip().split()
            if parts and parts[0].isdigit():
                out[k.strip()] = float(parts[0]) * 1024.0  # bytes
    except OSError:
        pass
    return out


# --- Windows PDH GPU Alt Motor & Bellek Toplayıcı ---
class _PerfGpuPdhCollector:
    """Windows PDH ile 3D / Copy / Video Encode / Video Decode ve VRAM okur."""

    def __init__(self) -> None:
        self._init_done = False
        self._available = False
        self._pdh = None
        self._query = ctypes.c_void_p()
        self._c_engine = ctypes.c_void_p()
        self._c_ded = ctypes.c_void_p()
        self._c_shared = ctypes.c_void_p()
        self._item_cls = None

    def _init(self) -> bool:
        if self._init_done:
            return self._available
        self._init_done = True
        if platform.system().lower() != "windows" or ctypes.sizeof(ctypes.c_void_p) != 8:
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
            pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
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
            if pdh.PdhOpenQueryW(None, None, ctypes.byref(q)) != 0:
                return False

            c_eng = ctypes.c_void_p()
            c_ded = ctypes.c_void_p()
            c_sh = ctypes.c_void_p()
            ok_eng = pdh.PdhAddEnglishCounterW(q, r"\GPU Engine(*)\Utilization Percentage", None, ctypes.byref(c_eng)) == 0
            ok_ded = pdh.PdhAddEnglishCounterW(q, r"\GPU Adapter Memory(*)\Dedicated Usage", None, ctypes.byref(c_ded)) == 0
            ok_sh = pdh.PdhAddEnglishCounterW(q, r"\GPU Adapter Memory(*)\Shared Usage", None, ctypes.byref(c_sh)) == 0

            if not ok_eng and not ok_ded:
                pdh.PdhCloseQuery(q)
                return False

            pdh.PdhCollectQueryData(q)
            self._pdh = pdh
            self._query = q
            self._c_engine = c_eng if ok_eng else ctypes.c_void_p()
            self._c_ded = c_ded if ok_ded else ctypes.c_void_p()
            self._c_shared = c_sh if ok_sh else ctypes.c_void_p()
            self._item_cls = _PDH_FMT_COUNTERVALUE_ITEM_W
            self._available = True
            return True
        except Exception as exc:
            logger.debug("PDH GPU collector init failed: %s", exc)
            return False

    def _read_array(self, counter: ctypes.c_void_p) -> list[tuple[str, float]]:
        if not counter.value:
            return []
        pdh = self._pdh
        buf_size = wintypes.DWORD(0)
        count = wintypes.DWORD(0)
        pdh.PdhGetFormattedCounterArrayW(
            counter,
            _PDH_FMT_DOUBLE,
            ctypes.byref(buf_size),
            ctypes.byref(count),
            None,
        )
        if buf_size.value == 0 or count.value == 0:
            return []
        buf = ctypes.create_string_buffer(buf_size.value)
        if (
            pdh.PdhGetFormattedCounterArrayW(
                counter,
                _PDH_FMT_DOUBLE,
                ctypes.byref(buf_size),
                ctypes.byref(count),
                buf,
            )
            != 0
        ):
            return []
        items = (self._item_cls * count.value).from_buffer(buf)
        out: list[tuple[str, float]] = []
        for i in range(count.value):
            it = items[i]
            if it.FmtValue.CStatus != 0:
                continue
            val = float(it.FmtValue.doubleValue)
            if val >= 0.0:
                out.append((it.szName or "", val))
        return out

    def sample(self) -> dict[str, Any] | None:
        if not self._init():
            return None
        if self._pdh.PdhCollectQueryData(self._query) != 0:
            return None

        engines = {"3D": 0.0, "Copy": 0.0, "VideoEncode": 0.0, "VideoDecode": 0.0}
        for name, val in self._read_array(self._c_engine):
            if val <= 0.0 or "_engtype_" not in name:
                continue
            eng = name.rsplit("_engtype_", 1)[-1].lower()
            if eng == "3d":
                engines["3D"] += val
            elif eng == "copy":
                engines["Copy"] += val
            elif "encode" in eng:
                engines["VideoEncode"] += val
            elif "decode" in eng:
                engines["VideoDecode"] += val

        for k in engines:
            engines[k] = round(min(100.0, engines[k]), 1)

        ded_bytes = 0.0
        for _nm, val in self._read_array(self._c_ded):
            ded_bytes += val
        sh_bytes = 0.0
        for _nm, val in self._read_array(self._c_shared):
            sh_bytes += val

        gb = 1024.0 ** 3
        return {
            "util": round(max(engines.values(), default=0.0), 1),
            "3d": engines["3D"],
            "copy": engines["Copy"],
            "encode": engines["VideoEncode"],
            "decode": engines["VideoDecode"],
            "dedicated_used_gb": round(ded_bytes / gb, 2) if self._c_ded.value else None,
            "shared_used_gb": round(sh_bytes / gb, 2) if self._c_shared.value else None,
        }

    def close(self) -> None:
        if self._pdh is not None and self._query.value:
            try:
                self._pdh.PdhCloseQuery(self._query)
            except Exception:
                pass
            self._query = ctypes.c_void_p()
            self._available = False


class _DiskSeries:
    __slots__ = ("active", "read", "write", "last_read", "last_write", "last_busy_ms")

    def __init__(self) -> None:
        self.active = _zero_deque()
        self.read = _zero_deque()
        self.write = _zero_deque()
        self.last_read: int = 0
        self.last_write: int = 0
        self.last_busy_ms: float | None = None


class _NetSeries:
    __slots__ = ("recv", "send", "last_recv", "last_sent")

    def __init__(self) -> None:
        self.recv = _zero_deque()
        self.send = _zero_deque()
        self.last_recv: int = 0
        self.last_sent: int = 0


class _GpuSeries:
    __slots__ = ("util", "e3d", "copy", "enc", "dec", "ded", "shared")

    def __init__(self) -> None:
        self.util = _zero_deque()
        self.e3d = _zero_deque()
        self.copy = _zero_deque()
        self.enc = _zero_deque()
        self.dec = _zero_deque()
        self.ded = _zero_deque()
        self.shared = _zero_deque()


class PerformanceMonitor:
    """Tüm sistem kaynakları için 60 saniyelik kayan pencere telemetri motoru."""

    _GPU_EXT_TTL = 2.0
    _WIFI_TTL = 15.0

    def __init__(self, *, enable_async_static: bool = True) -> None:
        self._lock = threading.Lock()
        self._closed = False
        self._os_lower = platform.system().strip().lower()
        self._is_windows = self._os_lower == "windows"
        self._is_linux = self._os_lower == "linux"
        self._boot_time = float(psutil.boot_time())

        # Geçmiş tamponları
        self._cpu_hist = _zero_deque()
        self._mem_hist = _zero_deque()
        self._disk_series: dict[str, _DiskSeries] = {}
        self._net_series: dict[str, _NetSeries] = {}
        self._gpu_series: dict[str, _GpuSeries] = {}
        self._last_sample_time: float = 0.0

        # Statik donanım önbellekleri
        self._cpu_static: dict[str, Any] = self._read_fast_cpu_static()
        self._ram_static: dict[str, Any] = {"speed_mts": None, "slots_used": None, "form_factor": "—"}
        self._disks_static: dict[int, dict[str, Any]] = {}
        self._nic_adapters: dict[str, str] = {}
        self._gpus_static: list[dict[str, Any]] = []
        self._wifi_cache: dict[str, tuple[str, int | None]] = {}
        self._last_wifi_time: float = 0.0

        # GPU yardımcıları
        self._pdh_gpu = _PerfGpuPdhCollector()
        self._ext_gpu_mode: str | None = None  # None | "pynvml" | "nvidia-smi" | "disabled"
        self._nvml = None
        self._nvml_handles: list = []
        self._last_ext_gpu_time: float = 0.0
        self._cached_ext_gpus: list[dict[str, Any]] = []

        self._enable_async_static = enable_async_static
        self._static_started = False
        self._static_proc: subprocess.Popen[str] | None = None

        # CPU yüzde ilk ısınma
        try:
            psutil.cpu_percent(interval=None)
        except Exception:
            pass

        if self._is_linux:
            self._enrich_linux_static()

    # --- Statik Donanım Okuma ---
    def _read_fast_cpu_static(self) -> dict[str, Any]:
        model = platform.processor() or "—"
        base_ghz: float | None = None
        if self._is_windows:
            try:
                import winreg

                with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE,
                    r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                ) as key:
                    name, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                    if str(name).strip():
                        model = str(name).strip()
                    try:
                        mhz, _ = winreg.QueryValueEx(key, "~MHz")
                        if int(mhz) > 0:
                            base_ghz = round(int(mhz) / 1000.0, 2)
                    except OSError:
                        pass
            except Exception:
                pass
        elif self._is_linux:
            p = Path("/proc/cpuinfo")
            if p.is_file():
                try:
                    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                        if line.startswith("model name") and ":" in line:
                            model = line.split(":", 1)[1].strip()
                            break
                except OSError:
                    pass

        phys = int(psutil.cpu_count(logical=False) or 1)
        logical = int(psutil.cpu_count(logical=True) or phys)
        return {
            "model_name": model,
            "base_ghz": base_ghz,
            "sockets": 1,
            "physical_cores": phys,
            "logical_processors": logical,
            "virtualization": "unknown",
        }

    def _enrich_linux_static(self) -> None:
        disks: dict[int, dict[str, Any]] = {}
        block_dir = Path("/sys/block")
        if block_dir.is_dir():
            idx = 0
            for entry in sorted(block_dir.iterdir()):
                nm = entry.name
                if nm.startswith(("loop", "ram", "dm-", "sr")):
                    continue
                rot_file = entry / "queue" / "rotational"
                size_file = entry / "size"
                model_file = entry / "device" / "model"
                disk_type = "—"
                if nm.startswith("nvme"):
                    disk_type = "NVMe"
                elif rot_file.is_file():
                    try:
                        disk_type = "HDD" if rot_file.read_text().strip() == "1" else "SSD"
                    except OSError:
                        pass
                cap_gb: float | None = None
                if size_file.is_file():
                    try:
                        cap_gb = round((int(size_file.read_text().strip()) * 512) / (1024.0 ** 3), 1)
                    except (OSError, ValueError):
                        pass
                model = ""
                if model_file.is_file():
                    try:
                        model = model_file.read_text(encoding="utf-8", errors="ignore").strip()
                    except OSError:
                        pass
                disks[idx] = {
                    "key": nm,
                    "model_name": model or nm,
                    "disk_type": disk_type,
                    "capacity_gb": cap_gb,
                    "formatted_gb": cap_gb,
                    "drive_letters": f"/dev/{nm}",
                    "is_system_disk": (idx == 0),
                }
                idx += 1
        with self._lock:
            self._disks_static = disks

    def _enrich_windows_static_bg(self) -> None:
        if self._closed:
            return
        ps_script = (
            "$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1 "
            "Name,NumberOfCores,NumberOfLogicalProcessors,MaxClockSpeed,VirtualizationFirmwareEnabled; "
            "$ram = @(Get-CimInstance Win32_PhysicalMemory | Select-Object Capacity,Speed,ConfiguredClockSpeed,FormFactor); "
            "$phys = @(Get-PhysicalDisk -ErrorAction SilentlyContinue | Select-Object DeviceId,FriendlyName,MediaType,BusType,Size); "
            "$drv = @(Get-CimInstance Win32_DiskDrive | Select-Object Index,Model,Size,InterfaceType); "
            "$parts = @(Get-Partition -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter } | "
            "Select-Object DiskNumber,DriveLetter,Size,IsSystem,IsBoot); "
            "$gpus = @(Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM,DriverVersion,DriverDate); "
            "$nics = @(Get-CimInstance Win32_NetworkAdapter | Where-Object { $_.NetConnectionID } | "
            "Select-Object NetConnectionID,Name,Description); "
            "@{cpu=$cpu;ram=$ram;phys=$phys;drv=$drv;parts=$parts;gpus=$gpus;nics=$nics} | "
            "ConvertTo-Json -Depth 4 -Compress"
        )
        creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
        proc: subprocess.Popen[str] | None = None
        try:
            proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags,
            )
            self._static_proc = proc
            if self._closed:
                proc.kill()
                proc.wait(timeout=1.0)
                return
            stdout, _stderr = proc.communicate(timeout=12)
            if proc.returncode != 0 or not stdout.strip():
                return
            data = json.loads(stdout)
        except subprocess.TimeoutExpired:
            if proc is not None:
                try:
                    proc.kill()
                    proc.communicate(timeout=1.0)
                except Exception:
                    pass
            return
        except Exception as exc:
            logger.debug("Windows static hardware enrichment skipped: %s", exc)
            return
        finally:
            if self._static_proc is proc:
                self._static_proc = None

        if self._closed or not isinstance(data, dict):
            return

        cpu_raw = data.get("cpu") or {}
        ram_raw = data.get("ram") or []
        if isinstance(ram_raw, dict):
            ram_raw = [ram_raw]
        phys_raw = data.get("phys") or []
        if isinstance(phys_raw, dict):
            phys_raw = [phys_raw]
        drv_raw = data.get("drv") or []
        if isinstance(drv_raw, dict):
            drv_raw = [drv_raw]
        parts_raw = data.get("parts") or []
        if isinstance(parts_raw, dict):
            parts_raw = [parts_raw]
        gpus_raw = data.get("gpus") or []
        if isinstance(gpus_raw, dict):
            gpus_raw = [gpus_raw]
        nics_raw = data.get("nics") or []
        if isinstance(nics_raw, dict):
            nics_raw = [nics_raw]

        gb = 1024.0 ** 3

        # Disk birleştirme
        phys_by_id: dict[int, dict[str, Any]] = {}
        for item in phys_raw:
            try:
                phys_by_id[int(item.get("DeviceId"))] = item
            except (TypeError, ValueError):
                continue

        letters_by_disk: dict[int, list[str]] = {}
        formatted_by_disk: dict[int, float] = {}
        system_by_disk: dict[int, bool] = {}
        for pt in parts_raw:
            try:
                dn = int(pt.get("DiskNumber"))
            except (TypeError, ValueError):
                continue
            dl = str(pt.get("DriveLetter") or "").strip()
            if dl:
                letters_by_disk.setdefault(dn, []).append(f"{dl}:")
            try:
                formatted_by_disk[dn] = formatted_by_disk.get(dn, 0.0) + (float(pt.get("Size") or 0) / gb)
            except (TypeError, ValueError):
                pass
            if pt.get("IsSystem") or pt.get("IsBoot"):
                system_by_disk[dn] = True

        disks_static: dict[int, dict[str, Any]] = {}
        for drv in drv_raw:
            try:
                idx = int(drv.get("Index"))
            except (TypeError, ValueError):
                continue
            phys = phys_by_id.get(idx, {})
            bus = str(phys.get("BusType") or "").strip().upper()
            media = str(phys.get("MediaType") or "").strip().upper()
            if bus == "NVME":
                dtype = "NVMe"
            elif "SSD" in media:
                dtype = "SSD"
            elif "HDD" in media:
                dtype = "HDD"
            elif str(drv.get("InterfaceType") or "").upper() == "IDE":
                dtype = "HDD"
            else:
                dtype = "SSD" if "SSD" in str(drv.get("Model") or "").upper() else "—"

            cap_raw = phys.get("Size") or drv.get("Size") or 0
            cap_gb = round(float(cap_raw) / gb, 1) if cap_raw else None
            fmt_gb = round(formatted_by_disk[idx], 1) if idx in formatted_by_disk else cap_gb
            model = str(phys.get("FriendlyName") or drv.get("Model") or f"Disk {idx}").strip()
            letters = " ".join(sorted(letters_by_disk.get(idx, [])))
            disks_static[idx] = {
                "key": f"PhysicalDrive{idx}",
                "model_name": model,
                "disk_type": dtype,
                "capacity_gb": cap_gb,
                "formatted_gb": fmt_gb,
                "drive_letters": letters,
                "is_system_disk": bool(system_by_disk.get(idx, False)),
            }

        # RAM
        speeds = [int(r.get("ConfiguredClockSpeed") or r.get("Speed") or 0) for r in ram_raw]
        speeds = [s for s in speeds if s > 0]
        ff_codes = [int(r.get("FormFactor") or 0) for r in ram_raw if r.get("FormFactor")]
        form_factor = _FORM_FACTOR_MAP.get(ff_codes[0], "—") if ff_codes else "—"

        # GPU
        gpus_static: list[dict[str, Any]] = []
        for idx, g in enumerate(gpus_raw):
            name = str(g.get("Name") or f"GPU {idx}").strip()
            adapter_ram = g.get("AdapterRAM")
            ded_total = None
            if adapter_ram and float(adapter_ram) > 0:
                ded_total = round(float(adapter_ram) / gb, 1)
            gpus_static.append(
                {
                    "index": idx,
                    "name": name,
                    "dedicated_total_gb": ded_total,
                    "driver_version": str(g.get("DriverVersion") or "—").strip(),
                    "driver_date": _parse_wmi_date(g.get("DriverDate")),
                }
            )

        # NIC açıklamaları
        nic_adapters: dict[str, str] = {}
        for n in nics_raw:
            cid = _normalize_nic_key(str(n.get("NetConnectionID") or ""))
            desc = str(n.get("Name") or n.get("Description") or "").strip()
            if cid and desc:
                nic_adapters[cid] = desc

        with self._lock:
            if cpu_raw:
                if cpu_raw.get("Name"):
                    self._cpu_static["model_name"] = str(cpu_raw["Name"]).strip()
                if cpu_raw.get("MaxClockSpeed"):
                    self._cpu_static["base_ghz"] = round(float(cpu_raw["MaxClockSpeed"]) / 1000.0, 2)
                if cpu_raw.get("NumberOfCores"):
                    self._cpu_static["physical_cores"] = int(cpu_raw["NumberOfCores"])
                if cpu_raw.get("NumberOfLogicalProcessors"):
                    self._cpu_static["logical_processors"] = int(cpu_raw["NumberOfLogicalProcessors"])
                virt = cpu_raw.get("VirtualizationFirmwareEnabled")
                if virt is True:
                    self._cpu_static["virtualization"] = "enabled"
                elif virt is False:
                    self._cpu_static["virtualization"] = "disabled"
            self._ram_static = {
                "speed_mts": speeds[0] if speeds else None,
                "slots_used": len(ram_raw) if ram_raw else None,
                "form_factor": form_factor,
            }
            if disks_static:
                self._disks_static = disks_static
            if gpus_static:
                self._gpus_static = gpus_static
            if nic_adapters:
                self._nic_adapters = nic_adapters

    def _refresh_wifi_info(self) -> dict[str, tuple[str, int | None]]:
        now = time.monotonic()
        if self._last_wifi_time > 0.0 and (now - self._last_wifi_time) < self._WIFI_TTL:
            return self._wifi_cache
        self._last_wifi_time = now
        info: dict[str, tuple[str, int | None]] = {}
        creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))

        if self._is_windows:
            try:
                proc = subprocess.run(
                    ["netsh", "wlan", "show", "interfaces"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=2.0,
                    creationflags=creationflags,
                )
                if proc.returncode == 0:
                    cur_name = ""
                    cur_ssid = ""
                    cur_sig: int | None = None
                    for line in proc.stdout.splitlines():
                        s = line.strip()
                        if ":" not in s:
                            continue
                        k, v = s.split(":", 1)
                        kl = k.strip().lower()
                        val = v.strip()
                        if kl in ("name", "ad"):
                            if cur_name:
                                info[_normalize_nic_key(cur_name)] = (cur_ssid, cur_sig)
                            cur_name, cur_ssid, cur_sig = val, "", None
                        elif kl == "ssid" and "bssid" not in kl:
                            cur_ssid = val
                        elif kl in ("signal", "sinyal"):
                            digits = "".join(ch for ch in val if ch.isdigit())
                            cur_sig = int(digits) if digits else None
                    if cur_name:
                        info[_normalize_nic_key(cur_name)] = (cur_ssid, cur_sig)
            except Exception:
                pass
        elif self._is_linux:
            if shutil.which("iwgetid"):
                try:
                    out = subprocess.check_output(["iwgetid", "-r"], text=True, timeout=1.5).strip()
                    if out:
                        info["__default_wifi__"] = (out, None)
                except Exception:
                    pass
        self._wifi_cache = info
        return info

    def _sample_ext_gpus(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        if self._last_ext_gpu_time > 0.0 and (now - self._last_ext_gpu_time) < self._GPU_EXT_TTL:
            return self._cached_ext_gpus
        self._last_ext_gpu_time = now

        if self._ext_gpu_mode == "disabled":
            return []

        if self._ext_gpu_mode is None:
            try:
                import pynvml  # type: ignore[import-not-found]

                pynvml.nvmlInit()
                cnt = pynvml.nvmlDeviceGetCount()
                self._nvml_handles = [pynvml.nvmlDeviceGetHandleByIndex(i) for i in range(cnt)]
                if self._nvml_handles:
                    self._nvml = pynvml
                    self._ext_gpu_mode = "pynvml"
            except Exception:
                self._ext_gpu_mode = "nvidia-smi" if shutil.which("nvidia-smi") else "disabled"

        rows: list[dict[str, Any]] = []
        if self._ext_gpu_mode == "pynvml" and self._nvml is not None:
            try:
                nv = self._nvml
                drv = str(nv.nvmlSystemGetDriverVersion() or "—")
                for idx, h in enumerate(self._nvml_handles):
                    name = str(nv.nvmlDeviceGetName(h))
                    util = float(nv.nvmlDeviceGetUtilizationRates(h).gpu)
                    mem = nv.nvmlDeviceGetMemoryInfo(h)
                    try:
                        temp = float(nv.nvmlDeviceGetTemperature(h, nv.NVML_TEMPERATURE_GPU))
                    except Exception:
                        temp = None
                    rows.append(
                        {
                            "index": idx,
                            "name": name,
                            "util": round(util, 1),
                            "dedicated_used_gb": round(float(mem.used) / (1024.0 ** 3), 2),
                            "dedicated_total_gb": round(float(mem.total) / (1024.0 ** 3), 2),
                            "temperature_c": temp,
                            "driver_version": drv,
                        }
                    )
            except Exception:
                self._ext_gpu_mode = "disabled"
                rows = []
        elif self._ext_gpu_mode == "nvidia-smi":
            creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                proc = subprocess.run(
                    [
                        "nvidia-smi",
                        "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu,driver_version",
                        "--format=csv,noheader,nounits",
                    ],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=1.5,
                    creationflags=creationflags,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    for line in proc.stdout.splitlines():
                        parts = [p.strip() for p in line.split(",")]
                        if len(parts) < 7:
                            continue
                        try:
                            idx = int(parts[0])
                            util = float(parts[2])
                            mem_used = float(parts[3]) / 1024.0
                            mem_total = float(parts[4]) / 1024.0
                            temp = float(parts[5])
                        except ValueError:
                            continue
                        rows.append(
                            {
                                "index": idx,
                                "name": parts[1],
                                "util": round(max(0.0, min(100.0, util)), 1),
                                "dedicated_used_gb": round(mem_used, 2),
                                "dedicated_total_gb": round(mem_total, 2),
                                "temperature_c": round(temp, 1),
                                "driver_version": parts[6],
                            }
                        )
            except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
                self._ext_gpu_mode = "disabled"

        self._cached_ext_gpus = rows
        return rows

    # --- Canlı Örnekleme ---
    def sample_once(self) -> PerformanceSnapshot:
        """Tüm kaynaklar için tek bir canlı telemetri örneği alır."""
        with self._lock:
            if (
                self._is_windows
                and self._enable_async_static
                and not self._static_started
                and not self._closed
            ):
                self._static_started = True
                threading.Thread(
                    target=self._enrich_windows_static_bg,
                    name="PerfStaticHardware",
                    daemon=True,
                ).start()
            now = time.monotonic()
            has_prev = self._last_sample_time > 0.0
            dt = max(0.05, now - self._last_sample_time) if has_prev else 1.0
            dt_ms = dt * 1000.0

            # 1. CPU & Bellek
            cpu_pct = max(0.0, min(100.0, float(psutil.cpu_percent(interval=None))))
            self._cpu_hist.append(round(cpu_pct, 1))

            freq_ghz: float | None = None
            try:
                cf = psutil.cpu_freq()
                if cf and cf.current and cf.current > 0:
                    freq_ghz = round(float(cf.current) / 1000.0, 2)
            except Exception:
                pass

            vm = psutil.virtual_memory()
            gb = 1024.0 ** 3
            total_gb = float(vm.total) / gb
            avail_gb = float(vm.available) / gb
            used_gb = max(0.0, total_gb - avail_gb)
            mem_pct = max(0.0, min(100.0, float(vm.percent)))
            self._mem_hist.append(round(mem_pct, 1))

            committed_gb: float | None = None
            commit_limit_gb: float | None = None
            cached_gb: float | None = None
            paged_mb: float | None = None
            nonpaged_mb: float | None = None
            proc_count = 0
            thread_count: int | None = None
            handle_count: int | None = None

            if self._is_windows:
                pinfo = _read_windows_perf_info()
                if pinfo is not None:
                    proc_count = pinfo["processes"]
                    thread_count = pinfo["threads"]
                    handle_count = pinfo["handles"]
                    committed_gb = round(pinfo["committed_gb"], 1)
                    commit_limit_gb = round(pinfo["commit_limit_gb"], 1)
                    cached_gb = round(pinfo["cached_gb"], 1)
                    paged_mb = round(pinfo["paged_pool_mb"], 0)
                    nonpaged_mb = round(pinfo["nonpaged_pool_mb"], 0)
                else:
                    proc_count = len(psutil.pids())
            else:
                proc_count = len(psutil.pids())
                minfo = _read_linux_meminfo()
                if minfo:
                    cached_bytes = minfo.get("Cached", 0.0) + minfo.get("Buffers", 0.0)
                    cached_gb = round(cached_bytes / gb, 1)
                    c_lim = minfo.get("CommitLimit", 0.0)
                    c_tot = minfo.get("Committed_AS", 0.0)
                    if c_lim > 0:
                        commit_limit_gb = round(c_lim / gb, 1)
                    if c_tot > 0:
                        committed_gb = round(c_tot / gb, 1)

            in_use_ratio = max(0.0, min(1.0, used_gb / max(0.01, total_gb)))
            raw_cached = max(0.0, (cached_gb or 0.0) / max(0.01, total_gb))
            cached_ratio = min(raw_cached, max(0.0, 1.0 - in_use_ratio))
            free_ratio = max(0.0, 1.0 - in_use_ratio - cached_ratio)

            cpu_tel = CpuTelemetry(
                model_name=self._cpu_static["model_name"],
                utilization_percent=round(cpu_pct, 1),
                current_ghz=freq_ghz if freq_ghz is not None else self._cpu_static["base_ghz"],
                base_ghz=self._cpu_static["base_ghz"],
                processes=proc_count,
                threads=thread_count,
                handles=handle_count,
                uptime_seconds=max(0.0, time.time() - self._boot_time),
                sockets=self._cpu_static["sockets"],
                physical_cores=self._cpu_static["physical_cores"],
                logical_processors=self._cpu_static["logical_processors"],
                virtualization=self._cpu_static["virtualization"],
                history=list(self._cpu_hist),
            )

            mem_tel = MemoryTelemetry(
                total_gb=round(total_gb, 1),
                used_gb=round(used_gb, 1),
                available_gb=round(avail_gb, 1),
                percent=round(mem_pct, 1),
                committed_gb=committed_gb,
                commit_limit_gb=commit_limit_gb,
                cached_gb=cached_gb,
                paged_pool_mb=paged_mb,
                nonpaged_pool_mb=nonpaged_mb,
                in_use_ratio=in_use_ratio,
                cached_ratio=cached_ratio,
                free_ratio=free_ratio,
                speed_mts=self._ram_static["speed_mts"],
                slots_used=self._ram_static["slots_used"],
                form_factor=self._ram_static["form_factor"],
                history=list(self._mem_hist),
            )

            # 2. Diskler
            disks_tel: list[DiskTelemetry] = []
            try:
                per_disk = psutil.disk_io_counters(perdisk=True) or {}
            except Exception:
                per_disk = {}

            for key in sorted(per_disk.keys()):
                if self._is_linux and key.startswith(("loop", "ram", "dm-", "sr")):
                    continue
                if self._is_linux and re.search(r"\d+$", key) and not key.startswith("nvme"):
                    continue
                if self._is_linux and key.startswith("nvme") and "p" in key.split("n", 1)[-1]:
                    continue

                cnt = per_disk[key]
                r_bytes = int(getattr(cnt, "read_bytes", 0) or 0)
                w_bytes = int(getattr(cnt, "write_bytes", 0) or 0)
                busy_ms = float(
                    getattr(cnt, "busy_time", None)
                    or (int(getattr(cnt, "read_time", 0) or 0) + int(getattr(cnt, "write_time", 0) or 0))
                )

                series = self._disk_series.get(key)
                if series is None:
                    series = _DiskSeries()
                    series.last_read = r_bytes
                    series.last_write = w_bytes
                    series.last_busy_ms = busy_ms
                    self._disk_series[key] = series
                    read_kb_s = 0.0
                    write_kb_s = 0.0
                    active_pct = 0.0
                else:
                    read_kb_s = max(0.0, (r_bytes - series.last_read) / dt / 1024.0) if has_prev else 0.0
                    write_kb_s = max(0.0, (w_bytes - series.last_write) / dt / 1024.0) if has_prev else 0.0
                    delta_busy = busy_ms - (series.last_busy_ms or 0.0)
                    active_pct = max(0.0, min(100.0, (delta_busy / dt_ms) * 100.0)) if has_prev else 0.0
                    series.last_read = r_bytes
                    series.last_write = w_bytes
                    series.last_busy_ms = busy_ms

                series.active.append(round(active_pct, 1))
                series.read.append(round(read_kb_s, 1))
                series.write.append(round(write_kb_s, 1))

                m_idx = re.search(r"(\d+)$", key)
                d_idx = int(m_idx.group(1)) if m_idx else len(disks_tel)
                meta = self._disks_static.get(d_idx, {})
                letters = str(meta.get("drive_letters") or "")
                label = f"Disk {d_idx}" + (f" ({letters})" if letters else "")
                disks_tel.append(
                    DiskTelemetry(
                        disk_id=f"disk:{key}",
                        index=d_idx,
                        display_label=label,
                        drive_letters=letters,
                        model_name=str(meta.get("model_name") or key),
                        disk_type=str(meta.get("disk_type") or "—"),
                        capacity_gb=meta.get("capacity_gb"),
                        formatted_gb=meta.get("formatted_gb"),
                        is_system_disk=meta.get("is_system_disk"),
                        active_percent=round(active_pct, 1),
                        read_kb_s=round(read_kb_s, 1),
                        write_kb_s=round(write_kb_s, 1),
                        active_history=list(series.active),
                        read_history=list(series.read),
                        write_history=list(series.write),
                    )
                )

            # 3. Ağ arayüzleri
            nets_tel: list[NetworkTelemetry] = []
            try:
                if_stats = psutil.net_if_stats() or {}
                if_io = psutil.net_io_counters(pernic=True) or {}
                if_addrs = psutil.net_if_addrs() or {}
            except Exception:
                if_stats, if_io, if_addrs = {}, {}, {}

            wifi_map = self._refresh_wifi_info()
            for nic_name in sorted(if_stats.keys()):
                st = if_stats[nic_name]
                if not st.isup or _is_ignored_nic(nic_name):
                    continue
                io = if_io.get(nic_name)
                if io is None:
                    continue
                r_bytes = int(io.bytes_recv)
                s_bytes = int(io.bytes_sent)

                nseries = self._net_series.get(nic_name)
                if nseries is None:
                    nseries = _NetSeries()
                    nseries.last_recv = r_bytes
                    nseries.last_sent = s_bytes
                    self._net_series[nic_name] = nseries
                    recv_kbps = 0.0
                    send_kbps = 0.0
                else:
                    recv_kbps = max(0.0, ((r_bytes - nseries.last_recv) * 8.0) / dt / 1000.0) if has_prev else 0.0
                    send_kbps = max(0.0, ((s_bytes - nseries.last_sent) * 8.0) / dt / 1000.0) if has_prev else 0.0
                    nseries.last_recv = r_bytes
                    nseries.last_sent = s_bytes

                nseries.recv.append(round(recv_kbps, 1))
                nseries.send.append(round(send_kbps, 1))

                ipv4 = "—"
                ipv6 = "—"
                for addr in if_addrs.get(nic_name, []):
                    if addr.family == socket.AF_INET and ipv4 == "—":
                        ipv4 = str(addr.address)
                    elif addr.family == socket.AF_INET6 and ipv6 == "—":
                        ipv6 = str(addr.address).split("%", 1)[0]

                adapter_name = self._nic_adapters.get(_normalize_nic_key(nic_name), nic_name)
                conn_type = _detect_connection_type(nic_name, adapter_name)
                ssid = ""
                signal_pct: int | None = None
                if conn_type == "Wi-Fi":
                    w = wifi_map.get(_normalize_nic_key(nic_name)) or wifi_map.get("__default_wifi__")
                    if w is not None:
                        ssid, signal_pct = w

                nets_tel.append(
                    NetworkTelemetry(
                        nic_id=f"net:{nic_name}",
                        name=nic_name,
                        adapter_name=adapter_name,
                        connection_type=conn_type,
                        send_kbps=round(send_kbps, 1),
                        recv_kbps=round(recv_kbps, 1),
                        ipv4=ipv4,
                        ipv6=ipv6,
                        ssid=ssid,
                        signal_percent=signal_pct,
                        link_speed_mbps=int(st.speed) if st.speed and st.speed > 0 else None,
                        recv_history=list(nseries.recv),
                        send_history=list(nseries.send),
                    )
                )

            # 4. GPU'lar
            pdh_data = self._pdh_gpu.sample() if self._is_windows else None
            ext_gpus = self._sample_ext_gpus()
            gpu_count = max(len(self._gpus_static), len(ext_gpus), 1 if pdh_data is not None else 0)
            shared_total_default = round(total_gb / 2.0, 1) if self._is_windows else None

            gpus_tel: list[GpuTelemetry] = []
            for idx in range(gpu_count):
                s_meta = self._gpus_static[idx] if idx < len(self._gpus_static) else {}
                e_meta = ext_gpus[idx] if idx < len(ext_gpus) else {}
                gid = f"gpu:{idx}"
                gseries = self._gpu_series.get(gid)
                if gseries is None:
                    gseries = _GpuSeries()
                    self._gpu_series[gid] = gseries

                name = str(e_meta.get("name") or s_meta.get("name") or f"GPU {idx}")
                util_val = (
                    pdh_data["util"]
                    if (pdh_data is not None and idx == 0)
                    else e_meta.get("util")
                )
                e3d = pdh_data["3d"] if (pdh_data is not None and idx == 0) else util_val
                ecopy = pdh_data["copy"] if (pdh_data is not None and idx == 0) else None
                eenc = pdh_data["encode"] if (pdh_data is not None and idx == 0) else None
                edec = pdh_data["decode"] if (pdh_data is not None and idx == 0) else None

                ded_used = e_meta.get("dedicated_used_gb")
                if ded_used is None and pdh_data is not None and idx == 0:
                    ded_used = pdh_data.get("dedicated_used_gb")
                ded_total = e_meta.get("dedicated_total_gb") or s_meta.get("dedicated_total_gb")
                sh_used = pdh_data.get("shared_used_gb") if (pdh_data is not None and idx == 0) else None
                sh_total = shared_total_default

                gseries.util.append(float(util_val or 0.0))
                gseries.e3d.append(float(e3d or 0.0))
                gseries.copy.append(float(ecopy or 0.0))
                gseries.enc.append(float(eenc or 0.0))
                gseries.dec.append(float(edec or 0.0))
                gseries.ded.append(float(ded_used or 0.0))
                gseries.shared.append(float(sh_used or 0.0))

                drv_ver = str(s_meta.get("driver_version") or e_meta.get("driver_version") or "—")
                drv_date = str(s_meta.get("driver_date") or "—")

                gpus_tel.append(
                    GpuTelemetry(
                        gpu_id=gid,
                        index=idx,
                        name=name,
                        utilization_percent=util_val,
                        engine_3d=e3d,
                        engine_copy=ecopy,
                        engine_encode=eenc,
                        engine_decode=edec,
                        dedicated_used_gb=ded_used,
                        dedicated_total_gb=ded_total,
                        shared_used_gb=sh_used,
                        shared_total_gb=sh_total,
                        temperature_c=e_meta.get("temperature_c"),
                        driver_version=drv_ver,
                        driver_date=drv_date,
                        util_history=list(gseries.util),
                        history_3d=list(gseries.e3d),
                        history_copy=list(gseries.copy),
                        history_encode=list(gseries.enc),
                        history_decode=list(gseries.dec),
                        dedicated_history=list(gseries.ded),
                        shared_history=list(gseries.shared),
                    )
                )

            self._last_sample_time = now
            return PerformanceSnapshot(
                timestamp=time.time(),
                cpu=cpu_tel,
                memory=mem_tel,
                disks=disks_tel,
                networks=nets_tel,
                gpus=gpus_tel,
            )

    def close(self) -> None:
        with self._lock:
            self._closed = True
            static_proc = self._static_proc
            self._static_proc = None
            if static_proc is not None and static_proc.poll() is None:
                try:
                    static_proc.kill()
                    static_proc.wait(timeout=1.0)
                except Exception:
                    pass
            self._pdh_gpu.close()
            if self._nvml is not None:
                try:
                    self._nvml.nvmlShutdown()
                except Exception:
                    pass
                self._nvml = None
