import Link from "next/link";
import { Replay } from "@/components/replay/replay";
import { backendName, CONDITION_NAMES, fmt, type StoredRun } from "@/lib/api";
import { fetchRun } from "@/lib/server-api";

// Server component: the heading and metrics arrive in the HTML; only the replay loads on the client.
export async function RunDetail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  let r: StoredRun | null;
  try {
    r = await fetchRun(decodeURIComponent(id));
  } catch (error) {
    return <RunMissing message={`Could not load the run: ${(error as Error).message}.`} />;
  }
  if (r === null) return <RunMissing message="There is no recorded run with this id." />;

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

function RunMissing({ message }: { message: string }) {
  return (
    <div className="state state--error">
      <p>{message}</p>
      <Link href="/runs" className="btn">
        Back to all runs
      </Link>
    </div>
  );
}
