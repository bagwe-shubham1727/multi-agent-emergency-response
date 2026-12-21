# Emergency Response Coordination with Multi-Agent AI

Six LLM agents (OpenAI Agents SDK) negotiate ambulances, ER beds and staff across three hospitals during
a mass-casualty surge. A deterministic discrete-event engine owns the world state, and results are compared
pairwise against baselines on identical synthetic worlds.

**Live demo:** https://multi-agent-emergency-response.vercel.app · **MCP server:** `/api/mcp` · FastAPI + Next.js + Neon Postgres, 900+ tests, CI.

Originally built as the CSYE 7380 (Northeastern) mid-term project, then extended into a deployed web app.
The offline held-out evaluation (441 runs, rule-based agents inside the SDK) is in `results/`; the same agents
run with a real LLM (`gpt-4.1-mini`, 40 held-out runs) are in `results_llm/`. The offline evaluation replaces a
first one (378 runs) that a code review showed was confounded by caller reports that revealed hidden triage
(see "Honest notes").

## Overview

A city has three hospitals, six ambulances, six responder teams and a stream of incidents,
including a mass-casualty cluster. Six agents built with the OpenAI Agents SDK (Incident
Assessment, Dispatch, one Hospital Coordination agent per hospital, Resource Allocation) decide
where units and patients go. They exchange typed messages and negotiate over contested
resources: ambulances, ER beds, critical-reserve beds and float staff. A deterministic
discrete-event engine owns the world state and applies only validated actions. The same
synthetic worlds are run under a greedy baseline (B0), the same baseline with the agents'
caller-report assessment (B0-cues), agents without negotiation (B1), the full negotiating system
(Full) and three ablations. Results are compared pairwise on identical worlds.
A Streamlit dashboard replays every run from its JSONL event log.

## Quickstart

Requires Python 3.14 or newer (`requires-python = ">=3.14"`). The submission zip does not include
the virtual environment; create it first (pins in `requirements.txt`):

```bash
python3.14 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

Run every command from the project root.

```bash
# Tests (about 45 s; hermetic, no network, no API key)
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest -q -m "not slow"     # skip the 21-seed grid test
.venv/bin/ruff check . && .venv/bin/mypy         # lint (120-column lines) and type check, as in CI

# Synthetic data (phase 1, standard library only)
.venv/bin/python -m emergency_sim.datagen       # writes data/normal, data/surge, data/constrained (seed 7380)
.venv/bin/python -m emergency_sim.validate      # 57/57 checks; exits non-zero on any failure

# One simulation (offline backend; writes metrics.json and events.jsonl)
.venv/bin/python -m emergency_sim.cli run --scenario surge --condition full --seed 7380 --out results_demo

# The held-out evaluation exactly as run (441 runs)
env -u OPENAI_API_KEY .venv/bin/python -m emergency_sim.cli grid \
    --scenarios normal surge constrained \
    --conditions b0 b0-cues b1 full full-no-float full-no-diversion full-no-escalation \
    --seeds 7380 1001-1020 --backend offline --keep-logs-for 7380 --out results

# Rebuild summary.csv, paired.csv and summary.md from the metrics.json files
.venv/bin/python -m emergency_sim.cli report --results results

