"""AI Smart RAM Manager için hafif PySide6 GUI kurulum ve kaldırma sihirbazı.

Bu modül harici bir kurulum derleyicisi (Inno Setup / NSIS) olmadığında da
Windows üzerinde sade bir kurulum/kaldırma arayüzü sağlar ve PyInstaller ile
tek dosyalı ``AI_Smart_RAM_Manager_Setup.exe`` olarak paketlenebilir.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

APP_NAME = "AI Smart RAM Manager"
APP_EXE_NAME = "AI_Smart_RAM_Manager.exe"
APP_VERSION = "1.0.0"
APP_PUBLISHER = "Team Gelecegi Tasarlayanlar"
APP_DIR_NAME = "AI_Smart_RAM_Manager"
MANIFEST_NAME = "install_manifest.json"
UNINSTALL_CMD_NAME = "uninstall.cmd"
UNINSTALL_REG_SUBKEY = (
    r"Software\Microsoft\Windows\CurrentVersion\Uninstall\AISmartRAMManager"
)
HKEY_CURRENT_USER_FALLBACK = 0x80000001

ProgressCallback = Callable[[int, str], None]
ShortcutCreator = Callable[[Path, Path, str, Path | None], None]
Launcher = Callable[[Path], Any]

TRANSLATIONS: dict[str, dict[str, str]] = {
    "tr": {
        "window_title": "AI Smart RAM Manager — Kurulum Sihirbazı",
        "window_title_uninstall": "AI Smart RAM Manager — Kaldırma Sihirbazı",
        "subtitle": "Akıllı RAM Yöneticisi • Sürüm {version}",
        "subtitle_uninstall": "Uygulama Kaldırma • Sürüm {version}",
        "dir_label": "Kurulum Klasörü",
        "browse": "Gözat...",
        "desktop_shortcut": "Masaüstü kısayolu oluştur",
        "start_menu_shortcut": "Başlat Menüsü kısayolu oluştur",
        "launch_after": "Kurulum tamamlandığında uygulamayı başlat",
        "status_ready": "Kuruluma hazır. Başlamak için \"Kur\" butonuna tıklayın.",
        "status_ready_uninstall": "Aşağıdaki klasörden uygulama kaldırılacak:",
        "status_copying": "Kopyalanıyor: {name}",
        "status_shortcuts": "Kısayollar oluşturuluyor...",
        "status_registry": "Windows Program Ekle/Kaldır kaydı oluşturuluyor...",
        "status_removing_shortcuts": "Kısayollar kaldırılıyor...",
        "status_removing_registry": "Kayıt defteri girdisi siliniyor...",
        "status_removing_files": "Kurulum dosyaları siliniyor...",
        "status_done_install": "Kurulum başarıyla tamamlandı.",
        "status_done_uninstall": "Uygulama başarıyla kaldırıldı.",
        "status_error": "Hata: {error}",
        "err_source_missing": "Kurulum kaynak klasörü bulunamadı: {path}",
        "err_empty_target": "Lütfen geçerli bir kurulum klasörü seçin.",
        "btn_install": "Kur",
        "btn_uninstall": "Kaldır",
        "btn_cancel": "İptal",
        "btn_close": "Kapat",
        "btn_finish": "Bitir",
        "lang_switch": "EN",
        "uninstall_note": "Kullanıcı ayarları ve yerel veritabanı korunacaktır.",
        "pick_dir_title": "Kurulum Klasörünü Seçin",
    },
    "en": {
        "window_title": "AI Smart RAM Manager — Setup Wizard",
        "window_title_uninstall": "AI Smart RAM Manager — Uninstall Wizard",
        "subtitle": "Smart RAM Manager • Version {version}",
        "subtitle_uninstall": "Application Removal • Version {version}",
        "dir_label": "Install Folder",
        "browse": "Browse...",
        "desktop_shortcut": "Create Desktop shortcut",
        "start_menu_shortcut": "Create Start Menu shortcut",
        "launch_after": "Launch application when setup finishes",
        "status_ready": "Ready to install. Click \"Install\" to begin.",
        "status_ready_uninstall": "The application will be removed from:",
        "status_copying": "Copying: {name}",
        "status_shortcuts": "Creating shortcuts...",
        "status_registry": "Registering in Windows Apps & Features...",
        "status_removing_shortcuts": "Removing shortcuts...",
        "status_removing_registry": "Removing registry entry...",
        "status_removing_files": "Removing installation files...",
        "status_done_install": "Installation completed successfully.",
        "status_done_uninstall": "Application uninstalled successfully.",
        "status_error": "Error: {error}",
        "err_source_missing": "Installer payload directory not found: {path}",
        "err_empty_target": "Please choose a valid installation folder.",
        "btn_install": "Install",
        "btn_uninstall": "Uninstall",
        "btn_cancel": "Cancel",
        "btn_close": "Close",
        "btn_finish": "Finish",
        "lang_switch": "TR",
        "uninstall_note": "User settings and local database will be preserved.",
        "pick_dir_title": "Select Install Folder",
    },
}


def _tr(lang: str, key: str, **kwargs: Any) -> str:
    table = TRANSLATIONS.get(lang, TRANSLATIONS["tr"])
    text = table.get(key, TRANSLATIONS["tr"].get(key, key))
    if kwargs:
        return text.format(**kwargs)
    return text


def get_project_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def default_install_dir(env: Mapping[str, str] | None = None) -> Path:
    source_env = os.environ if env is None else env
    local_app_data = source_env.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "Programs" / APP_NAME
    return Path.home() / "AppData" / "Local" / "Programs" / APP_NAME


def default_desktop_dir() -> Path:
    return Path.home() / "Desktop"


def default_start_menu_dir(env: Mapping[str, str] | None = None) -> Path:
    source_env = os.environ if env is None else env
    appdata = source_env.get("APPDATA")
    if appdata:
        return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    return Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def resolve_payload_dir() -> Path:
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass) / "payload"
    return get_project_root() / "dist" / APP_DIR_NAME


def resolve_logo_path(ext: str = "png") -> Path:
    filename = f"logo.{ext}"
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidate = Path(meipass) / "assets" / filename
            if candidate.is_file():
                return candidate
    return get_project_root() / "assets" / filename


def _default_winreg() -> Any | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        return winreg
    except ImportError:
        return None


def _default_shortcut_creator(
    link_path: Path,
    target_path: Path,
    arguments: str = "",
    working_dir: Path | None = None,
) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True)
    work_dir = str(working_dir or target_path.parent)
    if sys.platform != "win32":
        # Test/Linux ortamında yalın yer tutucu dosya oluştur
        link_path.write_text(
            f"target={target_path}\nargs={arguments}\nwork_dir={work_dir}\n",
            encoding="utf-8",
        )
        return

    try:
        import win32com.client  # type: ignore[import-untyped]

        shell = win32com.client.Dispatch("WScript.Shell")
        shortcut = shell.CreateShortCut(str(link_path))
        shortcut.Targetpath = str(target_path)
        if arguments:
            shortcut.Arguments = arguments
        shortcut.WorkingDirectory = work_dir
        if target_path.suffix.lower() == ".exe" and target_path.is_file():
            shortcut.IconLocation = f"{target_path},0"
        shortcut.save()
        return
    except Exception:
        pass

    ps_target = str(target_path).replace("'", "''")
    ps_link = str(link_path).replace("'", "''")
    ps_args = arguments.replace("'", "''")
    ps_work = work_dir.replace("'", "''")
    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{ps_link}'); "
        f"$sc.TargetPath = '{ps_target}'; "
        f"$sc.Arguments = '{ps_args}'; "
        f"$sc.WorkingDirectory = '{ps_work}'; "
        "$sc.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        check=True,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
    )


def _default_launcher(exe_path: Path) -> Any:
    if not exe_path.is_file():
        return None
    creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) if sys.platform == "win32" else 0
    return subprocess.Popen(
        [str(exe_path)],
        cwd=str(exe_path.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )


@dataclass
class InstallOptions:
    install_dir: Path
    create_desktop_shortcut: bool = True
    create_start_menu_shortcut: bool = True
    launch_after_install: bool = True
    lang: str = "tr"
    version: str = APP_VERSION


@dataclass
class InstallResult:
    ok: bool
    message: str
    install_dir: Path
    copied_files: int = 0
    shortcuts: list[Path] = field(default_factory=list)
    launched: bool = False
    error: str | None = None


class InstallEngine:
    """Saf, bağımlılıkları enjekte edilebilir kurulum/kaldırma motoru."""

    def __init__(
        self,
        source_dir: Path | None = None,
        *,
        winreg_module: Any | None = None,
        shortcut_creator: ShortcutCreator | None = None,
        launcher: Launcher | None = None,
        desktop_dir: Path | None = None,
        start_menu_dir: Path | None = None,
    ) -> None:
        self.source_dir = Path(source_dir) if source_dir is not None else resolve_payload_dir()
        self._winreg = winreg_module if winreg_module is not None else _default_winreg()
        self._shortcut_creator = shortcut_creator or _default_shortcut_creator
        self._launcher = launcher or _default_launcher
        self.desktop_dir = Path(desktop_dir) if desktop_dir is not None else default_desktop_dir()
        self.start_menu_dir = (
            Path(start_menu_dir) if start_menu_dir is not None else default_start_menu_dir()
        )

    def _emit(self, progress_cb: ProgressCallback | None, percent: int, msg: str) -> None:
        if progress_cb is not None:
            progress_cb(max(0, min(100, int(percent))), msg)

    def _write_uninstall_cmd(self, target_dir: Path, exe_path: Path) -> Path:
        uninstall_cmd = target_dir / UNINSTALL_CMD_NAME
        desktop_lnk = self.desktop_dir / f"{APP_NAME}.lnk"
        sm_group = self.start_menu_dir / APP_NAME
        reg_key = f"HKCU\\{UNINSTALL_REG_SUBKEY}"

        if getattr(sys, "frozen", False):
            # Tek dosyalı setup üzerinden değil, bağımsız temizleyici komutla kaldır
            lines = [
                "@echo off",
                "setlocal",
                f'del /f /q "{desktop_lnk}" >nul 2>&1',
                f'rmdir /s /q "{sm_group}" >nul 2>&1',
                f'reg delete "{reg_key}" /f >nul 2>&1',
                f'start "" /b cmd /c "timeout /t 1 /nobreak >nul & rmdir /s /q ""{target_dir}"""',
                "endlocal",
            ]
        else:
            py_exe = sys.executable
            script_path = Path(__file__).resolve()
            lines = [
                "@echo off",
                f'"{py_exe}" "{script_path}" --uninstall --target "{target_dir}"',
            ]
        uninstall_cmd.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
        # Keep exe_path referenced clearly in uninstall script metadata
        _ = exe_path
        return uninstall_cmd

    def _register_uninstall(
        self,
        target_dir: Path,
        exe_path: Path,
        uninstall_cmd: Path,
        version: str,
        estimated_kb: int,
    ) -> None:
        if self._winreg is None:
            return
        hkey_cu = getattr(self._winreg, "HKEY_CURRENT_USER", HKEY_CURRENT_USER_FALLBACK)
        reg_sz = getattr(self._winreg, "REG_SZ", 1)
        reg_dword = getattr(self._winreg, "REG_DWORD", 4)
        uninstall_str = f'cmd.exe /c "{uninstall_cmd}"'

        with self._winreg.CreateKey(hkey_cu, UNINSTALL_REG_SUBKEY) as key:
            self._winreg.SetValueEx(key, "DisplayName", 0, reg_sz, APP_NAME)
            self._winreg.SetValueEx(key, "DisplayVersion", 0, reg_sz, version)
            self._winreg.SetValueEx(key, "Publisher", 0, reg_sz, APP_PUBLISHER)
            self._winreg.SetValueEx(key, "InstallLocation", 0, reg_sz, str(target_dir))
            self._winreg.SetValueEx(key, "DisplayIcon", 0, reg_sz, f"{exe_path},0")
            self._winreg.SetValueEx(key, "UninstallString", 0, reg_sz, uninstall_str)
            self._winreg.SetValueEx(key, "QuietUninstallString", 0, reg_sz, uninstall_str)
            self._winreg.SetValueEx(key, "NoModify", 0, reg_dword, 1)
            self._winreg.SetValueEx(key, "NoRepair", 0, reg_dword, 1)
            self._winreg.SetValueEx(key, "EstimatedSize", 0, reg_dword, max(1, estimated_kb))

    def _remove_uninstall_registry(self) -> None:
        if self._winreg is None:
            return
        hkey_cu = getattr(self._winreg, "HKEY_CURRENT_USER", HKEY_CURRENT_USER_FALLBACK)
        try:
            self._winreg.DeleteKey(hkey_cu, UNINSTALL_REG_SUBKEY)
        except FileNotFoundError:
            pass
        except OSError:
            pass

    def install(
        self,
        options: InstallOptions,
        progress_cb: ProgressCallback | None = None,
    ) -> InstallResult:
        lang = options.lang
        target_dir = Path(options.install_dir)
        if not str(options.install_dir).strip():
            msg = _tr(lang, "err_empty_target")
            return InstallResult(ok=False, message=msg, install_dir=target_dir, error=msg)

        if not self.source_dir.is_dir():
            msg = _tr(lang, "err_source_missing", path=self.source_dir)
            self._emit(progress_cb, 0, _tr(lang, "status_error", error=msg))
            return InstallResult(ok=False, message=msg, install_dir=target_dir, error=msg)

        try:
            files = [p for p in sorted(self.source_dir.rglob("*")) if p.is_file()]
            target_dir.mkdir(parents=True, exist_ok=True)
            total = max(1, len(files))
            total_bytes = 0

            for idx, src_file in enumerate(files, start=1):
                rel = src_file.relative_to(self.source_dir)
                dst_file = target_dir / rel
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst_file)
                total_bytes += src_file.stat().st_size
                pct = int((idx / total) * 85)
                self._emit(progress_cb, pct, _tr(lang, "status_copying", name=rel.name))

            exe_path = target_dir / APP_EXE_NAME
            uninstall_cmd = self._write_uninstall_cmd(target_dir, exe_path)

            created_shortcuts: list[Path] = []
            self._emit(progress_cb, 88, _tr(lang, "status_shortcuts"))

            if options.create_desktop_shortcut:
                desktop_lnk = self.desktop_dir / f"{APP_NAME}.lnk"
                self._shortcut_creator(desktop_lnk, exe_path, "", target_dir)
                created_shortcuts.append(desktop_lnk)

            if options.create_start_menu_shortcut:
                sm_group = self.start_menu_dir / APP_NAME
                app_lnk = sm_group / f"{APP_NAME}.lnk"
                uninst_lnk = sm_group / f"Uninstall {APP_NAME}.lnk"
                self._shortcut_creator(app_lnk, exe_path, "", target_dir)
                self._shortcut_creator(uninst_lnk, uninstall_cmd, "", target_dir)
                created_shortcuts.extend([app_lnk, uninst_lnk])

            self._emit(progress_cb, 94, _tr(lang, "status_registry"))
            self._register_uninstall(
                target_dir=target_dir,
                exe_path=exe_path,
                uninstall_cmd=uninstall_cmd,
                version=options.version,
                estimated_kb=total_bytes // 1024,
            )

            manifest = {
                "app_name": APP_NAME,
                "version": options.version,
                "install_dir": str(target_dir),
                "exe_path": str(exe_path),
                "uninstall_cmd": str(uninstall_cmd),
                "shortcuts": [str(p) for p in created_shortcuts],
            }
            (target_dir / MANIFEST_NAME).write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )

            launched = False
            if options.launch_after_install:
                self._launcher(exe_path)
                launched = True

            done_msg = _tr(lang, "status_done_install")
            self._emit(progress_cb, 100, done_msg)
            return InstallResult(
                ok=True,
                message=done_msg,
                install_dir=target_dir,
                copied_files=len(files),
                shortcuts=created_shortcuts,
                launched=launched,
            )
        except Exception as exc:
            err_text = str(exc)
            msg = _tr(lang, "status_error", error=err_text)
            self._emit(progress_cb, 0, msg)
            return InstallResult(
                ok=False,
                message=msg,
                install_dir=target_dir,
                error=err_text,
            )

    def uninstall(
        self,
        install_dir: Path,
        progress_cb: ProgressCallback | None = None,
        *,
        lang: str = "tr",
        remove_user_data: bool = False,
        user_data_dir: Path | None = None,
    ) -> InstallResult:
        target_dir = Path(install_dir)
        removed_shortcuts: list[Path] = []
        try:
            self._emit(progress_cb, 20, _tr(lang, "status_removing_shortcuts"))
            shortcut_candidates: set[Path] = {
                self.desktop_dir / f"{APP_NAME}.lnk",
                self.start_menu_dir / APP_NAME / f"{APP_NAME}.lnk",
                self.start_menu_dir / APP_NAME / f"Uninstall {APP_NAME}.lnk",
            }
            manifest_path = target_dir / MANIFEST_NAME
            if manifest_path.is_file():
                try:
                    data = json.loads(manifest_path.read_text(encoding="utf-8"))
                    for item in data.get("shortcuts", []):
                        shortcut_candidates.add(Path(item))
                except Exception:
                    pass

            for lnk in shortcut_candidates:
                if lnk.is_file() or lnk.is_symlink():
                    lnk.unlink()
                    removed_shortcuts.append(lnk)

            sm_group = self.start_menu_dir / APP_NAME
            if sm_group.is_dir():
                try:
                    shutil.rmtree(sm_group)
                except OSError:
                    pass

            self._emit(progress_cb, 55, _tr(lang, "status_removing_registry"))
            self._remove_uninstall_registry()

            self._emit(progress_cb, 80, _tr(lang, "status_removing_files"))
            if target_dir.is_dir():
                shutil.rmtree(target_dir)

            if remove_user_data and user_data_dir is not None and user_data_dir.is_dir():
                shutil.rmtree(user_data_dir)

            done_msg = _tr(lang, "status_done_uninstall")
            self._emit(progress_cb, 100, done_msg)
            return InstallResult(
                ok=True,
                message=done_msg,
                install_dir=target_dir,
                shortcuts=removed_shortcuts,
            )
        except Exception as exc:
            err_text = str(exc)
            msg = _tr(lang, "status_error", error=err_text)
            self._emit(progress_cb, 0, msg)
            return InstallResult(
                ok=False,
                message=msg,
                install_dir=target_dir,
                error=err_text,
            )


