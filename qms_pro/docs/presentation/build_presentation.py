# -*- coding: utf-8 -*-
"""Build QMS_PRO_2.0_Presentation.pptx (python-pptx) - English and Arabic slides with bilingual notes.

    python build_presentation.py

Diagrams are drawn by diagrams.py with matplotlib at 300 dpi and embedded as images, so
shapes and arrows can never shift in PowerPoint.

Arabic text on the slides is native PowerPoint text: it is stored in logical (reading)
order and marked right-to-left (paragraph rtl="1", right alignment, language ar-SA, a
complex-script font), and PowerPoint joins the letters itself. It must NOT be pre-reshaped
with arabic-reshaper/python-bidi: PowerPoint would apply its own bidi algorithm on top
and the text would come out reversed. The reshaping step belongs to renderers that cannot
shape Arabic - diagrams.py decides that automatically for the diagram images.
"""
import os
import sys
import uuid

from lxml import etree
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.oxml.ns import qn

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import diagrams  # noqa: E402

OUT = os.path.join(HERE, "QMS_PRO_2.0_Presentation.pptx")
DIAGRAMS = os.path.join(HERE, "diagrams")

# ---------------------------------------------------------------- palette & type
NAVY, NAVY2, BLUE, VIOLET = "0B1F3A", "15305A", "2563EB", "7C3AED"
CYAN, GREEN, AMBER, RED = "0E7490", "15803D", "B45309", "B91C1C"
INK, MUTED, LINE, PAPER, ICE = "0B1F3A", "5B6475", "D5DCE8", "FFFFFF", "CADCFC"
TINT = {BLUE: "E8F0FE", VIOLET: "F1EAFE", CYAN: "E3F4F7", GREEN: "E7F5EC", AMBER: "FDF1E2", RED: "FDECEC",
        NAVY: "E6EAF2"}
LATIN, ARABIC, MONO = "Calibri", "Arial", "Courier New"
SW, SH = 13.333, 7.5
MARGIN = 0.6


def rgb(h):
    return RGBColor.from_string(h)


# ---------------------------------------------------------------- text helpers
def _rtl_paragraph(p, rtl):
    pPr = p._p.get_or_add_pPr()
    if rtl:
        pPr.set("rtl", "1")
    p.alignment = PP_ALIGN.RIGHT if rtl else p.alignment


def add_run(p, text, size=14, bold=False, color=INK, rtl=False, font=None, italic=False):
    r = p.add_run()
    r.text = text
    f = r.font
    f.size = Pt(size)
    f.bold = bold
    f.italic = italic
    f.color.rgb = rgb(color)
    f.name = font or LATIN
    rPr = r._r.get_or_add_rPr()
    rPr.set("lang", "ar-SA" if rtl else "en-US")
    if rtl:
        rPr.set("altLang", "en-US")
    cs = etree.SubElement(rPr, qn("a:cs"))   # complex-script (Arabic) font
    cs.set("typeface", ARABIC)
    return r


def text_box(slide, x, y, w, h, paragraphs, rtl=False, anchor=MSO_ANCHOR.TOP, margin=0.0, name=None,
             align=None):
    """paragraphs: list of lists of run dicts, or of (text, opts) - each inner list is one paragraph.
    A paragraph may also be a dict {"runs": [...], "space_after": pt, "align": PP_ALIGN.X}."""
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.auto_size = None
    tf.vertical_anchor = anchor
    for side in ("left", "right", "top", "bottom"):
        setattr(tf, "margin_" + side, Inches(margin))
    fill_frame(tf, paragraphs, rtl, align)
    return tb


def fill_frame(tf, paragraphs, rtl=False, align=None):
    first = True
    for para in paragraphs:
        spec = para if isinstance(para, dict) else {"runs": para}
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        a = spec.get("align", align)
        if a is not None:
            p.alignment = a
        _rtl_paragraph(p, rtl)
        if rtl and a is None:
            p.alignment = PP_ALIGN.RIGHT
        if spec.get("space_after") is not None:
            p.space_after = Pt(spec["space_after"])
        if spec.get("space_before") is not None:
            p.space_before = Pt(spec["space_before"])
        if spec.get("line_spacing"):
            p.line_spacing = spec["line_spacing"]
        for text, opts in spec["runs"]:
            add_run(p, text, rtl=rtl, **opts)


def shape(slide, kind, x, y, w, h, fill=None, line=None, line_w=1.0, name=None, radius=None):
    s = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        s.name = name
    if fill:
        s.fill.solid()
        s.fill.fore_color.rgb = rgb(fill)
    else:
        s.fill.background()
    if line:
        s.line.color.rgb = rgb(line)
        s.line.width = Pt(line_w)
    else:
        s.line.fill.background()
    style = s._element.find(qn("p:style"))
    if style is not None:              # drop the theme style: no inherited shadow or effects
        s._element.remove(style)
    if radius is not None and kind == MSO_SHAPE.ROUNDED_RECTANGLE:
        s.adjustments[0] = radius
    return s


def circle_label(slide, x, y, d, text, fill, size=16, color=PAPER, name=None):
    s = shape(slide, MSO_SHAPE.OVAL, x, y, d, d, fill=fill, name=name)
    tf = s.text_frame
    for side in ("left", "right", "top", "bottom"):
        setattr(tf, "margin_" + side, 0)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.word_wrap = False
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    add_run(p, text, size=size, bold=True, color=color)
    return s


def slide_number_field(p, size=10, color=MUTED):
    fld = etree.SubElement(p._p, qn("a:fld"))
    fld.set("id", "{%s}" % str(uuid.uuid4()).upper())
    fld.set("type", "slidenum")
    rPr = etree.SubElement(fld, qn("a:rPr"))
    rPr.set("lang", "en-US")
    rPr.set("sz", str(size * 100))
    fill = etree.SubElement(rPr, qn("a:solidFill"))
    clr = etree.SubElement(fill, qn("a:srgbClr"))
    clr.set("val", color)
    latin = etree.SubElement(rPr, qn("a:latin"))
    latin.set("typeface", LATIN)
    t = etree.SubElement(fld, qn("a:t"))
    t.text = "‹#›"


