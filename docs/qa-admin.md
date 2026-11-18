# Admin QA evaluation

Hand the **API contract** to the frontend team via [`frontend-api.md`](frontend-api.md) (section **Admin QA**). This note is the short product/ops summary. Reference UI: `/ui/qa.html`.

## What it is

- Admin uploads a `qa.json` bank into Postgres.
- Admin filters documents (**همه / تست‌شده / تست‌نشده**) and sees analytics (documents tested, questions answered, mean / median / std of JEV scores) as metric cards — the same card layout is used for the **selected document**.
- Admin can **delete** one bank document (items + its runs/results).
- Admin picks a `document_name` and starts a background run for **all** questions, or runs a **single** bank item via `qa_item_id`.
- Each question goes through the **same** agentic chat graph (plan → gather → check → answer).
- Metis JEV scores the bot answer vs the reference (**ladder ~0 / 1 / 2**, plus confidence ~0–1).
- Results live under `/api/admin/qa/…` only. They **do not** create chat sessions and **do not** show up in Admin traces.

## Import the bank (preferred)

Migrations run when the API starts (`CHATBOT_AUTO_MIGRATE=1`). Prefer UI/API import inside Docker so you never need a host `DATABASE_URL` with hostname `postgres`.

1. Log in as admin.
2. Open `/ui/qa.html`.
3. Upload `qa.json` (optional **ادغام** / `merge=true` keeps questions missing from the file).
4. Use the document filter tabs and the analytics strip, then select a `document_name` and run tests.

Optional CLI (reachable DB only, e.g. inside the API container):

```bash
docker compose exec api uv run audit-prep import-qa /path/in/container/qa.json
```

## Run from the reference UI

1. After import, review **آمار کلی** (tested docs, answered questions, mean / median / σ).
2. Filter **تست‌شده** (`run_count >= 1`) or **تست‌نشده** (never run).
3. Select a `document_name` — **آمار این سند** uses the same metric cards as the global strip.
4. Click **اجرای همه پرسش‌های این سند**, or **▶ اجرا** on one bank question.
5. Optional: **حذف سند از بانک** (sidebar × or detail button) removes that document and its runs.
6. Polling loads each bot answer and JEV match score (`0` / `1` / `2` plus confidence). Values like `1.99` mean near-strong match, not a broken 0–1 scale.

## API map

| Method | Path | Role |
| --- | --- | --- |
| `POST` | `/api/admin/qa/import` | multipart `file` + optional `merge` |
| `GET` | `/api/admin/qa/analytics` | totals + per-document mean/median/std |
| `GET` | `/api/admin/qa/documents?tested=` | list documents; `all` / `tested` / `untested` |
| `GET` | `/api/admin/qa/documents/{document_name}/items` | bank items |
| `DELETE` | `/api/admin/qa/documents/{document_name}` | remove one document + its runs/results |
| `POST` | `/api/admin/qa/runs` | `{ "document_name" }` or `{ "document_name", "qa_item_id" }` starts a background run |
| `GET` | `/api/admin/qa/runs/{id}` | run + per-question results |
| `GET` | `/api/admin/qa/runs?document_name=` | recent runs |

**Tested** means at least one QA run exists for that bank document (`run_count >= 1`). Score stats use completed results with a non-null `match_score` (0–2 ladder); `std` is population stdev.

Full request/response fields, polling, and UI notes: [`frontend-api.md`](frontend-api.md#admin-qa).

## Scoring

Metis TypeSafe JEV (`JEV_BASE_URL`, `JEV_API_KEY`, `JEV_MODEL=jev-latest`). Criteria: no match / partial / strong match. Stored on `qa_results.match_score` and `match_confidence`.
