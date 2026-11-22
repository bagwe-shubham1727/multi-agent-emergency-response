import type { Metadata } from "next";
import { Suspense } from "react";
import { RunsTable, RunsTableSkeleton } from "./runs-table";

export const metadata: Metadata = { title: "Recorded runs" };

export default function RunsPage() {
  return (
    <main className="container app">
      <div className="app__head">
        <h1 className="app__title">Recorded runs</h1>
        <p className="app__sub">
          The evaluation grid: 441 rule-policy runs and 40 GPT-4.1 mini runs. Runs with an event log can be replayed.
        </p>
      </div>
      <Suspense fallback={<RunsTableSkeleton />}>
        <RunsTable />
      </Suspense>
    </main>
  );
}
