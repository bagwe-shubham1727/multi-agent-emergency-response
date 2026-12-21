"""Recomputes metrics.json (and the log's run_end record) from kept event logs, without rerunning.

Used after a metric-definition fix for runs that are costly to repeat (the LLM runs): the agents'
decisions stay as recorded; only the metrics derived from them are recomputed with current code.

Usage (from the project root):
    PYTHONPATH=. .venv/bin/python scripts/recompute_metrics.py results_llm
"""

import json
import sys
from pathlib import Path

from emergency_sim.domain.log_records import RunEndRecord
from emergency_sim.evaluation.metrics import compute_metrics
from emergency_sim.evaluation.runner import METRICS_FILE, RunResult, read_result, write_result
from emergency_sim.eventlog import read_log, write_text_atomic


def recompute(metrics_path: Path) -> bool:
    """Rewrites one run's metrics from its events.jsonl; returns whether anything changed."""
    old = read_result(metrics_path)
    if old.log_path is None:
        return False
    records = read_log(old.log_path)
    end = records[-1]
    assert isinstance(end, RunEndRecord), f"{old.log_path}: last record is not run_end"
    metrics = compute_metrics(end.outcomes, records[:-1])  # as run_simulation: before run_end is emitted
    if metrics == old.metrics:
        return False
    lines = old.log_path.read_text(encoding="utf-8").splitlines(keepends=True)
    lines[-1] = end.model_copy(update={"metrics": metrics}).model_dump_json() + "\n"
    write_text_atomic(old.log_path, "".join(lines))
    label = json.loads(metrics_path.read_text(encoding="utf-8"))["backend_label"]
    write_result(RunResult(spec=old.spec, metrics=metrics, log_path=old.log_path), metrics_path.parent, label)
    return True


def main(root: str) -> None:
    paths = sorted(Path(root).rglob(METRICS_FILE))
    changed = sum(recompute(p) for p in paths)
    print(f"{changed} of {len(paths)} runs under {root} had metrics recomputed")


if __name__ == "__main__":
    main(sys.argv[1])
