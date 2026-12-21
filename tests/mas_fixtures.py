"""Hospital fixtures shared by the offline-runner and backend-fallback tests."""

from emergency_sim.domain.agent_io import (
    HospitalInput,
)
from emergency_sim.domain.enums import VictimStatus
from tests import factories
from tests.policy_builders import (
    make_hospital_input,
    make_request,
    make_victim,
)

HOSPITALS = (
    factories.hospital("H1", 6.0, 13.5, ("trauma", "burns", "neuro", "cardiac", "general"), er_capacity=14, reserve=2),
    factories.hospital("H2", 14.5, 12.0, ("cardiac", "neuro", "trauma", "general"), er_capacity=10),
    factories.hospital("H3", 12.0, 4.0, ("pediatric", "general"), er_capacity=8),
)


def hospital_payload(hospital_id: str) -> HospitalInput:
    red = make_request("P-0002", [make_victim("V1", "RED", status=VictimStatus.LOADED)])
    yellow = make_request("P-0001", [make_victim("V2", "YELLOW", status=VictimStatus.LOADED)])
    return make_hospital_input([red, yellow], free=1, reserve=1, caps=("general",)).model_copy(
        update={"hospital_id": hospital_id}
    )
