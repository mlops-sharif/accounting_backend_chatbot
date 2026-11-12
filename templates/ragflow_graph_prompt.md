# RAGFlow v1.0.0 settings for the two audit-standard datasets

Use this after `uv run audit-prep export-approved`. The files are already split:

- `data/audit-standards/04_ready_for_ragflow/dataset_a_scope/` is stage 1. It contains the title, the opening sections (`## مقدمه`, `## هدف`, `## دامنه کاربرد`, `## کلیات`, each with its own بند), and `## تعاریف`. Retrieval over this dataset picks which standard answers the question.
- `data/audit-standards/04_ready_for_ragflow/dataset_b_full/` is stage 2. It contains the full standard plus a `.meta.json` sidecar whose `edges` use `REFERENCES_CLAUSE`.

Create **two datasets**. Do not point both stages at one mixed dataset. The built-in Laws parser splits on clause-like numbers and can detach a Persian cross-reference from its clause, so both datasets should use an ingestion pipeline with **Title Chunker**, not the Laws chunker.

## Dataset A — `audit-standards-scope`

1. Create the dataset. Language: `Persian`. Permission: as required for the team.
2. Build an ingestion pipeline and note its 32-character id from the pipeline URL. Pass it as `RAGFLOW_PIPELINE_ID_SCOPE` if you upload with `uv run audit-prep sync-ragflow`.
3. Parser component: Markdown (the files are `.md` with YAML frontmatter). Output feeds the chunker.
4. Connect **Title Chunker** in **Hierarchy** mode.
   - Level 1 rule: `^# `
   - Level 2 rule: `^## `
   - Do not add a level-3 rule on this dataset. Scope and definitions should stay in their level-2 sections.
   - Chunk token cap: `2048`.
   - **Set first chunk as global context: on.** That chunk is `# title` plus `## هدف و دامنه کاربرد`, which is the routing context.
   - Separate parent-heading content: off.
5. Extractor metadata fields, taken from YAML / the upload `meta_fields`:
   - `standard_id`
   - `standard_number`
   - `category`
   - `approval_status`
   - `effective_date`
6. Knowledge compilation is optional on dataset A. Stage 1 only needs hybrid retrieval over the scope text.

Stage-1 retrieval (chat or HTTP `POST /api/v1/retrieval`):

- `dataset_ids`: dataset A only
- `similarity_threshold`: `0.2`
- `keywords_similarity_weight`: `0.7`
- `page_size`: `5` (top-k of standards, not clauses)
- `metadata_condition`: `approval_status` is `مصوب`
- Read `standard_id` from the top hits. That list is the input to stage 2.

## Dataset B — `audit-standards-full`

1. Create a second dataset, language `Persian`.
2. Ingestion pipeline id goes to `RAGFLOW_PIPELINE_ID_FULL`.
3. Parser: Markdown.
4. **Title Chunker**, Hierarchy:
   - Level 1: `^# `
   - Level 2: `^## `
   - Level 3: `^### `
   - Select level 3 so each `### بند N` becomes its own chunk and keeps the parent path (`# title` / `## section`).
   - Chunk token cap: `2048`. A clause longer than the cap may split on sentence boundaries; do not lower this below `1024`.
   - **Set first chunk as global context: on.** The global chunk is `## هدف و دامنه کاربرد`.
   - Separate parent-heading content: off, so the section heading stays on the clause chunks.
5. Same metadata fields as dataset A. `sync-ragflow` writes them from each `.meta.json`.
6. Add the **Graph** knowledge-compilation template. Leave **Re-chunk parser output off**. The Title Chunker already produced one chunk per clause; re-chunking would merge those clauses and blur `REFERENCES_CLAUSE`.

### Graph — global rule

Paste this into the Graph template global rules:

```text
This corpus is approved Iranian accounting and auditing standards (استانداردهای مصوب).
Extract only entities and relationships that the current chunk states.
Clause identifiers are the Markdown headings ### بند N and the labels inside ارجاعات درون‌متنی.
Keep Persian digits in clause names.
Do not invent a clause, a standard number, or an effective date.
Do not create an edge from a clause to itself.
A line "> **ارجاعات درون‌متنی:** [بند ۱۴]، [بند ۱۵]" means the current clause references those clauses.
```

### Graph — entities

| Type | Description | Rule |
| --- | --- | --- |
| `Standard` | One approved standard, identified by `standard_id` and the level-1 title. | Use `standard_id` from metadata when it is present. One standard entity per document. |
| `Clause` | A numbered clause whose name is exactly the heading, such as `بند ۱۴` or `بند ۱۴ (الف)`. | The name comes from `### بند …`. Do not turn a lettered sub-item (`الف.`) into a clause unless it has its own `###` heading. |
| `DefinedTerm` | A term introduced under `## تعاریف`. | Use the term as written. Attach it to the clause that defines it. |

Delete the default `person`, `product`, and `location` types. They are not useful for this corpus. Keep `regulation` only if you also want the standard itself; `Standard` above is the preferred type.

### Graph — relationship `REFERENCES_CLAUSE`

| Field | Value |
| --- | --- |
| Type | `REFERENCES_CLAUSE` |
| Description | The source clause cites the target clause inside the same standard. |
| Rule | Direction is source = current `### بند`, target = each label in `ارجاعات درون‌متنی` and each explicit `طبق بند N` / `بندهای N الی M` in that chunk. Expand ranges the way the Markdown tag already did. Do not create this edge for a citation of a *different* standard (those stay plain text, for example «استاندارد حسابداری ۳۱»). Both ends are `Clause` entities in the same `Standard`. |

Also add:

| Type | Description | Rule |
| --- | --- | --- |
| `DEFINED_IN` | A defined term is introduced by a clause. | From `DefinedTerm` to the `Clause` under `## تعاریف` that gives its meaning. |
| `PART_OF` | A clause belongs to a standard. | From `Clause` to `Standard` using `standard_id`. |

Save the template, attach it to dataset B's pipeline, then parse. The sidecar `edges` array is the checklist: after parsing, a sample of those `source → target` pairs should appear as `REFERENCES_CLAUSE`.

## Stage-2 retrieval

Call retrieval again with:

- `dataset_ids`: dataset B
- `document_ids` or `metadata_condition` limited to the `standard_id` values chosen in stage 1
- `page_size`: `8` to `12` clauses
- `keywords_similarity_weight`: `0.7` so the clause number the user typed still matches
- `include_knowledge_compilation`: `true`
- `use_kg`: `true` when the Graph build has finished

Ask the model to answer from the retrieved `### بند` chunks and to mention the clause heading when it relies on a `REFERENCES_CLAUSE` neighbor.

## API check

RAGFlow v1.0.0 dataset create uses `parse_type` `1` with `parser_id` `laws` only as a fallback. A Title Chunker pipeline is `parse_type` `2` plus `pipeline_id`. `chunk_method` is not accepted on dataset create. Document metadata is `PATCH /api/v1/datasets/{dataset_id}/documents/{document_id}` with `meta_fields`. Parsing is `POST /api/v1/datasets/{dataset_id}/chunks` with `document_ids`.
