"""`core/startup_manager.py` için çapraz platformlu birim ve doğrulama testleri."""

from __future__ import annotations

import platform
import struct
from pathlib import Path

from core.startup_manager import (
    VALID_IMPACTS,
    VALID_SOURCES,
    StartupItem,
    StartupManager,
    WIN_APPMODEL_PACKAGES_ROOT,
    WIN_APPMODEL_STARTUP_ROOT,
    WIN_APPROVED_BASE,
    WIN_RUN32_SUBKEY,
    WIN_RUN_SUBKEY,
    build_startup_approved_bytes,
    estimate_impact,
    extract_executable_path,
    parse_desktop_entry,
    parse_startup_approved_bytes,
    parse_uwp_startup_state,
    resolve_lnk_shortcut,
    update_desktop_entry_flags,
)


def test_startup_approved_bytes_roundtrip() -> None:
    assert parse_startup_approved_bytes(None) is True
    assert parse_startup_approved_bytes(b"") is True
    assert parse_startup_approved_bytes(b"\x02" + b"\x00" * 11) is True
    assert parse_startup_approved_bytes(b"\x06" + b"\x00" * 11) is True
    assert parse_startup_approved_bytes(b"\x03" + b"\x00" * 11) is False
    assert parse_startup_approved_bytes(b"\x07" + b"\x00" * 11) is False

    enabled_bytes = build_startup_approved_bytes(True)
    assert len(enabled_bytes) == 12
    assert enabled_bytes[0] == 0x02
    assert parse_startup_approved_bytes(enabled_bytes) is True

    disabled_bytes = build_startup_approved_bytes(False, timestamp_utc=1_700_000_000.0)
    assert len(disabled_bytes) == 12
    flag, filetime = struct.unpack("<IQ", disabled_bytes)
    assert flag == 0x03
    assert filetime > 0
    assert parse_startup_approved_bytes(disabled_bytes) is False


def test_extract_executable_path_windows_and_linux() -> None:
    win_quoted = '"C:\\Program Files\\My App\\app.exe" --minimized'
    assert extract_executable_path(win_quoted, os_name="Windows") == r"C:\Program Files\My App\app.exe"

    win_unquoted = r"C:\Tools\MyHelper.exe /silent"
    assert extract_executable_path(win_unquoted, os_name="Windows") == r"C:\Tools\MyHelper.exe"

    linux_exec = '/usr/bin/my-app --tray %U'
    assert extract_executable_path(linux_exec, os_name="Linux") == "/usr/bin/my-app"

    linux_quoted = '"/opt/My App/launcher" --hidden %f'
    assert extract_executable_path(linux_quoted, os_name="Linux") == "/opt/My App/launcher"


def test_estimate_impact_levels(tmp_path: Path) -> None:
    assert estimate_impact("") == "none"
    assert estimate_impact(str(tmp_path / "missing.exe")) == "none"

    small_exe = tmp_path / "tiny_util.exe"
    small_exe.write_bytes(b"\x00" * 1024)
    assert estimate_impact(str(small_exe), str(small_exe), "TinyUtil") == "low"

    medium_exe = tmp_path / "helper_tool.exe"
    medium_exe.write_bytes(b"\x00" * 1024)
    assert estimate_impact(str(medium_exe), str(medium_exe), "Sync Helper") == "medium"

    heavy_exe = tmp_path / "Discord.exe"
    heavy_exe.write_bytes(b"\x00" * 1024)
    assert estimate_impact(str(heavy_exe), str(heavy_exe), "Discord") == "high"

    electron_dir = tmp_path / "electron_app"
    electron_dir.mkdir()
    el_exe = electron_dir / "custom.exe"
    el_exe.write_bytes(b"\x00" * 1024)
    (electron_dir / "resources.pak").write_bytes(b"\x00" * 16)
    assert estimate_impact(str(el_exe), str(el_exe), "CustomApp") == "high"


class _FakeKey:
    def __init__(self, store: dict[tuple[str, str], dict[str, tuple[object, int]]], key: tuple[str, str]) -> None:
        self._store = store
        self._key = key

    def __enter__(self) -> _FakeKey:
        return self

    def __exit__(self, *_args) -> None:
        return None


