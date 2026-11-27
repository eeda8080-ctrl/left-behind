# -*- coding: utf-8 -*-
"""Diagram engine for the QMS PRO deck: matplotlib, exact inch coordinates, 300 dpi PNG.

Shapes are placed in a coordinate system measured in inches, and every arrow is attached
to a box edge, so arrows always meet their shapes exactly. The Arabic diagrams are mirrored so
that they read right-to-left.

Arabic labels: older matplotlib versions draw Arabic letters isolated and left-to-right, so
the text must be reshaped and reordered first (arabic-reshaper + python-bidi). Newer versions
(with text shaping) do this themselves, and reordering the text a second time would reverse
it. `renderer_shapes_arabic()` renders a test word both ways and compares the pixels, so the
right method is chosen automatically on any installation.
"""
import os

import arabic_reshaper
from bidi.algorithm import get_display
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch, Polygon, FancyArrowPatch, Circle  # noqa: E402

plt.rcParams["font.family"] = ["Noto Sans", "Noto Sans Arabic", "DejaVu Sans"]

NAVY, BLUE, VIOLET, CYAN, GREEN = "#0B1F3A", "#2563EB", "#7C3AED", "#0E7490", "#15803D"
AMBER, RED, MUTED, TINT, LINE = "#B45309", "#B91C1C", "#5B6475", "#F2F5FB", "#C9D2E3"
TINTS = {BLUE: "#E8F0FE", VIOLET: "#F1EAFE", CYAN: "#E3F4F7", GREEN: "#E7F5EC", AMBER: "#FDF1E2", RED: "#FDECEC",
         NAVY: "#E6EAF2", MUTED: "#EEF0F4"}


def _render_pixels(text):
    import numpy as np
    fig = plt.figure(figsize=(1.6, 0.5), dpi=100)
    fig.text(0.5, 0.5, text, ha="center", va="center", fontsize=20)
    fig.canvas.draw()
    pixels = np.asarray(fig.canvas.buffer_rgba()).copy()
    plt.close(fig)
    return pixels


_NATIVE = None


def renderer_shapes_arabic():
    """True when matplotlib joins and orders Arabic itself (logical text renders like pre-shaped text)."""
    global _NATIVE
    if _NATIVE is None:
        word = "سلام عليكم"
        _NATIVE = bool((_render_pixels(word) == _render_pixels(arabic_reshaper.reshape(word))).all())
    return _NATIVE


def shape_ar(text):
    """Arabic text as the renderer needs it: unchanged if it shapes natively, else reshaped + bidi-reordered."""
    if renderer_shapes_arabic():
        # RIGHT-TO-LEFT MARK: an RTL base direction, so a line that starts with a Latin
        # term (e.g. "PBKDF2 ...") still reads from the right
        return "\n".join("\u200f" + line for line in text.split("\n"))
    return "\n".join(get_display(arabic_reshaper.reshape(line)) for line in text.split("\n"))


