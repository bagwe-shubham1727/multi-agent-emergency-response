"""Paired comparison of LLM runs with offline runs on the same worlds (scenario, seed).

Usage (from the project root):
    PYTHONPATH=. .venv/bin/python scripts/compare_llm.py results results_llm 1001 1002 1003 1004 1005

Prints, per scenario, the mean of each metric per (condition, backend) and the paired
differences with W/T/L and the exact sign test. Better/worse and the sign test come from
``emergency_sim.evaluation.report``, so these tables use the same rules as ``summary.md``.
"""

import json
import statistics
import sys
from pathlib import Path

from emergency_sim.evaluation.report import HIGHER_IS_BETTER, sign_test_p

SCENARIOS = ("surge", "constrained")
CONDITIONS = ("b0", "b0-cues", "b1", "full")
OUTCOMES = ("served_rate", "red_in_window_rate", "survival_weighted_score",
            "unserved_critical", "response_time_mean_min")
COLUMNS = (*OUTCOMES, "conflicts", "messages_total", "fallbacks", "agent_calls")
TIE = 1e-12  # same tolerance as report.paired_differences


def load(root: Path, scenario: str, condition: str, label: str, seed: str) -> dict | None:
    """Returns one run's metrics, or None if the run (repeat 0) does not exist."""
    path = root / "runs" / scenario / condition / label / f"seed-{seed}_r0" / "metrics.json"
    return json.loads(path.read_text())["metrics"] if path.exists() else None


def fmt(value: float) -> str:
    """Three decimals for rates, one for larger numbers."""
    return f"{value:.3f}" if abs(value) < 10 else f"{value:.1f}"


def main() -> None:
    off_root, llm_root, *seeds = sys.argv[1:]
    off_root, llm_root = Path(off_root), Path(llm_root)
    llm_labels = sorted({p.name for p in llm_root.glob("runs/*/*/*")})
    for scenario in SCENARIOS:
        cells = {}
        for condition in CONDITIONS:
            for root, label in [(off_root, "offline"), *((llm_root, lab) for lab in llm_labels)]:
                runs = {s: load(root, scenario, condition, label, s) for s in seeds}
                if all(runs.values()):  # only complete cells, so every pair has n = len(seeds)
                    cells[(condition, label)] = runs
        print(f"\n## {scenario} (seeds {', '.join(seeds)}; n = {len(seeds)})")
        print("| condition | backend | " + " | ".join(COLUMNS) + " |")
        for (condition, label), runs in cells.items():
            means = [[r[m] for r in runs.values() if r[m] is not None] for m in COLUMNS]
            print(f"| {condition} | {label} | "
                  + " | ".join(fmt(statistics.mean(v)) if v else "-" for v in means) + " |")
        pairs = [(("full", lab), ("full", "offline")) for lab in llm_labels]
        pairs += [(("full", lab), (b0, "offline")) for lab in llm_labels for b0 in ("b0", "b0-cues")]
        pairs += [(("full", lab), ("b1", lab)) for lab in llm_labels]
        print("\n| treatment | baseline | metric | mean diff | W/T/L | sign-test p |")
        for treat, base in pairs:
            if treat not in cells or base not in cells:
                continue
            for metric in OUTCOMES:
                # Runs where a metric is undefined (None) are skipped for that metric.
                diffs = [cells[treat][s][metric] - cells[base][s][metric] for s in seeds
                         if cells[treat][s][metric] is not None and cells[base][s][metric] is not None]
                if not diffs:  # undefined in every pair, e.g. no RED patient on any seed
                    continue
                sign = 1 if metric in HIGHER_IS_BETTER else -1
                wins = sum(d * sign > TIE for d in diffs)
                losses = sum(d * sign < -TIE for d in diffs)
                print(f"| {treat[0]}/{treat[1]} | {base[0]}/{base[1]} | {metric} | "
                      f"{statistics.mean(diffs):+.3f} | {wins}/{len(diffs) - wins - losses}/{losses} | "
                      f"{sign_test_p(wins, losses):.4f} |")


if __name__ == "__main__":
    main()