class _FakeWinReg:
    HKEY_CURRENT_USER = "HKCU"
    HKEY_LOCAL_MACHINE = "HKLM"
    KEY_READ = 1
    KEY_SET_VALUE = 2
    KEY_WOW64_64KEY = 0x0100
    KEY_WOW64_32KEY = 0x0200
    REG_SZ = 1
    REG_BINARY = 3
    REG_DWORD = 4

    def __init__(
        self,
        store: dict[tuple[str, str], dict[str, tuple[object, int]]],
        *,
        deny_hklm_write: bool = True,
        deny_paths: set[tuple[str, str]] | None = None,
    ) -> None:
        self.store = store
        self.deny_hklm_write = deny_hklm_write
        self.deny_paths = deny_paths or set()

    def OpenKey(self, hive: str, subkey: str, _reserved: int = 0, _access: int = 0) -> _FakeKey:
        if (hive, subkey) in self.deny_paths:
            raise PermissionError(f"Access denied: {hive}\\{subkey}")
        if (hive, subkey) not in self.store:
            # Üst anahtarın alt anahtarları varsa sanal klasör gibi açmaya izin ver
            prefix = subkey.rstrip("\\") + "\\"
            has_child = any(h == hive and k.startswith(prefix) for h, k in self.store)
            if not has_child:
                raise FileNotFoundError(subkey)
            self.store.setdefault((hive, subkey), {})
        return _FakeKey(self.store, (hive, subkey))

    def CreateKeyEx(self, hive: str, subkey: str, _reserved: int = 0, _access: int = 0) -> _FakeKey:
        if self.deny_hklm_write and hive == self.HKEY_LOCAL_MACHINE:
            raise PermissionError("Access denied")
        if (hive, subkey) in self.deny_paths:
            raise PermissionError(f"Access denied: {hive}\\{subkey}")
        self.store.setdefault((hive, subkey), {})
        return _FakeKey(self.store, (hive, subkey))

    def EnumKey(self, key: _FakeKey, index: int) -> str:
        hive, parent = key._key
        prefix = parent.rstrip("\\") + "\\"
        children: list[str] = []
        seen: set[str] = set()
        for h, sk in self.store:
            if h != hive or not sk.startswith(prefix):
                continue
            rest = sk[len(prefix) :]
            child = rest.split("\\", 1)[0]
            if child and child not in seen:
                seen.add(child)
                children.append(child)
        if index >= len(children):
            raise OSError("No more data")
        return children[index]

    def QueryValueEx(self, key: _FakeKey, value_name: str) -> tuple[object, int]:
        bucket = self.store.get(key._key, {})
        if value_name not in bucket:
            raise FileNotFoundError(value_name)
        return bucket[value_name]

    def EnumValue(self, key: _FakeKey, index: int) -> tuple[str, object, int]:
        items = list(self.store[key._key].items())
        if index >= len(items):
            raise OSError("No more data")
        name, (val, vtype) = items[index]
        return (name, val, vtype)

    def SetValueEx(self, key: _FakeKey, value_name: str, _reserved: int, vtype: int, value: object) -> None:
        self.store[key._key][value_name] = (value, vtype)


