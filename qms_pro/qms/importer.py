# -*- coding: utf-8 -*-
"""Local examination import: PDF text extraction, optional local OCR and a rule-based
question parser for Arabic and English examinations.

Nothing here contacts the internet or an AI service. The parser is deterministic:
it segments text using numbering, option markers, section headings and marks
patterns, scores its own confidence and flags anything ambiguous for the instructor.
It NEVER decides a correct answer - an answer is only recorded as a *suggestion* when
the source text explicitly states it, and the instructor must still confirm it.
"""
import io
import os
import re
import json
import hashlib
import unicodedata

from .core import CFG, QMSError, ValidationError, PermissionDenied, require_role, clean, now_str, log

DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
AR_LETTERS = ["أ", "ب", "ج", "د", "هـ", "و", "ز", "ح"]
AR_LETTER_INDEX = {"أ": 0, "ا": 0, "إ": 0, "آ": 0, "ب": 1, "ج": 2, "د": 3, "ه": 4, "هـ": 4, "و": 5, "ز": 6, "ح": 7}
TRUE_WORDS = {"true", "t", "صح", "صحيح", "صواب", "نعم"}
FALSE_WORDS = {"false", "f", "خطأ", "خطا", "غلط", "خاطئ", "لا"}
ARABIC_RE = re.compile("[؀-ۿ]")

# --------------------------------------------------------------------------- patterns
NUM = r"(\d{1,3})"
Q_PATTERNS = [
    re.compile(r"^\s*(?:Q|Question|Ques\.?)\s*" + NUM + r"\s*[:.)\-–]?\s*(.*)$", re.I),
    re.compile(r"^\s*(?:س|سؤال|السؤال)\s*" + NUM + r"\s*[:.)\-–]?\s*(.*)$"),
    re.compile(r"^\s*[\(\[]" + NUM + r"[\)\]]\s*(.+)$"),
    re.compile(r"^\s*" + NUM + r"\s*[.)\-–:]\s+(.+)$"),
    re.compile(r"^\s*" + NUM + r"\s*[.)\-–:]\s*$"),
]
OPT_LATIN = re.compile(r"^\s*[\(\[]?([A-Ha-h])\s*[\)\].:\-–]\s*(.+)$")
OPT_ARABIC = re.compile(r"^\s*[\(\[\)]?(هـ|[أاإآبجدهوزح])\s*[\)\]\(.:\-–]\s*(.+)$")  # '(' = mirrored ')' 
OPT_INLINE = re.compile(r"(?:^|\s)[\(\[]?([A-Ha-h])[\)\].]\s+")
SECTION_RE = re.compile(
    r"^\s*(?:(?:section|part)\s+(?:[A-Z]|\d+|[IVX]+|one|two|three|four)\b.*|"
    r"(?:القسم|الجزء|المجموعة)\s+.+|السؤال\s+(?:الأول|الثاني|الثالث|الرابع|الخامس|السادس)\b.*)$", re.I)
INSTR_RE = re.compile(r"^\s*(?:instructions?|directions?|notes?|تعليمات|ملاحظات?|إرشادات)\s*[:：\-]?\s*(.*)$", re.I)
MARKS_RE = re.compile(r"[\(\[\)]\s*(\d+(?:\.\d+)?)\s*(?:marks?|pts?|points?|درجات|درجة|علامات|علامة)\s*[\)\]\(]",
                      re.I)
ANSWER_RE = re.compile(r"^\s*(?:answer|ans|correct(?:\s+answer)?|key|الإجابة(?:\s+الصحيحة)?|الاجابة(?:\s+الصحيحة)?|"
                       r"الجواب)\s*[:：\-=]\s*(.+)$", re.I)
KEY_HEADER_RE = re.compile(r"^\s*(?:answer\s*key|answers|key|مفتاح\s*الإجابة|مفتاح\s*الاجابة|الإجابات|الاجابات)"
                           r"\s*[:：]?\s*$", re.I)
KEY_PAIR_RE = re.compile(r"(\d{1,3})\s*[.)\-:=]\s*([A-Ha-h]|هـ|[أاإآبجدهوزح]|true|false|صح|خطأ|خطا|T|F)\b", re.I)
TF_HINT_RE = re.compile(r"([\(\)]\s*(?:true\s*/\s*false|t\s*/\s*f|صح\s*(?:/|أو|ام|أم)\s*خطأ)\s*[\(\)]|"
                        r"\b(?:true\s+or\s+false)\b|صح\s+(?:أو|ام|أم)\s+خطأ)", re.I)
