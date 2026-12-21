"""Models and handlers shared by the REST routes (``server/main.py``) and the MCP tools (``server/mcp_server.py``)."""

from __future__ import annotations

import hmac
import ipaddress
import logging
import os
import threading
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

import psycopg
from fastapi import Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError

from emergency_sim.domain.enums import Condition
from emergency_sim.domain.outcomes import RunMetrics
from emergency_sim.evaluation.runner import RunSpec, run_id, run_simulation
from server.playground import MODELS
from server.store import LimiterUnavailable, RateLimiter, RunStore, get_limiter, get_store

log = logging.getLogger(__name__)

# One version for the package, the OpenAPI document and the MCP server.
VERSION: str = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8"))["project"][
    "version"
]

ScenarioName = Literal["normal", "surge", "constrained"]
SCENARIOS: tuple[ScenarioName, ...] = ("normal", "surge", "constrained")
Source = Literal["recorded", "live"]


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
    source: Source
    metrics: dict[str, Any]
    events_url: str | None
    created_at: datetime


StoreDep = Annotated[RunStore | None, Depends(get_store)]
LimiterDep = Annotated[RateLimiter | None, Depends(get_limiter)]


def require_store(store: RunStore | None) -> RunStore:
    if store is None:
        raise HTTPException(503, "run store not configured (DATABASE_URL)")
    return store


# Server components call the API over Vercel's service binding, where Vercel replaces x-forwarded-for with its
# own egress IP, so every visitor would share one read bucket. The web service passes the visitor's IP in
# x-visitor-ip instead, trusted only alongside this shared secret (set in both services' env).
INTERNAL_API_SECRET: str = os.environ.get("INTERNAL_API_SECRET", "")
if os.environ.get("VERCEL") and not INTERNAL_API_SECRET:
    log.warning("INTERNAL_API_SECRET is not set: server-rendered reads from all visitors share one rate-limit bucket")

# Every visitor shares this many new (uncached) runs a minute, so rotating addresses cannot buy unlimited CPU.
GLOBAL_RUNS_PER_MINUTE = 60
# Runs are pure-Python CPU work sharing one core per instance: two at a time keeps reads on it fast.
_RUN_SLOTS = threading.BoundedSemaphore(2)


def rate_key(ip: str) -> str:
    """The limiter key for an address: IPv6 collapses to its /64, which one subscriber usually owns whole."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def client_ip(request: Request) -> str:
    """The rate-limit key of the visitor behind a request (see ``rate_key``)."""
    secret = request.headers.get("x-internal-secret", "")
    visitor = request.headers.get("x-visitor-ip")
    if INTERNAL_API_SECRET and visitor and hmac.compare_digest(secret.encode(), INTERNAL_API_SECRET.encode()):
        return rate_key(visitor.split(",")[0].strip())
    # Vercel overwrites x-forwarded-for with the real client IP, so it cannot be spoofed there.
    forwarded = request.headers.get("x-forwarded-for")
    ip = forwarded.split(",")[0].strip() if forwarded else (request.client.host if request.client else "unknown")
    return rate_key(ip)


def scenarios() -> dict[str, list[str]]:
    return {"scenarios": list(SCENARIOS), "conditions": [c.value for c in Condition], "models": list(MODELS)}


def list_runs(
    store: StoreDep,
    scenario: ScenarioName | None = None,
    condition: Condition | None = None,
    backend: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    source: Source | None = None,
) -> list[StoredRun]:
    rows = require_store(store).list(
        scenario=scenario, condition=condition.value if condition else None, backend=backend, source=source,
        limit=limit,
    )
    return [StoredRun.model_validate(r) for r in rows]


def get_run(run_id: str, store: StoreDep) -> StoredRun:
    row = require_store(store).get(run_id)
    if row is None:
        raise HTTPException(404, f"no run {run_id!r}")
    return StoredRun.model_validate(row)


def execute_run(req: RunRequest, store: RunStore | None, limiter: RateLimiter | None, ip: str) -> RunResponse:
    """Serves a cached run or computes, caches and returns a new one (shared by REST and MCP)."""
    spec = RunSpec(scenario=req.scenario, seed=req.seed, condition=req.condition)
    rid = run_id(spec, "offline")
    cached = None
    if store is not None:
        try:
            cached = store.get(rid)
        except psycopg.Error:  # Postgres down: a cache lookup that fails is a miss, the run needs no database
            log.warning("run cache lookup failed for %s; computing it", rid)
    if cached is not None:
        try:
            return RunResponse(run_id=rid, scenario=req.scenario, condition=req.condition, seed=req.seed,
                               metrics=RunMetrics.model_validate(cached["metrics"]))
        except ValidationError:  # stored by an older RunMetrics: recompute; save() then replaces a live row
            log.warning("cached run %s no longer matches RunMetrics; recomputing", rid)
    try:
        allowed = limiter is None or limiter.allow(f"runs:{ip}")
        if limiter is not None and allowed and not limiter.allow("runs:global", GLOBAL_RUNS_PER_MINUTE):
            raise HTTPException(503, "the simulator is busy; try again shortly", headers={"Retry-After": "30"})
    except LimiterUnavailable:  # CPU-bound runs never go unlimited
        raise HTTPException(503, "rate limiter unavailable; try again shortly", headers={"Retry-After": "30"}) from None
    if limiter is not None and not allowed:
        raise HTTPException(429, f"rate limit: {limiter.limit} new runs per minute", headers={"Retry-After": "60"})
    if not _RUN_SLOTS.acquire(blocking=False):
        raise HTTPException(503, "the simulator is busy; try again shortly", headers={"Retry-After": "10"})
    try:
        metrics = run_simulation(spec).metrics
    finally:
        _RUN_SLOTS.release()
    if store is not None:
        try:
            store.save({"run_id": rid, "scenario": req.scenario, "condition": req.condition.value,
                        "backend": "offline", "seed": req.seed, "repeat": 0, "source": "live",
                        "metrics": metrics.model_dump(mode="json"), "events_url": None})
        except Exception:  # a lost cache write must not fail a run the visitor already paid 2 s for
            log.exception("could not cache run %s", rid)
    return RunResponse(run_id=rid, scenario=req.scenario, condition=req.condition, seed=req.seed, metrics=metrics)
