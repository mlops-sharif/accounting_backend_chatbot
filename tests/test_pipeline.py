"""Normalization, reference extraction, approval, conversion, and export tests."""

from __future__ import annotations

from pathlib import Path

from docx import Document

from audit_prep.config import ACCOUNTING, AUDIT, Settings
from audit_prep.filter_approved import classify_document, detect_category
from audit_prep.md_converter import convert_blocks
from audit_prep.persian_normalizer import digits_to_ascii, normalize
from audit_prep.ref_extractor import extract_cross_refs, render_cross_ref_tag
from audit_prep.validator import export_approved, lint_markdown


def test_normalizer_maps_arabic_letters_digits_and_zwnj() -> None:
    cleaned = normalize("كيان  ي  ١٢٣  مي\u200c\u200c شود")
    assert cleaned == "کیان ی ۱۲۳ می‌شود"
    assert digits_to_ascii(cleaned) == "کیان ی 123 می‌شود"


def test_cross_reference_range_letter_and_exception() -> None:
    text = "طبق بند ۱۴ و بندهای ۱۵ الی ۱۸، به استثنای بند ۲۸ و بند ۱۰-الف و بند ب۱۷."
    labels = extract_cross_refs(text)
    assert labels[:5] == ["بند ۱۴", "بند ۱۵", "بند ۱۶", "بند ۱۷", "بند ۱۸"]
    assert "بند ۲۸" in labels
    assert "بند ۱۰ (الف)" in labels
    assert "بند ب۱۷" in labels
    assert render_cross_ref_tag(["بند ۱۴", "بند ۱۵"]) == "> **ارجاعات درون‌متنی:** [بند ۱۴]، [بند ۱۵]"


def test_pair_is_not_expanded_as_a_range() -> None:
    assert extract_cross_refs("بندهای ۸ و ۱۰") == ["بند ۸", "بند ۱۰"]


def test_draft_and_comments_are_rejected_but_historical_supersession_is_not() -> None:
    draft = classify_document("استاندارد 12.docx", "پیش‌نویس استاندارد حسابداری شماره ۱۲ برای اظهارنظر", ACCOUNTING)
    assert draft.status == "draft" and draft.move_to_quarantine
    comments = classify_document("نظرات -8.docx", "مصوب " + ("متن " * 40), ACCOUNTING)
    assert comments.status == "non_standard"
    body = "استاندارد حسابداری شماره ۴۱\n(مصوب ۱۳۹۸)\n" + ("بند اجرایی. " * 80) + "استاندارد قبلی ملغی شده است."
    approved = classify_document("41.docx", body, ACCOUNTING)
    assert approved.is_approved
    assert approved.evidence == "explicit_mosavab"


def test_category_detects_public_sector_from_the_title() -> None:
    text = "استاندارد حسابداری بخش عمومی شماره ۱۹\nصورت جریان‌های نقدی\n(مصوب ۱۳۹۸)"
    assert detect_category(text, "accounting standard pub") == "استانداردهای حسابداری بخش عمومی"


def _sample_blocks() -> list[tuple[str, object]]:
    paragraphs = [
        "استاندارد حسابداری 41",
        "افشای منافع در واحدهای تجاری دیگر",
        "(مصوب 1398)",
        "فهرست مندرجات",
        "هدف",
        "4-1",
        "دامنه کاربرد",
        "7-5",
        "تعاریف",
        "12-8",
        "هدف",
        "1.هدف این استاندارد، الزام واحد تجاری است. طبق بند 4 عمل شود.",
        "2.برای دستیابی به هدف مندرج در بند 1، موارد زیر افشا می‌شود:",
        "الف.ماهیت منافع.",
        "1.ماهیت منافع آن در واحد تجاری دیگر (بندهای 8 تا 10).",
        "3.چنانچه افشا کافی نباشد، اطلاعات اضافی افشا می‌شود.",
        "4.واحد تجاری سطح جزئیات را تعیین می‌کند.",
        "دامنه کاربرد",
        "5.این استاندارد باید توسط واحد تجاری بکار گرفته شود.",
        "6.به استثنای بند 4، الزامات ادامه دارد.",
        "تعاریف",
        "8.اصطلاحات این استاندارد به شرح زیر است:",
    ]
    return [("p", line) for line in paragraphs]


def test_converter_builds_scope_clauses_and_reference_tags() -> None:
    plain = "\n".join(text for _kind, text in _sample_blocks())
    converted = convert_blocks(
        _sample_blocks(),
        plain_text=plain,
        source_name="accounting standard/41.docx",
        category=ACCOUNTING,
        approval_evidence="explicit_mosavab",
    )
    assert converted.markdown.startswith("---\n")
    assert "# استاندارد حسابداری شماره ۴۱ افشای منافع در واحدهای تجاری دیگر (مصوب)" in converted.markdown
    assert converted.markdown.index("## هدف و دامنه کاربرد") < converted.markdown.index("## تعاریف")
    assert "### بند ۱" in converted.markdown
    assert "### بند ۲" in converted.markdown
    assert "### بند ۸" in converted.markdown
    assert "فهرست مندرجات" not in converted.markdown.split("## هدف و دامنه کاربرد", 1)[1]
    assert "> **ارجاعات درون‌متنی:** [بند ۴]" in converted.markdown
    assert "[بند ۸]، [بند ۹]، [بند ۱۰]" in converted.markdown
    assert "ماهیت منافع آن در واحد تجاری دیگر" in converted.markdown
    assert converted.has_hadaf_and_damaneh
    assert converted.total_clauses == 7
    assert converted.sequence_gaps == "7"
    assert converted.meta["approval_status"] == "مصوب"
    assert converted.meta["effective_date"] == "1398"
    assert any(edge["relation"] == "REFERENCES_CLAUSE" for edge in converted.meta["edges"])