def test_windows_registry_scan_and_toggle_without_delete(tmp_path: Path, monkeypatch) -> None:
    user_exe = tmp_path / "MyUserApp.exe"
    user_exe.write_bytes(b"\x00" * 1024)
    sys_exe = tmp_path / "SysAgent.exe"
    sys_exe.write_bytes(b"\x00" * 1024)
    wow_exe = tmp_path / "Legacy32.exe"
    wow_exe.write_bytes(b"\x00" * 1024)

    store: dict[tuple[str, str], dict[str, tuple[object, int]]] = {
        ("HKCU", WIN_RUN_SUBKEY): {
            "MyUserApp": (f'"{user_exe}" --silent', _FakeWinReg.REG_SZ),
        },
        ("HKLM", WIN_RUN_SUBKEY): {
            "SysAgent": (str(sys_exe), _FakeWinReg.REG_SZ),
        },
        ("HKLM", WIN_RUN32_SUBKEY): {
            "Legacy32": (str(wow_exe), _FakeWinReg.REG_SZ),
        },
        ("HKCU", f"{WIN_APPROVED_BASE}\\Run"): {
            "MyUserApp": (build_startup_approved_bytes(True), _FakeWinReg.REG_BINARY),
        },
        ("HKLM", f"{WIN_APPROVED_BASE}\\Run"): {
            "SysAgent": (build_startup_approved_bytes(False, 1_700_000_000.0), _FakeWinReg.REG_BINARY),
        },
    }
    fake_reg = _FakeWinReg(store, deny_hklm_write=True)
    monkeypatch.setattr("core.startup_manager.read_pe_version_info", lambda _p: ("Mock Corp", ""))

    mgr = StartupManager(
        os_name="Windows",
        user_startup_dir=tmp_path / "user_startup",
        common_startup_dir=tmp_path / "common_startup",
        winreg_module=fake_reg,
    )
    items = mgr.list_startup_items()
    by_entry = {it.entry_name: it for it in items}

    assert "MyUserApp" in by_entry
    assert "SysAgent" in by_entry
    assert "Legacy32" in by_entry

    hkcu_item = by_entry["MyUserApp"]
    assert hkcu_item.source == "HKCU Run"
    assert hkcu_item.publisher == "Mock Corp"
    assert hkcu_item.enabled is True

    hklm_item = by_entry["SysAgent"]
    assert hklm_item.source == "HKLM Run"
    assert hklm_item.enabled is False

    # HKCU devre dışı bırakma: 12 byte 0x03 yazmalı, Run kaydı silinmemeli!
    res = mgr.set_enabled(hkcu_item, False)
    assert res.success is True
    assert hkcu_item.enabled is False
    assert "MyUserApp" in store[("HKCU", WIN_RUN_SUBKEY)]
    written_bytes, written_type = store[("HKCU", f"{WIN_APPROVED_BASE}\\Run")]["MyUserApp"]
    assert written_type == _FakeWinReg.REG_BINARY
    assert len(written_bytes) == 12
    assert written_bytes[0] == 0x03

    # HKLM yetki hatası anlamlı Türkçe mesaj ve requires_admin=True dönmeli
    admin_res = mgr.set_enabled(hklm_item, True)
    assert admin_res.success is False
    assert admin_res.requires_admin is True
    assert hklm_item.enabled is False
    assert "yönetici" in admin_res.message.lower()


def test_linux_xdg_autostart_override_and_toggle(tmp_path: Path) -> None:
    sys_dir = tmp_path / "sys_autostart"
    usr_dir = tmp_path / "usr_autostart"
    sys_dir.mkdir()
    usr_dir.mkdir()

    sys_file = sys_dir / "pulse.desktop"
    sys_file.write_text(
        "# System entry\n"
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Pulse Service\n"
        "Exec=/usr/bin/pulse --start %U\n"
        "Icon=pulse\n"
        "X-GNOME-Autostart-enabled=true\n"
        "\n"
        "[Desktop Action Extra]\n"
        "Name=Info\n",
        encoding="utf-8",
    )

    override_file = usr_dir / "discord.desktop"
    override_file.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Discord User\n"
        "Exec=/usr/bin/discord --start-minimized\n"
        "Hidden=true\n",
        encoding="utf-8",
    )
    (sys_dir / "discord.desktop").write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Discord System\n"
        "Exec=/usr/bin/discord\n",
        encoding="utf-8",
    )

    mgr = StartupManager(
        os_name="Linux",
        user_autostart_dir=usr_dir,
        system_autostart_dirs=[sys_dir],
    )
    items = mgr.list_startup_items()
    by_entry = {it.entry_name: it for it in items}

    assert set(by_entry.keys()) == {"pulse.desktop", "discord.desktop"}
    assert by_entry["discord.desktop"].name == "Discord User"
    assert by_entry["discord.desktop"].enabled is False
    assert by_entry["pulse.desktop"].enabled is True

    # Sistem öğesini devre dışı bırak -> kullanıcı override dosyası oluşmalı, sistem dosyası silinmemeli
    res = mgr.set_enabled(by_entry["pulse.desktop"], False)
    assert res.success is True
    assert sys_file.is_file()
    user_pulse = usr_dir / "pulse.desktop"
    assert user_pulse.is_file()
    parsed = parse_desktop_entry(user_pulse.read_text(encoding="utf-8"))
    assert parsed["Name"] == "Pulse Service"
    assert parsed["Hidden"] == "true"
    assert parsed["X-GNOME-Autostart-enabled"] == "false"
    assert "[Desktop Action Extra]" in user_pulse.read_text(encoding="utf-8")

    # Tekrar etkinleştir -> dosya silinmeden güncellenmeli
    res2 = mgr.set_enabled(by_entry["pulse.desktop"], True)
    assert res2.success is True
    assert user_pulse.is_file()
    parsed2 = parse_desktop_entry(user_pulse.read_text(encoding="utf-8"))
    assert parsed2["Hidden"] == "false"
    assert parsed2["X-GNOME-Autostart-enabled"] == "true"

    # update_desktop_entry_flags yorum koruma kontrolü
    updated = update_desktop_entry_flags("# Keep me\n[Desktop Entry]\nName=Demo\n", False)
    assert "# Keep me" in updated
    assert "Hidden=true" in updated
    assert "X-GNOME-Autostart-enabled=false" in updated


