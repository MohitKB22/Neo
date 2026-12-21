"""The agent graph, end to end, against the deterministic planner."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from privia_agent.orchestrator import Agent
from privia_llm.providers.heuristic import HeuristicProvider
from privia_llm.router import LLMRouter
from privia_security.policy import PermissionEngine
from privia_shared.enums import AgentPhase, Intent, ProcessingLocation, RunStatus, Scope
from privia_tools.context import ToolContext


@pytest.fixture
def agent(runtime, repositories, settings, permissions) -> Agent:
    router = LLMRouter(settings, permissions, local=HeuristicProvider(), cloud=None)
    return Agent(router, runtime, repositories)


async def ask(agent: Agent, context: ToolContext, text: str, approved: set[str] | None = None):
    context.approved_confirmations = approved or set()
    context.accessed_resources = []
    context.scratch = {}
    return await agent.run(text, context, request_id="req_test")


async def test_greeting_needs_no_tools(agent: Agent, context: ToolContext) -> None:
    run = await ask(agent, context, "hi")
    assert run.status is RunStatus.COMPLETED
    assert run.classification.intent is Intent.CHITCHAT
    assert run.tool_calls == ()
    assert run.response_text


async def test_records_every_phase(agent: Agent, context: ToolContext, grant_all) -> None:
    run = await ask(agent, context, "Find my resume")
    phases = [phase.phase for phase in run.phases]
    assert AgentPhase.INPUT in phases
    assert AgentPhase.CLASSIFY in phases
    assert AgentPhase.PLAN in phases
    assert AgentPhase.RESPOND in phases
    assert AgentPhase.VERIFY in phases
    assert all(phase.duration_ms >= 0 for phase in run.phases)


async def test_chained_plan_resolves_the_reference(
    agent: Agent, context: ToolContext, grant_all
) -> None:
    run = await ask(agent, context, "Find the project report and summarise it")
    assert [call.tool_name for call in run.tool_calls] == ["files.search", "files.summarize"]
    assert run.tool_results[1].success
    assert "${" not in str(run.tool_calls[1].arguments)
    assert "Revenue" in run.response_text or "revenue" in run.response_text


async def test_permission_failure_is_reported_not_hidden(
    agent: Agent, context: ToolContext
) -> None:
    run = await ask(agent, context, "Find my resume")
    assert run.status is RunStatus.COMPLETED
    assert not run.tool_results[0].success
    assert "permission" in run.response_text.lower()


async def test_confirmation_pauses_the_run(
    agent: Agent, context: ToolContext, grant_all, workspace: Path
) -> None:
    run = await ask(agent, context, f"Delete the file {workspace / 'notes.txt'}")
    assert run.status is RunStatus.AWAITING_CONFIRMATION
    assert run.phase is AgentPhase.AWAITING_CONFIRMATION
    assert run.pending_confirmation is not None
    assert run.pending_confirmation.tool_name == "files.delete"
    assert (workspace / "notes.txt").exists()


async def test_approval_in_the_next_turn_completes_the_action(
    agent: Agent, context: ToolContext, grant_all, workspace: Path
) -> None:
    text = f"Delete the file {workspace / 'notes.txt'}"
    paused = await ask(agent, context, text)
    resumed = await ask(agent, context, text, {paused.pending_confirmation.id})
    assert resumed.status is RunStatus.COMPLETED
    assert resumed.verification.passed
    assert any(r.tool_name == "files.delete" and r.success for r in resumed.tool_results)


async def test_removed_features_are_not_planned(
    agent: Agent, context: ToolContext, grant_all
) -> None:
    """Memory, email and calendar were removed (2.1): no request reaches for them."""
    for text in (
        "Remember that I prefer concise answers.",
        "Draft an email to rahul@example.com saying hello",
        "Schedule a meeting with Rahul at 3 PM tomorrow",
    ):
        run = await ask(agent, context, text)
        assert run.status is RunStatus.COMPLETED
        names = [call.tool_name for call in run.tool_calls]
        assert not any(n.split(".")[0] in {"memory", "email", "calendar"} for n in names)


async def test_conversation_history_is_carried_between_turns(
    agent: Agent, context: ToolContext, repositories
) -> None:
    await ask(agent, context, "hi")
    await ask(agent, context, "thanks")
    context_now = await agent._context(context.session_id)
    said = [entry["content"] for entry in context_now["history"] if entry["role"] == "user"]
    assert said[-2:] == ["hi", "thanks"]


async def test_activity_review_lists_what_was_touched(
    agent: Agent, context: ToolContext, grant_all
) -> None:
    await ask(agent, context, "Find the project report and summarise it")
    review = await ask(agent, context, "What files did you access during this task?")
    assert review.status is RunStatus.COMPLETED
    assert "activity" in review.response_text.lower() or "tool" in review.response_text.lower()


async def test_run_is_persisted_with_its_messages(
    agent: Agent, context: ToolContext, repositories, grant_all
) -> None:
    run = await ask(agent, context, "Find my resume")
    stored = repositories.runs.get(run.id)
    assert stored is not None
    assert stored.input_text == "Find my resume"
    messages = repositories.messages.history(context.session_id)
    assert [m["role"] for m in messages][-2:] == ["user", "assistant"]


async def test_tool_calls_and_results_are_persisted(
    agent: Agent, context: ToolContext, repositories, grant_all
) -> None:
    run = await ask(agent, context, "Find my resume")
    rows = repositories.tool_calls.for_run(run.id)
    assert rows
    assert rows[0]["tool_name"] == "files.search"
    assert rows[0]["success"] == 1


async def test_verification_catches_a_failed_tool(agent: Agent, context: ToolContext) -> None:
    run = await ask(agent, context, "Find my resume")
    failed = [check for check in run.verification.checks if not check.passed]
    assert any(check.name == "tools_succeeded" for check in failed)


async def test_processing_location_is_reported(agent: Agent, context: ToolContext) -> None:
    run = await ask(agent, context, "hi")
    assert run.processing_location is ProcessingLocation.LOCAL
    assert run.model_used and "offline-planner" in run.model_used


async def test_oversized_input_is_truncated_not_rejected(
    agent: Agent, context: ToolContext
) -> None:
    run = await ask(agent, context, "hello " * 20_000)
    assert run.status is RunStatus.COMPLETED
    assert len(run.input_text) <= 16_000


async def test_streaming_emits_status_tools_and_a_terminator(
    agent: Agent, context: ToolContext, grant_all
) -> None:
    events = [
        event
        async for event in agent.stream_response("Find my resume", context, request_id="req_stream")
    ]
    kinds = [event["type"] for event in events]
    assert kinds[0] == "status"
    assert "tool" in kinds
    assert kinds[-1] == "done"
    assert events[-1]["processing_location"] == "local"


async def test_denied_scope_produces_a_clear_answer(
    agent: Agent, context: ToolContext, permissions: PermissionEngine
) -> None:
    permissions.deny(Scope.BROWSER_READ)
    run = await ask(agent, context, "search the web for python news")
    assert run.status is RunStatus.COMPLETED
    assert "denied" in run.response_text.lower() or "permission" in run.response_text.lower()


# ------------------------------------------------------------ live streaming


class _SlowReplyProvider(HeuristicProvider):
    """Plans like the offline planner but streams its reply slowly, then stalls."""

    async def stream(self, messages, options=None):  # type: ignore[override]
        yield "First words"
        await asyncio.sleep(30)
        yield " never arrive"


async def test_reply_tokens_arrive_before_done_and_match_the_final_text(
    agent: Agent, context: ToolContext
) -> None:
    events = [e async for e in agent.stream_response("hi", context, request_id="req_tokens")]
    kinds = [e["type"] for e in events]
    assert "token" in kinds
    assert kinds.index("token") < kinds.index("done")
    streamed = "".join(e["text"] for e in events if e["type"] == "token").strip()
    done = events[-1]
    assert done["type"] == "done"
    assert streamed and done["response"].startswith(streamed[:40])
    assert done["status"] == "completed"


async def test_closing_the_stream_stops_the_run_and_records_it(
    runtime, repositories, settings, permissions, context: ToolContext
) -> None:
    router = LLMRouter(settings, permissions, local=_SlowReplyProvider(), cloud=None)
    slow = Agent(router, runtime, repositories)

    stream = slow.stream_response("hi", context, request_id="req_stop")
    async for event in stream:
        if event["type"] == "token":
            break
    await stream.aclose()  # what the server does when the user presses Stop

    run = repositories.runs.get(context.run_id)
    assert run is not None
    assert run.status is RunStatus.FAILED
    assert run.error_code == "CANCELLED"


# ------------------------------------------------------------ web answers

WEB_PAGE = (
    "<html><head><title>Leadership | Example Corp</title></head>"
    "<body>Asha Rao is the CEO of Example Corp.</body></html>"
)


async def test_a_question_about_the_world_is_answered_from_the_web(
    agent: Agent, context: ToolContext, grant_all
) -> None:
    context.providers.browser.pages = {"https://www.example.com/leadership": WEB_PAGE}
    run = await ask(agent, context, "Who is the CEO of Example Corp?")
    assert run.classification.intent is Intent.WEB_SEARCH
    assert [c.tool_name for c in run.tool_calls] == ["browser.search"]
    assert run.tool_calls[0].arguments["query"] == "Who is the CEO of Example Corp"
    assert "From the web:" in run.response_text
    assert "(https://www.example.com/leadership)" in run.response_text


async def test_a_web_lookup_waits_for_the_browser_permission(
    agent: Agent, context: ToolContext
) -> None:
    run = await ask(agent, context, "Who is the CEO of Example Corp?")
    assert not run.tool_results[0].success
    assert "permission" in run.response_text.lower()


class _ModelThatAnswersFromMemory(HeuristicProvider):
    """A model that wants to answer from memory and invents a citation."""

    name = "scripted-model"

    async def structured_output(self, messages, schema, options=None, *, max_attempts=3):  # type: ignore[override]
        if "intent" in schema.get("properties", {}):
            return {"intent": "question", "confidence": 0.9}
        return {"summary": "From memory", "direct_answer": "It was Bob in 2019.", "steps": []}

    async def stream(self, messages, options=None):  # type: ignore[override]
        self.seen = [m.content for m in messages]
        yield "Asha Rao leads Example Corp [1], since 2021 [4]."


async def test_a_model_answer_is_tied_to_the_pages_it_was_given(
    runtime, repositories, settings, permissions, context: ToolContext, grant_all
) -> None:
    model = _ModelThatAnswersFromMemory()
    agent = Agent(LLMRouter(settings, permissions, local=model, cloud=None), runtime, repositories)
    context.providers.browser.pages = {"https://www.example.com/leadership": WEB_PAGE}
    events: list[dict] = []
    context.approved_confirmations = set()
    run = await agent.run(
        "Who is the CEO of Example Corp?", context, request_id="req_web", emit=events.append
    )
    # The plan searched instead of trusting the model's memory.
    assert [c.tool_name for c in run.tool_calls] == ["browser.search"]
    # The pages reached the model only inside the untrusted envelope.
    assert any("<untrusted_content" in m and "example.com/leadership" in m for m in model.seen)
    assert "example.com/leadership" not in model.seen[0]
    body, sources = run.response_text.split("Sources:")
    assert "[4]" not in body and "[1]" in body
    assert "(https://www.example.com/leadership)" in sources
