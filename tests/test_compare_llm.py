"""Tests of ``scripts/compare_llm.py`` on a tiny results layout."""

import runpy
import sys
from pathlib import Path

import pytest

from emergency_sim.domain.enums import Condition
from emergency_sim.evaluation import runner
from emergency_sim.evaluation.runner import RunResult, RunSpec
from tests import factories as f

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "compare_llm.py"


def _write(root: Path, condition: Condition, label: str, seed: int, backend: str = "offline") -> None:
    spec = RunSpec("surge", seed, condition, backend, None if backend == "offline" else "m")
    # red_in_window_rate stays None: no RED patient on any seed.
    result = RunResult(spec, f.zero_metrics(served_rate=0.5), None)
    runner.write_result(result, runner.run_dir(root, spec, label), label)


def test_metric_undefined_in_every_pair_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    off, llm = tmp_path / "off", tmp_path / "llm"
    for seed in (1, 2):
        _write(off, Condition.FULL, "offline", seed)
        _write(llm, Condition.FULL, "llm-m", seed, backend="llm")
    monkeypatch.setattr(sys, "argv", ["compare_llm.py", str(off), str(llm), "1", "2"])
    runpy.run_path(str(SCRIPT), run_name="__main__")
    out = capsys.readouterr().out
    assert "| full/llm-m | full/offline | served_rate | +0.000 | 0/2/0 | 1.0000 |" in out
    assert "full/offline | red_in_window_rate" not in out  # no pair defines it, so no row (and no crash)
