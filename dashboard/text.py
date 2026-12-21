"""Pure text and formatting helpers of the dashboard (no Streamlit calls).

Split out of ``app.py`` so they can be unit-tested without running the app.
"""

import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

import pandas as pd

from dashboard import figures, replay
from emergency_sim.domain.enums import VictimStatus
from emergency_sim.evaluation.report import HIGHER_IS_BETTER

SITUATION_TRIAGE: Final = (("RED", "immediate"), ("YELLOW", "delayed"), ("GREEN", "minor"))

VERDICT_LABELS: Final = {
    "survival_weighted_score": "survival score", "red_in_window_rate": "RED treated in time",
    "response_time_mean_min": "response time", "unserved_critical": "RED never treated",
}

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

PERCENT_PATTERN: Final = "{:.0%}"

SNAKE_CASE: Final = re.compile(r"[a-z]+(?:_[a-z0-9]+)+")

AGENT_IDS: Final = frozenset({"incident_assessment", "dispatch", "resource_allocation"})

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


def neighbour(times: Sequence[int], t: int, forward: bool) -> int | None:
    """The next (or previous) decision minute after (or before) ``t``, or None at the end."""
    later = [x for x in times if x > t] if forward else [x for x in times if x < t]
    return (later[0] if forward else later[-1]) if later else None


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


def fmt_value(value: float | None, pattern: str) -> str:
    """Formats a KPI value; '—' for None."""
    return "—" if value is None else pattern.format(value)


def metric_text(metric: str, value: Any) -> str:
    """One metric value for a table: shares as %, the survival score to 3 places, else 1 place."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "—"
    if figures.is_share_metric(metric):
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


def beds_summary(view: Any) -> str:
    """The ER-bed chart in one sentence: occupied and reserved beds per hospital, and the queue."""
    beds = "; ".join(f"{h.hospital_id} {h.beds_occupied} of {h.er_capacity} occupied, {h.beds_reserved} reserved"
                     for h in view.hospitals)
    return f"ER beds: {beds}. {sum(h.queue_length for h in view.hospitals)} queued for a bed."


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0f}%"


def utilisation_summary(run: replay.RunLog, t: float) -> str:
    """The utilisation chart in one sentence: each resource's share in use at minute ``t``."""
    rows = [r for r in run.utilisation if r["t"] <= t]
    if not rows:
        return "No utilisation recorded yet."
    use = ", ".join(f"{name if name.startswith('ER') else name.lower()} {_pct(rows[-1][name])}"
                    for name in replay.UTILISATION_SERIES)
    return f"In use at minute {rows[-1]['t']:g}: {use}."


def agent_title(agent: str) -> str:
    """A person-readable agent name: ``hospital_H1`` -> "Hospital H1", ``dispatch`` -> "Dispatch"."""
    if agent.startswith("hospital_"):
        return f"Hospital {agent.removeprefix('hospital_')}"
    return agent.replace("_", " ").capitalize()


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
    if figures.is_share_metric(row.metric):
        return f"{100 * row.mean_diff:+.0f} pp"
    if row.metric == "survival_weighted_score":
        return f"{row.mean_diff:+.3f}"
    unit = " min" if row.metric.endswith("_min") else ""
    return f"{row.mean_diff:+.1f}{unit}"


def verdict_cell(row: replay.VerdictRow | None) -> str:
    """HTML of one verdict cell: verdict in words, mean difference, the two means, seed counts."""
    if row is None:
        return '<td><div class="note">No paired data.</div></td>'
    # Both means come from the same paired seeds as the difference, so Full - baseline = the difference shown.
    scores = f"Full {metric_text(row.metric, row.mean_full)} vs {metric_text(row.metric, row.mean_baseline)}. "
    p = "p < 0.01" if row.p < 0.01 else f"p = {row.p:.2f}"
    # The words always carry the verdict; the colour only repeats it.
    return (f'<td><div class="word {VERDICT_TONES[row.verdict]}">{row.verdict.capitalize()}</div>'
            f'<div class="num">{verdict_diff(row)}</div>'
            f'<div class="note">{scores}Better on {row.better} of {row.n} seeds, worse on {row.worse} ({p})</div></td>')


def verdict_grid(grid: Mapping[str, Sequence[replay.VerdictRow]]) -> str:
    """HTML table of Full against every baseline (rows) on every verdict measure (columns).

    Args:
        grid: Baseline to its verdict rows, fairest baseline first.

    Returns:
        A table in a box that scrolls sideways on its own on a narrow screen.
    """
    metrics = [m for m in replay.VERDICT_METRICS if any(r.metric == m for rows in grid.values() for r in rows)]
    head = "".join(
        f'<th scope="col">{VERDICT_LABELS[m][0].upper()}{VERDICT_LABELS[m][1:]}'
        f'<span>{"higher" if m in HIGHER_IS_BETTER else "lower"} is better</span></th>' for m in metrics)
    body = ""
    for baseline, rows in grid.items():
        by_metric = {r.metric: r for r in rows}
        hint = BASELINE_HINTS.get(baseline, "")
        body += (f'<tr><th scope="row">vs {figures.condition_label(baseline)}<span>{hint}</span></th>'
                 + "".join(verdict_cell(by_metric.get(m)) for m in metrics) + "</tr>")
    return (f'<div class="vgrid-wrap" role="region" aria-label="Full negotiation against each baseline" tabindex="0">'
            f'<table class="vgrid"><thead><tr><th scope="col">Full negotiation</th>{head}</tr></thead>'
            f"<tbody>{body}</tbody></table></div>")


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
