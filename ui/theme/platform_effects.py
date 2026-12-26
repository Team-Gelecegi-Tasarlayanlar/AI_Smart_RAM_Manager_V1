"""İşletim sistemi vurgu rengi okuma yardımcıları.

Desteklenen kaynaklar:
- Windows: Registry (`HKCU\\Software\\Microsoft\\Windows\\DWM\\AccentColor`),
  `dwmapi.DwmGetColorizationColor`, Qt `QPalette.Accent` ve resmi varsayılan
  (`#0078D4`).
- Linux GNOME: `gsettings get org.gnome.desktop.interface accent-color`
  ve Adwaita varsayılanı (`#3584E4`).
- Linux KDE: `kdeglobals` (`[General] AccentColor` veya `[Colors:Selection]`)
  ve Breeze varsayılanı (`#3DAEE9`).
"""

from __future__ import annotations

import configparser
import ctypes
import os
import platform
import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtGui import QColor, QGuiApplication, QPalette

TASK_MANAGER_GREEN = "#4CC24E"
WINDOWS_DEFAULT_ACCENT = "#0078D4"
GNOME_DEFAULT_ACCENT = "#3584E4"
KDE_DEFAULT_ACCENT = "#3DAEE9"

GNOME_ACCENT_MAP: dict[str, str] = {
    "blue": "#3584E4",
    "teal": "#2190A4",
    "green": "#3A944A",
    "yellow": "#C88800",
    "orange": "#ED5B00",
    "red": "#E62D42",
    "pink": "#D56199",
    "purple": "#9141AC",
    "slate": "#6F8396",
}

VALID_ACCENT_SOURCES = (
    "task_manager_green",
    "system_auto",
    "windows_default",
    "gnome_default",
    "kde_default",
    "custom",
)


def detect_desktop_environment(
    os_override: str | None = None,
    desktop_override: str | None = None,
) -> str:
    """Mevcut işletim sistemi / masaüstü ortamını (`windows`, `kde`, `gnome`, `linux`) döner."""
    os_name = (os_override or platform.system()).strip().lower()
    if os_name == "windows":
        return "windows"

    desktop = (
        desktop_override
        if desktop_override is not None
        else (
            os.environ.get("XDG_CURRENT_DESKTOP", "")
            + " "
            + os.environ.get("DESKTOP_SESSION", "")
        )
    ).lower()

    if "kde" in desktop or "plasma" in desktop:
        return "kde"
    if "gnome" in desktop or "ubuntu" in desktop or "unity" in desktop:
        return "gnome"
    return "linux"


def _read_windows_accent() -> tuple[str, str] | None:
    """Windows aktif vurgu rengini sırayla Registry, DWM ve Qt paletinden okur."""
    # 1. Registry: HKCU\Software\Microsoft\Windows\DWM\AccentColor (ABGR)
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as key:
            raw_val, _ = winreg.QueryValueEx(key, "AccentColor")
            raw = int(raw_val)
            r = raw & 0xFF
            g = (raw >> 8) & 0xFF
            b = (raw >> 16) & 0xFF
            if (r, g, b) != (0, 0, 0):
                return (f"#{r:02X}{g:02X}{b:02X}", "windows_registry")
    except Exception:
        pass

    # 2. DWM API: DwmGetColorizationColor (ARGB)
    try:
        color = ctypes.c_uint32()
        opaque = ctypes.c_int()
        hr = ctypes.windll.dwmapi.DwmGetColorizationColor(
            ctypes.byref(color), ctypes.byref(opaque)
        )
        if hr == 0 and color.value != 0:
            val = color.value
            r = (val >> 16) & 0xFF
            g = (val >> 8) & 0xFF
            b = val & 0xFF
            if (r, g, b) != (0, 0, 0):
                return (f"#{r:02X}{g:02X}{b:02X}", "windows_dwm")
    except Exception:
        pass

    # 3. Qt sistem paleti (Accent role, Qt 6.6+)
    try:
        if QGuiApplication.instance() is not None and hasattr(QPalette.ColorRole, "Accent"):
            c = QGuiApplication.palette().color(QPalette.ColorRole.Accent)
            if c.isValid() and c.saturation() > 15:
                return (c.name().upper(), "qt_palette")
    except Exception:
        pass

    return None


_GNOME_ACCENT_CACHE: tuple[float, tuple[str, str] | None] | None = None
_GNOME_REFRESH_IN_PROGRESS: bool = False


def _fetch_gnome_accent_sync() -> tuple[str, str] | None:
    try:
        res = subprocess.run(
            ["gsettings", "get", "org.gnome.desktop.interface", "accent-color"],
            capture_output=True,
            text=True,
            timeout=0.6,
            check=False,
        )
        if res.returncode == 0:
            token = res.stdout.strip().strip("'\"").lower()
            if token in GNOME_ACCENT_MAP:
                return (GNOME_ACCENT_MAP[token], "gnome_gsettings")
    except Exception:
        pass
    return None


def _refresh_gnome_accent_bg() -> None:
    global _GNOME_ACCENT_CACHE, _GNOME_REFRESH_IN_PROGRESS
    try:
        val = _fetch_gnome_accent_sync()
        _GNOME_ACCENT_CACHE = (time.monotonic(), val)
    finally:
        _GNOME_REFRESH_IN_PROGRESS = False


