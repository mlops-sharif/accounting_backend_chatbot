# Frontend API

Contract for rebuilding the chat product. The reference UI in `ui/` is a working client of this same API. Open `https://chatbot.vazheai-demo.ir/ui/`.

Base URL: `https://chatbot.vazheai-demo.ir`. Every path below is relative to that host.

Interactive schema: `GET /docs` and `GET /openapi.json`. The message stream is Server-Sent Events. OpenAPI lists that route as a response, but the event fields below are the ones the client should parse.

## Conventions

JSON request and response bodies. Send `Content-Type: application/json` on every `POST` that has a JSON body.

Exception: `POST /api/admin/qa/import` and `POST /api/admin/library/datasets/{dataset_id}/documents` are `multipart/form-data`. Build a `FormData` body and **do not** set `Content-Type` yourself (the browser must add the boundary).

Authenticated routes expect:

```http
Authorization: Bearer <access_token>
```

There is no refresh token and no logout route. Store the access token and drop it on logout. A `401` on any route other than login means the token is missing, expired, or the user is inactive. Clear the token and return to the login screen.

| Item | Value |
| --- | --- |
| Token algorithm | HS256 JWT |
| Token lifetime | `JWT_EXPIRE_SECONDS`, default `604800` (7 days) |
| Claims | `sub` (user id), `role` (`user` or `admin`), `exp` |
| CORS | `https://chatbot.vazheai-demo.ir`. Credentials are allowed. |
| Timestamps | ISO 8601 UTC, for example `2026-11-12T14:30:00.123456+00:00` |
| Ids | UUID strings |
| Lists | No pagination and no query parameters |

Validation failures from the framework use HTTP `422` and a `detail` array:

```json
{
  "detail": [
    {
      "type": "string_too_short",
      "loc": ["body", "password"],
      "msg": "String should have at least 8 characters",
      "input": "short"
    }
  ]
}
```

Application errors use HTTP `4xx` and a string `detail`:

```json
{ "detail": "Invalid username or password" }
```

Show `detail` when it is a string. A missing session that belongs to another user is `404` with `"Session not found"`, the same as a session that does not exist.

`DELETE` responses are `204` with an empty body.

## Screens

The reference UI is Persian and right-to-left. Stage labels already come from the API in Persian. Use `stages[].label`. Do not keep a second copy of those labels.

| Screen | Who | What it does |
| --- | --- | --- |
| Login | public | `POST /api/auth/login`, then store `access_token` |
| Chatbot list | signed in | `GET /api/auth/me` and `GET /api/chatbots`. Show **admin trace**, **library**, and **QA** links when `role` is `admin` |
| Session list | signed in | Sessions for one chatbot. Create, open, or delete |
| Chat | owner | History, live stage stepper, composer |
| Admin traces | admin | Every **chat** session, then one session's plan/gather/check/RAG trace and token totals |
| Admin library | admin | List existing RAGFlow datasets and their documents. Show whether each file is parsed and whether its chunks are in Elasticsearch. Upload or delete a markdown file. Reference: `/ui/library.html` |
| Admin QA | admin | Upload `qa.json`, filter tested/untested docs, delete a document from the bank, view score analytics (global + per-document metric cards), run all questions or a single bank item, poll scores. Reference: `/ui/qa.html` |

Admin QA runs the same agentic graph as chat, but **does not** create a Redis chat session. Results never appear under Admin traces. Show QA progress only on the QA screen.

The library screen does not create RAGFlow datasets, change parser settings, or edit chunks. Those stay in the RAGFlow UI. It only lists datasets that already exist, then adds or removes markdown in the one the admin selected.

The current chatbot:

| Field | Value |
| --- | --- |
| `id` | `d78b0306-02d0-4439-a9f3-3dc2a465dc11` |
| `slug` | `audit-standards` |
| `display_name` | استانداردهای حسابداری و حسابرسی |

Pass `id` in chatbot URLs. `slug` is a display label.

## Auth

### `POST /api/auth/login`

Public. Usernames are trimmed and lowercased before lookup.

Request:

| Field | Type | Rules |
| --- | --- | --- |
| `username` | string | required |
| `password` | string | required |

```json
{ "username": "admin", "password": "the-admin-password" }
```

`200`:

| Field | Type | Notes |
| --- | --- | --- |
| `access_token` | string | JWT |
| `token_type` | string | always `"bearer"` |

```json
{ "access_token": "<jwt>", "token_type": "bearer" }
```

| Status | `detail` |
| --- | --- |
| `401` | `Invalid username or password` |

Inactive users get the same `401`. There is no public registration.

### `GET /api/auth/me`

Signed in.

`200`:

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string (UUID) | |
| `username` | string | stored lowercase |
| `full_name` | string | |
| `role` | string | `"user"` or `"admin"` |
| `is_active` | boolean | inactive users cannot obtain a token |

```json
{
  "id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
  "username": "admin",
  "full_name": "Admin",
  "role": "admin",
  "is_active": true
}
```

### `POST /api/auth/users`

Admin only. Creates another account. There is no update, deactivate, or password-change route.

Request:

| Field | Type | Rules |
| --- | --- | --- |
| `username` | string | required. After trim and lowercase it must match `^[\w.-]{3,64}$` (letters, digits, `_`, `.`, `-`, length 3–64) |
| `password` | string | required, minimum 8 characters |
| `full_name` | string | required, non-empty after trim |
| `role` | string | optional, default `"user"`. Only `"user"` or `"admin"` |

```json
{
  "username": "sara",
  "password": "secret-pass",
  "full_name": "Sara Ahmadi",
  "role": "user"
}
```

`201`: the same `User` object as `GET /api/auth/me`.

| Status | `detail` |
| --- | --- |
| `401` | `Not authenticated` |
| `403` | `Admin only` |
| `409` | `A user with this username already exists` |
| `422` | `Enter a valid username`, `Role must be user or admin`, `Full name is required`, or a framework validation array |

