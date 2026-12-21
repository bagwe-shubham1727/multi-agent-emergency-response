"""Shared machinery of the agent coordinator: agent calls, case desk, engine application.

Split out of ``coordinator.py`` (see that module for the protocol). Holds the
per-decision-point context, the agent caller with validation fallbacks, the
case desk for Resource Allocation, and the services bundle the phases share.
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from emergency_sim.control import ProtocolError
from emergency_sim.control.bus import MessageBus
from emergency_sim.control.cases import (
    NO_FEASIBLE_ALTERNATIVE,
    CasePlan,
    OptionPlan,
    unit_by_id,
)
from emergency_sim.control.conditions import NegotiationConfig
from emergency_sim.control.observations import (
    allocation_input,
)
from emergency_sim.control.validation import (
    Validated,
    validate_allocation,
)
from emergency_sim.domain.actions import Action, ActionCheck
from emergency_sim.domain.agent_io import (
    AllocationOutput,
)
from emergency_sim.domain.base import AgentIOModel
from emergency_sim.domain.enums import (
    AgentRole,
    TriggerKind,
)
from emergency_sim.domain.log_records import AgentCallRecord, FallbackNote
from emergency_sim.domain.messages import (
    ALLOCATION_AGENT,
)
from emergency_sim.domain.ports import DecisionBackend, EnginePort, EventSink
from emergency_sim.domain.views import PublicView, UnitView
from emergency_sim.policies.allocation import allocate
from emergency_sim.policies.params import PolicyParams

LOGGER = logging.getLogger(__name__)

MAX_ERROR_CHARS = 300


@dataclass
class Point:
    """Per-decision-point context with a refreshable view.

    Attributes:
        t_min: Decision-point time (stamped on every message and record).
        triggers: Trigger kinds of the point (sorted, unique).
        port: Engine access.
        view: Latest public view.
        deterioration_age: Minutes since each deteriorated victim was first
            seen (``DeteriorationLog``), for the victims' RED windows.
    """

    t_min: float
    triggers: tuple[TriggerKind, ...]
    port: EnginePort
    view: PublicView
    deterioration_age: Mapping[str, float] = field(default_factory=dict)

    def refresh(self) -> PublicView:
        """Re-reads the view after actions were applied.

        Returns:
            The new view.
        """
        self.view = self.port.view()
        return self.view

    def unit(self, unit_id: str) -> UnitView:
        """Returns a unit of the current view.

        Args:
            unit_id: Unit id.

        Returns:
            The unit.

        Raises:
            ProtocolError: If unknown.
        """
        return unit_by_id(self.view, unit_id)


class AgentCaller:
    """Runs agent calls: backend, semantic validation, ``AgentCallRecord``."""

    def __init__(self, backend: DecisionBackend, sink: EventSink, params: PolicyParams) -> None:
        """Creates the caller.

        Args:
            backend: Offline or LLM backend.
            sink: Destination of the call records.
            params: Policy parameters (for the fallback policies).
        """
        self._backend = backend
        self._sink = sink
        self._params = params

    def call[I: AgentIOModel, O: AgentIOModel](
        self,
        point: Point,
        agent: str,
        role: AgentRole,
        payload: I,
        output_type: type[O],
        policy: Callable[[I, PolicyParams], O],
        validate: Callable[[O, O], Validated[O]],
    ) -> O:
        """Calls one agent and returns its validated output.

        Args:
            point: Decision-point context.
            agent: Agent name.
            role: Agent role.
            payload: Input payload.
            output_type: Expected output class.
            policy: The role's offline policy (fallback source).
            validate: Semantic validation ``(agent_output, policy_output)``.

        Returns:
            The output to act on (agent output with invalid parts replaced).
        """
        decision = self._backend.decide(agent, payload)
        fallback = policy(payload, self._params)
        notes: list[FallbackNote] = []
        if decision.source == "policy_fallback":
            detail = (decision.error or "")[:MAX_ERROR_CHARS]
            notes.append(FallbackNote(scope="call", key=None, rule="backend_fallback", detail=detail))
        if isinstance(decision.output, output_type):
            result = validate(decision.output, fallback)
            output, notes = result.output, notes + list(result.notes)
        else:
            output = fallback
            detail = f"expected {output_type.__name__}, got {type(decision.output).__name__}"
            notes.append(FallbackNote(scope="call", key=None, rule="wrong_output_type", detail=detail))
        self._sink.emit(AgentCallRecord(
            t_min=point.t_min, agent=agent, role=role, triggers=point.triggers,
            backend=self._backend.label, input=payload.model_dump(mode="json"),
            output=output.model_dump(mode="json"), source=decision.source,
            tool_calls=decision.tool_calls, fallbacks=tuple(notes), usage=decision.usage,
            latency_ms=decision.latency_ms,
        ))
        if notes:
            LOGGER.info("%s output partly replaced: %s", agent, [n.rule for n in notes])
        return output


@dataclass(frozen=True)
class Choice:
    """Resource Allocation's choice for one case.

    Attributes:
        plan: The chosen option's plan.
        rationale: Why (``"no feasible alternative"`` if auto-resolved).
    """

    plan: OptionPlan
    rationale: str


class CaseDesk:
    """Resolves cases: auto-resolves single-option cases, one RA call for the rest."""

    def __init__(self, caller: AgentCaller) -> None:
        """Creates the desk.

        Args:
            caller: Agent caller.
        """
        self._caller = caller

    def decide(self, point: Point, plans: Sequence[CasePlan]) -> dict[str, Choice]:
        """Chooses an option for every case that has at least one.

        Args:
            point: Decision-point context.
            plans: Case plans.

        Returns:
            Choice per case id (cases without options are absent).

        Raises:
            ProtocolError: If Resource Allocation leaves a case undecided.
        """
        choices: dict[str, Choice] = {}
        contested = []
        for plan in sorted(plans, key=lambda p: p.case.case_id):
            if plan.needs_arbitration:
                contested.append(plan)
            elif plan.plans:
                choices[plan.case.case_id] = Choice(plan.plans[0], NO_FEASIBLE_ALTERNATIVE)
        if not contested:
            return choices
        payload = allocation_input(point.view, [p.case for p in contested])
        output = self._caller.call(
            point, ALLOCATION_AGENT, AgentRole.ALLOCATION, payload, AllocationOutput, allocate,
            lambda out, pol: validate_allocation(out, payload, pol),
        )
        decided = {d.case_id: d for d in output.decisions}
        for plan in contested:
            decision = decided.get(plan.case.case_id)
            if decision is None:
                raise ProtocolError(f"{plan.case.case_id} left undecided")
            choices[plan.case.case_id] = Choice(plan.plan(decision.chosen_option_id), decision.rationale)
        return choices


def apply_all(port: EnginePort, actions: Sequence[Action], actor: str) -> ActionCheck | None:
    """Checks every action first, then applies them in order.

    Args:
        port: Engine access.
        actions: Actions to apply together.
        actor: Agent name.

    Returns:
        None if all were applied, else the first failing check (nothing is
        applied when a pre-check fails).
    """
    for action in actions:
        check = port.check(action)
        if not check.ok:
            return check
    for action in actions:
        check = port.apply(action, actor)
        if not check.ok:
            return check
    return None


def rejection_text(check: ActionCheck) -> str:
    """Formats an engine rejection for a rationale.

    Args:
        check: The failed check.

    Returns:
        Short text.
    """
    return f"engine rejected: {check.reason} {check.detail}".strip()


@dataclass(frozen=True)
class Services:
    """Collaborators shared by the phases of one coordinator."""

    bus: MessageBus
    caller: AgentCaller
    desk: CaseDesk
    config: NegotiationConfig
    params: PolicyParams
