"""FastAPI app: health, scenario list, recorded runs, rate-limited live offline runs and MCP (``/api/mcp``).

Vercel routes ``/api/*`` here (see ``vercel.json``); locally run
``.venv/bin/uvicorn server.main:app --reload``.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field

from emergency_sim.domain.enums import Condition
from emergency_sim.domain.outcomes import RunMetrics
from emergency_sim.evaluation.runner import RunSpec, run_id, run_simulation
from server.store import RateLimiter, RunStore, get_limiter, get_store

log = logging.getLogger(__name__)

ScenarioName = Literal["normal", "surge", "constrained"]
SCENARIOS: tuple[ScenarioName, ...] = ("normal", "surge", "constrained")

app = FastAPI(title="Emergency Response MAS API", version="0.3.0", docs_url="/api/docs", openapi_url="/api/openapi.json")


class RunRequest(BaseModel):
    """One offline run; LLM runs are not served live (they take minutes and cost money)."""

    scenario: ScenarioName
    condition: Condition
    seed: int = Field(default=7380, ge=1, le=999_999)


class RunResponse(BaseModel):
    run_id: str
    scenario: ScenarioName
    condition: Condition
    seed: int
    metrics: RunMetrics


class StoredRun(BaseModel):
    """A row of the ``runs`` table; ``backend`` is the label (``offline``, ``llm-assist-gpt-4.1-mini``...)."""

    run_id: str
    scenario: str
    condition: str
    backend: str
    seed: int
    repeat: int
    source: Literal["recorded", "live"]
    metrics: dict[str, Any]
    events_url: str | None
    created_at: datetime


StoreDep = Annotated[RunStore | None, Depends(get_store)]
LimiterDep = Annotated[RateLimiter | None, Depends(get_limiter)]


def require_store(store: RunStore | None) -> RunStore:
    if store is None:
        raise HTTPException(503, "run store not configured (DATABASE_URL)")
    return store


def client_ip(request: Request) -> str:
    # Vercel overwrites x-forwarded-for with the real client IP, so it cannot be spoofed there.
    forwarded = request.headers.get("x-forwarded-for")
    return forwarded.split(",")[0].strip() if forwarded else (request.client.host if request.client else "unknown")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/scenarios")
def scenarios() -> dict[str, list[str]]:
    return {"scenarios": list(SCENARIOS), "conditions": [c.value for c in Condition]}


@app.get("/api/runs")
def list_runs(
    store: StoreDep,
    scenario: ScenarioName | None = None,
    condition: Condition | None = None,
    backend: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[StoredRun]:
    rows = require_store(store).list(
        scenario=scenario, condition=condition.value if condition else None, backend=backend, limit=limit,
    )
    return [StoredRun.model_validate(r) for r in rows]


@app.get("/api/runs/{run_id}")
def get_run(run_id: str, store: StoreDep) -> StoredRun:
    row = require_store(store).get(run_id)
    if row is None:
        raise HTTPException(404, f"no run {run_id!r}")
    return StoredRun.model_validate(row)


@app.post("/api/runs")
def create_run(req: RunRequest, request: Request, store: StoreDep, limiter: LimiterDep) -> RunResponse:
    # Sync def: FastAPI runs it in a worker thread, so the ~2 s CPU-bound run does not block the loop.
    return execute_run(req, store, limiter, client_ip(request))


def execute_run(req: RunRequest, store: RunStore | None, limiter: RateLimiter | None, ip: str) -> RunResponse:
    """Serves a cached run or computes, caches and returns a new one (shared by REST and MCP)."""
    spec = RunSpec(scenario=req.scenario, seed=req.seed, condition=req.condition)
    rid = run_id(spec, "offline")
    if store is not None and (cached := store.get(rid)) is not None:
        return RunResponse(run_id=rid, scenario=req.scenario, condition=req.condition, seed=req.seed,
                           metrics=RunMetrics.model_validate(cached["metrics"]))
    if limiter is not None and not limiter.allow(f"runs:{ip}"):
        raise HTTPException(429, f"rate limit: {limiter.limit} new runs per minute", headers={"Retry-After": "60"})
    metrics = run_simulation(spec).metrics
    if store is not None:
        try:
            store.save({"run_id": rid, "scenario": req.scenario, "condition": req.condition.value,
                        "backend": "offline", "seed": req.seed, "repeat": 0, "source": "live",
                        "metrics": metrics.model_dump(mode="json"), "events_url": None})
        except Exception:  # a lost cache write must not fail a run the visitor already paid 2 s for
            log.exception("could not cache run %s", rid)
    return RunResponse(run_id=rid, scenario=req.scenario, condition=req.condition, seed=req.seed, metrics=metrics)


import server.mcp_server  # noqa: E402, F401  -- mounts /api/mcp; last because it imports the names above
