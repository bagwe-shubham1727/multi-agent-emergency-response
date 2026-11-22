# ADR 0004: MCP server on a serverless function

Date: 2026-11-21. Status: accepted.

## Context

MCP clients (Claude Code, Claude Desktop, Cursor) should be able to query and run the simulator
from the deployed URL. Vercel functions are request-scoped with no session affinity, and their
Python runtime does not guarantee an application lifespan.

## Decision

- **Streamable HTTP, stateless, JSON responses,** mounted at `/api/mcp` in the same FastAPI app
  (`server/mcp_server.py`), using the `mcp` 2.3.0 SDK that `openai-agents` already depends on.
- **A session manager per POST,** started and stopped inside the request, so nothing depends on
  startup hooks. This reaches into the SDK's private `_lowlevel_server` (marked as a shortcut in
  the code); an SDK upgrade must rerun `tests/test_mcp_server.py`.
- **POST only; GET is 405.** With SDK defaults a GET opens an SSE stream that sends nothing and
  never closes, which would hold a function until its timeout. The spec allows 405 there.
- **Tools are the REST handlers.** `list_scenarios`, `list_runs`, `get_run` and `run_simulation`
  call the same functions as the REST routes, so caching and the per-IP rate limits apply to both.

## Consequences

- No server-initiated messages or resumable streams; none of the tools needs them.
- The SDK's localhost-only Host check is not applied, which is what lets the `vercel.app` host in.