## Chatbots

### `GET /api/chatbots`

Signed in. One object per bot that has a `manifest.yaml`.

`200` is an array of:

| Field | Type |
| --- | --- |
| `id` | string |
| `slug` | string |
| `display_name` | string |
| `description` | string |

```json
[
  {
    "id": "d78b0306-02d0-4439-a9f3-3dc2a465dc11",
    "slug": "audit-standards",
    "display_name": "استانداردهای حسابداری و حسابرسی",
    "description": "Questions about approved Iranian accounting and auditing standards."
  }
]
```

### `GET /api/chatbots/{chatbot_id}/example-questions`

Signed in. Starter questions for a new chat. The list comes from that bot's `config/example_questions.json` (for this bot, `src/chatbots/audit_standards/config/example_questions.json`). Edit that file to change what a new session offers. Each string is both the label and the question the client sends.

`200`:

| Field | Type | Notes |
| --- | --- | --- |
| `questions` | string[] | Empty when that bot has no file |

```json
{
  "questions": [
    "کمک بلاعوض دولت چگونه شناسایی می‌شود؟"
  ]
}
```

| Status | `detail` |
| --- | --- |
| `404` | `Chatbot not found` |
| `500` | `example_questions.json is not valid JSON`, or another file-shape error |

Show these only when the session `history` is empty. A click sends that string as `question` on `POST /api/sessions/{id}/messages`.

## Sessions

A session belongs to one user and one chatbot. Redis deletes it after `CHAT_SESSION_TTL_SECONDS` (default 7 days) with no writes. Each message refreshes that timer. `ttl_seconds` on responses is the remaining lifetime in seconds, or `null` when Redis has no TTL.

A brand-new session has `state: "idle"` and an empty `history`. List endpoints omit it until the user has sent a question. `GET /api/sessions/{id}` still returns it, which is how the chat screen opens a session that was just created.

`title` is the first user message, trimmed. It is `""` before that.

### `POST /api/chatbots/{chatbot_id}/sessions`

Signed in. No request body.

`201`: a session summary (see below).

| Status | `detail` |
| --- | --- |
| `404` | `Chatbot not found` |

### `GET /api/chatbots/{chatbot_id}/sessions`

Signed in. The caller's sessions for that chatbot that already contain a question, newest activity first.

`200`: an array of session summaries.

| Status | `detail` |
| --- | --- |
| `404` | `Chatbot not found` |

### `GET /api/sessions/{session_id}`

Owner only. Full snapshot: history, the stage stepper, and every completed turn. Poll this while a question is running. The snapshot stays correct if the event stream drops.

`200`: a session detail (see below).

| Status | `detail` |
| --- | --- |
| `404` | `Session not found` |

### `DELETE /api/sessions/{session_id}`

Owner only. Removes the session, its history, and its traces.

`204` empty.

| Status | `detail` |
| --- | --- |
| `404` | `Session not found` |

### `POST /api/sessions/{session_id}/messages`

Owner only. Asks one question and streams pipeline stages.

Request:

| Field | Type | Rules |
| --- | --- | --- |
| `question` | string | required. Whitespace-only is rejected |

```json
{ "question": "کمک بلاعوض دولت چگونه شناسایی می‌شود؟" }
```

| Status | `detail` |
| --- | --- |
| `422` | `Question is empty` |
| `404` | `Session not found` or `Chatbot not found` |

Success is `200` with `Content-Type: text/event-stream`, `Cache-Control: no-cache`, and `X-Accel-Buffering: no`. The body is not JSON. Read it as a stream. Do not wait for the whole body before painting stages.

Each event is one SSE frame, separated by a blank line:

```text
event: stage
data: {"state":"retrieving_scope","session_id":"...","at":"...","stages":[...]}

```

`event` is always `stage`. `data` is one JSON object. Parse the line that starts with `data:`.

Disable the composer while `state` is one of `started`, `analyzing`, `retrieving_scope`, `reranking_scope`, `routing`, `retrieving_full`, `reranking`, `checking`, `answering`. The reference UI also polls `GET /api/sessions/{id}` once a second during those states, then reloads the session and the session list when the stream ends.

Assistant `content` is Persian Markdown. Render it. Do not treat it as HTML from the server.

## Session summary

Returned by create, by both list routes, and as the base of a session detail.

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string (UUID) | |
| `user_id` | string (UUID) | |
| `chatbot_id` | string | manifest id |
| `title` | string | first user message, or `""` |
| `state` | string | see states below |
| `created_at` | string | ISO 8601 |
| `updated_at` | string | ISO 8601 |
| `ttl_seconds` | number or `null` | seconds until Redis expiry |
| `usage` | object | totals across every turn in the session |

`usage` on a summary:

| Field | Type | Notes |
| --- | --- | --- |
| `total_tokens` | number | sum of reported stage totals. `0` when nothing was reported |
| `embedding` | token counts or `null` | dataset A plus dataset B |
| `reranker` | token counts or `null` | |
| `llm` | token counts or `null` | the answer model |

Token counts:

| Field | Type |
| --- | --- |
| `prompt_tokens` | number or `null` |
| `completion_tokens` | number or `null` |
| `cache_tokens` | number or `null`, optional | cached / cache-read tokens when the vendor reported them |
| `total_tokens` | number or `null` |
| `estimated` | boolean, optional | present and `true` when the vendor did not report a count and the server counted the words it sent |

`null` means that API did not report usage. Do not display `null` as zero. The reference UI prints an em dash. A `~` suffix means `estimated` is true. The admin trace layout is specified in `docs/nextjs-admin-trace.md`.

