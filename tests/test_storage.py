import sqlite3
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest

from app.db.storage import Storage, _read_active_prompt
from app.schemas import HintResult, ProcessMetadata, ProcessResponse


@pytest.fixture
def store(tmp_path):
    storage = Storage(tmp_path / "test.sqlite3")
    storage.initialize()
    return storage


def test_only_two_tables(store):
    store.initialize()
    with store.connect() as db:
        assert {
            row[0]
            for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        } == {"requests", "prompts"}


def test_one_active_prompt(store):
    original = store.active_prompt()
    version = store.publish_prompt("New prompt", "Shorter hints")
    with store.connect() as db:
        row = db.execute(
            "SELECT parent_version,reason FROM prompts WHERE version=?", (version,)
        ).fetchone()
        assert tuple(row) == (original.version, "Shorter hints")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE prompts SET is_active=1")
    assert store.active_prompt().version == version


def test_failed_job_is_terminal(store, caplog):
    caplog.set_level("INFO", logger="app.db.storage")
    job = store.create_job("Help")
    store.fail_job(job.request_id, "timeout")
    store.fail_job(job.request_id, "second failure")
    assert [r.request_status for r in caplog.records if r.name == "app.db.storage"] == [
        "processing",
        "failed",
    ]
    assert store.request_status(job.request_id).error == "timeout"
    assert not store.unfinished_jobs()
    with store.connect() as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE requests SET status='completed'")


def test_missing_active_prompt_reports_initialization_problem(store):
    with store.connect() as db:
        db.execute("DELETE FROM prompts")
    with pytest.raises(RuntimeError, match="No active prompt"):
        store.active_prompt()


def test_failed_prompt_insert_restores_active_version(store):
    original = store.active_prompt()
    with store.connect() as db:
        db.execute("""
            CREATE TRIGGER reject_prompt BEFORE INSERT ON prompts
            BEGIN SELECT RAISE(ABORT, 'insert failed'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="insert failed"):
        store.publish_prompt("Updated", "Shorter hints")
    assert store.active_prompt() == original


def test_recovery_keeps_original_prompt_and_order(store):
    first = store.create_job("First")
    store.publish_prompt("New prompt", "Shorter hints")
    second = store.create_job("Second")
    assert first.prompt.version != second.prompt.version
    assert Storage(store.path).unfinished_jobs() == [first, second]


def test_completed_job_cannot_be_overwritten(store):
    job = store.create_job("Help")
    metadata = ProcessMetadata(
        request_id=job.request_id, prompt_version=job.prompt.version
    )
    result = HintResult(hint="Isolate the variable.")
    response = ProcessResponse(metadata=metadata, result=result)
    store.complete_job(response)
    store.fail_job(job.request_id, "late error")
    with pytest.raises(RuntimeError, match="No matching processing request"):
        store.complete_job(response)
    saved = store.request_status(job.request_id)
    assert saved.result == result
    assert saved.metadata == metadata


def test_prompt_cache_expires_after_fifteen_minutes(tmp_path, monkeypatch):
    now = 10
    monkeypatch.setattr("app.db.prompt_cache.monotonic", lambda: now)
    store = Storage(tmp_path / "test.sqlite3")
    store.initialize()
    with patch("app.db.storage._read_active_prompt", wraps=_read_active_prompt) as read:
        first = store.create_job("First")
        now = 909
        assert store.active_prompt() == first.prompt
        assert store.create_job("Second").prompt == first.prompt
        assert read.call_count == 1

        now = 910
        assert store.create_job("Third").prompt == first.prompt
        assert read.call_count == 2


def test_prompt_logs_only_on_cache_miss(store, caplog):
    caplog.set_level("INFO", logger="app.db.prompt_cache")
    store.active_prompt()
    store.active_prompt()
    assert caplog.messages == ["prompt.loaded_from_db", "prompt.cached"]


def test_concurrent_prompt_reads_share_one_lookup(store):
    with patch("app.db.storage._read_active_prompt", wraps=_read_active_prompt) as read:
        with ThreadPoolExecutor(max_workers=8) as pool:
            prompts = list(pool.map(lambda _: store.active_prompt(), range(16)))
        assert len(set(prompts)) == 1
        assert read.call_count == 1


def test_zero_cache_duration_disables_reuse(tmp_path):
    storage = Storage(tmp_path / "test.sqlite3", prompt_cache_seconds=0)
    storage.initialize()
    with patch("app.db.storage._read_active_prompt", wraps=_read_active_prompt) as read:
        storage.active_prompt()
        storage.create_job("Help")
        assert read.call_count == 2


def test_upgrade_removes_correlation_id_and_preserves_request(store):
    job = store.create_job("Help")
    with store.connect() as db:
        db.execute("ALTER TABLE requests ADD COLUMN correlation_id TEXT")
        db.execute("UPDATE requests SET correlation_id = 'old-trace'")
    store.initialize()
    store.initialize()
    with store.connect() as db:
        assert "correlation_id" not in {
            row["name"] for row in db.execute("PRAGMA table_info(requests)")
        }
    assert store.unfinished_jobs() == [job]
