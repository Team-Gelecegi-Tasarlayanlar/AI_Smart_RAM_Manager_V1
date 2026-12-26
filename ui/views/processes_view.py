"""Kalıp A: Yüksek performanslı canlı İşlemler görünümü (`ui/views/processes_view.py`).

Performans mimarisi:
- Tüm süreç tarama, `EnumWindows` ve PE yayımcı okuma işleri arka plan
  `daemon` `threading.Thread` iş parçacığında çalışır.
- Önceki tarama tamamlanmadan yeni tarama başlatılmaz (üst üste binme koruması).
- Uygulama ikonları UI thread'inde **asla** senkron `QFileIconProvider` ile
  yüklenmez: Windows'ta 64-bit güvenli `ExtractIconExW` -> `QImage` dönüşümü
  arka plan `daemon` `threading.Thread` üzerinde toplu ve kademeli yapılır (negatif
  önbellek dahil). Linux'ta küçük `QTimer` mikro partileriyle önceden
  rasterize edilir.
- Tablo `QTableView` + `QAbstractTableModel` (`ProcessTableModel`) kullanır ve
  canlı yenilemelerde `beginResetModel()` yerine artımlı diff
  (`inplace` / `layout` / `incremental`) uygular; böylece kaydırma ve seçim
  60 FPS akıcılıkta kalır.
"""

from __future__ import annotations

import logging
import platform
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel,
    QFileInfo,
    QModelIndex,
    QObject,
    QPoint,
    QRect,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileIconProvider,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QStyledItemDelegate,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.process_manager import ProcessManager
from core.system_monitor import ProcessInfo, SystemMonitor, SystemSnapshot
from services.localization_service import LocalizationManager
from services.settings_service import SettingsManager
from ui.theme.icons import make_icon
from ui.theme.tokens import DARK_TOKENS, ThemeTokens
from ui.views.startup_view import FileLauncher, open_file_location
from ui.widgets.common import (
    make_command_btn as _make_command_btn,
    normalize_search as _normalize_search,
)

logger = logging.getLogger(__name__)

PROC_ROLE = Qt.ItemDataRole.UserRole
GROUP_ROLE = Qt.ItemDataRole.UserRole + 2
_GROUP_ORDER = ("app", "background")

_COLUMN_KEYS = ("name", "pid", "publisher", "cpu", "memory", "disk", "network", "gpu")
_DEFAULT_COLUMN_WIDTHS = (240, 76, 175, 82, 135, 92, 92, 82)
_MIN_COLUMN_WIDTH = 52
_MAX_COLUMN_WIDTH = 900
_PROC_ROW_HEIGHT = 29
_GROUP_ROW_HEIGHT = 38

_COL_ALIGNMENTS = (
    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
)


def _format_disk_rate(mb_s: float) -> str:
    val = max(0.0, float(mb_s))
    if 0.0 < val < 0.1:
        kb_s = val * 1024.0
        if kb_s >= 1.0:
            return f"{kb_s:.0f} KB/s"
    return f"{val:.1f} MB/s"


def _format_network_rate(mbps: float | None) -> str:
    if mbps is None:
        return "—"
    return f"{max(0.0, float(mbps)):.1f} Mbps"


def _format_gpu_percent(pct: float | None) -> str:
    if pct is None:
        return "—"
    return f"%{max(0.0, min(100.0, float(pct))):.1f}"


@dataclass(slots=True)
class RefreshPerfMetrics:
    """Son tarama ve UI yenileme döngüsüne ait milisaniye bazlı ölçümler."""

    bg_scan_ms: float = 0.0
    ui_update_ms: float = 0.0
    ui_model_diff_ms: float = 0.0
    bg_icon_extract_ms: float = 0.0
    ui_icon_apply_ms: float = 0.0
    update_kind: str = "noop"  # "noop" | "inplace" | "layout" | "incremental"
    reset_count: int = 0


@dataclass(slots=True)
class _GroupRow:
    group_key: str
    count: int
    collapsed: bool
    label: str


@dataclass(slots=True)
class _ProcRow:
    proc: ProcessInfo


RowEntry = _GroupRow | _ProcRow
RowKey = tuple[str, str | int]


def _row_key(entry: RowEntry) -> RowKey:
    if isinstance(entry, _GroupRow):
        return ("G", entry.group_key)
    return ("P", entry.proc.pid)


# --- Windows 64-bit güvenli arka plan HICON -> QImage çıkarıcı ---
_WIN_ICON_APIS_INIT = False
_WIN_ICON_APIS_OK = False
_WIN_USER32 = None
_WIN_GDI32 = None
_WIN_SHELL32 = None
_WIN_ICONINFO = None
_WIN_BITMAPINFOHEADER = None
_WIN_BITMAP = None


def _ensure_win_icon_apis() -> bool:
    global _WIN_ICON_APIS_INIT, _WIN_ICON_APIS_OK
    global _WIN_USER32, _WIN_GDI32, _WIN_SHELL32
    global _WIN_ICONINFO, _WIN_BITMAPINFOHEADER, _WIN_BITMAP
    if _WIN_ICON_APIS_INIT:
        return _WIN_ICON_APIS_OK
    _WIN_ICON_APIS_INIT = True
    if platform.system().lower() != "windows":
        return False
    try:
        import ctypes
        import ctypes.wintypes as wt

        class ICONINFO(ctypes.Structure):
            _fields_ = [
                ("fIcon", wt.BOOL),
                ("xHotspot", wt.DWORD),
                ("yHotspot", wt.DWORD),
                ("hbmMask", wt.HBITMAP),
                ("hbmColor", wt.HBITMAP),
            ]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wt.DWORD),
                ("biWidth", wt.LONG),
                ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD),
                ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG),
                ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD),
            ]

        class BITMAP(ctypes.Structure):
            _fields_ = [
                ("bmType", wt.LONG),
                ("bmWidth", wt.LONG),
                ("bmHeight", wt.LONG),
                ("bmWidthBytes", wt.LONG),
                ("bmPlanes", wt.WORD),
                ("bmBitsPixel", wt.WORD),
                ("bmBits", ctypes.c_void_p),
            ]

        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        shell32 = ctypes.windll.shell32

        shell32.ExtractIconExW.argtypes = [
            wt.LPCWSTR,
            ctypes.c_int,
            ctypes.POINTER(wt.HICON),
            ctypes.POINTER(wt.HICON),
            wt.UINT,
        ]
        shell32.ExtractIconExW.restype = wt.UINT
        user32.GetIconInfo.argtypes = [wt.HICON, ctypes.POINTER(ICONINFO)]
        user32.GetIconInfo.restype = wt.BOOL
        user32.DestroyIcon.argtypes = [wt.HICON]
        user32.DestroyIcon.restype = wt.BOOL
        user32.GetDC.argtypes = [wt.HWND]
        user32.GetDC.restype = wt.HDC
        user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
        user32.ReleaseDC.restype = ctypes.c_int
        gdi32.GetObjectW.argtypes = [wt.HGDIOBJ, ctypes.c_int, ctypes.c_void_p]
        gdi32.GetObjectW.restype = ctypes.c_int
        gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
        gdi32.DeleteObject.restype = wt.BOOL
        gdi32.GetDIBits.argtypes = [
            wt.HDC,
            wt.HBITMAP,
            wt.UINT,
            wt.UINT,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wt.UINT,
        ]
        gdi32.GetDIBits.restype = ctypes.c_int

        _WIN_USER32 = user32
        _WIN_GDI32 = gdi32
        _WIN_SHELL32 = shell32
        _WIN_ICONINFO = ICONINFO
        _WIN_BITMAPINFOHEADER = BITMAPINFOHEADER
        _WIN_BITMAP = BITMAP
        _WIN_ICON_APIS_OK = True
        return True
    except Exception:
        return False


