"""Windows Setup.exe (Inno Setup + PySide6 GUI kurulum sihirbazı) testleri."""

from __future__ import annotations

import ast
import json
import time
from pathlib import Path
from typing import Any

from installer.windows.gui_installer import (
    APP_EXE_NAME,
    APP_NAME,
    MANIFEST_NAME,
    UNINSTALL_CMD_NAME,
    UNINSTALL_REG_SUBKEY,
    InstallEngine,
    InstallOptions,
    SetupWizardWindow,
    default_install_dir,
    parse_args,
)


class _FakeRegKey:
    def __init__(self, store: dict[str, dict[str, Any]], subkey: str) -> None:
        self._store = store
        self._subkey = subkey

    def __enter__(self) -> _FakeRegKey:
        self._store.setdefault(self._subkey, {})
        return self

    def __exit__(self, *_args: Any) -> None:
        return None


class _FakeWinReg:
    HKEY_CURRENT_USER = 0x80000001
    REG_SZ = 1
    REG_DWORD = 4

    def __init__(self) -> None:
        self.keys: dict[str, dict[str, Any]] = {}

    def CreateKey(self, _root: int, subkey: str) -> _FakeRegKey:
        return _FakeRegKey(self.keys, subkey)

    def SetValueEx(self, key: _FakeRegKey, name: str, _reserved: int, reg_type: int, val: Any) -> None:
        self.keys[key._subkey][name] = (reg_type, val)

    def DeleteKey(self, _root: int, subkey: str) -> None:
        if subkey not in self.keys:
            raise FileNotFoundError(subkey)
        del self.keys[subkey]


def _make_fake_payload(base: Path) -> Path:
    src = base / "dist" / "AI_Smart_RAM_Manager"
    (src / "locales").mkdir(parents=True, exist_ok=True)
    (src / APP_EXE_NAME).write_bytes(b"MZ-fake-exe")
    (src / "locales" / "tr.xml").write_text("<strings/>", encoding="utf-8")
    return src


def test_inno_setup_script_directives() -> None:
    root = Path(__file__).resolve().parent.parent
    iss_path = root / "installer" / "windows" / "setup.iss"
    assert iss_path.is_file()
    content = iss_path.read_text(encoding="utf-8")

    expected_tokens = [
        "logo.ico",
        "Turkish.isl",
        "Default.isl",
        "desktopicon",
        "startmenuicon",
        "postinstall",
        "AI_Smart_RAM_Manager_Setup",
        "UninstallDisplayIcon",
        "PrivilegesRequired=lowest",
        r"dist\AI_Smart_RAM_Manager\*",
    ]
    for token in expected_tokens:
        assert token in content, f"Eksik setup.iss yönergesi: {token}"


def test_installer_build_script_and_spec_valid() -> None:
    root = Path(__file__).resolve().parent.parent
    ps1_path = root / "scripts" / "build_installer.ps1"
    spec_path = root / "build" / "ai_smart_ram_manager_setup.spec"
    gitignore_path = root / ".gitignore"

    assert ps1_path.is_file()
    assert spec_path.is_file()

    ps1_text = ps1_path.read_text(encoding="utf-8")
    for token in ("ISCC.exe", "setup.iss", "UsePythonInstaller", "build_windows.ps1"):
        assert token in ps1_text, f"Eksik build_installer.ps1 ifadesi: {token}"

    spec_src = spec_path.read_text(encoding="utf-8")
    ast.parse(spec_src, filename=str(spec_path))
    assert "gui_installer.py" in spec_src
    assert "AI_Smart_RAM_Manager_Setup" in spec_src
    assert "console=False" in spec_src
    assert "logo.ico" in spec_src

    assert "!build/ai_smart_ram_manager_setup.spec" in gitignore_path.read_text(encoding="utf-8")


