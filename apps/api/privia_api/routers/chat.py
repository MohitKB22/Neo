"""Conversation endpoints."""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator, Iterable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from privia_shared.agent import ChatRequest, ChatResponse
from privia_shared.enums import Intent, MessageRole, ProcessingLocation, RunStatus
from privia_shared.errors import TtsUnavailableError
from privia_shared.tools import ToolResult

from ..confirmations import resolve_confirmation
from ..container import build_tool_context
from ..deps import ContainerDep, RequestIdDep

router = APIRouter(prefix="/api/v1", tags=["chat"])

#: What Neo says when the user declines a confirmation.
REJECTED_REPLY = "Understood, I have not done it."


def _record_rejection(container: ContainerDep, session_id: str) -> None:
    container.repositories.messages.add(session_id, MessageRole.ASSISTANT, REJECTED_REPLY)


def _resolve_confirmation(container: ContainerDep, body: ChatRequest, session_id: str) -> set[str]:
    """Turn a confirmation decision into the approved-id set for this turn."""
    if not body.confirmation_id:
        return set()
    approved = resolve_confirmation(container, body.confirmation_id, bool(body.confirm), session_id)
    return {body.confirmation_id} if approved else set()


@router.post("/chat", response_model=ChatResponse, summary="Send a message")
async def chat(
    body: ChatRequest, container: ContainerDep, request_id: RequestIdDep
) -> ChatResponse:
    session_id = container.repositories.sessions.ensure(body.session_id)
    approved = _resolve_confirmation(container, body, session_id)
    if body.confirmation_id and not approved:
        # The user said no. That is a complete answer: nothing runs, and the
        # rejection is already in the audit log.
        _record_rejection(container, session_id)
        return ChatResponse(
            run_id="",
            request_id=request_id,
            session_id=session_id,
            response=REJECTED_REPLY,
            status=RunStatus.DENIED,
            intent=Intent.UNKNOWN,
            processing_location=ProcessingLocation.LOCAL,
        )

    ctx = build_tool_context(container, session_id, request_id)
    ctx.approved_confirmations = approved
    run = await container.agent.run(body.message, ctx, request_id=request_id, prefer=body.prefer)

    audio: str | None = None
    if body.speak and run.response_text:
        try:
            audio = base64.b64encode(await container.tts.synthesize(run.response_text)).decode(
                "ascii"
            )
        except TtsUnavailableError:
            audio = None

    return ChatResponse(
        run_id=run.id,
        request_id=request_id,
        session_id=session_id,
        response=run.response_text,
        status=run.status,
        intent=run.classification.intent,
        processing_location=run.processing_location,
        model_used=run.model_used,
        tool_calls=run.tool_calls,
        tool_results=run.tool_results,
        pending_confirmation=run.pending_confirmation,
        accessed_resources=run.accessed_resources,
        permission_prompt=_permission_prompt(run.tool_results),
        duration_ms=run.duration_ms,
        audio_base64=audio,
    )


def _permission_prompt(results: Iterable[ToolResult]) -> dict[str, Any] | None:
    """Surface a missing-permission result as something the UI can act on."""
    for result in results:
        if result.success or result.error_code != "TOOL_PERMISSION_DENIED":
            continue
        details = (result.metadata or {}).get("details", {})
        if details.get("decision") != "prompt":
            continue
        return {
            "tool_name": result.tool_name,
            "missing_scopes": details.get("missing_scopes", []),
            "resources": details.get("resources", []),
            "out_of_scope_resources": details.get("out_of_scope_resources", []),
            "rationale": result.error,
        }
    return None


@router.post("/chat/stream", summary="Send a message and stream the reply")
async def chat_stream(
    body: ChatRequest, container: ContainerDep, request_id: RequestIdDep, request: Request
) -> StreamingResponse:
    """Server-sent events: status, tool, confirmation, token, done."""
    session_id = container.repositories.sessions.ensure(body.session_id)
    approved = _resolve_confirmation(container, body, session_id)
    ctx = build_tool_context(container, session_id, request_id)
    ctx.approved_confirmations = approved

    rejected = bool(body.confirmation_id) and not approved

    async def generate() -> AsyncIterator[str]:
        yield _sse({"type": "start", "session_id": session_id, "request_id": request_id})
        if rejected:
            # Same contract as /chat: a "no" ends the turn and nothing runs.
            _record_rejection(container, session_id)
            yield _sse({"type": "token", "text": REJECTED_REPLY})
            yield _sse(
                {
                    "type": "done",
                    "run_id": "",
                    "status": str(RunStatus.DENIED),
                    "intent": str(Intent.UNKNOWN),
                    "response": REJECTED_REPLY,
                    "tool_calls": [],
                    "tool_results": [],
                    "permission_prompt": None,
                    "accessed_resources": [],
                    "processing_location": str(ProcessingLocation.LOCAL),
                    "model_used": None,
                    "duration_ms": 0,
                }
            )
            yield "event: end\ndata: {}\n\n"
            return
        try:
            async for event in container.agent.stream_response(
                body.message, ctx, request_id=request_id, prefer=body.prefer
            ):
                if await request.is_disconnected():
                    break
                if event.get("type") == "done":
                    results = [ToolResult.model_validate(r) for r in event.get("tool_results", [])]
                    event = {**event, "permission_prompt": _permission_prompt(results)}
                yield _sse(event)
        except Exception as exc:
            container.logger.error("chat.stream_failed", error=type(exc).__name__)
            yield _sse(
                {
                    "type": "error",
                    "code": "INTERNAL_ERROR",
                    "message": "The reply stopped unexpectedly. Nothing was changed.",
                }
            )
        yield "event: end\ndata: {}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "cache-control": "no-cache",
            "connection": "keep-alive",
            "x-accel-buffering": "no",
        },
    )


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, default=str)}\n\n"
