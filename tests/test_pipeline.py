"""Normalization, reference extraction, approval, conversion, and export tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from docx import Document

from chatbots.audit_standards.preprocess.config import ACCOUNTING, AUDIT, Settings
from chatbots.audit_standards.preprocess.filter_approved import classify_document, detect_category
from chatbots.audit_standards.preprocess.md_converter import SourceLine, build_sections, convert_blocks, convert_docx
from shared.data_sync import sync_ready_datasets
from shared.ragflow_client import RagflowError, markdown_body_for_upload
from chatbots.audit_standards.preprocess.persian_normalizer import digits_to_ascii, normalize
from chatbots.audit_standards.preprocess.ref_extractor import extract_cross_refs, render_cross_ref_tag
from chatbots.audit_standards.preprocess.validator import export_approved, lint_markdown, split_scope_markdown


def test_answer_prose_repairs_split_words_and_the_mi_prefix() -> None:
    from chatbots.audit_standards.preprocess.answer_prose import tidy_answer_prose

    raw = (
        "در متنهایی که در اختیار دارم، نرخ حق بیمه ذکر ن شده است؛ بنابراین نمی‌توان مبلغ را بر پایه ۳۰۰ میلیون تومان حساب کرد.\n"
        "آنچه از این متن‌ها برمیآید:\n"
        "کار میکند. دریافت میشود. تن‌ها حکم صریح مربوط به بیمهشدگانی است که دریافت میکنند "
        "و حق بیم‌های که تعلق میگیرد.\n"
        "«بند ۴ از قانون تأمین اجتماعی (مصوب)»"
    )
    cleaned = tidy_answer_prose(raw)
    assert "ذکر نشده است" in cleaned
    assert "نمی‌توان" in cleaned
    assert "۳۰۰ میلیون" in cleaned
    assert "متن‌هایی" in cleaned
    assert "متن‌ها برمی‌آید" in cleaned
    assert "کار می‌کند" in cleaned
    assert "دریافت می‌شود" in cleaned
    assert "تنها حکم" in cleaned
    assert "بیمه‌شدگانی" in cleaned
    assert "دریافت می‌کنند" in cleaned
    assert "حق بیمه‌ای که" in cleaned
    assert "تعلق می‌گیرد" in cleaned
    assert "«بند ۴ از قانون تأمین اجتماعی (مصوب)»" in cleaned
    assert "تن\u200cها حکم" not in cleaned
    assert "ن شده" not in cleaned
    assert tidy_answer_prose("سرمایه در گردش و میوه و میدان و تنهایی و بیمه این طرح") == (
        "سرمایه در گردش و میوه و میدان و تنهایی و بیمه این طرح"
    )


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


def test_application_paragraphs_are_cited_as_teh_not_band() -> None:
    labels = extract_cross_refs("رک: بند ت-236 و بندهای ت‌ـ‌14 تا ت‌ـ‌17 و ت۱.")
    assert labels[:5] == ["ت ۲۳۶", "ت ۱۴", "ت ۱۵", "ت ۱۶", "ت ۱۷"]
    assert "بند ب۱۷" in extract_cross_refs("بند ب۱۷")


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


def test_spaced_clause_and_cited_gap() -> None:
    recovered = [
        "استاندارد حسابرسی 610",
        "استفاده از کار حسابرسان داخلی",
        "هدف",
        "14. این بند آغاز توالی است تا شماره های بعدی به عنوان بند شناخته شوند.",
        "21. حسابرس مستقل گزارشهای واحد حسابرسی داخلی را مطالعه می‌کند.",
        "22\tحسابرس مستقل باید روشهای کافی را اجرا کند تا کفایت کار را برای مقاصد حسابرسی تعیین کند.",
        "23. ماهیت و میزان روشهای حسابرس مستقل باید متناسب با ارزیابی وی باشد.",
    ]
    converted = convert_blocks(
        [("p", line) for line in recovered],
        plain_text="\n".join(recovered),
        source_name="Auditoria/610.docx",
        category=AUDIT,
        approval_evidence="explicit_mosavab",
    )
    assert converted.markdown.index("### بند ۲۱") < converted.markdown.index("### بند ۲۲") < converted.markdown.index("### بند ۲۳")

    cited = [
        "استاندارد حسابداری 41",
        "افشای منافع",
        "هدف",
        "14. این بند آغاز توالی است تا شماره های بعدی به عنوان بند شناخته شوند.",
        "19. الزام این بند طبق بند 20 اجرا می‌شود و متن آن برای تشخیص بند کافی است.",
        "21. بند بعدی بدون متن بند بیست نوشته شده است و فقط ادامه استاندارد است.",
    ]
    converted = convert_blocks(
        [("p", line) for line in cited],
        plain_text="\n".join(cited),
        source_name="accounting standard/41.docx",
        category=ACCOUNTING,
        approval_evidence="explicit_mosavab",
    )
    assert "cited:20" in converted.sequence_gaps.split(",")
    assert "15" in converted.sequence_gaps.split(",")
    omitted = [
        "استاندارد حسابداری 41",
        "افشای منافع",
        "هدف",
        "14. این بند آغاز توالی است تا شماره های بعدی به عنوان بند شناخته شوند.",
        "19. این بند به شماره حذف شده ارجاع نمی‌دهد و فقط الزام خودش را بیان می‌کند.",
        "21. بند بعدی هم شماره بیست را نام نمی‌برد و ادامه متن استاندارد است.",
    ]
    converted = convert_blocks(
        [("p", line) for line in omitted],
        plain_text="\n".join(omitted),
        source_name="accounting standard/41b.docx",
        category=ACCOUNTING,
        approval_evidence="explicit_mosavab",
    )
    assert "20" in converted.sequence_gaps.split(",")
    assert "cited:20" not in converted.sequence_gaps.split(",")


def test_clause_number_inside_a_table_becomes_a_band(tmp_path: Path) -> None:
    path = tmp_path / "table-clause.docx"
    document = Document()
    document.add_paragraph("استاندارد حسابرسی 315")
    document.add_paragraph("تشخیص ریسک")
    document.add_paragraph("هدف")
    document.add_paragraph("14. این بند آغاز توالی است تا شماره های بعدی به عنوان بند شناخته شوند.")
    document.add_paragraph("20. حسابرس رویه‌های حسابداری را ارزیابی می‌کند و به بند 21 ارجاع می‌دهد.")
    table = document.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "21. حسابرس باید از محیط کنترلی شناخت به دست آورد."
    table.rows[0].cells[1].text = "21. حسابرس باید از محیط کنترلی شناخت به دست آورد."
    table.rows[1].cells[0].text = "الف. شناخت مجموعه کنترل‌ها."
    table.rows[1].cells[1].text = "ب. ارزیابی فرهنگ واحد تجاری."
    document.add_paragraph("23. بند بعدی آثار وضعیت را بر ارزیابی حسابرس مورد توجه قرار می‌دهد.")
    document.save(path)
    from chatbots.audit_standards.preprocess.md_converter import convert_docx

    converted = convert_docx(
        path,
        source_name="Auditoria/315.docx",
        category=AUDIT,
        approval_evidence="explicit_mosavab",
    )
    assert "### بند ۲۱" in converted.markdown
    assert "شناخت مجموعه کنترل‌ها" in converted.markdown
    assert "### بند ۲۲" not in converted.markdown
    assert "22" in converted.sequence_gaps.split(",")


def test_a_standard_without_band_headings_is_valid() -> None:
    text = """---
