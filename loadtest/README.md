# loadtest

A small Go load tester for the Emergency Response MAS API (`server/main.py`). It is a
standalone tool (standard library only), not part of the deployed app: `.vercelignore`
keeps it out of the Python function.

## Usage

Requires Go 1.25 or newer. Run from this folder.

```bash
go test ./...                                                     # unit tests (httptest, no network)
go run . -url http://127.0.0.1:8765 -duration 30s -c 8            # default mix: health, list, get, cached-run
go run . -url http://127.0.0.1:8765 -n 2000 -c 4 -mix health=3,get=1 -json
go build -o loadtest .                                            # binary is gitignored
```

| Flag | Default | Meaning |
|---|---|---|
| `-url` | (required) | Base URL of the API |
| `-duration` | 30s if `-n` is not set | How long to run |
| `-n` | 0 (no limit) | Total requests; with `-duration` too, whichever comes first |
| `-c` | 8 | Concurrent workers. Closed loop: each worker waits for its response before sending the next |
| `-rps` | 0 (no cap) | Cap on requests per second across all workers |
| `-timeout` | 10s | Per-request timeout (counted as `timeout` in the status column) |
| `-mix` | `health=1,list=1,get=1,cached-run=1` | Weighted endpoints; a bare name means weight 1 |
| `-run-id` | `normal-b0-offline-s1004-r0` | Recorded run fetched by `get` |
| `-cached` | `normal/b0/1004` | scenario/condition/seed posted by `cached-run` (must already be in the run store) |
| `-max-new` | 10 | Cap on `new-run` requests |
| `-json` | off | Print the summary as JSON |

Endpoints in the mix:

- `health`: `GET /api/health` (no I/O; measures the framework itself)
- `list`: `GET /api/runs?limit=100` (about 150 KB of JSON from Postgres)
- `get`: `GET /api/runs/{run_id}`
- `cached-run`: `POST /api/runs` with a run that is already stored, so the API returns the stored metrics
- `new-run`: `POST /api/runs` with fresh seeds. Off unless listed in `-mix`. Each one is a ~2 s
  CPU-bound simulation that is saved to the run store and counts against the API's limit of
  10 new runs per minute per IP, so the tool caps it at `-max-new` and prints a warning.

Ctrl-C (or SIGTERM) stops the run and prints the partial report.

## How the numbers are computed

- Latency is measured from sending the request to reading the last byte of the body, and only
  over 2xx responses. Percentiles are exact nearest-rank values over every recorded duration
  (p95 is the smallest sample with at least 95% of samples at or below it).
- `429` responses are the server's rate limiter working, so they are counted in their own column
  and not as failures. Other non-2xx responses, transport errors and timeouts count as `failed`.
- Requests cut off by the stop (end of `-duration`, or Ctrl-C) are dropped, not counted.
- Throughput (`req/s`) is completed responses divided by wall time.
- Limits: it is a closed-loop tester, so a slow server also slows the request rate. With `-rps`
  latency is measured from send time, not from the scheduled time (no coordinated-omission
  correction). Run it from a machine that is not itself the bottleneck.

## Measured results (local)

Only measured numbers. Do not load-test the production URL or Vercel previews.

Conditions:

- Date: 2026-11-21
- Machine: Apple M2 Pro (10 cores, 16 GB), macOS 27.2.1, Go 1.27.1
- Server: local `uvicorn server.main:app --port 8765` (one worker process, Python 3.14), on the
  same machine as the tester
- Data: the remote Neon Postgres database and Upstash limiter (connection settings from
  `.env.local`). `server/store.py` opens a new database connection for every query, so the
  database endpoints include a fresh connection to Neon over the internet each time.
- Load: `-c 8`, `-duration 30s`, default mix `health=1,list=1,get=1,cached-run=1`, no rate cap.
  No `new-run` requests.

Run 1 (`-json`):

| Endpoint | Requests | OK | 429 | Failed | req/s | Mean ms | p50 ms | p95 ms | p99 ms | Max ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| health | 233 | 233 | 0 | 0 | 7.8 | 1.1 | 0.8 | 2.2 | 5.2 | 6.2 |
| list | 246 | 246 | 0 | 0 | 8.2 | 391.3 | 386.5 | 450.5 | 475.3 | 578.4 |
| get | 238 | 238 | 0 | 0 | 7.9 | 295.9 | 291.6 | 343.9 | 396.1 | 461.4 |
| cached-run | 240 | 240 | 0 | 0 | 8.0 | 299.2 | 294.1 | 338.1 | 487.5 | 528.1 |
| **overall** | 957 | 957 | 0 | 0 | 31.9 | 249.5 | 293.8 | 412.4 | 470.8 | 578.4 |

Run 2 (same settings, text output):

| Endpoint | Requests | OK | 429 | Failed | req/s | Mean ms | p50 ms | p95 ms | p99 ms | Max ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| health | 232 | 232 | 0 | 0 | 7.7 | 1.2 | 0.9 | 2.8 | 6.6 | 10.0 |
| list | 233 | 233 | 0 | 0 | 7.8 | 397.2 | 392.5 | 447.9 | 548.2 | 1368.8 |
| get | 252 | 252 | 0 | 0 | 8.4 | 295.6 | 291.4 | 357.7 | 384.3 | 517.5 |
| cached-run | 237 | 237 | 0 | 0 | 7.9 | 301.1 | 293.8 | 354.9 | 379.8 | 1284.7 |
| **overall** | 954 | 954 | 0 | 0 | 31.8 | 250.2 | 292.0 | 416.7 | 466.3 | 1368.8 |

Health only (`-c 8 -duration 10s -mix health`): 45,412 requests, all 200, 4,541 req/s,
mean 1.8 ms, p50 1.7 ms, p95 2.2 ms, p99 2.5 ms, max 5.0 ms.

Reading: the framework adds about 1-2 ms; the database endpoints cost about 290 ms (get,
cached-run) to 390 ms (list) at p50. Most of that is probably the new connection to Neon plus
the round trips (not profiled separately). Throughput of the mixed run is bounded by that latency (8 closed-loop workers), not by CPU.
These are local numbers; they say nothing about Vercel's cold starts or network path.

### After reusing connections (2026-11-22)

The numbers above led to one change: `RunStore` now keeps one Neon connection per worker thread
and reconnects once if Neon has closed it. A single shared connection was tried first; it only
reached p50 242 ms because the 8 workers queued on it. Same machine, same mix, `-c 8 -duration 30s`,
local uvicorn on port 8000:

| Endpoint | Requests | OK | 429 | Failed | req/s | Mean ms | p50 ms | p95 ms | p99 ms | Max ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| health | 1711 | 1711 | 0 | 0 | 57.0 | 1.3 | 0.9 | 4.0 | 6.0 | 15.6 |
| list | 1720 | 1720 | 0 | 0 | 57.3 | 50.8 | 47.7 | 72.5 | 117.9 | 436.4 |
| get | 1742 | 1742 | 0 | 0 | 58.1 | 43.2 | 40.7 | 58.7 | 99.1 | 336.8 |
| cached-run | 1710 | 1710 | 0 | 0 | 57.0 | 43.8 | 41.4 | 59.7 | 98.8 | 337.5 |
| **overall** | 6883 | 6883 | 0 | 0 | 229.4 | 34.8 | 40.0 | 59.9 | 99.1 | 436.4 |

Overall throughput went from 31.9 to 229.4 req/s (7.2x) and p50 from 293.8 to 40.0 ms. What
remains is mostly the round trip from this machine to Neon in us-east (about 35 ms per query).