```json
{
  "id": "3f1c0c2e-8b4a-4d1e-9c2a-0a6b1e4d9f10",
  "user_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
  "chatbot_id": "d78b0306-02d0-4439-a9f3-3dc2a465dc11",
  "title": "کمک بلاعوض",
  "state": "completed",
  "created_at": "2026-11-12T14:00:00+00:00",
  "updated_at": "2026-11-12T14:00:12+00:00",
  "ttl_seconds": 604788,
  "usage": {
    "total_tokens": 1200,
    "embedding": null,
    "reranker": null,
    "llm": { "prompt_tokens": 900, "completion_tokens": 300, "total_tokens": 1200 }
  }
}
```

## Session detail

`GET /api/sessions/{id}` and `GET /api/admin/sessions/{id}` add these fields to the summary:

| Field | Type | Notes |
| --- | --- | --- |
| `history` | message[] | user and assistant messages, in order |
| `followups` | string[] | Next questions for the latest completed turn. Empty while a question is running, after a failure, and when the model suggested none. A click sends that string as the next `question` |
| `progress` | progress event[] | timestamps for the turn that is running now. Empty after the turn is saved |
| `stages` | stage row[] | stepper for the current turn, derived from `state` and `progress` |
| `turns` | turn[] | one object per finished question, oldest first |

Message:

| Field | Type | Notes |
| --- | --- | --- |
| `role` | string | `"user"` or `"assistant"` |
| `content` | string | the question, or Markdown for the assistant |
| `created_at` | string | ISO 8601 |

Progress event:

| Field | Type |
| --- | --- |
| `state` | string |
| `at` | string (ISO 8601) |

Stage row. The array is always these ten steps, in this order. Render every row. Do not drop a step because its work is fast or because rerank was not configured. A second gather round may re-enter the RAG stages after `checking`; the stepper marks earlier rows `done` again when that happens.

| `id` | `label` |
| --- | --- |
| `started` | شروع |
| `analyzing` | تحلیل نیازها |
| `retrieving_scope` | مجموعه الف |
| `reranking_scope` | بازرتبه‌بندی الف |
| `routing` | مسیریابی |
| `retrieving_full` | مجموعه ب |
| `reranking` | بازرتبه‌بندی ب |
| `checking` | بررسی کفایت |
| `answering` | پاسخ |
| `completed` | انجام شد |

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | one of the ids above |
| `label` | string | Persian label from the API |
| `status` | string | `pending`, `current`, `done`, or `failed` |
| `at` | string | present only after that step has a timestamp |

`failed` is not its own row. On failure, steps that already ran are `done`, later steps are `pending`, and `completed` is `status: "failed"`. Its `at` is the failure time when one was stored.

While a question runs, `history` already contains the user message. The assistant message is appended only after `state` becomes `completed` and the answer text is non-empty. A failed turn does not append an assistant message. Read `turns[last].error` and show that string.

## Stage stream payload

Every `data` JSON object:

| Field | Type | Notes |
| --- | --- | --- |
| `state` | string | the step that just started, or `completed` or `failed` |
| `session_id` | string | |
| `at` | string or `null` | timestamp of the latest progress event |
| `stages` | stage row[] | replace the stepper with this array |
| `turn_id` | string | present on the final `completed` or `failed` event |
| `answer` | string or `null` | present on `completed` |
| `followups` | string[] | present on the final `completed` or `failed` event. On `failed` it is `[]`. These are not part of `answer` |
| `error` | string | present on `failed` |
| `usage` | object | present on the final event. This is one turn's usage, not the session total. Shape is the turn `usage` object below |

States, in order:

1. `started`
2. `analyzing` — split the question into information needs (planner). Also emitted when open needs are refined before another gather round
3. `retrieving_scope` — search dataset A (scope and definitions) per open need query
4. `reranking_scope` — rerank dataset A and keep one chunk per document. The event is still emitted when rerank is not configured
5. `routing` — union `standard_id` values from dataset A hits
6. `retrieving_full` — search dataset B (full clause text) per open need, always filtered by those ids. Skipped when A returned no ids
7. `reranking` — merge, reorder dataset B clauses, drop scores below `score_floor`, then cut to the clause cap. The event is still emitted when rerank is not configured
8. `checking` — mark needs satisfied when tagged clauses cover them; may loop back into RAG stages
9. `answering`
10. `completed` or `failed`

A normal run emits `started`, then each pipeline step as it begins, then one final `completed` event. The final event is the one that carries `answer`, `followups`, and `usage`.

```json
{
  "state": "completed",
  "session_id": "3f1c0c2e-8b4a-4d1e-9c2a-0a6b1e4d9f10",
  "at": "2026-11-12T14:00:12.000000+00:00",
  "stages": [
    { "id": "started", "label": "شروع", "status": "done", "at": "2026-11-12T14:00:01+00:00" },
    { "id": "analyzing", "label": "تحلیل نیازها", "status": "done", "at": "2026-11-12T14:00:01+00:00" },
    { "id": "retrieving_scope", "label": "مجموعه الف", "status": "done", "at": "2026-11-12T14:00:02+00:00" },
    { "id": "reranking_scope", "label": "بازرتبه‌بندی الف", "status": "done", "at": "2026-11-12T14:00:02+00:00" },
    { "id": "routing", "label": "مسیریابی", "status": "done", "at": "2026-11-12T14:00:03+00:00" },
    { "id": "retrieving_full", "label": "مجموعه ب", "status": "done", "at": "2026-11-12T14:00:04+00:00" },
    { "id": "reranking", "label": "بازرتبه‌بندی ب", "status": "done", "at": "2026-11-12T14:00:06+00:00" },
    { "id": "checking", "label": "بررسی کفایت", "status": "done", "at": "2026-11-12T14:00:07+00:00" },
    { "id": "answering", "label": "پاسخ", "status": "done", "at": "2026-11-12T14:00:08+00:00" },
    { "id": "completed", "label": "انجام شد", "status": "done", "at": "2026-11-12T14:00:12+00:00" }
  ],
  "turn_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "answer": "بر اساس بند …",
  "followups": [
    "شناسایی کمک بلاعوض در چه تاریخی انجام می‌شود؟"
  ],
  "usage": {
    "total_tokens": 1200,
    "stages": {
      "analyzing": null,
      "refine": null,
      "dataset_a": null,
      "rerank_scope": null,
      "dataset_b": null,
      "rerank": null,
      "check": null,
      "answer": { "prompt_tokens": 900, "completion_tokens": 300, "total_tokens": 1200 }
    },
    "models": {
      "embedding": {
        "tokens": null,
        "dataset_a": { "tokens": null },
        "dataset_b": { "tokens": null }
      },
      "reranker": {
        "model": null,
        "tokens": null,
        "dataset_a": { "model": null, "tokens": null },
        "dataset_b": { "model": null, "tokens": null }
      },
      "llm": {
        "model": "the-answer-model",
        "tokens": { "prompt_tokens": 900, "completion_tokens": 300, "total_tokens": 1200 },
        "analyzing": { "tokens": null },
        "refine": { "tokens": null },
        "answer": { "tokens": { "prompt_tokens": 900, "completion_tokens": 300, "total_tokens": 1200 } }
      }
    }
  }
}
```

