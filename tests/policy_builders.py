"""Builders for policy inputs (needs, units, staff, cases), shared by the policy, estimate and offline-runner tests."""

from collections.abc import Sequence

from emergency_sim.domain.agent_io import (
    AdmissionRequest,
    AllocationInput,
    AssessmentInput,
    CaseOption,
    DispatchInput,
    EscalationCase,
    HospitalBoardEntry,
    HospitalInput,
    IncidentNeed,
    IncidentReport,
    LoadedUnit,
    StaffMemberView,
    TriagedVictim,
    UnitStatusView,
)
from emergency_sim.domain.enums import (
    Capability,
    CaseKind,
    CounterCondition,
    StaffRole,
    Triage,
    UnitClass,
    UnitStatus,
    VictimStatus,
)

FULL_RESPONSES = ["ACCEPT", "REJECT", "COUNTER"]


ALL_CONDITIONS = [CounterCondition.FLOAT_DOCTOR, CounterCondition.FLOAT_NURSE, CounterCondition.RESERVE_RELEASE]


def make_victim(
    vid: str, triage: str, cap: str = "general", condition: str = "lacerations",
    status: VictimStatus = VictimStatus.WAITING, minutes_since_deterioration: float | None = None,
) -> TriagedVictim:
    """A triaged victim (not deteriorated unless ``minutes_since_deterioration`` is given)."""
    return TriagedVictim(
        victim_id=vid, triage=Triage(triage), condition=condition,
        required_capability=Capability(cap), status=status,
        minutes_since_deterioration=minutes_since_deterioration,
    )


def make_report(
    iid: str = "INC-01", incident_type: str = "fall", caller: str = "Caller reports someone hurt.",
    reported: int = 1, since: float = 0.0, victims: Sequence[TriagedVictim] = (),
) -> IncidentReport:
    """An incident report for the assessment agent."""
    return IncidentReport(
        incident_id=iid, incident_type=incident_type, t_report_min=0.0, minutes_since_report=since,
        x=5.0, y=5.0, intersection="Cedar St & 3rd Ave", reported_victims=reported, caller_report=caller,
        required_responder_capabilities=[], triaged_victims=list(victims),
    )


def make_assessment_input(*reports: IncidentReport) -> AssessmentInput:
    """An assessment payload."""
    return AssessmentInput(t_min=0.0, incidents=list(reports))


def make_need(iid: str, x: float, y: float, urgency: int = 50, **overrides: object) -> IncidentNeed:
    """An accessible incident need with no unmet ALS and one patient by default."""
    values: dict[str, object] = dict(
        incident_id=iid, x=x, y=y, urgency=urgency, suspected_red=False, suspected_cardiac_arrest=False,
        deadline_in_min=165.0, triaged=False, est_patients_remaining=1, red_waiting=0,
        ambulances_assigned=0, seats_en_route=0, als_en_route=0, als_needed=0, responder_caps_missing=[],
        access_wait_min=0.0,
    )
    values.update(overrides)
    return IncidentNeed.model_validate(values)


def make_ambulance(
    uid: str, kind: str, x: float, y: float, status: UnitStatus = UnitStatus.AVAILABLE,
    incident_id: str | None = None,
) -> UnitStatusView:
    """An ambulance (2 seats)."""
    return UnitStatusView(
        unit_id=uid, unit_class=UnitClass.AMBULANCE, unit_type=kind, capabilities=[], status=status,
        x=x, y=y, incident_id=incident_id, seats=2,
    )


def make_team(uid: str, caps: Sequence[str], x: float, y: float) -> UnitStatusView:
    """A free responder team."""
    return UnitStatusView(
        unit_id=uid, unit_class=UnitClass.RESPONDER, unit_type="test_team", capabilities=list(caps),
        status=UnitStatus.AVAILABLE, x=x, y=y, incident_id=None, seats=0,
    )


def make_board(hid: str, x: float, y: float, caps: Sequence[str], free: int, queue: int = 0) -> HospitalBoardEntry:
    """A bed board entry."""
    return HospitalBoardEntry(
        hospital_id=hid, x=x, y=y, capabilities=[Capability(c) for c in caps],
        beds_free_unreserved=free, queue_length=queue,
    )


def make_loaded(uid: str, x: float, y: float, victims: Sequence[TriagedVictim]) -> LoadedUnit:
    """A loaded unit awaiting a destination."""
    return LoadedUnit(unit_id=uid, incident_id="INC-01", x=x, y=y, victims=list(victims))


def make_dispatch_input(
    incidents: Sequence[IncidentNeed], units: Sequence[UnitStatusView],
    hospitals: Sequence[HospitalBoardEntry] = (), loaded: Sequence[LoadedUnit] = (),
    *, diversion: bool = False, escalation: bool = False,
) -> DispatchInput:
    """A dispatch payload."""
    return DispatchInput(
        t_min=10.0, incidents=list(incidents), units=list(units), hospitals=list(hospitals),
        loaded_units=list(loaded), allow_diversion=diversion, allow_escalation=escalation,
    )


def make_staff(
    sid: str, role: StaffRole, skills: Sequence[str], load: int = 0, max_patients: int = 4,
    on_shift: bool = True,
) -> StaffMemberView:
    """A staff member at the hospital."""
    return StaffMemberView(
        staff_id=sid, role=role, skills=list(skills), load=load, max_patients=max_patients,
        on_shift=on_shift, lent=False,
    )


def default_staff() -> list[StaffMemberView]:
    """One trauma doctor and one nurse, both idle."""
    return [
        make_staff("DR-1", StaffRole.DOCTOR, ("emergency", "trauma")),
        make_staff("RN-1", StaffRole.NURSE, ("emergency",), max_patients=3),
    ]


def make_request(pid: str, victims: Sequence[TriagedVictim]) -> AdmissionRequest:
    """An admission request."""
    return AdmissionRequest(
        proposal_id=pid, incident_id="INC-01", unit_id=f"AMB-{pid}", victims=list(victims), eta_min=6.0
    )


def make_hospital_input(
    requests: Sequence[AdmissionRequest], *, free: int = 4, reserve: int = 1,
    staff: Sequence[StaffMemberView] | None = None, caps: Sequence[str] = ("trauma", "general"),
    responses: Sequence[str] = FULL_RESPONSES, conditions: Sequence[CounterCondition] = ALL_CONDITIONS,
) -> HospitalInput:
    """A hospital payload (H1, 4 beds by default)."""
    return HospitalInput.model_validate(dict(
        t_min=10.0, hospital_id="H1", capabilities=list(caps), er_capacity=4, beds_occupied=4 - free,
        beds_reserved=0, beds_free_unreserved=free, critical_reserve=reserve, queue_length=0,
        waiting_for_staff=0, staff=list(default_staff() if staff is None else staff),
        requests=list(requests), allowed_responses=list(responses), allowed_counter_conditions=list(conditions),
    ))


def make_option(oid: str, utility: float, weight: float = 3.0) -> CaseOption:
    """A case option."""
    return CaseOption(option_id=oid, summary=oid, triage_weight=weight, slack_min=10.0, travel_min=5.0, utility=utility)


def make_case(cid: str, kind: CaseKind, options: Sequence[CaseOption]) -> EscalationCase:
    """An escalation case."""
    return EscalationCase(
        case_id=cid, kind=kind, incident_id="INC-01", hospital_id="H1", summary=cid, options=list(options)
    )


def make_allocation_input(*cases: EscalationCase) -> AllocationInput:
    """An allocation payload."""
    return AllocationInput(t_min=10.0, cases=list(cases), float_pool=[])
