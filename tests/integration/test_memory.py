"""Memory (2.2): told, suggested, past conversations, databases; local model only."""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from privia_agent.orchestrator import Agent
from privia_integrations.memory import MemoryService, extract_suggestion
from privia_llm.base import ChatMessage, GenerationOptions, GenerationResult, LLMProvider
from privia_llm.providers.heuristic import HeuristicProvider
from privia_llm.router import LLMRouter
from privia_security.policy import PermissionEngine
from privia_shared.domain import ModelInfo
from privia_shared.enums import MessageRole, ProcessingLocation, RunStatus, Scope
from privia_shared.errors import BadRequestError, LLMInvalidOutputError
from privia_tools.context import ToolContext


class Capture(LLMProvider):
    """A model that answers with a fixed line and records every prompt it gets."""

    sends_data_off_device = False

    def __init__(self, name: str, location: str) -> None:
        super().__init__(f"{name}-test")
        self.name = name
        self.location = location
        self.sends_data_off_device = location == "cloud"
        self.prompts: list[str] = []

    async def structured_output(
        self,
        messages: Sequence[ChatMessage],
        schema: dict[str, Any],
        options: GenerationOptions | None = None,
        *,
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        self.prompts.append("\n".join(m.content for m in messages))
        raise LLMInvalidOutputError("plans come from the rules in these tests")

    async def generate(
        self, messages: Sequence[ChatMessage], options: GenerationOptions | None = None
    ) -> GenerationResult:
        self.prompts.append("\n".join(m.content for m in messages))
        return GenerationResult(
            text=f"answer from {self.name}", model=self.model, provider=self.name
        )

    async def stream(
        self, messages: Sequence[ChatMessage], options: GenerationOptions | None = None
    ) -> AsyncIterator[str]:
        self.prompts.append("\n".join(m.content for m in messages))
        yield f"answer from {self.name}"

    async def health_check(self) -> ModelInfo:
        return ModelInfo(
            provider=self.name, model=self.model, available=True, location=self.location
        )


@pytest.fixture
def agent(runtime, repositories, settings, permissions) -> Agent:  # type: ignore[no-untyped-def]
    """No model: the offline planner answers, as on a computer without Ollama."""
    return Agent(LLMRouter(settings, permissions, local=HeuristicProvider()), runtime, repositories)


@pytest.fixture
def memory(providers) -> MemoryService:  # type: ignore[no-untyped-def]
    assert providers.memory is not None
    return providers.memory


async def ask(agent: Agent, ctx: ToolContext, text: str, approved: set[str] | None = None, **kw):  # type: ignore[no-untyped-def]
    ctx.approved_confirmations = approved or set()
    ctx.accessed_resources = []
    ctx.scratch = {}
    return await agent.run(text, ctx, request_id="req_test", **kw)


# -- noticing ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "content", "kind"),
    [
        (
            "I'm a full-stack developer, how do indexes work?",
            "You're a full-stack developer.",
            "about_you",
        ),
        ("My manager is Priya. Can you draft a note?", "Your manager is Priya.", "about_you"),
        (
            "I prefer short answers with bullet points",
            "Prefers short answers with bullet points.",
            "preference",
        ),
        ("From now on, use metric units", "Use metric units.", "preference"),
        ("I work at Lotus Pharma as an analyst", "You work at Lotus Pharma.", "about_you"),
    ],
)
def test_suggestions_come_from_what_you_say(text: str, content: str, kind: str) -> None:
    candidate = extract_suggestion(text, [])
    assert candidate is not None
    assert (candidate.content, candidate.kind) == (content, kind)


def test_database_meanings_are_suggested_only_for_connected_databases() -> None:
    text = "In shop, revenue means total minus refunds"
    candidate = extract_suggestion(text, ["shop"])
    assert candidate is not None
    assert candidate.content == 'In shop, "revenue" means total minus refunds.'
    assert (candidate.kind, candidate.subject) == ("data", "shop")
    assert extract_suggestion(text, ["inventory"]) is None


@pytest.mark.parametrize(
    "text",
    [
        "Am I a good developer?",
        "My password is hunter2",
        "my api key is sk-abcdef1234567890",
        "What's the weather?",
        "Open VS Code",
    ],
)
def test_questions_secrets_and_requests_are_not_suggested(text: str) -> None:
    assert extract_suggestion(text, []) is None


