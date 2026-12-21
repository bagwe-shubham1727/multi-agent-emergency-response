"""Agent coordinator: the contract-net protocol of B1, Full and the ablations.

Plan section 5.4. Per decision point:

* **Phase A, assessment.** One Incident Assessment call for every open
  incident that is new, newly triaged, has a deteriorated victim or just had
  patients loaded (its waiting set changed); one
  PRIORITY_REPORT per incident (assessment -> dispatch).
* **Phase B, dispatch.** One Dispatch call when some incident has an unmet
  need and a unit is free, a diversion is possible, or a unit awaits a
  destination. Orders are applied (INFORM per incident); contention flags and
  diversion requests become UNIT_CONTENTION cases (ESCALATE -> RA -> COMMIT).
* **Phase C, transport negotiation.** Each loaded unit owns a thread and
  walks its hospital ranking for at most ``max_rounds`` rounds: PROPOSE ->
  ACCEPT / REJECT / COUNTER (-> REQUEST or ESCALATE -> RA -> COMMIT or
  REJECT). Units left without a destination get a NO_ACCEPTING_HOSPITAL case
  (escalation allowed) or a FORCED_ADMISSION (otherwise, e.g. B1).

Message conventions (relied on by metrics and the dashboard):

* Every resolution is carried by a ``CommitAction`` in ``proposed_action``:
  ACCEPT (``ACCEPTED`` / ``ACCEPTED_AFTER_REJECT``), COMMIT (``RA_COMMIT``,
  ``KEPT_ASSIGNMENT``, ``COUNTER_GRANTED``), RA's REJECT of a counter
  (``COUNTER_DECLINED``) and INFORM (``FORCED_ADMISSION``,
  ``ENGINE_REJECTED``). A hospital's REJECT carries a ``DeclineAction``.
* An outcome the engine refused is always an INFORM whose ``CommitAction``
  carries the attempted actions and ``ENGINE_REJECTED``. A COMMIT carries
  only actions the engine applied (a partly refused contention commit lists
  the applied ones and names the refused ones in its rationale).
* Conversations: one per loaded unit's transport thread (including the
  counter and no-accepting cases it spawns), one per UNIT_CONTENTION case, and
  one per incident for round-0 PRIORITY_REPORT / dispatch INFORM messages.
"""


from emergency_sim.control import ProtocolError
from emergency_sim.control.bus import MessageBus
from emergency_sim.control.caller import (
    AgentCaller,
    CaseDesk,
    Point,
    Services,
)
from emergency_sim.control.conditions import NegotiationConfig
from emergency_sim.control.dispatch_phase import DispatchPhase
from emergency_sim.control.negotiation import TransportNegotiation
from emergency_sim.control.observations import (
    DeteriorationLog,
    assessment_input,
)
from emergency_sim.control.validation import (
    validate_assessment,
)
from emergency_sim.domain.agent_io import (
    AssessmentOutput,
    PriorityReport,
)
from emergency_sim.domain.enums import (
    AgentRole,
    IncidentStatus,
    MessageType,
    TriggerKind,
)
from emergency_sim.domain.messages import (
    ASSESSMENT_AGENT,
    DISPATCH_AGENT,
    AssessAction,
)
from emergency_sim.domain.ports import DecisionBackend, EnginePort, EventSink
from emergency_sim.domain.views import DecisionPoint
from emergency_sim.policies.assessment import assess
from emergency_sim.policies.params import PolicyParams

ASSESSMENT_TRIGGERS = frozenset({
    TriggerKind.NEW_INCIDENT,
    TriggerKind.SCENE_TRIAGED,
    TriggerKind.DETERIORATION,
    TriggerKind.PATIENTS_LOADED,
})
"""Triggers that make an incident's priority report stale.

A report describes the incident's waiting victims, so loading patients (which
removes them from the scene) makes it stale just like triage or deterioration.
"""