def set_notes(slide, en, ar):
    """Speaker notes in both languages; the Arabic paragraphs are right-to-left."""
    tf = slide.notes_slide.notes_text_frame
    paragraphs = [(t, False) for t in en] + [(t, True) for t in ar]
    for i, (text, rtl) in enumerate(paragraphs):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        _rtl_paragraph(p, rtl)
        if rtl:
            p.alignment = PP_ALIGN.RIGHT
        add_run(p, text, size=12, color="000000", rtl=rtl)


# ---------------------------------------------------------------- slide frames
class Deck:
    def __init__(self):
        self.prs = Presentation()
        self.prs.slide_width = Inches(SW)
        self.prs.slide_height = Inches(SH)
        self.layout = self.prs.slide_layouts[5]      # "Title Only": a real title placeholder per slide

    def new(self, title, rtl=False, dark=False, title_size=32, title_box=None):
        s = self.prs.slides.add_slide(self.layout)
        bg = s.background.fill
        bg.solid()
        bg.fore_color.rgb = rgb(NAVY if dark else PAPER)
        t = s.shapes.title
        x, y, w, h = title_box or (MARGIN, 0.42, SW - 2 * MARGIN - 1.2, 0.75)
        if rtl and title_box is None:
            x = SW - MARGIN - w
        t.left, t.top, t.width, t.height = Inches(x), Inches(y), Inches(w), Inches(h)
        tf = t.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = MSO_ANCHOR.TOP
        for side in ("left", "right", "top", "bottom"):
            setattr(tf, "margin_" + side, 0)
        p = tf.paragraphs[0]
        _rtl_paragraph(p, rtl)
        p.alignment = PP_ALIGN.RIGHT if rtl else PP_ALIGN.LEFT
        add_run(p, title, size=title_size, bold=True, color=PAPER if dark else INK, rtl=rtl,
                font=ARABIC if rtl else LATIN)
        return s

    def footer(self, s, rtl=False, dark=False):
        col = "8FA3C7" if dark else MUTED
        label = [("QMS PRO 2.0  ·  CET111", {"size": 10, "color": col})]
        if rtl:
            text_box(s, SW - MARGIN - 6, 6.98, 6, 0.3, [label], rtl=True, name="Footer")
            tb = text_box(s, MARGIN, 6.98, 1.0, 0.3, [[]], name="Slide number", align=PP_ALIGN.LEFT)
        else:
            text_box(s, MARGIN, 6.98, 6, 0.3, [label], name="Footer")
            tb = text_box(s, SW - MARGIN - 1.0, 6.98, 1.0, 0.3, [[]], name="Slide number", align=PP_ALIGN.RIGHT)
        slide_number_field(tb.text_frame.paragraphs[0], color=col)

    def lang_pill(self, s, rtl):
        w = 0.95
        x = MARGIN if rtl else SW - MARGIN - w
        p = shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, x, 0.5, w, 0.38, fill=TINT[BLUE], radius=0.5,
                  name="Language tag")
        tf = p.text_frame
        for side in ("left", "right", "top", "bottom"):
            setattr(tf, "margin_" + side, 0)
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        para = tf.paragraphs[0]
        para.alignment = PP_ALIGN.CENTER
        _rtl_paragraph(para, rtl)
        para.alignment = PP_ALIGN.CENTER
        add_run(para, "عربي" if rtl else "EN", size=12, bold=True, color=BLUE, rtl=rtl)

    def takeaway(self, s, text, rtl):
        w = SW - 2 * MARGIN - 1.2
        x = SW - MARGIN - w if rtl else MARGIN
        text_box(s, x, 1.2, w, 0.5, [[(text, {"size": 17, "color": MUTED, "italic": not rtl})]], rtl=rtl,
                 name="Key message")


def card(s, x, y, w, h, num, head, body, color, rtl, head_size=17, body_size=14, circle=0.5):
    shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, x, y, w, h, fill=TINT[color], radius=0.1, name="Card %s" % num)
    cx = x + w - 0.2 - circle if rtl else x + 0.2
    circle_label(s, cx, y + 0.2, circle, str(num), color, size=15, name="Card number %s" % num)
    tx = x + 0.2 if rtl else x + 0.2 + circle + 0.18
    tw = w - circle - 0.58
    text_box(s, tx, y + 0.17, tw, h - 0.3,
             [{"runs": [(head, {"size": head_size, "bold": True, "color": INK,
                                "font": ARABIC if rtl else LATIN})], "space_after": 3},
              {"runs": [(body, {"size": body_size, "color": "3A4357", "font": ARABIC if rtl else LATIN})],
               "line_spacing": 1.0}],
             rtl=rtl, name="Card text %s" % num)


def picture(s, path, x, y, w, alt):
    from PIL import Image
    with Image.open(path) as im:
        ratio = im.height / float(im.width)
    pic = s.shapes.add_picture(path, Inches(x), Inches(y), width=Inches(w))
    pic.name = "Diagram"
    pic._element.nvPicPr.cNvPr.set("descr", alt)
    return pic, w * ratio


# ---------------------------------------------------------------- content
AGENDA = [("Architecture", "البنية المعمارية"),
          ("Local and server modes", "الوضع المحلي ووضع الخادم"),
          ("Course and role isolation", "عزل المقررات والأدوار"),
          ("PDF and text import", "استيراد ملفات PDF والنصوص"),
          ("Answer-key review", "مراجعة مفتاح الإجابة"),
          ("Exam forms and shuffling", "نماذج الامتحان والخلط"),
          ("Instant and manual grading", "التصحيح الفوري واليدوي"),
          ("Reports", "التقارير"),
          ("Security, limitations, verification", "الأمان والقيود والتحقق")]

