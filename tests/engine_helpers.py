"""Engine test helpers: build an engine, drive it and look up its state; shared by the engine test modules."""

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from emergency_sim import geo
from emergency_sim.domain.actions import Action, AssignTransport, DispatchUnit
from emergency_sim.domain.enums import (
    IncidentStatus,
    ResponderCapability,
    SimEventType,
    Triage,
    TriggerKind,
    UnitClass,
    UnitStatus,
    VictimStatus,
)
from emergency_sim.domain.log_records import LogRecord, SimEventRecord
from emergency_sim.domain.outcomes import RunOutcomes
from emergency_sim.domain.params import SimParams
from emergency_sim.domain.ports import Controller, EnginePort
from emergency_sim.domain.scenario import Scenario
from emergency_sim.domain.views import (
    DecisionPoint,
    IncidentView,
    PublicView,
    UnitView,
    VictimView,
)
from emergency_sim.engine import Engine
from emergency_sim.eventlog import MemoryEventSink

ACTOR = "test"


def make_engine(scenario: Scenario, params: SimParams | None = None) -> tuple[Engine, MemoryEventSink]:
    """Builds an engine with a fresh in-memory sink."""
    sink = MemoryEventSink()
    return Engine(scenario, params or SimParams(), sink), sink


def advance_until(
    engine: Engine, kind: TriggerKind, match: Callable[[DecisionPoint], bool] = lambda p: True
) -> DecisionPoint:
    """Advances (doing nothing at other points) until a point has a ``kind`` trigger."""
    while (point := engine.advance()) is not None:
        if any(t.kind is kind for t in point.triggers) and match(point):
            return point
    raise AssertionError(f"run ended without a {kind} trigger")


def run_to_end(engine: Engine) -> None:
    """Advances to the horizon without acting."""
    while engine.advance() is not None:
        pass


def events_of(sink: MemoryEventSink, kind: SimEventType) -> list[SimEventRecord]:
    """Sim events of one type, in log order."""
    return [r for r in sink.records if isinstance(r, SimEventRecord) and r.event is kind]


def unit_of(port: EnginePort, unit_id: str) -> UnitView:
    """The unit's current view."""
    return next(u for u in port.view().units if u.unit_id == unit_id)


def incident_of(port: EnginePort, incident_id: str) -> IncidentView:
    """The incident's current view."""
    return next(i for i in port.view().incidents if i.incident_id == incident_id)


def victim_of(port: EnginePort, victim_id: str) -> VictimView:
    """The victim's current view (its incident must be triaged)."""
    return next(v for i in port.view().incidents for v in i.victims if v.victim_id == victim_id)


def dispatch(engine: Engine, unit_id: str, incident_id: str) -> None:
    """Applies a dispatch that must be legal."""
    assert engine.apply(DispatchUnit(unit_id=unit_id, incident_id=incident_id), ACTOR).ok


def transport(engine: Engine, unit_id: str, hospital_id: str, reserve: bool = False) -> None:
    """Applies a transport that must be legal."""
    action = AssignTransport(unit_id=unit_id, hospital_id=hospital_id, reserve_beds=reserve)
    result = engine.apply(action, ACTOR)
    assert result.ok, result


STUB_ACTOR = "stub_nearest"


MAX_PRE_TRIAGE_AMBULANCES = 2


UnitFilter = Callable[[UnitView], bool]


def _eta(unit: UnitView, x: float, y: float) -> float:
    """Drive time of a unit to a point (no turnout)."""
    vehicle = "ambulance" if unit.unit_class is UnitClass.AMBULANCE else "responder"
    return geo.travel_time((unit.x, unit.y), (x, y), vehicle)


def _is_ambulance(unit: UnitView) -> bool:
    return unit.unit_class is UnitClass.AMBULANCE


def _is_als(unit: UnitView) -> bool:
    return _is_ambulance(unit) and unit.unit_type == "ALS"


class _Picker:
    """Takes the nearest matching free units for one incident."""

    def __init__(self, free: Mapping[str, UnitView], incident: IncidentView) -> None:
        self._pool = dict(free)
        self._incident = incident
        self.chosen: list[UnitView] = []

    def take(self, ok: UnitFilter) -> UnitView | None:
        options = [u for u in self._pool.values() if ok(u)]
        key = lambda u: (_eta(u, self._incident.x, self._incident.y), u.unit_id)  # noqa: E731
        best = min(options, key=key, default=None)
        if best is not None:
            self.chosen.append(best)
            del self._pool[best.unit_id]
        return best


