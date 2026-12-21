# API reference

Base URL: `http://127.0.0.1:8756`. Interactive docs at `/docs`, machine-readable
schema at `/openapi.json`.

## Authentication and access

When `PRIVIA_API_TOKEN` is set, every endpoint except `/health`, `/docs`,
`/redoc` and `/openapi.json` requires it. The desktop app always sets one: it
generates a new random token on every launch. For `make dev-api` on loopback the
token is optional. Binding to a non-loopback address without a token is a
start-up failure.

```http
Authorization: Bearer <PRIVIA_API_TOKEN>
```

Independently of the token, the API answers only to loopback `Host` names
(`127.0.0.1`, `localhost`, `[::1]`, plus `PRIVIA_ALLOWED_HOSTS`) and refuses
browser requests from any `Origin` other than the desktop app or the local dev
server. Both refusals return `403 FORBIDDEN`.

Streams (`/api/v1/chat/stream`, `/api/v1/audit/stream`) are server-sent events.
Read them with `fetch`, which can send the token; `EventSource` cannot.

## Errors

Every failure uses one envelope. Stack traces never appear.

```json
{
  "error": {
    "code": "TOOL_PERMISSION_DENIED",
    "message": "PRIVIA needs your permission for: files:read",
    "request_id": "req_01J...",
    "details": { "missing_scopes": ["files:read"], "resources": ["/home/me/Documents"] }
  }
}
```

| Status | Codes |
|---|---|
| 400 | `BAD_REQUEST` |
| 401 | `UNAUTHORIZED` |
| 403 | `TOOL_PERMISSION_DENIED`, `PATH_NOT_ALLOWED`, `COMMAND_NOT_ALLOWED`, `SSRF_BLOCKED`, `CLOUD_DISABLED` |
| 404 | `NOT_FOUND`, `TOOL_NOT_FOUND` |
| 409 | `CONFLICT` |
| 413 | `PAYLOAD_TOO_LARGE` |
| 422 | `VALIDATION_ERROR`, `TOOL_INVALID_ARGUMENTS` |
| 428 | `CONFIRMATION_REQUIRED` |
| 429 | `RATE_LIMITED`, `PROVIDER_RATE_LIMITED`, `PROVIDER_QUOTA_EXHAUSTED` |
| 500 | `INTERNAL_ERROR` |
| 502 | `PROVIDER_AUTH` (a cloud provider rejected the key), `LLM_INVALID_OUTPUT` |
| 503 | `LLM_UNAVAILABLE`, `STT_UNAVAILABLE`, `TTS_UNAVAILABLE`, `INTEGRATION_UNAVAILABLE` |
| 504 | `TOOL_TIMEOUT` |

Every response carries `x-request-id`; it appears in the local log and in the
error envelope, which is how you correlate the two.

---

## System

### `GET /health`

Liveness. Never touches the network.

```json
{ "status": "ok", "version": "1.0.0", "uptime_seconds": 42.1,
  "checks": { "database": "ok", "tools": 38, "allowed_directories": 1 } }
```

`status` is `degraded` when PRIVIA runs but something is limited, for example no
folders allowed yet.

### `GET /api/v1/status`

Everything the client needs for its status bar: models, speech, integrations,
privacy posture, database, warnings.

### `GET /api/v1/metrics`

In-process counters and timers. Local only; there is no exporter.

---

## Chat

### `POST /api/v1/chat`

```json
{
  "message": "Find the project report and summarise it",
  "session_id": "ses_01J...",
  "confirmation_id": null,
  "confirm": null,
  "speak": false,
  "prefer": null
}
```

Response:

```json
{
  "run_id": "run_01J...",
  "session_id": "ses_01J...",
  "response": "Summary of project_report.md: revenue grew 12 percent...",
  "status": "completed",
  "intent": "summarize",
  "processing_location": "local",
  "model_used": "ollama:llama3.1:8b",
  "tool_calls": [ ... ],
  "tool_results": [ ... ],
  "pending_confirmation": null,
  "accessed_resources": ["/home/me/Documents/project_report.md"],
  "permission_prompt": null,
  "duration_ms": 812
}
```

**The confirmation flow.** When an action has consequences, `status` is
`awaiting_confirmation` and `pending_confirmation` holds the preview:

