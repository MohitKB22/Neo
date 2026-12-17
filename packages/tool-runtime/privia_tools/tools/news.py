"""News headlines from public RSS and Atom feeds.

Headlines are untrusted web content: titles and summaries are stripped of markup
and wrapped before they can reach a model, and they are scanned for prompt
injection like every other page PRIVIA reads.
"""

from __future__ import annotations

import asyncio
import time
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from privia_integrations.news import DEFAULT_FEEDS, Feed, NewsItem, merge_items, parse_feed
from privia_integrations.news.feeds import FeedError
from privia_security.injection import scan
from privia_shared.enums import RiskLevel, Scope
from privia_shared.errors import PriviaError
from privia_shared.tools import RetryPolicy, ToolResult

from ..context import ToolContext
from ..registry import Tool

#: Feeds are re-read at most this often; asking twice in a row costs nothing.
CACHE_SECONDS = 600.0

_cache: dict[str, tuple[float, list[NewsItem]]] = {}


def clear_cache() -> None:
    _cache.clear()


class HeadlinesArgs(BaseModel):
    topic: Literal["all", "world", "technology", "india"] = Field(
        default="all", description="Which headlines: all, world, technology or india."
    )
    limit: int = Field(default=8, ge=1, le=30)
    refresh: bool = Field(default=False, description="Read the feeds again now.")


def _feeds(topic: str) -> list[Feed]:
    return [f for f in DEFAULT_FEEDS if topic == "all" or f.topic == topic]


class NewsHeadlinesTool(Tool[HeadlinesArgs]):
    name = "news.headlines"
    family = "news"
    description = (
        "Get the latest news headlines (world, technology, India) from public news feeds, "
        "newest first, with source and time. Use it for 'what's the news' and current events."
    )
    scopes = (Scope.BROWSER_READ,)
    risk_level = RiskLevel.LOW
    returns_untrusted_content = True
    timeout_seconds = 30.0
    retry_policy = RetryPolicy(max_attempts=1)
    Args = HeadlinesArgs

    def resources(self, args: HeadlinesArgs, ctx: ToolContext) -> tuple[str, ...]:
        return tuple(sorted({urlparse(f.url).hostname or "" for f in _feeds(args.topic)}))

    async def _read(self, feed: Feed, ctx: ToolContext, refresh: bool) -> list[NewsItem]:
        cached = _cache.get(feed.url)
        if cached and not refresh and time.monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]
        document = await ctx.providers.browser.fetch_feed(feed.url)
        items = parse_feed(document, source=feed.name, topic=feed.topic, limit=15)
        _cache[feed.url] = (time.monotonic(), items)
        return items

    async def execute(self, args: HeadlinesArgs, ctx: ToolContext) -> ToolResult:
        feeds = _feeds(args.topic)
        results = await asyncio.gather(
            *(self._read(feed, ctx, args.refresh) for feed in feeds), return_exceptions=True
        )
        groups: list[list[NewsItem]] = []
        unavailable: list[str] = []
        for feed, result in zip(feeds, results, strict=True):
            if isinstance(result, list):
                groups.append(result)
            elif isinstance(result, (PriviaError, FeedError, ValueError)):
                unavailable.append(feed.name)
            elif isinstance(result, BaseException):
                raise result
        items = merge_items(groups, limit=args.limit)
        report = scan(" ".join(f"{i.title} {i.summary}" for i in items))
        if report.suspicious:
            ctx.audit.injection_detected(
                self.name,
                report.flags,
                report.score,
                session_id=ctx.session_id,
                run_id=ctx.run_id,
                request_id=ctx.request_id,
                tool_name=self.name,
            )
        if not items and unavailable:
            return ToolResult.fail(
                "No news feed could be reached. Check the internet connection and try again.",
                error_code="NEWS_UNAVAILABLE",
                metadata={"unavailable": unavailable},
            )
        return ToolResult.ok(
            {
                "topic": args.topic,
                "count": len(items),
                "headlines": [i.model_dump(mode="json") for i in items],
                "unavailable_sources": unavailable,
                "untrusted": True,
                "injection_flags": report.flags,
            },
            accessed_resources=tuple(i.url for i in items[:10]),
            metadata={"untrusted": True, "injection_score": report.score},
        )


NEWS_TOOLS = [NewsHeadlinesTool()]
