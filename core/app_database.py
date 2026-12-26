"""Uygulama sınıflandırma veritabanı ve eşleştirme motoru (`core/app_database.py`).

`AI_Smart_RAM_Manager_DataBase/app_database.json` dosyasını okuyarak çalışan
süreçleri 3 temel kategoriye ayırır:
- **`untouchable`:** Anti-cheat, aktif rekabetçi/online oyunlar, kritik sistem ve
  güvenlik süreçleri (ve kullanıcı beyaz listesi). AI **asla** dokunmaz.
- **`essential`:** Aktif tarayıcılar, geliştirme araçları, iletişim uygulamaları,
  ofis ve temel donanım/ses/GPU kontrol yazılımları.
- **`unnecessary`:** Güncelleyiciler, telemetri/bloatware, oyun kapalıyken boşta
  kalan başlatıcılar ve yardımcı süreçler (ve kullanıcı kara listesi).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.paths import get_app_database_path, get_user_data_dir
from core.process_manager import CRITICAL_SYSTEM_PROCESSES
from core.system_monitor import ProcessInfo, SystemSnapshot

APP_DB_DIR_NAME = "AI_Smart_RAM_Manager_DataBase"
DEFAULT_APP_DB_PATH = get_app_database_path()
VALID_CLASSIFICATIONS = frozenset({"untouchable", "essential", "unnecessary"})


def resolve_app_db_path(db_path: Path | str | None = None) -> Path:
    """Veritabanı yolunu yazılabilir kullanıcı veri dizinine göre mutlak yola çözümler."""
    if db_path is None or str(db_path).strip() == "":
        return DEFAULT_APP_DB_PATH
    candidate = Path(db_path)
    if candidate.is_absolute():
        return candidate.resolve()
    return (get_user_data_dir() / candidate).resolve()


@dataclass(slots=True)
class AppRecord:
    """`AI_Smart_RAM_Manager_DataBase/app_database.json` içindeki tek bir uygulama kaydı."""

    id: str
    process_names: tuple[str, ...]
    display_name: str
    company: str
    app_type: str
    classification: str  # "untouchable" | "essential" | "unnecessary"
    platforms: tuple[str, ...]
    reason: str
    reason_tr: str

    def localized_reason(self, lang: str = "tr") -> str:
        return self.reason_tr if lang.lower().startswith("tr") else self.reason


@dataclass(slots=True)
class ClassifiedProcess:
    """Sınıflandırma veritabanı ve kullanıcı kurallarıyla eşleştirilmiş canlı süreç."""

    pid: int
    process_name: str
    display_name: str
    company: str
    app_type: str
    classification: str  # "untouchable" | "essential" | "unnecessary" | "unknown"
    reason: str
    memory_mb: float
    cpu_percent: float
    executable_path: str
    source: str  # "database" | "critical_system" | "whitelist" | "blacklist" | "unknown"
    can_terminate: bool


@dataclass(slots=True)
class AiAnalysisSummary:
    """Çalışan süreçlerin toplu AI analiz sonucu."""

    items: list[ClassifiedProcess]
    untouchable_count: int
    essential_count: int
    unnecessary_count: int
    unknown_count: int
    reclaimable_ram_mb: float


class AppDatabase:
    """Yerel JSON tabanlı uygulama sınıflandırma veritabanı."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = resolve_app_db_path(db_path)
        self._records: list[AppRecord] = []
        self._index: dict[str, AppRecord] = {}
        self._self_pid = os.getpid()
        self.reload()

    def reload(self) -> None:
        self._records.clear()
        self._index.clear()
        if not self.db_path.is_file():
            return
        with self.db_path.open("r", encoding="utf-8") as fh:
            raw = json.load(fh)
        apps = raw.get("apps", []) if isinstance(raw, dict) else []
        for entry in apps:
            if not isinstance(entry, dict):
                continue
            cls_name = str(entry.get("classification") or "").strip().lower()
            if cls_name not in VALID_CLASSIFICATIONS:
                continue
            proc_names = tuple(
                str(n).strip().lower() for n in entry.get("process_names", []) if str(n).strip()
            )
            if not proc_names:
                continue
            rec = AppRecord(
                id=str(entry.get("id") or proc_names[0]),
                process_names=proc_names,
                display_name=str(entry.get("display_name") or proc_names[0]),
                company=str(entry.get("company") or ""),
                app_type=str(entry.get("app_type") or "other"),
                classification=cls_name,
                platforms=tuple(str(p).strip().lower() for p in entry.get("platforms", [])),
                reason=str(entry.get("reason") or ""),
                reason_tr=str(entry.get("reason_tr") or entry.get("reason") or ""),
            )
            self._records.append(rec)
            for pname in proc_names:
                self._index[pname] = rec

    def is_missing(self) -> bool:
        """Yerel veritabanı dosyasının diskte bulunup bulunmadığını döner."""
        return not self.db_path.is_file()

    def is_empty(self) -> bool:
        """Bellekte yüklü geçerli uygulama kaydı olup olmadığını döner."""
        return len(self._records) == 0

    def all_records(self) -> list[AppRecord]:
        return list(self._records)

    def lookup(self, process_name: str) -> AppRecord | None:
        key = (process_name or "").strip().lower()
        if not key:
            return None
        return self._index.get(key)

    def classify_process(
        self,
        proc: ProcessInfo,
        *,
        whitelist: set[str] | frozenset[str] = frozenset(),
        blacklist: set[str] | frozenset[str] = frozenset(),
        blacklist_enabled: bool = True,
        lang: str = "tr",
    ) -> ClassifiedProcess:
        """Süreci katı güvenlik önceliğiyle sınıflandırır."""
        name_low = (proc.name or "").strip().lower()
        rec = self.lookup(name_low)
        is_tr = lang.lower().startswith("tr")

        # 1. Kendi sürecimiz veya kritik sistem süreci her zaman dokunulmazdır
        if proc.pid == self._self_pid:
            return ClassifiedProcess(
                pid=proc.pid,
                process_name=proc.name,
                display_name="AI Smart RAM Manager",
                company="Local",
                app_type="system",
                classification="untouchable",
                reason="Çalışan yönetim uygulaması; kapatılamaz." if is_tr else "Active manager application; protected.",
                memory_mb=proc.memory_mb,
                cpu_percent=proc.cpu_percent,
                executable_path=proc.executable_path,
                source="critical_system",
                can_terminate=False,
            )

        if name_low in CRITICAL_SYSTEM_PROCESSES or (rec is not None and rec.classification == "untouchable"):
            if rec is not None:
                return ClassifiedProcess(
                    pid=proc.pid,
                    process_name=proc.name,
                    display_name=rec.display_name,
                    company=rec.company or proc.publisher,
                    app_type=rec.app_type,
                    classification="untouchable",
                    reason=rec.localized_reason(lang),
                    memory_mb=proc.memory_mb,
                    cpu_percent=proc.cpu_percent,
                    executable_path=proc.executable_path,
                    source="database",
                    can_terminate=False,
                )
            return ClassifiedProcess(
                pid=proc.pid,
                process_name=proc.name,
                display_name=proc.name,
                company=proc.publisher,
                app_type="system",
                classification="untouchable",
                reason="Kritik işletim sistemi süreci." if is_tr else "Critical operating system process.",
                memory_mb=proc.memory_mb,
                cpu_percent=proc.cpu_percent,
                executable_path=proc.executable_path,
                source="critical_system",
                can_terminate=False,
            )

        # 2. Kullanıcı beyaz listesi
        if name_low in whitelist:
            return ClassifiedProcess(
                pid=proc.pid,
                process_name=proc.name,
                display_name=rec.display_name if rec is not None else proc.name,
                company=(rec.company if rec is not None else "") or proc.publisher,
                app_type=rec.app_type if rec is not None else "whitelist",
                classification="untouchable",
                reason="Kullanıcı beyaz listesinde korunuyor." if is_tr else "Protected by user whitelist.",
                memory_mb=proc.memory_mb,
                cpu_percent=proc.cpu_percent,
                executable_path=proc.executable_path,
                source="whitelist",
                can_terminate=False,
            )

        # 3. Kullanıcı kara listesi (dokunulmazları ASLA ezemez!)
        if blacklist_enabled and name_low in blacklist:
            return ClassifiedProcess(
                pid=proc.pid,
                process_name=proc.name,
                display_name=rec.display_name if rec is not None else proc.name,
                company=(rec.company if rec is not None else "") or proc.publisher,
                app_type=rec.app_type if rec is not None else "blacklist",
                classification="unnecessary",
                reason="Kullanıcı kara listesinde işaretli." if is_tr else "Flagged by user blacklist.",
                memory_mb=proc.memory_mb,
                cpu_percent=proc.cpu_percent,
                executable_path=proc.executable_path,
                source="blacklist",
                can_terminate=True,
            )

        # 4. Veritabanı essential / unnecessary
        if rec is not None:
            return ClassifiedProcess(
                pid=proc.pid,
                process_name=proc.name,
                display_name=rec.display_name,
                company=rec.company or proc.publisher,
                app_type=rec.app_type,
                classification=rec.classification,
                reason=rec.localized_reason(lang),
                memory_mb=proc.memory_mb,
                cpu_percent=proc.cpu_percent,
                executable_path=proc.executable_path,
                source="database",
                can_terminate=True,
            )

        # 5. Veritabanında eşleşmeyen süreç
        return ClassifiedProcess(
            pid=proc.pid,
            process_name=proc.name,
            display_name=proc.name,
            company=proc.publisher,
            app_type="other",
            classification="unknown",
            reason="Veritabanında kayıtlı değil." if is_tr else "Not listed in app database.",
            memory_mb=proc.memory_mb,
            cpu_percent=proc.cpu_percent,
            executable_path=proc.executable_path,
            source="unknown",
            can_terminate=True,
        )

    def classify_snapshot(
        self,
        snapshot: SystemSnapshot,
        *,
        settings_manager: Any | None = None,
        lang: str = "tr",
    ) -> AiAnalysisSummary:
        whitelist: set[str] = set()
        blacklist: set[str] = set()
        blacklist_enabled = True

        if settings_manager is not None:
            wl = settings_manager.get("security.whitelist_apps", [])
            if isinstance(wl, list):
                whitelist = {str(x).strip().lower() for x in wl if str(x).strip()}
            bl = settings_manager.get("security.blacklist_apps", [])
            if isinstance(bl, list):
                blacklist = {str(x).strip().lower() for x in bl if str(x).strip()}
            blacklist_enabled = bool(settings_manager.get("security.blacklist_enabled", True))

        items: list[ClassifiedProcess] = []
        untouchable_n = 0
        essential_n = 0
        unnecessary_n = 0
        unknown_n = 0
        reclaimable_mb = 0.0

        for proc in snapshot.processes:
            cp = self.classify_process(
                proc,
                whitelist=whitelist,
                blacklist=blacklist,
                blacklist_enabled=blacklist_enabled,
                lang=lang,
            )
            items.append(cp)
            if cp.classification == "untouchable":
                untouchable_n += 1
            elif cp.classification == "essential":
                essential_n += 1
            elif cp.classification == "unnecessary":
                unnecessary_n += 1
                reclaimable_mb += max(0.0, cp.memory_mb)
            else:
                unknown_n += 1

        return AiAnalysisSummary(
            items=items,
            untouchable_count=untouchable_n,
            essential_count=essential_n,
            unnecessary_count=unnecessary_n,
            unknown_count=unknown_n,
            reclaimable_ram_mb=round(reclaimable_mb, 1),
        )
