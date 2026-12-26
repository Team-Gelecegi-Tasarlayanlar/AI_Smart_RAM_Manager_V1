"""`core/paths.py` frozen/dev yol çözümlemesi ve paketleme dosyaları testleri."""

from __future__ import annotations

import ast
from pathlib import Path

from core.paths import (
    APP_DIR_NAME,
    get_app_database_path,
    get_assets_dir,
    get_default_settings_path,
    get_launch_command,
    get_locales_dir,
    get_project_root,
    get_resource_base_dir,
    get_user_data_dir,
)


def test_dev_mode_paths_point_to_project_root() -> None:
    root = get_project_root()
    assert get_resource_base_dir(frozen_override=False) == root
    assert get_user_data_dir(frozen_override=False) == root
    assert get_default_settings_path() == (root / "config" / "default_settings.json").resolve()
    assert get_locales_dir() == (root / "locales").resolve()
    assert get_assets_dir() == (root / "assets").resolve()
    assert get_app_database_path() == (
        root / "AI_Smart_RAM_Manager_DataBase" / "app_database.json"
    ).resolve()
    assert "main.py" in get_launch_command(frozen_override=False)


def test_frozen_paths_windows_linux_and_portable(tmp_path: Path) -> None:
    meipass = tmp_path / "meipass"
    exe_file = tmp_path / "install" / "AI_Smart_RAM_Manager.exe"
    exe_file.parent.mkdir(parents=True)
    exe_file.write_bytes(b"")

    assert get_resource_base_dir(frozen_override=True, meipass_override=meipass) == meipass.resolve()
    assert get_launch_command(frozen_override=True, exe_path=exe_file) == f'"{exe_file.resolve()}"'

    # Windows frozen -> %APPDATA%\AI_Smart_RAM_Manager
    appdata = tmp_path / "Roaming"
    win_dir = get_user_data_dir(
        os_name="Windows",
        env={"APPDATA": str(appdata)},
        frozen_override=True,
        exe_path=exe_file,
    )
    assert win_dir == (appdata / APP_DIR_NAME).resolve()

    # Linux frozen -> $XDG_DATA_HOME/AI_Smart_RAM_Manager or ~/.local/share/AI_Smart_RAM_Manager
    xdg = tmp_path / "xdg_data"
    lin_xdg = get_user_data_dir(
        os_name="Linux",
        env={"XDG_DATA_HOME": str(xdg)},
        frozen_override=True,
        exe_path=exe_file,
    )
    assert lin_xdg == (xdg / APP_DIR_NAME).resolve()

    home = tmp_path / "home"
    lin_home = get_user_data_dir(
        os_name="Linux",
        env={},
        home=home,
        frozen_override=True,
        exe_path=exe_file,
    )
    assert lin_home == (home / ".local" / "share" / APP_DIR_NAME).resolve()

    # Portable via env var
    port_env = get_user_data_dir(
        os_name="Windows",
        env={"AI_SMART_RAM_PORTABLE": "1", "APPDATA": str(appdata)},
        frozen_override=True,
        exe_path=exe_file,
    )
    assert port_env == exe_file.parent.resolve()

    # Portable via portable.flag beside executable
    (exe_file.parent / "portable.flag").write_text("", encoding="utf-8")
    port_flag = get_user_data_dir(
        os_name="Windows",
        env={"APPDATA": str(appdata)},
        frozen_override=True,
        exe_path=exe_file,
    )
    assert port_flag == exe_file.parent.resolve()


def test_packaging_spec_and_build_scripts_exist_and_parse() -> None:
    root = get_project_root()
    spec_path = root / "build" / "ai_smart_ram_manager.spec"
    req_build = root / "requirements-build.txt"
    win_ps1 = root / "scripts" / "build_windows.ps1"
    lin_sh = root / "scripts" / "build_linux.sh"

    assert spec_path.is_file()
    assert req_build.is_file()
    assert win_ps1.is_file()
    assert lin_sh.is_file()

    spec_src = spec_path.read_text(encoding="utf-8")
    ast.parse(spec_src, filename=str(spec_path))
    assert "logo.ico" in spec_src
    assert "locales" in spec_src
    assert "default_settings.json" in spec_src
    assert "console=False" in spec_src
    assert "pyinstaller" in req_build.read_text(encoding="utf-8").lower()
    assert "portable.flag" in win_ps1.read_text(encoding="utf-8")
    assert ".desktop" in lin_sh.read_text(encoding="utf-8")
