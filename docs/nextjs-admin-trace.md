# Admin trace for the Next.js app

Hand this file to the Next.js team. The chat stepper grows from `stages` the API returns (now ten rows, including تحلیل نیازها and بررسی کفایت). Update the composer busy set to include `analyzing` and `checking`. Admin session detail adds plan / gather / check sections above the RAG blocks.

No new routes. Load a session with `GET /api/admin/sessions/{session_id}` using an admin bearer token. The same body is `GET /api/sessions/{id}` for the session owner. The list stays `GET /api/admin/sessions`.

Turns saved before this change have no `document_name`, `keyword_score`, `embedding_score`, `plan`, `gather`, or `check`. Treat a missing score as an em dash, not as zero. Treat missing plan/gather/check as empty sections.

## What to render

Stack the turn vertically. Do not put the sections in one row, and do not join chunk text into one `<pre>`.

1. Question as the title.
2. Stage timeline from `turn.stages`. Render every row the API returns, in order. The current order is شروع، تحلیل نیازها، مجموعه الف، بازرتبه‌بندی الف، مسیریابی، مجموعه ب، بازرتبه‌بندی ب، بررسی کفایت، پاسخ، انجام شد. Do not keep a private copy of these labels.
3. Token table from `turn.usage.stages` first (one row per graph/retrieval step), then optional rollup rows from `turn.usage.models`, then the turn `total_tokens`. Dataset A and dataset B retrieval must stay on separate rows. Do not show only the embedding/reranker/llm rollup.
4. Seven sections, in this order: plan → gather → check → dataset_a → dataset_b → rerank → answer. Each section header should include that step’s token total from `usage.stages` (em dash when null).

### برنامه / نیازها — `turn.plan`

Header: `{intent} · {count} نیاز · توکن {usage.stages.analyzing} · بازنویسی توکن {usage.stages.refine}`.

One row per item in `needs`. Show `id`, `status`, `kind`, and `query`. Older turns omit `plan`; show `موردی نیست`.

### جمع‌آوری — `turn.gather`

Header: `{count} دور · سقف {max_rounds}`.

One card per item in `rounds`. Show `round`, `dataset_b_calls`, `clause_count`, `standard_ids`, and each `tool_calls` line (`tool`, `need_id`, `hit_count`, `query`, optional skipped). Retrieval tokens for this section live under `usage.stages.dataset_a` / `dataset_b` / `rerank_scope` / `rerank`, not on `gather.tokens`.

### بررسی کفایت — `turn.check`

Header: `دور {round} · توکن {usage.stages.check}`.

Body: satisfied need ids and open need ids.

### مجموعه الف — `turn.dataset_a`

Header: `{count} سند · شناسه‌ها {standard_ids joined with ،} · بازیابی توکن {usage.stages.dataset_a} · بازرتبه توکن {usage.stages.rerank_scope}`.

`chunks` is one row per document. The same file is not repeated. `count` is that number of documents, capped by `unique_documents` in `retrieval_scope.yaml` (currently 5). Order is the stage A reranker when it ran, and the hybrid mix otherwise.

One row per item in `chunks`. Show only:

| Shown | Field |
| --- | --- |
| File name | `document_name`, then `standard_title`, then `standard_id` |
| BM25 | `keyword_score` |
| Embedding | `embedding_score` |
| Mix | `mix_score` when present, otherwise `score` |
| Rerank | `rerank_score` when present |

Do not render `content` in this section. Format each score with 3 decimal places. A missing score is `—`.

### مجموعه ب — `turn.dataset_b`

Header: `{count} بند · {retrieval_calls} فراخوانی · توکن {usage.stages.dataset_b}`.

One card per item in `clauses`, in array order. Each card:

- File name, same fallback as dataset A.
- The same three scores. Here `score` is still the hybrid mix. Rerank has not replaced it yet.
- The clause text in `content`, in its own block, `white-space: pre-wrap`. One card per clause. Do not merge cards.

### بازرتبه‌بندی ب — `turn.rerank`

Header, joined with ` · `:

