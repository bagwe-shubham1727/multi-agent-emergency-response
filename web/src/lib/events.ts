// Parses a run's events.jsonl (written by emergency_sim's EventSink) into what the replay draws.

export type Point = { x: number; y: number };
export type Incident = Point & { incident_id: string; incident_type: string; status: string; intersection: string; reported_victims: number };
export type Unit = Point & { unit_id: string; unit_class: "ambulance" | "responder"; unit_type: string; status: string; incident_id: string | null; hospital_id: string | null };
export type Hospital = Point & { hospital_id: string; name: string; er_capacity: number; beds_free_unreserved: number; queue_length: number };
export type View = { t_min: number; incidents: Incident[]; units: Unit[]; hospitals: Hospital[] };

export type TrailEntry = { seq: number; t: number; who: string; what: string; why: string | null; tone: "person" | "world" };

export type Replay = { horizon: number; views: View[]; trail: TrailEntry[]; bounds: { x0: number; y0: number; w: number; h: number } };

type Raw = { seq: number; t_min: number; kind: string; [k: string]: unknown };
type Message = { sender: string; recipient: string; type: string; incident_id: string | null; rationale: string | null };

const WORLD_EVENTS: Record<string, string> = {
  incident_reported: "Call received",
  victim_deteriorated: "Patient deteriorated",
  patient_bedded: "Patient given a bed",
  incident_cleared: "Scene cleared",
};

export const agentName = (id: string) =>
  id.startsWith("hospital_") ? `Hospital ${id.slice(9)}` : id.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

export function parseEvents(text: string): Replay {
  const views: View[] = [];
  const trail: TrailEntry[] = [];
  let horizon = 180;
  for (const line of text.split("\n")) {
    if (!line) continue;
    const ev: unknown = JSON.parse(line);
    if (!isRaw(ev)) continue; // not an event record; skip rather than draw garbage
    if (ev.kind === "snapshot") {
      if (isView(ev.view)) views.push(ev.view);
    } else if (ev.kind === "run_start") {
      const h = (ev.scenario_data as { horizon_min?: unknown } | undefined)?.horizon_min;
      if (typeof h === "number") horizon = h;
    } else if (ev.kind === "message") {
      if (typeof ev.message !== "object" || ev.message === null) continue; // malformed line: skip, never crash
      const m = ev.message as Message;
      const to = m.recipient === "all" ? "all" : agentName(m.recipient);
      trail.push({ seq: ev.seq, t: ev.t_min, who: `${agentName(m.sender)} to ${to}`, what: `${m.type}${m.incident_id ? ` ${m.incident_id}` : ""}`, why: m.rationale, tone: "person" });
    } else if (ev.kind === "sim_event" && WORLD_EVENTS[ev.event as string]) {
      const where = (ev.incident_id as string | null) ?? (ev.hospital_id as string | null) ?? "";
      trail.push({ seq: ev.seq, t: ev.t_min, who: WORLD_EVENTS[ev.event as string], what: where, why: (ev.detail as string) || null, tone: "world" });
    }
  }
  return { horizon, views, trail, bounds: boundsOf(views) };
}

const isRaw = (ev: unknown): ev is Raw =>
  typeof ev === "object" && ev !== null && typeof (ev as Raw).kind === "string" && typeof (ev as Raw).seq === "number";

const isView = (v: unknown): v is View =>
  typeof v === "object" &&
  v !== null &&
  typeof (v as View).t_min === "number" &&
  Array.isArray((v as View).units) &&
  Array.isArray((v as View).incidents) &&
  Array.isArray((v as View).hospitals);

/** Padded bounding box of every drawn point; a loop, since spreading ~10^5 points into Math.min overflows the stack. */
function boundsOf(views: View[]): Replay["bounds"] {
  let [xMin, yMin, xMax, yMax] = [Infinity, Infinity, -Infinity, -Infinity];
  for (const v of views)
    for (const p of [...v.units, ...v.incidents, ...v.hospitals]) {
      if (p.x < xMin) xMin = p.x;
      if (p.x > xMax) xMax = p.x;
      if (p.y < yMin) yMin = p.y;
      if (p.y > yMax) yMax = p.y;
    }
  if (xMin > xMax) return { x0: 0, y0: 0, w: 1, h: 1 }; // no points: a valid, empty viewBox
  const pad = 1;
  return { x0: xMin - pad, y0: yMin - pad, w: xMax - xMin + 2 * pad, h: yMax - yMin + 2 * pad };
}

/** Last snapshot at or before t (snapshots are written in time order). */
export function viewAt(views: View[], t: number): View | undefined {
  let lo = 0;
  let hi = views.length - 1;
  let best: View | undefined;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (views[mid].t_min <= t) {
      best = views[mid];
      lo = mid + 1;
    } else hi = mid - 1;
  }
  return best;
}