def _build_synthetic_lnk(target: str, args: str = "", icon: str = "") -> bytes:
    """Minimal geçerli MS-SHLLINK ikili `.lnk` dosyası üretir."""
    flags = 0x02 | 0x80  # HasLinkInfo | IsUnicode
    if args:
        flags |= 0x20  # HasArguments
    if icon:
        flags |= 0x40  # HasIconLocation

    header = bytearray(0x4C)
    struct.pack_into("<I", header, 0, 0x4C)
    struct.pack_into("<I", header, 20, flags)

    target_bytes = target.encode("mbcs") + b"\x00"
    suffix_bytes = b"\x00"
    info_hdr_size = 0x1C
    local_base_off = info_hdr_size
    common_suffix_off = local_base_off + len(target_bytes)
    info_size = common_suffix_off + len(suffix_bytes)

    link_info = (
        struct.pack("<IIIIIII", info_size, info_hdr_size, 0x01, 0, local_base_off, 0, common_suffix_off)
        + target_bytes
        + suffix_bytes
    )

    def _pack_u16(text: str) -> bytes:
        return struct.pack("<H", len(text)) + text.encode("utf-16-le")

    string_data = bytearray()
    if args:
        string_data += _pack_u16(args)
    if icon:
        string_data += _pack_u16(icon)
    return bytes(header) + link_info + bytes(string_data)


def test_resolve_lnk_binary_shortcut(tmp_path: Path, monkeypatch) -> None:
    exe_file = tmp_path / "DemoTool.exe"
    exe_file.write_bytes(b"\x00" * 1024)
    startup_dir = tmp_path / "user_startup"
    startup_dir.mkdir()
    lnk_file = startup_dir / "DemoTool.lnk"
    lnk_file.write_bytes(_build_synthetic_lnk(str(exe_file), "--background", f"{exe_file},0"))

    target, args, icon = resolve_lnk_shortcut(lnk_file)
    assert target == str(exe_file)
    assert args == "--background"
    assert icon == str(exe_file)

    fake_reg = _FakeWinReg({}, deny_hklm_write=True)
    monkeypatch.setattr("core.startup_manager.read_pe_version_info", lambda _p: ("Demo Vendor", "Demo Tool"))
    mgr = StartupManager(
        os_name="Windows",
        user_startup_dir=startup_dir,
        common_startup_dir=tmp_path / "empty_common",
        winreg_module=fake_reg,
    )
    items = mgr.list_startup_items()
    assert len(items) == 1
    item = items[0]
    assert item.name == "Demo Tool"
    assert item.publisher == "Demo Vendor"
    assert item.source == "Startup Folder"
    assert item.executable_path == str(exe_file)
    assert item.command == f'"{exe_file}" --background'
    assert item.icon == str(exe_file)
    assert item.enabled is True


