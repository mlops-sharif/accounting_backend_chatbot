# Convert one PDF standard into staging Markdown for RAGFlow

You convert **one** Iranian accounting or auditing standard from PDF (text PDF or scanned OCR) into the same Markdown schema used under `data/audit-standards/03_staging_md/`. Keep the legal meaning. Do not summarize, translate, invent clauses, or invent defined terms.

If the cover or filename clearly says پیش‌نویس, نظرات, or ساختار کلی, say so in a short note and still convert, but set `approval_status` honestly from the text (only `مصوب` when the cover/body states مصوب).

## Target architecture (extract this structure)

Produce a document that RAGFlow Title Chunker and Graph can use:

| Layer | Markdown form | Purpose |
| --- | --- | --- |
| Document identity | YAML frontmatter + one `#` title | Dataset metadata / `Standard` entity |
| Topic sections | `##` headings in source order | Stage-1 scope routing and section context |
| Clauses | `### بند N` (Persian digits) | One chunk per clause; `Clause` entities |
| Definitions | `## تعاریف` with term text under its بند | `DefinedTerm` + `DEFINED_IN` |
| Intra-standard cites | trailing `> **ارجاعات درون‌متنی:** …` | `REFERENCES_CLAUSE` edges |
| Membership | every بند belongs under its `##` and one `#` | `PART_OF` |

Do **not** invent a new outline. Recover the official outline from the PDF.

Also return a short **Architecture checklist** *after* the Markdown (or as a second fenced block if the host only allows one reply) with:

1. `standard_id` / number / category you chose
2. Ordered list of `##` sections found
3. Clause range (`بند ۱` … last) and any sequence gaps
4. Whether `## تعاریف` is present and clean
5. Count of `ارجاعات درون‌متنی` tags you added
6. PDF artifacts you stripped (watermark, stamps, etc.)
7. Tables marked `<!-- complex table: review manually -->`

The Markdown body itself must still be a complete valid staging file.

## Output schema (must match staging)

1. YAML frontmatter between `---` lines with at least:

```yaml
standard_id: acc-8          # or aud-N / other project prefix if known
standard_number: "8"
category: استانداردهای حسابداری
approval_status: مصوب
effective_date: "1384"      # year only if that is all the PDF gives; "" if unknown
source_file: path-or-name.pdf
approval_evidence: explicit_mosavab   # or numbered_standard / needs_review
```

2. Exactly one level-1 title: `# استاندارد … (مصوب)` when approved.
3. Keep opening sections separate when the PDF has them separately: `## مقدمه`, `## هدف`, `## دامنه کاربرد` (or `## هدف و دامنه کاربرد` only if the PDF uses that combined heading).
4. Later `##` sections from the PDF: `## تعاریف`, topic sections, `## افشا`, `## تاریخ اجرا`, etc.
5. Every numbered clause is only: `### بند ۱۴` or `### بند ۱۴ (الف)`. Persian digits in headings.
6. Lettered sub-items (`الف.`, `ب.`, `پ.`) stay **inside** the parent `### بند`. Do not promote them to `###`.
7. When a clause cites other clauses in the **same** standard, end that clause with:

```text
> **ارجاعات درون‌متنی:** [بند ۱۴]، [بند ۱۵]، [بند ۱۶]
```

Expand ranges (`بندهای ۱۴ الی ۱۶`). Do not include the clause’s own number. Keep appendix/application refs such as `[بند ب۱۷]`. Citations to **other standards** stay plain text and must not enter this tag.

## PDF artifacts to remove (never keep as content)

Strip these whenever they appear as repeated or overlay noise:

- Watermarks (diagonal or faint): پیش‌نویس، نمونه، محرمانه، سازمان حسابرسی، audit.org.ir, COPY, DRAFT, CONFIDENTIAL, scanned stamp text
- Repeated running headers / footers / logo lines on every page
- Page numbers, “صفحه N از M”, sheet marks
- Marginal stamps, QR/barcode captions that are not body text
- Binder holes / scan edge garbage / duplicated title on each page
- Hyphenation soft-breaks and column-bleed fragments that are not real words
- OCR noise characters that are clearly not Persian/Arabic legal text (`□`, stray Latin from the watermark font, etc.)

Rules:

- Remove an artifact only when it is clearly non-body. If a word could be either watermark or real text, keep it and mark `<!-- pdf artifact: review -->`.
- Do not delete a real `مصوب` / effective-date line from the cover just because it sits near a stamp.
- Do not “complete” missing pages. If a page is unreadable, insert under the current clause: `[نیاز به تطبیق با متن رسمی — صفحه ناخوانا]`.

## Recover useful structure from PDF layout

### Headings and بندها

- Prefer PDF bookmarks / outline when present; otherwise recover from typography (centered title, bold section titles, numbered بند lines).
- A line that is clearly `N.` / `N-` / `بند N` starting a requirement becomes `### بند N`.
- Do not renumber. If a number is missing in sequence, insert `### بند N` with body `[نیاز به تطبیق با متن رسمی]` and continue.
- Application paragraphs (`ت۱`, `ت-1`, …) are not `### بند` unless the project already treats that series as بند labels in this corpus; keep them inside the related clause or as plain labeled paragraphs under the same `##`.

### ## تعاریف

- Put only definition content under `## تعاریف`.
- Do not invent, merge, split, or rename terms.
- If a later topic wrongly starts inside تعاریف because of PDF flow, place that topic under the next real `##` that already exists in the PDF outline.
- Keep each term’s wording under the بند that defines it.

### Tables and lists

- Rebuild real tables as GitHub-flavored Markdown tables under the owning `### بند`.
- Do not invent cells or numbers.
- Multi-column PDF text that is **not** a table must become normal paragraphs/lists, not a fake table.
- If a table cannot be reconstructed faithfully: keep cell text in reading order under the same clause and add `<!-- complex table: review manually -->`.
- Restore list markers (`الف.`, `ب.`, `۱.`) when OCR dropped them but the structure is obvious.

### Text cleanup

- Arabic `ي` / `ك` → Persian `ی` / `ک`.
- Repair broken نیم‌فاصله (`می شود` → `می‌شود`) when clearly required.
- Join lines split mid-word by PDF wrap; do not join across a real بند or section boundary.
- Persian digits in `###` headings; body digits may stay consistent within a clause.

## Hard limits

- Do not invent doctrine, examples, or بند numbers.
- Do not merge two بند bodies.
- Do not split one بند into multiple `###` headings.
- Do not put other-standard citations into `ارجاعات درون‌متنی`.
- Do not leave watermarks, page chrome, or TOC duplicates in the body.
- Prefer the least inventive repair that keeps all original legal words.

## Tiny shape check

```markdown
---
standard_id: acc-99
standard_number: "99"
category: استانداردهای حسابداری
approval_status: مصوب
effective_date: "1400"
source_file: example.pdf
approval_evidence: explicit_mosavab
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

## Output order

1. The full Markdown file only in the first code block (complete staging document).
2. Then the Architecture checklist (sections, بند range, gaps, cross-ref count, artifacts removed, complex tables).

After you paste the Markdown into `data/audit-standards/03_staging_md/`, the user should run `uv run audit-prep validate` (and regenerate or hand-align `.meta.json` edges if needed) before `export-approved`.
