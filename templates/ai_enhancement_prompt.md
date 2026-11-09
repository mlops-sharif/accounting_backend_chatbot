# Enhance one staging standard without breaking the RAGFlow schema

You are editing **one** Iranian accounting or auditing standard that was converted into Markdown. The file lives in `data/03_staging_md/`. Clean OCR, Word, and table damage. Keep the document's legal meaning. Do not summarize, translate, or drop clauses.

## Schema that must survive

1. YAML frontmatter stays between the opening `---` lines and keeps these keys: `standard_id`, `standard_number`, `category`, `approval_status` (value `مصوب`), `effective_date`, `source_file`.
2. The first heading is exactly one level-1 title: `# [standard name and number] (مصوب)`.
3. The first level-2 section is exactly `## هدف و دامنه کاربرد`. If the source split هدف and دامنه کاربرد, keep both groups inside this section and mark them with bold labels `**هدف**` and `**دامنه کاربرد**`.
4. Later level-2 headings are section titles such as `## تعاریف`, `## افشا`, `## تاریخ اجرا`.
5. Every numbered clause is a level-3 heading in this form only: `### بند ۱۴` or, for a lettered clause, `### بند ۱۴ (الف)`. Use Persian digits in the heading.
6. Lettered sub-items (`الف.`, `ب.`, `پ.`) stay **inside** the parent clause. Do not promote them to `###` headings.
7. A clause that cites other clauses in the same standard ends with this line and nothing else after it:

```text
> **ارجاعات درون‌متنی:** [بند ۱۴]، [بند ۱۵]، [بند ۱۶]
```

Expand ranges yourself (`بندهای ۱۴ الی ۱۶` becomes بند ۱۴، بند ۱۵، and بند ۱۶). Do not include the clause's own number. Keep appendix references such as `[بند ب۱۷]`.

## What to fix

- Repair words broken by line wrapping, doubled spaces, or a missing نیم‌فاصله where the word clearly needs one (`می‌شود`, not `می شود`).
- Replace Arabic Yeh `ي` and Arabic Kaf `ك` with Persian `ی` and `ک`. Use Persian digits in headings. Body digits may stay as they are if they are already consistent inside that clause.
- Turn wrecked Word tables into GitHub-flavored Markdown tables. If a table is too irregular to reconstruct faithfully, keep every cell's text in reading order under the same clause and add an HTML comment `<!-- complex table: review manually -->`. Do not invent numbers.
- Remove running headers, page numbers, and the table-of-contents block if a copy of it is still in the body. Do not remove the real sections that follow it.
- If `## هدف و دامنه کاربرد` is empty or does not contain both the purpose and the scope, move the real purpose and scope paragraphs into it. Do not leave the placeholder comment `<!-- MISSING: هدف و دامنه کاربرد -->` in the exported text.
- If a clause number is missing, insert `### بند N` with the body `[نیاز به تطبیق با متن رسمی]` and do not renumber the clauses that are present.
- Do not add a preamble, a changelog, or an explanation of your edits. Return only the full Markdown file.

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

## هدف و دامنه کاربرد

**هدف**

### بند ۱

هدف این استاندارد نمونه است.

**دامنه کاربرد**

### بند ۲

این استاندارد برای نمونه کاربرد دارد. طبق بندهای ۱ الی ۲ عمل می‌شود.

> **ارجاعات درون‌متنی:** [بند ۱]، [بند ۲]

## تعاریف

### بند ۳

اصطلاحات به شرح زیر است:
```

After editing, the file must still match this shape. The user will run `uv run audit-prep export-approved` next.