SECTIONS = [
    dict(diagram="architecture", color=VIOLET,
         title=("Architecture: one set of rules, enforced on the server",
                "البنية: قواعد واحدة يطبّقها الخادم"),
         key=("Every screen calls the same Services API - in-process or over HTTP.",
              "كل الشاشات تستدعي واجهة الخدمات نفسها، داخل التطبيق أو عبر HTTP."),
         cards=[(("Tkinter desktop client", "Screens and widgets only - no business rules in the interface."),
                 ("عميل سطح المكتب Tkinter", "شاشات وعناصر واجهة فقط، بلا قواعد عمل داخل الواجهة.")),
                (("FastAPI server", "Token sessions, login rate limit and a whitelist of callable methods."),
                 ("خادم FastAPI", "جلسات برموز، وحد لمحاولات الدخول، وقائمة إجراءات مسموح بها.")),
                (("Services + database adapter", "Every permission check; one schema on PostgreSQL or SQLite."),
                 ("الخدمات ومحوّل قاعدة البيانات", "كل فحوص الصلاحيات، ومخطط واحد على PostgreSQL أو SQLite."))],
         alt=("Architecture diagram: three desktop clients send HTTP JSON requests to the FastAPI server, which "
              "calls the Services layer, the database adapter and PostgreSQL.",
              "مخطط البنية: ثلاثة عملاء يرسلون طلبات HTTP إلى خادم FastAPI ثم طبقة الخدمات وقاعدة البيانات."),
         notes=(["QMS PRO 2.0 is split into a thin Tkinter client and a central server. The client only draws "
                 "screens; all business rules live in the Services layer.",
                 "The server exposes only whitelisted methods and always injects the signed-in user itself, so a "
                 "client can never choose whose identity a call runs under."],
                ["ينقسم QMS PRO 2.0 إلى عميل Tkinter خفيف وخادم مركزي. العميل يعرض الشاشات فقط، وكل قواعد العمل "
                 "موجودة في طبقة الخدمات.",
                 "الخادم يتيح الإجراءات المسموح بها فقط ويحدد المستخدم المسجّل بنفسه، فلا يستطيع العميل اختيار "
                 "الهوية التي يُنفَّذ بها الطلب."])),
    dict(diagram="modes", color=CYAN,
         title=("Local mode and server mode", "الوضع المحلي ووضع الخادم"),
         key=("Same application, two deployments - chosen by how many devices share the data.",
              "التطبيق نفسه بطريقتي تشغيل، حسب عدد الأجهزة التي تتشارك البيانات."),
         cards=[(("Local mode", "Services run in-process on a SQLite file; separate installs share nothing."),
                 ("الوضع المحلي", "الخدمات تعمل داخل التطبيق مع ملف SQLite، والتثبيتات المنفصلة لا تتشارك البيانات.")),
                (("Server mode", "One central PostgreSQL database shared by every client computer."),
                 ("وضع الخادم", "قاعدة PostgreSQL مركزية واحدة تتشاركها كل أجهزة العملاء.")),
                (("The server is authoritative", "The server clock times exams and identifies the user."),
                 ("الخادم هو المرجع", "ساعة الخادم تضبط وقت الامتحان، والخادم يحدد هوية المستخدم."))],
         alt=("Diagram comparing local mode (desktop app, in-process services, SQLite file) with server mode "
              "(three clients, one FastAPI server, PostgreSQL).",
              "مخطط يقارن الوضع المحلي مع SQLite بوضع الخادم مع ثلاثة أجهزة وخادم واحد وPostgreSQL."),
         notes=(["Local mode is for a single computer or a demonstration: the same services run inside the "
                 "application on a SQLite file.",
                 "For real examinations use server mode: every student and instructor computer connects to one "
                 "server with a central PostgreSQL database, and the server clock is the only clock that counts."],
                ["الوضع المحلي مخصص لجهاز واحد أو للعرض التجريبي: الخدمات نفسها تعمل داخل التطبيق مع ملف SQLite.",
                 "للامتحانات الفعلية يُستخدم وضع الخادم: كل أجهزة الطلاب والأساتذة تتصل بخادم واحد وقاعدة "
                 "PostgreSQL مركزية، وساعة الخادم هي المعتمدة."])),
    dict(diagram="isolation", color=BLUE,
         title=("Course and role isolation", "عزل المقررات والأدوار"),
         key=("Each user sees only the courses they teach or are enrolled in.",
              "كل مستخدم يرى فقط المقررات التي يدرّسها أو المسجّل فيها."),
         cards=[(("Three roles", "Administrator, instructor and student - each with its own screens and rights."),
                 ("ثلاثة أدوار", "مسؤول النظام وعضو هيئة التدريس والطالب، لكل منهم شاشاته وصلاحياته.")),
                (("Course scope", "Instructors manage assigned courses only; students see enrolled ones only."),
                 ("نطاق المقرر", "الأستاذ يدير مقرراته المسندة فقط، والطالب يرى مقرراته المسجّلة فقط.")),
                (("Checked on every call", "Role, course and ownership are verified on the server, not the UI."),
                 ("فحص في كل طلب", "الدور والمقرر والملكية تُفحص على الخادم، لا في الواجهة."))],
         alt=("Isolation diagram: Instructor A manages CS101 only; the dashed red arrow to IS210 is blocked.",
              "مخطط العزل: الأستاذ أ يدير CS101 فقط، والوصول إلى IS210 مرفوض."),
         notes=(["Isolation is enforced in the Services layer. Instructor A cannot open, edit or grade anything in "
                 "IS210, even by calling the server directly - the request is rejected.",
                 "Students only see examinations of courses they are enrolled in, and only their own attempts and "
                 "results."],
                ["العزل مطبّق في طبقة الخدمات. لا يستطيع الأستاذ أ فتح أو تعديل أو تصحيح أي شيء في IS210، حتى لو "
                 "استدعى الخادم مباشرة، إذ يُرفض الطلب.",
                 "الطالب يرى امتحانات المقررات المسجّل فيها فقط، ومحاولاته ونتائجه هو فقط."])),
    dict(diagram="import", color=VIOLET,
         title=("Importing exams from PDF or text", "استيراد الامتحانات من PDF أو نص"),
         key=("Local, rule-based parsing - no internet connection and no AI service.",
              "تحليل محلي قائم على القواعد، بلا إنترنت وبلا خدمة ذكاء اصطناعي."),
         cards=[(("Extraction", "PyMuPDF with pdfplumber/pypdf fallback; local Tesseract OCR for scans."),
                 ("الاستخراج", "PyMuPDF مع بديلين pdfplumber وpypdf، وTesseract محلياً للصفحات الممسوحة.")),
                (("Bilingual parser", "English and Arabic numbering and option letters, True/False, marks."),
                 ("محلل ثنائي اللغة", "ترقيم وحروف خيارات عربية وإنجليزية، وصح/خطأ، والدرجات.")),
                (("Nothing is lost", "Confidence scores and flags; unplaced lines kept as unassigned text."),
                 ("لا يضيع شيء", "درجة ثقة وتنبيهات، والأسطر غير المصنّفة تُحفظ كنص غير مُسند."))],
         alt=("Import flowchart: PDF upload or pasted text, text extraction, OCR for scanned pages, normalisation, "
              "rule-based parser, draft questions without an answer key, review.",
              "مخطط الاستيراد: رفع PDF أو لصق نص، ثم الاستخراج والتعرف الضوئي والتهيئة والتحليل ثم المراجعة."),
         notes=(["The importer works fully offline. Selectable-text PDFs are read directly; scanned pages go to "
                 "Tesseract OCR on the same computer, and pages that cannot be read are reported, never skipped.",
                 "The parser recognises English and Arabic numbering, option labels, True/False, sections and "
                 "marks. Every result is a draft with a confidence score."],
                ["يعمل الاستيراد دون اتصال بالإنترنت. ملفات PDF النصية تُقرأ مباشرة، والصفحات الممسوحة تُعالج "
                 "بـ Tesseract على الجهاز نفسه، والصفحات غير المقروءة يُبلَّغ عنها ولا تُتجاهل.",
                 "يتعرف المحلل على الترقيم العربي والإنجليزي والخيارات وصح/خطأ والأقسام والدرجات، وكل ناتج مسودة "
                 "مع درجة ثقة."])),
    dict(diagram="answer_key", color=GREEN,
         title=("Answer-key review: the instructor decides", "مراجعة مفتاح الإجابة: القرار للأستاذ"),
         key=("Imported questions are drafts - nothing is graded without a verified key.",
              "الأسئلة المستوردة مسودات، لا يُصحَّح سؤال دون مفتاح موثّق."),
         cards=[(("Select the correct answer", "One answer, several answers, True/False or accepted short answers."),
                 ("اختيار الإجابة الصحيحة", "إجابة واحدة أو عدة إجابات أو صح/خطأ أو إجابات قصيرة مقبولة.")),
                (("Save & Verify", "Until then: “Correct answer not configured.” Publishing is blocked."),
                 ("حفظ وتوثيق", "قبل ذلك تظهر «لم يتم تحديد الإجابة الصحيحة» ويُمنع النشر.")),
                (("Source keys are suggestions", "A key printed in the PDF is never applied; editing un-verifies."),
                 ("مفاتيح المصدر اقتراحات", "المفتاح المطبوع في الملف لا يُطبَّق تلقائياً، وأي تعديل يلغي التوثيق."))],
         alt=("Answer-key flowchart: draft question, instructor review, instructor selects the correct answer; "
              "if the key is incomplete the question shows Correct answer not configured, otherwise Save and Verify "
              "adds it to the approved pool.",
              "مخطط مفتاح الإجابة: مراجعة الأستاذ واختيار الإجابة ثم الحفظ والتوثيق قبل اعتماد بنك الأسئلة."),
         notes=(["This is the central safeguard of the system. The parser never decides which answer is correct.",
                 "The instructor selects every key and presses Save & Verify. Changing a verified question removes "
                 "its verification, and an examination cannot be published while any key is missing."],
                ["هذه أهم ضمانة في النظام: المحلل لا يقرر أبداً أي إجابة صحيحة.",
                 "الأستاذ يحدد كل مفتاح ويضغط حفظ وتوثيق. تعديل سؤال موثّق يلغي توثيقه، ولا يمكن نشر امتحان "
                 "ما دام أي مفتاح ناقصاً."])),
    dict(diagram="forms", color=BLUE,
         title=("Exam forms and shuffling", "نماذج الامتحان والخلط"),
         key=("Each student gets one fixed form; the key follows the shuffled options.",
              "لكل طالب نموذج ثابت، والمفتاح يتبع الخيارات بعد الخلط."),
         cards=[(("Two strategies", "Same questions in a new order, or different questions from the pool."),
                 ("طريقتان", "الأسئلة نفسها بترتيب مختلف، أو أسئلة مختلفة من بنك الأسئلة.")),
                (("Balanced forms", "Difficulty, topic and section balanced, with equal total marks."),
                 ("نماذج متوازنة", "توازن في الصعوبة والموضوع والقسم، ومجموع درجات متساوٍ.")),
                (("Review, then lock", "Preview, compare keys, regenerate, approve; locked once started."),
                 ("مراجعة ثم تثبيت", "معاينة ومقارنة المفاتيح وإعادة التوليد والاعتماد، ثم التثبيت عند البدء."))],
         alt=("Forms diagram: the correct option def is B in the question bank, C in Form A and D in Form B.",
              "مخطط النماذج: الخيار الصحيح B في البنك وC في النموذج A وD في النموذج B."),
         notes=(["When options are shuffled, the correct answer moves with them: here 'def' is B in the bank, C in "
                 "Form A and D in Form B, and each form is graded with its own key.",
                 "Forms are assigned in a balanced or random way. Reassignment is possible only until the student "
                 "starts; after that the form never changes."],
                ["عند خلط الخيارات تنتقل الإجابة الصحيحة معها: الخيار def هو B في البنك وC في النموذج A وD في "
                 "النموذج B، وكل نموذج يُصحَّح بمفتاحه.",
                 "تُوزَّع النماذج بشكل متوازن أو عشوائي، ويمكن تغيير النموذج فقط قبل أن يبدأ الطالب، وبعدها لا "
                 "يتغير."])),
    dict(diagram="grading", color=AMBER,
         title=("Instant and manual grading", "التصحيح الفوري واليدوي"),
         key=("Objective answers are graded on submission; written answers by the instructor.",
              "الإجابات الموضوعية تُصحَّح عند التسليم، والمكتوبة يصححها الأستاذ."),
         cards=[(("Instant result screen", "Score, %, pass/fail, correct · incorrect · unanswered, form, time."),
                 ("شاشة النتيجة الفورية", "الدرجة والنسبة والنجاح، والصحيح والخطأ وغير المجاب، والنموذج والوقت.")),
                (("Provisional until complete", "Pending essay marks are shown and explained, never hidden."),
                 ("نتيجة مبدئية حتى الاكتمال", "الدرجات المقالية المعلّقة تظهر مع توضيح، ولا تُخفى.")),
                (("Audited changes", "Marks + comments; history keeps the original automatic score."),
                 ("تعديلات مُدقَّقة", "درجات وملاحظات، والسجل يحفظ الدرجة الآلية الأصلية."))],
         alt=("Grading flowchart: student submits, objective questions graded instantly; with written answers a "
              "provisional result is shown until the instructor grades them and the result is recalculated.",
              "مخطط التصحيح: تسليم ثم تصحيح فوري، ونتيجة مبدئية حتى يصحح الأستاذ المقالي ثم إعادة الحساب."),
         notes=(["Multiple choice, multiple answers, True/False and short answers are graded the moment the student "
                 "submits, using the key of the student's own form. Short answers are normalised, including Arabic "
                 "letter forms and numeric tolerance.",
                 "Essays are graded by the instructor with comments. Every change is recorded, and the original "
                 "automatic marks can be restored."],
                ["أسئلة الاختيار من متعدد والإجابات المتعددة وصح/خطأ والإجابات القصيرة تُصحَّح لحظة التسليم بمفتاح "
                 "نموذج الطالب، مع توحيد أشكال الحروف العربية وتسامح في الأرقام.",
                 "الأسئلة المقالية يصححها الأستاذ مع ملاحظات، وكل تعديل يُسجَّل، ويمكن استعادة الدرجات الآلية "
                 "الأصلية."])),
    dict(diagram="security", color=RED,
         title=("Security in layers", "الأمان على طبقات"),
         key=("Defence in depth: identity, permissions, data and audit.",
              "حماية متعددة الطبقات: الهوية والصلاحيات والبيانات والتدقيق."),
         cards=[(("Passwords and sessions", "Salted PBKDF2-SHA256, lockout after 5 failures, hashed tokens."),
                 ("كلمات المرور والجلسات", "PBKDF2-SHA256 مع ملح، وقفل بعد 5 محاولات فاشلة، ورموز مجزأة.")),
                (("Server-side checks", "Parameterised SQL, method whitelist, keys hidden until release."),
                 ("فحوص على الخادم", "استعلامات بمعاملات، وقائمة إجراءات مسموحة، وإخفاء المفاتيح حتى النشر.")),
                (("Integrity", "Transactions, single submission, PDF uploads up to 25 MB, activity log."),
                 ("النزاهة", "معاملات، وتسليم واحد، ورفع PDF حتى 25 ميغابايت، وسجل نشاط كامل."))],
         alt=("Security layers diagram: authentication, authorisation, data protection, integrity and audit.",
              "مخطط طبقات الأمان: التحقق من الهوية والصلاحيات وحماية البيانات والنزاهة والتدقيق."),
         notes=(["Passwords are never stored in plain text, and session tokens are stored only as SHA-256 hashes.",
                 "Correct answers are never sent to a student before the instructor releases them, and every "
                 "important action is written to the activity log."],
                ["لا تُخزَّن كلمات المرور كنص صريح، ورموز الجلسات تُخزَّن كقيم SHA-256 مجزأة فقط.",
                 "لا تُرسل الإجابات الصحيحة إلى الطالب قبل أن ينشرها الأستاذ، وكل إجراء مهم يُسجَّل في سجل "
                 "النشاط."])),
]

