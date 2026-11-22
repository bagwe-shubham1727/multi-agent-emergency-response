"""Smoke tests for the FastAPI server (server/main.py)."""

from fastapi.testclient import TestClient

from server.main import app

client = TestClient(app)


def test_health() -> None:
    assert client.get("/api/health").json() == {"status": "ok"}


def test_scenarios_lists_names_and_conditions() -> None:
    body = client.get("/api/scenarios").json()
    assert body["scenarios"] == ["normal", "surge", "constrained"]
    assert "full" in body["conditions"] and "b0" in body["conditions"]


def test_offline_run_returns_metrics() -> None:
    res = client.post("/api/runs", json={"scenario": "normal", "condition": "b0", "seed": 7380})
    assert res.status_code == 200
    body = res.json()
    assert body["run_id"] == "normal-b0-offline-s7380-r0"
    assert 0.0 <= body["metrics"]["survival_weighted_score"] <= 1.0


def test_run_rejects_bad_input() -> None:
    assert client.post("/api/runs", json={"scenario": "mars", "condition": "b0"}).status_code == 422
    assert client.post("/api/runs", json={"scenario": "normal", "condition": "b0", "seed": 0}).status_code == 422
