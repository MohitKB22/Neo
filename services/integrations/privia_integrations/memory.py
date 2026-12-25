"""What Neo remembers (2.2), managed in Settings > Memory.

Four kinds of memory, all kept on this computer:

* what you tell Neo ("remember that my manager is Priya"), saved at once;
* what Neo notices in what you say, saved only if you keep the suggestion;
* your past conversations, searched when you ask about something discussed before;
* what your databases and files mean ("in shop_db, revenue means ...").

Memories are only ever given to the model on this computer. Suggestions come
from fixed patterns, not a model, so noticing never sends anything anywhere,
and nothing that looks like a password, key or card number is ever saved.
"""

from __future__ import annotations

import builtins
import hashlib
import re
from dataclasses import asdict, dataclass
from typing import Any

from privia_shared.errors import BadRequestError, NotFoundError
from privia_shared.wording import second_person
from privia_storage.repositories import Repositories

KINDS = ("about_you", "preference", "data")
MAX_CHARS = 500
MAX_DISMISSED = 300

_SECRET = re.compile(
    r"pass(word|code|phrase)|\bpin\b|\bcvv\b|api[ _-]?key|secret|\btoken\b|\botp\b|"
    r"\bssn\b|sk-[A-Za-z0-9]{8,}|\b(?:\d[ -]?){12,19}\b",
    re.IGNORECASE,
)
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_'-]{2,}")
_STOP = frozenset(
    [
        "the",
        "and",
        "for",
        "that",
        "this",
        "with",
        "you",
        "your",
        "are",
        "was",
        "were",
        "have",
        "has",
        "had",
        "not",
        "but",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whom",
        "how",
        "why",
        "can",
        "could",
        "would",
        "should",
        "will",
        "shall",
        "about",
        "from",
        "into",
        "onto",
        "than",
        "then",
        "them",
        "they",
        "their",
        "there",
        "here",
        "our",
        "ours",
        "yours",
        "mine",
        "its",
        "it's",
        "also",
        "just",
        "like",
        "please",
        "tell",
        "me",
        "know",
        "remember",
        "did",
        "does",
        "doing",
        "done",
        "said",
        "say",
        "says",
        "talk",
        "talked",
        "discuss",
        "discussed",
        "last",
        "time",
        "before",
        "earlier",
        "ago",
        "again",
        "any",
        "some",
        "all",
        "neo",
        "thing",
        "things",
    ]
)
_ME = re.compile(r"\b(i|i'm|i've|me|my|mine|myself)\b", re.IGNORECASE)


@dataclass
class MemorySettings:
    enabled: bool = True
    suggest: bool = True
    history: bool = True


@dataclass
class Candidate:
    content: str
    kind: str
    subject: str | None = None


def keywords(text: str) -> list[str]:
    seen: list[str] = []
    for word in _WORD.findall(text.lower()):
        word = word.strip("'-")
        if len(word) >= 3 and word not in _STOP and word not in seen:
            seen.append(word)
    return seen


def normalise(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def looks_secret(text: str) -> bool:
    return bool(_SECRET.search(text))


_PREFERENCE = re.compile(
    r"\b(prefer|like|want|always|never|answer|answers|reply|replies|explain|explanations|"
    r"short|brief|concise|detailed|bullet|tone|language|units|call me)\b",
    re.IGNORECASE,
)


def infer_kind(content: str, subject: str | None) -> str:
    if subject or re.search(r"\b(table|column|means|database)\b", content, re.IGNORECASE):
        return "data"
    if _PREFERENCE.search(content):
        return "preference"
    return "about_you"


_ROLE = (
    r"developer|engineer|designer|student|manager|founder|analyst|scientist|teacher|"
    r"doctor|nurse|writer|researcher|consultant|lawyer|accountant|marketer|freelancer|"
    r"architect|intern|professor|artist"
)
_RELATION = (
    r"manager|boss|team lead|lead|wife|husband|partner|son|daughter|mother|mom|father|dad|"
    r"brother|sister|co-?founder|mentor|colleague|friend"
)
_SIMPLE_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(r"\bmy name is (?P<v>[A-Za-z][\w'-]+(?: [A-Za-z][\w'-]+)?)", re.I),
        "Your name is {V}.",
        "about_you",
    ),
    (
        re.compile(r"\bcall me (?P<v>[A-Za-z][\w'-]{0,30})", re.I),
        "Wants to be called {V}.",
        "preference",
    ),
    (
        re.compile(
            rf"\bmy (?P<rel>{_RELATION}) is (?P<v>[A-Za-z][\w'-]+(?: [A-Za-z][\w'-]+)?)", re.I
        ),
        "Your {rel} is {V}.",
        "about_you",
    ),
    (
        re.compile(rf"\bi(?:'m| am) (?P<a>an?) (?P<v>[\w -]{{0,30}}?(?:{_ROLE}))\b", re.I),
        "You're {a} {v}.",
        "about_you",
    ),
    (
        re.compile(
            r"\bi work (?:at|for) (?P<v>[A-Za-z][\w&.' -]{1,40}?)(?=[,.;!]|$| as | on )", re.I
        ),
        "You work at {V}.",
        "about_you",
    ),
    (
        re.compile(
            r"\bi(?: live|'m based| am based) in (?P<v>[A-Za-z][\w' -]{1,40}?)(?=[,.;!]|$)", re.I
        ),
        "You live in {V}.",
        "about_you",
    ),
    (
        re.compile(
            r"\bi (?:prefer|like|want) (?P<v>(?:short|shorter|brief|concise|detailed|"
            r"longer|simple|step[- ]by[- ]step|bullet|plain)[\w ,'-]{0,60}?)(?=[.;!]|$)",
            re.I,
        ),
        "Prefers {v}.",
        "preference",
    ),
    (
        re.compile(
            r"^(?:please )?(?:always|from now on|going forward|in future)[, ]+(?P<v>.{5,90})$", re.I
        ),
        "{V}.",
        "preference",
    ),
]


