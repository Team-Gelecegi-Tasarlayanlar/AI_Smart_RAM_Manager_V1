"""SHA-256 tabanlı uzaktan uygulama veritabanı güncelleme servisi (`core/db_updater.py`).

`AI_Smart_RAM_Manager_DataBase/app_database.json` dosyasının yerel SHA-256
özetini GitHub raw deposundaki `sha256.txt` dosyasıyla karşılaştırır. Hash'ler
farklıysa (veya yerel dosya yoksa) güncel JSON dosyasını indirir, SHA-256 ve
şema doğrulamasından geçirip atomik olarak diske yazar.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from core.app_database import (
    VALID_CLASSIFICATIONS,
    AppDatabase,
    resolve_app_db_path,
)

GITHUB_REPO_URL = "https://github.com/Team-Gelecegi-Tasarlayanlar/AI_Smart_RAM_Manager_DataBase"
RAW_BASE_URL = "https://raw.githubusercontent.com/Team-Gelecegi-Tasarlayanlar/AI_Smart_RAM_Manager_DataBase/main"
REMOTE_SHA256_URL = f"{RAW_BASE_URL}/sha256.txt"
REMOTE_DB_URL = f"{RAW_BASE_URL}/app_database.json"
DEFAULT_TIMEOUT_SECONDS = 8.0

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_CHUNK_SIZE = 65536


def compute_bytes_sha256(data: bytes) -> str:
    """Verilen ham bayt dizisinin küçük harfli 64 karakterlik SHA-256 özetini döner."""
    return hashlib.sha256(data).hexdigest().lower()


def compute_candidate_sha256s(data: bytes) -> set[str]:
    """Ham, LF normalize ve baştaki/sondaki boşluk kırpılmış SHA-256 adaylarını döner."""
    lf = data.replace(b"\r\n", b"\n")
    return {
        compute_bytes_sha256(data),
        compute_bytes_sha256(lf),
        compute_bytes_sha256(data.strip()),
        compute_bytes_sha256(lf.strip()),
    }


def matches_sha256(data: bytes, expected_hex: str) -> bool:
    """Ham baytların verilen SHA-256 özetiyle (satır sonu/boşluk toleranslı) eşleşmesini doğrular."""
    return expected_hex.strip().lower() in compute_candidate_sha256s(data)


def compute_file_sha256(path: Path | str) -> str | None:
    """Yerel dosyanın SHA-256 özetini akış halinde hesaplar; dosya yoksa `None` döner."""
    target = Path(path)
    if not target.is_file():
        return None
    digest = hashlib.sha256()
    with target.open("rb") as fh:
        while True:
            chunk = fh.read(_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest().lower()


def parse_sha256_text(text: str) -> str:
    """`sha256.txt` içeriğinden (tek hash veya `sha256sum` biçiminden) geçerli özeti ayrıştırır."""
    cleaned = (text or "").lstrip("\ufeff")
    for line in cleaned.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        token = stripped.split()[0].lower()
        if _SHA256_HEX_RE.fullmatch(token):
            return token
        raise ValueError(f"Geçersiz SHA-256 değeri: {token!r}")
    raise ValueError("SHA-256 dosyası boş.")


def validate_database_payload(raw_bytes: bytes) -> int:
    """İndirilen ham baytların geçerli bir `app_database.json` olduğunu doğrular ve kayıt sayısını döner."""
    decoded = raw_bytes.decode("utf-8")
    parsed = json.loads(decoded)
    if not isinstance(parsed, dict):
        raise ValueError("Veritabanı kök nesnesi JSON object olmalıdır.")
    apps = parsed.get("apps")
    if not isinstance(apps, list):
        raise ValueError("Veritabanı içinde 'apps' listesi bulunamadı.")

    valid_count = 0
    for entry in apps:
        if not isinstance(entry, dict):
            continue
        cls_name = str(entry.get("classification") or "").strip().lower()
        if cls_name not in VALID_CLASSIFICATIONS:
            continue
        proc_names = [
            str(n).strip() for n in entry.get("process_names", []) if str(n).strip()
        ]
        if not proc_names:
            continue
        valid_count += 1

    if valid_count == 0:
        raise ValueError("Veritabanında geçerli uygulama kaydı bulunamadı.")
    return valid_count


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Veriyi önce aynı dizindeki geçici dosyaya yazıp `os.replace` ile atomik olarak taşır."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_fh:
            tmp_path = Path(tmp_fh.name)
            tmp_fh.write(data)
            tmp_fh.flush()
            os.fsync(tmp_fh.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _default_fetcher(url: str, timeout: float) -> bytes:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "AI-Smart-RAM-Manager/1.0",
            "Cache-Control": "no-cache",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


@dataclass(slots=True)
class DbUpdateResult:
    """Uzaktan veritabanı güncelleme denetiminin sonucu."""

    status: str  # "up_to_date" | "updated" | "network_error" | "hash_mismatch" | "invalid_data" | "write_error"
    updated: bool
    local_sha256: str | None
    remote_sha256: str | None
    record_count: int = 0
    error_detail: str = ""


class DatabaseUpdater:
    """GitHub raw kaynakları üzerinden SHA-256 doğrulamalı veritabanı güncelleyicisi."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        sha256_url: str = REMOTE_SHA256_URL,
        db_url: str = REMOTE_DB_URL,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        fetcher: Callable[[str, float], bytes] | None = None,
    ) -> None:
        self.db_path = resolve_app_db_path(db_path)
        self.sha256_url = sha256_url
        self.db_url = db_url
        self.timeout = float(timeout)
        self._fetcher = fetcher if fetcher is not None else _default_fetcher

    def ensure_local_database(self, app_database: AppDatabase | None = None) -> DbUpdateResult:
        """Yerel dosya eksik veya geçersizse yalnızca `app_database.json` dosyasını sıfırdan indirir."""
        if self.db_path.is_file():
            try:
                raw = self.db_path.read_bytes()
                record_count = validate_database_payload(raw)
                return DbUpdateResult(
                    status="up_to_date",
                    updated=False,
                    local_sha256=compute_bytes_sha256(raw),
                    remote_sha256=None,
                    record_count=record_count,
                )
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
                pass
        return self.check_and_update(app_database=app_database)

    def check_and_update(self, app_database: AppDatabase | None = None) -> DbUpdateResult:
        """Yerel ve uzak SHA-256 özetlerini karşılaştırır; gerekirse indirip doğrular."""
        local_bytes: bytes | None = None
        local_hash: str | None = None
        local_candidates: set[str] = set()
        if self.db_path.is_file():
            try:
                local_bytes = self.db_path.read_bytes()
                local_hash = compute_bytes_sha256(local_bytes)
                local_candidates = compute_candidate_sha256s(local_bytes)
            except OSError:
                local_bytes = None
                local_hash = None
                local_candidates = set()

        try:
            sha_bytes = self._fetcher(self.sha256_url, self.timeout)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
            return DbUpdateResult(
                status="network_error",
                updated=False,
                local_sha256=local_hash,
                remote_sha256=None,
                error_detail=str(exc),
            )

        try:
            remote_hash = parse_sha256_text(sha_bytes.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            return DbUpdateResult(
                status="invalid_data",
                updated=False,
                local_sha256=local_hash,
                remote_sha256=None,
                error_detail=str(exc),
            )

        if local_bytes is not None and remote_hash in local_candidates:
            return DbUpdateResult(
                status="up_to_date",
                updated=False,
                local_sha256=remote_hash,
                remote_sha256=remote_hash,
            )

        try:
            db_bytes = self._fetcher(self.db_url, self.timeout)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
            return DbUpdateResult(
                status="network_error",
                updated=False,
                local_sha256=local_hash,
                remote_sha256=remote_hash,
                error_detail=str(exc),
            )

        downloaded_hash = compute_bytes_sha256(db_bytes)
        if not matches_sha256(db_bytes, remote_hash):
            return DbUpdateResult(
                status="hash_mismatch",
                updated=False,
                local_sha256=local_hash,
                remote_sha256=remote_hash,
                error_detail=f"Beklenen: {remote_hash}, indirilen: {downloaded_hash}",
            )

        try:
            record_count = validate_database_payload(db_bytes)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            return DbUpdateResult(
                status="invalid_data",
                updated=False,
                local_sha256=local_hash,
                remote_sha256=remote_hash,
                error_detail=str(exc),
            )

        try:
            atomic_write_bytes(self.db_path, db_bytes)
        except OSError as exc:
            return DbUpdateResult(
                status="write_error",
                updated=False,
                local_sha256=local_hash,
                remote_sha256=remote_hash,
                error_detail=str(exc),
            )

        if app_database is not None:
            app_database.reload()

        return DbUpdateResult(
            status="updated",
            updated=True,
            local_sha256=remote_hash,
            remote_sha256=remote_hash,
            record_count=record_count,
        )
