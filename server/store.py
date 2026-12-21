"""Neon Postgres store for run metrics (recorded and live) and the Upstash rate limiter.

Both read their connection settings from the environment Vercel injects
(``DATABASE_URL``; ``KV_REST_API_URL`` / ``KV_REST_API_TOKEN``). Locally,
``set -a; source .env.local; set +a`` after ``npx vercel env pull`` gives the same.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)

SCHEMA = (Path(__file__).with_name("schema.sql")).read_text(encoding="utf-8")
COLUMNS = "run_id, scenario, condition, backend, seed, repeat, source, metrics, events_url, created_at"


class RunStore:
    """Thin query layer over the ``runs`` table, keeping one connection per warm instance."""

    def __init__(self, url: str) -> None:
        self.url = url
        self._local = threading.local()  # one connection per worker thread, reused across requests

    def _execute(self, sql: str, params: Any = None) -> psycopg.Cursor[dict[str, Any]]:
        # A fresh Neon connection costs ~300 ms (loadtest/README.md), so reuse it; Neon closes idle
        # connections when its compute suspends, so reconnect once. Every query here is idempotent.
        for attempt in (0, 1):
            conn = getattr(self._local, "conn", None)
            if conn is None or conn.closed:
                conn = self._local.conn = psycopg.connect(self.url, autocommit=True, row_factory=dict_row,
                                                          connect_timeout=5)
            try:
                return conn.execute(sql, params)
            except psycopg.OperationalError:
                conn.close()
                if attempt:
                    raise
        raise AssertionError("unreachable")

    def migrate(self) -> None:
        self._execute(SCHEMA)

    def get(self, run_id: str) -> dict[str, Any] | None:
        return self._execute(f"select {COLUMNS} from runs where run_id = %s", (run_id,)).fetchone()

    def list(self, *, scenario: str | None, condition: str | None, backend: str | None,
             source: str | None = None, limit: int) -> list[dict[str, Any]]:
        return self._execute(
            f"select {COLUMNS} from runs"
            " where (%(s)s::text is null or scenario = %(s)s)"
            " and (%(c)s::text is null or condition = %(c)s)"
            " and (%(b)s::text is null or backend = %(b)s)"
            " and (%(src)s::text is null or source = %(src)s)"
            " order by scenario, condition, backend, seed, repeat limit %(n)s",
            {"s": scenario, "c": condition, "b": backend, "src": source, "n": limit},
        ).fetchall()

    def ping(self) -> None:
        """Readiness probe: a fresh connection with a short timeout, so a hung Neon fails fast."""
        with psycopg.connect(self.url, connect_timeout=2) as conn:
            conn.execute("select 1")

    def save(self, row: dict[str, Any], *, overwrite: bool = False) -> None:
        """Inserts a run.

        ``overwrite`` (seeding) refreshes metrics, events_url and source of an existing row. Without it a live
        run replaces only another live row (a stale cache entry), never a recorded one, and new live rows stop
        at ``MAX_LIVE_ROWS`` so anonymous visitors cannot fill the database.
        """
        on_conflict = (
            "do update set metrics = excluded.metrics, events_url = excluded.events_url, source = excluded.source"
            if overwrite
            else "do update set metrics = excluded.metrics where runs.source = 'live' and excluded.source = 'live'"
        )
        cur = self._execute(
            "insert into runs (run_id, scenario, condition, backend, seed, repeat, source, metrics, events_url)"
            " select %(run_id)s, %(scenario)s, %(condition)s, %(backend)s, %(seed)s, %(repeat)s,"
            " %(source)s, %(metrics)s, %(events_url)s"
            " where %(source)s::text <> 'live' or (select count(*) from runs where source = 'live') < %(cap)s"
            f" on conflict (run_id) {on_conflict}",
            {**row, "metrics": Jsonb(row["metrics"]), "cap": MAX_LIVE_ROWS},
        )
        if cur.rowcount == 0 and row["source"] == "live":
            log.warning("live run %s not cached: the live-run cache is full or holds a recorded row", row["run_id"])

    def delete_live(self) -> int:
        """Drops every cached live run (after a reseed their numbers may come from older code)."""
        return self._execute("delete from runs where source = 'live'").rowcount


MAX_LIVE_ROWS = 5000
"""Cap on cached visitor runs: about 10 MB, far inside the free Neon tier."""


class LimiterUnavailable(Exception):
    """Upstash could not be reached or gave an unusable reply; callers choose to fail open or closed."""


class RateLimiter:
    """Fixed-window counter per key in Upstash Redis (REST API, so no Redis client dependency)."""

    def __init__(self, url: str, token: str, *, limit: int, window_s: int = 60) -> None:
        self.url, self.token, self.limit, self.window_s = url.rstrip("/"), token, limit, window_s
        # One pooled client (thread-safe) so each request reuses the TLS connection to Upstash.
        self._http = httpx.Client(timeout=3, headers={"Authorization": f"Bearer {token}"})

    def allow(self, key: str, limit: int | None = None, *, timeout: float = 3) -> bool:
        bucket = f"rl:{key}:{int(time.time()) // self.window_s}"
        try:
            res = self._http.post(
                f"{self.url}/pipeline", json=[["INCR", bucket], ["EXPIRE", bucket, str(self.window_s)]],
                timeout=timeout,
            )
            res.raise_for_status()
            count = int(res.json()[0]["result"])  # a per-command {"error": ...} reply raises KeyError
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as error:
            raise LimiterUnavailable(type(error).__name__) from error
        return count <= (limit or self.limit)

    def ping(self) -> None:
        res = self._http.post(self.url, json=["PING"], timeout=2)
        res.raise_for_status()
        if res.json().get("result") != "PONG":
            raise LimiterUnavailable("no PONG")


RUNS_PER_MINUTE = 10
_on_vercel = bool(os.environ.get("VERCEL"))
_db_url = os.environ.get("DATABASE_URL")
_kv_url, _kv_token = os.environ.get("KV_REST_API_URL"), os.environ.get("KV_REST_API_TOKEN")
if _on_vercel and not (_db_url and _kv_url and _kv_token):
    # Fail closed: a public deploy must never serve CPU-bound runs without the limiter.
    raise RuntimeError("DATABASE_URL, KV_REST_API_URL and KV_REST_API_TOKEN must be set on Vercel")

STORE: RunStore | None = RunStore(_db_url) if _db_url else None
LIMITER: RateLimiter | None = RateLimiter(_kv_url, _kv_token, limit=RUNS_PER_MINUTE) if _kv_url and _kv_token else None


def get_store() -> RunStore | None:
    return STORE


def get_limiter() -> RateLimiter | None:
    return LIMITER
