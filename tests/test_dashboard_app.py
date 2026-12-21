"""Smoke tests for the Streamlit app with ``AppTest`` on fixture and freshly simulated results in ``tmp_path``."""

import math
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from dashboard import figures, replay
from emergency_sim.domain.enums import Condition
from emergency_sim.evaluation import runner
from emergency_sim.evaluation.runner import RunSpec
from tests.dashboard_fixtures import write_fixture_results

APP_PATH = str(Path(__file__).resolve().parents[1] / "dashboard" / "app.py")
TIMEOUT_S = 60
EXPECTED_TABS = ["Map", "Resources", "Agents", "Negotiations", "Outcomes"]


def _app(results_dir: Path, monkeypatch: pytest.MonkeyPatch) -> AppTest:
    """Runs the app once against ``results_dir``."""
    monkeypatch.setenv("RESULTS_DIR", str(results_dir))
    at = AppTest.from_file(APP_PATH, default_timeout=TIMEOUT_S)
    at.run()
    return at


def _assert_ok(at: AppTest) -> None:
    assert not at.exception, [e.value for e in at.exception]


def _open(at: AppTest, tab: str) -> AppTest:
    """Opens one tab and reruns: only the open tab's content is rendered."""
    at.session_state["tab"] = tab
    return at.run()


def test_app_renders_all_tabs_for_fixture_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = _app(write_fixture_results(tmp_path), monkeypatch)
    _assert_ok(at)
    assert [tab.label for tab in at.tabs][:5] == EXPECTED_TABS
    assert at.sidebar.selectbox(key="condition_a").value == "full"
    assert [c.key for c in at.get("plotly_chart")] == ["map-full"]  # only the open tab renders
    assert any("tiny-full-offline-s0-r0" in c.value for c in at.caption)
    charts, labels = 0, set()
    for tab in EXPECTED_TABS:
        _open(at, tab)
        _assert_ok(at)
        charts += len(at.get("plotly_chart"))
        labels |= {m.label for m in at.metric}
    # Map, 4 resource charts, cumulative, cross-seed; resolutions only when threads ended in 2+ ways.
    assert charts >= 7
    assert {"Served", "RED treated in time", "Responders free"} <= labels


def test_time_slider_moves_the_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = _app(write_fixture_results(tmp_path), monkeypatch)
    at.slider(key="t").set_value(13).run()
    _assert_ok(at)
    assert any("minute **13**" in c.value for c in at.caption)


def test_compare_mode_renders_two_conditions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = _app(write_fixture_results(tmp_path), monkeypatch)
    at.sidebar.toggle(key="compare").set_value(True).run()
    _assert_ok(at)
    assert at.sidebar.selectbox(key="condition_b").value == "b0"
    labels = [tab.label for tab in _open(at, "Resources").tabs]
    assert "B0 greedy" in labels and "Full negotiation" in labels  # per-condition sub-tabs
    tiles = _open(at, "Outcomes").metric
    assert any(m.delta is not None for m in tiles)  # A shows its difference to B
    assert all(m.delta != "0" for m in tiles)  # no pill for no difference


def test_b0_condition_explains_absence_of_agents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = _app(write_fixture_results(tmp_path), monkeypatch)
    at.sidebar.selectbox(key="condition_a").set_value("b0").run()
    _open(at, "Agents")
    _assert_ok(at)
    assert any("no agents" in i.value for i in at.info)


def test_play_pause_button_runs_without_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = _app(write_fixture_results(tmp_path), monkeypatch)
    before = at.slider(key="t").value
    at.button(key="play").click().run()
    _assert_ok(at)
    assert at.slider(key="t").value == before + 2  # the slider itself moves: one tick of 2 minutes
    at.button(key="play").click().run()
    _assert_ok(at)
    assert at.slider(key="t").value == before + 2  # pausing keeps the minute


