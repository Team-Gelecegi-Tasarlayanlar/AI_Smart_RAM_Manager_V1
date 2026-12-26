"""AI Smart RAM Manager uygulama giriş noktası."""

from __future__ import annotations

import argparse
import sys

from dotenv import load_dotenv
from PySide6.QtWidgets import QApplication

from services.localization_service import LocalizationManager
from services.settings_service import SettingsManager
from ui.main_window import MainWindow
from ui.theme.icons import load_app_icon


def set_windows_app_user_model_id(app_id: str = "AISmartRAMManager.App.1") -> None:
    """Windows görev çubuğunda uygulama ikonunun doğru gruplanıp görünmesini sağlar."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="AI Smart RAM Manager")
    parser.add_argument(
        "--tab",
        choices=("settings", "processes", "performance", "ai", "startup"),
        default=None,
        help="Uygulama açılışında gösterilecek sekme (boş bırakılırsa ayarlara göre açılır)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = parse_args(argv)
    set_windows_app_user_model_id()

    app = QApplication.instance() or QApplication(sys.argv)
    app.setWindowIcon(load_app_icon())
    settings_manager = SettingsManager()
    localization = LocalizationManager(
        initial_language=str(settings_manager.get("app.language", "tr"))
    )
    app.setApplicationName(localization.t("app.title"))

    window = MainWindow(
        settings_manager=settings_manager,
        localization=localization,
        initial_tab=args.tab,
        start_background_engine=True,
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
