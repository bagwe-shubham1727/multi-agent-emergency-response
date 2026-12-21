"""Tests for the bring-your-own-key playground (server/playground.py), with no network calls.

The OpenAI model is swapped for the offline PolicyModel, so the real agent, tools and
input validation run on a real recorded payload.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import openai
import pytest
from fastapi.testclient import TestClient

import server.playground as playground
from emergency_sim.mas.backend import build_agent
from emergency_sim.mas.policy_model import PolicyModel
from emergency_sim.policies.params import PolicyParams
from server.main import app
from server.store import get_limiter, get_store

LOG = Path(__file__).parents[1] / "results_llm/runs/surge/full/llm-assist-gpt-4.1-mini/seed-1004_r0/events.jsonl"
RUN_ID = "surge-full-llm-assist-gpt-4.1-mini-s1004-r0"
KEY = "sk-test-" + "a" * 40
RUN = {"run_id": RUN_ID, "scenario": "surge", "condition": "full", "backend": "llm-assist-gpt-4.1-mini", "seed": 1004,
       "repeat": 0, "source": "recorded", "metrics": {}, "events_url": "https://blob.example/x.jsonl",
       "created_at": datetime.now(UTC)}


def recorded_calls() -> dict[int, dict[str, Any]]:
    rows = (json.loads(line) for line in LOG.read_text(encoding="utf-8").splitlines())
    return {r["seq"]: r for r in rows if r["kind"] == "agent_call"}


CALLS = recorded_calls()
DISPATCH_SEQ = next(s for s, c in CALLS.items() if c["agent"] == "dispatch")


class Store:
    def get(self, run_id: str) -> dict[str, Any] | None:
        return RUN if run_id == RUN_ID else None


class Limiter:
    limit = 10

    def __init__(self) -> None:
        self.calls = 0

    def allow(self, key: str, limit: int | None = None, **_: Any) -> bool:
        if key.startswith("read:"):
            return True
        self.calls += 1
        return True


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Any:
    limiter = Limiter()
    app.dependency_overrides[get_store] = Store
    app.dependency_overrides[get_limiter] = lambda: limiter
    monkeypatch.setattr(playground, "agent_calls", lambda url: CALLS)
    monkeypatch.setattr(playground, "build_agent",
                        lambda spec, model, settings: build_agent(spec, PolicyModel(spec, PolicyParams()), settings))
    yield TestClient(app), limiter
    app.dependency_overrides.clear()


def decide(c: TestClient, seq: int = DISPATCH_SEQ, key: str = KEY) -> httpx.Response:
    return c.post("/api/playground/decide", json={"run_id": RUN_ID, "seq": seq}, headers={"X-OpenAI-Key": key})


def test_lists_the_recorded_agent_calls(client: Any) -> None:
    c, _ = client
    calls = c.get(f"/api/playground/runs/{RUN_ID}/calls").json()
    assert len(calls) == len(CALLS) and {"seq", "t_min", "agent", "triggers"} <= calls[0].keys()
    assert c.get("/api/playground/runs/nope/calls").status_code == 404


def test_reruns_the_recorded_input_and_returns_both_answers(client: Any) -> None:
    c, limiter = client
    res = decide(c)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["agent"] == "dispatch" and body["input"] == CALLS[DISPATCH_SEQ]["input"]
    assert body["recorded"]["output"] == CALLS[DISPATCH_SEQ]["output"]
    assert body["yours"]["output"].keys() == body["recorded"]["output"].keys()
    assert limiter.calls == 1


def test_rejects_malformed_keys_before_spending_a_call(client: Any) -> None:
    c, limiter = client
    assert decide(c, key="not-a-key").status_code == 400
    assert c.post("/api/playground/decide", json={"run_id": RUN_ID, "seq": 1}).status_code == 422
    assert limiter.calls == 0


def test_unknown_call_is_404(client: Any) -> None:
    c, _ = client
    assert decide(c, seq=999_999).status_code == 404


def test_openai_errors_never_echo_the_key(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    c, _ = client
    response = httpx.Response(401, request=httpx.Request("POST", "https://api.openai.com/v1/responses"))

    def failing(*_: Any, **__: Any) -> Any:
        raise openai.AuthenticationError(f"Incorrect API key provided: {KEY}", response=response, body=None)

    monkeypatch.setattr(playground.SdkBackend, "decide", failing)
    res = decide(c)
    assert res.status_code == 401 and KEY not in res.text and "rejected" in res.json()["detail"]


def test_blob_failure_is_a_502_not_a_500(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(*_: Any, **__: Any) -> Any:
        raise httpx.ConnectError("blob unreachable")

    monkeypatch.setattr(playground.httpx, "get", down)
    app.dependency_overrides[get_store] = Store
    app.dependency_overrides[get_limiter] = Limiter
    try:
        res = TestClient(app).get(f"/api/playground/runs/{RUN_ID}/calls")
    finally:
        app.dependency_overrides.clear()
    assert res.status_code == 502 and "event log" in res.json()["detail"]
    assert playground.agent_calls.cache_info().maxsize >= 40  # every recorded LLM run fits in the cache


def test_recorded_agent_missing_from_current_specs_is_404(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    c, _ = client
    renamed = {DISPATCH_SEQ: {**CALLS[DISPATCH_SEQ], "agent": "retired_agent"}}
    monkeypatch.setattr(playground, "agent_calls", lambda url: renamed)
    res = decide(c)
    assert res.status_code == 404 and "retired_agent" in res.json()["detail"]


def test_busy_playground_sheds_load_and_frees_its_slot(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    c, _ = client
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(playground, "_SLOTS", slots)
    slots.acquire()  # another visitor's call is in flight
    res = decide(c)
    assert res.status_code == 503 and "busy" in res.json()["detail"]
    slots.release()
    assert decide(c).status_code == 200
    assert slots.acquire(blocking=False)  # the finished call gave its slot back