On failure the last event has the same fields, with `error` instead of `answer`. `error` is safe to show to the user. `stages` is still the ten-row stepper: steps that already ran are `done`, later steps are `pending`, and `completed` is `failed`. `usage` uses the same turn shape. Counts stay `null` for stages that never reported tokens.

After the stream ends, `GET /api/sessions/{id}` is the source of truth for `history` and `turns`. The stream does not replay older turns.

Earlier user and assistant messages are sent to the answer model automatically, up to `CHAT_HISTORY_TURNS` (default 10 messages). The client does not send history.

## Turn

One finished question. Present on session detail as `turns[]`. The chat screen can ignore turns and render `history` plus `stages`. The admin screen renders each turn.

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string (UUID) | same as stream `turn_id` |
| `question` | string | |
| `state` | string | `"completed"` or `"failed"` |
| `error` | string or `null` | |
| `progress` | progress event[] | this turn's timestamps. The session `progress` is cleared once the turn is saved |
| `stages` | stage row[] | stepper frozen at this turn's end state |
| `plan` | object | planner intent and needs |
| `gather` | object | gather rounds and tool calls |
| `check` | object | sufficiency result |
| `dataset_a` | object | final aggregated scope search |
| `dataset_b` | object | final aggregated full-text search |
| `rerank` | object | |
| `answer` | object | |
| `usage` | object | this turn only |

`plan`:

| Field | Type | Notes |
| --- | --- | --- |
| `tokens` | token counts or `null` | analyzing / planner LLM usage only |
| `refine_tokens` | token counts or `null` | refine-query LLM usage when a second gather round ran |
| `count` | number | number of needs |
| `intent` | string or `null` | for example `define_and_apply` |
| `needs` | object[] | each has `id`, `kind`, `query`, `must_cite_clause`, `status` (`open` or `satisfied`) |

`gather`:

| Field | Type | Notes |
| --- | --- | --- |
| `tokens` | token counts or `null` | always `null`; A/B and rerank tokens are under `usage.stages` |
| `count` | number | number of gather rounds |
| `max_rounds` | number | budget from planner config |
| `rounds` | object[] | each has `round`, `tool_calls`, `dataset_b_calls`, `standard_ids`, `clause_count` |

Each `tool_calls` item: `tool` (`route_standards` or `search_clauses`), `query`, `need_id`, `standard_ids`, `hit_count`, optional `skipped`.

`check`:

| Field | Type | Notes |
| --- | --- | --- |
| `tokens` | token counts or `null` | rule-only check is `null` |
| `count` | number | `1` after check ran |
| `round` | number or `null` | last gather round number |
| `satisfied_need_ids` | string[] | |
| `open_need_ids` | string[] | |

`dataset_a`:

| Field | Type | Notes |
| --- | --- | --- |
| `tokens` | token counts or `null` | retrieval / embedding usage for dataset A only |
| `rerank_tokens` | token counts or `null` | scope rerank usage (dataset A), separate from dataset B rerank |
| `rerank_model` | string or `null` | scope rerank model when it ran |
| `count` | number | number of chunks |
| `chunks` | chunk[] | |
| `standard_ids` | string[] | unique document ids chosen for dataset B, for example `"acc-10"`. One id per file, capped by `unique_documents` |
| `unresolved_document_ids` | string[] | hits that had no `standard_id` |

`dataset_b`:

| Field | Type | Notes |
| --- | --- | --- |
| `tokens` | token counts or `null` | retrieval / embedding usage for dataset B only |
| `count` | number | number of clauses |
| `clauses` | chunk[] | retrieval order, before rerank |
| `retrieval_calls` | number | how many dataset B searches ran this turn (one per open need that had standard ids) |

`rerank`:

| Field | Type | Notes |
| --- | --- | --- |
| `tokens` | token counts or `null` | |
| `count` | number | `0` when rerank did not run. Otherwise the clauses left after `score_floor` and `final_chunks` |
| `model` | string or `null` | `null` when rerank did not run |
| `final_chunks` | number, optional | Last cap on `clauses`. Missing on turns saved before this field |
| `score_floor` | number, optional | Rerank relevance below which a clause was dropped. Missing when unset |
| `clauses` | chunk[] | empty when `model` is `null`. Otherwise the reordered clauses, after the floor and the cap |

`answer`:

| Field | Type | Notes |
| --- | --- | --- |
| `tokens` | token counts or `null` | |
| `count` | number | `1` when `text` is non-empty, otherwise `0` |
| `text` | string or `null` | Persian Markdown. Same text as the assistant history message. Does not include the next questions |
| `followups` | string[] | Same next questions as the session `followups` field for this turn. Missing on turns saved before this field |
| `agent` | string or `null` | for this bot, `audit-standards-answer` |

Turn `usage`:

