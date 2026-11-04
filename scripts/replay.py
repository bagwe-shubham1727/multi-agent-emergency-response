"""Replays logged agent inputs to the real LLM agents and scores agreement with the offline policy.

Dev-seed logs only. Uses the project's own make_llm_backend, so instructions,
tools and output schemas are exactly what a run would use.

Usage (from the project dir, PYTHONPATH=.):
  python replay.py <scenario> <seed> <events.jsonl> [--roles dispatch,...] [--temp 0] [--max 40] [--show 2]
"""
import argparse
import json
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from shadow_diff import ROLES, P, key_set  # noqa: E402

from emergency_sim.mas.backend import make_llm_backend  # noqa: E402
from emergency_sim.scenarios import scenario_for  # noqa: E402

_backend = None


def init(scenario, seed, temp):
    global _backend  # one backend (HTTP client, event loop) per worker process
    _backend = make_llm_backend(scenario_for(scenario, seed).hospitals, P, temperature=temp)


def one(r):
    in_type, policy = ROLES[r["role"]]
    payload = in_type.model_validate(r["input"])
    d = _backend.decide(r["agent"], payload)
    llm = json.loads(d.output.model_dump_json())
    pol = json.loads(policy(payload, P).model_dump_json())
    u = d.usage
    toks = (u.input_tokens, u.output_tokens) if u else (0, 0)
    return r, d.source, key_set(r["role"], llm), key_set(r["role"], pol), toks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario")
    ap.add_argument("seed", type=int)
    ap.add_argument("log")
    ap.add_argument("--roles", default=",".join(ROLES))
    ap.add_argument("--temp", type=float, default=None)
    ap.add_argument("--max", type=int, default=40, help="max calls per role")
    ap.add_argument("--show", type=int, default=0)
    a = ap.parse_args()

    roles = a.roles.split(",")
    records, per_role = [], Counter()
    for line in open(a.log):
        r = json.loads(line)
        if r.get("kind") == "agent_call" and r["role"] in roles and per_role[r["role"]] < a.max:
            per_role[r["role"]] += 1
            records.append(r)

    with ProcessPoolExecutor(8, initializer=init, initargs=(a.scenario, a.seed, a.temp)) as ex:
        results = list(ex.map(one, records))

    tot, diff, shown, src = Counter(), Counter(), Counter(), Counter()
    tin = tout = 0
    for r, source, llm, pol, (i, o) in results:
        src[source] += 1
        tin, tout = tin + i, tout + o
        for s in llm:
            k = f"{r['role']}.{s}"
            tot[k] += 1
            if llm[s] != pol[s]:
                diff[k] += 1
                if shown[k] < a.show:
                    shown[k] += 1
                    print(f"--- t={r['t_min']} {k}\n   llm   : {llm[s]}\n   policy: {pol[s]}")
    print(f"\nsources={dict(src)} tokens in={tin} out={tout} cost~${tin/1e6*0.4+tout/1e6*1.6:.3f}")
    for k in sorted(tot):
        print(f"  {k}: disagree {diff[k]}/{tot[k]}")


if __name__ == "__main__":
    main()