def extract_suggestion(text: str, databases: list[str]) -> Candidate | None:
    """At most one thing worth remembering in a message, by fixed patterns only."""
    sentences: list[str] = []
    for sentence in (s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text)):
        if not sentence:
            continue
        if sentence.endswith("?") and ", " in sentence:
            # "I'm a developer, how do indexes work?": the statement before the question.
            sentences.extend(part.strip() for part in sentence.split(", ")[:-1])
        sentences.append(sentence)
    names = {d.lower(): d for d in databases}
    for sentence in sentences:
        if looks_secret(sentence):
            continue
        clause = sentence.rstrip(".!")
        # What a database's words mean: "in shop_db, revenue means total minus refunds".
        match = re.search(
            r"\bin (?P<db>[A-Za-z_][\w-]*),? (?P<term>[\"']?[\w ]{2,30}?[\"']?) means (?P<d>.{3,120})",
            clause,
            re.I,
        ) or re.search(
            r"(?P<term>[\"']?[\w ]{2,30}?[\"']?) means (?P<d>.{3,120}?) in (?P<db>[A-Za-z_][\w-]*)$",
            clause,
            re.I,
        )
        if match and match.group("db").lower() in names:
            db = names[match.group("db").lower()]
            term = match.group("term").strip().strip("\"'")
            definition = match.group("d").strip().rstrip(".")
            return Candidate(f'In {db}, "{term}" means {definition}.', "data", db)
        if sentence.endswith("?"):
            continue
        for pattern, template, kind in _SIMPLE_PATTERNS:
            found = pattern.search(clause)
            if not found:
                continue
            values = {k: (v or "").strip() for k, v in found.groupdict().items()}
            value = values.get("v", "")
            if not value or len(value) > 90:
                continue
            content = template.format(
                v=value,
                V=value[:1].upper() + value[1:],
                rel=values.get("rel", "").lower(),
                a=values.get("a", "a").lower(),
            )
            return Candidate(content[:MAX_CHARS], kind)
    return None