# Dashboard (replays logs; never calls a model). Loads results/ and results_llm/ by default;
# RESULTS_DIR=results (or any comma-separated list of folders) narrows it.
.venv/bin/streamlit run dashboard/app.py
```

### Web app (FastAPI + Next.js, deployed on Vercel)

Live at https://multi-agent-emergency-response.vercel.app. Pages: an overview with a live run
panel, `/runs` (the 481 recorded runs, filters in the URL), `/runs/<id>` (metrics and a
minute-by-minute replay of the event log) and `/playground` (re-run one recorded agent decision
with your own OpenAI key, set beside the recorded answer).

| API route | What it does |
|---|---|
| `GET /api/health`, `GET /api/scenarios` | liveness; scenario and condition names |
| `GET /api/runs?scenario=&condition=&backend=&limit=` | recorded and cached runs from Neon Postgres |
| `GET /api/runs/{run_id}` | one run, with the Blob URL of its event log if it kept one |
| `POST /api/runs` | a live offline run (cached; new runs 10/min per IP) |
| `GET /api/playground/runs/{run_id}/calls` | the agent calls of a recorded LLM run |
| `POST /api/playground/decide` | one agent call on its recorded input, `X-OpenAI-Key` header (10/min per IP) |
| `/api/mcp` | MCP server, below |
| `/api/docs` | OpenAPI UI |

```bash
npx vercel env pull .env.local && set -a && source .env.local && set +a   # Neon, Blob, Upstash
PYTHONPATH=. .venv/bin/uvicorn server.main:app --reload --port 8000
cd web && npm install && npm run dev            # http://localhost:3000; /api/* is proxied to :8000
npm run e2e                                      # Playwright smoke tests (E2E_BASE_URL to target a deploy)
```

Without the env vars the API still runs: live runs work uncached and unlimited, and the routes that
need Postgres return 503. On Vercel it refuses to start without them. `vercel.json` routes `/api/*`
to the FastAPI service and everything else to Next.js; the function installs only the core
dependencies in `pyproject.toml`. CI (`.github/workflows/ci.yml`) runs the Python tests, the web lint,
typecheck and build, and the Go tests; `e2e.yml` runs Playwright against a deployment.

Operations: [docs/runbook.md](docs/runbook.md). Decisions: [ADR 0001](docs/adr/0001-web-architecture.md)
(architecture), [0002](docs/adr/0002-stores-and-limits.md) (stores, cache, limits),
[0003](docs/adr/0003-byo-key-playground.md) (playground), [0004](docs/adr/0004-mcp-server.md) (MCP), [0005](docs/adr/0005-abuse-limits-and-caching.md) (abuse limits, caching).
Load testing: [loadtest/](loadtest/README.md) is a standalone Go tool (standard library only, not deployed)
that reports per-endpoint p50/p95/p99 latency and throughput; measured local numbers are in its README.

### MCP server

The API also serves the simulator as an MCP server (stateless Streamable HTTP) at `/api/mcp`:

```bash
claude mcp add --transport http emergency-mas https://multi-agent-emergency-response.vercel.app/api/mcp
```

Other clients (Claude Desktop, Cursor) take the same URL as a remote HTTP server; locally use
`http://localhost:8000/api/mcp`. Tools:

| Tool | Arguments | Returns |
|---|---|---|
| `list_scenarios` | none | scenario names and conditions (same as `GET /api/scenarios`) |
| `list_runs` | `scenario?` `condition?` `backend?` `limit` (default 20) | compact run summaries: ids, seed, `survival_weighted_score`, `response_time_mean_min`, `events_url` |
| `get_run` | `run_id` | the full stored run (same as `GET /api/runs/{run_id}`) |
| `run_simulation` | `scenario` `condition` `seed` (default 7380) | a new or cached offline run (same as `POST /api/runs`, sharing its 10 new runs/min limit) |

MCP requests count toward the 120 reads/min per-IP limit.

CLI reference (`python -m emergency_sim.cli`):

| Command | Main options | Defaults |
|---|---|---|
| `run` | `--scenario {normal,surge,constrained}` `--condition {b0,b0-cues,b1,full,full-no-float,full-no-diversion,full-no-escalation}` `--seed` `--backend {offline,llm,llm-assist}` `--model` `--repeat` `--out` `--overwrite` | seed 7380, backend offline, repeat 0, out `results`; an existing LLM run is kept unless `--overwrite` |
| `grid` | `--scenarios` `--conditions` `--seeds` (ranges allowed, e.g. `7380 1001-1020`) `--backend` `--model` `--repeats` `--keep-logs-for` `--out` `--overwrite` | all scenarios; b0 b0-cues b1 full; seeds 7380 1001-1020; 1 repeat (more only with an LLM backend); logs kept for 7380; the report covers every run under `--out` |
| `report` | `--results` | `results` |

The global flag `-v` / `--verbose`, placed before the command (`python -m emergency_sim.cli -v run ...`),
logs progress and prints the traceback on an error.
Exit status is 0 on success, 1 on a runtime error and 2 on a usage error. To recreate the
environment elsewhere: `python3.14 -m venv .venv && .venv/bin/pip install -r requirements.txt`.

## Running with a real LLM

The LLM backend uses the same agents, tools, instructions, input payloads and output schemas as the
offline backend. Only the model changes. Results of the real runs are in "LLM backend results".

Two LLM backends exist:

| Backend | Label | Dispatch agent tools |
|---|---|---|
| `llm` | `llm-<model>` | `dispatch_worksheet` (per-incident needs in serving order), `rank_units_for_incident`, `rank_responders_for_incident`, `rank_hospitals_for_unit` |
| `llm-assist` | `llm-assist-<model>` | the same, plus `dispatch_hints`: ALS contention candidates and a responder-team plan from the shared dispatch rules |

All other agents are identical in both. Every tool is read-only: the LLM makes each decision, and
the engine validates it.

```bash
export OPENAI_API_KEY="$(cat ~/.openai_key)"   # keep the key outside the project folder
export EMS_LLM_MODEL=gpt-4.1-mini              # optional; this is the default
.venv/bin/python -m emergency_sim.cli run --scenario surge --condition full --seed 1001 \
    --backend llm --model gpt-4.1-mini --out results_llm
# The held-out LLM runs exactly as made (20 per backend; run them in parallel to save time)
for s in 1001 1002 1003 1004 1005; do for sc in surge constrained; do for c in b1 full; do
  .venv/bin/python -m emergency_sim.cli run --scenario $sc --condition $c --seed $s \
      --backend llm --model gpt-4.1-mini --out results_llm      # or --backend llm-assist
done; done; done
```

- Without `OPENAI_API_KEY` the LLM backend raises `BackendUnavailableError`.
- LLM output is not seeded: rerunning gives different numbers. Use several seeds or `--repeats`.
- Expect about 100 to 150 agent calls and 5 to 7 minutes per surge or constrained run, about
  $0.30 per run with `gpt-4.1-mini`. An agent call may use several model requests (tool round
  trips; at most 10 turns).
- Each model request has a 60 s timeout; a timeout falls back to the policy.
- A failed or invalid model reply (bad JSON, API error, schema error) falls back to the rule-based
  policy for that call. Semantically illegal decisions (for example a busy unit) are replaced per
  item or per section by the coordinator. Every fallback is logged and counted in `fallbacks`.
- Logs go to `runs/{scenario}/{condition}/llm-<model>/seed-{seed}_r{repeat}/`. Token usage and
  latency are recorded in each `agent_call` record.

## Architecture

```
            dashboard/  (Streamlit + Plotly; replays JSONL; never calls a model)
                 │
   emergency_sim/cli.py ── emergency_sim/evaluation/   (composition root: runner, metrics, report)
                 │                    │
        ┌────────┴──────────┬─────────┴────────────┐
   emergency_sim/control/   emergency_sim/mas/     emergency_sim/engine/
   (B0 greedy, coordinator,  (SDK Agents, PolicyModel,  (deterministic DES,
    negotiation, validation)  tools, backends)           single source of truth)
        │        │                 │                      │
        │        └──── emergency_sim/policies/ ◄──────────┘ (no: engine does not import policies)
        │              (pure offline decision rules + scoring; SDK-free)
        └──────────────┬──────────────────────────────────┘
              emergency_sim/domain/   (contracts: Pydantic/dataclass types + Protocols)
              emergency_sim/scenarios.py, emergency_sim/eventlog.py
              emergency_sim/geo.py, emergency_sim/datagen.py
```

One decision point, step by step:

```
Engine.advance() ──► DecisionPoint(t, triggers) ──► Controller.handle(point, EnginePort)
                                                      │
     B0, B0-cues: GreedyController (no messages)      │  B1 / Full / ablations: AgentCoordinator
                                                      │    Phase A  Assessment  → PRIORITY_REPORT
                                                      │    Phase B  Dispatch    → orders, (Full) ESCALATE/COMMIT
                                                      │    Phase C  Transport negotiation, ≤ 3 rounds
                                                      │             PROPOSE → ACCEPT / REJECT / COUNTER
                                                      │             → REQUEST / ESCALATE → COMMIT
                                                      ▼
            each agent call: DecisionBackend.decide(agent, payload) → SDK Runner → typed output
            coordinator validates the output → engine Action → EnginePort.apply (engine re-checks)
                                                      │
      every record (snapshots, events, messages, agent calls, actions) → events.jsonl → dashboard
```

Layer rules (enforced by `tests/test_architecture.py`, which parses imports with `ast`):

| Package | May import |
|---|---|
| `domain` | stdlib, pydantic, `emergency_sim.geo` |
| `engine` | `domain`, `geo`. Not `policies`, `control`, `mas` or the `agents` SDK |
| `policies` | `domain`, `geo`. Not the `agents` SDK |
| `mas` | `domain`, `policies`, `agents`, `openai`. The only package that imports the SDK |
| `control` | `domain`, `policies`, `geo`. Sees the engine only through `EnginePort` and agents only through `DecisionBackend` |
| `evaluation`, `cli` | anything in `emergency_sim` |
| `dashboard` | `domain`, `eventlog`, `evaluation`. Not `engine`, `control`, `mas` or `policies` |

Design rules that follow from this:

- The engine is the only source of truth. Agents never mutate state.
- Controllers get an `EnginePortAdapter` (`engine/port.py`), not the engine. It exposes only the
  four `EnginePort` members, so a controller cannot reach engine internals or hidden truth.
- Agent tools are read-only. Proposals and decisions are structured outputs (`output_type`), not
  tool calls. Only the coordinator applies engine `Action`s, and the engine validates each one
  again. An illegal action is logged with a reason and changes nothing. When the engine refuses a
  negotiated outcome, the coordinator sends an `INFORM` with resolution `ENGINE_REJECTED` and the
  attempted actions.
- Agents see only `PublicView`. It has no hidden truth (no golden windows, no true victim counts,
  no victims of untriaged incidents). A test checks this.
- The offline backend runs the rule-based policies inside real SDK `Agent`/`Runner` calls through
  a custom `Model` (`mas/policy_model.py`), including one real tool round trip per call.

## Agents

| Agent | Role | Objective | Read-only tools | Output type |
|---|---|---|---|---|
| `incident_assessment` | Incident Assessment | Sickest incidents seen first: urgency 0–100, suspected RED / cardiac arrest, patients, capabilities, ALS units, deadline | `incident_type_profile`, `nominal_deadline` | `AssessmentOutput` |
| `dispatch` | Dispatch | Send help now, minimise time to care: unit orders, diversion requests, contention flags, hospital rankings for loaded units | `dispatch_worksheet`, `rank_units_for_incident`, `rank_responders_for_incident`, `rank_hospitals_for_unit` (plus `dispatch_hints` on `llm-assist`) | `DispatchOutput` |
| `hospital_H1`, `hospital_H2`, `hospital_H3` | Hospital Coordination (one per hospital) | Protect `critical_reserve` beds for RED; accept only patients it can treat on arrival | `capacity_check` | `HospitalOutput` |
| `resource_allocation` | Resource Allocation | Maximise the survival-weighted outcome across contested resources (units, float staff, reserve beds, destinations) | `score_case_options` | `AllocationOutput` |

Agents are stateless per call. All context is in the JSON input, which is identical for the
offline and LLM backends. Instructions are in `emergency_sim/mas/instructions.py`.

## Messages and negotiation protocol

Every message is a frozen Pydantic model (`emergency_sim/domain/messages.py`) and is logged.

| Field | Meaning |
|---|---|
| `message_id` | `M-0001`, sequential per run |
| `t_min` | Simulation time of the decision point |
| `sender`, `recipient` | Agent names, or `all` for broadcast |
| `type` | `PRIORITY_REPORT`, `PROPOSE`, `ACCEPT`, `REJECT`, `COUNTER`, `REQUEST`, `ESCALATE`, `COMMIT`, `INFORM` |
| `incident_id` | The triggering incident |
| `proposed_action` | Typed action: `assess`, `dispatch`, `admit`, `admit_if`, `decline`, `lend_staff`, `resolve`, `commit` |
| `rationale` | Short reason |
| `in_reply_to` | Message this one answers, or null |
| `conversation_id` | `NEG-0001`: one per negotiation thread |
| `round` | 0 outside transport negotiation, else 1 to 3 |

Protocol at each decision point (contract-net style):

1. **Phase A, assessment.** On a new incident, triage, deterioration or loading, Incident Assessment
   sends a `PRIORITY_REPORT` per incident to Dispatch.
2. **Phase B, dispatch.** Dispatch orders units (`INFORM`). In Full, if two incidents want the same
   nearest ALS, or an en-route ALS could be diverted, Dispatch sends `ESCALATE` with a
   `UNIT_CONTENTION` case. Resource Allocation picks an option by utility and sends `COMMIT`.
3. **Phase C, transport negotiation (at most 3 rounds).** Dispatch sends `PROPOSE` (admit) to the
   first hospital in the unit's ranking. The hospital answers:
   - `ACCEPT`: beds are reserved and the unit departs;
   - `REJECT` with a reason (`NO_BEDS`, `RESERVE_HELD`, `NO_DOCTOR`, `NO_NURSE`, `NOT_CAPABLE`):
     Dispatch tries the next hospital;
   - `COUNTER` (Full only), a conditional acceptance: "accept if lent a float doctor/nurse"
     (`REQUEST` to Resource Allocation) or "accept by using my critical reserve"
     (`ESCALATE`, `RESERVE_RELEASE`). Resource Allocation grants or declines with `COMMIT` or
     `REJECT`.
4. **No hospital accepted after 3 rounds.** Full escalates a `NO_ACCEPTING_HOSPITAL` case and
   Resource Allocation chooses the destination. B1 forces admission at the first-ranked hospital.

Resource Allocation scores options with `utility = triage_weight × p_window(slack) − 0.01 ×
travel_min`, where `p_window(slack) = 1 / (1 + exp(−slack / 5))`. Ties are broken by id.

Real example: thread `NEG-0015` from `results/runs/constrained/full/offline/seed-7380_r0/events.jsonl`
at t = 68.6. Dispatch proposes a patient to H1; H1 has no free trauma doctor slot and counters;
Resource Allocation lends a float doctor. The `COUNTER` message, copied from the log:

```json
{"message_id": "M-0040", "t_min": 68.6, "sender": "hospital_H1", "recipient": "dispatch",
 "type": "COUNTER", "incident_id": "INC-04",
 "proposed_action": {"action": "admit_if", "hospital_id": "H1", "unit_id": "AMB-01",
                     "victim_ids": ["INC-04-V4"], "condition": "FLOAT_DOCTOR", "skill": "trauma"},
 "rationale": "no doctor slot with skill trauma; accept with a float doctor",
 "in_reply_to": "M-0039", "conversation_id": "NEG-0015", "round": 1}
```

The thread is `PROPOSE` (M-0039) → `COUNTER` (M-0040) → `REQUEST` (M-0041, CASE-0003) →
`COMMIT` (M-0042 to H1 and M-0043 to Dispatch: `lend_staff DR-FLOAT-1` and
`assign_transport AMB-01 → H1, reserve_beds=true`, resolution `COUNTER_GRANTED`, rationale "lend
DR-FLOAT-1: highest utility 2.630").

## Conditions

| Condition | Description |
|---|---|
| `b0` | Greedy baseline, no agents and no messages. FCFS incidents, nearest free unit, nearest capable hospital with a free bed, redirect if full. Ignores caller-report wording. Same public view, same pre-triage ambulance cap and crew rules |
| `b0-cues` | B0 plus the agents' public caller-report assessment rule: incidents in assessed priority order, ALS first to a suspected RED. Still no messages, agents, bed reservations, staff information or negotiation |
| `b1` | Agents, no negotiation: hospitals may only ACCEPT or REJECT; no COUNTER, escalation, float staff or diversion; forced admission after 3 rounds |
| `full` | All mechanisms: COUNTER (float staff and reserve release), escalation to Resource Allocation (unit contention, no accepting hospital, reserve release) and ALS diversion |
| `full-no-float` | Full without float-staff counters |
| `full-no-diversion` | Full without ALS diversion |
| `full-no-escalation` | Full without any escalation: no ESCALATE messages, so no unit contention, no-accepting-hospital or `RESERVE_RELEASE` cases, and no diversion (diversion requires escalation). Hospitals still COUNTER with float-staff conditions, which are staff `REQUEST`s |

The conditions decompose the gain of Full over B0 into three steps on identical worlds:

| Step | Pair | What it adds |
|---|---|---|
| Information | B0-cues vs B0 | Reading the caller report: priority order and ALS to suspected RED |
| Coordination | B1 vs B0-cues | Agents and messages: hospital agents with staff information, bed reservation on ACCEPT |
| Negotiation | Full vs B1 | COUNTER, escalation to Resource Allocation, diversion |

## Dashboard

`dashboard/app.py` replays any run in `results/runs/` (rule-based agents) and `results_llm/runs/`
(LLM agents) minute by minute; the sidebar's "Data source" lists the folders. The sidebar picks the
run (scenario, who decides, seed, condition, optional comparison, which defaults to the verdict's
baseline). From the top, the page shows:

- **What coordination changed**: a grid of Full against every baseline with paired runs (rows: B0-cues,
  the same information without agents; plain B0; B1, agents without negotiation) on survival score,
  RED treated in time, response time and RED never treated (columns, each saying whether higher or
  lower is better), paired by seed, with one sentence per baseline above it. Each cell shows the
  verdict in words, the mean difference, both means, how many seeds were better or worse and the
  sign-test p; "clearly" is used only when p < 0.05, "tended to" when p < 0.2, and LLM runs (5 seeds,
  B1 only) are flagged as directions only. A folded glossary explains the conditions and measures.
- **Replay**: one row with Play / Pause (key P; it moves the minute slider itself and stops at the
  end), the speed, previous / next decision buttons that name the target minute (keys J / K) and the
  minute slider, then a situation bar (patients waiting by triage tag, with RED past deadline counted
  among those still on scene; free ambulances and ER beds, whose number turns dark red with "none free"
  when they run out) above five tabs. With one condition shown, this band (about 190 px at 1440 × 900)
  stays at the top while the tabs scroll; only the open tab is drawn. The page opens on Surge at the
  run's busiest minute.

The active tab, minute and sidebar choices are kept in the URL (`?tab=Outcomes&t=79`), so a view can
be linked.
Theme and typeface (Public Sans) are set in `.streamlit/config.toml`.

| Tab | Shows |
|---|---|
| Map | Schematic 20 × 20 km city: hospitals coloured by bed use, stations, incidents by worst known triage and size, ALS/BLS/responder units with lines to their destination; incident, unit and recent-event tables |
| Resources | Ambulance status timeline, ER occupancy (occupied / reserved / free / queue) per hospital, doctor and nurse load vs capacity, lent float staff, resource time series |
| Agents | Status card per agent: calls, last triggers, last decision with rationale, tool calls, fallbacks, pending items; recent messages; step-through view of a decision point |
| Negotiations | One row per thread: contested resource, PROPOSE / ACCEPT / REJECT / COUNTER / ESCALATE / COMMIT sequence and resolution; resolution breakdown chart |
| Outcomes | KPI cards at time t and at the end; conditions side by side (ablations behind a toggle); cross-seed comparison from the run's folder's `summary.csv` |

Event logs are kept for seed 7380 (21 runs, 2.6 to 3.9 MB each); all 441 runs keep `metrics.json`.

## Headline results

Held-out evaluation: 3 scenarios × 7 conditions × 21 eval seeds (7380 and 1001–1020), offline
backend, data generator 1.2.0 (noisy caller wording), 441 runs, 0 fallbacks, 0 controller
omissions. It was run after development was frozen and re-run in full after each code review
(see "Honest notes"). Cells are mean ± std (ddof = 1) over 21 runs. Copied from
`results/summary.md`.

| Scenario | Condition | Served rate | RED in window | Survival score | Response (min) |
|---|---|---:|---:|---:|---:|
| normal | B0 | 0.894 ± 0.125 | 0.471 ± 0.203 | 0.685 ± 0.130 | 17.0 ± 7.0 |
| normal | B0-cues | 0.865 ± 0.157 | 0.486 ± 0.206 | 0.671 ± 0.158 | 16.8 ± 5.6 |
| normal | B1 | 0.894 ± 0.128 | 0.505 ± 0.215 | 0.694 ± 0.158 | 16.1 ± 4.5 |
| normal | Full | 0.905 ± 0.118 | 0.565 ± 0.185 | 0.727 ± 0.148 | 15.0 ± 3.7 |
| surge | B0 | 0.852 ± 0.124 | 0.319 ± 0.161 | 0.585 ± 0.143 | 32.1 ± 12.4 |
| surge | B0-cues | 0.783 ± 0.171 | 0.312 ± 0.157 | 0.535 ± 0.175 | 30.5 ± 11.9 |
| surge | B1 | 0.807 ± 0.151 | 0.350 ± 0.205 | 0.571 ± 0.179 | 27.8 ± 9.1 |
| surge | Full | 0.809 ± 0.154 | 0.367 ± 0.186 | 0.580 ± 0.170 | 26.3 ± 8.1 |
| constrained | B0 | 0.772 ± 0.132 | 0.271 ± 0.114 | 0.506 ± 0.134 | 38.9 ± 11.6 |
| constrained | B0-cues | 0.714 ± 0.155 | 0.260 ± 0.141 | 0.459 ± 0.155 | 34.0 ± 10.0 |
| constrained | B1 | 0.734 ± 0.160 | 0.306 ± 0.166 | 0.502 ± 0.164 | 33.5 ± 8.7 |
| constrained | Full | 0.744 ± 0.176 | 0.352 ± 0.166 | 0.530 ± 0.171 | 30.0 ± 7.6 |

Key paired comparisons (same scenario and seed, n = 21; W/T/L = runs where the first condition is
better / equal / worse; exact two-sided sign test, ties excluded):

| Scenario | Comparison | Metric | Mean diff | W/T/L | Sign-test p |
|---|---|---|---:|---:|---:|
| surge | B0-cues vs B0 | Served rate | -0.069 | 1/9/11 | 0.0063 |
| surge | B0-cues vs B0 | Survival score | -0.049 | 3/3/15 | 0.0075 |
| constrained | B0-cues vs B0 | Served rate | -0.058 | 3/5/13 | 0.0213 |
| constrained | B0-cues vs B0 | Survival score | -0.046 | 5/4/12 | 0.1435 |
| constrained | B1 vs B0-cues | Door-to-doctor (min) | -1.846 | 16/1/4 | 0.0118 |
| constrained | Full vs B1 | Survival score | +0.028 | 15/2/4 | 0.0192 |
| constrained | Full vs B1 | RED in window (rate) | +0.046 | 13/5/3 | 0.0213 |
| constrained | Full vs B1 | Response (min) | -3.532 | 18/0/3 | 0.0015 |
| surge | Full vs B0-cues | Survival score | +0.044 | 16/2/3 | 0.0044 |
| constrained | Full vs B0-cues | Survival score | +0.071 | 18/1/2 | 0.0004 |
| constrained | Full vs B0-cues | RED in window (rate) | +0.092 | 17/3/1 | 0.0001 |
| normal | Full vs B0 | RED in window (rate) | +0.095 | 11/7/3 | 0.0574 |
| surge | Full vs B0 | RED in window (rate) | +0.048 | 11/6/4 | 0.1185 |
| surge | Full vs B0 | Served rate | -0.043 | 5/6/10 | 0.3018 |
| surge | Full vs B0 | Response (min) | -5.816 | 15/0/6 | 0.0784 |
| constrained | Full vs B0 | RED in window (rate) | +0.081 | 15/1/5 | 0.0414 |
| constrained | Full vs B0 | Served rate | -0.028 | 7/5/9 | 0.8036 |
| constrained | Full vs B0 | Response (min) | -8.879 | 18/0/3 | 0.0015 |

All metrics for all conditions are in `results/summary.csv` and `results/paired.csv` (pairs:
Full–B0, Full–B0-cues, Full–B1, B1–B0-cues, B0-cues–B0, B1–B0). The method, all paired
comparisons, the ablations and the discussion are in [`docs/evaluation.md`](docs/evaluation.md).

## LLM backend results

The same six agents, deciding with a real model (`gpt-4.1-mini` through the OpenAI Agents SDK),
on held-out seeds 1001–1005: surge and constrained × B1 and Full × 2 LLM backends = 40 runs, one
run each, paired with the offline runs on the same worlds. `llm-assist` adds one read-only
Dispatch tool with contention and responder-team hints (see "Running with a real LLM"). Means
over 5 runs; all pairs in `results_llm/llm_vs_offline.md`, method and discussion in
`docs/evaluation.md`, section 9.

| Scenario | Condition | Backend | Served | RED in window | Survival score | Response (min) |
|---|---|---|---:|---:|---:|---:|
| surge | B0 | offline | 0.857 | 0.301 | 0.560 | 33.5 |
| surge | Full | offline (rule-based) | 0.762 | 0.372 | 0.541 | 29.1 |
| surge | B1 | `llm-assist` | 0.736 | 0.289 | 0.484 | 30.6 |
| surge | Full | `llm` | 0.757 | 0.353 | 0.517 | 27.5 |
| surge | Full | `llm-assist` | 0.773 | 0.364 | 0.546 | 30.6 |
| constrained | B0 | offline | 0.787 | 0.270 | 0.512 | 41.6 |
| constrained | Full | offline (rule-based) | 0.732 | 0.361 | 0.523 | 32.8 |
| constrained | Full | `llm` | 0.600 | 0.308 | 0.428 | 34.0 |
| constrained | Full | `llm-assist` | 0.633 | 0.274 | 0.428 | 30.4 |

- **The agents really run on an LLM.** 4,701 agent calls; 99.6% decided by the model, 17 fell back
  to the policy (10-turn limit). About $12 for all 40 runs; 4 to 7 minutes per run.
- **Surge: LLM agents match the rule-based agents.** Survival score -0.024 (`llm`) and +0.005
  (`llm-assist`) against the rule-based Full.
- **Surge: negotiation tends to help the `llm-assist` agents only.** `llm-assist` Full vs B1:
  survival +0.062 (4/0/1) and RED in window +0.075 (4/1/0, sign test p = 0.125). Not significant.
  For plain `llm` the surge gain is +0.012 (2/0/3); in constrained, negotiation does not help
  either backend (-0.004 `llm`, -0.039 `llm-assist`).
- **No LLM condition beats plain B0 on survival.** On these 5 seeds B0 scores 0.560 (surge) and
  0.512 (constrained); the LLM Full runs score 0.517 / 0.546 and 0.428 / 0.428.
- **Constrained: LLM agents are worse.** Survival -0.095 (`llm`) and -0.096 (`llm-assist`) against
  the rule-based Full, lower on 3 to 4 of 5 seeds, and negotiation does not help them there.
- **LLM runs are noisy.** Re-running 5 runs on the same worlds moved single-run survival by up to
  0.21 (surge B1, seed 1003: 0.639 → 0.852), more than any LLM effect above. With 5 seeds and one
  run each, nothing here is significant at 0.05. Read these as directions, not effects.

## Honest notes

- **Second review (Nov 2026).** Five simulator bugs were fixed: hospital ranking ignored how many
  patients a unit carried, dispatch validation could exceed the 3-ambulance cap, deteriorated
  patients got a fresh 30-minute window in allocation cases, two contention cases could promise
  the same backup ambulance, and a contested scene with 2 RED patients never got a second ALS.
  Nurse utilisation now uses the engine's eligibility rule. All 441 offline runs were re-run and
  every offline number here regenerated; most moved in the third decimal, and constrained Full vs
  B1 and Full vs B0 (RED in window) became significant. The 40 LLM runs were not re-run (their
  decisions come from the pre-fix code); their metrics were recomputed from the logs
  (`scripts/recompute_metrics.py`), and only nurse utilisation changed.
- **Whole-repository audit (3 Nov 2026).** 20 issues were fixed (agent-output validation,
  BLS seats at mixed scenes, one proposal per unit per round, atomic writes, report direction of
  `incidents_reached`, and others; `docs/evaluation.md`, section 6.4). All 441 offline runs and
  the 5 affected LLM runs were re-run, and every number in this README was regenerated; offline
  numbers moved in the third decimal.
- **The first evaluation was confounded and is superseded.** A code review found that caller
  wording was a deterministic function of hidden truth: the severe phrase appeared exactly when
  the worst triage was RED. The Incident Assessment agent's keyword cues therefore recovered RED
  with 100% recall and 92% precision, an information oracle that B0 did not use. With cues
  disabled, the agents' gain over B0 vanished (reviewer's ablation, normal: Full RED in window
  0.581 → 0.450, B0 0.471). Fixes: seeded caller-wording noise (generator 1.2.0; cue recall ≈
  0.875, precision ≈ 0.864), the `b0-cues` baseline, and corrected ablation semantics. The v1
  results (378 runs) are archived outside the repository. Their headline claims (for example
  normal Full vs B0 RED in window +0.111, p = 0.0002; survival +0.050, p = 0.0074) no longer hold.
  `docs/evaluation.md`, sections 6 and 7, has the details and the old numbers.
- **Information alone hurts.** B0-cues is below B0: surge survival -0.049 (3/3/15, p = 0.0075),
  surge served -0.069 (1/9/11, p = 0.0063), constrained served -0.058 (p = 0.0213). It reaches
  scenes faster (constrained -4.848 min, p = 0.0414) but serves fewer patients.
- **Coordination and negotiation help on the same information, more under pressure.** Full vs
  B0-cues: constrained survival +0.071 (18/1/2, p = 0.0004), constrained RED in window +0.092
  (17/3/1, p = 0.0001), surge survival +0.044 (16/2/3, p = 0.0044) and surge RED in window +0.055
  (15/3/3, p = 0.0075); normal is not significant. Negotiation itself (Full vs B1, agents without
  negotiation) helps in constrained: survival +0.028 (15/2/4, p = 0.0192), RED in window +0.046
  (13/5/3, p = 0.0213); in surge and normal it is not significant.
- **Against plain B0, Full is faster; in constrained it also treats more RED patients in time.**
  Response time falls in constrained by 8.9 min (-8.879, 18/0/3, p = 0.0015). RED-in-window gains
  are +0.048 to +0.095; only constrained is significant (+0.081, 15/1/5, p = 0.0414). Served rate
  is slightly lower in surge (-0.043) and constrained (-0.028), not significant. Survival score is
  -0.005 in surge (10/2/9, p = 1.0) and +0.024 in constrained (15/0/6, p = 0.078). More RED
  patients are never treated: +0.57 per run in surge (p = 0.58) and +0.71 in constrained
  (p = 0.27), not significant. So against plain B0 the clear gains are speed and, in constrained,
  RED treated in time, not survival; the survival gains hold against B0-cues, the greedy baseline
  with the same caller-report information.
- **Why plain B0 is a strong baseline.** Urgency-first dispatch serves suspected-RED scenes first,
  so older YELLOW-only scenes wait and their patients deteriorate to RED. B0's FCFS order bounds
  every scene's wait. Deteriorated victims, B0-cues vs B0: +0.905 per run in surge (p = 0.0654) and
  +0.762 in constrained (p = 0.0574); Full vs B0: +0.667 (p = 0.0391) and +0.905 (p = 0.0490). This
  is the open design issue from the dev-seed diagnosis. One fix (D1, expected-loss ordering) was
  tried on dev seeds and rejected by the pre-registered rule.
- **Ablations.** Float staff is the one mechanism with a clear survival effect: constrained Full
  vs full-no-float survival +0.027 (12/9/0, p = 0.0005), served +0.021 (p = 0.0117). Escalation
  raises constrained RED in window (Full vs full-no-escalation +0.037, 12/7/2, p = 0.0129) but not
  survival (p = 0.17). Diversion has no significant outcome effect. In normal, Full and full-no-float give identical
  outcome metrics in all 21 runs.
- **`full-no-escalation` now means no escalation at all.** `allow_escalation` governs every
  escalation, including `RESERVE_RELEASE` counters, so this condition has no ESCALATE messages.
  Hospitals still COUNTER with float-staff conditions (staff `REQUEST`s).
- **Two kinds of results.** The 441-run offline evaluation measures the coordination protocol with
  rule-based agents inside real SDK `Agent`/`Runner` calls. The 40 LLM runs ("LLM backend
  results") measure the same agents deciding with `gpt-4.1-mini`, on 5 seeds only.
- **LLM instructions were changed after one held-out run.** The first real run (surge, Full, seed
  7380) showed the LLM agents losing badly. The instructions and tools were then fixed on dev
  seeds 1 and 2 only, frozen, and run on seeds 1001–1005; seed 7380 is excluded from the LLM
  results. Details in `docs/evaluation.md`, section 9.2.
- **Multiple comparisons.** `results/summary.md` shows 126 paired tests. With a Bonferroni
  correction (α = 0.05 / 126), only the conflict counts, constrained Full vs B0-cues door-to-doctor
  time and RED in window (p = 0.0001), and constrained B1 vs B0 response time remain significant.
  No served-rate or survival-score difference survives.
- **Caller-report assumptions.** The cue lexicon was written against the generator's own
  phrasings, and the noise rates (0.20 under-triage, 0.10 over-triage) are documented assumptions,
  not measurements. Other rates would change the value of the information.
- **Eval seeds were seen before this run**: seed 7380 during development (the control-layer
  implementer ran it with seeds 1–3 and reported a Full vs full-no-escalation gap, which prompted
  the unit-contention diagnosis), and all eval seeds by the v1 evaluation and the reviewer's
  ablation. No agent rule, B0 rule or parameter was tuned on them. Excluding 7380 leaves every
  direction unchanged; see `docs/evaluation.md`, threats to validity.
- **Not yet done** (from the review): the dashboard keeps its own KPI fallback alongside
  `evaluation.metrics.kpis_at`.
- **Synthetic data** from one schematic city layout. No real dispatch data was used.
- **Why the data is not written by an LLM.** The brief allows "LLM or similar libraries". The
  generator uses Python's seeded `random` (one stream per entity type, standard library only)
  because the evaluation compares conditions on identical worlds: the same seed must give the same
  incidents, victims, staff and caller wording on every machine and every rerun. LLM output is not
  reproducible, so an LLM-written world could differ between conditions. Caller reports are
  templated text with seeded wording noise, which keeps the language realistic and the run
  reproducible.

## Repository layout

| Path | What |
|---|---|
| `emergency_sim/domain/` | Contracts: enums, scenario specs, actions, `PublicView`, messages, agent I/O models, outcomes, log records, Protocols (`EnginePort`, `Controller`, `DecisionBackend`, `EventSink`) |
| `emergency_sim/engine/` | Deterministic discrete-event engine: state, event queue, legality rules, hospital care (beds, queue, staff, holdover), public view, invariants; `port.py` is the narrow `EnginePort` adapter handed to controllers |
| `emergency_sim/policies/` | Pure, SDK-free decision rules for the four roles and shared estimates (ETA, rankings, capacity check, utility) |
| `emergency_sim/mas/` | OpenAI Agents SDK layer: agent specs, instructions, read-only `@function_tool`s, offline `PolicyModel`, `SdkBackend` (offline and LLM) |
| `emergency_sim/control/` | B0 / B0-cues greedy controller, `AgentCoordinator` (phases A/B/C), negotiation configs, escalation cases, output validation, message bus, shared need accounting |
| `emergency_sim/evaluation/` | Runner, exact metric formulas, report (summary, paired differences, sign test) |
| `emergency_sim/cli.py` | `run`, `grid`, `report` |
| `emergency_sim/scenarios.py`, `eventlog.py` | Scenario loading (committed data or regenerated per seed); JSONL event sink and reader |
| `emergency_sim/datagen.py`, `validate.py`, `geo.py` | Phase 1: seeded synthetic data generator, validation, map and travel times |
| `dashboard/` | Streamlit app (`app.py`), pure replay functions (`replay.py`), Plotly figures (`figures.py`) |
| `data/<scenario>/` | Seed-7380 data: hospitals, stations, ambulances, staff, responders, incidents (JSON), victims and travel times (CSV), summary, SHA-256 manifest |
| `results/` | `summary.md`, `summary.csv`, `paired.csv`; `runs/<scenario>/<condition>/offline/seed-<s>_r0/` with `metrics.json` (all runs) and `events.jsonl` (seed 7380) |
| `results_llm/` | 40 real-LLM runs: `runs/<scenario>/<condition>/{llm,llm-assist}-gpt-4.1-mini/seed-<s>_r0/` with `metrics.json` and full `events.jsonl` (token usage per agent call); `llm_vs_offline.md` paired comparison |
| `scripts/` | LLM analysis: `compare_llm.py` (LLM vs offline on the same worlds), `llm_usage.py` (tokens, cost, fallbacks), `shadow_diff.py` and `replay.py` (LLM decision vs policy on the same input) |
| `tests/` | pytest suite (one test marked `slow`) |
| `docs/` | Design, plan, evaluation and system-flow diagram (see below) |
| `slides/` | Phase-1 progress deck and its build script |

## Reproducibility

- **Seeds.** Data seed 7380 is committed in `data/`. Other seeds are regenerated in memory by
  `datagen` through `scenarios.scenario_for`. Dev seeds 1–5 were the only seeds used for debugging.
  Eval seeds 7380 and 1001–1020 were fixed in the plan before any result.
- **Determinism.** The engine uses an event heap with deterministic tie-breaking, sorted iteration,
  no wall clock and no UUIDs. Offline agent calls record `latency_ms = null`. Two runs of the same
  spec give byte-identical `events.jsonl` and `metrics.json`. This is tested in
  `tests/test_end_to_end.py` and was re-checked on 26 Oct 2026 by re-running
  `run --scenario constrained --condition full --seed 7380` and comparing both files with
  `cmp` against `results/` (identical).
- **Environment.** Python 3.14.5 on macOS with the pins in `requirements.txt`
  (openai-agents 0.24.0, openai 3.37.0, pydantic 2.14.1, streamlit 1.66.1, plotly 7.1.0,
  pandas 3.1.0, numpy 2.5.4, pytest 9.1.1). Another Python version may draw different random
  data; the SHA-256 manifest in `data/` flags that.
- **No network in tests.** Tests unset `OPENAI_API_KEY`. SDK tracing is off for offline runs; it is set per run through the SDK `RunConfig`, with no process-global switch.

## Files

| File | What |
|---|---|
| `README.md` | This file |
| `docs/simulation_design.md` | Phase-1 design (architecture, agents, messages, protocol, data) plus the v2 changes |
| `docs/implementation_plan.md` | Agreed phase-2 plan: contracts, engine semantics, policies, protocol, metric formulas, work packages, honesty protocol |
| `docs/evaluation.md` | Held-out evaluation (method, results, ablations, interpretation, threats to validity), the code review and information-oracle fix, the superseded v1 results, and the dev-seed change log (fixes F1–F5, round 2) |
| `docs/system_flow.mmd` | Mermaid diagram of the implemented architecture and decision-point flow |
| `results/summary.md` | Held-out results: per-scenario tables and paired comparisons |
| `results/summary.csv`, `results/paired.csv` | All metrics per scenario and condition; all paired differences |
| `results_llm/llm_vs_offline.md` | Real-LLM results (`gpt-4.1-mini`) paired with offline runs on seeds 1001–1005 |
| `prompts.md` | Prompt log: the prompts given and the key responses, per course requirement |
| `pyproject.toml`, `requirements.txt` | Project metadata, pytest config, pinned versions |
| `data/validation_report.json` | Result of the last data validation run |
| `slides/Shubham_Bagwe_Emergency_Response_Progress.pptx` | Phase-1 progress deck (`slides/build_slides.js` builds it from `data/`) |
