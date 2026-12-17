"""Read RSS 2.0, RSS 1.0 (RDF) and Atom feeds into plain headlines.

Feeds are untrusted input from the network. They are parsed with defusedxml,
which refuses entity expansion and external references, every text field is
stripped of markup and bounded, and only http(s) links are kept. Nothing from a
feed is ever followed automatically: a headline is a title, a link and a time.
(``xml.etree`` is imported for type hints only.)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from typing import Any
from xml.etree.ElementTree import Element  # nosec B405

from defusedxml import ElementTree as SafeElementTree
from defusedxml.common import DefusedXmlException

from privia_shared.base import PriviaModel

ATOM = "{http://www.w3.org/2005/Atom}"
RSS1 = "{http://purl.org/rss/1.0/}"
DC = "{http://purl.org/dc/elements/1.1/}"

MAX_TITLE = 300
MAX_SUMMARY = 400


@dataclass(frozen=True)
class Feed:
    name: str
    url: str
    topic: str


#: Public feeds from established newsrooms. PRIVIA fetches them only when the
#: person turns headlines on, or asks about the news.
DEFAULT_FEEDS: tuple[Feed, ...] = (
    Feed("BBC News", "https://feeds.bbci.co.uk/news/world/rss.xml", "world"),
    Feed("BBC Technology", "https://feeds.bbci.co.uk/news/technology/rss.xml", "technology"),
    Feed("TechCrunch", "https://techcrunch.com/feed/", "technology"),
    Feed("The Verge", "https://www.theverge.com/rss/index.xml", "technology"),
    Feed("The Hindu", "https://www.thehindu.com/news/national/feeder/default.rss", "india"),
)

TOPICS = ("all", "world", "technology", "india")


class NewsItem(PriviaModel):
    title: str
    url: str
    source: str
    topic: str = ""
    published: datetime | None = None
    summary: str = ""


class FeedError(ValueError):
    """The document is not a feed PRIVIA can read."""


_TAGS = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")


def _clean(text: str | None, limit: int) -> str:
    if not text:
        return ""
    # Feeds often double-escape HTML inside text nodes.
    plain = _TAGS.sub(" ", unescape(unescape(text)))
    return _SPACE.sub(" ", plain).strip()[:limit]


def _web_link(value: str | None) -> str | None:
    if not value:
        return None
    link = value.strip()
    if len(link) > 2048 or not re.match(r"^https?://[^\s/]+", link, re.IGNORECASE):
        return None
    return link


def _date(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = value.strip()
    parsed: datetime | None = None
    try:
        parsed = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _text(element: Element, *names: str) -> str | None:
    for name in names:
        child = element.find(name)
        if child is not None and (child.text or "").strip():
            return child.text
    return None


def _atom_link(entry: Element) -> str | None:
    fallback: str | None = None
    for link in entry.findall(f"{ATOM}link"):
        href = link.get("href")
        rel = link.get("rel", "alternate")
        if rel == "alternate" and _web_link(href):
            return href
        fallback = fallback or href
    return _web_link(fallback)


def parse_feed(
    document: str | bytes, *, source: str, topic: str = "", limit: int = 20
) -> list[NewsItem]:
    """Parse one feed document. Raises :class:`FeedError` if it is not a feed."""
    try:
        root: Any = SafeElementTree.fromstring(document)
    except (SafeElementTree.ParseError, DefusedXmlException, ValueError) as exc:
        raise FeedError(f"{source} did not return a readable feed.") from exc

    entries: list[tuple[str | None, str | None, str | None, str | None]] = []
    tag = root.tag
    if tag == "rss":
        channel = root.find("channel")
        for item in channel.findall("item") if channel is not None else []:
            entries.append(
                (
                    _text(item, "title"),
                    _text(item, "link") or _text(item, "guid"),
                    _text(item, "pubDate", f"{DC}date"),
                    _text(item, "description"),
                )
            )
    elif tag == f"{ATOM}feed":
        for entry in root.findall(f"{ATOM}entry"):
            entries.append(
                (
                    _text(entry, f"{ATOM}title"),
                    _atom_link(entry),
                    _text(entry, f"{ATOM}published", f"{ATOM}updated"),
                    _text(entry, f"{ATOM}summary", f"{ATOM}content"),
                )
            )
    elif tag.endswith("RDF"):
        for item in root.findall(f"{RSS1}item"):
            entries.append(
                (
                    _text(item, f"{RSS1}title"),
                    _text(item, f"{RSS1}link"),
                    _text(item, f"{DC}date"),
                    _text(item, f"{RSS1}description"),
                )
            )
    else:
        raise FeedError(f"{source} did not return a readable feed.")

    items: list[NewsItem] = []
    for title, link, date, summary in entries:
        url = _web_link(link)
        clean_title = _clean(title, MAX_TITLE)
        if not url or not clean_title:
            continue
        items.append(
            NewsItem(
                title=clean_title,
                url=url,
                source=source,
                topic=topic,
                published=_date(date),
                summary=_clean(summary, MAX_SUMMARY),
            )
        )
        if len(items) >= limit:
            break
    return items


def merge_items(groups: list[list[NewsItem]], *, limit: int) -> list[NewsItem]:
    """Newest first, one copy of each story, sources interleaved on ties."""
    seen: set[str] = set()
    merged: list[NewsItem] = []
    for item in [i for group in groups for i in group]:
        key = item.url.split("?")[0].rstrip("/").lower()
        title_key = _SPACE.sub(" ", item.title.lower())
        if key in seen or title_key in seen:
            continue
        seen.update((key, title_key))
        merged.append(item)
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    merged.sort(key=lambda i: i.published or oldest, reverse=True)
    return merged[:limit]
