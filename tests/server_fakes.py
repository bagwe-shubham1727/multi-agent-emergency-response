"""In-memory fakes for the API's store and rate limiter, shared by the server and MCP tests."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


class FakeStore:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.list_args: dict[str, Any] = {}

    def get(self, run_id: str) -> dict[str, Any] | None:
        return self.rows.get(run_id)

    def list(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.list_args = kwargs
        return list(self.rows.values())

    def save(self, row: dict[str, Any], *, overwrite: bool = False) -> None:
        # Same rule as RunStore.save: a live run replaces only a live row; seeding replaces anything.
        old = self.rows.get(row["run_id"])
        if old is None or overwrite or (old["source"] == "live" and row["source"] == "live"):
            self.rows[row["run_id"]] = {**row, "created_at": datetime.now(UTC)}


class FakeLimiter:
    limit = 1

    def __init__(self) -> None:
        self.calls = 0
        self.global_calls = 0

    def allow(self, key: str, limit: int | None = None, **_: Any) -> bool:
        if key.startswith("read:"):  # reads have their own looser limit, tested separately
            return True
        if key == "runs:global":  # the all-visitor cap, tested separately
            self.global_calls += 1
            return True
        self.calls += 1
        return self.calls <= self.limit
