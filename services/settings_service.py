"""Merkezi yerel JSON ayar yönetimi servisi (`SettingsManager`).

Tekil, düz bir yapılandırma şemasıyla `config/settings.json` dosyasını atomik
olarak yönetir, eski profil/Aero anahtarlarını otomatik temizler ve
`system_auto` vurgu rengi seçildiğinde işletim sisteminin güncel rengini
önbelleksiz yeniden okur.
"""

from __future__ import annotations

import copy
import json
import os
import platform
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from core.paths import get_default_settings_path, get_user_settings_path
from ui.theme.platform_effects import VALID_ACCENT_SOURCES, resolve_accent_color

DEFAULT_SETTINGS_FILE = get_default_settings_path()
USER_SETTINGS_FILE = get_user_settings_path()

VALID_TABS = ("processes", "performance", "ai", "startup", "settings")
VALID_STARTUP_TAB_MODES = ("last_used", "processes")
VALID_INTERVENTION_MODES = ("ask_user", "auto", "never_close")


def normalize_intervention_mode(value: object) -> str:
    """Eski veya alternatif müdahale modu adlarını kanonik değere eşler."""
    mode = str(value or "ask_user").strip().lower()
    if mode in ("ask_user", "suggest_and_confirm"):
        return "ask_user"
    if mode in ("auto", "automatic", "auto_close"):
        return "auto"
    if mode in ("never_close", "manual"):
        return "never_close"
    return "ask_user"

_RETIRED_AERO_KEYS = (
    "aero_translucent_shell",
    "aero_opacity_percent",
    "aero_bg_source",
    "aero_custom_color",
    "aero_blur_softness",
)

LINUX_ONLY_PROCESSES = frozenset(
    {
        "systemd",
        "init",
        "kthreadd",
        "xorg",
        "wayland",
        "gnome-shell",
        "plasmashell",
        "dbus-daemon",
        "pipewire",
        "pulseaudio",
        "kwin_wayland",
        "kwin_x11",
        "sddm",
        "gdm",
        "gdm3",
    }
)

WINDOWS_ONLY_PROCESSES = frozenset(
    {
        "system",
        "system idle process",
        "registry",
        "memory compression",
    }
)

HIDDEN_SYSTEM_PROCESSES = frozenset(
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
        "explorer.exe",
        "dwm.exe",
        # Linux
        "systemd",
        "init",
        "kthreadd",
        "xorg",
        "wayland",
        "gnome-shell",
        "plasmashell",
        "dbus-daemon",
        "pipewire",
        "pulseaudio",
        "kwin_wayland",
        "kwin_x11",
        "sddm",
        "gdm",
        "gdm3",
    }
)


def is_hidden_system_process(app_name: str) -> bool:
    """Düşük seviyeli çekirdek/sistem sürecinin Beyaz Liste arayüzünde gizlenip gizlenmeyeceğini döner."""
    return app_name.strip().lower() in HIDDEN_SYSTEM_PROCESSES


def is_app_for_os(app_name: str, os_name: str | None = None) -> bool:
    """Verilen uygulama/süreç adının belirtilen işletim sistemine uygunluğunu döner."""
    target = (os_name or platform.system()).strip().lower()
    name_lower = app_name.strip().lower()
    if not name_lower:
        return False

    if target == "windows":
        return name_lower not in LINUX_ONLY_PROCESSES
    if target == "linux":
        if name_lower in WINDOWS_ONLY_PROCESSES or name_lower.endswith(".exe"):
            return False
        return True
    return True


def filter_whitelist_for_os(apps: list[str], os_name: str | None = None) -> list[str]:
    """Beyaz listeyi yalnızca hedef işletim sistemine ait girdilerle filtreler."""
    return [app for app in apps if is_app_for_os(app, os_name=os_name)]


