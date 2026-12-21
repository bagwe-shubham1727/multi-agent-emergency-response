import Link from "next/link";
import { RunPanel } from "@/components/run-panel";
import { REPO } from "@/lib/site";

const REPLAY_ID = "surge-full-llm-assist-gpt-4.1-mini-s1004-r0";

// Every figure below is copied from results/summary.md and the README's LLM results (recorded runs).
const AGENTS = [
  { role: "Incident assessment", decides: "how urgent each call is, from the caller's words", sends: "PRIORITY_REPORT" },
  { role: "Dispatch", decides: "which unit goes where, and which hospital to ask", sends: "PROPOSE, REQUEST" },
  { role: "Hospital coordination, one per hospital", decides: "whether to take a patient, or on what terms", sends: "ACCEPT, REJECT, COUNTER" },
  { role: "Resource allocation", decides: "who wins a contested unit, bed or float doctor", sends: "COMMIT, INFORM" },
];

export default function Home() {
  return (
    <>
      <main>
        <section className="container hero" aria-labelledby="hero-head">
          <div className="hero__text">
            <h1 id="hero-head">Six agents dispatch one city&rsquo;s ambulances.</h1>
            <p className="lead">They triage calls, send units and bargain for hospital beds.</p>
            <p className="hero__alt">
              <Link href={`/runs/${REPLAY_ID}`} className="link">
                Replay a recorded GPT-4.1 mini run
              </Link>
            </p>
          </div>
          <RunPanel />
        </section>

        <section className="container section" aria-labelledby="agents-head">
          <h2 id="agents-head">Who decides what</h2>
          <div className="panels agents">
            {AGENTS.map((a) => (
              <div key={a.role} className="agents__cell">
                <h3 className="agents__role">{a.role}</h3>
                <p>{a.decides}</p>
                <p className="measured agents__sends">{a.sends}</p>
              </div>
            ))}
          </div>
          <p className="section__note">
            A deterministic engine owns the world and applies only validated actions.
          </p>
        </section>

        <section className="container section" aria-labelledby="record-head">
          <h2 id="record-head">What the record shows</h2>
          <div className="panels bento">
            <figure className="bento__lead">
              <figcaption>RED patients reached inside their window, normal day</figcaption>
              <p className="reading-was measured">
                <s>0.471</s> greedy baseline
              </p>
              <p className="reading">0.565</p>
              <p className="bento__meta">
                Agents with negotiation, mean of <span className="measured">21</span> paired worlds, better on{" "}
                <span className="measured">11</span>, worse on <span className="measured">3</span>, sign test{" "}
                <span className="measured">p = 0.057</span>
              </p>
            </figure>

            <figure className="bento__model">
              <figcaption>The model really decides</figcaption>
              <p className="reading reading--s">99.6%</p>
              <p className="bento__meta">
                of <span className="measured">4,701</span> agent calls; <span className="measured">17</span> fell
                back to the rule policy
              </p>
            </figure>

            <figure className="bento__trail">
              <figcaption>One message, as recorded</figcaption>
              <ol className="trail">
                <li>
                  <span className="measured trail__t">t 38.0</span>
                  <span className="trail__who">Incident assessment to dispatch</span>
                  <span className="measured">PRIORITY_REPORT INC-01, urgency 100</span>
                </li>
                <li>
                  <span className="measured trail__t">t 38.0</span>
                  <span className="trail__who">Its reason</span>
                  <q>70 base +25 red +2 victims = 97 clipped to 100; cues: not responding, cpr</q>
                </li>
              </ol>
            </figure>

            <figure className="bento__diff">
              <figcaption>The LLM agents do not beat the baseline</figcaption>
              <table className="diff">
                <caption className="visually-hidden">Survival score, surge, five seeds</caption>
                <tbody>
                  <tr>
                    <th scope="row">Greedy baseline</th>
                    <td className="measured">0.560</td>
                  </tr>
                  <tr className="row--minus">
                    <th scope="row">GPT-4.1 mini agents</th>
                    <td className="measured">0.517</td>
                  </tr>
                  <tr className="row--minus">
                    <th scope="row">Same, with dispatch hints</th>
                    <td className="measured">0.546</td>
                  </tr>
                </tbody>
              </table>
            </figure>

            <figure className="bento__noise">
              <figcaption>Noise is bigger than the effect</figcaption>
              <p className="reading-was measured">
                <s>0.639</s> first run
              </p>
              <p className="reading reading--s">0.852</p>
              <p className="bento__meta">the same world, run again</p>
            </figure>
          </div>
        </section>

        <section className="container section close" aria-labelledby="close-head">
          <div>
            <h2 id="close-head">Watch a run minute by minute</h2>
            <p className="lead">Every call, message and bed, replayed from its event log.</p>
          </div>
          <div className="close__actions">
            <Link href={`/runs/${REPLAY_ID}`} className="btn btn--primary">
              Open the replay
            </Link>
            <Link href="/runs" className="btn">
              All recorded runs
            </Link>
          </div>
        </section>
      </main>

      <footer className="container footer">
        <p>
          Built by Shubham Bagwe for CSYE7380 Theory &amp; Prac App AI Gen Model, taught by Prof. Subrata Das.
          Synthetic city, synthetic calls. The engine is Python; this site runs it on Vercel with Neon Postgres,
          Vercel Blob and Upstash Redis. Source and full results on <a href={REPO}>GitHub</a>.
        </p>
      </footer>
    </>
  );
}
