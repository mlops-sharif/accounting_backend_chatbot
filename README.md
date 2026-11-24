# Chatbot backend

Each chatbot owns its data directory and its config. They share one `.env` for service URLs and API keys, one PostgreSQL database for users, one Redis for chat sessions, and one RAGFlow server for retrieval.

The first chatbot is the standards assistant, slug `audit-standards`, id `d78b0306-02d0-4439-a9f3-3dc2a465dc11`. It prepares the approved accounting and auditing standards published by [audit.org.ir](https://audit.org.ir), loads them into two RAGFlow datasets, and answers questions through a plan → gather → check → answer graph. Dataset A and dataset B stay the RAGFlow retrieval tools; B always filters by `standard_id`s returned from A.

Python is managed with `uv`. LibreOffice conversion runs in Docker so the host does not need Persian fonts or `soffice`.

## What is shared, and what belongs to one chatbot

Shared, from the project `.env`:

- `RAGFLOW_BASE_URL` and `RAGFLOW_API_KEY`
- `ANSWER_BASE_URL`, `ANSWER_API_KEY`, and `ANSWER_MODEL`
- `RERANK_BASE_URL` and `RERANK_API_KEY`
- `DATABASE_URL`, `REDIS_URL`, `JWT_SECRET`
- `ADMIN_USERNAME` and `ADMIN_PASSWORD` for the first admin
- `CHAT_SESSION_TTL_SECONDS` (default 7 days) and `CHAT_HISTORY_TURNS` (default 10)

Per chatbot, declared in that bot's `manifest.yaml`:

- Stable id used by the frontend
- Slug, display name, and description
- RAGFlow dataset names. For this bot they are `audit-standards-scope` and `audit-standards-full`
- The env var names that hold that bot's RAGFlow pipeline ids
- Paths under `data/<slug>/`

Dataset names are not read from `RAGFLOW_DATASET_SCOPE` or `RAGFLOW_DATASET_FULL`. A new bot uses `{slug}-scope` and `{slug}-full` unless its manifest sets other names.

## Layout

```text
src/chatbots/audit_standards/
  manifest.yaml                         id, slug, dataset names, data paths
  config/                               this bot only
    retrieval_scope.yaml                dataset A search
    retrieval_full.yaml                 dataset B search and rerank
    planner_agent.yaml                  question → information needs
    answer_agent.yaml                   final answer prompt
    ingestion_scope.yaml                Title Chunker notes for dataset A
    ingestion_full.yaml                 Title Chunker notes for dataset B
    compilation_graph.yaml              REFERENCES_CLAUSE graph template
    ingestion/                          RAGFlow pipeline JSON exported from the UI
  agent/                                plan, A/B tools, evidence / sufficiency
  graph.py                              LangGraph: analyze, gather, check, answer
  retrieval.py                          the two RAGFlow searches (tool backends)
  preprocess/                           Word to Markdown for this bot
  cli.py                                uv run audit-prep

data/audit-standards/
  01_raw_docs/                          source .doc and .docx
  02_quarantine/                        drafts, superseded files, non-standards
  03_staging_md/                        Markdown for human and AI review
  04_ready_for_ragflow/dataset_a_scope/ stage-1 routing (هدف و دامنه کاربرد + تعاریف)
  04_ready_for_ragflow/dataset_b_full/  stage-2 full text + .meta.json graph edges
  review_manifest.csv                   review flags for every converted file
  review_manifest.json
  .work/docx/                           LibreOffice conversion scratch space

src/shared/                             auth, Redis sessions, RAGFlow client, FastAPI
docker/preprocessor/                    LibreOffice image for convert and export
docker/api/                             API image
docker/ragflow/                         RAGFlow v1.0.0 compose
```

A second chatbot is another directory under `src/chatbots/` plus another directory under `data/`. It does not write into `data/audit-standards/` or into this bot's `config/`.

## Data flow for one chatbot

The standards bot is the worked example. Its CLI is `uv run audit-prep`. The same stages are what another bot's data pipeline has to cover: collect sources, review them, export the retrieval sets, upload those sets under that bot's dataset names, then answer through that bot's graph.

```text
01_raw_docs
    |  convert
    v
03_staging_md  +  review manifest
    |  human review, then validate
    v
04_ready_for_ragflow/dataset_a_scope
04_ready_for_ragflow/dataset_b_full
    |  sync-ragflow   (dataset names come from the manifest)
    v
RAGFlow datasets audit-standards-scope and audit-standards-full
    |  API message, or: uv run audit-prep ask
    v
analyzing -> retrieving_scope -> reranking_scope -> routing -> retrieving_full -> reranking -> checking -> answering
```

Files that are not approved standards go to `02_quarantine/` instead of staging. The rejection reason is appended to `02_quarantine/rejection_log.jsonl`.

### 1. Put source files in this bot's raw directory

Place `.doc` and `.docx` files in `data/audit-standards/01_raw_docs/`. The current drop uses these folder names: `accounting standard`, `accounting standard pub`, `Auditoria`, `Sustainability Disclosure Standards`.

The pipeline keeps approved standards, the conceptual framework (چارچوب مفهومی), and the public-sector مفاهیم نظری. A file whose cover or filename says پیش‌نویس, or whose name is نظرات or ساختار کلی, is quarantined. A numbered standard that does not print مصوب on the cover is still converted, with `approval_evidence: numbered_standard` and `review_status: needs_review`. The audit preface (مقدمه استانداردهای حسابرسی) is converted like the other auditing standards. A framework that has no بند is split by its Word headings instead.

Every staging file uses three heading levels:

```markdown
# استاندارد حسابداری شماره ۴۱ … (مصوب)
## هدف و دامنه کاربرد
### بند ۱
## تعاریف
### بند ۸
```

A clause that cites other clauses ends with:

```markdown
> **ارجاعات درون‌متنی:** [بند ۱۴]، [بند ۱۵]، [بند ۱۶]
```

Ranges such as `بندهای ۱۴ الی ۱۶` are expanded. The same edges are stored in the `.meta.json` sidecar as `REFERENCES_CLAUSE`.

### 2. Convert

Build the preprocessor once:

```bash
docker compose build preprocessor
```

`UID` and `GID` make the new Markdown files editable by your user:

```bash
UID=$(id -u) GID=$(id -g) docker compose run --rm preprocessor uv run audit-prep convert
```

What that command does:

1. Converts each `.doc` to `.docx` with headless LibreOffice inside the container. Originals stay in `01_raw_docs/` until a file is quarantined.
2. Reads paragraphs and tables with python-docx. Mammoth is the fallback when the document body is empty.
3. Normalizes Arabic Yeh/Kaf, Arabic-Indic digits, repeated spaces, and broken ZWNJ. It does not lemmatize the legal text.
4. Drops the فهرست مندرجات and keeps each opening section, so `## مقدمه` holds its own بند and `## دامنه کاربرد` holds the following بند.
5. Writes `03_staging_md/<standard_id>.md`, a `.meta.json` sidecar, `review_manifest.csv`, and `review_manifest.json` under `data/audit-standards/`.

Open the CSV. These columns are the review flags:

| Column | Meaning |
| --- | --- |
| `has_hadaf_and_damaneh` | The opening is usable for stage-1 routing: دامنه کاربرد (with its بند), مقدمه, or کلیات |
| `sequence_gaps` | Missing clause numbers, or `out-of-order` |
| `cross_refs_count` | Intra-document clause edges |
| `review_status` | `ok`, `needs_review`, `quarantined`, or `error` |

`needs_review` means a missing scope, a broken clause sequence, a wide or merged table, or an inferred مصوب. Running convert again does not overwrite a staging file that was already produced. After you edit those files, leave them in place. Use `--force` only when you intend to replace them from the Word source:

```bash
UID=$(id -u) GID=$(id -g) docker compose run --rm preprocessor uv run audit-prep convert --force
```

On a machine that already has `uv` and LibreOffice:

```bash
uv sync --group dev
uv run audit-prep convert
```

### 3. Review and validate

1. Sort `data/audit-standards/review_manifest.csv` by `review_status` and start with `needs_review`.
2. Open the Markdown file in `03_staging_md/`.
3. Attach `templates/ai_enhancement_prompt.md` and ask the model to repair that file. The prompt requires the same `#` / `##` / `### بند` schema, Persian digits in clause headings, and the cross-reference tag. A PDF source uses `templates/pdf_to_staging_md_prompt.md`.
4. Check the result:

```bash
uv run audit-prep validate
```

Validation fails when the title, an opening section (`مقدمه`, `هدف`, `دامنه کاربرد`, or `کلیات`), or the frontmatter `approval_status: مصوب` is missing. A standard with no `### بند` headings is still valid. Sequence gaps and a thin scope section are warnings.

### 4. Export the two retrieval datasets

```bash
UID=$(id -u) GID=$(id -g) docker compose run --rm preprocessor uv run audit-prep export-approved
```

Files that fail the structural lint stay out of the export. The command still writes the valid ones and exits non-zero when anything failed. Re-run it after fixing the invalid files.

- `dataset_a_scope/` holds the YAML frontmatter, the level-1 title, `## هدف و دامنه کاربرد`, and `## تعاریف`. This set only chooses which standards apply.
- `dataset_b_full/` holds the full Markdown you edited, plus `<standard_id>.meta.json` rebuilt from the clause headings and the cross-reference tags.

`data/audit-standards/04_ready_for_ragflow/export_report.json` lists what was exported and what was rejected.

### 5. Start RAGFlow and upload this bot's datasets

Fetch the RAGFlow v1.0.0 stack once:

```bash
./scripts/prepare_ragflow_stack.sh
```

This clones `infiniflow/ragflow` at tag `v1.0.0` into `docker/ragflow/upstream` and merges `docker/ragflow/.env.ragflow.example` onto the upstream `.env`. Change the passwords in `docker/ragflow/.env` before the service is reachable beyond localhost.

Elasticsearch, the default engine, needs:

```bash
sudo sysctl -w vm.max_map_count=262144
```

`./scripts/up_ragflow.sh` runs that check and then starts the stack. Infinity does not need the sysctl. Set `DOC_ENGINE=infinity` in `docker/ragflow/.env`, run `./scripts/prepare_ragflow_stack.sh` again, then `./scripts/up_ragflow.sh`.

| Port | Service |
| --- | --- |
| 8080 | RAGFlow web UI |
| 9380 | HTTP API |
| 9381 | Admin API |
| 1200 | Elasticsearch, when `DOC_ENGINE=elasticsearch` |
| 23817 / 23820 | Infinity thrift / HTTP, when `DOC_ENGINE=infinity` |

UI: `http://localhost:8080`. API: `http://localhost:9380`.

Create an API token in the RAGFlow UI and put it in `.env` as `RAGFLOW_API_KEY`. Build the two ingestion pipelines from `templates/ragflow_graph_prompt.md` and from this bot's `config/ingestion_scope.yaml`, `config/ingestion_full.yaml`, and `config/compilation_graph.yaml`. The exported pipeline JSON for this bot is in `config/ingestion/`. Put the pipeline ids in the env vars named by the manifest (`RAGFLOW_PIPELINE_ID_SCOPE` and `RAGFLOW_PIPELINE_ID_FULL`).

Then upload:

```bash
uv run audit-prep sync-ragflow --dry-run
uv run audit-prep sync-ragflow
```

`sync-ragflow` creates or reuses the datasets named in the manifest, strips YAML frontmatter before upload so Title Chunker does not index `standard_id` as the first chunk, and writes that metadata through document `meta_fields`. Dataset B is not created until `RAGFLOW_PIPELINE_ID_FULL` is set, because the full text needs the graph pipeline. Leave Graph re-chunking off so each `### بند` stays one chunk.

Limit an upload while checking a few files:

```bash
uv run audit-prep sync-ragflow --only acc-5,acc-10,acc-24
```

### 6. Ask, from the CLI or from the API

Both paths run the same agentic stages.

1. `analyzing` calls the planner in `config/planner_agent.yaml` and splits the question into information needs (fallback: one need = the raw question).
2. For each open need, `retrieving_scope` searches dataset A (`audit-standards-scope`) with that need's query.
3. `reranking_scope` reranks each A pool and keeps one chunk per document. The event is still emitted when rerank is not configured.
4. `routing` reads `standard_id` from each hit's document metadata and unions the ids for the turn. The heading text is not parsed for the id.
5. `retrieving_full` searches dataset B once per open need, always with the union of selected ids as the metadata filter. B is skipped when A returned no ids.
6. `reranking` merges and dedupes clauses, then reorders them when `RERANK_BASE_URL` and `RERANK_API_KEY` are set. Settings stay in `config/retrieval_full.yaml`; the clause cap may grow with the number of needs (max 16).
7. `checking` marks a must-cite need satisfied when at least one ranked clause is tagged with that need. If open needs remain and `max_rounds` (default 2) allows, the planner rewrites those queries and gather runs again.
8. `answering` calls the model in `config/answer_agent.yaml` when `ANSWER_BASE_URL`, `ANSWER_API_KEY`, and `ANSWER_MODEL` are set. The prompt receives the question, need coverage, documents, clauses, and up to `CHAT_HISTORY_TURNS` earlier messages.

CLI, one question and no stored session:

```bash
uv run audit-prep ask "کمک بلاعوض"
```

The API stores the session. See the next section.

Token counts are stored only when a stage's API returns them. Retrieval and rerank stay `tokens: null` when those responses omit usage. Nothing is estimated. The session total is the sum of the reported stage totals.

## Chat API

Copy `.env.example` to `.env`. Set `JWT_SECRET`, `ADMIN_USERNAME`, and `ADMIN_PASSWORD` before the first start. When the users table is empty, that username becomes the admin. Later users are created by an admin. There is no public registration.

Start Postgres, Redis, and the API:

```bash
docker compose up api --build
```

The API image is a two-stage build (`docker/api/Dockerfile`). Third-party packages install only when `pyproject.toml` or `uv.lock` change; edits under `src/` rebuild the app layer only.

| Host port | Service |
| --- | --- |
| 8000 | FastAPI |

Postgres and Redis are not published on the host. The API, Postgres, Redis, and RAGFlow share the Docker network `chatbot`. `DATABASE_URL` uses `postgres:5432`, `REDIS_URL` uses `redis:6379`, and inside the API container `RAGFLOW_BASE_URL` is `http://ragflow:9380`. On startup the API runs Alembic and then creates the admin if the table is empty.

Login:

```bash
curl -s -X POST http://localhost:8000/api/auth/login \
  -H 'content-type: application/json' \
  -d '{"username":"admin","password":"the-admin-password"}'
```

The response is a bearer token. Send it as `Authorization: Bearer <token>` on every later call.

| Method | Path | Who | Role |
| --- | --- | --- | --- |
| `POST` | `/api/auth/login` | public | Return a JWT |
| `GET` | `/api/auth/me` | user | Current user |
| `POST` | `/api/auth/users` | admin | Create a user (`user` or `admin`) |
| `GET` | `/api/chatbots` | user | Id, slug, display name, description |
| `GET` | `/api/chatbots/{id}/example-questions` | user | Starter questions for an empty chat |
| `POST` | `/api/chatbots/{id}/sessions` | user | Start a session for that bot |
| `GET` | `/api/chatbots/{id}/sessions` | user | That user's sessions for that bot |
| `GET` | `/api/sessions/{id}` | owner | History, follow-up questions, current stage, traces, token totals |
| `POST` | `/api/sessions/{id}/messages` | owner | Ask a question. Response is Server-Sent Events |
| `GET` | `/api/admin/sessions` | admin | Every session and its token total |
| `GET` | `/api/admin/sessions/{id}` | admin | Full trace: plan, gather, check, dataset A, dataset B, rerank, answer, tokens per stage |
| `GET` | `/api/admin/library/datasets` | admin | Datasets that already exist in RAGFlow |
| `GET` | `/api/admin/library/datasets/{id}/documents` | admin | Each file's parse state and Elasticsearch index state |
| `POST` | `/api/admin/library/datasets/{id}/documents` | admin | Upload one markdown into that dataset |
| `DELETE` | `/api/admin/library/datasets/{id}/documents/{document_id}` | admin | Remove it from RAGFlow, Elasticsearch, and disk |

`{id}` on the chatbot routes is the manifest id, for this bot `d78b0306-02d0-4439-a9f3-3dc2a465dc11`.

A message stream emits one `stage` event per step. The `state` field is `started`, `analyzing`, `retrieving_scope`, `reranking_scope`, `routing`, `retrieving_full`, `reranking`, `checking`, `answering`, then `completed` or `failed`. A second gather round re-enters the RAG stages after `checking`. The completed event includes the answer, `followups` (next questions, separate from the answer text), and the token totals. `GET /api/sessions/{id}` returns the same snapshot if the client reloads while the request is running. An empty chat loads starter questions from `GET /api/chatbots/{id}/example-questions`. The field list is in `docs/frontend-api.md`.

Redis keeps the session, the message history, every stage's trace, and the token totals. Each new message refreshes the TTL (`CHAT_SESSION_TTL_SECONDS`, default 604800). When the key expires, that history and those traces are gone. RAGFlow is only the retrieval engine. It does not store these sessions.

## Add another chatbot

1. Create `src/chatbots/<package>/manifest.yaml` with a new UUID, a slug, a display name, dataset names, the env var names for its pipeline ids, and data paths under `data/<slug>/`.
2. Add `manifest.py` that loads that file, `config/` for its retrieval and answer YAML, and `graph.py` exposing `build_graph`. The API loads `chatbots.<package>.graph`.
3. Create `data/<slug>/` and keep that bot's sources, staging files, and ready datasets there.
4. Put any RAGFlow pipeline export in that bot's `config/`, not in a shared config directory.
5. If the bot needs its own preprocessing, put that code in the package. `uv run audit-prep` stays the standards pipeline. It reads `data/audit-standards/` from the standards manifest.

Restart the API. `GET /api/chatbots` lists every directory that has a `manifest.yaml`.

## Commands

| Command | Role |
| --- | --- |
| `uv run audit-prep convert` | Quarantine, convert, and write this bot's review manifest |
| `uv run audit-prep validate` | Lint `data/audit-standards/03_staging_md/*.md` |
| `uv run audit-prep export-approved` | Write dataset A and dataset B for this bot |
| `uv run audit-prep sync-ragflow` | Upload those files to the datasets named in the manifest |
| `uv run audit-prep ask "…"` | Run scope, full text, rerank, and answer once, without a stored session |
| `docker compose up api` | Postgres, Redis, and the chat API (Alembic migrates on startup) |

QA: upload `qa.json` in `/ui/qa.html` (admin). That hits `POST /api/admin/qa/import` inside the Docker network, so you avoid host DNS errors for `postgres`. Filter tested/untested docs, review analytics (mean/median/std), pick a `document_name`, run questions, and store JEV scores (`JEV_API_KEY` / `JEV_MODEL`). Frontend contract: `docs/frontend-api.md` (Admin QA, Admin library). Ops summary: `docs/qa-admin.md`. Trace UI: `docs/nextjs-admin-trace.md`.

Library: an admin opens `/ui/library.html`, picks a dataset RAGFlow already has, and uploads or deletes a markdown file. The page shows whether each file is parsed and whether its chunks are in Elasticsearch. The production Next.js app needs the same screen from `docs/frontend-api.md` (Admin library). Rebuild that frontend image after the contract change. `/ui` itself updates when this repo is deployed, because production mounts `./ui` into the API container.

## Reference UI

`ui/` is a plain HTML and CSS prototype for the frontend team. It is not the product interface. With the API running, open `http://localhost:8000/ui/`.

- `index.html` logs in with `POST /api/auth/login`.
- `chat.html` lists chatbots and sessions, sends a question, highlights the live stage from the event stream, and offers starter questions on an empty chat plus follow-up questions after an answer.
- `admin.html` lists every session and opens the plan, gather, check, dataset A, dataset B, rerank, answer, and token fields for one session.
- `library.html` lists RAGFlow datasets and shows, per file, whether parsing finished and whether Elasticsearch has the chunks. An admin uploads or deletes a markdown file there.
- `qa.html` lets an admin filter tested/untested documents, delete a document from the bank, view score analytics (global + per-document cards), run all questions or a single bank item, and inspect JEV scores.

## Tests

```bash
uv sync --group dev
uv run pytest
```