def filter_user_whitelist(apps: list[str], os_name: str | None = None) -> list[str]:
    """Beyaz listeyi hem işletim sistemine göre filtreler hem de düşük seviyeli sistem süreçlerini gizler."""
    return [
        app
        for app in filter_whitelist_for_os(apps, os_name=os_name)
        if not is_hidden_system_process(app)
    ]


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """`override` sözlüğünü `base` üzerine özyinelemeli olarak birleştirir."""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


class SettingsManager(QObject):
    """PySide6 sinyalli, tekil/düz ve atomik JSON ayar yöneticisi."""

    setting_changed = Signal(str, object)
    settings_reloaded = Signal(dict)
    language_changed = Signal(str)
    appearance_changed = Signal()
    theme_changed = Signal(str, str)  # (theme_mode, resolved_accent_color)
    window_hover_border_changed = Signal(bool)
    animations_changed = Signal(bool)
    ai_config_changed = Signal(dict)
    security_config_changed = Signal(dict)
    system_integration_changed = Signal(dict)
    telemetry_changed = Signal(bool)
    ai_data_reset_requested = Signal()
    settings_reset = Signal()

    def __init__(
        self,
        default_settings_path: Path | str | None = None,
        settings_path: Path | str | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.default_settings_path = (
            Path(default_settings_path)
            if default_settings_path is not None
            else DEFAULT_SETTINGS_FILE
        )
        self.settings_path = (
            Path(settings_path) if settings_path is not None else USER_SETTINGS_FILE
        )
        self._defaults: dict[str, Any] = self._read_json(self.default_settings_path)
        self._data: dict[str, Any] = copy.deepcopy(self._defaults)
        self.load()

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        if not path.is_file():
            return {}
        try:
            with path.open("r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            return loaded if isinstance(loaded, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _migrate_appearance_fields(self, appearance: dict[str, Any]) -> bool:
        """Emekliye ayrılan profil ve Aero anahtarlarını temizler, eksik alanları doldurur."""
        changed = False
        for old_key in (*_RETIRED_AERO_KEYS, "profile"):
            if old_key in appearance:
                appearance.pop(old_key, None)
                changed = True
        if "window_hover_border_enabled" not in appearance:
            appearance["window_hover_border_enabled"] = True
            changed = True
        if "accent_source" not in appearance:
            accent = str(appearance.get("accent_color", "#4CC24E")).upper()
            appearance["accent_source"] = "task_manager_green" if accent == "#4CC24E" else "custom"
            changed = True
        if "custom_accent_color" not in appearance:
            appearance["custom_accent_color"] = str(appearance.get("accent_color", "#4CC24E"))
            changed = True
        return changed

    def _migrate_legacy(self, raw: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Eski şema anahtarlarını tekil/düz yeni yapıya uyumlu biçimde taşır."""
        migrated = copy.deepcopy(raw)
        needs_save = False

        if "profiles" in migrated:
            migrated.pop("profiles", None)
            needs_save = True

        ai = migrated.get("ai")
        if isinstance(ai, dict):
            if "intervention_mode" in ai:
                normalized_mode = normalize_intervention_mode(ai.get("intervention_mode"))
                if ai.get("intervention_mode") != normalized_mode:
                    ai["intervention_mode"] = normalized_mode
                    needs_save = True

            if "ram_threshold_percent" in ai and "ram_warning_percent" not in ai:
                ai["ram_warning_percent"] = ai["ram_threshold_percent"]
                needs_save = True

            protected = ai.get("protected_processes")
            if isinstance(protected, list):
                security = migrated.setdefault("security", {})
                if isinstance(security, dict) and "whitelist_apps" not in security:
                    security["whitelist_apps"] = list(protected)
                    needs_save = True

        app_section = migrated.get("app")
        if isinstance(app_section, dict) and "theme" in app_section:
            appearance = migrated.setdefault("appearance", {})
            if isinstance(appearance, dict) and "theme_mode" not in appearance:
                appearance["theme_mode"] = app_section["theme"]
                needs_save = True

        appearance = migrated.setdefault("appearance", {})
        if isinstance(appearance, dict):
            if self._migrate_appearance_fields(appearance):
                needs_save = True

        return migrated, needs_save

    @staticmethod
    def _enforce_app_invariants(app_section: dict[str, Any] | None) -> bool:
        """`app.startup_tab_mode` ve `app.last_active_tab` alanlarını geçerli değerlere çeker."""
        changed = False
        if isinstance(app_section, dict):
            mode = str(app_section.get("startup_tab_mode", "last_used")).strip().lower()
            if mode not in VALID_STARTUP_TAB_MODES:
                mode = "last_used"
                changed = True
            app_section["startup_tab_mode"] = mode

            last_tab = str(app_section.get("last_active_tab", "processes")).strip().lower()
            if last_tab not in VALID_TABS:
                last_tab = "processes"
                changed = True
            app_section["last_active_tab"] = last_tab
        return changed

    @staticmethod
    def _enforce_section_invariants(
        appearance: dict[str, Any] | None,
        ai: dict[str, Any] | None,
        *,
        force_refresh_accent: bool = False,
    ) -> None:
        if isinstance(appearance, dict):
            accent_source = str(appearance.get("accent_source", "task_manager_green")).strip().lower()
            appearance["accent_source"] = (
                accent_source if accent_source in VALID_ACCENT_SOURCES else "task_manager_green"
            )

            if "window_hover_border_enabled" in appearance:
                appearance["window_hover_border_enabled"] = bool(
                    appearance["window_hover_border_enabled"]
                )
            if "animations_enabled" in appearance:
                appearance["animations_enabled"] = bool(appearance["animations_enabled"])

            custom_hex = str(appearance.get("custom_accent_color", appearance.get("accent_color", "#4CC24E")))
            resolved = resolve_accent_color(
                appearance["accent_source"],
                custom_hex,
                force_refresh=force_refresh_accent,
            )
            appearance["accent_color"] = resolved

        if isinstance(ai, dict):
            ai["intervention_mode"] = normalize_intervention_mode(
                ai.get("intervention_mode", "ask_user")
            )
            warning = int(ai.get("ram_warning_percent", 75))
            critical = int(ai.get("ram_critical_oom_percent", 90))

            warning = max(50, min(90, warning))
            critical = max(60, min(98, critical))

            if critical < warning + 5:
                if warning + 5 <= 98:
                    critical = warning + 5
                else:
                    critical = 98
                    warning = max(50, critical - 5)

            ai["ram_warning_percent"] = warning
            ai["ram_critical_oom_percent"] = critical

    def load(self) -> dict[str, Any]:
        """Varsayılan şema ile yerel `settings.json` dosyasını yükleyip birleştirir."""
        self._defaults = self._read_json(self.default_settings_path)
        user_raw = self._read_json(self.settings_path)
        migrated, needs_save = self._migrate_legacy(user_raw) if user_raw else ({}, False)

        merged = _deep_merge(self._defaults, migrated)
        if self._defaults:
            cleaned: dict[str, Any] = {}
            for section, default_val in self._defaults.items():
                val = merged.get(section, copy.deepcopy(default_val))
                if isinstance(default_val, dict) and isinstance(val, dict):
                    cleaned[section] = {
                        k: val.get(k, copy.deepcopy(dv)) for k, dv in default_val.items()
                    }
                else:
                    cleaned[section] = val
            if cleaned != migrated:
                needs_save = True
            merged = cleaned

        prev_accent = str(merged.get("appearance", {}).get("accent_color", "")).upper()
        accent_source = str(merged.get("appearance", {}).get("accent_source", "task_manager_green")).lower()
        raw_app = user_raw.get("app") if isinstance(user_raw, dict) else None
        if not isinstance(raw_app, dict) or "startup_tab_mode" not in raw_app or "last_active_tab" not in raw_app:
            needs_save = True
        if self._enforce_app_invariants(merged.get("app")):
            needs_save = True
        self._enforce_section_invariants(
            merged.get("appearance"),
            merged.get("ai"),
            force_refresh_accent=(accent_source == "system_auto"),
        )
        new_accent = str(merged.get("appearance", {}).get("accent_color", "")).upper()
        if accent_source == "system_auto" and new_accent != prev_accent:
            needs_save = True

        self._data = merged
        if not self.settings_path.is_file() or needs_save:
            self.save()

        self.settings_reloaded.emit(self.as_dict())
        return self.as_dict()

    def save(self) -> None:
        """Ayarları atomik olarak diske (`settings.json`) yazar."""
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.settings_path.with_suffix(self.settings_path.suffix + ".tmp")
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(self._data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp_path, self.settings_path)

    def as_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self._data)

    def get(self, key_path: str, default: Any = None) -> Any:
        current: Any = self._data
        for part in key_path.split("."):
            if not isinstance(current, dict) or part not in current:
                return default
            current = current[part]
        return copy.deepcopy(current)

    def set(self, key_path: str, value: Any) -> None:
        """Belirtilen ayarı günceller, anında kaydeder ve ilgili sinyalleri yayar."""
        parts = key_path.split(".")
        target: dict[str, Any] = self._data
        for part in parts[:-1]:
            if part not in target or not isinstance(target[part], dict):
                target[part] = {}
            target = target[part]
        leaf = parts[-1]

        target[leaf] = copy.deepcopy(value)

        old_warning = self._data.get("ai", {}).get("ram_warning_percent")
        old_critical = self._data.get("ai", {}).get("ram_critical_oom_percent")
        force_accent = (
            key_path == "appearance.accent_source"
            and str(value).strip().lower() == "system_auto"
        )
        self._enforce_app_invariants(self._data.get("app"))
        self._enforce_section_invariants(
            self._data.get("appearance"),
            self._data.get("ai"),
            force_refresh_accent=force_accent,
        )
        new_warning = self._data.get("ai", {}).get("ram_warning_percent")
        new_critical = self._data.get("ai", {}).get("ram_critical_oom_percent")

        self.save()

        self.setting_changed.emit(key_path, copy.deepcopy(target[leaf]))
        if key_path == "ai.ram_warning_percent" and old_critical != new_critical:
            self.setting_changed.emit("ai.ram_critical_oom_percent", new_critical)
        elif key_path == "ai.ram_critical_oom_percent" and old_warning != new_warning:
            self.setting_changed.emit("ai.ram_warning_percent", new_warning)

        self._emit_category_signals(key_path)

    def refresh_system_accent(self, *, force_emit: bool = False) -> str | None:
        """`system_auto` etkinken OS vurgu rengini önbelleksiz yeniden okur ve uygular."""
        if str(self.get("appearance.accent_source", "")).strip().lower() != "system_auto":
            return None

        appearance = self._data.setdefault("appearance", {})
        old_color = str(appearance.get("accent_color", "")).upper()
        new_color = resolve_accent_color("system_auto", force_refresh=True).upper()

        if new_color != old_color or force_emit:
            appearance["accent_color"] = new_color
            self.save()
            self.setting_changed.emit("appearance.accent_color", new_color)
            self.appearance_changed.emit()
            self.theme_changed.emit(
                str(self.get("appearance.theme_mode", "dark")),
                new_color,
            )
        return new_color

    def _emit_category_signals(self, key_path: str) -> None:
        if key_path == "app.language":
            self.language_changed.emit(str(self.get("app.language", "tr")))
        elif key_path in (
            "appearance.theme_mode",
            "appearance.accent_source",
            "appearance.accent_color",
            "appearance.custom_accent_color",
        ):
            self.appearance_changed.emit()
            self.theme_changed.emit(
                str(self.get("appearance.theme_mode", "dark")),
                str(self.get("appearance.accent_color", "#4CC24E")),
            )
        elif key_path == "appearance.window_hover_border_enabled":
            self.window_hover_border_changed.emit(
                bool(self.get("appearance.window_hover_border_enabled", True))
            )
        elif key_path == "appearance.animations_enabled":
            self.animations_changed.emit(bool(self.get("appearance.animations_enabled", True)))
        elif key_path.startswith("ai."):
            self.ai_config_changed.emit(copy.deepcopy(self._data.get("ai", {})))
        elif key_path.startswith("security."):
            self.security_config_changed.emit(copy.deepcopy(self._data.get("security", {})))
        elif key_path.startswith("system."):
            self.system_integration_changed.emit(copy.deepcopy(self._data.get("system", {})))
        elif key_path.startswith("data."):
            if key_path == "data.telemetry_enabled":
                self.telemetry_changed.emit(bool(self.get("data.telemetry_enabled", True)))

    def get_os_filtered_whitelist(self, os_name: str | None = None) -> list[str]:
        full_list = self.get("security.whitelist_apps", [])
        if not isinstance(full_list, list):
            return []
        return filter_whitelist_for_os(full_list, os_name=os_name)

    def get_user_visible_whitelist(self, os_name: str | None = None) -> list[str]:
        """Arayüzde gösterilecek, sistem süreçlerinden arındırılmış kullanıcı beyaz listesini döner."""
        full_list = self.get("security.whitelist_apps", [])
        if not isinstance(full_list, list):
            return []
        return filter_user_whitelist(full_list, os_name=os_name)

    def add_list_item(self, key_path: str, item: str) -> bool:
        cleaned = item.strip()
        if not cleaned:
            return False

        current_list = self.get(key_path, [])
        if not isinstance(current_list, list):
            current_list = []

        if any(existing.lower() == cleaned.lower() for existing in current_list):
            return False

        updated = list(current_list) + [cleaned]
        self.set(key_path, updated)
        return True

    def remove_list_item(self, key_path: str, item: str) -> bool:
        if key_path == "security.whitelist_apps" and is_hidden_system_process(item):
            return False
        current_list = self.get(key_path, [])
        if not isinstance(current_list, list):
            return False

        target_lower = item.strip().lower()
        updated = [entry for entry in current_list if entry.lower() != target_lower]
        if len(updated) == len(current_list):
            return False

        self.set(key_path, updated)
        return True

    def resolve_startup_tab(self) -> str:
        """Açılışta gösterilecek sekmeyi `startup_tab_mode` ve `last_active_tab` değerine göre döner."""
        mode = str(self.get("app.startup_tab_mode", "last_used")).strip().lower()
        last_tab = str(self.get("app.last_active_tab", "processes")).strip().lower()
        if mode == "last_used" and last_tab in VALID_TABS:
            return last_tab
        return "processes"

    def request_ai_data_reset(self) -> None:
        self.ai_data_reset_requested.emit()

    def reset_to_defaults(self) -> None:
        """Tüm ayarları `default_settings.json` içindeki genel varsayılanlara döndürür."""
        self._data = copy.deepcopy(self._defaults)
        self._enforce_app_invariants(self._data.get("app"))
        self._enforce_section_invariants(
            self._data.get("appearance"),
            self._data.get("ai"),
            force_refresh_accent=True,
        )
        self.save()

        self.settings_reset.emit()
        self.settings_reloaded.emit(self.as_dict())
        self.language_changed.emit(str(self.get("app.language", "tr")))
        self.appearance_changed.emit()
        self.theme_changed.emit(
            str(self.get("appearance.theme_mode", "dark")),
            str(self.get("appearance.accent_color", "#4CC24E")),
        )
        self.window_hover_border_changed.emit(
            bool(self.get("appearance.window_hover_border_enabled", True))
        )
        self.animations_changed.emit(bool(self.get("appearance.animations_enabled", True)))
        self.ai_config_changed.emit(copy.deepcopy(self._data.get("ai", {})))
        self.security_config_changed.emit(copy.deepcopy(self._data.get("security", {})))
        self.system_integration_changed.emit(copy.deepcopy(self._data.get("system", {})))
        self.telemetry_changed.emit(bool(self.get("data.telemetry_enabled", True)))
