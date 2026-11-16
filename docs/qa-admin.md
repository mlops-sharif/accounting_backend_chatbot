# Admin QA evaluation

## Import the bank (preferred)

Migrations run automatically when the API container starts (`CHATBOT_AUTO_MIGRATE=1`). You do **not** need a host-side `uv run` against `DATABASE_URL=…@postgres` (that hostname only resolves inside Docker).

1. Log in as admin.
2. Open `/ui/qa.html`.
3. Upload `qa.json` (optional **ادغام** keeps questions missing from the file).
4. Select a `document_name` and run tests.

Optional CLI (must use a reachable DB URL, e.g. through the API container):

```bash
docker compose exec api uv run audit-prep import-qa /path/in/container/qa.json
```

## Run from the reference UI

1. After import, select a `document_name`.
2. Click **اجرای همه پرسش‌های این سند**.
3. Polling loads each bot answer and JEV match score (`0` / `1` / `2` plus confidence).

## API

| Method | Path | Role |
| --- | --- | --- |
| `POST` | `/api/admin/qa/import` | multipart `file` + optional `merge=true` |
| `GET` | `/api/admin/qa/documents` | list documents + question counts |
| `GET` | `/api/admin/qa/documents/{document_name}/items` | bank items |
| `POST` | `/api/admin/qa/runs` | `{ "document_name": "acc-1.md" }` starts a background run |
| `GET` | `/api/admin/qa/runs/{id}` | run + per-question results |
| `GET` | `/api/admin/qa/runs?document_name=` | recent runs |

## Scoring

Metis TypeSafe JEV (`JEV_BASE_URL`, `JEV_API_KEY`, `JEV_MODEL=jev-latest`). Score criteria: no match / partial / strong match. Stored on `qa_results.match_score` and `match_confidence`.
