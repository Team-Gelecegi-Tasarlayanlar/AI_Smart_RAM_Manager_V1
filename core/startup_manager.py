"""Cross-platform başlangıç uygulamaları yönetimi servisi (`core/startup_manager.py`).

Desteklenen kaynaklar:
- **Windows:** `HKCU\\...\\Run`, `HKCU\\Software\\WOW6432Node\\...\\Run`,
  `HKLM\\...\\Run`, `HKLM\\Software\\WOW6432Node\\...\\Run`,
  Kullanıcı & Ortak `Startup` klasörleri (`.lnk`, `.exe`, `.bat`, `.cmd`, `.vbs`) ve
  UWP / MSIX / Store başlangıç görevleri (`AppModel\\SystemAppData`).
  Klasik Run / StartupFolder durumu `Explorer\\StartupApproved\\...` içindeki
  12 byte'lık `REG_BINARY` değerinden; UWP durumu ise `State` (`REG_DWORD`)
  değerinden okunur ve kayıtlar silinmeden güncellenir.
- **Linux:** XDG Autostart (`~/.config/autostart/*.desktop` ve
  `/etc/xdg/autostart/*.desktop` — aynı adlı kullanıcı dosyası sistem dosyasını
  geçersiz kılar). Durum `Hidden` ve `X-GNOME-Autostart-enabled` alanlarıyla
  güncellenir; dosyalar silinmez.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import struct
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Windows Kayıt Defteri sabitleri
WIN_RUN_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WIN_RUN32_SUBKEY = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"
WIN_APPROVED_BASE = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"
WIN_APPMODEL_STARTUP_ROOT = (
    r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\SystemAppData"
)
WIN_APPMODEL_PACKAGES_ROOT = (
    r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
)
WIN_FILETIME_EPOCH_OFFSET = 11644473600  # 1601-01-01 -> 1970-01-01 (saniye)

VALID_SOURCES = frozenset(
    {"HKCU Run", "HKLM Run", "Startup Folder", "UWP / Store", "XDG Autostart"}
)
VALID_IMPACTS = frozenset({"high", "medium", "low", "none"})

_SUPPORTED_STARTUP_EXTS = frozenset({".lnk", ".exe", ".bat", ".cmd", ".vbs"})
_XDG_FIELD_CODE_RE = re.compile(r"(?<!%)%[fFuUdDnNickvm]")
_WIN_UNQUOTED_EXE_RE = re.compile(r"^(.+?\.(?:exe|bat|cmd|com|msc|vbs))(?:\s|$)", re.IGNORECASE)

_HIGH_IMPACT_KEYWORDS = (
    "discord",
    "teams",
    "slack",
    "spotify",
    "steam",
    "epicgames",
    "epic games",
    "onedrive",
    "dropbox",
    "chrome",
    "msedge",
    "edge",
    "brave",
    "firefox",
    "docker",
    "adobe",
    "nvidia",
    "razer",
    "icue",
    "lghub",
    "logitech g",
    "riot",
    "vanguard",
    "battle.net",
    "battlenet",
    "telegram",
    "whatsapp",
    "notion",
    "vscode",
    "visual studio code",
)

_MEDIUM_IMPACT_KEYWORDS = (
    "updater",
    "update",
    "sync",
    "cloud",
    "tray",
    "audio",
    "realtek",
    "security",
    "defender",
    "helper",
    "agent",
    "monitor",
    "driver",
    "bluetooth",
)

_HEAVY_RUNTIME_SIBLINGS = (
    "resources.pak",
    "libcef.dll",
    "qt6webenginecore.dll",
    "qt5webenginecore.dll",
    "chrome_elf.dll",
)


@dataclass(slots=True)
class StartupItem:
    """Tek bir işletim sistemi başlangıç uygulaması kaydı."""

    id: str
    name: str
    publisher: str
    command: str
    executable_path: str
    source: str  # "HKCU Run" | "HKLM Run" | "Startup Folder" | "UWP / Store" | "XDG Autostart"
    enabled: bool
    impact: str  # "high" | "medium" | "low" | "none"
    icon: str | None = None
    can_toggle: bool = True

    # İç yönetim üst verileri (UI'de doğrudan gösterilmez)
    entry_name: str = ""
    scope: str = "user"  # "user" | "machine"
    registry_hive: str = ""  # "HKCU" | "HKLM" | ""
    approved_subkey: str = ""  # "Run" | "Run32" | "StartupFolder" | ""
    file_path: str = ""
    uwp_subkey: str = ""  # "<PackageFamilyName>\\<TaskId>"


@dataclass(slots=True)
class ToggleResult:
    """Başlangıç öğesi durum değiştirme işleminin sonucu."""

    success: bool
    enabled: bool
    message: str = ""
    requires_admin: bool = False
    message_key: str = ""
    message_params: dict[str, Any] = field(default_factory=dict)


def parse_startup_approved_bytes(data: bytes | None) -> bool:
    """`Explorer\\StartupApproved` ikili değerini çözer.

    - Kayıt yoksa / boşsa varsayılan olarak `True` (Etkin).
    - İlk byte çift sayı ise (`0x02`, `0x06`, ...) → `True` (Etkin).
    - İlk byte tek sayı ise (`0x03`, `0x07`, ...) → `False` (Devre dışı).
    """
    if not data:
        return True
    first_byte = data[0]
    return (first_byte % 2) == 0


def parse_uwp_startup_state(state: int | None) -> bool:
    """UWP/MSIX `AppModel\\SystemAppData` `State` (`REG_DWORD`) değerini çözer.

    - `2` veya `5` → `True` (Etkin)
    - `0`, `1`, `4` ve diğerleri → `False` (Devre dışı)
    """
    return state in (2, 5)


def _extract_pfn_from_full_name(full_name: str) -> str:
    """`PackageFullName` değerinden `PackageFamilyName` çıkarır."""
    raw = (full_name or "").strip()
    if not raw:
        return ""
    parts = raw.split("_")
    if len(parts) >= 5:
        return f"{parts[0]}_{parts[-1]}"
    return raw


def _humanize_pfn(pfn: str) -> str:
    """Manifestten ad çözülemezse `PackageFamilyName`'den okunabilir bir ad üretir."""
    raw = (pfn or "").strip()
    if not raw:
        return ""
    pkg_name = raw.split("_", 1)[0]
    short = pkg_name.split(".")[-1] if "." in pkg_name else pkg_name
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", short)
    return spaced.replace("-", " ").strip() or pkg_name


def _local_xml_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _is_indirect_resource_ref(value: str) -> bool:
    low = value.strip().lower()
    return low.startswith("ms-resource:") or low.startswith("@{")


