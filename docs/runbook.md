# Runbook: the web app on Vercel

One Vercel project, `multi-agent-emergency-response`, with two services (`vercel.json`): Next.js
(`web/`) and the FastAPI function (`server/main.py`, everything under `/api/*`). State lives in three
marketplace stores, all free tier, region `iad1`, connected to the project's environment variables.

| Store | Holds | Env vars the code reads | Created by |
|---|---|---|---|
| Neon Postgres `emergency-mas-db` | `runs` table: 481 recorded runs plus cached live runs | `DATABASE_URL` (pooled) | `vercel integration add neon` |
| Vercel Blob `emergency-mas-events` (public) | 61 recorded `events.jsonl` logs under `events/` | `BLOB_READ_WRITE_TOKEN` (seeding only) | `vercel blob create-store` |
| Upstash Redis `emergency-mas-ratelimit` | fixed-window rate-limit counters, keys `rl:*`, 60 s TTL | `KV_REST_API_URL`, `KV_REST_API_TOKEN` | `vercel integration add upstash/upstash-kv` |
| Sentry | API errors, scrubbed of OpenAI keys | `SENTRY_DSN` | **owner must set it** (see Monitoring) |
| Shared secret (no store) | lets the web service pass the visitor's IP to the API (see below) | `INTERNAL_API_SECRET` (both services) | `openssl rand -hex 32`, then `vercel env add ... --sensitive` |

On Vercel the API refuses to start without `DATABASE_URL` and the two `KV_REST_API_*` variables
(`server/store.py`), so a missing store shows up as a failed deploy or 500s on every `/api/*` route,
never as an unlimited public endpoint.

## Limits the API enforces

| What | Limit | Where |
|---|---|---|
| New offline runs (`POST /api/runs`, MCP `run_simulation`) | 10 per minute per IP | `RUNS_PER_MINUTE`, `server/store.py` |
| Playground calls (`POST /api/playground/decide`) | 10 per minute per IP | same limiter, key `play:` |
| Reads (every `/api/runs*`, `/api/playground/*`, `/api/mcp` and `/api/health?deep=1` request) | 120 per minute per IP | `READS_PER_MINUTE`, `server/main.py` |
| New offline runs from everyone together | 60 per minute, then 503 `Retry-After: 30` | `GLOBAL_RUNS_PER_MINUTE`, `server/api.py` |
| Offline runs computing at once | 2 per instance, then 503 `Retry-After: 10` | `_RUN_SLOTS`, `server/api.py` |
| Playground calls waiting on OpenAI at once | 2 per instance, 20 s each, then 503 | `_SLOTS`, `server/playground.py` |
| Cached live runs | 5,000 rows; past that, new live runs are computed but not cached (warning logged) | `MAX_LIVE_ROWS`, `server/store.py` |

Per IP means per IPv4 address, or per IPv6 /64 (one subscriber usually holds a whole /64, so rotating
addresses inside it buys nothing).

Per IP means the visitor's IP. Vercel replaces `x-forwarded-for` with its own egress IP on the internal
`web→api` service binding, so server-rendered pages send the visitor's IP in `x-visitor-ip`, which the
API trusts only when `x-internal-secret` matches `INTERNAL_API_SECRET` (`client_ip`, `server/api.py`).
If that variable is missing, server-rendered reads from all visitors share one bucket. To rotate it, add a
new value for Production and Preview and redeploy.

A repeat of a run that is already stored is served from Postgres and counts only as a read, not as a new run.

The CDN caches `/api/scenarios`, recorded rows of `/api/runs/{id}` and `/api/runs?source=recorded` for
5 minutes, then serves them stale for at most 60 s while it refetches (ADR 0005). Live rows and errors are
never cached.

When a dependency fails the API degrades instead of returning 500s:

| Down | Reads | New runs | Playground |
|---|---|---|---|
| Upstash | served without the read limit (fail open, warning logged) | 503, `Retry-After: 30` | 503, `Retry-After: 30` |
| Neon | 503, `Retry-After: 30` | still computed (a failed cache lookup is a miss), just not cached | 503 |
| Blob | n/a | n/a | 502 "could not read this run's event log" |

## Deploy and roll back

Pushes to `main` deploy themselves. When `ci` passes on a push, `.github/workflows/deploy.yml`:
1. builds a production deployment without assigning the domain (`--skip-domain`);
2. checks its deep health and one recorded run;
3. runs the Playwright smoke tests (`e2e.yml`) against it;
4. promotes that same build to the domain;
5. checks the public domain, and runs `vercel rollback` if that fails.

A failure at any step before 4 leaves production untouched. Deploys run one at a time and are never
cancelled halfway. A run whose commit is no longer the tip of `main` skips itself, so a slow, older run
cannot replace a newer deploy. The rollback targets the deployment that step 4 replaced, recorded by id.
Vercel's own Git deploys are off (`"git": {"deploymentEnabled": false}` in `vercel.json`): this
workflow is the only path to production.

`deploy.yml` does not migrate the database. A change to `server/schema.sql` must be applied first
(`RunStore.migrate()`, which `scripts/seed_store.py` runs), and must keep working with the code
already in production until the deploy finishes. To redeploy `main` by hand: Actions → deploy → Run workflow.

