"""Arka plan AI RAM ve OOM koruma motoru (`core/ai_ram_engine.py`).

Ayarlar (`config/settings.json`), `AppDatabase` sınıflandırması ve
`ProcessManager` koruma kurallarını birleştirerek çalışan süreçleri puanlar:
- `untouchable`, `whitelist_apps`, kritik sistem süreçleri, mevcut uygulama
  süreci, aktif ön plan penceresi ve `essential` uygulamalar **asla** kapatılmaz.
- `system.gaming_fullscreen_mode` açıkken ve tam ekran uygulama/oyun algılandığında
  normal uyarı/öneri müdahaleleri ertelenir (acil OOM eşiği hariç).
- `ai.intervention_mode`:
  - `never_close`: OOM kritik sınırı aşılmadıkça kapatma veya öneri tetiklenmez.
  - `ask_user`: Güvenli adaylar için onay isteği üretir.
  - `auto`: Güvenli adayları otomatik kapatır ve telemetriye kaydeder.
- `ai.ram_critical_oom_percent` aşıldığında acil OOM koruması devreye girer.
"""

from __future__ import annotations

import os
import platform
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal

from core.app_database import AppDatabase, ClassifiedProcess
from core.process_manager import ProcessManager
from core.system_monitor import SystemMonitor, SystemSnapshot
from services.settings_service import SettingsManager, normalize_intervention_mode

_SHELL_WINDOW_CLASSES = frozenset(
    {
        "Progman",
        "WorkerW",
        "Shell_TrayWnd",
        "Shell_SecondaryTrayWnd",
    }
)

_SENSITIVITY_CONFIG: dict[str, tuple[float, float]] = {
    # (minimum_ram_mb, idle_multiplier_of_configured_minutes)
    "conservative": (40.0, 1.0),
    "balanced": (20.0, 0.5),
    "aggressive": (10.0, 1.0 / 6.0),
}


def is_fullscreen_app_active(self_pid: int | None = None) -> bool:
    """Ön planda tam ekran bir uygulama/oyun olup olmadığını güvenli biçimde denetler."""
    my_pid = self_pid if self_pid is not None else os.getpid()
    sys_name = platform.system().lower()

    if sys_name == "windows":
        try:
            import ctypes
            import ctypes.wintypes as wintypes

            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return False

            fg_pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(fg_pid))
            if int(fg_pid.value) == my_pid:
                return False

            cls_buf = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls_buf, 64)
            if cls_buf.value in _SHELL_WINDOW_CLASSES:
                return False

            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return False

            class _MONITORINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD),
                ]

            hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
            if not hmon:
                return False
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                return False

            mon = mi.rcMonitor
            return (
                rect.left <= mon.left
                and rect.top <= mon.top
                and rect.right >= mon.right
                and rect.bottom >= mon.bottom
            )
        except Exception:
            return False

    if sys_name == "linux":
        try:
            root_res = subprocess.run(
                ["xprop", "-root", "_NET_ACTIVE_WINDOW"],
                capture_output=True,
                text=True,
                timeout=0.5,
                check=False,
            )
            if root_res.returncode != 0 or "#" not in root_res.stdout:
                return False
            win_id = root_res.stdout.rsplit("#", 1)[1].strip().split(",")[0].strip()
            if not win_id or win_id == "0x0":
                return False
            state_res = subprocess.run(
                ["xprop", "-id", win_id, "_NET_WM_STATE"],
                capture_output=True,
                text=True,
                timeout=0.5,
                check=False,
            )
            return state_res.returncode == 0 and "_NET_WM_STATE_FULLSCREEN" in state_res.stdout
        except Exception:
            return False

    return False


@dataclass(slots=True)
class CandidateScore:
    """AI motorunun kapatma adayı olarak puanladığı güvenli süreç."""

    process: ClassifiedProcess
    score: float
    idle_seconds: float
    reason_code: str


@dataclass(slots=True)
class InterventionRecord:
    """Tamamlanan bir otomatik, OOM veya onaylı müdahalenin özet kaydı."""

    timestamp: float
    trigger: str  # "oom_critical" | "auto" | "ask_user"
    mode: str  # "ask_user" | "auto" | "never_close"
    closed_names: tuple[str, ...]
    closed_pids: tuple[int, ...]
    failed_count: int
    freed_mb: float