def _resolve_indirect_string(value: str, *, package_full_name: str = "") -> str:
    """Windows `SHLoadIndirectString` ile `ms-resource:` / `@{...}` kaynaklarını çözer."""
    raw = (value or "").strip()
    if not raw:
        return ""
    if not _is_indirect_resource_ref(raw):
        return raw
    if platform.system().lower() != "windows":
        return ""

    candidates: list[str] = []
    if raw.lower().startswith("@{"):
        candidates.append(raw)
    elif package_full_name:
        pkg_name = package_full_name.split("_", 1)[0]
        candidates.append(f"@{{{package_full_name}? {raw}}}")
        rest = raw.split(":", 1)[1].lstrip("/")
        if rest:
            if "/" not in rest:
                candidates.append(f"@{{{package_full_name}? ms-resource://{pkg_name}/Resources/{rest}}}")
                candidates.append(f"@{{{package_full_name}? ms-resource://{pkg_name}/{rest}}}")
            else:
                candidates.append(f"@{{{package_full_name}? ms-resource://{pkg_name}/{rest}}}")
    else:
        return ""

    try:
        import ctypes

        shlwapi = ctypes.windll.shlwapi
        shlwapi.SHLoadIndirectString.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
            ctypes.c_void_p,
        ]
        shlwapi.SHLoadIndirectString.restype = ctypes.c_long
        buf_len = 1024
        out_buf = ctypes.create_unicode_buffer(buf_len)
        for cand in candidates:
            out_buf.value = ""
            hr = shlwapi.SHLoadIndirectString(cand, out_buf, buf_len, None)
            if hr == 0:
                resolved = out_buf.value.strip()
                if resolved and not _is_indirect_resource_ref(resolved):
                    return resolved
    except Exception as exc:
        logger.debug("SHLoadIndirectString başarısız (%s): %s", raw, exc)
    return ""


def _find_uwp_logo_file(root: Path, relative_logo: str) -> str | None:
    """`AppxManifest.xml` logo yolunu doğrudan veya MRT `.scale-*`/`.targetsize-*` ile bulur."""
    rel = (relative_logo or "").strip().replace("\\", os.sep).replace("/", os.sep)
    if not rel:
        return None
    direct = root / rel
    try:
        if direct.is_file():
            return str(direct)
        parent = direct.parent
        if not parent.is_dir():
            return None
        stem = direct.stem
        suffix = direct.suffix
        if not stem or not suffix:
            return None

        matches = [
            p
            for p in parent.iterdir()
            if p.is_file()
            and p.suffix.lower() == suffix.lower()
            and p.stem.lower().startswith(stem.lower() + ".")
        ]
        if not matches:
            return None

        def _score(path: Path) -> tuple[int, int, str]:
            name_low = path.name.lower()
            no_contrast = 0 if "contrast" in name_low else 1
            if "targetsize-32" in name_low:
                pref = 60
            elif "targetsize-48" in name_low:
                pref = 55
            elif "targetsize-24" in name_low:
                pref = 50
            elif "scale-200" in name_low:
                pref = 45
            elif "scale-150" in name_low:
                pref = 40
            elif "scale-125" in name_low:
                pref = 35
            elif "scale-100" in name_low:
                pref = 30
            else:
                pref = 10
            return (no_contrast, pref, name_low)

        best = max(matches, key=_score)
        return str(best)
    except OSError:
        return None


def parse_appx_manifest(
    root: Path,
    task_id: str = "",
    package_full_name: str = "",
) -> tuple[str, str, str, str | None]:
    """`AppxManifest.xml` dosyasından `(display_name, publisher, executable_path, icon_path)` çıkarır."""
    manifest_path = root / "AppxManifest.xml"
    if not manifest_path.is_file():
        return ("", "", "", None)

    try:
        tree = ET.parse(manifest_path)
        xml_root = tree.getroot()
    except (ET.ParseError, PermissionError, OSError) as exc:
        logger.debug("AppxManifest.xml okunamadı (%s): %s", manifest_path, exc)
        return ("", "", "", None)

    prop_display_name = ""
    prop_publisher = ""
    prop_logo = ""
    first_exe = ""
    first_display_name = ""
    first_logo = ""
    matched_exe = ""
    matched_display_name = ""
    matched_logo = ""
    task_needle = (task_id or "").strip().lower()

    for elem in xml_root:
        tag = _local_xml_tag(elem.tag)
        if tag == "Properties":
            for child in elem:
                ctag = _local_xml_tag(child.tag)
                text = (child.text or "").strip()
                if ctag == "DisplayName" and text:
                    prop_display_name = text
                elif ctag == "PublisherDisplayName" and text:
                    prop_publisher = text
                elif ctag == "Logo" and text:
                    prop_logo = text
        elif tag == "Applications":
            for app_elem in elem:
                if _local_xml_tag(app_elem.tag) != "Application":
                    continue
                app_exe = (app_elem.attrib.get("Executable") or "").strip()
                app_dn = ""
                app_logo = ""
                task_matches = False
                task_dn = ""
                for child in app_elem:
                    ctag = _local_xml_tag(child.tag)
                    if ctag == "VisualElements":
                        app_dn = (child.attrib.get("DisplayName") or "").strip()
                        app_logo = (
                            (child.attrib.get("Square44x44Logo") or "").strip()
                            or (child.attrib.get("Square150x150Logo") or "").strip()
                            or (child.attrib.get("Logo") or "").strip()
                        )
                    elif ctag == "Extensions":
                        for ext_elem in child:
                            if _local_xml_tag(ext_elem.tag) != "Extension":
                                continue
                            cat = (ext_elem.attrib.get("Category") or "").lower()
                            if cat != "windows.startuptask":
                                continue
                            ext_exe = (ext_elem.attrib.get("Executable") or "").strip()
                            for st_elem in ext_elem:
                                if _local_xml_tag(st_elem.tag) != "StartupTask":
                                    continue
                                st_id = (st_elem.attrib.get("TaskId") or "").strip().lower()
                                st_dn = (st_elem.attrib.get("DisplayName") or "").strip()
                                if task_needle and st_id == task_needle:
                                    task_matches = True
                                    task_dn = st_dn
                                    if ext_exe:
                                        app_exe = ext_exe
                if not first_exe and app_exe:
                    first_exe = app_exe
                if not first_display_name and app_dn:
                    first_display_name = app_dn
                if not first_logo and app_logo:
                    first_logo = app_logo
                if task_matches:
                    matched_exe = app_exe
                    matched_display_name = task_dn or app_dn
                    matched_logo = app_logo
                    break

    raw_name_candidates = (matched_display_name, first_display_name, prop_display_name)
    display_name = ""
    for cand in raw_name_candidates:
        if not cand:
            continue
        resolved = _resolve_indirect_string(cand, package_full_name=package_full_name)
        if resolved:
            display_name = resolved
            break

    publisher = _resolve_indirect_string(prop_publisher, package_full_name=package_full_name)

    exe_rel = matched_exe or first_exe
    executable_path = ""
    if exe_rel:
        norm_rel = exe_rel.replace("\\", os.sep).replace("/", os.sep)
        exe_full = root / norm_rel
        executable_path = str(exe_full) if exe_full.is_file() else str(exe_full)

    icon_path: str | None = None
    for logo_rel in (matched_logo, first_logo, prop_logo):
        if logo_rel:
            found = _find_uwp_logo_file(root, logo_rel)
            if found:
                icon_path = found
                break

    return (display_name, publisher, executable_path, icon_path)


