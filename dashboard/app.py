"""Streamlit app that replays emergency-response runs minute by minute.

Run from the project root::

    RESULTS_DIR=results .venv/bin/streamlit run dashboard/app.py

The app is deliberately thin: it picks runs, owns the widgets and lays out
five tabs (map, resources, agent activity, negotiation history, KPIs). All
data shaping lives in ``dashboard.replay`` and every chart in
``dashboard.figures``.
"""

import math
import os
import re
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

PROJECT_ROOT: Final = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:  # `streamlit run dashboard/app.py` only puts dashboard/ on the path
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd  # noqa: E402
import plotly.graph_objects as go  # noqa: E402
import streamlit as st  # noqa: E402

from dashboard import figures, replay  # noqa: E402
from emergency_sim.domain.enums import VictimStatus  # noqa: E402
from emergency_sim.domain.log_records import AgentCallRecord  # noqa: E402

APP_TITLE: Final = "Emergency Response Coordination"
APP_SUBTITLE: Final = (
    "Replay of a simulation in which six agents (rule-based or LLM) dispatch ambulances and negotiate "
    "ER beds and staff across three hospitals. CSYE7380 mid-term project, Shubham Bagwe.")
RESULTS_ENV: Final = "RESULTS_DIR"  # one folder or several, comma-separated
DEFAULT_RESULTS_DIRS: Final = "results, results_llm"  # rule-based runs, then the LLM runs
AUTOPLAY_INTERVAL_S: Final = 1.0
AUTOPLAY_STEPS: Final = (1, 2, 5, 10)
DEFAULT_SCENARIO: Final = "surge"  # the scenario where the conditions differ most
RECENT_MESSAGES: Final = 25
RECENT_EVENTS: Final = 15
AGENT_CARD_COLUMNS: Final = 3
CLI_HINT: Final = ("python -m emergency_sim.cli grid --scenarios normal surge constrained "
                   "--conditions b0 b0-cues b1 full --seeds 7380 --keep-logs-for 7380 --out results")
TAB_NAMES: Final = ("Map", "Resources", "Agents", "Negotiations", "Outcomes")
TAB_INTROS: Final = (
    "Where incidents, units and hospitals are at this minute. Lines show where each unit is heading; "
    "faded crosses are cleared incidents.",
    "How busy ambulances, responder teams, ER beds and staff are, now and over the run.",
    "What each agent last decided and why, the messages they exchanged, and each decision step.",
    "Every negotiation over a contested ambulance, bed or staff member, and how it ended.",
    "How well this run served victims, compared with the other conditions and across seeds.",
)
SITUATION_TRIAGE: Final = (("RED", "immediate"), ("YELLOW", "delayed"), ("GREEN", "minor"))
GLOSSARY: Final = """
**Conditions** (each seed is one generated world, run under every condition)

- **B0 greedy**: no agents and no messages. The nearest free unit goes to incidents in the order they were reported.
- **B0 greedy + cues**: B0 that also reads the caller report, as the agents do (priority order, ALS first to a
  suspected RED). Same information as the agents, still no coordination.
- **B1 agents**: the six agents exchange messages, but hospitals can only accept or reject.
- **Full negotiation**: B1 plus counter-offers (float staff, reserve beds), escalation to Resource Allocation and
  ambulance diversion. **Full − X** is Full with that one mechanism switched off.

**Measures**

- **Survival score**: share of victims treated before their deadline, weighted RED 3, YELLOW 2, GREEN 1.
- **RED treated in time**: share of RED (immediate) victims whose care started within their golden window.
- **RED never treated**: RED victims with no care by the end of the run.
- **Response time**: minutes from an incident's report to the first ambulance on scene.
- **Conflict**: a negotiation thread with at least one REJECT, COUNTER or ESCALATE. B0 never negotiates, so it has
  none; conflicts show coordination at work, not failure.
- **Woken by**: the event that made an agent decide. **Fell back**: the LLM's answer failed validation and the
  rules decided instead (LLM runs only).
"""
VERDICT_LABELS: Final = {
    "survival_weighted_score": "survival score", "red_in_window_rate": "RED treated in time",
    "response_time_mean_min": "response time", "unserved_critical": "RED never treated",
}
LOWER_IS_BETTER: Final = frozenset({"response_time_mean_min", "unserved_critical"})
# Verdict -> CSS tone of its word: blue for better, red for worse, weaker shades for "tended to".
VERDICT_TONES: Final = {
    "clearly better": "better", "tended to be better": "lean-better", "no clear difference": "same",
    "tended to be worse": "lean-worse", "clearly worse": "worse",
}
# Verdict -> verb phrase for the summary sentence, in reading order.
VERDICT_PHRASES: Final = {
    "clearly better": "was clearly better", "tended to be better": "tended to be better",
    "no clear difference": "showed no clear difference", "tended to be worse": "tended to be worse",
    "clearly worse": "was clearly worse",
}
BASELINE_HINTS: Final = {"b0-cues": "same information, no agents", "b0": "plain greedy", "b1": "agents, no negotiation"}
SMALL_SAMPLE: Final = 6  # below this many seeds the two-sided sign test cannot reach p < 0.05
ABLATIONS: Final = frozenset({"full-no-float", "full-no-diversion", "full-no-escalation"})
# Negotiation codes from the engine, in words. Message types (PROPOSE, ACCEPT, ...) stay as they are:
# they are the protocol's own vocabulary and the glossary names them.
CODE_LABELS: Final = {
    "TRANSPORT": "transport", "BED_REJECTION": "bed rejected", "FLOAT_STAFF": "float staff",
    "NO_ACCEPTING_HOSPITAL": "no hospital accepted", "RESERVE_RELEASE": "reserve bed release",
    "UNIT_CONTENTION": "two incidents, one ambulance", "ACCEPTED": "accepted",
    "ACCEPTED_AFTER_REJECT": "accepted after a rejection", "COUNTER_GRANTED": "counter-offer granted",
    "COUNTER_DECLINED": "counter-offer declined", "RA_COMMIT": "decided by Resource Allocation",
    "FORCED_ADMISSION": "forced admission", "ENGINE_REJECTED": "rejected by the engine",
    "FLOAT_DOCTOR": "float doctor", "FLOAT_NURSE": "float nurse", "NO_BEDS": "no beds",
    "NO_DOCTOR": "no doctor", "RESERVE_HELD": "reserve bed held",
}
# Known codes (also one-word ones such as TRANSPORT), longest first, then any other UPPER_SNAKE code.
UPPER_CODE: Final = re.compile(
    r"\b(?:" + "|".join(sorted(CODE_LABELS, key=len, reverse=True)) + r"|[A-Z]+(?:_[A-Z]+)+)\b")
