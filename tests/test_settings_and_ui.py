"""SettingsManager, LocalizationManager, Rounded Window, Animations & Live OS Accent testleri."""

from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QParallelAnimationGroup, QPoint, QPointF, QPropertyAnimation, Qt
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QToolButton, QWidget

from core.process_manager import ProcessManager
from services.localization_service import LocalizationManager
from services.settings_service import (
    DEFAULT_SETTINGS_FILE,
    SettingsManager,
    filter_user_whitelist,
    filter_whitelist_for_os,
)
from ui.main_window import MainWindow
from ui.theme import platform_effects, tokens as theme_tokens
from ui.theme.icons import APP_LOGO_ICO, APP_LOGO_PNG, load_app_icon, load_app_logo_pixmap
from ui.theme.tokens import DARK_TOKENS, LIGHT_TOKENS, resolve_tokens
from ui.theme.platform_effects import (
    GNOME_DEFAULT_ACCENT,
    KDE_DEFAULT_ACCENT,
    TASK_MANAGER_GREEN,
    WINDOWS_DEFAULT_ACCENT,
    read_system_accent_color,
    resolve_accent_color,
)
from ui.widgets.color_wheel_dialog import ColorWheelDialog
from ui.widgets.settings_cards import (
    AccordionListCard,
    AnimatedSlider,
    NoWheelSlider,
    StyledComboBox,
    StyledSpinBox,
)


@pytest.fixture
def settings_manager(tmp_path: Path, qapp: QApplication) -> SettingsManager:
    user_settings = tmp_path / "settings.json"
    return SettingsManager(
        default_settings_path=DEFAULT_SETTINGS_FILE,
        settings_path=user_settings,
    )


@pytest.fixture
def main_window(settings_manager: SettingsManager, qapp: QApplication) -> MainWindow:
    loc = LocalizationManager(initial_language=str(settings_manager.get("app.language", "tr")))
    win = MainWindow(settings_manager=settings_manager, localization=loc, initial_tab="settings")
    win.show()
    qapp.processEvents()
    yield win
    win.close()
    win.deleteLater()


def _send_left_click(widget: QWidget, pos: QPoint | None = None) -> None:
    target = pos if pos is not None else QPoint(24, widget.height() // 2)
    global_pt = QPointF(widget.mapToGlobal(target))
    press = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(target),
        global_pt,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    release = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(target),
        global_pt,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(widget, press)
    QApplication.sendEvent(widget, release)


def _send_hover_enter(widget: QWidget) -> None:
    QApplication.sendEvent(widget, QEvent(QEvent.Type.Enter))


def _send_hover_leave(widget: QWidget) -> None:
    QApplication.sendEvent(widget, QEvent(QEvent.Type.Leave))


def test_profile_and_aero_removed_and_flat_migration(tmp_path: Path, qapp: QApplication) -> None:
    default_data = json.loads(DEFAULT_SETTINGS_FILE.read_text(encoding="utf-8"))
    assert "profiles" not in default_data
    assert "profile" not in default_data["appearance"]
    assert not any("aero" in k.lower() for k in default_data["appearance"])

    loc = LocalizationManager()
    for lang in ("tr", "en"):
        keys = loc.keys_for(lang)
        assert not any("profile" in k.lower() for k in keys)
        assert not any("aero" in k.lower() for k in keys)

    user_path = tmp_path / "settings.json"
    user_path.write_text(
        json.dumps(
            {
                "appearance": {
                    "profile": "gaming",
                    "aero_translucent_shell": True,
                    "aero_opacity_percent": 70,
                    "aero_bg_source": "custom",
                    "aero_custom_color": "#112233",
                    "aero_blur_softness": 80,
                    "accent_color": "#4DA6FF",
                },
                "ai": {
                    "intervention_mode": "suggest_and_confirm",
                    "ram_threshold_percent": 82,
                },
                "profiles": {
                    "balanced": {"ai": {"ram_warning_percent": 75}},
                    "user_custom": {"display_name": "Eski"},
                },
            }
        ),
        encoding="utf-8",
    )
    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, user_path)
    assert mgr.get("appearance.window_hover_border_enabled") is True
    assert mgr.get("appearance.accent_source") == "custom"
    assert mgr.get("appearance.custom_accent_color") == "#4DA6FF"
    assert mgr.get("ai.intervention_mode") == "ask_user"
    assert mgr.get("ai.ram_warning_percent") == 82

    saved = json.loads(user_path.read_text(encoding="utf-8"))
    assert "profiles" not in saved
    assert "profile" not in saved["appearance"]
    assert not any("aero" in k.lower() for k in saved["appearance"])

    # Varsayılana sıfırlama tüm ayarları genel varsayılanlara döndürmeli
    mgr.reset_to_defaults()
    assert mgr.get("ai.intervention_mode") == "ask_user"
    assert mgr.get("ai.ram_warning_percent") == 75
    assert mgr.get("appearance.accent_source") == "task_manager_green"
    assert mgr.get("appearance.accent_color") == TASK_MANAGER_GREEN

    # Legacy "manual" migrates cleanly to "never_close"
    legacy_manual_path = tmp_path / "legacy_manual.json"
    legacy_manual_path.write_text(json.dumps({"ai": {"intervention_mode": "manual"}}), encoding="utf-8")
    mgr_manual = SettingsManager(DEFAULT_SETTINGS_FILE, legacy_manual_path)
    assert mgr_manual.get("ai.intervention_mode") == "never_close"
    assert json.loads(legacy_manual_path.read_text(encoding="utf-8"))["ai"]["intervention_mode"] == "never_close"


def test_no_profile_ui_widgets_in_settings_view(main_window: MainWindow) -> None:
    sv = main_window.settings_view
    assert not hasattr(sv, "profile_combo")
    assert not hasattr(sv, "profile_card")
    assert not hasattr(sv, "new_profile_btn")
    assert not hasattr(sv, "save_profile_btn")
    assert not hasattr(sv, "delete_profile_btn")
    assert sv.sec_appearance.text() == "Görünüm"


