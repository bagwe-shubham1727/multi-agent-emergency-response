"use client";

import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, CONDITION_NAMES, fmt, type LiveRun, startRun } from "@/lib/api";

const SCENARIOS = [
  { id: "normal", name: "Normal day" },
  { id: "surge", name: "Surge" },
  { id: "constrained", name: "Constrained" },
];
const CONDITIONS = Object.keys(CONDITION_NAMES);

type Result = LiveRun & { elapsedMs: number };

export function RunPanel() {
  const [scenario, setScenario] = useState("surge");
  const [condition, setCondition] = useState("full");
  const [seed, setSeed] = useState(7380);
  const run = useMutation<Result, Error>({
    mutationFn: async () => {
      const t0 = performance.now();
      const res = await startRun({ scenario, condition, seed });
      return { ...res, elapsedMs: performance.now() - t0 };
    },
  });
  const m = run.data?.metrics;
  const readings: [string, string][] = [
    ["Survival score", fmt.rate(m?.survival_weighted_score)],
    ["RED reached in window", fmt.rate(m?.red_in_window_rate)],
    ["Patients served", fmt.rate(m?.served_rate)],
    ["Mean response", fmt.min(m?.response_time_mean_min)],
    ["Deteriorated", fmt.int(m?.deteriorated)],
    ["Conflicts negotiated", fmt.int(m?.conflicts)],
  ];

  return (
    <form
      className="panel run-panel"
      aria-label="Start a simulation run"
      onSubmit={(e) => {
        e.preventDefault();
        run.mutate();
      }}
    >
      <div className="panel__head">
        <h2 className="panel__title">Run the city for 180 minutes</h2>
        <span className="chip chip--cool">rule policy, live</span>
      </div>

      <fieldset className="run-panel__field">
        <legend>Scenario</legend>
        <div className="segmented">
          {SCENARIOS.map((s) => (
            <label key={s.id} className="segmented__opt">
              <input
                type="radio"
                name="scenario"
                value={s.id}
                checked={scenario === s.id}
                onChange={() => setScenario(s.id)}
              />
              <span>{s.name}</span>
            </label>
          ))}
        </div>
      </fieldset>

      <div className="run-panel__row">
        <label className="field">
          <span>Condition</span>
          <select value={condition} onChange={(e) => setCondition(e.target.value)}>
            {CONDITIONS.map((c) => (
              <option key={c} value={c}>
                {CONDITION_NAMES[c]}
              </option>
            ))}
          </select>
        </label>
        <label className="field field--seed">
          <span>World seed</span>
          <input
            type="number"
            min={1}
            max={999999}
            required
            value={seed}
            onChange={(e) => setSeed(Number(e.target.value))}
          />
        </label>
        <button type="submit" className="btn btn--primary" disabled={run.isPending}>
          {run.isPending ? "Running" : "Run"}
        </button>
      </div>

      <dl className="readings" aria-live="polite" aria-busy={run.isPending}>
        {readings.map(([label, value]) => (
          <div key={label} className="readings__cell">
            <dt>{label}</dt>
            <dd className={`measured${run.isPending ? " is-pending" : ""}`}>{run.isSuccess ? value : "–"}</dd>
          </div>
        ))}
      </dl>

      <p className="run-panel__foot" role="status">
        {run.isPending && "Simulating 180 minutes of calls, about 2 seconds."}
        {run.isError && <RunError error={run.error} />}
        {run.isSuccess && run.data && (
          <>
            <span className="measured">{run.data.run_id}</span> in{" "}
            <span className="measured">{(run.data.elapsedMs / 1000).toFixed(2)} s</span>
          </>
        )}
        {run.isIdle && "Same seed, same world: compare conditions on identical calls."}
      </p>
    </form>
  );
}

function RunError({ error }: { error: Error }) {
  if (error instanceof ApiError && error.status === 429)
    return <>Ten new runs a minute per visitor. Wait a minute, or rerun a seed you already ran.</>;
  return <>The run failed: {error.message}. Try again.</>;
}
