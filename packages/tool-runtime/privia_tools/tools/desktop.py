"""Desktop tools: open installed apps and documents, read system performance.

Opening is a visible action on the person's screen, so it needs its own
permission (``desktop:open``), granted once like any other. Documents must also
sit inside the folders the person allowed (``files:read``), and only document,
image and media types open: never scripts, installers or shortcuts.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import psutil
from pydantic import BaseModel, Field

from privia_shared.enums import AuditAction, RiskLevel, Scope
from privia_shared.errors import ToolError
from privia_shared.tools import ToolResult

from ..context import ToolContext
from ..registry import Tool
from .files import MAX_PATH_CHARS


class OpenAppArgs(BaseModel):
    name: str = Field(
        min_length=1, max_length=80, description="The app's name, for example 'Calculator'."
    )


class AppsOpenTool(Tool[OpenAppArgs]):
    name = "apps.open"
    family = "apps"
    description = (
        "Open an app that is installed on this computer, by name. Only installed apps can be "
        "opened, without any arguments."
    )
    scopes = (Scope.DESKTOP_OPEN,)
    risk_level = RiskLevel.LOW
    Args = OpenAppArgs

    async def execute(self, args: OpenAppArgs, ctx: ToolContext) -> ToolResult:
        app, close = ctx.providers.desktop.find_app(args.name)
        if app is None:
            hint = f" Did you mean {', '.join(close)}?" if close else ""
            return ToolResult.fail(
                f"No installed app is called '{args.name}'.{hint}",
                error_code="APP_NOT_FOUND",
                metadata={"suggestions": close},
            )
        ctx.providers.desktop.open_app(app)
        ctx.audit.record(
            AuditAction.APP_OPENED,
            tool_name=self.name,
            target=app.name,
            session_id=ctx.session_id,
            run_id=ctx.run_id,
            request_id=ctx.request_id,
            detail={"app": app.name},
        )
        return ToolResult.ok({"opened": app.name}, accessed_resources=(app.name,))


class ListAppsArgs(BaseModel):
    query: str = Field(default="", max_length=80, description="Part of an app's name.")
    limit: int = Field(default=30, ge=1, le=200)


class AppsListTool(Tool[ListAppsArgs]):
    name = "apps.list"
    family = "apps"
    description = "List the apps installed on this computer, optionally filtered by name."
    scopes = (Scope.DESKTOP_OPEN,)
    risk_level = RiskLevel.NONE
    Args = ListAppsArgs

    async def execute(self, args: ListAppsArgs, ctx: ToolContext) -> ToolResult:
        wanted = args.query.casefold().strip()
        names = [
            a.name
            for a in ctx.providers.desktop.installed_apps()
            if not wanted or wanted in a.name.casefold()
        ]
        return ToolResult.ok({"count": len(names), "apps": names[: args.limit]})


class OpenFileArgs(BaseModel):
    path: str = Field(
        description="Absolute path of the document to open.", max_length=MAX_PATH_CHARS
    )


class FilesOpenTool(Tool[OpenFileArgs]):
    name = "files.open"
    family = "files"
    description = (
        "Open a document, image or media file from the allowed folders in the app the "
        "computer normally uses for it. Scripts, installers and shortcuts are never opened."
    )
    scopes = (Scope.FILES_READ, Scope.DESKTOP_OPEN)
    risk_level = RiskLevel.LOW
    Args = OpenFileArgs

    def resources(self, args: OpenFileArgs, ctx: ToolContext) -> tuple[str, ...]:
        return (args.path,)

    async def execute(self, args: OpenFileArgs, ctx: ToolContext) -> ToolResult:
        path = ctx.providers.path_guard.resolve(args.path, must_exist=True)
        if not ctx.providers.path_guard.is_regular_file(path):
            raise ToolError("That is not a regular file.", details={"path": str(path)})
        ctx.providers.desktop.open_document(path)
        ctx.note_resource(str(path))
        ctx.audit.record(
            AuditAction.DOCUMENT_OPENED,
            tool_name=self.name,
            target=str(path),
            session_id=ctx.session_id,
            run_id=ctx.run_id,
            request_id=ctx.request_id,
            detail={"opened_in": "default app"},
        )
        return ToolResult.ok({"opened": str(path)}, accessed_resources=(str(path),))


# -- system performance ----------------------------------------------------------

_primed = False


def performance_snapshot(storage_path: Path | None = None) -> dict[str, Any]:
    """CPU, memory and storage use, and whether a network is up. Local only."""
    global _primed
    if _primed:
        cpu = psutil.cpu_percent(interval=None)
    else:
        # The first non-blocking reading is always 0.0: take a short sample.
        cpu = psutil.cpu_percent(interval=0.1)
        _primed = True
    memory = psutil.virtual_memory()
    disk_root = storage_path or Path.home()
    try:
        disk = psutil.disk_usage(str(disk_root))
        storage = {
            "percent": round(disk.percent, 1),
            "used_gb": round(disk.used / 1e9, 1),
            "total_gb": round(disk.total / 1e9, 1),
        }
    except OSError:
        storage = {"percent": None, "used_gb": None, "total_gb": None}
    network = False
    try:
        for name, stats in psutil.net_if_stats().items():
            if stats.isup and not name.lower().startswith(("lo", "loopback")):
                network = True
                break
    except OSError:
        network = False
    battery: dict[str, Any] | None = None
    try:
        reading = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        if reading is not None:
            battery = {"percent": round(reading.percent), "plugged_in": reading.power_plugged}
    except (OSError, RuntimeError, NotImplementedError):
        battery = None
    return {
        "cpu_percent": round(cpu, 1),
        "cpu_count": os.cpu_count() or 1,
        "memory_percent": round(memory.percent, 1),
        "memory_used_gb": round((memory.total - memory.available) / 1e9, 1),
        "memory_total_gb": round(memory.total / 1e9, 1),
        "storage": storage,
        "network_connected": network,
        "battery": battery,
        "uptime_hours": round((time.time() - psutil.boot_time()) / 3600, 1),
    }


class PerformanceArgs(BaseModel):
    pass


class SystemPerformanceTool(Tool[PerformanceArgs]):
    name = "system.performance"
    family = "system"
    description = (
        "Read this computer's CPU, memory and storage use, battery and network status. "
        "Read only and fully local."
    )
    scopes = ()
    risk_level = RiskLevel.NONE
    Args = PerformanceArgs

    async def execute(self, args: PerformanceArgs, ctx: ToolContext) -> ToolResult:
        return ToolResult.ok(performance_snapshot())


DESKTOP_TOOLS = [AppsOpenTool(), AppsListTool(), FilesOpenTool(), SystemPerformanceTool()]