```json
{
  "id": "cfm_7QK...",
  "tool_name": "files.delete",
  "title": "Permanently delete this file?",
  "summary": "Delete /home/me/Documents/old-draft.txt. This cannot be undone.",
  "risk_level": "critical",
  "details": { "Path": "/home/me/Documents/old-draft.txt", "Size": "2,048 bytes",
               "Recoverable": "No. The file is removed, not moved to the trash." },
  "destructive": true
}
```

Resend the **same message** with the id and a decision:

```json
{ "message": "Delete the file /home/me/Documents/old-draft.txt", "session_id": "ses_...",
  "confirmation_id": "cfm_7QK...", "confirm": true }
```

The id is a hash of the session, the tool and the exact arguments, so it matches
only if nothing changed. Each id is single use and expires after 15 minutes.

**The permission flow.** When a scope is missing, the run completes, explains
itself, and returns `permission_prompt`. Grant it via `POST /api/v1/permissions`
and send the message again.

### `POST /api/v1/chat/stream`

Same body as `/chat`. Server-sent events, one JSON object per `data:` line:

| `type` | Meaning |
|---|---|
| `start` | `session_id`, `request_id` |
| `status` | the phase now running (`classify`, `plan`, `respond`); `phase: "model"` means a cloud model failed and the run moved to a backup you allowed or to the local model, with a `message` saying which and why |
| `tool` | a tool is about to run, with the model's justification |
| `token` | a piece of the reply as the model produces it |
| `confirmation` | the run paused for approval; carries the full preview |
| `done` | the complete run: `response` (final text), `status`, `tool_calls`, `tool_results`, `permission_prompt`, `processing_location`, `model_used`, `duration_ms` |
| `error` | the stream failed; nothing was changed |

Closing the connection stops the run; it is recorded with error code
`CANCELLED`. Sending `confirm: false` with a `confirmation_id` ends the turn
without running anything, exactly like `/chat`.

## Tools

- `GET /api/v1/tools` — every registered tool with its schema, scopes, risk and
  whether it confirms.
- `GET /api/v1/tools/{name}` — one tool.
- `POST /api/v1/tools/execute` — run a tool directly. **The same runtime, the
  same permission checks and the same confirmation gate apply.** This exists so
  the UI can act on a button press, not to bypass policy.

```json
{ "tool_name": "files.search", "arguments": { "query": "report" } }
```

When confirmation is required this returns `428` with the preview in
`error.details.confirmation`. Retry with `confirmation_id`; the session is taken
from the stored record, so an approval cannot be moved between sessions.

---

## Permissions

- `GET /api/v1/permissions` — every scope, its state, and any resource narrowing.
- `POST /api/v1/permissions` — `{"scope": "files:read", "grant": true, "resources": ["/home/me/Documents"]}`
- `POST /api/v1/permissions/directories` — allow a folder. Refuses `/`, `/etc`,
  `/proc` and friends. Allowing a folder grants no scope on its own.
- `DELETE /api/v1/permissions/directories` — stop allowing a folder.
- `POST /api/v1/permissions/reset` — revoke everything.

Scopes: `files:read|write|delete`, `notes:read|write`,
`browser:read`, `terminal:exec`, `cloud:inference`.

---

## Models

| Method | Path | |
|---|---|---|
| `GET` | `/api/v1/models` | Local provider, active model and health, installed Ollama models, cloud status |
| `PUT` | `/api/v1/models/local` | `{"model": "llama3.2:3b"}`. Must be installed in Ollama. Persisted across restarts. |

### AI Model Hub

Cloud providers: `gemini`, `groq`, `openrouter`, `openai`, `anthropic`. No
endpoint returns a key. Saving a key, choosing a model or a routing mode never
turns cloud processing on; that still takes `POST /api/v1/privacy` and the
`cloud:inference` permission.

| Method | Path | |
|---|---|---|
| `GET` | `/api/v1/models/providers` | Every provider (privacy note, limits, `configured`, `key_source`, `model`), the routing policy, cloud switch and permission state. Contacts no provider. |
| `PUT` | `/api/v1/models/providers/{id}/key` | `{"api_key": "…"}`. Stored in the keychain or encrypted store; the first key saved becomes the cloud model. Malformed keys are refused without being echoed. |
| `DELETE` | `/api/v1/models/providers/{id}/key` | Remove a stored key. Keys from `.env` must be removed there. |
| `POST` | `/api/v1/models/providers/{id}/test` | Lists the provider's models with the key (no conversation is sent). Returns `health` (with any `quota` figures the provider reported) and `models`. If the chosen model is not offered, picks the default, a free model, or the first one, and says so. |
| `GET` | `/api/v1/models/providers/{id}/models` | Models this key can use. |
| `PUT` | `/api/v1/models/providers/{id}/model` | `{"model": "gemini-2.5-pro"}` |
| `PUT` | `/api/v1/models/active` | The Workspace switcher. `{"provider": "ollama", "model": "llama3.1:8b"}` sets the local model and `local_first`; a cloud provider sets it as the cloud model and `selected`. |
| `PUT` | `/api/v1/models/routing` | Any of `{"mode": "local_first" \| "selected", "cloud_provider": "groq", "fallback": ["groq", "openrouter"]}`. `fallback` is the ordered list of backups and is empty unless you set it. |