REPORT_KINDS = [("System overview", "نظرة عامة على النظام"), ("Courses", "المقررات"),
                ("Examinations", "الامتحانات"), ("Instructors", "أعضاء هيئة التدريس"), ("Students", "الطلاب"),
                ("Pass / fail", "النجاح والرسوب"), ("Attempts", "المحاولات"), ("Question analysis", "تحليل الأسئلة"),
                ("Grades", "الدرجات"), ("Grade adjustments", "تعديلات الدرجات"), ("Activity logs", "سجلات النشاط")]
FORMATS = [("PDF", RED, ("PDF", "ReportLab, with correctly joined Arabic text"),
            ("PDF", "ReportLab مع نص عربي متصل بشكل صحيح")),
           ("XLSX", GREEN, ("Excel", "openpyxl, right-to-left sheets for Arabic"),
            ("Excel", "openpyxl مع أوراق من اليمين إلى اليسار")),
           ("CSV", BLUE, ("CSV", "Protected against spreadsheet formula injection"),
            ("CSV", "محمي من حقن الصيغ في جداول البيانات"))]

LIMITS = [(("Focus monitoring", "Detects and logs window switches; cannot stop a second device or screenshots."),
           ("مراقبة التركيز", "ترصد تبديل النوافذ وتسجّله، لكنها لا تمنع جهازاً ثانياً أو لقطات الشاشة.")),
          (("Local-mode clock", "Uses the computer clock; roll-backs are logged. Server mode uses the server."),
           ("ساعة الوضع المحلي", "تعتمد ساعة الجهاز وتسجّل إرجاعها، أما وضع الخادم فيعتمد ساعة الخادم.")),
          (("Rule-based parser", "Multi-column pages, tables and images need correction in review."),
           ("محلل قائم على القواعد", "الصفحات متعددة الأعمدة والجداول والصور تحتاج تصحيحاً في المراجعة.")),
          (("Arabic editing on Linux", "Labels and tables display correctly; text being typed may look unjoined."),
           ("تحرير العربية على Linux", "العناوين والجداول تظهر سليمة، لكن النص أثناء الكتابة قد يبدو منفصلاً.")),
          (("Server scale", "One request at a time per process: enough for a faculty, not for thousands."),
           ("قدرة الخادم", "طلب واحد في كل مرة لكل عملية: يكفي لكلية، لا لآلاف المستخدمين.")),
          (("Microsoft sign-in", "The demo is simulated; the real tenant path is implemented but untested."),
           ("الدخول عبر Microsoft", "العرض التجريبي محاكاة، والمسار الحقيقي منفّذ لكنه غير مختبر."))]

