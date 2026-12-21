"""MCP server at ``/api/mcp`` (stateless Streamable HTTP, JSON responses) wrapping the REST handlers.

Connect with ``claude mcp add --transport http emergency-mas https://<host>/api/mcp``.
Store and limiter come from the same FastAPI dependencies (and test overrides) as the REST API.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from pydantic import Field
from starlette.requests import Request
from starlette.types import Receive, Scope, Send

from emergency_sim.domain.enums import Condition
from server import api
from server.api import RunRequest, ScenarioName, client_ip, execute_run
from server.store import get_limiter, get_store

HEADLINE_METRICS = ("survival_weighted_score", "response_time_mean_min")

mcp = MCPServer(
    "emergency-mas", version=api.VERSION,
    instructions="Emergency-response multi-agent simulator: browse recorded runs or start a new offline run.",
)


_overrides: dict[Any, Any] = {}  # the mounting app's dependency_overrides (tests use fakes)


def _dep[T](fn: Callable[[], T]) -> T:
    """Resolves a FastAPI dependency, honouring the app's ``dependency_overrides``."""
    return _overrides.get(fn, fn)()


def _rest[T](call: Callable[[], T]) -> T:
    """Runs a REST handler, turning its HTTP errors (404, 429, 503) into MCP tool errors."""
    try:
        return call()
    except HTTPException as exc:
        raise ToolError(f"{exc.status_code}: {exc.detail}") from exc


@mcp.tool()
def list_scenarios() -> dict[str, list[str]]:
    """Scenario names and experimental conditions accepted by run_simulation."""
    return api.scenarios()


@mcp.tool()
def list_runs(
    scenario: ScenarioName | None = None,
    condition: Condition | None = None,
    backend: str | None = None,
    limit: Annotated[int, Field(ge=1, le=500)] = 20,
    source: Literal["recorded", "live"] | None = "recorded",
) -> dict[str, list[dict[str, Any]]]:
    """Compact run summaries (recorded by default); backend is e.g. 'offline' or 'llm-assist-gpt-4.1-mini'."""
    rows = _rest(lambda: api.list_runs(_dep(get_store), scenario, condition, backend, limit, source))
    return {"runs": [
        {"run_id": r.run_id, "scenario": r.scenario, "condition": r.condition, "backend": r.backend, "seed": r.seed,
         **{k: r.metrics[k] for k in HEADLINE_METRICS if k in r.metrics}, "events_url": r.events_url}
        for r in rows
    ]}


@mcp.tool()
def get_run(run_id: str) -> dict[str, Any]:
    """Full stored run (all metrics) by run_id, as returned by list_runs."""
    return _rest(lambda: api.get_run(run_id, _dep(get_store))).model_dump(mode="json")


@mcp.tool()
def run_simulation(scenario: ScenarioName, condition: Condition, ctx: Context,
                   seed: Annotated[int, Field(ge=1, le=999_999)] = 7380) -> dict[str, Any]:
    """Runs (or returns the cached) offline simulation; new runs share the API's 10/min rate limit."""
    request = ctx.request_context.request
    ip = client_ip(request) if isinstance(request, Request) else "mcp"
    req = RunRequest(scenario=scenario, condition=condition, seed=seed)
    return _rest(lambda: execute_run(req, _dep(get_store), _dep(get_limiter), ip)).model_dump(mode="json")


class MCPEndpoint:
    """ASGI app for ``/api/mcp`` (a class, so Starlette passes the raw ASGI call rather than a Request)."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # A fresh manager per request instead of one started in the app lifespan: stateless mode keeps
        # nothing between requests, and this works whether or not the serverless runtime runs lifespan.
        # shortcut: _lowlevel_server is private in mcp 2.3.0; revisit on upgrade (tests cover it).
        manager = StreamableHTTPSessionManager(mcp._lowlevel_server, json_response=True, stateless=True)
        async with manager.run():
            await manager.handle_request(scope, receive, send)


def mount(app: FastAPI) -> None:
    """Adds ``/api/mcp`` to the app; its tools resolve dependencies through the app's overrides."""
    global _overrides
    _overrides = app.dependency_overrides
    # POST only: a stateless server has nothing to push, and a GET SSE stream would idle a function until its timeout.
    app.add_route(  # an ASGI app, which Starlette mounts as-is; its stub only types request handlers
        "/api/mcp", MCPEndpoint(), methods=["POST"], include_in_schema=False  # type: ignore[arg-type]
    )
