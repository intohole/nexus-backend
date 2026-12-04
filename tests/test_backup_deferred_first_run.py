"""register_backup_job deferred 首跑守底（S253：冷启动 fleet-wide 病灶根修·S169 F1 语义保留为延迟形态）."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from nexus import backup


@pytest.fixture()
def src_db(tmp_path: Path) -> Path:
    src = tmp_path / "src.db"
    conn = sqlite3.connect(str(src))
    conn.execute("CREATE TABLE activities (id INTEGER PRIMARY KEY, name TEXT)")
    conn.executemany("INSERT INTO activities VALUES (?, ?)", [(i, f"u{i}") for i in range(5)])
    conn.commit()
    conn.close()
    return src


class CapturingScheduler:
    def __init__(self) -> None:
        self.captured: dict[str, object] = {}

    def add_interval_job(self, job, job_id: str, hours: int, **kwargs: object) -> None:
        self.captured = {"hours": hours, **kwargs}


def test_default_defers_first_run_no_sync_backup(src_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = CapturingScheduler()
    import nexus.scheduler as scheduler_module
    monkeypatch.setattr(scheduler_module, "get_scheduler", lambda: fake)
    backup_dir = tmp_path / "backups"
    backup.register_backup_job(src_db, backup_dir, "gz", ["activities"], keep=5, interval_hours=6)
    assert sorted(backup_dir.glob("gz_*.db")) == []
    assert "next_run_time" in fake.captured


def test_default_next_run_time_is_now_plus_60s(src_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = CapturingScheduler()
    import nexus.scheduler as scheduler_module
    monkeypatch.setattr(scheduler_module, "get_scheduler", lambda: fake)
    before = datetime.now()
    backup.register_backup_job(src_db, tmp_path / "backups", "gz", ["activities"], keep=5, interval_hours=6)
    nxt = fake.captured["next_run_time"]
    assert isinstance(nxt, datetime)
    assert before + timedelta(seconds=55) <= nxt <= datetime.now() + timedelta(seconds=65)


def test_explicit_delay_seconds_passthrough(src_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = CapturingScheduler()
    import nexus.scheduler as scheduler_module
    monkeypatch.setattr(scheduler_module, "get_scheduler", lambda: fake)
    backup.register_backup_job(
        src_db, tmp_path / "backups", "gz", ["activities"], keep=5, interval_hours=6, first_run_delay_seconds=300
    )
    nxt = fake.captured["next_run_time"]
    assert datetime.now() + timedelta(seconds=295) <= nxt <= datetime.now() + timedelta(seconds=305)


def test_explicit_none_keeps_legacy_immediate_backup(src_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = CapturingScheduler()
    import nexus.scheduler as scheduler_module
    monkeypatch.setattr(scheduler_module, "get_scheduler", lambda: fake)
    backup_dir = tmp_path / "backups"
    backup.register_backup_job(
        src_db, backup_dir, "gz", ["activities"], keep=5, interval_hours=6, first_run_delay_seconds=None
    )
    products = sorted(backup_dir.glob("gz_*.db"))
    assert len(products) == 1
    conn = sqlite3.connect(str(products[0]))
    count = conn.execute("SELECT COUNT(*) FROM activities").fetchone()[0]
    conn.close()
    assert count == 5
    assert "next_run_time" not in fake.captured
