"""Phase C of the agent coordinator: transport negotiation threads, counters and settlement.

See ``coordinator.py`` for the protocol and message conventions.
"""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from emergency_sim.control import ProtocolError
from emergency_sim.control.caller import (
    Choice,
    Point,
    Services,
    apply_all,
    rejection_text,
)
from emergency_sim.control.cases import (
    CasePlan,
    CounterContext,
    counter_case,
    hospital_eta,
    no_accepting_case,
)
from emergency_sim.control.needs import unit_victims
from emergency_sim.control.observations import (
    awaiting_units,
    find_hospital,
    hospital_input,
    triaged_victim,
)
from emergency_sim.control.validation import (
    validate_hospital,
)
from emergency_sim.domain.actions import ActionCheck, AssignTransport
from emergency_sim.domain.agent_io import (
    AdmissionRequest,
    AdmissionResponse,
    HospitalOutput,
)
from emergency_sim.domain.enums import (
    AgentRole,
    CounterCondition,
    MessageType,
    Resolution,
    StaffRole,
)
from emergency_sim.domain.messages import (
    ALLOCATION_AGENT,
    DISPATCH_AGENT,
    AdmitAction,
    CommitAction,
    ConditionalAdmitAction,
    DeclineAction,
    Message,
    ProposedAction,
    ResolveAction,
    StaffRequestAction,
    hospital_agent_name,
)
from emergency_sim.domain.public_rules import NURSE_SKILL
from emergency_sim.policies.hospital import hospital as hospital_policy

LOGGER = logging.getLogger(__name__)


@dataclass
class _Thread:
    """Transport negotiation state of one loaded unit.

    Attributes:
        unit_id: The loaded unit.
        incident_id: Incident its patients come from.
        ranking: Hospitals to propose, in order.
        conversation_id: Thread id.
        pointer: Index of the hospital to propose next.
        done: Whether a destination was committed.
        last_message_id: Latest message of the thread.
    """

    unit_id: str
    incident_id: str
    ranking: tuple[str, ...]
    conversation_id: str
    pointer: int = 0
    done: bool = False
    last_message_id: str | None = None

    @property
    def current(self) -> str | None:
        """The hospital to propose to next, or None when the ranking is exhausted."""
        return self.ranking[self.pointer] if self.pointer < len(self.ranking) else None


@dataclass(frozen=True)
class _Counter:
    """An open COUNTER awaiting Resource Allocation.

    Attributes:
        thread: The unit's thread.
        plan: The FLOAT_STAFF / RESERVE_RELEASE case.
        counter: The COUNTER message.
        request: The REQUEST or ESCALATE message to RA.
    """

    thread: _Thread
    plan: CasePlan
    counter: Message
    request: Message