class Diagram:
    def __init__(self, w, h, rtl=False):
        self.W, self.H, self.rtl = w, h, rtl
        self.fig = plt.figure(figsize=(w, h), dpi=300)
        self.ax = self.fig.add_axes([0, 0, 1, 1])
        self.ax.set_xlim(0, w)
        self.ax.set_ylim(0, h)
        self.ax.axis("off")
        self.boxes = {}

    # coordinates are given for the English (left-to-right) layout and mirrored for Arabic
    def _x(self, x, w=0):
        return self.W - x - w if self.rtl else x

    def _t(self, text):
        return shape_ar(text) if self.rtl else text

    def box(self, key, x, y, w, h, text, color=BLUE, filled=False, size=10, bold=False, sub=None, radius=0.12):
        X = self._x(x, w)
        fc = color if filled else TINTS.get(color, TINT)
        tc = "#FFFFFF" if filled else NAVY
        self.ax.add_patch(FancyBboxPatch((X, y), w, h, boxstyle="round,pad=0,rounding_size=%s" % radius,
                                         fc=fc, ec=color, lw=1.6, zorder=2))
        if sub:
            self.ax.text(X + w / 2, y + h * 0.62, self._t(text), ha="center", va="center", fontsize=size,
                         color=tc, fontweight="bold" if bold else "normal", zorder=3, linespacing=1.25)
            self.ax.text(X + w / 2, y + h * 0.27, self._t(sub), ha="center", va="center", fontsize=size - 2,
                         color="#E8EEFF" if filled else MUTED, zorder=3, linespacing=1.2)
        else:
            self.ax.text(X + w / 2, y + h / 2, self._t(text), ha="center", va="center", fontsize=size,
                         color=tc, fontweight="bold" if bold else "normal", zorder=3, linespacing=1.25)
        self.boxes[key] = (X, y, w, h, "box")
        return key

    def container(self, x, y, w, h, title, color=NAVY, size=10.5):
        X = self._x(x, w)
        self.ax.add_patch(FancyBboxPatch((X, y), w, h, boxstyle="round,pad=0,rounding_size=0.18", fc="#FFFFFF",
                                         ec=color, lw=1.4, ls=(0, (4, 3)), zorder=1))
        tx = X + w - 0.18 if self.rtl else X + 0.18
        self.ax.text(tx, y + h - 0.2, self._t(title), ha="right" if self.rtl else "left", va="top",
                     fontsize=size, color=color, fontweight="bold", zorder=3)

    def diamond(self, key, x, y, w, h, text, color=AMBER, size=9.5):
        X = self._x(x, w)
        pts = [(X + w / 2, y + h), (X + w, y + h / 2), (X + w / 2, y), (X, y + h / 2)]
        self.ax.add_patch(Polygon(pts, closed=True, fc=TINTS[color], ec=color, lw=1.6, zorder=2))
        self.ax.text(X + w / 2, y + h / 2, self._t(text), ha="center", va="center", fontsize=size, color=NAVY,
                     fontweight="bold", zorder=3, linespacing=1.2)
        self.boxes[key] = (X, y, w, h, "diamond")

    def anchor(self, key, side):
        """side in English terms (l/r/t/b); l and r swap automatically in RTL."""
        X, y, w, h, _kind = self.boxes[key]
        if ":" in side:      # "t:4.1" / "b:4.1" = point on the top/bottom edge at English x
            side, px = side.split(":")
            return (self._x(float(px)), y + h if side == "t" else y)
        if self.rtl and side in ("l", "r"):
            side = "r" if side == "l" else "l"
        return {"l": (X, y + h / 2), "r": (X + w, y + h / 2), "t": (X + w / 2, y + h), "b": (X + w / 2, y)}[side]

    def arrow(self, a, b, color=MUTED, label=None, via=None, dashed=False, lw=1.6, label_pos=0.5, label_dy=0.13):
        """Arrow from anchor a=(key, side) to b=(key, side); optional elbow points `via` (English coords)."""
        p0, p1 = self.anchor(*a), self.anchor(*b)
        pts = [p0] + [(self._x(px), py) for px, py in (via or [])] + [p1]
        ls = (0, (4, 3)) if dashed else "-"
        for (x0, y0), (x1, y1) in zip(pts[:-2], pts[1:-1]):
            self.ax.plot([x0, x1], [y0, y1], color=color, lw=lw, ls=ls, zorder=1.5, solid_capstyle="butt")
        self.ax.add_patch(FancyArrowPatch(pts[-2], pts[-1], arrowstyle="-|>,head_length=7,head_width=4.5",
                                          color=color, lw=lw, ls=ls, shrinkA=0, shrinkB=1.5, zorder=1.6,
                                          mutation_scale=1))
        if label:
            i = max(0, min(len(pts) - 2, int((len(pts) - 1) * label_pos)))
            (x0, y0), (x1, y1) = pts[i], pts[i + 1]
            self.ax.text((x0 + x1) / 2, (y0 + y1) / 2 + label_dy, self._t(label), ha="center", va="bottom",
                         fontsize=8.5, color=color, fontweight="bold", zorder=4,
                         bbox=dict(boxstyle="round,pad=0.18", fc="#FFFFFF", ec="none"))

    def badge(self, x, y, text, color=RED, r=0.17, size=10):
        X = self._x(x)
        self.ax.add_patch(Circle((X, y), r, fc=color, ec="#FFFFFF", lw=1.5, zorder=5))
        self.ax.text(X, y, text, ha="center", va="center", color="#FFFFFF", fontsize=size, fontweight="bold",
                     zorder=6)

    def note(self, x, y, text, color=MUTED, size=8.5, ha="center", bold=False):
        if self.rtl:
            ha = {"left": "right", "right": "left"}.get(ha, ha)
        self.ax.text(self._x(x), y, self._t(text), ha=ha, va="center", fontsize=size, color=color,
                     fontweight="bold" if bold else "normal", zorder=4, linespacing=1.25)

    def save(self, path):
        self.fig.savefig(path, dpi=300, facecolor="#FFFFFF")
        plt.close(self.fig)
        return path


