"""`task-manager-design-skill` token'larından dinamik QSS üreten modül."""

from __future__ import annotations

from ui.theme.tokens import ThemeTokens


def build_stylesheet(tokens: ThemeTokens) -> str:
    """Verilen `ThemeTokens` kümesi için uygulama genel QSS stilini döndürür."""
    t = tokens
    return f"""
QWidget {{
    font-family: "Segoe UI Variable Text", "Segoe UI", "Inter", "Ubuntu", sans-serif;
    color: {t.text_primary};
    font-size: 13px;
}}

QMainWindow {{
    background: transparent;
    border: none;
}}

QFrame#MainShell {{
    background-color: {t.content};
    border: none;
    border-radius: 14px;
}}

QFrame#MainShell[is_max="true"] {{
    border-radius: 0px;
}}

/* Başlık Çubuğu */
QFrame#TitleBar {{
    background: qlineargradient(
        x1: 0, y1: 0, x2: 1, y2: 0,
        stop: 0 {t.shell_top_left},
        stop: 1 {t.shell_top_right}
    );
    border: none;
    border-bottom: 1px solid {t.border_subtle};
    border-top-left-radius: 14px;
    border-top-right-radius: 14px;
}}

QFrame#TitleBar[is_max="true"] {{
    border-top-left-radius: 0px;
    border-top-right-radius: 0px;
}}

QLabel#TitleBarAppName {{
    font-size: 12px;
    font-weight: 400;
    color: {t.text_primary};
    background: transparent;
}}

QFrame#SearchContainer {{
    background-color: {t.input_bg};
    border: 1px solid {t.border_subtle};
    border-radius: 4px;
}}

QFrame#SearchContainer[focused="true"] {{
    background-color: {t.input_focus};
    border: 1px solid {t.border_subtle};
    border-bottom: 2px solid {t.accent_primary};
}}

QLineEdit#SearchLineEdit {{
    background: transparent;
    border: none;
    color: {t.text_primary};
    font-size: 12.5px;
    padding: 0px 2px;
    selection-background-color: {t.accent_primary};
    selection-color: {t.accent_on_fill};
}}

QToolButton#SearchClearBtn {{
    background: transparent;
    border: none;
    border-radius: 3px;
    padding: 2px;
}}

QToolButton#SearchClearBtn:hover {{
    background-color: {t.hover_sidebar};
}}

QToolButton#WindowControlBtn {{
    background: transparent;
    border: none;
    border-radius: 0px;
}}

QToolButton#WindowControlBtn:hover {{
    background-color: rgba(59, 130, 246, 0.25);
}}

QToolButton#WindowCloseBtn {{
    background: transparent;
    border: none;
    border-top-right-radius: 14px;
    border-top-left-radius: 0px;
    border-bottom-left-radius: 0px;
    border-bottom-right-radius: 0px;
}}

QToolButton#WindowCloseBtn[is_max="true"] {{
    border-top-right-radius: 0px;
}}

QToolButton#WindowCloseBtn:hover {{
    background-color: #E81123;
}}

/* Sol Kenar Çubuğu */
QFrame#Sidebar {{
    background-color: {t.sidebar};
    border: none;
    border-right: 1px solid {t.border_subtle};
    border-bottom-left-radius: 14px;
}}

QFrame#Sidebar[is_max="true"] {{
    border-bottom-left-radius: 0px;
}}

QToolButton#SidebarToggleBtn {{
    background: transparent;
    border: none;
    border-radius: 4px;
    padding: 6px;
}}

QToolButton#SidebarToggleBtn:hover {{
    background-color: {t.hover_sidebar};
}}

QWidget#NavItem {{
    background: transparent;
    border: none;
    border-radius: 4px;
}}

QWidget#NavItem[hovered="true"] {{
    background-color: {t.hover_sidebar};
}}

QWidget#NavItem[active="true"] {{
    background-color: {t.hover_sidebar};
}}

QLabel#NavItemLabel {{
    font-size: 13.5px;
    color: {t.text_primary};
    background: transparent;
}}

/* Ana İçerik ve Sayfa Kabukları */
QStackedWidget#ContentStack {{
    background-color: {t.content};
    border: none;
    border-bottom-right-radius: 14px;
}}

QStackedWidget#ContentStack[is_max="true"] {{
    border-bottom-right-radius: 0px;
}}

QWidget#ContentPage {{
    background-color: {t.content};
    border-bottom-right-radius: 14px;
}}

QWidget#ContentPage[is_max="true"] {{
    border-bottom-right-radius: 0px;
}}

QFrame#CommandBar {{
    background-color: {t.content};
    border: none;
    border-bottom: 1px solid {t.border_subtle};
}}

QLabel#PageTitle {{
    font-size: 21px;
    font-weight: 600;
    color: {t.text_primary};
    background: transparent;
}}

QToolButton#CommandBarBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
    color: {t.text_primary};
    font-size: 13px;
    padding: 5px 10px;
}}

QToolButton#CommandBarBtn:hover:enabled {{
    background-color: {t.hover_row};
    border: 1px solid {t.border_subtle};
}}

QToolButton#CommandBarBtn:disabled {{
    color: {t.text_disabled};
}}

/* Kalıp A: Veri Tablosu */
QTableView#DataTable, QTableWidget#DataTable {{
    background-color: {t.content};
    border: none;
    gridline-color: {t.border_subtle};
    color: {t.text_primary};
    font-size: 13px;
    selection-background-color: {t.hover_row};
    selection-color: {t.text_primary};
    outline: 0;
}}

QTableView#DataTable::item, QTableWidget#DataTable::item {{
    padding: 0px 8px;
    border-bottom: 1px solid {t.border_subtle};
}}

QTableView#DataTable::item:hover, QTableWidget#DataTable::item:hover {{
    background-color: {t.hover_row};
}}

QTableView#DataTable::item:selected, QTableWidget#DataTable::item:selected {{
    background-color: {t.hover_sidebar};
    color: {t.text_primary};
}}

QHeaderView::section {{
    background-color: {t.content};
    color: {t.text_secondary};
    font-size: 12px;
    font-weight: 600;
    border: none;
    border-right: 1px solid {t.border_subtle};
    border-bottom: 1px solid {t.border_subtle};
    padding: 8px 10px;
}}

QHeaderView::section:hover {{
    background-color: {t.hover_row};
    color: {t.text_primary};
}}

/* Kalıp B: Kaynak Seçici */
QFrame#ResourceSelectorItem {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
}}

QFrame#ResourceSelectorItem[active="true"] {{
    background-color: {t.hover_sidebar};
    border: 1px solid {t.border_subtle};
}}

QFrame#ResourceSelectorItem:hover {{
    background-color: {t.hover_row};
}}

QScrollArea#PerfLeftScroll, QWidget#PerfLeftContent {{
    background-color: {t.content};
    border: none;
    border-right: 1px solid {t.border_subtle};
}}

QScrollArea#PerfLeftScroll {{
    border-right: 1px solid {t.border_subtle};
}}

QWidget#PerfLeftContent {{
    border-right: none;
}}

QScrollArea#PerfDetailScroll, QWidget#PerfDetailContent {{
    background-color: {t.content};
    border: none;
}}

QLabel#PerfHeaderTitle {{
    font-size: 22px;
    font-weight: 600;
    color: {t.text_primary};
    background: transparent;
}}

QLabel#PerfModelLabel {{
    font-size: 14px;
    font-weight: 400;
    color: {t.text_secondary};
    background: transparent;
}}

QLabel#PerfSubChartTitle {{
    font-size: 12px;
    font-weight: 500;
    color: {t.text_secondary};
    background: transparent;
}}

QLabel#PerfMetricCaption {{
    font-size: 11.5px;
    color: {t.text_secondary};
    background: transparent;
}}

QLabel#PerfMetricValue {{
    font-size: 20px;
    font-weight: 500;
    color: {t.text_primary};
    background: transparent;
}}

QLabel#PerfSpecKey {{
    font-size: 12px;
    color: {t.text_secondary};
    background: transparent;
}}

QLabel#PerfSpecValue {{
    font-size: 12px;
    font-weight: 500;
    color: {t.text_primary};
    background: transparent;
}}

/* AI Sekmesi Özet ve Mod Rozetleri */
QLabel#AiModeBadge {{
    font-size: 11.5px;
    font-weight: 600;
    color: {t.accent_link};
    background-color: {t.control_bg};
    border: 1px solid {t.accent_primary};
    border-radius: 4px;
    padding: 3px 9px;
}}

QLabel#DbStatusBadge {{
    font-size: 11.5px;
    font-weight: 500;
    color: {t.text_secondary};
    background-color: {t.control_bg};
    border: 1px solid {t.border_control};
    border-radius: 4px;
    padding: 3px 9px;
}}

QLabel#DbStatusBadge[state="up_to_date"],
QLabel#DbStatusBadge[state="updated"] {{
    color: {t.accent_link};
    border-color: {t.accent_primary};
}}

QLabel#DbStatusBadge[state="checking"] {{
    color: {t.text_primary};
    border-color: {t.text_secondary};
}}

QLabel#DbStatusBadge[state="error"] {{
    color: {t.status_suspended};
    border-color: {t.status_suspended};
}}

QFrame#AiSummaryCard {{
    background-color: {t.settings_card};
    border: 1px solid {t.border_subtle};
    border-radius: 6px;
}}

QFrame#AiSummaryCard:hover {{
    background-color: {t.hover_row};
    border-color: {t.border_control};
}}

QFrame#AiSummaryCard[active="true"] {{
    background-color: {t.hover_sidebar};
    border: 1px solid {t.accent_primary};
}}

QToolButton#AiViewToggleBtn {{
    background-color: {t.control_bg};
    border: 1px solid {t.border_control};
    border-radius: 4px;
    color: {t.text_secondary};
    font-size: 12px;
    padding: 5px 12px;
}}

QToolButton#AiViewToggleBtn:hover {{
    background-color: {t.control_hover};
    color: {t.text_primary};
}}

QToolButton#AiViewToggleBtn:checked {{
    background-color: {t.hover_sidebar};
    border-color: {t.accent_primary};
    color: {t.text_primary};
    font-weight: 600;
}}

QFrame#InAppBanner {{
    background-color: {t.settings_card};
    border: none;
    border-bottom: 1px solid {t.border_subtle};
}}

QFrame#InAppBanner[level="warning"] {{
    border-bottom: 1px solid {t.status_suspended};
}}

QLabel#InAppBannerTitle {{
    font-size: 12.5px;
    font-weight: 600;
    color: {t.text_primary};
    background: transparent;
}}

QLabel#InAppBannerBody {{
    font-size: 12px;
    color: {t.text_secondary};
    background: transparent;
}}

QLabel#MutedLabel {{
    font-size: 11.5px;
    color: {t.text_secondary};
    background: transparent;
}}

/* Kalıp C: Ayarlar Ekranı */
QFrame#SettingsHeaderBar {{
    background-color: {t.settings_bg};
    border: none;
    border-bottom: 1px solid {t.border_subtle};
}}

QFrame#SettingsSearchBox {{
    background-color: {t.input_bg};
    border: 1px solid {t.border_control};
    border-radius: 6px;
}}

QFrame#SettingsSearchBox[focused="true"] {{
    background-color: {t.input_focus};
    border: 1.5px solid {t.accent_primary};
}}

QLineEdit#SettingsSearchEdit {{
    background: transparent;
    border: none;
    color: {t.text_primary};
    font-size: 13px;
    padding: 0px 2px;
    selection-background-color: {t.accent_primary};
    selection-color: {t.accent_on_fill};
}}

QToolButton#SettingsSearchClearBtn {{
    background: transparent;
    border: none;
    border-radius: 4px;
    padding: 2px;
}}

QToolButton#SettingsSearchClearBtn:hover {{
    background-color: {t.hover_sidebar};
}}

QLabel#SettingsEmptyState {{
    font-size: 14px;
    color: {t.text_secondary};
    background: transparent;
    padding: 48px 16px;
}}

QScrollArea#SettingsScrollArea, QWidget#SettingsScrollContent {{
    background-color: {t.settings_bg};
    border: none;
    border-bottom-right-radius: 14px;
}}

QScrollArea#SettingsScrollArea[is_max="true"], QWidget#SettingsScrollContent[is_max="true"] {{
    border-bottom-right-radius: 0px;
}}

QLabel#SettingsSectionHeader {{
    font-size: 14px;
    font-weight: 600;
    color: {t.text_primary};
    background: transparent;
    padding-top: 2px;
    padding-bottom: 4px;
}}

QFrame#SettingsCard {{
    background-color: {t.settings_card};
    border: 1px solid {t.border_subtle};
    border-radius: 7px;
}}

QFrame#SettingsCard[clickable="true"]:hover {{
    border-color: {t.border_control};
}}

QLabel#CardTitle {{
    font-size: 13px;
    font-weight: 500;
    color: {t.text_primary};
    background: transparent;
}}

QLabel#CardTitle:disabled {{
    color: {t.text_disabled};
}}

QLabel#CardDescription {{
    font-size: 11.5px;
    color: {t.text_secondary};
    background: transparent;
}}

QLabel#CardDescription:disabled {{
    color: {t.text_disabled};
}}

QFrame#CardDivider {{
    background-color: {t.border_subtle};
    border: none;
    max-height: 1px;
    min-height: 1px;
}}

QLabel#AccordionCountLabel {{
    font-size: 11.5px;
    color: {t.text_secondary};
    background: transparent;
}}

QWidget#AccordionHeader {{
    background: transparent;
}}

QWidget#AccordionListRow {{
    background: transparent;
}}

QLabel#AccordionItemText {{
    font-size: 13px;
    color: {t.text_primary};
    background: transparent;
}}

/* Form Kontrolleri */
QComboBox {{
    background-color: {t.control_bg};
    border: 1px solid {t.border_control};
    border-radius: 4px;
    color: {t.text_primary};
    font-size: 13px;
    padding: 4px 28px 4px 10px;
    min-width: 185px;
    min-height: 22px;
}}

QComboBox:hover {{
    background-color: {t.control_hover};
}}

QComboBox:focus {{
    border: 1px solid {t.accent_primary};
}}

QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 26px;
    border: none;
    background: transparent;
}}

QComboBox::down-arrow {{
    image: none;
    width: 0px;
    height: 0px;
}}

QComboBox QAbstractItemView {{
    background-color: {t.settings_card};
    border: 1px solid {t.border_control};
    border-radius: 4px;
    color: {t.text_primary};
    selection-background-color: {t.hover_sidebar};
    selection-color: {t.text_primary};
    padding: 4px;
    outline: 0;
}}

QSpinBox {{
    background-color: {t.control_bg};
    border: 1px solid {t.border_control};
    border-radius: 4px;
    color: {t.text_primary};
    font-size: 13px;
    padding: 4px 22px 4px 8px;
    min-width: 72px;
    max-width: 84px;
    min-height: 22px;
}}

QSpinBox:focus {{
    border: 1px solid {t.accent_primary};
}}

QSpinBox:disabled {{
    color: {t.text_disabled};
    border-color: {t.border_subtle};
}}

QSpinBox::up-button, QSpinBox::down-button {{
    width: 20px;
    border: none;
    background: transparent;
}}

QSpinBox::up-arrow, QSpinBox::down-arrow {{
    image: none;
    width: 0px;
    height: 0px;
}}

QLineEdit#SettingsInput {{
    background-color: {t.input_bg};
    border: 1px solid {t.border_control};
    border-radius: 4px;
    color: {t.text_primary};
    font-size: 13px;
    padding: 5px 10px;
    min-height: 20px;
}}

QLineEdit#SettingsInput:focus {{
    background-color: {t.input_focus};
    border: 1px solid {t.border_control};
    border-bottom: 2px solid {t.accent_primary};
}}

QPushButton#SecondaryButton {{
    background-color: {t.control_bg};
    border: 1px solid {t.border_control};
    border-radius: 4px;
    color: {t.text_primary};
    font-size: 13px;
    padding: 6px 14px;
    min-height: 18px;
}}

QPushButton#SecondaryButton:hover:enabled {{
    background-color: {t.control_hover};
}}

QPushButton#SecondaryButton:disabled {{
    color: {t.text_disabled};
    border-color: {t.border_subtle};
}}

QPushButton#RowRemoveButton {{
    background: transparent;
    border: 1px solid {t.border_control};
    border-radius: 4px;
    color: {t.text_secondary};
    font-size: 12px;
    padding: 3px 10px;
}}

QPushButton#RowRemoveButton:hover {{
    background-color: {t.control_hover};
    color: {t.text_primary};
}}

QPushButton#ColorSwatchBtn {{
    border: 1px solid {t.border_control};
    border-radius: 4px;
    min-width: 28px;
    max-width: 28px;
    min-height: 28px;
    max-height: 28px;
}}

QPushButton#ColorSwatchBtn:hover:enabled {{
    border: 2px solid {t.text_primary};
}}

QSlider::groove:horizontal {{
    border: none;
    height: 4px;
    background: {t.border_control};
    border-radius: 2px;
}}

QSlider::sub-page:horizontal {{
    background: {t.accent_primary};
    border-radius: 2px;
}}

QSlider::sub-page:horizontal:disabled {{
    background: {t.text_disabled};
}}

QSlider::handle:horizontal {{
    background: {t.accent_primary};
    border: 2px solid {t.settings_card};
    width: 14px;
    height: 14px;
    margin: -6px 0;
    border-radius: 8px;
}}

QSlider::handle:horizontal:disabled {{
    background: {t.text_disabled};
}}

QCheckBox {{
    spacing: 10px;
    color: {t.text_primary};
    font-size: 13px;
}}

QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 4px;
    border: 1px solid {t.text_secondary};
    background-color: transparent;
}}

QCheckBox::indicator:checked {{
    background-color: {t.accent_primary};
    border-color: {t.accent_primary};
}}

QCheckBox:disabled {{
    color: {t.text_disabled};
}}

/* İnce Dikey / Yatay Kaydırma Çubuğu (4px-6px) */
QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 2px 0px;
}}

QScrollBar::handle:vertical {{
    background: {t.scrollbar_thumb};
    border-radius: 3px;
    min-height: 28px;
}}

QScrollBar::handle:vertical:hover {{
    background: {t.scrollbar_thumb_hover};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 6px;
    margin: 0px 2px;
}}

QScrollBar::handle:horizontal {{
    background: {t.scrollbar_thumb};
    border-radius: 3px;
    min-width: 28px;
}}

QScrollBar::handle:horizontal:hover {{
    background: {t.scrollbar_thumb_hover};
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0px;
}}

/* İpuçları ve Diyaloglar */
QToolTip {{
    background-color: {t.settings_card};
    color: {t.text_primary};
    border: 1px solid {t.border_control};
    border-radius: 4px;
    padding: 4px 8px;
    font-size: 12px;
}}

QMessageBox {{
    background-color: {t.settings_card};
    color: {t.text_primary};
}}

QMenu {{
    background-color: {t.settings_card};
    border: 1px solid {t.border_control};
    border-radius: 6px;
    padding: 4px;
    color: {t.text_primary};
}}

QMenu::item {{
    padding: 6px 14px 6px 10px;
    border-radius: 4px;
    font-size: 13px;
}}

QMenu::item:selected {{
    background-color: {t.hover_sidebar};
    color: {t.text_primary};
}}

QMenu::item:disabled {{
    color: {t.text_disabled};
}}

QMenu::separator {{
    height: 1px;
    background-color: {t.border_subtle};
    margin: 4px 6px;
}}
"""