Cloud failures are normalised: a rejected key is `PROVIDER_AUTH` and is never
retried; a short rate limit is retried once after the delay the provider asked
for (at most 8 s); a used-up daily quota is `PROVIDER_QUOTA_EXHAUSTED`. Each
then moves to the next backup you ticked, then the local model.

## Approvals

| Method | Path | |
|---|---|---|
| `GET` | `/api/v1/approvals` | Unanswered, unexpired confirmations with their full preview. Listing never approves; answer in the conversation with `confirmation_id` and `confirm`. |

## Preferences

| Method | Path | |
|---|---|---|
| `GET` | `/api/v1/preferences` | `onboarding_completed`, `start_screen`, `sidebar_collapsed`, `reduce_motion`, `home_news`, `home_cards` |
| `PUT` | `/api/v1/preferences` | Partial update. Unknown keys are rejected with 422, so this cannot change security settings. |

## Notes, files, sessions

- `GET|POST /api/v1/notes`, `GET|PUT|DELETE /api/v1/notes/{id}`
- `GET /api/v1/files/roots|list|search|read|metadata` — read-only, and subject to
  exactly the same path guard the tools use.
- `GET|POST /api/v1/sessions`, `GET|DELETE /api/v1/sessions/{id}`

## Audit

- `GET /api/v1/audit` — filter by `action`, `run_id`, `session_id`, `minutes`.
- `GET /api/v1/audit/runs` and `/runs/{id}` — a run with its calls and events.
- `GET /api/v1/audit/stream` — live SSE feed.
- `DELETE /api/v1/audit` — clearing the log is itself the first new entry.

## Privacy

- `GET /api/v1/privacy` — full posture.
- `POST /api/v1/privacy` — toggles. Enabling cloud without a configured provider
  and key is a `400`.
- `GET /api/v1/privacy/export` — everything stored about you, as JSON.
  Credentials are excluded by design.
- `POST /api/v1/privacy/purge?conversations=&audit_log=&retired=` — each
  category is opt-in, so nothing goes by accident. `retired` erases what
  Memory, Email and Notebook left behind; `GET /api/v1/privacy` reports it as
  `retired_data` (counts, only when there is some), and the export includes it
  under `retired_features`.

## Integrations and secrets

- `GET /api/v1/integrations` — health of every adapter.
- `GET /api/v1/integrations/secrets` — which credentials exist and where.
  **Never their values.**
- `POST /api/v1/integrations/secrets` — only a fixed set of keys is accepted.
- `DELETE /api/v1/integrations/secrets/{key}`

## Voice

- `GET /api/v1/voice/status` — availability and the recording policy.
- `POST /api/v1/voice/transcribe` — multipart WAV. Silence returns
  `speech_detected: false` and an empty transcript rather than an invented one.
- `POST /api/v1/voice/synthesize` — WAV as base64.

Audio is processed in memory and never written to disk by the server.

### Voice agent

- `GET /api/v1/voice/agent` — the saved voice settings (`mode`, `live_model`,
  `live_voice`, `live_tools`), whether on-device speech is installed, and what
  Gemini Live still needs (`key_configured`, `cloud_processing`,
  `cloud_inference`, `allowed`, `reason`). Never contains a key.
- `PUT /api/v1/voice/agent` — change any of the four settings. `mode` is
  `local` or `gemini`; `live_voice` must be one of the listed voices or `""`.
- `GET /api/v1/voice/agent/models` — asks Google which live models the saved
  Gemini key can use. Sends only the key; nothing you said.

### `WS /api/v1/voice/live`