# =============================================================================
# The deck's diagrams. `L` picks the English or Arabic label.
# =============================================================================
def architecture(path, rtl):
    L = (lambda en, ar: ar if rtl else en)
    d = Diagram(7.4, 4.7, rtl)
    d.container(0.15, 0.15, 2.45, 4.4, L("Desktop clients (Tkinter)", "تطبيقات سطح المكتب"), BLUE)
    for i, (en, ar) in enumerate((("Administrator", "مسؤول النظام"), ("Instructor", "عضو هيئة التدريس"),
                                  ("Student", "الطالب"))):
        d.box("c%d" % i, 0.4, 3.2 - i * 1.25, 1.95, 0.85, L(en, ar), BLUE, sub=L("main.py --server URL",
                                                                                     "main.py --server URL"))
    d.container(3.25, 0.15, 2.45, 4.4, L("Central server", "الخادم المركزي"), VIOLET)
    d.box("api", 3.5, 3.05, 1.95, 1.0, L("FastAPI", "FastAPI"), VIOLET, filled=True, bold=True,
          sub=L("sessions · rate limit\nRPC whitelist", "جلسات · حد للمحاولات\nقائمة إجراءات مسموحة"))
    d.box("svc", 3.5, 1.55, 1.95, 1.05, L("Services", "طبقة الخدمات"), VIOLET, bold=True,
          sub=L("roles · isolation\ngrading · forms", "الأدوار · العزل\nالتصحيح · النماذج"))
    d.box("dbl", 3.5, 0.4, 1.95, 0.75, L("Database adapter", "محوّل قاعدة البيانات"), VIOLET, size=9.5)
    d.box("db", 6.05, 1.5, 1.2, 1.6, L("PostgreSQL\n(central)", "PostgreSQL\n(مركزية)"), GREEN, filled=True,
          bold=True, size=9.5)
    for i in range(3):   # the three clients share one bus line into the API
        cy = 3.2 - i * 1.25 + 0.425
        d.arrow(("c%d" % i, "r"), ("api", "l"), color=BLUE, via=[(2.9, cy), (2.9, 3.55)])
    d.note(2.925, 0.62, "HTTP\nJSON", BLUE, 8, bold=True)
    d.arrow(("api", "b"), ("svc", "t"), color=VIOLET)
    d.arrow(("svc", "b"), ("dbl", "t"), color=VIOLET)
    d.arrow(("dbl", "r"), ("db", "b"), color=GREEN, via=[(6.65, 0.775)])
    return d.save(path)