@dataclass(slots=True)
class AiEngineDecision:
    """Tek bir bellek değerlendirme turunun çıktısı."""

    timestamp: float
    ram_percent: float
    trigger: str  # "normal" | "warning" | "oom_critical"
    mode: str  # "ask_user" | "auto" | "never_close"
    deferred_fullscreen: bool = False
    candidates: list[CandidateScore] = field(default_factory=list)
    closed_pids: list[int] = field(default_factory=list)
    failed_pids: list[int] = field(default_factory=list)
    freed_mb: float = 0.0


class AiRamEngine:
    """Süreç boşta kalma/kullanım puanlaması ve OOM korumalı RAM yönetim motoru."""

    def __init__(
        self,
        settings_manager: SettingsManager,
        app_database: AppDatabase,
        process_manager: ProcessManager,
        *,
        fullscreen_detector: Callable[[], bool] | None = None,
        telemetry_logger: Any | None = None,
        prompt_cooldown_seconds: float = 60.0,
    ) -> None:
        self.settings = settings_manager
        self.db = app_database
        self.process_manager = process_manager
        self._fullscreen_detector = fullscreen_detector or is_fullscreen_app_active
        self.telemetry_logger = telemetry_logger
        self.prompt_cooldown_seconds = float(prompt_cooldown_seconds)

        self._lock = threading.Lock()
        self._pid_idle_since: dict[int, float] = {}
        self._last_prompt_at: float = -1e9
        self._history: list[AiEngineDecision] = []
        self._interventions: list[InterventionRecord] = []
        self._total_freed_mb: float = 0.0

    def _update_idle_tracker(self, snapshot: SystemSnapshot, now: float) -> dict[int, float]:
        alive_pids: set[int] = set()
        idle_map: dict[int, float] = {}
        for proc in snapshot.processes:
            alive_pids.add(proc.pid)
            if proc.cpu_percent <= 1.5:
                since = self._pid_idle_since.setdefault(proc.pid, now)
                idle_map[proc.pid] = max(0.0, now - since)
            else:
                self._pid_idle_since[proc.pid] = now
                idle_map[proc.pid] = 0.0

        stale = [pid for pid in self._pid_idle_since if pid not in alive_pids]
        for pid in stale:
            self._pid_idle_since.pop(pid, None)
        return idle_map

    def _score_candidates(
        self,
        snapshot: SystemSnapshot,
        idle_map: dict[int, float],
        *,
        sensitivity: str,
        idle_minutes: float,
        is_oom: bool,
        active_window_pid: int | None,
        lang: str,
    ) -> list[CandidateScore]:
        min_ram_mb, idle_mult = _SENSITIVITY_CONFIG.get(sensitivity, _SENSITIVITY_CONFIG["balanced"])
        required_idle_sec = 0.0 if is_oom else max(0.0, idle_minutes * 60.0 * idle_mult)

        summary = self.db.classify_snapshot(
            snapshot,
            settings_manager=self.settings,
            lang=lang,
        )
        candidates: list[CandidateScore] = []
        for cp in summary.items:
            if cp.classification != "unnecessary" or not cp.can_terminate:
                continue

            protected, _reason = self.process_manager.check_protection(
                cp.pid,
                cp.process_name,
                active_window_pid=-1 if is_oom else active_window_pid,
            )
            if protected:
                continue

            idle_sec = idle_map.get(cp.pid, 0.0)
            is_blacklisted = cp.source == "blacklist"
            if not is_oom:
                if cp.memory_mb < min_ram_mb and not is_blacklisted:
                    continue
                if idle_sec < required_idle_sec and not is_blacklisted:
                    continue

            ram_score = min(100.0, max(0.0, cp.memory_mb / 10.0))
            idle_score = min(40.0, idle_sec / 60.0)
            blacklist_bonus = 50.0 if is_blacklisted else 0.0
            total_score = round(ram_score + idle_score + blacklist_bonus, 2)
            reason_code = "blacklist" if is_blacklisted else ("oom_unnecessary" if is_oom else "idle_unnecessary")
            candidates.append(
                CandidateScore(
                    process=cp,
                    score=total_score,
                    idle_seconds=idle_sec,
                    reason_code=reason_code,
                )
            )

        if is_oom:
            candidates.sort(key=lambda c: (-c.process.memory_mb, -c.score, c.process.pid))
        else:
            candidates.sort(key=lambda c: (-c.score, -c.process.memory_mb, c.process.pid))
        return candidates

    def _log_decision(self, decision: AiEngineDecision) -> None:
        if self.telemetry_logger is None:
            return
        try:
            self.telemetry_logger.record_event(
                "ai_decision",
                {
                    "timestamp": decision.timestamp,
                    "ram_percent": decision.ram_percent,
                    "trigger": decision.trigger,
                    "mode": decision.mode,
                    "deferred_fullscreen": decision.deferred_fullscreen,
                    "closed_pids": list(decision.closed_pids),
                    "failed_pids": list(decision.failed_pids),
                    "freed_mb": round(decision.freed_mb, 1),
                    "candidate_count": len(decision.candidates),
                },
                now=decision.timestamp,
            )
        except Exception:
            pass

    def _record_intervention(
        self,
        *,
        timestamp: float,
        trigger: str,
        mode: str,
        candidates: list[CandidateScore],
        closed_pids: list[int],
        failed_pids: list[int],
        freed_mb: float,
    ) -> None:
        if not closed_pids and not failed_pids:
            return
        closed_set = set(closed_pids)
        names = tuple(c.process.display_name for c in candidates if c.process.pid in closed_set)
        rec = InterventionRecord(
            timestamp=timestamp,
            trigger=trigger,
            mode=mode,
            closed_names=names,
            closed_pids=tuple(closed_pids),
            failed_count=len(failed_pids),
            freed_mb=round(max(0.0, freed_mb), 1),
        )
        self._interventions.append(rec)
        if len(self._interventions) > 200:
            del self._interventions[:-200]
        self._total_freed_mb = round(self._total_freed_mb + rec.freed_mb, 1)

    def _close_candidates(
        self,
        candidates: list[CandidateScore],
        *,
        active_window_pid: int | None,
        total_memory_gb: float,
        current_ram_percent: float,
        target_ram_percent: float,
        is_oom: bool = False,
        force: bool = False,
    ) -> tuple[list[int], list[int], float]:
        closed_pids: list[int] = []
        failed_pids: list[int] = []
        freed_mb = 0.0
        projected_pct = current_ram_percent
        total_mb = max(1024.0, float(total_memory_gb) * 1024.0)
        effective_fg_pid = -1 if is_oom else active_window_pid

        for cand in candidates:
            cp = cand.process
            if cp.classification == "untouchable" or not cp.can_terminate:
                continue
            protected, _reason = self.process_manager.check_protection(
                cp.pid,
                cp.process_name,
                active_window_pid=effective_fg_pid,
            )
            if protected:
                continue
            res = self.process_manager.terminate_process(
                cp.pid,
                cp.process_name,
                force=force,
                allow_protected=False,
                active_window_pid=effective_fg_pid,
            )
            if res.success:
                closed_pids.append(cp.pid)
                freed_mb += max(0.0, cp.memory_mb)
                projected_pct = max(0.0, current_ram_percent - (freed_mb / total_mb) * 100.0)
                if projected_pct < target_ram_percent:
                    break
            else:
                failed_pids.append(cp.pid)

        return (closed_pids, failed_pids, round(freed_mb, 1))

    def evaluate_snapshot(
        self,
        snapshot: SystemSnapshot,
        *,
        now: float | None = None,
        active_window_pid: int | None = None,
        lang: str = "tr",
    ) -> AiEngineDecision:
        """Verilen sistem anlık görüntüsünü aktif ayarlara göre değerlendirip karar üretir."""
        ts = float(time.time() if now is None else now)
        warning_pct = float(self.settings.get("ai.ram_warning_percent", 75))
        critical_pct = float(self.settings.get("ai.ram_critical_oom_percent", 90))
        sensitivity = str(self.settings.get("ai.sensitivity_mode", "balanced")).strip().lower()
        idle_minutes = float(self.settings.get("ai.background_idle_minutes", 30))
        mode = normalize_intervention_mode(self.settings.get("ai.intervention_mode", "ask_user"))
        gaming_mode = bool(self.settings.get("system.gaming_fullscreen_mode", True))
        ram_pct = float(snapshot.total_memory_percent)

        with self._lock:
            idle_map = self._update_idle_tracker(snapshot, ts)

            if ram_pct >= critical_pct:
                candidates = self._score_candidates(
                    snapshot,
                    idle_map,
                    sensitivity=sensitivity,
                    idle_minutes=idle_minutes,
                    is_oom=True,
                    active_window_pid=active_window_pid,
                    lang=lang,
                )
                closed, failed, freed = self._close_candidates(
                    candidates,
                    active_window_pid=active_window_pid,
                    total_memory_gb=snapshot.total_memory_gb,
                    current_ram_percent=ram_pct,
                    target_ram_percent=warning_pct,
                    is_oom=True,
                    force=False,
                )
                decision = AiEngineDecision(
                    timestamp=ts,
                    ram_percent=ram_pct,
                    trigger="oom_critical",
                    mode=mode,
                    candidates=candidates,
                    closed_pids=closed,
                    failed_pids=failed,
                    freed_mb=freed,
                )
                self._record_intervention(
                    timestamp=ts,
                    trigger="oom_critical",
                    mode=mode,
                    candidates=candidates,
                    closed_pids=closed,
                    failed_pids=failed,
                    freed_mb=freed,
                )
                self._history.append(decision)
                self._log_decision(decision)
                return decision

            if ram_pct < warning_pct:
                return AiEngineDecision(
                    timestamp=ts,
                    ram_percent=ram_pct,
                    trigger="normal",
                    mode=mode,
                )

            if mode == "never_close":
                return AiEngineDecision(
                    timestamp=ts,
                    ram_percent=ram_pct,
                    trigger="warning",
                    mode=mode,
                )

            if gaming_mode and self._fullscreen_detector():
                decision = AiEngineDecision(
                    timestamp=ts,
                    ram_percent=ram_pct,
                    trigger="warning",
                    mode=mode,
                    deferred_fullscreen=True,
                )
                self._history.append(decision)
                return decision

            candidates = self._score_candidates(
                snapshot,
                idle_map,
                sensitivity=sensitivity,
                idle_minutes=idle_minutes,
                is_oom=False,
                active_window_pid=active_window_pid,
                lang=lang,
            )
            if not candidates:
                return AiEngineDecision(
                    timestamp=ts,
                    ram_percent=ram_pct,
                    trigger="warning",
                    mode=mode,
                )

            if mode == "auto":
                closed, failed, freed = self._close_candidates(
                    candidates,
                    active_window_pid=active_window_pid,
                    total_memory_gb=snapshot.total_memory_gb,
                    current_ram_percent=ram_pct,
                    target_ram_percent=warning_pct,
                    force=False,
                )
                decision = AiEngineDecision(
                    timestamp=ts,
                    ram_percent=ram_pct,
                    trigger="warning",
                    mode=mode,
                    candidates=candidates,
                    closed_pids=closed,
                    failed_pids=failed,
                    freed_mb=freed,
                )
                self._record_intervention(
                    timestamp=ts,
                    trigger="auto",
                    mode=mode,
                    candidates=candidates,
                    closed_pids=closed,
                    failed_pids=failed,
                    freed_mb=freed,
                )
                self._history.append(decision)
                self._log_decision(decision)
                return decision

            # ask_user modu (soğuma süresi uygulanır)
            if (ts - self._last_prompt_at) < self.prompt_cooldown_seconds:
                return AiEngineDecision(
                    timestamp=ts,
                    ram_percent=ram_pct,
                    trigger="warning",
                    mode=mode,
                )
            self._last_prompt_at = ts
            decision = AiEngineDecision(
                timestamp=ts,
                ram_percent=ram_pct,
                trigger="warning",
                mode=mode,
                candidates=candidates,
            )
            self._history.append(decision)
            self._log_decision(decision)
            return decision

    def approve_candidates(
        self,
        candidates: list[CandidateScore],
        *,
        active_window_pid: int | None = None,
    ) -> tuple[list[int], list[int], float]:
        """`ask_user` modunda kullanıcı onayladığında güvenli adayları kapatır."""
        ts = float(time.time())
        with self._lock:
            closed, failed, freed = self._close_candidates(
                candidates,
                active_window_pid=active_window_pid,
                total_memory_gb=16.0,
                current_ram_percent=100.0,
                target_ram_percent=0.0,
                is_oom=False,
                force=False,
            )
            self._record_intervention(
                timestamp=ts,
                trigger="ask_user",
                mode="ask_user",
                candidates=candidates,
                closed_pids=closed,
                failed_pids=failed,
                freed_mb=freed,
            )
            decision = AiEngineDecision(
                timestamp=ts,
                ram_percent=0.0,
                trigger="warning",
                mode="ask_user",
                candidates=candidates,
                closed_pids=closed,
                failed_pids=failed,
                freed_mb=freed,
            )
            self._log_decision(decision)
            return (closed, failed, freed)

    def interventions(self) -> list[InterventionRecord]:
        with self._lock:
            return list(reversed(self._interventions))

    def total_freed_mb(self) -> float:
        with self._lock:
            return round(self._total_freed_mb, 1)

    def history(self) -> list[AiEngineDecision]:
        with self._lock:
            return list(self._history)

    def reset_ai_data(self) -> None:
        """Bellekteki boşta kalma geçmişini, müdahale kayıtlarını ve telemetriyi temizler."""
        with self._lock:
            self._pid_idle_since.clear()
            self._history.clear()
            self._interventions.clear()
            self._total_freed_mb = 0.0
            self._last_prompt_at = -1e9
        if self.telemetry_logger is not None:
            try:
                self.telemetry_logger.clear_logs()
            except Exception:
                pass


