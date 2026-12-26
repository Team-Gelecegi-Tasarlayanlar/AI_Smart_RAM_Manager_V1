"""Görünümler arasında paylaşılan ortak UI yardımcı fonksiyonları (`ui/widgets/common.py`)."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QToolButton


def make_command_btn(
    text: str,
    icon_name: str,
    enabled: bool = True,
) -> QToolButton:
    """Kalıp A/B komut çubukları için standart ikonik `QToolButton` oluşturur."""
    btn = QToolButton()
    btn.setObjectName("CommandBarBtn")
    btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    btn.setText(text)
    btn.setIconSize(QSize(16, 16))
    btn.setEnabled(enabled)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setProperty("icon_name", icon_name)
    return btn


def normalize_search(text: str) -> str:
    """Türkçe `İ`/`I`/`ı` harflerini güvenli biçimde küçük harfe çevirip arama metni üretir."""
    return (
        (text or "")
        .replace("İ", "i")
        .replace("I", "i")
        .replace("ı", "i")
        .lower()
        .replace("\u0307", "")
    )
