"""Geliştirme ve paketlenmiş (PyInstaller frozen) ortamlar için merkezi yol çözücü (`core/paths.py`).

- Salt okunur paket kaynakları (`assets/`, `locales/`, `config/default_settings.json`)
  `sys._MEIPASS` / `sys.frozen` uyumlu `get_resource_path()` ile okunur.
- Yazılabilir kullanıcı verileri (`config/settings.json`,
  `AI_Smart_RAM_Manager_DataBase/app_database.json`, `logs/ai_events.jsonl`)
  işletim sistemine uygun yazılabilir dizine (`%APPDATA%` / `~/.local/share` /
  taşınabilir modda çalıştırılabilir dosya yanı) yönlendirilir.
"""

from __future__ import annotations

import os
import platform
import sys
from collections.abc import Mapping
from pathlib import Path

APP_DIR_NAME = "AI_Smart_RAM_Manager"
PORTABLE_MARKER_FILES = ("portable.flag", "portable.txt")


def is_frozen() -> bool:
    """Uygulamanın PyInstaller vb. ile paketlenmiş (`frozen`) çalışıp çalışmadığını döner."""
    return bool(getattr(sys, "frozen", False))


def get_project_root() -> Path:
    """Kaynak kod geliştirme modunda proje kök dizinini döner."""
    return Path(__file__).resolve().parent.parent


def get_resource_base_dir(
    *,
    frozen_override: bool | None = None,
    meipass_override: Path | str | None = None,
    exe_path: Path | str | None = None,
) -> Path:
    """Salt okunur paket kaynaklarının (`assets/`, `locales/`, `default_settings.json`) kök dizini."""
    frozen = is_frozen() if frozen_override is None else bool(frozen_override)
    if frozen:
        if meipass_override is not None:
            return Path(meipass_override).resolve()
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(str(meipass)).resolve()
        return Path(exe_path or sys.executable).resolve().parent
    return get_project_root()


def get_resource_path(
    *parts: str,
    frozen_override: bool | None = None,
    meipass_override: Path | str | None = None,
    exe_path: Path | str | None = None,
) -> Path:
    """Salt okunur bir paket kaynağının mutlak yolunu döner."""
    base = get_resource_base_dir(
        frozen_override=frozen_override,
        meipass_override=meipass_override,
        exe_path=exe_path,
    )
    return base.joinpath(*parts).resolve()


def is_portable_mode(
    *,
    env: Mapping[str, str] | None = None,
    exe_path: Path | str | None = None,
) -> bool:
    """Taşınabilir mod (`.exe` yanında `portable.flag` veya env değişkeni) aktif mi döner."""
    environ = os.environ if env is None else env
    if environ.get("AI_SMART_RAM_PORTABLE", "").strip().lower() in ("1", "true", "yes"):
        return True
    exe_dir = Path(exe_path or sys.executable).resolve().parent
    return any((exe_dir / marker).is_file() for marker in PORTABLE_MARKER_FILES)


def get_user_data_dir(
    *,
    os_name: str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    frozen_override: bool | None = None,
    exe_path: Path | str | None = None,
) -> Path:
    """Yazılabilir kullanıcı veri dizinini (ayarlar, veritabanı, loglar) döner."""
    frozen = is_frozen() if frozen_override is None else bool(frozen_override)
    if not frozen:
        return get_project_root()

    if is_portable_mode(env=env, exe_path=exe_path):
        return Path(exe_path or sys.executable).resolve().parent

    target_os = (os_name or platform.system()).strip().lower()
    environ = os.environ if env is None else env
    home_dir = Path(home) if home is not None else Path.home()

    if target_os == "windows":
        appdata = environ.get("APPDATA", "").strip()
        base = Path(appdata) if appdata else (home_dir / "AppData" / "Roaming")
        return (base / APP_DIR_NAME).resolve()

    xdg_data = environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg_data) if xdg_data else (home_dir / ".local" / "share")
    return (base / APP_DIR_NAME).resolve()


def get_default_settings_path() -> Path:
    return get_resource_path("config", "default_settings.json")


def get_user_settings_path() -> Path:
    return (get_user_data_dir() / "config" / "settings.json").resolve()


def get_locales_dir() -> Path:
    return get_resource_path("locales")


def get_assets_dir() -> Path:
    return get_resource_path("assets")


def get_app_database_path() -> Path:
    return (get_user_data_dir() / "AI_Smart_RAM_Manager_DataBase" / "app_database.json").resolve()


def get_logs_dir() -> Path:
    return (get_user_data_dir() / "logs").resolve()


def get_telemetry_log_path() -> Path:
    return (get_logs_dir() / "ai_events.jsonl").resolve()


def get_launch_command(
    *,
    frozen_override: bool | None = None,
    exe_path: Path | str | None = None,
) -> str:
    """OS otomatik başlatma (Run / `.desktop`) için geçerli başlatma komutunu döner."""
    frozen = is_frozen() if frozen_override is None else bool(frozen_override)
    if frozen:
        target = Path(exe_path or sys.executable).resolve()
        return f'"{target}"'
    main_py = (get_project_root() / "main.py").resolve()
    return f'"{sys.executable}" "{main_py}"'
