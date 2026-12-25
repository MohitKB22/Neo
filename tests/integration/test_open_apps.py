"""Opening an app from chat: "open VS Code" opens it, with or without a model."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Any

from privia_agent.orchestrator import Agent
from privia_integrations.desktop import InstalledApp, RecordingLauncher
from privia_llm.base import ChatMessage, GenerationOptions, GenerationResult, LLMProvider
from privia_llm.router import LLMRouter
from privia_security.policy import PermissionEngine
from privia_shared.domain import ModelInfo
from privia_shared.enums import RunStatus, Scope
from privia_tools.context import ToolContext


class RefusingModel(LLMProvider):
    """A local model that would answer "I can't open apps" instead of planning."""

    name = "ollama"
    location = "local"
    sends_data_off_device = False

    def __init__(self) -> None:
        super().__init__("llama-test")
        self.plans = 0

    async def structured_output(
        self,
        messages: Sequence[ChatMessage],
        schema: dict[str, Any],
        options: GenerationOptions | None = None,
        *,
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        if "steps" in schema.get("properties", {}):
            self.plans += 1
            return {"steps": [], "direct_answer": "I can't open apps.", "summary": ""}
        return {"intent": "question", "confidence": 0.9, "entities": [], "rationale": "model"}

    async def generate(
        self, messages: Sequence[ChatMessage], options: GenerationOptions | None = None
    ) -> GenerationResult:
        return GenerationResult(text="Opened it.", model=self.model, provider=self.name)

    async def stream(
        self, messages: Sequence[ChatMessage], options: GenerationOptions | None = None
    ) -> AsyncIterator[str]:
        yield "Opened it."

    async def health_check(self) -> ModelInfo:
        return ModelInfo(provider=self.name, model=self.model, available=True, location="local")


def _launcher(context: ToolContext) -> RecordingLauncher:
    launcher = context.providers.desktop
    assert isinstance(launcher, RecordingLauncher)
    launcher.apps = [
        InstalledApp("Calculator", "/Applications/Calculator.app"),
        InstalledApp("Visual Studio Code", "/Users/me/Downloads/Visual Studio Code.app"),
    ]
    return launcher


async def _ask(agent: Agent, context: ToolContext, text: str):  # type: ignore[no-untyped-def]
    context.approved_confirmations = set()
    context.accessed_resources = []
    context.scratch = {}
    return await agent.run(text, context, request_id="req_test")


async def test_open_vs_code_opens_it_even_when_the_model_would_refuse(
    runtime, repositories, settings, permissions: PermissionEngine, context: ToolContext
) -> None:
    launcher = _launcher(context)
    permissions.grant(Scope.DESKTOP_OPEN)
    model = RefusingModel()
    agent = Agent(LLMRouter(settings, permissions, local=model), runtime, repositories)

    run = await _ask(agent, context, "open vs code")

    assert run.status is RunStatus.COMPLETED, run.response_text
    assert [c.tool_name for c in run.tool_calls] == ["apps.open"]
    assert launcher.opened == ["app:Visual Studio Code"]
    assert model.plans == 0


async def test_opening_an_app_still_asks_for_permission_first(
    runtime, repositories, settings, permissions: PermissionEngine, context: ToolContext
) -> None:
    launcher = _launcher(context)
    agent = Agent(LLMRouter(settings, permissions, local=RefusingModel()), runtime, repositories)

    run = await _ask(agent, context, "Open VS Code")

    assert launcher.opened == []
    assert run.status is not RunStatus.COMPLETED or not run.tool_results[0].success