Admin UI: show `usage.models` as the summary table (embedding / reranker / llm by name, with ورودی · خروجی · کش · جمع). Put each `usage.stages.*` breakdown inside that stage’s card. `usage.models` is also what session summaries aggregate.

| Field | Type | Notes |
| --- | --- | --- |
| `total_tokens` | number | sum of every non-null `stages.*.total_tokens` |
| `stages.analyzing` | token counts or `null` | planner LLM |
| `stages.refine` | token counts or `null` | refine-query LLM on a retry round |
| `stages.dataset_a` | token counts or `null` | dataset A retrieval only |
| `stages.rerank_scope` | token counts or `null` | dataset A rerank only |
| `stages.dataset_b` | token counts or `null` | dataset B retrieval only |
| `stages.rerank` | token counts or `null` | dataset B clause rerank only |
| `stages.check` | token counts or `null` | rule check is usually `null` |
| `stages.answer` | token counts or `null` | answer LLM |
| `models.embedding.tokens` | token counts or `null` | A + B retrieval summed |
| `models.embedding.dataset_a.tokens` | token counts or `null` | A only |
| `models.embedding.dataset_b.tokens` | token counts or `null` | B only |
| `models.reranker.model` | string or `null` | |
| `models.reranker.tokens` | token counts or `null` | scope + clause rerank summed |
| `models.reranker.dataset_a` | `{ model, tokens }` | scope rerank |
| `models.reranker.dataset_b` | `{ model, tokens }` | clause rerank |
| `models.llm.model` | string or `null` | |
| `models.llm.tokens` | token counts or `null` | analyzing + refine + answer summed |
| `models.llm.analyzing.tokens` | token counts or `null` | |
| `models.llm.refine.tokens` | token counts or `null` | |
| `models.llm.answer.tokens` | token counts or `null` | |

Chunk, used by `dataset_a.chunks`, `dataset_b.clauses`, and `rerank.clauses`:

| Field | Type | Notes |
| --- | --- | --- |
| `content` | string | Markdown clause text. Hide this on dataset A |
| `need_ids` | string[], optional | which plan needs this clause was gathered for |
| `document_id` | string | RAGFlow document id |
| `document_name` | string | Uploaded file name, for example `acc-10.md`. Empty on turns saved before this field existed |
| `chunk_id` | string | |
| `score` | number | Hybrid mix until a reranker runs, then the reranker relevance |
| `mix_score` | number, optional | Hybrid mix kept after rerank replaces `score` |
| `rerank_score` | number, optional | Reranker relevance. Present on stage A rows and on `rerank.clauses` |
| `keyword_score` | number, optional | BM25 channel, scaled to 0–1 inside that pool. `0` when only the embedding search found the chunk. Missing on older turns |
| `embedding_score` | number, optional | RAGFlow vector similarity. `0` when only BM25 found the chunk. Missing on older turns |
| `standard_id` | string | for example `acc-10`. Empty string when unknown |
| `standard_title` | string | Document title from metadata. Empty string when unknown |

The answer model is instructed to cite `standard_title` and the بند heading, not `standard_id`. The admin screen uses `document_name` as the row title. See `docs/nextjs-admin-trace.md`.

## Admin traces

All three routes require `role: "admin"`. A normal user receives `403` and `{ "detail": "Admin only" }`.

These routes see every user's **chat** sessions. They do not filter by the caller. They do **not** list QA evaluation runs.

### `GET /api/admin/sessions`

`200`: session summaries for every session that contains a question, newest activity first. Same summary object as the user list, including `user_id` and `usage`.

### `GET /api/admin/sessions/{session_id}`

`200`: the same session detail as `GET /api/sessions/{id}`.

Build the admin trace from `docs/nextjs-admin-trace.md`. Summary tokens: use `turn.usage.models` (embedding / reranker / llm by name, with ورودی · خروجی · کش · جمع). Put each stage’s own tokens inside that stage’s card. Dataset A is one row per hit: file name and the channel scores, no chunk text. Dataset B and rerank are one card per clause. Do not concatenate chunk text into a single block.

| Status | `detail` |
| --- | --- |
| `404` | `Session not found` |

### `DELETE /api/admin/sessions/{session_id}`

`204` empty. Deletes any user's session.

| Status | `detail` |
| --- | --- |
| `404` | `Session not found` |

## Admin QA

All routes below require `role: "admin"` (`403` / `"Admin only"` otherwise). Reference UI: `/ui/qa.html`. Shorter ops notes: `docs/qa-admin.md`.

Each run asks every bank question for one `document_name` through the same plan→gather→check→answer graph as chat, then scores the bot answer against the reference with Metis JEV. Persist and display results from these routes only — **not** from admin session traces.

### Bank file shape

Upload JSON is an array of documents:

```json
[
  {
    "document_name": "acc-1.md",
    "total_questions": 12,
    "qa_pairs": [
      {
        "question": "…",
        "answer": "…",
        "difficulty": 1
      }
    ]
  }
]
```

| Field | Notes |
| --- | --- |
| `document_name` | Stable key (usually the dataset file name, e.g. `acc-1.md`) |
| `qa_pairs[].question` | Required |
| `qa_pairs[].answer` | Reference answer (stored as `reference_answer`) |
| `qa_pairs[].difficulty` | Integer, default `1` |
| `total_questions` | Optional; ignored by the importer |

### `POST /api/admin/qa/import`

Multipart form:

| Field | Type | Notes |
| --- | --- | --- |
| `file` | file | Required. UTF-8 JSON bank |
| `merge` | string/bool | Optional. Default false. `true` / `1` keeps bank questions for a document that are missing from the uploaded file. When false, those missing questions are deleted for documents present in the file |

Do not send `Content-Type: application/json`. Example:

```js
const body = new FormData();
body.append("file", fileInput.files[0]);
body.append("merge", mergeChecked ? "true" : "false");
await fetch("/api/admin/qa/import", {
  method: "POST",
  headers: { Authorization: `Bearer ${token}` },
  body,
});
```