STATS = [("67", GREEN, ("automated tests passed", "اختباراً آلياً ناجحاً")),
         ("13", BLUE, ("critical scenarios checked", "سيناريو حرجاً تم فحصه")),
         ("1,350", VIOLET, ("Arabic interface translations", "ترجمة عربية للواجهة")),
         ("2", CYAN, ("databases: SQLite and PostgreSQL", "قاعدتا بيانات: SQLite وPostgreSQL"))]
TESTED = [(("Service tests", "Business rules, isolation and grading on SQLite and on PostgreSQL."),
           ("اختبارات الخدمات", "قواعد العمل والعزل والتصحيح على SQLite وعلى PostgreSQL.")),
          (("Interface tests", "The real desktop windows driven in English and in Arabic."),
           ("اختبارات الواجهة", "تشغيل نوافذ التطبيق الحقيقية باللغتين الإنجليزية والعربية.")),
          (("Local OCR", "Tesseract 5.3 with Arabic data on scanned examination pages."),
           ("التعرف الضوئي المحلي", "Tesseract 5.3 مع بيانات العربية على صفحات امتحانات ممسوحة."))]

COMMANDS = [("Demo environment", "python main.py --demo", "بيئة العرض التجريبي"),
            ("Central server", "python server.py --host 0.0.0.0 --port 8000", "الخادم المركزي"),
            ("Client of the server", "python main.py --server http://SERVER-IP:8000", "جهاز متصل بالخادم"),
            ("Run the tests", "python -m pytest tests -q", "تشغيل الاختبارات")]


