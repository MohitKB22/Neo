# Architecture

## The organising principle

Every design decision in PRIVIA follows from one rule:

> The language model proposes. A deterministic runtime disposes.

A model is a probabilistic component. Wiring one directly to a filesystem, a
mailbox and a shell means the security properties of the product are the
security properties of a sampled distribution, which is to say, none. So the
model's only output is a structured `ToolCall`, and a separate, boring,
fully-tested runtime decides whether it happens.

That is why the codebase looks the way it does: the interesting code is in
`packages/security` and `packages/tool-runtime`, not in the prompts.

---

## Layers

```
┌──────────────────────────────────────────────────────────────┐
│ Desktop shell             Electron (sandboxed window)        │
│                           starts the bundled backend on a    │
│                           free port with a per-launch token; │
│                           menu-bar icon, Cmd/Ctrl+Shift+Space│
├──────────────────────────────────────────────────────────────┤
│ Desktop client            React + TypeScript + Tailwind      │
│                           13 screens, global search          │
└──────────────────────────────┬───────────────────────────────┘
                               │  HTTP/JSON + SSE, loopback only,
                               │  Bearer token, Host/Origin checks
┌──────────────────────────────▼───────────────────────────────┐
│ API                       FastAPI                            │
│                           request id · size limit · auth     │
│                           rate limit · one error envelope    │
└──────────────────────────────┬───────────────────────────────┘
┌──────────────────────────────▼───────────────────────────────┐
│ Agent                     deterministic state graph          │
│                           INPUT → CLASSIFY → PLAN →          │
│                           POLICY_CHECK → TOOL_SELECTION →    │
│                           EXECUTION → VERIFY → RESPOND       │
└───────┬──────────────────────┬───────────────────┬───────────┘
        │                      │                   │
┌───────▼────────┐  ┌──────────▼─────────┐  ┌──────▼──────────┐
│ LLM router     │  │ Tool runtime       │  │ Memory          │
│ local first    │  │ schema→policy→     │  │ short · long ·  │
│ cloud opt-in   │  │ confirm→timeout→   │  │ semantic        │
│ offline planner│  │ retry→execute      │  │                 │
└───────┬────────┘  └──────────┬─────────┘  └──────┬──────────┘
        │                      │                   │
┌───────▼──────────────────────▼───────────────────▼───────────┐
│ Security       paths · commands · URLs · injection · policy  │
│                secrets · redaction · limits · audit          │
└──────────────────────────────┬───────────────────────────────┘
┌──────────────────────────────▼───────────────────────────────┐
│ Providers      files · notes · calendar · email · browser ·  │
│                terminal   (adapters, no vendor SDKs)         │
└──────────────────────────────┬───────────────────────────────┘
┌──────────────────────────────▼───────────────────────────────┐
│ Storage        SQLite · migrations · repositories            │
└──────────────────────────────────────────────────────────────┘
```

Dependencies point downward only. `packages/security` imports nothing from
`tool-runtime` or `agent-core`, which is what makes it independently testable and
independently trustworthy.

---

## Packages

| Package | Responsibility | Depends on |
|---|---|---|
| `shared-types` | Every cross-boundary model, defined once | pydantic |
| `security` | Every "may this happen?" decision | shared-types |
| `storage` | SQLite engine, migrations, repositories | shared-types, sqlalchemy |
| `observability` | Structured logging with redaction, metrics | shared-types, security |
| `memory` | Layered memory and recall | storage, embeddings, security |
| `tool-runtime` | Registry, middleware chain, execution | security, storage, integrations |
| `agent-core` | The state graph | tool-runtime, llm, memory |
| `packages/notebook` | Notebook: extraction (PDF, DOCX, text, HTML), chunking, hybrid retrieval, grounded answers with verified citations, documents | storage, security, llm, embeddings, integrations |
| `services/llm` | Provider interface and implementations, provider registry, routing, fallback chain | shared-types, security |
| `services/embeddings` | Local and Ollama embedders | shared-types |
| `services/speech` | VAD, STT, TTS, streaming turn detection, the Gemini Live protocol client | shared-types, websockets |
| `services/integrations` | Provider adapters | security, storage |
| `apps/api` | HTTP and WebSocket surface, the container, the voice agent sessions | everything |
| `apps/desktop` | The client | the API |