def modes(path, rtl):
    L = (lambda en, ar: ar if rtl else en)
    d = Diagram(7.4, 4.3, rtl)
    d.container(0.1, 0.1, 2.9, 4.1, L("Local mode - one computer", "الوضع المحلي - جهاز واحد"), CYAN)
    d.box("app", 0.45, 2.55, 2.2, 0.85, L("Desktop app", "تطبيق سطح المكتب"), CYAN, filled=True, bold=True)
    d.box("svc", 0.45, 1.45, 2.2, 0.7, L("Services (in-process)", "الخدمات (داخل التطبيق)"), CYAN)
    d.box("sql", 0.45, 0.35, 2.2, 0.7, L("SQLite file qms.db", "ملف SQLite qms.db"), GREEN)
    d.arrow(("app", "b"), ("svc", "t"), CYAN)
    d.arrow(("svc", "b"), ("sql", "t"), GREEN)
    d.container(3.3, 0.1, 4.0, 4.1, L("Server mode - many devices", "وضع الخادم - أجهزة متعددة"), VIOLET)
    for i in range(3):
        d.box("pc%d" % i, 3.55 + i * 1.22, 2.75, 1.05, 0.65, L("Client %d" % (i + 1), "جهاز %d" % (i + 1)), BLUE,
              size=9.5)
    d.box("srv", 3.95, 1.45, 3.0, 0.75, L("QMS PRO server (FastAPI)", "خادم QMS PRO (FastAPI)"), VIOLET,
          filled=True, bold=True)
    d.box("pg", 4.45, 0.35, 2.0, 0.7, L("PostgreSQL", "PostgreSQL"), GREEN)
    for i in range(3):
        d.arrow(("pc%d" % i, "b"), ("srv", "t:%.3f" % (3.55 + i * 1.22 + 0.525)), BLUE)
    d.arrow(("srv", "b"), ("pg", "t"), GREEN)
    return d.save(path)


def isolation(path, rtl):
    L = (lambda en, ar: ar if rtl else en)
    d = Diagram(7.4, 4.5, rtl)
    d.container(0.1, 0.1, 3.4, 4.3, L("Course CS101", "مقرر CS101"), BLUE)
    d.container(3.9, 0.1, 3.4, 4.3, L("Course IS210", "مقرر IS210"), VIOLET)
    d.box("ia", 0.45, 2.95, 2.7, 0.75, L("Instructor A", "عضو هيئة التدريس أ"), BLUE, filled=True, bold=True)
    d.box("ea", 0.45, 1.75, 2.7, 0.7, L("CS101 exams & questions", "امتحانات وأسئلة CS101"), BLUE)
    d.box("sa", 0.45, 0.4, 1.25, 0.8, L("Student A", "الطالب أ"), CYAN, size=9.5)
    d.box("sb", 1.9, 0.4, 1.25, 0.8, L("Student B", "الطالب ب"), CYAN, size=9.5)
    d.box("ib", 4.25, 2.95, 2.7, 0.75, L("Instructor B", "عضو هيئة التدريس ب"), VIOLET, filled=True, bold=True)
    d.box("eb", 4.25, 1.75, 2.7, 0.7, L("IS210 exams & questions", "امتحانات وأسئلة IS210"), VIOLET)
    d.arrow(("ia", "b"), ("ea", "t"), GREEN, label=L("manages", "يدير"))
    d.arrow(("ib", "b"), ("eb", "t"), GREEN, label=L("manages", "يدير"))
    d.arrow(("sa", "t"), ("ea", "b:1.075"), GREEN, lw=1.4)
    d.arrow(("sb", "t"), ("ea", "b:2.525"), GREEN, lw=1.4)
    d.arrow(("ia", "r"), ("eb", "l"), RED, dashed=True, via=[(3.7, 3.325), (3.7, 2.1)])
    d.badge(3.7, 2.7, "X", RED)
    d.note(5.6, 0.85, L("Server-side checks on every call:\nrole · course · ownership",
                        "تحقق على الخادم في كل طلب:\nالدور · المقرر · الملكية"), NAVY, 9, bold=True)
    return d.save(path)