| Piece | When |
| --- | --- |
| `model`, or `اعمال نشد` | always |
| `{count} بند` | `model` is set |
| `سقف {final_chunks}` | `final_chunks` is greater than 0 |
| `کف {score_floor}` | `score_floor` is greater than 0, 3 decimal places |
| `توکن {usage.stages.rerank}` | always (em dash when null) |

Example: `jina-reranker-v2-base-multilingual · 3 بند · سقف 8 · کف 0.200 · توکن 320 ~`.

`final_chunks` is the last cap on this list. `score_floor` is the rerank relevance below which a clause was dropped before that cap. Older turns omit both fields; leave those pieces out.

Same card layout as dataset B, using `clauses`. On these cards `rerank_score` (and `score`) is the reranker relevance. `mix_score` is the hybrid mix from before that rerank. `keyword_score` and `embedding_score` are still the retrieval channels. `count` is how many clauses remain after the floor and the cap.

When `model` is `null`, `clauses` is empty. Show the empty state `موردی نیست`. Do not repeat dataset B.

### پاسخ — `turn.answer`

Header: `agent`, or `بدون عامل`, then `توکن {usage.stages.answer}`.

Body: `text` when it is non-empty. Otherwise `turn.error`. Otherwise `پاسخی نیست`. Keep Markdown rendering for `text` if the chat screen already renders assistant Markdown. `error` is plain text.

## Scores

```text
score = keyword_weight × keyword_score + embedding_weight × embedding_score
```

The weights are server config (`keyword_weight` and `embedding_weight` in the retrieval YAML). The client does not send them and does not recompute the mix. Display the numbers on the chunk.

`keyword_score` is BM25 scaled so the best keyword hit in that pool is `1`. `embedding_score` is RAGFlow's vector similarity, already about `0` to `1`. A chunk found by only one channel has `0` on the other. That `0` is real. A missing field is not.

After rerank, `score` and `rerank_score` are the reranker relevance. `mix_score` keeps the hybrid mix. Dataset A rows are unique documents, so `mix_score` and `rerank_score` can both be present on `dataset_a.chunks`.

## Tokens

Admin detail must use `turn.usage.stages` for the main table. Keys and Persian labels:

| Key | Label |
| --- | --- |
| `analyzing` | تحلیل نیازها |
| `refine` | بازنویسی نیازها |
| `dataset_a` | مجموعه الف (بازیابی) |
| `rerank_scope` | بازرتبه‌بندی الف |
| `dataset_b` | مجموعه ب (بازیابی) |
| `rerank` | بازرتبه‌بندی ب |
| `check` | بررسی کفایت |
| `answer` | پاسخ |

Each value is token counts or `null`:

| Field | Meaning |
| --- | --- |
| `prompt_tokens` | Input tokens. `null` if the vendor omitted it |
| `completion_tokens` | Output tokens. `null` if the vendor omitted it |
| `total_tokens` | Sum when the vendor sent one |
| `estimated` | `true` when Metis or RAGFlow did not report a count |

`turn.usage.models` is only a rollup. Keep A/B separate there too:

- `models.embedding.dataset_a.tokens` / `models.embedding.dataset_b.tokens`
- `models.reranker.dataset_a` / `models.reranker.dataset_b` (`{ model, tokens }`)
- `models.llm.analyzing` / `models.llm.refine` / `models.llm.answer`

Metis does not return a token count for `jina-reranker-v2-base-multilingual`. RAGFlow's retrieval response does not return embedding usage. For those calls the server counts whitespace-separated words in the text it sent and sets `estimated: true`.

Render a reported total as the number. Render an estimated total with a trailing `~`. Render `null` tokens as `—`, never as `0`.

Session `usage.embedding`, `usage.reranker`, and `usage.llm` are still the rollup token objects summed across turns. `usage.total_tokens` is the sum of those totals. An estimated stage still adds into that sum, and `estimated: true` is copied onto the summed object when any side was estimated.

## Example turn fragment

