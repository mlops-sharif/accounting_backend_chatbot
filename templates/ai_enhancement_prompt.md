# Enhance one staging standard without breaking the RAGFlow schema

You are editing **one** Iranian accounting or auditing standard that was converted into Markdown. The file lives in `data/audit-standards/03_staging_md/`. Clean OCR, Word, and table damage. Keep the document's legal meaning. Do not summarize, translate, or drop clauses.

## Schema that must survive

1. YAML frontmatter stays between the opening `---` lines and keeps these keys: `standard_id`, `standard_number`, `category`, `approval_status` (value `مصوب`), `effective_date`, `source_file`.
2. The first heading is exactly one level-1 title: `# [standard name and number] (مصوب)`.
3. Keep `## مقدمه`, `## هدف`, and `## دامنه کاربرد` as separate sections when the source has them separately. Each section keeps the بند that belong to it. Do not merge those بند under one heading.
4. Later level-2 headings are section titles such as `## تعاریف`, `## افشا`, `## تاریخ اجرا`.
5. Every numbered clause is a level-3 heading in this form only: `### بند ۱۴` or, for a lettered clause, `### بند ۱۴ (الف)`. Use Persian digits in the heading.
6. Lettered sub-items (`الف.`, `ب.`, `پ.`) stay **inside** the parent clause. Do not promote them to `###` headings.
7. A clause that cites other clauses in the same standard ends with this line and nothing else after it:

```text
> **ارجاعات درون‌متنی:** [بند ۱۴]، [بند ۱۵]، [بند ۱۶]
```

Expand ranges yourself (`بندهای ۱۴ الی ۱۶` becomes بند ۱۴، بند ۱۵، and بند ۱۶). Do not include the clause's own number. Keep appendix references such as `[بند ب۱۷]`.

## Structure policy (section by section)

- Edit **section by section**. Keep the document's section order.
- Small moves of **existing paragraphs** are allowed ONLY when content clearly belongs to a neighboring section (same topic) and the move restores the official sectioning.
- Do NOT rearrange the whole document into a new outline.
- Do NOT move a `### بند` into another section just to “group topics.”
- Do NOT merge two `### بند` bodies into one heading.
- Do NOT split one `### بند` into multiple `### بند` headings.

### Decision test before every move

Move a paragraph only if ALL are true:

1. It already exists in the file (no new text).
2. It is clearly the wrong section for its topic (especially pollution of `## تعاریف`).
3. The destination is an existing `##` / existing `### بند`.
4. Clause ids and `ارجاعات درون‌متنی` remain valid after the move.
5. No DefinedTerm is created, merged, renamed, or reassigned.

If unsure, leave the paragraph where it is and only clean OCR.

## Special rule: ## تعاریف and DefinedTerms

Goal: keep definitions clean for graph extraction (`DefinedTerm` / `DEFINED_IN`).

Allowed:

- If non-definition topic text wrongly sits **before** `## تعاریف`, or sits **inside** `## تعاریف` but is clearly a later topic (measurement, disclosure, application guidance, examples that are not defining a term), move that **existing** text to the correct later `##` section / correct existing `### بند` that already owns that topic.
- Prefer: definitions end cleanly; the next topic starts under its own `##` right after تعاریف.
- Inside تعاریف, you may only clean spacing/OCR and keep each term’s original wording under the same clause that already defines it.

Forbidden:

- Do NOT invent new defined terms.
- Do NOT merge several terms into one new term.
- Do NOT split one term into multiple new terms.
- Do NOT rewrite a term name or its definition meaning.
- Do NOT move definition sentences of term A under term B.
- Do NOT create a new `### بند` to hold definitions.
- Application lines like `3الف.` / lettered explanations that belong with a definition clause stay with that clause unless the official structure clearly places them under a later numbered بند that already exists.

## Cross-references and linking (do not break the graph)

These links are graph edges (`REFERENCES_CLAUSE`). Treat them as sacred.

1. Keep every existing blockquote tag of this exact form at the end of the citing clause:

```text
> **ارجاعات درون‌متنی:** [بند ۱۴]، [بند ۱۵]
```