# Situation-bar styling. Triage colours come from figures.TRIAGE_COLORS so map and bar agree.
SITUATION_CSS: Final = """
<style>
[data-testid="stMainBlockContainer"] {padding-top: 3rem;}
[data-testid="stMainBlockContainer"] h1 {font-size: clamp(1.9rem, 4.5vw, 2.75rem);}
[data-testid="stMainBlockContainer"] h2 {font-size: clamp(1.35rem, 3.2vw, 2rem);}
.subtitle {max-width: 80ch; margin: -0.5rem 0 0.75rem; color: #55606B; font-size: 1.05rem; line-height: 1.5;}
::selection {background: #CFE0F5;}
/* A visible 3:1 focus ring on every control (Streamlit's own is a faint glow). */
button:focus-visible, [role="tab"]:focus-visible, [role="slider"]:focus-visible, [role="radio"]:focus-visible,
input:focus-visible, [data-baseweb="select"]:focus-within {outline: 2px solid #1D5FA8 !important;
  outline-offset: 2px;}
/* Playback stays on screen while the tabs below scroll; sticky sits on Streamlit's wrapper,
   which is the box that moves inside the fragment. */
[data-testid="stLayoutWrapper"]:has(> .st-key-playback) {position: sticky; top: 3.75rem; z-index: 5;}
.st-key-playback {background: #FFFFFF; border-bottom: 1px solid #D3DAE1; padding: 0.25rem 0; gap: 0.5rem;}
.st-key-playback .sitbar {margin: 0 0 0.25rem; gap: 0.5rem;}
.st-key-playback .sittag {padding: 0.3rem 0.65rem 0.35rem; border-top-width: 5px;}
.st-key-playback .sittag .num {font-size: 1.35rem;}
@media (max-width: 640px) {
  [data-testid="stLayoutWrapper"]:has(> .st-key-playback) {position: static;}
  .st-key-playback {border-bottom: none;}
}
[data-testid="stTabs"] h3 {font-size: 1.1rem; margin-top: 0.5rem;}
.sitbar {display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 0.75rem;
         margin: 0.25rem 0 1rem;}
.sittag {border: 1px solid #D3DAE1; border-top: 6px solid var(--tag);  /* square corners, like a field triage tag */
         padding: 0.55rem 0.8rem 0.6rem; background: #FFFFFF;}
.sittag .kind {font-weight: 600; font-size: 0.95rem; color: #18212B;}
.sittag .kind span {font-weight: 400; color: #55606B;}
.sittag .num {font-size: 1.9rem; font-weight: 600; line-height: 1.15; color: #18212B;
              font-variant-numeric: tabular-nums;}
.sittag .note {font-size: 0.85rem; color: #55606B;}
.sittag.out .num {color: #A3132A;}  /* a resource that has run out: the number, not the band, raises the alarm */
/* Streamlit draws captions as body text at 60% opacity (#747a80, 4.3:1 on white); solid #55606B is 6.4:1. */
[data-testid="stCaptionContainer"] {color: #55606B; opacity: 1; max-width: 60ch;}
/* Verdict grid: baselines by measure. It scrolls inside its own box on a phone, never the page. */
.vgrid-wrap {overflow-x: auto; margin: 0.5rem 0 0.75rem;}
.vgrid {border-collapse: collapse; width: 100%; min-width: 760px;}
.vgrid th, .vgrid td {border: 1px solid #D3DAE1; padding: 0.5rem 0.7rem; text-align: left; vertical-align: top;
                      background: #FFFFFF;}
.vgrid thead th {font-weight: 600; font-size: 0.95rem; color: #18212B;}
.vgrid thead th span, .vgrid tbody th span {display: block; font-weight: 400; font-size: 0.85rem; color: #55606B;}
.vgrid tbody th {font-weight: 600; color: #18212B; width: 13rem;}
.vgrid .word {font-weight: 600; font-size: 0.95rem;}
.vgrid .word.better {color: #1D5FA8;}
.vgrid .word.lean-better {color: #3A75B8;}  /* 4.8:1 */
.vgrid .word.same {color: #55606B;}
.vgrid .word.lean-worse {color: #8A5A00;}  /* 5.9:1 */
.vgrid .word.worse {color: #A3132A;}
.vgrid .num {font-size: 1.3rem; font-weight: 600; line-height: 1.25; color: #18212B;
             font-variant-numeric: tabular-nums;}
.vgrid .note {font-size: 0.85rem; color: #55606B;}
/* 64ch is about 75 characters a line: "ch" is a digit, wider than the average letter. */
.verdict-text {max-width: 64ch; font-size: 1.05rem; line-height: 1.5; margin: 0.25rem 0; padding-left: 1.2rem;}
</style>
"""

# Which way a KPI improves; decides the colour of its delta in compare mode.
HIGHER: Final = "higher"
LOWER: Final = "lower"
NEUTRAL: Final = "neutral"  # e.g. utilisation or message volume: neither better nor worse
PERCENT_PATTERN: Final = "{:.0%}"
TILES_PER_ROW: Final = 4
MESSAGE_KEEP: Final = ("type",)  # message tables keep the protocol's message types
SNAKE_CASE: Final = re.compile(r"[a-z]+(?:_[a-z0-9]+)+")
AGENT_IDS: Final = frozenset({"incident_assessment", "dispatch", "resource_allocation"})

# (key, label, better, format)
KPI_AT_T: Final = (
    ("served", "Served", HIGHER, "{:.0f}"),
    ("red_in_window", "RED treated in time", HIGHER, "{:.0f}"),
    ("red_missed", "RED missed deadline", LOWER, "{:.0f}"),
    ("unserved_critical_overdue", "RED waiting past deadline", LOWER, "{:.0f}"),
    ("mean_response_min", "Response (min)", LOWER, "{:.1f}"),
    # Neutral: B0 has no conflicts because it never negotiates, which is no win.
    ("conflicts", "Conflicts", NEUTRAL, "{:.0f}"),
    ("messages", "Messages", NEUTRAL, "{:.0f}"),
)
KPI_FINAL: Final = (
    ("served_rate", "Served", HIGHER, PERCENT_PATTERN),
    ("red_in_window_rate", "RED treated in time", HIGHER, PERCENT_PATTERN),
    ("unserved_critical", "RED never treated", LOWER, "{:.0f}"),
    ("response_time_mean_min", "Response (min)", LOWER, "{:.1f}"),
    ("ambulance_utilisation", "Ambulance use", NEUTRAL, PERCENT_PATTERN),
    ("er_utilisation", "ER use", NEUTRAL, PERCENT_PATTERN),
    ("conflicts", "Conflicts", NEUTRAL, "{:.0f}"),
)
THREAD_COLUMNS: Final = {
    "thread": st.column_config.TextColumn(width="medium"),
    "t (min)": st.column_config.NumberColumn(width="small"),
    "incident": st.column_config.TextColumn(width="small"),
    "kind": st.column_config.TextColumn(width="medium"),
    "resolution": st.column_config.TextColumn(width="medium"),
    "conflict": st.column_config.TextColumn(width="small"),
    "contested resource": st.column_config.TextColumn(width="large"),
    "sequence": st.column_config.TextColumn(width="large"),
    "resolution path": st.column_config.TextColumn(width="medium"),
    "rounds": st.column_config.NumberColumn(width="small"),
    "hospitals asked": st.column_config.TextColumn(width="small"),
}


@dataclass(frozen=True)
class Selection:
    """What the sidebar selected.

    Attributes:
        refs: Runs of the selected scenario, seed, backend and repeat, by condition.
        condition_a: Primary condition.
        condition_b: Comparison condition, or None.
    """

    refs: Mapping[str, replay.RunRef]
    condition_a: str
    condition_b: str | None


@dataclass(frozen=True)
class Context:
    """Everything the tabs render from.

    Attributes:
        runs: Displayed runs (condition A, then B) by condition.
        all_runs: Every condition of the selected scenario/seed/backend/repeat.
        summary: Cross-seed summary rows.
        backend: Selected backend id.
        t: Replay minute.
    """

    runs: Mapping[str, replay.RunLog]
    all_runs: Mapping[str, replay.RunLog]
    summary: pd.DataFrame
    backend: str
    t: float

    @property
    def show_ablations(self) -> bool:
        """Whether the Outcomes tab includes the ablation conditions."""
        return bool(st.session_state.get("show_ablations"))


