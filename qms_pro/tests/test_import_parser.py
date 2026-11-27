# -*- coding: utf-8 -*-
"""Local question extraction: English/Arabic formats, PDFs (selectable + scanned), OCR handling."""
import io
import os

import pytest

from qms.core import ValidationError
from qms.importer import parse_exam_text, extract_pdf, ocr_status, normalize_text

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def test_english_formats():
    text = """Final Exam
Instructions: answer everything.
Q1: What is 2+2? (2 marks)
A) 3
B) 4
C) 5
Question 2 - Which are fruits?
a. apple   b. car   c. pear
(3) Python is compiled to bytecode. (True/False)
4. Fill in: the keyword ____ defines a class.
5. Discuss the benefits of unit testing. [5 marks]
Answer Key
1-B 2-A
"""
    p = parse_exam_text(text)
    assert p["title"] == "Final Exam" and "answer everything" in p["instructions"]
    qs = p["questions"]
    assert [q["number"] for q in qs] == [1, 2, 3, 4, 5]
    assert qs[0]["marks"] == 2 and qs[0]["options"] == ["3", "4", "5"] and qs[0]["type"] == "mcq"
    assert qs[1]["options"] == ["apple", "car", "pear"]                  # inline options
    assert qs[2]["type"] == "tf" and qs[2]["options"] == ["True", "False"]
    assert qs[3]["type"] == "short"
    assert qs[4]["type"] == "essay" and qs[4]["marks"] == 5
    assert qs[0]["source_answer"].startswith("B)")                      # from the answer-key block
    assert any("NOT applied" in f for f in qs[0]["flags"])


def test_arabic_formats():
    text = """امتحان نهائي
تعليمات: أجب عن جميع الأسئلة
س1: ما عاصمة مصر؟ (٢ درجة)
أ) القاهرة
ب) الإسكندرية
ج) أسوان
س٢: الشمس كوكب. (صح أم خطأ)
السؤال الثاني: ضع علامة صح أو خطأ
٣. الماء يغلي عند ١٠٠ درجة مئوية.
٤- اشرح دورة الماء في الطبيعة.
الإجابة: لا توجد
"""
    p = parse_exam_text(text)
    qs = p["questions"]
    assert [q["number"] for q in qs] == [1, 2, 3, 4]
    assert qs[0]["options"] == ["القاهرة", "الإسكندرية", "أسوان"] and qs[0]["marks"] == 2
    assert qs[1]["type"] == "tf" and qs[1]["options"] == ["صح", "خطأ"]
    assert qs[2]["type"] == "tf" and "١٠٠" in qs[2]["text"]             # Arabic digits kept in text
    assert qs[3]["type"] == "essay" and qs[2]["section"].startswith("السؤال الثاني")


def test_nothing_is_silently_dropped_and_ambiguity_flagged():
    text = "Header\n1. First question text?\nA) x\nC) y\n5. Jumped numbering?\nA) a\nB) b\n"
    p = parse_exam_text(text)
    q1, q5 = p["questions"]
    assert "C) y" in q1["text"] or any("y" in o for o in q1["options"]) or "y" in q1["text"]
    assert any("jumps" in f for f in q5["flags"])
    assert q1["confidence"] < 1.0
    p2 = parse_exam_text("no numbered questions here at all\njust text")
    assert p2["questions"] == [] and p2["warnings"]
    p3 = parse_exam_text("1. Only one option?\nA) single\n")
    assert any("Only one option" in f for f in p3["questions"][0]["flags"])


def test_normalization_of_presentation_forms():
    # Arabic presentation forms (often produced by PDFs) become normal letters
    assert normalize_text("ﻣﺮﺣﺒﺎ") == "مرحبا"


def _pdf_with_text(lines, arabic=False):
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    if arabic:
        css = "@font-face {font-family: dv; src: url(DejaVuSans.ttf);} div {font-family: dv; font-size: 13px;}"
        html = "<div dir='rtl'>%s</div>" % "<br>".join(lines)
        page.insert_htmlbox(pymupdf.Rect(40, 40, 560, 800), html, css=css,
                            archive=pymupdf.Archive(os.path.dirname(FONT)))
    else:
        y = 60
        for line in lines:
            page.insert_text((50, y), line, fontsize=11)
            y += 16
    return doc.tobytes()


