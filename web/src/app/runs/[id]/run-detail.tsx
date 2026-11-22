"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { use } from "react";
import { Replay } from "@/components/replay/replay";
import { ApiError, backendName, CONDITION_NAMES, fmt, getRun } from "@/lib/api";

export function RunDetail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const run = useQuery({ queryKey: ["run", id], queryFn: () => getRun(decodeURIComponent(id)) });

  if (run.isPending) return <div className="skeleton-row skeleton-row--title" aria-busy="true" />;
  if (run.isError)
    return (
      <div className="state state--error">
        <p>
          {run.error instanceof ApiError && run.error.status === 404
            ? "There is no recorded run with this id."
            : `Could not load the run: ${run.error.message}.`}
        </p>
        <Link href="/runs" className="btn">
          Back to all runs
        </Link>
      </div>
    );

  const r = run.data;
  const m = r.metrics;
  const readings: [string, string][] = [
    ["Survival score", fmt.rate(m.survival_weighted_score)],
    ["RED reached in window", fmt.rate(m.red_in_window_rate)],
    ["Patients served", fmt.rate(m.served_rate)],
    ["Mean response", fmt.min(m.response_time_mean_min)],
    ["Deteriorated", fmt.int(m.deteriorated)],
    ["Agent calls", fmt.int(m.agent_calls)],
    ["Fallbacks", fmt.int(m.fallbacks)],
    ["Conflicts", fmt.int(m.conflicts)],
  ];

  return (
    <>
      <div className="app__head">
        <p className="app__crumb">
          <Link href="/runs" className="link">
            Recorded runs
          </Link>
        </p>
        <h1 className="app__title measured-title">{r.run_id}</h1>
        <p className="app__sub">
          {r.scenario} scenario, {CONDITION_NAMES[r.condition] ?? r.condition}, decided by {backendName(r.backend)}, world
          seed <span className="measured">{r.seed}</span>
        </p>
      </div>
      <dl className="readings readings--wide panel">
        {readings.map(([label, value]) => (
          <div key={label} className="readings__cell">
            <dt>{label}</dt>
            <dd className="measured">{value}</dd>
          </div>
        ))}
      </dl>
      {r.events_url ? (
        <Replay eventsUrl={r.events_url} />
      ) : (
        <div className="state">
          <p>This run kept no event log, so it has metrics but no replay. Seed 7380 and the LLM runs have logs.</p>
          <Link href="/runs?backend=llm-assist-gpt-4.1-mini" className="btn">
            Runs with a replay
          </Link>
        </div>
      )}
    </>
  );
}