# ---------------------------------------------------------------- slides
def title_slide(d):
    s = d.new("QMS PRO 2.0", title_size=60, dark=True, title_box=(MARGIN + 0.1, 1.35, 8.0, 1.1))
    pill = shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, MARGIN + 0.1, 0.65, 3.6, 0.42, fill=NAVY2, radius=0.5,
                 name="Project tag")
    tf = pill.text_frame
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    fill_frame(tf, [[("CET111  ·  Graduation project", {"size": 13, "bold": True, "color": ICE})]],
               align=PP_ALIGN.CENTER)
    text_box(s, MARGIN + 0.1, 2.5, SW - 2 * MARGIN - 0.2, 1.1,
             [{"runs": [("University Examination Management System", {"size": 28, "color": PAPER, "bold": True})],
               "space_after": 4},
              [("Courses · imported exams · verified answer keys · forms · grading · reports",
                {"size": 16, "color": ICE})]], name="English subtitle")
    text_box(s, MARGIN + 0.1, 3.75, SW - 2 * MARGIN - 0.2, 1.2,
             [{"runs": [("نظام إدارة الامتحانات الجامعية", {"size": 28, "color": PAPER, "bold": True,
                                                            "font": ARABIC})], "space_after": 4},
              [("المقررات · استيراد الامتحانات · مفاتيح إجابة موثّقة · النماذج · التصحيح · التقارير",
                {"size": 16, "color": ICE, "font": ARABIC})]], rtl=True, name="Arabic subtitle")
    chips = ["Python", "Tkinter", "FastAPI", "SQLite / PostgreSQL", "English · العربية"]
    x = MARGIN + 0.1
    for c in chips:
        w = 0.32 + 0.105 * len(c)
        ch = shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, x, 5.35, w, 0.48, line="3D5A8A", line_w=1.25, radius=0.5,
                   name="Tech " + c)
        ctf = ch.text_frame
        ctf.vertical_anchor = MSO_ANCHOR.MIDDLE
        for side in ("left", "right"):
            setattr(ctf, "margin_" + side, 0)
        fill_frame(ctf, [[(c, {"size": 14, "color": PAPER})]], align=PP_ALIGN.CENTER)
        x += w + 0.18
    text_box(s, MARGIN + 0.1, 6.25, 12, 0.4,
             [[("Runs entirely on local Python - no AI service, no API key, no internet needed for examinations.",
                {"size": 13, "color": "8FA3C7"})]], name="Note")
    set_notes(s,
              ["QMS PRO 2.0 is a university examination management system built in Python for the CET111 "
               "graduation project. This deck has an English and an Arabic version of every content slide.",
               "We cover the architecture, the two deployment modes, isolation, import and answer-key review, "
               "forms, grading, reports, security, limitations and how it was verified."],
              ["QMS PRO 2.0 نظام لإدارة الامتحانات الجامعية مبني بلغة Python ضمن مشروع التخرج CET111. لكل شريحة "
               "محتوى نسخة إنجليزية وأخرى عربية.",
               "نعرض البنية وطريقتي التشغيل والعزل والاستيراد ومراجعة مفتاح الإجابة والنماذج والتصحيح والتقارير "
               "والأمان والقيود وطريقة التحقق."])


def agenda_slide(d, rtl):
    s = d.new("مخطط العرض" if rtl else "Agenda", rtl=rtl)
    d.lang_pill(s, rtl)
    d.takeaway(s, "دورة الامتحان كاملة: من البنية إلى التحقق." if rtl
               else "The full examination lifecycle, from architecture to verification.", rtl)
    colors = [VIOLET, CYAN, BLUE, VIOLET, GREEN, BLUE, AMBER, CYAN, RED]
    for i, (en, ar) in enumerate(AGENDA):
        col, row = (0, i) if i < 5 else (1, i - 5)
        w = 5.85
        step = (SW - 2 * MARGIN - w)
        x = (SW - MARGIN - w - col * step) if rtl else (MARGIN + col * step)
        y = 2.0 + row * 0.92
        shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, x, y, w, 0.74, fill=TINT[colors[i]], radius=0.22,
              name="Agenda item %d" % (i + 1))
        cx = x + w - 0.13 - 0.5 if rtl else x + 0.13
        circle_label(s, cx, y + 0.12, 0.5, str(i + 1), colors[i], size=15)
        tx = x + 0.25 if rtl else x + 0.8
        text_box(s, tx, y, w - 1.05, 0.74, [[(ar if rtl else en, {"size": 19, "bold": True, "color": INK,
                                                                     "font": ARABIC if rtl else LATIN})]],
                 rtl=rtl, anchor=MSO_ANCHOR.MIDDLE, name="Agenda text %d" % (i + 1))
    d.footer(s, rtl)
    set_notes(s, ["Nine topics, each shown first in English and then in Arabic. The diagrams are the same in both "
                  "languages; the Arabic diagrams are mirrored to read right to left."],
              ["تسعة محاور، تُعرض كل منها بالإنجليزية ثم بالعربية. المخططات نفسها في اللغتين، والمخططات العربية "
               "معكوسة لتُقرأ من اليمين إلى اليسار."])


def section_slide(d, sec, rtl):
    li = 1 if rtl else 0
    s = d.new(sec["title"][li], rtl=rtl)
    d.lang_pill(s, rtl)
    d.takeaway(s, sec["key"][li], rtl)
    img = os.path.join(DIAGRAMS, "%s_%s.png" % (sec["diagram"], "ar" if rtl else "en"))
    w_img = 7.0
    x_img = MARGIN - 0.07 if rtl else SW - MARGIN + 0.07 - w_img
    from PIL import Image
    with Image.open(img) as im:
        h_img = w_img * im.height / float(im.width)
    y_img = 1.95 + max(0.0, (4.55 - h_img) / 2)
    picture(s, img, x_img, y_img, w_img, sec["alt"][li])
    cw, ch, gap = 5.0, 1.4, 0.18
    cx = SW - MARGIN - cw if rtl else MARGIN
    for i, pair in enumerate(sec["cards"]):
        head, body = pair[li]
        card(s, cx, 1.97 + i * (ch + gap), cw, ch, i + 1, head, body, sec["color"], rtl)
    d.footer(s, rtl)
    set_notes(s, sec["notes"][0], sec["notes"][1])