def import_flow(path, rtl):
    L = (lambda en, ar: ar if rtl else en)
    d = Diagram(7.4, 4.7, rtl)
    d.box("pdf", 0.1, 3.55, 1.6, 0.8, L("PDF upload", "رفع ملف PDF"), BLUE, filled=True, bold=True)
    d.box("txt", 0.1, 2.35, 1.6, 0.8, L("Pasted text", "نص ملصوق"), BLUE, filled=True, bold=True)
    d.box("ext", 2.15, 3.55, 1.7, 0.8, L("Text extraction", "استخراج النص"), BLUE, sub=L("PyMuPDF", "PyMuPDF"))
    d.diamond("scan", 4.3, 3.35, 1.45, 1.2, L("Scanned\npage?", "صفحة\nممسوحة؟"))
    d.box("ocr", 6.05, 3.55, 1.25, 0.8, L("Local OCR", "تعرف ضوئي"), AMBER, sub=L("Tesseract", "Tesseract"))
    d.box("norm", 2.15, 2.35, 1.7, 0.8, L("Normalise text", "تهيئة النص"), CYAN,
          sub=L("digits · RTL order", "الأرقام · اتجاه النص"))
    d.box("parse", 2.15, 1.05, 3.6, 0.85, L("Rule-based parser", "محلل يعتمد على قواعد"), VIOLET, filled=True,
          bold=True, sub=L("numbering · options · T/F · marks · sections", "الترقيم · الخيارات · صح/خطأ · الدرجات"))
    d.box("draft", 2.15, 0.05, 3.6, 0.7, L("Draft questions - no answer key", "أسئلة مسودة - بلا مفتاح إجابة"),
          RED, bold=True, size=9.5)
    d.box("rev", 6.05, 0.05, 1.25, 0.7, L("Review", "المراجعة"), GREEN, filled=True, bold=True)
    d.arrow(("pdf", "r"), ("ext", "l"), BLUE)
    d.arrow(("ext", "r"), ("scan", "l"), BLUE)
    d.arrow(("scan", "r"), ("ocr", "l"), AMBER, label=L("yes", "نعم"))
    d.arrow(("scan", "b"), ("norm", "r"), MUTED, label=L("no", "لا"), via=[(5.025, 2.75)], label_pos=0.0,
            label_dy=-0.13)
    d.arrow(("ocr", "b"), ("norm", "r"), AMBER, via=[(6.675, 3.0), (6.675, 2.75), (5.0, 2.75)], dashed=True)
    d.arrow(("txt", "r"), ("norm", "l"), BLUE)
    d.arrow(("norm", "b"), ("parse", "t:3.0"), CYAN)
    d.arrow(("parse", "b"), ("draft", "t"), VIOLET)
    d.arrow(("draft", "r"), ("rev", "l"), GREEN)
    d.note(0.9, 1.45, L("No internet\nNo AI service", "بلا إنترنت\nبلا ذكاء اصطناعي"), GREEN, 9.5, bold=True)
    return d.save(path)