def test_system_accent_re_reads_live_os_color_without_stale_cache(
    main_window: MainWindow,
    settings_manager: SettingsManager,
    monkeypatch: pytest.MonkeyPatch,
    qapp: QApplication,
) -> None:
    current_os_color = {"hex": "#11AA22"}

    def fake_read_windows() -> tuple[str, str]:
        return (current_os_color["hex"], "mock_windows")

    monkeypatch.setattr(platform_effects, "_read_windows_accent", fake_read_windows)
    monkeypatch.setattr(platform_effects, "detect_desktop_environment", lambda **_kw: "windows")
    platform_effects.clear_system_accent_cache()

    sv = main_window.settings_view
    # 1. Sistem Vurgusu seç -> #11AA22 taze okunup uygulanmalı ve settings.json'a kaydedilmeli
    sv.accent_source_combo.setCurrentIndex(sv.accent_source_combo.findData("system_auto"))
    qapp.processEvents()
    assert settings_manager.get("appearance.accent_color") == "#11AA22"
    assert main_window.current_tokens().accent_primary == "#11AA22"
    assert main_window.sidebar.indicator_pill.color() == "#11AA22"
    saved = json.loads(settings_manager.settings_path.read_text(encoding="utf-8"))
    assert saved["appearance"]["accent_color"] == "#11AA22"

    # 2. Başka bir kaynağa geç, OS rengini değiştir, tekrar Sistem Vurgusu seç -> önbellek baypas edilmeli!
    current_os_color["hex"] = "#FF5500"
    sv.accent_source_combo.setCurrentIndex(sv.accent_source_combo.findData("task_manager_green"))
    qapp.processEvents()
    assert main_window.current_tokens().accent_primary == TASK_MANAGER_GREEN

    sv.accent_source_combo.setCurrentIndex(sv.accent_source_combo.findData("system_auto"))
    qapp.processEvents()
    assert settings_manager.get("appearance.accent_color") == "#FF5500"
    assert main_window.current_tokens().accent_primary == "#FF5500"
    saved = json.loads(settings_manager.settings_path.read_text(encoding="utf-8"))
    assert saved["appearance"]["accent_color"] == "#FF5500"

    # 3. OS rengi arka planda değişip ApplicationPaletteChange geldiğinde otomatik yenilenmeli
    current_os_color["hex"] = "#9933EE"
    QApplication.sendEvent(main_window, QEvent(QEvent.Type.ApplicationPaletteChange))
    qapp.processEvents()
    assert settings_manager.get("appearance.accent_color") == "#9933EE"
    assert main_window.current_tokens().accent_primary == "#9933EE"
    saved = json.loads(settings_manager.settings_path.read_text(encoding="utf-8"))
    assert saved["appearance"]["accent_color"] == "#9933EE"

    # 4. Zaten seçili olan Sistem Vurgusu'na tekrar tıklamak (`activated`) rengi yeniden kontrol etmeli
    current_os_color["hex"] = "#00BCD4"
    sys_idx = sv.accent_source_combo.findData("system_auto")
    sv.accent_source_combo.activated.emit(sys_idx)
    qapp.processEvents()
    assert settings_manager.get("appearance.accent_color") == "#00BCD4"
    assert main_window.current_tokens().accent_primary == "#00BCD4"


def test_rounded_window_and_maximize_restore_corners(
    main_window: MainWindow,
    qapp: QApplication,
) -> None:
    assert bool(main_window.windowFlags() & Qt.WindowType.FramelessWindowHint) is True
    assert main_window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground) is True
    assert main_window.windowOpacity() == 1.0
    assert main_window.border_overlay.corner_radius() == 14.0
    assert main_window._shell.property("is_max") == "false"

    main_window.showMaximized()
    qapp.processEvents()
    main_window._sync_window_corner_state()
    if main_window.isMaximized():
        assert main_window.border_overlay.corner_radius() == 0.0
        assert main_window._shell.property("is_max") == "true"

    main_window.showNormal()
    qapp.processEvents()
    main_window._sync_window_corner_state()
    assert main_window.border_overlay.corner_radius() == 14.0
    assert main_window._shell.property("is_max") == "false"