def reports_slide(d, rtl):
    s = d.new("التقارير والتصدير" if rtl else "Reports and exports", rtl=rtl)
    d.lang_pill(s, rtl)
    d.takeaway(s, "11 تقريراً، كل منها بصيغة PDF أو Excel أو CSV، بلغة المستخدم." if rtl
               else "11 reports, each as PDF, Excel or CSV - in the user's language.", rtl)
    fw = 5.0
    fx = SW - MARGIN - fw if rtl else MARGIN
    for i, (tag, color, en, ar) in enumerate(FORMATS):
        head, body = ar if rtl else en
        y = 1.97 + i * 1.58
        shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, fx, y, fw, 1.4, fill=TINT[color], radius=0.1, name="Format " + tag)
        ix = fx + fw - 0.2 - 0.95 if rtl else fx + 0.2
        circle_label(s, ix, y + 0.22, 0.95, tag, color, size=13 if len(tag) > 3 else 15)
        tx = fx + 0.2 if rtl else fx + 1.35
        text_box(s, tx, y + 0.2, fw - 1.55, 1.05,
                 [{"runs": [(head, {"size": 18, "bold": True, "font": ARABIC if rtl else LATIN})],
                   "space_after": 3},
                  [(body, {"size": 14, "color": "3A4357", "font": ARABIC if rtl else LATIN})]],
                 rtl=rtl, name="Format text " + tag)
    gx_w = 6.7
    gx = MARGIN if rtl else SW - MARGIN - gx_w
    text_box(s, gx, 1.97, gx_w, 0.45, [[("أنواع التقارير" if rtl else "Report types",
                                         {"size": 18, "bold": True, "color": INK,
                                          "font": ARABIC if rtl else LATIN})]], rtl=rtl, name="Report types title")
    chip_w, chip_h = 3.25, 0.56
    for i, (en, ar) in enumerate(REPORT_KINDS):
        col, row = i % 2, i // 2
        if rtl:
            x = gx + gx_w - chip_w - col * (chip_w + 0.2)
        else:
            x = gx + col * (chip_w + 0.2)
        y = 2.55 + row * 0.67
        shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, x, y, chip_w, chip_h, fill="F4F6FA", line=LINE, line_w=1,
              radius=0.25, name="Report %d" % (i + 1))
        # number first in reading order: it lands on the left in English and on the right in Arabic
        text_box(s, x + 0.2, y, chip_w - 0.4, chip_h,
                 [[("%d   " % (i + 1), {"size": 14, "bold": True, "color": BLUE}),
                   (ar if rtl else en, {"size": 15, "color": INK, "font": ARABIC if rtl else LATIN})]],
                 rtl=rtl, anchor=MSO_ANCHOR.MIDDLE, name="Report text %d" % (i + 1))
    tx = gx if rtl else gx + chip_w + 0.2
    text_box(s, tx, 2.55 + 5 * 0.67, chip_w, chip_h,
             [[("وملخصات نصية TXT سابقة" if rtl else "+ legacy TXT summaries",
                {"size": 14, "color": MUTED, "italic": not rtl, "font": ARABIC if rtl else LATIN})]],
             rtl=rtl, anchor=MSO_ANCHOR.MIDDLE, name="Legacy reports")
    d.footer(s, rtl)
    set_notes(s, ["Administrators and instructors can export any of the eleven reports, filtered to the courses "
                  "they are allowed to see. PDF and Excel follow the user's language, including right-to-left "
                  "Arabic; CSV cells that start with formula characters are neutralised."],
              ["يستطيع المسؤول والأستاذ تصدير أي من التقارير الأحد عشر، مع تصفية حسب المقررات المسموح بها. "
               "تقارير PDF وExcel تتبع لغة المستخدم بما فيها العربية من اليمين إلى اليسار، وخلايا CSV التي تبدأ "
               "برموز صيغ تُعطَّل."])


def limits_slide(d, rtl):
    li = 1 if rtl else 0
    s = d.new("قيود واضحة" if rtl else "Honest limitations", rtl=rtl)
    d.lang_pill(s, rtl)
    d.takeaway(s, "ما لا يدّعيه النظام، مذكور بوضوح." if rtl else "What the system does not claim to do.", rtl)
    w, h = 3.9, 1.8
    for i, pair in enumerate(LIMITS):
        head, body = pair[li]
        col, row = i % 3, i // 3
        x = (SW - MARGIN - w - col * (w + 0.22)) if rtl else (MARGIN + col * (w + 0.22))
        y = 1.97 + row * (h + 0.2)
        card(s, x, y, w, h, i + 1, head, body, AMBER, rtl)
    shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, MARGIN, 5.98, SW - 2 * MARGIN, 0.66, fill=TINT[NAVY], radius=0.3,
          name="Callout")
    text_box(s, MARGIN + 0.3, 5.98, SW - 2 * MARGIN - 0.6, 0.66,
             [[("أحداث فقدان التركيز مؤشرات للمراجعة وليست دليلاً، والخلط والنماذج تقلل النقل." if rtl else
                "Focus events are indicators for review, not proof - shuffling and forms reduce copying.",
                {"size": 16, "bold": True, "color": NAVY, "font": ARABIC if rtl else LATIN})]],
             rtl=rtl, anchor=MSO_ANCHOR.MIDDLE, name="Callout text")
    d.footer(s, rtl)
    set_notes(s, ["A desktop application cannot fully prevent cheating: focus events are indicators for review, "
                  "not proof. Shuffling and forms reduce copying. The parser is rule-based, so unusual layouts need "
                  "correction in the review screen."],
              ["لا يستطيع تطبيق سطح المكتب منع الغش بالكامل: أحداث فقدان التركيز مؤشرات للمراجعة وليست دليلاً. "
               "الخلط والنماذج تقلل النقل. المحلل قائم على القواعد، لذا تحتاج التنسيقات غير المعتادة إلى تصحيح في "
               "شاشة المراجعة."])