def answer_key(path, rtl):
    L = (lambda en, ar: ar if rtl else en)
    d = Diagram(7.4, 4.5, rtl)
    d.box("draft", 0.1, 3.4, 1.7, 0.85, L("Draft question", "سؤال مسودة"), MUTED, bold=True,
          sub=L("from import", "من الاستيراد"))
    d.box("edit", 2.2, 3.4, 2.1, 0.85, L("Instructor reviews", "الأستاذ يراجع"), BLUE, bold=True,
          sub=L("text · type · marks", "النص · النوع · الدرجة"))
    d.box("pick", 4.7, 3.4, 2.6, 0.85, L("Instructor selects\nthe correct answer", "الأستاذ يحدد\nالإجابة الصحيحة"),
          BLUE, filled=True, bold=True)
    d.diamond("ok", 4.95, 1.75, 2.1, 1.25, L("Answer key\ncomplete?", "مفتاح الإجابة\nمكتمل؟"))
    d.box("block", 1.85, 1.9, 2.45, 0.95, L("Correct answer\nnot configured", "لم يتم تحديد\nالإجابة الصحيحة"), RED,
          bold=True, size=9.5)
    d.box("ver", 4.7, 0.2, 2.6, 0.8, L("Save & Verify", "حفظ وتوثيق"), GREEN, filled=True, bold=True)
    d.box("pool", 1.85, 0.2, 2.45, 0.8, L("Approved pool", "مجمع معتمد"), GREEN, bold=True,
          sub=L("usable in exams", "صالح للامتحانات"))
    d.arrow(("draft", "r"), ("edit", "l"), MUTED)
    d.arrow(("edit", "r"), ("pick", "l"), BLUE)
    d.arrow(("pick", "b"), ("ok", "t"), BLUE)
    d.arrow(("ok", "l"), ("block", "r"), RED, label=L("no", "لا"))
    d.arrow(("block", "t"), ("edit", "b"), RED, dashed=True, label=L("fix", "تصحيح"), label_dy=-0.05)
    d.arrow(("ok", "b"), ("ver", "t"), GREEN, label=L("yes", "نعم"), label_dy=-0.05)
    d.arrow(("ver", "l"), ("pool", "r"), GREEN)
    d.note(0.95, 1.2, L("Source answers are\nsuggestions only", "إجابات المصدر\nاقتراحات فقط"), AMBER, 9, bold=True)
    return d.save(path)


def forms(path, rtl):
    L = (lambda en, ar: ar if rtl else en)
    d = Diagram(7.4, 4.6, rtl)
    cols = [(0.1, L("Question bank", "بنك الأسئلة"), ["func", "def", "define", "lambda"], NAVY),
            (2.65, L("Form A", "النموذج A"), ["define", "lambda", "def", "func"], BLUE),
            (5.2, L("Form B", "النموذج B"), ["lambda", "func", "define", "def"], VIOLET)]
    key_rows = {}
    for ci, (x, title, opts, color) in enumerate(cols):
        d.note(x + 1.05, 4.35, title, color, 11, bold=True)
        for r, opt in enumerate(opts):
            correct = opt == "def"
            y = 3.45 - r * 0.78
            k = "c%d_%d" % (ci, r)
            d.box(k, x, y, 2.1, 0.6, "%s)  %s" % ("ABCD"[r], opt), GREEN if correct else color, filled=correct,
                  bold=correct, size=10.5)
            if correct:
                key_rows[ci] = k
        d.note(x + 1.05, 0.62, L("key: %s", "المفتاح: %s") % "ABCD"[opts.index("def")], GREEN, 10.5, bold=True)
    d.arrow((key_rows[0], "r"), (key_rows[1], "l"), GREEN, via=[(2.375, 2.97), (2.375, 2.19)], dashed=True)
    d.arrow((key_rows[1], "r"), (key_rows[2], "l"), GREEN, via=[(4.925, 2.19), (4.925, 1.41)], dashed=True)
    return d.save(path)


