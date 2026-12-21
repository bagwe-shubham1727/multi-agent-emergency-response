"""End-to-end tests for the MCP endpoint (server/mcp_server.py): JSON-RPC over HTTP against fakes."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.main import app
from server.store import get_limiter, get_store
from tests.server_fakes import FakeLimiter, FakeStore


class KeyedLimiter(FakeLimiter):
    def __init__(self) -> None:
        super().__init__()
        self.keys: list[str] = []

    def allow(self, key: str, limit: int | None = None, **_: Any) -> bool:
        if key.startswith("read:"):
            return True
        self.keys.append(key)
        return super().allow(key)


@pytest.fixture
def deps() -> Any:
    store, limiter = FakeStore(), KeyedLimiter()
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_limiter] = lambda: limiter
    yield store, limiter
    app.dependency_overrides.clear()


client = TestClient(app)
HEADERS = {"Accept": "application/json, text/event-stream", "X-Forwarded-For": "203.0.113.9, 10.0.0.1"}


def rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
    res = client.post("/api/mcp", headers=HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    assert res.status_code == 200 and res.headers["content-type"].startswith("application/json")
    return res.json()["result"]


def call(name: str, **arguments: Any) -> dict[str, Any]:
    return rpc("tools/call", {"name": name, "arguments": arguments})


def test_initialize_and_list_tools() -> None:
    init = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                              "clientInfo": {"name": "pytest", "version": "0"}})
    assert init["serverInfo"]["name"] == "emergency-mas" and "tools" in init["capabilities"]
    tools = {t["name"]: t for t in rpc("tools/list", {})["tools"]}
    assert set(tools) == {"list_scenarios", "list_runs", "get_run", "run_simulation"}
    assert "ctx" not in tools["run_simulation"]["inputSchema"]["properties"]
    assert client.get("/api/mcp").status_code == 405  # no idle SSE stream on serverless


def test_list_scenarios_matches_rest() -> None:
    assert call("list_scenarios")["structuredContent"] == client.get("/api/scenarios").json()


def test_run_simulation_caches_and_shares_the_rate_limit(deps: Any) -> None:
    store, limiter = deps
    first = call("run_simulation", scenario="normal", condition="b0")
    assert not first["isError"] and first["structuredContent"]["run_id"] == "normal-b0-offline-s7380-r0"
    assert store.rows["normal-b0-offline-s7380-r0"]["source"] == "live"
    assert call("run_simulation", scenario="normal", condition="b0")["structuredContent"] == first["structuredContent"]
    limited = call("run_simulation", scenario="normal", condition="b0", seed=7381)
    assert limited["isError"] and "429" in limited["content"][0]["text"]
    # The cached repeat skipped the limiter; the global cap counts only runs the visitor was allowed.
    assert limiter.keys == ["runs:203.0.113.9", "runs:global", "runs:203.0.113.9"]


def test_run_simulation_rejects_bad_input(deps: Any) -> None:
    assert call("run_simulation", scenario="mars", condition="b0")["isError"]
    assert call("run_simulation", scenario="normal", condition="b0", seed=0)["isError"]


def test_list_and_get_runs(deps: Any) -> None:
    store, _ = deps
    call("run_simulation", scenario="normal", condition="b0")
    [summary] = call("list_runs", scenario="normal", source="live")["structuredContent"]["runs"]
    assert store.list_args == {"scenario": "normal", "condition": None, "backend": None, "source": "live", "limit": 20}
    call("list_runs")
    assert store.list_args["source"] == "recorded"  # agents see the curated runs unless they ask for live ones
    assert summary["run_id"] == "normal-b0-offline-s7380-r0" and summary["backend"] == "offline"
    assert 0.0 <= summary["survival_weighted_score"] <= 1.0 and "response_time_mean_min" in summary
    assert "served_rate" not in summary and summary["events_url"] is None
    full = call("get_run", run_id="normal-b0-offline-s7380-r0")["structuredContent"]
    assert full == client.get("/api/runs/normal-b0-offline-s7380-r0").json()
    missing = call("get_run", run_id="nope")
    assert missing["isError"] and "404" in missing["content"][0]["text"]


def test_stored_runs_need_a_store() -> None:
    app.dependency_overrides[get_store] = lambda: None
    try:
        result = call("list_runs")
    finally:
        app.dependency_overrides.clear()
    assert result["isError"] and "503" in json.dumps(result["content"])
