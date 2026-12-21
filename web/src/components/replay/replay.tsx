"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo } from "react";
import { type Hospital, parseEvents, type Replay as ReplayData, type View, viewAt } from "@/lib/events";
import { usePlayback } from "./store";

const TICK_MS = 125; // one simulated minute per four ticks at 1x: 180 minutes in 90 s

export function Replay({ eventsUrl }: { eventsUrl: string }) {
  const replay = useQuery({
    queryKey: ["events", eventsUrl],
    queryFn: async () => {
      const res = await fetch(eventsUrl, { signal: AbortSignal.timeout(30_000) }); // logs run to ~4 MB
      if (!res.ok) throw new Error(`event log returned ${res.status}`);
      return parseEvents(await res.text());
    },
  });

  if (replay.isPending)
    return (
      <div className="panel replay replay--loading" aria-busy="true">
        <p className="state__msg">Loading the event log, about 4 MB before compression.</p>
      </div>
    );
  if (replay.isError)
    return (
      <div className="panel state state--error">
        <p>Could not load the event log: {replay.error.message}.</p>
        <button type="button" className="btn" onClick={() => replay.refetch()}>
          Try again
        </button>
      </div>
    );
  return <Player data={replay.data} />;
}

function Player({ data }: { data: ReplayData }) {
  const { t, playing, speed, setT, setPlaying, setSpeed } = usePlayback();

  useEffect(() => {
    setT(0);
    setPlaying(false);
  }, [data, setT, setPlaying]);

  useEffect(() => {
    if (!playing) return;
    const id = window.setInterval(() => {
      const next = usePlayback.getState().t + 0.25 * speed;
      if (next >= data.horizon) {
        setT(data.horizon);
        setPlaying(false);
      } else setT(next);
    }, TICK_MS);
    return () => window.clearInterval(id);
  }, [playing, speed, data.horizon, setT, setPlaying]);

  const view = viewAt(data.views, t);
  const trail = useMemo(() => {
    const upTo = data.trail.filter((e) => e.t <= t);
    return upTo.slice(-12).reverse();
  }, [data.trail, t]);

  return (
    <div className="panels replay">
      <div className="replay__controls">
        <button
          type="button"
          className="btn btn--primary"
          aria-pressed={playing}
          onClick={() => {
            if (t >= data.horizon) setT(0);
            setPlaying(!playing);
          }}
        >
          {playing ? "Pause" : t >= data.horizon ? "Replay" : "Play"}
        </button>
        <label className="replay__scrub">
          <span className="visually-hidden">Simulated minute</span>
          <input
            type="range"
            min={0}
            max={data.horizon}
            step={1}
            value={Math.floor(t)}
            aria-valuetext={`minute ${Math.floor(t)} of ${data.horizon}`}
            onChange={(e) => {
              setPlaying(false);
              setT(Number(e.target.value));
            }}
          />
        </label>
        {/* Not a live region: it changes up to 8 times a second during playback. The slider carries the value. */}
        <span className="measured replay__clock">
          t {Math.floor(t).toString().padStart(3, "0")} / {data.horizon} min
        </span>
        <div className="segmented" role="group" aria-label="Speed">
          {([1, 4] as const).map((s) => (
            <button key={s} type="button" className="segmented__btn" aria-pressed={speed === s} onClick={() => setSpeed(s)}>
              {s}x
            </button>
          ))}
        </div>
      </div>
      <div className="replay__body">
        {view ? <CityMap view={view} bounds={data.bounds} /> : <div className="replay__map" />}
        <section className="replay__trail" aria-label="Decisions and events so far">
          <h2 className="panel__title">Trail</h2>
          {trail.length === 0 ? (
            <p className="state__msg">Nothing has happened yet. Press play.</p>
          ) : (
            <ol className="trail">
              {trail.map((e) => (
                <li key={e.seq} className={e.tone === "person" ? "trail--person" : undefined}>
                  <span className="trail__t">t {e.t.toFixed(1)}</span>
                  <span className="trail__who">{e.who}</span>
                  <span className="measured">{e.what}</span>
                  {e.why && <q className="trail__why">{e.why}</q>}
                </li>
              ))}
            </ol>
          )}
        </section>
      </div>
    </div>
  );
}

function CityMap({ view, bounds }: { view: View; bounds: ReplayData["bounds"] }) {
  const hospitals = new Map<string, Hospital>(view.hospitals.map((h) => [h.hospital_id, h]));
  const incidents = new Map(view.incidents.map((i) => [i.incident_id, i]));
  const open = view.incidents.filter((i) => i.status === "open").length;
  const moving = view.units.filter((u) => u.status !== "available").length;
  return (
    <figure className="replay__map">
      <svg
        viewBox={`${bounds.x0} ${bounds.y0} ${bounds.w} ${bounds.h}`}
        role="img"
        aria-label={`Minute ${Math.floor(view.t_min)}: ${open} open incidents, ${moving} of ${view.units.length} units busy`}
      >
        {view.units.map((u) => {
          const target =
            u.status === "en_route_scene" && u.incident_id
              ? incidents.get(u.incident_id)
              : u.status === "transporting" && u.hospital_id
                ? hospitals.get(u.hospital_id)
                : undefined;
          return target ? <line key={`l-${u.unit_id}`} className="map__route" x1={u.x} y1={u.y} x2={target.x} y2={target.y} /> : null;
        })}
        {view.hospitals.map((h) => (
          <g key={h.hospital_id} className="map__hospital">
            <rect x={h.x - 0.45} y={h.y - 0.45} width={0.9} height={0.9} />
            <text x={h.x + 0.7} y={h.y + 0.25}>
              {h.hospital_id} {h.beds_free_unreserved} free
            </text>
          </g>
        ))}
        {view.incidents.map((i) => (
          <circle key={i.incident_id} className={`map__incident map__incident--${i.status}`} cx={i.x} cy={i.y} r={0.42} />
        ))}
        {view.units.map((u) => (
          <circle
            key={u.unit_id}
            className={`map__unit map__unit--${u.unit_class}${u.status === "available" ? " is-idle" : ""}`}
            cx={u.x}
            cy={u.y}
            r={0.22}
          />
        ))}
      </svg>
      <figcaption className="map__legend">
        <span className="legend legend--incident">open incident</span>
        <span className="legend legend--cleared">cleared</span>
        <span className="legend legend--unit">ambulance, busy</span>
        <span className="legend legend--responder">responder, busy</span>
        <span className="legend legend--idle">idle unit</span>
        <span className="legend legend--route">route to scene or hospital</span>
        <span className="legend legend--hospital">hospital, free beds</span>
      </figcaption>
    </figure>
  );
}
