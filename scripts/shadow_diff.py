"""Replays each logged LLM agent_call input through the offline policy and diffs the outputs.

Usage: .venv/bin/python shadow_diff.py <events.jsonl> [--show N]
"""
import json
import sys
from collections import Counter

from emergency_sim.domain.agent_io import (
    AllocationInput,
    AssessmentInput,
    DispatchInput,
    HospitalInput,
)
from emergency_sim.policies.allocation import allocate
from emergency_sim.policies.assessment import assess
from emergency_sim.policies.dispatch import dispatch
from emergency_sim.policies.hospital import hospital
from emergency_sim.policies.params import PolicyParams

ROLES = {
    "incident_assessment": (AssessmentInput, assess),
    "dispatch": (DispatchInput, dispatch),
    "hospital_coordination": (HospitalInput, hospital),
    "resource_allocation": (AllocationInput, allocate),
}
P = PolicyParams()


def key_set(role, out):
    """Decision content that matters, without rationales."""
    if role == "dispatch":
        return {
            "orders": sorted((o["unit_id"], o["incident_id"]) for o in out.get("orders", [])),
            "contentions": sorted((c["unit_id"], tuple(c["incident_ids"])) for c in out.get("contentions", [])),
            "diversions": sorted((d["unit_id"], d["to_incident_id"]) for d in out.get("diversions", [])),
            "transports": sorted((t["unit_id"], tuple(t["hospital_ranking"][:1])) for t in out.get("transports", [])),
        }
    if role == "incident_assessment":
        return {"reports": sorted((r["incident_id"], r["urgency"], r["suspected_red"], r["als_units_needed"],
                                   r["est_patients"]) for r in out.get("reports", []))}
    if role == "hospital_coordination":
        return {"responses": sorted((r["proposal_id"], r["response"], r.get("counter_condition"))
                                    for r in out.get("responses", []))}
    return {"decisions": sorted((d["case_id"], d["chosen_option_id"]) for d in out.get("decisions", []))}


def main():
    path = sys.argv[1]
    show = int(sys.argv[sys.argv.index("--show") + 1]) if "--show" in sys.argv else 0
    totals, diffs, shown = Counter(), Counter(), Counter()
    for line in open(path):
        r = json.loads(line)
        if r.get("kind") != "agent_call":
            continue
        role = r["role"]
        in_type, policy = ROLES[role]
        pol = json.loads(policy(in_type.model_validate(r["input"]), P).model_dump_json())
        a, b = key_set(role, r["output"] or {}), key_set(role, pol)
        for section in a:
            totals[(role, section)] += 1
            if a[section] != b[section]:
                diffs[(role, section)] += 1
                if shown[(role, section)] < show:
                    shown[(role, section)] += 1
                    print(f"--- t={r['t_min']} {r['agent']} {section}")
                    print("   llm   :", a[section])
                    print("   policy:", b[section])
    print("\nsection: differing calls / calls")
    for k in sorted(totals):
        print(f"  {k[0]}.{k[1]}: {diffs[k]}/{totals[k]}")


if __name__ == "__main__":
    main()