def test_live_os_startup_scan_contract() -> None:
    mgr = StartupManager()
    items = mgr.list_startup_items()
    assert isinstance(items, list)
    for item in items:
        assert isinstance(item, StartupItem)
        assert item.id
        assert item.name
        assert item.source in VALID_SOURCES
        assert item.impact in VALID_IMPACTS
        assert isinstance(item.enabled, bool)
        assert isinstance(item.can_toggle, bool)

    if platform.system() == "Windows":
        assert all(it.source != "XDG Autostart" for it in items)
    elif platform.system() == "Linux":
        assert all(it.source == "XDG Autostart" for it in items)


class _MockStartupService:
    def __init__(self, items: list[StartupItem], *, deny_hklm: bool = True) -> None:
        self._items = items
        self._deny_hklm = deny_hklm
        self.toggle_calls: list[tuple[str, bool]] = []

    def list_startup_items(self) -> list[StartupItem]:
        return list(self._items)

    def set_enabled(self, item: StartupItem, enabled: bool):
        from core.startup_manager import ToggleResult

        self.toggle_calls.append((item.id, enabled))
        if self._deny_hklm and item.registry_hive == "HKLM":
            return ToggleResult(
                success=False,
                enabled=item.enabled,
                message="Yönetici izni gerekir.",
                requires_admin=True,
            )
        item.enabled = enabled
        return ToggleResult(success=True, enabled=enabled, message=f"{item.name} güncellendi.")