```json
{
  "question": "وام بلاعوض یعنی چی",
  "dataset_a": {
    "count": 2,
    "standard_ids": ["acc-10", "acc-5"],
    "chunks": [
      {
        "document_name": "acc-10.md",
        "standard_id": "acc-10",
        "standard_title": "استاندارد حسابداری شماره ۱۰",
        "keyword_score": 1,
        "embedding_score": 0.4,
        "score": 0.82,
        "content": "do not show this in dataset A"
      }
    ]
  },
  "dataset_b": {
    "count": 1,
    "retrieval_calls": 1,
    "clauses": [
      {
        "document_name": "acc-10.md",
        "standard_id": "acc-10",
        "standard_title": "استاندارد حسابداری شماره ۱۰",
        "keyword_score": 0.5,
        "embedding_score": 0.61,
        "score": 0.533,
        "content": "### بند ۳\n\nکمک‌های بلاعوض دولت …"
      }
    ]
  },
  "rerank": {
    "count": 1,
    "model": "jina-reranker-v2-base-multilingual",
    "final_chunks": 8,
    "score_floor": 0.2,
    "clauses": [
      {
        "document_name": "acc-10.md",
        "keyword_score": 0.5,
        "embedding_score": 0.61,
        "score": 0.88,
        "content": "### بند ۳\n\nکمک‌های بلاعوض دولت …"
      }
    ]
  },
  "usage": {
    "total_tokens": 1624,
    "stages": {
      "analyzing": { "prompt_tokens": 40, "completion_tokens": 20, "total_tokens": 60 },
      "refine": null,
      "dataset_a": { "prompt_tokens": 4, "completion_tokens": 0, "total_tokens": 4, "estimated": true },
      "rerank_scope": { "prompt_tokens": 100, "completion_tokens": 0, "total_tokens": 100, "estimated": true },
      "dataset_b": { "prompt_tokens": 20, "completion_tokens": 0, "total_tokens": 20, "estimated": true },
      "rerank": { "prompt_tokens": 320, "completion_tokens": 0, "total_tokens": 320, "estimated": true },
      "check": null,
      "answer": { "prompt_tokens": 900, "completion_tokens": 300, "total_tokens": 1200 }
    },
    "models": {
      "embedding": {
        "tokens": { "prompt_tokens": 24, "completion_tokens": 0, "total_tokens": 24, "estimated": true },
        "dataset_a": { "tokens": { "prompt_tokens": 4, "completion_tokens": 0, "total_tokens": 4, "estimated": true } },
        "dataset_b": { "tokens": { "prompt_tokens": 20, "completion_tokens": 0, "total_tokens": 20, "estimated": true } }
      },
      "reranker": {
        "model": "jina-reranker-v2-base-multilingual",
        "tokens": { "prompt_tokens": 420, "completion_tokens": 0, "total_tokens": 420, "estimated": true },
        "dataset_a": { "model": "jina-reranker-v2-base-multilingual", "tokens": { "prompt_tokens": 100, "completion_tokens": 0, "total_tokens": 100, "estimated": true } },
        "dataset_b": { "model": "jina-reranker-v2-base-multilingual", "tokens": { "prompt_tokens": 320, "completion_tokens": 0, "total_tokens": 320, "estimated": true } }
      },
      "llm": {
        "model": "deepseek-v4-flash",
        "tokens": { "prompt_tokens": 940, "completion_tokens": 320, "total_tokens": 1260 },
        "analyzing": { "tokens": { "prompt_tokens": 40, "completion_tokens": 20, "total_tokens": 60 } },
        "refine": { "tokens": null },
        "answer": { "tokens": { "prompt_tokens": 900, "completion_tokens": 300, "total_tokens": 1200 } }
      }
    }
  }
}
```

Dataset A row for that hit: `acc-10.md` and `BM25 1.000 · امبدینگ 0.400 · ترکیب 0.820`.

Dataset B card: the same scores, then the `### بند ۳` text in its own block.

Rerank card: file name, `BM25 0.500 · امبدینگ 0.610`, and `0.880` as the rerank score, then the same clause text.
