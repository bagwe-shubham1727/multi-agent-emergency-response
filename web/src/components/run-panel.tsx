"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, CONDITION_NAMES, catalogueQuery, fmt, type LiveRun, SCENARIO_NAMES, startRun } from "@/lib/api";

type Result = LiveRun & { elapsedMs: number };

export function RunPanel() {
  const [scenario, setScenario] = useState("surge");
  const [condition, setCondition] = useState("full");
  const [seed, setSeed] = useState(7380);
  const catalogue = useQuery(catalogueQuery);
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
        <span className="chip chip--accent">rule policy, live</span>
      </div>

      <fieldset className="run-panel__field">
        <legend>Scenario</legend>
        <div className="segmented">
          {catalogue.data?.scenarios.map((id) => (
            <label key={id} className="segmented__opt">
              <input type="radio" name="scenario" value={id} checked={scenario === id} onChange={() => setScenario(id)} />
              <span>{SCENARIO_NAMES[id] ?? id}</span>
            </label>
          ))}
        </div>
      </fieldset>

      <div className="run-panel__row">
        <label className="field">
          <span>Condition</span>
          <select value={condition} onChange={(e) => setCondition(e.target.value)}>
            {catalogue.data?.conditions.map((c) => (
              <option key={c} value={c}>
                {CONDITION_NAMES[c] ?? c}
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
        <button type="submit" className="btn btn--primary" disabled={run.isPending || !catalogue.data}>
          {run.isPending ? "Running" : "Run"}
        </button>
      </div>

      {/* Not a live region: the status line below announces each run once. */}
      <dl className="readings">
        {readings.map(([label, value]) => (
          <div key={label} className="readings__cell">
            <dt>{label}</dt>
            <dd className={`measured${run.isPending ? " is-pending" : ""}`}>{run.isSuccess ? value : "-"}</dd>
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
        {run.isIdle && catalogue.isError && "Could not load the scenario list. Reload the page to try again."}
        {run.isIdle && !catalogue.isError && "Same seed, same world: compare conditions on identical calls."}
      </p>
    </form>
  );
}

function RunError({ error }: { error: Error }) {
  // The read limit and the new-run limit both answer 429; the server's text says which one was hit.
  if (error instanceof ApiError && error.status === 429)
    return <>Rate limited ({error.message}). Wait a minute, or rerun a seed you already ran.</>;
  return <>The run failed: {error.message}. Try again.</>;
}
