"""Runs RunStore's SQL against a real Postgres: CI starts one; locally, set TEST_DATABASE_URL to a scratch DB.

Never point TEST_DATABASE_URL at Neon: the test drops and recreates the ``runs`` table.
"""

from __future__ import annotations

import os
from typing import Any

import pytest

from server import store as store_module
from server.store import RunStore

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set (CI provides a Postgres service)")


def row(run_id: str, source: str, score: float) -> dict[str, Any]:
    return {"run_id": run_id, "scenario": "normal", "condition": "full", "backend": "offline", "seed": 7380,
            "repeat": 0, "source": source, "metrics": {"survival_weighted_score": score}, "events_url": None}


@pytest.fixture
def db() -> RunStore:
    assert URL is not None
    # The fixture drops the table: refuse anything that looks like the real store.
    assert URL != os.environ.get("DATABASE_URL") and "neon.tech" not in URL, "TEST_DATABASE_URL must be a scratch DB"
    s = RunStore(URL)
    s._execute("drop table if exists runs")
    s.migrate()
    s.migrate()  # idempotent
    return s


def score(s: RunStore, run_id: str) -> float:
    found = s.get(run_id)
    assert found is not None
    return float(found["metrics"]["survival_weighted_score"])


def test_live_rows_heal_but_never_replace_recorded_ones(db: RunStore) -> None:
    db.save(row("live-1", "live", 0.1))
    db.save(row("live-1", "live", 0.2))
    assert score(db, "live-1") == 0.2  # a recompute replaces a stale live row
    db.save(row("rec-1", "recorded", 0.5), overwrite=True)
    db.save(row("rec-1", "live", 0.9))
    assert score(db, "rec-1") == 0.5 and db.get("rec-1")["source"] == "recorded"  # type: ignore[index]
    db.save(row("rec-1", "recorded", 0.6), overwrite=True)
    assert score(db, "rec-1") == 0.6  # seeding refreshes


def test_list_filters_by_source_and_live_rows_are_capped(
    db: RunStore, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(store_module, "MAX_LIVE_ROWS", 2)
    db.save(row("rec-1", "recorded", 0.5), overwrite=True)
    for i in range(3):
        db.save(row(f"live-{i}", "live", 0.1))
    assert db.get("live-2") is None  # over the cap: not stored
    assert "live run live-2 not cached" in caplog.text
    db.save(row("rec-2", "recorded", 0.5), overwrite=True)  # the cap never blocks seeding
    kw: dict[str, Any] = {"scenario": "normal", "condition": None, "backend": None, "limit": 50}
    assert {r["run_id"] for r in db.list(source="recorded", **kw)} == {"rec-1", "rec-2"}
    assert len(db.list(source=None, **kw)) == 4
    assert db.delete_live() == 2 and db.list(source="live", **kw) == []