---

## The agent graph

Every request produces one `AgentRun`, persisted whole. It carries the request
id, session id, intent, plan, permission decisions, tool calls, tool results,
verification checks, per-phase timings and the final response. That record is
what the Activity screen renders, and it is why "what did it just do?" is always
answerable.

**INPUT** normalises the text, scans it for escalation phrasing, and assembles
context: recent turns, pinned memories, and anything semantically recalled.

**CLASSIFY** runs the rule engine first, then asks the model. The model's intent
label wins if it is available; the *entities* are merged, with the rule engine's
kept, because deterministic date and path parsing beats model guessing. With no
model, the rule engine's answer stands alone.

**PLAN** produces a minimal sequence of steps. A step may reference an earlier
result with `${0.files.0.path}`, which is how "find the report and summarise it"
becomes two chained calls. A model that invents a tool name has that step
dropped rather than failing the run.

**TOOL_SELECTION** converts steps into `ToolCall`s, attaching the *tool's*
declared risk and confirmation requirement — never the model's opinion of them.

**EXECUTION** resolves references against prior results, then hands each call to
the runtime. A `ConfirmationRequiredError` pauses the whole run and returns the
preview; nothing further executes.

**VERIFY** is mechanical, not "ask the model if it did well". It checks that
every planned tool ran, that none failed silently, that no side effect happened
without a matching confirmation, that untrusted content was isolated, and that
the reply does not claim an action that did not happen. Failed checks are
appended to the answer rather than hidden.

**RESPOND** generates the reply. With a model, tool results plus quarantined
untrusted blocks go into the prompt. Without one, the composer renders results
from templates.

---

## The middleware chain

Ordering is deliberate:

1. **observability** — outermost, so failures anywhere are still timed and audited.
2. **rate limit** — a runaway loop stops before any work happens.
3. **validation** — invalid arguments never reach the permission engine.
4. **policy** — capabilities checked against the *resolved* resources.
5. **confirmation** — high-impact calls stop and return a preview.
6. **output limit** — a huge file cannot blow up the client.
7. **timeout** — a hard wall-clock budget.
8. **retry** — transient failures only; permission, validation and destructive
   operations never retry.

---

## Trust boundaries

```
   TRUSTED                    │  SEMI-TRUSTED      │  UNTRUSTED
   ───────────────────────────┼────────────────────┼──────────────────────
   PRIVIA's own policy        │  What the user     │  Web pages
   The security package       │  typed or said     │  Email bodies
   The tool registry          │                    │  File contents
   Migrations                 │  (trusted to       │  Command output
                              │   express intent,  │  Model output
                              │   not to grant     │  (structurally
                              │   itself rights)   │   validated, never
                              │                    │   executed as text)
```

Untrusted content crosses into a prompt only inside a `wrap_untrusted` envelope,
and it can never cross into execution at all: only a validated `ToolCall`
reaches the runtime.

---

## Model routing

```
LLMRouter.route()
  ├─ prefer=cloud?           ── needs cloud switch + cloud:inference, else CloudDisabledError
  ├─ mode "selected" + cloud allowed ── ProviderChain[cloud, ticked backups…, local]
  ├─ local model healthy?    ── local (always, in "local_first")
  ├─ cloud allowed + healthy ── ProviderChain[cloud, ticked backups…]
  └─ otherwise               ── offline planner (degraded, never fails)
```