# --- Cached loading -------------------------------------------------------------


@st.cache_data(ttl=30, show_spinner=False)
def cached_refs(results_dir: str) -> list[replay.RunRef]:
    """Discovers run logs (re-scanned at most every 30 s)."""
    return replay.discover_runs(Path(results_dir))


@st.cache_data(ttl=30, show_spinner=False)
def cached_summary(results_dir: str) -> pd.DataFrame:
    """Loads the cross-seed summary (re-read at most every 30 s)."""
    return replay.load_summary(Path(results_dir))


@st.cache_data(ttl=30, show_spinner=False)
def cached_paired(results_dir: str) -> pd.DataFrame:
    """Paired per-seed comparisons for the verdict (re-read at most every 30 s)."""
    return replay.load_paired(Path(results_dir))


@st.cache_resource(max_entries=24, show_spinner=False)  # main() shows one spinner for all loading
def cached_run(path: str, mtime: float) -> replay.RunLog:
    """Parses one run log.

    ``cache_resource`` (not ``cache_data``) because a ``RunLog`` is immutable
    and can be several MB: sharing it avoids re-copying it on every autoplay
    tick. ``mtime`` invalidates the entry when the file is rewritten.
    """
    del mtime  # cache key only
    return replay.load_run(Path(path))


def load(ref: replay.RunRef) -> replay.RunLog:
    """Loads a run through the cache."""
    return cached_run(str(ref.path), ref.path.stat().st_mtime)


# --- Sidebar ----------------------------------------------------------------------


@dataclass(frozen=True)
class SidebarGroups:
    """Sidebar sections, created top to bottom before any widget is placed in them."""

    run: Any
    source: Any

    @staticmethod
    def create() -> "SidebarGroups":
        """Creates the two sections in display order."""
        run = st.sidebar.container()
        run.subheader("What to replay")
        return SidebarGroups(run, st.sidebar.expander("Data source"))


def _pick(where: Any, label: str, options: Sequence[Any], key: str, **kwargs: Any) -> Any:
    """Selectbox in a sidebar section that tolerates an option list that changed; kept in the URL.

    When the old choice is gone (e.g. a seed the new backend never ran), it says once what it shows instead.
    """
    if key in st.session_state and st.session_state[key] not in options:
        old, new = st.session_state[key], options[kwargs.pop("index", 0)]
        # Set, not deleted: only a value set through session state reaches the browser's widget.
        st.session_state[key] = new
        if old is not None:
            name = kwargs.get("format_func", str)
            st.toast(f"{label.split(' (')[0]} {name(old)} is not available here; showing {name(new)}.")
    return where.selectbox(label, options, key=key, bind="query-params", **kwargs)


def results_folders(text: str) -> list[Path]:
    """The comma-separated results folders, in order, without repeats."""
    return list(dict.fromkeys(Path(part.strip()) for part in text.split(",") if part.strip()))


def backend_label(backend: str) -> str:
    """Names a backend by what decides: rule-based agents or an LLM (and which)."""
    if backend.startswith("llm-assist-"):
        return f"LLM agents with dispatch hints ({backend.removeprefix('llm-assist-')})"
    if backend.startswith("llm-"):
        return f"LLM agents ({backend.removeprefix('llm-')})"
    return "Rule-based agents (offline)" if backend == "offline" else backend


def sidebar(groups: SidebarGroups, refs: Sequence[replay.RunRef]) -> Selection:
    """Renders the run selectors and returns the selection.

    Args:
        groups: Sidebar sections.
        refs: All discovered runs, from every results folder (non-empty).

    Returns:
        The selection.
    """
    run = groups.run
    scenarios = sorted({r.scenario for r in refs}, key=replay.scenario_sort_key)
    scenario = _pick(run, "Scenario", scenarios, "scenario", format_func=str.capitalize,
                     index=scenarios.index(DEFAULT_SCENARIO) if DEFAULT_SCENARIO in scenarios else 0)
    refs = [r for r in refs if r.scenario == scenario]
    # Rule-based first (most runs, the default), then plain LLM, then LLM with dispatch hints.
    backends = sorted({r.backend for r in refs},
                      key=lambda b: (b != "offline", b.startswith("llm-assist-"), b))
    backend = _pick(run, "Who decides", backends, "backend", format_func=backend_label)
    refs = [r for r in refs if r.backend == backend]
    seed = _pick(run, "Seed (which generated world)", sorted({r.seed for r in refs}), "seed")
    refs = [r for r in refs if r.seed == seed]
    repeat = _pick(groups.source, "Repeat", sorted({r.repeat for r in refs}), "repeat",
                   help="Only LLM runs can have several repeats of the same seed.")
    by_condition = {r.condition: r for r in refs if r.repeat == repeat}
    conditions = sorted(by_condition, key=replay.condition_sort_key)
    default = conditions.index("full") if "full" in conditions else len(conditions) - 1
    condition_a = _pick(run, "Condition", conditions, "condition_a", index=default,
                        format_func=figures.condition_label)
    others = [c for c in conditions if c != condition_a]
    compare = run.toggle("Compare with another condition", key="compare", disabled=not others, bind="query-params")
    condition_b = None
    if compare and others:
        fairest = next((b for b in replay.VERDICT_BASELINES if b in others), others[0])  # as the verdict
        condition_b = _pick(run, "Compare with", others, "condition_b", format_func=figures.condition_label,
                            index=others.index(fairest))
    return Selection(by_condition, condition_a, condition_b)


# --- Playback: one minute, moved by the slider, the jump buttons or autoplay ---------------


def advance(horizon: int) -> None:
    """One autoplay tick: moves the slider's own minute on, and stops at the end of the run.

    Runs before the slider is drawn, so writing its session-state key is allowed
    and the slider always shows the minute on screen.
    """
    t = st.session_state.get("t", 0)
    if t >= horizon:
        st.session_state["autoplay"] = False
    else:
        st.session_state["t"] = min(horizon, t + st.session_state.get("step", AUTOPLAY_STEPS[1]))


def neighbour(times: Sequence[int], t: int, forward: bool) -> int | None:
    """The next (or previous) decision minute after (or before) ``t``, or None at the end."""
    later = [x for x in times if x > t] if forward else [x for x in times if x < t]
    return (later[0] if forward else later[-1]) if later else None


def jump(times: Sequence[int], forward: bool) -> None:
    """Button callback: moves the minute to the previous or next decision point."""
    target = neighbour(times, st.session_state.get("t", 0), forward)
    if target is not None:
        st.session_state["t"] = target


def toggle_play() -> None:
    """Play / Pause callback."""
    st.session_state["autoplay"] = not st.session_state.get("autoplay", False)


def url_minute(top: int) -> int | None:
    """The minute in the page URL (``?t=79``), clamped to the run, or None when absent or not a number."""
    try:
        return min(max(int(float(st.query_params["t"])), 0), top)
    except (KeyError, ValueError):
        return None


