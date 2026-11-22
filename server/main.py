"""FastAPI app: health, scenario list and offline simulation runs.

Vercel routes ``/api/*`` here (see ``vercel.json``); locally run
``.venv/bin/uvicorn server.main:app --reload``.
"""

from __future__ import annotations

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel, Field

from emergency_sim.domain.enums import Condition
from emergency_sim.domain.outcomes import RunMetrics
from emergency_sim.evaluation.runner import RunSpec, run_id, run_simulation

ScenarioName = Literal["normal", "surge", "constrained"]
SCENARIOS: tuple[ScenarioName, ...] = ("normal", "surge", "constrained")

app = FastAPI(title="Emergency Response MAS API", version="0.3.0", docs_url="/api/docs", openapi_url="/api/openapi.json")


class RunRequest(BaseModel):
    """One offline run; LLM runs are not served live (they take minutes and cost money)."""

    scenario: ScenarioName
    condition: Condition
    seed: int = Field(default=7380, ge=1, le=999_999)


class RunResponse(BaseModel):
    run_id: str
    scenario: ScenarioName
    condition: Condition
    seed: int
    metrics: RunMetrics


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/scenarios")
def scenarios() -> dict[str, list[str]]:
    return {"scenarios": list(SCENARIOS), "conditions": [c.value for c in Condition]}


@app.post("/api/runs")
def create_run(req: RunRequest) -> RunResponse:
    # Sync def: FastAPI runs it in a worker thread, so the ~2 s CPU-bound run does not block the loop.
    result = run_simulation(RunSpec(scenario=req.scenario, seed=req.seed, condition=req.condition))
    return RunResponse(
        run_id=run_id(result.spec, "offline"), scenario=req.scenario,
        condition=req.condition, seed=req.seed, metrics=result.metrics,
    )