def build_startup_approved_bytes(enabled: bool, timestamp_utc: float | None = None) -> bytes:
    """Windows `StartupApproved` için standart 12 byte'lık `REG_BINARY` değerini üretir."""
    if enabled:
        return struct.pack("<I8x", 0x02)
    ts = time.time() if timestamp_utc is None else float(timestamp_utc)
    windows_filetime = max(0, int((ts + WIN_FILETIME_EPOCH_OFFSET) * 10_000_000))
    return struct.pack("<IQ", 0x03, windows_filetime)


def is_windows_admin() -> bool:
    """Mevcut sürecin Windows üzerinde yönetici yetkisiyle çalışıp çalışmadığını döner."""
    if platform.system().lower() != "windows":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin() != 0)
    except Exception:
        return False


def extract_executable_path(command: str, *, os_name: str | None = None) -> str:
    """Komut satırından çalıştırılabilir dosya yolunu ayrıştırır."""
    raw = (command or "").strip()
    if not raw:
        return ""

    target_os = (os_name or platform.system()).strip().lower()
    if target_os == "linux":
        cleaned = _XDG_FIELD_CODE_RE.sub("", raw).strip()
        cleaned = cleaned.replace("%%", "%")
        if cleaned.startswith('"'):
            end = cleaned.find('"', 1)
            candidate = cleaned[1:end] if end > 1 else cleaned[1:]
        elif cleaned.startswith("'"):
            end = cleaned.find("'", 1)
            candidate = cleaned[1:end] if end > 1 else cleaned[1:]
        else:
            candidate = cleaned.split()[0] if cleaned.split() else ""
        candidate = os.path.expanduser(os.path.expandvars(candidate.strip()))
        if not candidate:
            return ""
        if os.path.sep in candidate:
            return candidate
        return shutil.which(candidate) or candidate

    # Windows
    expanded = os.path.expanduser(os.path.expandvars(raw))
    if expanded.startswith('"'):
        end = expanded.find('"', 1)
        if end > 1:
            candidate = expanded[1:end].strip()
            return candidate.rstrip(",0") if candidate.lower().endswith(".exe,0") else candidate
    match = _WIN_UNQUOTED_EXE_RE.match(expanded)
    if match:
        return match.group(1).strip()

    # İlk boşluğa kadar token (PATH veya uzantısız komutlar için)
    token = expanded.split()[0].strip('"').strip()
    if not token:
        return ""
    if os.path.isabs(token):
        return token
    resolved = shutil.which(token)
    return resolved or token


def _has_heavy_sibling_runtime(exe_path: Path) -> bool:
    try:
        parent = exe_path.parent
        if not parent.is_dir():
            return False
        for sibling in _HEAVY_RUNTIME_SIBLINGS:
            if (parent / sibling).is_file():
                return True
    except OSError:
        return False
    return False


def estimate_impact(executable_path: str, command: str = "", name: str = "") -> str:
    """Başlangıç etkisi tahmini: `'high' | 'medium' | 'low' | 'none'`."""
    if not executable_path:
        return "none"
    path = Path(executable_path)
    try:
        if not path.is_file():
            return "none"
        file_size = path.stat().st_size
    except OSError:
        return "none"

    haystack = f"{name} {path.stem} {command}".lower()

    if any(kw in haystack for kw in _HIGH_IMPACT_KEYWORDS):
        return "high"
    if _has_heavy_sibling_runtime(path) or file_size >= 40 * 1024 * 1024:
        return "high"
    if file_size >= 5 * 1024 * 1024 or any(kw in haystack for kw in _MEDIUM_IMPACT_KEYWORDS):
        return "medium"
    return "low"


def _normalize_icon_path(icon_location: str | None) -> str | None:
    if not icon_location:
        return None
    cleaned = icon_location.strip().strip('"')
    if "," in cleaned:
        cleaned = cleaned.rsplit(",", 1)[0].strip().strip('"')
    cleaned = os.path.expandvars(cleaned)
    return cleaned or None


def _read_c_string_ansi(data: bytes, offset: int) -> str:
    if offset <= 0 or offset >= len(data):
        return ""
    end = data.find(b"\x00", offset)
    if end == -1:
        end = len(data)
    return data[offset:end].decode("mbcs", errors="replace").strip()


def _read_c_string_utf16(data: bytes, offset: int) -> str:
    if offset <= 0 or offset >= len(data):
        return ""
    end = offset
    limit = len(data) - 1
    while end < limit:
        if data[end] == 0 and data[end + 1] == 0:
            break
        end += 2
    return data[offset:end].decode("utf-16-le", errors="replace").strip()


def _parse_lnk_binary(data: bytes, lnk_dir: Path) -> tuple[str, str, str | None]:
    """MS-SHLLINK ikili biçiminden `(hedef_yol, argumanlar, ikon_yolu)` çözer."""
    if len(data) < 76:
        return ("", "", None)
    header_size = struct.unpack_from("<I", data, 0)[0]
    if header_size != 0x4C:
        return ("", "", None)

    link_flags = struct.unpack_from("<I", data, 20)[0]
    is_unicode = bool(link_flags & 0x80)
    pos = header_size

    # Opsiyonel LinkTargetIDList
    if link_flags & 0x01:
        if pos + 2 > len(data):
            return ("", "", None)
        id_list_size = struct.unpack_from("<H", data, pos)[0]
        pos += 2 + id_list_size

    target = ""
    # Opsiyonel LinkInfo
    if link_flags & 0x02:
        if pos + 28 > len(data):
            return ("", "", None)
        info_size, info_hdr_size, info_flags = struct.unpack_from("<III", data, pos)
        if info_size < 28 or pos + info_size > len(data):
            return ("", "", None)

        local_base_off = struct.unpack_from("<I", data, pos + 16)[0]
        common_suffix_off = struct.unpack_from("<I", data, pos + 24)[0]

        base_path = ""
        suffix = ""
        if info_flags & 0x01:
            if info_hdr_size >= 0x24 and pos + 36 <= len(data):
                u_base_off, u_suffix_off = struct.unpack_from("<II", data, pos + 28)
                if u_base_off:
                    base_path = _read_c_string_utf16(data, pos + u_base_off)
                if u_suffix_off:
                    suffix = _read_c_string_utf16(data, pos + u_suffix_off)
            if not base_path and local_base_off:
                base_path = _read_c_string_ansi(data, pos + local_base_off)
            if not suffix and common_suffix_off:
                suffix = _read_c_string_ansi(data, pos + common_suffix_off)

        if base_path:
            target = (base_path + suffix).strip()
        pos += info_size

    # Opsiyonel StringData (sıra: Name, RelativePath, WorkingDir, Arguments, IconLocation)
    rel_path = ""
    args = ""
    raw_icon = ""

    def _read_counted_string() -> str:
        nonlocal pos
        if pos + 2 > len(data):
            pos = len(data)
            return ""
        count = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        byte_len = count * (2 if is_unicode else 1)
        if pos + byte_len > len(data):
            pos = len(data)
            return ""
        raw = data[pos : pos + byte_len]
        pos += byte_len
        encoding = "utf-16-le" if is_unicode else "mbcs"
        return raw.decode(encoding, errors="replace").strip()

    if link_flags & 0x04:  # HasName
        _read_counted_string()
    if link_flags & 0x08:  # HasRelativePath
        rel_path = _read_counted_string()
    if link_flags & 0x10:  # HasWorkingDir
        _read_counted_string()
    if link_flags & 0x20:  # HasArguments
        args = _read_counted_string()
    if link_flags & 0x40:  # HasIconLocation
        raw_icon = _read_counted_string()

    if not target and rel_path:
        try:
            candidate = (lnk_dir / rel_path).resolve()
            target = str(candidate)
        except OSError:
            target = rel_path

    icon = _normalize_icon_path(raw_icon)
    return (target, args, icon)