def time_controls(run: replay.RunLog, playing: bool) -> float:
    """Autoplay, decision-point jumps and the minute slider; returns the minute to show.

    Args:
        run: The primary run (sets the horizon and the decision points).
        playing: Whether this fragment was started with autoplay on.

    Returns:
        The replay minute.
    """
    top = int(replay.horizon_of(run))
    if "t" not in st.session_state:
        # Seeded before the buttons are labelled: the URL-bound slider only sets "t" when it is drawn.
        start = url_minute(top)
        st.session_state["t"] = int(replay.busiest_minute(run)) if start is None else start  # busiest: city under load
    if st.session_state.get("t", 0) > top:
        st.session_state["t"] = top
    if playing:
        advance(top)
    # Whole minutes at which a decision is visible (a decision at 29.4 shows from minute 30).
    times = sorted({math.ceil(x) for x in replay.decision_times(run)})
    now = st.session_state.get("t", 0)
    before, after = neighbour(times, now, False), neighbour(times, now, True)
    on = bool(st.session_state.get("autoplay"))
    # One row, so the sticky band stays short: play, speed, the two jumps, then the minute slider.
    play, speed, back, ahead, minute = st.columns([1.45, 1.45, 2.4, 2.1, 4.6], vertical_alignment="bottom")
    play.button("Pause" if on else "Play", icon=":material/pause:" if on else ":material/play_arrow:",
                on_click=toggle_play, key="play", shortcut="P", width="stretch",
                help="Advance the replay every second (key P); it stops at the end of the run.")
    speed.select_slider("Speed", AUTOPLAY_STEPS, value=AUTOPLAY_STEPS[1], key="step",
                        format_func=lambda n: f"{n} min/s")
    # Short labels so the row fits; the tooltip says these are decision points.
    back.button("Previous" if before is None else f"Previous ({before})",
                icon=":material/skip_previous:", on_click=jump, args=(times, False), disabled=before is None,
                width="stretch", key="jump_back", shortcut="J",
                help="Back to the previous minute at which an agent decided (key J).")
    ahead.button("Next" if after is None else f"Next ({after})",
                 icon=":material/skip_next:", on_click=jump, args=(times, True), disabled=after is None,
                 width="stretch", key="jump_ahead", shortcut="K",
                 help="On to the next minute at which an agent decided (key K).")
    t = minute.slider("Replay minute", 0, top, key="t", bind="query-params", label_visibility="collapsed",
                      help="Drag to any minute; arrow keys move one minute, J / K jump between decisions.")
    if bool(st.session_state.get("autoplay")) != playing:
        st.rerun()  # start or stop the timer: run_every is fixed when the fragment is created
    return float(t)


# --- Small rendering helpers ---------------------------------------------------------


def chart(fig: go.Figure, key: str) -> None:
    """Renders a Plotly figure at full width with a unique key."""
    st.plotly_chart(fig, width="stretch", key=key, config={"displaylogo": False})


def readable(value: Any) -> Any:
    """A table cell in plain words: agent names, snake_case spelled out, Yes/No, one decimal."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float):
        return round(value, 1)
    if isinstance(value, str):
        if UPPER_CODE.search(value):
            value = plain_codes(value)
        if " -> " in value:  # "sender -> recipient" in the decision trace
            return " to ".join(str(readable(part)) for part in value.split(" -> "))
        if value in AGENT_IDS or value.startswith("hospital_"):
            return agent_title(value)
        if SNAKE_CASE.fullmatch(value):
            return value.replace("_", " ")
    return value


def plain_codes(text: str) -> str:
    """Engine codes in a text (``RA_COMMIT``, ``NO_DOCTOR``) in words; unknown ones lower-cased."""
    return UPPER_CODE.sub(lambda m: CODE_LABELS.get(m.group(0), m.group(0).replace("_", " ").lower()), text)


def table(rows: Sequence[Mapping[str, Any]] | pd.DataFrame, empty: str, keep: Sequence[str] = (),
          **kwargs: Any) -> None:
    """Renders rows in plain words as a dataframe, or a caption when there are none.

    Args:
        rows: Table rows (a DataFrame is shown as it is).
        empty: Caption shown when there are no rows.
        keep: Columns left as they are, e.g. a message table's ``type`` (PROPOSE, PRIORITY_REPORT is the
            protocol's own vocabulary).
        **kwargs: Passed to ``st.dataframe``.
    """
    if not isinstance(rows, pd.DataFrame):
        rows = [{k: v if k in keep else readable(v) for k, v in r.items()} for r in rows]
    frame = rows if isinstance(rows, pd.DataFrame) else pd.DataFrame(list(rows))
    if frame.empty:
        st.caption(empty)
    else:
        st.dataframe(frame, hide_index=True, width="stretch", **kwargs)


def _fmt(value: float | None, pattern: str) -> str:
    """Formats a KPI value; '—' for None."""
    return "—" if value is None else pattern.format(value)


def is_share(metric: str) -> bool:
    """Whether a metric is a share (shown as a percentage)."""
    return metric.endswith(figures.SHARE_SUFFIXES)


def metric_text(metric: str, value: Any) -> str:
    """One metric value for a table: shares as %, the survival score to 3 places, else 1 place."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "—"
    if is_share(metric):
        return f"{value:.0%}"
    if metric == "survival_weighted_score":
        return f"{value:.3f}"
    return f"{value:.0f}" if float(value).is_integer() else f"{value:.1f}"


def format_delta(diff: float, pattern: str) -> str:
    """Formats a KPI difference: percentage points for shares, '0' when it rounds to nothing.

    Args:
        diff: Compared value minus baseline value.
        pattern: The KPI's display format (``PERCENT_PATTERN`` for shares).

    Returns:
        E.g. ``"8 pp"``, ``"1.5"`` or ``"0"``, unsigned: the arrow carries the direction.
    """
    if pattern == PERCENT_PATTERN:
        points = abs(round(100 * diff))
        return "0" if points == 0 else f"{points:d} pp"
    text = pattern.format(abs(diff))
    return "0" if float(text) == 0 else text


def metric_row(spec: Sequence[tuple[str, str, str, str]], values: Mapping[str, Any],
               baseline: Mapping[str, Any] | None) -> None:
    """A row of KPI tiles; with a baseline, each tile shows the difference to it."""
    # At most TILES_PER_ROW tiles per row, so labels and values are never cut off.
    for start in range(0, len(spec), TILES_PER_ROW):
        chunk = spec[start:start + TILES_PER_ROW]
        for col, (key, label, better, pattern) in zip(st.columns(TILES_PER_ROW), chunk, strict=False):
            value, base = values.get(key), (baseline or {}).get(key)
            delta, arrow, color = None, "off", "gray"
            if baseline is not None and value is not None and base is not None:
                delta = format_delta(value - base, pattern)
                if delta == "0":
                    delta = None  # no pill for no difference
                else:
                    arrow = "up" if value > base else "down"
                    # The delta text is unsigned, so the colour is set from the direction; blue and red
                    # as in the verdict (green stays a triage colour).
                    if better != NEUTRAL:
                        color = "blue" if (value > base) == (better == HIGHER) else "red"
            col.metric(label, _fmt(value, pattern), delta=delta, delta_color=color, delta_arrow=arrow, border=True)


def follow_minute(key: str, t: float, latest: Any) -> None:
    """Resets a drill-down widget to ``latest`` whenever the replay minute changes.

    Picking a decision point or thread is a drill-down at the current minute;
    without this, the widget kept its old choice (e.g. t = 29) after the
    slider moved to t = 180.
    """
    marker = f"{key}::t"
    if st.session_state.get(marker) != t:
        st.session_state[key] = latest
        st.session_state[marker] = t


