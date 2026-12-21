import type { Metadata } from "next";
import { Suspense } from "react";
import { RunDetail } from "./run-detail";

export async function generateMetadata({ params }: PageProps<"/runs/[id]">): Promise<Metadata> {
  return { title: decodeURIComponent((await params).id) };
}

export default function RunPage({ params }: PageProps<"/runs/[id]">) {
  return (
    <main className="container app">
      <Suspense fallback={<div className="skeleton-row skeleton-row--title" aria-busy="true" />}>
        <RunDetail params={params} />
      </Suspense>
    </main>
  );
}