def test_docx_roundtrip_and_complex_table(tmp_path: Path) -> None:
    path = tmp_path / "sample.docx"
    document = Document()
    document.add_paragraph("استاندارد حسابداری 2")
    document.add_paragraph("صورت جریان وجوه نقد")
    document.add_paragraph("(مصوب 1398)")
    document.add_paragraph("هدف")
    document.add_paragraph("1.هدف این استاندارد ارائه اطلاعات است.")
    document.add_paragraph("دامنه کاربرد")
    document.add_paragraph("2.این استاندارد باید برای صورت جریان وجوه نقد بکار رود.")
    table = document.add_table(rows=2, cols=8)
    table.rows[0].cells[0].text = "سربرگ"
    table.rows[1].cells[0].text = "مقدار"
    document.save(path)
    from audit_prep.md_converter import convert_docx

    converted = convert_docx(
        path,
        source_name="accounting standard/2.docx",
        category=ACCOUNTING,
        approval_evidence="explicit_mosavab",
    )
    assert "### بند ۱" in converted.markdown
    assert "### بند ۲" in converted.markdown
    assert converted.complex_tables
    assert "| سربرگ |" in converted.markdown


def test_export_splits_scope_and_rejects_broken_files(tmp_path: Path) -> None:
    root = tmp_path
    settings = Settings(root=root)
    settings.ensure_dirs()
    plain = "\n".join(text for _kind, text in _sample_blocks())
    converted = convert_blocks(
        _sample_blocks(),
        plain_text=plain,
        source_name="41.docx",
        category=ACCOUNTING,
        approval_evidence="explicit_mosavab",
    )
    (settings.staging_dir / "acc-41.md").write_text(converted.markdown, encoding="utf-8")
    (settings.staging_dir / "broken.md").write_text("# فقط عنوان\n\nمتن بدون بند.\n", encoding="utf-8")
    rows, failures = export_approved(settings)
    assert failures == 1
    scope = (settings.dataset_a_dir / "acc-41.md").read_text(encoding="utf-8")
    full = (settings.dataset_b_dir / "acc-41.md").read_text(encoding="utf-8")
    meta = (settings.dataset_b_dir / "acc-41.meta.json").read_text(encoding="utf-8")
    assert "## هدف و دامنه کاربرد" in scope
    assert "## تعاریف" in scope
    assert "### بند ۵" in scope
    assert "### بند ۸" in scope
    assert "تاریخ اجرا" not in scope
    assert "### بند ۶" in full
    assert "REFERENCES_CLAUSE" in meta
    assert any(row.review_status == "invalid" for row in rows)
    lint = lint_markdown(converted.markdown)
    assert lint.ok


def test_cli_convert_quarantines_non_standard(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AUDIT_PREP_ROOT", str(tmp_path))
    raw = tmp_path / "data" / "01_raw_docs" / "Auditoria"
    raw.mkdir(parents=True)
    notes = raw / "نظرات -8.docx"
    document = Document()
    document.add_paragraph("نظرات دریافت‌شده درباره پیش‌نویس که مصوب نیست و فقط یادداشت است.")
    document.save(notes)
    standard = raw / "استاندارد 200.docx"
    document = Document()
    document.add_paragraph("استاندارد حسابرسی 200")
    document.add_paragraph("اهداف کلی حسابرس مستقل")
    document.add_paragraph("(مصوب 1398)")
    document.add_paragraph("هدف")
    document.add_paragraph("1.هدف این استاندارد تعیین اهداف کلی حسابرس است.")
    document.add_paragraph("دامنه کاربرد")
    document.add_paragraph("2.این استاندارد برای حسابرسی صورتهای مالی کاربرد دارد و به بند 1 ارجاع می‌دهد.")
    document.save(standard)
    from typer.testing import CliRunner

    from audit_prep.cli import app

    result = CliRunner().invoke(app, ["convert"])
    assert result.exit_code == 0, result.output
    assert not notes.exists()
    quarantined = list((tmp_path / "data" / "02_quarantine").rglob("*.docx"))
    assert quarantined
    staging = list((tmp_path / "data" / "03_staging_md").glob("*.md"))
    assert len(staging) == 1
    text = staging[0].read_text(encoding="utf-8")
    assert "استاندارد حسابرسی" in text
    assert "### بند ۱" in text
    manifest = (tmp_path / "data" / "review_manifest.csv").read_text(encoding="utf-8-sig")
    assert "is_approved_standard" in manifest
    assert "نظرات -8.docx" in manifest
    assert AUDIT == "استانداردهای حسابرسی"
