"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, backendName, CONDITION_NAMES, catalogueQuery, type Decision, decide, listCalls, listRuns } from "@/lib/api";
import { agentName } from "@/lib/events";

const DEFAULT_RUN = "surge-full-llm-assist-gpt-4.1-mini-s1004-r0";

export function Playground() {
  const [runId, setRunId] = useState(DEFAULT_RUN);
  const [seq, setSeq] = useState<number | null>(null);
  const [picked, setModel] = useState<string | null>(null);
  const models = useQuery(catalogueQuery).data?.models ?? [];
  const model = picked ?? models[0] ?? "";
  const [key, setKey] = useState("");

  const runs = useQuery({
    queryKey: ["runs", {}],
    queryFn: () => listRuns({}),
    select: (rows) => rows.filter((r) => r.backend.startsWith("llm") && r.events_url),
  });
  const calls = useQuery({ queryKey: ["calls", runId], queryFn: () => listCalls(runId) });
  const chosen = seq ?? calls.data?.[0]?.seq ?? null;
  const ask = useMutation<Decision, Error>({ mutationFn: () => decide({ run_id: runId, seq: chosen as number, model }, key) });

  return (
    <div className="play">
      <form
        className="panel play__form"
        onSubmit={(e) => {
          e.preventDefault();
          if (chosen != null) ask.mutate();
        }}
      >
        <label className="field">
          <span>Recorded run</span>
          <select
            value={runId}
            onChange={(e) => {
              setRunId(e.target.value);
              setSeq(null);
              ask.reset();
            }}
          >
            {(runs.data ?? [{ run_id: DEFAULT_RUN, scenario: "surge", condition: "full", backend: "llm-assist-gpt-4.1-mini", seed: 1004 }]).map((r) => (
              <option key={r.run_id} value={r.run_id}>
                {r.scenario}, {CONDITION_NAMES[r.condition] ?? r.condition}, {backendName(r.backend)}, seed {r.seed}
              </option>
            ))}
          </select>
        </label>

        <label className="field">
          <span>Decision</span>
          <select
            value={chosen ?? ""}
            disabled={!calls.data}
            onChange={(e) => {
              setSeq(Number(e.target.value));
              ask.reset();
            }}
          >
            {calls.isPending && <option>Loading the run&rsquo;s decisions</option>}
            {calls.data?.map((c) => (
              <option key={c.seq} value={c.seq}>
                minute {c.t_min.toFixed(1)}, {agentName(c.agent)}, on {c.triggers.join(" and ").replace(/_/g, " ")}
              </option>
            ))}
          </select>
        </label>
        {calls.isError && <p className="field__error">Could not load this run&rsquo;s decisions: {calls.error.message}.</p>}

        <div className="play__row">
          <label className="field play__key">
            <span>Your OpenAI API key</span>
            <input
              type="password"
              autoComplete="off"
              spellCheck={false}
              placeholder="sk-..."
              required
              value={key}
              onChange={(e) => setKey(e.target.value.trim())}
            />
          </label>
          <label className="field">
            <span>Model</span>
            <select value={model} onChange={(e) => setModel(e.target.value)}>
              {models.map((m) => (
                <option key={m}>{m}</option>
              ))}
            </select>
          </label>
          <button type="submit" className="btn btn--primary" disabled={ask.isPending || chosen == null || !key || !model}>
            {ask.isPending ? "Asking" : "Ask the agent"}
          </button>
        </div>
        <p className="play__note">
          The key stays in this tab, goes to this site&rsquo;s API for this one request and on to OpenAI. It is never
          stored or logged. One call costs well under a cent on gpt-4.1-mini.
        </p>
      </form>

      {ask.isPending && <div className="panel state" aria-busy="true"><p className="state__msg">The agent is thinking and calling its tools, usually 2 to 10 seconds.</p></div>}
      {ask.isError && (
        <div className="panel state state--error" role="alert">
          <p>{ask.error instanceof ApiError && ask.error.status === 429 ? `${ask.error.message}. Wait a minute and try again.` : ask.error.message}</p>
        </div>
      )}
      {ask.isSuccess && <Compare d={ask.data} />}
      {ask.isIdle && (
        <div className="panel state">
          <p className="state__msg">Choose a decision, paste a key and ask. Both answers appear here, line by line.</p>
        </div>
      )}
    </div>
  );
}

function Compare({ d }: { d: Decision }) {
  const rec = JSON.stringify(d.recorded.output, null, 2).split("\n");
  const yours = JSON.stringify(d.yours.output, null, 2).split("\n");
  const inRec = new Set(rec);
  const inYours = new Set(yours);
  const meta = (a: Decision["yours"]) =>
    [
      `${a.tool_calls.length} tool calls`,
      a.usage ? `${a.usage.input_tokens ?? 0} in, ${a.usage.output_tokens ?? 0} out tokens` : null,
      a.latency_ms != null ? `${(a.latency_ms / 1000).toFixed(1)} s` : null,
    ].filter(Boolean).join(", ");

  return (
    <section className="panels compare" aria-label="Recorded answer and your answer">
      <p className="compare__key">
        Lines marked <span className="measured">−</span> appear only in the recorded answer, lines marked{" "}
        <span className="measured">+</span> only in yours.
      </p>
      <div className="compare__col">
        <h2 className="panel__title">Recorded, {backendName(d.recorded.backend)}</h2>
        <p className="measured compare__meta">{meta(d.recorded)}</p>
        <pre className="code">
          {rec.map((line, i) => (
            <span key={i} className={inYours.has(line) ? undefined : "row--minus"}>
              <span className="diff-mark">{inYours.has(line) ? " " : "−"}</span>
              {line}
              {"\n"}
            </span>
          ))}
        </pre>
      </div>
      <div className="compare__col">
        <h2 className="panel__title">Yours, {d.model}</h2>
        <p className="measured compare__meta">{meta(d.yours)}</p>
        <pre className="code">
          {yours.map((line, i) => (
            <span key={i} className={inRec.has(line) ? undefined : "row--plus"}>
              <span className="diff-mark">{inRec.has(line) ? " " : "+"}</span>
              {line}
              {"\n"}
            </span>
          ))}
        </pre>
      </div>
      <details className="compare__input">
        <summary>What the agent saw at minute {d.t_min.toFixed(1)}</summary>
        <pre className="code">{JSON.stringify(d.input, null, 2)}</pre>
      </details>
    </section>
  );
}