WIZARD_QSS = """
QWidget#SetupRoot {
    background-color: #0A0A0A;
    color: #F5F5F5;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#Card {
    background-color: #141414;
    border: 1px solid #2A2A2A;
    border-radius: 8px;
}
QLabel#Title {
    font-size: 18px;
    font-weight: 600;
    color: #FFFFFF;
}
QLabel#Subtitle, QLabel#Note {
    font-size: 12px;
    color: #A3A3A3;
}
QLabel#SectionLabel {
    font-size: 12px;
    font-weight: 600;
    color: #D4D4D4;
}
QLabel#StatusLabel {
    font-size: 12px;
    color: #A3A3A3;
}
QLineEdit {
    background-color: #0F0F0F;
    color: #FFFFFF;
    border: 1px solid #2F2F2F;
    border-radius: 6px;
    padding: 6px 10px;
}
QLineEdit:focus {
    border-color: #4CC24E;
}
QCheckBox {
    spacing: 8px;
    color: #E5E5E5;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #404040;
    background-color: #0F0F0F;
}
QCheckBox::indicator:checked {
    background-color: #4CC24E;
    border-color: #4CC24E;
}
QProgressBar {
    background-color: #1F1F1F;
    border: 1px solid #2A2A2A;
    border-radius: 5px;
    height: 10px;
    text-align: center;
}
QProgressBar::chunk {
    background-color: #4CC24E;
    border-radius: 4px;
}
QPushButton {
    background-color: #1F1F1F;
    color: #FFFFFF;
    border: 1px solid #333333;
    border-radius: 6px;
    padding: 7px 14px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #2A2A2A;
}
QPushButton:disabled {
    color: #666666;
    background-color: #141414;
    border-color: #242424;
}
QPushButton#PrimaryButton {
    background-color: #4CC24E;
    color: #0A0A0A;
    border: 1px solid #4CC24E;
    font-weight: 600;
}
QPushButton#PrimaryButton:hover {
    background-color: #5DD15F;
}
QPushButton#PrimaryButton:disabled {
    background-color: #264A27;
    border-color: #264A27;
    color: #9CA3AF;
}
"""


