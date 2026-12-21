"""Phase B of the agent coordinator: one Dispatch call, orders and UNIT_CONTENTION cases.

See ``coordinator.py`` for the protocol and message conventions.
"""

import logging
from collections.abc import Mapping, Sequence

from emergency_sim.control.caller import (
    Choice,
    Point,
    Services,
    rejection_text,
)
from emergency_sim.control.cases import (
    CasePlan,
    contention_cases,
    diversion_case,
)
from emergency_sim.control.needs import has_unmet_need, incident_needs
from emergency_sim.control.observations import (
    dispatch_input,
)
from emergency_sim.control.validation import (
    validate_dispatch,
)
from emergency_sim.domain.actions import Action, DispatchUnit
from emergency_sim.domain.agent_io import (
    DispatchOutput,
    IncidentNeed,
    PriorityReport,
    UnitOrder,
)
from emergency_sim.domain.enums import (
    AgentRole,
    AmbulanceType,
    MessageType,
    Resolution,
    UnitStatus,
)
from emergency_sim.domain.messages import (
    ALLOCATION_AGENT,
    BROADCAST,
    DISPATCH_AGENT,
    CommitAction,
    DispatchAction,
    Message,
    ResolveAction,
)
from emergency_sim.policies.dispatch import dispatch as dispatch_policy

LOGGER = logging.getLogger(__name__)