It needs two repository secrets:

| Secret | Where it comes from |
|---|---|
| `VERCEL_TOKEN` | vercel.com → Account Settings → Tokens, scoped to this team |
| `VERCEL_AUTOMATION_BYPASS_SECRET` | Project → Settings → Deployment Protection → Protection Bypass for Automation |

Set each with `gh secret set <NAME>` (it prompts for the value). The project and team IDs are in the
workflow itself: they name the project but grant nothing.

By hand, the same steps:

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
npx vercel curl '/api/health?deep=1' --deployment $P   # 200 only if Neon and Upstash answer
npx vercel curl /api/runs/normal-b0-offline-s1004-r0 --deployment $P
E2E_BASE_URL=$P VERCEL_AUTOMATION_BYPASS_SECRET=<secret> npm --prefix web run e2e
```

## Reseed the stores

Needed after recreating Neon or Blob, or after re-running the evaluation grid. Safe to re-run: each
log is stored as `events/<run_id>-<sha256 prefix>.jsonl`, so an unchanged log is not uploaded again,
while a changed one gets a new URL (no stale CDN copy) and its old blob is deleted once the row points at
the new one. Metrics rows are always refreshed, and cached live runs are dropped (they may predate a
metrics change). For up to 6 minutes after a reseed (5 fresh, 1 stale) the CDN may still give API and
MCP clients a row whose old log was just deleted. The site's own pages are not affected: they render
rows uncached.

```bash
npx vercel env pull .env.local --environment=production
set -a; source .env.local; set +a
PYTHONPATH=. .venv/bin/python scripts/seed_store.py --dry-run   # 481 runs, 61 logs expected
PYTHONPATH=. .venv/bin/python scripts/seed_store.py             # about 6 minutes, 215 MB to Blob
```

## Symptoms and what to do

| Symptom | Likely cause | Action |
|---|---|---|
| Every `/api/*` route returns 500 right after a deploy | a store env var is missing, so the import-time check failed | `npx vercel env ls`; reconnect the store in the dashboard, redeploy |
| First request after a quiet spell takes ~1 s | Neon compute resumed from suspend; Vercel cold start | expected on the free tier; the store reconnects once by itself |
| `GET /api/runs` 503, logs say `run store unavailable: OperationalError` | Neon down or credentials rotated | check Neon status; `/api/health?deep=1`; `npx vercel env pull` and compare `DATABASE_URL` |
| Many 429s for one visitor | rate limit working; or many visitors behind one NAT | raise `RUNS_PER_MINUTE` / `READS_PER_MINUTE` only if real users hit it |
| New runs and playground calls return 503, logs say `rate limiter unavailable` | Upstash unreachable; reads keep working without the limit | check Upstash status; `/api/health?deep=1` shows `limiter: error` |
| Replay says it could not load the event log | Blob URL missing or store deleted | `GET /api/runs/<id>` to see `events_url`; reseed |
| Playground always "OpenAI rejected this API key" | the visitor's key is invalid; or OpenAI auth outage | try a known-good key; check status.openai.com |
| Function usage climbing | traffic or abuse | Vercel Firewall: add a rate-limit rule on `/api/*`; lower the limits |

## Monitoring and SLOs

- **Request log:** every API request writes one JSON line to the function log,
  `{"route": "/api/runs/{run_id}", "method": "GET", "status": 200, "duration_ms": 41.3}`.
  Read it with `npx vercel logs <deployment-url>` or in the dashboard's Logs tab, filtered on `"status": 5`.
- **Readiness:** `GET /api/health?deep=1` runs `select 1` on Neon and `PING` on Upstash, 2 s timeout each,
  and returns 503 with `{"checks": {...}}` naming the one that failed. Plain `/api/health` checks nothing
  (liveness). `.github/workflows/uptime.yml` probes it and the home page every 15 minutes; a failed run is
  the alert (GitHub emails the owner). `gh run list --workflow uptime --limit 100` is the outside view.
- **Errors:** set `SENTRY_DSN` in the Vercel project (Production and Preview) and redeploy; the code turns
  Sentry on only when it is set (`server/observability.py`). Then add a Sentry alert rule: any new issue, and
  more than 10 events in 5 minutes. **This is not done yet and must be done by the project owner.**

Two service-level objectives over a rolling 28 days. Nothing drains the function log to durable storage
and Vercel keeps it for far less than 28 days, so today they are checked two ways: the uptime workflow's
run history for availability over the whole window, and the request log for the hours it still holds.
CDN hits never reach the function, so the log measures cache misses only, the slower path. Draining the
log (Vercel Log Drains) is what makes the full window measurable.

| SLO | Target | Measured as | Baseline |
|---|---|---|---|
| Read availability | 99.5% | share of `GET /api/runs*` responses that are not 5xx | 0 failed of 6,883 in the local load test (`loadtest/README.md`) |
| Read latency | p95 under 300 ms | p95 of `duration_ms` for `GET /api/runs*` with status 200 | local p95 59-73 ms against Neon; the margin covers Vercel cold starts |

A 99.5% budget is about 3.5 hours of failed reads in 28 days. If a week burns more than half of it,
stop feature work on the API and fix the cause first.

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