def test_startup_view_table_search_sort_context_menu_and_theme(tmp_path: Path) -> None:
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from services.localization_service import LocalizationManager
    from services.settings_service import DEFAULT_SETTINGS_FILE, SettingsManager
    from ui.main_window import MainWindow
    from ui.theme.tokens import DARK_TOKENS, LIGHT_TOKENS
    from ui.views.startup_view import ITEM_ROLE, StartupAppsView, open_file_location

    app = QApplication.instance() or QApplication([])

    exe_alpha = tmp_path / "AlphaApp.exe"
    exe_alpha.write_bytes(b"\x00" * 256)
    exe_beta = tmp_path / "BetaSync.exe"
    exe_beta.write_bytes(b"\x00" * 256)

    mock_items = [
        StartupItem(
            id="win:HKCU:Run:alpha",
            name="Alpha Launcher",
            publisher="Acme Corp",
            command=f'"{exe_alpha}" --tray',
            executable_path=str(exe_alpha),
            source="HKCU Run",
            enabled=True,
            impact="high",
            entry_name="Alpha",
            registry_hive="HKCU",
            approved_subkey="Run",
        ),
        StartupItem(
            id="win:HKCU:Run:beta",
            name="Beta Helper",
            publisher="Contoso",
            command=f'"{exe_beta}" --silent-mode',
            executable_path=str(exe_beta),
            source="HKCU Run",
            enabled=False,
            impact="low",
            entry_name="Beta",
            registry_hive="HKCU",
            approved_subkey="Run",
        ),
        StartupItem(
            id="win:HKLM:Run:gamma",
            name="Gamma Guard",
            publisher="",
            command=r"C:\Missing\gamma.exe",
            executable_path=r"C:\Missing\gamma.exe",
            source="HKLM Run",
            enabled=True,
            impact="medium",
            entry_name="Gamma",
            registry_hive="HKLM",
            approved_subkey="Run",
            can_toggle=False,
        ),
    ]

    mock_svc = _MockStartupService(mock_items)
    launched_cmds: list[list[str]] = []

    loc = LocalizationManager(initial_language="tr")
    view = StartupAppsView(
        startup_manager=mock_svc,  # type: ignore[arg-type]
        localization=loc,
        file_launcher=launched_cmds.append,
    )
    view.show()
    assert view.wait_for_scan(3000) is True
    app.processEvents()

    # 1. Başlangıçta seçim yok -> seçim gerektiren butonlar pasif
    assert view.table.rowCount() == 3
    assert view.toggle_btn.isEnabled() is False
    assert view.open_location_btn.isEnabled() is False
    assert view.refresh_btn.isEnabled() is True
    assert view.table.verticalHeader().defaultSectionSize() == 30

    # 2. Etkin satır seçimi -> "Devre Dışı Bırak" ve "Dosya Konumunu Aç" aktif
    alpha_row = view._find_row_by_id("win:HKCU:Run:alpha")
    view.table.selectRow(alpha_row)
    app.processEvents()
    assert view.toggle_btn.isEnabled() is True
    assert view.toggle_btn.text() == "Devre Dışı Bırak"
    assert view.open_location_btn.isEnabled() is True

    # Sağ tık bağlam menüsü aynı eylemleri içermeli
    menu = view.build_context_menu(view.selected_item())
    action_texts = [a.text() for a in menu.actions() if not a.isSeparator()]
    assert action_texts == ["Devre Dışı Bırak", "Dosya Konumunu Aç", "Yenile"]
    assert all(a.isEnabled() for a in menu.actions() if not a.isSeparator())

    # Toggling Alpha -> Devre dışı olmalı ve buton metni "Etkinleştir"e dönmeli
    view.toggle_selected_item()
    assert view.selected_item().enabled is False
    assert view.toggle_btn.text() == "Etkinleştir"

    # Dosya konumunu aç -> launcher'a explorer /select, <exe> geçmeli
    assert view.open_selected_location() is True
    if platform.system() == "Windows":
        assert launched_cmds[-1] == ["explorer", "/select,", str(exe_alpha)]

    # HKLM satırı -> yönetici uyarısı ve dosya yokken open_location_btn pasif
    gamma_row = view._find_row_by_id("win:HKLM:Run:gamma")
    view.table.selectRow(gamma_row)
    assert view.open_location_btn.isEnabled() is False
    view.toggle_selected_item()
    assert "yönetici" in view.status_label.text().lower()

    # 3. Mantıksal sıralama: Başlangıç Etkisi (Azalan: Yüksek -> Orta -> Düşük)
    view.table.sortItems(StartupAppsView.COL_IMPACT, Qt.SortOrder.DescendingOrder)
    ordered_impacts = [
        view.table.item(r, StartupAppsView.COL_NAME).data(ITEM_ROLE).impact
        for r in range(view.table.rowCount())
    ]
    assert ordered_impacts == ["high", "medium", "low"]

    # 4. Arama filtresi: Ad, Yayımcı ve Komut içinde arama
    view.set_filter_text("contoso")
    visible = [
        view.table.item(r, StartupAppsView.COL_NAME).data(ITEM_ROLE).id
        for r in range(view.table.rowCount())
        if not view.table.isRowHidden(r)
    ]
    assert visible == ["win:HKCU:Run:beta"]

    view.set_filter_text("--silent-mode")
    visible_cmd = [
        view.table.item(r, StartupAppsView.COL_NAME).data(ITEM_ROLE).id
        for r in range(view.table.rowCount())
        if not view.table.isRowHidden(r)
    ]
    assert visible_cmd == ["win:HKCU:Run:beta"]
    view.set_filter_text("")

    # 5. Lokalizasyon (TR <-> EN) ve Tema (Dark / Light)
    loc.set_language("en")
    view.retranslate_ui(loc)
    assert view.title_label.text() == "Startup Apps"
    assert view.open_location_btn.text() == "Open File Location"
    assert view.refresh_btn.text() == "Refresh"
    assert view.table.horizontalHeaderItem(StartupAppsView.COL_IMPACT).text() == "Startup Impact"

    view.apply_theme(LIGHT_TOKENS)
    view.apply_theme(DARK_TOKENS)
    view.close()
    view.deleteLater()

    # 6. MainWindow entegrasyonu ve bağlamsal arama kutusu
    # İlk sekme "processes" iken startup taraması tembel olarak ertelenmeli
    lazy_calls = {"count": 0}
    class _CountingStartupService(_MockStartupService):
        def list_startup_items(self) -> list[StartupItem]:
            lazy_calls["count"] += 1
            return super().list_startup_items()

    lazy_svc = _CountingStartupService(mock_items)
    settings_path_lazy = tmp_path / "settings_lazy.json"
    mgr_lazy = SettingsManager(DEFAULT_SETTINGS_FILE, settings_path_lazy)
    win_lazy = MainWindow(
        settings_manager=mgr_lazy,
        localization=LocalizationManager(initial_language="tr"),
        initial_tab="processes",
        startup_manager=lazy_svc,  # type: ignore[arg-type]
    )
    app.processEvents()
    assert lazy_calls["count"] == 0
    win_lazy.close()
    win_lazy.deleteLater()

    settings_path = tmp_path / "settings.json"
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, settings_path)
    win = MainWindow(
        settings_manager=mgr,
        localization=LocalizationManager(initial_language="tr"),
        initial_tab="startup",
        startup_manager=_MockStartupService(mock_items),  # type: ignore[arg-type]
    )
    win.show()
    assert win.startup_view.wait_for_scan(3000) is True
    app.processEvents()
    assert win.title_bar.is_search_visible() is True
    win.title_bar.search_box.line_edit.setText("acme")
    app.processEvents()
    visible_main = [
        win.startup_view.table.item(r, StartupAppsView.COL_NAME).data(ITEM_ROLE).id
        for r in range(win.startup_view.table.rowCount())
        if not win.startup_view.table.isRowHidden(r)
    ]
    assert visible_main == ["win:HKCU:Run:alpha"]
    win.close()
    win.deleteLater()

    # Windows open_file_location doğrudan test
    direct_cmds: list[list[str]] = []
    ok, _ = open_file_location(str(exe_beta), os_name="Windows", launcher=direct_cmds.append)
    assert ok is True
    assert direct_cmds == [["explorer", "/select,", str(exe_beta)]]


