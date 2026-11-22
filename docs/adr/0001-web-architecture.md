# ADR 0001: Web architecture on Vercel

Date: 2026-11-12. Status: accepted.

## Context

The project shipped as a Python simulator with a Streamlit dashboard. Streamlit needs a
long-lived server with a websocket per viewer, which Vercel's request-scoped functions do not
provide. The simulator itself is pure Python: an offline run takes about 2 s of CPU and writes
a 3.5 MB event log; an LLM run takes 4 to 7 minutes and costs about $0.30.

## Decision

- **One Vercel project, two services** (`vercel.json`): Next.js (`web/`) for the UI and
  FastAPI (`server/main.py`) as a Python function for `/api/*`. One domain, no CORS.
- **The engine is not rewritten.** The API calls `emergency_sim.evaluation.runner.run_simulation`
  directly, so the 830 existing tests keep covering the logic the site serves.
- **Slim function bundle.** Core dependencies in `pyproject.toml` are only what a run needs
  (openai-agents, openai, pydantic, numpy, fastapi): 75 MB installed. Streamlit, Plotly and
  pandas are the `dashboard` extra. `requirements.txt` (the full local pin list) and the 217 MB
  of results are excluded from the upload by `.vercelignore`.
- **Offline runs live, LLM runs recorded.** Visitors can start offline runs (seconds). LLM runs
  are too slow and costly to start from a web request, so the site replays the 40 recorded runs;
  the live agent playground (later phase) makes one agent decision with the visitor's own key.
- **Python 3.14** stays: Vercel's Python runtime supports 3.12 to 3.14.

## Consequences

- Results must move to a store the function can read (Postgres for metrics, Blob for event logs).
- CPU-bound runs on a public endpoint need rate limiting before the URL is shared.
- Local development runs two processes; `web/next.config.ts` proxies `/api/*` to uvicorn in dev only.
