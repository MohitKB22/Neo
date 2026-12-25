"""Memory tools (2.2): "remember that ..." and "forget that ..." in chat.

Saving is what the user asked for, so it happens at once. Forgetting deletes,
so it always shows the memories it would remove and waits for approval. Both
are managed afterwards in Settings > Memory; nothing appears as a card in the
conversation.
"""

from __future__ import annotations

import asyncio

from pydantic import BaseModel, Field

from privia_integrations.memory import MemoryService
from privia_shared.enums import AuditAction, RiskLevel, Scope
from privia_shared.errors import IntegrationUnavailableError, ValidationError
from privia_shared.tools import ConfirmationRequest, ToolResult

from ..context import ToolContext
from ..registry import Tool


def _memory(ctx: ToolContext) -> MemoryService:
    service = ctx.providers.memory
    if service is None:  # pragma: no cover - always built
        raise IntegrationUnavailableError("Memory is not available.")
    if not service.settings().enabled:
        raise IntegrationUnavailableError(
            "Memory is off. Turn it on in Settings, Memory, and ask again."
        )
    return service


class RememberArgs(BaseModel):
    content: str = Field(min_length=1, max_length=500, description="What to remember")


class ForgetArgs(BaseModel):
    query: str = Field(min_length=1, max_length=500, description="Which memory to forget")


class MemoryRememberTool(Tool[RememberArgs]):
    name = "memory.remember"
    family = "memory"
    description = "Save something the user asked Neo to remember. Only when they ask."
    scopes = (Scope.MEMORY_WRITE,)
    risk_level = RiskLevel.LOW
    Args = RememberArgs

    async def execute(self, args: RememberArgs, ctx: ToolContext) -> ToolResult:
        service = _memory(ctx)
        memory = await asyncio.to_thread(
            service.remember, args.content, source="told", session_id=ctx.session_id
        )
        ctx.audit.record(
            AuditAction.MEMORY_SAVED,
            tool_name=self.name,
            session_id=ctx.session_id,
            run_id=ctx.run_id,
            request_id=ctx.request_id,
            detail={"id": memory["id"], "kind": memory["kind"], "source": "told"},
        )
        return ToolResult.ok({"memory": memory})


class MemoryForgetTool(Tool[ForgetArgs]):
    name = "memory.forget"
    family = "memory"
    description = "Forget memories that match what the user describes. Always asks first."
    scopes = (Scope.MEMORY_WRITE,)
    risk_level = RiskLevel.MEDIUM
    requires_confirmation = True
    Args = ForgetArgs

    def confirmation(self, args: ForgetArgs, ctx: ToolContext) -> ConfirmationRequest:
        matches = _memory(ctx).matching(args.query)
        if not matches:
            raise ValidationError(
                "I don't have a memory like that. You can see everything Neo remembers in "
                "Settings, Memory."
            )
        listed = "\n".join(f"• {m['content']}" for m in matches[:10])
        many = len(matches) != 1
        return ConfirmationRequest(
            id=self.confirmation_id(args, ctx),
            run_id=ctx.run_id,
            tool_name=self.name,
            title=f"Forget {len(matches)} memories?" if many else "Forget this memory?",
            summary=(
                f"Neo will forget {'these' if many else 'this'} for good. "
                "You can add it again in Settings, Memory."
            ),
            risk_level=RiskLevel.MEDIUM,
            details={"Memories": listed, "Undo": "Not possible. You can add it again yourself."},
            # Shown under "cannot be undone" and audited: a count, never the content.
            target=f"{len(matches)} memories" if many else "1 memory",
            destructive=True,
        )

    async def execute(self, args: ForgetArgs, ctx: ToolContext) -> ToolResult:
        service = _memory(ctx)
        matches = await asyncio.to_thread(service.matching, args.query)
        forgotten = [await asyncio.to_thread(service.forget, m["id"]) for m in matches]
        ctx.audit.record(
            AuditAction.MEMORY_FORGOTTEN,
            tool_name=self.name,
            session_id=ctx.session_id,
            run_id=ctx.run_id,
            request_id=ctx.request_id,
            detail={"count": len(forgotten)},
        )
        return ToolResult.ok({"forgotten": [m["content"] for m in forgotten]})


MEMORY_TOOLS = [MemoryRememberTool(), MemoryForgetTool()]