`ProviderRegistry` (services/llm/privia_llm/registry.py) is the only code that
reads a provider key: SecretStore first (`llm.<id>.api_key`), then the
environment. Model choices and the routing policy live in the `settings` table.
Gemini, Groq and OpenRouter share `OpenAICompatibleProvider`; Anthropic keeps its
own adapter. Every HTTP failure becomes `ProviderAuthError`,
`ProviderRateLimitedError` (with the provider's retry delay),
`ProviderQuotaExhaustedError` or `LLMUnavailableError`. All are subclasses of
`LLMUnavailableError`, so code written before the hub still degrades correctly.

`ProviderChain` holds only stages the user allowed. It retries a short rate
limit once, moves on for anything else, never switches a stream that already
produced text, and reports each switch to the agent, which shows it and records
`model.switched` in the audit log next to `cloud.request`.

---

## Notebook

```
add source ── extract (pypdf / stdlib docx / html) ── scan for injection
           ── chunk (paragraphs, headings, never across pages) ── store
           ── embed (current embedder) + FTS5 index
ask ── overview? ── evenly spread passages
    └─ search ── BM25 + vectors, fused by reciprocal rank ── coverage check
          └─ too little evidence ── "the sources don't answer that" (no model call)
    ── label passages S1…Sn, wrap each as untrusted ── router (local / allowed cloud)
    ── verify: keep only labels that were given, rebuild citations from storage
```

`NotebookRepository` filters every query on `notebook_id`, so isolation does not
depend on callers. Without a language model, answers and outlines are built from
quoted sentences instead of templated text. Notebook chat never reaches
`ToolRuntime`.

## Voice agent

```
window ── mic → AudioWorklet (16 kHz PCM) ──┐            ┌── speaker ← PCM queue (flush on barge-in)
                                            ▼            │
                     WS /api/v1/voice/live (Host, Origin, token checked before accept)
                                            │
             ┌──────────── on this device ──┴── Gemini Live ─────────────┐
   TurnDetector (energy, pre-roll)                       backend-held WebSocket to Google
   → VAD → Whisper → Agent.run                           (key from SecretStore, cloud
     (normal routing, tools, confirmations)              permission rechecked every 5 s)
   → system voice (TTS) → PCM                            audio both ways, transcripts,
                                                         interruptions, tool calls
                                                              │
                                    tool call ─► ToolRuntime.execute (policy, confirmation, audit)
                                                 └─ needs approval: stored, shown in the window,
                                                    Gemini told "awaiting confirmation";
                                                    `confirm` from the window → resolve_confirmation
                                                    → run with that id → outcome sent to Gemini
```

`VoiceSession` holds what both engines share: the state machine (`connecting`,
`listening`, `processing`, `speaking`, `interrupted`, `disconnected`, `error`),
event and audio framing, transcripts saved to the conversation, and audit of
session start and end. `resolve_confirmation` is the one function typed chat and
voice use to decide an approval.

## Storage

SQLite in WAL mode with foreign keys enforced, accessed through SQLAlchemy Core
so every statement is visible SQL. Migrations are numbered `.sql` files applied
once inside a transaction and recorded with their SHA-256; editing an applied
migration is detected and refused.

Repositories are the only place that writes SQL. Nothing else in the codebase
contains a query.

---

## Extending it

**A new tool.** Subclass `Tool`, declare an `Args` model, scopes, risk level and
timeout, implement `execute`, and add it to `ALL_TOOLS`. If it can change
anything outside PRIVIA, set `requires_confirmation` and implement
`confirmation()`. A test in `tests/unit/test_misc_units.py` enforces that
high-risk tools confirm.

**A new provider.** Implement the relevant interface in
`services/integrations/base.py`, including a `health_check` that never raises,
and wire it in `registry.build_providers`. Nothing upstream changes.

**A new model backend.** Implement `LLMProvider` (`generate`, `stream`,
`structured_output`, `health_check`). For a local runtime, add it to
`build_local_provider`. For a cloud API, subclass `OpenAICompatibleProvider` if
the service speaks `/chat/completions` (usually only `_is_chat_model` differs),
then add a `ProviderDescriptor` to `registry.PROVIDERS` with an honest privacy
note and limits note. AI Model Hub picks it up from there.

**A new allowlisted command.** Add a `CommandRule`. Prefer denying flags over
allowing programs, and set `always_confirm` for anything that changes state.