def _resolve_lnk_via_com(lnk_path: Path) -> tuple[str, str, str | None]:
    """İkili ayrıştırma boş hedef dönerse COM proxy'lerini güvenle serbest bırakarak çözer."""
    co_inited = False
    try:
        import pythoncom  # type: ignore[import-untyped]
        import win32com.client  # type: ignore[import-untyped]

        try:
            pythoncom.CoInitialize()
            co_inited = True
        except Exception:
            co_inited = False

        def _query_shortcut() -> tuple[str, str, str | None]:
            shell = win32com.client.Dispatch("WScript.Shell")
            shortcut = shell.CreateShortcut(str(lnk_path))
            target = str(getattr(shortcut, "TargetPath", "") or "").strip()
            args = str(getattr(shortcut, "Arguments", "") or "").strip()
            raw_icon = str(getattr(shortcut, "IconLocation", "") or "").strip()
            return (target, args, _normalize_icon_path(raw_icon))

        # _query_shortcut kapsamı bittiği için shell/shortcut COM proxy'leri
        # CoUninitialize() çağrısından önce serbest bırakılmış olur.
        return _query_shortcut()
    except Exception:
        return ("", "", None)
    finally:
        if co_inited:
            try:
                import pythoncom  # type: ignore[import-untyped]

                pythoncom.CoUninitialize()
            except Exception:
                pass


def resolve_lnk_shortcut(lnk_path: Path) -> tuple[str, str, str | None]:
    """Windows `.lnk` kısayolunun `(hedef_yol, argumanlar, ikon_yolu)` bilgilerini çözer."""
    try:
        data = lnk_path.read_bytes()
    except (PermissionError, OSError):
        return ("", "", None)

    target, args, icon = _parse_lnk_binary(data, lnk_path.parent)
    if target:
        return (target, args, icon)
    return _resolve_lnk_via_com(lnk_path)


def read_pe_version_info(exe_path: str) -> tuple[str, str]:
    """Windows PE dosyasından `(CompanyName, FileDescription)` bilgisini okur."""
    if not exe_path:
        return ("", "")
    path = Path(exe_path)
    try:
        if not path.is_file():
            return ("", "")
    except OSError:
        return ("", "")

    try:
        import win32api  # type: ignore[import-untyped]

        lang_codepages: list[tuple[int, int]] = []
        try:
            translations = win32api.GetFileVersionInfo(str(path), r"\VarFileInfo\Translation")
            if translations:
                lang_codepages.extend(translations)
        except Exception:
            pass

        # Standart İngilizce (Unicode / Multilingual) yedekleri
        for fallback in ((0x0409, 0x04B0), (0x0409, 0x04E4), (0x041F, 0x04B0)):
            if fallback not in lang_codepages:
                lang_codepages.append(fallback)

        company = ""
        description = ""
        for lang, codepage in lang_codepages:
            prefix = f"\\StringFileInfo\\{lang:04X}{codepage:04X}\\"
            if not company:
                try:
                    val = win32api.GetFileVersionInfo(str(path), prefix + "CompanyName")
                    if val and str(val).strip():
                        company = str(val).strip()
                except Exception:
                    pass
            if not description:
                for field in ("FileDescription", "ProductName"):
                    try:
                        val = win32api.GetFileVersionInfo(str(path), prefix + field)
                        if val and str(val).strip():
                            description = str(val).strip()
                            break
                    except Exception:
                        pass
            if company and description:
                break
        return (company, description)
    except Exception:
        return ("", "")


def parse_desktop_entry(text: str) -> dict[str, str]:
    """`.desktop` içeriğindeki `[Desktop Entry]` bölümünü anahtar/değer olarak ayrıştırır."""
    result: dict[str, str] = {}
    in_desktop_entry = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_desktop_entry = line == "[Desktop Entry]"
            continue
        if not in_desktop_entry or "=" not in line:
            continue
        key, val = line.split("=", 1)
        result[key.strip()] = val.strip()
    return result


def update_desktop_entry_flags(text: str, enabled: bool) -> str:
    """`[Desktop Entry]` içindeki `Hidden` ve `X-GNOME-Autostart-enabled` alanlarını günceller.

    Yorum satırlarını, anahtar büyük/küçük harf biçimini ve diğer bölümleri korur.
    """
    hidden_val = "false" if enabled else "true"
    gnome_val = "true" if enabled else "false"

    lines = text.splitlines()
    out: list[str] = []
    in_desktop_entry = False
    saw_desktop_entry = False
    inserted_missing = False
    found_hidden = False
    found_gnome = False

    def _flush_missing() -> None:
        nonlocal inserted_missing
        if inserted_missing:
            return
        if not found_hidden:
            out.append(f"Hidden={hidden_val}")
        if not found_gnome:
            out.append(f"X-GNOME-Autostart-enabled={gnome_val}")
        inserted_missing = True

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_desktop_entry:
                _flush_missing()
            in_desktop_entry = stripped == "[Desktop Entry]"
            if in_desktop_entry:
                saw_desktop_entry = True
            out.append(line)
            continue

        if in_desktop_entry and "=" in stripped and not stripped.startswith("#"):
            key = stripped.split("=", 1)[0].strip()
            if key == "Hidden":
                out.append(f"Hidden={hidden_val}")
                found_hidden = True
                continue
            if key == "X-GNOME-Autostart-enabled":
                out.append(f"X-GNOME-Autostart-enabled={gnome_val}")
                found_gnome = True
                continue

        out.append(line)

    if not saw_desktop_entry:
        if out and out[-1].strip():
            out.append("")
        out.append("[Desktop Entry]")
        out.append("Type=Application")
        out.append(f"Hidden={hidden_val}")
        out.append(f"X-GNOME-Autostart-enabled={gnome_val}")
    elif in_desktop_entry:
        _flush_missing()

    return "\n".join(out) + "\n"


def _is_hidden_windows_file(path: Path) -> bool:
    if path.name.lower() == "desktop.ini":
        return True
    try:
        st = path.stat()
        attrs = getattr(st, "st_file_attributes", 0)
        return bool(attrs & 0x02)  # FILE_ATTRIBUTE_HIDDEN
    except OSError:
        return False