def test_keep_dismiss_and_never_twice(memory: MemoryService) -> None:
    suggestion = memory.suggest("I'm a data engineer.", session_id=None)
    assert suggestion is not None and suggestion["status"] == "suggested"
    assert memory.list() == []  # nothing is saved until you keep it
    assert memory.suggest("I'm a data engineer.", session_id=None) is None

    kept = memory.keep(suggestion["id"], "You're a senior data engineer.")
    assert (kept["status"], kept["source"]) == ("kept", "suggested")
    assert [m["content"] for m in memory.list()] == ["You're a senior data engineer."]

    other = memory.suggest("My manager is Priya.", session_id=None)
    assert other is not None
    memory.dismiss(other["id"])
    assert memory.suggestions() == []
    assert memory.suggest("My manager is Priya.", session_id=None) is None

    memory.update_settings(suggest=False)
    assert memory.suggest("I prefer detailed answers", session_id=None) is None


def test_remember_refuses_secrets_dedupes_and_sorts(memory: MemoryService, providers) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(BadRequestError):
        memory.remember("my wifi password is hunter22")
    with pytest.raises(BadRequestError):
        memory.remember("card 4111 1111 1111 1111")
    first = memory.remember("Your manager is Priya.")
    again = memory.remember("your manager is priya")
    assert first["id"] == again["id"]
    assert first["kind"] == "about_you"
    assert memory.remember("Prefers short answers.")["kind"] == "preference"


# -- Settings > Memory ---------------------------------------------------------------


def test_settings_api_manages_memories_and_the_permission(api_client: Any) -> None:
    overview = api_client.get("/api/v1/memory").json()
    assert overview["settings"] == {"enabled": True, "suggest": True, "history": True}
    assert overview["memories"] == [] and overview["suggestions"] == []

    api_client.put("/api/v1/memory/settings", json={"enabled": True})
    scopes = {
        s["scope"]: s["state"] for s in api_client.get("/api/v1/permissions").json()["scopes"]
    }
    assert scopes["memory:write"] == "granted"

    added = api_client.post("/api/v1/memory", json={"content": "Your manager is Priya."}).json()
    memory_id = added["memory"]["id"]
    assert added["memory"]["source"] == "added"
    edited = api_client.patch(
        f"/api/v1/memory/{memory_id}",
        json={"content": "Your manager is Priya Shah.", "pinned": True},
    ).json()["memory"]
    assert edited["content"] == "Your manager is Priya Shah." and edited["pinned"] is True
    refused = api_client.post("/api/v1/memory", json={"content": "my password is hunter22"})
    assert refused.status_code == 400

    export = api_client.get("/api/v1/memory/export").json()
    assert export["memories"][0]["content"] == "Your manager is Priya Shah."

    assert api_client.delete("/api/v1/memory").status_code == 400
    assert api_client.delete(f"/api/v1/memory/{memory_id}").status_code == 200
    assert api_client.get("/api/v1/memory").json()["memories"] == []

    api_client.put("/api/v1/memory/settings", json={"enabled": False})
    scopes = {
        s["scope"]: s["state"] for s in api_client.get("/api/v1/permissions").json()["scopes"]
    }
    assert scopes["memory:write"] != "granted"


def test_suggestions_wait_in_settings(api_client: Any) -> None:
    api_client.post("/api/v1/chat", json={"message": "I'm a full-stack developer. Hello!"})
    overview = api_client.get("/api/v1/memory").json()
    (suggestion,) = overview["suggestions"]
    assert suggestion["content"] == "You're a full-stack developer."
    assert suggestion["conversation"]
    assert overview["memories"] == []
    kept = api_client.post(f"/api/v1/memory/{suggestion['id']}/keep", json={}).json()["memory"]
    assert kept["status"] == "kept"
    assert api_client.get("/api/v1/memory").json()["counts"]["memories"] == 1


# -- chat ------------------------------------------------------------------------------


async def test_remember_recall_and_forget_in_chat(
    agent: Agent, context: ToolContext, permissions: PermissionEngine, memory: MemoryService
) -> None:
    permissions.grant(Scope.MEMORY_WRITE)
    saved = await ask(agent, context, "Remember that my manager is Priya")
    assert saved.status is RunStatus.COMPLETED, saved.response_text
    assert [c.tool_name for c in saved.tool_calls] == ["memory.remember"]
    assert [m["content"] for m in memory.list()] == ["Your manager is Priya."]
    assert memory.list()[0]["source"] == "told"

    recall = await ask(agent, context, "What do you know about me?")
    assert recall.tool_calls == ()
    assert "Your manager is Priya." in recall.response_text

    pending = await ask(agent, context, "Forget that my manager is Priya")
    assert pending.status is RunStatus.AWAITING_CONFIRMATION
    assert pending.pending_confirmation is not None
    assert "Your manager is Priya." in pending.pending_confirmation.details["Memories"]
    assert pending.pending_confirmation.target == "1 memory"
    assert len(memory.list()) == 1

    done = await ask(
        agent, context, "Forget that my manager is Priya", {pending.pending_confirmation.id}
    )
    assert done.status is RunStatus.COMPLETED, done.response_text
    assert memory.list() == []