A live spoken conversation. HTTP middleware does not run for WebSockets, so
the route itself refuses a foreign `Host` or `Origin` and, when a token is set,
a missing or wrong token. Browsers cannot put headers on a WebSocket, so the
token is offered as a subprotocol: `Sec-WebSocket-Protocol: privia.v1,
privia-token.<token>`. The server selects `privia.v1` and never echoes the
token. A non-browser client may send `Authorization: Bearer <token>` instead.
Only one voice session runs at a time.

**Client to server.** The first message must be
`{"type": "start", "mode": "local" | "gemini", "session_id"?: "..."}`. After
`ready`, binary frames are microphone audio: 16-bit little-endian mono PCM at
16 kHz, at most 64 KiB per frame. Text frames are JSON:

| `type` | Fields | Meaning |
| --- | --- | --- |
| `audio_end` | | The microphone was muted; finish the current turn. |
| `text` | `text` | A typed turn. |
| `interrupt` | | Stop talking (barge-in by button). |
| `confirm` | `confirmation_id`, `approve` | The person's decision on a pending action. |
| `end` | | End the session. |

**Server to client.** Binary frames are speech: 16-bit mono PCM at the rate of
the latest `audio_format` event (24 kHz). JSON events:

| `type` | Fields |
| --- | --- |
| `ready` | `mode`, `session_id`, `processing`, `speech_output`, `model`?, `tools`? |
| `state` | `state`: `connecting`, `listening`, `processing`, `speaking`, `interrupted`, `disconnected`, `error` |
| `audio_format` | `sample_rate` |
| `transcript` | `role` (`user` or `assistant`), `text`, `final` (partial Gemini fragments have `final: false`) |
| `speech_started` | On-device mode heard speech start; stop playback. |
| `interrupted` | The person talked over the reply; drop queued audio. |
| `turn_complete` | |
| `tool` | `name`, `status` (`running`, `done`, `failed`, `awaiting_confirmation`), `accessed_resources`? |
| `activity` | On-device mode: the agent's progress event. |
| `confirmation` | `confirmation`: the same object as chat's `pending_confirmation`. |
| `confirmation_result` | `confirmation_id`, `approved` |
| `notice` | `message` |
| `error` | `code`, `message`, `recoverable`. Non-recoverable codes: `CLOUD_NOT_ALLOWED`, `STT_UNAVAILABLE`, `LIVE_AUTH`, `LIVE_QUOTA`, `LIVE_MODEL`, `LIVE_NETWORK`, `LIVE_CLOSED`, `CONFLICT` (another session is running). |

A `confirm` is checked exactly like chat's `confirmation_id`: it must exist,
belong to this conversation, be unanswered and unexpired. A model never sends
one.

---

## Example: a complete session

```bash
BASE=http://127.0.0.1:8756

# 1. Allow a folder, then grant the capability. Both are needed.
curl -s $BASE/api/v1/permissions/directories \
  -H 'content-type: application/json' \
  -d '{"path":"'"$HOME"'/Documents"}'

curl -s $BASE/api/v1/permissions \
  -H 'content-type: application/json' \
  -d '{"scope":"files:read","grant":true,"resources":["'"$HOME"'/Documents"]}'

# 2. Ask something.
curl -s $BASE/api/v1/chat \
  -H 'content-type: application/json' \
  -d '{"message":"Find the project report and summarise it"}' | jq .response

# 3. A high-impact action pauses.
SESSION=$(curl -s $BASE/api/v1/sessions -H 'content-type: application/json' \
  -d '{"title":"demo"}' | jq -r .session_id)

curl -s $BASE/api/v1/permissions -H 'content-type: application/json' \
  -d '{"scope":"files:delete","grant":true,"resources":["'"$HOME"'/Documents"]}' >/dev/null

ASK='Delete the file '"$HOME"'/Documents/old-draft.txt'
CFM=$(curl -s $BASE/api/v1/chat -H 'content-type: application/json' \
  -d '{"message":"'"$ASK"'","session_id":"'"$SESSION"'"}' | jq -r .pending_confirmation.id)

# 4. Approve it explicitly.
curl -s $BASE/api/v1/chat -H 'content-type: application/json' \
  -d '{"message":"'"$ASK"'","session_id":"'"$SESSION"'","confirmation_id":"'"$CFM"'","confirm":true}' | jq .response

# 5. See exactly what happened.
curl -s "$BASE/api/v1/audit?limit=20" | jq -r '.events[] | "\(.timestamp) \(.action) \(.target // "")"'
```