def test_uwp_startup_scan_manifest_and_toggle(tmp_path: Path) -> None:
    assert parse_uwp_startup_state(2) is True
    assert parse_uwp_startup_state(5) is True
    assert parse_uwp_startup_state(0) is False
    assert parse_uwp_startup_state(1) is False
    assert parse_uwp_startup_state(4) is False
    assert parse_uwp_startup_state(None) is False

    pkg_dir = tmp_path / "pkg_demo"
    assets_dir = pkg_dir / "Assets"
    assets_dir.mkdir(parents=True)
    exe_file = pkg_dir / "DemoUwp.exe"
    exe_file.write_bytes(b"\x00" * 1024)
    logo_file = assets_dir / "Square44x44Logo.png"
    logo_file.write_bytes(b"\x89PNG\r\n\x1a\n")
    (pkg_dir / "AppxManifest.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>'
        '<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10" '
        'xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10" '
        'xmlns:desktop="http://schemas.microsoft.com/appx/manifest/desktop/windows10">'
        "<Properties>"
        "<DisplayName>Demo UWP App</DisplayName>"
        "<PublisherDisplayName>Demo Publisher</PublisherDisplayName>"
        "<Logo>Assets\\Square44x44Logo.png</Logo>"
        "</Properties>"
        "<Applications>"
        '<Application Id="App" Executable="DemoUwp.exe">'
        '<uap:VisualElements DisplayName="Demo UWP App" Square44x44Logo="Assets\\Square44x44Logo.png" />'
        "<Extensions>"
        '<desktop:Extension Category="windows.startupTask">'
        '<desktop:StartupTask TaskId="DemoStartupTask" Enabled="true" DisplayName="Demo UWP Startup" />'
        "</desktop:Extension>"
        "</Extensions>"
        "</Application>"
        "</Applications>"
        "</Package>",
        encoding="utf-8",
    )

    pfn_enabled = "DemoPublisher.DemoUwp_1234567890abc"
    pfn_disabled = "DemoPublisher.OffApp_abcdef1234567"
    store: dict[tuple[str, str], dict[str, tuple[object, int]]] = {
        ("HKCU", f"{WIN_APPMODEL_STARTUP_ROOT}\\{pfn_enabled}\\DemoStartupTask"): {
            "State": (2, _FakeWinReg.REG_DWORD),
        },
        ("HKCU", f"{WIN_APPMODEL_STARTUP_ROOT}\\{pfn_enabled}\\Schemas"): {},
        ("HKCU", f"{WIN_APPMODEL_STARTUP_ROOT}\\{pfn_disabled}\\OffTask"): {
            "State": (1, _FakeWinReg.REG_DWORD),
        },
        (
            "HKCU",
            f"{WIN_APPMODEL_PACKAGES_ROOT}\\DemoPublisher.DemoUwp_1.0.0.0_x64__1234567890abc",
        ): {
            "PackageRootFolder": (str(pkg_dir), _FakeWinReg.REG_SZ),
            "DisplayName": ("Demo UWP App", _FakeWinReg.REG_SZ),
        },
    }
    fake_reg = _FakeWinReg(store)
    mgr = StartupManager(
        os_name="Windows",
        user_startup_dir=tmp_path / "empty_user",
        common_startup_dir=tmp_path / "empty_common",
        winreg_module=fake_reg,
    )
    items = mgr.list_startup_items()
    by_entry = {it.entry_name: it for it in items}

    assert "Schemas" not in by_entry
    assert set(by_entry.keys()) == {"DemoStartupTask", "OffTask"}

    enabled_item = by_entry["DemoStartupTask"]
    assert enabled_item.source == "UWP / Store"
    assert enabled_item.name == "Demo UWP Startup"
    assert enabled_item.publisher == "Demo Publisher"
    assert enabled_item.executable_path == str(exe_file)
    assert enabled_item.icon == str(logo_file)
    assert enabled_item.enabled is True
    assert enabled_item.can_toggle is True

    off_item = by_entry["OffTask"]
    assert off_item.source == "UWP / Store"
    assert off_item.enabled is False

    # Etkin -> Devre dışı (State = 1)
    res_off = mgr.set_enabled(enabled_item, False)
    assert res_off.success is True
    assert enabled_item.enabled is False
    state_val, state_type = store[
        ("HKCU", f"{WIN_APPMODEL_STARTUP_ROOT}\\{pfn_enabled}\\DemoStartupTask")
    ]["State"]
    assert state_type == _FakeWinReg.REG_DWORD
    assert state_val == 1

    # Devre dışı -> Etkin (State = 2)
    res_on = mgr.set_enabled(off_item, True)
    assert res_on.success is True
    assert off_item.enabled is True
    state_val2, _ = store[
        ("HKCU", f"{WIN_APPMODEL_STARTUP_ROOT}\\{pfn_disabled}\\OffTask")
    ]["State"]
    assert state_val2 == 2