def per_run(ctx: Context, render: Callable[[str, replay.RunLog], None], *, side_by_side: bool) -> None:
    """Renders ``render`` for each displayed run (columns or sub-tabs in compare mode)."""
    if len(ctx.runs) == 1:
        label, run = next(iter(ctx.runs.items()))
        render(label, run)
        return
    labels = [figures.condition_label(c) for c in ctx.runs]
    holders = st.columns(len(ctx.runs)) if side_by_side else st.tabs(labels)
    for holder, label, (condition, run) in zip(holders, labels, ctx.runs.items(), strict=True):
        with holder:
            if side_by_side:
                st.markdown(f"**{label}**")
            render(condition, run)


# --- Tab 1: map -------------------------------------------------------------------------


def map_summary(view: Any) -> str:
    """One sentence on what the map shows: open incidents by worst triage, busy units, fullest ER."""
    open_ = [i for i in view.incidents if i.status.value != "cleared"]
    worst = Counter(replay.incident_severity(i) for i in open_)
    parts = ", ".join(f"{n} {sev}" for sev, n in worst.items()) or "none"
    busy = sum(u.status.value != "available" for u in view.units)
    full = max(view.hospitals, key=lambda h: (h.beds_occupied + h.beds_reserved) / max(h.er_capacity, 1))
    use = (full.beds_occupied + full.beds_reserved) / max(full.er_capacity, 1)
    return (f"{replay.plural(len(open_), 'open incident')} ({parts}); {busy} of {len(view.units)} units busy; "
            f"fullest ER is {full.hospital_id} at {use:.0%}.")


def render_map(ctx: Context) -> None:
    """Map, incident table and recent events."""
    def one(condition: str, run: replay.RunLog) -> None:
        snap = replay.snapshot_at(run, ctx.t)
        # One run: the square map and its incident list side by side; in compare mode, stacked.
        map_col, list_col = st.columns([11, 9]) if len(ctx.runs) == 1 else (st.container(), st.container())
        with map_col:
            chart(figures.incident_map(snap, run.start), f"map-{condition}")
            st.caption(map_summary(snap.view))  # the map in words, for anyone who cannot see it
        with list_col:
            st.subheader("Incidents")
            incidents = sorted(replay.incident_rows(snap.view), key=lambda r: r["status"] == "cleared")  # open first
            table(incidents, "No incidents reported yet.",
                  column_order=("incident", "severity", "status", "waiting on scene", "type"))
            st.subheader("Units")
            table(replay.unit_rows(snap.view), "No units.", column_order=("unit", "status", "heading to", "type"))
            st.subheader("Recent events, newest first")
            events = replay.foreground_events(replay.events_until(run, ctx.t))[-RECENT_EVENTS:]
            table(list(reversed(replay.event_rows(events))), "No events yet.",
                  column_order=("t (min)", "event", "incident", "victims"))

    per_run(ctx, one, side_by_side=True)


# --- Tab 2: resources ---------------------------------------------------------------------


def resource_tiles(summary: replay.ResourceSummary) -> None:
    """Availability tiles for every resource class."""
    # Free ambulances and ER beds are in the situation bar above the tabs, so they are not repeated here.
    rows = (
        (("Responders free", f"{summary.responders_available} of {summary.responders_total}"),
         ("Queued for an ER bed", f"{summary.queue}"),
         ("Float staff free / lent", f"{summary.float_available} free, {summary.float_lent} lent")),
        (("Doctors: patients in care", f"{summary.doctor_load} of {summary.doctor_capacity}"),
         ("Nurses: patients in care", f"{summary.nurse_load} of {summary.nurse_capacity}")),
    )
    for tiles in rows:
        for col, (label, value) in zip(st.columns(len(tiles)), tiles, strict=True):
            col.metric(label, value, border=True)


def beds_summary(view: Any) -> str:
    """The ER-bed chart in one sentence: occupied and reserved beds per hospital, and the queue."""
    beds = "; ".join(f"{h.hospital_id} {h.beds_occupied} of {h.er_capacity} occupied, {h.beds_reserved} reserved"
                     for h in view.hospitals)
    return f"ER beds: {beds}. {sum(h.queue_length for h in view.hospitals)} queued for a bed."


def utilisation_summary(run: replay.RunLog, t: float) -> str:
    """The utilisation chart in one sentence: each resource's share in use at minute ``t``."""
    rows = [r for r in replay.utilisation_series(run) if r["t"] <= t]
    if not rows:
        return "No utilisation recorded yet."
    use = ", ".join(f"{name if name.startswith('ER') else name.lower()} {rows[-1][name]:.0f}%"
                    for name in replay.UTILISATION_SERIES)
    return f"In use at minute {rows[-1]['t']:g}: {use}."


def render_resources(ctx: Context) -> None:
    """Resource tiles, ER and staff charts, utilisation and unit timelines."""
    def one(condition: str, run: replay.RunLog) -> None:
        snap = replay.snapshot_at(run, ctx.t)
        resource_tiles(replay.resource_summary(snap.view))
        left, right = st.columns(2)
        with left:
            chart(figures.er_occupancy(snap), f"er-{condition}")
            st.caption(beds_summary(snap.view))  # the chart in words
        with right:
            chart(figures.staff_load(snap), f"staff-{condition}")
        chart(figures.resource_timeseries(run, ctx.t), f"util-{condition}")
        st.caption(utilisation_summary(run, ctx.t))
        chart(figures.ambulance_timeline(run, ctx.t), f"timeline-{condition}")

    per_run(ctx, one, side_by_side=False)


# --- Tab 3: agent activity -------------------------------------------------------------------


def agent_title(agent: str) -> str:
    """A person-readable agent name: ``hospital_H1`` -> "Hospital H1", ``dispatch`` -> "Dispatch"."""
    if agent.startswith("hospital_"):
        return f"Hospital {agent.removeprefix('hospital_')}"
    return agent.replace("_", " ").capitalize()


def agent_card(status: replay.AgentStatus, backend: str) -> None:
    """One bordered card with an agent's state at t, in plain sentences."""
    with st.container(border=True):
        st.markdown(f"**{agent_title(status.agent)}**")
        last = "has not acted yet" if status.last_call_t is None else f"last acted at minute {status.last_call_t:g}"
        if status.role == replay.CONTROLLER_ROLE:  # rule-based: no LLM calls or fallbacks to count
            st.caption(f"Rule-based controller; {last}.")
        elif status.last_call_t is None:  # "0 calls, none fell back" says nothing
            st.caption("Has not acted yet.")
        elif not backend.startswith("llm"):  # the rules decide, so there is nothing to fall back from
            st.caption(f"{replay.plural(status.calls, 'decision')} by the rules; {last}.")
        else:
            fell_back = "none fell back" if not status.fallbacks else f"{status.fallbacks} fell back to the rules"
            st.caption(f"{replay.plural(status.calls, 'call')}, {fell_back}; {last}.")
        if status.last_triggers:
            st.caption("Woken by: " + ", ".join(t.replace("_", " ") for t in status.last_triggers))
        st.markdown(f"Last decision: {plain_codes(status.last_decision)}")
        pending = "; ".join(status.pending) if status.pending else "nothing"
        st.markdown(f"Waiting on: {pending}")


