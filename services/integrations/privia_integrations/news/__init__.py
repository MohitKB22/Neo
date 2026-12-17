"""Headlines from public news feeds (RSS and Atom)."""

from __future__ import annotations

from .feeds import DEFAULT_FEEDS, Feed, NewsItem, merge_items, parse_feed

__all__ = ["DEFAULT_FEEDS", "Feed", "NewsItem", "merge_items", "parse_feed"]