@dataclass
class NearestUnitController:
    """Trivial controller: nearest free unit per need, nearest capable hospital.

    Attributes:
        reserve: Whether transports reserve beds when the hospital has room.
        transport: Whether to assign destinations at all (False leaves loaded
            units to the engine's liveness guard).
        actions: Every action applied, for inspection.
    """

    reserve: bool = True
    transport: bool = True
    actions: list[Action] = field(default_factory=list)

    def handle(self, point: DecisionPoint, port: EnginePort) -> None:
        """Assigns destinations, then dispatches free units to open incidents.

        Args:
            point: The decision point.
            port: The engine.
        """
        if self.transport:
            self._assign_destinations(port)
        self._dispatch_all(port)

    def _apply(self, port: EnginePort, action: Action) -> None:
        result = port.apply(action, STUB_ACTOR)
        assert result.ok, (action, result)
        self.actions.append(action)

    def _assign_destinations(self, port: EnginePort) -> None:
        view = port.view()
        victims = {v.victim_id: v for i in view.incidents for v in i.victims}
        for unit in view.units:
            if unit.status is not UnitStatus.AWAITING_DESTINATION:
                continue
            caps = {victims[v].required_capability for v in unit.load_victim_ids}
            capable = [h for h in port.view().hospitals if caps <= set(h.capabilities)]
            roomy = [h for h in capable if h.beds_free_unreserved >= len(unit.load_victim_ids)]
            best = min(roomy or capable, key=lambda h: (_eta(unit, h.x, h.y), h.hospital_id))
            reserve = self.reserve and bool(roomy)
            self._apply(port, AssignTransport(unit_id=unit.unit_id, hospital_id=best.hospital_id, reserve_beds=reserve))

    def _dispatch_all(self, port: EnginePort) -> None:
        view = port.view()
        free = {u.unit_id: u for u in view.units if u.status is UnitStatus.AVAILABLE}
        for incident in sorted(view.incidents, key=lambda i: (i.t_report_min, i.incident_id)):
            if incident.status is IncidentStatus.OPEN:
                for unit in self._needs(view, incident, free):
                    del free[unit.unit_id]
                    self._apply(port, DispatchUnit(unit_id=unit.unit_id, incident_id=incident.incident_id))

    def _needs(self, view: PublicView, incident: IncidentView, free: Mapping[str, UnitView]) -> list[UnitView]:
        units = {u.unit_id: u for u in view.units}
        assigned = [units[u] for u in incident.assigned_unit_ids]
        picker = _Picker(free, incident)
        _pick_responders(incident, assigned, picker)
        ambulances = [u for u in assigned if _is_ambulance(u)]
        if incident.triaged:
            _pick_ambulances_after_triage(incident, ambulances, picker)
        else:
            want = min(MAX_PRE_TRIAGE_AMBULANCES, max(1, math.ceil(incident.reported_victims / 2)))
            for _ in range(want - len(ambulances)):
                picker.take(_is_ambulance)
        return picker.chosen


def _pick_responders(incident: IncidentView, assigned: list[UnitView], picker: _Picker) -> None:
    """One nearest team per required capability not present or en route."""
    covered = set(incident.responder_capabilities_present)
    for unit in assigned:
        covered |= {ResponderCapability(c) for c in unit.capabilities}
    for cap in incident.required_responder_capabilities:
        if cap not in covered and (team := picker.take(lambda u, c=cap: c in u.capabilities)) is not None:
            covered |= {ResponderCapability(c) for c in team.capabilities}


def _pick_ambulances_after_triage(incident: IncidentView, ambulances: list[UnitView], picker: _Picker) -> None:
    """One ALS per waiting RED, then any ambulance until seats cover the waiting victims."""
    waiting = [v for v in incident.victims if v.status is VictimStatus.WAITING]
    reds = sum(v.triage is Triage.RED for v in waiting)
    for _ in range(reds - sum(_is_als(u) for u in ambulances)):
        picker.take(_is_als)
    seats = sum(u.seats for u in [*ambulances, *picker.chosen])
    useful: UnitFilter = lambda u: _is_ambulance(u) and (_is_als(u) or reds < len(waiting))  # noqa: E731
    while seats < len(waiting) and (unit := picker.take(useful)) is not None:
        seats += unit.seats


@dataclass(frozen=True)
class RunResult:
    """Result of ``run_engine``."""

    engine: Engine
    records: tuple[LogRecord, ...]
    outcomes: RunOutcomes
    points: int
    violations: tuple[tuple[float, str], ...]


def run_engine(
    scenario: Scenario,
    controller: Controller | None = None,
    *,
    params: SimParams | None = None,
    check_invariants: bool = True,
) -> RunResult:
    """Runs a scenario to the horizon.

    Args:
        scenario: Scenario.
        controller: Controller; defaults to ``NearestUnitController()``.
        params: Engine parameters; defaults to ``SimParams()``.
        check_invariants: Whether to collect invariant violations after every
            ``advance()`` and every ``handle()``.

    Returns:
        The engine, its log, outcomes, number of decision points and violations.
    """
    sink = MemoryEventSink()
    engine = Engine(scenario, params or SimParams(), sink)
    controller = controller or NearestUnitController()
    violations: list[tuple[float, str]] = []
    points = 0
    while (point := engine.advance()) is not None:
        points += 1
        if check_invariants:
            violations += [(engine.now, v) for v in engine.check_invariants()]
        controller.handle(point, engine)
        if check_invariants:
            violations += [(engine.now, v) for v in engine.check_invariants()]
    if check_invariants:
        violations += [(engine.now, v) for v in engine.check_invariants()]
    return RunResult(engine, sink.records, engine.outcomes(), points, tuple(violations))