def _default_user_autostart_dir() -> Path:
    xdg_home = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg_home) if xdg_home else Path.home() / ".config"
    return base / "autostart"


def _default_system_autostart_dirs() -> list[Path]:
    xdg_dirs = os.environ.get("XDG_CONFIG_DIRS", "").strip()
    if xdg_dirs:
        return [Path(d) / "autostart" for d in xdg_dirs.split(os.pathsep) if d.strip()]
    return [Path("/etc/xdg/autostart")]


class StartupManager:
    """Windows ve Linux başlangıç uygulamalarını tarayan ve yöneten servis sınıfı."""

    def __init__(
        self,
        *,
        os_name: str | None = None,
        user_autostart_dir: Path | None = None,
        system_autostart_dirs: list[Path] | None = None,
        user_startup_dir: Path | None = None,
        common_startup_dir: Path | None = None,
        winreg_module: Any | None = None,
    ) -> None:
        self.os_name = (os_name or platform.system()).strip()
        self._os_lower = self.os_name.lower()
        self._user_autostart_dir = (
            Path(user_autostart_dir) if user_autostart_dir is not None else _default_user_autostart_dir()
        )
        self._system_autostart_dirs = (
            [Path(d) for d in system_autostart_dirs]
            if system_autostart_dirs is not None
            else _default_system_autostart_dirs()
        )
        self._user_startup_dir = Path(user_startup_dir) if user_startup_dir is not None else None
        self._common_startup_dir = Path(common_startup_dir) if common_startup_dir is not None else None
        self._winreg_override = winreg_module
        self.last_scan_warnings: list[str] = []

    def _get_winreg(self) -> Any:
        if self._winreg_override is not None:
            return self._winreg_override
        import winreg

        return winreg

    def _resolve_hive(self, hive_name: str) -> Any:
        winreg = self._get_winreg()
        return winreg.HKEY_CURRENT_USER if hive_name == "HKCU" else winreg.HKEY_LOCAL_MACHINE

    def _wow64_flag(self, view: int | None) -> int:
        winreg = self._get_winreg()
        if view == 64:
            return int(getattr(winreg, "KEY_WOW64_64KEY", 0))
        if view == 32:
            return int(getattr(winreg, "KEY_WOW64_32KEY", 0))
        return 0

    def _record_registry_error(
        self,
        action: str,
        hive_name: str,
        subkey: str,
        exc: BaseException,
    ) -> None:
        winerror = getattr(exc, "winerror", None)
        if isinstance(exc, FileNotFoundError) or winerror == 2:
            return
        if isinstance(exc, PermissionError) or winerror == 5:
            msg = f"Kayıt defteri erişim izni reddedildi ({action}): {hive_name}\\{subkey} ({exc})"
            logger.warning(msg)
            self.last_scan_warnings.append(msg)
            return
        logger.debug("Kayıt defteri okunamadı (%s): %s\\%s (%s)", action, hive_name, subkey, exc)

    def list_startup_items(self) -> list[StartupItem]:
        """Mevcut işletim sistemindeki başlangıç uygulamalarını listeler."""
        self.last_scan_warnings = []
        if self._os_lower == "windows":
            items = self._scan_windows()
        elif self._os_lower == "linux":
            items = self._scan_linux()
        else:
            items = []

        deduped: dict[str, StartupItem] = {}
        for item in items:
            if item.id not in deduped:
                deduped[item.id] = item
        return sorted(deduped.values(), key=lambda it: (it.name.lower(), it.source.lower()))

    def set_enabled(self, item: StartupItem, enabled: bool) -> ToggleResult:
        """Başlangıç öğesini kaydı silmeden etkinleştirir veya devre dışı bırakır."""
        if self._os_lower == "windows":
            return self._set_enabled_windows(item, bool(enabled))
        if self._os_lower == "linux":
            return self._set_enabled_linux(item, bool(enabled))
        return ToggleResult(
            success=False,
            enabled=item.enabled,
            message=f"Desteklenmeyen işletim sistemi: {self.os_name}",
        )

    def toggle_item(self, item: StartupItem) -> ToggleResult:
        """Başlangıç öğesinin mevcut durumunu tersine çevirir."""
        return self.set_enabled(item, not item.enabled)

    # --- Windows ---
    def _read_approved_map(
        self,
        hive_name: str,
        approved_subkey: str,
        *,
        wow64_view: int | None = 64,
    ) -> dict[str, bytes]:
        winreg = self._get_winreg()
        hive = self._resolve_hive(hive_name)
        full_path = f"{WIN_APPROVED_BASE}\\{approved_subkey}"
        access = winreg.KEY_READ | self._wow64_flag(wow64_view)
        mapping: dict[str, bytes] = {}
        try:
            with winreg.OpenKey(hive, full_path, 0, access) as key:
                index = 0
                while True:
                    try:
                        val_name, val_data, val_type = winreg.EnumValue(key, index)
                        index += 1
                    except OSError:
                        break
                    if val_type == winreg.REG_BINARY and isinstance(val_data, (bytes, bytearray)):
                        mapping[val_name.lower()] = bytes(val_data)
        except (FileNotFoundError, PermissionError, OSError) as exc:
            self._record_registry_error("read_approved", hive_name, full_path, exc)
        return mapping

    def _scan_windows_registry_key(
        self,
        *,
        hive_name: str,
        run_subkey: str,
        approved_subkey: str,
        source_label: str,
        scope: str,
        can_toggle: bool,
        wow64_view: int | None = 64,
    ) -> list[StartupItem]:
        winreg = self._get_winreg()
        hive = self._resolve_hive(hive_name)
        approved = self._read_approved_map(hive_name, approved_subkey, wow64_view=64)
        fallback_approved: dict[str, bytes] = (
            self._read_approved_map(hive_name, "Run", wow64_view=64)
            if approved_subkey == "Run32"
            else {}
        )
        access = winreg.KEY_READ | self._wow64_flag(wow64_view)

        items: list[StartupItem] = []
        try:
            with winreg.OpenKey(hive, run_subkey, 0, access) as key:
                index = 0
                while True:
                    try:
                        entry_name, command, _val_type = winreg.EnumValue(key, index)
                        index += 1
                    except OSError:
                        break
                    cmd_str = str(command or "").strip()
                    if not entry_name or not cmd_str:
                        continue

                    exe_path = extract_executable_path(cmd_str, os_name="Windows")
                    publisher, file_desc = read_pe_version_info(exe_path)
                    display_name = file_desc or entry_name
                    approved_bytes = approved.get(entry_name.lower())
                    if approved_bytes is None and fallback_approved:
                        approved_bytes = fallback_approved.get(entry_name.lower())
                    enabled = parse_startup_approved_bytes(approved_bytes)
                    impact = estimate_impact(exe_path, cmd_str, display_name)

                    item_id = f"win:{hive_name}:{approved_subkey}:{entry_name.lower()}"
                    items.append(
                        StartupItem(
                            id=item_id,
                            name=display_name,
                            publisher=publisher,
                            command=cmd_str,
                            executable_path=exe_path,
                            source=source_label,
                            enabled=enabled,
                            impact=impact,
                            icon=exe_path if exe_path and Path(exe_path).is_file() else None,
                            can_toggle=can_toggle,
                            entry_name=entry_name,
                            scope=scope,
                            registry_hive=hive_name,
                            approved_subkey=approved_subkey,
                        )
                    )
        except (FileNotFoundError, PermissionError, OSError) as exc:
            self._record_registry_error(f"scan_run_{wow64_view or 'def'}", hive_name, run_subkey, exc)
        return items

    def _build_uwp_package_index(self) -> dict[str, tuple[str, str, str]]:
        """`Repository\\Packages` altından `pfn_lower -> (full_name, install_dir, display_name)` döner."""
        winreg = self._get_winreg()
        hive = self._resolve_hive("HKCU")
        access = winreg.KEY_READ | self._wow64_flag(64)
        index_map: dict[str, tuple[str, str, str]] = {}

        try:
            with winreg.OpenKey(hive, WIN_APPMODEL_PACKAGES_ROOT, 0, access) as root_key:
                idx = 0
                while True:
                    try:
                        full_name = winreg.EnumKey(root_key, idx)
                        idx += 1
                    except OSError:
                        break
                    pfn_key = _extract_pfn_from_full_name(full_name).lower()
                    if not pfn_key:
                        continue
                    sub_path = f"{WIN_APPMODEL_PACKAGES_ROOT}\\{full_name}"
                    try:
                        with winreg.OpenKey(hive, sub_path, 0, access) as pkg_key:
                            try:
                                pkg_root, _ = winreg.QueryValueEx(pkg_key, "PackageRootFolder")
                            except OSError:
                                pkg_root = ""
                            try:
                                pkg_dn, _ = winreg.QueryValueEx(pkg_key, "DisplayName")
                            except OSError:
                                pkg_dn = ""
                    except (FileNotFoundError, PermissionError, OSError):
                        continue

                    install_dir = str(pkg_root or "").strip()
                    reg_dn = str(pkg_dn or "").strip()
                    existing = index_map.get(pfn_key)
                    if existing is None or (
                        not (existing[1] and Path(existing[1]).is_dir())
                        and bool(install_dir and Path(install_dir).is_dir())
                    ):
                        index_map[pfn_key] = (full_name, install_dir, reg_dn)
        except (FileNotFoundError, PermissionError, OSError) as exc:
            self._record_registry_error("scan_uwp_packages", "HKCU", WIN_APPMODEL_PACKAGES_ROOT, exc)
        return index_map

    def _query_appx_packages_fallback(
        self,
        missing_pfns: set[str],
    ) -> dict[str, tuple[str, str, str]]:
        """Kayıt defterinde bulunamayan UWP paketleri için toplu `Get-AppxPackage` sorgusu."""
        if not missing_pfns or self._winreg_override is not None:
            return {}
        if platform.system().lower() != "windows":
            return {}

        ps_cmd = (
            "Get-AppxPackage | "
            "Select-Object PackageFamilyName,PackageFullName,InstallLocation | "
            "ConvertTo-Json -Compress"
        )
        creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                creationflags=creationflags,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return {}
            data = json.loads(proc.stdout)
        except Exception as exc:
            logger.debug("Get-AppxPackage yedek sorgusu başarısız: %s", exc)
            return {}

        rows = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
        result: dict[str, tuple[str, str, str]] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            pfn = str(row.get("PackageFamilyName") or "").strip().lower()
            if pfn not in missing_pfns:
                continue
            full_name = str(row.get("PackageFullName") or "").strip()
            install_loc = str(row.get("InstallLocation") or "").strip()
            if full_name or install_loc:
                result[pfn] = (full_name, install_loc, "")
        return result

    def _scan_windows_uwp_startup(self) -> list[StartupItem]:
        """`HKCU\\...\\AppModel\\SystemAppData` altındaki UWP/MSIX başlangıç görevlerini tarar."""
        winreg = self._get_winreg()
        hive = self._resolve_hive("HKCU")
        access = winreg.KEY_READ | self._wow64_flag(64)

        raw_tasks: list[tuple[str, str, int]] = []
        try:
            with winreg.OpenKey(hive, WIN_APPMODEL_STARTUP_ROOT, 0, access) as root_key:
                pfn_idx = 0
                while True:
                    try:
                        pfn = winreg.EnumKey(root_key, pfn_idx)
                        pfn_idx += 1
                    except OSError:
                        break
                    pfn_path = f"{WIN_APPMODEL_STARTUP_ROOT}\\{pfn}"
                    try:
                        with winreg.OpenKey(hive, pfn_path, 0, access) as pfn_key:
                            task_idx = 0
                            while True:
                                try:
                                    task_id = winreg.EnumKey(pfn_key, task_idx)
                                    task_idx += 1
                                except OSError:
                                    break
                                task_path = f"{pfn_path}\\{task_id}"
                                try:
                                    with winreg.OpenKey(hive, task_path, 0, access) as task_key:
                                        state_val, state_type = winreg.QueryValueEx(task_key, "State")
                                except FileNotFoundError:
                                    continue
                                except (PermissionError, OSError) as exc:
                                    self._record_registry_error(
                                        "read_uwp_task", "HKCU", task_path, exc
                                    )
                                    continue
                                reg_dword = getattr(winreg, "REG_DWORD", 4)
                                if state_type == reg_dword and isinstance(state_val, int):
                                    raw_tasks.append((pfn, task_id, state_val))
                    except (FileNotFoundError, PermissionError, OSError) as exc:
                        self._record_registry_error("scan_uwp_pfn", "HKCU", pfn_path, exc)
        except (FileNotFoundError, PermissionError, OSError) as exc:
            self._record_registry_error("scan_uwp_root", "HKCU", WIN_APPMODEL_STARTUP_ROOT, exc)
            return []

        if not raw_tasks:
            return []

        pkg_index = self._build_uwp_package_index()
        missing_pfns = {
            pfn.lower() for pfn, _task_id, _state in raw_tasks if pfn.lower() not in pkg_index
        }
        if missing_pfns:
            pkg_index.update(self._query_appx_packages_fallback(missing_pfns))

        items: list[StartupItem] = []
        for pfn, task_id, state_val in raw_tasks:
            full_name, install_dir, reg_dn = pkg_index.get(pfn.lower(), ("", "", ""))
            manifest_name = ""
            publisher = ""
            exe_path = ""
            icon_path: str | None = None
            manifest_file = ""

            if install_dir:
                install_path = Path(install_dir)
                if install_path.is_dir():
                    manifest_name, publisher, exe_path, icon_path = parse_appx_manifest(
                        install_path,
                        task_id=task_id,
                        package_full_name=full_name,
                    )
                    mf = install_path / "AppxManifest.xml"
                    if mf.is_file():
                        manifest_file = str(mf)

            reg_dn_resolved = _resolve_indirect_string(reg_dn, package_full_name=full_name)
            display_name = manifest_name or reg_dn_resolved or _humanize_pfn(pfn) or task_id
            enabled = parse_uwp_startup_state(state_val)

            exe_exists = bool(exe_path and Path(exe_path).is_file())
            if not exe_exists:
                exe_path = ""
            if not publisher and exe_path:
                publisher, _desc = read_pe_version_info(exe_path)

            command = exe_path or (f"shell:AppsFolder\\{full_name}" if full_name else install_dir)
            impact = estimate_impact(exe_path, command, display_name)
            icon = icon_path or (exe_path if exe_exists else None)
            file_path = exe_path or manifest_file or install_dir

            items.append(
                StartupItem(
                    id=f"win:UWP:{pfn.lower()}:{task_id.lower()}",
                    name=display_name,
                    publisher=publisher,
                    command=command,
                    executable_path=exe_path,
                    source="UWP / Store",
                    enabled=enabled,
                    impact=impact,
                    icon=icon,
                    can_toggle=True,
                    entry_name=task_id,
                    scope="user",
                    registry_hive="HKCU",
                    approved_subkey="",
                    file_path=file_path,
                    uwp_subkey=f"{pfn}\\{task_id}",
                )
            )
        return items

    def _scan_windows_startup_folder(
        self,
        *,
        folder: Path,
        hive_name: str,
        scope: str,
        can_toggle: bool,
    ) -> list[StartupItem]:
        if not folder.is_dir():
            return []
        approved = self._read_approved_map(hive_name, "StartupFolder")
        items: list[StartupItem] = []

        try:
            entries = list(folder.iterdir())
        except (PermissionError, OSError):
            return []

        for entry in entries:
            if not entry.is_file() or _is_hidden_windows_file(entry):
                continue
            ext = entry.suffix.lower()
            if ext not in _SUPPORTED_STARTUP_EXTS:
                continue

            entry_name = entry.name
            icon: str | None = None
            if ext == ".lnk":
                target, args, lnk_icon = resolve_lnk_shortcut(entry)
                if target:
                    command = f'"{target}" {args}'.strip() if args else target
                    exe_path = target
                else:
                    command = str(entry)
                    exe_path = ""
                icon = lnk_icon or (exe_path if exe_path and Path(exe_path).is_file() else None)
            else:
                command = str(entry)
                exe_path = str(entry)
                icon = exe_path if ext == ".exe" else None

            publisher, file_desc = read_pe_version_info(exe_path)
            display_name = file_desc or entry.stem
            enabled = parse_startup_approved_bytes(approved.get(entry_name.lower()))
            impact = estimate_impact(exe_path, command, display_name)

            item_id = f"win:{hive_name}:StartupFolder:{entry_name.lower()}"
            items.append(
                StartupItem(
                    id=item_id,
                    name=display_name,
                    publisher=publisher,
                    command=command,
                    executable_path=exe_path,
                    source="Startup Folder",
                    enabled=enabled,
                    impact=impact,
                    icon=icon,
                    can_toggle=can_toggle,
                    entry_name=entry_name,
                    scope=scope,
                    registry_hive=hive_name,
                    approved_subkey="StartupFolder",
                    file_path=str(entry),
                )
            )
        return items

    def _scan_windows(self) -> list[StartupItem]:
        admin = is_windows_admin()
        items: list[StartupItem] = []

        items.extend(
            self._scan_windows_registry_key(
                hive_name="HKCU",
                run_subkey=WIN_RUN_SUBKEY,
                approved_subkey="Run",
                source_label="HKCU Run",
                scope="user",
                can_toggle=True,
                wow64_view=64,
            )
        )
        items.extend(
            self._scan_windows_registry_key(
                hive_name="HKCU",
                run_subkey=WIN_RUN32_SUBKEY,
                approved_subkey="Run32",
                source_label="HKCU Run",
                scope="user",
                can_toggle=True,
                wow64_view=64,
            )
        )
        items.extend(
            self._scan_windows_registry_key(
                hive_name="HKCU",
                run_subkey=WIN_RUN_SUBKEY,
                approved_subkey="Run",
                source_label="HKCU Run",
                scope="user",
                can_toggle=True,
                wow64_view=32,
            )
        )
        items.extend(
            self._scan_windows_registry_key(
                hive_name="HKLM",
                run_subkey=WIN_RUN_SUBKEY,
                approved_subkey="Run",
                source_label="HKLM Run",
                scope="machine",
                can_toggle=admin,
                wow64_view=64,
            )
        )
        items.extend(
            self._scan_windows_registry_key(
                hive_name="HKLM",
                run_subkey=WIN_RUN32_SUBKEY,
                approved_subkey="Run32",
                source_label="HKLM Run",
                scope="machine",
                can_toggle=admin,
                wow64_view=64,
            )
        )
        items.extend(
            self._scan_windows_registry_key(
                hive_name="HKLM",
                run_subkey=WIN_RUN_SUBKEY,
                approved_subkey="Run32",
                source_label="HKLM Run",
                scope="machine",
                can_toggle=admin,
                wow64_view=32,
            )
        )

        if self._user_startup_dir is not None:
            user_startup: Path | None = self._user_startup_dir
        else:
            appdata = os.environ.get("APPDATA", "").strip()
            user_startup = (
                Path(appdata) / r"Microsoft\Windows\Start Menu\Programs\Startup"
                if appdata
                else None
            )
        if user_startup is not None:
            items.extend(
                self._scan_windows_startup_folder(
                    folder=user_startup,
                    hive_name="HKCU",
                    scope="user",
                    can_toggle=True,
                )
            )

        if self._common_startup_dir is not None:
            common_startup: Path | None = self._common_startup_dir
        else:
            programdata = os.environ.get("PROGRAMDATA", r"C:\ProgramData").strip()
            common_startup = (
                Path(programdata) / r"Microsoft\Windows\Start Menu\Programs\Startup"
                if programdata
                else None
            )
        if common_startup is not None:
            items.extend(
                self._scan_windows_startup_folder(
                    folder=common_startup,
                    hive_name="HKLM",
                    scope="machine",
                    can_toggle=admin,
                )
            )
        items.extend(self._scan_windows_uwp_startup())
        return items

    def _set_enabled_windows(self, item: StartupItem, enabled: bool) -> ToggleResult:
        winreg = self._get_winreg()
        access = winreg.KEY_SET_VALUE | self._wow64_flag(64)

        if item.source == "UWP / Store" and item.uwp_subkey:
            hive = self._resolve_hive("HKCU")
            task_path = f"{WIN_APPMODEL_STARTUP_ROOT}\\{item.uwp_subkey}"
            reg_dword = getattr(winreg, "REG_DWORD", 4)
            new_state = 2 if enabled else 1
            try:
                with winreg.CreateKeyEx(hive, task_path, 0, access) as key:
                    winreg.SetValueEx(key, "State", 0, reg_dword, new_state)
            except PermissionError as exc:
                self._record_registry_error("set_uwp_state", "HKCU", task_path, exc)
                return ToggleResult(
                    success=False,
                    enabled=item.enabled,
                    message=f"UWP başlangıç durumu güncellenemedi (erişim reddedildi): {exc}",
                    requires_admin=True,
                    message_key="startup.msg.uwp_denied",
                    message_params={"error": str(exc)},
                )
            except OSError as exc:
                self._record_registry_error("set_uwp_state", "HKCU", task_path, exc)
                return ToggleResult(
                    success=False,
                    enabled=item.enabled,
                    message=f"UWP başlangıç durumu güncellenemedi: {exc}",
                    requires_admin=(getattr(exc, "winerror", None) == 5),
                    message_key="startup.msg.uwp_error",
                    message_params={"error": str(exc)},
                )

            item.enabled = enabled
            state_text = "etkinleştirildi" if enabled else "devre dışı bırakıldı"
            return ToggleResult(
                success=True,
                enabled=enabled,
                message=f"{item.name} {state_text}.",
                message_key="startup.msg.enabled" if enabled else "startup.msg.disabled",
                message_params={"name": item.name},
            )

        if not item.entry_name or not item.registry_hive or not item.approved_subkey:
            return ToggleResult(
                success=False,
                enabled=item.enabled,
                message="Geçersiz Windows başlangıç kaydı.",
                message_key="startup.msg.invalid_entry",
            )

        hive = self._resolve_hive(item.registry_hive)
        approved_path = f"{WIN_APPROVED_BASE}\\{item.approved_subkey}"
        payload = build_startup_approved_bytes(enabled)

        try:
            with winreg.CreateKeyEx(hive, approved_path, 0, access) as key:
                winreg.SetValueEx(key, item.entry_name, 0, winreg.REG_BINARY, payload)
        except PermissionError:
            return ToggleResult(
                success=False,
                enabled=item.enabled,
                message=(
                    "Bu başlangıç öğesi sistem genelindedir (HKLM) ve değiştirmek için "
                    "yönetici izni gerekir."
                ),
                requires_admin=True,
                message_key="startup.admin_required_hint",
            )
        except OSError as exc:
            if getattr(exc, "winerror", None) == 5:
                return ToggleResult(
                    success=False,
                    enabled=item.enabled,
                    message=(
                        "Bu başlangıç öğesi sistem genelindedir (HKLM) ve değiştirmek için "
                        "yönetici izni gerekir."
                    ),
                    requires_admin=True,
                    message_key="startup.admin_required_hint",
                )
            return ToggleResult(
                success=False,
                enabled=item.enabled,
                message=f"Başlangıç durumu güncellenemedi: {exc}",
                message_key="startup.msg.update_error",
                message_params={"error": str(exc)},
            )

        item.enabled = enabled
        state_text = "etkinleştirildi" if enabled else "devre dışı bırakıldı"
        return ToggleResult(
            success=True,
            enabled=enabled,
            message=f"{item.name} {state_text}.",
            message_key="startup.msg.enabled" if enabled else "startup.msg.disabled",
            message_params={"name": item.name},
        )

    # --- Linux (XDG Autostart) ---
    def _scan_linux(self) -> list[StartupItem]:
        desktop_files: dict[str, tuple[Path, str]] = {}

        # Sistem dizinleri önce taranır; kullanıcı dizinindeki aynı dosya adı geçersiz kılar
        for sys_dir in self._system_autostart_dirs:
            if not sys_dir.is_dir():
                continue
            try:
                for path in sorted(sys_dir.glob("*.desktop")):
                    if path.is_file():
                        desktop_files[path.name] = (path, "machine")
            except (PermissionError, OSError):
                continue

        if self._user_autostart_dir.is_dir():
            try:
                for path in sorted(self._user_autostart_dir.glob("*.desktop")):
                    if path.is_file():
                        desktop_files[path.name] = (path, "user")
            except (PermissionError, OSError):
                pass

        items: list[StartupItem] = []
        for filename, (path, scope) in desktop_files.items():
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except (PermissionError, OSError):
                continue

            entry = parse_desktop_entry(text)
            if not entry:
                continue

            command = entry.get("Exec", "").strip()
            name = entry.get("Name", "").strip() or path.stem
            icon = entry.get("Icon", "").strip() or None
            publisher = (
                entry.get("X-Publisher", "").strip()
                or entry.get("X-Vendor", "").strip()
                or ""
            )

            hidden = entry.get("Hidden", "false").strip().lower() == "true"
            gnome_enabled = entry.get("X-GNOME-Autostart-enabled", "true").strip().lower() != "false"
            enabled = (not hidden) and gnome_enabled

            exe_path = extract_executable_path(command, os_name="Linux")
            impact = estimate_impact(exe_path, command, name)

            items.append(
                StartupItem(
                    id=f"xdg:{filename.lower()}",
                    name=name,
                    publisher=publisher,
                    command=command,
                    executable_path=exe_path,
                    source="XDG Autostart",
                    enabled=enabled,
                    impact=impact,
                    icon=icon,
                    can_toggle=True,
                    entry_name=filename,
                    scope=scope,
                    file_path=str(path),
                )
            )
        return items

    def _set_enabled_linux(self, item: StartupItem, enabled: bool) -> ToggleResult:
        if not item.entry_name:
            return ToggleResult(
                success=False,
                enabled=item.enabled,
                message="Geçersiz XDG Autostart kaydı.",
                message_key="startup.msg.invalid_xdg",
            )

        target_path = self._user_autostart_dir / item.entry_name
        source_path = target_path if target_path.is_file() else (Path(item.file_path) if item.file_path else None)

        base_text = ""
        if source_path is not None and source_path.is_file():
            try:
                base_text = source_path.read_text(encoding="utf-8", errors="replace")
            except (PermissionError, OSError) as exc:
                return ToggleResult(
                    success=False,
                    enabled=item.enabled,
                    message=f"Masaüstü dosyası okunamadı: {exc}",
                    message_key="startup.msg.read_error",
                    message_params={"error": str(exc)},
                )
        else:
            lines = ["[Desktop Entry]", "Type=Application", f"Name={item.name}"]
            if item.command:
                lines.append(f"Exec={item.command}")
            if item.icon:
                lines.append(f"Icon={item.icon}")
            base_text = "\n".join(lines) + "\n"

        updated_text = update_desktop_entry_flags(base_text, enabled)
        try:
            self._user_autostart_dir.mkdir(parents=True, exist_ok=True)
            tmp_path = target_path.with_suffix(target_path.suffix + ".tmp")
            tmp_path.write_text(updated_text, encoding="utf-8")
            os.replace(tmp_path, target_path)
        except (PermissionError, OSError) as exc:
            return ToggleResult(
                success=False,
                enabled=item.enabled,
                message=f"Başlangıç dosyası yazılamadı: {exc}",
                message_key="startup.msg.write_error",
                message_params={"error": str(exc)},
            )

        item.enabled = enabled
        item.scope = "user"
        item.file_path = str(target_path)
        state_text = "etkinleştirildi" if enabled else "devre dışı bırakıldı"
        return ToggleResult(
            success=True,
            enabled=enabled,
            message=f"{item.name} {state_text}.",
            message_key="startup.msg.enabled" if enabled else "startup.msg.disabled",
            message_params={"name": item.name},
        )