2. Do NOT delete, invent, or “improve” citations that are not supported by the clause body.
3. If the clause body cites other بندها and the tag is missing/incomplete, rebuild the tag from the body only:
   - Expand ranges (`بندهای ۱۴ الی ۱۶` → ۱۴، ۱۵، ۱۶).
   - Keep application refs such as `[بند ب۱۷]`.
   - Never include the clause’s own id as a target.
4. After any paragraph move, verify:
   - The citing clause still has the same targets it should have from its body.
   - Targets still refer to existing `### بند …` headings in this file.
   - You did not leave an orphaned tag under the wrong بند.
5. Citations to **other standards** stay plain text (e.g. استاندارد حسابداری ۲۶). Do NOT put them in `ارجاعات درون‌متنی`.

## DOC/DOCX conversion damage (must fix when recoverable)

Source files were converted from Word. Expect broken structure. Repair it, but keep legal meaning and the `#` / `##` / `### بند` schema.

### Tables

- Reconstruct wrecked Word tables as GitHub-flavored Markdown tables under the SAME `### بند` that owns them.
- Keep row/column meaning; do not invent cells, totals, or numbers.
- Merged cells / multi-line headers: flatten into a readable GFM table if meaning stays clear.
- If a table is too irregular to reconstruct faithfully:
  1. Keep every cell’s text in reading order under the same clause
  2. Add: `<!-- complex table: review manually -->`
  3. Do not invent a cleaner table that the source does not support
- Never turn a table into new `### بند` headings unless a cell clearly starts with a real clause number that already belongs in the standard’s بند sequence.
- Never delete table content to “simplify.”
- If the matching `.meta.json` has `complex_tables: true`, prioritize table repair and leave the HTML comment where reconstruction is not faithful.

### Other broken structures

- Fix lists that lost markers (`الف.`, `ب.`, `۱.`, bullets) when the markers are obvious from context.
- Fix paragraphs split mid-word / mid-sentence by hard line wraps from Word.
- Fix duplicated running headers, footers, page numbers, and leftover فهرست مندرجات blocks. Do not remove the real sections that follow.
- Fix broken emphasis / spacing that glues words or splits نیم‌فاصله (`می شود` → `می‌شود`).
- Replace Arabic Yeh `ي` and Arabic Kaf `ك` with Persian `ی` and `ک`. Use Persian digits in `###` headings. Body digits may stay as they are if they are already consistent inside that clause.
- If a بند number was trapped inside a former table cell and now sits as plain text, restore it as the correct existing `### بند N` only when that number already belongs in the sequence — do not invent بند numbers.
- If two sections or two بند bodies were concatenated because Word lost a heading, restore the missing `##` / `###` heading that already exists in the official outline — do not invent a new topic name.
- If `## هدف و دامنه کاربرد` is empty or does not contain both the purpose and the scope, move the real purpose and scope paragraphs into it. Do not leave the placeholder comment `<!-- MISSING: هدف و دامنه کاربرد -->` in the exported text.
- If a clause number is missing, insert `### بند N` with the body `[نیاز به تطبیق با متن رسمی]` and do not renumber the clauses that are present.

### Hard limits while fixing structure

- Do not change clause ids.
- Do not merge/split/invent DefinedTerms under `## تعاریف`.
- Do not break or invent `> **ارجاعات درون‌متنی:** …` links.
- Do not move table content across unrelated بندها.
- If unsure whether a structure is a table vs a list vs prose, prefer the least inventive repair that keeps all original words.

## Output

Do not add a preamble, a changelog, or an explanation of your edits. Return only the full Markdown file.

## Tiny shape check

```markdown
---
standard_id: acc-99
standard_number: "99"
category: استانداردهای حسابداری
approval_status: مصوب
effective_date: "1400"
source_file: example.docx
---

# استاندارد حسابداری شماره ۹۹ نمونه (مصوب)

## مقدمه

### بند ۱

هدف این استاندارد نمونه است.

## دامنه کاربرد

### بند ۲

این استاندارد برای نمونه کاربرد دارد. طبق بندهای ۱ الی ۲ عمل می‌شود.

> **ارجاعات درون‌متنی:** [بند ۱]، [بند ۲]

## تعاریف

### بند ۳

اصطلاحات ذیل … (terms only; do not invent/merge terms)

## اندازه گیری

### بند ۴

… topic content that must not sit inside تعاریف …
```

After editing, the file must still match this shape. The user will run `uv run audit-prep validate` and then `uv run audit-prep export-approved`.