`200`:

```json
{
  "filename": "qa.json",
  "merge": false,
  "documents": 109,
  "questions": 1200,
  "inserted": 10,
  "updated": 5,
  "deleted": 2
}
```

| Status | `detail` |
| --- | --- |
| `422` | `Empty file`, decode/parse errors, or invalid bank shape |
| `400` | `Import failed: …` |

### `GET /api/admin/qa/analytics`

Totals across the bank plus a per-document breakdown. Use this for the QA analytics panel (documents tested, questions answered, mean / median / std of JEV `match_score`).

`200`:

```json
{
  "total": {
    "documents_in_bank": 109,
    "documents_tested": 12,
    "documents_untested": 97,
    "questions_in_bank": 1200,
    "questions_answered": 140,
    "runs": 15,
    "match_score": {
      "count": 140,
      "mean": 1.25,
      "median": 1.0,
      "std": 0.62
    }
  },
  "documents": [
    {
      "document_name": "acc-1.md",
      "question_count": 12,
      "run_count": 2,
      "tested": true,
      "questions_answered": 24,
      "match_score": {
        "count": 24,
        "mean": 1.4,
        "median": 2.0,
        "std": 0.55
      }
    }
  ]
}
```

| Field | Notes |
| --- | --- |
| `documents_tested` | Bank docs with `run_count >= 1` |
| `documents_untested` | Bank docs never run |
| `questions_answered` | Count of completed results that have a `match_score` (all runs; re-runs count again) |
| `match_score.*` | Stats over those scores on the **0–2** JEV ladder. `std` is population standard deviation (`pstdev`). Empty → `mean` / `median` / `std` are `null` and `count` is `0` |
| `documents[]` | Same shape as list items below, for every bank document (including untested) |

### `GET /api/admin/qa/documents`

Query:

| Param | Notes |
| --- | --- |
| `tested` | Optional. `all` (default), `tested` (`run_count >= 1`), or `untested` (never run). Invalid values → `422` |

`200`: list of documents in the bank (after filter), sorted by name.

```json
[
  {
    "document_name": "acc-1.md",
    "question_count": 12,
    "run_count": 2,
    "tested": true,
    "questions_answered": 24,
    "match_score": {
      "count": 24,
      "mean": 1.4,
      "median": 2.0,
      "std": 0.55
    }
  }
]
```

Untested documents still appear when `tested=all` or `tested=untested`, with `run_count: 0`, `tested: false`, `questions_answered: 0`, and empty `match_score` (`count: 0`, null stats).

Use this filter for the sidebar tabs: **همه / تست‌شده / تست‌نشده**. Prefer `GET /analytics` for the summary strip so you do not recompute totals client-side.

### `GET /api/admin/qa/documents/{document_name}/items`

`200`: bank items for one document (before a run).

```json
{
  "document_name": "acc-1.md",
  "count": 12,
  "items": [
    {
      "id": "…",
      "question": "…",
      "reference_answer": "…",
      "difficulty": 1
    }
  ]
}
```

| Status | `detail` |
| --- | --- |
| `404` | `Document not found in QA bank` |

Path segment is the document name. URL-encode values that need it (e.g. names with spaces).

### `DELETE /api/admin/qa/documents/{document_name}`

Removes **one** bank document (all of its `qa_items`) and cleans up its runs + scored results so global analytics do not keep orphan scores.

`200`:

```json
{
  "document_name": "acc-1.md",
  "items_deleted": 12,
  "runs_deleted": 2,
  "results_deleted": 24
}
```

| Status | `detail` |
| --- | --- |
| `404` | `Document not found in QA bank` |

UI: confirm before delete. After success, refresh analytics + the filtered document list and clear the selected-doc panel if it was this name.

### `POST /api/admin/qa/runs`

Starts a **background** run. By default runs **every** bank question on that document. Pass `qa_item_id` to run **one** bank entry only (same poll/result shape; `item_count` will be `1`). Returns immediately with `status: "pending"` (then `"running"`).

```json
{
  "document_name": "acc-1.md",
  "chatbot_id": "d78b0306-02d0-4439-a9f3-3dc2a465dc11",
  "qa_item_id": "optional-uuid-of-one-bank-item"
}
```

| Field | Notes |
| --- | --- |
| `document_name` | Required |
| `chatbot_id` | Optional. Defaults to the first registered chatbot |
| `qa_item_id` | Optional UUID. When set, only that bank item is included; it must belong to `document_name` |

`201`: a run object **without** `results` (same fields as list). Poll `GET /api/admin/qa/runs/{id}` for progress.

| Status | `detail` |
| --- | --- |
| `404` | `Document not found in QA bank`, `Chatbot not found`, or `QA item not found for this document` |

### `GET /api/admin/qa/runs`

Query:

| Param | Notes |
| --- | --- |
| `document_name` | Optional filter |
| `limit` | Optional, default `50`, max `200` |

`200`: run summaries newest first (no `results` array).

### `GET /api/admin/qa/runs/{run_id}`

`200`: run object **with** `results[]` (one row per question).

| Status | `detail` |
| --- | --- |
| `404` | `QA run not found` |

### Run object

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string (UUID) | |
| `document_name` | string | |
| `chatbot_id` | string | |
| `status` | string | `pending`, `running`, `completed`, `completed_with_errors`, `failed` |
| `started_by` | string (UUID) or `null` | admin user id |
| `item_count` | number | questions in this run |
| `completed_count` | number | scored successfully |
| `failed_count` | number | per-question failures |
| `avg_match_score` | number or `null` | mean of completed `match_score` values (0–2 scale) |
| `error` | string or `null` | whole-run failure message |
| `created_at` / `started_at` / `finished_at` | string or `null` | ISO 8601 |
| `results` | object[] | only on `GET …/runs/{id}` |

