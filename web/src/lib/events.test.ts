import { describe, expect, it } from "vitest";
import { parseEvents, type View, viewAt } from "./events";

const view = (t: number, x: number, y: number): View => ({
  t_min: t,
  units: [{ unit_id: "A1", unit_class: "ambulance", unit_type: "ALS", status: "available", incident_id: null, hospital_id: null, x, y }],
  incidents: [],
  hospitals: [],
});
const line = (o: object) => JSON.stringify(o);

describe("parseEvents", () => {
  it("skips a message line without a message object instead of crashing", () => {
    const r = parseEvents([line({ seq: 0, t_min: 1, kind: "message" }), line({ seq: 1, t_min: 1, kind: "message", message: null })].join("\n"));
    expect(r.trail).toEqual([]);
  });

  it("reads horizon, snapshots and trail, and pads the bounds by one", () => {
    const text = [
      line({ seq: 0, t_min: 0, kind: "run_start", scenario_data: { horizon_min: 120 } }),
      line({ seq: 1, t_min: 0, kind: "snapshot", view: view(0, 2, 3) }),
      line({ seq: 2, t_min: 5, kind: "snapshot", view: view(5, 6, -1) }),
      line({ seq: 3, t_min: 5, kind: "message", message: { sender: "dispatch", recipient: "hospital_H1", type: "PROPOSE", incident_id: "INC-01", rationale: "closest" } }),
      line({ seq: 4, t_min: 6, kind: "sim_event", event: "incident_cleared", incident_id: "INC-01", detail: "" }),
      "",
    ].join("\n");
    const r = parseEvents(text);
    expect(r.horizon).toBe(120);
    expect(r.views).toHaveLength(2);
    expect(r.bounds).toEqual({ x0: 1, y0: -2, w: 6, h: 6 });
    expect(r.trail.map((e) => [e.who, e.what, e.why])).toEqual([
      ["Dispatch to Hospital H1", "PROPOSE INC-01", "closest"],
      ["Scene cleared", "INC-01", null],
    ]);
  });

  it("gives a valid viewBox when there are no snapshots", () => {
    expect(parseEvents(line({ seq: 0, t_min: 0, kind: "run_start" })).bounds).toEqual({ x0: 0, y0: 0, w: 1, h: 1 });
  });

  it("skips records without kind and seq, and snapshots without a view", () => {
    const r = parseEvents([line({ hello: 1 }), line({ seq: 1, t_min: 0, kind: "snapshot", view: { t_min: 0 } })].join("\n"));
    expect(r.views).toEqual([]);
    expect(r.horizon).toBe(180);
  });

  it("handles a log far larger than the call-stack limit for spread arguments", () => {
    const text = Array.from({ length: 200_000 }, (_, i) => line({ seq: i, t_min: i, kind: "snapshot", view: view(i, i % 50, 1) })).join("\n");
    expect(parseEvents(text).bounds.w).toBe(51);
  });
});

describe("viewAt", () => {
  const views = [view(0, 0, 0), view(5, 0, 0), view(10, 0, 0)];
  it("returns the last snapshot at or before t", () => {
    expect(viewAt(views, 7)?.t_min).toBe(5);
    expect(viewAt(views, 10)?.t_min).toBe(10);
    expect(viewAt(views, 99)?.t_min).toBe(10);
  });
  it("returns undefined before the first snapshot or with none", () => {
    expect(viewAt(views, -1)).toBeUndefined();
    expect(viewAt([], 3)).toBeUndefined();
  });
});
