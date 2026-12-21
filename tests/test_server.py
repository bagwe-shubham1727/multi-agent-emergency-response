"""Tests for the FastAPI server (server/main.py) with in-memory stand-ins for Postgres and Redis."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import server.api as api
import server.main as main
from server.main import app
from server.store import LimiterUnavailable, RateLimiter, get_limiter, get_store
from tests.server_fakes import (
    FakeLimiter,
    FakeStore,
)


@pytest.fixture
def deps() -> Any:
    store, limiter = FakeStore(), FakeLimiter()
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_limiter] = lambda: limiter
    yield store, limiter
    app.dependency_overrides.clear()


@pytest.fixture
def no_deps() -> Any:
    app.dependency_overrides[get_store] = lambda: None
    app.dependency_overrides[get_limiter] = lambda: None
    yield
    app.dependency_overrides.clear()


client = TestClient(app)
RUN = {"scenario": "normal", "condition": "b0", "seed": 7380}


def test_health() -> None:
    assert client.get("/api/health").json() == {"status": "ok"}


def test_scenarios_lists_names_and_conditions() -> None:
    body = client.get("/api/scenarios").json()
    assert body["scenarios"] == ["normal", "surge", "constrained"]
    assert "full" in body["conditions"] and "b0" in body["conditions"]


def test_offline_run_returns_metrics(no_deps: None) -> None:
    res = client.post("/api/runs", json=RUN)
    assert res.status_code == 200
    body = res.json()
    assert body["run_id"] == "normal-b0-offline-s7380-r0"
    assert 0.0 <= body["metrics"]["survival_weighted_score"] <= 1.0


def test_run_rejects_bad_input(no_deps: None) -> None:
    assert client.post("/api/runs", json={"scenario": "mars", "condition": "b0"}).status_code == 422
    assert client.post("/api/runs", json={**RUN, "seed": 0}).status_code == 422


def test_live_run_is_cached_and_not_rate_limited_on_repeat(deps: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    store, limiter = deps
    first = client.post("/api/runs", json=RUN).json()
    assert store.rows[first["run_id"]]["source"] == "live"

    def boom(*_: Any, **__: Any) -> None:
        raise AssertionError("cached run was recomputed")

    monkeypatch.setattr(api, "run_simulation", boom)
    again = client.post("/api/runs", json=RUN)
    assert again.status_code == 200 and again.json() == first
    assert limiter.calls == 1


def test_new_runs_over_the_limit_get_429(deps: Any) -> None:
    assert client.post("/api/runs", json=RUN).status_code == 200
    res = client.post("/api/runs", json={**RUN, "seed": 7381})
    assert res.status_code == 429 and res.headers["retry-after"] == "60"


def test_list_and_get_runs(deps: Any) -> None:
    store, _ = deps
    client.post("/api/runs", json=RUN)
    rows = client.get("/api/runs", params={"scenario": "normal", "condition": "b0"}).json()
    assert [r["run_id"] for r in rows] == ["normal-b0-offline-s7380-r0"]
    assert store.list_args == {"scenario": "normal", "condition": "b0", "backend": None, "source": None, "limit": 100}
    client.get("/api/runs", params={"source": "recorded"})
    assert store.list_args["source"] == "recorded"
    assert client.get("/api/runs", params={"source": "other"}).status_code == 422
    assert client.get("/api/runs/normal-b0-offline-s7380-r0").json()["backend"] == "offline"
    assert client.get("/api/runs/nope").status_code == 404
    assert client.get("/api/runs", params={"limit": 501}).status_code == 422


def test_stored_runs_need_a_store(no_deps: None) -> None:
    assert client.get("/api/runs").status_code == 503


def test_rate_limiter_counts_per_window(monkeypatch: pytest.MonkeyPatch) -> None:
    counts: dict[str, int] = {}

    class Res:
        def __init__(self, n: int) -> None:
            self.n = n

        def raise_for_status(self) -> None: ...

        def json(self) -> list[dict[str, int]]:
            return [{"result": self.n}, {"result": 1}]

    def fake_post(url: str, *, json: list[list[str]], **_: Any) -> Res:
        assert url == "https://kv.example/pipeline" and json[1][0] == "EXPIRE"
        counts[json[0][1]] = counts.get(json[0][1], 0) + 1
        return Res(counts[json[0][1]])

    limiter = RateLimiter("https://kv.example/", "t", limit=2)
    monkeypatch.setattr(limiter._http, "post", fake_post)
    assert [limiter.allow("a"), limiter.allow("a"), limiter.allow("a"), limiter.allow("b")] == [True, True, False, True]


def test_vercel_deploy_refuses_to_start_without_stores() -> None:
    env = {k: v for k, v in os.environ.items() if k not in {"DATABASE_URL", "KV_REST_API_URL", "KV_REST_API_TOKEN"}}
    proc = subprocess.run([sys.executable, "-c", "import server.store"], env={**env, "VERCEL": "1"},
                          capture_output=True, text=True, check=False, cwd=Path(__file__).parents[1])
    assert proc.returncode != 0 and "must be set on Vercel" in proc.stderr


def test_run_store_reuses_its_connection_and_reconnects_once(monkeypatch: pytest.MonkeyPatch) -> None:
    import psycopg

    from server.store import RunStore

    class Conn:
        def __init__(self, fail: bool) -> None:
            self.fail, self.closed, self.calls = fail, False, 0

        def execute(self, sql: str, params: Any = None) -> Any:
            self.calls += 1
            if self.fail:
                raise psycopg.OperationalError("server closed the connection")
            return self

        def fetchone(self) -> dict[str, str]:
            return {"run_id": "x"}

        def close(self) -> None:
            self.closed = True

    made = [Conn(fail=True), Conn(fail=False)]
    monkeypatch.setattr("server.store.psycopg.connect", lambda *a, **k: made.pop(0))
    store = RunStore("postgres://fake")
    assert store.get("x") == {"run_id": "x"} and store.get("x") == {"run_id": "x"}
    assert made == []  # dead connection replaced once, then reused


def test_sentry_events_never_carry_an_openai_key() -> None:
    from server.observability import redact_keys

    key = "sk-proj-" + "Z" * 40
    event = {"request": {"headers": {"X-Openai-Key": key}},
             "exception": {"values": [{"stacktrace": {"frames": [{"vars": {"k": f"'{key}'"}}]}}]}}
    assert key not in str(redact_keys(event)) and "[redacted openai key]" in str(redact_keys(event))
    clean = {"message": "no secrets here"}
    assert redact_keys(clean) is clean


def test_sentry_events_never_carry_store_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    from server.observability import redact_keys

    monkeypatch.setenv("KV_REST_API_TOKEN", "upstash-token-123")
    monkeypatch.setenv("INTERNAL_API_SECRET", "internal-secret-456")
    event = {"message": "connect to postgresql://neondb_owner:pa55word@ep-x.us-east-1.aws.neon.tech/neondb failed",
             "extra": {"headers": "Bearer upstash-token-123", "x-internal-secret": "internal-secret-456"}}
    out = str(redact_keys(event))
    assert "pa55word" not in out and "upstash-token-123" not in out and "postgresql://[redacted]@ep-x" in out
    assert "internal-secret-456" not in out


def test_reads_have_their_own_per_ip_limit() -> None:
    class ReadLimiter:
        limit = 10

        def __init__(self) -> None:
            self.seen: list[tuple[str, int | None]] = []

        def allow(self, key: str, limit: int | None = None, **_: Any) -> bool:
            self.seen.append((key, limit))
            return False

    limiter = ReadLimiter()
    app.dependency_overrides[get_store] = FakeStore
    app.dependency_overrides[get_limiter] = lambda: limiter
    try:
        res = client.get("/api/runs", headers={"x-forwarded-for": "203.0.113.9"})
        assert res.status_code == 429 and res.headers["retry-after"] == "60"
        assert limiter.seen == [("read:203.0.113.9", main.READS_PER_MINUTE)]
        assert client.get("/api/health").status_code == 200  # health and the catalogue stay open
    finally:
        app.dependency_overrides.clear()


def test_visitor_ip_header_is_trusted_only_with_the_internal_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    from starlette.requests import Request

    from server import api

    def ip(headers: dict[str, str]) -> str:
        raw = [(k.encode(), v.encode()) for k, v in headers.items()]
        return api.client_ip(Request({"type": "http", "headers": raw, "client": ("10.0.0.1", 1)}))

    edge = {"x-forwarded-for": "76.76.21.1", "x-visitor-ip": "198.51.100.7"}
    monkeypatch.setattr(api, "INTERNAL_API_SECRET", "")
    assert ip({**edge, "x-internal-secret": ""}) == "76.76.21.1"  # no secret configured: header ignored
    monkeypatch.setattr(api, "INTERNAL_API_SECRET", "s3cret")
    assert ip({**edge, "x-internal-secret": "wrong"}) == "76.76.21.1"
    assert ip(edge) == "76.76.21.1"
    assert ip({**edge, "x-internal-secret": "s3cret"}) == "198.51.100.7"
    assert ip({}) == "10.0.0.1"


def test_deep_health_check_reports_each_dependency() -> None:
    class Up:
        def ping(self) -> None: ...

        def allow(self, key: str, limit: int | None = None, **_: Any) -> bool:
            return True

    class Down:
        def ping(self) -> None:
            raise OSError("connection refused")

        def allow(self, key: str, limit: int | None = None, **_: Any) -> bool:
            raise LimiterUnavailable("down")  # the read limit fails open, so the check still runs

    app.dependency_overrides[get_store] = Up
    app.dependency_overrides[get_limiter] = Down
    try:
        res = client.get("/api/health", params={"deep": 1})
        assert res.status_code == 503
        assert res.json() == {"status": "degraded", "checks": {"database": "ok", "limiter": "error"}}
        app.dependency_overrides[get_limiter] = Up
        assert client.get("/api/health?deep=1").json()["status"] == "ok"
        assert client.get("/api/health").json() == {"status": "ok"}  # shallow check touches nothing
    finally:
        app.dependency_overrides.clear()


def test_deep_health_check_counts_against_the_read_limit() -> None:
    class Deny:
        def __init__(self) -> None:
            self.keys: list[str] = []

        def ping(self) -> None: ...

        def allow(self, key: str, limit: int | None = None, **_: Any) -> bool:
            self.keys.append(key)
            return False

    deny = Deny()
    app.dependency_overrides[get_store] = Deny
    app.dependency_overrides[get_limiter] = lambda: deny
    try:
        assert client.get("/api/health?deep=1").status_code == 429
        assert client.get("/api/health").status_code == 200  # liveness stays free
        assert deny.keys == ["read:testclient"]
    finally:
        app.dependency_overrides.clear()


def test_ipv6_visitors_share_a_bucket_per_64() -> None:
    from server.api import rate_key

    assert rate_key("2001:db8:1:2:aaaa::1") == rate_key("2001:db8:1:2:ffff::9") == "2001:db8:1:2::/64"
    assert rate_key("2001:db8:1:3::1") != rate_key("2001:db8:1:2::1")
    assert rate_key("::ffff:198.51.100.7") == rate_key("198.51.100.7") == "198.51.100.7"
    assert rate_key("unknown") == "unknown"


def test_global_cap_sheds_new_runs_with_503(deps: Any) -> None:
    _store, limiter = deps
    limiter.allow = lambda key, limit=None, **_: key != "runs:global"  # type: ignore[method-assign]
    res = client.post("/api/runs", json=RUN)
    assert res.status_code == 503 and res.headers["retry-after"] == "30"


def test_stale_cached_run_is_recomputed_and_replaced(deps: Any) -> None:
    store, limiter = deps
    limiter.limit = 2  # the recompute is a new run
    first = client.post("/api/runs", json=RUN).json()
    row = store.rows[first["run_id"]]
    row["metrics"] = {k: v for k, v in row["metrics"].items() if k != "survival_weighted_score"}  # older schema
    again = client.post("/api/runs", json=RUN)
    assert again.status_code == 200 and again.json() == first
    assert "survival_weighted_score" in store.rows[first["run_id"]]["metrics"]


def test_recorded_runs_and_catalogue_are_cdn_cacheable(deps: Any) -> None:
    store, _ = deps
    assert "s-maxage" in client.get("/api/scenarios").headers["cache-control"]
    live = client.post("/api/runs", json=RUN).json()["run_id"]
    assert "cache-control" not in client.get(f"/api/runs/{live}").headers  # live rows can be replaced
    store.rows[live]["source"] = "recorded"
    assert "s-maxage" in client.get(f"/api/runs/{live}").headers["cache-control"]
    assert "cache-control" not in client.get("/api/runs/nope").headers  # errors are never cached
    assert "s-maxage" in client.get("/api/runs?source=recorded").headers["cache-control"]
    assert "cache-control" not in client.get("/api/runs").headers  # the unfiltered list includes live rows


def test_busy_simulator_sheds_new_runs_with_503(deps: Any) -> None:
    _store, limiter = deps
    limiter.limit = 2  # the shed attempt already spent one
    assert api._RUN_SLOTS.acquire(blocking=False) and api._RUN_SLOTS.acquire(blocking=False)
    try:
        res = client.post("/api/runs", json=RUN)
    finally:
        api._RUN_SLOTS.release()
        api._RUN_SLOTS.release()
    assert res.status_code == 503 and res.headers["retry-after"] == "10"
    assert client.post("/api/runs", json=RUN).status_code == 200  # slots are released


def test_health_answers_head_probes() -> None:
    assert client.head("/api/health").status_code == 200


def test_every_request_logs_one_structured_line(deps: Any) -> None:
    import json
    import logging

    lines: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(record.getMessage())  # type: ignore[method-assign]
    main.access_log.addHandler(handler)
    try:
        client.get("/api/runs/nope")
    finally:
        main.access_log.removeHandler(handler)
    [line] = lines
    entry = json.loads(line)
    assert entry["route"] == "/api/runs/{run_id}" and entry["status"] == 404 and entry["method"] == "GET"
    assert entry["duration_ms"] >= 0


def test_post_cache_hits_and_playground_count_as_reads() -> None:
    class ReadLimiter:
        limit = 10

        def __init__(self) -> None:
            self.reads = 0

        def allow(self, key: str, limit: int | None = None, **_: Any) -> bool:
            if key.startswith("read:"):
                self.reads += 1
                return self.reads <= 2
            return True

    store, limiter = FakeStore(), ReadLimiter()
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_limiter] = lambda: limiter
    try:
        assert client.post("/api/runs", json={**RUN, "scenario": "mars"}).status_code == 422  # read 1
        assert client.post("/api/runs", json={**RUN, "scenario": "mars"}).status_code == 422  # read 2
        assert client.post("/api/runs", json=RUN).status_code == 429  # a cached POST is a read too
        assert client.post("/api/playground/decide", json={"run_id": "x", "seq": 0}).status_code == 429
    finally:
        app.dependency_overrides.clear()


# --------------------------------------------------------------------------- dependency outages (graceful degradation)


class BrokenLimiter:
    limit = 10

    def allow(self, key: str, limit: int | None = None, **_: Any) -> bool:
        raise LimiterUnavailable("ConnectTimeout")


class BrokenStore:
    def _down(self, *_: Any, **__: Any) -> Any:
        import psycopg

        raise psycopg.OperationalError("connection to server failed")

    get = list = save = _down


def outage(store: Any, limiter: Any) -> None:
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_limiter] = lambda: limiter


@pytest.fixture
def restore() -> Any:
    yield
    app.dependency_overrides.clear()


def test_limiter_down_reads_fail_open(restore: None) -> None:
    store = FakeStore()
    outage(store, BrokenLimiter())
    assert client.get("/api/runs").status_code == 200


def test_limiter_down_new_runs_get_503(restore: None) -> None:
    outage(FakeStore(), BrokenLimiter())
    res = client.post("/api/runs", json=RUN)
    assert res.status_code == 503 and res.headers["retry-after"] == "30"


def test_limiter_down_playground_gets_503(restore: None) -> None:
    store = FakeStore()
    store.rows["x"] = {"run_id": "x"}
    outage(store, BrokenLimiter())
    res = client.post("/api/playground/decide", json={"run_id": "x", "seq": 0},
                      headers={"X-OpenAI-Key": "sk-" + "a" * 40})
    assert res.status_code == 503 and res.headers["retry-after"] == "30"


def test_store_down_cache_lookup_is_a_miss(restore: None) -> None:
    outage(BrokenStore(), FakeLimiter())
    res = client.post("/api/runs", json=RUN)  # computed without Postgres; the failed cache write is only logged
    assert res.status_code == 200 and res.json()["run_id"] == "normal-b0-offline-s7380-r0"


def test_store_down_reads_and_playground_get_503(restore: None) -> None:
    outage(BrokenStore(), FakeLimiter())
    for res in (client.get("/api/runs"), client.get("/api/runs/x"), client.get("/api/playground/runs/x/calls"),
                client.post("/api/playground/decide", json={"run_id": "x", "seq": 0},
                            headers={"X-OpenAI-Key": "sk-" + "a" * 40})):
        assert res.status_code == 503 and res.headers["retry-after"] == "30", res.text


def test_rate_limiter_errors_become_limiter_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    limiter = RateLimiter("https://kv.example", "t", limit=2)
    request = httpx.Request("POST", "https://kv.example/pipeline")
    replies = [httpx.Response(200, json=[{"error": "WRONGTYPE"}], request=request),
               httpx.Response(502, request=request)]

    def post(*_: Any, **__: Any) -> httpx.Response:
        if not replies:
            raise httpx.ConnectTimeout("timed out")
        return replies.pop(0)

    monkeypatch.setattr(limiter._http, "post", post)
    for _ in range(3):
        with pytest.raises(LimiterUnavailable):
            limiter.allow("a")