While `status` is `pending` or `running`, poll about once a second. Stop when status is `completed`, `completed_with_errors`, or `failed`.

### Result object (`results[]`)

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string (UUID) | |
| `run_id` | string (UUID) | |
| `qa_item_id` | string (UUID) or `null` | |
| `document_name` | string | |
| `question` | string | |
| `reference_answer` | string | |
| `difficulty` | number | |
| `bot_answer` | string or `null` | chatbot Markdown when answered |
| `status` | string | `pending`, `asking`, `scoring`, `completed`, `failed` |
| `match_score` | number or `null` | **JEV ladder ~0 / 1 / 2**, not 0–1. `0` = no match, `1` = partial, `2` = strong. Values like `1.99` are normal |
| `match_confidence` | number or `null` | JEV confidence, typically ~0–1 |
| `jev_model` | string or `null` | e.g. `jev-latest` |
| `standard_ids` | string[] | standards the graph routed for this question |
| `error` | string or `null` | per-question failure |
| `created_at` / `answered_at` / `scored_at` | string or `null` | |

UI tip: label score as «امتیاز ۰–۲» (or show raw with that scale) so `1.99` is not read as 199%.

### Suggested QA client flow

1. Admin login; show a QA entry next to Admin traces.
2. `POST /api/admin/qa/import` once (or when the bank changes).
3. `GET /api/admin/qa/analytics` → render totals (documents tested, questions answered, mean / median / std) as **metric cards**, and keep the per-document rows for the selected-doc panel.
4. `GET /api/admin/qa/documents?tested=all|tested|untested` for the sidebar filter tabs. Each row should offer a delete control that calls `DELETE /api/admin/qa/documents/{name}` (confirm first).
5. User picks `document_name`. Load `GET /api/admin/qa/documents/{name}/items` to list bank questions. Show that document’s stats with the **same metric-card layout** as the global strip (runs, answered, question count, mean / median / σ) — not a single raw text line.
6. **Run all:** `POST /api/admin/qa/runs` with `{ "document_name" }`. **Run one question:** same endpoint with `{ "document_name", "qa_item_id" }` from the items list (put a ▶ / run control on each bank item).
7. Poll `GET /api/admin/qa/runs/{id}` until terminal status; render run summary as metric cards (progress / success / failed / avg score), then each result’s question, bot answer, reference, score, confidence, and error.
8. On terminal status (and after import or delete), refresh analytics + the filtered document list.
9. Optional: `GET /api/admin/qa/runs?document_name=` for history of past runs.

UI tip: label scores as «امتیاز ۰–۲». Reuse the global analytics card style for the selected document and for the active run summary so production matches `/ui/qa.html`.

## Admin library

All routes below require `role: "admin"` (`403` / `"Admin only"` otherwise). Reference UI: `/ui/library.html`.

This screen is how an admin adds or removes a markdown file without opening RAGFlow. The API writes the file and its `.meta.json` sidecar on the server, uploads it into the **selected existing dataset**, waits until RAGFlow finishes parsing, then copies those chunks into the Persian Elasticsearch keyword index. Dataset ids and document ids are RAGFlow ids, not UUIDs. The standard picker uses the chatbot id from `GET /api/admin/library/standards`.

Do not add a "create dataset" or "edit chunks" action.

Show two states on every document row, plus a count above the table (`N از M پارس شده در RAGFlow · N از M ایندکس شده در Elastic`):

| State | When | Label |
| --- | --- | --- |
| Parsed | `parsed` is true, or `parse_status` is `done` | پارس شده, with `chunk_count` قطعه |
| Parsing | `parse_status` is `parsing` | در حال پارس, and `progress` as a percent when it is a number from 0 to 1 |
| Not parsed | `parse_status` is `pending` | پارس نشده |
| Parse failed | `parse_status` is `failed` | پارس ناموفق. Show `note` or `message` |
| Indexed | `indexed` is true | ایندکس شده, with `elastic_chunks` قطعه |
| Not indexed | `indexed` is false | ایندکس نشده |
| Elastic unknown | `indexed` is `null` | Elastic نامشخص. Show `elastic_error` above the table |

While any row is `parsing`, or a file just uploaded is not yet both parsed and indexed, poll `GET …/documents` about every 4 seconds.

### `GET /api/admin/library/standards`

`200`: one object per chatbot. `checker` is false until that standard can validate an upload. Disable upload for that option and say this standard has no checker yet.

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string (UUID) | Send this as the upload field `standard_id` |
| `slug` | string | |
| `display_name` | string | Label in the picker |
| `checker` | boolean | `true` for audit standards today |

### `GET /api/admin/library/datasets`

`200`: every dataset that already exists in RAGFlow.

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | RAGFlow dataset id. Use it in the document routes |
| `name` | string | |
| `document_count` | number | |
| `chunk_count` | number | |

| Status | `detail` |
| --- | --- |
| `503` | `Set RAGFLOW_API_KEY to a RAGFlow API token.` |
| `502` | RAGFlow error text |

### `GET /api/admin/library/datasets/{dataset_id}/documents`

`200`:

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | dataset id |
| `name` | string | dataset name |
| `document_count` | number | |
| `chunk_count` | number | |
| `elastic_error` | string | Empty when Elasticsearch answered. Otherwise show this string and treat every `indexed` as unknown |
| `documents` | object[] | Rows below |

Document row:

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | RAGFlow document id |
| `name` | string | File name in RAGFlow |
| `standard_id` | string | From document metadata, or the file stem |
| `standard_title` | string | |
| `parse_status` | string | `pending`, `parsing`, `done`, `failed` |
| `parsed` | boolean | true only when parsing finished |
| `progress` | number or `null` | 0–1 while parsing |
| `chunk_count` | number | Chunks RAGFlow produced |
| `elastic_chunks` | number or `null` | `null` when `elastic_error` is set |
| `indexed` | boolean or `null` | true when `elastic_chunks` > 0 |
| `local_file` | boolean | The API has the markdown on disk |
| `message` | string | RAGFlow progress text |
| `note` | string | Last library error for this document, if any |

