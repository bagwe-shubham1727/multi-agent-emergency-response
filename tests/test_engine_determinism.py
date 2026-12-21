"""Full runs of the real scenarios: invariants, log ordering and determinism.

Defines ``NearestUnitController``, a trivial controller that only reads the
``PublicView`` (nearest free unit per need, nearest capable hospital with a
free bed), and ``run_engine``, which drives a run and optionally checks the
engine invariants after every ``advance()``. Other engine tests import both.
"""

from collections.abc import Mapping
from pathlib import Path

import pytest

from emergency_sim.domain.enums import (
    SimEventType,
    Triage,
)
from emergency_sim.domain.log_records import LogRecord, SimEventRecord, SnapshotRecord
from emergency_sim.domain.scenario import Scenario
from emergency_sim.eventlog import read_log, write_jsonl
from tests.engine_helpers import (
    NearestUnitController,
    run_engine,
)


def _events(records: tuple[LogRecord, ...], kind: SimEventType) -> list[SimEventRecord]:
    return [r for r in records if isinstance(r, SimEventRecord) and r.event is kind]


@pytest.mark.parametrize("name", ["normal", "surge", "constrained"])
def test_invariants_hold_after_every_advance(real_scenarios: Mapping[str, Scenario], name: str) -> None:
    result = run_engine(real_scenarios[name])

    assert result.violations == ()
    assert result.points > 0


@pytest.mark.parametrize("name", ["normal", "surge", "constrained"])
def test_full_run_serves_victims_and_reaches_incidents(real_scenarios: Mapping[str, Scenario], name: str) -> None:
    result = run_engine(real_scenarios[name])
    victims = [v for v in result.outcomes.victims if v.initial_triage is not Triage.BLACK]
    served = [v for v in victims if v.care_start_min is not None and v.care_start_min <= 180.0]

    assert len(served) >= len(victims) // 2
    assert _events(result.records, SimEventType.CONTROLLER_OMISSION) == []
    early = [i for i in result.outcomes.incidents if i.t_report_min < 120.0]
    assert all(i.first_unit_on_scene_min is not None for i in early)


@pytest.mark.parametrize("name", ["normal", "surge", "constrained"])
def test_log_ordering_and_snapshot_minutes(real_scenarios: Mapping[str, Scenario], name: str) -> None:
    records = run_engine(real_scenarios[name], check_invariants=False).records
    times = [r.t_min for r in records]
    snapshots = [r.t_min for r in records if isinstance(r, SnapshotRecord)]

    assert [r.seq for r in records] == list(range(len(records)))
    assert times == sorted(times)
    assert snapshots == [float(k) for k in range(181)]


@pytest.mark.parametrize("name", ["normal", "surge", "constrained"])
def test_two_runs_give_byte_identical_jsonl(
    real_scenarios: Mapping[str, Scenario], name: str, tmp_path: Path
) -> None:
    first, second = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    write_jsonl(run_engine(real_scenarios[name], check_invariants=False).records, first)
    write_jsonl(run_engine(real_scenarios[name], check_invariants=False).records, second)

    assert first.read_bytes() == second.read_bytes()
    assert len(read_log(first)) > 181


def test_outcomes_are_identical_across_runs(real_scenarios: Mapping[str, Scenario]) -> None:
    a = run_engine(real_scenarios["surge"], check_invariants=False).outcomes
    b = run_engine(real_scenarios["surge"], check_invariants=False).outcomes

    assert a.model_dump_json() == b.model_dump_json()


def test_guard_only_run_keeps_invariants(real_scenarios: Mapping[str, Scenario]) -> None:
    result = run_engine(real_scenarios["surge"], NearestUnitController(reserve=False, transport=False))

    assert result.violations == ()
    assert _events(result.records, SimEventType.CONTROLLER_OMISSION)


def test_atomic_write_replaces_whole_file_and_leaves_no_temp(tmp_path: Path) -> None:
    from emergency_sim.eventlog import write_text_atomic

    path = tmp_path / "sub" / "metrics.json"
    write_text_atomic(path, "old\n")
    write_text_atomic(path, "new\n")
    assert path.read_text() == "new\n" and [p.name for p in path.parent.iterdir()] == ["metrics.json"]


def test_atomic_write_is_safe_across_threads(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from emergency_sim.eventlog import write_text_atomic

    path = tmp_path / "metrics.json"
    texts = [f"{i}\n" * 2000 for i in range(16)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda text: write_text_atomic(path, text), texts))
    assert path.read_text() in texts and [p.name for p in tmp_path.iterdir()] == ["metrics.json"]
