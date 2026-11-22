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
    const ev = JSON.parse(line) as Raw;
    if (ev.kind === "snapshot") views.push(ev.view as View);
    else if (ev.kind === "run_start") horizon = (ev.scenario_data as { horizon_min: number }).horizon_min;
    else if (ev.kind === "message") {
      const m = ev.message as Message;
      const to = m.recipient === "all" ? "all" : agentName(m.recipient);
      trail.push({ seq: ev.seq, t: ev.t_min, who: `${agentName(m.sender)} to ${to}`, what: `${m.type}${m.incident_id ? ` ${m.incident_id}` : ""}`, why: m.rationale, tone: "person" });
    } else if (ev.kind === "sim_event" && WORLD_EVENTS[ev.event as string]) {
      const where = (ev.incident_id as string | null) ?? (ev.hospital_id as string | null) ?? "";
      trail.push({ seq: ev.seq, t: ev.t_min, who: WORLD_EVENTS[ev.event as string], what: where, why: (ev.detail as string) || null, tone: "world" });
    }
  }
  const pts = views.flatMap((v) => [...v.units, ...v.incidents, ...v.hospitals]);
  const xs = pts.map((p) => p.x);
  const ys = pts.map((p) => p.y);
  const pad = 1;
  const x0 = Math.min(...xs) - pad;
  const y0 = Math.min(...ys) - pad;
  return { horizon, views, trail, bounds: { x0, y0, w: Math.max(...xs) + pad - x0, h: Math.max(...ys) + pad - y0 } };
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
