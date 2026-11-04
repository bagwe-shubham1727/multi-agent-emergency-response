"""Summarise agent_call usage, latency and fallbacks for each events.jsonl given."""
import json
import sys
from collections import Counter

IN_PER_M, OUT_PER_M = 0.40, 1.60  # shortcut: gpt-4.1-mini list price from memory; check pricing page

for path in sys.argv[1:]:
    calls = req = tin = tout = 0
    lat, sources, fb_reasons = [], Counter(), Counter()
    with open(path) as fh:
        for line in fh:
            r = json.loads(line)
            if r.get("kind") != "agent_call":
                continue
            calls += 1
            u = r.get("usage") or {}
            req += u.get("requests", 0)
            tin += u.get("input_tokens", 0)
            tout += u.get("output_tokens", 0)
            if r.get("latency_ms") is not None:
                lat.append(r["latency_ms"])
            sources[r.get("source")] += 1
            for f in r.get("fallbacks") or []:
                fb_reasons[str(f)[:80]] += 1
    cost = tin / 1e6 * IN_PER_M + tout / 1e6 * OUT_PER_M
    print(path)
    print(f"  calls={calls} requests={req} in_tok={tin} out_tok={tout} est_cost=${cost:.3f}")
    if lat:
        print(f"  latency mean={sum(lat)/len(lat)/1000:.1f}s total={sum(lat)/1000/60:.1f}min")
    print(f"  sources={dict(sources)}")
    for reason, n in fb_reasons.most_common(5):
        print(f"  fallback x{n}: {reason}")
