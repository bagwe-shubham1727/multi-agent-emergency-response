"""FastAPI app: health, scenario list, recorded runs, rate-limited live offline runs and MCP (``/api/mcp``).

Vercel routes ``/api/*`` here (see ``vercel.json``); locally run
``.venv/bin/uvicorn server.main:app --reload``.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Annotated, Any

import psycopg
from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from emergency_sim.domain.enums import Condition
from server import api, mcp_server, observability, playground
from server.api import LimiterDep, RunRequest, RunResponse, StoreDep, client_ip, execute_run, require_store
from server.store import LimiterUnavailable, get_limiter

log = logging.getLogger(__name__)
observability.init()

# One JSON line per request on stdout (Vercel keeps function logs); own handler so httpx's INFO noise stays off.
access_log = logging.getLogger("server.access")
access_log.setLevel(logging.INFO)
if not access_log.handlers:
    access_log.addHandler(logging.StreamHandler())
access_log.propagate = False

app = FastAPI(title="Emergency Response MAS API", version=api.VERSION, docs_url="/api/docs",
              openapi_url="/api/openapi.json")

READS_PER_MINUTE = 120
# Every route that reads Postgres or Blob, whatever the method: cached POST /api/runs and playground calls too.
READ_PATHS = ("/api/runs", "/api/playground/", "/api/mcp")
RETRY_LATER = {"Retry-After": "30"}


@app.middleware("http")
async def limit_reads(request: Request, call_next: Any) -> Response:
    """Looser per-IP limit on everything that reads a store; new runs keep their own 10/min."""
    path = request.url.path
    # The deep health check opens a Neon connection and pings Upstash; plain liveness stays free.
    if path.startswith(READ_PATHS) or (path == "/api/health" and "deep" in request.query_params):
        limiter = app.dependency_overrides.get(get_limiter, get_limiter)()
        try:
            # Reads fail open, so a stalled Upstash must cost them 0.5 s, not the 3 s that runs wait.
            allowed = limiter is None or await run_in_threadpool(limiter.allow, f"read:{client_ip(request)}",
                                                                 READS_PER_MINUTE, timeout=0.5)
        except LimiterUnavailable as error:  # fail open: reads are cheap, and Neon is not the part that is down
            log.warning("read limiter unavailable (%s); serving without it", error)
            allowed = True
        if not allowed:
            return JSONResponse({"detail": f"rate limit: {READS_PER_MINUTE} reads per minute"}, 429,
                                headers={"Retry-After": "60"})
    return await call_next(request)


@app.middleware("http")
async def log_requests(request: Request, call_next: Any) -> Response:
    """Outermost middleware, so 429s and unhandled 500s are logged too."""
    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        access_log.info(json.dumps({
            # Route template, never the raw path: probes for random URLs must not mint a log key each.
            "route": getattr(route, "path", "(unmatched)"), "method": request.method, "status": status,
            "duration_ms": round((time.perf_counter() - start) * 1000, 1),
        }))


@app.exception_handler(psycopg.Error)
async def store_down(_request: Request, error: psycopg.Error) -> JSONResponse:
    log.warning("run store unavailable: %s", type(error).__name__)  # the message can name the host; not the class
    return JSONResponse({"detail": "run store unavailable; try again shortly"}, 503, headers=RETRY_LATER)


@app.exception_handler(LimiterUnavailable)
async def limiter_down(_request: Request, error: LimiterUnavailable) -> JSONResponse:
    log.warning("rate limiter unavailable: %s", error)
    return JSONResponse({"detail": "rate limiter unavailable; try again shortly"}, 503, headers=RETRY_LATER)


@app.exception_handler(playground.PlaygroundError)
async def playground_failed(_request: Request, error: playground.PlaygroundError) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, error.status)


@app.api_route("/api/health", methods=["GET", "HEAD"])  # uptime monitors often probe with HEAD
def health(store: StoreDep, limiter: LimiterDep, response: Response, deep: bool = False) -> dict[str, Any]:
    """Liveness by default; ``?deep=1`` also checks Neon (``select 1``) and Upstash (``PING``), 503 if either fails."""
    if not deep:
        return {"status": "ok"}
    checks: dict[str, str] = {}
    for name, dep in (("database", store), ("limiter", limiter)):
        if dep is None:
            checks[name] = "not configured"
            continue
        try:
            dep.ping()
            checks[name] = "ok"
        except Exception as error:  # any failure is "down"; log the class only, messages can carry hosts
            log.warning("health: %s check failed (%s)", name, type(error).__name__)
            checks[name] = "error"
    ok = "error" not in checks.values()
    response.status_code = 200 if ok else 503
    return {"status": "ok" if ok else "degraded", "checks": checks}


# Recorded runs and the catalogue change only on a deploy or reseed: let Vercel's CDN serve repeats to
# browsers and API clients. (Server-rendered pages fetch over the service binding with no-store, so they
# still query.) Errors are never cached.
# The stale window stays short: a reseed deletes replaced event logs, and a cached row must not point at one
# for long (docs/runbook.md, "Reseed the stores").
IMMUTABLE = "public, s-maxage=300, stale-while-revalidate=60"


@app.get("/api/scenarios")
def scenarios(response: Response) -> dict[str, list[str]]:
    response.headers["Cache-Control"] = IMMUTABLE
    return api.scenarios()


@app.get("/api/runs")
def list_runs(
    store: StoreDep,
    response: Response,
    scenario: api.ScenarioName | None = None,
    condition: Condition | None = None,
    backend: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    source: api.Source | None = None,
) -> list[api.StoredRun]:
    """Lists stored runs; the recorded list (the explorer's first request) is CDN-cacheable."""
    rows = api.list_runs(store, scenario, condition, backend, limit, source)
    if source == "recorded":
        response.headers["Cache-Control"] = IMMUTABLE
    return rows


@app.get("/api/runs/{run_id}")
def get_run(run_id: str, store: StoreDep, response: Response) -> api.StoredRun:
    run = api.get_run(run_id, store)
    if run.source == "recorded":  # live rows can be replaced by a recompute
        response.headers["Cache-Control"] = IMMUTABLE
    return run


@app.post("/api/runs")
def create_run(req: RunRequest, request: Request, store: StoreDep, limiter: LimiterDep) -> RunResponse:
    # Sync def: FastAPI runs it in a worker thread, so the ~2 s CPU-bound run does not block the loop.
    return execute_run(req, store, limiter, client_ip(request))


# --------------------------------------------------------------------------- playground (bring your own key)

KEY_PATTERN = re.compile(r"sk-[A-Za-z0-9_\-]{20,300}")


class DecideRequest(BaseModel):
    run_id: str
    seq: int = Field(ge=0)
    model: playground.Model = "gpt-4.1-mini"


@app.get("/api/playground/runs/{run_id}/calls")
def playground_calls(run_id: str, store: StoreDep) -> list[dict[str, Any]]:
    run = require_store(store).get(run_id)
    if run is None or not run["events_url"] or not run["backend"].startswith("llm"):
        raise HTTPException(404, f"no recorded LLM run {run_id!r} with an event log")
    return [playground.summary(c) for c in playground.agent_calls(run["events_url"]).values()]


@app.post("/api/playground/decide")
def playground_decide(
    req: DecideRequest, request: Request, store: StoreDep, limiter: LimiterDep,
    x_openai_key: Annotated[str, Header(description="Your OpenAI API key; used for this call only, never stored")],
) -> dict[str, Any]:
    if not KEY_PATTERN.fullmatch(x_openai_key):
        raise HTTPException(400, "that does not look like an OpenAI API key")
    run = require_store(store).get(req.run_id)
    if run is None:
        raise HTTPException(404, f"no run {req.run_id!r}")
    if limiter is not None and not limiter.allow(f"play:{client_ip(request)}"):
        raise HTTPException(
            429, f"rate limit: {limiter.limit} playground calls per minute", headers={"Retry-After": "60"}
        )
    return playground.decide(run, req.seq, x_openai_key, req.model)


mcp_server.mount(app)