def _read_gnome_accent() -> tuple[str, str] | None:
    """GNOME `gsettings` üzerinden aktif vurgu rengini önbellekli/non-blocking okur."""
    global _GNOME_ACCENT_CACHE, _GNOME_REFRESH_IN_PROGRESS
    now = time.monotonic()
    if _GNOME_ACCENT_CACHE is not None:
        cached_at, cached_val = _GNOME_ACCENT_CACHE
        if (now - cached_at) >= _SYSTEM_ACCENT_TTL_SECONDS and not _GNOME_REFRESH_IN_PROGRESS:
            _GNOME_REFRESH_IN_PROGRESS = True
            threading.Thread(
                target=_refresh_gnome_accent_bg,
                name="GnomeAccentRefresh",
                daemon=True,
            ).start()
        return cached_val
    val = _fetch_gnome_accent_sync()
    _GNOME_ACCENT_CACHE = (now, val)
    return val


def _parse_rgb_triplet(value: str) -> str | None:
    """`R,G,B` veya `#RRGGBB` biçimini güvenli biçimde `#RRGGBB` stringine çevirir."""
    cleaned = value.strip()
    if cleaned.startswith("#") and QColor(cleaned).isValid():
        return QColor(cleaned).name().upper()
    parts = [p.strip() for p in cleaned.split(",")]
    if len(parts) >= 3:
        try:
            r, g, b = (max(0, min(255, int(parts[i]))) for i in range(3))
            return f"#{r:02X}{g:02X}{b:02X}"
        except ValueError:
            return None
    return None


def _read_kde_accent(kdeglobals_path: Path | None = None) -> tuple[str, str] | None:
    """KDE `kdeglobals` dosyasından aktif vurgu rengini okur."""
    candidates = [kdeglobals_path] if kdeglobals_path is not None else [
        Path.home() / ".config" / "kdeglobals",
    ]
    for path in candidates:
        if path is None or not path.is_file():
            continue
        try:
            parser = configparser.ConfigParser(interpolation=None)
            parser.read(path, encoding="utf-8")
            for section, option in (
                ("General", "AccentColor"),
                ("Colors:Selection", "BackgroundNormal"),
            ):
                if parser.has_option(section, option):
                    parsed = _parse_rgb_triplet(parser.get(section, option))
                    if parsed:
                        return (parsed, "kde_kdeglobals")
        except Exception:
            continue
    return None


_SYSTEM_ACCENT_CACHE: tuple[float, tuple[str, str]] | None = None
_SYSTEM_ACCENT_TTL_SECONDS = 30.0


def clear_system_accent_cache() -> None:
    """Önbelleğe alınmış işletim sistemi vurgu rengini temizler."""
    global _SYSTEM_ACCENT_CACHE, _GNOME_ACCENT_CACHE
    _SYSTEM_ACCENT_CACHE = None
    _GNOME_ACCENT_CACHE = None


def read_system_accent_color(
    *,
    os_override: str | None = None,
    desktop_override: str | None = None,
    kdeglobals_path: Path | None = None,
    force_refresh: bool = False,
) -> tuple[str, str]:
    """Aktif OS / masaüstü ortamının vurgu rengini ve kaynağını döner (30s önbellekli)."""
    global _SYSTEM_ACCENT_CACHE
    use_cache = (
        os_override is None
        and desktop_override is None
        and kdeglobals_path is None
        and not force_refresh
    )
    if use_cache and _SYSTEM_ACCENT_CACHE is not None:
        cached_at, cached_val = _SYSTEM_ACCENT_CACHE
        if (time.monotonic() - cached_at) < _SYSTEM_ACCENT_TTL_SECONDS:
            return cached_val

    env = detect_desktop_environment(os_override=os_override, desktop_override=desktop_override)
    if env == "windows":
        found = _read_windows_accent()
        result = found if found is not None else (WINDOWS_DEFAULT_ACCENT, "windows_default")
    elif env == "kde":
        found = _read_kde_accent(kdeglobals_path=kdeglobals_path)
        result = found if found is not None else (KDE_DEFAULT_ACCENT, "kde_default")
    elif env == "gnome":
        found = _read_gnome_accent()
        result = found if found is not None else (GNOME_DEFAULT_ACCENT, "gnome_default")
    else:
        # Diğer Linux masaüstlerinde önce KDE, sonra GNOME dene; olmazsa GNOME varsayılanı
        result = (
            _read_kde_accent(kdeglobals_path=kdeglobals_path)
            or _read_gnome_accent()
            or (GNOME_DEFAULT_ACCENT, "gnome_default")
        )

    if use_cache:
        _SYSTEM_ACCENT_CACHE = (time.monotonic(), result)
    return result


def resolve_accent_color(
    source: str,
    custom_color: str = TASK_MANAGER_GREEN,
    *,
    os_override: str | None = None,
    desktop_override: str | None = None,
    kdeglobals_path: Path | None = None,
    force_refresh: bool = False,
) -> str:
    """Seçilen vurgu kaynağına göre uygulanacak HEX rengi döndürür."""
    norm = (source or "task_manager_green").strip().lower()
    if norm == "task_manager_green":
        return TASK_MANAGER_GREEN
    if norm == "system_auto":
        return read_system_accent_color(
            os_override=os_override,
            desktop_override=desktop_override,
            kdeglobals_path=kdeglobals_path,
            force_refresh=force_refresh,
        )[0]
    if norm == "windows_default":
        return WINDOWS_DEFAULT_ACCENT
    if norm == "gnome_default":
        return GNOME_DEFAULT_ACCENT
    if norm == "kde_default":
        return KDE_DEFAULT_ACCENT
    if norm == "custom":
        qcolor = QColor(custom_color)
        return qcolor.name().upper() if qcolor.isValid() else TASK_MANAGER_GREEN
    return TASK_MANAGER_GREEN