def test_situation_bar_says_none_free_when_ambulances_run_out(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = _app(write_fixture_results(tmp_path), monkeypatch)
    at.slider(key="t").set_value(7).run()  # both fixture ambulances are busy from minute 5 to 11
    _assert_ok(at)
    bar = next(m.value for m in at.markdown if 'class="sitbar"' in m.value and "Ambulances free" in m.value)
    assert 'Ambulances free</div><div class="num">0</div><div class="note"><b>none free</b> of' in bar
    assert '<div class="sittag out" style="--tag:' + figures.MUTED in bar  # neutral band, alarm on the number


def test_two_results_folders_offer_both_backends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rules = write_fixture_results(tmp_path / "rules")
    llm = write_fixture_results(tmp_path / "llm", conditions=(Condition.FULL,))
    for run_dir in (llm / "runs" / "tiny").glob("*/offline"):
        run_dir.rename(run_dir.with_name("llm-test"))
    monkeypatch.setenv("RESULTS_DIR", f"{rules}, {llm}")
    at = AppTest.from_file(APP_PATH, default_timeout=TIMEOUT_S)
    at.run()
    _assert_ok(at)
    assert at.sidebar.selectbox(key="backend").options == ["Rule-based agents (offline)", "LLM agents (test)"]
    assert at.sidebar.selectbox(key="backend").value == "offline"  # rule-based by default
    at.sidebar.selectbox(key="condition_a").set_value("b0").run()
    at.sidebar.selectbox(key="backend").set_value("llm-test").run()
    _assert_ok(at)
    assert at.sidebar.selectbox(key="condition_a").options == ["Full negotiation"]  # only the LLM folder's run
    # The choice that vanished is named once, not swapped silently.
    assert any("B0 greedy is not available here; showing Full negotiation" in t.value for t in at.toast)


def test_empty_results_show_guidance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = _app(tmp_path / "no-results", monkeypatch)
    _assert_ok(at)
    assert not at.tabs
    assert "No run logs found" in at.info[0].value


def test_summary_without_logs_still_shows_cross_seed_chart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = write_fixture_results(tmp_path, conditions=())
    at = _app(root, monkeypatch)
    _assert_ok(at)
    assert len(at.get("plotly_chart")) == 1


# --- A real simulation log (generated in tmp_path, never read from results/) -----------------


REAL_SEED = 1
REAL_T = 90


@pytest.fixture(scope="module")
def real_results(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Simulates ``normal`` seed 1 under Full and the three verdict baselines into a fresh results folder."""
    root = tmp_path_factory.mktemp("real-results")
    for condition in (Condition.FULL, Condition.B0, Condition.B0_CUES, Condition.B1):
        spec = RunSpec("normal", REAL_SEED, condition)
        log_path = runner.run_dir(root, spec, runner.backend_label(spec)) / runner.EVENTS_FILE
        runner.run_simulation(spec, log_path=log_path)
    return root


def _real_full_run(root: Path) -> replay.RunLog:
    ref = next(r for r in replay.discover_runs(root) if r.condition == "full")
    return replay.load_run(ref.path)


def test_app_replays_a_real_simulation_log(real_results: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = _app(real_results, monkeypatch)
    _assert_ok(at)
    assert [tab.label for tab in at.tabs][:5] == EXPECTED_TABS
    assert any(f"normal-full-offline-s{REAL_SEED}-r0" in c.value for c in at.caption)

    at.slider(key="t").set_value(REAL_T).run()
    _assert_ok(at)
    run = _real_full_run(real_results)
    threads = replay.threads_from_messages(replay.messages_until(run, REAL_T))
    tiles = {m.label: m.value for m in _open(at, "Negotiations").metric}
    assert tiles["Negotiation threads"] == str(len(threads))
    assert tiles["Still open"] == str(sum(th.resolution is None for th in threads))
    # Drill-downs follow the replay minute: newest decision point and thread at t; keyed by run id.
    assert threads, "normal seed 1 negotiates before t = 90"
    assert at.selectbox(key=f"thread-{run.start.run_id}").value == threads[-1].conversation_id
    latest = max(x for x in replay.decision_times(run) if x <= REAL_T)
    assert _open(at, "Agents").select_slider(key=f"dp-{run.start.run_id}").value == latest


def test_real_log_compare_mode_shows_percentage_point_deltas(
        real_results: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = _app(real_results, monkeypatch)
    at.sidebar.toggle(key="compare").set_value(True).run()
    _assert_ok(at)
    assert at.sidebar.selectbox(key="condition_b").value == "b0-cues"  # the fairest baseline, as the verdict
    tiles = _open(at, "Outcomes").metric
    served = [m for m in tiles if m.label == "Served"]  # A at t, A final, B at t, B final
    assert len(served) == 4 and not served[2].delta and not served[3].delta  # B is the reference
    final_delta = served[1].delta
    assert not final_delta or final_delta.endswith(" pp")  # a share differs in percentage points
    conflicts = [m for m in tiles if m.label == "Conflicts"]
    # B0 + cues has no conflicts because it never negotiates: no win.
    assert conflicts and all("GRAY" in str(m.proto) for m in conflicts)


def test_verdict_compares_full_with_every_baseline_by_seed(
        real_results: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = _app(real_results, monkeypatch)  # metrics.json for Full and the three baselines on one seed
    _assert_ok(at)
    assert "What coordination changed in the normal scenario" in [h.value for h in at.header]
    sentences = next(m.value for m in at.markdown if 'class="verdict-text"' in m.value)
    # One sentence per baseline, fairest first; no baseline switch to pick a favourable one.
    starts = [sentences.index(f"Against {name}") for name in (
        "B0 greedy + cues (same information, no agents)", "B0 greedy (plain greedy)",
        "B1 agents (agents, no negotiation)")]
    assert starts == sorted(starts)
    assert " was tended" not in sentences and " was was" not in sentences
    assert not at.get("button_group")  # the old segmented control is gone
    assert any("directions only" in c.value for c in at.caption)  # one seed: no p < 0.05 possible
    grid = next(m.value for m in at.markdown if 'class="vgrid"' in m.value)
    assert grid.count("<tr>") == 1 + 3  # header row and one row per baseline
    assert "Response time<span>lower is better</span>" in grid
    assert "Survival score<span>higher is better</span>" in grid
    assert "Full " in grid and " vs " in grid  # both means next to the difference


def test_deep_link_minute_labels_the_jump_buttons(real_results: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESULTS_DIR", str(real_results))
    at = AppTest.from_file(APP_PATH, default_timeout=TIMEOUT_S)
    at.query_params["t"] = str(REAL_T)
    at.run()
    _assert_ok(at)
    run = _real_full_run(real_results)
    times = sorted({math.ceil(x) for x in replay.decision_times(run)})
    after = min(x for x in times if x > REAL_T)
    assert at.slider(key="t").value == REAL_T
    assert at.button(key="jump_ahead").label == f"Next ({after})"  # labelled for the linked minute


def test_next_decision_jumps_the_minute(real_results: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = _app(real_results, monkeypatch)
    at.slider(key="t").set_value(0).run()
    at.button(key="jump_ahead").click().run()
    _assert_ok(at)
    run = _real_full_run(real_results)
    first, second = sorted({math.ceil(x) for x in replay.decision_times(run)} - {0})[:2]
    assert at.slider(key="t").value == first
    at.button(key="jump_ahead").click().run()
    assert at.slider(key="t").value == second
    at.button(key="jump_back").click().run()
    assert at.slider(key="t").value == first


def test_engine_codes_read_as_words(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = _app(write_fixture_results(tmp_path), monkeypatch)
    at.slider(key="t").set_value(8).run()  # NEG-0003 has ended COUNTER_GRANTED, NEG-0004 not begun
    _assert_ok(at)
    captions = [c.value for c in _open(at, "Negotiations").caption]
    assert any("ended counter-offer granted" in c for c in captions)
    assert not any("COUNTER_GRANTED" in c for c in captions)
    assert not any("path: counter-offer granted." in c for c in captions)  # the ending is not repeated as a path


def test_tables_spell_out_types_and_one_word_codes(real_results: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = _app(real_results, monkeypatch)
    at.slider(key="t").set_value(REAL_T).run()
    _assert_ok(at)
    frames = [f.value for f in at.dataframe]
    for column in ("severity", "heading to"):  # the incident and unit tables
        types = next(f for f in frames if column in f.columns)["type"]
        assert not types.str.contains("_").any(), list(types)  # multi vehicle collision, fire engine
    threads = [f.value for f in _open(at, "Negotiations").dataframe]
    table = next(f for f in threads if "kind" in f.columns)
    assert set(table["kind"]) == {"transport"} and set(table["resolution"]) <= {"accepted", "still open"}
    messages = next(f for f in threads if "rationale" in f.columns)
    assert messages["type"].str.isupper().all()  # message types stay as the protocol spells them


def test_red_tag_counts_past_deadline_among_those_waiting(
        real_results: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = _app(real_results, monkeypatch)
    at.sidebar.selectbox(key="condition_a").set_value("b0").run()
    at.slider(key="t").set_value(REAL_T).run()  # B0 at 90: 2 RED waiting on scene, 1 of them past deadline;
    _assert_ok(at)                              # a third overdue RED is no longer on scene
    bar = next(m.value for m in at.markdown if 'class="sitbar"' in m.value and "Ambulances free" in m.value)
    assert '<div class="num">2</div><div class="note">waiting on scene, <b>1 past deadline</b>' in bar


# --- Pure helpers (importing the app no longer runs it) ------------------------------------------


@pytest.mark.parametrize(("raw", "expected"), [
    ("79", 79), ("-5", 0), ("500", 180), ("abc", None), ("inf", None), ("1e999", None), ("nan", None),
])
def test_url_minute_clamps_and_ignores_bad_values(raw: str, expected: int | None,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from dashboard import app
    monkeypatch.setattr(app, "st", SimpleNamespace(query_params={"t": raw}))
    assert app.url_minute(180) == expected


@pytest.mark.parametrize(("diff", "pattern", "expected"), [
    (0.08, "{:.0%}", "8 pp"), (-0.004, "{:.0%}", "0"), (-1.5, "{:.1f}", "1.5"), (0.04, "{:.1f}", "0"),
])
def test_format_delta(diff: float, pattern: str, expected: str) -> None:
    from dashboard import text
    assert text.PERCENT_PATTERN == "{:.0%}"
    assert text.format_delta(diff, pattern) == expected


def test_verdict_sentence_groups_measures_by_verdict() -> None:
    from dashboard import text

    def row(metric: str, verdict: str) -> replay.VerdictRow:
        return replay.VerdictRow(metric, 21, 0.1, 0.6, 0.5, 15, 4, 0.01, verdict)

    rows = [row("survival_weighted_score", "clearly better"), row("red_in_window_rate", "clearly better"),
            row("response_time_mean_min", "no clear difference")]
    assert text.verdict_sentence(rows, "b0-cues") == (
        "Against B0 greedy + cues (same information, no agents), Full negotiation was clearly better on "
        "survival score and RED treated in time; showed no clear difference on response time.")
