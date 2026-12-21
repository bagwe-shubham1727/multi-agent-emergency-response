"""Public game rules shared by the engine, the controllers and the metrics.

These rules are part of the published game (plan sections 4.3-4.4), so the engine
that enforces them and the controllers that plan around them import the same
definitions instead of keeping copies that could drift apart.
"""

from collections.abc import Iterable
from typing import Final

from emergency_sim.domain.agent_io import IncidentNeed
from emergency_sim.domain.enums import Capability, ResponderCapability, StaffRole

CARDIAC_ARREST_CONDITION: Final = "cardiac arrest"
"""Condition with the short care window that gets field care from an ALS on scene."""

EMERGENCY_SKILL: Final = "emergency"
"""Skill every ER doctor and nurse has; doctors use it for ``general`` patients."""

NURSE_SKILL: Final = EMERGENCY_SKILL
"""The only skill the engine checks when it picks a nurse (section 4.4)."""

HEAVY_ACCESS_CAPABILITIES: Final = frozenset({
    ResponderCapability.EXTRICATION,
    ResponderCapability.HEAVY_RESCUE,
    ResponderCapability.FIRE_SUPPRESSION,
    ResponderCapability.HAZMAT,
})
"""Required capabilities whose work delays scene access by ``heavy_access_min``."""

DECON_COVERED_BY: Final = ResponderCapability.HAZMAT
"""A hazmat team on scene also covers decontamination."""


def effective_capabilities(present: Iterable[str]) -> set[str]:
    """Returns responder capabilities with hazmat also covering decontamination.

    Args:
        present: Capabilities of the teams considered (enum members or their
            string values; ``ResponderCapability`` is a ``StrEnum``).

    Returns:
        The effective set used by the access rule.
    """
    effective = set(present)
    if DECON_COVERED_BY in effective:
        effective.add(ResponderCapability.DECONTAMINATION)
    return effective


def doctor_skill(capability: Capability) -> str:
    """Doctor skill a patient needs: ``"emergency"`` for general, else the capability.

    Args:
        capability: The patient's required capability.

    Returns:
        The skill name.
    """
    return EMERGENCY_SKILL if capability is Capability.GENERAL else str(capability)


def assignable_skills(role: StaffRole, skills: Iterable[str]) -> frozenset[str]:
    """Skills under which the engine may give a staff member a new patient.

    Nurses are picked by ``NURSE_SKILL`` only; doctors by any skill they hold.
    So an off-shift member is held over only if, for one of these skills, no
    on-shift colleague of the same role at the hospital has it.

    Args:
        role: Doctor or nurse.
        skills: The member's skills.

    Returns:
        The skills that count for eligibility and the holdover rule.
    """
    held = frozenset(skills)
    return held & {NURSE_SKILL} if role is StaffRole.NURSE else held


def non_red_waiting(need: IncidentNeed) -> int:
    """Waiting patients a BLS may carry at a triaged scene (a BLS cannot carry RED).

    Args:
        need: The incident's need.

    Returns:
        ``est_patients_remaining - red_waiting``, never negative.
    """
    return max(0, need.est_patients_remaining - need.red_waiting)
