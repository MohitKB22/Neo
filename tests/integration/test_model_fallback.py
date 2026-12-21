"""A cloud model running out of quota mid-run, seen from the agent."""

from __future__ import annotations

from typing import Any

from llm_fakes import Fake, FakeRegistry

from privia_agent.orchestrator import Agent
from privia_llm.providers.heuristic import HeuristicProvider
from privia_llm.router import LLMRouter
from privia_security.audit import InMemoryAuditSink
from privia_shared.enums import ProcessingLocation, RunStatus, Scope
from privia_shared.errors import ProviderQuotaExhaustedError
from privia_tools.context import ToolContext


def build_agent(runtime, repositories, settings, permissions, *, fallback: list[str]) -> Agent:
    object.__setattr__(settings, "cloud_processing_enabled", True)
    permissions.grant(Scope.CLOUD_INFERENCE)
    fakes = {
        # Gemini's quota is used up for every call this run makes.
        "gemini": Fake("gemini", [ProviderQuotaExhaustedError("used up")] * 10),
        "groq": Fake("groq", []),
    }
    registry = FakeRegistry(settings, fakes, keys={"gemini", "groq"})
    registry.set_cloud_provider("gemini")
    registry.set_mode("selected")
    registry.set_fallback(fallback)
    router = LLMRouter(settings, permissions, local=HeuristicProvider(), registry=registry)
    return Agent(router, runtime, repositories)


async def run(agent: Agent, context: ToolContext) -> tuple[Any, list[dict[str, Any]]]:
    events: list[dict[str, Any]] = []
    context.approved_confirmations = set()
    context.accessed_resources = []
    context.scratch = {}
    result = await agent.run("hi", context, request_id="req_quota", emit=events.append)
    return result, events


async def test_quota_moves_to_the_ticked_backup_and_is_recorded(
    runtime,
    repositories,
    settings,
    permissions,
    context: ToolContext,
    audit_sink: InMemoryAuditSink,
) -> None:
    agent = build_agent(runtime, repositories, settings, permissions, fallback=["groq"])
    result, events = await run(agent, context)

    assert result.status is RunStatus.COMPLETED
    assert result.processing_location is ProcessingLocation.CLOUD
    assert result.model_used.startswith("groq:")
    notices = [e["message"] for e in events if e.get("phase") == "model"]
    assert notices and "Groq" in notices[0] and "backup you allowed" in notices[0]

    switched = audit_sink.query(action="model.switched")
    assert switched and switched[0].detail["reason"] == "quota_exhausted"
    assert audit_sink.query(action="cloud.request")


async def test_without_a_ticked_backup_the_run_comes_back_to_the_device(
    runtime,
    repositories,
    settings,
    permissions,
    context: ToolContext,
    audit_sink: InMemoryAuditSink,
) -> None:
    agent = build_agent(runtime, repositories, settings, permissions, fallback=[])
    result, events = await run(agent, context)

    assert result.status is RunStatus.COMPLETED
    assert result.model_used.startswith("offline-planner:")
    notices = [e["message"] for e in events if e.get("phase") == "model"]
    assert notices and "runs on this device" in notices[0]
    # Groq had a key but was never ticked, so it was never called.
    groq = agent.router.registry.fakes["groq"]  # type: ignore[attr-defined]
    assert groq.calls == 0