def call_details(call: AgentCallRecord | None) -> None:
    """Rationale, tool calls and fallbacks of one agent call."""
    if call is None:
        st.caption("No call yet.")
        return
    st.caption(f"Minute {call.t_min:g}, decided by the {replay.decided_by(call)}.")
    for rationale in replay.call_rationales(call):
        st.markdown(f"- {rationale}")
    table([{"tool": tc.name, "arguments": tc.arguments, "output": tc.output} for tc in call.tool_calls],
          "No tool calls.")
    table([{"scope": f.scope, "key": f.key, "rule": f.rule, "detail": f.detail} for f in call.fallbacks],
          "No fallbacks.")


def decision_stepper(run: replay.RunLog, t: float, key: str) -> None:
    """Step through one decision point's messages, calls and actions in protocol order (``key``: the run id)."""
    times = [x for x in replay.decision_times(run) if x <= t]
    if not times:
        st.caption("No decisions yet.")
        return
    widget_key = f"dp-{key}"
    follow_minute(widget_key, t, times[-1])
    chosen = st.select_slider("Decision point (minute)", times, key=widget_key, format_func=lambda x: f"{x:g}")
    rows = [{"seq": r.seq, "kind": r.kind, "actor": r.actor, "what": r.summary, "detail": r.detail,
             "unanswered": r.open_request} for r in replay.decision_trace(run, float(chosen))]
    table(rows, "Nothing logged at this minute.")


def render_agents(ctx: Context) -> None:
    """Agent status cards, recent messages, decision step-through and last decisions."""
    def one(condition: str, run: replay.RunLog) -> None:
        statuses = replay.agent_status_at(run, ctx.t)
        if not run.agent_calls:
            st.info("This condition has no agents: the greedy controller acts directly (no messages).")
        for start in range(0, len(statuses), AGENT_CARD_COLUMNS):  # row by row, so card heights line up
            row = statuses[start:start + AGENT_CARD_COLUMNS]
            for col, status in zip(st.columns(AGENT_CARD_COLUMNS), row, strict=False):
                with col:
                    agent_card(status, run.start.backend)
        st.subheader("Recent messages, newest first")
        recent = replay.messages_until(run, ctx.t)[-RECENT_MESSAGES:]
        table([replay.message_row(m) for m in reversed(recent)], "No messages yet.", keep=MESSAGE_KEEP)
        st.subheader("Step through a decision point")
        decision_stepper(run, ctx.t, run.start.run_id)  # run id: a backend switch starts it afresh
        if run.agent_calls:
            st.subheader("Why each agent decided what it did")
            st.caption("Rationale, tool calls and fallbacks of each agent's last decision.")
            for status in statuses:
                noun = "call" if run.start.backend.startswith("llm") else "decision"
                with st.expander(f"{agent_title(status.agent)}, {replay.plural(status.calls, noun)}"):
                    call_details(replay.last_call_of(run, status.agent, ctx.t))

    per_run(ctx, one, side_by_side=False)


# --- Tab 4: negotiation ----------------------------------------------------------------------


def render_negotiation(ctx: Context) -> None:
    """Thread table, resolution breakdown and one thread's message sequence."""
    def one(condition: str, run: replay.RunLog) -> None:
        threads = replay.threads_from_messages(replay.messages_until(run, ctx.t))
        conflicts = [th for th in threads if replay.is_conflict(th)]
        cols = st.columns(3)
        cols[0].metric("Negotiation threads", len(threads), border=True)
        cols[1].metric("Conflicts", len(conflicts), border=True,
                       help="Threads with at least one REJECT, COUNTER or ESCALATE.")
        cols[2].metric("Still open", sum(th.resolution is None for th in threads), border=True)
        table([replay.thread_row(th) for th in threads], "No negotiation threads up to this minute.",
              column_config=THREAD_COLUMNS)
        endings = Counter(th.resolution or "still open" for th in threads)
        if len(endings) > 1:  # a one-bar chart says less than this sentence
            chart(figures.resolution_breakdown(threads, plain_codes), f"resolutions-{condition}")
        elif endings:
            st.caption(f"All {replay.plural(len(threads), 'thread')} ended {plain_codes(next(iter(endings)))}.")
        if threads:
            by_id = {th.conversation_id: th for th in threads}
            widget_key = f"thread-{run.start.run_id}"  # run id: a backend switch starts it afresh
            follow_minute(widget_key, ctx.t, threads[-1].conversation_id)
            chosen = st.selectbox("Show thread (newest by default)", list(by_id), key=widget_key,
                                  format_func=lambda cid: plain_codes(replay.thread_label(by_id[cid])))
            thread = by_id[chosen]
            steps = replay.resolution_path(thread.messages)
            trail = f"; path: {' > '.join(steps)}" if steps and steps != (thread.resolution,) else ""  # not twice
            ended = thread.resolution or "still open"
            about = plain_codes(f"{thread.kind} over {thread.contested_resource}. Ended {ended}{trail}.")
            st.caption(about[0].upper() + about[1:])  # "TRANSPORT" now reads "transport"
            table([replay.message_row(m) for m in thread.messages], "Empty thread.", keep=MESSAGE_KEEP)

    per_run(ctx, one, side_by_side=False)


# --- Tab 5: KPIs --------------------------------------------------------------------------------


def kpi_tiles(ctx: Context) -> None:
    """KPI tiles at t and final, per displayed condition; A's arrows show its difference to B."""
    values = {c: (replay.kpis_at_time(run, ctx.t), run.end.metrics.model_dump() if run.end else None)
              for c, run in ctx.runs.items()}
    conditions = list(ctx.runs)
    reference = conditions[1] if len(conditions) > 1 else None
    for condition in conditions:
        base_t, base_final = values[reference] if reference and condition != reference else (None, None)
        note = f" (arrows: difference to {figures.condition_label(reference)})" if base_t is not None else ""
        st.markdown(f"**{figures.condition_label(condition)}**{note}")
        at_t, final = values[condition]
        st.caption(f"At minute {ctx.t:g}")
        metric_row(KPI_AT_T, at_t, base_t)
        st.caption("Final (end of horizon)" if final else "Final metrics unavailable (log has no run_end).")
        if final:
            metric_row(KPI_FINAL, final, base_final)


def cross_seed(ctx: Context) -> None:
    """Cross-seed comparison from ``summary.csv`` (chart plus table view)."""
    st.subheader("Across seeds")
    if ctx.summary.empty:
        st.caption("No summary yet. Run `python -m emergency_sim.cli report --results <dir>` to write summary.csv.")
        return
    present = set(ctx.summary["metric"])
    # The verdict's measures first, then the rest alphabetically by label.
    metrics = [m for m in replay.VERDICT_METRICS if m in present] + sorted(
        present - set(replay.VERDICT_METRICS), key=lambda m: figures.METRIC_LABELS.get(m, m))
    metric = st.selectbox("Metric", metrics, key="summary-metric",
                          format_func=lambda m: figures.METRIC_LABELS.get(m, m))
    backends = set(ctx.summary["backend"])
    backend = ctx.backend if ctx.backend in backends else None
    summary = ctx.summary if ctx.show_ablations else ctx.summary[~ctx.summary["condition"].isin(ABLATIONS)]
    chart(figures.kpi_comparison(summary, metric, backend), "kpi-comparison")
    st.caption("Bars are means over different generated worlds, so the spread between worlds is wide. The verdict "
               "at the top compares each world with itself under both conditions, which is why it can find a "
               "difference these bars hide.")
    table(summary_rows(summary, metric, backend), "No rows.")