@dataclass
class TransportNegotiation:
    """Phase C: rounds of PROPOSE / response / counter resolution, then settlement."""

    svc: Services
    ctx: Point
    rankings: Mapping[str, tuple[str, ...]]
    threads: list[_Thread] = field(default_factory=list)

    def run(self) -> None:
        """Runs up to ``max_rounds`` rounds, then settles units still without destination."""
        self.threads = self._open_threads()
        last_round = 1
        for rnd in range(1, self.svc.config.max_rounds + 1):
            active = [t for t in self.threads if not t.done and t.current is not None]
            if not active:
                break
            last_round = rnd
            counters: list[_Counter] = []
            # Grouped once per round: a unit moved on by one hospital waits for the next round.
            groups: dict[str, list[_Thread]] = {}
            for thread in sorted(active, key=lambda t: t.unit_id):
                if thread.current is not None:
                    groups.setdefault(thread.current, []).append(thread)
            for hospital_id in sorted(groups):
                counters += self._negotiate(hospital_id, groups[hospital_id], rnd)
                self.ctx.refresh()
            if counters:
                self._resolve_counters(counters, rnd)
        leftovers = [t for t in self.threads if not t.done]
        if leftovers:
            self._settle(leftovers, last_round)

    def _open_threads(self) -> list[_Thread]:
        """Opens one thread per unit awaiting a destination.

        Returns:
            Threads sorted by unit id.
        """
        threads = []
        for unit in awaiting_units(self.ctx.view):
            ranking = self.rankings.get(unit.unit_id)
            if ranking is None:
                LOGGER.warning("no transport plan for %s; engine guard will route it", unit.unit_id)
                continue
            victims = unit_victims(self.ctx.view, unit)
            incident_id = unit.incident_id or (victims[0].incident_id if victims else "")
            threads.append(_Thread(unit.unit_id, incident_id, ranking, self.svc.bus.new_conversation()))
        return threads

    def _send(
        self,
        thread: _Thread,
        rnd: int,
        *,
        sender: str,
        recipient: str,
        type: MessageType,
        action: ProposedAction,
        rationale: str,
        in_reply_to: str | None = None,
    ) -> Message:
        """Sends a message in a unit's thread and records it as the latest.

        Args:
            thread: The thread.
            rnd: Round number.
            sender: Sender agent.
            recipient: Recipient agent.
            type: Performative.
            action: Structured content.
            rationale: Reason.
            in_reply_to: Answered message id.

        Returns:
            The message.
        """
        message = self.svc.bus.send(
            t_min=self.ctx.t_min, sender=sender, recipient=recipient, type=type,
            incident_id=thread.incident_id, action=action, rationale=rationale,
            conversation_id=thread.conversation_id, in_reply_to=in_reply_to, round=rnd,
        )
        thread.last_message_id = message.message_id
        return message

    def _negotiate(self, hospital_id: str, group: Sequence[_Thread], rnd: int) -> list[_Counter]:
        """Proposes a group of units to one hospital and handles its answers.

        Args:
            hospital_id: The hospital.
            group: Threads currently pointing at it.
            rnd: Round number.

        Returns:
            The counters opened (Full only).
        """
        agent = hospital_agent_name(hospital_id)
        proposals = {self._propose(t, hospital_id, rnd): t for t in group}
        requests = [self._request(msg, t) for msg, t in proposals.items()]
        payload = hospital_input(self.ctx.view, hospital_id, requests, self.svc.config)
        output = self.svc.caller.call(
            self.ctx, agent, AgentRole.HOSPITAL, payload, HospitalOutput, hospital_policy,
            lambda out, pol: validate_hospital(out, payload, pol),
        )
        by_id = {msg.message_id: (msg, t) for msg, t in proposals.items()}
        counters = []
        for response in output.responses:
            proposal, thread = by_id[response.proposal_id]
            if response.response == "ACCEPT":
                self._accept(thread, proposal, hospital_id, response, rnd)
            elif response.response == "REJECT":
                self._reject(thread, proposal, response, rnd)
            else:
                counters.append(self._counter(thread, proposal, hospital_id, response, rnd))
        return counters

    def _propose(self, thread: _Thread, hospital_id: str, rnd: int) -> Message:
        """Sends a PROPOSE for one unit.

        Args:
            thread: The unit's thread.
            hospital_id: Target hospital.
            rnd: Round number.

        Returns:
            The PROPOSE message.
        """
        unit = self.ctx.unit(thread.unit_id)
        eta = hospital_eta(unit, find_hospital(self.ctx.view, hospital_id))
        return self._send(
            thread, rnd, sender=DISPATCH_AGENT, recipient=hospital_agent_name(hospital_id),
            type=MessageType.PROPOSE,
            action=AdmitAction(
                hospital_id=hospital_id, unit_id=unit.unit_id,
                victim_ids=unit.load_victim_ids, eta_min=eta,
            ),
            rationale=f"choice {thread.pointer + 1} of {len(thread.ranking)} for {unit.unit_id}, ETA {eta} min",
        )

    def _request(self, proposal: Message, thread: _Thread) -> AdmissionRequest:
        """Builds the hospital-facing admission request of a PROPOSE.

        Args:
            proposal: The PROPOSE message (its id is the proposal id).
            thread: The unit's thread.

        Returns:
            The request.
        """
        content = proposal.proposed_action
        if not isinstance(content, AdmitAction):
            raise ProtocolError(f"{proposal.message_id} is not an admission proposal")
        victims = unit_victims(self.ctx.view, self.ctx.unit(thread.unit_id))
        return AdmissionRequest(
            proposal_id=proposal.message_id, incident_id=thread.incident_id,
            unit_id=thread.unit_id, victims=[triaged_victim(v, self.ctx.deterioration_age) for v in victims],
            eta_min=content.eta_min,
        )

    def _accept(
        self, thread: _Thread, proposal: Message, hospital_id: str, response: AdmissionResponse, rnd: int
    ) -> None:
        """Applies an ACCEPT (reserved transport) or reports the engine rejection.

        Args:
            thread: The unit's thread.
            proposal: The PROPOSE answered.
            hospital_id: The hospital that accepted.
            response: The ACCEPT.
            rnd: Round number.
        """
        action = AssignTransport(unit_id=thread.unit_id, hospital_id=hospital_id, reserve_beds=True)
        check = self.ctx.port.apply(action, proposal.recipient)
        if check.ok:
            resolution = Resolution.ACCEPTED if thread.pointer == 0 else Resolution.ACCEPTED_AFTER_REJECT
            msg_type, rationale = MessageType.ACCEPT, response.rationale
            thread.done = True
            self.ctx.refresh()
        else:
            resolution, msg_type, rationale = Resolution.ENGINE_REJECTED, MessageType.INFORM, rejection_text(check)
            thread.pointer += 1
        self._send(
            thread, rnd, sender=proposal.recipient, recipient=DISPATCH_AGENT, type=msg_type,
            action=CommitAction(case_id=None, option_id=None, actions=(action,), resolution=resolution),
            rationale=rationale, in_reply_to=proposal.message_id,
        )

    def _reject(self, thread: _Thread, proposal: Message, response: AdmissionResponse, rnd: int) -> None:
        """Sends a REJECT and moves the unit to its next hospital.

        Args:
            thread: The unit's thread.
            proposal: The PROPOSE answered.
            response: The REJECT.
            rnd: Round number.
        """
        thread.pointer += 1
        self._send(
            thread, rnd, sender=proposal.recipient, recipient=DISPATCH_AGENT, type=MessageType.REJECT,
            action=DeclineAction(reason=response.reason), rationale=response.rationale,
            in_reply_to=proposal.message_id,
        )

    def _counter(
        self, thread: _Thread, proposal: Message, hospital_id: str, response: AdmissionResponse, rnd: int
    ) -> _Counter:
        """Sends a COUNTER and the REQUEST / ESCALATE that opens its case.

        Args:
            thread: The unit's thread.
            proposal: The PROPOSE answered.
            hospital_id: The hospital that countered.
            response: The COUNTER (validated: condition allowed, skill consistent).
            rnd: Round number.

        Returns:
            The open counter.
        """
        if response.counter_condition is None:
            raise ProtocolError(f"COUNTER without condition for {proposal.message_id}")
        unit = self.ctx.unit(thread.unit_id)
        condition, skill = response.counter_condition, response.counter_skill
        if condition is CounterCondition.FLOAT_NURSE:
            skill = skill or NURSE_SKILL
        counter = self._send(
            thread, rnd, sender=proposal.recipient, recipient=DISPATCH_AGENT, type=MessageType.COUNTER,
            action=ConditionalAdmitAction(
                hospital_id=hospital_id, unit_id=unit.unit_id, victim_ids=unit.load_victim_ids,
                condition=condition, skill=skill,
            ),
            rationale=response.rationale, in_reply_to=proposal.message_id,
        )
        plan = counter_case(self.ctx.view, CounterContext(
            self.svc.bus.new_case_id(), unit, tuple(unit_victims(self.ctx.view, unit)),
            thread.incident_id, hospital_id, condition, skill, self.ctx.deterioration_age,
        ), self.svc.params)
        return _Counter(thread, plan, counter, self._open_case(thread, plan, counter, rnd))

    def _open_case(self, thread: _Thread, plan: CasePlan, counter: Message, rnd: int) -> Message:
        """Sends REQUEST (float staff) or ESCALATE (reserve release) to RA.

        Args:
            thread: The unit's thread.
            plan: The counter's case.
            counter: The COUNTER message.
            rnd: Round number.

        Returns:
            The message sent to Resource Allocation.

        Raises:
            ProtocolError: If the counter is not a COUNTER, or is a reserve
                release while escalation is disabled (validation must have
                removed it).
        """
        case, content = plan.case, counter.proposed_action
        if not isinstance(content, ConditionalAdmitAction):
            raise ProtocolError(f"{counter.message_id} is not a COUNTER")
        if content.condition is CounterCondition.RESERVE_RELEASE:
            if not self.svc.config.allow_escalation:
                raise ProtocolError(f"{counter.message_id}: reserve release needs escalation")
            msg_type = MessageType.ESCALATE
            action: ResolveAction | StaffRequestAction = ResolveAction(
                case_id=case.case_id, case_kind=case.kind,
                option_ids=tuple(o.option_id for o in case.options),
            )
        else:
            msg_type = MessageType.REQUEST
            role = StaffRole.DOCTOR if content.condition is CounterCondition.FLOAT_DOCTOR else StaffRole.NURSE
            action = StaffRequestAction(
                hospital_id=content.hospital_id, role=role, skill=content.skill or NURSE_SKILL
            )
        return self._send(
            thread, rnd, sender=counter.sender, recipient=ALLOCATION_AGENT, type=msg_type,
            action=action, rationale=f"{case.case_id}: {case.summary}", in_reply_to=counter.message_id,
        )

    def _resolve_counters(self, counters: Sequence[_Counter], rnd: int) -> None:
        """Runs Resource Allocation on the round's counters and commits the outcome.

        Args:
            counters: Open counters of this round.
            rnd: Round number.
        """
        choices = self.svc.desk.decide(self.ctx, [c.plan for c in counters])
        for counter in sorted(counters, key=lambda c: c.plan.case.case_id):
            choice = choices[counter.plan.case.case_id]
            failure = None
            if choice.plan.grants:
                failure = apply_all(self.ctx.port, choice.plan.actions, ALLOCATION_AGENT)
                if failure is None:
                    self._grant(counter, choice, rnd)
                    continue
            self._decline(counter, choice, rnd, failure)
        self.ctx.refresh()

    def _grant(self, counter: _Counter, choice: Choice, rnd: int) -> None:
        """Sends the two COMMITs of a granted counter (to the hospital and to dispatch).

        Args:
            counter: The counter.
            choice: RA's (applied) choice.
            rnd: Round number.
        """
        commit = CommitAction(
            case_id=counter.plan.case.case_id, option_id=choice.plan.option.option_id,
            actions=choice.plan.actions, resolution=Resolution.COUNTER_GRANTED,
        )
        thread = counter.thread
        self._send(thread, rnd, sender=ALLOCATION_AGENT, recipient=counter.counter.sender,
                   type=MessageType.COMMIT, action=commit, rationale=choice.rationale,
                   in_reply_to=counter.request.message_id)
        self._send(thread, rnd, sender=ALLOCATION_AGENT, recipient=DISPATCH_AGENT,
                   type=MessageType.COMMIT, action=commit, rationale=choice.rationale,
                   in_reply_to=counter.counter.message_id)
        thread.done = True

    def _decline(self, counter: _Counter, choice: Choice, rnd: int, failure: ActionCheck | None) -> None:
        """Closes a counter that was not granted and moves the unit to its next hospital.

        RA's decline is a REJECT carrying ``COUNTER_DECLINED``. A grant the
        engine refused follows the engine-refusal convention instead: an
        INFORM carrying the attempted actions and ``ENGINE_REJECTED``.

        Args:
            counter: The counter.
            choice: RA's choice (a decline, or a grant the engine refused).
            rnd: Round number.
            failure: The engine rejection of a granted option, if any.
        """
        counter.thread.pointer += 1
        if failure is not None:
            msg_type, rationale = MessageType.INFORM, rejection_text(failure)
            outcome = CommitAction(
                case_id=counter.plan.case.case_id, option_id=choice.plan.option.option_id,
                actions=choice.plan.actions, resolution=Resolution.ENGINE_REJECTED,
            )
        else:
            decline = next((p for p in counter.plan.plans if not p.grants), choice.plan)
            msg_type, rationale = MessageType.REJECT, choice.rationale
            outcome = CommitAction(
                case_id=counter.plan.case.case_id, option_id=decline.option.option_id,
                actions=(), resolution=Resolution.COUNTER_DECLINED,
            )
        self._send(
            counter.thread, rnd, sender=ALLOCATION_AGENT, recipient=counter.counter.sender,
            type=msg_type, action=outcome, rationale=rationale,
            in_reply_to=counter.request.message_id,
        )

    def _settle(self, leftovers: Sequence[_Thread], rnd: int) -> None:
        """Places units that no hospital accepted.

        Args:
            leftovers: Threads still without destination.
            rnd: Last round number.
        """
        if self.svc.config.allow_escalation:
            self._no_accepting(leftovers, rnd)
        else:
            for thread in leftovers:
                self._force(thread, rnd)

    def _force(self, thread: _Thread, rnd: int) -> None:
        """B1 rule: unreserved transport to the top-ranked hospital (FORCED_ADMISSION).

        Args:
            thread: The unit's thread.
            rnd: Last round number.
        """
        if not thread.ranking:
            LOGGER.warning("%s has no capable hospital; engine guard will route it", thread.unit_id)
            return
        action = AssignTransport(unit_id=thread.unit_id, hospital_id=thread.ranking[0], reserve_beds=False)
        check = self.ctx.port.apply(action, DISPATCH_AGENT)
        resolution = Resolution.FORCED_ADMISSION if check.ok else Resolution.ENGINE_REJECTED
        self._send(
            thread, rnd, sender=DISPATCH_AGENT, recipient=hospital_agent_name(thread.ranking[0]),
            type=MessageType.INFORM,
            action=CommitAction(case_id=None, option_id=None, actions=(action,), resolution=resolution),
            rationale="no hospital accepted; forced admission to the top-ranked hospital"
            if check.ok else rejection_text(check),
            in_reply_to=thread.last_message_id,
        )
        thread.done = check.ok

    def _no_accepting(self, leftovers: Sequence[_Thread], rnd: int) -> None:
        """Full rule: NO_ACCEPTING_HOSPITAL cases decided by Resource Allocation.

        Args:
            leftovers: Threads still without destination.
            rnd: Last round number.
        """
        plans: list[tuple[_Thread, CasePlan, Message]] = []
        for thread in leftovers:
            unit = self.ctx.unit(thread.unit_id)
            plan = no_accepting_case(
                self.svc.bus.new_case_id(), self.ctx.view, unit,
                unit_victims(self.ctx.view, unit), thread.incident_id, self.svc.params,
                self.ctx.deterioration_age,
            )
            if not plan.plans:
                LOGGER.warning("%s has no capable hospital; engine guard will route it", unit.unit_id)
                continue
            escalation = self._send(
                thread, rnd, sender=DISPATCH_AGENT, recipient=ALLOCATION_AGENT, type=MessageType.ESCALATE,
                action=ResolveAction(
                    case_id=plan.case.case_id, case_kind=plan.case.kind,
                    option_ids=tuple(o.option_id for o in plan.case.options),
                ),
                rationale=plan.case.summary, in_reply_to=thread.last_message_id,
            )
            plans.append((thread, plan, escalation))
        choices = self.svc.desk.decide(self.ctx, [p for _, p, _ in plans])
        for thread, plan, escalation in plans:
            self._commit_destination(thread, plan, choices[plan.case.case_id], escalation, rnd)

    def _commit_destination(
        self, thread: _Thread, plan: CasePlan, choice: Choice, escalation: Message, rnd: int
    ) -> None:
        """Applies RA's destination (retrying without reservation if beds raced) and COMMITs.

        Args:
            thread: The unit's thread.
            plan: The NO_ACCEPTING_HOSPITAL case.
            choice: RA's choice.
            escalation: The ESCALATE answered.
            rnd: Last round number.
        """
        (action,) = choice.plan.actions
        if not isinstance(action, AssignTransport):
            raise ProtocolError(f"{plan.case.case_id} option is not a transport")
        check = self.ctx.port.apply(action, ALLOCATION_AGENT)
        if not check.ok and action.reserve_beds:
            action = action.model_copy(update={"reserve_beds": False})
            check = self.ctx.port.apply(action, ALLOCATION_AGENT)
        self._send(
            thread, rnd, sender=ALLOCATION_AGENT, recipient=DISPATCH_AGENT,
            type=MessageType.COMMIT if check.ok else MessageType.INFORM,
            action=CommitAction(
                case_id=plan.case.case_id, option_id=choice.plan.option.option_id, actions=(action,),
                resolution=Resolution.RA_COMMIT if check.ok else Resolution.ENGINE_REJECTED,
            ),
            rationale=choice.rationale if check.ok else rejection_text(check),
            in_reply_to=escalation.message_id,
        )
        thread.done = check.ok
        self.ctx.refresh()
