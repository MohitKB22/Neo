"""Answers built from web results, the way a search engine answers.

PRIVIA answers a question about the world from a web search or the news feeds,
not from a model's memory, which stops at its training date. Every answer
carries a numbered list of the pages it came from. Those numbers and links are
taken from the tool results themselves, never from model output, so a source
cannot be invented: a citation that does not name a page PRIVIA actually read is
removed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from privia_security.injection import wrap_untrusted

#: Tools whose results are pages on the web and become numbered sources.
WEB_ANSWER_TOOLS = frozenset({"browser.search", "news.headlines"})
SOURCES_HEADING = "Sources:"
MAX_SOURCES = 6

_CITATION_RE = re.compile(r"\s?\[(\d{1,2})\]")


@dataclass(frozen=True)
class WebSource:
    number: int
    title: str
    url: str
    host: str
    snippet: str
    #: "BBC News · 2h ago" for a headline, the site for a search result.
    detail: str


def host_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host.removeprefix("www.")


def _age(published: str | None, now: datetime | None = None) -> str:
    if not published:
        return ""
    try:
        when = datetime.fromisoformat(published.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    minutes = int(((now or datetime.now(timezone.utc)) - when).total_seconds() // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    if minutes < 48 * 60:
        return f"{minutes // 60}h ago"
    return f"{minutes // (24 * 60)} days ago"


def collect_sources(
    entries: Sequence[Mapping[str, Any]], limit: int = MAX_SOURCES
) -> list[WebSource]:
    """Number the pages that successful web tools returned, in order.

    ``entries`` are tool results as dictionaries: ``tool_name``, ``success`` and
    ``data``. Only http and https links are kept.
    """
    sources: list[WebSource] = []
    seen: set[str] = set()
    for entry in entries:
        if entry.get("tool_name") not in WEB_ANSWER_TOOLS or not entry.get("success"):
            continue
        data = entry.get("data")
        if not isinstance(data, Mapping):
            continue
        rows = data.get("results") or data.get("headlines") or []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, Mapping):
                continue
            url = str(row.get("url") or "")
            if urlparse(url).scheme not in ("http", "https") or url in seen:
                continue
            seen.add(url)
            host = host_of(url)
            title = " ".join(str(row.get("title") or host).split())[:200]
            snippet = " ".join(str(row.get("snippet") or row.get("summary") or "").split())[:400]
            if row.get("source"):
                age = _age(row.get("published"))
                detail = f"{row['source']} · {age}" if age else str(row["source"])
            else:
                detail = host
            sources.append(WebSource(len(sources) + 1, title, url, host, snippet, detail))
            if len(sources) >= limit:
                return sources
    return sources


def sources_for_model(sources: Sequence[WebSource]) -> str:
    """The numbered sources, wrapped as untrusted data for the prompt."""
    body = "\n\n".join(
        f"[{s.number}] {s.title}\n{s.detail}\n{s.url}\n{s.snippet}".rstrip() for s in sources
    )
    return wrap_untrusted(body, source="web results")


WEB_ANSWER_INSTRUCTION = (
    "Answer the question from the numbered web sources only, in two to four sentences. "
    "Cite the sources you used like [1] or [2]. If they do not answer the question, say so "
    "plainly. Do not add facts that are not in them, and do not write links yourself."
)


def _markdown_link(title: str, url: str) -> str:
    label = title.replace("[", "(").replace("]", ")")
    return f"[{label}]({url.replace(' ', '%20').replace(')', '%29')})"


def sources_list(sources: Sequence[WebSource]) -> str:
    lines = [f"{s.number}. {_markdown_link(s.title, s.url)} · {s.detail}" for s in sources]
    return f"{SOURCES_HEADING}\n" + "\n".join(lines)


def cite(answer: str, sources: Sequence[WebSource]) -> str:
    """Keep only citations that name a real source, then list those sources.

    If the answer cites nothing, the first three sources are listed, so the
    person can always check where an answer came from.
    """
    if not sources:
        return answer
    valid = {s.number for s in sources}
    cited: list[int] = []

    def keep(match: re.Match[str]) -> str:
        number = int(match.group(1))
        if number not in valid:
            return ""
        if number not in cited:
            cited.append(number)
        return match.group(0)

    text = _CITATION_RE.sub(keep, answer).rstrip()
    # A model that wrote its own source list does not get to keep it.
    heading = text.find(f"\n{SOURCES_HEADING}")
    if heading != -1:
        text = text[:heading].rstrip()
    listed = [s for s in sources if s.number in cited] or list(sources[:3])
    return f"{text}\n\n{sources_list(listed)}"


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]{3,}", text.lower()))


def answer_without_model(query: str, sources: Sequence[WebSource], *, news: bool) -> str:
    """A search-engine style answer when no language model is available.

    The best matching snippet leads, quoted as the page wrote it, followed by
    the numbered sources.
    """
    if not sources:
        return (
            "The news feeds returned nothing just now."
            if news
            else "The web search returned nothing for that. Try different words."
        )
    if news:
        lines = [f"{s.number}. {_markdown_link(s.title, s.url)} · {s.detail}" for s in sources[:8]]
        return "Here are the latest headlines:\n\n" + "\n".join(lines)
    wanted = _words(query)
    best = max(
        (s for s in sources if s.snippet),
        key=lambda s: (len(wanted & _words(f"{s.title} {s.snippet}")), -s.number),
        default=None,
    )
    lead = (
        f"{best.snippet} [{best.number}]"
        if best
        else "I found these pages, but none of them has a short answer to quote."
    )
    return f"From the web: {lead}\n\n{sources_list(sources[:5])}"


def speakable(text: str) -> str:
    """The reply as it should be read aloud: no source list, links or markup."""
    heading = text.find(SOURCES_HEADING)
    if heading != -1:
        text = text[:heading]
    text = re.sub(r"\[([^\]]+)\]\((?:https?://)[^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = _CITATION_RE.sub("", text)
    text = re.sub(r"[*_`#>]+", "", text)
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.MULTILINE)
    text = text.replace(" · ", ", ")
    return re.sub(r"[ \t]+", " ", text).strip()
