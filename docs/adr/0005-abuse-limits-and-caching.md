# ADR 0005: Abuse limits and CDN caching

Date: 2026-12-21. Status: accepted. Extends ADR 0002.

## Context

ADR 0002 gave every visitor 10 new runs and 120 reads a minute, keyed by IP. Two audits found ways
around it: an IPv6 visitor can rotate through the 2^64 addresses of their own /64, and many visitors
together (or one with many IPv4 addresses) can still fill every instance with 2-second, CPU-bound
runs. The read endpoints, meanwhile, ran a Postgres query for data that changes only on a reseed.

## Decision

- **Key IPv6 visitors by /64**, IPv4-mapped IPv6 as plain IPv4 (`rate_key`, `server/api.py`).
- **A global budget of 60 new runs a minute** on top of the per-IP one, shared by everyone. Past it
  the API sheds load with 503 and `Retry-After`, so cached runs and reads stay fast.
- **Two runs, and two playground calls, at once per instance.** Fluid Compute sends concurrent
  requests to one instance; a third CPU-bound run would only slow the first two and every read.
- **At most 5,000 cached live runs.** Past the cap a run is still computed and returned, just not
  stored. The insert checks the count in the same statement, so the cap needs no separate job.
- **CDN-cache recorded data for 5 minutes**, then serve it stale for at most 60 s while refetching:
  `/api/scenarios`, recorded rows of `/api/runs/{id}` and `/api/runs?source=recorded`. The stale
  window is short because a reseed deletes replaced event logs.
- **Meter deep health checks as reads**: each one queries Neon and Upstash.

## Consequences

- A visitor can still see a 503 when the site is busy, by design; the UI shows the message.
- The live-run cap fills only through abuse; the reseed script clears live rows.
- Neon still has no per-statement timeout: the pooled connection cannot hold a session `SET`. The
  owner can set one for the role (`ALTER ROLE <role> SET statement_timeout = '5s'`).

## Alternatives considered

- Vercel Firewall rate-limit rules: would also need the visitor-IP fix behind the service binding,
  and move limits out of tested code.
- A queue for live runs: a 2-second run does not need one.