def summary_rows(summary: pd.DataFrame, metric: str, backend: str | None) -> list[dict[str, Any]]:
    """Cross-seed rows of one metric in chart order (scenario, then condition), labelled and rounded."""
    rows = summary[summary["metric"] == metric]
    if backend is not None:
        rows = rows[rows["backend"] == backend]
    records = sorted(rows.to_dict("records"), key=lambda r: (
        replay.scenario_sort_key(r["scenario"]), replay.condition_sort_key(r["condition"]), r["backend"]))
    return [{"scenario": r["scenario"].capitalize(), "condition": figures.condition_label(r["condition"]),
             "who decides": backend_label(r["backend"]), "seeds": r["n"]}
            | {k: metric_text(metric, r[k]) for k in ("mean", "std", "min", "max")} for r in records]


def render_kpis(ctx: Context) -> None:
    """KPI tiles, all-condition comparison for this seed, and the cross-seed summary."""
    kpi_tiles(ctx)
    st.subheader("All conditions, this scenario and seed")
    st.toggle("Show the three ablations (Full with one mechanism off)", key="show_ablations")
    runs = ctx.all_runs if ctx.show_ablations else {c: r for c, r in ctx.all_runs.items() if c not in ABLATIONS}
    chart(figures.cumulative_served(runs, ctx.t), "cumulative-served")
    served = ", ".join(f"{figures.condition_label(c)} {replay.snapshot_at(r, ctx.t).counts.care_started_cum}"
                       for c, r in sorted(runs.items(), key=lambda kv: replay.condition_sort_key(kv[0])) if r.snapshots)
    if served:
        st.caption(f"Victims whose care had started by minute {ctx.t:g}: {served}.")
    rows = replay.final_metrics_rows(runs)
    labelled = [{"metric": figures.METRIC_LABELS.get(r["metric"], r["metric"].replace("_", " ").capitalize())}
                | {figures.condition_label(k): metric_text(r["metric"], v) for k, v in r.items() if k != "metric"}
                for r in rows]
    table(labelled, "No final metrics.")
    cross_seed(ctx)


# --- Page -----------------------------------------------------------------------------------------


def render_tabs(ctx: Context) -> None:
    """The five tabs, each opening with one line on what it shows."""
    renderers = (render_map, render_resources, render_agents, render_negotiation, render_kpis)
    tabs = st.tabs(list(TAB_NAMES), key="tab", bind="query-params")  # stays put across reruns; linkable
    for tab, intro, render in zip(tabs, TAB_INTROS, renderers, strict=True):
        if tab.open:  # only the open tab runs, so an autoplay tick redraws one tab, not five
            with tab:
                st.caption(intro)
                render(ctx)


def render_empty(results_dir: Path, summary: pd.DataFrame) -> None:
    """Shown when no run logs exist."""
    st.info(f"No run logs found under `{results_dir}/runs`. Generate some from the project root:\n\n"
            f"`{CLI_HINT}`\n\nor point the `{RESULTS_ENV}` environment variable (or the sidebar) "
            "at another results folder.")
    if not summary.empty:
        cross_seed(Context(runs={}, all_runs={}, summary=summary, backend="", t=0.0))


def masthead() -> None:
    """Project name, what the page is, and the terms it uses (folded)."""
    st.title(APP_TITLE)
    st.markdown(f'<p class="subtitle">{APP_SUBTITLE}</p>', unsafe_allow_html=True)
    with st.expander("What the conditions and measures mean"):
        st.markdown(GLOSSARY)