def _extract_win32_icon_qimage(exe_path: str) -> QImage | None:
    """`.exe` küçük ikonunu UI thread dışında GDI sızıntısı olmadan `QImage` olarak çıkarır."""
    if not exe_path or not _ensure_win_icon_apis():
        return None
    import ctypes
    import ctypes.wintypes as wt

    hicon = wt.HICON()
    try:
        count = _WIN_SHELL32.ExtractIconExW(exe_path, 0, None, ctypes.byref(hicon), 1)
    except Exception:
        return None
    if not count or not hicon.value:
        return None

    try:
        ii = _WIN_ICONINFO()
        if not _WIN_USER32.GetIconInfo(hicon, ctypes.byref(ii)):
            return None
        try:
            bmp = _WIN_BITMAP()
            hbm = ii.hbmColor or ii.hbmMask
            if not hbm or not _WIN_GDI32.GetObjectW(hbm, ctypes.sizeof(bmp), ctypes.byref(bmp)):
                return None
            w = int(bmp.bmWidth)
            h = int(bmp.bmHeight if ii.hbmColor else bmp.bmHeight // 2)
            if w <= 0 or h <= 0 or w > 256 or h > 256:
                return None

            bmi = _WIN_BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(_WIN_BITMAPINFOHEADER)
            bmi.biWidth = w
            bmi.biHeight = -h
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = 0

            pixel_bytes = w * h * 4
            buf = (ctypes.c_ubyte * pixel_bytes)()
            hdc = _WIN_USER32.GetDC(None)
            try:
                rows = _WIN_GDI32.GetDIBits(hdc, hbm, 0, h, buf, ctypes.byref(bmi), 0)
                if not rows:
                    return None
                raw = bytearray(buf)
                # Eski 24-bit ikonlarda alfa kanalı tamamen 0 gelir; maske ile saydamlık uygula
                if ii.hbmColor and ii.hbmMask and all(a == 0 for a in raw[3::4]):
                    mask_buf = (ctypes.c_ubyte * pixel_bytes)()
                    if _WIN_GDI32.GetDIBits(
                        hdc, ii.hbmMask, 0, h, mask_buf, ctypes.byref(bmi), 0
                    ):
                        mask_raw = bytes(mask_buf)
                        for idx in range(0, pixel_bytes, 4):
                            raw[idx + 3] = 0 if mask_raw[idx] > 127 else 255
                    else:
                        for idx in range(3, pixel_bytes, 4):
                            raw[idx] = 255
            finally:
                _WIN_USER32.ReleaseDC(None, hdc)

            img = QImage(bytes(raw), w, h, w * 4, QImage.Format.Format_ARGB32).copy()
            return img if not img.isNull() else None
        finally:
            if ii.hbmColor:
                _WIN_GDI32.DeleteObject(ii.hbmColor)
            if ii.hbmMask:
                _WIN_GDI32.DeleteObject(ii.hbmMask)
    except Exception:
        return None
    finally:
        _WIN_USER32.DestroyIcon(hicon)


# --- Arka plan sinyal köprüleri ---
class _ScanSignals(QObject):
    finished = Signal(int, object, float)
    failed = Signal(int, str)


class _IconSignals(QObject):
    batch_ready = Signal(int, list, float)
    job_finished = Signal(int)


class _ProcessRowDelegate(QStyledItemDelegate):
    """Grup başlığı satırlarını Windows 11 Görev Yöneticisi tarzında belirgin çizer."""

    def __init__(self, tokens: ThemeTokens, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._tokens = tokens
        self._font = QFont()
        self._font.setPixelSize(15)
        self._font.setWeight(QFont.Weight.DemiBold)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        if index.data(GROUP_ROLE) is None:
            super().paint(painter, option, index)
            return

        rect: QRect = option.rect
        is_dark = self._tokens.is_dark
        bg_color = QColor("#161616" if is_dark else "#F0F0F0")
        divider_color = QColor("#333333" if is_dark else "#D0D0D0")
        text_color = QColor("#FFFFFF" if is_dark else "#111111")

        painter.save()
        painter.fillRect(rect, bg_color)

        pen = QPen(divider_color, 1.0)
        painter.setPen(pen)
        painter.drawLine(rect.left(), rect.top(), rect.right(), rect.top())
        painter.drawLine(rect.left(), rect.bottom(), rect.right(), rect.bottom())

        x = rect.left() + 12
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(icon, QIcon) and not icon.isNull():
            icon_size = 14
            iy = rect.top() + (rect.height() - icon_size) // 2
            icon.paint(painter, x, iy, icon_size, icon_size)
            x += icon_size + 10

        label = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        painter.setFont(self._font)
        painter.setPen(text_color)
        text_rect = QRect(x, rect.top(), max(0, rect.right() - x - 12), rect.height())
        painter.drawText(
            text_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            label,
        )
        painter.restore()


class ProcessTableModel(QAbstractTableModel):
    """Sanal, asenkron ikon önbellekli ve sıfır-reset artımlı İşlemler tablosu modeli."""

    COL_NAME = 0
    COL_PID = 1
    COL_PUBLISHER = 2
    COL_CPU = 3
    COL_MEMORY = 4
    COL_DISK = 5
    COL_NETWORK = 6
    COL_GPU = 7
    COLUMN_COUNT = 8

    def __init__(
        self,
        localization: LocalizationManager,
        parent: QObject | None = None,
        *,
        on_icon_needed: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.loc = localization
        self._on_icon_needed = on_icon_needed
        self._rows: list[RowEntry] = []
        self._pid_to_row: dict[int, int] = {}
        self._icon_cache: dict[str, QIcon | None] = {}
        self._requested_icons: set[str] = set()
        self._headers: list[str] = [""] * self.COLUMN_COUNT
        self._tooltip_pid_label: str = "PID"
        self._tooltip_path_label: str = "Path"
        self.reset_count: int = 0

        self._tokens: ThemeTokens = DARK_TOKENS
        self._group_anchor_col: int = 0
        self._brush_text_primary = QBrush(QColor(DARK_TOKENS.text_primary))
        self._brush_text_secondary = QBrush(QColor(DARK_TOKENS.text_secondary))
        self._brush_text_disabled = QBrush(QColor(DARK_TOKENS.text_disabled))
        self._brush_group_bg = QBrush(QColor("#161616"))
        self._brush_heat_low = QBrush(QColor(DARK_TOKENS.heatmap_low))
        self._brush_heat_mid = QBrush(QColor(DARK_TOKENS.heatmap_mid))
        self._brush_heat_high = QBrush(QColor(DARK_TOKENS.heatmap_high))
        self._brush_none = QBrush(Qt.BrushStyle.NoBrush)

        self._bold_font = QFont()
        self._bold_font.setPixelSize(15)
        self._bold_font.setWeight(QFont.Weight.DemiBold)
        self._icon_chevron_down = QIcon()
        self._icon_chevron_right = QIcon()
        self._icon_fallback = QIcon()

        self.retranslate_ui(self.loc)
        self.apply_theme(DARK_TOKENS)

    def set_group_anchor_col(self, col: int) -> None:
        if 0 <= col < self.COLUMN_COUNT and col != self._group_anchor_col:
            self._group_anchor_col = col
            group_rows = [i for i, e in enumerate(self._rows) if isinstance(e, _GroupRow)]
            if group_rows:
                self._emit_dirty_rows(group_rows)

    # --- Tema & Lokalizasyon ---
    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self._brush_text_primary = QBrush(QColor(tokens.text_primary))
        self._brush_text_secondary = QBrush(QColor(tokens.text_secondary))
        self._brush_text_disabled = QBrush(QColor(tokens.text_disabled))
        self._brush_group_bg = QBrush(QColor("#161616" if tokens.is_dark else "#F0F0F0"))
        self._brush_heat_low = QBrush(QColor(tokens.heatmap_low))
        self._brush_heat_mid = QBrush(QColor(tokens.heatmap_mid))
        self._brush_heat_high = QBrush(QColor(tokens.heatmap_high))
        self._icon_chevron_down = make_icon("chevron_down", color="#FFFFFF" if tokens.is_dark else "#111111", size=14)
        self._icon_chevron_right = make_icon("chevron_right", color="#FFFFFF" if tokens.is_dark else "#111111", size=14)
        self._icon_fallback = make_icon("app_generic", color=tokens.text_secondary, size=16)

        if self._rows:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._rows) - 1, self.COLUMN_COUNT - 1),
                [
                    Qt.ItemDataRole.ForegroundRole,
                    Qt.ItemDataRole.BackgroundRole,
                    Qt.ItemDataRole.DecorationRole,
                ],
            )

    def retranslate_ui(self, loc: LocalizationManager) -> None:
        self.loc = loc
        t = loc.t
        self._headers = [
            t("processes.col.name"),
            t("processes.col.pid"),
            t("processes.col.publisher"),
            t("processes.col.cpu"),
            t("processes.col.memory"),
            t("processes.col.disk"),
            t("processes.col.network"),
            t("processes.col.gpu"),
        ]
        self._tooltip_pid_label = t("processes.tooltip.pid")
        self._tooltip_path_label = t("processes.tooltip.path")
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, self.COLUMN_COUNT - 1)

    # --- Asenkron İkon Önbelleği ---
    def _icon_for_path(self, exe_path: str) -> QIcon:
        """UI thread'inde ASLA disk/Shell sorgusu yapmayan O(1) ikon araması."""
        if not exe_path:
            return self._icon_fallback
        if exe_path in self._icon_cache:
            cached = self._icon_cache[exe_path]
            return cached if cached is not None else self._icon_fallback
        if exe_path not in self._requested_icons:
            self._requested_icons.add(exe_path)
            if self._on_icon_needed is not None:
                self._on_icon_needed(exe_path)
        return self._icon_fallback

    def apply_loaded_icons(self, batch: list[tuple[str, QImage | None]]) -> int:
        """Arka planda çıkarılan `QImage` ikonlarını önceden rasterize edip yalnızca ilgili satırları yeniler."""
        updated_paths: set[str] = set()
        for path, img in batch:
            if img is not None and not img.isNull():
                pm = QPixmap.fromImage(img)
                if pm.width() > 32 or pm.height() > 32:
                    pm = pm.scaled(
                        16,
                        16,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                self._icon_cache[path] = QIcon(pm)
                updated_paths.add(path)
            else:
                self._icon_cache[path] = None
            self._requested_icons.discard(path)

        if not updated_paths or not self._rows:
            return 0

        dirty_rows: list[int] = []
        for idx, entry in enumerate(self._rows):
            if isinstance(entry, _ProcRow) and entry.proc.executable_path in updated_paths:
                dirty_rows.append(idx)

        if dirty_rows:
            self._emit_dirty_rows(dirty_rows, col_start=self.COL_NAME, col_end=self.COL_NAME, roles=[Qt.ItemDataRole.DecorationRole])
        return len(dirty_rows)

    def apply_preloaded_qicon(self, path: str, icon: QIcon | None) -> int:
        """Linux mikro-parti yükleyicisi için önceden rasterize edilmiş `QIcon` uygular."""
        if icon is not None and not icon.isNull():
            self._icon_cache[path] = icon
            updated = True
        else:
            self._icon_cache[path] = None
            updated = False
        self._requested_icons.discard(path)
        if not updated or not self._rows:
            return 0
        dirty_rows = [
            idx
            for idx, entry in enumerate(self._rows)
            if isinstance(entry, _ProcRow) and entry.proc.executable_path == path
        ]
        if dirty_rows:
            self._emit_dirty_rows(dirty_rows, col_start=self.COL_NAME, col_end=self.COL_NAME, roles=[Qt.ItemDataRole.DecorationRole])
        return len(dirty_rows)

    def _emit_dirty_rows(
        self,
        rows: list[int],
        *,
        col_start: int = 0,
        col_end: int = COLUMN_COUNT - 1,
        roles: list[Qt.ItemDataRole] | None = None,
    ) -> None:
        if not rows:
            return
        emit_roles = roles or [
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.BackgroundRole,
            Qt.ItemDataRole.ForegroundRole,
            Qt.ItemDataRole.DecorationRole,
        ]
        run_start = rows[0]
        run_end = rows[0]
        for r in rows[1:]:
            if r == run_end + 1:
                run_end = r
            else:
                self.dataChanged.emit(self.index(run_start, col_start), self.index(run_end, col_end), emit_roles)
                run_start = r
                run_end = r
        self.dataChanged.emit(self.index(run_start, col_start), self.index(run_end, col_end), emit_roles)

    def _heatmap_brush(self, value: float | None, *, kind: str) -> QBrush:
        if value is None:
            return self._brush_none
        if kind == "cpu":
            high_thr, mid_thr, low_thr = 20.0, 5.0, 0.5
        elif kind == "memory":
            high_thr, mid_thr, low_thr = 15.0, 4.0, 0.5
        elif kind in ("disk", "network"):
            high_thr, mid_thr, low_thr = 10.0, 1.0, 0.1
        else:  # gpu
            high_thr, mid_thr, low_thr = 25.0, 5.0, 0.5

        if value >= high_thr:
            return self._brush_heat_high
        if value >= mid_thr:
            return self._brush_heat_mid
        if value >= low_thr:
            return self._brush_heat_low
        return self._brush_none

    def _build_tooltip(self, proc: ProcessInfo) -> str:
        lines = [f"{proc.name} ({self._tooltip_pid_label}: {proc.pid})"]
        if proc.publisher:
            lines.append(proc.publisher)
        if proc.executable_path:
            lines.append(f"{self._tooltip_path_label}: {proc.executable_path}")
        return "\n".join(lines)

    # --- Model API ---
    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return self.COLUMN_COUNT

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ):
        if orientation != Qt.Orientation.Horizontal or not (0 <= section < self.COLUMN_COUNT):
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self._headers[section]
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return _COL_ALIGNMENTS[section]
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return Qt.ItemFlag.NoItemFlags
        entry = self._rows[index.row()]
        if isinstance(entry, _GroupRow):
            return Qt.ItemFlag.ItemIsEnabled
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        col = index.column()
        if not (0 <= row < len(self._rows)) or not (0 <= col < self.COLUMN_COUNT):
            return None

        entry = self._rows[row]

        if isinstance(entry, _GroupRow):
            if role == GROUP_ROLE:
                return entry.group_key if col == self._group_anchor_col else None
            if col != self._group_anchor_col:
                return None
            if role == Qt.ItemDataRole.DisplayRole:
                return entry.label
            if role == Qt.ItemDataRole.DecorationRole:
                return self._icon_chevron_right if entry.collapsed else self._icon_chevron_down
            if role == Qt.ItemDataRole.FontRole:
                return self._bold_font
            if role == Qt.ItemDataRole.ForegroundRole:
                return self._brush_text_primary
            if role == Qt.ItemDataRole.BackgroundRole:
                return self._brush_group_bg
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return _COL_ALIGNMENTS[0]
            return None

        proc = entry.proc

        if role == PROC_ROLE:
            return proc if col == 0 else None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return _COL_ALIGNMENTS[col]
        if role == Qt.ItemDataRole.DisplayRole:
            if col == self.COL_NAME:
                return proc.name
            if col == self.COL_PID:
                return str(proc.pid)
            if col == self.COL_PUBLISHER:
                return proc.publisher or "—"
            if col == self.COL_CPU:
                return f"%{proc.cpu_percent:.1f}"
            if col == self.COL_MEMORY:
                return f"{proc.memory_mb:.1f} MB (%{proc.memory_percent:.1f})"
            if col == self.COL_DISK:
                return _format_disk_rate(proc.disk_mb_s)
            if col == self.COL_NETWORK:
                return _format_network_rate(proc.network_mbps)
            if col == self.COL_GPU:
                return _format_gpu_percent(proc.gpu_percent)
            return None
        if role == Qt.ItemDataRole.DecorationRole:
            if col == self.COL_NAME:
                return self._icon_for_path(proc.executable_path)
            return None
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == self.COL_PID:
                return self._brush_text_secondary
            if col == self.COL_PUBLISHER:
                return self._brush_text_primary if proc.publisher else self._brush_text_disabled
            if col == self.COL_NETWORK and proc.network_mbps is None:
                return self._brush_text_disabled
            if col == self.COL_GPU and proc.gpu_percent is None:
                return self._brush_text_disabled
            return self._brush_text_primary
        if role == Qt.ItemDataRole.BackgroundRole:
            if col == self.COL_CPU:
                return self._heatmap_brush(proc.cpu_percent, kind="cpu")
            if col == self.COL_MEMORY:
                return self._heatmap_brush(proc.memory_percent, kind="memory")
            if col == self.COL_DISK:
                return self._heatmap_brush(proc.disk_mb_s, kind="disk")
            if col == self.COL_NETWORK:
                return self._heatmap_brush(proc.network_mbps, kind="network")
            if col == self.COL_GPU:
                return self._heatmap_brush(proc.gpu_percent, kind="gpu")
            return self._brush_none
        if role == Qt.ItemDataRole.ToolTipRole:
            return self._build_tooltip(proc)
        return None

    @staticmethod
    def _entry_changed(old: RowEntry, new: RowEntry) -> bool:
        if isinstance(old, _GroupRow) and isinstance(new, _GroupRow):
            return old.label != new.label or old.collapsed != new.collapsed
        if isinstance(old, _ProcRow) and isinstance(new, _ProcRow):
            op = old.proc
            np = new.proc
            return (
                op.cpu_percent != np.cpu_percent
                or op.memory_mb != np.memory_mb
                or op.memory_percent != np.memory_percent
                or op.disk_mb_s != np.disk_mb_s
                or op.network_mbps != np.network_mbps
                or op.gpu_percent != np.gpu_percent
                or op.name != np.name
                or op.publisher != np.publisher
                or op.executable_path != np.executable_path
            )
        return True

    def _rebuild_pid_index(self) -> None:
        self._pid_to_row = {
            entry.proc.pid: idx
            for idx, entry in enumerate(self._rows)
            if isinstance(entry, _ProcRow)
        }

    def _reorder_rows_preserving_persistent(self, target_keys: list[RowKey]) -> None:
        key_to_new_row = {key: idx for idx, key in enumerate(target_keys)}
        self.layoutAboutToBeChanged.emit()
        old_persistent = self.persistentIndexList()
        new_persistent: list[QModelIndex] = []
        old_rows = self._rows
        old_key_to_entry = {_row_key(entry): entry for entry in old_rows}

        for idx in old_persistent:
            if not idx.isValid() or not (0 <= idx.row() < len(old_rows)):
                new_persistent.append(QModelIndex())
                continue
            rkey = _row_key(old_rows[idx.row()])
            new_row = key_to_new_row.get(rkey)
            if new_row is None:
                new_persistent.append(QModelIndex())
            else:
                new_persistent.append(self.index(new_row, idx.column(), idx.parent()))

        self._rows = [old_key_to_entry[k] for k in target_keys]
        self._rebuild_pid_index()
        self.changePersistentIndexList(old_persistent, new_persistent)
        self.layoutChanged.emit()

    def update_rows(self, new_rows: list[RowEntry]) -> tuple[str, bool]:
        """`beginResetModel()` kullanmadan artımlı güncelleme yapar.

        Dönen değer: `(update_kind, spans_changed)`.
        - `"noop"`: Hiçbir satır değişmedi (0 sinyal).
        - `"inplace"`: Aynı sıra, yalnızca değişen hücre/satırlar için `dataChanged`.
        - `"layout"`: Aynı küme, farklı sıra (`layoutChanged` + persistent index eşleme).
        - `"incremental"`: Ekleme/silme (+ gerekiyorsa sıralama) ile artımlı güncelleme.
        """
        old_rows = self._rows
        old_spans = tuple(i for i, e in enumerate(old_rows) if isinstance(e, _GroupRow))
        new_spans = tuple(i for i, e in enumerate(new_rows) if isinstance(e, _GroupRow))
        spans_changed = old_spans != new_spans

        old_keys = [_row_key(e) for e in old_rows]
        new_keys = [_row_key(e) for e in new_rows]

        # 1. Hızlı yol: Aynı anahtar sırası
        if old_keys == new_keys:
            if not new_rows:
                return ("noop", spans_changed)
            dirty_rows = [
                idx
                for idx, (old_e, new_e) in enumerate(zip(old_rows, new_rows))
                if self._entry_changed(old_e, new_e)
            ]
            self._rows = new_rows
            if not dirty_rows:
                return ("noop", False)
            self._emit_dirty_rows(dirty_rows)
            return ("inplace", False)

        old_key_set = set(old_keys)
        new_key_set = set(new_keys)

        # 2. Aynı küme, farklı sıra (ör. CPU / Bellek sıralamasında yer değişimi)
        if len(old_keys) == len(new_keys) and old_key_set == new_key_set:
            old_map = {k: e for k, e in zip(old_keys, old_rows)}
            self._reorder_rows_preserving_persistent(new_keys)
            dirty_rows = [
                idx
                for idx, (k, new_e) in enumerate(zip(new_keys, new_rows))
                if self._entry_changed(old_map[k], new_e)
            ]
            self._rows = new_rows
            if dirty_rows:
                self._emit_dirty_rows(dirty_rows)
            return ("layout", spans_changed)

        # 3. Artımlı ekleme / silme (süreç açılıp kapanması, arama filtresi, grup daraltma)
        # 3a. Artık listede olmayan satırları sondan başa aralıklar halinde sil
        idx = len(self._rows) - 1
        while idx >= 0:
            if _row_key(self._rows[idx]) not in new_key_set:
                end = idx
                while idx > 0 and _row_key(self._rows[idx - 1]) not in new_key_set:
                    idx -= 1
                start = idx
                self.beginRemoveRows(QModelIndex(), start, end)
                del self._rows[start : end + 1]
                self.endRemoveRows()
            idx -= 1

        # 3b. Kalan satırların göreli sırası değiştiyse persistent index koruyarak sırala
        surviving_order = [k for k in new_keys if k in old_key_set]
        current_keys = [_row_key(e) for e in self._rows]
        if current_keys != surviving_order:
            self._reorder_rows_preserving_persistent(surviving_order)

        # 3c. Eski verileri sakla ve yeni satırları hedef konumlarına aralıklar halinde ekle
        old_surviving_map = {_row_key(e): e for e in self._rows}
        surviving_keys = set(old_surviving_map)
        new_len = len(new_rows)
        pos = 0
        while pos < new_len:
            if _row_key(new_rows[pos]) not in surviving_keys:
                run_start = pos
                while pos < new_len and _row_key(new_rows[pos]) not in surviving_keys:
                    pos += 1
                run_end = pos - 1
                self.beginInsertRows(QModelIndex(), run_start, run_end)
                self._rows[run_start:run_start] = new_rows[run_start : run_end + 1]
                self.endInsertRows()
            else:
                pos += 1

        # 3d. Mevcut hayatta kalan satırların güncellenen alanlarını bildir
        dirty_rows = [
            row_idx
            for row_idx, new_e in enumerate(new_rows)
            if (old_e := old_surviving_map.get(_row_key(new_e))) is not None
            and self._entry_changed(old_e, new_e)
        ]
        self._rows = new_rows
        self._rebuild_pid_index()
        if dirty_rows:
            self._emit_dirty_rows(dirty_rows)
        return ("incremental", spans_changed)

    def row_entry(self, row: int) -> RowEntry | None:
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def process_at(self, row: int) -> ProcessInfo | None:
        entry = self.row_entry(row)
        return entry.proc if isinstance(entry, _ProcRow) else None

    def group_key_at(self, row: int) -> str | None:
        entry = self.row_entry(row)
        return entry.group_key if isinstance(entry, _GroupRow) else None

    def row_for_pid(self, pid: int) -> int:
        return self._pid_to_row.get(pid, -1)

    def group_header_rows(self) -> list[tuple[int, str, str]]:
        return [
            (idx, entry.group_key, entry.label)
            for idx, entry in enumerate(self._rows)
            if isinstance(entry, _GroupRow)
        ]