def verification_slide(d, rtl):
    li = 1 if rtl else 0
    s = d.new("التحقق والاختبار" if rtl else "Verification", rtl=rtl)
    d.lang_pill(s, rtl)
    d.takeaway(s, "نتائج تشغيل الاختبارات الآلية على النظام." if rtl
               else "Results of running the automated test suite.", rtl)
    w = 2.88
    for i, (num, color, labels) in enumerate(STATS):
        x = (SW - MARGIN - w - i * (w + 0.19)) if rtl else (MARGIN + i * (w + 0.19))
        shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, x, 2.05, w, 2.1, fill=TINT[color], radius=0.1, name="Stat %d" % i)
        text_box(s, x, 2.17, w, 1.05, [[(num, {"size": 54, "bold": True, "color": color})]],
                 align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, name="Stat value %d" % i)
        tb = text_box(s, x + 0.15, 3.22, w - 0.3, 0.8,
                      [[(labels[li], {"size": 14, "color": INK, "font": ARABIC if rtl else LATIN})]],
                      rtl=rtl, align=PP_ALIGN.CENTER, name="Stat label %d" % i)
        for p in tb.text_frame.paragraphs:
            p.alignment = PP_ALIGN.CENTER
    cw = 3.9
    for i, pair in enumerate(TESTED):
        head, body = pair[li]
        x = (SW - MARGIN - cw - i * (cw + 0.22)) if rtl else (MARGIN + i * (cw + 0.22))
        card(s, x, 4.45, cw, 1.75, i + 1, head, body, GREEN, rtl)
    d.footer(s, rtl)
    set_notes(s, ["All numbers come from runs of the automated suite: 67 tests passed, the service tests ran on "
                  "both SQLite and PostgreSQL, and the interface tests drove the real windows in both languages."],
              ["كل الأرقام من تشغيل الاختبارات الآلية: نجح 67 اختباراً، واختبارات الخدمات شُغّلت على SQLite وعلى "
               "PostgreSQL، واختبارات الواجهة شغّلت النوافذ الحقيقية باللغتين."])


def closing_slide(d):
    s = d.new("Thank you", dark=True, title_size=44, title_box=(MARGIN + 0.1, 0.65, 6.0, 0.9))
    text_box(s, SW - MARGIN - 6.1, 0.65, 6.0, 0.9,
             [[("شكراً لكم", {"size": 44, "bold": True, "color": PAPER, "font": ARABIC})]], rtl=True,
             name="Arabic thanks")
    text_box(s, MARGIN + 0.1, 1.55, 6.0, 0.5, [[("Questions are welcome.", {"size": 18, "color": ICE})]],
             name="English questions")
    text_box(s, SW - MARGIN - 6.1, 1.55, 6.0, 0.5,
             [[("يسعدنا تلقي أسئلتكم.", {"size": 18, "color": ICE, "font": ARABIC})]], rtl=True,
             name="Arabic questions")
    panel_x, panel_w = MARGIN + 0.1, SW - 2 * MARGIN - 0.2
    shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, panel_x, 2.45, panel_w, 3.9, fill=NAVY2, radius=0.06, name="Run panel")
    text_box(s, panel_x + 0.35, 2.62, 4, 0.45, [[("Try it", {"size": 18, "bold": True, "color": PAPER})]],
             name="Run title")
    text_box(s, panel_x + panel_w - 4.35, 2.62, 4, 0.45,
             [[("جرّب النظام", {"size": 18, "bold": True, "color": PAPER, "font": ARABIC})]], rtl=True,
             name="Run title Arabic")
    for i, (en, cmd, ar) in enumerate(COMMANDS):
        y = 3.2 + i * 0.75
        text_box(s, panel_x + 0.35, y, 2.4, 0.6, [[(en, {"size": 15, "color": ICE})]], anchor=MSO_ANCHOR.MIDDLE,
                 name="Command label %d" % i)
        box = shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, panel_x + 2.75, y, panel_w - 5.5, 0.6, fill="0A1730",
                    radius=0.18, name="Command %d" % i)
        btf = box.text_frame
        btf.vertical_anchor = MSO_ANCHOR.MIDDLE
        btf.margin_left = Inches(0.25)
        btf.word_wrap = False
        fill_frame(btf, [[(cmd, {"size": 14, "color": "E2E8F0", "font": MONO})]], align=PP_ALIGN.LEFT)
        text_box(s, panel_x + panel_w - 2.75, y, 2.4, 0.6, [[(ar, {"size": 15, "color": ICE, "font": ARABIC})]],
                 rtl=True, anchor=MSO_ANCHOR.MIDDLE, name="Command label Arabic %d" % i)
    text_box(s, MARGIN + 0.1, 6.5, 12, 0.4,
             [[("Demo accounts use the password Demo12345 - see README.md for all accounts and setup steps.",
                {"size": 13, "color": "8FA3C7"})]], name="Accounts note")
    set_notes(s, ["The demo environment contains sample courses, examinations and results, and is clearly "
                  "marked as demo data. Full installation steps, PostgreSQL setup and all accounts are in "
                  "README.md."],
              ["بيئة العرض التجريبي تحتوي مقررات وامتحانات ونتائج تجريبية، وهي معلّمة بوضوح كبيانات تجريبية. "
               "خطوات التثبيت وإعداد PostgreSQL وكل الحسابات موجودة في README.md."])


def build():
    diagrams.render_all(DIAGRAMS)
    d = Deck()
    title_slide(d)
    for rtl in (False, True):
        agenda_slide(d, rtl)
    for sec in SECTIONS[:7]:
        for rtl in (False, True):
            section_slide(d, sec, rtl)
    for rtl in (False, True):
        reports_slide(d, rtl)
    for rtl in (False, True):
        section_slide(d, SECTIONS[7], rtl)
    for rtl in (False, True):
        limits_slide(d, rtl)
    for rtl in (False, True):
        verification_slide(d, rtl)
    closing_slide(d)
    cp = d.prs.core_properties
    cp.title = "QMS PRO 2.0 - University Examination Management System"
    cp.subject = "CET111 graduation project"
    cp.language = "en-US"
    d.prs.save(OUT)
    print("Wrote %s (%d slides)" % (OUT, len(d.prs.slides)))


if __name__ == "__main__":
    build()