def test_window_control_hover_border_and_toggle_setting(
    main_window: MainWindow,
    settings_manager: SettingsManager,
    qapp: QApplication,
) -> None:
    tb = main_window.title_bar
    overlay = main_window.border_overlay
    sv = main_window.settings_view
    default_color = main_window.current_tokens().window_border

    _send_hover_enter(tb.close_btn)
    assert overlay.border_color() == "#E81123"
    assert overlay.border_width() == 2.0
    _send_hover_leave(tb.close_btn)
    assert overlay.border_color() == default_color
    assert overlay.border_width() == 1.0

    _send_hover_enter(tb.max_btn)
    assert overlay.border_color() == "#3B82F6"
    assert overlay.border_width() == 2.0
    _send_hover_leave(tb.max_btn)

    _send_hover_enter(tb.min_btn)
    assert overlay.border_color() == "#3B82F6"
    assert overlay.border_width() == 2.0
    _send_hover_leave(tb.min_btn)

    _send_left_click(sv.hover_border_card, QPoint(60, sv.hover_border_card.height() // 2))
    qapp.processEvents()
    assert settings_manager.get("appearance.window_hover_border_enabled") is False

    _send_hover_enter(tb.close_btn)
    assert overlay.border_color() == default_color
    assert overlay.border_width() == 1.0


def test_accent_sources_and_kdeglobals_reader(tmp_path: Path, qapp: QApplication) -> None:
    assert resolve_accent_color("task_manager_green") == TASK_MANAGER_GREEN
    assert resolve_accent_color("windows_default") == WINDOWS_DEFAULT_ACCENT
    assert resolve_accent_color("gnome_default") == GNOME_DEFAULT_ACCENT
    assert resolve_accent_color("kde_default") == KDE_DEFAULT_ACCENT
    assert resolve_accent_color("custom", "#ff3366") == "#FF3366"

    kde_file = tmp_path / "kdeglobals"
    kde_file.write_text("[General]\nAccentColor=12,180,95\n", encoding="utf-8")
    hex_color, source = read_system_accent_color(
        os_override="Linux",
        desktop_override="KDE",
        kdeglobals_path=kde_file,
    )
    assert hex_color == "#0CB45F"
    assert source == "kde_kdeglobals"


def test_color_wheel_dialog_updates_hex(qapp: QApplication) -> None:
    dlg = ColorWheelDialog("#4CC24E")
    dlg.show()
    qapp.processEvents()
    dlg.set_hex("#E04F5F")
    assert dlg.selected_hex() == "#E04F5F"
    assert dlg.hex_input.text() == "#E04F5F"
    dlg.wheel.set_color(QColor("#2299DD"))
    dlg.wheel.set_brightness(80)
    assert QColor(dlg.selected_hex()).isValid()
    dlg.close()
    dlg.deleteLater()


def test_sidebar_indicator_combo_and_slider_animations(
    main_window: MainWindow,
    settings_manager: SettingsManager,
    qapp: QApplication,
) -> None:
    sv = main_window.settings_view
    sb = main_window.sidebar

    assert settings_manager.get("appearance.animations_enabled") is True
    main_window.switch_tab("processes")
    assert sb._indicator_anim.state() == QPropertyAnimation.State.Running
    assert main_window._page_anim is not None

    sv.animations_toggle.click()
    qapp.processEvents()
    assert settings_manager.get("appearance.animations_enabled") is False
    assert sb._indicator_anim.state() != QPropertyAnimation.State.Running
    assert main_window._page_anim is None

    main_window.switch_tab("settings")
    assert sb._indicator_anim.state() != QPropertyAnimation.State.Running
    assert main_window._page_anim is None
    assert sv.warning_threshold.slider._animations_enabled is False
    assert sv.theme_combo._animations_enabled is False


def test_xml_localization_keys_and_live_switching(
    main_window: MainWindow,
    settings_manager: SettingsManager,
    qapp: QApplication,
) -> None:
    loc = main_window.loc
    assert loc.keys_for("tr") == loc.keys_for("en")

    sv = main_window.settings_view
    assert sv.hover_border_card.title_label.text() == "Pencere butonu hover çerçevesi"

    sv.language_combo.setCurrentIndex(sv.language_combo.findData("en"))
    qapp.processEvents()
    assert settings_manager.get("app.language") == "en"
    assert sv.page_title.text() == "Settings"
    assert sv.sec_appearance.text() == "Appearance"
    assert sv.hover_border_card.title_label.text() == "Window button hover border"
    assert sv.reset_settings_btn.text() == "Reset Settings to Defaults"

    sv.language_combo.setCurrentIndex(sv.language_combo.findData("tr"))
    qapp.processEvents()
    assert sv.page_title.text() == "Ayarlar"
    assert sv.reset_settings_btn.text() == "Ayarları Varsayılana Sıfırla"


def test_os_whitelist_filtering_preserves_other_os_entries(
    main_window: MainWindow,
    settings_manager: SettingsManager,
    qapp: QApplication,
) -> None:
    full = settings_manager.get("security.whitelist_apps")
    win_filtered = filter_whitelist_for_os(full, os_name="Windows")
    linux_filtered = filter_whitelist_for_os(full, os_name="Linux")

    for linux_proc in ("systemd", "init", "kthreadd", "Xorg", "wayland", "gnome-shell", "plasmashell"):
        assert linux_proc not in win_filtered
        assert linux_proc in linux_filtered

    for win_proc in ("System", "System Idle Process", "Registry", "explorer.exe", "svchost.exe"):
        assert win_proc not in linux_filtered
        assert win_proc in win_filtered

    # Düşük seviyeli sistem süreçleri kullanıcıya gösterilen listeden gizlenir
    assert filter_user_whitelist(full, os_name="Windows") == []
    assert filter_user_whitelist(full, os_name="Linux") == []

    sv = main_window.settings_view
    assert sv.whitelist_card._items == settings_manager.get_user_visible_whitelist() == []
    for hidden in (
        "System", "System Idle Process", "Registry", "smss.exe", "csrss.exe",
        "wininit.exe", "services.exe", "lsass.exe", "svchost.exe", "explorer.exe",
        "dwm.exe", "systemd", "init", "kthreadd", "Xorg", "wayland",
        "gnome-shell", "plasmashell",
    ):
        assert hidden not in sv.whitelist_card._items

    # Boş durum mesajı TR ve EN
    assert sv.whitelist_card._empty_text == "Kullanıcı tarafından eklenen uygulama yok."
    sv.language_combo.setCurrentIndex(sv.language_combo.findData("en"))
    qapp.processEvents()
    assert sv.whitelist_card._empty_text == "No user-added applications yet."
    sv.language_combo.setCurrentIndex(sv.language_combo.findData("tr"))
    qapp.processEvents()

    # Kullanıcı uygulaması ekleme -> UI'da görünür, gizli sistem kayıtları JSON'da korunur
    sv.whitelist_card.add_input.setText("my_custom_tool")
    sv.whitelist_card.add_btn.click()
    qapp.processEvents()
    assert sv.whitelist_card._items == ["my_custom_tool"]
    after_add = settings_manager.get("security.whitelist_apps")
    assert "my_custom_tool" in after_add
    assert "systemd" in after_add and "explorer.exe" in after_add and "svchost.exe" in after_add

    # Gizli sistem süreçleri remove_list_item ile silinemez
    assert settings_manager.remove_list_item("security.whitelist_apps", "svchost.exe") is False
    assert "svchost.exe" in settings_manager.get("security.whitelist_apps")

    # Kullanıcı uygulaması silme -> UI tekrar boş olur, sistem kayıtları korunur
    assert settings_manager.remove_list_item("security.whitelist_apps", "my_custom_tool") is True
    qapp.processEvents()
    assert sv.whitelist_card._items == []
    after_remove = settings_manager.get("security.whitelist_apps")
    assert "my_custom_tool" not in after_remove
    assert "svchost.exe" in after_remove and "csrss.exe" in after_remove and "lsass.exe" in after_remove

    # Arka plan koruması gizli sistem süreçleri için aktif kalır
    pm = ProcessManager(settings_manager=settings_manager)
    for sys_name in ("svchost.exe", "csrss.exe", "lsass.exe"):
        assert pm.check_protection(9999, sys_name, active_window_pid=1234) == (True, "critical_system")


def test_form_controls_ignore_wheel_and_accordion_no_orphans(qapp: QApplication) -> None:
    def make_wheel() -> QWheelEvent:
        return QWheelEvent(
            QPointF(5.0, 5.0),
            QPointF(5.0, 5.0),
            QPoint(0, 0),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )

    for ctrl in (StyledComboBox(), StyledSpinBox(), NoWheelSlider(Qt.Orientation.Horizontal), AnimatedSlider()):
        ev = make_wheel()
        ctrl.wheelEvent(ev)
        assert ev.isAccepted() is False

    card = AccordionListCard("whitelist", "Test", "Desc", expanded=True)
    card.show()
    qapp.processEvents()
    card.set_items(["app_a.exe", "app_b.exe"])
    qapp.processEvents()
    direct_widgets = card.list_container.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
    assert len(direct_widgets) == 3
    card.close()
    card.deleteLater()


def test_combobox_rapid_popup_open_close_no_freeze(
    main_window: MainWindow,
    settings_manager: SettingsManager,
    qapp: QApplication,
) -> None:
    sv = main_window.settings_view
    combos = sv.findChildren(StyledComboBox)
    assert len(combos) >= 10

    for anim_on in (True, False):
        settings_manager.set("appearance.animations_enabled", anim_on)
        qapp.processEvents()
        for combo in combos:
            combo.showPopup()
            qapp.processEvents()
            popup = combo.view().window()
            assert popup is not None
            assert popup.maximumHeight() == 16777215
            if combo.count() > 1:
                combo.setCurrentIndex((combo.currentIndex() + 1) % combo.count())
                qapp.processEvents()
            combo.hidePopup()
            qapp.processEvents()
            assert popup.maximumHeight() == 16777215
            assert popup.windowOpacity() == 1.0
            assert combo._popup_anim is None


def test_no_redundant_theme_retranslate_or_whitelist_rebuilds(
    main_window: MainWindow,
    settings_manager: SettingsManager,
    qapp: QApplication,
) -> None:
    sv = main_window.settings_view
    counts = {"apply_theme": 0, "retranslate": 0, "wl_rebuilds": 0}

    orig_at = main_window.apply_theme
    orig_ret = sv.retranslate_ui
    orig_wl_clear = sv.whitelist_card.list_layout.takeAt

    main_window.apply_theme = lambda: (counts.__setitem__("apply_theme", counts["apply_theme"] + 1), orig_at())[1]
    sv.retranslate_ui = lambda *a, **kw: (counts.__setitem__("retranslate", counts["retranslate"] + 1), orig_ret(*a, **kw))[1]
    sv.whitelist_card.list_layout.takeAt = lambda i: (counts.__setitem__("wl_rebuilds", counts["wl_rebuilds"] + 1), orig_wl_clear(i))[1]

    for k in counts:
        counts[k] = 0
    sv.theme_combo.setCurrentIndex(sv.theme_combo.findData("light"))
    qapp.processEvents()
    assert counts["apply_theme"] == 1
    assert counts["wl_rebuilds"] == 0

    for k in counts:
        counts[k] = 0
    sv.language_combo.setCurrentIndex(sv.language_combo.findData("en"))
    qapp.processEvents()
    assert counts["retranslate"] == 1

    for k in counts:
        counts[k] = 0
    sv.termination_combo.setCurrentIndex(sv.termination_combo.findData("direct_kill"))
    qapp.processEvents()
    assert counts["wl_rebuilds"] == 0
    assert counts["apply_theme"] == 0

    for k in counts:
        counts[k] = 0
    sv.intervention_combo.setCurrentIndex(sv.intervention_combo.findData("never_close"))
    qapp.processEvents()
    assert counts["apply_theme"] == 0
    assert [sv.intervention_combo.itemData(i) for i in range(sv.intervention_combo.count())] == [
        "ask_user",
        "auto",
        "never_close",
    ]
    assert [sv.intervention_combo.itemText(i) for i in range(sv.intervention_combo.count())] == [
        "Ask User",
        "Automatic",
        "Never Close",
    ]
    sv.language_combo.setCurrentIndex(sv.language_combo.findData("tr"))
    qapp.processEvents()
    assert [sv.intervention_combo.itemText(i) for i in range(sv.intervention_combo.count())] == [
        "Kullanıcıya Sor",
        "Otomatik",
        "Hiç Kapatma",
    ]


def test_animated_maximize_restore_and_double_click(
    main_window: MainWindow,
    settings_manager: SettingsManager,
    qapp: QApplication,
) -> None:
    tb = main_window.title_bar
    overlay = main_window.border_overlay
    normal_geom = main_window.geometry()
    avail_geom = main_window._available_screen_geometry()

    settings_manager.set("appearance.animations_enabled", True)
    tb.max_btn.click()
    assert isinstance(main_window._window_anim, QPropertyAnimation)
    assert main_window._window_anim.state() == QPropertyAnimation.State.Running
    assert main_window.isMaximized() is True
    assert overlay.corner_radius() == 0.0
    assert main_window._shell.property("is_max") == "true"

    main_window._stop_window_anim(snap_to_target=True)
    assert main_window.width() == max(avail_geom.width(), main_window.minimumWidth())
    assert main_window.height() == max(avail_geom.height(), main_window.minimumHeight())

    pt = QPointF(tb.width() / 2.0, tb.height() / 2.0)
    dbl = QMouseEvent(
        QEvent.Type.MouseButtonDblClick,
        pt,
        QPointF(tb.mapToGlobal(pt.toPoint())),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(tb, dbl)
    assert isinstance(main_window._window_anim, QPropertyAnimation)
    assert main_window._window_anim.state() == QPropertyAnimation.State.Running
    assert main_window.isMaximized() is False
    assert overlay.corner_radius() == 14.0
    assert main_window._shell.property("is_max") == "false"

    main_window._stop_window_anim(snap_to_target=True)
    assert main_window.geometry() == normal_geom

    settings_manager.set("appearance.animations_enabled", False)
    tb.max_btn.click()
    assert main_window._window_anim is None
    assert main_window.isMaximized() is True
    assert overlay.corner_radius() == 0.0

    tb.max_btn.click()
    assert main_window._window_anim is None
    assert main_window.isMaximized() is False
    assert overlay.corner_radius() == 14.0


def test_animated_minimize_respects_animations_enabled(
    main_window: MainWindow,
    settings_manager: SettingsManager,
    qapp: QApplication,
) -> None:
    tb = main_window.title_bar
    settings_manager.set("appearance.animations_enabled", True)
    tb.min_btn.click()
    assert isinstance(main_window._window_anim, QParallelAnimationGroup)
    assert main_window._pending_minimize is True
    main_window._stop_window_anim(snap_to_target=False)
    assert main_window.windowOpacity() == 1.0

    settings_manager.set("appearance.animations_enabled", False)
    tb.min_btn.click()
    assert main_window._window_anim is None
    assert main_window.windowOpacity() == 1.0


def test_shell_rules_and_contextual_search(main_window: MainWindow, qapp: QApplication) -> None:
    assert main_window.title_bar.is_search_visible() is False
    assert main_window.settings_view.findChildren(QToolButton, "CommandBarBtn") == []

    main_window.switch_tab("processes", animate=False)
    assert main_window.title_bar.is_search_visible() is True
    assert main_window.processes_view.end_task_btn.isEnabled() is False

    main_window.switch_tab("performance", animate=False)
    assert main_window.title_bar.is_search_visible() is False

    main_window.switch_tab("startup", animate=False)
    assert main_window.title_bar.is_search_visible() is True


def test_titlebar_double_click_and_drag_threshold(
    main_window: MainWindow,
    settings_manager: SettingsManager,
    qapp: QApplication,
) -> None:
    tb = main_window.title_bar
    settings_manager.set("appearance.animations_enabled", False)
    assert main_window.isMaximized() is False

    # Spy on windowHandle().startSystemMove() so press must NOT call it immediately
    move_calls = {"count": 0}
    wh = main_window.windowHandle()
    orig_start_move = wh.startSystemMove if wh is not None else None
    if wh is not None:
        wh.startSystemMove = lambda: (move_calls.__setitem__("count", move_calls["count"] + 1), False)[1]

    try:
        pt = QPointF(tb.width() / 2.0, tb.height() / 2.0)
        gp = QPointF(tb.mapToGlobal(pt.toPoint()))

        # Single press does NOT invoke startSystemMove immediately (prevents swallowing double-click)
        QApplication.sendEvent(
            tb,
            QMouseEvent(
                QEvent.Type.MouseButtonPress,
                pt,
                gp,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        assert move_calls["count"] == 0
        assert tb._press_global_pos is not None

        # Double-click from normal state cleanly maximizes
        QApplication.sendEvent(
            tb,
            QMouseEvent(
                QEvent.Type.MouseButtonDblClick,
                pt,
                gp,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        assert main_window.isMaximized() is True
        assert tb._press_global_pos is None
        assert tb._drag_pos is None

        # Restore back to normal state to test drag threshold
        tb.max_btn.click()
        assert main_window.isMaximized() is False
        start_pos = main_window.pos()

        QApplication.sendEvent(
            tb,
            QMouseEvent(
                QEvent.Type.MouseButtonPress,
                pt,
                gp,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        # Small move below threshold should not move window or start system move
        gp_small = QPointF(gp.x() + 1.0, gp.y() + 1.0)
        QApplication.sendEvent(
            tb,
            QMouseEvent(
                QEvent.Type.MouseMove,
                pt,
                gp_small,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        assert move_calls["count"] == 0
        assert main_window.pos() == start_pos

        # Larger move exceeding threshold moves window (fallback when startSystemMove returns False)
        gp_drag = QPointF(gp.x() + 60.0, gp.y() + 30.0)
        QApplication.sendEvent(
            tb,
            QMouseEvent(
                QEvent.Type.MouseMove,
                pt,
                gp_drag,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        if wh is not None:
            assert move_calls["count"] == 1
        assert main_window.pos() != start_pos

        QApplication.sendEvent(
            tb,
            QMouseEvent(
                QEvent.Type.MouseButtonRelease,
                pt,
                gp_drag,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        assert tb._press_global_pos is None
        assert tb._drag_pos is None
    finally:
        if wh is not None and orig_start_move is not None:
            wh.startSystemMove = orig_start_move


def test_accent_source_custom_activation_opens_color_wheel(
    main_window: MainWindow,
    qapp: QApplication,
    monkeypatch,
) -> None:
    sv = main_window.settings_view
    calls = {"count": 0}
    monkeypatch.setattr(sv, "_open_accent_color_wheel", lambda: calls.__setitem__("count", calls["count"] + 1))

    custom_idx = sv.accent_source_combo.findData("custom")
    assert custom_idx >= 0
    sv.accent_source_combo.activated.emit(custom_idx)
    qapp.processEvents()
    assert calls["count"] == 1


def test_hover_border_disabled_while_maximized_and_restored_on_normal(
    main_window: MainWindow,
    settings_manager: SettingsManager,
    qapp: QApplication,
) -> None:
    tb = main_window.title_bar
    overlay = main_window.border_overlay
    settings_manager.set("appearance.window_hover_border_enabled", True)
    settings_manager.set("appearance.animations_enabled", False)

    # Normal boyutta kırmızı/mavi hover çalışmalı
    _send_hover_enter(tb.close_btn)
    assert overlay.border_color() == "#E81123"
    assert overlay.border_width() == 2.0

    # Tam ekrana geçince (imleç hâlâ X üzerinde olsa bile) çerçeve devre dışı kalmalı
    tb.max_btn.click()
    main_window._stop_window_anim(snap_to_target=True)
    qapp.processEvents()
    assert main_window.isMaximized() is True
    assert overlay.border_width() == 0.0

    for btn in (tb.close_btn, tb.max_btn, tb.min_btn):
        _send_hover_enter(btn)
        assert overlay.border_width() == 0.0
        assert overlay.border_color() not in ("#E81123", "#3B82F6") or overlay.border_width() == 0.0
        _send_hover_leave(btn)
        assert overlay.border_width() == 0.0

    # Normal boyuta dönünce hover çerçevesi tekrar aktif olmalı
    tb.max_btn.click()
    main_window._stop_window_anim(snap_to_target=True)
    qapp.processEvents()
    assert main_window.isMaximized() is False
    assert overlay.border_width() == 1.0

    _send_hover_enter(tb.close_btn)
    assert overlay.border_color() == "#E81123"
    assert overlay.border_width() == 2.0
    _send_hover_leave(tb.close_btn)

    _send_hover_enter(tb.max_btn)
    assert overlay.border_color() == "#3B82F6"
    assert overlay.border_width() == 2.0
    _send_hover_leave(tb.max_btn)

    _send_hover_enter(tb.min_btn)
    assert overlay.border_color() == "#3B82F6"
    assert overlay.border_width() == 2.0
    _send_hover_leave(tb.min_btn)


def test_pure_black_and_pure_white_neutral_palettes(monkeypatch: pytest.MonkeyPatch) -> None:
    neutral_fields = (
        "shell_top_left",
        "shell_top_right",
        "sidebar",
        "content",
        "settings_bg",
        "settings_card",
        "input_bg",
        "input_focus",
        "control_bg",
        "control_hover",
        "hover_sidebar",
        "hover_row",
        "window_border",
        "border_subtle",
        "border_control",
        "text_primary",
        "text_secondary",
        "text_disabled",
        "chart_grid",
        "scrollbar_thumb",
        "scrollbar_thumb_hover",
    )
    for palette in (DARK_TOKENS, LIGHT_TOKENS):
        for field in neutral_fields:
            hex_val = getattr(palette, field)
            c = QColor(hex_val)
            assert c.isValid(), f"{palette.mode}.{field} invalid: {hex_val}"
            assert c.red() == c.green() == c.blue(), (
                f"{palette.mode}.{field} is not neutral: {hex_val} ({c.red()},{c.green()},{c.blue()})"
            )

    assert DARK_TOKENS.content == "#000000"
    assert LIGHT_TOKENS.content == "#FFFFFF"

    dark_resolved = resolve_tokens("dark")
    light_resolved = resolve_tokens("light")
    assert dark_resolved.content == "#000000"
    assert light_resolved.content == "#FFFFFF"

    monkeypatch.setattr(theme_tokens, "detect_system_is_dark", lambda: True)
    assert resolve_tokens("system").content == "#000000"
    monkeypatch.setattr(theme_tokens, "detect_system_is_dark", lambda: False)
    assert resolve_tokens("system").content == "#FFFFFF"


def test_official_logo_assets_window_icon_and_titlebar(
    main_window: MainWindow,
    settings_manager: SettingsManager,
    qapp: QApplication,
) -> None:
    assert APP_LOGO_PNG.is_file()
    assert APP_LOGO_ICO.is_file()

    app_icon = load_app_icon()
    assert not app_icon.isNull()
    avail_sizes = {(sz.width(), sz.height()) for sz in app_icon.availableSizes()}
    assert len(avail_sizes) >= 4
    assert (16, 16) in avail_sizes
    assert (256, 256) in avail_sizes

    assert not main_window.windowIcon().isNull()

    logo_lbl = main_window.title_bar.logo_label
    assert logo_lbl.width() == 22
    assert logo_lbl.height() == 22

    # HiDPI source pixmap is 2x (44x44 physical, DPR=2.0)
    dark_hidpi = load_app_logo_pixmap(size=22, tint_color="#FFFFFF")
    assert dark_hidpi.width() == 44 and dark_hidpi.height() == 44
    assert dark_hidpi.devicePixelRatio() == 2.0

    # Dark theme -> white tinted crisp logo in titlebar
    settings_manager.set("appearance.theme_mode", "dark")
    qapp.processEvents()
    dark_pm = logo_lbl.pixmap()
    assert dark_pm is not None and not dark_pm.isNull()
    assert dark_pm.deviceIndependentSize().toSize().width() == 22
    assert dark_pm.deviceIndependentSize().toSize().height() == 22
    dark_img = dark_pm.toImage()
    assert any(
        dark_img.pixelColor(x, y).alpha() > 200
        and dark_img.pixelColor(x, y).red() >= 250
        and dark_img.pixelColor(x, y).green() >= 250
        and dark_img.pixelColor(x, y).blue() >= 250
        for y in range(dark_img.height())
        for x in range(dark_img.width())
    )

    # Light theme -> dark tinted crisp logo in titlebar
    settings_manager.set("appearance.theme_mode", "light")
    qapp.processEvents()
    light_pm = logo_lbl.pixmap()
    assert light_pm is not None and not light_pm.isNull()
    assert light_pm.deviceIndependentSize().toSize().width() == 22
    assert light_pm.deviceIndependentSize().toSize().height() == 22
    light_img = light_pm.toImage()
    assert any(
        light_img.pixelColor(x, y).alpha() > 200
        and light_img.pixelColor(x, y).red() <= 25
        and light_img.pixelColor(x, y).green() <= 25
        and light_img.pixelColor(x, y).blue() <= 25
        for y in range(light_img.height())
        for x in range(light_img.width())
    )


def test_startup_tab_persistence_and_mode_switching(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    import main as app_main

    # CLI args default to None so settings decide startup tab
    assert app_main.parse_args([]).tab is None
    assert app_main.parse_args(["--tab", "performance"]).tab == "performance"

    settings_file = tmp_path / "settings.json"
    mgr1 = SettingsManager(DEFAULT_SETTINGS_FILE, settings_file)
    assert mgr1.get("app.startup_tab_mode") == "last_used"
    assert mgr1.get("app.last_active_tab") == "processes"

    # 1. Default launch opens Processes with synced sidebar and visible search box
    win1 = MainWindow(settings_manager=mgr1, initial_tab=None)
    win1.show()
    qapp.processEvents()
    assert win1.current_tab() == "processes"
    assert win1.content_stack.currentWidget() is win1.processes_view
    assert win1.sidebar.items()["processes"].is_active() is True
    assert win1.title_bar.is_search_visible() is True

    # 2. Switch to Startup Apps and close -> persists last_active_tab="startup"
    win1.switch_tab("startup", animate=False)
    qapp.processEvents()
    assert mgr1.get("app.last_active_tab") == "startup"
    win1.close()
    win1.deleteLater()
    qapp.processEvents()

    # Reopen -> lands directly on Startup Apps with synced indicator & search box
    mgr2 = SettingsManager(DEFAULT_SETTINGS_FILE, settings_file)
    win2 = MainWindow(settings_manager=mgr2, initial_tab=None)
    win2.show()
    qapp.processEvents()
    assert win2.current_tab() == "startup"
    assert win2.content_stack.currentWidget() is win2.startup_view
    assert win2.sidebar.items()["startup"].is_active() is True
    assert win2.title_bar.is_search_visible() is True

    # 3. Switch to Settings and close -> persists "settings" (search hidden on reopen)
    win2.switch_tab("settings", animate=False)
    qapp.processEvents()
    win2.close()
    win2.deleteLater()
    qapp.processEvents()

    mgr3 = SettingsManager(DEFAULT_SETTINGS_FILE, settings_file)
    win3 = MainWindow(settings_manager=mgr3, initial_tab=None)
    win3.show()
    qapp.processEvents()
    assert win3.current_tab() == "settings"
    assert win3.content_stack.currentWidget() is win3.settings_view
    assert win3.sidebar.items()["settings"].is_active() is True
    assert win3.title_bar.is_search_visible() is False

    # 4. Change "Açılış Sayfası" to "processes" and close while on Settings
    sv = win3.settings_view
    sv.startup_tab_combo.setCurrentIndex(sv.startup_tab_combo.findData("processes"))
    qapp.processEvents()
    assert mgr3.get("app.startup_tab_mode") == "processes"
    win3.close()
    win3.deleteLater()
    qapp.processEvents()

    # Reopen -> MUST always open Processes even though last_active_tab is "settings"
    mgr4 = SettingsManager(DEFAULT_SETTINGS_FILE, settings_file)
    assert mgr4.get("app.last_active_tab") == "settings"
    assert mgr4.resolve_startup_tab() == "processes"
    win4 = MainWindow(settings_manager=mgr4, initial_tab=None)
    win4.show()
    qapp.processEvents()
    assert win4.current_tab() == "processes"
    assert win4.content_stack.currentWidget() is win4.processes_view
    assert win4.sidebar.items()["processes"].is_active() is True
    assert win4.title_bar.is_search_visible() is True
    win4.close()
    win4.deleteLater()

    # 5. Corrupted/invalid last_active_tab falls back safely to "processes"
    raw = json.loads(settings_file.read_text(encoding="utf-8"))
    raw["app"]["startup_tab_mode"] = "last_used"
    raw["app"]["last_active_tab"] = "nonexistent_tab"
    settings_file.write_text(json.dumps(raw), encoding="utf-8")
    mgr5 = SettingsManager(DEFAULT_SETTINGS_FILE, settings_file)
    assert mgr5.get("app.last_active_tab") == "processes"
    assert mgr5.resolve_startup_tab() == "processes"


def test_settings_live_search_filtering_and_empty_state(
    main_window: MainWindow,
    settings_manager: SettingsManager,
    qapp: QApplication,
) -> None:
    sv = main_window.settings_view
    main_window.switch_tab("settings", animate=False)
    qapp.processEvents()

    # 1. Sticky search box sits in header_bar (outside scroll_area); titlebar search stays hidden
    assert sv.header_bar.isAncestorOf(sv.search_box) is True
    assert sv.scroll_area.isAncestorOf(sv.search_box) is False
    assert main_window.title_bar.is_search_visible() is False
    assert sv.findChildren(QToolButton, "CommandBarBtn") == []
    assert sv.search_input.placeholderText() == "Ayarlarda ara..."
    assert sv.search_clear_btn.isVisible() is False
    assert sv.empty_state_label.isVisible() is False

    # 2. Search "tema" -> only matching appearance cards stay visible; unrelated sections hidden
    sv.search_input.setText("tema")
    qapp.processEvents()
    assert sv.search_clear_btn.isVisible() is True
    assert sv.theme_card.isVisible() is True
    assert sv.appearance_section.isVisible() is True
    assert sv.ai_section.isVisible() is False
    assert sv.security_section.isVisible() is False
    assert sv.data_section.isVisible() is False
    assert sv.empty_state_label.isVisible() is False

    # 3. Search "telemetri" -> data section visible with telemetry_card; appearance hidden
    assert not hasattr(sv, "sync_now_btn")
    assert not hasattr(sv, "sync_freq_card")
    assert set(settings_manager.get("data", {}).keys()) == {
        "app_database_path",
        "telemetry_enabled",
        "local_log_retention",
    }
    sv.search_input.setText("telemetri")
    qapp.processEvents()
    assert sv.telemetry_card.isVisible() is True
    assert sv.data_section.isVisible() is True
    assert sv.appearance_section.isVisible() is False
    assert sv.security_section.isVisible() is False

    # 4. Search "kara liste" -> security section visible with blacklist_card
    sv.search_input.setText("kara liste")
    qapp.processEvents()
    assert sv.blacklist_card.isVisible() is True
    assert sv.security_section.isVisible() is True
    assert sv.ai_section.isVisible() is False

    # 5. Search "animasyon" -> animations_card visible
    sv.search_input.setText("animasyon")
    qapp.processEvents()
    assert sv.animations_card.isVisible() is True
    assert sv.appearance_section.isVisible() is True
    assert sv.data_section.isVisible() is False

    # 6. Non-matching query -> all sections hidden, centered empty state visible
    sv.search_input.setText("zzz_olmayan_ayar_xyz")
    qapp.processEvents()
    assert all(not sec.isVisible() for sec, _entries in sv._sections)
    assert sv.empty_state_label.isVisible() is True
    assert sv.empty_state_label.text() == "Eşleşen ayar bulunamadı"

    # 7. Clear button restores all sections and cards
    sv.search_clear_btn.click()
    qapp.processEvents()
    assert sv.search_input.text() == ""
    assert sv.search_clear_btn.isVisible() is False
    assert all(sec.isVisible() for sec, _entries in sv._sections)
    assert sv.empty_state_label.isVisible() is False

    # 8. English XML localization & search
    sv.language_combo.setCurrentIndex(sv.language_combo.findData("en"))
    qapp.processEvents()
    assert sv.search_input.placeholderText() == "Search settings..."
    assert sv.empty_state_label.text() == "No matching settings found"

    sv.search_input.setText("blacklist")
    qapp.processEvents()
    assert sv.blacklist_card.isVisible() is True
    assert sv.security_section.isVisible() is True
    assert sv.appearance_section.isVisible() is False

    sv.search_input.setText("zzz_missing_setting_xyz")
    qapp.processEvents()
    assert sv.empty_state_label.isVisible() is True
    assert sv.empty_state_label.text() == "No matching settings found"

    sv.search_clear_btn.click()
    qapp.processEvents()
    assert all(sec.isVisible() for sec, _entries in sv._sections)


def test_settings_search_focus_cleared_on_outside_click_esc_and_tab_switch(
    main_window: MainWindow,
    qapp: QApplication,
) -> None:
    sv = main_window.settings_view
    main_window.switch_tab("settings", animate=False)
    main_window.activateWindow()
    qapp.processEvents()

    def _focus_search() -> None:
        sv.search_input.setFocus(Qt.FocusReason.MouseFocusReason)
        qapp.processEvents()
        assert sv.search_input.hasFocus() is True
        assert sv.search_box.property("focused") == "true"

    # 1. Clicking outside (settings card) clears focus and stops typing into search box
    _focus_search()
    sv.search_input.setText("tema")
    qapp.processEvents()
    _send_left_click(sv.theme_card, QPoint(24, sv.theme_card.height() // 2))
    qapp.processEvents()
    assert sv.search_input.hasFocus() is False
    assert sv.search_box.property("focused") == "false"

    focused_now = QApplication.focusWidget()
    if focused_now is not None:
        QApplication.sendEvent(
            focused_now,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, "a"),
        )
        QApplication.sendEvent(
            focused_now,
            QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, "a"),
        )
    qapp.processEvents()
    assert sv.search_input.text() == "tema"

    # 2. Clicking blank header bar clears focus
    _focus_search()
    _send_left_click(sv.header_bar, QPoint(12, sv.header_bar.height() // 2))
    qapp.processEvents()
    assert sv.search_input.hasFocus() is False
    assert sv.search_box.property("focused") == "false"

    # 3. Clicking clear button inside search box works cleanly
    _focus_search()
    _send_left_click(sv.search_clear_btn, QPoint(10, 10))
    qapp.processEvents()
    assert sv.search_input.text() == ""

    # 4. Pressing Escape clears focus
    _focus_search()
    QApplication.sendEvent(
        sv.search_input,
        QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier),
    )
    qapp.processEvents()
    assert sv.search_input.hasFocus() is False
    assert sv.search_box.property("focused") == "false"

    # 5. Switching to another tab clears search focus
    _focus_search()
    main_window.switch_tab("processes", animate=False)
    qapp.processEvents()
    assert sv.search_input.hasFocus() is False
    assert sv.search_box.property("focused") == "false"


def test_windows_taskbar_icon_and_app_user_model_id(
    main_window: MainWindow,
    settings_manager: SettingsManager,
    qapp: QApplication,
) -> None:
    import inspect
    import main as app_main

    assert APP_LOGO_ICO.is_absolute() and APP_LOGO_ICO.is_file()
    assert APP_LOGO_PNG.is_absolute() and APP_LOGO_PNG.is_file()

    sig = inspect.signature(app_main.set_windows_app_user_model_id)
    assert sig.parameters["app_id"].default == "AISmartRAMManager.App.1"

    icon = load_app_icon()
    assert not icon.isNull()
    sizes = {(sz.width(), sz.height()) for sz in icon.availableSizes()}
    assert (16, 16) in sizes and (32, 32) in sizes and (256, 256) in sizes

    # Icon persists across normal -> maximized -> restored
    settings_manager.set("appearance.animations_enabled", False)
    assert not main_window.windowIcon().isNull()

    main_window.title_bar.max_btn.click()
    main_window._stop_window_anim(snap_to_target=True)
    qapp.processEvents()
    assert main_window.isMaximized() is True
    assert not main_window.windowIcon().isNull()

    main_window.title_bar.max_btn.click()
    main_window._stop_window_anim(snap_to_target=True)
    qapp.processEvents()
    assert main_window.isMaximized() is False
    assert not main_window.windowIcon().isNull()