def grading(path, rtl):
    L = (lambda en, ar: ar if rtl else en)
    d = Diagram(7.4, 4.6, rtl)
    d.box("sub", 0.1, 3.55, 1.6, 0.8, L("Student submits", "الطالب يسلّم"), BLUE, filled=True, bold=True)
    d.box("auto", 2.1, 3.55, 2.4, 0.8, L("Objective questions graded", "تصحيح الأسئلة الموضوعية"), BLUE, bold=True,
          sub=L("instantly · form-specific key", "فوراً · بمفتاح نموذج الطالب"))
    d.diamond("w", 4.9, 3.3, 1.9, 1.3, L("Written\nanswers?", "إجابات\nمكتوبة؟"))
    d.box("final", 4.4, 1.65, 2.5, 0.85, L("Final result shown", "عرض النتيجة النهائية"), GREEN, filled=True,
          bold=True, sub=L("score · % · pass/fail · counts", "الدرجة · النسبة · النجاح"))
    d.box("prov", 1.85, 1.65, 2.4, 0.85, L("Provisional result shown", "عرض نتيجة مبدئية"), AMBER, bold=True,
          sub=L("pending marks explained", "مع توضيح الدرجات المعلقة"))
    d.box("man", 1.85, 0.15, 2.4, 0.85, L("Instructor grades essays", "الأستاذ يصحح المقالي"), VIOLET, bold=True,
          sub=L("marks + comments", "درجات + ملاحظات"))
    d.box("audit", 4.4, 0.15, 2.5, 0.85, L("Result recalculated", "إعادة حساب النتيجة"), GREEN, bold=True,
          sub=L("audit history kept", "مع حفظ سجل التدقيق"))
    d.arrow(("sub", "r"), ("auto", "l"), BLUE)
    d.arrow(("auto", "r"), ("w", "l"), BLUE)
    d.arrow(("w", "r"), ("final", "r"), GREEN, label=L("no", "لا"), via=[(7.2, 3.95), (7.2, 2.075)],
            label_dy=0.0)
    d.arrow(("w", "b"), ("prov", "t"), AMBER, label=L("yes", "نعم"), via=[(5.85, 2.95), (3.05, 2.95)],
            label_dy=0.03)
    d.arrow(("prov", "b"), ("man", "t"), VIOLET)
    d.arrow(("man", "r"), ("audit", "l"), GREEN)
    d.arrow(("audit", "t"), ("final", "b"), GREEN)
    return d.save(path)


def security(path, rtl):
    L = (lambda en, ar: ar if rtl else en)
    d = Diagram(7.4, 4.5, rtl)
    layers = [(L("Authentication", "التحقق من الهوية"),
               L("PBKDF2-SHA256 · lockout after 5 failures · rate limit · hashed session tokens",
                 "تجزئة PBKDF2-SHA256 · قفل بعد 5 محاولات · حد للطلبات · رموز جلسات مجزأة"), BLUE),
              (L("Authorisation", "الصلاحيات"),
               L("role · course · ownership checked on the server for every call",
                 "الدور والمقرر والملكية تُفحص على الخادم في كل طلب"), VIOLET),
              (L("Data protection", "حماية البيانات"),
               L("parameterised SQL · RPC whitelist · keys hidden until release",
                 "استعلامات SQL بمعاملات · قائمة إجراءات مسموحة · إخفاء المفاتيح حتى النشر"), CYAN),
              (L("Integrity & audit", "النزاهة والتدقيق"),
               L("transactions · single submission · activity log · grade history",
                 "معاملات · تسليم واحد · سجل النشاط · سجل الدرجات"), GREEN)]
    for i, (title, sub, color) in enumerate(layers):
        inset = i * 0.25
        d.box("l%d" % i, 0.1 + inset, 3.4 - i * 1.08, 7.2 - 2 * inset, 0.88, title, color, filled=(i == 0),
              bold=True, sub=sub, size=11)
        if i:
            d.arrow(("l%d" % (i - 1), "b"), ("l%d" % i, "t"), color)
    return d.save(path)


ALL = {"architecture": architecture, "modes": modes, "isolation": isolation, "import": import_flow,
       "answer_key": answer_key, "forms": forms, "grading": grading, "security": security}


def render_all(folder):
    os.makedirs(folder, exist_ok=True)
    out = {}
    for name, fn in ALL.items():
        for lang in ("en", "ar"):
            out[(name, lang)] = fn(os.path.join(folder, "%s_%s.png" % (name, lang)), lang == "ar")
    return out


if __name__ == "__main__":
    render_all(os.path.join(os.path.dirname(os.path.abspath(__file__)), "diagrams"))