class MemoryService:
    def __init__(self, repositories: Repositories) -> None:
        self.repositories = repositories
        self.repo = repositories.memories

    # -- settings ---------------------------------------------------------------

    def settings(self) -> MemorySettings:
        values = self.repositories.settings.all()
        return MemorySettings(
            enabled=bool(values.get("memory_enabled", True)),
            suggest=bool(values.get("memory_suggest", True)),
            history=bool(values.get("memory_history", True)),
        )

    def update_settings(self, **changes: bool | None) -> MemorySettings:
        for key, value in changes.items():
            if value is not None and key in ("enabled", "suggest", "history"):
                self.repositories.settings.set(f"memory_{key}", bool(value))
        return self.settings()

    # -- reading ----------------------------------------------------------------

    def _kind(self, row: dict[str, Any]) -> str:
        kind = str(row.get("kind") or "")
        if kind in KINDS:
            return kind
        return "preference" if kind == "preference" else "about_you"

    def public(self, row: dict[str, Any]) -> dict[str, Any]:
        title = None
        if row.get("session_id"):
            session = self.repositories.sessions.get(row["session_id"])
            title = session.get("title") if session else None
        return {
            "id": row["id"],
            "content": row["content"],
            "kind": self._kind(row),
            "source": row.get("source") or "restored",
            "status": row.get("status") or "kept",
            "subject": row.get("subject"),
            "pinned": bool(row.get("pinned")),
            "use_count": int(row.get("use_count") or 0),
            "last_used_at": row.get("last_used_at"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "conversation": title,
        }

    def list(self) -> builtins.list[dict[str, Any]]:
        return [self.public(r) for r in self.repo.list("kept")]

    def suggestions(self) -> builtins.list[dict[str, Any]]:
        return [self.public(r) for r in self.repo.list("suggested")]

    def get(self, memory_id: str) -> dict[str, Any]:
        row = self.repo.get(memory_id)
        if row is None:
            raise NotFoundError("That memory no longer exists.", details={"id": memory_id})
        return row

    def counts(self) -> dict[str, Any]:
        kept = self.list()
        by_kind = {k: sum(1 for m in kept if m["kind"] == k) for k in KINDS}
        return {
            "memories": len(kept),
            "restored": sum(1 for m in kept if m["source"] == "restored"),
            "suggestions": self.repo.count("suggested"),
            "past_conversations": self.repo.conversation_count(),
            "by_kind": by_kind,
        }

    def overview(self) -> dict[str, Any]:
        return {
            "settings": asdict(self.settings()),
            "counts": self.counts(),
            "memories": self.list(),
            "suggestions": self.suggestions(),
        }

    # -- writing ----------------------------------------------------------------

    @staticmethod
    def clean(content: str) -> str:
        text = " ".join((content or "").split())
        if not text:
            raise BadRequestError("A memory can't be empty.")
        if len(text) > MAX_CHARS:
            raise BadRequestError(f"Keep a memory under {MAX_CHARS} characters.")
        if looks_secret(text):
            raise BadRequestError(
                "Neo doesn't save passwords, keys, codes or card numbers to memory."
            )
        return text

    def _subject(self, content: str) -> str | None:
        lowered = content.lower()
        for connection in self.repositories.databases.list():
            if re.search(rf"\b{re.escape(connection['name'].lower())}\b", lowered):
                return str(connection["name"])
        for upload in self.repositories.uploads.list():
            if upload["name"].lower() in lowered:
                return str(upload["name"])
        return None

    def _existing(
        self, content: str, statuses: tuple[str, ...] = ("kept",)
    ) -> dict[str, Any] | None:
        wanted = normalise(content)
        for status in statuses:
            for row in self.repo.list(status):
                if normalise(row["content"]) == wanted:
                    return row
        return None

    def remember(
        self,
        content: str,
        *,
        kind: str | None = None,
        subject: str | None = None,
        source: str = "told",
        session_id: str | None = None,
    ) -> dict[str, Any]:
        text = self.clean(content)
        existing = self._existing(text)
        if existing is not None:
            return self.public(existing)
        subject = subject or self._subject(text)
        if kind is not None and kind not in KINDS:
            raise BadRequestError("Choose About you, Preference or Databases & files.")
        row = self.repo.create(
            content=text,
            kind=kind or infer_kind(text, subject),
            source=source,
            subject=subject,
            session_id=session_id,
        )
        return self.public(row)

    def edit(self, memory_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        self.get(memory_id)
        changes = {k: v for k, v in fields.items() if v is not None}
        if "content" in changes:
            changes["content"] = self.clean(str(changes["content"]))
        if "kind" in changes and changes["kind"] not in KINDS:
            raise BadRequestError("Choose About you, Preference or Databases & files.")
        row = self.repo.update(memory_id, changes)
        assert row is not None
        return self.public(row)

    def keep(self, memory_id: str, content: str | None = None) -> dict[str, Any]:
        row = self.get(memory_id)
        if row.get("status") != "suggested":
            return self.public(row)
        changes: dict[str, Any] = {"status": "kept", "source": "suggested"}
        if content is not None:
            changes["content"] = self.clean(content)
        updated = self.repo.update(memory_id, changes)
        assert updated is not None
        return self.public(updated)

    def dismiss(self, memory_id: str) -> None:
        row = self.get(memory_id)
        # Only a fingerprint stays, so the same suggestion isn't made again.
        dismissed = list(self.repositories.settings.get("memory_dismissed") or [])
        dismissed.append(_fingerprint(row["content"]))
        self.repositories.settings.set("memory_dismissed", dismissed[-MAX_DISMISSED:])
        self.repo.delete(memory_id)

    def forget(self, memory_id: str) -> dict[str, Any]:
        row = self.get(memory_id)
        self.repo.delete(memory_id)
        return self.public(row)

    def delete_all(self) -> int:
        self.repositories.settings.set("memory_dismissed", [])
        return self.repo.delete_all()

    def matching(self, query: str) -> builtins.list[dict[str, Any]]:
        """Kept memories that ``query`` describes, for "forget that ..."."""
        wanted = normalise(second_person(query))
        words = set(keywords(query))
        found = []
        for row in self.repo.list("kept"):
            content = normalise(row["content"])
            if wanted and (wanted in content or content in wanted):
                found.append(row)
                continue
            have = set(keywords(row["content"]))
            if words and len(words & have) >= max(1, round(len(words) * 0.6)):
                found.append(row)
        return [self.public(r) for r in found]

    # -- noticing ---------------------------------------------------------------

    def suggest(self, text: str, *, session_id: str | None) -> dict[str, Any] | None:
        settings = self.settings()
        if not (settings.enabled and settings.suggest):
            return None
        databases = [c["name"] for c in self.repositories.databases.list()]
        candidate = extract_suggestion(text, databases)
        if candidate is None or looks_secret(candidate.content):
            return None
        if self._existing(candidate.content, ("kept", "suggested")) is not None:
            return None
        dismissed = set(self.repositories.settings.get("memory_dismissed") or [])
        if _fingerprint(candidate.content) in dismissed:
            return None
        row = self.repo.create(
            content=candidate.content,
            kind=candidate.kind,
            source="suggested",
            status="suggested",
            subject=candidate.subject,
            session_id=session_id,
        )
        return self.public(row)

    # -- using ------------------------------------------------------------------

    def relevant(
        self, text: str, *, database: str | None = None, limit: int = 8
    ) -> builtins.list[dict[str, Any]]:
        """Kept memories that help answer ``text``, best first.

        Each carries ``matched``: true when it answers this request (shared words,
        pinned, or about this database), false when it is only background, such as
        a preference or who you are. Only matched ones count as used.
        """
        if not self.settings().enabled:
            return []
        words = set(keywords(text))
        about_me = bool(_ME.search(text))
        scored: builtins.list[tuple[float, bool, dict[str, Any]]] = []
        for row in self.repo.list("kept"):
            kind = self._kind(row)
            overlap = len(words & set(keywords(row["content"])))
            same_database = bool(
                database and (row.get("subject") or "").lower() == database.lower()
            )
            score = overlap * 2.0
            if row.get("pinned"):
                score += 3
            if kind == "preference":
                score += 1.5
            if kind == "about_you" and about_me:
                score += 1
            if same_database:
                score += 4
            if score > 0:
                matched = bool(overlap or row.get("pinned") or same_database)
                scored.append((score, matched, row))
        scored.sort(key=lambda item: (-item[0], item[2]["updated_at"]))
        return [{**self.public(row), "matched": matched} for _, matched, row in scored[:limit]]

    def notes_for(self, database: str) -> builtins.list[str]:
        """What the user said a database's words mean, for writing its SQL."""
        if not self.settings().enabled:
            return []
        lowered = database.lower()
        return [
            row["content"]
            for row in self.repo.list("kept")
            if (row.get("subject") or "").lower() == lowered
            or (self._kind(row) == "data" and lowered in row["content"].lower())
        ][:12]

    def past_conversations(
        self, text: str, *, session_id: str | None, limit: int = 3
    ) -> builtins.list[dict[str, Any]]:
        """Earlier conversations about what ``text`` asks, newest first."""
        settings = self.settings()
        if not (settings.enabled and settings.history):
            return []
        words = keywords(text)[:6]
        if not words:
            return []
        rows = self.repo.search_messages(words, exclude_session=session_id, limit=60)
        sessions: dict[str, dict[str, Any]] = {}
        for row in rows:
            entry = sessions.setdefault(
                row["session_id"],
                {"title": row["title"], "when": row["created_at"], "words": set(), "excerpts": []},
            )
            lowered = row["content"].lower()
            entry["words"].update(w for w in words if w in lowered)
            if len(entry["excerpts"]) < 2:
                entry["excerpts"].append(
                    {"role": row["role"], "text": " ".join(row["content"].split())[:300]}
                )
        # Most words matched first; among equals, the newest conversation.
        newest = sorted(sessions.values(), key=lambda e: e["when"], reverse=True)
        ranked = sorted(newest, key=lambda e: -len(e["words"]))
        return [
            {"title": e["title"], "when": e["when"], "excerpts": e["excerpts"]}
            for e in ranked[:limit]
        ]

    def mark_used(self, memories: builtins.list[dict[str, Any]]) -> None:
        self.repo.mark_used(m["id"] for m in memories)


def _fingerprint(content: str) -> str:
    return hashlib.sha256(normalise(content).encode()).hexdigest()[:16]
