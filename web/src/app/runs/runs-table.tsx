"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { backendName, CONDITION_NAMES, catalogueQuery, fmt, listRuns, SCENARIO_NAMES } from "@/lib/api";

// Recorded backends are a fact of the committed results, not something the API accepts, so they stay here.
const BACKENDS = ["offline", "llm-gpt-4.1-mini", "llm-assist-gpt-4.1-mini"];

const COLUMNS = ["Run", "Condition", "Decided by", "Survival", "RED in window", "Response", "Replay"];

export function RunsTable() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const filters = {
    scenario: params.get("scenario") ?? undefined,
    condition: params.get("condition") ?? undefined,
    backend: params.get("backend") ?? undefined,
  };
  const runs = useQuery({ queryKey: ["runs", filters], queryFn: () => listRuns(filters) });
  const catalogue = useQuery(catalogueQuery).data;
  const filterDefs = [
    { key: "scenario", label: "Scenario", options: catalogue?.scenarios ?? [], name: (o: string) => SCENARIO_NAMES[o] ?? o },
    { key: "condition", label: "Condition", options: catalogue?.conditions ?? [], name: (o: string) => CONDITION_NAMES[o] ?? o },
    { key: "backend", label: "Decided by", options: BACKENDS, name: backendName },
  ] as const;

  function setFilter(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    router.replace(`${pathname}${next.size ? `?${next}` : ""}`, { scroll: false });
  }

  return (
    <>
      <div className="filters" role="group" aria-label="Filter runs">
        {filterDefs.map((f) => (
          <label key={f.key} className="field">
            <span>{f.label}</span>
            <select value={filters[f.key] ?? ""} onChange={(e) => setFilter(f.key, e.target.value)}>
              <option value="">All</option>
              {f.options.map((o) => (
                <option key={o} value={o}>
                  {f.name(o)}
                </option>
              ))}
            </select>
          </label>
        ))}
        <p className="filters__count" role="status">
          {runs.data ? `${runs.data.length} runs` : ""}
        </p>
      </div>

      {runs.isPending && <RunsTableSkeleton bare />}
      {runs.isError && (
        <div className="state state--error">
          <p>Could not load the runs: {runs.error.message}.</p>
          <button type="button" className="btn" onClick={() => runs.refetch()}>
            Try again
          </button>
        </div>
      )}
      {runs.data?.length === 0 && (
        <div className="state">
          <p>No recorded run matches these filters. LLM runs exist only for surge and constrained.</p>
          <button type="button" className="btn" onClick={() => router.replace(pathname)}>
            Clear filters
          </button>
        </div>
      )}
      {!!runs.data?.length && (
        <div className="table-wrap">
          <table className="table runs-table">
            <thead>
              <tr>
                {COLUMNS.map((c, i) => (
                  <th key={c} scope="col" className={i >= 3 && i <= 5 ? "num" : undefined}>
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {runs.data.map((r) => (
                <tr key={r.run_id}>
                  <td>
                    <Link href={`/runs/${r.run_id}`} className="measured table__id">
                      {r.run_id}
                    </Link>
                  </td>
                  <td>{CONDITION_NAMES[r.condition] ?? r.condition}</td>
                  <td>{backendName(r.backend)}</td>
                  <td className="measured num">{fmt.rate(r.metrics.survival_weighted_score)}</td>
                  <td className="measured num">{fmt.rate(r.metrics.red_in_window_rate)}</td>
                  <td className="measured num">{fmt.min(r.metrics.response_time_mean_min)}</td>
                  <td>{r.events_url ? <span className="chip chip--accent">log</span> : null}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

export function RunsTableSkeleton({ bare = false }: { bare?: boolean }) {
  return (
    <div className="table-wrap" aria-busy="true" aria-label="Loading runs">
      {!bare && <div className="filters filters--ghost" />}
      {Array.from({ length: 8 }, (_, i) => (
        <div key={i} className="skeleton-row" />
      ))}
    </div>
  );
}
