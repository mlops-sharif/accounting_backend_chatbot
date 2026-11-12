# audit-ragflow

Preprocess the accounting and auditing standards published by [audit.org.ir](https://audit.org.ir) and load the approved ones into RAGFlow v1.0.0.

This repository root is the project. The 104 Word files already live under `data/audit-standards/01_raw_docs/` in the seven category folders (or in the folder names used by the current drop: `accounting standard`, `accounting standard pub`, `Auditoria`, `Sustainability Disclosure Standards`). Python is managed with `uv`. LibreOffice conversion runs in Docker so the host does not need Persian fonts or `soffice`.

The pipeline keeps approved standards, plus the conceptual framework (چارچوب مفهومی) and the public-sector مفاهیم نظری. A file whose cover or filename says پیش‌نویس, or whose name is نظرات or ساختار کلی, is moved to `data/audit-standards/02_quarantine/` and recorded in `data/audit-standards/02_quarantine/rejection_log.jsonl`. A numbered standard that does not print the word مصوب on the cover is still converted, with `approval_evidence: numbered_standard` and `review_status: needs_review`. The audit preface (مقدمه استانداردهای حسابرسی) is converted like the other auditing standards. A framework that has no بند is split by its Word headings instead.

## Layout

```text
data/audit-standards/01_raw_docs/                         source .doc and .docx
data/audit-standards/02_quarantine/                       drafts, superseded files, non-standards
data/audit-standards/03_staging_md/                       Markdown for human and AI review
data/audit-standards/04_ready_for_ragflow/dataset_a_scope/   stage-1 routing (هدف و دامنه کاربرد + تعاریف)
data/audit-standards/04_ready_for_ragflow/dataset_b_full/    stage-2 full text + .meta.json graph edges
docker/preprocessor/Dockerfile            Python 3.12, uv, LibreOffice, Persian fonts
docker/ragflow/                           RAGFlow v1.0.0 compose and env
templates/ai_enhancement_prompt.md        paste into Cursor while editing a staging file
templates/pdf_to_staging_md_prompt.md     paste into Gemini/Cursor to convert a PDF into staging Markdown
templates/ragflow_graph_prompt.md         Title Chunker and REFERENCES_CLAUSE settings
```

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

## 1. Convert

Build the preprocessor once:

```bash
docker compose build preprocessor
```

Run the conversion. `UID` and `GID` make the new Markdown files editable by your user:

```bash
UID=$(id -u) GID=$(id -g) docker compose run --rm preprocessor uv run audit-prep convert
```

What that command does:

1. Converts each `.doc` to `.docx` with headless LibreOffice inside the container. Originals stay in `data/audit-standards/01_raw_docs/` until a file is quarantined.
2. Reads paragraphs and tables with python-docx (mammoth is the fallback when the document body is empty).
3. Normalizes Arabic Yeh/Kaf, Arabic-Indic digits, repeated spaces, and broken ZWNJ. It does not lemmatize the legal text.
4. Drops the فهرست مندرجات and keeps each opening section, so `## مقدمه` holds its own بند and `## دامنه کاربرد` holds the following بند.
5. Writes `data/audit-standards/03_staging_md/<standard_id>.md`, a `.meta.json` sidecar, `data/audit-standards/review_manifest.csv`, and `data/audit-standards/review_manifest.json`.

Open the CSV. These columns are the review flags:

| Column | Meaning |
| --- | --- |
| `has_hadaf_and_damaneh` | The opening is usable for stage-1 routing: دامنه کاربرد (with its بند), مقدمه, or کلیات |
| `sequence_gaps` | Missing clause numbers, or `out-of-order` |
| `cross_refs_count` | Intra-document clause edges |
| `review_status` | `ok`, `needs_review`, `quarantined`, or `error` |

`needs_review` means a missing scope, a broken clause sequence, a wide or merged table, or an inferred مصوب. Running convert again does **not** overwrite a staging file that was already produced. After you edit those files, leave them in place. Use `--force` only when you intend to replace them from the Word source:

```bash
UID=$(id -u) GID=$(id -g) docker compose run --rm preprocessor uv run audit-prep convert --force
```

On a machine that already has `uv` and LibreOffice, the same entry point works without Docker:

```bash
uv sync --group dev
uv run audit-prep convert
```

## 2. Review and enhance

1. Sort `data/audit-standards/review_manifest.csv` by `review_status` and start with `needs_review`.
2. Open the Markdown file in Cursor.
3. Attach `templates/ai_enhancement_prompt.md` and ask the model to repair that file. The prompt requires the same `#` / `##` / `### بند` schema, Persian digits in clause headings, and the cross-reference tag.
4. Check the result with:

```bash
uv run audit-prep validate
```

Validation fails when the title, an opening section (`مقدمه`, `هدف`, `دامنه کاربرد`, or `کلیات`), or the frontmatter `approval_status: مصوب` is missing. A standard with no `### بند` headings is still valid. Sequence gaps and a thin scope section are warnings.

## 3. Export the two RAGFlow datasets

```bash
UID=$(id -u) GID=$(id -g) docker compose run --rm preprocessor uv run audit-prep export-approved
```

Files that fail the structural lint stay out of the export. The command still writes the valid ones and exits non-zero when anything failed. Re-run it after fixing the invalid files.

- `dataset_a_scope/` — YAML, the level-1 title, `## هدف و دامنه کاربرد`, and `## تعاریف`.
- `dataset_b_full/` — the full Markdown you edited, plus `<standard_id>.meta.json` rebuilt from the clause headings and the cross-reference tags.

`data/audit-standards/04_ready_for_ragflow/export_report.json` lists what was exported and what was rejected.

## 4. Start RAGFlow v1.0.0

The Compose file includes the official v1.0.0 stack (the image's MySQL init, Kvrocks, MinIO, and the selected document engine). Fetch that stack once:

```bash
./scripts/prepare_ragflow_stack.sh
```

This clones `infiniflow/ragflow` at tag `v1.0.0` into `docker/ragflow/upstream` (sparse checkout of `docker/` only) and merges `docker/ragflow/.env.ragflow.example` onto the upstream `.env`. Change the passwords in `docker/ragflow/.env` before the service is reachable beyond localhost.

Elasticsearch, the default engine, needs a host setting:

```bash
sysctl vm.max_map_count
sudo sysctl -w vm.max_map_count=262144
```

`./scripts/up_ragflow.sh` runs that check and then `docker compose up`. To persist it, add `vm.max_map_count=262144` to `/etc/sysctl.conf`.

Infinity does not need that sysctl. Set `DOC_ENGINE=infinity` in `docker/ragflow/.env`, run `./scripts/prepare_ragflow_stack.sh` again so the upstream env matches, then `./scripts/up_ragflow.sh`.

| Port | Service |
| --- | --- |
| 8080 | RAGFlow web UI |
| 9380 | HTTP API |
| 9381 | Admin API |
| 1200 | Elasticsearch (when `DOC_ENGINE=elasticsearch`) |
| 23817 / 23820 | Infinity thrift / HTTP (when `DOC_ENGINE=infinity`) |

UI: `http://localhost:8080`. API: `http://localhost:9380`.

## 5. Upload and configure chunking

Create an API token in the RAGFlow UI, then:

```bash
export RAGFLOW_BASE_URL=http://localhost:9380
export RAGFLOW_API_KEY=your-token
uv run audit-prep sync-ragflow --dry-run
uv run audit-prep sync-ragflow
```

`sync-ragflow` strips the YAML frontmatter from the Markdown before upload so Title Chunker does not index `standard_id` / `dataset_role` as the first chunk. Metadata is still applied through document `meta_fields`. If older uploads already contain that YAML chunk, delete those documents in the UI and sync again.

Without a pipeline id, the client creates the datasets with the built-in `laws` parser (`parse_type: 1`). For the Title Chunker, build the two pipelines described in `templates/ragflow_graph_prompt.md` and export their ids:

```bash
export RAGFLOW_PIPELINE_ID_SCOPE=the-32-hex-scope-pipeline
export RAGFLOW_PIPELINE_ID_FULL=the-32-hex-full-pipeline
uv run audit-prep sync-ragflow
```

Dataset names default to `audit-standards-scope` and `audit-standards-full`.

The graph prompt has the level-1/2/3 regular expressions, "Set first chunk as global context", the metadata fields, and the `REFERENCES_CLAUSE` rule. Leave Graph re-chunking off so each `### بند` stays one chunk.

Stage 1 searches dataset A. `uv run audit-prep ask` reads `standard_id` from those documents' metadata, then searches dataset B once. When `RERANK_BASE_URL` and `RERANK_API_KEY` are set, those clause chunks are reranked with Metis `jina-reranker-v2-base-multilingual` (`src/chatbots/audit_standards/config/retrieval_full.yaml`) and only `top_n` of them are kept. Retrieval settings are `src/chatbots/audit_standards/config/retrieval_scope.yaml` and `src/chatbots/audit_standards/config/retrieval_full.yaml`. The final answer uses the system prompt in `src/chatbots/audit_standards/config/answer_agent.yaml` when `ANSWER_BASE_URL`, `ANSWER_API_KEY`, and `ANSWER_MODEL` are set.

## Commands

| Command | Role |
| --- | --- |
| `uv run audit-prep convert` | Quarantine, convert, write the review manifest |
| `uv run audit-prep validate` | Lint `data/audit-standards/03_staging_md/*.md` |
| `uv run audit-prep export-approved` | Write dataset A and dataset B |
| `uv run audit-prep sync-ragflow` | Upload both datasets and queue parsing |
| `uv run audit-prep ask "…"` | Search dataset A, read `standard_id` from metadata, search dataset B, rerank those clauses, then answer |

## Tests

```bash
uv sync --group dev
uv run pytest
```
