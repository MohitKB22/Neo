"""This computer's load, for the Home screen's System Status panel.

Read only and fully local: nothing here touches the network or the person's
data. The agent reads the same numbers through the ``system.performance`` tool.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter

from privia_tools.tools.desktop import performance_snapshot

from ..deps import ContainerDep

router = APIRouter(prefix="/api/v1/system", tags=["system"])


@router.get("/performance", summary="CPU, memory, storage and network status")
async def performance(container: ContainerDep) -> dict[str, Any]:
    roots = container.providers.path_guard.roots
    return await asyncio.to_thread(performance_snapshot, roots[0] if roots else None)
