"""SHA-256 tabanlı uzaktan veritabanı güncelleme testleri (`tests/test_db_updater.py`)."""

from __future__ import annotations

import json
import os
import threading
import urllib.error
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from core.app_database import AppDatabase
from core.db_updater import (
    GITHUB_REPO_URL,
    REMOTE_DB_URL,
    REMOTE_SHA256_URL,
    DatabaseUpdater,
    compute_bytes_sha256,
    parse_sha256_text,
)
from services.localization_service import LocalizationManager
from services.settings_service import DEFAULT_SETTINGS_FILE, SettingsManager
from ui.main_window import MainWindow


def _make_db_bytes(app_id: str, proc: str, display: str) -> bytes:
    payload = {
        "schema_version": 1,
        "apps": [
            {
                "id": app_id,
                "process_names": [proc],
                "display_name": display,
                "company": "Test Co",
                "app_type": "utility",
                "classification": "unnecessary",
                "platforms": ["windows", "linux"],
                "reason": "Test entry",
                "reason_tr": "Test kaydı",
            }
        ],
    }
    return (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def test_parse_sha256_text_formats_and_errors() -> None:
    sample = "a" * 64
    assert parse_sha256_text(sample) == sample
    assert parse_sha256_text(f"\ufeff  {sample.upper()}  app_database.json\n") == sample
    assert parse_sha256_text(f"\n\n{sample} *app_database.json\r\n") == sample

    with pytest.raises(ValueError):
        parse_sha256_text("")
    with pytest.raises(ValueError):
        parse_sha256_text("not-a-valid-hash")
    with pytest.raises(ValueError):
        parse_sha256_text("a" * 63)


def test_up_to_date_skips_db_download(tmp_path: Path) -> None:
    db_file = tmp_path / "app_database.json"
    initial = _make_db_bytes("app_v1", "old.exe", "Old App")
    db_file.write_bytes(initial)
    digest = compute_bytes_sha256(initial)
    calls: list[str] = []

    def fake_fetch(url: str, _timeout: float) -> bytes:
        calls.append(url)
        assert url == REMOTE_SHA256_URL
        return f"{digest}  app_database.json\n".encode("utf-8")

    updater = DatabaseUpdater(db_file, fetcher=fake_fetch)
    res = updater.check_and_update()

    assert res.status == "up_to_date"
    assert res.updated is False
    assert res.local_sha256 == digest
    assert res.remote_sha256 == digest
    assert calls == [REMOTE_SHA256_URL]


def test_different_hash_and_missing_file_download_verify_and_reload(tmp_path: Path) -> None:
    db_file = tmp_path / "app_database.json"
    new_bytes = _make_db_bytes("app_v2", "new.exe", "New App")
    new_digest = compute_bytes_sha256(new_bytes)
    calls: list[str] = []

    def fake_fetch(url: str, _timeout: float) -> bytes:
        calls.append(url)
        if url == REMOTE_SHA256_URL:
            return f"{new_digest}\n".encode("utf-8")
        if url == REMOTE_DB_URL:
            return new_bytes
        raise AssertionError(f"Unexpected URL: {url}")

    # 1. Missing local file -> downloads and populates AppDatabase
    db = AppDatabase(db_file)
    assert len(db.all_records()) == 0
    updater = DatabaseUpdater(db_file, fetcher=fake_fetch)
    res = updater.check_and_update(app_database=db)

    assert res.status == "updated"
    assert res.updated is True
    assert res.record_count == 1
    assert db_file.read_bytes() == new_bytes
    assert [r.id for r in db.all_records()] == ["app_v2"]
    assert calls == [REMOTE_SHA256_URL, REMOTE_DB_URL]

    # 2. Second check -> now up_to_date without downloading app_database.json
    calls.clear()
    res2 = updater.check_and_update(app_database=db)
    assert res2.status == "up_to_date"
    assert calls == [REMOTE_SHA256_URL]


def test_hash_mismatch_invalid_json_and_network_errors_preserve_local_file(tmp_path: Path) -> None:
    db_file = tmp_path / "app_database.json"
    original = _make_db_bytes("orig", "orig.exe", "Original App")
    db_file.write_bytes(original)
    wrong_remote_hash = compute_bytes_sha256(b"something else")

    # 1. Hash mismatch
    def fetch_mismatch(url: str, _timeout: float) -> bytes:
        if url == REMOTE_SHA256_URL:
            return f"{wrong_remote_hash}\n".encode("utf-8")
        return _make_db_bytes("tampered", "bad.exe", "Tampered")

    res_mismatch = DatabaseUpdater(db_file, fetcher=fetch_mismatch).check_and_update()
    assert res_mismatch.status == "hash_mismatch"
    assert res_mismatch.updated is False
    assert db_file.read_bytes() == original

    # 2. Invalid JSON (even when SHA-256 matches)
    bad_json = b"{not valid json"
    bad_hash = compute_bytes_sha256(bad_json)

    def fetch_bad_json(url: str, _timeout: float) -> bytes:
        if url == REMOTE_SHA256_URL:
            return bad_hash.encode("utf-8")
        return bad_json

    res_bad = DatabaseUpdater(db_file, fetcher=fetch_bad_json).check_and_update()
    assert res_bad.status == "invalid_data"
    assert res_bad.updated is False
    assert db_file.read_bytes() == original

    # 3. Network error on sha256.txt
    def fetch_fail(_url: str, _timeout: float) -> bytes:
        raise urllib.error.URLError("offline")

    res_net1 = DatabaseUpdater(db_file, fetcher=fetch_fail).check_and_update()
    assert res_net1.status == "network_error"
    assert db_file.read_bytes() == original

    # 4. Network error on app_database.json
    def fetch_fail_db(url: str, _timeout: float) -> bytes:
        if url == REMOTE_SHA256_URL:
            return f"{wrong_remote_hash}\n".encode("utf-8")
        raise urllib.error.URLError("reset")

    res_net2 = DatabaseUpdater(db_file, fetcher=fetch_fail_db).check_and_update()
    assert res_net2.status == "network_error"
    assert db_file.read_bytes() == original


def test_ui_async_update_syncs_ai_and_settings_views_and_locales(
    tmp_path: Path, qapp: QApplication
) -> None:
    db_file = tmp_path / "app_database.json"
    db_file.write_bytes(_make_db_bytes("v1", "old.exe", "Old App"))
    v2_bytes = _make_db_bytes("v2", "fresh.exe", "Fresh App")
    v2_hash = compute_bytes_sha256(v2_bytes)

    gate = threading.Event()

    def slow_fetch(url: str, _timeout: float) -> bytes:
        gate.wait(timeout=2.0)
        if url == REMOTE_SHA256_URL:
            return f"{v2_hash}  app_database.json\n".encode("utf-8")
        return v2_bytes

    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings.json")
    loc = LocalizationManager(initial_language="tr")
    db = AppDatabase(db_file)
    updater = DatabaseUpdater(db_file, fetcher=slow_fetch)

    win = MainWindow(
        settings_manager=mgr,
        localization=loc,
        initial_tab="ai",
        app_database=db,
        db_updater=updater,
    )
    try:
        win.show()
        qapp.processEvents()

        # Non-blocking start from Settings button
        win.settings_view.db_update_btn.click()
        qapp.processEvents()
        assert win.ai_view.db_status_label.text() == "Güncelleniyor..."
        assert win.settings_view.db_update_status_label.text() == "Güncelleniyor..."
        assert win.ai_view.update_db_btn.isEnabled() is False
        assert win.settings_view.db_update_btn.isEnabled() is False
        assert GITHUB_REPO_URL in win.ai_view.db_status_label.toolTip()

        # Duplicate click while running is ignored
        assert win.ai_view.check_for_db_update() is False

        # Release mock network call
        gate.set()
        assert win.ai_view.wait_for_db_update(3000) is True
        qapp.processEvents()

        assert [r.id for r in win.ai_view.db.all_records()] == ["v2"]
        assert "Güncellendi" in win.ai_view.db_status_label.text()
        assert "Güncellendi" in win.settings_view.db_update_status_label.text()
        assert win.ai_view.update_db_btn.isEnabled() is True
        assert win.settings_view.db_update_btn.isEnabled() is True

        # Switch to English XML
        loc.set_language("en")
        qapp.processEvents()
        assert win.ai_view.update_db_btn.text() == "Update Database"
        assert "Updated" in win.ai_view.db_status_label.text()
        assert "Updated" in win.settings_view.db_update_status_label.text()
        assert win.settings_view.db_update_btn.text() == "Check / Update"
    finally:
        gate.set()
        win.close()
        qapp.processEvents()


def test_ensure_local_database_creates_missing_dir_and_downloads_single_file(
    tmp_path: Path,
) -> None:
    target_dir = tmp_path / "nested" / "AI_Smart_RAM_Manager_DataBase"
    db_file = target_dir / "app_database.json"
    assert not target_dir.exists()

    payload = _make_db_bytes("remote_v1", "sample.exe", "Sample App")
    digest = compute_bytes_sha256(payload)
    calls: list[str] = []

    def fake_fetch(url: str, _timeout: float) -> bytes:
        calls.append(url)
        if url == REMOTE_SHA256_URL:
            return f"{digest}  app_database.json\n".encode("utf-8")
        if url == REMOTE_DB_URL:
            return payload
        raise AssertionError(f"Unexpected URL: {url}")

    db = AppDatabase(db_file)
    assert db.is_missing() is True
    assert db.is_empty() is True

    updater = DatabaseUpdater(db_file, fetcher=fake_fetch)
    res = updater.ensure_local_database(app_database=db)
    assert res.status == "updated"
    assert res.updated is True
    assert res.record_count == 1
    assert db_file.is_file()
    assert list(target_dir.iterdir()) == [db_file]
    assert not db.is_missing()
    assert not db.is_empty()
    assert calls == [REMOTE_SHA256_URL, REMOTE_DB_URL]

    calls.clear()
    res2 = updater.ensure_local_database(app_database=db)
    assert res2.status == "up_to_date"
    assert res2.updated is False
    assert calls == []


def test_startup_auto_download_missing_db_and_offline_retry_fallback(
    tmp_path: Path, qapp: QApplication
) -> None:
    from core.system_monitor import ProcessInfo

    # --- Scenario A & B: Offline start -> safe fallback -> retry succeeds ---
    offline_dir = tmp_path / "offline_db_dir"
    offline_file = offline_dir / "app_database.json"
    online_flag = {"online": False}
    payload = _make_db_bytes("recovered_v1", "bloat.exe", "Bloat App")
    digest = compute_bytes_sha256(payload)

    def flaky_fetch(url: str, _timeout: float) -> bytes:
        if not online_flag["online"]:
            raise urllib.error.URLError("no internet")
        if url == REMOTE_SHA256_URL:
            return f"{digest}\n".encode("utf-8")
        return payload

    mgr = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings_off.json")
    loc = LocalizationManager(initial_language="tr")
    db_off = AppDatabase(offline_file)
    updater_off = DatabaseUpdater(offline_file, fetcher=flaky_fetch)

    win = MainWindow(
        settings_manager=mgr,
        localization=loc,
        initial_tab="ai",
        app_database=db_off,
        db_updater=updater_off,
    )
    try:
        win.show()
        assert win.ai_view.wait_for_db_update(3000) is True
        qapp.processEvents()

        # App did not crash, safe fallback protects critical system processes
        assert db_off.is_missing() is True
        classified = db_off.classify_process(
            ProcessInfo(4, "System", "Microsoft", "running", 0.1, 10.0, 0.1, "")
        )
        assert classified.classification == "untouchable"
        assert classified.can_terminate is False
        assert win.ai_view.status_label.text() == "Veritabanı indirilemedi, tekrar dene"
        assert win.ai_view.update_db_btn.isEnabled() is True
        assert win.settings_view.db_update_btn.isEnabled() is True

        # Language switch updates retry error message
        loc.set_language("en")
        qapp.processEvents()
        assert win.ai_view.status_label.text() == "Database could not be downloaded, try again"

        # Now go online and retry
        online_flag["online"] = True
        assert win.ai_view.check_for_db_update() is True
        assert win.ai_view.wait_for_db_update(3000) is True
        qapp.processEvents()
        assert offline_file.is_file()
        assert [r.id for r in db_off.all_records()] == ["recovered_v1"]
        assert "Updated" in win.ai_view.db_status_label.text()
        assert "Database could not be downloaded" not in win.ai_view.status_label.text()
    finally:
        win.close()
        qapp.processEvents()

    # --- Scenario C: Online start with missing DB auto-downloads in background ---
    online_dir = tmp_path / "online_db_dir"
    online_file = online_dir / "app_database.json"
    gate = threading.Event()

    def slow_online_fetch(url: str, _timeout: float) -> bytes:
        gate.wait(timeout=2.0)
        if url == REMOTE_SHA256_URL:
            return f"{digest}\n".encode("utf-8")
        return payload

    mgr2 = SettingsManager(DEFAULT_SETTINGS_FILE, tmp_path / "settings_on.json")
    loc2 = LocalizationManager(initial_language="tr")
    db_on = AppDatabase(online_file)
    updater_on = DatabaseUpdater(online_file, fetcher=slow_online_fetch)

    win2 = MainWindow(
        settings_manager=mgr2,
        localization=loc2,
        initial_tab="ai",
        app_database=db_on,
        db_updater=updater_on,
    )
    try:
        assert win2.ai_view.db_status_label.text() == "İndiriliyor..."
        assert win2.settings_view.db_update_status_label.text() == "İndiriliyor..."
        gate.set()
        assert win2.ai_view.wait_for_db_update(3000) is True
        qapp.processEvents()
        assert online_file.is_file()
        assert list(online_dir.iterdir()) == [online_file]
        assert [r.id for r in db_on.all_records()] == ["recovered_v1"]
        assert "Güncellendi" in win2.ai_view.db_status_label.text()
    finally:
        gate.set()
        win2.close()
        qapp.processEvents()


def test_sha256_matches_trimmed_and_crlf_variants_while_rejecting_tampering(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "app_database.json"
    lf_bytes = _make_db_bytes("norm_v1", "norm.exe", "Norm App")  # ends with \n
    trimmed_digest = compute_bytes_sha256(lf_bytes.strip())
    calls: list[str] = []

    def fetch_ok(url: str, _timeout: float) -> bytes:
        calls.append(url)
        if url == REMOTE_SHA256_URL:
            return f"{trimmed_digest}\n".encode("utf-8")
        return lf_bytes

    updater = DatabaseUpdater(db_file, fetcher=fetch_ok)
    res1 = updater.check_and_update()
    assert res1.status == "updated"
    assert res1.updated is True
    assert db_file.is_file()
    assert calls == [REMOTE_SHA256_URL, REMOTE_DB_URL]

    # Second check returns up_to_date without downloading app_database.json
    calls.clear()
    res2 = updater.check_and_update()
    assert res2.status == "up_to_date"
    assert res2.updated is False
    assert calls == [REMOTE_SHA256_URL]

    # CRLF checkout of identical content also matches trimmed LF hash
    db_file.write_bytes(lf_bytes.replace(b"\n", b"\r\n"))
    calls.clear()
    res3 = updater.check_and_update()
    assert res3.status == "up_to_date"
    assert calls == [REMOTE_SHA256_URL]

    # Tampering even 1 byte in JSON content is rejected when downloading
    tampered = lf_bytes.replace(b"norm.exe", b"n0rm.exe")
    assert tampered != lf_bytes
    tampered_target = tmp_path / "other_app_database.json"

    def fetch_tampered(url: str, _timeout: float) -> bytes:
        if url == REMOTE_SHA256_URL:
            return f"{trimmed_digest}\n".encode("utf-8")
        return tampered

    res4 = DatabaseUpdater(tampered_target, fetcher=fetch_tampered).check_and_update()
    assert res4.status == "hash_mismatch"
    assert res4.updated is False
    assert not tampered_target.exists()