standard_id: aud-706
standard_number: '706'
category: استانداردهای حسابرسی
approval_status: مصوب
effective_date: ''
---

# استاندارد حسابرسی شماره ۷۰۶ (مصوب)

## هدف و دامنه کاربرد

**دامنه کاربرد**

این استاندارد مربوط به اطلاع‌رسانی بیشتر در گزارش حسابرس است.
"""
    lint = lint_markdown(text)
    assert lint.ok
    assert lint.clause_count == 0
    assert not any("بند" in error for error in lint.errors)


def test_definition_application_items_stay_out_of_band() -> None:
    paragraphs = [
        "استاندارد حسابرسی 315",
        "تشخیص و ارزیابی خطر",
        "تعاریف",
        "4. در استانداردهای حسابرسی، اصطلاحات زیر با معانی مشخص به کار رفته است.",
        "الزامات",
        "5. حسابرس باید روشهای ارزیابی خطر را اجرا کند. (رک: بندهای ت-1 تا ت-2)",
        "توضیحات کاربردی",
        "تعاریف (رک: بند 4)",
        "ادعاها (رک: بند 4)",
        "ت‌ـ‌1. هدف از دسته‌بندی ادعاها، توجه به انواع تحریف است.",
        "ت‌ـ‌2. کنترل‌ها در اجزای سیستم کنترل‌های داخلی تعبیه می‌شوند.",
        "ت. این مورد یک جزء فهرست است و بند یا توضیح کاربردی نیست.",
    ]
    converted = convert_blocks(
        [("p", line) for line in paragraphs],
        plain_text="\n".join(paragraphs),
        source_name="Auditoria/315.docx",
        category=AUDIT,
        approval_evidence="explicit_mosavab",
    )
    assert converted.markdown.index("### بند ۴") < converted.markdown.index("### بند ۵")
    assert converted.markdown.index("### بند ۵") < converted.markdown.index("### ت ۱")
    application = converted.markdown.split("### ت ۱", 1)[1]
    assert "### بند" not in application
    assert "## تعاریف (رک: بند 4)" in converted.markdown
    definition_part = converted.markdown.split("## تعاریف (رک: بند 4)", 1)[1].split("\n## ", 1)[0]
    assert "### بند" not in definition_part
    assert "### ت ۱" in converted.markdown
    assert "### ت ۲" in converted.markdown
    assert "جزء فهرست" in converted.markdown.split("### ت ۲", 1)[1]
    assert "> **ارجاعات درون‌متنی:** [ت ۱]، [ت ۲]" in converted.markdown
    assert "out-of-order" not in converted.sequence_gaps
    scope = lint_markdown(converted.markdown)
    exported = scope  # lint only; dataset split is checked below
    assert exported.clause_count == 2
    from chatbots.audit_standards.preprocess.validator import split_scope_markdown

    stage_one = split_scope_markdown(converted.markdown)
    assert "### بند ۴" in stage_one
    assert "### ت ۱" not in stage_one


def test_moqaddame_stays_before_damaneh_and_is_routing_material() -> None:
    paragraphs = [
        "استاندارد حسابداری 13",
        "حسابداری مخارج تأمین مالی",
        "فهرست مندرجات",
        "مقدمـه 1",
        "دامنه کاربرد 3 - 2",
        "مقدمـه",
        "1. هدف این استاندارد، تجویز نحوه عمل حسابداری مخارج تأمین مالی است.",
        "دامنه کاربرد",
        "2. این استاندارد باید برای حسابداری مخارج تأمین مالی بکار گرفته شود.",
        "3. مخارج حقوق صاحبان سرمایه در این استاندارد مطرح نمی شود.",
        "تعاریف",
        "4. اصطلاحات ذیل در این استاندارد با معانی مشخص زیر به کار رفته است.",
    ]
    converted = convert_blocks(
        [("p", line) for line in paragraphs],
        plain_text="\n".join(paragraphs),
        source_name="accounting standard/13.docx",
        category=ACCOUNTING,
        approval_evidence="numbered_standard",
    )
    scope = converted.markdown.split("## تعاریف", 1)[0]
    assert scope.index("## مقدمه") < scope.index("### بند ۱") < scope.index("## دامنه کاربرد") < scope.index("### بند ۲")
    assert scope.index("### بند ۲") < scope.index("### بند ۳")
    assert "out-of-order" not in converted.sequence_gaps
    assert converted.has_hadaf_and_damaneh
    assert "حسابداری مخارج تأمین مالی" in converted.standard_title
    lint = lint_markdown(converted.markdown)
    assert lint.has_hadaf_and_damaneh
    assert not any("opening section" in warning for warning in lint.warnings)


def test_audit_kolliat_and_damaneh_count_as_routing_sections() -> None:
    paragraphs = [
        "استاندارد حسابرسی 1",
        "کنترل کیفیت",
        "کلیات",
        "1. هدف این استاندارد، ارائه استانداردها درباره مسئولیتهای مؤسسه است.",
        "2. این بخش از استانداردها به همه مؤسسات مربوط می شود.",
        "تعاریف",
        "6. معانی برخی اصطلاحات به شرح زیر است.",
    ]
    converted = convert_blocks(
        [("p", line) for line in paragraphs],
        plain_text="\n".join(paragraphs),
        source_name="Auditoria/استاندارد 1.docx",
        category=AUDIT,
        approval_evidence="numbered_standard",
    )
    assert "## کلیات" in converted.markdown
    assert converted.markdown.index("## کلیات") < converted.markdown.index("### بند ۱")
    assert converted.markdown.index("### بند ۱") < converted.markdown.index("## تعاریف")
    assert converted.has_hadaf_and_damaneh
    lint = lint_markdown(converted.markdown)
    assert lint.has_hadaf_and_damaneh
    assert not any("opening section" in warning for warning in lint.warnings)

    scoped = [
        "استاندارد حسابرسی 550",
        "اشخاص وابسته",
        "کلیات",
        "دامنه کاربرد",
        "1. در این استاندارد، مسئولیت حسابرس در زمینه اشخاص وابسته مطرح شده است.",
        "ماهیت روابط و معاملات با اشخاص وابسته",
        "2. بسیاری از معاملات با اشخاص وابسته در روال عادی عملیات انجام می شود.",
        "تعاریف",
        "9. در استانداردهای حسابرسی، اصطلاحات زیر با معانی مشخص شده به کار رفته است.",
    ]
    converted = convert_blocks(
        [("p", line) for line in scoped],
        plain_text="\n".join(scoped),
        source_name="Auditoria/550.docx",
        category=AUDIT,
        approval_evidence="explicit_mosavab",
    )
    opening = converted.markdown.split("## ماهیت", 1)[0]
    assert "## دامنه کاربرد" in opening
    assert opening.index("## دامنه کاربرد") < opening.index("### بند ۱")
    assert "### بند ۱" in opening
    assert "### بند ۲" not in opening
    assert converted.has_hadaf_and_damaneh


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
    assert converted.markdown.index("## هدف") < converted.markdown.index("## دامنه کاربرد") < converted.markdown.index("## تعاریف")
    assert converted.markdown.index("## هدف") < converted.markdown.index("### بند ۱") < converted.markdown.index("## دامنه کاربرد")
    assert "### بند ۱" in converted.markdown
    assert "### بند ۲" in converted.markdown
    assert "### بند ۸" in converted.markdown
    assert "فهرست مندرجات" not in converted.markdown.split("## هدف", 1)[1]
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
    from chatbots.audit_standards.preprocess.md_converter import convert_docx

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


def test_damaneh_alone_is_enough_for_retrieval(tmp_path: Path) -> None:
    document = Document()
    document.add_paragraph("استاندارد حسابداری 10")
    document.add_paragraph("حسابداری کمکهای بلاعوض دولت")
    document.add_paragraph("(مصوب 1380)")
    document.add_paragraph("دامنه کاربرد")
    document.add_paragraph("1. این استاندارد باید برای حسابداری کمکهای بلاعوض دولت بکار گرفته شود.")
    document.add_paragraph("2. الزامات این استاندارد می‌تواند به عنوان بهترین الگوی عمل مورد استفاده قرار گیرد.")
    document.add_paragraph("تعاریف")
    document.add_paragraph("3. اصطلاحات ذیل در این استاندارد با معانی مشخص زیر بکار رفته است.")
    document.add_paragraph("شناخت")
    document.add_paragraph("4. کمک بلاعوض دولت در صورت تحقق معیارها شناسایی می‌شود.")
    path = tmp_path / "10.docx"
    document.save(path)
    converted = convert_docx(
        path,
        source_name="accounting standard/10.docx",
        category=ACCOUNTING,
        approval_evidence="explicit_mosavab",
    )
    assert converted.has_hadaf_and_damaneh
    assert lint_markdown(converted.markdown).warnings == []
    scope = split_scope_markdown(converted.markdown)
    assert scope.index("## دامنه کاربرد") < scope.index("### بند ۱") < scope.index("### بند ۲")
    assert "### بند ۴" not in scope
    assert "## تعاریف" in scope


def test_upload_strips_yaml_frontmatter_from_markdown_body() -> None:
    text = (
        "---\n"
        "standard_id: acc-10\n"
        "dataset_role: scope\n"
        "---\n"
        "\n"
        "# استاندارد حسابداری شماره ۱۰\n"
        "\n"
        "## دامنه کاربرد\n"
    )
    body = markdown_body_for_upload(text)
    assert body.startswith("# استاندارد حسابداری شماره ۱۰")
    assert "standard_id" not in body
    assert "dataset_role" not in body
    assert markdown_body_for_upload("# already clean\n") == "# already clean\n"


def test_sync_can_be_limited_to_three_standards(tmp_path: Path, monkeypatch) -> None:
    settings = Settings(root=tmp_path)
    settings.ensure_dirs()
    for standard_id in ("acc-5", "acc-10", "acc-24", "acc-41"):
        (settings.dataset_a_dir / f"{standard_id}.md").write_text("# t\n", encoding="utf-8")
        (settings.dataset_b_dir / f"{standard_id}.md").write_text("# t\n", encoding="utf-8")
    monkeypatch.delenv("RAGFLOW_PIPELINE_ID_FULL", raising=False)
    plan = sync_ready_datasets(settings, dry_run=True, only={"acc-5", "acc-10", "acc-24"})
    assert "limited to acc-10, acc-24, acc-5" in plan
    assert "scope dataset audit-standards-scope: 3 files" in plan
    assert "full dataset audit-standards-full: 3 files" in plan


def test_dataset_b_is_not_created_without_the_graph_pipeline(tmp_path: Path, monkeypatch) -> None:
    settings = Settings(root=tmp_path)
    settings.ensure_dirs()
    (settings.dataset_b_dir / "acc-1.md").write_text("# استاندارد\n", encoding="utf-8")
    monkeypatch.delenv("RAGFLOW_PIPELINE_ID_FULL", raising=False)
    monkeypatch.setenv("RAGFLOW_API_KEY", "token")
    plan = sync_ready_datasets(settings, dry_run=True)
    assert any("Graph" in line for line in plan)
    with pytest.raises(RagflowError, match="Graph"):
        sync_ready_datasets(settings, dry_run=False)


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
    assert "## هدف" in scope
    assert "## دامنه کاربرد" in scope
    assert scope.index("### بند ۱") < scope.index("## دامنه کاربرد") < scope.index("### بند ۵")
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
    raw = tmp_path / "data" / "audit-standards" / "01_raw_docs" / "Auditoria"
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
    quarantined = list((tmp_path / "data" / "audit-standards" / "02_quarantine").rglob("*.docx"))
    assert quarantined
    staging = list((tmp_path / "data" / "audit-standards" / "03_staging_md").glob("*.md"))
    assert len(staging) == 1
    text = staging[0].read_text(encoding="utf-8")
    assert "استاندارد حسابرسی" in text
    assert "### بند ۱" in text
    manifest = (tmp_path / "data" / "audit-standards" / "review_manifest.csv").read_text(encoding="utf-8-sig")
    assert "is_approved_standard" in manifest
    assert "نظرات -8.docx" in manifest
    assert AUDIT == "استانداردهای حسابرسی"


def test_frameworks_and_the_audit_preface_are_kept() -> None:
    preface = "مقدمه استانداردهای حسابرسی\n" + ("این استانداردها حاکم بر حسابرسی است. " * 8)
    decision = classify_document("2 مقدمه استانداردهای حسابرسی، سایر خدمات.doc", preface, AUDIT)
    assert decision.is_approved and not decision.move_to_quarantine
    framework = "چارچوب مفهومی گزارشگری مالی (تصویب‌شده ۱۴۰۵). " + ("متن چارچوب. " * 20)
    decision = classify_document("چارچوب.docx", framework, ACCOUNTING)
    assert decision.is_approved and decision.evidence == "conceptual_framework"
    concepts = "مفاهیم نظری گزارشگری مالی بخش عمومی\n" + ("متن بیانیه. " * 20)
    decision = classify_document("1.doc", concepts, "استانداردهای حسابداری بخش عمومی")
    assert decision.is_approved
    comments = classify_document("نظرات -8.docx", "مصوب " + ("متن " * 40), ACCOUNTING)
    assert comments.move_to_quarantine


def test_framework_sections_keep_decimal_paragraphs_out_of_band() -> None:
    _preamble, sections = build_sections(
        [
            "چارچوب مفهومی گزارشگری مالی",
            SourceLine("جایگاه و هدف چارچوب مفهومی", heading=True),
            "ج‌هـ۱.۱. چارچوب مفهومی هدف و مفاهیم گزارشگری مالی با مقاصد عمومی را تعیین می‌کند.",
            SourceLine("فصل ۱- هدف گزارشگری مالی با مقاصد عمومی", heading=True),
            SourceLine("مقدمه", heading=True),
            "۱.۱. هدف گزارشگری مالی با مقاصد عمومی زیربنای چارچوب مفهومی را تشکیل می‌دهد.",
            SourceLine("اطلاعات درباره منابع اقتصادی", heading=True),
            "۱.۱۲. گزارشهای مالی اطلاعاتی درباره وضعیت مالی واحد گزارشگر ارائه می‌کند.",
        ]
    )
    titles = [section.title for section in sections]
    assert titles.index("جایگاه و هدف چارچوب مفهومی") < titles.index("مقدمه")
    assert "اطلاعات درباره منابع اقتصادی" in titles
    assert all(not section.clauses for section in sections)


def test_heading_style_without_band_still_exports(tmp_path: Path) -> None:
    document = Document()
    document.add_paragraph("مفاهیم نظری گزارشگری مالی بخش عمومی")
    document.add_paragraph("واحد گزارشگر")
    intro = document.add_paragraph("مقدمه")
    intro.style = "Heading 1"
    document.add_paragraph("یکی از فرضیات بدیهی حسابداری این است که اطلاعات مالی متعلق به واحد گزارشگر است.")
    reasons = document.add_paragraph("دلایل تعریف واحد گزارشگر")
    reasons.style = "Heading 1"
    document.add_paragraph("هدف این بیانیه ارائه معیارهای لازم برای تشخیص واحدهای بخش عمومی است.")
    path = tmp_path / "1.docx"
    document.save(path)
    converted = convert_docx(
        path,
        source_name="accounting standard pub/1.doc",
        category="استانداردهای حسابداری بخش عمومی",
        approval_evidence="conceptual_framework",
    )
    assert "### بند" not in converted.markdown
    assert converted.markdown.index("## مقدمه") < converted.markdown.index("## دلایل تعریف واحد گزارشگر")
    assert "شماره ۱" not in converted.standard_title
    assert "مفاهیم نظری" in converted.standard_title
    assert lint_markdown(converted.markdown).ok