class ProcessesView(QWidget):
    """Kalıp A: Arka plan taramalı, asenkron ikonlu, `QTableView` İşlemler sekmesi."""

    COL_NAME = ProcessTableModel.COL_NAME
    COL_PID = ProcessTableModel.COL_PID
    COL_PUBLISHER = ProcessTableModel.COL_PUBLISHER
    COL_CPU = ProcessTableModel.COL_CPU
    COL_MEMORY = ProcessTableModel.COL_MEMORY
    COL_DISK = ProcessTableModel.COL_DISK
    COL_NETWORK = ProcessTableModel.COL_NETWORK
    COL_GPU = ProcessTableModel.COL_GPU
    COLUMN_COUNT = ProcessTableModel.COLUMN_COUNT

    def __init__(
        self,
        settings_manager: SettingsManager | None = None,
        localization: LocalizationManager | None = None,
        *,
        system_monitor: SystemMonitor | None = None,
        process_manager: ProcessManager | None = None,
        file_launcher: FileLauncher | None = None,
        icon_extractor: Callable[[str], QImage | None] | None = None,
        os_name: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ContentPage")
        self.settings = settings_manager
        self.loc = localization if localization is not None else LocalizationManager(parent=self)
        self.monitor = system_monitor if system_monitor is not None else SystemMonitor()
        self.process_manager = (
            process_manager if process_manager is not None else ProcessManager(settings_manager=self.settings)
        )
        self._file_launcher = file_launcher
        self._os_lower = (os_name or platform.system()).strip().lower()
        self._icon_extractor = icon_extractor if icon_extractor is not None else _extract_win32_icon_qimage
        self._use_bg_icon_thread = (icon_extractor is not None) or (self._os_lower == "windows")
        self._linux_icon_provider: QFileIconProvider | None = None

        self._tokens: ThemeTokens = DARK_TOKENS
        self._last_snapshot: SystemSnapshot | None = None
        self._filter_text: str = ""
        self._feedback_message: str = ""
        self._feedback_is_warning: bool = False
        self._sort_col: int = self.COL_NAME
        self._sort_order: Qt.SortOrder = Qt.SortOrder.AscendingOrder
        self._collapsed_groups: set[str] = set()
        self._cmd_buttons: list[QToolButton] = []

        # Arka plan tarama altyapısı (daemon thread + üst üste binme koruması)
        self._scan_signals = _ScanSignals(self)
        self._scan_signals.finished.connect(
            self._on_scan_finished,
            Qt.ConnectionType.QueuedConnection,
        )
        self._scan_signals.failed.connect(
            self._on_scan_failed,
            Qt.ConnectionType.QueuedConnection,
        )
        self._scan_done_event = threading.Event()
        self._scan_done_event.set()
        self._scan_in_progress: bool = False
        self._scan_generation: int = 0
        self._shutting_down: bool = False

        # Arka plan ikon yükleyici (daemon thread + 16 ms birleştirme + küçük partiler)
        self._icon_signals = _IconSignals(self)
        self._icon_signals.batch_ready.connect(
            self._on_icon_batch_ready,
            Qt.ConnectionType.QueuedConnection,
        )
        self._icon_signals.job_finished.connect(
            self._on_icon_job_finished,
            Qt.ConnectionType.QueuedConnection,
        )
        self._icon_done_event = threading.Event()
        self._icon_done_event.set()
        self._icon_generation: int = 0
        self._pending_icon_queue: list[str] = []
        self._pending_icon_set: set[str] = set()
        self._icon_job_running: bool = False
        self._icon_coalesce_timer = QTimer(self)
        self._icon_coalesce_timer.setSingleShot(True)
        self._icon_coalesce_timer.setInterval(16)
        self._icon_coalesce_timer.timeout.connect(self._flush_icon_queue)

        # Performans ölçümleri ve durum önbellekleri
        self.last_perf_metrics = RefreshPerfMetrics()
        self._last_group_span_rows: tuple[int, ...] = ()
        self._last_status_style_color: str = ""
        self._last_end_enabled: bool | None = None
        self._restoring_columns: bool = False
        self._col_save_timer = QTimer(self)
        self._col_save_timer.setSingleShot(True)
        self._col_save_timer.setInterval(300)
        self._col_save_timer.timeout.connect(self.save_column_widths)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Üst Komut Çubuğu
        cmd_bar = QFrame(self)
        cmd_bar.setObjectName("CommandBar")
        cmd_bar.setFixedHeight(52)
        cmd_layout = QHBoxLayout(cmd_bar)
        cmd_layout.setContentsMargins(24, 0, 16, 0)
        cmd_layout.setSpacing(8)

        self.title_label = QLabel()
        self.title_label.setObjectName("PageTitle")
        cmd_layout.addWidget(self.title_label)
        cmd_layout.addStretch(1)

        self.new_task_btn = _make_command_btn("", "plus", enabled=True)
        self.new_task_btn.clicked.connect(lambda _checked=False: self.open_run_task_dialog())
        cmd_layout.addWidget(self.new_task_btn)

        self.end_task_btn = _make_command_btn("", "stop", enabled=False)
        self.end_task_btn.clicked.connect(lambda: self.end_selected_task(force=False, ask_confirmation=True))
        cmd_layout.addWidget(self.end_task_btn)

        self.refresh_btn = _make_command_btn("", "sync", enabled=True)
        self.refresh_btn.clicked.connect(self._on_manual_refresh)
        cmd_layout.addWidget(self.refresh_btn)

        self._cmd_buttons = [self.new_task_btn, self.end_task_btn, self.refresh_btn]
        layout.addWidget(cmd_bar)

        # Özet / Geri Bildirim Çubuğu
        self.status_label = QLabel()
        self.status_label.setObjectName("MutedLabel")
        self.status_label.setStyleSheet("padding: 8px 24px 8px 24px;")
        layout.addWidget(self.status_label)

        # Kalıp A Sanallaştırılmış Veri Tablosu (QTableView + ProcessTableModel)
        self.model = ProcessTableModel(
            self.loc,
            self,
            on_icon_needed=self._enqueue_icon_request,
        )
        self.table = QTableView(self)
        self.table.setObjectName("DataTable")
        self.table.setModel(self.model)
        self._row_delegate = _ProcessRowDelegate(self._tokens, self.table)
        self.table.setItemDelegate(self._row_delegate)

        vheader = self.table.verticalHeader()
        vheader.setVisible(False)
        vheader.setDefaultSectionSize(_PROC_ROW_HEIGHT)
        vheader.setMinimumSectionSize(_PROC_ROW_HEIGHT)
        vheader.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)

        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setAlternatingRowColors(False)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setIconSize(QSize(16, 16))
        self.table.setSortingEnabled(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSectionsMovable(True)
        header.setFirstSectionMovable(True)
        header.setSortIndicatorShown(True)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(_MIN_COLUMN_WIDTH)
        for col in range(self.COLUMN_COUNT):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        self._restore_column_layout()
        header.setSortIndicator(self._sort_col, self._sort_order)
        header.sectionClicked.connect(self._on_header_clicked)
        header.sectionResized.connect(self._on_section_resized)
        header.sectionMoved.connect(self._on_section_moved)

        self.table.clicked.connect(lambda idx: self._on_cell_clicked(idx.row(), idx.column()))
        sel_model = self.table.selectionModel()
        if sel_model is not None:
            sel_model.selectionChanged.connect(lambda _sel, _desel: self._on_selection_changed())
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        layout.addWidget(self.table, 1)

        # Canlı tarama zamanlayıcısı (ai.scan_interval_seconds ile senkron)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self.refresh_processes)
        self.sync_scan_interval()
        if self.settings is not None:
            self.settings.ai_config_changed.connect(lambda _cfg: self.sync_scan_interval())

        self.retranslate_ui(self.loc)
        self.apply_theme(DARK_TOKENS)
        self.refresh_processes()

    # --- Asenkron İkon Kuyruğu ---
    def _enqueue_icon_request(self, exe_path: str) -> None:
        if self._shutting_down or not exe_path or exe_path in self._pending_icon_set:
            return
        self._pending_icon_set.add(exe_path)
        self._pending_icon_queue.append(exe_path)
        if not self._icon_coalesce_timer.isActive() and not self._icon_job_running:
            self._icon_coalesce_timer.start()

    def _flush_icon_queue(self) -> None:
        if self._shutting_down or not self._pending_icon_queue:
            return

        if self._use_bg_icon_thread:
            if self._icon_job_running:
                return
            paths = self._pending_icon_queue
            self._pending_icon_queue = []
            self._pending_icon_set.difference_update(paths)
            self._icon_job_running = True
            self._icon_done_event.clear()
            generation = self._icon_generation
            thread = threading.Thread(
                target=self._run_icon_worker,
                args=(paths, generation),
                name="ProcessIconWorker",
                daemon=True,
            )
            thread.start()
            return

        # Linux mikro-parti (kare başına en fazla 4 ikon)
        t0 = time.perf_counter()
        if self._linux_icon_provider is None:
            self._linux_icon_provider = QFileIconProvider()
        chunk = self._pending_icon_queue[:4]
        del self._pending_icon_queue[:4]
        self._pending_icon_set.difference_update(chunk)
        for path in chunk:
            icon: QIcon | None = None
            try:
                p = Path(path)
                if p.is_file():
                    raw = self._linux_icon_provider.icon(QFileInfo(str(p)))
                    if not raw.isNull():
                        icon = QIcon(raw.pixmap(16, 16))
            except Exception:
                icon = None
            self.model.apply_preloaded_qicon(path, icon)
        self.last_perf_metrics.ui_icon_apply_ms = (time.perf_counter() - t0) * 1000.0
        if self._pending_icon_queue and not self._shutting_down:
            self._icon_coalesce_timer.start()

    def _run_icon_worker(self, paths: list[str], generation: int) -> None:
        chunk_size = 12
        batch: list[tuple[str, QImage | None]] = []
        t0 = time.perf_counter()
        try:
            for path in paths:
                if generation != self._icon_generation or self._shutting_down:
                    return
                try:
                    img = self._icon_extractor(path)
                except Exception:
                    img = None
                batch.append((path, img))
                if len(batch) >= chunk_size:
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    try:
                        self._icon_signals.batch_ready.emit(generation, batch, elapsed_ms)
                    except RuntimeError:
                        return
                    batch = []
                    t0 = time.perf_counter()
            if batch:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                try:
                    self._icon_signals.batch_ready.emit(generation, batch, elapsed_ms)
                except RuntimeError:
                    return
        finally:
            self._icon_done_event.set()
            try:
                self._icon_signals.job_finished.emit(generation)
            except RuntimeError:
                pass

    def _on_icon_batch_ready(self, generation: int, batch: list, bg_ms: float) -> None:
        if generation != self._icon_generation or self._shutting_down:
            return
        t0 = time.perf_counter()
        self.model.apply_loaded_icons(batch)
        apply_ms = (time.perf_counter() - t0) * 1000.0
        self.last_perf_metrics.bg_icon_extract_ms = float(bg_ms)
        self.last_perf_metrics.ui_icon_apply_ms = apply_ms

    def _on_icon_job_finished(self, generation: int) -> None:
        if generation != self._icon_generation or self._shutting_down:
            return
        self._icon_job_running = False
        if self._pending_icon_queue and not self._icon_coalesce_timer.isActive():
            self._icon_coalesce_timer.start()

    def wait_for_icons(self, timeout_ms: int = 3000) -> bool:
        """Bekleyen tüm ikon yüklemelerinin tamamlanmasını ve uygulanmasını bekler."""
        deadline = time.monotonic() + (max(1, int(timeout_ms)) / 1000.0)
        app = QApplication.instance()
        while time.monotonic() < deadline:
            if self._icon_coalesce_timer.isActive():
                self._icon_coalesce_timer.stop()
            if self._pending_icon_queue and not self._icon_job_running:
                self._flush_icon_queue()
            remaining = max(0.001, deadline - time.monotonic())
            self._icon_done_event.wait(min(0.05, remaining))
            if app is not None:
                app.processEvents()
            if not self._pending_icon_queue and not self._icon_job_running:
                return True
        return False

    # --- Zamanlayıcı, Yaşam Döngüsü & Kapatma ---
    def scan_interval_ms(self) -> int:
        seconds = 1
        if self.settings is not None:
            try:
                seconds = int(self.settings.get("ai.scan_interval_seconds", 1))
            except (TypeError, ValueError):
                seconds = 1
        return max(1, seconds) * 1000

    def sync_scan_interval(self) -> None:
        self._refresh_timer.setInterval(self.scan_interval_ms())

    def is_scan_in_progress(self) -> bool:
        return self._scan_in_progress

    def wait_for_scan(self, timeout_ms: int = 3000) -> bool:
        """Arka plan taramasının bitmesini ve queued sinyallerin işlenmesini bekler."""
        deadline = time.monotonic() + (max(1, int(timeout_ms)) / 1000.0)
        app = QApplication.instance()
        while time.monotonic() < deadline:
            remaining = max(0.001, deadline - time.monotonic())
            done = self._scan_done_event.wait(min(0.05, remaining))
            if app is not None:
                app.processEvents()
            if done and not self._scan_in_progress:
                return True
        return not self._scan_in_progress

    def _restore_column_layout(self) -> None:
        raw_widths: dict = {}
        raw_order: list = []
        if self.settings is not None:
            cand_w = self.settings.get("ui.processes_column_widths", {})
            if isinstance(cand_w, dict):
                raw_widths = cand_w
            cand_o = self.settings.get("ui.processes_column_order", [])
            if isinstance(cand_o, list):
                raw_order = cand_o

        header = self.table.horizontalHeader()
        self._restoring_columns = True
        try:
            for col, key in enumerate(_COLUMN_KEYS):
                default_w = _DEFAULT_COLUMN_WIDTHS[col]
                val = raw_widths.get(key, default_w)
                try:
                    width = int(val)
                except (TypeError, ValueError):
                    width = default_w
                width = max(_MIN_COLUMN_WIDTH, min(_MAX_COLUMN_WIDTH, width))
                header.resizeSection(col, width)

            key_to_logical = {k: i for i, k in enumerate(_COLUMN_KEYS)}
            desired_logical: list[int] = []
            seen: set[int] = set()
            for item in raw_order:
                lidx = key_to_logical.get(str(item))
                if lidx is not None and lidx not in seen:
                    seen.add(lidx)
                    desired_logical.append(lidx)
            for lidx in range(self.COLUMN_COUNT):
                if lidx not in seen:
                    desired_logical.append(lidx)

            for target_visual, lidx in enumerate(desired_logical):
                cur_visual = header.visualIndex(lidx)
                if cur_visual != target_visual:
                    header.moveSection(cur_visual, target_visual)

            self.model.set_group_anchor_col(header.logicalIndex(0))
        finally:
            self._restoring_columns = False

    def _restore_column_widths(self) -> None:
        self._restore_column_layout()

    def _on_section_resized(self, _logical_index: int, _old_size: int, _new_size: int) -> None:
        if self._restoring_columns or self._shutting_down:
            return
        self._col_save_timer.start()

    def _on_section_moved(self, _logical_index: int, _old_visual: int, _new_visual: int) -> None:
        anchor = self.table.horizontalHeader().logicalIndex(0)
        self.model.set_group_anchor_col(anchor)
        self._sync_group_spans_and_heights(self._last_group_span_rows, force=True)
        if self._restoring_columns or self._shutting_down:
            return
        self._col_save_timer.start()

    def save_column_layout(self) -> None:
        """Mevcut sütun genişliklerini ve görsel sırasını `settings.json` içine kaydeder."""
        if self.settings is None:
            return
        header = self.table.horizontalHeader()
        widths = {
            key: max(_MIN_COLUMN_WIDTH, min(_MAX_COLUMN_WIDTH, int(header.sectionSize(col))))
            for col, key in enumerate(_COLUMN_KEYS)
        }
        order = [_COLUMN_KEYS[header.logicalIndex(v)] for v in range(self.COLUMN_COUNT)]
        self.settings.set("ui.processes_column_widths", widths)
        self.settings.set("ui.processes_column_order", order)

    def save_column_widths(self) -> None:
        """Geriye dönük uyumluluk için sütun genişliği ve sırasını birlikte kaydeder."""
        self.save_column_layout()

    def _sync_group_spans_and_heights(
        self,
        span_rows: tuple[int, ...],
        *,
        force: bool = False,
    ) -> None:
        if not force and span_rows == self._last_group_span_rows:
            return
        for old_row in self._last_group_span_rows:
            if 0 <= old_row < self.model.rowCount():
                self.table.setRowHeight(old_row, _PROC_ROW_HEIGHT)
        self.table.clearSpans()
        anchor_col = max(0, self.table.horizontalHeader().logicalIndex(0))
        self.model.set_group_anchor_col(anchor_col)
        for row_idx in span_rows:
            self.table.setRowHeight(row_idx, _GROUP_ROW_HEIGHT)
            self.table.setSpan(row_idx, anchor_col, 1, self.COLUMN_COUNT)
        self._last_group_span_rows = span_rows

    def shutdown(self) -> None:
        """Arka plan tarama/ikon görevlerini durdurur ve sütun genişliklerini kaydeder."""
        if self._shutting_down:
            return
        if self._col_save_timer.isActive():
            self._col_save_timer.stop()
            self.save_column_widths()
        self._shutting_down = True
        self._scan_generation += 1
        self._icon_generation += 1
        if self._refresh_timer.isActive():
            self._refresh_timer.stop()
        if self._icon_coalesce_timer.isActive():
            self._icon_coalesce_timer.stop()
        self._pending_icon_queue.clear()
        self._pending_icon_set.clear()
        self._scan_done_event.wait(1.0)
        self._icon_done_event.wait(1.0)
        if hasattr(self.monitor, "close"):
            try:
                self.monitor.close()
            except Exception:
                pass
        self._scan_in_progress = False
        self._icon_job_running = False

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._shutting_down:
            return
        self.sync_scan_interval()
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()
        if not self._scan_in_progress and self._last_snapshot is None:
            self.refresh_processes()

    def hideEvent(self, event) -> None:
        if self._refresh_timer.isActive():
            self._refresh_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)

    # --- Sıralama & Gruplama API ---
    def is_grouped_mode(self) -> bool:
        return self._sort_col == self.COL_NAME

    def sort_by_column(self, col: int, order: Qt.SortOrder | None = None) -> None:
        if col < 0 or col >= self.COLUMN_COUNT:
            return
        if order is None:
            if col == self._sort_col:
                order = (
                    Qt.SortOrder.DescendingOrder
                    if self._sort_order == Qt.SortOrder.AscendingOrder
                    else Qt.SortOrder.AscendingOrder
                )
            else:
                order = (
                    Qt.SortOrder.DescendingOrder
                    if col
                    in (
                        self.COL_CPU,
                        self.COL_MEMORY,
                        self.COL_DISK,
                        self.COL_NETWORK,
                        self.COL_GPU,
                    )
                    else Qt.SortOrder.AscendingOrder
                )
        self._sort_col = col
        self._sort_order = order
        self.table.horizontalHeader().setSortIndicator(col, order)
        self._render_table()

    def _on_header_clicked(self, col: int) -> None:
        self.sort_by_column(col)

    def _on_cell_clicked(self, row: int, _col: int) -> None:
        group_key = self.model.group_key_at(row)
        if group_key is not None and group_key in _GROUP_ORDER:
            if group_key in self._collapsed_groups:
                self._collapsed_groups.remove(group_key)
            else:
                self._collapsed_groups.add(group_key)
            self._render_table()

    def group_header_rows(self) -> list[tuple[int, str, str]]:
        """Test ve denetim için görünür grup başlığı satırlarını `(row, key, text)` döner."""
        return self.model.group_header_rows()

    def _group_label(self, group_key: str) -> str:
        if group_key == "app":
            return self.loc.t("processes.group.apps")
        return self.loc.t("processes.group.background")

    # --- Dış API ---
    def selected_process(self) -> ProcessInfo | None:
        idx = self.table.currentIndex()
        if not idx.isValid():
            return None
        return self.model.process_at(idx.row())

    def _on_manual_refresh(self) -> None:
        self._feedback_message = ""
        self._feedback_is_warning = False
        self.refresh_processes()

    def refresh_processes(self, *, synchronous: bool = False) -> None:
        """Süreç taramasını arka plan iş parçacığında başlatır (üst üste binmez)."""
        if self._shutting_down:
            return

        if synchronous:
            t0 = time.perf_counter()
            try:
                snapshot = self.monitor.get_snapshot()
            except Exception as exc:
                self._on_scan_failed(self._scan_generation, str(exc))
                return
            self.last_perf_metrics.bg_scan_ms = (time.perf_counter() - t0) * 1000.0
            self._last_snapshot = snapshot
            self._render_table()
            return

        if self._scan_in_progress:
            return

        self._scan_in_progress = True
        self._scan_done_event.clear()
        generation = self._scan_generation
        thread = threading.Thread(
            target=self._run_scan_worker,
            args=(generation,),
            name="ProcessScanWorker",
            daemon=True,
        )
        thread.start()

    def _run_scan_worker(self, generation: int) -> None:
        t0 = time.perf_counter()
        try:
            snapshot = self.monitor.get_snapshot()
        except Exception as exc:
            self._scan_done_event.set()
            try:
                self._scan_signals.failed.emit(generation, str(exc))
            except RuntimeError:
                pass
            return
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self._scan_done_event.set()
        try:
            self._scan_signals.finished.emit(generation, snapshot, elapsed_ms)
        except RuntimeError:
            pass

    def _on_scan_finished(self, generation: int, snapshot: object, bg_scan_ms: float) -> None:
        if generation != self._scan_generation or self._shutting_down:
            return
        self._scan_in_progress = False
        self.last_perf_metrics.bg_scan_ms = float(bg_scan_ms)
        if isinstance(snapshot, SystemSnapshot):
            self._last_snapshot = snapshot
            self._render_table()

    def _on_scan_failed(self, generation: int, error_message: str) -> None:
        if generation != self._scan_generation or self._shutting_down:
            return
        self._scan_in_progress = False
        self._feedback_message = error_message
        self._feedback_is_warning = True
        self._update_summary_label()

    def set_filter_text(self, text: str) -> None:
        """Ad, PID veya Yayımcı içinde anlık filtreleme uygular."""
        normalized = _normalize_search(text).strip()
        if normalized == self._filter_text:
            return
        self._filter_text = normalized
        self._render_table()

    def open_run_task_dialog(self, command_override: str | None = None) -> bool:
        """Doğrudan işletim sisteminin yerel Çalıştır (Run) penceresini bloklamadan açar."""
        t = self.loc.t
        if isinstance(command_override, str):
            cmd = command_override.strip()
            res = self.process_manager.launch_task(cmd)
            if not res.success:
                self._feedback_message = res.message
                self._feedback_is_warning = True
                self._update_summary_label()
                return False
            self._feedback_message = t("processes.msg.launched").format(cmd=cmd, pid=res.pid)
            self._feedback_is_warning = False
            self._update_summary_label()
            self.refresh_processes()
            return True

        res = self.process_manager.open_system_run_dialog(os_name=self._os_lower)
        if res.success:
            self._feedback_message = ""
            self._feedback_is_warning = False
            self._update_summary_label()
            return True

        if res.message == "no_linux_launcher":
            cmd, ok = QInputDialog.getText(
                self,
                t("processes.run_fallback.title"),
                t("processes.run_fallback.prompt"),
            )
            if not ok or not cmd.strip():
                return False
            return self.open_run_task_dialog(command_override=cmd.strip())

        self._feedback_message = res.message or t("processes.msg.run_dialog_failed")
        self._feedback_is_warning = True
        self._update_summary_label()
        return False

    def end_selected_task(
        self,
        *,
        force: bool = False,
        ask_confirmation: bool = True,
        allow_protected: bool = False,
    ) -> bool:
        proc = self.selected_process()
        if proc is None:
            return False

        t = self.loc.t
        res = self.process_manager.terminate_process(
            proc.pid,
            proc.name,
            force=force,
            allow_protected=allow_protected,
        )

        if res.requires_confirmation:
            if not ask_confirmation:
                self._feedback_message = res.message
                self._feedback_is_warning = True
                self._update_summary_label()
                return False
            reason_text = t(f"processes.protect.reason.{res.protection_reason}")
            reply = QMessageBox.warning(
                self,
                t("processes.protect.title"),
                t("processes.protect.body").format(
                    name=proc.name,
                    pid=proc.pid,
                    reason=reason_text,
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return False
            res = self.process_manager.terminate_process(
                proc.pid,
                proc.name,
                force=force,
                allow_protected=True,
            )

        if not res.success:
            if res.error_code == "access_denied":
                self._feedback_message = t("processes.msg.access_denied").format(
                    name=proc.name, pid=proc.pid
                )
            elif res.error_code == "not_found":
                self._feedback_message = t("processes.msg.not_found").format(
                    name=proc.name, pid=proc.pid
                )
            else:
                self._feedback_message = res.message
            self._feedback_is_warning = True
            self._update_summary_label()
            return False

        self._feedback_message = t("processes.msg.terminated").format(
            name=proc.name, pid=proc.pid
        )
        self._feedback_is_warning = False
        self.refresh_processes()
        return True

    def open_selected_location(self) -> bool:
        proc = self.selected_process()
        path = proc.executable_path if proc is not None else ""
        if not path:
            self._feedback_message = self.loc.t("processes.msg.no_file_location")
            self._feedback_is_warning = True
            self._update_summary_label()
            return False
        ok, detail = open_file_location(path, launcher=self._file_launcher)
        if not ok:
            self._feedback_message = detail or self.loc.t("processes.msg.no_file_location")
            self._feedback_is_warning = True
            self._update_summary_label()
            return False
        self._feedback_message = ""
        self._feedback_is_warning = False
        self._update_summary_label()
        return True

    def build_context_menu(self, proc: ProcessInfo | None) -> QMenu:
        menu = QMenu(self)
        t = self.loc.t
        has_proc = proc is not None

        end_action = menu.addAction(t("processes.end_task"))
        end_action.setEnabled(has_proc)
        end_action.setIcon(
            make_icon(
                "stop",
                color=self._tokens.text_primary if has_proc else self._tokens.text_disabled,
                size=16,
            )
        )
        end_action.triggered.connect(lambda: self.end_selected_task(force=False, ask_confirmation=True))

        kill_action = menu.addAction(t("processes.force_kill"))
        kill_action.setEnabled(has_proc)
        kill_action.setIcon(
            make_icon(
                "ban",
                color=self._tokens.text_primary if has_proc else self._tokens.text_disabled,
                size=16,
            )
        )
        kill_action.triggered.connect(lambda: self.end_selected_task(force=True, ask_confirmation=True))

        menu.addSeparator()

        has_path = False
        if proc is not None and proc.executable_path:
            try:
                has_path = Path(proc.executable_path).exists()
            except OSError:
                has_path = False

        open_action = menu.addAction(t("processes.open_location"))
        open_action.setEnabled(has_path)
        open_action.setIcon(
            make_icon(
                "folder",
                color=self._tokens.text_primary if has_path else self._tokens.text_disabled,
                size=16,
            )
        )
        open_action.triggered.connect(self.open_selected_location)
        return menu

    # --- Render & Sıralama ---
    def _sort_key_for_process(self, proc: ProcessInfo):
        if self._sort_col == self.COL_PID:
            return proc.pid
        if self._sort_col == self.COL_PUBLISHER:
            return (0, proc.publisher.lower(), proc.name.lower()) if proc.publisher else (1, "", proc.name.lower())
        if self._sort_col == self.COL_CPU:
            return (proc.cpu_percent, proc.memory_mb, proc.name.lower())
        if self._sort_col == self.COL_MEMORY:
            return (proc.memory_mb, proc.cpu_percent, proc.name.lower())
        if self._sort_col == self.COL_DISK:
            return (proc.disk_mb_s, proc.cpu_percent, proc.name.lower())
        if self._sort_col == self.COL_NETWORK:
            val = proc.network_mbps if proc.network_mbps is not None else -1.0
            return (val, proc.name.lower())
        if self._sort_col == self.COL_GPU:
            val = proc.gpu_percent if proc.gpu_percent is not None else -1.0
            return (val, proc.name.lower())
        return (proc.name.lower(), proc.pid)

    def _filtered_processes(self) -> list[ProcessInfo]:
        if self._last_snapshot is None:
            return []
        needle = self._filter_text
        if not needle:
            return list(self._last_snapshot.processes)
        return [
            p
            for p in self._last_snapshot.processes
            if needle in _normalize_search(f"{p.name} {p.pid} {p.publisher}")
        ]

    def _build_rows_spec(self) -> list[RowEntry]:
        filtered = self._filtered_processes()
        reverse = self._sort_order == Qt.SortOrder.DescendingOrder
        rows_spec: list[RowEntry] = []

        if self.is_grouped_mode():
            buckets: dict[str, list[ProcessInfo]] = {k: [] for k in _GROUP_ORDER}
            for proc in filtered:
                gkey = proc.category if proc.category in buckets else "background"
                buckets[gkey].append(proc)

            for gkey in _GROUP_ORDER:
                items = buckets[gkey]
                if self._filter_text and not items:
                    continue
                items.sort(key=lambda p: (p.name.lower(), p.pid), reverse=reverse)
                collapsed = gkey in self._collapsed_groups
                label = f"{self._group_label(gkey)} ({len(items)})"
                rows_spec.append(_GroupRow(group_key=gkey, count=len(items), collapsed=collapsed, label=label))
                if not collapsed:
                    for proc in items:
                        rows_spec.append(_ProcRow(proc=proc))
        else:
            sorted_procs = sorted(filtered, key=self._sort_key_for_process, reverse=reverse)
            for proc in sorted_procs:
                rows_spec.append(_ProcRow(proc=proc))

        return rows_spec

    def _render_table(self) -> None:
        t_start = time.perf_counter()
        selected = self.selected_process()
        selected_pid = selected.pid if selected is not None else None

        rows_spec = self._build_rows_spec()
        span_rows = tuple(
            idx for idx, entry in enumerate(rows_spec) if isinstance(entry, _GroupRow)
        )

        t_diff = time.perf_counter()
        update_kind, spans_changed = self.model.update_rows(rows_spec)
        diff_ms = (time.perf_counter() - t_diff) * 1000.0

        self._sync_group_spans_and_heights(span_rows, force=spans_changed)

        if selected_pid is not None and update_kind in ("layout", "incremental"):
            cur = self.selected_process()
            if cur is None or cur.pid != selected_pid:
                target_row = self._find_row_by_pid(selected_pid)
                if target_row >= 0:
                    self.table.selectRow(target_row)
                else:
                    self.table.clearSelection()

        self._update_summary_label()
        self._update_action_states()

        total_ms = (time.perf_counter() - t_start) * 1000.0
        self.last_perf_metrics.ui_model_diff_ms = diff_ms
        self.last_perf_metrics.ui_update_ms = total_ms
        self.last_perf_metrics.update_kind = update_kind
        self.last_perf_metrics.reset_count = self.model.reset_count
        logger.debug(
            "Processes refresh: kind=%s bg_scan=%.2fms ui_diff=%.2fms ui_total=%.2fms resets=%d",
            update_kind,
            self.last_perf_metrics.bg_scan_ms,
            diff_ms,
            total_ms,
            self.model.reset_count,
        )

    def _find_row_by_pid(self, pid: int) -> int:
        return self.model.row_for_pid(pid)

    def _update_summary_label(self) -> None:
        if self._feedback_message:
            self.status_label.setText(self._feedback_message)
            color = (
                ("#FBBF24" if self._tokens.is_dark else "#92400E")
                if self._feedback_is_warning
                else self._tokens.text_secondary
            )
        elif self._last_snapshot is None:
            self.status_label.setText("")
            color = self._tokens.text_secondary
        else:
            snap = self._last_snapshot
            gpu_text = (
                f"%{snap.total_gpu_percent:.1f}"
                if snap.total_gpu_percent is not None
                else "—"
            )
            self.status_label.setText(
                self.loc.t("processes.summary").format(
                    count=snap.process_count,
                    cpu=f"{snap.total_cpu_percent:.1f}",
                    mem=f"{snap.total_memory_percent:.1f}",
                    used=f"{snap.used_memory_gb:.1f}",
                    total=f"{snap.total_memory_gb:.1f}",
                    disk=f"{snap.total_disk_mb_s:.1f}",
                    net=f"{snap.total_network_mbps:.1f}",
                    gpu=gpu_text,
                )
            )
            color = self._tokens.text_secondary

        if color != self._last_status_style_color:
            self._last_status_style_color = color
            self.status_label.setStyleSheet(f"padding: 8px 24px 8px 24px; color: {color};")

    def _update_action_states(self) -> None:
        has_sel = self.selected_process() is not None
        if has_sel != self._last_end_enabled:
            self._last_end_enabled = has_sel
            self.end_task_btn.setEnabled(has_sel)
            color = self._tokens.text_primary if has_sel else self._tokens.text_disabled
            self.end_task_btn.setIcon(make_icon("stop", color=color, size=16))

    def _on_selection_changed(self) -> None:
        self._update_action_states()

    def _show_context_menu(self, pos: QPoint) -> None:
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        if self.model.group_key_at(index.row()) is not None:
            return
        self.table.selectRow(index.row())
        proc = self.selected_process()
        if proc is None:
            return
        menu = self.build_context_menu(proc)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _refresh_cmd_icons(self) -> None:
        for btn in self._cmd_buttons:
            icon_name = btn.property("icon_name")
            if icon_name:
                color = self._tokens.text_primary if btn.isEnabled() else self._tokens.text_disabled
                btn.setIcon(make_icon(str(icon_name), color=color, size=16))
        self._last_end_enabled = self.end_task_btn.isEnabled()

    # --- Tema & Lokalizasyon ---
    def retranslate_ui(self, loc: LocalizationManager | None = None) -> None:
        if loc is not None:
            self.loc = loc
        t = self.loc.t
        self.title_label.setText(t("processes.title"))
        self.new_task_btn.setText(t("processes.new_task"))
        self.end_task_btn.setText(t("processes.end_task"))
        self.refresh_btn.setText(t("processes.refresh"))
        self.model.retranslate_ui(self.loc)

        if self._last_snapshot is not None:
            self._render_table()
        else:
            self._update_summary_label()
            self._update_action_states()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self._row_delegate.apply_theme(tokens)
        self.model.apply_theme(tokens)
        self._refresh_cmd_icons()
        self._update_summary_label()
