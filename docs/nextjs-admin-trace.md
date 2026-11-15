# Admin trace for the Next.js app

Hand this file to the Next.js team. The chat screen does not change. Only the admin session detail changes.

No new routes. Load a session with `GET /api/admin/sessions/{session_id}` using an admin bearer token. The same body is `GET /api/sessions/{id}` for the session owner. The list stays `GET /api/admin/sessions`.

Turns saved before this change have no `document_name`, `keyword_score`, or `embedding_score`. Treat a missing score as an em dash, not as zero.

## What to render

Stack the turn vertically. Do not put the four stages in one row, and do not join chunk text into one `<pre>`.

1. Question as the title.
2. Stage timeline from `turn.stages`. Unchanged.
3. Token table from `turn.usage.models`.
4. Four sections, in this order.

### مجموعه الف — `turn.dataset_a`

Header: `{count} سند · شناسه‌ها {standard_ids joined with ،}`.

One row per item in `chunks`. Show only:

| Shown | Field |
| --- | --- |
| File name | `document_name`, then `standard_title`, then `standard_id` |
| BM25 | `keyword_score` |
| Embedding | `embedding_score` |
| Mix | `score` |

Do not render `content` in this section. The mix is what ordered the rows. BM25 and embedding are the two channels before that mix. Format each score with 3 decimal places. A missing score is `—`.

### مجموعه ب — `turn.dataset_b`

Header: `{count} بند · {retrieval_calls} فراخوانی`.

One card per item in `clauses`, in array order. Each card:

- File name, same fallback as dataset A.
- The same three scores. Here `score` is still the hybrid mix. Rerank has not replaced it yet.
- The clause text in `content`, in its own block, `white-space: pre-wrap`. One card per clause. Do not merge cards.

### بازرتبه‌بندی — `turn.rerank`

Header: `model`, or `اعمال نشد` when `model` is `null`.

Same card layout as dataset B, using `clauses`. On these cards `score` is the reranker relevance, not the hybrid mix. `keyword_score` and `embedding_score` are still the retrieval channels and stay visible so a reader can see why the clause was a candidate.

When `model` is `null`, `clauses` is empty. Show the empty state `موردی نیست`. Do not repeat dataset B.

### پاسخ — `turn.answer`

Header: `agent`, or `بدون عامل`.

Body: `text` when it is non-empty. Otherwise `turn.error`. Otherwise `پاسخی نیست`. Keep Markdown rendering for `text` if the chat screen already renders assistant Markdown. `error` is plain text.

## Scores

```text
score = keyword_weight × keyword_score + embedding_weight × embedding_score
```

The weights are server config (`keyword_weight` and `embedding_weight` in the retrieval YAML). The client does not send them and does not recompute the mix. Display the numbers on the chunk.

`keyword_score` is BM25 scaled so the best keyword hit in that pool is `1`. `embedding_score` is RAGFlow's vector similarity, already about `0` to `1`. A chunk found by only one channel has `0` on the other. That `0` is real. A missing field is not.

After rerank, only `rerank.clauses[].score` changes meaning. It becomes the reranker score.

## Tokens

`turn.usage.models` has `embedding`, `reranker`, and `llm`. Each value is `{ model, tokens }`. `tokens` is `null` or:

| Field | Meaning |
| --- | --- |
| `prompt_tokens` | Input tokens. `null` if the vendor omitted it |
| `completion_tokens` | Output tokens. `null` if the vendor omitted it |
| `total_tokens` | Sum when the vendor sent one |
| `estimated` | `true` when Metis or RAGFlow did not report a count |

Metis does not return a token count for `jina-reranker-v2-base-multilingual`. RAGFlow's retrieval response does not return embedding usage. For those calls the server counts whitespace-separated words in the text it sent and sets `estimated: true`.

Render a reported total as the number. Render an estimated total with a trailing `~`. Render `null` tokens as `—`, never as `0`.

Session `usage.embedding`, `usage.reranker`, and `usage.llm` are the same token object summed across turns. `usage.total_tokens` is the sum of those totals. An estimated stage still adds into that sum, and `estimated: true` is copied onto the summed object when any side was estimated.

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
    "model": "jina-reranker-v2-base-multilingual",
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
    "models": {
      "embedding": {
        "tokens": { "prompt_tokens": 4, "completion_tokens": 0, "total_tokens": 4, "estimated": true }
      },
      "reranker": {
        "model": "jina-reranker-v2-base-multilingual",
        "tokens": { "prompt_tokens": 420, "completion_tokens": 0, "total_tokens": 420, "estimated": true }
      },
      "llm": {
        "model": "deepseek-v4-flash",
        "tokens": { "prompt_tokens": 900, "completion_tokens": 300, "total_tokens": 1200 }
      }
    }
  }
}
```

Dataset A row for that hit: `acc-10.md` and `BM25 1.000 · امبدینگ 0.400 · ترکیب 0.820`.

Dataset B card: the same scores, then the `### بند ۳` text in its own block.

Rerank card: file name, `BM25 0.500 · امبدینگ 0.610`, and `0.880` as the rerank score, then the same clause text.