def test_hkcu_wow6432_and_permission_error_logging(tmp_path: Path, monkeypatch, caplog) -> None:
    import logging

    exe32 = tmp_path / "UserLegacy32.exe"
    exe32.write_bytes(b"\x00" * 1024)
    store: dict[tuple[str, str], dict[str, tuple[object, int]]] = {
        ("HKCU", WIN_RUN32_SUBKEY): {
            "UserLegacy32": (str(exe32), _FakeWinReg.REG_SZ),
        },
        ("HKCU", f"{WIN_APPROVED_BASE}\\Run32"): {
            "UserLegacy32": (build_startup_approved_bytes(False, 1_700_000_000.0), _FakeWinReg.REG_BINARY),
        },
    }
    fake_reg = _FakeWinReg(
        store,
        deny_paths={("HKCU", WIN_APPMODEL_STARTUP_ROOT)},
    )
    monkeypatch.setattr("core.startup_manager.read_pe_version_info", lambda _p: ("Legacy Co", ""))

    mgr = StartupManager(
        os_name="Windows",
        user_startup_dir=tmp_path / "empty_user",
        common_startup_dir=tmp_path / "empty_common",
        winreg_module=fake_reg,
    )
    with caplog.at_level(logging.WARNING, logger="core.startup_manager"):
        items = mgr.list_startup_items()

    by_entry = {it.entry_name: it for it in items}
    assert "UserLegacy32" in by_entry
    legacy = by_entry["UserLegacy32"]
    assert legacy.source == "HKCU Run"
    assert legacy.approved_subkey == "Run32"
    assert legacy.enabled is False
    assert legacy.publisher == "Legacy Co"

    assert any("AppModel\\SystemAppData" in msg for msg in mgr.last_scan_warnings)
    assert any("AppModel\\SystemAppData" in rec.message for rec in caplog.records)