def join_and(parts: Sequence[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``."""
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def baseline_name(baseline: str) -> str:
    """A baseline with what sets it apart, e.g. "B0 greedy + cues (same information, no agents)"."""
    hint = BASELINE_HINTS.get(baseline)
    return f"{figures.condition_label(baseline)} ({hint})" if hint else figures.condition_label(baseline)


def verdict_sentence(rows: Sequence[replay.VerdictRow], baseline: str) -> str:
    """One sentence grouping the measures by how Full compared with ``baseline``."""
    groups = {v: [VERDICT_LABELS[r.metric] for r in rows if r.verdict == v] for v in VERDICT_PHRASES}
    parts = [f"{VERDICT_PHRASES[v]} on {join_and(labels)}" for v, labels in groups.items() if labels]
    # Clauses are split by semicolons: each one already joins its measures with "and".
    return f"Against {baseline_name(baseline)}, Full negotiation {'; '.join(parts)}."


def verdict_diff(row: replay.VerdictRow) -> str:
    """Full minus baseline in the measure's own unit."""
    if is_share(row.metric):
        return f"{100 * row.mean_diff:+.0f} pp"
    if row.metric == "survival_weighted_score":
        return f"{row.mean_diff:+.3f}"
    unit = " min" if row.metric.endswith("_min") else ""
    return f"{row.mean_diff:+.1f}{unit}"


def verdict_cell(row: replay.VerdictRow | None, both: tuple[float, float] | None) -> str:
    """HTML of one verdict cell: verdict in words, mean difference, the two means, seed counts."""
    if row is None:
        return '<td><div class="note">No paired data.</div></td>'
    scores = f"Full {metric_text(row.metric, both[0])} vs {metric_text(row.metric, both[1])}. " if both else ""
    p = "p < 0.01" if row.p < 0.01 else f"p = {row.p:.2f}"
    # The words always carry the verdict; the colour only repeats it.
    return (f'<td><div class="word {VERDICT_TONES[row.verdict]}">{row.verdict.capitalize()}</div>'
            f'<div class="num">{verdict_diff(row)}</div>'
            f'<div class="note">{scores}Better on {row.better} of {row.n} seeds, worse on {row.worse} ({p})</div></td>')


def verdict_grid(grid: Mapping[str, Sequence[replay.VerdictRow]],
                 means: Mapping[str, Mapping[str, tuple[float, float]]]) -> str:
    """HTML table of Full against every baseline (rows) on every verdict measure (columns).

    Args:
        grid: Baseline to its verdict rows, fairest baseline first.
        means: Baseline to the cross-seed means of Full and that baseline, by metric.

    Returns:
        A table in a box that scrolls sideways on its own on a narrow screen.
    """
    metrics = [m for m in replay.VERDICT_METRICS if any(r.metric == m for rows in grid.values() for r in rows)]
    head = "".join(
        f'<th scope="col">{VERDICT_LABELS[m][0].upper()}{VERDICT_LABELS[m][1:]}'
        f'<span>{"lower" if m in LOWER_IS_BETTER else "higher"} is better</span></th>' for m in metrics)
    body = ""
    for baseline, rows in grid.items():
        by_metric = {r.metric: r for r in rows}
        hint = BASELINE_HINTS.get(baseline, "")
        body += (f'<tr><th scope="row">vs {figures.condition_label(baseline)}<span>{hint}</span></th>'
                 + "".join(verdict_cell(by_metric.get(m), means[baseline].get(m)) for m in metrics) + "</tr>")
    return (f'<div class="vgrid-wrap" role="region" aria-label="Full negotiation against each baseline" tabindex="0">'
            f'<table class="vgrid"><thead><tr><th scope="col">Full negotiation</th>{head}</tr></thead>'
            f"<tbody>{body}</tbody></table></div>")


def verdict_means(summary: pd.DataFrame, scenario: str, backend: str, baseline: str) -> dict[str, tuple[float, float]]:
    """Cross-seed means of Full and the baseline per verdict metric, from the summary."""
    if summary.empty:
        return {}
    rows = summary[(summary["scenario"] == scenario) & (summary["backend"] == backend)]
    mean = {(r["condition"], r["metric"]): float(r["mean"]) for r in rows.to_dict("records")}
    return {m: (mean[("full", m)], mean[(baseline, m)]) for m in replay.VERDICT_METRICS
            if ("full", m) in mean and (baseline, m) in mean}


def render_verdict(paired: pd.DataFrame, summary: pd.DataFrame, scenario: str, backend: str) -> None:
    """What coordination changed in this scenario: Full against every baseline, paired by seed.

    All baselines at once, fairest first, so the headline never rests on the most favourable one.
    """
    grid = {b: rows for b in replay.verdict_baselines(paired, scenario, backend)
            if (rows := replay.verdict_rows(paired, scenario, backend, b))}
    if not grid:
        return
    st.header(f"What coordination changed in the {scenario} scenario")
    sentences = "".join(f"<li>{verdict_sentence(rows, b)}</li>" for b, rows in grid.items())
    st.markdown(f'<ul class="verdict-text">{sentences}</ul>', unsafe_allow_html=True)
    means = {b: verdict_means(summary, scenario, backend, b) for b in grid}
    st.markdown(verdict_grid(grid, means), unsafe_allow_html=True)
    n = min(r.n for rows in grid.values() for r in rows)
    caveat = (f" With {n} seeds the sign test cannot reach p < 0.05, so read these as directions only."
              if n < SMALL_SAMPLE else "")
    st.caption(f"Each cell: mean of Full minus that baseline over the seeds both ran (each seed is one generated "
               f"world run under both), then both means. \"Clearly\" means the exact sign test gives p < 0.05, "
               f"\"tended to\" p < {replay.VERDICT_TREND_P:g}.{caveat}")


def header(selection: Selection, runs: Sequence[replay.RunLog]) -> None:
    """Heading naming the replayed scenario and condition(s); the run identity below it."""
    start = runs[0].start
    title = f"Replay: {start.scenario.capitalize()} scenario, {figures.condition_label(selection.condition_a)}"
    if selection.condition_b:
        title += f" vs {figures.condition_label(selection.condition_b)}"
    st.header(title)
    ids = " and ".join(r.start.run_id for r in runs)
    st.caption(f"{backend_label(start.backend)}, seed {start.seed}. Run {ids}.")


def situation_tags(run: replay.RunLog, t: float) -> str:
    """HTML of the situation bar: patients waiting by triage tag, then free ambulances and beds."""
    snap = replay.snapshot_at(run, t)
    waiting = [v for i in snap.view.incidents for v in i.victims if v.status is VictimStatus.WAITING]
    summary = replay.resource_summary(snap.view)
    # Past deadline among the RED victims counted here (still on scene), so the note never exceeds the number.
    deadlines = {v.victim_id: v.deadline_min for v in run.end.outcomes.victims} if run.end else {}
    overdue = sum(v.triage.value == "RED" and (deadlines.get(v.victim_id) or math.inf) < t for v in waiting)
    tags = [
        (figures.TRIAGE_COLORS[tag], f"{tag} <span>{meaning}</span>",
         sum(v.triage.value == tag for v in waiting),
         f"waiting on scene, <b>{overdue} past deadline</b>" if tag == "RED" and overdue else "waiting on scene",
         False)
        for tag, meaning in SITUATION_TRIAGE
    ]
    # A resource that has run out keeps its neutral band (a coloured band would read as a sixth triage tag);
    # its number turns dark red and the note says so in words.
    none_left = "<b>none free</b> of"
    tags += [
        (figures.MUTED, "Ambulances free", summary.ambulances_available,
         f"{none_left if summary.ambulances_available == 0 else 'of'} {summary.ambulances_in_service}",
         summary.ambulances_available == 0),
        (figures.MUTED, "ER beds free", summary.beds_free,
         f"{none_left if summary.beds_free == 0 else 'of'} {summary.er_capacity}, {summary.queue} queued",
         summary.beds_free == 0),
    ]
    cells = "".join(
        f'<div class="sittag{" out" if out else ""}" style="--tag:{color}"><div class="kind">{kind}</div>'
        f'<div class="num">{num}</div><div class="note">{note}</div></div>'
        for color, kind, num, note, out in tags
    )
    return f'<div class="sitbar" role="group" aria-label="Situation at minute {t:g}">{cells}</div>'


def situation_bar(ctx: Context) -> None:
    """The state of the city at the replay minute, per displayed condition."""
    horizon = replay.horizon_of(next(iter(ctx.runs.values())))
    st.caption(f"Situation at minute **{ctx.t:g}** of {horizon:g}")
    for condition, run in ctx.runs.items():
        if len(ctx.runs) > 1:
            st.markdown(f"**{figures.condition_label(condition)}**")
        st.markdown(situation_tags(run, ctx.t), unsafe_allow_html=True)


def replay_body(selection: Selection, summary: pd.DataFrame, playing: bool) -> None:
    """Playback controls, situation bar and tabs (a fragment, re-run every second while playing)."""
    all_runs = {c: load(ref) for c, ref in selection.refs.items()}
    shown = [selection.condition_a] + ([selection.condition_b] if selection.condition_b else [])
    runs = {c: all_runs[c] for c in shown}
    backend = runs[selection.condition_a].start.backend
    # Sticky band (SITUATION_CSS) for one run; two situation bars would cover half the screen.
    with st.container(key="playback" if len(runs) == 1 else None):
        t = time_controls(runs[selection.condition_a], playing)
        ctx = Context(runs, all_runs, summary, backend, t)
        situation_bar(ctx)
    render_tabs(ctx)


def main() -> None:
    """Entry point executed by Streamlit on every rerun."""
    st.set_page_config(page_title=APP_TITLE, page_icon=":material/emergency:", layout="wide")
    st.markdown(SITUATION_CSS, unsafe_allow_html=True)
    masthead()
    groups = SidebarGroups.create()
    folders = results_folders(groups.source.text_input(
        "Results folders", value=os.environ.get(RESULTS_ENV, DEFAULT_RESULTS_DIRS), key="results_dir",
        help="Comma-separated. results = rule-based agents (441 runs); results_llm = LLM agents (40 runs)."))
    found = {folder: cached_refs(str(folder)) for folder in folders}
    refs = [ref for folder_refs in found.values() for ref in folder_refs]
    if not refs:
        first = folders[0] if folders else Path(DEFAULT_RESULTS_DIRS.split(",")[0])
        render_empty(first, cached_summary(str(first)))
        return
    selection = sidebar(groups, refs)
    # Summary and verdict come from the folder that holds the chosen backend's runs.
    home = next(f for f, folder_refs in found.items() if selection.refs[selection.condition_a] in folder_refs)
    with st.spinner("Loading the run…"):
        summary, paired = cached_summary(str(home)), cached_paired(str(home))
        primary = load(selection.refs[selection.condition_a])
        shown = [primary] + ([load(selection.refs[selection.condition_b])] if selection.condition_b else [])
        for ref in selection.refs.values():  # the Outcomes tab compares every condition of this seed
            load(ref)
    render_verdict(paired, summary, primary.start.scenario, primary.start.backend)
    header(selection, shown)
    playing = bool(st.session_state.get("autoplay"))
    st.fragment(replay_body, run_every=AUTOPLAY_INTERVAL_S if playing else None)(selection, summary, playing)


main()
