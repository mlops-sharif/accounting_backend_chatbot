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

from audit_prep.config import (
    APPROVED_STATUS,
    CATEGORY_KIND,
    CATEGORY_PREFIX,
    SCOPE_HEADING,
    ClauseRecord,
    GraphEdge,
)
from audit_prep.persian_normalizer import canonical_heading, digits_to_ascii, digits_to_persian, normalize
from audit_prep.ref_extractor import LETTER_TOKEN, extract_cross_refs, render_cross_ref_tag

_CLAUSE_LETTER = LETTER_TOKEN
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
_YEAR = re.compile(r"(?:مصوب|لازم[\s\u200c-]*الاجرا|تاریخ\s+اجرا)\s*[:：]?\s*(\d{4})")
_YEAR_IN_PAREN = re.compile(r"مصوب\s*(\d{4})")
_COMPLEX_COLUMNS = 6
_COMPLEX_ROWS = 30
_MAX_CLAUSE_JUMP = 15

KNOWN_HEADINGS = {
    "هدف",
    "دامنه کاربرد",
    "هدف و دامنه کاربرد",
    "دستیابی به هدف",
    "تعاریف",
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

    @property
    def label(self) -> str:
        return _clause_heading(self.number, self.letter).removeprefix("### ")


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
            blocks.append(("p", paragraph.text))
            if paragraph.text.strip():
                plain_parts.append(paragraph.text)
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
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


def table_to_markdown(table: Table) -> tuple[str, bool]:
    rows: list[list[str]] = []
    complex_table = False
    for row in table.rows:
        cells = [normalize(cell.text).replace("\n", " ").replace("|", "\\|").strip() for cell in row.cells]
        if len(cells) > _COMPLEX_COLUMNS:
            complex_table = True
        rows.append(cells)
    if len(rows) > _COMPLEX_ROWS:
        complex_table = True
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


def parse_clause_line(text: str) -> tuple[int, str | None, str] | None:
    match = _CLAUSE_LINE.match(_ascii_line(text))
    if not match:
        return None
    number = int(match.group("num"))
    if number < 1 or number > 500:
        return None
    rest = normalize(match.group("rest") or "")
    if re.fullmatch(r"\d{1,4}", digits_to_ascii(rest).strip()):
        return None
    if _TOC_RANGE.match(rest):
        return None
    letter = match.group("letter")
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
    if canon in KNOWN_HEADINGS or canon.startswith("پیوست"):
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
    if re.search(r"\d", digits_to_ascii(canon)):
        return False
    if next_text is None:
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


def drop_toc(lines: list[str]) -> list[str]:
    kept: list[str] = []
    in_toc = False
    seen_standard = False
    index = 0
    while index < len(lines):
        line = lines[index]
        if _TOC_HEADER.search(canonical_heading(line).replace(" ", "")) or _TOC_HEADER.search(canonical_heading(line)):
            in_toc = True
            index += 1
            continue
        if in_toc:
            nxt = lines[index + 1] if index + 1 < len(lines) else ""
            if _is_known_heading(line) and parse_clause_line(nxt):
                in_toc = False
                continue
            parsed = parse_clause_line(line)
            if parsed and parsed[0] <= 3 and len(parsed[2]) > 25:
                in_toc = False
                continue
            if _is_cover_line(line, seen_standard):
                kept.append(line)
                if _STANDARD_LINE.search(digits_to_ascii(canonical_heading(line))):
                    seen_standard = True
            index += 1
            continue
        if _TOC_RANGE.fullmatch(_ascii_line(line).strip()):
            index += 1
            continue
        if _STANDARD_LINE.search(digits_to_ascii(canonical_heading(line))):
            seen_standard = True
        kept.append(line)
        index += 1
    return kept


def _clause_heading(number: int, letter: str | None) -> str:
    digits = digits_to_persian(str(number))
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


def build_sections(paragraphs: list[str]) -> tuple[list[str], list[SectionDraft]]:
    lines = _dedupe_consecutive([normalize(line) for line in paragraphs if normalize(line)])
    lines = drop_toc(lines)
    preamble: list[str] = []
    sections: list[SectionDraft] = []
    current: SectionDraft | None = None
    clause: ClauseDraft | None = None
    last_number = 0
    index = 0
    while index < len(lines):
        line = lines[index]
        nxt = lines[index + 1] if index + 1 < len(lines) else None
        parsed = parse_clause_line(line)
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
        if (_is_known_heading(line) or _is_loose_heading(line, last_number, nxt)) and not parsed:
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
    return preamble, sections


def hoist_scope(sections: list[SectionDraft]) -> list[SectionDraft]:
    """Put هدف و دامنه کاربرد first.

    هدف and دامنه کاربرد are merged even when a short bridge section such as
    دستیابی به هدف sits between them. Later sections stay in document order.
    """

    def title_of(section: SectionDraft) -> str:
        return canonical_heading(section.title)

    def in_scope(name: str) -> bool:
        return name in _SCOPE_TITLES or name in _SCOPE_BRIDGE or name.startswith("هدف") or name.startswith("دامنه")

    start: int | None = None
    end: int | None = None
    for index, section in enumerate(sections[:8]):
        name = title_of(section)
        if not in_scope(name):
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
    selected = sections[start : end + 1]
    merged = SectionDraft(title=SCOPE_HEADING)
    for section in selected:
        label = title_of(section)
        if label and label != SCOPE_HEADING:
            merged.intro.append(f"**{label}**")
        merged.intro.extend(section.intro)
        merged.clauses.extend(section.clauses)
    selected_ids = set(range(start, end + 1))
    remaining = [section for index, section in enumerate(sections) if index not in selected_ids]
    return [merged, *remaining]


def _body_has_scope(section: SectionDraft) -> bool:
    chunks = list(section.intro)
    for clause in section.clauses:
        chunks.extend(clause.paragraphs)
    text = normalize("\n".join(chunks))
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    return "هدف" in text and "دامنه" in text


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
        r"(?:هدف|دامنه کاربرد|تعاریف|کلیات|تاریخ اجرا|مبانی نظری|ارائه منصفانه|اهمیت|راهبری|راهبرد)\s*\d{1,3}",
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
    if not number:
        number = _number_from_filename(filename)
    if not number:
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
    else:
        base = subject if subject.startswith("استاندارد") or subject.startswith("آیین") or subject.startswith("فرآیند") else f"{kind} {subject}"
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
    lines = [_clause_heading(clause.number, clause.letter), ""]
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
    scope_ok = False
    for section in sections:
        heading = section.title or "متن"
        lines.extend([f"## {heading}", ""])
        for paragraph in section.intro:
            lines.append(paragraph)
            lines.append("")
        if heading == SCOPE_HEADING and _body_has_scope(section):
            scope_ok = True
        for clause in section.clauses:
            numbers.append(clause.number)
            rendered, refs = _render_clause(clause)
            lines.extend(rendered)
            records.append(ClauseRecord(clause_id=clause.label, cross_refs=refs))
            for ref in refs:
                edges.append(GraphEdge(source=clause.label, target=ref))
            complex_tables = complex_tables or clause.complex_table
    gaps = sequence_gaps(numbers)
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
    preamble, sections = build_sections(paragraphs)
    sections = hoist_scope(sections)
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
