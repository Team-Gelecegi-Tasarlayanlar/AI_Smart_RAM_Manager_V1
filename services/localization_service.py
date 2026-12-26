"""XML tabanlı çoklu dil (lokalizasyon) yönetimi servisi (`LocalizationManager`).

`locales/` klasörü altındaki `*.xml` dosyalarını (`tr.xml`, `en.xml` vb.)
okuyarak uygulama genelinde canlı dil değişimi sağlar.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from core.paths import get_locales_dir

LOCALES_DIR = get_locales_dir()


class LocalizationManager(QObject):
    """XML dil paketlerini yöneten ve `language_changed` sinyali yayan servis."""

    language_changed = Signal(str)

    def __init__(
        self,
        locales_dir: Path | str | None = None,
        initial_language: str = "tr",
        fallback_language: str = "tr",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.locales_dir = Path(locales_dir) if locales_dir is not None else LOCALES_DIR
        self._fallback_language = fallback_language
        self._languages: dict[str, str] = {}
        self._strings: dict[str, dict[str, str]] = {}
        self._current_language: str = fallback_language

        self.reload_locales()
        if initial_language in self._strings:
            self._current_language = initial_language
        elif self._fallback_language in self._strings:
            self._current_language = self._fallback_language
        elif self._strings:
            self._current_language = next(iter(self._strings))

    def reload_locales(self) -> None:
        """`locales/` dizinindeki tüm XML çeviri dosyalarını yükler."""
        self._languages.clear()
        self._strings.clear()
        if not self.locales_dir.is_dir():
            return

        for xml_path in sorted(self.locales_dir.glob("*.xml")):
            try:
                tree = ET.parse(xml_path)
                root = tree.getroot()
            except (ET.ParseError, OSError):
                continue

            lang_code = (root.attrib.get("language") or xml_path.stem).strip().lower()
            lang_name = (root.attrib.get("name") or lang_code.upper()).strip()
            entries: dict[str, str] = {}
            for elem in root.findall("string"):
                key = elem.attrib.get("key", "").strip()
                if key:
                    entries[key] = elem.text if elem.text is not None else ""
            self._languages[lang_code] = lang_name
            self._strings[lang_code] = entries

    def available_languages(self) -> list[tuple[str, str]]:
        """`(dil_kodu, görünen_ad)` çiftlerini döndürür."""
        preferred = ["tr", "en"]
        ordered: list[tuple[str, str]] = []
        for code in preferred:
            if code in self._languages:
                ordered.append((code, self._languages[code]))
        for code, name in self._languages.items():
            if code not in preferred:
                ordered.append((code, name))
        return ordered

    def current_language(self) -> str:
        return self._current_language

    def keys_for(self, lang_code: str) -> set[str]:
        """Belirtilen dil paketindeki tüm anahtar kümesini döndürür."""
        return set(self._strings.get(lang_code.lower(), {}).keys())

    def set_language(self, lang_code: str) -> bool:
        """Aktif dili değiştirir ve `language_changed` sinyali yayar."""
        normalized = (lang_code or "").strip().lower()
        if normalized not in self._strings:
            return False
        if normalized == self._current_language:
            return True
        self._current_language = normalized
        self.language_changed.emit(normalized)
        return True

    def t(self, key: str, **kwargs: Any) -> str:
        """Anahtarın aktif dildeki çevirisini döndürür (`fallback` destekli)."""
        active_map = self._strings.get(self._current_language, {})
        fallback_map = self._strings.get(self._fallback_language, {})
        value = active_map.get(key)
        if value is None:
            value = fallback_map.get(key, key)
        if kwargs:
            try:
                return value.format(**kwargs)
            except (KeyError, ValueError):
                return value
        return value