TF_SECTION_RE = re.compile(r"(true\s*(?:/|or)\s*false|صح\s*(?:/|أو|أم|ام)?\s*خطأ|ضع\s+علامة)", re.I)
ESSAY_RE = re.compile(r"\b(explain|discuss|describe|compare|justify|analy[sz]e|write|why|how)\b|"
                      r"(اشرح|ناقش|وضح|وضّح|قارن|علل|اكتب|حلل|بيّن|بين)", re.I)
BLANK_RE = re.compile(r"_{3,}|\.{5,}")
PAGE_MARK = "\x00PAGE:"


def normalize_text(text):
    """Normalise extracted text without altering its meaning."""
    text = unicodedata.normalize("NFKC", text or "")          # Arabic presentation forms -> letters
    text = text.replace(" ", " ").replace("‏", "").replace("‎", "").replace("﻿", "")
    text = re.sub("[​-‍⁦-⁩‪-‮]", "", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    text = re.sub(r"[•●▪◦■□➢►]\s*", "", text)
    return text


def _marker_line(line):
    return line.translate(DIGITS)


def _option_index(token):
    token = token.strip()
    if re.match(r"^[A-Ha-h]$", token):
        return ord(token.upper()) - 65
    return AR_LETTER_INDEX.get(token)


def _answer_token_to_index(token):
    t = token.strip().strip(").(").strip()
    low = t.lower()
    if low in TRUE_WORDS:
        return "TRUE"
    if low in FALSE_WORDS:
        return "FALSE"
    idx = _option_index(t[:2] if t.startswith("هـ") else t[:1]) if t else None
    return idx


class ParsedQuestion:
    def __init__(self, number, text, page, section):
        self.number = number
        self.lines = [text] if text else []
        self.options = []        # list of [index, text]
        self.page = page
        self.section = section
        self.marks = None
        self.answer = None       # explicit answer stated in the source (suggestion only)
        self.flags = []
        self.raw = [text] if text else []
        self.type_hint = None

    def text(self):
        return re.sub(r"[ ]{2,}", " ", " ".join(l.strip() for l in self.lines if l.strip())).strip()


def parse_exam_text(text, page_starts=None):
    """Segment raw examination text into questions.

    Returns dict(title, instructions, questions=[...], unassigned=[...], warnings=[...]).
    Every non-empty input line ends up in a question, the title, the instructions or
    the 'unassigned' list - nothing is silently dropped.
    """
    text = normalize_text(text)
    lines = text.split("\n")
    title, instructions, unassigned, warnings = "", [], [], []
    questions, current, section, page = [], None, "", 1
    tf_section = False
    in_key = False
    key_pairs = {}
    last_option = None
    seen_numbers = []
    for raw_line in lines:
        if raw_line.startswith(PAGE_MARK):
            page = int(raw_line[len(PAGE_MARK):])
            continue
        line = raw_line.strip()
        if not line:
            continue
        mline = _marker_line(line)
        # ---- answer key block at the end of the document
        if KEY_HEADER_RE.match(mline):
            in_key = True
            continue
        if in_key:
            pairs = KEY_PAIR_RE.findall(mline)
            if pairs:
                for num, tok in pairs:
                    key_pairs[int(num)] = tok
                continue
            in_key = False
        # ---- explicit answer line for the current question
        m = ANSWER_RE.match(mline)
        if m and current is not None:
            current.answer = m.group(1).strip()
            current.raw.append(line)
            continue
        # ---- section heading
        if SECTION_RE.match(line) and not OPT_ARABIC.match(line):
            section = line[:120]
            tf_section = bool(TF_SECTION_RE.search(line))
            current, last_option = None, None
            continue
        # ---- instructions
        m = INSTR_RE.match(line)
        if m and current is None:
            if m.group(1):
                instructions.append(m.group(1))
            continue
        # ---- question start (a bidi-displaced bracket before the number moves to the end of the line)
        stray = re.match(r"^\s*([\(\)])\s*(?=\d{1,3}\s*[.)\-–:])", mline)
        if stray:
            mline = mline[stray.end():] + stray.group(1)
            line = line[stray.end():] + stray.group(1)
        qm = None
        for pat in Q_PATTERNS:
            qm = pat.match(mline)
            if qm:
                break
        if qm:
            number = int(qm.group(1))
            body = qm.group(2) if qm.lastindex and qm.lastindex >= 2 else ""
            # A digit-started line inside an option list may be a continuation (e.g. "2 + 3 * 4") -
            # treat it as a new question only when numbering is plausible.
            plausible = not seen_numbers or number in (seen_numbers[-1] + 1, 1) or number > seen_numbers[-1]
            if plausible:
                current = ParsedQuestion(number, _orig_body(line, body), page, section)
                if tf_section:
                    current.type_hint = "tf"
                if seen_numbers and number != seen_numbers[-1] + 1 and number != 1:
                    current.flags.append("Numbering jumps from %d to %d - check for missing questions."
                                         % (seen_numbers[-1], number))
                if number in seen_numbers and number != 1:
                    current.flags.append("Question number %d appears more than once." % number)
                seen_numbers.append(number)
                questions.append(current)
                last_option = None
                continue
        # ---- options
        if current is not None:
            inline = OPT_INLINE.findall(mline)
            if len(inline) >= 2 and OPT_INLINE.match(" " + mline):
                parts = re.split(r"(?:^|\s)[\(\[]?([A-Ha-h])[\)\].]\s+", mline)
                for i in range(1, len(parts) - 1, 2):
                    current.options.append([ord(parts[i].upper()) - 65, parts[i + 1].strip()])
                current.raw.append(line)
                last_option = current.options[-1]
                continue
            om = OPT_LATIN.match(mline) or OPT_ARABIC.match(line)
            if om:
                idx = _option_index(om.group(1))
                if idx is not None and (not current.options or idx == current.options[-1][0] + 1 or
                                        (idx == 0 and not current.options)):
                    current.options.append([idx, om.group(2).strip()])
                    current.raw.append(line)
                    last_option = current.options[-1]
                    continue
            if last_option is not None:
                last_option[1] += " " + line
                current.raw.append(line)
                continue
            current.lines.append(line)
            current.raw.append(line)
            continue
        # ---- text before the first question
        if not questions:
            if not title and len(line) <= 120:
                title = line
            else:
                instructions.append(line)
        else:
            unassigned.append({"page": page, "text": line})
    for q in questions:
        if q.number in key_pairs and not q.answer:
            q.answer = key_pairs[q.number]
    out = [_finish(q) for q in questions]
    if not out:
        warnings.append("No numbered questions were recognised. Check the text format (e.g. '1.', 'Q1:', 'س1:').")
    if key_pairs:
        warnings.append("An answer key section was found in the source. Its answers are shown as suggestions only "
                        "- confirm every correct answer yourself.")
    return {"title": title, "instructions": "\n".join(instructions), "questions": out, "unassigned": unassigned,
            "warnings": warnings}


def _orig_body(line, body_digits):
    """Return the question body from the original line (keeps Arabic digits inside the text)."""
    if not body_digits:
        return ""
    idx = len(line) - len(body_digits)
    return line[idx:] if idx >= 0 else body_digits


def _finish(q):
    text = q.text()
    marks = None
    m = MARKS_RE.search(text)
    if m:
        marks = float(m.group(1))
        text = (text[:m.start()] + text[m.end():]).strip()
    for o in q.options:
        mm = MARKS_RE.search(o[1])
        if mm and marks is None:
            marks = float(mm.group(1))
            o[1] = (o[1][:mm.start()] + o[1][mm.end():]).strip()
    flags = list(q.flags)
    confidence = 1.0
    option_texts = [o[1].strip() for o in q.options]
    lowered = [t.lower().strip(" .") for t in option_texts]
    if TF_HINT_RE.search(text):
        text = TF_HINT_RE.sub("", text).strip(" -:")
        qtype = "tf"
    elif q.options and len(q.options) == 2 and lowered[0] in TRUE_WORDS and lowered[1] in FALSE_WORDS:
        qtype = "tf"
    elif q.options:
        qtype = "mcq"
    elif q.type_hint == "tf" and not ESSAY_RE.search(text):
        qtype = "tf"
    elif BLANK_RE.search(text):
        qtype = "short"
        flags.append("Fill-in-the-blank detected: add the accepted answer(s).")
        confidence -= 0.15
    elif ESSAY_RE.search(text):
        qtype = "essay"
        if q.type_hint == "tf":
            flags.append("Found inside a True/False section but worded as an open question - imported as essay.")
            confidence -= 0.2
    else:
        qtype = "essay"
        flags.append("No answer options found - imported as an essay question. Change the type if needed.")
        confidence -= 0.3
    if qtype == "tf" and not q.options:
        is_ar = bool(ARABIC_RE.search(text))
        option_texts = ["صح", "خطأ"] if is_ar else ["True", "False"]
    if qtype == "mcq":
        idxs = [o[0] for o in q.options]
        if idxs != list(range(len(idxs))):
            flags.append("Option letters are not consecutive - check for missing or merged options.")
            confidence -= 0.25
        if len(q.options) < 2:
            flags.append("Only one option was found.")
            confidence -= 0.35
        if len(q.options) > 6:
            flags.append("More than six options - check whether two questions were merged.")
            confidence -= 0.2
        if len(set(lowered)) != len(lowered):
            flags.append("Two options have the same text.")
            confidence -= 0.2
    if len(text) < 8:
        flags.append("Question text is very short - check the extraction.")
        confidence -= 0.25
    if re.search(r"\s\d{1,3}[.)]\s+\S", text.translate(DIGITS)) and len(text) > 60:
        flags.append("The text contains another number marker - two questions may have been merged.")
        confidence -= 0.2
    suggestion = ""
    if q.answer:
        tok = _answer_token_to_index(q.answer)
        if tok == "TRUE" and qtype == "tf":
            suggestion = option_texts[0]
        elif tok == "FALSE" and qtype == "tf":
            suggestion = option_texts[1]
        elif isinstance(tok, int) and tok < len(option_texts):
            suggestion = "%s) %s" % (chr(65 + tok), option_texts[tok])
        else:
            suggestion = q.answer
        flags.append("The source states an answer (%s). It is NOT applied automatically - confirm it." % suggestion)
    return {"number": q.number, "text": text, "type": qtype, "options": option_texts, "marks": marks,
            "section": q.section, "page": q.page, "source_answer": suggestion,
            "confidence": round(max(0.05, min(1.0, confidence)), 2), "flags": flags, "raw": "\n".join(q.raw)}


# --------------------------------------------------------------------------- PDF + OCR
def ocr_status():
    """Is local OCR (pytesseract + Tesseract binary) available?"""
    try:
        import pytesseract
    except ImportError:
        return {"available": False, "languages": [], "message": "pytesseract is not installed (pip install "
                                                                "pytesseract) - scanned pages cannot be read."}
    try:
        langs = pytesseract.get_languages(config="")
    except Exception:
        return {"available": False, "languages": [], "message": "The Tesseract OCR program is not installed or not on "
                                                                "PATH - scanned pages cannot be read."}
    msg = "Tesseract OCR available (%s)." % ", ".join(sorted(langs))
    if "ara" not in langs:
        msg += " Arabic language data (ara) is missing - Arabic scans will be poor."
    return {"available": True, "languages": sorted(langs), "message": msg}


def extract_pdf(data, use_ocr=True, max_pages=300):
    """Extract text per page from PDF bytes. Returns dict(pages=[...], ocr_used, warnings)."""
    if not data[:5].startswith(b"%PDF-"):
        raise ValidationError("The file is not a PDF document.")
    pages, warnings, ocr_used = [], [], False
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            fitz = None
    if fitz is not None:
        try:
            doc = fitz.open(stream=data, filetype="pdf")
        except Exception:
            raise ValidationError("The PDF could not be opened (it may be damaged or password-protected).")
        if doc.needs_pass:
            raise ValidationError("The PDF is password-protected. Remove the password and try again.")
        if doc.page_count > max_pages:
            raise ValidationError("The PDF has %d pages; the limit is %d." % (doc.page_count, max_pages))
        ocr = ocr_status() if use_ocr else {"available": False}
        for i, page in enumerate(doc, start=1):
            text, reordered = _best_page_text(page)
            if reordered:
                warnings.append("Page %d: Arabic text was stored in visual order and has been re-ordered - "
                                "check the extracted wording." % i)
            method = "text"
            if len(text.strip()) < 15:
                if ocr["available"]:
                    try:
                        text = _ocr_page(page, ocr["languages"])
                        method, ocr_used = "ocr", True
                        if len(text.strip()) < 15:
                            warnings.append("Page %d: OCR found almost no text - the page may be blank or "
                                            "unreadable." % i)
                    except Exception as exc:  # pragma: no cover - depends on the local OCR install
                        log.exception("OCR failed on page %d", i)
                        warnings.append("Page %d: OCR failed (%s)." % (i, exc.__class__.__name__))
                else:
                    warnings.append("Page %d has no selectable text (probably scanned). %s" % (
                        i, "Install Tesseract OCR to read scanned pages, or paste the text instead."
                        if use_ocr else "OCR was turned off."))
            pages.append({"page": i, "text": text, "method": method})
        return {"pages": pages, "ocr_used": ocr_used, "warnings": warnings, "engine": "PyMuPDF"}
    try:  # fallbacks without PyMuPDF
        import pdfplumber
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for i, page in enumerate(pdf.pages, start=1):
                text = page.extract_text() or ""
                if len(text.strip()) < 15:
                    warnings.append("Page %d has no selectable text; OCR needs PyMuPDF installed." % i)
                pages.append({"page": i, "text": text, "method": "text"})
        return {"pages": pages, "ocr_used": False, "warnings": warnings, "engine": "pdfplumber"}
    except ImportError:
        pass
    try:
        from pypdf import PdfReader
    except ImportError:
        raise QMSError("No PDF library is installed. Run: pip install pymupdf (or pdfplumber / pypdf).")
    reader = PdfReader(io.BytesIO(data))
    for i, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        if len(text.strip()) < 15:
            warnings.append("Page %d has no selectable text." % i)
        pages.append({"page": i, "text": text, "method": "text"})
    return {"pages": pages, "ocr_used": False, "warnings": warnings, "engine": "pypdf"}


def _structure_score(text):
    """Score a candidate reading order: numbering/option markers at line starts plus Arabic
    word-shape evidence (logical order: words start with 'ال' and end with 'ة'/'اء'/'ى')."""
    score = 0
    norm = normalize_text(text)
    for line in norm.split("\n"):
        m = _marker_line(line.strip())
        if any(p.match(m) for p in Q_PATTERNS[:4]):
            score += 2
        elif OPT_LATIN.match(m) or OPT_ARABIC.match(line.strip()):
            score += 1
    for word in re.findall("[\u0621-\u064A]{3,}", norm):
        if word.startswith("ال") or word.endswith(("ة", "اء", "ى")):
            score += 1
        if word.endswith("لا") or word.startswith(("ة", "ءا", "ى")):
            score -= 1
    return score


def _best_page_text(page):
    """Return (text, reordered). Arabic pages are tried in several reading orders."""
    sorted_text = page.get_text("text", sort=True) or ""
    if not ARABIC_RE.search(normalize_text(sorted_text)):
        return sorted_text, False
    plain = page.get_text("text") or ""
    candidates = [(plain, False, 3), (sorted_text, False, 2)]
    try:
        from bidi.algorithm import get_display
        for base, pref in ((plain, 1), (sorted_text, 0)):
            candidates.append(("\n".join(get_display(line, base_dir="R") for line in base.split("\n")), True, pref))
    except ImportError:
        pass
    best = max(candidates, key=lambda c: (_structure_score(c[0]), c[2]))
    return best[0], best[1]


def _ocr_page(page, languages):
    import pytesseract
    from PIL import Image
    pix = page.get_pixmap(dpi=300)
    img = Image.open(io.BytesIO(pix.tobytes("png")))
    lang = "+".join([l for l in ("ara", "eng") if l in languages]) or "eng"
    return pytesseract.image_to_string(img, lang=lang)


def pages_to_text(pages):
    return "\n".join("%s%d\n%s" % (PAGE_MARK, p["page"], p["text"]) for p in pages)


# --------------------------------------------------------------------------- service
class ImportService:
    """Creates import batches and DRAFT questions (answer keys are never set here)."""

    def __init__(self, db, logs, access, questions):
        self.db = db
        self.logs = logs
        self.access = access
        self.questions = questions

    def ocr_status(self, actor):
        require_role(actor, "admin", "instructor")
        return ocr_status()

    def preview_text(self, actor, text):
        """Parse without saving (used for the live analysis preview)."""
        require_role(actor, "admin", "instructor")
        return parse_exam_text(text)

    def analyze_text(self, actor, course_id, text, title=""):
        self.access.require_teach(actor, course_id)
        text = (text or "").strip()
        if len(text) < 10:
            raise ValidationError("Paste the examination text first.")
        if len(text) > 400000:
            raise ValidationError("The text is too long (limit 400,000 characters).")
        parsed = parse_exam_text(text)
        return self._store(actor, course_id, "text", title or parsed["title"] or "Pasted examination", text, parsed,
                           page_count=0)

    def analyze_pdf(self, actor, course_id, filename, data, use_ocr=True):
        self.access.require_teach(actor, course_id)
        filename = os.path.basename(clean(filename, 200)) or "exam.pdf"
        if not filename.lower().endswith(".pdf"):
            raise ValidationError("Only PDF files can be uploaded.")
        if not isinstance(data, (bytes, bytearray)) or not data:
            raise ValidationError("The uploaded file is empty.")
        if len(data) > CFG.max_upload_mb * 1024 * 1024:
            raise ValidationError("The PDF is larger than %d MB." % CFG.max_upload_mb)
        result = extract_pdf(bytes(data), use_ocr=use_ocr)
        digest = hashlib.sha256(data).hexdigest()
        os.makedirs(CFG.upload_dir, exist_ok=True)
        stored = os.path.join(CFG.upload_dir, digest + ".pdf")
        if not os.path.exists(stored):
            with open(stored, "wb") as fh:
                fh.write(data)
        text = pages_to_text(result["pages"])
        parsed = parse_exam_text(text)
        parsed["warnings"] = result["warnings"] + parsed["warnings"]
        if result["ocr_used"]:
            parsed["warnings"].append("Some pages were read with OCR - check those questions carefully.")
        batch_id = self._store(actor, course_id, "pdf", parsed["title"] or filename, text.replace(PAGE_MARK, "--- page "),
                               parsed, filename=filename, stored=stored, sha=digest,
                               page_count=len(result["pages"]), ocr_used=result["ocr_used"])
        return batch_id

    def _store(self, actor, course_id, source, title, raw, parsed, filename="", stored="", sha="", page_count=0,
               ocr_used=False):
        unassigned = "\n".join("[p.%d] %s" % (u["page"], u["text"]) for u in parsed["unassigned"])
        warnings = list(parsed["warnings"])
        if parsed["unassigned"]:
            warnings.append("%d line(s) could not be attached to a question - see 'Unassigned text'."
                            % len(parsed["unassigned"]))
        with self.db.transaction():
            batch_id = self.db.insert(
                "INSERT INTO import_batches (course_id, instructor_id, source_type, filename, stored_path, sha256, "
                "page_count, ocr_used, title, instructions, raw_text, warnings, unassigned_text, status, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'review',?)",
                (course_id, actor["id"], source, filename, stored, sha, page_count, 1 if ocr_used else 0,
                 clean(title, 200), parsed["instructions"][:4000], raw[:400000], json.dumps(warnings, ensure_ascii=False),
                 unassigned, now_str()))
            for pos, q in enumerate(parsed["questions"]):
                qid = self.db.insert(
                    "INSERT INTO questions (course_id, question_type, question_text, topic, section, difficulty, marks, "
                    "status, key_verified, source, import_batch_id, source_page, source_number, source_answer, "
                    "confidence, review_flags, raw_text, position, creator_id, created_at) VALUES "
                    "(?,?,?,?,?,'Medium',?,'draft',0,?,?,?,?,?,?,?,?,?,?,?)",
                    (course_id, q["type"], q["text"] or "(empty - edit me)", q["section"][:80] or "General",
                     q["section"], q["marks"] or 1, source, batch_id, q["page"], str(q["number"]),
                     q["source_answer"], q["confidence"], json.dumps(q["flags"], ensure_ascii=False), q["raw"][:4000],
                     pos, actor["id"], now_str()))
                for opos, otext in enumerate(q["options"]):
                    self.db.execute("INSERT INTO question_options (question_id, position, option_text, is_correct) "
                                    "VALUES (?,?,?,0)", (qid, opos, otext[:1000]))
            self.logs.log(actor, "EXAM_IMPORTED", "import", batch_id, "%s: %d question(s) extracted from %s"
                          % (source, len(parsed["questions"]), filename or "pasted text"))
        return batch_id

    def _batch(self, actor, batch_id):
        b = self.db.one("SELECT b.*, c.code AS course_code, c.name AS course_name FROM import_batches b "
                        "LEFT JOIN courses c ON c.id=b.course_id WHERE b.id=?", (batch_id,))
        if not b:
            raise QMSError("Import not found.")
        if actor["role"] != "admin" and b["instructor_id"] != actor["id"]:
            raise PermissionDenied("This import belongs to another instructor.")
        return b

    def batches(self, actor, course_id=None):
        require_role(actor, "admin", "instructor")
        sql = ("SELECT b.id, b.course_id, b.source_type, b.filename, b.title, b.page_count, b.ocr_used, b.status, "
               "b.created_at, c.code AS course_code, "
               "(SELECT COUNT(*) FROM questions q WHERE q.import_batch_id=b.id AND q.status<>'archived') AS total, "
               "(SELECT COUNT(*) FROM questions q WHERE q.import_batch_id=b.id AND q.status='approved') AS approved "
               "FROM import_batches b LEFT JOIN courses c ON c.id=b.course_id WHERE 1=1")
        params = []
        if actor["role"] != "admin":
            sql += " AND b.instructor_id=?"
            params.append(actor["id"])
        if course_id:
            sql += " AND b.course_id=?"
            params.append(course_id)
        return self.db.query(sql + " ORDER BY b.id DESC", params)

    def batch(self, actor, batch_id):
        b = self._batch(actor, batch_id)
        b["warnings"] = json.loads(b["warnings"] or "[]")
        b["questions"] = self.questions.list(actor, status="All", batch_id=batch_id)
        b["summary"] = self.summary(b["questions"])
        return b

    @staticmethod
    def summary(questions):
        return {"total": len(questions), "approved": sum(1 for q in questions if q["status"] == "approved"),
                "missing_key": sum(1 for q in questions if q["key_problems"]),
                "needs_review": sum(1 for q in questions if q["confidence"] < 0.7 or q["review_flags"])}

    def add_question(self, actor, batch_id):
        b = self._batch(actor, batch_id)
        pos = self.db.scalar("SELECT COALESCE(MAX(position), -1) + 1 FROM questions WHERE import_batch_id=?",
                             (batch_id,), 0)
        qid = self.db.insert("INSERT INTO questions (course_id, question_type, question_text, status, source, "
                             "import_batch_id, position, creator_id, created_at, review_flags) VALUES "
                             "(?,?,?,'draft','manual',?,?,?,?,?)",
                             (b["course_id"], "mcq", "New question", batch_id, pos, actor["id"], now_str(),
                              json.dumps(["Added manually during review."])))
        for i in range(4):
            self.db.execute("INSERT INTO question_options (question_id, position, option_text, is_correct) "
                            "VALUES (?,?,?,0)", (qid, i, "Option %s" % chr(65 + i)))
        return qid

    def approve_pool(self, actor, batch_id):
        """Approve the whole extracted pool: every question must be individually verified first."""
        b = self.batch(actor, batch_id)
        pending = [q for q in b["questions"] if q["status"] != "approved"]
        if not b["questions"]:
            raise ValidationError("This import has no questions.")
        if pending:
            raise ValidationError("%d question(s) are not verified yet. Open each one, set the correct answer and "
                                  "press 'Save & Verify' (or delete it)." % len(pending))
        self.db.execute("UPDATE import_batches SET status='approved', approved_at=? WHERE id=?", (now_str(), batch_id))
        self.logs.log(actor, "QUESTION_POOL_APPROVED", "import", batch_id, "%d question(s)" % len(b["questions"]))
        return [q["id"] for q in b["questions"]]

    def delete_batch(self, actor, batch_id):
        b = self.batch(actor, batch_id)
        for q in b["questions"]:
            if q["status"] == "draft":
                self.questions.delete(actor, q["id"])
        self.db.execute("DELETE FROM import_batches WHERE id=? AND NOT EXISTS (SELECT 1 FROM questions WHERE "
                        "import_batch_id=?)", (batch_id, batch_id))
        self.logs.log(actor, "IMPORT_DELETED", "import", batch_id, b["title"])
