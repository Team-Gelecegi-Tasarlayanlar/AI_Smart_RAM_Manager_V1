"""Kalıp C: Kart tabanlı Ayarlar ekranı (`SettingsView`).

Özellikler:
- Pencere kontrol butonları hover çerçevesi (`window_hover_border_enabled`)
- Vurgu rengi kaynağı (Task Manager Yeşili, Otomatik OS: Windows/GNOME/KDE,
  resmi varsayılanlar ve HSV `ColorWheelDialog`)
- XML tabanlı canlı çoklu dil desteği (`LocalizationManager`)
- OS-duyarlı beyaz liste filtrelemesi (diğer OS kayıtları JSON'da korunur)
- Toggle kartlarında tüm kart yüzeyine tıklayarak açma/kapama
- Tüm UI animasyonlarını kontrol eden `animations_enabled` anahtarı
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.db_updater import GITHUB_REPO_URL
from services.localization_service import LocalizationManager
from services.settings_service import SettingsManager, normalize_intervention_mode
from ui.theme.icons import make_icon, render_icon_pixmap
from ui.theme.tokens import DARK_TOKENS, ThemeTokens
from ui.widgets.color_wheel_dialog import ColorWheelDialog
from ui.widgets.settings_cards import (
    AccordionListCard,
    SectionHeader,
    SettingsCard,
    SliderSpinControl,
    StyledComboBox,
)
from ui.widgets.toggle_switch import ToggleSwitch


def _build_combo(options: list[tuple[str, object]], min_width: int = 195) -> StyledComboBox:
    combo = StyledComboBox()
    combo.setMinimumWidth(min_width)
    combo.setCursor(Qt.CursorShape.PointingHandCursor)
    for label, value in options:
        combo.addItem(label, value)
    return combo


def _set_combo_by_data(combo: StyledComboBox, value: object) -> None:
    combo.blockSignals(True)
    try:
        idx = combo.findData(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)
    finally:
        combo.blockSignals(False)


def _update_combo_labels(combo: StyledComboBox, label_map: dict[object, str]) -> None:
    combo.blockSignals(True)
    try:
        for i in range(combo.count()):
            data = combo.itemData(i)
            if data in label_map:
                combo.setItemText(i, label_map[data])
    finally:
        combo.blockSignals(False)


def _normalize_search_text(text: str) -> str:
    """Türkçe/İngilizce büyük-küçük harf duyarsız arama normalizasyonu."""
    return (
        (text or "")
        .replace("İ", "i")
        .replace("I", "i")
        .replace("ı", "i")
        .lower()
        .replace("\u0307", "")
    )


class _SettingsSearchBox(QFrame):
    """Ayarlar üst çubuğu içi sabit, yuvarlatılmış arama ve temizleme kutusu."""

    text_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsSearchBox")
        self.setFixedHeight(34)
        self.setMinimumWidth(260)
        self.setMaximumWidth(340)
        self.setProperty("focused", "false")
        self._tokens: ThemeTokens = DARK_TOKENS

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 6, 0)
        layout.setSpacing(6)

        self.icon_label = QLabel()
        self.icon_label.setFixedSize(15, 15)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.icon_label)

        self.line_edit = QLineEdit()
        self.line_edit.setObjectName("SettingsSearchEdit")
        self.line_edit.installEventFilter(self)
        self.line_edit.textChanged.connect(self._on_text_changed)
        layout.addWidget(self.line_edit, 1)

        self.clear_btn = QToolButton()
        self.clear_btn.setObjectName("SettingsSearchClearBtn")
        self.clear_btn.setFixedSize(22, 22)
        self.clear_btn.setIconSize(QSize(12, 12))
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.setVisible(False)
        self.clear_btn.clicked.connect(self.clear)
        layout.addWidget(self.clear_btn)

        self.apply_theme(DARK_TOKENS)

    def clear_focus(self) -> None:
        self.line_edit.clearFocus()
        self._set_focused(False)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.line_edit:
            if event.type() == QEvent.Type.FocusIn:
                self._set_focused(True)
            elif event.type() == QEvent.Type.FocusOut:
                self._set_focused(False)
            elif event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.clear_focus()
                return True
        return super().eventFilter(obj, event)

    def _set_focused(self, focused: bool) -> None:
        self.setProperty("focused", "true" if focused else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def _on_text_changed(self, text: str) -> None:
        self.clear_btn.setVisible(bool(text))
        self.text_changed.emit(text)

    def clear(self) -> None:
        self.line_edit.clear()
        self.line_edit.setFocus()

    def text(self) -> str:
        return self.line_edit.text()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.icon_label.setPixmap(render_icon_pixmap("search", color=tokens.text_secondary, size=15))
        self.clear_btn.setIcon(make_icon("close_small", color=tokens.text_secondary, size=12))

    def retranslate_ui(self, loc: LocalizationManager) -> None:
        self.line_edit.setPlaceholderText(loc.t("settings.search.placeholder"))
        self.clear_btn.setToolTip(loc.t("settings.search.clear"))


class SettingsView(QWidget):
    """Tüm 5 ayar kategorisini barındıran Kalıp C Ayarlar ekranı."""

    db_update_requested = Signal()

    def __init__(
        self,
        settings_manager: SettingsManager,
        localization: LocalizationManager | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings = settings_manager
        self.loc = localization if localization is not None else LocalizationManager(
            initial_language=str(self.settings.get("app.language", "tr")),
            parent=self,
        )
        self._tokens: ThemeTokens = DARK_TOKENS
        self._cards: list[SettingsCard] = []
        self._accordions: list[AccordionListCard] = []
        self._toggles: list[ToggleSwitch] = []
        self._sections: list[tuple[QWidget, list[tuple[QWidget, str]]]] = []
        self._active_section_layout: QVBoxLayout | None = None
        self._active_section_entries: list[tuple[QWidget, str]] | None = None
        self._refreshing: bool = False
        self._applied_language: str | None = None
        self._db_update_state: tuple[str, int, str] = ("idle", 0, "")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Kaydırmadan bağımsız sabit üst başlık ve arama çubuğu
        self.header_bar = QFrame(self)
        self.header_bar.setObjectName("SettingsHeaderBar")
        header_layout = QHBoxLayout(self.header_bar)
        header_layout.setContentsMargins(24, 16, 24, 14)
        header_layout.setSpacing(16)

        self.page_title = QLabel()
        self.page_title.setObjectName("PageTitle")
        header_layout.addWidget(self.page_title)
        header_layout.addStretch(1)

        self.search_box = _SettingsSearchBox(self.header_bar)
        self.search_input = self.search_box.line_edit
        self.search_clear_btn = self.search_box.clear_btn
        self.search_box.text_changed.connect(self.filter_settings)
        header_layout.addWidget(self.search_box)

        root.addWidget(self.header_bar)

        self.scroll_area = QScrollArea(self)
        self.scroll_area.setObjectName("SettingsScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.scroll_content = QWidget()
        self.scroll_content.setObjectName("SettingsScrollContent")
        self.content_layout = QVBoxLayout(self.scroll_content)
        self.content_layout.setContentsMargins(24, 16, 24, 32)
        self.content_layout.setSpacing(0)

        self._build_appearance_section()
        self._build_ai_section()
        self._build_security_section()
        self._build_system_section()
        self._build_data_section()

        self.empty_state_label = QLabel()
        self.empty_state_label.setObjectName("SettingsEmptyState")
        self.empty_state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_state_label.setVisible(False)
        self.content_layout.addWidget(self.empty_state_label)

        self.content_layout.addStretch(1)
        self.scroll_area.setWidget(self.scroll_content)
        root.addWidget(self.scroll_area, 1)

        self._connect_settings_signals()
        self.retranslate_ui()
        self.refresh_from_settings()
        self.apply_theme(DARK_TOKENS)

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def clear_search_focus(self) -> None:
        self.search_box.clear_focus()

    def eventFilter(self, obj, event) -> bool:
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and self.search_input.hasFocus()
            and isinstance(obj, QWidget)
            and obj.window() is self.window()
        ):
            if obj is not self.search_box and not self.search_box.isAncestorOf(obj):
                self.clear_search_focus()
        return super().eventFilter(obj, event)

    def hideEvent(self, event) -> None:
        self.clear_search_focus()
        super().hideEvent(event)

    def _begin_section(self, bottom_margin: int = 18) -> tuple[QWidget, SectionHeader]:
        container = QWidget(self.scroll_content)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, bottom_margin)
        layout.setSpacing(4)

        header = SectionHeader("")
        layout.addWidget(header)
        layout.addSpacing(2)

        entries: list[tuple[QWidget, str]] = []
        self._sections.append((container, entries))
        self._active_section_layout = layout
        self._active_section_entries = entries
        self.content_layout.addWidget(container)
        return container, header

    def _add_card(self, card: SettingsCard, keywords: str = "") -> SettingsCard:
        self._cards.append(card)
        target_layout = self._active_section_layout or self.content_layout
        target_layout.addWidget(card)
        if self._active_section_entries is not None:
            self._active_section_entries.append((card, keywords))
        return card

    def _add_accordion(self, card: AccordionListCard, keywords: str = "") -> AccordionListCard:
        self._accordions.append(card)
        target_layout = self._active_section_layout or self.content_layout
        target_layout.addWidget(card)
        if self._active_section_entries is not None:
            self._active_section_entries.append((card, keywords))
        return card

    def _new_toggle(self) -> ToggleSwitch:
        toggle = ToggleSwitch(
            animations_enabled=bool(self.settings.get("appearance.animations_enabled", True))
        )
        self._toggles.append(toggle)
        return toggle

    # --- Bölüm 1: Görünüm ---
    def _build_appearance_section(self) -> None:
        self.appearance_section, self.sec_appearance = self._begin_section(18)

        # Dil
        lang_options = [(name, code) for code, name in self.loc.available_languages()]
        self.language_combo = _build_combo(lang_options)
        self.language_combo.currentIndexChanged.connect(
            lambda: self.settings.set("app.language", str(self.language_combo.currentData()))
        )
        self.language_card = self._add_card(SettingsCard("globe", "", "", self.language_combo))

        # Tema modu
        self.theme_combo = _build_combo(
            [
                ("", "dark"),
                ("", "light"),
                ("", "system"),
            ]
        )
        self.theme_combo.currentIndexChanged.connect(
            lambda: self.settings.set("appearance.theme_mode", str(self.theme_combo.currentData()))
        )
        self.theme_card = self._add_card(SettingsCard("palette", "", "", self.theme_combo))

        # Pencere butonu hover çerçevesi toggle
        self.hover_border_toggle = self._new_toggle()
        self.hover_border_toggle.toggled.connect(
            lambda checked: self.settings.set("appearance.window_hover_border_enabled", checked)
        )
        self.hover_border_card = self._add_card(
            SettingsCard("maximize", "", "", self.hover_border_toggle)
        )

        # Vurgu rengi kaynağı + Renk Çarkı swatch butonu
        accent_controls = QWidget()
        accent_layout = QHBoxLayout(accent_controls)
        accent_layout.setContentsMargins(0, 0, 0, 0)
        accent_layout.setSpacing(8)

        self.accent_wheel_btn = QPushButton("")
        self.accent_wheel_btn.setObjectName("ColorSwatchBtn")
        self.accent_wheel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.accent_wheel_btn.clicked.connect(self._open_accent_color_wheel)
        accent_layout.addWidget(self.accent_wheel_btn)

        self.accent_source_combo = _build_combo(
            [
                ("", "task_manager_green"),
                ("", "system_auto"),
                ("", "windows_default"),
                ("", "gnome_default"),
                ("", "kde_default"),
                ("", "custom"),
            ],
            min_width=230,
        )
        self.accent_source_combo.currentIndexChanged.connect(self._on_accent_source_changed)
        self.accent_source_combo.activated.connect(self._on_accent_source_activated)
        accent_layout.addWidget(self.accent_source_combo)
        self.accent_card = self._add_card(SettingsCard("accent", "", "", accent_controls))

        # Animasyonlar toggle
        self.animations_toggle = self._new_toggle()
        self.animations_toggle.toggled.connect(
            lambda checked: self.settings.set("appearance.animations_enabled", checked)
        )
        self.animations_card = self._add_card(
            SettingsCard("sparkle", "", "", self.animations_toggle)
        )

    # --- Bölüm 2: AI Müdahale & Bellek Eşikleri ---
    def _build_ai_section(self) -> None:
        self.ai_section, self.sec_ai = self._begin_section(18)

        self.intervention_combo = _build_combo(
            [("", "ask_user"), ("", "auto"), ("", "never_close")]
        )
        self.intervention_combo.currentIndexChanged.connect(
            lambda: self.settings.set("ai.intervention_mode", str(self.intervention_combo.currentData()))
        )
        self.intervention_card = self._add_card(
            SettingsCard("ai_brain", "", "", self.intervention_combo)
        )

        self.warning_threshold = SliderSpinControl(50, 90, 75, "%")
        self.warning_threshold.value_changed.connect(
            lambda val: self.settings.set("ai.ram_warning_percent", val)
        )
        self.ram_warning_card = self._add_card(
            SettingsCard("gauge", "", "", self.warning_threshold)
        )

        self.critical_threshold = SliderSpinControl(60, 98, 90, "%")
        self.critical_threshold.value_changed.connect(
            lambda val: self.settings.set("ai.ram_critical_oom_percent", val)
        )
        self.ram_critical_card = self._add_card(
            SettingsCard("shield", "", "", self.critical_threshold)
        )

        self.sensitivity_combo = _build_combo(
            [("", "conservative"), ("", "balanced"), ("", "aggressive")]
        )
        self.sensitivity_combo.currentIndexChanged.connect(
            lambda: self.settings.set("ai.sensitivity_mode", str(self.sensitivity_combo.currentData()))
        )
        self.sensitivity_card = self._add_card(
            SettingsCard("sliders", "", "", self.sensitivity_combo)
        )

        self.idle_combo = _build_combo([("", 10), ("", 30), ("", 60)])
        self.idle_combo.currentIndexChanged.connect(
            lambda: self.settings.set("ai.background_idle_minutes", int(self.idle_combo.currentData()))
        )
        self.idle_card = self._add_card(SettingsCard("timer", "", "", self.idle_combo))

        self.scan_combo = _build_combo([("", 1), ("", 2), ("", 5)])
        self.scan_combo.currentIndexChanged.connect(
            lambda: self.settings.set("ai.scan_interval_seconds", int(self.scan_combo.currentData()))
        )
        self.scan_card = self._add_card(SettingsCard("scan", "", "", self.scan_combo))

    # --- Bölüm 3: Güvenlik, Kara Liste & Koruma ---
    def _build_security_section(self) -> None:
        self.security_section, self.sec_security = self._begin_section(18)

        self.blacklist_card = AccordionListCard(
            "ban", "", "", placeholder="", with_enable_toggle=True, expanded=False
        )
        self.blacklist_card.toggled_enabled.connect(
            lambda checked: self.settings.set("security.blacklist_enabled", checked)
        )
        self.blacklist_card.item_added.connect(
            lambda app: self.settings.add_list_item("security.blacklist_apps", app)
        )
        self.blacklist_card.item_removed.connect(
            lambda app: self.settings.remove_list_item("security.blacklist_apps", app)
        )
        self._add_accordion(self.blacklist_card)

        self.whitelist_card = AccordionListCard(
            "whitelist", "", "", placeholder="", with_enable_toggle=False, expanded=False
        )
        self.whitelist_card.item_added.connect(
            lambda app: self.settings.add_list_item("security.whitelist_apps", app)
        )
        self.whitelist_card.item_removed.connect(
            lambda app: self.settings.remove_list_item("security.whitelist_apps", app)
        )
        self._add_accordion(self.whitelist_card)

        self.protect_toggle = self._new_toggle()
        self.protect_toggle.toggled.connect(
            lambda checked: self.settings.set("security.protect_system_and_active_window", checked)
        )
        self.protect_card = self._add_card(SettingsCard("lock", "", "", self.protect_toggle))

        self.termination_combo = _build_combo(
            [("", "graceful_then_kill"), ("", "direct_kill")],
            min_width=225,
        )
        self.termination_combo.currentIndexChanged.connect(
            lambda: self.settings.set("security.termination_method", str(self.termination_combo.currentData()))
        )
        self.termination_card = self._add_card(
            SettingsCard("power", "", "", self.termination_combo)
        )

    # --- Bölüm 4: Sistem Entegrasyonu & Bildirimler ---
    def _build_system_section(self) -> None:
        self.system_section, self.sec_system = self._begin_section(18)

        self.startup_tab_combo = _build_combo(
            [("", "last_used"), ("", "processes")]
        )
        self.startup_tab_combo.currentIndexChanged.connect(
            lambda: self.settings.set("app.startup_tab_mode", str(self.startup_tab_combo.currentData()))
        )
        self.startup_tab_card = self._add_card(
            SettingsCard("app_generic", "", "", self.startup_tab_combo)
        )

        self.start_os_toggle = self._new_toggle()
        self.start_os_toggle.toggled.connect(
            lambda checked: self.settings.set("system.start_with_os", checked)
        )
        self.start_os_card = self._add_card(SettingsCard("rocket", "", "", self.start_os_toggle))

        self.tray_toggle = self._new_toggle()
        self.tray_toggle.toggled.connect(
            lambda checked: self.settings.set("system.minimize_to_tray", checked)
        )
        self.tray_card = self._add_card(SettingsCard("tray", "", "", self.tray_toggle))

        self.gaming_toggle = self._new_toggle()
        self.gaming_toggle.toggled.connect(
            lambda checked: self.settings.set("system.gaming_fullscreen_mode", checked)
        )
        self.gaming_card = self._add_card(SettingsCard("gamepad", "", "", self.gaming_toggle))

        self.notification_combo = _build_combo(
            [("", "desktop_toast"), ("", "in_app"), ("", "silent")]
        )
        self.notification_combo.currentIndexChanged.connect(
            lambda: self.settings.set("system.notification_preference", str(self.notification_combo.currentData()))
        )
        self.notification_card = self._add_card(
            SettingsCard("bell", "", "", self.notification_combo)
        )

    # --- Bölüm 5: Telemetri & Veri Yönetimi ---
    def _build_data_section(self) -> None:
        self.data_section, self.sec_data = self._begin_section(18)

        db_controls = QWidget()
        db_layout = QHBoxLayout(db_controls)
        db_layout.setContentsMargins(0, 0, 0, 0)
        db_layout.setSpacing(8)

        self.db_update_status_label = QLabel()
        self.db_update_status_label.setObjectName("DbStatusBadge")
        self.db_update_status_label.setProperty("state", "idle")
        db_layout.addWidget(self.db_update_status_label)

        self.db_update_btn = QPushButton("")
        self.db_update_btn.setObjectName("SecondaryButton")
        self.db_update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.db_update_btn.clicked.connect(self.db_update_requested.emit)
        db_layout.addWidget(self.db_update_btn)

        self.db_update_card = self._add_card(
            SettingsCard("cloud", "", "", db_controls),
            keywords="veritabanı güncelle sha256 github database update",
        )

        self.telemetry_toggle = self._new_toggle()
        self.telemetry_toggle.toggled.connect(
            lambda checked: self.settings.set("data.telemetry_enabled", checked)
        )
        self.telemetry_card = self._add_card(
            SettingsCard("telemetry", "", "", self.telemetry_toggle)
        )

        self.retention_combo = _build_combo([("", "7d"), ("", "30d"), ("", "unlimited")])
        self.retention_combo.currentIndexChanged.connect(
            lambda: self.settings.set("data.local_log_retention", str(self.retention_combo.currentData()))
        )
        self.retention_card = self._add_card(SettingsCard("history", "", "", self.retention_combo))

        self.reset_section, self.sec_reset = self._begin_section(0)

        actions_widget = QWidget()
        actions_row = QHBoxLayout(actions_widget)
        actions_row.setContentsMargins(0, 4, 0, 0)
        actions_row.setSpacing(12)

        self.reset_settings_btn = QPushButton("")
        self.reset_settings_btn.setObjectName("SecondaryButton")
        self.reset_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_settings_btn.clicked.connect(lambda: self.confirm_reset_settings(ask_user=True))
        actions_row.addWidget(self.reset_settings_btn)

        self.reset_ai_btn = QPushButton("")
        self.reset_ai_btn.setObjectName("SecondaryButton")
        self.reset_ai_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_ai_btn.clicked.connect(lambda: self.confirm_reset_ai_data(ask_user=True))
        actions_row.addWidget(self.reset_ai_btn)

        actions_row.addStretch(1)
        if self._active_section_layout is not None:
            self._active_section_layout.addWidget(actions_widget)
        if self._active_section_entries is not None:
            self._active_section_entries.append((actions_widget, "reset default sıfırla"))

    # --- Anlık Ayar Arama ---
    def _collect_entry_haystack(self, widget: QWidget, extra_keywords: str) -> str:
        parts: list[str] = [extra_keywords]
        if isinstance(widget, SettingsCard):
            parts.append(widget.title_label.text())
            parts.append(widget.description_label.text())
        elif isinstance(widget, AccordionListCard):
            parts.append(widget.title_label.text())
            parts.append(widget.description_label.text())
            parts.append(widget.add_input.placeholderText())
            parts.extend(widget._items)
        else:
            parts.append(self.sec_reset.text())

        for combo in widget.findChildren(QComboBox):
            for idx in range(combo.count()):
                parts.append(combo.itemText(idx))
        for btn in widget.findChildren(QPushButton):
            if btn.text():
                parts.append(btn.text())
        for lbl in widget.findChildren(QLabel):
            if lbl.text():
                parts.append(lbl.text())
        return _normalize_search_text(" ".join(p for p in parts if p))

    def filter_settings(self, query: str) -> int:
        """Arama sorgusuna göre kartları ve bölüm başlıklarını anlık filtreler."""
        tokens = _normalize_search_text(query).strip().split()
        total_visible = 0

        for container, entries in self._sections:
            section_visible = 0
            for widget, extra_keywords in entries:
                if not tokens:
                    matches = True
                else:
                    haystack = self._collect_entry_haystack(widget, extra_keywords)
                    matches = all(tok in haystack for tok in tokens)
                widget.setVisible(matches)
                if matches:
                    section_visible += 1
            container.setVisible(section_visible > 0)
            total_visible += section_visible

        self.empty_state_label.setVisible(bool(tokens) and total_visible == 0)
        return total_visible

    # --- Etkileşim ---
    def _on_accent_source_changed(self) -> None:
        source = str(self.accent_source_combo.currentData())
        self.settings.set("appearance.accent_source", source)
        self._refresh_color_swatches()

    def _on_accent_source_activated(self, index: int) -> None:
        source = str(self.accent_source_combo.itemData(index) or "")
        if source == "system_auto":
            self.settings.refresh_system_accent(force_emit=True)
            self._refresh_color_swatches()
        elif source == "custom":
            QTimer.singleShot(0, self._open_accent_color_wheel)

    def _open_accent_color_wheel(self) -> None:
        initial = str(self.settings.get("appearance.custom_accent_color", self.settings.get("appearance.accent_color", "#4CC24E")))
        dlg = ColorWheelDialog(
            initial,
            title=self.loc.t("dialog.color_wheel.title"),
            brightness_label=self.loc.t("dialog.color_wheel.brightness"),
            hex_label=self.loc.t("dialog.color_wheel.hex"),
            ok_text=self.loc.t("dialog.color_wheel.ok"),
            cancel_text=self.loc.t("dialog.color_wheel.cancel"),
            tokens=self._tokens,
            parent=self,
        )
        if dlg.exec():
            picked = dlg.selected_hex()
            self.settings.set("appearance.custom_accent_color", picked)
            self.settings.set("appearance.accent_source", "custom")
            _set_combo_by_data(self.accent_source_combo, "custom")
            self._refresh_color_swatches()

    # --- Sinyal & Yenileme ---
    def _connect_settings_signals(self) -> None:
        self.settings.theme_changed.connect(lambda _mode, _accent: self._refresh_color_swatches())
        self.settings.window_hover_border_changed.connect(
            lambda checked: self._set_toggle_silently(self.hover_border_toggle, checked)
        )
        self.settings.animations_changed.connect(self.set_animations_enabled)
        self.settings.ai_config_changed.connect(lambda _cfg: self._sync_ai_only())
        self.settings.security_config_changed.connect(lambda _cfg: self._sync_security())
        self.settings.settings_reloaded.connect(lambda _data: self.refresh_from_settings())

    def set_animations_enabled(self, enabled: bool) -> None:
        for toggle in self._toggles:
            toggle.set_animations_enabled(enabled)
        for acc in self._accordions:
            acc.set_animations_enabled(enabled)
        for combo in self.findChildren(StyledComboBox):
            combo.set_animations_enabled(enabled)
        for slider in self.findChildren(SliderSpinControl):
            slider.set_animations_enabled(enabled)

    def _refresh_color_swatches(self) -> None:
        accent_hex = str(self.settings.get("appearance.accent_color", "#4CC24E")).upper()
        self.accent_wheel_btn.setStyleSheet(
            f"background-color: {accent_hex}; border: 1px solid {self._tokens.border_control}; border-radius: 4px;"
        )
        self.accent_wheel_btn.setToolTip(f"{self.loc.t('settings.accent.open_wheel')} ({accent_hex})")

    def set_db_update_state(self, status: str, count: int = 0, detail: str = "") -> None:
        self._db_update_state = (status, count, detail)
        self._refresh_db_update_badge()

    def _refresh_db_update_badge(self) -> None:
        status, count, detail = self._db_update_state
        t = self.loc.t
        if status == "updated":
            text = t("db.update.status.updated").format(count=count)
            badge_state = "updated"
        elif status == "up_to_date":
            text = t("db.update.status.up_to_date")
            badge_state = "up_to_date"
        elif status == "checking":
            text = t("db.update.status.checking")
            badge_state = "checking"
        elif status == "downloading":
            text = t("db.update.status.downloading")
            badge_state = "checking"
        elif status in ("network_error", "hash_mismatch", "invalid_data", "write_error"):
            text = t(f"db.update.status.{status}")
            badge_state = "error"
        else:
            text = t("db.update.status.idle")
            badge_state = "idle"

        self.db_update_status_label.setText(text)
        source_tip = t("db.update.tooltip.source").format(url=GITHUB_REPO_URL)
        self.db_update_status_label.setToolTip(f"{source_tip}\n{detail}" if detail else source_tip)
        if self.db_update_status_label.property("state") != badge_state:
            self.db_update_status_label.setProperty("state", badge_state)
            self.db_update_status_label.style().unpolish(self.db_update_status_label)
            self.db_update_status_label.style().polish(self.db_update_status_label)
        self.db_update_btn.setEnabled(status not in ("checking", "downloading"))

    def _sync_ai_only(self) -> None:
        if self._refreshing:
            return
        _set_combo_by_data(
            self.intervention_combo,
            normalize_intervention_mode(self.settings.get("ai.intervention_mode", "ask_user")),
        )
        self.warning_threshold.set_value(int(self.settings.get("ai.ram_warning_percent", 75)))
        self.critical_threshold.set_value(int(self.settings.get("ai.ram_critical_oom_percent", 90)))
        _set_combo_by_data(self.sensitivity_combo, str(self.settings.get("ai.sensitivity_mode", "balanced")))
        _set_combo_by_data(self.idle_combo, int(self.settings.get("ai.background_idle_minutes", 30)))
        _set_combo_by_data(self.scan_combo, int(self.settings.get("ai.scan_interval_seconds", 1)))

    def _sync_security(self) -> None:
        if self._refreshing:
            return
        self.blacklist_card.set_toggle_checked(bool(self.settings.get("security.blacklist_enabled", True)))
        self.blacklist_card.set_items(list(self.settings.get("security.blacklist_apps", [])))
        self.whitelist_card.set_items(self.settings.get_user_visible_whitelist())
        self._set_toggle_silently(
            self.protect_toggle, bool(self.settings.get("security.protect_system_and_active_window", True))
        )
        _set_combo_by_data(
            self.termination_combo, str(self.settings.get("security.termination_method", "graceful_then_kill"))
        )

    @staticmethod
    def _set_toggle_silently(toggle: ToggleSwitch, checked: bool) -> None:
        toggle.blockSignals(True)
        try:
            toggle.setChecked(checked)
        finally:
            toggle.blockSignals(False)

    def refresh_from_settings(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True
        try:
            _set_combo_by_data(self.language_combo, str(self.settings.get("app.language", "tr")))
            _set_combo_by_data(self.theme_combo, str(self.settings.get("appearance.theme_mode", "dark")))

            hover_border_enabled = bool(
                self.settings.get("appearance.window_hover_border_enabled", True)
            )
            self._set_toggle_silently(self.hover_border_toggle, hover_border_enabled)

            _set_combo_by_data(
                self.accent_source_combo, str(self.settings.get("appearance.accent_source", "task_manager_green"))
            )
            self._refresh_color_swatches()

            anim_enabled = bool(self.settings.get("appearance.animations_enabled", True))
            self._set_toggle_silently(self.animations_toggle, anim_enabled)
            self.set_animations_enabled(anim_enabled)

            _set_combo_by_data(
                self.intervention_combo,
                normalize_intervention_mode(self.settings.get("ai.intervention_mode", "ask_user")),
            )
            self.warning_threshold.set_value(int(self.settings.get("ai.ram_warning_percent", 75)))
            self.critical_threshold.set_value(int(self.settings.get("ai.ram_critical_oom_percent", 90)))
            _set_combo_by_data(self.sensitivity_combo, str(self.settings.get("ai.sensitivity_mode", "balanced")))
            _set_combo_by_data(self.idle_combo, int(self.settings.get("ai.background_idle_minutes", 30)))
            _set_combo_by_data(self.scan_combo, int(self.settings.get("ai.scan_interval_seconds", 1)))

            self.blacklist_card.set_toggle_checked(bool(self.settings.get("security.blacklist_enabled", True)))
            self.blacklist_card.set_items(list(self.settings.get("security.blacklist_apps", [])))
            self.whitelist_card.set_items(self.settings.get_user_visible_whitelist())
            self._set_toggle_silently(
                self.protect_toggle, bool(self.settings.get("security.protect_system_and_active_window", True))
            )
            _set_combo_by_data(
                self.termination_combo, str(self.settings.get("security.termination_method", "graceful_then_kill"))
            )

            _set_combo_by_data(
                self.startup_tab_combo, str(self.settings.get("app.startup_tab_mode", "last_used"))
            )
            self._set_toggle_silently(self.start_os_toggle, bool(self.settings.get("system.start_with_os", False)))
            self._set_toggle_silently(self.tray_toggle, bool(self.settings.get("system.minimize_to_tray", True)))
            self._set_toggle_silently(
                self.gaming_toggle, bool(self.settings.get("system.gaming_fullscreen_mode", True))
            )
            _set_combo_by_data(
                self.notification_combo, str(self.settings.get("system.notification_preference", "desktop_toast"))
            )

            self._set_toggle_silently(
                self.telemetry_toggle, bool(self.settings.get("data.telemetry_enabled", True))
            )
            _set_combo_by_data(self.retention_combo, str(self.settings.get("data.local_log_retention", "30d")))
        finally:
            self._refreshing = False

    def retranslate_ui(self, *, force: bool = False) -> None:
        current_lang = self.loc.current_language()
        if not force and self._applied_language == current_lang:
            return
        self._applied_language = current_lang
        t = self.loc.t
        self.page_title.setText(t("settings.title"))

        self.sec_appearance.setText(t("settings.section.appearance"))
        self.sec_ai.setText(t("settings.section.ai"))
        self.sec_security.setText(t("settings.section.security"))
        self.sec_system.setText(t("settings.section.system"))
        self.sec_data.setText(t("settings.section.data"))
        self.sec_reset.setText(t("settings.section.reset"))

        self.language_card.set_texts(t("settings.language.title"), t("settings.language.desc"))
        self.theme_card.set_texts(t("settings.theme.title"), t("settings.theme.desc"))
        _update_combo_labels(
            self.theme_combo,
            {
                "dark": t("option.theme.dark"),
                "light": t("option.theme.light"),
                "system": t("option.theme.system"),
            },
        )
        self.hover_border_card.set_texts(
            t("settings.window_hover_border.title"), t("settings.window_hover_border.desc")
        )
        self.accent_card.set_texts(t("settings.accent.title"), t("settings.accent.desc"))
        _update_combo_labels(
            self.accent_source_combo,
            {
                "task_manager_green": t("option.accent.task_manager_green"),
                "system_auto": t("option.accent.system_auto"),
                "windows_default": t("option.accent.windows_default"),
                "gnome_default": t("option.accent.gnome_default"),
                "kde_default": t("option.accent.kde_default"),
                "custom": t("option.accent.custom"),
            },
        )
        self._refresh_color_swatches()
        self.animations_card.set_texts(t("settings.animations.title"), t("settings.animations.desc"))

        self.intervention_card.set_texts(t("settings.intervention.title"), t("settings.intervention.desc"))
        _update_combo_labels(
            self.intervention_combo,
            {
                "ask_user": t("option.intervention.ask_user"),
                "auto": t("option.intervention.auto"),
                "never_close": t("option.intervention.never_close"),
            },
        )
        self.ram_warning_card.set_texts(t("settings.ram_warning.title"), t("settings.ram_warning.desc"))
        self.ram_critical_card.set_texts(t("settings.ram_critical.title"), t("settings.ram_critical.desc"))
        self.sensitivity_card.set_texts(t("settings.sensitivity.title"), t("settings.sensitivity.desc"))
        _update_combo_labels(
            self.sensitivity_combo,
            {
                "conservative": t("option.sensitivity.conservative"),
                "balanced": t("option.sensitivity.balanced"),
                "aggressive": t("option.sensitivity.aggressive"),
            },
        )
        self.idle_card.set_texts(t("settings.idle.title"), t("settings.idle.desc"))
        _update_combo_labels(self.idle_combo, {10: t("option.idle.10"), 30: t("option.idle.30"), 60: t("option.idle.60")})
        self.scan_card.set_texts(t("settings.scan.title"), t("settings.scan.desc"))
        _update_combo_labels(self.scan_combo, {1: t("option.scan.1"), 2: t("option.scan.2"), 5: t("option.scan.5")})

        self.blacklist_card.set_texts(
            title=t("settings.blacklist.title"),
            description=t("settings.blacklist.desc"),
            placeholder=t("settings.blacklist.placeholder"),
            add_text=t("accordion.add"),
            remove_text=t("accordion.remove"),
            empty_text=t("accordion.empty"),
            count_template=t("accordion.item_count"),
        )
        self.whitelist_card.set_texts(
            title=t("settings.whitelist.title"),
            description=t("settings.whitelist.desc"),
            placeholder=t("settings.whitelist.placeholder"),
            add_text=t("accordion.add"),
            remove_text=t("accordion.remove"),
            empty_text=t("settings.whitelist.empty"),
            count_template=t("accordion.item_count"),
        )
        self.protect_card.set_texts(t("settings.protect.title"), t("settings.protect.desc"))
        self.termination_card.set_texts(t("settings.termination.title"), t("settings.termination.desc"))
        _update_combo_labels(
            self.termination_combo,
            {
                "graceful_then_kill": t("option.termination.graceful_then_kill"),
                "direct_kill": t("option.termination.direct_kill"),
            },
        )

        self.startup_tab_card.set_texts(
            t("settings.startup_tab.title"), t("settings.startup_tab.desc")
        )
        _update_combo_labels(
            self.startup_tab_combo,
            {
                "last_used": t("option.startup_tab.last_used"),
                "processes": t("option.startup_tab.processes"),
            },
        )
        self.start_os_card.set_texts(t("settings.start_os.title"), t("settings.start_os.desc"))
        self.tray_card.set_texts(t("settings.tray.title"), t("settings.tray.desc"))
        self.gaming_card.set_texts(t("settings.gaming.title"), t("settings.gaming.desc"))
        self.notification_card.set_texts(t("settings.notifications.title"), t("settings.notifications.desc"))
        _update_combo_labels(
            self.notification_combo,
            {
                "desktop_toast": t("option.notifications.desktop_toast"),
                "in_app": t("option.notifications.in_app"),
                "silent": t("option.notifications.silent"),
            },
        )

        self.db_update_card.set_texts(t("db.update.card.title"), t("db.update.card.desc"))
        self.db_update_btn.setText(t("db.update.btn"))
        self._refresh_db_update_badge()
        self.telemetry_card.set_texts(t("settings.telemetry.title"), t("settings.telemetry.desc"))
        self.retention_card.set_texts(t("settings.retention.title"), t("settings.retention.desc"))
        _update_combo_labels(
            self.retention_combo,
            {
                "7d": t("option.retention.7d"),
                "30d": t("option.retention.30d"),
                "unlimited": t("option.retention.unlimited"),
            },
        )

        self.reset_settings_btn.setText(t("settings.reset_all_btn"))
        self.reset_ai_btn.setText(t("settings.reset_ai_btn"))
        self.search_box.retranslate_ui(self.loc)
        self.empty_state_label.setText(t("settings.search.empty"))
        if self.search_input.text().strip():
            self.filter_settings(self.search_input.text())

    def confirm_reset_settings(self, *, ask_user: bool = True) -> bool:
        if ask_user:
            reply = QMessageBox.question(
                self,
                self.loc.t("dialog.reset_all.title"),
                self.loc.t("dialog.reset_all.body"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return False
        self.settings.reset_to_defaults()
        return True

    def confirm_reset_ai_data(self, *, ask_user: bool = True) -> bool:
        if ask_user:
            reply = QMessageBox.question(
                self,
                self.loc.t("dialog.reset_ai.title"),
                self.loc.t("dialog.reset_ai.body"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return False
        self.settings.request_ai_data_reset()
        return True

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.search_box.apply_theme(tokens)
        for card in self._cards:
            card.apply_theme(tokens)
        for acc in self._accordions:
            acc.apply_theme(tokens)
        for toggle in self._toggles:
            toggle.apply_theme(tokens)
        for combo in self.findChildren(StyledComboBox):
            combo.apply_theme(tokens)
        for slider in self.findChildren(SliderSpinControl):
            slider.apply_theme(tokens)
        self._refresh_color_swatches()