def test_selectable_english_pdf():
    data = _pdf_with_text(["Midterm", "1. What is 3*3?", "A) 6", "B) 9", "2. Explain recursion. (4 marks)"])
    result = extract_pdf(data, use_ocr=False)
    assert result["pages"][0]["method"] == "text" and not result["warnings"]
    from qms.importer import pages_to_text
    qs = parse_exam_text(pages_to_text(result["pages"]))["questions"]
    assert len(qs) == 2 and qs[0]["options"] == ["6", "9"] and qs[0]["page"] == 1 and qs[1]["marks"] == 4


def test_selectable_arabic_pdf():
    data = _pdf_with_text(["١. ما لون السماء؟", "أ) أزرق", "ب) أحمر"], arabic=True)
    result = extract_pdf(data, use_ocr=False)
    from qms.importer import pages_to_text
    qs = parse_exam_text(pages_to_text(result["pages"]))["questions"]
    assert len(qs) == 1 and qs[0]["options"] == ["أزرق", "أحمر"]


def _visual_order_arabic_pdf(lines):
    """Arabic drawn as pre-shaped visual-order glyphs (how many real-world PDFs are produced)."""
    import arabic_reshaper
    from bidi.algorithm import get_display
    from reportlab.pdfgen import canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    pdfmetrics.registerFont(TTFont("DV", FONT))
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont("DV", 13)
    for i, line in enumerate(lines):
        c.drawRightString(550, 780 - 20 * i, get_display(arabic_reshaper.reshape(line)))
    c.save()
    return buf.getvalue()


def test_visual_order_arabic_pdf_is_reordered():
    data = _visual_order_arabic_pdf(["١. ما لون السماء؟", "أ) أزرق", "ب) أحمر", "٢. الشمس نجم. (صح أم خطأ)"])
    result = extract_pdf(data, use_ocr=False)
    from qms.importer import pages_to_text
    qs = parse_exam_text(pages_to_text(result["pages"]))["questions"]
    assert [q["number"] for q in qs] == [1, 2]
    assert qs[0]["options"] == ["أزرق", "أحمر"] and qs[0]["text"] == "ما لون السماء؟"
    assert qs[1]["type"] == "tf"


def _scanned_pdf(text_lines):
    from PIL import Image, ImageDraw, ImageFont
    import pymupdf
    img = Image.new("RGB", (1700, 900), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, 44) if os.path.exists(FONT) else None
    for i, line in enumerate(text_lines):
        draw.text((80, 80 + i * 90), line, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    doc = pymupdf.open()
    page = doc.new_page(width=850, height=450)
    page.insert_image(page.rect, stream=buf.getvalue())
    return doc.tobytes()


def test_scanned_pdf_without_ocr_is_reported_not_skipped():
    data = _scanned_pdf(["1. What is the capital of Italy?", "A) Rome", "B) Madrid"])
    result = extract_pdf(data, use_ocr=False)
    assert result["warnings"] and "no selectable text" in result["warnings"][0]


@pytest.mark.skipif(not ocr_status()["available"], reason="Tesseract OCR is not installed")
def test_scanned_pdf_with_local_ocr():
    data = _scanned_pdf(["1. What is the capital of Italy?", "A) Rome", "B) Madrid"])
    result = extract_pdf(data, use_ocr=True)
    assert result["ocr_used"] and result["pages"][0]["method"] == "ocr"
    from qms.importer import pages_to_text
    qs = parse_exam_text(pages_to_text(result["pages"]))["questions"]
    assert len(qs) == 1 and "Italy" in qs[0]["text"] and len(qs[0]["options"]) == 2


def test_pdf_validation(world):
    with pytest.raises(ValidationError):
        extract_pdf(b"not a pdf at all")
    with pytest.raises(ValidationError):
        world.svc.imports.analyze_pdf(world.dra, world.ca, "exam.exe", b"%PDF-1.4")
    data = _pdf_with_text(["1. Question one?", "A) yes", "B) no"])
    batch = world.svc.imports.analyze_pdf(world.dra, world.ca, "quiz.pdf", data)
    b = world.svc.imports.batch(world.dra, batch)
    assert b["page_count"] == 1 and len(b["questions"]) == 1 and os.path.exists(b["stored_path"])
