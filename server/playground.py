"""Agent playground: re-run one recorded agent decision with the visitor's own OpenAI key.

The input is the exact payload the agent saw in a recorded LLM run (read from that run's
event log in Blob), so the visitor's answer can be set beside the recorded one. The key is
used for one request on a client built for it and is never stored, logged or echoed.
"""

from __future__ import annotations

import json
import threading
from functools import lru_cache
from typing import Any, Literal, get_args

import httpx
import openai
from agents import ModelSettings, OpenAIResponsesModel, RunConfig

from emergency_sim.mas.backend import LLM_MAX_TURNS, SdkBackend, build_agent
from emergency_sim.mas.specs import agent_specs, specs_by_name
from emergency_sim.policies.params import PolicyParams
from emergency_sim.scenarios import scenario_for

# The one model allowlist: the API validates against it and serves it to the web client.
Model = Literal["gpt-4.1-mini", "gpt-4.1", "gpt-4.1-nano"]
MODELS: tuple[str, ...] = get_args(Model)
# A visitor waits on one decision, so each request gets 20 s (the grid allows 60); with LLM_MAX_TURNS turns
# that stays inside Vercel's 300 s function limit. Two calls at a time per instance leave threads for reads.
PLAYGROUND_REQUEST_TIMEOUT_S = 20.0
_SLOTS = threading.BoundedSemaphore(2)


class PlaygroundError(Exception):
    """A failure safe to show the visitor (never contains the key)."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


# Above the 40 recorded LLM runs, so cycling through every run cannot defeat the cache (each miss is ~3.5 MB from Blob).
@lru_cache(maxsize=64)
def _hospitals(scenario: str, seed: int) -> Any:
    """Seeds other than the committed one are regenerated from scratch, so build each once per instance."""
    return scenario_for(scenario, seed).hospitals


@lru_cache(maxsize=64)
def agent_calls(events_url: str) -> dict[int, dict[str, Any]]:
    """Recorded agent calls of one run by seq; the URL comes from the run store, never the client."""
    try:
        res = httpx.get(events_url, timeout=15)
        res.raise_for_status()
    except httpx.HTTPError:
        raise PlaygroundError(502, "could not read this run's event log") from None
    calls = {}
    for line in res.text.splitlines():
        if '"agent_call"' in line:  # skip json.loads on the other ~90% of lines
            ev = json.loads(line)
            if ev["kind"] == "agent_call":
                calls[ev["seq"]] = ev
    return calls


def summary(call: dict[str, Any]) -> dict[str, Any]:
    return {"seq": call["seq"], "t_min": call["t_min"], "agent": call["agent"], "triggers": call["triggers"],
            "source": call["source"]}


def decide(run: dict[str, Any], seq: int, api_key: str, model: str) -> dict[str, Any]:
    """Runs the agent of recorded call ``seq`` on its recorded input with the visitor's key."""
    # The slot covers the event-log fetch and scenario rebuild too, so a flood of fake keys is shed
    # before it spends CPU; each call pins a worker thread for up to minutes.
    if not _SLOTS.acquire(blocking=False):
        raise PlaygroundError(503, "the playground is busy; try again in a minute")
    try:
        return _decide(run, seq, api_key, model)
    finally:
        _SLOTS.release()


def _decide(run: dict[str, Any], seq: int, api_key: str, model: str) -> dict[str, Any]:
    if not run.get("events_url") or not run["backend"].startswith("llm"):
        raise PlaygroundError(400, "only recorded LLM runs with an event log can be replayed")
    call = agent_calls(run["events_url"]).get(seq)
    if call is None:
        raise PlaygroundError(404, f"run has no agent call with seq {seq}")

    params = PolicyParams()
    hospitals = _hospitals(run["scenario"], run["seed"])
    specs = agent_specs(hospitals, params, dispatch_hints=run["backend"].startswith("llm-assist"))
    spec = specs_by_name(specs).get(call["agent"])
    if spec is None:
        raise PlaygroundError(404, f"agent {call['agent']!r} no longer exists in this version")
    client = openai.AsyncOpenAI(api_key=api_key, max_retries=0)
    agent = build_agent(spec, OpenAIResponsesModel(model=model, openai_client=client),
                        ModelSettings(timeout=PLAYGROUND_REQUEST_TIMEOUT_S))
    # Tracing off: the default exporter would send traces with the server's own key.
    backend = SdkBackend(f"playground-{model}", [spec], {spec.name: agent}, params,
                         run_config=RunConfig(tracing_disabled=True, workflow_name="ems-playground"),
                         max_turns=LLM_MAX_TURNS, fallback_on_error=False, measure_latency=True)
    try:
        decision = backend.decide(spec.name, spec.input_type.model_validate(call["input"]))
    except openai.AuthenticationError:
        raise PlaygroundError(401, "OpenAI rejected this API key") from None
    except openai.PermissionDeniedError:
        raise PlaygroundError(403, f"this key cannot use {model}") from None
    except openai.RateLimitError:
        raise PlaygroundError(429, "OpenAI rate limit or quota reached for this key") from None
    except Exception as error:  # message may quote the request; report only the kind
        raise PlaygroundError(502, f"the agent call failed ({type(error).__name__})") from None

    return {
        **summary(call),
        "model": model,
        "input": call["input"],
        "recorded": {"output": call["output"], "tool_calls": call["tool_calls"], "usage": call["usage"],
                     "latency_ms": call["latency_ms"], "backend": call["backend"]},
        "yours": {"output": decision.output.model_dump(mode="json"),
                  "tool_calls": [t.model_dump(mode="json") for t in decision.tool_calls],
                  "usage": decision.usage.model_dump(mode="json") if decision.usage else None,
                  "latency_ms": decision.latency_ms},
    }