class AgentCoordinator:
    """B1/Full controller; implements ``domain.ports.Controller``."""

    def __init__(
        self,
        backend: DecisionBackend,
        config: NegotiationConfig,
        sink: EventSink,
        params: PolicyParams,
    ) -> None:
        """Creates the coordinator.

        Args:
            backend: Agent backend (offline policy models or LLM).
            config: Negotiation config of the condition.
            sink: Destination of message and agent-call records.
            params: Policy parameters.

        Raises:
            ProtocolError: If ``config.max_rounds`` is not positive.
        """
        if config.max_rounds < 1:
            raise ProtocolError(f"max_rounds must be >= 1, got {config.max_rounds}")
        caller = AgentCaller(backend, sink, params)
        self._services = Services(MessageBus(sink), caller, CaseDesk(caller), config, params)
        self._board: dict[str, PriorityReport] = {}
        self._assessed_at: dict[str, float] = {}
        self._deteriorations = DeteriorationLog()

    def handle(self, point: DecisionPoint, port: EnginePort) -> None:
        """Runs phases A, B and C for one decision point.

        Args:
            point: The decision point.
            port: Engine access.
        """
        triggers = tuple(sorted({t.kind for t in point.triggers}))
        view = port.view()
        ctx = Point(point.t_min, triggers, port, view, self._deteriorations.observe(view))
        self._assess(ctx, point)
        rankings = DispatchPhase(self._services, ctx, self._aged_board(ctx.t_min)).run()
        if rankings is not None:
            TransportNegotiation(self._services, ctx, rankings).run()

    def _aged_board(self, t_min: float) -> dict[str, PriorityReport]:
        """Returns the board with each deadline aged to ``t_min``.

        Args:
            t_min: Current time.

        Returns:
            Reports by incident id.
        """
        return {
            iid: report.model_copy(update={
                "deadline_in_min": round(report.deadline_in_min - (t_min - self._assessed_at[iid]), 1)
            })
            for iid, report in self._board.items()
        }

    def _incidents_to_assess(self, ctx: Point, point: DecisionPoint) -> list[str]:
        """Selects the open incidents whose assessment is missing or stale.

        Args:
            ctx: Decision-point context.
            point: The decision point.

        Returns:
            Sorted incident ids.
        """
        open_ids = {i.incident_id for i in ctx.view.incidents if i.status is IncidentStatus.OPEN}
        victim_incident = {v.victim_id: v.incident_id for i in ctx.view.incidents for v in i.victims}
        stale = {iid for iid in open_ids if iid not in self._board}
        for trigger in point.triggers:
            if trigger.kind not in ASSESSMENT_TRIGGERS:
                continue
            if trigger.incident_id is not None:
                stale.add(trigger.incident_id)
            stale.update(victim_incident[v] for v in trigger.victim_ids if v in victim_incident)
        return sorted(stale & open_ids)

    def _assess(self, ctx: Point, point: DecisionPoint) -> None:
        """Phase A: assesses incidents and broadcasts PRIORITY_REPORTs.

        Args:
            ctx: Decision-point context.
            point: The decision point.
        """
        ids = self._incidents_to_assess(ctx, point)
        if not ids:
            return
        svc = self._services
        payload = assessment_input(ctx.view, ids, ctx.deterioration_age)
        output = svc.caller.call(
            ctx, ASSESSMENT_AGENT, AgentRole.ASSESSMENT, payload, AssessmentOutput, assess,
            lambda out, pol: validate_assessment(out, payload, pol),
        )
        for report in output.reports:
            self._board[report.incident_id] = report
            self._assessed_at[report.incident_id] = ctx.t_min
            svc.bus.send(
                t_min=ctx.t_min, sender=ASSESSMENT_AGENT, recipient=DISPATCH_AGENT,
                type=MessageType.PRIORITY_REPORT, incident_id=report.incident_id,
                action=AssessAction(
                    urgency=report.urgency, suspected_red=report.suspected_red,
                    suspected_cardiac_arrest=report.suspected_cardiac_arrest,
                    est_patients=report.est_patients,
                    needed_capabilities=tuple(report.needed_capabilities),
                    als_units_needed=report.als_units_needed, deadline_in_min=report.deadline_in_min,
                ),
                rationale=report.rationale,
                conversation_id=svc.bus.incident_conversation(report.incident_id),
            )