class SetupWizardWindow(QWidget):
    """Sade, koyu nötr temalı PySide6 kurulum/kaldırma penceresi."""

    progress_changed = Signal(int, str)
    operation_finished = Signal(bool, str, bool)

    def __init__(
        self,
        *,
        engine: InstallEngine | None = None,
        lang: str = "tr",
        uninstall_mode: bool = False,
        target_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SetupRoot")
        self.setStyleSheet(WIZARD_QSS)
        self.setFixedSize(560, 420)

        self.engine = engine or InstallEngine()
        self.lang = lang if lang in TRANSLATIONS else "tr"
        self.uninstall_mode = uninstall_mode
        self._busy = False
        self._finished = False
        self._worker_thread: threading.Thread | None = None
        self._initial_target = Path(target_dir) if target_dir is not None else default_install_dir()

        ico_path = resolve_logo_path("ico")
        png_path = resolve_logo_path("png")
        icon = QIcon()
        if ico_path.is_file():
            icon.addFile(str(ico_path))
        if png_path.is_file():
            icon.addFile(str(png_path))
        if not icon.isNull():
            self.setWindowIcon(icon)

        self._build_ui(png_path)
        self.progress_changed.connect(self._on_progress)
        self.operation_finished.connect(self._on_finished)
        self.set_language(self.lang)

    def _build_ui(self, png_path: Path) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)

        # Header
        header = QHBoxLayout()
        header.setSpacing(12)

        self.logo_label = QLabel()
        self.logo_label.setFixedSize(42, 42)
        if png_path.is_file():
            pixmap = QPixmap(str(png_path)).scaled(
                40,
                40,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.logo_label.setPixmap(pixmap)
        header.addWidget(self.logo_label)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.title_label = QLabel(APP_NAME)
        self.title_label.setObjectName("Title")
        self.subtitle_label = QLabel()
        self.subtitle_label.setObjectName("Subtitle")
        title_col.addWidget(self.title_label)
        title_col.addWidget(self.subtitle_label)
        header.addLayout(title_col, 1)

        self.lang_btn = QPushButton()
        self.lang_btn.setFixedWidth(48)
        self.lang_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lang_btn.clicked.connect(self._toggle_language)
        header.addWidget(self.lang_btn)
        root.addLayout(header)

        # Main card
        card = QFrame()
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 16, 16, 16)
        card_layout.setSpacing(12)

        self.dir_label = QLabel()
        self.dir_label.setObjectName("SectionLabel")
        card_layout.addWidget(self.dir_label)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        self.dir_input = QLineEdit(str(self._initial_target))
        self.browse_btn = QPushButton()
        self.browse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_btn.clicked.connect(self._choose_dir)
        dir_row.addWidget(self.dir_input, 1)
        dir_row.addWidget(self.browse_btn)
        card_layout.addLayout(dir_row)

        self.desktop_cb = QCheckBox()
        self.desktop_cb.setChecked(True)
        self.start_menu_cb = QCheckBox()
        self.start_menu_cb.setChecked(True)
        self.launch_cb = QCheckBox()
        self.launch_cb.setChecked(True)
        self.uninstall_note_label = QLabel()
        self.uninstall_note_label.setObjectName("Note")
        self.uninstall_note_label.setWordWrap(True)

        if self.uninstall_mode:
            self.dir_input.setReadOnly(True)
            self.browse_btn.setVisible(False)
            self.desktop_cb.setVisible(False)
            self.start_menu_cb.setVisible(False)
            self.launch_cb.setVisible(False)
            card_layout.addWidget(self.uninstall_note_label)
        else:
            self.uninstall_note_label.setVisible(False)
            card_layout.addWidget(self.desktop_cb)
            card_layout.addWidget(self.start_menu_cb)
            card_layout.addWidget(self.launch_cb)

        card_layout.addStretch(1)
        root.addWidget(card, 1)

        # Progress & status
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        root.addWidget(self.progress_bar)

        self.status_label = QLabel()
        self.status_label.setObjectName("StatusLabel")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        # Footer buttons
        footer = QHBoxLayout()
        footer.addStretch(1)
        self.cancel_btn = QPushButton()
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.clicked.connect(self.close)
        self.action_btn = QPushButton()
        self.action_btn.setObjectName("PrimaryButton")
        self.action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action_btn.clicked.connect(self._on_action_clicked)
        footer.addWidget(self.cancel_btn)
        footer.addWidget(self.action_btn)
        root.addLayout(footer)

    def _toggle_language(self) -> None:
        self.set_language("en" if self.lang == "tr" else "tr")

    def set_language(self, lang: str) -> None:
        self.lang = lang if lang in TRANSLATIONS else "tr"
        if self.uninstall_mode:
            self.setWindowTitle(_tr(self.lang, "window_title_uninstall"))
            self.subtitle_label.setText(_tr(self.lang, "subtitle_uninstall", version=APP_VERSION))
            self.dir_label.setText(_tr(self.lang, "status_ready_uninstall"))
            self.uninstall_note_label.setText(_tr(self.lang, "uninstall_note"))
            if not self._busy and not self._finished:
                self.status_label.setText(_tr(self.lang, "status_ready_uninstall"))
        else:
            self.setWindowTitle(_tr(self.lang, "window_title"))
            self.subtitle_label.setText(_tr(self.lang, "subtitle", version=APP_VERSION))
            self.dir_label.setText(_tr(self.lang, "dir_label"))
            if not self._busy and not self._finished:
                self.status_label.setText(_tr(self.lang, "status_ready"))

        self.browse_btn.setText(_tr(self.lang, "browse"))
        self.desktop_cb.setText(_tr(self.lang, "desktop_shortcut"))
        self.start_menu_cb.setText(_tr(self.lang, "start_menu_shortcut"))
        self.launch_cb.setText(_tr(self.lang, "launch_after"))
        self.lang_btn.setText(_tr(self.lang, "lang_switch"))

        if self._finished:
            self.action_btn.setText(_tr(self.lang, "btn_finish"))
            self.cancel_btn.setText(_tr(self.lang, "btn_close"))
        else:
            btn_key = "btn_uninstall" if self.uninstall_mode else "btn_install"
            self.action_btn.setText(_tr(self.lang, btn_key))
            self.cancel_btn.setText(_tr(self.lang, "btn_cancel"))

    def _choose_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            _tr(self.lang, "pick_dir_title"),
            self.dir_input.text().strip() or str(default_install_dir()),
        )
        if chosen:
            self.dir_input.setText(chosen)

    def _set_controls_enabled(self, enabled: bool) -> None:
        self.dir_input.setEnabled(enabled)
        self.browse_btn.setEnabled(enabled)
        self.desktop_cb.setEnabled(enabled)
        self.start_menu_cb.setEnabled(enabled)
        self.launch_cb.setEnabled(enabled)
        self.lang_btn.setEnabled(enabled)
        self.action_btn.setEnabled(enabled)
        self.cancel_btn.setEnabled(enabled)

    def _on_action_clicked(self) -> None:
        if self._finished:
            self.close()
            return
        if self._busy:
            return
        self.start_operation()

    def start_operation(self) -> None:
        """Kurulum veya kaldırma işlemini arka plan thread'inde başlatır."""
        target_text = self.dir_input.text().strip()
        if not target_text:
            self.status_label.setText(_tr(self.lang, "err_empty_target"))
            return

        self._busy = True
        self._set_controls_enabled(False)
        target_path = Path(target_text)
        lang = self.lang

        def _worker() -> None:
            def _cb(pct: int, msg: str) -> None:
                self.progress_changed.emit(pct, msg)

            if self.uninstall_mode:
                result = self.engine.uninstall(target_path, progress_cb=_cb, lang=lang)
            else:
                opts = InstallOptions(
                    install_dir=target_path,
                    create_desktop_shortcut=self.desktop_cb.isChecked(),
                    create_start_menu_shortcut=self.start_menu_cb.isChecked(),
                    launch_after_install=self.launch_cb.isChecked(),
                    lang=lang,
                )
                result = self.engine.install(opts, progress_cb=_cb)
            self.operation_finished.emit(result.ok, result.message, result.launched)

        self._worker_thread = threading.Thread(
            target=_worker,
            name="SetupWizardWorker",
            daemon=True,
        )
        self._worker_thread.start()

    def _on_progress(self, percent: int, message: str) -> None:
        self.progress_bar.setValue(percent)
        self.status_label.setText(message)

    def _on_finished(self, ok: bool, message: str, _launched: bool) -> None:
        self._busy = False
        self.status_label.setText(message)
        if ok:
            self._finished = True
            self.progress_bar.setValue(100)
            self.action_btn.setText(_tr(self.lang, "btn_finish"))
            self.action_btn.setEnabled(True)
            self.cancel_btn.setText(_tr(self.lang, "btn_close"))
            self.cancel_btn.setEnabled(True)
            self.lang_btn.setEnabled(True)
        else:
            self._set_controls_enabled(True)

    def wait_for_worker(self, timeout: float = 5.0) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=timeout)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} Windows Installer")
    parser.add_argument("--lang", choices=["tr", "en"], default="tr")
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--target", type=Path, default=None)
    parser.add_argument("--silent", action="store_true")
    parser.add_argument("--no-launch", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.silent:
        engine = InstallEngine()
        target = args.target or default_install_dir()
        if args.uninstall:
            result = engine.uninstall(target, lang=args.lang)
        else:
            result = engine.install(
                InstallOptions(
                    install_dir=target,
                    launch_after_install=not args.no_launch,
                    lang=args.lang,
                )
            )
        return 0 if result.ok else 1

    app = QApplication.instance() or QApplication(sys.argv)
    win = SetupWizardWindow(
        lang=args.lang,
        uninstall_mode=args.uninstall,
        target_dir=args.target,
    )
    win.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
