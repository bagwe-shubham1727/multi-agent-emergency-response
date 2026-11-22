# Runbook: the web app on Vercel

One Vercel project, `multi-agent-emergency-response`, with two services (`vercel.json`): Next.js
(`web/`) and the FastAPI function (`server/main.py`, everything under `/api/*`). State lives in three
marketplace stores, all free tier, region `iad1`, connected to the project's environment variables.

| Store | Holds | Env vars the code reads | Created by |
|---|---|---|---|
| Neon Postgres `emergency-mas-db` | `runs` table: 481 recorded runs plus cached live runs | `DATABASE_URL` (pooled) | `vercel integration add neon` |
| Vercel Blob `emergency-mas-events` (public) | 61 recorded `events.jsonl` logs under `events/` | `BLOB_READ_WRITE_TOKEN` (seeding only) | `vercel blob create-store` |
| Upstash Redis `emergency-mas-ratelimit` | fixed-window rate-limit counters, keys `rl:*`, 60 s TTL | `KV_REST_API_URL`, `KV_REST_API_TOKEN` | `vercel integration add upstash/upstash-kv` |
| Sentry (optional) | API errors, scrubbed of OpenAI keys | `SENTRY_DSN` | not set up yet |

On Vercel the API refuses to start without `DATABASE_URL` and the two `KV_REST_API_*` variables
(`server/store.py`), so a missing store shows up as a failed deploy or 500s on every `/api/*` route,
never as an unlimited public endpoint.

## Limits the API enforces

| What | Limit | Where |
|---|---|---|
| New offline runs (`POST /api/runs`, MCP `run_simulation`) | 10 per minute per IP | `RUNS_PER_MINUTE`, `server/store.py` |
| Playground calls (`POST /api/playground/decide`) | 10 per minute per IP | same limiter, key `play:` |
| Reads (`GET /api/runs*`, `GET /api/playground/runs/*`, `/api/mcp`) | 120 per minute per IP | `READS_PER_MINUTE`, `server/main.py` |

A repeat of a run that is already stored is served from Postgres and does not count as a new run.

## Deploy and roll back

```bash
npx vercel deploy                 # preview (protected by Vercel Authentication)
npx vercel deploy --prod          # production
npx vercel promote <preview-url>  # promote a tested preview to production
npx vercel rollback               # back to the previous production deployment
npx vercel ls                     # recent deployments
```

Check a deployment before promoting it (previews need the authenticated CLI):

```bash
P=<preview-url>
npx vercel curl /api/health --deployment $P
npx vercel curl /api/runs/normal-b0-offline-s1004-r0 --deployment $P
E2E_BASE_URL=$P VERCEL_AUTOMATION_BYPASS_SECRET=<secret> npm --prefix web run e2e
```

## Reseed the stores

Needed after recreating Neon or Blob, or after re-running the evaluation grid. Safe to re-run:
a run whose row already has an `events_url` is not uploaded again.

```bash
npx vercel env pull .env.local
set -a; source .env.local; set +a
PYTHONPATH=. .venv/bin/python scripts/seed_store.py --dry-run   # 481 runs, 61 logs expected
PYTHONPATH=. .venv/bin/python scripts/seed_store.py             # about 6 minutes, 215 MB to Blob
```

## Symptoms and what to do

| Symptom | Likely cause | Action |
|---|---|---|
| Every `/api/*` route returns 500 right after a deploy | a store env var is missing, so the import-time check failed | `npx vercel env ls`; reconnect the store in the dashboard, redeploy |
| First request after a quiet spell takes ~1 s | Neon compute resumed from suspend; Vercel cold start | expected on the free tier; the store reconnects once by itself |
| `GET /api/runs` 500, logs show `OperationalError` twice | Neon down or credentials rotated | check Neon status; `npx vercel env pull` and compare `DATABASE_URL` |
| Many 429s for one visitor | rate limit working; or many visitors behind one NAT | raise `RUNS_PER_MINUTE` / `READS_PER_MINUTE` only if real users hit it |
| New runs and reads return 500 with `httpx` errors | Upstash unreachable; the limiter fails closed | check Upstash status; nothing to fix in code |
| Replay says it could not load the event log | Blob URL missing or store deleted | `GET /api/runs/<id>` to see `events_url`; reseed |
| Playground always "OpenAI rejected this API key" | the visitor's key is invalid; or OpenAI auth outage | try a known-good key; check status.openai.com |
| Function usage climbing | traffic or abuse | Vercel Firewall: add a rate-limit rule on `/api/*`; lower the limits |

## Rotate credentials

- **Neon / Upstash / Blob:** rotate in the store's dashboard (reached from the Vercel project's
  Storage tab). The integration updates the project env vars; then `npx vercel deploy --prod` so
  functions pick them up, and `npx vercel env pull .env.local` locally.
- **Visitor OpenAI keys:** never stored, so nothing to rotate. They travel in the `X-OpenAI-Key`
  header for one request; Sentry events are scrubbed of anything shaped like a key
  (`server/observability.py`).

## Local development

```bash
npx vercel env pull .env.local && set -a && source .env.local && set +a
PYTHONPATH=. .venv/bin/uvicorn server.main:app --reload --port 8000
cd web && npm run dev    # http://localhost:3000, /api/* proxied to :8000
```

Without the env vars the API still runs: live runs work uncached and unlimited, and the routes that
need Postgres return 503.
