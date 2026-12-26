"""Tema renk ve ölçü token tanımları.

Koyu tema (`DARK_TOKENS`) mor alt ton içermeyen saf siyah / nötr koyu gri
palettir. Açık tema (`LIGHT_TOKENS`) mor alt ton içermeyen saf beyaz / nötr
açık gri palettir.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication

from ui.theme.platform_effects import resolve_accent_color


@dataclass(frozen=True)
class ThemeTokens:
    """Tüm arayüz bileşenlerinin paylaştığı görsel token kümesi."""

    mode: str
    is_dark: bool

    # Yüzeyler
    shell_top_left: str
    shell_top_right: str
    sidebar: str
    content: str
    settings_bg: str
    settings_card: str
    input_bg: str
    input_focus: str
    control_bg: str
    control_hover: str
    hover_sidebar: str
    hover_row: str
    window_border: str

    # Kenarlıklar
    border_subtle: str
    border_control: str

    # Metinler
    text_primary: str
    text_secondary: str
    text_disabled: str

    # Vurgu
    accent_primary: str
    accent_link: str
    accent_on_fill: str

    # Semantik & grafik renkleri
    status_eco: str
    status_suspended: str
    heatmap_low: str
    heatmap_mid: str
    heatmap_high: str
    chart_cpu: str
    chart_memory: str
    chart_disk: str
    chart_network: str
    chart_gpu: str
    chart_grid: str
    scrollbar_thumb: str
    scrollbar_thumb_hover: str


DARK_TOKENS = ThemeTokens(
    mode="dark",
    is_dark=True,
    shell_top_left="#0D0D0D",
    shell_top_right="#0D0D0D",
    sidebar="#0E0E0E",
    content="#000000",
    settings_bg="#0A0A0A",
    settings_card="#141414",
    input_bg="#121212",
    input_focus="#080808",
    control_bg="#1C1C1C",
    control_hover="#262626",
    hover_sidebar="#1F1F1F",
    hover_row="#1A1A1A",
    window_border="#2A2A2A",
    border_subtle="#242424",
    border_control="#363636",
    text_primary="#FFFFFF",
    text_secondary="#A3A3A3",
    text_disabled="#666666",
    accent_primary="#4CC24E",
    accent_link="#6CCB6F",
    accent_on_fill="#111111",
    status_eco="#57C85B",
    status_suspended="#D8AE30",
    heatmap_low="#1A281C",
    heatmap_mid="#1F4F24",
    heatmap_high="#235D28",
    chart_cpu="#4DA6FF",
    chart_memory="#B565D8",
    chart_disk="#4CAF50",
    chart_network="#B57A50",
    chart_gpu="#B855B8",
    chart_grid="#262626",
    scrollbar_thumb="#454545",
    scrollbar_thumb_hover="#616161",
)

# Saf beyaz / nötr açık gri tema paleti (sıfır mor alt ton).
LIGHT_TOKENS = ThemeTokens(
    mode="light",
    is_dark=False,
    shell_top_left="#F5F5F5",
    shell_top_right="#F5F5F5",
    sidebar="#F5F5F5",
    content="#FFFFFF",
    settings_bg="#FFFFFF",
    settings_card="#FAFAFA",
    input_bg="#FFFFFF",
    input_focus="#FFFFFF",
    control_bg="#F2F2F2",
    control_hover="#E8E8E8",
    hover_sidebar="#EAEAEA",
    hover_row="#F0F0F0",
    window_border="#D4D4D4",
    border_subtle="#E0E0E0",
    border_control="#CCCCCC",
    text_primary="#111111",
    text_secondary="#555555",
    text_disabled="#999999",
    accent_primary="#2E9D31",
    accent_link="#237D26",
    accent_on_fill="#FFFFFF",
    status_eco="#2E9D31",
    status_suspended="#B28710",
    heatmap_low="#E5F4E6",
    heatmap_mid="#BCE4BE",
    heatmap_high="#8BD18F",
    chart_cpu="#1F7AE0",
    chart_memory="#8E42B3",
    chart_disk="#2E8B34",
    chart_network="#9C5D34",
    chart_gpu="#9B379B",
    chart_grid="#E0E0E0",
    scrollbar_thumb="#CCCCCC",
    scrollbar_thumb_hover="#A3A3A3",
)

ACCENT_PRESETS: list[tuple[str, str]] = [
    ("Yeşil (Varsayılan)", "#4CC24E"),
    ("Mavi", "#4DA6FF"),
    ("Mor", "#B565D8"),
    ("Amber", "#D8AE30"),
    ("Turkuaz", "#38BDF8"),
]


def _compute_link_color(accent_hex: str, is_dark: bool) -> str:
    color = QColor(accent_hex)
    if not color.isValid():
        return DARK_TOKENS.accent_link if is_dark else LIGHT_TOKENS.accent_link
    return color.lighter(118).name() if is_dark else color.darker(118).name()


def _compute_on_fill(accent_hex: str) -> str:
    color = QColor(accent_hex)
    if not color.isValid():
        return "#111111"
    luminance = (0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()) / 255.0
    return "#111111" if luminance > 0.55 else "#FFFFFF"


def detect_system_is_dark() -> bool:
    """Sistem temasının koyu olup olmadığını Qt 6.5+ `styleHints` ile tespit eder."""
    hints = QGuiApplication.styleHints() if QGuiApplication.instance() is not None else None
    if hints is not None and hasattr(hints, "colorScheme"):
        try:
            scheme = hints.colorScheme()
            if scheme == Qt.ColorScheme.Light:
                return False
            if scheme == Qt.ColorScheme.Dark:
                return True
        except Exception:
            pass
    return True


def resolve_tokens(
    theme_mode: str = "dark",
    accent_color: str = "#4CC24E",
    *,
    accent_source: str | None = None,
    custom_accent_color: str | None = None,
    force_refresh_system_accent: bool = False,
) -> ThemeTokens:
    """Tema modu ve vurgu rengi kaynağına göre aktif token kümesini döndürür."""
    normalized = (theme_mode or "dark").lower()
    if normalized == "light":
        base = LIGHT_TOKENS
    elif normalized == "system":
        base = DARK_TOKENS if detect_system_is_dark() else LIGHT_TOKENS
    else:
        base = DARK_TOKENS

    if accent_source is not None:
        accent = resolve_accent_color(
            accent_source,
            custom_accent_color or accent_color,
            force_refresh=force_refresh_system_accent,
        )
    else:
        accent = accent_color if QColor(accent_color).isValid() else base.accent_primary

    return replace(
        base,
        accent_primary=accent,
        accent_link=_compute_link_color(accent, base.is_dark),
        accent_on_fill=_compute_on_fill(accent),
    )