| Status | `detail` |
| --- | --- |
| `404` | `Dataset not found` |
| `503` | `Set RAGFLOW_API_KEY to a RAGFlow API token.` |
| `502` | RAGFlow error text |

### `POST /api/admin/library/datasets/{dataset_id}/documents`

Multipart form. Do not set `Content-Type`.

| Field | Type | Notes |
| --- | --- | --- |
| `standard_id` | string | Chatbot id from `GET /api/admin/library/standards`, not the markdown's own id |
| `file` | file | UTF-8 markdown |

Audit standards rejects a file unless it has YAML frontmatter (`standard_id`, `standard_number`, `category`, `approval_status` of `مصوب`, `effective_date`), a level-1 title, and a routing section. The `400` `detail` is those lint errors joined with `"; "`.

Uploading a file whose `standard_id` is already in that dataset replaces the previous RAGFlow document and its Elasticsearch chunks.

`200`:

| Field | Type | Notes |
| --- | --- | --- |
| `document_id` | string | New RAGFlow document id |
| `dataset_id` | string | |
| `dataset_name` | string | |
| `chatbot_id` | string | |
| `standard_id` | string | Id parsed from the markdown |
| `parse_status` | string | `"parsing"`. Parsing and the Elasticsearch copy finish after this response |

Then poll the document list until that `document_id` is parsed and indexed, or `parse_status` is `failed`, or `note` is set.

| Status | `detail` |
| --- | --- |
| `400` | Lint errors, `Markdown must be UTF-8`, `This standard has no upload checker yet.`, or `Dataset name cannot be used as a folder` |
| `404` | `Standard not found` or `Dataset not found` |
| `503` | Missing `RAGFLOW_API_KEY` |
| `502` | RAGFlow error text |

```js
const body = new FormData();
body.append("standard_id", selectedStandard.id);
body.append("file", fileInput.files[0]);
await fetch(`/api/admin/library/datasets/${datasetId}/documents`, {
  method: "POST",
  headers: { Authorization: `Bearer ${token}` },
  body,
});
```

### `POST /api/admin/library/datasets/{dataset_id}/documents/{document_id}/index`

Copies chunks for one document that is already parsed. Use it when `parsed` is true and `indexed` is false (for example after the API process restarted mid-parse). Label the button **ایندکس در Elastic**. When `indexed` is already true, the same call refreshes the keyword chunks; label it **به‌روزرسانی ایندکس**.

`200`: `{ "document_id", "chunks", "parse_status": "done" }`. `chunks` is how many rows were written. `0` means RAGFlow finished with nothing to index; the next document list sets `note`.

| Status | `detail` |
| --- | --- |
| `404` | `Document not found` |
| `409` | `Document is still parsing` |
| `400` | RAGFlow progress message when parsing failed |
| `503` | Missing `RAGFLOW_API_KEY` or `ELASTICSEARCH_URL` |
| `502` | RAGFlow or Elasticsearch error text |

### `DELETE /api/admin/library/datasets/{dataset_id}/documents/{document_id}`

`204` empty. Removes the document from that RAGFlow dataset, deletes its Elasticsearch chunks, and deletes the local markdown and sidecar when they exist. Confirm first. A file that was created in the RAGFlow UI and has no local sidecar is still removed from RAGFlow and Elasticsearch.

| Status | `detail` |
| --- | --- |
| `404` | `Dataset not found` or `Document not found` |
| `502` | RAGFlow or Elasticsearch error text |

### Suggested library client flow

1. Admin login. Show **کتابخانه** next to Admin traces and Admin QA.
2. `GET /api/admin/library/standards` for the picker. `GET /api/admin/library/datasets` for the dataset list.
3. Open the first dataset, or the one the admin clicks. `GET /api/admin/library/datasets/{id}/documents`.
4. Render the summary counts and the two badges from `parsed` / `parse_status` and `indexed` / `elastic_chunks`.
5. Upload with the multipart call above. Keep polling that dataset until the new document is parsed and indexed, or it fails.
6. Offer **ایندکس در Elastic** only when `parsed` is true.
7. Delete asks for confirmation, then `DELETE`. Treat `204` as success and reload the list.

## Suggested client flow

1. `POST /api/auth/login`. Store `access_token`.
2. `GET /api/auth/me`. If `role` is `admin`, show **Admin traces**, **Admin library**, and **Admin QA** entries.
3. `GET /api/chatbots`. Open a bot by `id`.
4. `GET /api/chatbots/{id}/sessions` for the list.
5. `POST /api/chatbots/{id}/sessions` with no body, then open the chat with the returned `id`.
6. `GET /api/sessions/{id}` to paint history. When `history` is empty, `GET /api/chatbots/{id}/example-questions` and show each string as a choice that sends that question.
7. `POST /api/sessions/{id}/messages` with `{ "question": "..." }`. Append the user bubble immediately. On each SSE `stage` event, set the stepper from `stages` and the header from the row whose `status` is `current` or `failed`. Busy states include `analyzing` and `checking`.
8. When the stream finishes, `GET /api/sessions/{id}` again so history, errors, and token totals match the server. Show `followups` under the answer. Selecting one sends it as the next `question`. Refresh the session list so the new title appears.
9. Admin traces: `GET /api/admin/sessions` then `GET /api/admin/sessions/{id}`; layout in `docs/nextjs-admin-trace.md`.
10. Admin library: follow the library flow above. Rebuild the production Next.js app so this screen ships with traces and QA. Do not look for library files in the session list.
11. Admin QA: follow the QA flow above. Do not expect QA runs in the session list.
12. `DELETE /api/sessions/{id}` from the session list. Confirm first. Treat `204` as success.

Keep a request in flight guard. Ignore a second submit while `state` is still a running state.