def test_install_engine_full_install_and_uninstall(tmp_path: Path) -> None:
    payload = _make_fake_payload(tmp_path)
    target = tmp_path / "Programs" / APP_NAME
    desktop = tmp_path / "Desktop"
    start_menu = tmp_path / "StartMenu" / "Programs"
    user_data = tmp_path / "AppData" / "AI_Smart_RAM_Manager"
    user_data.mkdir(parents=True)
    (user_data / "settings.json").write_text("{}", encoding="utf-8")

    fake_reg = _FakeWinReg()
    shortcuts_log: list[tuple[Path, Path]] = []
    launched_paths: list[Path] = []
    progress_events: list[tuple[int, str]] = []

    def _shortcut_creator(
        link_path: Path,
        target_path: Path,
        _args: str = "",
        _work_dir: Path | None = None,
    ) -> None:
        link_path.parent.mkdir(parents=True, exist_ok=True)
        link_path.write_text(str(target_path), encoding="utf-8")
        shortcuts_log.append((link_path, target_path))

    engine = InstallEngine(
        source_dir=payload,
        winreg_module=fake_reg,
        shortcut_creator=_shortcut_creator,
        launcher=lambda p: launched_paths.append(p),
        desktop_dir=desktop,
        start_menu_dir=start_menu,
    )

    result = engine.install(
        InstallOptions(
            install_dir=target,
            create_desktop_shortcut=True,
            create_start_menu_shortcut=True,
            launch_after_install=True,
            lang="tr",
            version="1.2.3",
        ),
        progress_cb=lambda pct, msg: progress_events.append((pct, msg)),
    )

    assert result.ok is True
    assert result.copied_files == 2
    assert result.launched is True
    assert (target / APP_EXE_NAME).is_file()
    assert (target / "locales" / "tr.xml").is_file()
    assert (target / UNINSTALL_CMD_NAME).is_file()
    assert (target / MANIFEST_NAME).is_file()

    # İlerleme monotonik artmalı ve 100 ile bitmeli
    percents = [p for p, _ in progress_events]
    assert percents == sorted(percents)
    assert percents[-1] == 100

    # Kısayollar ve launcher
    desktop_lnk = desktop / f"{APP_NAME}.lnk"
    sm_app_lnk = start_menu / APP_NAME / f"{APP_NAME}.lnk"
    sm_uninst_lnk = start_menu / APP_NAME / f"Uninstall {APP_NAME}.lnk"
    assert desktop_lnk.is_file()
    assert sm_app_lnk.is_file()
    assert sm_uninst_lnk.is_file()
    assert len(shortcuts_log) == 3
    assert launched_paths == [target / APP_EXE_NAME]

    # Kayıt defteri Uninstall girdisi
    assert UNINSTALL_REG_SUBKEY in fake_reg.keys
    reg_vals = fake_reg.keys[UNINSTALL_REG_SUBKEY]
    assert reg_vals["DisplayName"][1] == APP_NAME
    assert reg_vals["DisplayVersion"][1] == "1.2.3"
    assert reg_vals["InstallLocation"][1] == str(target)
    assert reg_vals["DisplayIcon"][1] == f"{target / APP_EXE_NAME},0"
    assert UNINSTALL_CMD_NAME in reg_vals["UninstallString"][1]

    # Manifest doğrulama
    manifest = json.loads((target / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["version"] == "1.2.3"
    assert len(manifest["shortcuts"]) == 3

    # Temiz kaldırma (kullanıcı verisi varsayılan olarak korunmalı)
    uninst_res = engine.uninstall(target, lang="tr")
    assert uninst_res.ok is True
    assert not target.exists()
    assert not desktop_lnk.exists()
    assert not (start_menu / APP_NAME).exists()
    assert UNINSTALL_REG_SUBKEY not in fake_reg.keys
    assert (user_data / "settings.json").is_file()


def test_install_engine_missing_payload_returns_error(tmp_path: Path) -> None:
    engine = InstallEngine(
        source_dir=tmp_path / "does_not_exist",
        winreg_module=_FakeWinReg(),
        desktop_dir=tmp_path / "Desktop",
        start_menu_dir=tmp_path / "StartMenu",
    )
    res = engine.install(InstallOptions(install_dir=tmp_path / "out", lang="en"))
    assert res.ok is False
    assert res.error is not None
    assert "not found" in res.error.lower()


def test_default_install_dir_and_cli_args() -> None:
    win_dir = default_install_dir({"LOCALAPPDATA": r"C:\Users\Test\AppData\Local"})
    assert str(win_dir).endswith(APP_NAME)
    assert "Programs" in str(win_dir)

    args = parse_args(["--lang", "en", "--uninstall", "--target", "C:/tmp/app", "--silent"])
    assert args.lang == "en"
    assert args.uninstall is True
    assert args.target == Path("C:/tmp/app")
    assert args.silent is True


def test_setup_wizard_window_tr_en_and_async_install(qapp: Any, tmp_path: Path) -> None:
    payload = _make_fake_payload(tmp_path)
    target = tmp_path / "InstalledApp"
    fake_reg = _FakeWinReg()

    engine = InstallEngine(
        source_dir=payload,
        winreg_module=fake_reg,
        shortcut_creator=lambda lp, tp, _a="", _w=None: (
            lp.parent.mkdir(parents=True, exist_ok=True),
            lp.write_text(str(tp), encoding="utf-8"),
        ),
        launcher=lambda _p: None,
        desktop_dir=tmp_path / "Desktop",
        start_menu_dir=tmp_path / "StartMenu",
    )

    win = SetupWizardWindow(engine=engine, lang="tr", target_dir=target)
    try:
        assert APP_NAME in win.title_label.text()
        assert win.desktop_cb.isChecked() is True
        assert win.start_menu_cb.isChecked() is True
        assert win.launch_cb.isChecked() is True
        assert win.action_btn.text() == "Kur"

        # TR -> EN dil değişimi
        win.set_language("en")
        assert win.action_btn.text() == "Install"
        assert "Desktop shortcut" in win.desktop_cb.text()
        assert "Start Menu shortcut" in win.start_menu_cb.text()
        assert "Launch application" in win.launch_cb.text()

        # EN -> TR geri dönüş
        win.set_language("tr")
        assert win.action_btn.text() == "Kur"

        # Arka planda bloklamayan kurulum
        win.start_operation()
        deadline = time.monotonic() + 5.0
        while win._busy and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.01)
        win.wait_for_worker(timeout=2.0)
        qapp.processEvents()

        assert win._finished is True
        assert win.progress_bar.value() == 100
        assert win.action_btn.text() == "Bitir"
        assert (target / APP_EXE_NAME).is_file()
    finally:
        win.close()
        qapp.processEvents()