async def test_remember_asks_permission_first(agent: Agent, context: ToolContext, memory) -> None:  # type: ignore[no-untyped-def]
    run = await ask(agent, context, "Remember that my manager is Priya")
    assert not run.tool_results[0].success
    assert run.tool_results[0].error_code == "TOOL_PERMISSION_DENIED"
    # The permission card explains it; no error code in the reply itself.
    assert "TOOL_PERMISSION_DENIED" not in run.response_text
    assert memory.list() == []


async def test_past_conversations_answer_what_we_discussed(
    agent: Agent, context: ToolContext, repositories
) -> None:  # type: ignore[no-untyped-def]
    earlier = repositories.sessions.create(title="Launch planning")
    repositories.messages.add(earlier, MessageRole.USER, "Let's launch the beta on Friday.")
    repositories.messages.add(earlier, MessageRole.ASSISTANT, "Friday works for the beta launch.")
    run = await ask(agent, context, "What did we decide about the beta launch?")
    assert "Launch planning" in run.response_text
    assert "Friday" in run.response_text


async def test_memories_reach_the_local_model_but_never_the_cloud(
    runtime, repositories, settings, permissions: PermissionEngine, context: ToolContext, memory
) -> None:  # type: ignore[no-untyped-def]
    memory.remember("Prefers answers in Hindi and English.")
    local = Capture("ollama", "local")
    cloud = Capture("gemini", "cloud")
    object.__setattr__(settings, "cloud_processing_enabled", True)
    permissions.grant(Scope.CLOUD_INFERENCE)
    agent = Agent(LLMRouter(settings, permissions, local=local, cloud=cloud), runtime, repositories)

    on_device = await ask(agent, context, "Explain what an API is")
    assert on_device.processing_location is ProcessingLocation.LOCAL
    assert any("Prefers answers in Hindi and English." in p for p in local.prompts)

    in_cloud = await ask(agent, context, "Explain what an API is", prefer=ProcessingLocation.CLOUD)
    assert in_cloud.processing_location is ProcessingLocation.CLOUD
    assert cloud.prompts
    assert not any("Hindi and English" in p for p in cloud.prompts)

    # Asking about what Neo remembers stays on this computer even if cloud is preferred.
    cloud.prompts.clear()
    recall = await ask(
        agent, context, "What do you know about me?", prefer=ProcessingLocation.CLOUD
    )
    assert recall.processing_location is ProcessingLocation.LOCAL
    assert cloud.prompts == []


async def test_used_counts_only_turns_the_memory_helped_answer(
    runtime, repositories, settings, permissions: PermissionEngine, context: ToolContext, memory
) -> None:  # type: ignore[no-untyped-def]
    local = Capture("ollama", "local")
    agent = Agent(LLMRouter(settings, permissions, local=local), runtime, repositories)
    permissions.grant(Scope.MEMORY_WRITE)

    await ask(agent, context, "Remember that my manager is Priya")
    assert memory.list()[0]["use_count"] == 0  # saving it is not using it

    local.prompts.clear()
    await ask(agent, context, "I'm a full-stack developer, how do I speed up a slow SQL query?")
    # Who you are comes along as background, but it did not answer this question.
    assert any("Your manager is Priya." in p for p in local.prompts)
    assert memory.list()[0]["use_count"] == 0

    await ask(agent, context, "Who is my manager?")
    assert memory.list()[0]["use_count"] == 1


async def test_memory_off_means_no_memories_used(
    runtime, repositories, settings, permissions, context, memory
) -> None:  # type: ignore[no-untyped-def]
    memory.remember("Prefers answers in Hindi and English.")
    memory.update_settings(enabled=False)
    local = Capture("ollama", "local")
    agent = Agent(LLMRouter(settings, permissions, local=local), runtime, repositories)
    await ask(agent, context, "Explain what an API is")
    assert not any("Hindi" in p for p in local.prompts)


# -- databases ---------------------------------------------------------------------------


async def test_database_notes_reach_the_sql_writer(providers, tmp_path: Path, memory) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "shop.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, total REAL)")
    conn.commit()
    conn.close()
    service = providers.databases
    service.add({"name": "shop", "kind": "sqlite", "path": str(path)}, None)
    memory.remember('In shop, "revenue" means total minus refunds.')
    assert memory.list()[0]["subject"] == "shop"
    asked: list[str] = []

    async def writer(dialect: str, schema: str, question: str, mode: str) -> str:
        asked.append(question)
        return "SELECT SUM(total) FROM orders"

    service.sql_writer = writer
    spec = service.get("shop")
    await service.write_sql(spec, "What was revenue?", mode="read", session_id="s1")
    assert 'In shop, "revenue" means total minus refunds.' in asked[0]