class _EngineSignals(QObject):
    finished = Signal(int, object)


class AiRamEngineRunner(QObject):
    """`AiRamEngine` değerlendirmelerini UI thread'ini bloklamadan arka planda çalıştırır."""

    decision_ready = Signal(object)
    approval_requested = Signal(object)

    def __init__(
        self,
        engine: AiRamEngine,
        monitor: SystemMonitor,
        settings_manager: SettingsManager,
        *,
        lang_provider: Callable[[], str] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.monitor = monitor
        self.settings = settings_manager
        self._lang_provider = lang_provider or (lambda: str(self.settings.get("app.language", "tr")))

        self._signals = _EngineSignals(self)
        self._signals.finished.connect(self._on_eval_finished, Qt.ConnectionType.QueuedConnection)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.trigger_evaluation)
        self._done_event = threading.Event()
        self._done_event.set()
        self._in_progress: bool = False
        self._generation: int = 0
        self._shutting_down: bool = False

    def _refresh_interval(self) -> None:
        sec = max(2, int(self.settings.get("ai.scan_interval_seconds", 2)))
        self._timer.setInterval(sec * 1000)

    def start(self) -> None:
        if self._shutting_down:
            return
        self._refresh_interval()
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        self._generation += 1
        self.stop()
        self._done_event.wait(1.0)
        self._in_progress = False

    def trigger_evaluation(self) -> bool:
        if self._shutting_down or self._in_progress:
            return False
        self._refresh_interval()
        self._in_progress = True
        self._done_event.clear()
        gen = self._generation
        lang = self._lang_provider()
        threading.Thread(
            target=self._run_worker,
            args=(gen, lang),
            name="AiRamEngineWorker",
            daemon=True,
        ).start()
        return True

    def _run_worker(self, generation: int, lang: str) -> None:
        decision: AiEngineDecision | None = None
        try:
            snap = self.monitor.get_snapshot()
            decision = self.engine.evaluate_snapshot(snap, lang=lang)
        except Exception:
            decision = None
        finally:
            self._done_event.set()
        if decision is not None:
            try:
                self._signals.finished.emit(generation, decision)
            except RuntimeError:
                pass

    def _on_eval_finished(self, generation: int, decision: object) -> None:
        if generation != self._generation or self._shutting_down:
            return
        self._in_progress = False
        if not isinstance(decision, AiEngineDecision):
            return
        self.decision_ready.emit(decision)
        if decision.trigger == "warning" and decision.mode == "ask_user" and decision.candidates:
            self.approval_requested.emit(decision)
