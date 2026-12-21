# ADR 0002: Stores, caching and rate limits

Date: 2026-11-21. Status: accepted.

## Context

ADR 0001 left two consequences: results must move to stores a function can read, and CPU-bound
runs on a public endpoint need a limit before the URL is shared. The recorded results are 481
metrics files (a few KB each) and 61 event logs (about 3.5 MB each, 215 MB in all).

## Decision

- **Neon Postgres for metrics, one `runs` table** (`server/schema.sql`). Recorded and live runs
  share it, told apart by `source`. Metrics are `jsonb` because the API returns them whole and
  never queries inside them.
- **Vercel Blob for event logs, public.** The browser fetches a log directly (CORS is open and it
  is served brotli-compressed), so 4 MB never passes through a function. The logs are synthetic
  simulation output, so public URLs leak nothing.
- **Live offline runs are cached in Postgres.** An offline run is a pure function of scenario,
  condition and seed, so a repeat returns the stored row and costs no CPU or rate-limit budget.
  LLM runs are not served live (ADR 0001).
- **Upstash Redis only for rate limits,** through its REST API with `httpx` (already a dependency),
  so there is no Redis client and no connection to manage. A fixed window per IP: 10 new runs, 10
  playground calls and 120 reads a minute.
- **Fail closed on Vercel.** The API refuses to import without the store and limiter variables
  rather than serve an unlimited endpoint. At runtime an Upstash outage is different: reads fail
  open (a warning is logged), while new runs and playground calls return 503, so the CPU-bound and
  paid paths are never unlimited. A Neon outage returns 503 on reads; a live run treats the failed
  cache lookup as a miss (runbook, "Limits the API enforces").
- **Recorded and live runs share one table,** told apart by `source`; the web client lists only
  `source=recorded`, so visitors' runs never push recorded ones past the 500-row page.
- **One Neon connection per worker thread,** reconnecting once when Neon has closed it. The Go load
  tester measured ~290 ms per database endpoint with a fresh connection per query; per-thread reuse
  took the local mix from 31.9 to 229.4 req/s (`loadtest/README.md`). A single shared connection
  was tried first and queued the workers.

## Consequences

- Seeding is a separate, idempotent step (`scripts/seed_store.py`), not part of a deploy.
- A fixed window allows a burst of up to twice the limit across a window edge; acceptable here.
- Live runs keep no event log, so only recorded runs can be replayed.