class DispatchPhase:
    """Phase B: one Dispatch call, orders, and UNIT_CONTENTION cases."""

    def __init__(self, svc: Services, ctx: Point, board: Mapping[str, PriorityReport]) -> None:
        """Prepares the phase.

        Args:
            svc: Shared collaborators.
            ctx: Decision-point context.
            board: Priority reports aged to now.
        """
        self._svc = svc
        self._ctx = ctx
        self._needs = incident_needs(ctx.view, board, svc.params)

    def run(self) -> dict[str, tuple[str, ...]] | None:
        """Runs the phase.

        Returns:
            Hospital ranking per loaded unit, or None if Dispatch was not called.
        """
        if not self._needed():
            return None
        svc, ctx = self._svc, self._ctx
        payload = dispatch_input(ctx.view, self._needs, svc.config, ctx.deterioration_age)
        output = svc.caller.call(
            ctx, DISPATCH_AGENT, AgentRole.DISPATCH, payload, DispatchOutput, dispatch_policy,
            lambda out, pol: validate_dispatch(out, payload, pol, svc.params),
        )
        self._apply_orders(output.orders)
        if output.contentions or output.diversions:
            self._unit_cases(output)
        return {p.unit_id: tuple(p.hospital_ranking) for p in output.transports}

    def _needed(self) -> bool:
        """Tells whether Dispatch has anything to decide.

        Returns:
            True on an unmet need with a free unit, a possible diversion, or
            a unit awaiting a destination.
        """
        units = self._ctx.view.units
        free = any(u.status is UnitStatus.AVAILABLE for u in units)
        unmet = any(has_unmet_need(n, self._svc.params) for n in self._needs)
        als_short = any(n.als_needed > n.als_en_route for n in self._needs)
        als_en_route = any(
            u.unit_type == AmbulanceType.ALS and u.status is UnitStatus.EN_ROUTE_SCENE for u in units
        )
        diversion = self._svc.config.allow_diversion and als_short and als_en_route
        awaiting = any(u.status is UnitStatus.AWAITING_DESTINATION for u in units)
        return (unmet and free) or diversion or awaiting

    def _apply_orders(self, orders: Sequence[UnitOrder]) -> None:
        """Applies dispatch orders and sends one INFORM per incident.

        Args:
            orders: Validated orders.
        """
        sent: dict[str, list[UnitOrder]] = {}
        for order in orders:
            action = DispatchUnit(unit_id=order.unit_id, incident_id=order.incident_id)
            check = self._ctx.port.apply(action, DISPATCH_AGENT)
            if check.ok:
                sent.setdefault(order.incident_id, []).append(order)
            else:
                LOGGER.warning("dispatch order rejected: %s (%s)", action, check.reason)
        bus = self._svc.bus
        for incident_id in sorted(sent):
            units = sent[incident_id]
            bus.send(
                t_min=self._ctx.t_min, sender=DISPATCH_AGENT, recipient=BROADCAST,
                type=MessageType.INFORM, incident_id=incident_id,
                action=DispatchAction(unit_ids=tuple(o.unit_id for o in units)),
                rationale="; ".join(o.rationale for o in units),
                conversation_id=bus.incident_conversation(incident_id),
            )
        if sent:
            self._ctx.refresh()

    def _unit_cases(self, output: DispatchOutput) -> None:
        """Escalates contention flags and diversion requests, then commits RA's choices.

        Args:
            output: Validated dispatch output.
        """
        svc, ctx = self._svc, self._ctx
        needs: dict[str, IncidentNeed] = {n.incident_id: n for n in self._needs}
        plans = contention_cases(svc.bus.new_case_id, ctx.view, output.contentions, needs, svc.params) + [
            diversion_case(svc.bus.new_case_id(), ctx.view, req, needs, svc.params)
            for req in sorted(output.diversions, key=lambda d: d.unit_id)
        ]
        escalations = {plan.case.case_id: self._escalate(plan) for plan in plans}
        choices = svc.desk.decide(ctx, plans)
        for plan in plans:
            self._commit(plan, choices[plan.case.case_id], escalations[plan.case.case_id])
        ctx.refresh()

    def _escalate(self, plan: CasePlan) -> Message:
        """Sends the ESCALATE of a UNIT_CONTENTION case in a new conversation.

        Args:
            plan: The case plan.

        Returns:
            The ESCALATE message.
        """
        case = plan.case
        return self._svc.bus.send(
            t_min=self._ctx.t_min, sender=DISPATCH_AGENT, recipient=ALLOCATION_AGENT,
            type=MessageType.ESCALATE, incident_id=case.incident_id,
            action=ResolveAction(
                case_id=case.case_id, case_kind=case.kind,
                option_ids=tuple(o.option_id for o in case.options),
            ),
            rationale=case.summary, conversation_id=self._svc.bus.new_conversation(),
        )

    def _commit(self, plan: CasePlan, choice: Choice, escalation: Message) -> None:
        """Applies RA's choice for a UNIT_CONTENTION case and sends the COMMIT.

        Actions are applied one by one (the alternatives are independent);
        rejected ones are dropped from the COMMIT and named in its rationale.
        If every action failed, an INFORM carrying the attempted actions and
        ``ENGINE_REJECTED`` is sent instead.

        Args:
            plan: The case plan.
            choice: RA's choice.
            escalation: The ESCALATE message answered.
        """
        applied: list[Action] = []
        rejected: list[str] = []
        for action in choice.plan.actions:
            check = self._ctx.port.apply(action, ALLOCATION_AGENT)
            if check.ok:
                applied.append(action)
            else:
                rejected.append(rejection_text(check))
        refused = bool(choice.plan.actions) and not applied
        resolution = Resolution.ENGINE_REJECTED if refused else choice.plan.resolution
        rationale = "; ".join([choice.rationale, *rejected])
        self._svc.bus.send(
            t_min=self._ctx.t_min, sender=ALLOCATION_AGENT, recipient=DISPATCH_AGENT,
            type=MessageType.INFORM if refused else MessageType.COMMIT,
            incident_id=escalation.incident_id,
            action=CommitAction(
                case_id=plan.case.case_id, option_id=choice.plan.option.option_id,
                actions=tuple(choice.plan.actions if refused else applied), resolution=resolution,
            ),
            rationale=rationale, in_reply_to=escalation.message_id,
            conversation_id=escalation.conversation_id,
        )
