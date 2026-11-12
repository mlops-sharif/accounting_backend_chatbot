"""Turn a .docx standard into the three-level Markdown RAGFlow expects."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from chatbots.audit_standards.preprocess.config import (
    APPROVED_STATUS,
    CATEGORY_KIND,
    CATEGORY_PREFIX,
    SCOPE_HEADING,
    ClauseRecord,
    GraphEdge,
)
from chatbots.audit_standards.preprocess.persian_normalizer import canonical_heading, digits_to_ascii, digits_to_persian, normalize
from chatbots.audit_standards.preprocess.ref_extractor import LETTER_TOKEN, extract_cross_refs, render_cross_ref_tag

_CLAUSE_LETTER = LETTER_TOKEN
_APPLICATION_LINE = re.compile(
    r"^ت[\u200c\s\-ـ–—]*(?P<num>[0-9۰-۹]{1,3})[\.\)\-–—ـ]?\s*(?P<rest>.*)$"
)
_CLAUSE_SPACE = re.compile(r"^(?:بند\s+)?(?P<num>\d{1,4})[ \t]+(?P<rest>\S.{19,})$")
_CLAUSE_LINE = re.compile(
    rf"^(?:بند\s+)?"
    rf"(?P<num>\d{{1,4}})"
    rf"(?:"
    rf"\s*[-ـ]\s*(?P<letter>{_CLAUSE_LETTER})(?:\s*[\.\)\-–—])?"
    rf"|"
    rf"\s*[\.\)\-–—]"
    rf")"
    rf"\s*(?P<rest>.*)$"
)
_TOC_HEADER = re.compile(r"فهرست\s*(?:مندرجات|مطالب)")
_TOC_RANGE = re.compile(r"\d+\s*[ـ\-–]\s*\d+\s*$")
_STANDARD_LINE = re.compile(
    r"استاندارد\s+"
    r"(?P<kind>حسابداری(?:\s+بخش\s+عمومی)?|حسابرسی(?:\s+عملیاتی)?|افشای\s+پایداری)"
    r"(?:\s+شماره)?\s*(?P<num>\d{1,4})?"
)
_YEAR = re.compile(r"(?:مصوب|تصویب[\s\u200c-]*شده|لازم[\s\u200c-]*الاجرا|تاریخ\s+اجرا)\s*[:：]?\s*(\d{4})")
_YEAR_IN_PAREN = re.compile(r"(?:مصوب|تصویب[\s\u200c-]*شده)\s*(\d{4})")
_CHAPTER_LINE = re.compile(r"^فصل\s*[0-9۰-۹]")
_UNNUMBERED_DOCUMENT = re.compile(r"چارچوب\s+مفهومی|مفاهیم\s+نظری|مقدمه\s+استانداردهای\s+حسابرسی")
_HEADING_STYLE = re.compile(r"heading|تیتر|blue", re.IGNORECASE)
_COMPLEX_COLUMNS = 6
_COMPLEX_ROWS = 30
_MAX_CLAUSE_JUMP = 15

KNOWN_HEADINGS = {
    "هدف",
    "دامنه کاربرد",
    "هدف و دامنه کاربرد",
    "دستیابی به هدف",
    "تعاریف",
    "توضیحات کاربردی",
    "تاریخ اجرا",
    "افشا",
    "موارد افشا",
    "شناخت",
    "اندازه گیری",
    "شناخت و اندازه گیری",
    "ارائه",
    "کلیات",
    "مقدمه",
    "مبانی نظری",
    "ارائه منصفانه",
    "اهمیت",
    "واحد گزارشگر",
    "اطلاعات مرتبط",
    "محتوای اصلی",
    "راهبری",
    "راهبرد",
    "مدیریت ریسک",
    "معیارها و اهداف",
    "الزامات کلی",
    "مطابقت با استانداردهای بین المللی گزارشگری مالی",
    "رهنمود بکارگیری",
    "اصطلاحات تعریف شده",
    "منابع قابل استفاده برای رهنمود",
    "محل درج اطلاعات",
    "زمان بندی گزارشگری",
    "اطلاعات مقایسه ای",
    "قضاوت ها، عدم اطمینان ها و اشتباهات",
    "لازم الاجرا شدن",
}

_SCOPE_TITLES = {"هدف", "دامنه کاربرد", "هدف و دامنه کاربرد"}
_SCOPE_BRIDGE = {"دستیابی به هدف", "کلیات"}
_DEFINITION_TITLES = {"تعاریف", "اصطلاحات تعریف شده"}

@dataclass
class ClauseDraft:
    number: int
    letter: str | None
    paragraphs: list[str] = field(default_factory=list)
    complex_table: bool = False
    series: str | None = None

    @property
    def label(self) -> str:
        return _clause_heading(self.number, self.letter, self.series).removeprefix("### ")


@dataclass
class SectionDraft:
    title: str
    intro: list[str] = field(default_factory=list)
    clauses: list[ClauseDraft] = field(default_factory=list)


@dataclass
class ConvertedDocument:
    markdown: str
    meta: dict
    standard_id: str
    standard_title: str
    category: str
    has_hadaf_and_damaneh: bool
    total_clauses: int
    sequence_gaps: str
    cross_refs_count: int
    complex_tables: bool
    approval_evidence: str


def mammoth_cover_lines(path: Path) -> list[str]:
    """Read the cover title from text boxes that python-docx does not walk."""
    import mammoth

    try:
        with path.open("rb") as handle:
            result = mammoth.extract_raw_text(handle)
    except Exception:
        return []
    lines: list[str] = []
    for raw in (result.value or "").splitlines():
        text = normalize(raw)
        if not text:
            continue
        heading = canonical_heading(text)
        if text in {"بند", "شماره بند"} or re.fullmatch(r"\d{1,4}", digits_to_ascii(text)):
            continue
        if _is_tocish_line(text) or "فهرست" in heading[:20]:
            break
        if parse_clause_line(text) and len(lines) >= 2:
            break
        lines.append(text)
        if len(lines) >= 8:
            break
    return lines


@dataclass(frozen=True)
class SourceLine:
    """One body paragraph. ``heading`` comes from the Word heading style."""

    text: str
    heading: bool = False


def paragraph_is_heading(text: str, style_name: str) -> bool:
    """Word heading styles mark a section even when the next line is not a بند."""
    cleaned = normalize(text)
    if not cleaned or _is_list_item(cleaned) or _is_tocish_line(cleaned):
        return False
    if "فهرست" in canonical_heading(cleaned):
        return False
    if _CHAPTER_LINE.match(cleaned):
        return True
    style = style_name or ""
    lowered = style.lower()
    if any(token in lowered for token in ("vast", "onvan", "fehrest", "toc", "جدول", "فهرست")):
        return False
    if not _HEADING_STYLE.search(style):
        return False
    if len(canonical_heading(cleaned)) > 120 or parse_clause_line(cleaned):
        return False
    return True


def _is_unnumbered_document(filename: str, plain_text: str) -> bool:
    blob = canonical_heading(f"{filename}\n{plain_text[:1500]}")
    return bool(_UNNUMBERED_DOCUMENT.search(blob))


def _is_section_only_document(filename: str, plain_text: str) -> bool:
    """The conceptual framework is organized by headings, not by بند."""
    blob = canonical_heading(f"{filename}\n{plain_text[:1500]}")
    return "چارچوب مفهومی" in blob


def load_docx_blocks(path: Path) -> tuple[list[tuple[str, object]], str]:
    """Return body blocks and a plain-text blob that includes headers and tables."""
    document = Document(str(path))
    plain_parts: list[str] = []
    header_lines: list[str] = []
    for section in document.sections:
        for part in (section.header, section.footer):
            if part is None:
                continue
            for paragraph in part.paragraphs:
                if not paragraph.text.strip():
                    continue
                plain_parts.append(paragraph.text)
                if part is section.header:
                    header_lines.append(normalize(paragraph.text))
    blocks: list[tuple[str, object]] = []
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, document)
            style_name = paragraph.style.name if paragraph.style is not None else ""
            blocks.append(("p", SourceLine(paragraph.text, paragraph_is_heading(paragraph.text, style_name))))
            if paragraph.text.strip():
                plain_parts.append(paragraph.text)
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
            clause_lines, complex_table = table_clause_paragraphs(table)
            if clause_lines is not None:
                for line in clause_lines:
                    blocks.append(("p", line))
                    plain_parts.append(line)
                blocks.append(("t", ("", complex_table)))
            else:
                rendered, complex_table = table_to_markdown(table)
                blocks.append(("t", (rendered, complex_table)))
                for row in table.rows:
                    plain_parts.append(" ".join(cell.text for cell in row.cells))
    plain = normalize("\n".join(plain_parts))
    if not plain.strip():
        plain = _mammoth_plain_text(path)
        blocks = [("p", line) for line in plain.splitlines() if line.strip()]
    cover = []
    for line in [*header_lines, *mammoth_cover_lines(path)]:
        if line and line not in cover:
            cover.append(line)
    existing: list[str] = []
    for kind, payload in blocks:
        if kind == "p":
            text = normalize(str(payload))
            if text:
                existing.append(text)
        if len(existing) >= 12:
            break
    prepend = [line for line in cover if line not in existing[:12]]
    if prepend:
        blocks = [("p", line) for line in prepend] + blocks
        plain = normalize("\n".join([*prepend, plain]))
    return blocks, plain


def _table_rows(table: Table) -> tuple[list[list[str]], bool]:
    rows: list[list[str]] = []
    complex_table = False
    for row in table.rows:
        cells = [normalize(cell.text).replace("\n", " ").replace("|", "\\|").strip() for cell in row.cells]
        if len(cells) > _COMPLEX_COLUMNS:
            complex_table = True
        rows.append(cells)
    if len(rows) > _COMPLEX_ROWS:
        complex_table = True
    return rows, complex_table


def table_clause_paragraphs(table: Table) -> tuple[list[str] | None, bool]:
    """Return cell text when a cell is itself a بند.

    Some standards put ``21. ...`` in a table instead of a paragraph. Those
    numbers are real clauses: later بندها still cite them.
    """
    rows, complex_table = _table_rows(table)
    paragraphs: list[str] = []
    found = False
    for row in rows:
        unique: list[str] = []
        for cell in row:
            if cell and cell not in unique:
                unique.append(cell)
        for cell in unique:
            if parse_clause_line(cell) or parse_application_line(cell):
                found = True
            paragraphs.append(cell)
    if not found:
        return None, complex_table
    return paragraphs, complex_table


def table_to_markdown(table: Table) -> tuple[str, bool]:
    rows, complex_table = _table_rows(table)
    if not rows:
        return "", complex_table
    width = max(len(row) for row in rows)
    if any(len(row) != width for row in rows):
        complex_table = True
    padded = [row + [""] * (width - len(row)) for row in rows]
    # Merged Word cells are repeated by python-docx. Flag that repetition.
    for row in padded:
        for left, right in zip(row, row[1:]):
            if left and left == right:
                complex_table = True
                break
    header = padded[0]
    separator = ["---"] * width
    body = padded[1:] or [[""] * width]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(separator) + " |",
        *["| " + " | ".join(row) + " |" for row in body],
    ]
    return "\n".join(lines), complex_table


def _mammoth_plain_text(path: Path) -> str:
    import mammoth

    with path.open("rb") as handle:
        result = mammoth.extract_raw_text(handle)
    return normalize(result.value or "")


def _ascii_line(text: str) -> str:
    return digits_to_ascii(normalize(text))


def parse_application_line(text: str) -> tuple[int, str] | None:
    """ت۱ / ت-1 / ت‌ـ‌۱ are application paragraphs, never بند numbers."""
    match = _APPLICATION_LINE.match(normalize(text))
    if not match:
        return None
    number = int(digits_to_ascii(match.group("num")))
    if number < 1 or number > 500:
        return None
    return number, normalize(match.group("rest") or "")


def parse_clause_line(text: str, *, space_separator: bool = False) -> tuple[int, str | None, str] | None:
    """Parse a بند line.

    A tab or spaces may replace the usual dot when the number continues the
    sequence. That form is only requested for a line that follows another بند.
    """
    ascii_line = _ascii_line(text)
    match = _CLAUSE_LINE.match(ascii_line)
    if not match and space_separator:
        match = _CLAUSE_SPACE.match(ascii_line)
    if not match:
        return None
    number = int(match.group("num"))
    if number < 1 or number > 500:
        return None
    rest = normalize(match.group("rest") or "")
    rest_ascii = digits_to_ascii(rest).strip()
    # 1.1 and 1.12 are framework paragraphs, not بند ۱.
    if re.fullmatch(r"\d{1,4}", rest_ascii) or re.match(r"\d", rest_ascii):
        return None
    if _TOC_RANGE.match(rest):
        return None
    letter = match.groupdict().get("letter")
    return number, letter, rest


def _is_sequential(number: int, last: int) -> bool:
    if last == 0:
        return number <= 15
    return number > last and (number - last) <= _MAX_CLAUSE_JUMP


def _is_list_item(text: str) -> bool:
    """Lettered sub-items (الف. / ب.) stay inside the parent clause."""
    return bool(re.match(rf"^(?:{LETTER_TOKEN})\s*[\.\)\-–—ـ]", _ascii_line(text)))


def _is_known_heading(text: str) -> bool:
    if _is_list_item(text):
        return False
    canon = canonical_heading(text)
    if not canon or len(canon) > 80:
        return False
    if canon in KNOWN_HEADINGS or canon.startswith("پیوست") or canon.startswith("تعاریف") or canon.startswith("توضیحات کاربردی"):
        return True
    return False


def _is_loose_heading(text: str, last_clause: int, next_text: str | None) -> bool:
    if _is_list_item(text):
        return False
    canon = canonical_heading(text)
    if not canon or len(canon) > 60 or canon.count(" ") > 10:
        return False
    if "،" in canon or canon.endswith(".") or canon.startswith("استاندارد"):
        return False
    if next_text is None:
        return False
    if parse_application_line(next_text):
        return len(canon) <= 160 and not canon.endswith(".")
    if re.search(r"\d", digits_to_ascii(canon)):
        return False
    nxt = parse_clause_line(next_text)
    return bool(nxt and _is_sequential(nxt[0], last_clause))


def _is_cover_line(line: str, seen_standard: bool) -> bool:
    if _is_tocish_line(line) or "فهرست" in canonical_heading(line):
        return False
    ascii_line = digits_to_ascii(canonical_heading(line))
    if _STANDARD_LINE.search(ascii_line):
        return True
    if not seen_standard or re.search(r"\d", ascii_line):
        return False
    if canonical_heading(line) in KNOWN_HEADINGS:
        return False
    return 15 <= len(ascii_line) <= 120


def _coerce_line(item: str | SourceLine) -> SourceLine | None:
    if isinstance(item, SourceLine):
        text = normalize(item.text)
        heading = item.heading
    else:
        text = normalize(str(item))
        heading = False
    if not text:
        return None
    if _CHAPTER_LINE.match(text):
        heading = True
    return SourceLine(text, heading)


def drop_toc(lines: list[SourceLine]) -> list[SourceLine]:
    kept: list[SourceLine] = []
    in_toc = False
    seen_standard = False
    index = 0
    while index < len(lines):
        line = lines[index].text
        if _TOC_HEADER.search(canonical_heading(line).replace(" ", "")) or _TOC_HEADER.search(canonical_heading(line)):
            in_toc = True
            index += 1
            continue
        if in_toc:
            nxt = lines[index + 1].text if index + 1 < len(lines) else ""
            # A styled heading, or a heading followed by a paragraph, is the
            # body. Frameworks often have no بند after the table of contents.
            if lines[index].heading or (
                _is_known_heading(line) and nxt and not _is_tocish_line(nxt) and len(nxt) > 40
            ):
                in_toc = False
                continue
            if _is_known_heading(line) and parse_clause_line(nxt):
                in_toc = False
                continue
            parsed = parse_clause_line(line)
            if parsed and parsed[0] <= 3 and len(parsed[2]) > 25:
                in_toc = False
                continue
            if _is_cover_line(line, seen_standard):
                kept.append(lines[index])
                if _STANDARD_LINE.search(digits_to_ascii(canonical_heading(line))):
                    seen_standard = True
            index += 1
            continue
        if _TOC_RANGE.fullmatch(_ascii_line(line).strip()):
            index += 1
            continue
        if _STANDARD_LINE.search(digits_to_ascii(canonical_heading(line))):
            seen_standard = True
        kept.append(lines[index])
        index += 1
    return kept


def _clause_heading(number: int, letter: str | None, series: str | None = None) -> str:
    digits = digits_to_persian(str(number))
    if series:
        return f"### {series} {digits}"
    if letter:
        return f"### بند {digits} ({letter})"
    return f"### بند {digits}"


def _dedupe_consecutive(lines: list[str]) -> list[str]:
    output: list[str] = []
    previous = None
    for line in lines:
        if line == previous:
            continue
        output.append(line)
        previous = line
    return output


def build_sections(
    paragraphs: list[str] | list[SourceLine],
    *,
    parse_clauses: bool = True,
) -> tuple[list[str], list[SectionDraft]]:
    lines: list[SourceLine] = []
    previous = ""
    for item in paragraphs:
        coerced = _coerce_line(item)
        if coerced is None or coerced.text == previous:
            continue
        lines.append(coerced)
        previous = coerced.text
    lines = drop_toc(lines)
    preamble: list[str] = []
    sections: list[SectionDraft] = []
    current: SectionDraft | None = None
    clause: ClauseDraft | None = None
    last_number = 0
    index = 0
    while index < len(lines):
        source = lines[index]
        line = source.text
        nxt = lines[index + 1].text if index + 1 < len(lines) else None
        application = parse_application_line(line) if parse_clauses else None
        if application:
            if current is None:
                current = SectionDraft(title="توضیحات کاربردی")
                sections.append(current)
            if clause is not None:
                current.clauses.append(clause)
            number, rest = application
            clause = ClauseDraft(number=number, letter=None, series="ت")
            if rest:
                clause.paragraphs.append(rest)
            index += 1
            continue
        parsed = parse_clause_line(line) if parse_clauses else None
        if parsed is None and parse_clauses and last_number and parse_application_line(line) is None:
            parsed = parse_clause_line(line, space_separator=True)
        if parsed and _is_sequential(parsed[0], last_number):
            if current is None:
                current = SectionDraft(title="")
                sections.append(current)
            if clause is not None:
                current.clauses.append(clause)
            number, letter, rest = parsed
            clause = ClauseDraft(number=number, letter=letter)
            if rest:
                clause.paragraphs.append(rest)
            last_number = number
            index += 1
            continue
        if (source.heading or _is_known_heading(line) or _is_loose_heading(line, last_number, nxt)) and not parsed:
            if current is not None and clause is not None:
                current.clauses.append(clause)
                clause = None
            current = SectionDraft(title=canonical_heading(line))
            sections.append(current)
            index += 1
            continue
        if current is None:
            preamble.append(line)
        elif clause is not None:
            clause.paragraphs.append(line)
        else:
            current.intro.append(line)
        index += 1
    if current is not None and clause is not None:
        current.clauses.append(clause)
    sections = [section for section in sections if _keep_section(section)]
    return preamble, sections


def _keep_section(section: SectionDraft) -> bool:
    if section.intro or section.clauses:
        return True
    title = canonical_heading(section.title)
    return title.startswith("تعاریف") or title.startswith("توضیحات کاربردی") or title.startswith("فصل")


def routing_text_is_sufficient(text: str, category: str) -> bool:
    """Opening topics other than هدف still identify the standard.

    دامنه کاربرد is enough on its own, including when its بند are the whole
    opening, as in accounting standard 10. مقدمه and کلیات count too.
    """
    del category
    cleaned = re.sub(r"<!--.*?-->", "", normalize(text), flags=re.DOTALL)
    return "مقدمه" in cleaned or "کلیات" in cleaned or "دامنه" in cleaned


def _is_opening_title(title: str) -> bool:
    name = canonical_heading(title)
    return (
        name in _SCOPE_TITLES
        or name in _SCOPE_BRIDGE
        or name == "مقدمه"
        or name.startswith("هدف")
        or name.startswith("دامنه")
    )


def hoist_scope(sections: list[SectionDraft], *, preserve_order: bool = False) -> list[SectionDraft]:
    """Move the opening sections to the front and keep each one's بند.

    مقدمه keeps بند ۱ and دامنه کاربرد keeps the following بند. A conceptual
    framework stays in its original section order.
    """
    if preserve_order:
        return sections

    def title_of(section: SectionDraft) -> str:
        return canonical_heading(section.title)

    start: int | None = None
    end: int | None = None
    for index, section in enumerate(sections[:12]):
        name = title_of(section)
        if not _is_opening_title(name):
            if start is not None:
                break
            continue
        if start is None:
            start = index
        if index > start + 4:
            break
        end = index
        if name.startswith("دامنه") or name == SCOPE_HEADING:
            break
    if start is None or end is None:
        placeholder = SectionDraft(title=SCOPE_HEADING, intro=["<!-- MISSING: هدف و دامنه کاربرد -->"])
        return [placeholder, *sections]
    selected_ids = set(range(start, end + 1))
    selected = [section for index, section in enumerate(sections) if index in selected_ids]
    remaining = [section for index, section in enumerate(sections) if index not in selected_ids]
    return [*selected, *remaining]


def sequence_gaps(numbers: list[int]) -> str:
    gaps: list[str] = []
    for previous, current in zip(numbers, numbers[1:]):
        if current == previous:
            continue
        if current < previous:
            gaps.append(f"out-of-order:{current}<{previous}")
            continue
        if current > previous + 1:
            span = current - previous - 1
            if span > 30:
                gaps.append(f"large-gap:{previous}-{current}")
            else:
                gaps.extend(str(number) for number in range(previous + 1, current))
    return ",".join(gaps)


def annotate_cited_gaps(gaps: str, references: list[str]) -> str:
    """A missing بند that other clauses cite was skipped, not omitted.

    ``19 -> 21`` with a citation of بند ۲۰ is reported as ``cited:20``.
    A missing number that nobody cites stays a plain gap.
    """
    if not gaps:
        return ""
    cited: set[int] = set()
    for ref in references:
        match = re.match(r"بند\s+([0-9۰-۹]+)", normalize(ref))
        if match:
            cited.add(int(digits_to_ascii(match.group(1))))
    marked: list[str] = []
    for part in gaps.split(","):
        if part.isdigit() and int(part) in cited:
            marked.append(f"cited:{part}")
        else:
            marked.append(part)
    return ",".join(marked)


def _number_from_filename(filename: str) -> str:
    stem = Path(filename).stem
    numbers = re.findall(r"\d{1,4}", digits_to_ascii(stem))
    return numbers[-1] if numbers else ""


def _is_tocish_line(line: str) -> bool:
    if "|" in line:
        return True
    ascii_line = digits_to_ascii(canonical_heading(line))
    if re.search(r"\d+\s*[ـ\-–]\s*\d+$", ascii_line):
        return True
    if "\t" in line and re.search(r"\d", ascii_line):
        return True
    if re.fullmatch(
        r"(?:هدف|دامنه کاربرد|تعاریف|کلیات|مقدمه|تاریخ اجرا|مبانی نظری|ارائه منصفانه|اهمیت|راهبری|راهبرد)\s*\d{1,3}",
        ascii_line,
    ):
        return True
    return False


def extract_identity(preamble: list[str], plain_text: str, filename: str, category: str) -> tuple[str, str, str]:
    """Return standard number, subject, and effective date."""
    ascii_plain = digits_to_ascii(normalize(plain_text))
    number = ""
    expanded: list[str] = []
    for line in preamble[:12]:
        for piece in re.split(r"[\n\r]+", line):
            piece = normalize(piece)
            if not piece:
                continue
            piece = re.sub(
                r"(\d)(?=[آابپتثجچحخدذرزژسشصضطظعغفقکگلمنوهی])",
                r"\1 ",
                digits_to_ascii(piece),
            )
            expanded.append(normalize(piece))
    subject_parts: list[str] = []
    for line in expanded:
        if _is_tocish_line(line):
            continue
        ascii_line = digits_to_ascii(line)
        if re.search(r"همراه با|طبق استاندارد", ascii_line):
            continue
        match = _STANDARD_LINE.search(ascii_line)
        if match and match.group("num") and not number:
            number = match.group("num")
        cleaned = canonical_heading(line)
        if not cleaned or cleaned.startswith("فهرست"):
            continue
        if _STANDARD_LINE.fullmatch(ascii_line.strip()):
            continue
        if cleaned.startswith("(مصوب") or cleaned.startswith("مصوب"):
            continue
        if cleaned in {"سازمان حسابرسی"}:
            continue
        cleaned = re.sub(r"\(مصوب[^)]*\)", "", cleaned).strip()
        if cleaned:
            subject_parts.append(cleaned)
            if len(subject_parts) >= 2:
                break
    if not number and not _is_unnumbered_document(filename, plain_text):
        number = _number_from_filename(filename)
    if not number and not _is_unnumbered_document(filename, plain_text):
        for match in _STANDARD_LINE.finditer(ascii_plain[:2000]):
            prefix = ascii_plain[max(0, match.start() - 24) : match.start()]
            if re.search(r"همراه با|طبق", prefix):
                continue
            if match.group("num"):
                number = match.group("num")
                break
    year_match = _YEAR_IN_PAREN.search(ascii_plain[:6000]) or _YEAR.search(ascii_plain[:6000])
    effective = year_match.group(1) if year_match else ""
    subject = ""
    kept: list[str] = []
    for part in subject_parts:
        part = re.sub(r"\(مصوب[^)]*\)", "", part).strip()
        part = digits_to_ascii(part)
        if number:
            part = re.sub(rf"شماره\s*{re.escape(number)}\b", "", part).strip()
            part = re.sub(rf"(?<!\d){re.escape(number)}$", "", part).strip(" -–—")
        part = digits_to_persian(normalize(part))
        compact = re.sub(r"\s+", "", digits_to_ascii(part))
        if not compact:
            continue
        if any(compact in re.sub(r"\s+", "", digits_to_ascii(previous)) or re.sub(r"\s+", "", digits_to_ascii(previous)) in compact for previous in kept):
            continue
        kept.append(part)
        if len(kept) >= 2:
            break
    subject = _merge_overlap(kept[0], kept[1]) if len(kept) == 2 else (kept[0] if kept else "")
    if len(subject) > 180:
        subject = subject[:180].rsplit(" ", 1)[0]
    if _is_unnumbered_document(filename, plain_text):
        number = ""
        short = [part for part in kept if len(part) <= 90]
        if not short:
            stem = re.sub(r"^\d+\s*", "", Path(filename).stem)
            short = [normalize(stem)]
        subject = _merge_overlap(short[0], short[1]) if len(short) >= 2 else short[0]
    if not subject:
        subject = CATEGORY_KIND.get(category, "استاندارد")
    return number, subject, effective


def _merge_overlap(left: str, right: str) -> str:
    left_words = left.split()
    right_words = right.split()
    overlap = min(len(left_words), len(right_words))
    for size in range(overlap, 0, -1):
        if left_words[-size:] == right_words[:size]:
            return " ".join([*left_words, *right_words[size:]])
    return f"{left} {right}"


def render_title(category: str, number: str, subject: str) -> str:
    kind = CATEGORY_KIND.get(category, "استاندارد")
    subject = subject.removeprefix(kind).strip()
    subject = re.sub(r"^استاندارد\s+", "", subject).strip()
    if number:
        number_fa = digits_to_persian(number)
        base = f"{kind} شماره {number_fa}"
        if subject and subject not in base:
            base = f"{base} {subject}"
    elif subject.startswith(("استاندارد", "آیین", "فرآیند", "چارچوب", "مفاهیم نظری", "مقدمه")):
        base = subject
    else:
        base = f"{kind} {subject}"
    if "(مصوب)" not in base:
        base = f"{base} (مصوب)"
    return re.sub(r"\s+", " ", base).strip()


def make_standard_id(category: str, number: str, source_name: str, used: set[str]) -> str:
    prefix = CATEGORY_PREFIX.get(category, "std")
    if number:
        candidate = f"{prefix}-{number}"
    else:
        digest = hashlib.sha1(source_name.encode("utf-8")).hexdigest()[:8]
        candidate = f"{prefix}-{digest}"
    if candidate not in used:
        used.add(candidate)
        return candidate
    digest = hashlib.sha1(source_name.encode("utf-8")).hexdigest()[:6]
    unique = f"{candidate}-{digest}"
    used.add(unique)
    return unique


def _render_clause(clause: ClauseDraft) -> tuple[list[str], list[str]]:
    lines = [_clause_heading(clause.number, clause.letter, clause.series), ""]
    body = "\n\n".join(clause.paragraphs).strip()
    if body:
        lines.append(body)
        lines.append("")
    refs = extract_cross_refs(body)
    own = clause.label
    refs = [ref for ref in refs if ref != own]
    if refs:
        lines.append(render_cross_ref_tag(refs))
        lines.append("")
    return lines, refs


def render_markdown(
    *,
    standard_id: str,
    standard_number: str,
    title: str,
    category: str,
    effective_date: str,
    source_file: str,
    approval_evidence: str,
    sections: list[SectionDraft],
) -> tuple[str, dict, bool, int, str, int, bool]:
    frontmatter = {
        "standard_id": standard_id,
        "standard_number": standard_number,
        "category": category,
        "approval_status": APPROVED_STATUS,
        "effective_date": effective_date,
        "source_file": source_file,
        "approval_evidence": approval_evidence,
    }
    yaml_text = yaml.safe_dump(frontmatter, allow_unicode=True, sort_keys=False).strip()
    lines = ["---", yaml_text, "---", "", f"# {title}", ""]
    records: list[ClauseRecord] = []
    edges: list[GraphEdge] = []
    numbers: list[int] = []
    complex_tables = False
    opening_chunks: list[str] = []
    for section in sections:
        heading = section.title or "متن"
        lines.extend([f"## {heading}", ""])
        for paragraph in section.intro:
            lines.append(paragraph)
            lines.append("")
        if _is_opening_title(heading) and not any("MISSING:" in paragraph for paragraph in section.intro):
            opening_chunks.append(heading)
            opening_chunks.extend(section.intro)
            for clause in section.clauses:
                opening_chunks.extend(clause.paragraphs)
        for clause in section.clauses:
            if clause.series is None:
                numbers.append(clause.number)
            rendered, refs = _render_clause(clause)
            lines.extend(rendered)
            records.append(ClauseRecord(clause_id=clause.label, cross_refs=refs))
            for ref in refs:
                edges.append(GraphEdge(source=clause.label, target=ref))
            complex_tables = complex_tables or clause.complex_table
    scope_ok = routing_text_is_sufficient("\n".join(opening_chunks), category)
    gaps = annotate_cited_gaps(sequence_gaps(numbers), [ref for record in records for ref in record.cross_refs])
    meta = {
        **frontmatter,
        "standard_title": title,
        "has_hadaf_and_damaneh": scope_ok,
        "complex_tables": complex_tables,
        "sequence_gaps": gaps,
        "clauses": [record.model_dump() for record in records],
        "edges": [edge.model_dump() for edge in edges],
    }
    markdown = "\n".join(lines).rstrip() + "\n"
    return markdown, meta, scope_ok, len(records), gaps, len(edges), complex_tables


def _paragraphs_from_blocks(blocks: list[tuple[str, object]]) -> tuple[list[str], bool]:
    paragraphs: list[str] = []
    complex_tables = False
    for kind, payload in blocks:
        if kind == "p":
            if isinstance(payload, SourceLine):
                text = normalize(payload.text)
                if text:
                    paragraphs.append(SourceLine(text, payload.heading))
            else:
                text = normalize(str(payload))
                if text:
                    paragraphs.append(text)
        else:
            rendered, complex_table = payload  # type: ignore[misc]
            complex_tables = complex_tables or bool(complex_table)
            if rendered:
                paragraphs.append(str(rendered))
    return paragraphs, complex_tables


def convert_blocks(
    blocks: list[tuple[str, object]],
    *,
    plain_text: str,
    source_name: str,
    category: str,
    approval_evidence: str,
    used_ids: set[str] | None = None,
) -> ConvertedDocument:
    paragraphs, table_complex = _paragraphs_from_blocks(blocks)
    section_only = _is_section_only_document(source_name, plain_text)
    preamble, sections = build_sections(paragraphs, parse_clauses=not section_only)
    sections = hoist_scope(
        sections,
        preserve_order=section_only or _is_unnumbered_document(source_name, plain_text),
    )
    number, subject, effective = extract_identity(preamble, plain_text, source_name, category)
    title = render_title(category, number, subject)
    standard_id = make_standard_id(category, number, source_name, used_ids if used_ids is not None else set())
    markdown, meta, scope_ok, total, gaps, ref_count, complex_from_clauses = render_markdown(
        standard_id=standard_id,
        standard_number=number,
        title=title,
        category=category,
        effective_date=effective,
        source_file=source_name,
        approval_evidence=approval_evidence,
        sections=sections,
    )
    meta["complex_tables"] = bool(meta["complex_tables"] or table_complex)
    return ConvertedDocument(
        markdown=markdown,
        meta=meta,
        standard_id=standard_id,
        standard_title=title,
        category=category,
        has_hadaf_and_damaneh=scope_ok,
        total_clauses=total,
        sequence_gaps=gaps,
        cross_refs_count=ref_count,
        complex_tables=table_complex or complex_from_clauses or bool(meta["complex_tables"]),
        approval_evidence=approval_evidence,
    )


def convert_docx(
    path: Path,
    *,
    source_name: str,
    category: str,
    approval_evidence: str,
    plain_text: str | None = None,
    used_ids: set[str] | None = None,
) -> ConvertedDocument:
    blocks, extracted = load_docx_blocks(path)
    return convert_blocks(
        blocks,
        plain_text=plain_text or extracted,
        source_name=source_name,
        category=category,
        approval_evidence=approval_evidence,
        used_ids=used_ids,
    )
