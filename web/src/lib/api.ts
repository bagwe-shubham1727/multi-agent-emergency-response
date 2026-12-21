// Typed client for the FastAPI service (server/main.py); same origin on Vercel, proxied in dev.

export type Metrics = {
  incidents: number;
  incidents_reached: number;
  response_time_mean_min: number | null;
  red_response_mean_min: number | null;
  patients_total: number;
  victims_served: number;
  served_rate: number | null;
  red_total: number;
  red_in_window: number;
  red_in_window_rate: number | null;
  unserved_critical: number;
  deteriorated: number;
  survival_weighted_score: number | null;
  door_to_doctor_mean_min: number | null;
  ambulance_utilisation: number | null;
  conflicts: number;
  messages_total: number;
  agent_calls: number;
  fallbacks: number;
  diversions: number;
  [key: string]: unknown;
};

export type StoredRun = {
  run_id: string;
  scenario: string;
  condition: string;
  backend: string;
  seed: number;
  repeat: number;
  source: "recorded" | "live";
  metrics: Metrics;
  events_url: string | null;
  created_at: string;
};

export type LiveRun = { run_id: string; scenario: string; condition: string; seed: number; metrics: Metrics };

/** Served by /api/scenarios: the single source for what the API accepts. */
export type Catalogue = { scenarios: string[]; conditions: string[]; models: string[] };

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** A hung API must end in the page's error state, not an endless spinner. */
export const API_TIMEOUT_MS = 10_000;

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { signal: AbortSignal.timeout(API_TIMEOUT_MS), ...init });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {}
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

export const getCatalogue = () => api<Catalogue>("/api/scenarios");
export const catalogueQuery = { queryKey: ["catalogue"], queryFn: getCatalogue };

/** Recorded runs only: visitors' live runs share the table and must not crowd them out of the page. */
export function listRuns(filters: { scenario?: string; condition?: string; backend?: string }) {
  const qs = new URLSearchParams({ limit: "500", source: "recorded" });
  for (const [k, v] of Object.entries(filters)) if (v) qs.set(k, v);
  return api<StoredRun[]>(`/api/runs?${qs}`);
}

export const startRun = (body: { scenario: string; condition: string; seed: number }) =>
  api<LiveRun>("/api/runs", {
    signal: AbortSignal.timeout(30_000), // a cold start plus a ~2 s run
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });

// Short, human names for the codes the simulator uses (display only; the codes come from the API).
export const SCENARIO_NAMES: Record<string, string> = { normal: "Normal day", surge: "Surge", constrained: "Constrained" };

export const CONDITION_NAMES: Record<string, string> = {
  b0: "Baseline, no agents",
  "b0-cues": "Baseline with call cues",
  b1: "Agents, no negotiation",
  full: "Agents with negotiation",
  "full-no-float": "Full, no float staff",
  "full-no-diversion": "Full, no diversion",
  "full-no-escalation": "Full, no escalation",
};

export function backendName(label: string): string {
  if (label === "offline") return "Rule policy";
  if (label.startsWith("llm-assist-")) return `${label.slice(11)}, assisted`;
  if (label.startsWith("llm-")) return label.slice(4);
  return label;
}

export const fmt = {
  rate: (v: number | null | undefined) => (v == null ? "n/a" : v.toFixed(3)),
  min: (v: number | null | undefined) => (v == null ? "n/a" : `${v.toFixed(1)} min`),
  int: (v: number | null | undefined) => (v == null ? "n/a" : String(v)),
};

export type CallSummary = { seq: number; t_min: number; agent: string; triggers: string[]; source: string };
type Answer = { output: Record<string, unknown>; tool_calls: unknown[]; usage: { input_tokens?: number; output_tokens?: number } | null; latency_ms: number | null };
export type Decision = CallSummary & { model: string; input: unknown; recorded: Answer & { backend: string }; yours: Answer };

export const listCalls = (runId: string) => api<CallSummary[]>(`/api/playground/runs/${encodeURIComponent(runId)}/calls`);

export const decide = (body: { run_id: string; seq: number; model: string }, key: string) =>
  api<Decision>("/api/playground/decide", {
    // The server allows 20 s per OpenAI request over up to 10 turns; never abort before it gives up.
    signal: AbortSignal.timeout(210_000),
    method: "POST",
    headers: { "content-type": "application/json", "x-openai-key": key },
    body: JSON.stringify(body),
  });
