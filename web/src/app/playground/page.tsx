import type { Metadata } from "next";
import { Playground } from "./playground";

export const metadata: Metadata = { title: "Playground" };

export default function PlaygroundPage() {
  return (
    <main className="container app">
      <div className="app__head">
        <h1 className="app__title">Ask an agent again</h1>
        <p className="app__sub">
          Pick a decision from a recorded GPT-4.1 mini run. The same agent gets the exact input it saw, on your OpenAI
          key, and its answer is set beside the recorded one.
        </p>
      </div>
      <Playground />
    </main>
  );
}
