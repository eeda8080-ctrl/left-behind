#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
==============================================================================
 QMS PRO 2.0 - University Examination Management System (single-file edition)
 CET111 - generated from the qms/ package by tools/bundle.py - do not edit here
==============================================================================
 Desktop app (local database):        python main.py
 Demo environment (sample data):      python main.py --demo
 Desktop app connected to a server:   python main.py --server http://SERVER-IP:8000
 Central server (multi-device):       python main.py --serve --host 0.0.0.0 --port 8000
 Create / migrate the database only:  python main.py --init-db

 Python 3.9+ with Tkinter. The desktop app starts with the standard library only;
 optional features need: pip install pymupdf pdfplumber pypdf pytesseract Pillow
 arabic-reshaper python-bidi reportlab openpyxl fastapi uvicorn "psycopg[binary]"
 msal "PyJWT[crypto]"   (each feature explains what to install when it is used)

 Default accounts: Admin / Admin12345 and Student / Student12345.
 Demo accounts (--demo, password Demo12345): demo.admin, dr.ahmed, dr.sara,
 student.omar, student.layla.
 Data (qms.db, exports/, uploads/, backups/, qms.log) is created next to this file.
==============================================================================
"""


# =============================================================================
# qms/core.py
# =============================================================================
"""Core configuration, constants and helpers shared by every QMS PRO module."""
import os
import re
import sys
import math
import secrets
import hashlib
import logging
import subprocess
from datetime import datetime, timedelta

ONE_SECOND = timedelta(seconds=1)  # timedelta is re-exported to other modules

APP_NAME = "QMS PRO"
APP_SUBTITLE = "University Examination Management System"
APP_VERSION = "2.0.0"
COURSE_TAG = "CET111"
SCHEMA_VERSION = 2
TS_FMT = "%Y-%m-%d %H:%M:%S"
INPUT_TS_FMT = "%Y-%m-%d %H:%M"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_env(path=None):
    """Minimal .env loader (KEY=VALUE lines). Existing environment variables win."""
    path = path or os.path.join(BASE_DIR, ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env()


class Config:
    """Runtime paths and settings. Values come from environment variables / .env."""

    def __init__(self):
        self.data_dir = os.environ.get("QMS_DATA_DIR") or BASE_DIR
        self.set_data_dir(self.data_dir)
        self.database_url = os.environ.get("QMS_DATABASE_URL", "").strip()  # postgresql://... for servers
        self.server_url = os.environ.get("QMS_SERVER_URL", "").strip()     # client remote mode
        self.max_upload_mb = float(os.environ.get("QMS_MAX_UPLOAD_MB", "25"))
        self.session_hours = float(os.environ.get("QMS_SESSION_HOURS", "12"))
        self.demo = os.environ.get("QMS_DEMO", "0") == "1"

    def set_data_dir(self, path, db_name=None):
        self.data_dir = path
        self.db_path = os.path.join(path, db_name or os.environ.get("QMS_DB_FILE", "qms.db"))
        self.export_dir = os.path.join(path, "exports")
        self.upload_dir = os.path.join(path, "uploads")
        self.backup_dir = os.path.join(path, "backups")
        self.log_path = os.path.join(path, "qms.log")
        self.client_file = os.path.join(path, "qms_client.json")


CFG = Config()


def setup_logging():
    """Configure the technical log file (falls back to the console)."""
    logger = logging.getLogger("qms")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    try:
        handler = logging.FileHandler(CFG.log_path, encoding="utf-8")
    except OSError:
        handler = logging.StreamHandler()
    handler.setFormatter(fmt)
    logger.addHandler(handler)
    return logger


log = setup_logging()


class QMSError(Exception):
    """An expected, user-facing error. Its message is safe to display."""


class ValidationError(QMSError):
    """Invalid input supplied by the user."""


class PermissionDenied(QMSError):
    """The current user may not perform the requested operation."""


class AttemptClosed(QMSError):
    """The examination attempt no longer accepts answers."""


ROLE_LABELS = {"admin": "Administrator", "instructor": "Doctor / Instructor",
               "student": "Student"}
STATUS_LABELS = {"draft": "Draft", "scheduled": "Scheduled", "published": "Published",
                 "active": "Active", "closed": "Closed", "archived": "Archived"}
GRADING_LABELS = {"auto": "Pending review", "pending_manual": "Awaiting manual grading",
                  "reviewed": "Reviewed", "adjusted": "Adjusted"}
DIFFICULTIES = ("Easy", "Medium", "Hard")
CATEGORIES = ("Quiz", "Midterm", "Final", "Assignment")  # official examinations only
QUESTION_TYPES = ("mcq", "mcq_multi", "tf", "short", "essay")
OBJECTIVE_TYPES = ("mcq", "mcq_multi", "tf", "short")
TYPE_LABELS = {"mcq": "Multiple choice (one answer)", "mcq_multi": "Multiple choice (several answers)",
               "tf": "True / False", "short": "Short answer (exact rule)", "essay": "Essay / subjective"}
FORM_MODES = {"none": "Single version (per-attempt shuffle)", "same": "Same questions, different order",
              "pool": "Different questions from the pool"}
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def now_dt():
    return datetime.now().replace(microsecond=0)


def to_str(dt):
    return dt.strftime(TS_FMT) if dt else None


def now_str():
    return to_str(now_dt())


def parse_ts(value):
    """Parse a stored or typed timestamp. Returns None when empty/invalid."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    for fmt in (TS_FMT, INPUT_TS_FMT, "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value).strip(), fmt)
        except ValueError:
            continue
    return None


def fmt_ts(value, empty="-"):
    dt = parse_ts(value)
    return dt.strftime("%d %b %Y, %H:%M") if dt else empty


def fmt_input_ts(value):
    dt = parse_ts(value)
    return dt.strftime(INPUT_TS_FMT) if dt else ""


def fmt_clock(seconds):
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return "%d:%02d:%02d" % (h, m, s) if h else "%02d:%02d" % (m, s)


def fmt_num(value, empty="-"):
    if value is None or value == "":
        return empty
    value = round(float(value), 2)
    if value == int(value):
        return str(int(value))
    return ("%.2f" % value).rstrip("0").rstrip(".")


def fmt_pct(value, empty="-"):
    return empty if value is None else fmt_num(value) + "%"


def letter_grade(pct):
    """University grading scale required by the specification."""
    if pct is None:
        return "-"
    if pct >= 90:
        return "A"
    if pct >= 80:
        return "B"
    if pct >= 70:
        return "C"
    return "F"


def clean(value, max_len=None):
    text = "" if value is None else str(value).strip()
    return text[:max_len] if max_len else text


def to_int(value, name, lo=None, hi=None):
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValidationError("%s must be a whole number." % name)
    if lo is not None and number < lo:
        raise ValidationError("%s must be at least %s." % (name, lo))
    if hi is not None and number > hi:
        raise ValidationError("%s must be at most %s." % (name, hi))
    return number


def to_float(value, name, lo=None, hi=None, lo_exclusive=False):
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        raise ValidationError("%s must be a number." % name)
    if math.isnan(number) or math.isinf(number):
        raise ValidationError("%s must be a real number." % name)
    if lo is not None and (number < lo or (lo_exclusive and number <= lo)):
        raise ValidationError("%s must be %s %s." % (name, "greater than" if lo_exclusive else "at least", fmt_num(lo)))
    if hi is not None and number > hi:
        raise ValidationError("%s must be at most %s." % (name, fmt_num(hi)))
    return round(number, 2)


def slugify(text):
    slug = re.sub(r"[^A-Za-z0-9]+", "_", str(text)).strip("_").lower()
    return slug[:40] or "report"


def initials(name):
    parts = [p for p in re.split(r"\s+", clean(name)) if p and p[0].isalnum()]
    if not parts:
        return "?"
    return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()


def validate_password(password):
    if len(password or "") < 8:
        raise ValidationError("Password must contain at least 8 characters.")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise ValidationError("Password must contain both letters and numbers.")
    if len(password) > 128:
        raise ValidationError("Password is too long (maximum 128 characters).")


def generate_password(length=12):
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if re.search(r"\d", pw) and re.search(r"[A-Za-z]", pw):
            return pw


class PasswordHasher:
    """PBKDF2-HMAC-SHA256 with a random per-user salt (Python standard library)."""
    ALGORITHM = "pbkdf2_sha256"
    ITERATIONS = 200000

    @classmethod
    def hash(cls, password):
        salt = secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                     bytes.fromhex(salt), cls.ITERATIONS)
        return "%s$%d$%s$%s" % (cls.ALGORITHM, cls.ITERATIONS, salt, digest.hex())

    @classmethod
    def verify(cls, password, stored):
        try:
            algorithm, iterations, salt, digest = stored.split("$")
            if algorithm != cls.ALGORITHM:
                return False
            check = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"),
                                        bytes.fromhex(salt), int(iterations))
            return secrets.compare_digest(check.hex(), digest)
        except (ValueError, AttributeError, TypeError):
            return False


def require_role(actor, *roles):
    """Backend permission check used by every service method."""
    if not actor or actor.get("role") not in roles:
        raise PermissionDenied("You do not have permission to perform this action.")


def open_path(path):
    """Open a file or folder with the operating system's default program."""
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # noqa - Windows only
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True
    except Exception:  # pragma: no cover - depends on the desktop
        log.exception("Could not open %s", path)
        return False


# =============================================================================
# qms/translations_ar.py
# =============================================================================
"""Arabic UI translations (generated by tools/build_translations.py - edit tools/ar_source.py)."""
AR = {'  (You)': '  (أنت)',
 '  •  last graded by %s on %s': '  •  آخر تصحيح بواسطة %s في %s',
 ' - manual grading needed': ' - يحتاج تصحيحاً يدوياً',
 ' - provisional': ' - مبدئية',
 ' It opens on %s.': ' يُفتح في %s.',
 ' and released': ' وإعلانها',
 '%': '%',
 '%d / %d attempts': '%d / %d محاولات',
 '%d created, %d errors': 'تم إنشاء %d، أخطاء %d',
 '%d enrolled student(s)': '%d طالب مسجل',
 '%d enrolled, %d matched.': 'تم تسجيل %d، ومطابقة %d.',
 '%d examination(s)': '%d امتحان',
 '%d examination(s)  •  %s': '%d امتحان  •  %s',
 '%d flagged for review': '%d تحتاج مراجعة',
 '%d in progress  •  %d submitted  •  updated %s': '%d قيد التقدم  •  %d مسلّم  •  آخر تحديث %s',
 "%d line(s) could not be attached to a question - see 'Unassigned text'.": "%d سطر لم يمكن إلحاقه بسؤال - راجع 'نص "
                                                                            "غير مُلحق'.",
 '%d min': '%d دقيقة',
 '%d minutes': '%d دقيقة',
 '%d missing answer key': '%d بدون مفتاح إجابة',
 '%d of %d used': 'استُخدم %d من %d',
 '%d question(s)  •  %s marks': '%d سؤال  •  %s درجة',
 '%d question(s)  •  %s total marks': '%d سؤال  •  مجموع الدرجات %s',
 '%d question(s) added.': 'تمت إضافة %d سؤال.',
 "%d question(s) are not verified yet. Open each one, set the correct answer and press 'Save & Verify' (or delete it).": '%d '
                                                                                                                         'سؤال '
                                                                                                                         'لم '
                                                                                                                         'يوثّق '
                                                                                                                         'بعد. '
                                                                                                                         'افتح '
                                                                                                                         'كل '
                                                                                                                         'سؤال '
                                                                                                                         'وحدد '
                                                                                                                         'الإجابة '
                                                                                                                         'الصحيحة '
                                                                                                                         'واضغط '
                                                                                                                         "'حفظ "
                                                                                                                         "وتوثيق' "
                                                                                                                         '(أو '
                                                                                                                         'احذفه).',
 '%d question(s) detected': 'تم اكتشاف %d سؤال',
 '%d question(s) from another course were removed.': 'أزيل %d سؤال من مقرر آخر.',
 '%d question(s), %s marks in total': '%d سؤال، المجموع %s درجة',
 '%d questions': '%d سؤال',
 '%d result(s) released.': 'تم إعلان %d نتيجة.',
 '%d selected': 'تم اختيار %d',
 '%d student(s) assigned.': 'تم توزيع %d طالب.',
 '%d student(s) enrolled.': 'تم تسجيل %d طالب.',
 '%d student(s) selected': 'تم اختيار %d طالب',
 '%d submission(s)  •  %d pending review  •  %d attempt(s) in progress right now': '%d إجابة  •  %d بانتظار المراجعة  '
                                                                                   '•  %d محاولة جارية الآن',
 '%d verified': '%d موثّق',
 '%d warning(s)': '%d تحذير',
 '%d written answer(s) awaiting manual grading (%s marks). The result is provisional until they are graded.': '%d '
                                                                                                              'إجابة '
                                                                                                              'مكتوبة '
                                                                                                              'بانتظار '
                                                                                                              'التصحيح '
                                                                                                              'اليدوي '
                                                                                                              '(%s '
                                                                                                              'درجة). '
                                                                                                              'النتيجة '
                                                                                                              'مبدئية '
                                                                                                              'حتى يتم '
                                                                                                              'تصحيحها.',
 '%s  •  attempt %d  •  %s / %s (%s, grade %s)': '%s  •  المحاولة %d  •  %s / %s (%s، التقدير %s)',
 '%s %s is now listed in Available Examinations.%s': '%s %s متاح الآن في الامتحانات المتاحة.%s',
 '%s broader permission for %s to manage ALL examinations and their submissions?': '%s صلاحية أوسع لـ %s لإدارة جميع '
                                                                                   'الامتحانات وإجاباتها؟',
 '%s is not available in server mode.': '%s غير متاح في وضع الخادم.',
 '%s mark(s)': '%s درجة',
 '%s marks': '%s درجة',
 '%s must be %s %s.': 'يجب أن يكون %s %s %s.',
 '%s must be a number.': 'يجب أن يكون %s رقماً.',
 '%s must be a real number.': 'يجب أن يكون %s رقماً حقيقياً.',
 '%s must be a whole number.': 'يجب أن يكون %s عدداً صحيحاً.',
 '%s must be at least %s.': 'يجب أن يكون %s على الأقل %s.',
 '%s must be at most %s.': 'يجب ألا يتجاوز %s القيمة %s.',
 '%s must use the format YYYY-MM-DD HH:MM.': 'يجب أن يستخدم %s التنسيق YYYY-MM-DD HH:MM.',
 '%s remaining - the timer keeps running.': 'المتبقي %s - المؤقت مستمر.',
 '%s submitted %s%s.': 'سلّم %s %s%s.',
 '%s was %s.': '%s %s.',
 '%s • grade %s': '%s • التقدير %s',
 '(all courses)': '(جميع المقررات)',
 '(all examinations)': '(جميع الامتحانات)',
 '(empty - edit me)': '(فارغ - عدّلني)',
 '(no course)': '(بدون مقرر)',
 '(not answered)': '(لم تتم الإجابة)',
 '(untitled examination)': '(امتحان بلا عنوان)',
 '(untitled)': '(بلا عنوان)',
 '+1 day': '+ يوم',
 '+1 week': '+ أسبوع',
 '+2 hours': '+ ساعتان',
 '- answers lock and you must press Submit': '- تُقفل الإجابات ويجب الضغط على تسليم',
 '3-32 letters, numbers, . _ -': 'من 3 إلى 32 حرفاً أو رقماً أو . _ -',
 'A database error occurred. Details were written to qms.log.': 'حدث خطأ في قاعدة البيانات. سُجلت التفاصيل في qms.log.',
 'A question can have at most 10 options.': 'يمكن أن يحتوي السؤال على 10 خيارات كحد أقصى.',
 'ATTEMPTS': 'المحاولات',
 'Accept': 'قبول',
 'Accepted answers (separate with |). The instructor defines what is correct.': 'الإجابات المقبولة (افصل بينها بـ |). '
                                                                                'الأستاذ يحدد ما هو صحيح.',
 'Accepted answers: %s': 'الإجابات المقبولة: %s',
 'Account %s.': 'تم %s الحساب.',
 'Account created.': 'تم إنشاء الحساب.',
 'Account deleted.': 'تم حذف الحساب.',
 'Account updated.': 'تم تحديث الحساب.',
 'Across your examinations': 'في جميع امتحاناتك',
 'Action': 'الإجراء',
 'Activate': 'تفعيل',
 'Activate / Deactivate': 'تفعيل / تعطيل',
 'Active': 'نشط',
 'Active (open now)': 'نشطة (مفتوحة الآن)',
 'Active examinations': 'الامتحانات النشطة',
 'Activity': 'النشاط',
 'Activity Logs': 'سجل النشاط',
 'Activity logs': 'سجل النشاط',
 'Add %s': 'إضافة %s',
 'Add All Shown': 'إضافة كل المعروض',
 'Add Course': 'إضافة مقرر',
 'Add Question': 'إضافة سؤال',
 'Add Selected': 'إضافة المحدد',
 'Add approved questions in the Questions step.': 'أضف أسئلة معتمدة في خطوة الأسئلة.',
 'Add approved questions to the examination before generating forms.': 'أضف أسئلة معتمدة للامتحان قبل توليد النماذج.',
 'Add at least one approved question.': 'أضف سؤالاً معتمداً واحداً على الأقل.',
 'Add option': 'إضافة خيار',
 'Added manually during review.': 'أضيف يدوياً أثناء المراجعة.',
 'Adjusted': 'معدّل',
 'Adjusted by': 'عدّلها',
 'Adjustment History': 'سجل التعديلات',
 'Admin': 'مسؤول',
 'Administrator': 'مسؤول النظام',
 'Administrator  •  Doctor / Instructor  •  Student': 'مسؤول النظام  •  عضو هيئة التدريس  •  الطالب',
 'Administrator Overview': 'لوحة مسؤول النظام',
 'Administrator accounts cannot be deleted.': 'لا يمكن حذف حسابات مسؤولي النظام.',
 'After the examination closes': 'بعد إغلاق الامتحان',
 'After the result is visible': 'بعد ظهور النتيجة',
 'All': 'الكل',
 'All courses': 'جميع المقررات',
 'All enrolled students (%d)': 'جميع الطلاب المسجلين (%d)',
 'All examinations': 'جميع الامتحانات',
 'All examinations (average %)': 'جميع الامتحانات (المتوسط %)',
 'All extracted text was attached to questions.': 'تم إلحاق جميع النص المستخرج بالأسئلة.',
 'All forms approved.': 'تم اعتماد جميع النماذج.',
 "All forms must contain the same questions in 'same questions' mode.": 'يجب أن تحتوي جميع النماذج على الأسئلة نفسها '
                                                                        "في نمط 'الأسئلة نفسها'.",
 'All grades with auto and final scores, counts and status.': 'جميع الدرجات مع الدرجة الآلية والنهائية والأعداد '
                                                              'والحالة.',
 'All my courses': 'جميع مقرراتي',
 'All statuses': 'جميع الحالات',
 'All students enrolled in the course': 'جميع الطلاب المسجلين في المقرر',
 'All submitted results': 'جميع النتائج المسلّمة',
 'All types': 'جميع الأنواع',
 'All-exam access': 'صلاحية كل الامتحانات',
 'Allow students to review their answers': 'السماح للطلاب بمراجعة إجاباتهم',
 "Allow students to see the correct answers of '%s' in their answer review?": 'السماح للطلاب برؤية الإجابات الصحيحة لـ '
                                                                              "'%s' في مراجعة إجاباتهم؟",
 'Always open': 'مفتوح دائماً',
 'Always reshape (Linux style)': 'إعادة التشكيل دائماً (نمط لينكس)',
 'An answer key section was found in the source. Its answers are shown as suggestions only - confirm every correct answer yourself.': 'وُجد '
                                                                                                                                      'قسم '
                                                                                                                                      'مفتاح '
                                                                                                                                      'إجابة '
                                                                                                                                      'في '
                                                                                                                                      'المصدر. '
                                                                                                                                      'تظهر '
                                                                                                                                      'إجاباته '
                                                                                                                                      'كاقتراحات '
                                                                                                                                      'فقط '
                                                                                                                                      '- '
                                                                                                                                      'أكّد '
                                                                                                                                      'كل '
                                                                                                                                      'إجابة '
                                                                                                                                      'صحيحة '
                                                                                                                                      'بنفسك.',
 'An unexpected error occurred. Details were written to qms.log.': 'حدث خطأ غير متوقع. سُجلت التفاصيل في qms.log.',
 'An unexpected error occurred. Please try again.': 'حدث خطأ غير متوقع. حاول مرة أخرى.',
 'Analysing the examination locally...': 'تحليل الامتحان محلياً...',
 'Analyze Examination  /  تحليل الامتحان': 'تحليل الامتحان',
 'Another account already uses this email address.': 'يوجد حساب آخر يستخدم هذا البريد.',
 'Another student already uses that student number.': 'يوجد طالب آخر يستخدم هذا الرقم الجامعي.',
 'Answer': 'الإجابة',
 'Answer Key Review': 'مراجعة مفتاح الإجابة',
 'Answer Review - %s': 'مراجعة الإجابات - %s',
 'Answer does not belong to this submission.': 'الإجابة لا تخص هذا التسليم.',
 'Answer key': 'مفتاح الإجابة',
 'Answer key released.': 'تم إعلان مفتاح الإجابة.',
 'Answer key verified.': 'تم توثيق مفتاح الإجابة.',
 'Answer keys by form': 'مفاتيح الإجابة حسب النموذج',
 'Answer options - click the marker to select the CORRECT answer': 'خيارات الإجابة - انقر على العلامة لتحديد الإجابة '
                                                                   'الصحيحة',
 'Answer options - click the markers to select ALL correct answers': 'خيارات الإجابة - انقر على العلامات لتحديد جميع '
                                                                     'الإجابات الصحيحة',
 'Answer options must be different from each other.': 'يجب أن تختلف خيارات الإجابة عن بعضها.',
 'Answer review is not available': 'مراجعة الإجابات غير متاحة',
 'Answered': 'تمت الإجابة',
 'Answered %d of %d': 'تمت الإجابة على %d من %d',
 'Answers & Partial Marks': 'الإجابات والدرجات الجزئية',
 'Answers are saved automatically': 'تُحفظ الإجابات تلقائياً',
 'Appearance & notifications': 'المظهر والإشعارات',
 'Application': 'التطبيق',
 'Application, database and integrations': 'التطبيق وقاعدة البيانات والتكاملات',
 'Applying schema and safe migrations...': 'تطبيق المخطط والترحيل الآمن...',
 'Approve All Forms': 'اعتماد جميع النماذج',
 'Approve Question Pool': 'اعتماد مجمع الأسئلة',
 'Approve the examination forms first.': 'اعتمد نماذج الامتحان أولاً.',
 'Approve the question pool first.': 'اعتمد مجمع الأسئلة أولاً.',
 'Approved': 'معتمد',
 'Arabic language data (ara) is missing - Arabic scans will be poor.': 'بيانات اللغة العربية (ara) غير مثبتة - ستكون '
                                                                       'قراءة الصفحات العربية الممسوحة ضعيفة.',
 'Arabic text rendering': 'عرض النص العربي',
 'Archive': 'أرشفة',
 "Archive '%s'? It becomes read-only and is hidden from students. Results are kept.": "أرشفة '%s'؟ يصبح للقراءة فقط "
                                                                                      'ويُخفى عن الطلاب. تُحفظ '
                                                                                      'النتائج.',
 'Archive examination': 'أرشفة الامتحان',
 'Archived': 'مؤرشف',
 'Archived examinations are read-only.': 'الامتحانات المؤرشفة للقراءة فقط.',
 'Archived examinations are read-only. Duplicate it to reuse.': 'الامتحانات المؤرشفة للقراءة فقط. انسخها لإعادة '
                                                                'الاستخدام.',
 'Archived examinations cannot be edited.': 'لا يمكن تعديل الامتحانات المؤرشفة.',
 'Archived examinations cannot be published.': 'لا يمكن نشر الامتحانات المؤرشفة.',
 'Ask the administrator to assign you to a course first.': 'اطلب من مسؤول النظام تعيينك لمقرر أولاً.',
 'Assign Instructors': 'تعيين أعضاء هيئة التدريس',
 'Assign Remaining Automatically': 'توزيع الباقين تلقائياً',
 'Assign Selected Student': 'توزيع الطالب المحدد',
 'Assign instructors': 'تعيين أعضاء هيئة التدريس',
 'Assigned by': 'طريقة التوزيع',
 'Assignment': 'تكليف',
 'At least 8 characters with letters and numbers.': '8 أحرف على الأقل تتضمن حروفاً وأرقاماً.',
 'At least two answer options are required.': 'يلزم خياران على الأقل.',
 'Att.': 'محاولة',
 'Attempt': 'المحاولة',
 'Attempts': 'المحاولات',
 'Audience: %d selected student(s)': 'الفئة: %d طالب محدد',
 'Audience: all enrolled students': 'الفئة: جميع الطلاب المسجلين',
 'Aurora Teal': 'الفيروزي',
 'Auto': 'آلي',
 'Auto Score': 'الدرجة الآلية',
 'Auto score': 'الدرجة الآلية',
 'Auto-submitted': 'سُلّم تلقائياً',
 'Automatic (recommended)': 'تلقائي (مستحسن)',
 'Automatic submission at time-out': 'التسليم التلقائي عند انتهاء الوقت',
 'Availability': 'الإتاحة',
 'Availability window': 'فترة الإتاحة',
 'Availability: %s': 'الإتاحة: %s',
 'Available Examinations': 'الامتحانات المتاحة',
 'Available examinations': 'الامتحانات المتاحة',
 'Average': 'المتوسط',
 'Average %': 'المتوسط %',
 'Average performance': 'متوسط الأداء',
 'Average score': 'متوسط الدرجة',
 'Average student score': 'متوسط درجات الطلاب',
 'Avg %': 'المتوسط %',
 'Awaiting manual grading': 'بانتظار التصحيح اليدوي',
 'Awarded marks': 'الدرجة الممنوحة',
 'Back  →': 'السابق  →',
 'Back Up Database': 'نسخ احتياطي لقاعدة البيانات',
 'Backup saved as %s': 'حُفظت النسخة الاحتياطية باسم %s',
 'Balance difficulty': 'موازنة الصعوبة',
 'Balance sections': 'موازنة الأقسام',
 'Balance topics': 'موازنة الموضوعات',
 'Balanced (equal numbers per form)': 'متوازن (أعداد متساوية لكل نموذج)',
 'Basic Information': 'المعلومات الأساسية',
 'Basic information': 'المعلومات الأساسية',
 'Basic information and settings are valid': 'المعلومات الأساسية والإعدادات صحيحة',
 'Behaviour, integrity and result visibility': 'السلوك والنزاهة وإظهار النتائج',
 'Best': 'الأعلى',
 'By': 'بواسطة',
 'CORRECT': 'صحيحة',
 'CSV header: username, full_name, email, student_number, program, password (password optional - a secure one is generated). Optionally enroll everyone in a course.': 'ترويسة '
                                                                                                                                                                       'CSV: '
                                                                                                                                                                       'username, '
                                                                                                                                                                       'full_name, '
                                                                                                                                                                       'email, '
                                                                                                                                                                       'student_number, '
                                                                                                                                                                       'program, '
                                                                                                                                                                       'password '
                                                                                                                                                                       '(كلمة '
                                                                                                                                                                       'المرور '
                                                                                                                                                                       'اختيارية '
                                                                                                                                                                       '- '
                                                                                                                                                                       'تُولد '
                                                                                                                                                                       'كلمة '
                                                                                                                                                                       'آمنة '
                                                                                                                                                                       'تلقائياً). '
                                                                                                                                                                       'يمكن '
                                                                                                                                                                       'تسجيل '
                                                                                                                                                                       'الجميع '
                                                                                                                                                                       'في '
                                                                                                                                                                       'مقرر.',
 'CURRENT SCORE': 'الدرجة الحالية',
 'Cancel': 'إلغاء',
 'Candidate: %s  •  attempt %d': 'المتقدم: %s  •  المحاولة %d',
 'Cannot reach the QMS PRO server at %s. Check the network connection and server address.': 'تعذر الوصول إلى خادم QMS '
                                                                                            'PRO على %s. تحقق من '
                                                                                            'الشبكة وعنوان الخادم.',
 'Category': 'الفئة',
 'Change only if Arabic letters look disconnected or reversed': 'غيّره فقط إذا ظهرت الحروف العربية منفصلة أو معكوسة',
 'Change password': 'تغيير كلمة المرور',
 'Change the score to %s / %s?': 'تغيير الدرجة إلى %s / %s؟',
 'Choose CSV...': 'اختر ملف CSV...',
 'Choose PDF': 'اختر ملف PDF',
 'Choose PDF...': 'اختر ملف PDF...',
 'Choose a PDF file first.': 'اختر ملف PDF أولاً.',
 'Choose a password different from the current one.': 'اختر كلمة مرور مختلفة عن الحالية.',
 'Choose a single examination to export its results.': 'اختر امتحاناً واحداً لتصدير نتائجه.',
 'Choose one of your courses for this question.': 'اختر أحد مقرراتك لهذا السؤال.',
 'Choose the course this examination belongs to.': 'اختر المقرر الذي يتبعه هذا الامتحان.',
 'Choose the type, write the options and select the correct answer yourself. Only verified questions can be used in examinations.': 'اختر '
                                                                                                                                    'النوع '
                                                                                                                                    'واكتب '
                                                                                                                                    'الخيارات '
                                                                                                                                    'وحدد '
                                                                                                                                    'الإجابة '
                                                                                                                                    'الصحيحة '
                                                                                                                                    'بنفسك. '
                                                                                                                                    'لا '
                                                                                                                                    'يمكن '
                                                                                                                                    'استخدام '
                                                                                                                                    'إلا '
                                                                                                                                    'الأسئلة '
                                                                                                                                    'الموثّقة '
                                                                                                                                    'في '
                                                                                                                                    'الامتحانات.',
 'Choose what to do': 'اختر الإجراء',
 'Clear': 'مسح',
 'Clear Answer': 'مسح الإجابة',
 'Close': 'إغلاق',
 "Close '%s'? Students can no longer start it and any running attempts are submitted automatically.": "إغلاق '%s'؟ لن "
                                                                                                      'يتمكن الطلاب من '
                                                                                                      'بدئه، وتُسلّم '
                                                                                                      'المحاولات '
                                                                                                      'الجارية '
                                                                                                      'تلقائياً.',
 'Close examination': 'إغلاق الامتحان',
 'Close the application?': 'إغلاق التطبيق؟',
 'Closed': 'مغلق',
 'Code': 'الرمز',
 'Colour theme': 'سمة الألوان',
 'Comment to student': 'ملاحظة للطالب',
 'Compare Answer Keys': 'مقارنة مفاتيح الإجابة',
 'Complete audit trail of manual grade changes.': 'سجل تدقيق كامل لتغييرات الدرجات اليدوية.',
 'Completed': 'مكتملة',
 'Completed examinations': 'الامتحانات المكتملة',
 'Conf.': 'الثقة',
 'Confidence': 'الثقة',
 'Confirm': 'تأكيد',
 'Confirm new password': 'تأكيد كلمة المرور الجديدة',
 'Confirm password': 'تأكيد كلمة المرور',
 'Confirm password *': 'تأكيد كلمة المرور *',
 'Connected - server time %s, database %s': 'متصل - وقت الخادم %s، قاعدة البيانات %s',
 'Connecting to the QMS PRO server...': 'الاتصال بخادم QMS PRO...',
 'Connecting to the database...': 'الاتصال بقاعدة البيانات...',
 'Connection': 'الاتصال',
 'Connection settings': 'إعدادات الاتصال',
 'Continue': 'متابعة',
 'Correct': 'صحيحة',
 'Correct %': 'الصحيح %',
 'Correct / incorrect and marks': 'صحيح / خاطئ والدرجات',
 'Correct answer not configured or not verified for question(s): %s.': 'لم يتم تحديد الإجابة الصحيحة أو لم توثّق '
                                                                       'للسؤال (الأسئلة): %s.',
 'Correct answer not configured.': 'لم يتم تحديد الإجابة الصحيحة.',
 'Correct-answer rate of every question (select an examination).': 'نسبة الإجابات الصحيحة لكل سؤال (اختر امتحاناً).',
 "Could not build forms with equal total marks from this pool. Use questions with matching marks, change the questions per form or turn off 'equal total marks'.": 'تعذر '
                                                                                                                                                                   'بناء '
                                                                                                                                                                   'نماذج '
                                                                                                                                                                   'بدرجات '
                                                                                                                                                                   'كلية '
                                                                                                                                                                   'متساوية '
                                                                                                                                                                   'من '
                                                                                                                                                                   'هذا '
                                                                                                                                                                   'المجمع. '
                                                                                                                                                                   'استخدم '
                                                                                                                                                                   'أسئلة '
                                                                                                                                                                   'بدرجات '
                                                                                                                                                                   'متطابقة، '
                                                                                                                                                                   'أو '
                                                                                                                                                                   'غيّر '
                                                                                                                                                                   'عدد '
                                                                                                                                                                   'الأسئلة '
                                                                                                                                                                   'لكل '
                                                                                                                                                                   'نموذج، '
                                                                                                                                                                   'أو '
                                                                                                                                                                   'ألغِ '
                                                                                                                                                                   "'تساوي "
                                                                                                                                                                   'الدرجة '
                                                                                                                                                                   "الكلية'.",
 'Course': 'المقرر',
 'Course *': 'المقرر *',
 'Course Code': 'رمز المقرر',
 'Course assigned': 'تم تعيين مقرر',
 'Course code *': 'رمز المقرر *',
 'Course code must be 2-20 letters, numbers, dash or underscore (e.g. CET111).': 'يجب أن يكون رمز المقرر من 2 إلى 20 '
                                                                                 'حرفاً أو رقماً أو شرطة (مثل CET111).',
 'Course created.': 'تم إنشاء المقرر.',
 'Course deleted.': 'تم حذف المقرر.',
 'Course enrollment': 'التسجيل في مقرر',
 'Course name *': 'اسم المقرر *',
 'Course name must contain at least 3 characters.': 'يجب أن يحتوي اسم المقرر على 3 أحرف على الأقل.',
 'Course not found.': 'المقرر غير موجود.',
 'Course statistics': 'إحصاءات المقررات',
 'Course updated.': 'تم تحديث المقرر.',
 'Courses': 'المقررات',
 'Courses & Enrollment': 'المقررات والتسجيل',
 'Courses, enrolment and strict course isolation': 'المقررات والتسجيل مع عزل صارم بين المقررات',
 'Create Examination': 'إنشاء امتحان',
 'Create Examination from Pool': 'إنشاء امتحان من المجمع',
 'Create a new examination': 'إنشاء امتحان جديد',
 'Created': 'أُنشئ',
 'Created by': 'أنشأه',
 'Creating default accounts and sample questions...': 'إنشاء الحسابات الافتراضية والأسئلة النموذجية...',
 'Critical warning': 'تحذير حرج',
 'Current': 'الحالي',
 'Current password': 'كلمة المرور الحالية',
 'Current score': 'الدرجة الحالية',
 'DEMO': 'تجريبية',
 'DEMO ENVIRONMENT - sample data only': 'بيئة تجريبية - بيانات نموذجية فقط',
 'DEMO ENVIRONMENT - sample data, not real university records': 'بيئة تجريبية - بيانات نموذجية وليست سجلات جامعية '
                                                                'حقيقية',
 'DURATION': 'المدة',
 'Database': 'قاعدة البيانات',
 'Database size': 'حجم قاعدة البيانات',
 'Deactivate': 'تعطيل',
 'Deactivate %s? They will no longer be able to sign in. All records are kept.': 'تعطيل %s؟ لن يتمكن من تسجيل الدخول '
                                                                                 'بعد الآن. تُحفظ جميع السجلات.',
 'Deactivate account': 'تعطيل الحساب',
 'Default duration': 'المدة الافتراضية',
 'Default duration (min)': 'المدة الافتراضية (دقيقة)',
 'Default max attempts': 'الحد الافتراضي للمحاولات',
 'Default passing %': 'نسبة النجاح الافتراضية',
 'Default total marks': 'الدرجة الكلية الافتراضية',
 'Delete': 'حذف',
 'Delete %s?': 'حذف %s؟',
 'Delete account': 'حذف الحساب',
 'Delete course': 'حذف المقرر',
 'Delete examination': 'حذف الامتحان',
 'Delete question': 'حذف السؤال',
 'Delete question #%d from the bank?': 'حذف السؤال رقم %d من البنك؟',
 'Delete this extracted question?': 'حذف هذا السؤال المستخرج؟',
 'Demo Microsoft sign-in is only available for demo accounts.': 'الدخول التجريبي عبر Microsoft متاح للحسابات التجريبية '
                                                                'فقط.',
 'Demo Microsoft sign-in is only available in the demo environment.': 'الدخول التجريبي عبر Microsoft متاح في البيئة '
                                                                      'التجريبية فقط.',
 'Department': 'القسم',
 'Description': 'الوصف',
 'Details': 'التفاصيل',
 'Different questions from the pool': 'أسئلة مختلفة من المجمع',
 'Difficulty': 'الصعوبة',
 'Difficulty must be Easy, Medium or Hard.': 'يجب أن تكون الصعوبة سهل أو متوسط أو صعب.',
 'Discard': 'تجاهل',
 'Discard unsaved changes and go back.': 'تجاهل التغييرات غير المحفوظة والعودة.',
 'Discard unsaved changes?': 'تجاهل التغييرات غير المحفوظة؟',
 'Doctor / Instructor': 'عضو هيئة التدريس',
 'Done': 'تم',
 'Draft': 'مسودة',
 'Draft - not verified': 'مسودة - غير موثّقة',
 'Draft examinations': 'امتحانات مسودة',
 'Draft saved (not yet approved).': 'تم حفظ المسودة (غير معتمدة بعد).',
 'Drafts': 'المسودات',
 'Duplicate': 'نسخ',
 'Duration': 'المدة',
 'Duration (minutes)': 'المدة (بالدقائق)',
 'Duration (minutes) *': 'المدة (بالدقائق) *',
 'EXAMINATION': 'الامتحان',
 'Each examination has its own independent settings.': 'لكل امتحان إعداداته المستقلة.',
 'Each question keeps its instructor-approved answer; only the letter changes when options are shuffled.': 'يحتفظ كل '
                                                                                                           'سؤال '
                                                                                                           'بإجابته '
                                                                                                           'المعتمدة '
                                                                                                           'من '
                                                                                                           'الأستاذ؛ '
                                                                                                           'يتغير '
                                                                                                           'الحرف فقط '
                                                                                                           'عند خلط '
                                                                                                           'الخيارات.',
 'Each student keeps the same form for the whole attempt. A form cannot change after the student has started.': 'يحتفظ '
                                                                                                                'كل '
                                                                                                                'طالب '
                                                                                                                'بالنموذج '
                                                                                                                'نفسه '
                                                                                                                'طوال '
                                                                                                                'المحاولة. '
                                                                                                                'لا '
                                                                                                                'يمكن '
                                                                                                                'تغيير '
                                                                                                                'النموذج '
                                                                                                                'بعد '
                                                                                                                'بدء '
                                                                                                                'الطالب.',
 'Easy': 'سهل',
 'Edit': 'تعديل',
 'Edit %s': 'تعديل %s',
 'Edit Course': 'تعديل المقرر',
 'Edit Examination - %s': 'تعديل الامتحان - %s',
 'Edit Question': 'تعديل السؤال',
 'Email': 'البريد الإلكتروني',
 'Enable focus-loss monitoring': 'تفعيل مراقبة فقدان التركيز',
 'End date/time': 'تاريخ/وقت الانتهاء',
 'Ends at %s': 'ينتهي في %s',
 'English': 'English',
 'Enroll': 'تسجيل',
 'Enroll Students': 'تسجيل طلاب',
 'Enroll by List': 'تسجيل من قائمة',
 'Enroll by list': 'تسجيل من قائمة',
 'Enroll students': 'تسجيل طلاب',
 'Enrolled': 'تاريخ التسجيل',
 'Enrollment': 'التسجيل',
 'Enter a number between 0 and %s': 'أدخل رقماً بين 0 و %s',
 'Enter a server address such as http://192.168.1.10:8000': 'أدخل عنوان الخادم مثل http://192.168.1.10:8000',
 'Environment': 'البيئة',
 'Equal total marks': 'تساوي الدرجة الكلية',
 'Error': 'خطأ',
 'Essay / subjective': 'مقالي / ذاتي',
 'Essay / subjective: graded manually by the instructor. Results stay provisional until it is graded.': 'مقالي / ذاتي: '
                                                                                                        'يصححه الأستاذ '
                                                                                                        'يدوياً. تبقى '
                                                                                                        'النتيجة '
                                                                                                        'مبدئية حتى '
                                                                                                        'يتم تصحيحه.',
 'Event': 'الحدث',
 'Every attempt with form, status, answered questions and focus losses.': 'كل محاولة مع النموذج والحالة والأسئلة '
                                                                          'المجابة وفقدان التركيز.',
 'Every change is recorded in the audit history. The original automatic score is always preserved.': 'يُسجل كل تغيير '
                                                                                                     'في سجل التدقيق. '
                                                                                                     'الدرجة الآلية '
                                                                                                     'الأصلية محفوظة '
                                                                                                     'دائماً.',
 'Every examination belongs to one of your courses.': 'كل امتحان يتبع أحد مقرراتك.',
 'Everything runs locally with Python - no internet or AI service is used. Extracted questions are drafts: you will set and verify every correct answer in the next step.': 'تتم '
                                                                                                                                                                            'المعالجة '
                                                                                                                                                                            'محلياً '
                                                                                                                                                                            'بلغة '
                                                                                                                                                                            'Python '
                                                                                                                                                                            '- '
                                                                                                                                                                            'دون '
                                                                                                                                                                            'إنترنت '
                                                                                                                                                                            'أو '
                                                                                                                                                                            'أي '
                                                                                                                                                                            'خدمة '
                                                                                                                                                                            'ذكاء '
                                                                                                                                                                            'اصطناعي. '
                                                                                                                                                                            'الأسئلة '
                                                                                                                                                                            'المستخرجة '
                                                                                                                                                                            'مسودات: '
                                                                                                                                                                            'ستحدد '
                                                                                                                                                                            'وتوثّق '
                                                                                                                                                                            'كل '
                                                                                                                                                                            'إجابة '
                                                                                                                                                                            'صحيحة '
                                                                                                                                                                            'في '
                                                                                                                                                                            'الخطوة '
                                                                                                                                                                            'التالية.',
 'Exact text (ignores case, spaces, Arabic diacritics)': 'نص مطابق (يتجاهل حالة الأحرف والمسافات والتشكيل)',
 'Exactly one correct answer must be selected for this question type.': 'يجب اختيار إجابة صحيحة واحدة بالضبط لهذا '
                                                                        'النوع من الأسئلة.',
 'Exam ID': 'رقم الامتحان',
 'Examination': 'الامتحان',
 'Examination %s.': 'الامتحان %s.',
 'Examination Builder': 'منشئ الامتحانات',
 'Examination Management': 'إدارة الامتحانات',
 'Examination Submitted': 'تم تسليم الامتحان',
 'Examination analysed. Review each question and set the correct answers.': 'تم تحليل الامتحان. راجع كل سؤال وحدد '
                                                                            'الإجابات الصحيحة.',
 'Examination archived.': 'تمت أرشفة الامتحان.',
 'Examination attempt not found.': 'محاولة الامتحان غير موجودة.',
 'Examination attempts': 'محاولات الامتحانات',
 'Examination closed. %d running attempt(s) submitted.': 'تم إغلاق الامتحان. سُلّمت %d محاولة جارية.',
 'Examination defaults & policies': 'الإعدادات الافتراضية والسياسات',
 'Examination deleted.': 'تم حذف الامتحان.',
 'Examination duplicated as a draft.': 'تم نسخ الامتحان كمسودة.',
 'Examination forms - %s': 'نماذج الامتحان - %s',
 'Examination history & grades': 'سجل الامتحانات والدرجات',
 'Examination in progress': 'امتحان قيد التقدم',
 'Examination integrity - honest limitations': 'نزاهة الامتحانات - حدود صريحة',
 'Examination is now open.': 'الامتحان مفتوح الآن.',
 'Examination left': 'تمت مغادرة الامتحان',
 'Examination not found.': 'الامتحان غير موجود.',
 'Examination paused. The timer is still running - resume it from the Overview page.': 'تم إيقاف الامتحان مؤقتاً. '
                                                                                       'المؤقت ما زال يعمل - استأنفه '
                                                                                       'من صفحة النظرة العامة.',
 'Examination published.': 'تم نشر الامتحان.',
 'Examination question pool': 'مجمع أسئلة الامتحان',
 'Examination saved.': 'تم حفظ الامتحان.',
 'Examination scheduled for %s.': 'تمت جدولة الامتحان في %s.',
 'Examination statistics': 'إحصاءات الامتحانات',
 'Examination summary': 'ملخص الامتحان',
 'Examination title *': 'عنوان الامتحان *',
 'Examination title must contain at least 3 characters.': 'يجب أن يحتوي عنوان الامتحان على 3 أحرف على الأقل.',
 'Examination window lost focus': 'فقدت نافذة الامتحان التركيز',
 'Examinations': 'الامتحانات',
 'Examinations & Activity': 'الامتحانات والنشاط',
 'Examinations assigned to you. Read the instructions carefully before starting.': 'الامتحانات المخصصة لك. اقرأ '
                                                                                   'التعليمات بعناية قبل البدء.',
 'Examinations created': 'الامتحانات المنشأة',
 'Examinations,\nreimagined for campus.': 'امتحانات جامعية\nبتجربة حديثة.',
 'Exams': 'الامتحانات',
 'Excel': 'Excel',
 'Excellent': 'ممتازة',
 'Exit': 'خروج',
 'Exit QMS PRO': 'الخروج من QMS PRO',
 'Explanation (shown in answer review when allowed)': 'الشرح (يظهر في مراجعة الإجابات عند السماح)',
 'Explanation: ': 'الشرح: ',
 'Export Adjustment History CSV': 'تصدير سجل التعديلات CSV',
 'Export CSV': 'تصدير CSV',
 'Export Exam Results CSV': 'تصدير نتائج الامتحان CSV',
 'Export Filtered Logs CSV': 'تصدير السجلات المصفاة CSV',
 'Export My Results CSV': 'تصدير نتائجي CSV',
 'Export Result (TXT)': 'تصدير النتيجة (TXT)',
 'Export Result TXT': 'تصدير النتيجة TXT',
 'Export Results CSV': 'تصدير النتائج CSV',
 'Export reports': 'تصدير التقارير',
 'Exports folder': 'مجلد التصدير',
 'Exports folder (this computer)': 'مجلد التصدير (هذا الجهاز)',
 'Extraction source': 'مصدر الاستخراج',
 'Extraction warnings': 'تحذيرات الاستخراج',
 'FORM': 'النموذج',
 'Failed': 'راسب',
 'Fair': 'مقبولة',
 'False': 'خطأ',
 'Feedback': 'الملاحظات',
 'Feedback & Release': 'الملاحظات والإعلان',
 'Feedback for the student': 'ملاحظات للطالب',
 'Feedback saved%s.': 'تم حفظ الملاحظات%s.',
 'Fields marked * are required.': 'الحقول المعلّمة بـ * إلزامية.',
 'File': 'الملف',
 'Fill-in-the-blank detected: add the accepted answer(s).': 'تم اكتشاف سؤال إكمال فراغ: أضف الإجابة (الإجابات) '
                                                            'المقبولة.',
 'Final': 'امتحان نهائي',
 'Final Score': 'الدرجة النهائية',
 'Final score': 'الدرجة النهائية',
 'Finalising expired examination attempts...': 'إنهاء المحاولات المنتهية الوقت...',
 'Focus': 'التركيز',
 'Focus Losses': 'فقدان التركيز',
 'Focus losses': 'فقدان التركيز',
 'Focus monitoring and clock events recorded during the attempt. These are indicators for review, not proof of misconduct.': 'أحداث '
                                                                                                                             'مراقبة '
                                                                                                                             'التركيز '
                                                                                                                             'والساعة '
                                                                                                                             'المسجلة '
                                                                                                                             'أثناء '
                                                                                                                             'المحاولة. '
                                                                                                                             'هي '
                                                                                                                             'مؤشرات '
                                                                                                                             'للمراجعة '
                                                                                                                             'وليست '
                                                                                                                             'دليلاً '
                                                                                                                             'على '
                                                                                                                             'المخالفة.',
 'Focus monitoring is ON: leaving the examination window is recorded and reported to your instructor.': 'مراقبة '
                                                                                                        'التركيز '
                                                                                                        'مفعلة: تُسجل '
                                                                                                        'مغادرة نافذة '
                                                                                                        'الامتحان '
                                                                                                        'ويُبلغ بها '
                                                                                                        'أستاذك.',
 'Focus monitoring off': 'مراقبة التركيز متوقفة',
 'Focus warning': 'تحذير التركيز',
 'Form': 'النموذج',
 'Form %s': 'النموذج %s',
 'Form %s contains duplicate questions.': 'النموذج %s يحتوي أسئلة مكررة.',
 'Form %s has %d question(s); %d expected.': 'النموذج %s يحتوي %d سؤالاً؛ المتوقع %d.',
 'Form %s regenerated.': 'تمت إعادة توليد النموذج %s.',
 'Form %s uses question #%d which is no longer in the pool.': 'النموذج %s يستخدم السؤال رقم %d الذي لم يعد في المجمع.',
 'Form %s: option mapping of question #%d is out of date - regenerate.': 'النموذج %s: ترتيب خيارات السؤال رقم %d قديم '
                                                                         '- أعد التوليد.',
 'Form %s: question #%d - Correct answer not configured or not verified.': 'النموذج %s: السؤال رقم %d - لم يتم تحديد '
                                                                           'الإجابة الصحيحة أو لم توثّق.',
 'Form assigned.': 'تم توزيع النموذج.',
 'Form assignments': 'توزيع النماذج',
 'Form mode': 'نمط النماذج',
 'Form not found.': 'النموذج غير موجود.',
 'Forms': 'النماذج',
 'Forms & Assignment': 'النماذج والتوزيع',
 'Forms are generated from the saved question pool. Save the examination as a draft first, then generate, preview and approve the forms. You can also skip this step to use a single version with per-attempt shuffling.': 'تُولد '
                                                                                                                                                                                                                           'النماذج '
                                                                                                                                                                                                                           'من '
                                                                                                                                                                                                                           'مجمع '
                                                                                                                                                                                                                           'الأسئلة '
                                                                                                                                                                                                                           'المحفوظ. '
                                                                                                                                                                                                                           'احفظ '
                                                                                                                                                                                                                           'الامتحان '
                                                                                                                                                                                                                           'كمسودة '
                                                                                                                                                                                                                           'أولاً، '
                                                                                                                                                                                                                           'ثم '
                                                                                                                                                                                                                           'ولّد '
                                                                                                                                                                                                                           'النماذج '
                                                                                                                                                                                                                           'وعاينها '
                                                                                                                                                                                                                           'واعتمدها. '
                                                                                                                                                                                                                           'يمكنك '
                                                                                                                                                                                                                           'تخطي '
                                                                                                                                                                                                                           'هذه '
                                                                                                                                                                                                                           'الخطوة '
                                                                                                                                                                                                                           'لاستخدام '
                                                                                                                                                                                                                           'نسخة '
                                                                                                                                                                                                                           'واحدة '
                                                                                                                                                                                                                           'مع '
                                                                                                                                                                                                                           'خلط '
                                                                                                                                                                                                                           'لكل '
                                                                                                                                                                                                                           'محاولة.',
 'Forms are locked after students have started the examination.': 'النماذج مقفلة بعد بدء الطلاب الامتحان.',
 'Forms cannot be regenerated after students have started the examination.': 'لا يمكن إعادة توليد النماذج بعد بدء '
                                                                             'الطلاب الامتحان.',
 'Forms generated - preview and approve them.': 'تم توليد النماذج - عاينها واعتمدها.',
 'Forms have different total marks: %s.': 'للنماذج درجات كلية مختلفة: %s.',
 'Found inside a True/False section but worded as an open question - imported as essay.': 'وُجد ضمن قسم صح/خطأ لكنه '
                                                                                          'مصاغ كسؤال مفتوح - استورد '
                                                                                          'كمقالي.',
 'From': 'من',
 'Full': 'كاملة',
 'Full name': 'الاسم الكامل',
 'Full name *': 'الاسم الكامل *',
 'Full name must contain at least 2 characters.': 'يجب أن يحتوي الاسم الكامل على حرفين على الأقل.',
 'Full names': 'الأسماء الكاملة',
 'Full oversight of students, instructors, examinations and grades.': 'إشراف كامل على الطلاب وأعضاء هيئة التدريس '
                                                                      'والامتحانات والدرجات.',
 'General': 'عام',
 'General performance report': 'تقرير الأداء العام',
 'Generate Forms': 'توليد النماذج',
 'Generate Password': 'توليد كلمة مرور',
 'Generate Secure Password': 'توليد كلمة مرور آمنة',
 'Generate forms first.': 'ولّد النماذج أولاً.',
 'Generated': 'أُنشئ في',
 'Generated password: %s  (share it securely with the user)': 'كلمة المرور المولدة: %s  (شاركها بأمان مع المستخدم)',
 'Generated password: %s - share it securely.': 'كلمة المرور المولدة: %s - شاركها بطريقة آمنة.',
 'Good': 'جيدة',
 'Grade': 'التقدير',
 'Grade %s': 'التقدير %s',
 'Grade Adjustment History': 'سجل تعديل الدرجات',
 'Grade Management': 'إدارة الدرجات',
 'Grade adjustment history': 'سجل تعديل الدرجات',
 'Grade change': 'تغير التقدير',
 'Grade distribution': 'توزيع التقديرات',
 'Grade the pending subjective answers before overriding the total score.': 'صحّح الإجابات الذاتية المعلقة قبل تغيير '
                                                                            'الدرجة الإجمالية.',
 'Grade updated': 'تم تحديث الدرجة',
 'Grade updated to %s.': 'تم تحديث الدرجة إلى %s.',
 'Graded': 'مصحّح',
 'Grades': 'الدرجات',
 'Grading Status': 'حالة التصحيح',
 'Grading rubric (optional, staff only)': 'معايير التصحيح (اختياري، لهيئة التدريس فقط)',
 'Grading rule': 'قاعدة التصحيح',
 'Grant': 'منح',
 'Half': 'نصف',
 'Hard': 'صعب',
 'Hello, %s': 'أهلاً، %s',
 'Hidden from students': 'مخفية عن الطلاب',
 'Hide': 'إخفاء',
 'Highest %': 'الأعلى %',
 'Highest %s  •  Lowest %s  •  Attempts %d (%d running)': 'الأعلى %s  •  الأدنى %s  •  المحاولات %d (%d جارية)',
 'I have read and understood the instructions': 'قرأت التعليمات وفهمتها',
 'ID': 'المعرّف',
 'INCORRECT': 'خاطئة',
 'INSTRUCTIONS': 'التعليمات',
 'INSTRUCTOR FEEDBACK': 'ملاحظات الأستاذ',
 'Immediately with the result': 'فوراً مع النتيجة',
 'Import': 'استيراد',
 'Import Examination': 'استيراد امتحان',
 'Import PDF or pasted exams - Arabic and English': 'استيراد امتحانات PDF أو نصوص ملصوقة - عربي وإنجليزي',
 'Import Students CSV': 'استيراد الطلاب CSV',
 'Import an examination (PDF / text)': 'استيراد امتحان (PDF / نص)',
 'Import an examination first (PDF or pasted text).': 'استورد امتحاناً أولاً (PDF أو نص ملصوق).',
 'Import not found.': 'عملية الاستيراد غير موجودة.',
 'Import students first.': 'استورد الطلاب أولاً.',
 'Import students from CSV': 'استيراد الطلاب من CSV',
 'Import, verify, publish and grade your examinations.': 'استورد امتحاناتك ووثّقها وانشرها وصحّحها.',
 'Imported': 'تاريخ الاستيراد',
 'In progress': 'قيد التقدم',
 'Inactive': 'غير نشط',
 'Incorrect': 'خاطئة',
 'Information': 'معلومات',
 'Initial password': 'كلمة المرور الأولية',
 'Initial password *': 'كلمة المرور الأولية *',
 'Initials only': 'الأحرف الأولى فقط',
 'Install Tesseract OCR to read scanned pages, or paste the text instead.': 'ثبّت Tesseract OCR لقراءة الصفحات '
                                                                            'الممسوحة، أو الصق النص بدلاً من ذلك.',
 'Instant automatic grading with audited manual review': 'تصحيح آلي فوري مع مراجعة يدوية موثقة',
 'Instructions for students': 'تعليمات للطلاب',
 'Instructor': 'عضو هيئة التدريس',
 'Instructor #%s not found.': 'عضو هيئة التدريس رقم %s غير موجود.',
 'Instructor Management': 'إدارة أعضاء هيئة التدريس',
 'Instructor Overview': 'لوحة عضو هيئة التدريس',
 'Instructor comment: ': 'ملاحظة الأستاذ: ',
 'Instructor not found.': 'عضو هيئة التدريس غير موجود.',
 'Instructor permissions': 'صلاحيات عضو هيئة التدريس',
 'Instructor report': 'تقرير أعضاء هيئة التدريس',
 'Instructor-approved answer keys and multiple forms': 'مفاتيح إجابة يعتمدها الأستاذ ونماذج متعددة',
 'Instructors': 'أعضاء هيئة التدريس',
 'Instructors updated.': 'تم تحديث أعضاء هيئة التدريس.',
 'Instructors: %s': 'أعضاء هيئة التدريس: %s',
 'Integrity Log': 'سجل النزاهة',
 'Internal server error. The administrator can find details in the server log.': 'خطأ داخلي في الخادم. يجد المسؤول '
                                                                                 'التفاصيل في سجل الخادم.',
 'Invalid answer option.': 'خيار إجابة غير صالح.',
 'Invalid request arguments.': 'معطيات الطلب غير صحيحة.',
 'Invalid username or password.': 'اسم المستخدم أو كلمة المرور غير صحيحة.',
 'Keep editing later. Students cannot see drafts.': 'أكمل التعديل لاحقاً. لا يرى الطلاب المسودات.',
 'Key': 'المفتاح',
 'LETTER GRADE': 'التقدير',
 'Language': 'اللغة',
 'Last login': 'آخر دخول',
 'Last login %s': 'آخر دخول %s',
 'Later': 'لاحقاً',
 'Latest audited actions': 'أحدث الإجراءات المسجلة',
 'Latest result': 'آخر نتيجة',
 'Latest results': 'أحدث النتائج',
 'Latest submissions': 'أحدث الإجابات المسلّمة',
 'Leaderboard': 'لوحة الترتيب',
 'Leaderboard CSV': 'لوحة الترتيب CSV',
 'Leaderboard visibility for students': 'إظهار لوحة الترتيب للطلاب',
 'Leave': 'مغادرة',
 'Leave examination': 'مغادرة الامتحان',
 'Leave the builder': 'مغادرة المنشئ',
 'Leave the examination window?\n\nYour answers are saved, but the timer KEEPS RUNNING. You can resume from your dashboard until the time runs out.': 'مغادرة '
                                                                                                                                                      'نافذة '
                                                                                                                                                      'الامتحان؟\n'
                                                                                                                                                      '\n'
                                                                                                                                                      'إجاباتك '
                                                                                                                                                      'محفوظة '
                                                                                                                                                      'لكن '
                                                                                                                                                      'المؤقت '
                                                                                                                                                      'يستمر. '
                                                                                                                                                      'يمكنك '
                                                                                                                                                      'الاستئناف '
                                                                                                                                                      'من '
                                                                                                                                                      'لوحتك '
                                                                                                                                                      'حتى '
                                                                                                                                                      'ينتهي '
                                                                                                                                                      'الوقت.',
 'Leaving the examination window was recorded (%d).': 'سُجلت مغادرة نافذة الامتحان (%d).',
 'Less than 1 minute remaining!': 'بقيت أقل من دقيقة!',
 'Less than 5 minutes remaining.': 'بقي أقل من 5 دقائق.',
 'Letter Grade': 'التقدير',
 'Letter grade': 'التقدير',
 'Line': 'السطر',
 'Lines that could not be attached to a question. Nothing is discarded - copy anything missing into a question.': 'أسطر '
                                                                                                                  'لم '
                                                                                                                  'يمكن '
                                                                                                                  'إلحاقها '
                                                                                                                  'بسؤال. '
                                                                                                                  'لا '
                                                                                                                  'يُحذف '
                                                                                                                  'أي '
                                                                                                                  'نص '
                                                                                                                  '- '
                                                                                                                  'انسخ '
                                                                                                                  'أي '
                                                                                                                  'جزء '
                                                                                                                  'مفقود '
                                                                                                                  'إلى '
                                                                                                                  'سؤال.',
 'Live Monitor': 'المراقبة المباشرة',
 'Live monitor - %s': 'المراقبة المباشرة - %s',
 'Load Sample': 'تحميل نموذج',
 'Loading interface...': 'تحميل الواجهة...',
 'Local OCR': 'التعرف الضوئي المحلي',
 'Local database on this computer': 'قاعدة بيانات محلية على هذا الجهاز',
 'Local mode stores data in a database on this computer (single device / demo). Server mode connects every device to the central QMS PRO server.': 'الوضع '
                                                                                                                                                   'المحلي '
                                                                                                                                                   'يحفظ '
                                                                                                                                                   'البيانات '
                                                                                                                                                   'في '
                                                                                                                                                   'قاعدة '
                                                                                                                                                   'بيانات '
                                                                                                                                                   'على '
                                                                                                                                                   'هذا '
                                                                                                                                                   'الجهاز '
                                                                                                                                                   '(جهاز '
                                                                                                                                                   'واحد '
                                                                                                                                                   '/ '
                                                                                                                                                   'عرض '
                                                                                                                                                   'تجريبي). '
                                                                                                                                                   'وضع '
                                                                                                                                                   'الخادم '
                                                                                                                                                   'يربط '
                                                                                                                                                   'جميع '
                                                                                                                                                   'الأجهزة '
                                                                                                                                                   'بخادم '
                                                                                                                                                   'QMS '
                                                                                                                                                   'PRO '
                                                                                                                                                   'المركزي.',
 'Login successful': 'تم تسجيل الدخول',
 'Logout': 'تسجيل الخروج',
 'Logs when the exam window loses focus': 'يُسجل عند مغادرة نافذة الامتحان',
 'Lowest %': 'الأدنى %',
 'Malformed request.': 'طلب غير صالح.',
 'Manual': 'يدوي',
 'Manual Grading': 'التصحيح اليدوي',
 'Manual grading': 'تصحيح يدوي',
 'Manual grading of subjective answers': 'التصحيح اليدوي للإجابات الذاتية',
 'Manual score': 'درجة يدوية',
 'Mark Reviewed': 'تعليم كمراجَع',
 'Mark as Reviewed (no change)': 'تعليم كمراجَع (دون تغيير)',
 'Mark for Review': 'تعليم للمراجعة',
 'Marked as reviewed.': 'تم التعليم كمراجَع.',
 'Marked for Review': 'معلّم للمراجعة',
 'Marked for review': 'معلّم للمراجعة',
 'Marks': 'الدرجات',
 'Marks for question %d': 'درجة السؤال %d',
 'Marks for question %d in this examination': 'درجة السؤال %d في هذا الامتحان',
 'Marks: %s / %s': 'الدرجة: %s / %s',
 'Marks: pending / %s': 'الدرجة: معلقة / %s',
 'Maximum attempts': 'الحد الأقصى للمحاولات',
 'Maximum attempts *': 'الحد الأقصى للمحاولات *',
 'Medium': 'متوسط',
 'Member since %s': 'عضو منذ %s',
 'Metric': 'المؤشر',
 'Microsoft Entra ID sign-in is configured for tenant %s (experimental).': 'الدخول عبر Microsoft Entra ID مُعد '
                                                                           'للمستأجر %s (تجريبي).',
 'Microsoft account (simulated)': 'حساب Microsoft (محاكاة)',
 'Microsoft sign-in': 'الدخول عبر Microsoft',
 'Microsoft sign-in - DEMO ONLY': 'الدخول عبر Microsoft - تجريبي فقط',
 'Microsoft sign-in is configured but needs: pip install %s': 'الدخول عبر Microsoft مُعد لكنه يتطلب: pip install %s',
 'Microsoft sign-in is not configured (MS_TENANT_ID / MS_CLIENT_ID are empty). Normal login is unaffected.': 'الدخول '
                                                                                                             'عبر '
                                                                                                             'Microsoft '
                                                                                                             'غير مُعد '
                                                                                                             '(MS_TENANT_ID '
                                                                                                             '/ '
                                                                                                             'MS_CLIENT_ID '
                                                                                                             'فارغة). '
                                                                                                             'تسجيل '
                                                                                                             'الدخول '
                                                                                                             'العادي '
                                                                                                             'غير '
                                                                                                             'متأثر.',
 'Microsoft sign-in is not configured on this server.': 'الدخول عبر Microsoft غير مُعد على هذا الخادم.',
 'Microsoft sign-in is not configured.': 'الدخول عبر Microsoft غير مُعد.',
 'Microsoft sign-in was cancelled or failed: %s': 'أُلغي الدخول عبر Microsoft أو فشل: %s',
 'Midnight Blue': 'الأزرق الليلي',
 'Midterm': 'امتحان منتصف الفصل',
 'Min. 8 characters, letters + numbers': '8 أحرف على الأقل، حروف وأرقام',
 'Model answer': 'الإجابة النموذجية',
 'Model answer (optional, staff only)': 'الإجابة النموذجية (اختياري، لهيئة التدريس فقط)',
 'More than six options - check whether two questions were merged.': 'أكثر من ستة خيارات - تحقق من دمج سؤالين.',
 'Multiple choice (one answer)': 'اختيار من متعدد (إجابة واحدة)',
 'Multiple choice (several answers)': 'اختيار من متعدد (عدة إجابات)',
 'Multiple examination forms (A, B, C ...)': 'نماذج امتحان متعددة (A، B، C ...)',
 'My Courses': 'مقرراتي',
 'My Examinations': 'امتحاناتي',
 'My Profile': 'ملفي الشخصي',
 'My Results': 'نتائجي',
 'My courses': 'مقرراتي',
 'My examinations': 'امتحاناتي',
 'NAVIGATION': 'القائمة',
 'NOT PASSED': 'غير ناجح',
 'Name': 'الاسم',
 'Native (Windows / macOS)': 'أصلي (ويندوز / ماك)',
 'Needs review': 'تحتاج مراجعة',
 'New': 'جديد',
 'New %s': '%s جديد',
 'New Course': 'مقرر جديد',
 'New Examination': 'امتحان جديد',
 'New Question': 'سؤال جديد',
 'New examination: %s': 'امتحان جديد: %s',
 'New grade': 'التقدير الجديد',
 'New password': 'كلمة المرور الجديدة',
 'New question': 'سؤال جديد',
 'New score': 'الدرجة الجديدة',
 'New submission': 'إجابة جديدة',
 'Next  →': 'التالي  ←',
 'No': 'لا',
 'No %ss found.': 'لا توجد نتائج.',
 'No QMS PRO account is linked to %s. Ask the administrator to set this email on your account.': 'لا يوجد حساب QMS PRO '
                                                                                                 'مرتبط بـ %s. اطلب من '
                                                                                                 'مسؤول النظام إضافة '
                                                                                                 'هذا البريد إلى '
                                                                                                 'حسابك.',
 'No active enrolled students can take this examination (check enrollment / assignment).': 'لا يوجد طلاب مسجلون نشطون '
                                                                                           'يمكنهم أداء هذا الامتحان '
                                                                                           '(تحقق من التسجيل / '
                                                                                           'التوزيع).',
 'No activity recorded.': 'لا يوجد نشاط مسجل.',
 'No answer options found - imported as an essay question. Change the type if needed.': 'لم توجد خيارات إجابة - استورد '
                                                                                        'كسؤال مقالي. غيّر النوع إذا '
                                                                                        'لزم.',
 'No assigned courses': 'لا توجد مقررات معينة',
 'No attempts remaining (%d of %d used).': 'لا توجد محاولات متبقية (استُخدمت %d من %d).',
 'No attempts yet.': 'لا توجد محاولات بعد.',
 'No bank questions to add.': 'لا توجد أسئلة في البنك للإضافة.',
 'No courses yet': 'لا توجد مقررات بعد',
 'No courses yet.': 'لا توجد مقررات بعد.',
 'No demo accounts.': 'لا توجد حسابات تجريبية.',
 'No department': 'بدون قسم',
 'No eligible students.': 'لا يوجد طلاب مؤهلون.',
 'No examination form could be assigned to you. Contact your instructor.': 'تعذر توزيع نموذج امتحان عليك. تواصل مع '
                                                                           'أستاذك.',
 'No examination forms have been generated.': 'لم يتم توليد نماذج للامتحان.',
 'No examinations found.': 'لا توجد امتحانات.',
 'No examinations right now': 'لا توجد امتحانات حالياً',
 'No exports yet.': 'لا توجد ملفات مصدرة بعد.',
 'No file selected': 'لم يتم اختيار ملف',
 'No forms generated.': 'لم يتم توليد نماذج.',
 'No graded attempts yet.': 'لا توجد محاولات مصححة بعد.',
 'No imports yet.': 'لا توجد عمليات استيراد بعد.',
 'No integrity events recorded.': 'لا توجد أحداث نزاهة مسجلة.',
 'No manual adjustments yet - the automatic score is in effect.': 'لا توجد تعديلات يدوية - الدرجة الآلية سارية.',
 'No manual grade adjustments recorded.': 'لا توجد تعديلات يدوية مسجلة.',
 'No number': 'بدون رقم',
 "No numbered questions were recognised. Check the text format (e.g. '1.', 'Q1:', 'س1:').": 'لم يتم التعرف على أسئلة '
                                                                                            'مرقمة. تحقق من تنسيق النص '
                                                                                            "(مثل '1.' أو 'Q1:' أو "
                                                                                            "'س1:').",
 'No program': 'بدون برنامج',
 'No question marks were changed.': 'لم تتغير درجات الأسئلة.',
 'No questions added yet. You can save a draft, but publishing needs questions.': 'لم تُضف أسئلة بعد. يمكنك الحفظ '
                                                                                  'كمسودة، لكن النشر يتطلب أسئلة.',
 'No questions match your filters.': 'لا توجد أسئلة مطابقة.',
 'No questions yet': 'لا توجد أسئلة بعد',
 'No questions yet - add verified questions from the bank.': 'لا توجد أسئلة بعد - أضف أسئلة موثّقة من البنك.',
 'No ranked results yet.': 'لا توجد نتائج مرتبة بعد.',
 'No records found.': 'لا توجد سجلات.',
 'No released results yet': 'لا توجد نتائج معلنة بعد',
 'No results found.': 'لا توجد نتائج.',
 'No results yet - take an examination to see it here.': 'لا توجد نتائج بعد - أدِّ امتحاناً لتظهر هنا.',
 'No special instructions.': 'لا توجد تعليمات خاصة.',
 'No students are enrolled yet.': 'لا يوجد طلاب مسجلون بعد.',
 'No submissions match your filters.': 'لا توجد إجابات مطابقة.',
 'No verified questions. Import or create questions and verify their keys.': 'لا توجد أسئلة موثّقة. استورد أو أنشئ '
                                                                             'أسئلة ووثّق مفاتيحها.',
 'No.': 'رقم',
 'Not allowed.': 'غير مسموح.',
 'Not answered': 'لم تتم الإجابة',
 'Not found: %s': 'غير موجود: %s',
 'Not passed': 'غير ناجح',
 'Nothing to review': 'لا يوجد ما يراجع',
 'Notification duration (seconds)': 'مدة الإشعار (بالثواني)',
 'Notifications': 'الإشعارات',
 'Notifications (%d)': 'الإشعارات (%d)',
 'Now': 'الآن',
 'Number of forms': 'عدد النماذج',
 'Numbering jumps from %d to %d - check for missing questions.': 'الترقيم يقفز من %d إلى %d - تحقق من وجود أسئلة '
                                                                 'مفقودة.',
 'Numeric rule: every accepted answer must be a number.': 'القاعدة الرقمية: يجب أن تكون كل إجابة مقبولة رقماً.',
 'Numeric value with tolerance': 'قيمة رقمية مع هامش سماح',
 'OCR was turned off.': 'تم إيقاف التعرف الضوئي.',
 'OK': 'موافق',
 'ORIGINAL AUTO SCORE': 'الدرجة الآلية الأصلية',
 'Objective questions are graded automatically as soon as you submit; written answers are graded later by your instructor.': 'تُصحح '
                                                                                                                             'الأسئلة '
                                                                                                                             'الموضوعية '
                                                                                                                             'تلقائياً '
                                                                                                                             'فور '
                                                                                                                             'التسليم؛ '
                                                                                                                             'ويصحح '
                                                                                                                             'أستاذك '
                                                                                                                             'الإجابات '
                                                                                                                             'المكتوبة '
                                                                                                                             'لاحقاً.',
 'Objective questions are graded instantly': 'تُصحَّح الأسئلة الموضوعية فوراً',
 'Office': 'المكتب',
 'Only %s accounts may sign in with Microsoft.': 'يُسمح فقط لحسابات %s بالدخول عبر Microsoft.',
 'Only PDF files can be uploaded.': 'يمكن رفع ملفات PDF فقط.',
 'Only one answer can be selected for this question.': 'يمكن اختيار إجابة واحدة فقط لهذا السؤال.',
 'Only one option was found.': 'وُجد خيار واحد فقط.',
 'Only published examinations can be closed.': 'يمكن إغلاق الامتحانات المنشورة فقط.',
 'Only released results are shown with scores.': 'تظهر الدرجات للنتائج المعلنة فقط.',
 'Only students enrolled in the course can take the examination.': 'يمكن للطلاب المسجلين في المقرر فقط أداء الامتحان.',
 'Only when I release it': 'فقط عندما أعلنه',
 'Open & Grade': 'فتح وتصحيح',
 "Open '%s' for students immediately?": "فتح '%s' للطلاب فوراً؟",
 'Open Exports Folder': 'فتح مجلد التصدير',
 'Open Grading': 'فتح التصحيح',
 'Open Now': 'فتح الآن',
 'Open Result': 'فتح النتيجة',
 'Open Selected File': 'فتح الملف المحدد',
 'Open all notifications': 'فتح جميع الإشعارات',
 'Open examination': 'فتح الامتحان',
 'Open file': 'فتح الملف',
 'Open the question bank': 'فتح بنك الأسئلة',
 'Opens on %s.': 'يُفتح في %s.',
 'Option %s': 'الخيار %s',
 'Option letters are not consecutive - check for missing or merged options.': 'حروف الخيارات غير متتالية - تحقق من '
                                                                              'خيارات مفقودة أو مدمجة.',
 'Optional. Format: YYYY-MM-DD HH:MM (24-hour). Leave empty for no limit.': 'اختياري. التنسيق: YYYY-MM-DD HH:MM (24 '
                                                                            'ساعة). اتركه فارغاً لعدم التقييد.',
 'Options (form order)': 'الخيارات (بترتيب النموذج)',
 'Original auto score': 'الدرجة الآلية الأصلية',
 'Original automatic score restored.': 'تمت استعادة الدرجة الآلية الأصلية.',
 'Original extracted text:': 'النص المستخرج الأصلي:',
 'Original: %s / %s (%s). Per-question marks are restored too; the change is audited.': 'الأصلية: %s / %s (%s). '
                                                                                        'تُستعاد درجات الأسئلة أيضاً؛ '
                                                                                        'ويُسجل التغيير.',
 'Outcome': 'النتيجة',
 'Overall Score': 'الدرجة الإجمالية',
 'Overview': 'نظرة عامة',
 'Owner': 'المالك',
 'PASS MARK': 'درجة النجاح',
 'PASSWORD': 'كلمة المرور',
 'PDF analysed. Review each question and set the correct answers.': 'تم تحليل ملف PDF. راجع كل سؤال وحدد الإجابات '
                                                                    'الصحيحة.',
 'PROVISIONAL RESULT - %s mark(s) from %d written answer(s) are awaiting manual grading. Your final result will update automatically.': 'نتيجة '
                                                                                                                                        'مبدئية '
                                                                                                                                        '- '
                                                                                                                                        '%s '
                                                                                                                                        'درجة '
                                                                                                                                        'من '
                                                                                                                                        '%d '
                                                                                                                                        'إجابة '
                                                                                                                                        'مكتوبة '
                                                                                                                                        'بانتظار '
                                                                                                                                        'التصحيح '
                                                                                                                                        'اليدوي. '
                                                                                                                                        'ستتحدث '
                                                                                                                                        'نتيجتك '
                                                                                                                                        'النهائية '
                                                                                                                                        'تلقائياً.',
 'Page': 'الصفحة',
 'Page %d has no selectable text (probably scanned). %s': 'الصفحة %d لا تحتوي نصاً قابلاً للتحديد (غالباً ممسوحة). %s',
 'Page %d has no selectable text.': 'الصفحة %d لا تحتوي نصاً قابلاً للتحديد.',
 'Page %d has no selectable text; OCR needs PyMuPDF installed.': 'الصفحة %d لا تحتوي نصاً قابلاً للتحديد؛ يتطلب التعرف '
                                                                 'الضوئي تثبيت PyMuPDF.',
 'Page %d: Arabic text was stored in visual order and has been re-ordered - check the extracted wording.': 'الصفحة %d: '
                                                                                                           'النص '
                                                                                                           'العربي '
                                                                                                           'مخزن '
                                                                                                           'بترتيب '
                                                                                                           'مرئي وتمت '
                                                                                                           'إعادة '
                                                                                                           'ترتيبه - '
                                                                                                           'تحقق من '
                                                                                                           'الصياغة '
                                                                                                           'المستخرجة.',
 'Page %d: OCR failed (%s).': 'الصفحة %d: فشل التعرف الضوئي (%s).',
 'Page %d: OCR found almost no text - the page may be blank or unreadable.': 'الصفحة %d: لم يجد التعرف الضوئي نصاً '
                                                                             'تقريباً - قد تكون الصفحة فارغة أو غير '
                                                                             'مقروءة.',
 'Partial credit (right minus wrong selections)': 'درجة جزئية (الصحيح ناقص الخاطئ)',
 'Partial marks': 'درجات جزئية',
 'Partially correct': 'صحيحة جزئياً',
 'Pass / fail rates': 'نسب النجاح والرسوب',
 'Pass and fail counts per examination.': 'أعداد الناجحين والراسبين لكل امتحان.',
 'Pass rate': 'نسبة النجاح',
 'Pass rate %': 'نسبة النجاح %',
 'Passed': 'ناجح',
 'Passing percentage': 'نسبة النجاح',
 'Passing percentage *': 'نسبة النجاح *',
 'Password generated': 'تم توليد كلمة المرور',
 'Password is too long (maximum 128 characters).': 'كلمة المرور طويلة جداً (الحد 128 حرفاً).',
 'Password must contain at least 8 characters.': 'يجب أن تحتوي كلمة المرور على 8 أحرف على الأقل.',
 'Password must contain both letters and numbers.': 'يجب أن تحتوي كلمة المرور على حروف وأرقام.',
 'Password reset': 'إعادة تعيين كلمة المرور',
 'Password reset successfully.': 'تمت إعادة تعيين كلمة المرور.',
 'Password strength': 'قوة كلمة المرور',
 'Password strength: %s': 'قوة كلمة المرور: %s',
 'Password updated.': 'تم تحديث كلمة المرور.',
 'Paste Text': 'لصق النص',
 'Paste the examination text first.': 'الصق نص الامتحان أولاً.',
 'Pasted examination': 'امتحان ملصوق',
 'Pending': 'معلّق',
 'Pending (manual)': 'معلقة (يدوي)',
 'Pending (not started)': 'معلّقة (لم تبدأ)',
 'Pending release': 'بانتظار الإعلان',
 'Pending review': 'بانتظار المراجعة',
 'Per attempt, or inside each generated form': 'لكل محاولة، أو داخل كل نموذج مولّد',
 'Per course: instructors, students, examinations, averages.': 'لكل مقرر: أعضاء هيئة التدريس والطلاب والامتحانات '
                                                               'والمتوسطات.',
 'Per examination: forms, attempts, averages, pass rate, focus losses.': 'لكل امتحان: النماذج والمحاولات والمتوسطات '
                                                                         'ونسبة النجاح وفقدان التركيز.',
 'Per instructor: courses, examinations, submissions.': 'لكل عضو هيئة تدريس: المقررات والامتحانات والإجابات.',
 'Per student: results, average, best, passed and failed.': 'لكل طالب: النتائج والمتوسط والأعلى والنجاح والرسوب.',
 'Percent': 'النسبة',
 'Percentage': 'النسبة المئوية',
 'Performance Report TXT': 'تقرير الأداء TXT',
 'Permanently delete %s (@%s)?\nAccounts with examination history cannot be deleted - deactivate them instead.': 'حذف '
                                                                                                                 '%s '
                                                                                                                 '(@%s) '
                                                                                                                 'نهائياً؟\n'
                                                                                                                 'لا '
                                                                                                                 'يمكن '
                                                                                                                 'حذف '
                                                                                                                 'حسابات '
                                                                                                                 'لها '
                                                                                                                 'سجل '
                                                                                                                 'امتحانات '
                                                                                                                 '- '
                                                                                                                 'عطّلها '
                                                                                                                 'بدلاً '
                                                                                                                 'من '
                                                                                                                 'ذلك.',
 "Permanently delete '%s'? This is only possible when no student has attempted it.": "حذف '%s' نهائياً؟ يمكن ذلك فقط "
                                                                                     'إذا لم يؤدِّه أي طالب.',
 'Permissions updated.': 'تم تحديث الصلاحيات.',
 'Personal information': 'المعلومات الشخصية',
 'Please check': 'يرجى التحقق',
 'Please check this step': 'يرجى التحقق من هذه الخطوة',
 'Please do not close the application.': 'يرجى عدم إغلاق التطبيق.',
 'Please enter a reason/comment for this grade change (at least 3 characters).': 'يرجى إدخال سبب لتغيير الدرجة (3 أحرف '
                                                                                 'على الأقل).',
 'Please enter a valid email address.': 'يرجى إدخال بريد إلكتروني صحيح.',
 'Please enter both your username and password.': 'يرجى إدخال اسم المستخدم وكلمة المرور.',
 'Please review': 'يرجى المراجعة',
 'Please select %s first.': 'يرجى اختيار %s أولاً.',
 'Please select a question first.': 'يرجى اختيار سؤال أولاً.',
 'Please sign in again.': 'يرجى تسجيل الدخول مجدداً.',
 'Pool approved': 'تم اعتماد المجمع',
 'Pool not approved yet': 'المجمع غير معتمد بعد',
 'Preferences applied.': 'تم تطبيق التفضيلات.',
 'Preparing workspace...': 'تجهيز مساحة العمل...',
 'Preview': 'معاينة',
 'Preview and approve the generated examination forms first.': 'عاين نماذج الامتحان المولدة واعتمدها أولاً.',
 'Previous': 'السابق',
 'Previous grade': 'التقدير السابق',
 'Previous score': 'الدرجة السابقة',
 'Problem': 'المشكلة',
 'Production': 'إنتاج',
 'Profile': 'الملف الشخصي',
 'Profile updated.': 'تم تحديث الملف الشخصي.',
 'Program': 'البرنامج',
 'Program / Major': 'البرنامج / التخصص',
 'Provisional': 'مبدئي',
 'Publish': 'نشر',
 "Publish '%s' now? Students of the course will see it in Available Examinations.": "نشر '%s' الآن؟ سيراه طلاب المقرر "
                                                                                    'في الامتحانات المتاحة.',
 'Publish Examination': 'نشر الامتحان',
 'Publish examination': 'نشر الامتحان',
 'Published': 'منشور',
 'Published = open with no closing date  •  Active = open inside a running time window': 'منشور = مفتوح دون موعد '
                                                                                         'إغلاق  •  نشط = مفتوح ضمن '
                                                                                         'فترة زمنية جارية',
 'Publishing requires every check above to pass. Saved changes are re-checked by the server.': 'يتطلب النشر اجتياز '
                                                                                               'جميع الفحوص أعلاه. '
                                                                                               'يعيد الخادم فحص '
                                                                                               'التغييرات المحفوظة.',
 'Python / Tk': 'Python / Tk',
 'QMS PRO': 'QMS PRO',
 'QUESTION %d': 'السؤال %d',
 'QUESTION %d OF %d': 'السؤال %d من %d',
 'QUESTIONS': 'الأسئلة',
 'Qs': 'أسئلة',
 'Question': 'السؤال',
 'Question #%s belongs to another course.': 'السؤال رقم %s يتبع مقرراً آخر.',
 'Question #%s is not approved or its answer key is not verified.': 'السؤال رقم %s غير معتمد أو مفتاحه غير موثّق.',
 'Question #%s no longer exists.': 'السؤال رقم %s لم يعد موجوداً.',
 'Question %d (#%d) has not been approved.': 'السؤال %d (رقم %d) غير معتمد.',
 'Question %d (#%d): Correct answer not configured or not verified.': 'السؤال %d (رقم %d): لم يتم تحديد الإجابة '
                                                                      'الصحيحة أو لم توثّق.',
 'Question Bank': 'بنك الأسئلة',
 'Question Preview': 'معاينة السؤال',
 'Question deleted.': 'تم حذف السؤال.',
 'Question marks': 'درجة السؤال',
 'Question navigator': 'متصفح الأسئلة',
 'Question not found in this attempt.': 'السؤال غير موجود في هذه المحاولة.',
 'Question not found.': 'السؤال غير موجود.',
 'Question number %d appears more than once.': 'رقم السؤال %d مكرر.',
 'Question performance': 'أداء الأسئلة',
 'Question pool approved. All questions are in your question bank.': 'تم اعتماد مجمع الأسئلة. جميع الأسئلة في بنك '
                                                                     'أسئلتك.',
 'Question text': 'نص السؤال',
 'Question text cannot be empty.': 'لا يمكن أن يكون نص السؤال فارغاً.',
 'Question text is very short - check the extraction.': 'نص السؤال قصير جداً - تحقق من الاستخراج.',
 'Question type': 'نوع السؤال',
 'Question verified and approved.': 'تم توثيق السؤال واعتماده.',
 'Question-level statistics': 'إحصاءات الأسئلة',
 'Questions': 'الأسئلة',
 'Questions cannot be changed after students have started attempts.': 'لا يمكن تغيير الأسئلة بعد بدء الطلاب المحاولات.',
 'Questions per form': 'عدد الأسئلة لكل نموذج',
 'Quick actions': 'إجراءات سريعة',
 'Quiz': 'اختبار قصير',
 'RULES': 'القواعد',
 'Random': 'عشوائي',
 'Randomize answer options': 'ترتيب عشوائي للخيارات',
 'Randomize question order': 'ترتيب عشوائي للأسئلة',
 'Rank': 'الترتيب',
 'Read every question carefully. Your answers are saved automatically. The examination is submitted automatically when the timer reaches zero.': 'اقرأ '
                                                                                                                                                 'كل '
                                                                                                                                                 'سؤال '
                                                                                                                                                 'بعناية. '
                                                                                                                                                 'تُحفظ '
                                                                                                                                                 'إجاباتك '
                                                                                                                                                 'تلقائياً '
                                                                                                                                                 'ويُسلّم '
                                                                                                                                                 'الامتحان '
                                                                                                                                                 'تلقائياً '
                                                                                                                                                 'عند '
                                                                                                                                                 'انتهاء '
                                                                                                                                                 'الوقت.',
 'Readable text reports (TXT)': 'تقارير نصية مقروءة (TXT)',
 'Ready': 'جاهز',
 'Reason': 'السبب',
 'Reason (required when changing automatic marks)': 'السبب (مطلوب عند تغيير الدرجات الآلية)',
 'Reason / comment': 'السبب / ملاحظة',
 'Reason / comment *': 'السبب / ملاحظة *',
 'Recent activity': 'النشاط الأخير',
 'Recent exports': 'الملفات المصدرة مؤخراً',
 'Recent imports': 'عمليات الاستيراد الأخيرة',
 'Recent messages about examinations, submissions and grades.': 'أحدث الرسائل عن الامتحانات والإجابات والدرجات.',
 'Recent submissions': 'أحدث الإجابات',
 'Recommended': 'مستحسن',
 'Recommended on slow computers or for motion sensitivity': 'مستحسن للأجهزة البطيئة أو للحساسية من الحركة',
 'Record': 'السجل',
 'Record ID': 'رقم السجل',
 'Record Type': 'نوع السجل',
 'Reduced motion (turn off animations)': 'تقليل الحركة (إيقاف الرسوم المتحركة)',
 'Refresh': 'تحديث',
 'Regenerate This Form': 'إعادة توليد هذا النموذج',
 'Release': 'إعلان',
 'Release / Withhold': 'إعلان / حجب',
 'Release Answer Key': 'إعلان مفتاح الإجابة',
 'Release Results': 'إعلان النتائج',
 "Release all results and feedback for '%s' to students?": "إعلان جميع نتائج '%s' وملاحظاتها للطلاب؟",
 'Release answer key': 'إعلان مفتاح الإجابة',
 'Release result & feedback to the student': 'إعلان النتيجة والملاحظات للطالب',
 'Release results': 'إعلان النتائج',
 'Release the answer key': 'إعلان مفتاح الإجابة',
 'Released': 'مُعلن',
 'Remaining': 'المتبقي',
 'Remaining time is calculated by the server clock. Focus losses are indicators, not proof of misconduct.': 'يُحسب '
                                                                                                            'الوقت '
                                                                                                            'المتبقي '
                                                                                                            'بساعة '
                                                                                                            'الخادم. '
                                                                                                            'فقدان '
                                                                                                            'التركيز '
                                                                                                            'مؤشر '
                                                                                                            'للمراجعة '
                                                                                                            'وليس '
                                                                                                            'دليلاً '
                                                                                                            'على '
                                                                                                            'المخالفة.',
 'Remove': 'إزالة',
 'Remove %s from this course? Their examination records are kept.': 'إزالة %s من هذا المقرر؟ تُحفظ سجلات امتحاناته.',
 'Remove Selected Student': 'إزالة الطالب المحدد',
 'Remove enrollment': 'إلغاء التسجيل',
 'Report exported': 'تم تصدير التقرير',
 'Reports': 'التقارير',
 'Reports & Exports': 'التقارير والتصدير',
 'Requires a future start date/time. Opens automatically.': 'يتطلب وقت بدء مستقبلياً. يُفتح تلقائياً.',
 'Reset Password': 'إعادة تعيين كلمة المرور',
 'Reset password': 'إعادة تعيين كلمة المرور',
 'Restore': 'استعادة',
 'Restore Original': 'استعادة الأصلية',
 'Restore original score': 'استعادة الدرجة الأصلية',
 'Restore the original automatic score': 'استعادة الدرجة الآلية الأصلية',
 'Restore the original automatic score of %s?': 'استعادة الدرجة الآلية الأصلية %s؟',
 'Restored original': 'استعادة الأصلية',
 'Restored the original automatic score': 'تمت استعادة الدرجة الآلية الأصلية',
 'Result': 'النتيجة',
 'Result %s.': 'النتيجة %s.',
 'Result & feedback available': 'النتيجة والملاحظات متاحة',
 'Result ID': 'رقم النتيجة',
 'Result not found.': 'النتيجة غير موجودة.',
 'Result released': 'تم إعلان النتيجة',
 'Results': 'النتائج',
 'Results & Grades': 'النتائج والدرجات',
 'Results released': 'النتائج المعلنة',
 'Resume': 'استئناف',
 'Resume Examination': 'استئناف الامتحان',
 'Returned to the examination window': 'العودة إلى نافذة الامتحان',
 'Review Answers': 'مراجعة الإجابات',
 'Review answer keys': 'مراجعة مفاتيح الإجابة',
 'Review pending submissions': 'مراجعة الإجابات المعلقة',
 'Reviewed': 'تمت المراجعة',
 'Revoke': 'سحب',
 'Role': 'الدور',
 'Royal Violet': 'البنفسجي الملكي',
 'Rubric': 'معايير التصحيح',
 'SCORE': 'الدرجة',
 'STATUS': 'الحالة',
 'STUDENT': 'الطالب',
 'SUBMITTED': 'التسليم',
 'Same questions, different order': 'الأسئلة نفسها بترتيب مختلف',
 'Save': 'حفظ',
 'Save & Apply': 'حفظ وتطبيق',
 'Save & Publish': 'الحفظ والنشر',
 'Save & Verify': 'حفظ وتوثيق',
 'Save & Verify (answer key confirmed)': 'حفظ وتوثيق (تم تأكيد مفتاح الإجابة)',
 'Save Changes': 'حفظ التغييرات',
 'Save Credentials CSV': 'حفظ بيانات الدخول CSV',
 'Save Draft': 'حفظ كمسودة',
 'Save Draft and Set Up Forms': 'حفظ المسودة وإعداد النماذج',
 'Save Feedback': 'حفظ الملاحظات',
 'Save Grade': 'حفظ الدرجة',
 'Save Marks & Comments': 'حفظ الدرجات والملاحظات',
 'Save Password': 'حفظ كلمة المرور',
 'Save Profile': 'حفظ الملف الشخصي',
 'Save Revised Grade': 'حفظ الدرجة المعدلة',
 'Save System Settings': 'حفظ إعدادات النظام',
 'Save as Draft': 'حفظ كمسودة',
 'Save revised grade': 'حفظ الدرجة المعدلة',
 'Save the examination to run the full publication checks (forms, enrollment).': 'احفظ الامتحان لتشغيل فحوص النشر '
                                                                                 'الكاملة (النماذج، التسجيل).',
 'Saved %s': 'تم حفظ %s',
 'Saved %s - store it securely and delete it after distribution.': 'تم حفظ %s - احفظه بأمان واحذفه بعد التوزيع.',
 'Saved as a draft - verify its answer key before adding it to an examination.': 'حُفظ كمسودة - وثّق مفتاح إجابته قبل '
                                                                                 'إضافته لامتحان.',
 'Saved for your account on this database.': 'محفوظة لحسابك في قاعدة البيانات هذه.',
 'Saving...': 'جارٍ الحفظ...',
 'Schedule Examination': 'جدولة الامتحان',
 'Scheduled': 'مجدول',
 'Schema version': 'إصدار المخطط',
 'Score': 'الدرجة',
 'Scores are scaled to the total marks. Letter grades: A ≥ 90%, B ≥ 80%, C ≥ 70%, F below 70%.': 'تُحوَّل الدرجات إلى '
                                                                                                 'الدرجة الكلية. '
                                                                                                 'التقديرات: A ≥ 90%، '
                                                                                                 'B ≥ 80%، C ≥ 70%، F '
                                                                                                 'أقل من 70%.',
 'Search': 'بحث',
 'Section': 'القسم',
 'Select ALL correct answers.': 'اختر جميع الإجابات الصحيحة.',
 'Select all shown': 'تحديد المعروضين',
 'Select an examination first.': 'اختر امتحاناً أولاً.',
 'Select at least one student or make it available to all students.': 'اختر طالباً واحداً على الأقل أو اجعله متاحاً '
                                                                      'لجميع الطلاب.',
 'Select it (you must still verify)': 'حدّدها (يجب التوثيق بعد ذلك)',
 'Semester': 'الفصل الدراسي',
 'Server address': 'عنوان الخادم',
 'Server mode': 'وضع الخادم',
 'Set Marks': 'تحديد الدرجة',
 'Set a new password for %s (@%s).': 'تعيين كلمة مرور جديدة لـ %s (@%s).',
 'Set the overall score directly': 'تحديد الدرجة الإجمالية مباشرة',
 'Settings': 'الإعدادات',
 'Shared': 'مشترك',
 'Short answer (exact rule)': 'إجابة قصيرة (قاعدة دقيقة)',
 'Shortcuts: number keys select an answer  •  ← / → move  •  F mark for review': 'اختصارات: أرقام لوحة المفاتيح '
                                                                                 'لاختيار إجابة  •  ← / → للتنقل  •  F '
                                                                                 'للتعليم للمراجعة',
 'Show': 'إظهار',
 'Show answer key': 'إظهار مفتاح الإجابة',
 'Show answer key (staff only)': 'إظهار مفتاح الإجابة (لهيئة التدريس فقط)',
 'Show correct answers in the review': 'إظهار الإجابات الصحيحة في المراجعة',
 'Show inactive': 'إظهار غير النشطين',
 'Show information notifications': 'إظهار إشعارات المعلومات',
 'Show question-by-question feedback': 'إظهار ملاحظات لكل سؤال',
 'Show results immediately after submission': 'إظهار النتيجة فور التسليم',
 'Show success notifications': 'إظهار إشعارات النجاح',
 'Showing %d most recent matching entries': 'عرض أحدث %d سجل مطابق',
 'Sign In': 'تسجيل الدخول',
 'Sign Out': 'تسجيل الخروج',
 'Sign in with Microsoft (DEMO ONLY - simulated)': 'الدخول عبر Microsoft (تجريبي فقط - محاكاة)',
 'Sign in with Microsoft (experimental)': 'الدخول عبر Microsoft (تجريبي)',
 'Sign out': 'تسجيل الخروج',
 'Sign out of QMS PRO?': 'تسجيل الخروج من QMS PRO؟',
 'Signed in as %s (%s).': 'تم الدخول باسم %s (%s).',
 'Signing in...': 'جارٍ تسجيل الدخول...',
 'Single version (per-attempt shuffle)': 'نسخة واحدة (خلط لكل محاولة)',
 'Single version: every student gets the pool with per-attempt shuffling.': 'نسخة واحدة: يحصل كل طالب على المجمع مع '
                                                                            'خلط لكل محاولة.',
 'Size': 'الحجم',
 'Some pages were read with OCR - check those questions carefully.': 'قُرئت بعض الصفحات بالتعرف الضوئي - راجع تلك '
                                                                     'الأسئلة بعناية.',
 'Something went wrong. The error was logged and the application keeps running.': 'حدث خطأ. سُجل الخطأ ويستمر التطبيق '
                                                                                  'في العمل.',
 'Source': 'المصدر',
 'Start Examination': 'بدء الامتحان',
 'Start date/time': 'تاريخ/وقت البدء',
 'Started': 'بدأ في',
 'Starting services...': 'تشغيل الخدمات...',
 'Starting...': 'جارٍ البدء...',
 'Statistics': 'الإحصاءات',
 'Statistics - %s': 'الإحصاءات - %s',
 'Status': 'الحالة',
 'Strong': 'قوية',
 'Student': 'الطالب',
 'Student #%s is not enrolled in this course.': 'الطالب رقم %s غير مسجل في هذا المقرر.',
 'Student #%s not found.': 'الطالب رقم %s غير موجود.',
 'Student Assignments': 'توزيع الطلاب',
 'Student Management': 'إدارة الطلاب',
 'Student No.': 'الرقم الجامعي',
 'Student No. %s': 'الرقم الجامعي %s',
 'Student Overview': 'لوحة الطالب',
 'Student Preview': 'معاينة الطالب',
 'Student Submissions': 'إجابات الطلاب',
 'Student assignment': 'توزيع الطلاب',
 'Student number': 'الرقم الجامعي',
 'Student performance': 'أداء الطلاب',
 'Student submissions': 'إجابات الطلاب',
 'Student view of the question pool (each form may order questions and options differently).': 'عرض الطالب لمجمع '
                                                                                               'الأسئلة (قد يرتب كل '
                                                                                               'نموذج الأسئلة '
                                                                                               'والخيارات بشكل مختلف).',
 "Student's answer": 'إجابة الطالب',
 'Students': 'الطلاب',
 'Students & Instructors': 'الطلاب وأعضاء هيئة التدريس',
 'Students have already answered this question in an examination. Its type, options and answer key are locked - create a new question instead.': 'أجاب '
                                                                                                                                                 'الطلاب '
                                                                                                                                                 'بالفعل '
                                                                                                                                                 'عن '
                                                                                                                                                 'هذا '
                                                                                                                                                 'السؤال '
                                                                                                                                                 'في '
                                                                                                                                                 'امتحان. '
                                                                                                                                                 'نوعه '
                                                                                                                                                 'وخياراته '
                                                                                                                                                 'ومفتاحه '
                                                                                                                                                 'مقفلة '
                                                                                                                                                 '- '
                                                                                                                                                 'أنشئ '
                                                                                                                                                 'سؤالاً '
                                                                                                                                                 'جديداً '
                                                                                                                                                 'بدلاً '
                                                                                                                                                 'من '
                                                                                                                                                 'ذلك.',
 'Students have already attempted this examination, so total marks, passing percentage and randomization cannot change.': 'أدى '
                                                                                                                          'الطلاب '
                                                                                                                          'هذا '
                                                                                                                          'الامتحان '
                                                                                                                          'بالفعل، '
                                                                                                                          'لذا '
                                                                                                                          'لا '
                                                                                                                          'يمكن '
                                                                                                                          'تغيير '
                                                                                                                          'الدرجة '
                                                                                                                          'الكلية '
                                                                                                                          'ونسبة '
                                                                                                                          'النجاح '
                                                                                                                          'والترتيب '
                                                                                                                          'العشوائي.',
 'Students have attempted this examination. Close or archive it instead; deleting would destroy results.': 'أدى الطلاب '
                                                                                                           'هذا '
                                                                                                           'الامتحان. '
                                                                                                           'أغلقه أو '
                                                                                                           'أرشفه '
                                                                                                           'بدلاً من '
                                                                                                           'حذفه؛ '
                                                                                                           'الحذف '
                                                                                                           'سيتلف '
                                                                                                           'النتائج.',
 'Students see feedback and their grade only when the result is released.': 'يرى الطلاب الملاحظات ودرجاتهم فقط عند '
                                                                            'إعلان النتيجة.',
 'Subject to the release option below': 'وفق خيار الإعلان أدناه',
 'Subjective answers are still waiting for manual grading.': 'ما زالت الإجابات الذاتية بانتظار التصحيح اليدوي.',
 'Submission marked as reviewed.': 'تم تعليم الإجابة كمراجَعة.',
 'Submission problem': 'مشكلة في التسليم',
 'Submission received': 'تم استلام الإجابة',
 'Submission successful': 'تم التسليم بنجاح',
 'Submissions': 'الإجابات المسلّمة',
 'Submit Examination': 'تسليم الامتحان',
 'Submit examination': 'تسليم الامتحان',
 'Submit your examination now? You cannot change answers afterwards.': 'تسليم امتحانك الآن؟ لا يمكنك تغيير الإجابات '
                                                                       'بعد ذلك.',
 'Submitted': 'وقت التسليم',
 'Submitted %s  •  focus losses: %d  •  clock anomalies: %d%s': 'سُلّم %s  •  فقدان التركيز: %d  •  خلل الساعة: %d%s',
 'Submitted At': 'وقت التسليم',
 'Submitting and grading your examination...': 'جارٍ تسليم امتحانك وتصحيحه...',
 'Success': 'تم بنجاح',
 'System': 'النظام',
 'System Settings': 'إعدادات النظام',
 'System settings saved.': 'تم حفظ إعدادات النظام.',
 'System statistics': 'إحصاءات النظام',
 'TIME REMAINING': 'الوقت المتبقي',
 'TOTAL MARKS': 'الدرجة الكلية',
 'TXT exported': 'تم تصدير TXT',
 'Tesseract OCR available (%s).': 'التعرف الضوئي Tesseract متاح (%s).',
 'Test connection': 'اختبار الاتصال',
 'Text': 'نص',
 'That form does not belong to this examination.': 'هذا النموذج لا يخص هذا الامتحان.',
 'The CSV needs a header row with at least: username, full_name.': 'يحتاج ملف CSV إلى سطر ترويسة يتضمن على الأقل: '
                                                                   'username, full_name.',
 'The Microsoft account did not provide an email address.': 'لم يقدم حساب Microsoft بريداً إلكترونياً.',
 'The Microsoft token could not be verified (%s).': 'تعذر التحقق من رمز Microsoft (%s).',
 'The PDF could not be opened (it may be damaged or password-protected).': 'تعذر فتح ملف PDF (قد يكون تالفاً أو محمياً '
                                                                           'بكلمة مرور).',
 'The PDF has %d pages; the limit is %d.': 'يحتوي PDF على %d صفحة؛ الحد الأقصى %d.',
 'The PDF is larger than %d MB.': 'حجم ملف PDF أكبر من %d ميغابايت.',
 'The PDF is password-protected. Remove the password and try again.': 'ملف PDF محمي بكلمة مرور. أزل كلمة المرور وحاول '
                                                                      'مجدداً.',
 'The Tesseract OCR program is not installed or not on PATH - scanned pages cannot be read.': 'برنامج Tesseract OCR '
                                                                                              'غير مثبت أو غير موجود '
                                                                                              'في PATH - لا يمكن قراءة '
                                                                                              'الصفحات الممسوحة.',
 'The administrator has not enrolled you in a course.': 'لم يسجلك مسؤول النظام في أي مقرر بعد.',
 'The application could not start. Details were written to qms.log.': 'تعذر تشغيل التطبيق. سُجلت التفاصيل في qms.log.',
 'The complete activity log.': 'سجل النشاط الكامل.',
 'The correct answer always follows its option': 'الإجابة الصحيحة تتبع خيارها دائماً',
 'The course %s is inactive.': 'المقرر %s غير نشط.',
 'The course cannot change after students have started attempts.': 'لا يمكن تغيير المقرر بعد بدء الطلاب المحاولات.',
 'The course code %s already exists.': 'رمز المقرر %s موجود بالفعل.',
 'The database could not be opened. Check that the folder is writable.': 'تعذر فتح قاعدة البيانات. تأكد من صلاحية '
                                                                         'الكتابة في المجلد.',
 'The edited question is no longer verified and was removed from the pool.': 'السؤال المعدل لم يعد موثّقاً وأزيل من '
                                                                             'المجمع.',
 'The end date/time has passed. Edit the examination to extend it first.': 'انقضى وقت الانتهاء. عدّل الامتحان لتمديده '
                                                                           'أولاً.',
 'The end date/time is in the past.': 'وقت الانتهاء في الماضي.',
 'The end date/time must be after the start date/time.': 'يجب أن يكون وقت الانتهاء بعد وقت البدء.',
 'The examination cannot be published yet:\n- ': 'لا يمكن نشر الامتحان بعد:\n- ',
 'The examination could not be opened. Details were logged.': 'تعذر فتح الامتحان. سُجلت التفاصيل.',
 'The examination forms are not ready yet.': 'نماذج الامتحان غير جاهزة بعد.',
 'The examination is not linked to a course.': 'الامتحان غير مرتبط بمقرر.',
 'The examination window closes on %s; your time cannot extend beyond it.': 'تُغلق فترة الامتحان في %s؛ لا يمكن أن '
                                                                            'يمتد وقتك بعدها.',
 'The file could not be read.': 'تعذرت قراءة الملف.',
 'The file is not a PDF document.': 'الملف ليس مستند PDF.',
 'The file is saved at:\n%s': 'الملف محفوظ في:\n%s',
 'The forms cannot be approved:\n- ': 'لا يمكن اعتماد النماذج:\n- ',
 'The leaderboard has been disabled by the administrator.': 'عطّل مسؤول النظام لوحة الترتيب.',
 'The new passwords do not match.': 'كلمتا المرور الجديدتان غير متطابقتين.',
 'The new score is the same as the current score.': 'الدرجة الجديدة مساوية للحالية.',
 'The passwords do not match.': 'كلمتا المرور غير متطابقتين.',
 'The request is too large.': 'الطلب كبير جداً.',
 'The score cannot be below zero.': 'لا يمكن أن تكون الدرجة أقل من صفر.',
 'The score cannot exceed the total marks (%s).': 'لا يمكن أن تتجاوز الدرجة الدرجة الكلية (%s).',
 'The server rejected the request (HTTP %d).': 'رفض الخادم الطلب (HTTP %d).',
 'The source answer could not be matched to an option. Select it manually.': 'تعذر مطابقة إجابة المصدر مع خيار. حدّدها '
                                                                             'يدوياً.',
 'The source states an answer (%s). It is NOT applied automatically - confirm it.': 'يذكر المصدر إجابة (%s). لا تُطبق '
                                                                                    'تلقائياً - أكّدها بنفسك.',
 'The source states: %s': 'المصدر يذكر: %s',
 'The student has already started; the assigned form cannot change.': 'بدأ الطالب بالفعل؛ لا يمكن تغيير النموذج.',
 'The student is not eligible for this examination.': 'الطالب غير مؤهل لهذا الامتحان.',
 'The text contains another number marker - two questions may have been merged.': 'يحتوي النص على ترقيم آخر - قد يكون '
                                                                                  'سؤالان مدمجين.',
 'The text is too long (limit 400,000 characters).': 'النص طويل جداً (الحد 400,000 حرف).',
 'The timer starts as soon as you press Start and keeps running even if you close the window.': 'يبدأ المؤقت فور الضغط '
                                                                                                'على بدء ويستمر حتى لو '
                                                                                                'أغلقت النافذة.',
 'The uploaded file is empty.': 'الملف المرفوع فارغ.',
 "The username '%s' is already taken.": "اسم المستخدم '%s' مستخدم بالفعل.",
 'There are no grade adjustments to export.': 'لا توجد تعديلات درجات للتصدير.',
 'There are no notifications yet.': 'لا توجد إشعارات بعد.',
 'There are no results to export.': 'لا توجد نتائج للتصدير.',
 'There is no time left in this examination window.': 'لم يتبق وقت في فترة هذا الامتحان.',
 'This account is deactivated. Please contact the administrator.': 'هذا الحساب معطل. يرجى التواصل مع مسؤول النظام.',
 'This attempt belongs to another student.': 'هذه المحاولة تخص طالباً آخر.',
 'This attempt has already been submitted.': 'تم تسليم هذه المحاولة بالفعل.',
 'This course has examinations or questions. Deactivate it instead.': 'لهذا المقرر امتحانات أو أسئلة. عطّله بدلاً من '
                                                                      'حذفه.',
 'This examination has already been submitted.': 'تم تسليم هذا الامتحان بالفعل.',
 'This examination has closed.': 'انتهى هذا الامتحان.',
 'This examination has no questions yet.': 'لا يحتوي هذا الامتحان على أسئلة بعد.',
 'This examination is already archived.': 'هذا الامتحان مؤرشف بالفعل.',
 'This examination is not assigned to you.': 'هذا الامتحان غير مخصص لك.',
 'This examination is not open.': 'هذا الامتحان غير مفتوح.',
 'This examination uses several forms. Your form is assigned automatically and does not change after you start.': 'يستخدم '
                                                                                                                  'هذا '
                                                                                                                  'الامتحان '
                                                                                                                  'عدة '
                                                                                                                  'نماذج. '
                                                                                                                  'يُوزع '
                                                                                                                  'نموذجك '
                                                                                                                  'تلقائياً '
                                                                                                                  'ولا '
                                                                                                                  'يتغير '
                                                                                                                  'بعد '
                                                                                                                  'البدء.',
 'This import belongs to another instructor.': 'عملية الاستيراد هذه تخص عضو هيئة تدريس آخر.',
 'This import has no questions.': 'لا تحتوي عملية الاستيراد على أسئلة.',
 'This instructor has not created any examinations.': 'لم ينشئ عضو هيئة التدريس هذا أي امتحانات.',
 'This instructor owns examinations. Deactivate the account instead so examinations and grades are preserved.': 'يملك '
                                                                                                                'عضو '
                                                                                                                'هيئة '
                                                                                                                'التدريس '
                                                                                                                'هذا '
                                                                                                                'امتحانات. '
                                                                                                                'عطّل '
                                                                                                                'الحساب '
                                                                                                                'بدلاً '
                                                                                                                'من '
                                                                                                                'حذفه '
                                                                                                                'للحفاظ '
                                                                                                                'على '
                                                                                                                'الامتحانات '
                                                                                                                'والدرجات.',
 'This is a simulation for demonstrations. No Microsoft server is contacted and this is NOT real authentication. Real Microsoft Entra ID sign-in needs university approval and the MS_TENANT_ID / MS_CLIENT_ID settings.': 'هذه '
                                                                                                                                                                                                                           'محاكاة '
                                                                                                                                                                                                                           'لأغراض '
                                                                                                                                                                                                                           'العرض '
                                                                                                                                                                                                                           'فقط. '
                                                                                                                                                                                                                           'لا '
                                                                                                                                                                                                                           'يتم '
                                                                                                                                                                                                                           'الاتصال '
                                                                                                                                                                                                                           'بخوادم '
                                                                                                                                                                                                                           'Microsoft '
                                                                                                                                                                                                                           'وهذا '
                                                                                                                                                                                                                           'ليس '
                                                                                                                                                                                                                           'تحققاً '
                                                                                                                                                                                                                           'حقيقياً '
                                                                                                                                                                                                                           'من '
                                                                                                                                                                                                                           'الهوية. '
                                                                                                                                                                                                                           'يتطلب '
                                                                                                                                                                                                                           'الدخول '
                                                                                                                                                                                                                           'الحقيقي '
                                                                                                                                                                                                                           'عبر '
                                                                                                                                                                                                                           'Microsoft '
                                                                                                                                                                                                                           'Entra '
                                                                                                                                                                                                                           'ID '
                                                                                                                                                                                                                           'موافقة '
                                                                                                                                                                                                                           'الجامعة '
                                                                                                                                                                                                                           'وإعدادي '
                                                                                                                                                                                                                           'MS_TENANT_ID '
                                                                                                                                                                                                                           'و '
                                                                                                                                                                                                                           'MS_CLIENT_ID.',
 'This is what students see. Correct answers are hidden unless you show the key.': 'هذا ما يراه الطلاب. الإجابات '
                                                                                   'الصحيحة مخفية ما لم تُظهر المفتاح.',
 'This page could not be opened. Details were logged.': 'تعذر فتح هذه الصفحة. سُجلت التفاصيل.',
 'This question is used in: %s.\nRemove it from those examinations first.': 'هذا السؤال مستخدم في: %s.\n'
                                                                            'أزله من تلك الامتحانات أولاً.',
 'This result already shows the original automatic marks.': 'تعرض هذه النتيجة الدرجات الآلية الأصلية بالفعل.',
 'This result has not been released yet.': 'لم تُعلن هذه النتيجة بعد.',
 'This student has examination records. Deactivate the account instead so results and audit history are preserved.': 'لهذا '
                                                                                                                     'الطالب '
                                                                                                                     'سجلات '
                                                                                                                     'امتحانات. '
                                                                                                                     'عطّل '
                                                                                                                     'الحساب '
                                                                                                                     'بدلاً '
                                                                                                                     'من '
                                                                                                                     'حذفه '
                                                                                                                     'للحفاظ '
                                                                                                                     'على '
                                                                                                                     'النتائج '
                                                                                                                     'وسجل '
                                                                                                                     'التدقيق.',
 'This student has no submissions yet.': 'لا توجد إجابات لهذا الطالب بعد.',
 'Ties share a rank (same percentage and score).': 'المتعادلون يتشاركون الترتيب (النسبة والدرجة نفسها).',
 'Time': 'الوقت',
 'Time almost finished': 'الوقت أوشك على الانتهاء',
 'Time is up - answers can no longer be changed.': 'انتهى الوقت - لا يمكن تغيير الإجابات.',
 'Time is up. Answers can no longer be changed.': 'انتهى الوقت. لا يمكن تغيير الإجابات.',
 'Time is up. Please submit your examination.': 'انتهى الوقت. يرجى تسليم امتحانك.',
 'Time ran out, so your answers were submitted automatically.': 'انتهى الوقت، فسُلّمت إجاباتك تلقائياً.',
 'Time used': 'الوقت المستغرق',
 'Timing & grading': 'التوقيت والتصحيح',
 'Title': 'العنوان',
 'To': 'إلى',
 'To schedule, set a start date/time in the future (Step 2).': 'للجدولة، حدد وقت بدء مستقبلياً (الخطوة 2).',
 'Toggle All-Exam Access': 'تبديل صلاحية كل الامتحانات',
 'Tolerance': 'هامش السماح',
 'Too many attempts.': 'محاولات كثيرة.',
 'Too many failed attempts. Please wait a minute and try again.': 'محاولات فاشلة كثيرة. انتظر دقيقة وحاول مجدداً.',
 'Too many login attempts. Wait a minute and try again.': 'محاولات دخول كثيرة. انتظر دقيقة وحاول مجدداً.',
 'Topic': 'الموضوع',
 'Total': 'المجموع',
 'Total Marks': 'الدرجة الكلية',
 'Total examinations': 'إجمالي الامتحانات',
 'Total instructors': 'إجمالي أعضاء هيئة التدريس',
 'Total marks': 'الدرجة الكلية',
 'Total marks *': 'الدرجة الكلية *',
 'Total marks = sum of question marks (recommended)': 'الدرجة الكلية = مجموع درجات الأسئلة (مستحسن)',
 'Total students': 'إجمالي الطلاب',
 'True': 'صح',
 'True / False': 'صح / خطأ',
 'True/False questions need exactly two options.': 'تحتاج أسئلة صح/خطأ إلى خيارين بالضبط.',
 'Two options have the same text.': 'خياران لهما النص نفسه.',
 'Type': 'النوع',
 'Type your answer below - it is saved automatically.': 'اكتب إجابتك أدناه - تُحفظ تلقائياً.',
 'Typing...': 'جارٍ الكتابة...',
 'UNANSWERED': 'غير مُجاب',
 'USERNAME': 'اسم المستخدم',
 'Unanswered': 'غير مُجاب',
 'Unassigned Text': 'نص غير مُلحق',
 'Unassigned text': 'نص غير مُلحق',
 'Unexpected error - details were logged.': 'خطأ غير متوقع - سُجلت التفاصيل.',
 'University Examination Management System': 'نظام إدارة الامتحانات الجامعية',
 'University server (central database)': 'خادم الجامعة (قاعدة بيانات مركزية)',
 'University server: %s': 'خادم الجامعة: %s',
 'Unknown': 'غير معروف',
 'Unknown answer key release option.': 'خيار إعلان مفتاح غير معروف.',
 'Unknown assignment policy.': 'طريقة توزيع غير معروفة.',
 'Unknown event.': 'حدث غير معروف.',
 'Unknown examination category.': 'فئة امتحان غير معروفة.',
 'Unknown form mode.': 'نمط نماذج غير معروف.',
 'Unknown language.': 'لغة غير معروفة.',
 'Unknown method.': 'إجراء غير معروف.',
 'Unknown preference.': 'تفضيل غير معروف.',
 'Unknown question type.': 'نوع سؤال غير معروف.',
 'Unknown report format.': 'تنسيق تقرير غير معروف.',
 'Unknown report.': 'تقرير غير معروف.',
 'Unknown role.': 'دور غير معروف.',
 'Unknown setting.': 'إعداد غير معروف.',
 'Update Password': 'تحديث كلمة المرور',
 'Upload PDF': 'رفع ملف PDF',
 'Upload a PDF examination (selectable text; scanned pages use local OCR when installed).': 'ارفع امتحان PDF (نص قابل '
                                                                                            'للتحديد؛ الصفحات الممسوحة '
                                                                                            'تستخدم التعرف الضوئي '
                                                                                            'المحلي عند تثبيته).',
 'Use local OCR for scanned pages': 'استخدام التعرف الضوئي المحلي للصفحات الممسوحة',
 'Use pg_dump to back up a PostgreSQL database.': 'استخدم pg_dump لنسخ قاعدة بيانات PostgreSQL احتياطياً.',
 'Use this for bonus marks or corrections. The value must be between 0 and %s.': 'استخدم هذا للدرجات الإضافية أو '
                                                                                 'التصحيحات. يجب أن تكون القيمة بين 0 '
                                                                                 'و %s.',
 'Used in': 'مستخدم في',
 'Used to pre-fill new examinations.': 'تُستخدم لتعبئة الامتحانات الجديدة مسبقاً.',
 'User': 'المستخدم',
 'User not found.': 'المستخدم غير موجود.',
 'Username': 'اسم المستخدم',
 'Username *': 'اسم المستخدم *',
 'Username must be 3-32 characters: letters, numbers, dot, dash or underscore.': 'يجب أن يكون اسم المستخدم من 3 إلى 32 '
                                                                                 'حرفاً: حروف أو أرقام أو نقطة أو شرطة '
                                                                                 'أو شرطة سفلية.',
 'Usernames, emails or student numbers (one per line or comma separated)': 'أسماء المستخدمين أو البريد أو الأرقام '
                                                                           'الجامعية (سطر لكل واحد أو مفصولة بفواصل)',
 'Users, courses, examinations, attempts, average and pass rate.': 'المستخدمون والمقررات والامتحانات والمحاولات '
                                                                   'والمتوسط ونسبة النجاح.',
 'Value': 'القيمة',
 'Verified': 'موثّق',
 'Verified only': 'الموثّقة فقط',
 'Verified questions (course bank)': 'الأسئلة الموثّقة (بنك المقرر)',
 'Verify Answer Key': 'توثيق مفتاح الإجابة',
 'Very weak': 'ضعيفة جداً',
 'View & Start': 'عرض وبدء',
 'View Answers': 'عرض الإجابات',
 'View Profile & Grades': 'عرض الملف والدرجات',
 'View Result': 'عرض النتيجة',
 "Visible to the course's students now (or at the start time). Forms are assigned automatically.": 'يظهر لطلاب المقرر '
                                                                                                   'الآن (أو عند وقت '
                                                                                                   'البدء). تُوزع '
                                                                                                   'النماذج تلقائياً.',
 'Warning': 'تحذير',
 'Warnings and errors are always shown': 'تظهر التحذيرات والأخطاء دائماً',
 'Weak': 'ضعيفة',
 'Welcome back': 'مرحباً بعودتك',
 'Welcome back, %s': 'مرحباً بعودتك، %s',
 'Welcome to QMS PRO': 'مرحباً بك في QMS PRO',
 'Welcome, %s': 'مرحباً، %s',
 'When': 'التاريخ',
 'When an instructor publishes an examination for you it will appear here.': 'عندما ينشر أستاذك امتحاناً لك سيظهر هنا.',
 'When time runs out your examination is submitted %s.': 'عند انتهاء الوقت يُسلّم امتحانك %s.',
 'Window: %s': 'الفترة: %s',
 'Write your answer below - it is saved automatically and graded by your instructor.': 'اكتب إجابتك أدناه - تُحفظ '
                                                                                       'تلقائياً ويصححها أستاذك.',
 'Written answer box - graded manually': 'مربع إجابة مكتوبة - يُصحح يدوياً',
 'Yes': 'نعم',
 'You are not assigned to any active course yet. Ask the administrator to assign one.': 'لم يتم تعيينك لأي مقرر نشط '
                                                                                        'بعد. اطلب من مسؤول النظام '
                                                                                        'تعيين مقرر.',
 'You are not assigned to any course yet.': 'لم يتم تعيينك لأي مقرر بعد.',
 'You are not assigned to this course.': 'لست معيناً لهذا المقرر.',
 'You are not enrolled in this course.': 'لست مسجلاً في هذا المقرر.',
 'You can move between questions and mark questions for review.': 'يمكنك التنقل بين الأسئلة وتعليمها للمراجعة.',
 'You can only delete questions you created.': 'يمكنك حذف الأسئلة التي أنشأتها فقط.',
 'You can only edit questions you created.': 'يمكنك تعديل الأسئلة التي أنشأتها فقط.',
 "You can only edit questions you created. You can change this exam's marks instead.": 'يمكنك تعديل أسئلتك فقط. يمكنك '
                                                                                       'تغيير درجة السؤال في هذا '
                                                                                       'الامتحان بدلاً من ذلك.',
 'You can only edit your own profile.': 'يمكنك تعديل ملفك الشخصي فقط.',
 'You can only grade submissions for your own examinations.': 'يمكنك تصحيح إجابات امتحاناتك فقط.',
 'You can only manage your own examinations.': 'يمكنك إدارة امتحاناتك فقط.',
 'You can only verify questions you created.': 'يمكنك توثيق الأسئلة التي أنشأتها فقط.',
 'You cannot deactivate your own account.': 'لا يمكنك تعطيل حسابك.',
 'You cannot view this attempt.': 'لا يمكنك عرض هذه المحاولة.',
 'You do not have permission to perform this action.': 'ليست لديك صلاحية لتنفيذ هذا الإجراء.',
 'You do not have permission to view this profile.': 'ليست لديك صلاحية لعرض هذا الملف.',
 'You do not have permission to view this result.': 'ليست لديك صلاحية لعرض هذه النتيجة.',
 'You have an examination in progress. Resume it from the Overview page - the timer is still running.': 'لديك امتحان '
                                                                                                        'قيد التقدم. '
                                                                                                        'استأنفه من '
                                                                                                        'صفحة النظرة '
                                                                                                        'العامة - '
                                                                                                        'المؤقت ما زال '
                                                                                                        'يعمل.',
 'You have not attempted any examinations yet.': 'لم تؤدِّ أي امتحان بعد.',
 'You now teach %s %s.': 'أصبحت تدرّس %s %s.',
 'You were enrolled in %s %s.': 'تم تسجيلك في %s %s.',
 "You're all caught up": 'لا يوجد جديد',
 "You're all caught up.": 'لا يوجد جديد.',
 'Your %s account is ready.': 'حسابك بصفة %s جاهز.',
 'Your Result': 'نتيجتك',
 'Your account is deactivated.': 'حسابك معطل.',
 'Your answer could not be saved. Please try again.': 'تعذر حفظ إجابتك. حاول مرة أخرى.',
 'Your answer is saved automatically while you type.': 'تُحفظ إجابتك تلقائياً أثناء الكتابة.',
 'Your answers are saved automatically every time you select an option.': 'تُحفظ إجاباتك تلقائياً عند كل اختيار.',
 'Your answers are saved, but the submission could not be completed. Please try again.': 'إجاباتك محفوظة، لكن تعذر '
                                                                                         'إكمال التسليم. حاول مرة '
                                                                                         'أخرى.',
 'Your answers were submitted successfully.': 'تم تسليم إجاباتك بنجاح.',
 'Your current password is incorrect.': 'كلمة المرور الحالية غير صحيحة.',
 'Your examinations, results and progress in one place.': 'امتحاناتك ونتائجك وتقدمك في مكان واحد.',
 'Your grade for %s is now %s (%s)%s.': 'درجتك في %s أصبحت %s (%s)%s.',
 'Your instructor has not enabled answer review for this examination.': 'لم يفعّل أستاذك مراجعة الإجابات لهذا '
                                                                        'الامتحان.',
 'Your instructor has not released this result yet.': 'لم يعلن أستاذك هذه النتيجة بعد.',
 'Your instructor released feedback for %s.': 'أعلن أستاذك ملاحظات %s.',
 'Your password was reset by the administrator.': 'أعاد مسؤول النظام تعيين كلمة مرورك.',
 'Your reports are saved in:\n%s': 'تُحفظ تقاريرك في:\n%s',
 'Your result for %s is now available.': 'نتيجتك في %s متاحة الآن.',
 'Your result is ready to view.': 'نتيجتك جاهزة للعرض.',
 'Your result will be available when your instructor releases it.': 'ستتاح نتيجتك عندما يعلنها أستاذك.',
 'Your session has expired. Please sign in again.': 'انتهت جلستك. يرجى تسجيل الدخول مجدداً.',
 'a bank question': 'سؤال من البنك',
 'a course': 'مقرر',
 'a file': 'ملف',
 'a question': 'سؤال',
 'a result': 'نتيجة',
 'a submission': 'إجابة مسلّمة',
 'activated': 'تفعيل',
 'an account': 'حساب',
 'an adjustment': 'تعديل',
 'an attempt': 'محاولة',
 'an examination': 'امتحان',
 'an examination question': 'سؤال من الامتحان',
 'an instructor': 'عضو هيئة تدريس',
 'an item': 'عنصر',
 'at least': 'على الأقل',
 'automatically': 'تلقائياً',
 'automatically submitted': 'سُلّم تلقائياً',
 'balanced': 'متوازن',
 'deactivated': 'تعطيل',
 'e.g. CET111': 'مثال: CET111',
 'greater than': 'أكبر من',
 'manual': 'يدوي',
 'no end': 'بلا نهاية',
 'now': 'الآن',
 'of %s   (automatic: %s)': 'من %s   (آلي: %s)',
 'or': 'أو',
 'provisional': 'مبدئية',
 'pytesseract is not installed (pip install pytesseract) - scanned pages cannot be read.': 'pytesseract غير مثبت (pip '
                                                                                           'install pytesseract) - لا '
                                                                                           'يمكن قراءة الصفحات '
                                                                                           'الممسوحة.',
 'random': 'عشوائي',
 'released to the student': 'أُعلنت للطالب',
 'submitted': 'سُلّم',
 'submitted successfully': 'سُلّم بنجاح',
 'withheld': 'حُجبت',
 'العربية (Arabic)': 'العربية',
 '• %d question(s) are marked for review.': '• %d سؤال معلّم للمراجعة.',
 '• %d question(s) are unanswered.': '• %d سؤال بلا إجابة.',
 "• QMS PRO randomizes questions and options, enforces attempt limits, prevents duplicate submissions, hides answers during attempts and logs focus changes.\n• It runs locally and uses this computer's clock. Clock roll-backs during an open exam are detected and logged, but there is no trusted server time.\n• Tkinter cannot prevent screenshots, a second device, operating-system tools or other outside help. Focus events are indicators for review, not proof.": '• '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'يخلط '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'QMS '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'PRO '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'الأسئلة '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'والخيارات، '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'ويفرض '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'حدود '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'المحاولات، '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'ويمنع '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'التسليم '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'المكرر، '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'ويخفي '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'الإجابات '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'أثناء '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'المحاولة، '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'ويسجل '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'فقدان '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'التركيز.\n'
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              '• '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'في '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'الوضع '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'المحلي '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'يُستخدم '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'وقت '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'هذا '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'الجهاز؛ '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'في '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'وضع '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'الخادم '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'يستخدم '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'وقت '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'الخادم. '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'يُكتشف '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'تأخير '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'الساعة '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'ويُسجل.\n'
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              '• '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'لا '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'يمكن '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'لـ '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'Tkinter '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'منع '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'لقطات '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'الشاشة '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'أو '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'جهاز '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'آخر '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'أو '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'أدوات '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'النظام '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'أو '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'أي '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'مساعدة '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'خارجية. '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'أحداث '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'التركيز '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'مؤشرات '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'للمراجعة '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'وليست '
                                                                                                                                                                                                                                                                                                                                                                                                                                                                              'دليلاً.',
 '←  Back': '→  السابق',
 '←  Next': '←  التالي',
 '→ %s  •  grade %s': '← %s  •  التقدير %s',
 '⏱  Examination in progress: %s (%s)': '⏱  امتحان قيد التقدم: %s (%s)',
 '⏱  Time is up - submitting your examination automatically...': '⏱  انتهى الوقت - جارٍ تسليم امتحانك تلقائياً...',
 '⏱  Time is up. Your answers are locked - press Submit Examination.': '⏱  انتهى الوقت. إجاباتك مقفلة - اضغط تسليم '
                                                                       'الامتحان.',
 '⏱ %s min   •   %d questions   •   %s marks   •   pass at %s%%': '⏱ %s دقيقة   •   %d سؤال   •   %s درجة   •   النجاح '
                                                                  'عند %s%%',
 '◉ Focus warnings: %d': '◉ تحذيرات التركيز: %d',
 '○ Unanswered: %d': '○ غير مُجاب: %d',
 '◎ Manual grading - no answer key needed': '◎ تصحيح يدوي - لا يلزم مفتاح إجابة',
 '● Answered: %d': '● تمت الإجابة: %d',
 '⚑ Marked for review': '⚑ معلّم للمراجعة',
 '⚑ Marked for review: %d': '⚑ معلّم للمراجعة: %d',
 '⚠  %d student attempt(s) exist. Questions, forms, total marks, passing percentage and randomization are locked to protect existing results.': '⚠  '
                                                                                                                                                'توجد '
                                                                                                                                                '%d '
                                                                                                                                                'محاولة '
                                                                                                                                                'طالب. '
                                                                                                                                                'الأسئلة '
                                                                                                                                                'والنماذج '
                                                                                                                                                'والدرجة '
                                                                                                                                                'الكلية '
                                                                                                                                                'ونسبة '
                                                                                                                                                'النجاح '
                                                                                                                                                'والترتيب '
                                                                                                                                                'العشوائي '
                                                                                                                                                'مقفلة '
                                                                                                                                                'لحماية '
                                                                                                                                                'النتائج.',
 '⚠  5 minutes remaining - review your answers and submit.': '⚠  بقيت 5 دقائق - راجع إجاباتك وسلّم.',
 '⚠  FINAL MINUTE - submit your examination now.': '⚠  الدقيقة الأخيرة - سلّم امتحانك الآن.',
 '⚠  FINAL MINUTE - your examination will be submitted automatically.': '⚠  الدقيقة الأخيرة - سيُسلّم امتحانك '
                                                                        'تلقائياً.',
 '⚠  Focus lost (%d). Leaving the examination window is recorded and reported.': '⚠  فقدان التركيز (%d). تُسجل مغادرة '
                                                                                 'نافذة الامتحان ويُبلغ عنها.',
 '⚠  SIMULATED - choose a demo account': '⚠  محاكاة - اختر حساباً تجريبياً',
 '⚠ Caps Lock is on': '⚠ زر الأحرف الكبيرة مفعّل',
 '✔  PASSED': '✔  ناجح',
 '✔ All checks passed - preview the forms and approve them.': '✔ اجتازت جميع الفحوص - عاين النماذج واعتمدها.',
 '✔ All forms validated and approved.': '✔ تم التحقق من جميع النماذج واعتمادها.',
 "✔ Answer key set by you - press 'Save & Verify' to approve": "✔ حددت مفتاح الإجابة - اضغط 'حفظ وتوثيق' للاعتماد",
 '✔ Answer saved at %s': '✔ حُفظت الإجابة في %s',
 '✔ Correct': '✔ صحيحة',
 '✔ Correct answer': '✔ الإجابة الصحيحة'}


# =============================================================================
# qms/i18n.py
# =============================================================================
"""Centralised localisation (English / Arabic) and Arabic text shaping.

* tr(text, lang) translates an English UI string. Keys are the English text; keys
  containing %s / %d / %.1f act as templates, so formatted messages such as
  "Opens on %s." are translated too (the values are kept).
* T(text) uses the current UI language.
* Tk on Windows and macOS shapes Arabic natively; Tk on Linux/X11 does not, so
  shape() reshapes + reorders Arabic for display there (arabic-reshaper + python-bidi).
  The behaviour can be forced in Preferences ("Arabic text rendering").
"""
import re
import sys


ARABIC_CHARS = re.compile("[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")
PRESENTATION_FORMS = re.compile("[\uFB50-\uFDFF\uFE70-\uFEFF]")  # only in already-shaped text
_STATE = {"lang": "en", "shaping": "auto"}
_TEMPLATES = None
_CACHE = {}

try:
    import arabic_reshaper
    from bidi.algorithm import get_display
    HAVE_SHAPER = True
except ImportError:  # pragma: no cover
    HAVE_SHAPER = False


def has_arabic(text):
    return bool(text) and bool(ARABIC_CHARS.search(str(text)))


def _compile():
    global _TEMPLATES
    _TEMPLATES = []
    for key, value in AR.items():
        if "%" not in key:
            continue
        parts = re.split(r"(%(?:\.\d+)?[sdf])", key)
        pattern = "".join("(.+?)" if re.match(r"%(?:\.\d+)?[sdf]$", p) else re.escape(p) for p in parts)
        _TEMPLATES.append((re.compile("^" + pattern + "$", re.S), value, len(re.sub(r"%(?:\.\d+)?[sdf]", "", key))))
    # most specific first: "QUESTION %d OF %d" must win over "QUESTION %d"
    _TEMPLATES.sort(key=lambda t: -t[2])


def tr(text, lang=None):
    """Translate English UI text into `lang` (default: current language)."""
    lang = lang or _STATE["lang"]
    if lang != "ar" or text is None or not isinstance(text, str) or not text.strip():
        return text
    hit = AR.get(text)
    if hit is not None:
        return hit
    if text in _CACHE:
        return _CACHE[text]
    stripped = text.strip()
    if stripped != text and stripped in AR:
        result = text.replace(stripped, AR[stripped])
    else:
        result = text
        if any(ch.isascii() and ch.isalpha() for ch in text):
            if _TEMPLATES is None:
                _compile()
            for pattern, value, _size in _TEMPLATES:
                m = pattern.match(text)
                if m:
                    vals = [tr(g, lang) for g in m.groups()]
                    try:
                        result = re.sub(r"%(?:\.\d+)?[sdf]", lambda _m, it=iter(vals): next(it), value)
                    except StopIteration:
                        result = text
                    break
            else:
                if "\n" in text:  # translate multi-line messages line by line
                    result = "\n".join(tr(line, lang) for line in text.split("\n"))
                elif text.startswith("- ") and text[2:] in AR:
                    result = "- " + AR[text[2:]]
    if len(_CACHE) < 20000:
        _CACHE[text] = result
    return result


def set_language(lang, shaping="auto"):
    _STATE["lang"] = "ar" if lang == "ar" else "en"
    _STATE["shaping"] = shaping if shaping in ("auto", "on", "off") else "auto"
    _SHAPE_CACHE.clear()


def language():
    return _STATE["lang"]


def is_rtl():
    return _STATE["lang"] == "ar"


def shaping_active():
    mode = _STATE["shaping"]
    if mode == "on":
        return HAVE_SHAPER
    if mode == "off":
        return False
    # Tk on X11 (Linux/BSD) has no Arabic shaping; Windows and macOS shape natively.
    return HAVE_SHAPER and not sys.platform.startswith(("win", "darwin"))


_SHAPE_CACHE = {}


def shape(text):
    """Prepare text for display in Tk widgets (only changes strings that contain Arabic)."""
    if not text or not isinstance(text, str) or not shaping_active() or not has_arabic(text):
        return text
    if PRESENTATION_FORMS.search(text):     # already shaped - shaping twice would reverse it again
        return text
    hit = _SHAPE_CACHE.get(text)
    if hit is None:
        lines = text.split("\n")
        hit = "\n".join(get_display(arabic_reshaper.reshape(line)) if has_arabic(line) else line for line in lines)
        if len(_SHAPE_CACHE) < 20000:
            _SHAPE_CACHE[text] = hit
    return hit


def shape_for_pdf(text):
    """ReportLab never shapes Arabic, so PDFs always need reshaping + visual reordering."""
    if not HAVE_SHAPER or not has_arabic(text):
        return text
    return get_display(arabic_reshaper.reshape(text))


def T(text):
    """Translate + shape for display."""
    return shape(tr(text))


class Dir:
    """Layout direction helpers: values flip automatically in Arabic (RTL)."""

    @property
    def L(self):
        return "right" if is_rtl() else "left"

    @property
    def R(self):
        return "left" if is_rtl() else "right"

    @property
    def W(self):
        return "e" if is_rtl() else "w"

    @property
    def E(self):
        return "w" if is_rtl() else "e"

    @property
    def NW(self):
        return "ne" if is_rtl() else "nw"

    @property
    def JL(self):
        return "right" if is_rtl() else "left"


D = Dir()


# =============================================================================
# qms/db.py
# =============================================================================
"""Database layer: SQLite (local/demo) or PostgreSQL (central server), schema v2, migrations, seeding.

All SQL in QMS PRO is written once in a portable dialect ('?' placeholders, COALESCE,
LOWER(...) comparisons). The Database class adapts it to PostgreSQL when a
QMS_DATABASE_URL is configured.
"""
import os
import re
import json
import sqlite3
import decimal
import threading
from contextlib import contextmanager


try:  # optional - only needed for PostgreSQL deployments
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover
    psycopg = None

DatabaseError = (sqlite3.Error,) + ((psycopg.Error,) if psycopg else ())

# -----------------------------------------------------------------------------
# Schema v2. {PK} and {REAL} are replaced per dialect.
# -----------------------------------------------------------------------------
TABLES = [
    ("users", """
    id {PK},
    username TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin','instructor','student')),
    full_name TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    student_number TEXT NOT NULL DEFAULT '',
    program TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1,
    is_demo INTEGER NOT NULL DEFAULT 0,
    failed_logins INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,
    created_at TEXT NOT NULL,
    last_login TEXT"""),
    ("instructors", """
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'Dr.',
    department TEXT NOT NULL DEFAULT '',
    office TEXT NOT NULL DEFAULT '',
    full_access INTEGER NOT NULL DEFAULT 0"""),
    ("courses", """
    id {PK},
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    department TEXT NOT NULL DEFAULT '',
    semester TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1,
    is_demo INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL"""),
    ("course_instructors", """
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    instructor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    assigned_at TEXT NOT NULL,
    PRIMARY KEY (course_id, instructor_id)"""),
    ("course_enrollments", """
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    enrolled_at TEXT NOT NULL,
    PRIMARY KEY (course_id, student_id)"""),
    ("import_batches", """
    id {PK},
    course_id INTEGER REFERENCES courses(id) ON DELETE SET NULL,
    instructor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    source_type TEXT NOT NULL CHECK (source_type IN ('pdf','text')),
    filename TEXT NOT NULL DEFAULT '',
    stored_path TEXT NOT NULL DEFAULT '',
    sha256 TEXT NOT NULL DEFAULT '',
    page_count INTEGER NOT NULL DEFAULT 0,
    ocr_used INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL DEFAULT '',
    instructions TEXT NOT NULL DEFAULT '',
    raw_text TEXT NOT NULL DEFAULT '',
    warnings TEXT NOT NULL DEFAULT '[]',
    unassigned_text TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'review' CHECK (status IN ('review','approved')),
    created_at TEXT NOT NULL,
    approved_at TEXT"""),
    ("questions", """
    id {PK},
    course_id INTEGER REFERENCES courses(id) ON DELETE SET NULL,
    question_type TEXT NOT NULL DEFAULT 'mcq' CHECK (question_type IN ('mcq','mcq_multi','tf','short','essay')),
    question_text TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT 'General',
    section TEXT NOT NULL DEFAULT '',
    difficulty TEXT NOT NULL DEFAULT 'Medium' CHECK (difficulty IN ('Easy','Medium','Hard')),
    marks {REAL} NOT NULL DEFAULT 1 CHECK (marks > 0),
    explanation TEXT NOT NULL DEFAULT '',
    model_answer TEXT NOT NULL DEFAULT '',
    rubric TEXT NOT NULL DEFAULT '',
    accepted_answers TEXT NOT NULL DEFAULT '[]',
    grading_rule TEXT NOT NULL DEFAULT 'exact',
    tolerance {REAL} NOT NULL DEFAULT 0,
    partial_credit INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','approved','archived')),
    key_verified INTEGER NOT NULL DEFAULT 0,
    verified_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    verified_at TEXT,
    source TEXT NOT NULL DEFAULT 'manual',
    import_batch_id INTEGER REFERENCES import_batches(id) ON DELETE SET NULL,
    source_page INTEGER,
    source_number TEXT NOT NULL DEFAULT '',
    source_answer TEXT NOT NULL DEFAULT '',
    confidence {REAL} NOT NULL DEFAULT 1,
    review_flags TEXT NOT NULL DEFAULT '[]',
    raw_text TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0,
    creator_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT"""),
    ("question_options", """
    id {PK},
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    option_text TEXT NOT NULL,
    is_correct INTEGER NOT NULL DEFAULT 0"""),
    ("exams", """
    id {PK},
    title TEXT NOT NULL,
    course_id INTEGER REFERENCES courses(id) ON DELETE RESTRICT,
    course_name TEXT NOT NULL DEFAULT '',
    course_code TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    instructions TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'Quiz',
    creator_id INTEGER NOT NULL REFERENCES users(id),
    duration_minutes INTEGER NOT NULL DEFAULT 30 CHECK (duration_minutes > 0),
    total_marks {REAL} NOT NULL DEFAULT 100 CHECK (total_marks > 0),
    pass_percentage {REAL} NOT NULL DEFAULT 50 CHECK (pass_percentage >= 0 AND pass_percentage <= 100),
    max_attempts INTEGER NOT NULL DEFAULT 1 CHECK (max_attempts > 0),
    start_at TEXT,
    end_at TEXT,
    randomize_questions INTEGER NOT NULL DEFAULT 1,
    randomize_options INTEGER NOT NULL DEFAULT 1,
    show_results INTEGER NOT NULL DEFAULT 1,
    allow_review INTEGER NOT NULL DEFAULT 1,
    show_correct_answers INTEGER NOT NULL DEFAULT 1,
    show_question_feedback INTEGER NOT NULL DEFAULT 1,
    answer_key_release TEXT NOT NULL DEFAULT 'immediate',
    answer_key_released INTEGER NOT NULL DEFAULT 0,
    focus_monitoring INTEGER NOT NULL DEFAULT 1,
    auto_submit INTEGER NOT NULL DEFAULT 1,
    assign_all INTEGER NOT NULL DEFAULT 1,
    form_mode TEXT NOT NULL DEFAULT 'none',
    form_count INTEGER NOT NULL DEFAULT 0,
    questions_per_form INTEGER NOT NULL DEFAULT 0,
    form_balance TEXT NOT NULL DEFAULT '{}',
    assignment_policy TEXT NOT NULL DEFAULT 'balanced',
    forms_approved INTEGER NOT NULL DEFAULT 0,
    is_demo INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','closed','archived')),
    created_at TEXT NOT NULL,
    updated_at TEXT,
    published_at TEXT"""),
    ("exam_questions", """
    id {PK},
    exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE RESTRICT,
    position INTEGER NOT NULL DEFAULT 0,
    marks {REAL} NOT NULL DEFAULT 1 CHECK (marks > 0),
    UNIQUE (exam_id, question_id)"""),
    ("exam_assignments", """
    exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
    student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (exam_id, student_id)"""),
    ("exam_forms", """
    id {PK},
    exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','approved')),
    created_at TEXT NOT NULL,
    approved_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    approved_at TEXT,
    UNIQUE (exam_id, label)"""),
    ("exam_form_questions", """
    id {PK},
    form_id INTEGER NOT NULL REFERENCES exam_forms(id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE RESTRICT,
    position INTEGER NOT NULL DEFAULT 0,
    marks {REAL} NOT NULL DEFAULT 1,
    option_order TEXT NOT NULL DEFAULT '[]',
    UNIQUE (form_id, question_id)"""),
    ("exam_form_assignments", """
    exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
    student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    form_id INTEGER NOT NULL REFERENCES exam_forms(id) ON DELETE CASCADE,
    method TEXT NOT NULL DEFAULT 'random',
    assigned_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    assigned_at TEXT NOT NULL,
    locked INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (exam_id, student_id)"""),
    ("exam_attempts", """
    id {PK},
    exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE RESTRICT,
    student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    form_id INTEGER REFERENCES exam_forms(id) ON DELETE RESTRICT,
    form_label TEXT NOT NULL DEFAULT '',
    attempt_number INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'in_progress' CHECK (status IN ('in_progress','submitted','auto_submitted')),
    started_at TEXT NOT NULL,
    deadline_at TEXT NOT NULL,
    submitted_at TEXT,
    last_heartbeat TEXT,
    question_order TEXT NOT NULL DEFAULT '[]',
    current_index INTEGER NOT NULL DEFAULT 0,
    focus_loss_count INTEGER NOT NULL DEFAULT 0,
    clock_anomalies INTEGER NOT NULL DEFAULT 0,
    UNIQUE (exam_id, student_id, attempt_number)"""),
    ("exam_answers", """
    id {PK},
    attempt_id INTEGER NOT NULL REFERENCES exam_attempts(id) ON DELETE CASCADE,
    question_id INTEGER REFERENCES questions(id) ON DELETE SET NULL,
    position INTEGER NOT NULL,
    display_order TEXT NOT NULL DEFAULT '[]',
    question_snapshot TEXT NOT NULL,
    answer TEXT,
    is_correct INTEGER,
    needs_manual INTEGER NOT NULL DEFAULT 0,
    max_marks {REAL} NOT NULL DEFAULT 1,
    auto_marks {REAL},
    awarded_marks {REAL},
    grader_comment TEXT NOT NULL DEFAULT '',
    graded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    graded_at TEXT,
    flagged INTEGER NOT NULL DEFAULT 0,
    answered_at TEXT,
    UNIQUE (attempt_id, position)"""),
    ("results", """
    id {PK},
    attempt_id INTEGER NOT NULL UNIQUE REFERENCES exam_attempts(id) ON DELETE CASCADE,
    exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE RESTRICT,
    student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    form_label TEXT NOT NULL DEFAULT '',
    correct_count INTEGER NOT NULL DEFAULT 0,
    incorrect_count INTEGER NOT NULL DEFAULT 0,
    unanswered_count INTEGER NOT NULL DEFAULT 0,
    pending_count INTEGER NOT NULL DEFAULT 0,
    question_count INTEGER NOT NULL DEFAULT 0,
    auto_score {REAL} NOT NULL,
    auto_letter_grade TEXT NOT NULL DEFAULT 'F',
    pending_marks {REAL} NOT NULL DEFAULT 0,
    is_provisional INTEGER NOT NULL DEFAULT 0,
    final_score {REAL} NOT NULL,
    total_marks {REAL} NOT NULL,
    percentage {REAL} NOT NULL,
    letter_grade TEXT NOT NULL,
    passed INTEGER NOT NULL DEFAULT 0,
    grading_status TEXT NOT NULL DEFAULT 'auto'
        CHECK (grading_status IN ('auto','pending_manual','reviewed','adjusted')),
    feedback TEXT NOT NULL DEFAULT '',
    released INTEGER NOT NULL DEFAULT 0,
    graded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    graded_at TEXT,
    submitted_at TEXT NOT NULL,
    created_at TEXT NOT NULL"""),
    ("grade_adjustments", """
    id {PK},
    result_id INTEGER NOT NULL REFERENCES results(id) ON DELETE CASCADE,
    instructor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    adjustment_type TEXT NOT NULL,
    previous_score {REAL} NOT NULL,
    new_score {REAL} NOT NULL,
    previous_grade TEXT NOT NULL,
    new_grade TEXT NOT NULL,
    reason TEXT NOT NULL,
    adjusted_at TEXT NOT NULL"""),
    ("activity_logs", """
    id {PK},
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    username TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    record_type TEXT,
    record_id INTEGER,
    details TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL"""),
    ("exam_focus_events", """
    id {PK},
    attempt_id INTEGER NOT NULL REFERENCES exam_attempts(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    occurred_at TEXT NOT NULL"""),
    ("notifications", """
    id {PK},
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'info',
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL"""),
    ("sessions", """
    id {PK},
    token_hash TEXT NOT NULL UNIQUE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    auth_method TEXT NOT NULL DEFAULT 'password',
    client TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    last_seen TEXT"""),
    ("settings", """
    key TEXT PRIMARY KEY,
    value TEXT"""),
]

INDEXES = [
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_users_username ON users (LOWER(username))",
    "CREATE INDEX IF NOT EXISTS idx_users_role ON users (role)",
    "CREATE INDEX IF NOT EXISTS idx_users_email ON users (email)",
    "CREATE INDEX IF NOT EXISTS idx_ci_instructor ON course_instructors (instructor_id)",
    "CREATE INDEX IF NOT EXISTS idx_ce_student ON course_enrollments (student_id)",
    "CREATE INDEX IF NOT EXISTS idx_questions_course ON questions (course_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_questions_batch ON questions (import_batch_id)",
    "CREATE INDEX IF NOT EXISTS idx_questions_topic ON questions (topic)",
    "CREATE INDEX IF NOT EXISTS idx_options_question ON question_options (question_id)",
    "CREATE INDEX IF NOT EXISTS idx_exams_creator ON exams (creator_id)",
    "CREATE INDEX IF NOT EXISTS idx_exams_course ON exams (course_id)",
    "CREATE INDEX IF NOT EXISTS idx_exams_status ON exams (status)",
    "CREATE INDEX IF NOT EXISTS idx_eq_exam ON exam_questions (exam_id)",
    "CREATE INDEX IF NOT EXISTS idx_eq_question ON exam_questions (question_id)",
    "CREATE INDEX IF NOT EXISTS idx_forms_exam ON exam_forms (exam_id)",
    "CREATE INDEX IF NOT EXISTS idx_fq_form ON exam_form_questions (form_id)",
    "CREATE INDEX IF NOT EXISTS idx_fa_form ON exam_form_assignments (form_id)",
    "CREATE INDEX IF NOT EXISTS idx_attempts_exam ON exam_attempts (exam_id)",
    "CREATE INDEX IF NOT EXISTS idx_attempts_student ON exam_attempts (student_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_answers_attempt ON exam_answers (attempt_id)",
    "CREATE INDEX IF NOT EXISTS idx_results_exam ON results (exam_id)",
    "CREATE INDEX IF NOT EXISTS idx_results_student ON results (student_id)",
    "CREATE INDEX IF NOT EXISTS idx_adjust_result ON grade_adjustments (result_id)",
    "CREATE INDEX IF NOT EXISTS idx_logs_created ON activity_logs (created_at)",
    "CREATE INDEX IF NOT EXISTS idx_logs_action ON activity_logs (action)",
    "CREATE INDEX IF NOT EXISTS idx_focus_attempt ON exam_focus_events (attempt_id)",
    "CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications (user_id, is_read)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions (user_id)",
]

DIALECT = {
    "sqlite": {"PK": "INTEGER PRIMARY KEY AUTOINCREMENT", "REAL": "REAL"},
    "postgres": {"PK": "SERIAL PRIMARY KEY", "REAL": "DOUBLE PRECISION"},
}

SAMPLE_QUESTIONS = [
    ("What is the file extension of a Python source file?", (".java", ".py", ".html", ".cpp"), 1,
     "Python Basics", "Easy", "Python source files use the .py extension."),
    ("Which keyword is used to define a function in Python?", ("function", "define", "def", "func"), 2,
     "Functions", "Easy", "Functions are defined with the def keyword."),
    ("Which of the following is a Boolean value?", ('"True"', "1", "True", '"False"'), 2,
     "Data Types", "Easy", "True (without quotes) is a bool; the quoted values are strings."),
    ("What is the output of print(2 + 3 * 4)?", ("20", "14", "24", "11"), 1,
     "Operators", "Easy", "Multiplication happens first: 3 * 4 = 12, then 2 + 12 = 14."),
    ("Which function is used to display output in Python?", ("input()", "print()", "display()", "output()"), 1,
     "Python Basics", "Easy", "print() writes values to standard output."),
    ("Which symbol starts a single-line comment in Python?", ("//", "<!--", "#", "**"), 2,
     "Python Basics", "Easy", "Everything after # on a line is a comment."),
    ("Which data structure stores key-value pairs?", ("List", "Tuple", "Dictionary", "Set"), 2,
     "Data Structures", "Easy", "A dictionary maps unique keys to values."),
    ("Which loop is commonly used to iterate over a sequence?", ("for", "repeat", "loop", "iterate"), 0,
     "Control Flow", "Easy", "A for loop visits each item of a sequence."),
    ('What does len("Python") return?', ("5", "6", "7", "8"), 1,
     "Data Types", "Easy", '"Python" has six characters.'),
    ("Which module provides random number generation?", ("math", "random", "time", "os"), 1,
     "Modules", "Easy", "The random module generates pseudo-random numbers."),
    ("Which SQL command retrieves records from a table?", ("INSERT", "DELETE", "SELECT", "UPDATE"), 2,
     "Databases", "Medium", "SELECT queries read rows from a table."),
    ("Which Python module provides SQLite database support?", ("sqlite3", "database", "sql", "dbconnect"), 0,
     "Databases", "Medium", "sqlite3 is part of the Python standard library."),
    ("Which list method adds an element to the end?", ("add()", "insert()", "append()", "push()"), 2,
     "Data Structures", "Easy", "list.append(x) adds x to the end of the list."),
    ("What is the result of 10 // 3?", ("3.33", "3", "4", "1"), 1,
     "Operators", "Medium", "// is floor division: 10 // 3 == 3."),
    ("Which keyword is used for conditional execution?", ("if", "when", "check", "switch"), 0,
     "Control Flow", "Easy", "if executes a block only when its condition is true."),
]

DEFAULT_SETTINGS = {
    "default_duration": "30",
    "default_total_marks": "15",
    "default_pass_percentage": "70",
    "default_max_attempts": "1",
    "leaderboard_mode": "full",
    "demo_environment": "0",
}


class _PgCursor:
    """Gives psycopg cursors the small sqlite3-like surface the services use."""

    def __init__(self, cur):
        self.cur = cur
        self.rowcount = cur.rowcount
        self.lastrowid = None

    def fetchone(self):
        return _fix_row(self.cur.fetchone()) if self.cur.description else None

    def fetchall(self):
        return [_fix_row(r) for r in self.cur.fetchall()] if self.cur.description else []


def _fix_row(row):
    if row is None:
        return None
    if isinstance(row, dict):
        return {k: (float(v) if isinstance(v, decimal.Decimal) else v) for k, v in row.items()}
    return row


class _PgRow(dict):
    """dict row that also supports positional access like sqlite3.Row."""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return dict.__getitem__(self, key)


class Database:
    """Thread-safe (serialised) wrapper with nestable transactions and two dialects."""

    def __init__(self, path=None, url=None):
        self.path = path or CFG.db_path
        self.url = url if url is not None else CFG.database_url
        self.dialect = "postgres" if self.url.startswith(("postgres://", "postgresql://")) else "sqlite"
        self.conn = None
        self._depth = 0
        self.lock = threading.RLock()

    # -- connection ------------------------------------------------------------
    def connect(self):
        if self.dialect == "postgres":
            if psycopg is None:
                raise QMSError("PostgreSQL support needs the 'psycopg[binary]' package (pip install -r requirements.txt).")
            self.conn = psycopg.connect(self.url, autocommit=True, row_factory=dict_row)
            return False
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        created = not os.path.exists(self.path)
        self.conn = sqlite3.connect(self.path, isolation_level=None, timeout=15, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        return created

    def close(self):
        if self.conn is not None:
            try:
                self.conn.close()
            except DatabaseError:
                pass
            self.conn = None

    @property
    def description(self):
        if self.dialect == "postgres":
            return "PostgreSQL (%s)" % re.sub(r"//[^@]*@", "//***@", self.url)
        return "SQLite (%s)" % self.path

    # -- SQL translation -----------------------------------------------------------
    _SQL_CACHE = {}

    def _sql(self, sql):
        if self.dialect == "sqlite":
            return sql
        cached = self._SQL_CACHE.get(sql)
        if cached is None:
            out = sql.replace("%", "%%").replace("?", "%s")
            out = re.sub(r"\bINSERT OR IGNORE INTO\b(.*)$", r"INSERT INTO\1 ON CONFLICT DO NOTHING", out, flags=re.S)
            out = re.sub(r"\bLIKE\b", "ILIKE", out)
            cached = self._SQL_CACHE[sql] = out
        return cached

    def execute(self, sql, params=()):
        with self.lock:
            if self.dialect == "sqlite":
                return self.conn.execute(sql, tuple(params))
            cur = self.conn.cursor()
            cur.execute(self._sql(sql), tuple(params))
            return _PgCursor(cur)

    def insert(self, sql, params=()):
        with self.lock:
            if self.dialect == "sqlite":
                return self.conn.execute(sql, tuple(params)).lastrowid
            cur = self.conn.cursor()
            cur.execute(self._sql(sql) + " RETURNING id", tuple(params))
            return cur.fetchone()["id"]

    def query(self, sql, params=()):
        with self.lock:
            rows = self.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def one(self, sql, params=()):
        with self.lock:
            row = self.execute(sql, params).fetchone()
            return dict(row) if row else None

    def scalar(self, sql, params=(), default=None):
        with self.lock:
            row = self.execute(sql, params).fetchone()
            if not row:
                return default
            value = list(row.values())[0] if isinstance(row, dict) else row[0]
            return default if value is None else value

    @contextmanager
    def transaction(self):
        """Nestable transaction: only the outermost level commits/rolls back."""
        with self.lock:
            if self._depth == 0:
                self.conn.execute("BEGIN IMMEDIATE" if self.dialect == "sqlite" else "BEGIN")
            self._depth += 1
            try:
                yield self
            except BaseException:
                self._depth -= 1
                if self._depth == 0:
                    self.conn.execute("ROLLBACK")
                raise
            else:
                self._depth -= 1
                if self._depth == 0:
                    self.conn.execute("COMMIT")

    # -- schema ----------------------------------------------------------------------
    def _ddl(self, name, body):
        d = DIALECT[self.dialect]
        return "CREATE TABLE IF NOT EXISTS %s (%s\n)" % (name, body.replace("{PK}", d["PK"]).replace("{REAL}", d["REAL"]))

    def tables(self):
        if self.dialect == "postgres":
            return {r["table_name"] for r in self.query(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")}
        return {r["name"] for r in self.query("SELECT name FROM sqlite_master WHERE type='table'")}

    def schema_version(self):
        if self.dialect == "sqlite":
            return self.scalar("PRAGMA user_version", default=0)
        if "settings" not in self.tables():
            return 0
        return int(self.scalar("SELECT value FROM settings WHERE key='schema_version'", default=0) or 0)

    def _set_version(self, version):
        if self.dialect == "sqlite":
            self.conn.execute("PRAGMA user_version = %d" % version)
        self.execute("INSERT INTO settings (key, value) VALUES ('schema_version', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(version),))

    def backup(self, target):
        """Copy the database to `target` (SQLite only; PostgreSQL uses pg_dump)."""
        if self.dialect != "sqlite":
            raise QMSError("Use pg_dump to back up a PostgreSQL database.")
        dest = sqlite3.connect(target)
        try:
            with self.lock:
                self.conn.backup(dest)
        finally:
            dest.close()
        return target

    def auto_backup(self, reason):
        if self.dialect != "sqlite" or not os.path.exists(self.path):
            return None
        os.makedirs(CFG.backup_dir, exist_ok=True)
        target = os.path.join(CFG.backup_dir, "qms_%s_%s.db" % (reason, now_dt().strftime("%Y%m%d_%H%M%S")))
        self.backup(target)
        log.info("Database backup created before %s: %s", reason, target)
        return target

    def migrate(self):
        """Bring any database (new, v1 or v2) to the current schema without losing data."""
        existing = self.tables()
        version = self.schema_version()
        if self.dialect == "sqlite" and "users" in existing and version < SCHEMA_VERSION:
            self.auto_backup("before_v%d_migration" % SCHEMA_VERSION)
        if self.dialect == "sqlite" and "questions" in existing and version < 2:
            self._migrate_v1_to_v2(existing)
        for name, body in TABLES:
            self.execute(self._ddl(name, body))
        if self.dialect == "sqlite":
            self._add_missing_columns()
        for ddl in INDEXES:
            self.execute(ddl)
        self._set_version(SCHEMA_VERSION)

    def _add_missing_columns(self):
        """Additive migration for SQLite: add columns that newer versions introduced."""
        ref = sqlite3.connect(":memory:")
        try:
            for name, body in TABLES:
                ref.execute(self._ddl(name, body))
                want = {r[1]: r for r in ref.execute('PRAGMA table_info("%s")' % name)}
                have = {r[1] for r in self.conn.execute('PRAGMA table_info("%s")' % name)}
                for col, info in want.items():
                    if col in have:
                        continue
                    _cid, cname, ctype, notnull, default, _pk = info
                    ddl = 'ALTER TABLE "%s" ADD COLUMN "%s" %s' % (name, cname, ctype)
                    if default is not None:
                        ddl += " %sDEFAULT %s" % ("NOT NULL " if notnull else "", default)
                    self.conn.execute(ddl)
                    log.info("Migrated: added column %s.%s", name, cname)
        finally:
            ref.close()

    def _rebuild(self, name):
        """SQLite table rebuild: returns the rows of the old table and recreates it with the v2 definition."""
        rows = [dict(r) for r in self.conn.execute('SELECT * FROM "%s"' % name).fetchall()]
        self.conn.execute('ALTER TABLE "%s" RENAME TO "_old_%s"' % (name, name))
        body = dict(TABLES)[name]
        self.conn.execute(self._ddl(name, body))
        return rows

    def _insert_dict(self, table, row):
        cols = list(row)
        self.conn.execute('INSERT INTO "%s" (%s) VALUES (%s)' % (table, ", ".join('"%s"' % c for c in cols),
                                                                 ", ".join("?" * len(cols))), [row[c] for c in cols])

    def _migrate_v1_to_v2(self, existing):
        """v1 (fixed A-D questions, no courses) -> v2 (options table, courses, forms, question types)."""
        log.info("Migrating database schema v1 -> v2")
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("PRAGMA legacy_alter_table = ON")
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            for name in ("users", "instructors", "courses", "course_instructors", "course_enrollments",
                         "import_batches", "exam_forms", "settings"):
                self.conn.execute(self._ddl(name, dict(TABLES)[name]))
            self._add_missing_columns_for(("users", "exams", "exam_attempts"))
            # 1. questions + options
            old_q = self._rebuild("questions")
            self.conn.execute(self._ddl("question_options", dict(TABLES)["question_options"]))
            for q in old_q:
                self._insert_dict("questions", {
                    "id": q["id"], "question_type": "mcq", "question_text": q["question_text"],
                    "topic": q.get("topic") or "General", "difficulty": q.get("difficulty") or "Easy",
                    "marks": q.get("marks") or 1, "explanation": q.get("explanation") or "", "status": "approved",
                    "key_verified": 1, "verified_by": q.get("creator_id"), "verified_at": q.get("created_at"),
                    "source": "legacy", "creator_id": q.get("creator_id"), "created_at": q["created_at"],
                    "updated_at": q.get("updated_at")})
                for pos, letter in enumerate("abcd"):
                    self._insert_dict("question_options", {
                        "question_id": q["id"], "position": pos, "option_text": q["option_" + letter],
                        "is_correct": 1 if (q.get("correct_option") or "").upper() == letter.upper() else 0})
            # 2. answers: letters A-D become option keys, snapshot converted to v2
            if "exam_answers" in existing:
                old_a = self._rebuild("exam_answers")
                for a in old_a:
                    snap = json.loads(a["question_snapshot"])
                    options = [{"key": k, "text": snap["options"][k], "correct": k == snap.get("correct")}
                               for k in "ABCD" if k in snap.get("options", {})]
                    new_snap = {"v": 2, "type": "mcq", "text": snap.get("text", ""), "topic": snap.get("topic", ""),
                                "options": options, "explanation": snap.get("explanation", "")}
                    sel = a.get("selected_option")
                    self._insert_dict("exam_answers", {
                        "id": a["id"], "attempt_id": a["attempt_id"], "question_id": a.get("question_id"),
                        "position": a["position"], "display_order": json.dumps(list(a.get("option_order") or "ABCD")),
                        "question_snapshot": json.dumps(new_snap),
                        "answer": json.dumps({"keys": [sel]}) if sel else None, "is_correct": a.get("is_correct"),
                        "max_marks": a["max_marks"], "auto_marks": a.get("auto_marks"),
                        "awarded_marks": a.get("awarded_marks"), "flagged": a.get("flagged") or 0,
                        "answered_at": a.get("answered_at")})
            # 3. results (new CHECK constraint + new counters)
            if "results" in existing:
                old_r = self._rebuild("results")
                for r in old_r:
                    keep = {k: v for k, v in r.items() if k in self._columns_of("results")}
                    keep["incorrect_count"] = max(0, (r.get("question_count") or 0) - (r.get("correct_count") or 0))
                    self._insert_dict("results", keep)
            # 4. courses from the course codes used by existing examinations
            ts = now_str()
            if "exams" in existing:
                for e in [dict(x) for x in self.conn.execute(
                        "SELECT id, course_code, course_name, creator_id, assign_all FROM exams").fetchall()]:
                    code = (e["course_code"] or "GENERAL").upper()
                    course = self.conn.execute("SELECT id FROM courses WHERE code=?", (code,)).fetchone()
                    cid = course[0] if course else self.conn.execute(
                        "INSERT INTO courses (code, name, created_at) VALUES (?,?,?)",
                        (code, e["course_name"] or code, ts)).lastrowid
                    self.conn.execute("UPDATE exams SET course_id=? WHERE id=?", (cid, e["id"]))
                    if self.conn.execute("SELECT role FROM users WHERE id=?", (e["creator_id"],)).fetchone()[0] \
                            == "instructor":
                        self.conn.execute("INSERT OR IGNORE INTO course_instructors VALUES (?,?,?)",
                                          (cid, e["creator_id"], ts))
                    if e["assign_all"]:
                        students = "SELECT id FROM users WHERE role='student'"
                        params = ()
                    else:
                        students = "SELECT student_id FROM exam_assignments WHERE exam_id=?"
                        params = (e["id"],)
                    for (sid,) in self.conn.execute(students, params).fetchall():
                        self.conn.execute("INSERT OR IGNORE INTO course_enrollments VALUES (?,?,?)", (cid, sid, ts))
                    for (sid,) in self.conn.execute("SELECT DISTINCT student_id FROM exam_attempts WHERE exam_id=?",
                                                    (e["id"],)).fetchall():
                        self.conn.execute("INSERT OR IGNORE INTO course_enrollments VALUES (?,?,?)", (cid, sid, ts))
                self.conn.execute("UPDATE exams SET category='Quiz' WHERE category NOT IN "
                                  "('Quiz','Midterm','Final','Assignment')")
            for name in ("questions", "exam_answers", "results"):
                if self.conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", ("_old_" + name,)).fetchone():
                    self.conn.execute('DROP TABLE "_old_%s"' % name)
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        finally:
            self.conn.execute("PRAGMA legacy_alter_table = OFF")
            self.conn.execute("PRAGMA foreign_keys = ON")
        problems = self.conn.execute("PRAGMA foreign_key_check").fetchall()
        if problems:
            log.warning("Foreign key check after migration reported %d issue(s)", len(problems))
        log.info("Migration to schema v2 finished")

    def _columns_of(self, table):
        return {r[1] for r in self.conn.execute('PRAGMA table_info("%s")' % table)}

    def _add_missing_columns_for(self, names):
        ref = sqlite3.connect(":memory:")
        try:
            for name in names:
                if not self.conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone():
                    continue
                ref.execute(self._ddl(name, dict(TABLES)[name]))
                have = self._columns_of(name)
                for _cid, cname, ctype, notnull, default, _pk in ref.execute('PRAGMA table_info("%s")' % name):
                    if cname not in have:
                        ddl = 'ALTER TABLE "%s" ADD COLUMN "%s" %s' % (name, cname, ctype)
                        if default is not None:
                            ddl += " %sDEFAULT %s" % ("NOT NULL " if notnull else "", default)
                        self.conn.execute(ddl)
        finally:
            ref.close()

    # -- seeding -----------------------------------------------------------------------
    def seed(self):
        """Create default accounts, settings and sample questions (only when absent)."""
        with self.transaction():
            created = now_str()
            if not self.one("SELECT id FROM users WHERE LOWER(username) = LOWER(?)", ("Admin",)):
                self.insert("INSERT INTO users (username, password_hash, role, full_name, email, created_at) "
                            "VALUES (?,?,?,?,?,?)",
                            ("Admin", PasswordHasher.hash("Admin12345"), "admin", "System Administrator",
                             "admin@university.edu", created))
            if not self.one("SELECT id FROM users WHERE LOWER(username) = LOWER(?)", ("Student",)):
                self.insert("INSERT INTO users (username, password_hash, role, full_name, email, student_number, "
                            "program, created_at) VALUES (?,?,?,?,?,?,?,?)",
                            ("Student", PasswordHasher.hash("Student12345"), "student", "Default Student",
                             "student@university.edu", "S-0001", "Computer Engineering", created))
            for key, value in DEFAULT_SETTINGS.items():
                self.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, value))
            if self.scalar("SELECT COUNT(*) FROM questions", default=0) == 0:
                admin_id = self.scalar("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1")
                for text, opts, correct, topic, diff, expl in SAMPLE_QUESTIONS:
                    qid = self.insert(
                        "INSERT INTO questions (question_type, question_text, topic, difficulty, marks, explanation, "
                        "status, key_verified, verified_by, verified_at, source, creator_id, created_at) "
                        "VALUES ('mcq',?,?,?,1,?,'approved',1,?,?,'seed',?,?)",
                        (text, topic, diff, expl, admin_id, created, admin_id, created))
                    for pos, opt in enumerate(opts):
                        self.execute("INSERT INTO question_options (question_id, position, option_text, is_correct) "
                                     "VALUES (?,?,?,?)", (qid, pos, opt, 1 if pos == correct else 0))

    def table_counts(self):
        return [(n, self.scalar('SELECT COUNT(*) FROM "%s"' % n, default=0))
                for n in sorted(self.tables()) if not n.startswith(("sqlite_", "_old_"))]


# =============================================================================
# qms/msauth.py
# =============================================================================
"""OPTIONAL Microsoft Entra ID (Azure AD) sign-in.

QMS PRO never needs Microsoft: the normal username/password login always works.

* REAL mode (experimental, needs university approval): set MS_TENANT_ID and
  MS_CLIENT_ID (a "public client" app registration with redirect URI
  http://localhost). The desktop client opens the Microsoft sign-in page with
  MSAL; the resulting ID token is verified (signature, audience, issuer, expiry)
  with PyJWT against Microsoft's published keys, and the email is mapped to an
  EXISTING QMS PRO account. No secrets are stored in code - public clients need none.
* DEMO mode: only inside the demo environment. It is clearly labelled
  "DEMO ONLY - simulated". No Microsoft server is contacted and it is NOT
  authentication; it simply signs in one of the demo accounts.
"""
import os



class MicrosoftConfig:
    def __init__(self, tenant_id="", client_id="", allowed_domain=""):
        self.tenant_id = tenant_id.strip()
        self.client_id = client_id.strip()
        self.allowed_domain = allowed_domain.strip().lower()

    @classmethod
    def from_env(cls):
        return cls(os.environ.get("MS_TENANT_ID", ""), os.environ.get("MS_CLIENT_ID", ""),
                   os.environ.get("MS_ALLOWED_DOMAIN", ""))

    @property
    def configured(self):
        return bool(self.tenant_id and self.client_id)

    @property
    def authority(self):
        return "https://login.microsoftonline.com/%s" % self.tenant_id

    def status(self):
        if not self.configured:
            return {"configured": False, "message": "Microsoft sign-in is not configured (MS_TENANT_ID / "
                                                    "MS_CLIENT_ID are empty). Normal login is unaffected."}
        missing = [m for m in ("msal", "jwt") if not _importable(m)]
        if missing:
            return {"configured": False, "message": "Microsoft sign-in is configured but needs: pip install %s"
                                                    % " ".join("PyJWT" if m == "jwt" else m for m in missing)}
        return {"configured": True, "message": "Microsoft Entra ID sign-in is configured for tenant %s "
                                               "(experimental)." % self.tenant_id}


def _importable(name):
    try:
        __import__(name)
        return True
    except ImportError:
        return False


def interactive_token(config):
    """Open the Microsoft sign-in page (system browser) and return the raw ID token."""
    if not config.configured:
        raise QMSError("Microsoft sign-in is not configured.")
    try:
        import msal
    except ImportError:
        raise QMSError("Microsoft sign-in needs the 'msal' package (pip install msal).")
    app = msal.PublicClientApplication(config.client_id, authority=config.authority)
    result = app.acquire_token_interactive(scopes=["User.Read"], prompt="select_account")
    if "id_token" not in result:
        raise QMSError("Microsoft sign-in was cancelled or failed: %s" % result.get("error_description",
                                                                                   result.get("error", "unknown")))
    return result["id_token"]


def verify_id_token(config, token):
    """Verify a Microsoft ID token and return its claims (raises QMSError when invalid)."""
    if not config.configured:
        raise QMSError("Microsoft sign-in is not configured on this server.")
    try:
        import jwt
        from jwt import PyJWKClient
    except ImportError:
        raise QMSError("Verifying Microsoft tokens needs PyJWT (pip install PyJWT[crypto]).")
    try:
        keys = PyJWKClient("%s/discovery/v2.0/keys" % config.authority)
        key = keys.get_signing_key_from_jwt(token)
        claims = jwt.decode(token, key.key, algorithms=["RS256"], audience=config.client_id,
                            issuer="%s/v2.0" % config.authority)
    except Exception as exc:
        raise QMSError("The Microsoft token could not be verified (%s)." % exc.__class__.__name__)
    email = (claims.get("preferred_username") or claims.get("email") or "").lower()
    if config.allowed_domain and not email.endswith("@" + config.allowed_domain):
        raise QMSError("Only %s accounts may sign in with Microsoft." % config.allowed_domain)
    return claims


# =============================================================================
# qms/importer.py
# =============================================================================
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


# =============================================================================
# qms/reports.py
# =============================================================================
"""Reports: each report builds a permission-checked dataset that can be rendered as CSV,
Excel (openpyxl) or PDF (ReportLab, with Arabic shaping). The v1 TXT reports are kept."""
import os
import re
import csv


REPORTS = {
    "system": ("System statistics", ("admin",)),
    "courses": ("Course statistics", ("admin", "instructor")),
    "exams": ("Examination statistics", ("admin", "instructor")),
    "instructors": ("Instructor report", ("admin",)),
    "students": ("Student performance", ("admin", "instructor", "student")),
    "passfail": ("Pass / fail rates", ("admin", "instructor")),
    "attempts": ("Examination attempts", ("admin", "instructor")),
    "questions": ("Question-level statistics", ("admin", "instructor")),
    "grades": ("Grades", ("admin", "instructor", "student")),
    "adjustments": ("Grade adjustment history", ("admin", "instructor")),
    "logs": ("Activity logs", ("admin",)),
}
FORMATS = ("csv", "xlsx", "pdf")


def find_font():
    """A TTF font with Arabic glyphs for PDF output (bundled DejaVu first, then system fonts)."""
    candidates = [os.path.join(BASE_DIR, "assets", "fonts", "DejaVuSans.ttf"),
                  "C:\\Windows\\Fonts\\arial.ttf", "C:\\Windows\\Fonts\\tahoma.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/Library/Fonts/Arial Unicode.ttf",
                  "/System/Library/Fonts/Supplemental/Arial.ttf", "/usr/share/fonts/TTF/DejaVuSans.ttf"]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


class ReportService:
    def __init__(self, svc):
        self.svc = svc

    # -------------------------------------------------------------- helpers
    @staticmethod
    def _path(name, ext):
        os.makedirs(CFG.export_dir, exist_ok=True)
        return os.path.join(CFG.export_dir, "%s_%s.%s" % (slugify(name), now_dt().strftime("%Y%m%d_%H%M%S"), ext))

    @staticmethod
    def _cell(value):
        """Prevent spreadsheet formula injection."""
        text = "" if value is None else str(value)
        if text[:1] in ("=", "+", "@", "\t", "\r") or (text[:1] == "-" and not re.match(r"^-?\d+(\.\d+)?$", text)):
            return "'" + text
        return text

    def _lang(self, actor):
        try:
            return self.svc.settings.get_user(actor["id"], "language") or "en"
        except Exception:
            return "en"

    # -------------------------------------------------------------- datasets
    def dataset(self, actor, kind, exam_id=None, course_id=None):
        if kind not in REPORTS:
            raise ValidationError("Unknown report.")
        title, roles = REPORTS[kind]
        require_role(actor, *roles)
        g, e = self.svc.grading, self.svc.exams
        summary = []
        if kind == "system":
            s = self.svc.stats.admin(actor)
            headers = ["Metric", "Value"]
            rows = [["Students", s["students"]], ["Instructors", s["instructors"]], ["Courses", s["courses"]],
                    ["Examinations", s["exams"]], ["Active examinations", s["active"]],
                    ["Completed examinations", s["completed"]], ["Examination attempts", s["attempts"]],
                    ["Average performance", fmt_pct(s["avg"])], ["Pass rate", fmt_pct(s["pass_rate"])]]
        elif kind == "courses":
            headers = ["Code", "Course", "Instructors", "Students", "Examinations", "Submissions", "Average %",
                       "Pass rate %"]
            rows = []
            for c in self.svc.courses.list(actor):
                res = [r for r in g.list_results(actor, course_id=c["id"])]
                pcts = [r["percentage"] for r in res]
                rows.append([c["code"], c["name"], c["instructors"], c["student_count"], c["exam_count"], len(res),
                             fmt_num(sum(pcts) / len(pcts)) if pcts else "",
                             fmt_num(100.0 * sum(1 for r in res if r["passed"]) / len(res)) if res else ""])
        elif kind in ("exams", "passfail"):
            exams = e.list(actor, course_id=course_id)
            if exam_id:
                exams = [x for x in exams if x["id"] == exam_id]
            if kind == "exams":
                headers = ["Exam ID", "Examination", "Course", "Owner", "Status", "Questions", "Forms", "Attempts",
                           "Submissions", "Average %", "Highest %", "Lowest %", "Pass rate %", "Focus losses"]
            else:
                headers = ["Examination", "Course", "Submissions", "Passed", "Failed", "Pass rate %"]
            rows = []
            for x in exams:
                st = e.statistics(actor, x["id"])
                if kind == "exams":
                    rows.append([x["id"], x["title"], x["course_code"], x["creator_name"],
                                 tr(STATUS_LABELS[x["eff_status"]], self._lang(actor)), x["question_count"],
                                 x["form_total"], x["attempt_count"], st["submissions"], fmt_num(st["avg_pct"], ""),
                                 fmt_num(st["max_pct"], ""), fmt_num(st["min_pct"], ""), fmt_num(st["pass_rate"], ""),
                                 st["total_focus"]])
                else:
                    rows.append([x["title"], x["course_code"], st["submissions"], st["passed"], st["failed"],
                                 fmt_num(st["pass_rate"], "")])
        elif kind == "instructors":
            headers = ["Instructor", "Username", "Department", "Courses", "Examinations", "Submissions", "Average %",
                       "Status"]
            rows = []
            for i in self.svc.users.list(actor, "instructor"):
                exams = e.list(actor, creator_id=i["id"])
                subs = sum(x["submission_count"] for x in exams)
                pcts = [x["avg_pct"] for x in exams if x["avg_pct"] is not None]
                rows.append([("%s %s" % (i.get("title") or "", i["full_name"])).strip(), i["username"],
                             i.get("department") or "", i["teach_count"], len(exams), subs,
                             fmt_num(sum(pcts) / len(pcts)) if pcts else "", "Active" if i["is_active"] else "Inactive"])
        elif kind == "students":
            res = g.list_results(actor, exam_id=exam_id, course_id=course_id)
            by = {}
            for r in res:
                if r["percentage"] is None:
                    continue
                b = by.setdefault(r["student_id"], {"name": r["student_name"], "no": r["student_number"], "p": []})
                b["p"].append((r["percentage"], r["passed"]))
            headers = ["Student", "Student No.", "Results", "Average %", "Best %", "Lowest %", "Passed", "Failed"]
            rows = [[b["name"], b["no"], len(b["p"]), fmt_num(sum(p for p, _ in b["p"]) / len(b["p"])),
                     fmt_num(max(p for p, _ in b["p"])), fmt_num(min(p for p, _ in b["p"])),
                     sum(1 for _, ok in b["p"] if ok), sum(1 for _, ok in b["p"] if not ok)]
                    for b in sorted(by.values(), key=lambda x: x["name"].lower())]
        elif kind == "attempts":
            exams = e.list(actor, course_id=course_id)
            if exam_id:
                exams = [x for x in exams if x["id"] == exam_id]
            headers = ["Examination", "Student", "Student No.", "Form", "Attempt", "Status", "Started", "Submitted",
                       "Answered", "Focus losses"]
            rows = []
            for x in exams:
                for a in e.monitor(actor, x["id"]):
                    rows.append([x["title"], a["student_name"], a["student_number"], a["form_label"],
                                 a["attempt_number"], a["status"], a["started_at"], a["submitted_at"] or "",
                                 "%d/%d" % (a["answered"], a["total"]), a["focus_loss_count"]])
        elif kind == "questions":
            if not exam_id:
                raise ValidationError("Select an examination first.")
            st = e.statistics(actor, exam_id)
            headers = ["#", "Question", "Type", "Topic", "Answered", "Correct", "Correct %"]
            rows = [[i, q["question"], q["type"], q["topic"], q["answered"], q["correct"], fmt_num(q["rate"])]
                    for i, q in enumerate(st["per_question"], 1)]
            summary.append("%s - %s" % (st["exam"]["title"], st["exam"]["course_code"]))
        elif kind == "grades":
            res = g.list_results(actor, exam_id=exam_id, course_id=course_id)
            headers = ["Result ID", "Student", "Student No.", "Examination", "Course", "Form", "Attempt", "Auto score",
                       "Final score", "Total", "Percentage", "Grade", "Passed", "Correct", "Incorrect", "Unanswered",
                       "Pending (manual)", "Status", "Released", "Submitted"]
            rows = [[r["id"], r["student_name"], r["student_number"], r["exam_title"], r["course_code"],
                     r.get("form_label") or "", r["attempt_number"], fmt_num(r["auto_score"], ""),
                     fmt_num(r["final_score"], ""), fmt_num(r["total_marks"]), fmt_num(r["percentage"], ""),
                     r["letter_grade"] or "", "" if r["passed"] is None else ("Yes" if r["passed"] else "No"),
                     r["correct_count"] if r["correct_count"] is not None else "", r.get("incorrect_count") or 0,
                     r.get("unanswered_count") or 0, r.get("pending_count") or 0,
                     tr(GRADING_LABELS.get(r["grading_status"], ""), self._lang(actor)),
                     "Yes" if r["released"] else "No", r["submitted_at"]] for r in res]
        elif kind == "adjustments":
            res = g.history(actor, exam_id=exam_id)
            headers = ["When", "Student", "Examination", "Type", "Previous score", "New score", "Previous grade",
                       "New grade", "Adjusted by", "Reason"]
            rows = [[x["adjusted_at"], x["student_name"], x["exam_title"], x["adjustment_type"],
                     fmt_num(x["previous_score"]), fmt_num(x["new_score"]), x["previous_grade"], x["new_grade"],
                     x["instructor_name"], x["reason"]] for x in res]
        else:  # logs
            res = self.svc.logs.list(actor, limit=100000)
            headers = ["ID", "Time", "User", "Role", "Action", "Record", "Record ID", "Details"]
            rows = [[x["id"], x["created_at"], x["username"], x["role"], x["action"], x["record_type"] or "",
                     x["record_id"] or "", x["details"]] for x in res]
        return {"title": title, "headers": headers, "rows": rows, "summary": summary}

    def export(self, actor, kind, fmt="csv", exam_id=None, course_id=None):
        """Build a report and write it to exports/. Returns the file path."""
        if fmt not in FORMATS:
            raise ValidationError("Unknown report format.")
        data = self.dataset(actor, kind, exam_id, course_id)
        lang = self._lang(actor)
        title = tr(data["title"], lang)
        headers = [tr(h, lang) for h in data["headers"]]
        rows = [[tr(c, lang) if c in ("Yes", "No", "Active", "Inactive") else c for c in r] for r in data["rows"]]
        meta = "%s - %s | %s %s | %s" % (APP_NAME, tr(APP_SUBTITLE, lang), tr("Generated", lang), fmt_ts(now_str()),
                                         actor["full_name"])
        path = self._path(data["title"], fmt)
        if fmt == "csv":
            with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.writer(fh)
                w.writerow(headers)
                for r in rows:
                    w.writerow([self._cell(v) for v in r])
        elif fmt == "xlsx":
            self._xlsx(path, title, meta, headers, rows, lang)
        else:
            self._pdf(path, title, meta, headers, rows, data["summary"], lang)
        self.svc.logs.log(actor, "REPORT_EXPORTED", "report", None, "%s (%s) -> %s" % (kind, fmt,
                                                                                         os.path.basename(path)))
        return path

    @staticmethod
    def _xlsx(path, title, meta, headers, rows, lang):
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill, Alignment
        except ImportError:
            raise QMSError("Excel export needs openpyxl (pip install openpyxl).")
        wb = Workbook()
        ws = wb.active
        ws.title = re.sub(r"[\[\]\*\?/\\:]", "", title)[:30] or "Report"
        if lang == "ar":
            ws.sheet_view.rightToLeft = True
        ws.append([title])
        ws["A1"].font = Font(bold=True, size=14)
        ws.append([meta])
        ws.append([])
        ws.append(headers)
        for cell in ws[4]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F3A68")
            cell.alignment = Alignment(horizontal="center")
        for r in rows:
            ws.append([ReportService._xl_value(v) for v in r])
        for i, h in enumerate(headers, 1):
            width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows[:500]]) + 2
            ws.column_dimensions[ws.cell(row=4, column=i).column_letter].width = min(60, max(8, width))
        ws.freeze_panes = "A5"
        wb.save(path)

    @staticmethod
    def _xl_value(v):
        if isinstance(v, (int, float)):
            return v
        text = "" if v is None else str(v)
        if re.match(r"^-?\d+(\.\d+)?$", text):
            return float(text) if "." in text else int(text)
        return ReportService._cell(text)

    @staticmethod
    def _pdf(path, title, meta, headers, rows, summary, lang):
        try:
            from reportlab.lib import colors
            from reportlab.lib.pagesizes import A4, landscape
            from reportlab.lib.styles import ParagraphStyle
            from reportlab.lib.enums import TA_RIGHT, TA_LEFT
            from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
        except ImportError:
            raise QMSError("PDF export needs reportlab (pip install reportlab).")
        font = "Helvetica"
        font_path = find_font()
        if font_path:
            try:
                pdfmetrics.registerFont(TTFont("QMSFont", font_path))
                font = "QMSFont"
            except Exception:
                font = "Helvetica"
        rtl = lang == "ar"
        align = TA_RIGHT if rtl else TA_LEFT
        cell_style = ParagraphStyle("c", fontName=font, fontSize=7.5, leading=9.5, alignment=align)
        head_style = ParagraphStyle("h", parent=cell_style, textColor=colors.white, fontSize=8)
        title_style = ParagraphStyle("t", fontName=font, fontSize=16, leading=20, alignment=align)
        meta_style = ParagraphStyle("m", fontName=font, fontSize=8, textColor=colors.grey, alignment=align)

        def P(text, style):
            text = "" if text is None else str(text)
            text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            return Paragraph(shape_for_pdf(text) if has_arabic(text) else text, style)
        wide = len(headers) > 6
        doc = SimpleDocTemplate(path, pagesize=landscape(A4) if wide else A4, leftMargin=28, rightMargin=28,
                                topMargin=28, bottomMargin=28, title=title)
        story = [P(title, title_style), P(meta, meta_style), Spacer(1, 10)]
        for s in summary:
            story += [P(s, meta_style), Spacer(1, 4)]
        hdr = list(headers)
        body = [list(r) for r in rows]
        if rtl:
            hdr = hdr[::-1]
            body = [r[::-1] for r in body]
        data = [[P(h, head_style) for h in hdr]] + [[P(c, cell_style) for c in r] for r in body]
        if not rows:
            data.append([P(tr("No records found.", lang), cell_style)] + [""] * (len(hdr) - 1))
        avail = doc.width
        widths = [max(1, len(str(h))) for h in hdr]
        for r in body[:300]:
            for i, c in enumerate(r):
                widths[i] = max(widths[i], min(40, len(str(c))))
        total = float(sum(widths))
        table = Table(data, colWidths=[avail * w / total for w in widths], repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F3A68")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#EEF2F8")]),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#B8C2D6")),
            ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story.append(table)
        doc.build(story)

    # -------------------------------------------------------------- legacy CSV/TXT (v1, kept)
    RESULT_HEADER = ["Result ID", "Student", "Username", "Student No.", "Examination", "Course Code", "Course",
                     "Form", "Attempt", "Auto Score", "Final Score", "Total Marks", "Percentage", "Letter Grade",
                     "Passed", "Grading Status", "Released", "Focus Losses", "Submitted At"]

    def _csv(self, actor, name, header, rows):
        path = self._path(name, "csv")
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(header)
            for row in rows:
                writer.writerow([self._cell(v) for v in row])
        self.svc.logs.log(actor, "REPORT_EXPORTED", "report", None, os.path.basename(path))
        return path

    def _txt(self, actor, name, lines):
        path = self._path(name, "txt")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        self.svc.logs.log(actor, "REPORT_EXPORTED", "report", None, os.path.basename(path))
        return path

    @staticmethod
    def _banner(title, actor):
        return ["=" * 72, "%s - %s" % (APP_NAME, APP_SUBTITLE), title,
                "Generated: %s by %s (%s)" % (fmt_ts(now_str()), actor["full_name"], ROLE_LABELS[actor["role"]]),
                "=" * 72, ""]

    def _result_rows(self, rows):
        for r in rows:
            yield [r["id"], r["student_name"], r["student_username"], r["student_number"], r["exam_title"],
                   r["course_code"], r["course_name"], r.get("form_label") or "", r["attempt_number"],
                   fmt_num(r["auto_score"], ""), fmt_num(r["final_score"], ""), fmt_num(r["total_marks"]),
                   fmt_num(r["percentage"], ""), r["letter_grade"] or "",
                   "" if r["passed"] is None else ("Yes" if r["passed"] else "No"),
                   GRADING_LABELS.get(r["grading_status"], ""), "Yes" if r["released"] else "No",
                   r.get("focus_loss_count", ""), r["submitted_at"]]

    def student_results(self, actor, student_id=None):
        rows = self.svc.grading.list_results(actor, student_id=student_id)
        if not rows:
            raise QMSError("There are no results to export.")
        return self._csv(actor, "student_results", self.RESULT_HEADER, self._result_rows(rows))

    def exam_results(self, actor, exam_id):
        if not exam_id:
            raise ValidationError("Select an examination first.")
        exam = self.svc.exams.get(actor, exam_id)
        rows = self.svc.grading.list_results(actor, exam_id=exam_id)
        return self._csv(actor, "exam_%s_results" % exam["course_code"], self.RESULT_HEADER, self._result_rows(rows))

    def leaderboard(self, actor, exam_id=None):
        rows = self.svc.grading.leaderboard(actor, exam_id)
        return self._csv(actor, "leaderboard", ["Rank", "Student", "Examination", "Score", "Total", "Percentage",
                                                 "Grade", "Submitted"],
                         ([r["rank"], r["name"], r["exam"], fmt_num(r["score"]), fmt_num(r["total"]),
                           fmt_num(r["percentage"]), r["grade"], r["submitted_at"]] for r in rows))

    def instructor_statistics(self, actor):
        return self.export(actor, "exams", "csv")

    def adjustments(self, actor, exam_id=None):
        if not self.svc.grading.history(actor, exam_id=exam_id):
            raise QMSError("There are no grade adjustments to export.")
        return self.export(actor, "adjustments", "csv", exam_id=exam_id)

    def activity_logs(self, actor, rows=None):
        require_role(actor, "admin")
        rows = rows if rows is not None else self.svc.logs.list(actor, limit=100000)
        return self._csv(actor, "activity_logs", ["ID", "Time", "User", "Role", "Action", "Record Type", "Record ID",
                                                   "Details"],
                         ([r["id"], r["created_at"], r["username"], r["role"], r["action"], r["record_type"] or "",
                           r["record_id"] or "", r["details"]] for r in rows))

    def activity_logs_filtered(self, actor, search="", user="", role="All", action="All"):
        return self.activity_logs(actor, self.svc.logs.list(actor, search, user, role, action, 100000))

    def exam_summary_txt(self, actor, exam_id):
        if not exam_id:
            raise ValidationError("Select an examination first.")
        st = self.svc.exams.statistics(actor, exam_id)
        e = st["exam"]
        lines = self._banner("EXAMINATION SUMMARY", actor)
        lines += ["Title          : %s" % e["title"], "Course         : %s - %s" % (e["course_code"], e["course_name"]),
                  "Category       : %s" % e["category"], "Status         : %s" % STATUS_LABELS[e["eff_status"]],
                  "Duration       : %d minutes" % e["duration_minutes"],
                  "Total marks    : %s (pass at %s%%)" % (fmt_num(e["total_marks"]), fmt_num(e["pass_percentage"])),
                  "Window         : %s -> %s" % (fmt_ts(e["start_at"], "open"), fmt_ts(e["end_at"], "no end")),
                  "Forms          : %s" % (e["form_mode"] if e["form_mode"] != "none" else "single version"), "",
                  "Attempts       : %d (%d still running)" % (st["attempts"], st["running"]),
                  "Submissions    : %d" % st["submissions"], "Average        : %s" % fmt_pct(st["avg_pct"]),
                  "Highest        : %s" % fmt_pct(st["max_pct"]), "Lowest         : %s" % fmt_pct(st["min_pct"]),
                  "Pass rate      : %s" % fmt_pct(st["pass_rate"]), "Focus losses   : %d" % st["total_focus"], "",
                  "Grade distribution: " + ", ".join("%s=%d" % (gr, n) for gr, n in st["grades"].items()), "",
                  "QUESTION PERFORMANCE", "-" * 72]
        for i, q in enumerate(st["per_question"], 1):
            lines.append("%2d. [%5s%% correct] %s" % (i, fmt_num(q["rate"]), q["question"][:58]))
        lines += ["", "RESULTS", "-" * 72]
        for r in self.svc.grading.list_results(actor, exam_id=exam_id):
            lines.append("%-28s form %-2s attempt %d  %6s/%-6s %6s%%  %s  %s" % (
                r["student_name"][:28], r.get("form_label") or "-", r["attempt_number"], fmt_num(r["final_score"]),
                fmt_num(r["total_marks"]), fmt_num(r["percentage"]), r["letter_grade"],
                GRADING_LABELS[r["grading_status"]]))
        return self._txt(actor, "exam_summary_%s" % e["course_code"], lines)

    def student_result_txt(self, actor, result_id):
        r, answers = self.svc.grading.detail(actor, result_id)
        lines = self._banner("INDIVIDUAL STUDENT RESULT", actor)
        lines += ["Student        : %s (%s)" % (r["student_name"], r["student_number"] or r["student_username"]),
                  "Examination    : %s" % r["exam_title"], "Course         : %s - %s" % (r["course_code"],
                                                                                         r["course_name"]),
                  "Form           : %s" % (r.get("form_label") or "-"), "Attempt        : %d" % r["attempt_number"],
                  "Submitted      : %s" % fmt_ts(r["submitted_at"]),
                  "Score          : %s / %s%s" % (fmt_num(r["final_score"]), fmt_num(r["total_marks"]),
                                                   "  (PROVISIONAL - %s mark(s) awaiting manual grading)"
                                                   % fmt_num(r["pending_marks"]) if r["is_provisional"] else ""),
                  "Percentage     : %s" % fmt_pct(r["percentage"]), "Letter grade   : %s" % r["letter_grade"],
                  "Outcome        : %s" % ("PASSED" if r["passed"] else "NOT PASSED"),
                  "Correct        : %d   Incorrect: %d   Unanswered: %d   Pending: %d of %d" % (
                      r["correct_count"], r["incorrect_count"], r["unanswered_count"], r["pending_count"],
                      r["question_count"])]
        if actor["role"] != "student":
            lines += ["Original auto  : %s (%s)" % (fmt_num(r["auto_score"]), r["auto_letter_grade"]),
                      "Grading status : %s" % GRADING_LABELS[r["grading_status"]],
                      "Focus losses   : %d" % r["focus_loss_count"]]
        if r["feedback"]:
            lines += ["", "Instructor feedback:", r["feedback"]]
        if answers:
            lines += ["", "ANSWERS", "-" * 72]
            for a in answers:
                lines.append("%d. %s" % (a["position"] + 1, a["text"]))
                opts = {o["key"]: o["text"] for o in a["options"]}
                given = a["text_answer"] or ", ".join(opts.get(k, k) for k in a["selected"]) or "(not answered)"
                lines.append("   Answer      : %s" % given)
                if a.get("correct_keys") is not None and a["type"] != "essay":
                    lines.append("   Correct     : %s" % (", ".join(opts[k] for k in a["correct_keys"] if k in opts)
                                                         or " | ".join(a.get("accepted") or [])))
                if "awarded_marks" in a:
                    lines.append("   Marks       : %s / %s" % ("pending" if a["pending"] else fmt_num(a["awarded_marks"]),
                                                               fmt_num(a["max_marks"])))
        return self._txt(actor, "result_%s_%s" % (r["student_username"], r["course_code"]), lines)

    def performance_txt(self, actor):
        results = self.svc.grading.list_results(actor)
        visible = [r for r in results if r["percentage"] is not None]
        lines = self._banner("GENERAL PERFORMANCE REPORT", actor)
        if actor["role"] == "student":
            lines.append("Student: %s" % actor["full_name"])
        else:
            exams = self.svc.exams.list(actor)
            lines += ["Examinations   : %d" % len(exams),
                      "Published/open : %d" % sum(1 for x in exams if x["eff_status"] in ("published", "active"))]
        lines += ["Results        : %d" % len(visible)]
        if visible:
            pcts = [r["percentage"] for r in visible]
            lines += ["Average        : %s" % fmt_pct(sum(pcts) / len(pcts)), "Highest        : %s" % fmt_pct(max(pcts)),
                      "Lowest         : %s" % fmt_pct(min(pcts)),
                      "Pass rate      : %s" % fmt_pct(100.0 * sum(1 for r in visible if r["passed"]) / len(visible))]
            dist = {gr: 0 for gr in "ABCF"}
            for r in visible:
                dist[r["letter_grade"]] = dist.get(r["letter_grade"], 0) + 1
            lines += ["", "GRADE DISTRIBUTION", "-" * 72]
            for gr, n in dist.items():
                lines.append("  %s  %-40s %d" % (gr, "#" * int(40 * n / len(visible)), n))
        else:
            lines.append("No released results yet.")
        return self._txt(actor, "performance_report", lines)


# =============================================================================
# qms/services.py
# =============================================================================
"""Business logic. Every public method that takes `actor` enforces permissions itself,
so the same rules apply to the desktop client (local mode) and the REST server."""
import re
import csv
import io
import json
import random
import unicodedata


USER_PREF_DEFAULTS = {
    "theme": "Midnight Blue",
    "reduced_motion": "0",
    "toast_success": "1",
    "toast_info": "1",
    "toast_duration": "3.5",
    "language": "en",
    "arabic_shaping": "auto",
}
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
TASHKEEL_RE = re.compile("[ً-ْٰـ]")


def jload(value, default):
    try:
        return json.loads(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def public_user(row):
    user = dict(row)
    user.pop("password_hash", None)
    return user


def normalize_answer(text):
    """Lenient normalisation used by the 'exact' short-answer rule (Arabic + English)."""
    text = unicodedata.normalize("NFKC", str(text or "")).translate(ARABIC_DIGITS)
    text = TASHKEEL_RE.sub("", text)
    text = re.sub("[إأآٱ]", "ا", text).replace("ى", "ي").replace("ة", "ه")
    return re.sub(r"\s+", " ", text).strip().casefold()


def to_number(text):
    text = str(text or "").translate(ARABIC_DIGITS).replace("٫", ".").replace(",", ".").strip()
    try:
        return float(text)
    except ValueError:
        return None


def grade_answer(snap, answer, max_marks):
    """Grade one answer against the instructor-approved key in its snapshot.

    Returns (status, is_correct, marks, needs_manual). status is one of
    correct / incorrect / partial / unanswered / pending.
    """
    qtype = snap.get("type", "mcq")
    max_marks = float(max_marks)
    if qtype == "essay":
        text = (answer or {}).get("text", "").strip() if answer else ""
        if not text:
            return "unanswered", 0, 0.0, False
        return "pending", None, None, True
    if qtype == "short":
        text = (answer or {}).get("text", "").strip() if answer else ""
        if not text:
            return "unanswered", 0, 0.0, False
        accepted = snap.get("accepted") or []
        ok = False
        if snap.get("rule") == "numeric":
            value = to_number(text)
            tol = float(snap.get("tolerance") or 0)
            ok = value is not None and any(to_number(a) is not None and abs(value - to_number(a)) <= tol + 1e-12
                                           for a in accepted)
        else:
            ok = normalize_answer(text) in {normalize_answer(a) for a in accepted}
        return ("correct", 1, max_marks, False) if ok else ("incorrect", 0, 0.0, False)
    keys = set((answer or {}).get("keys") or []) if answer else set()
    if not keys:
        return "unanswered", 0, 0.0, False
    correct = {o["key"] for o in snap.get("options", []) if o.get("correct")}
    if keys == correct:
        return "correct", 1, max_marks, False
    if qtype == "mcq_multi" and snap.get("partial") and correct:
        right = len(keys & correct)
        wrong = len(keys - correct)
        frac = max(0.0, (right - wrong) / float(len(correct)))
        if frac > 0:
            return "partial", 0, round(max_marks * frac, 2), False
    return "incorrect", 0, 0.0, False


# =============================================================================
class ActivityLogService:
    def __init__(self, db):
        self.db = db

    def log(self, actor, action, record_type=None, record_id=None, details=""):
        """Record an action. Never pass passwords here."""
        try:
            self.db.execute(
                "INSERT INTO activity_logs (user_id, username, role, action, record_type, record_id, details, "
                "created_at) VALUES (?,?,?,?,?,?,?,?)",
                ((actor or {}).get("id"), (actor or {}).get("username", "system") or "system",
                 (actor or {}).get("role", "system") or "system", action, record_type, record_id,
                 clean(details, 1000), now_str()))
        except DatabaseError:
            log.exception("Could not write activity log entry")
        log.info("%s | %s | %s#%s | %s", (actor or {}).get("username", "system"), action, record_type, record_id,
                 details)

    def list(self, actor, search="", user="", role="All", action="All", limit=500):
        require_role(actor, "admin")
        sql = "SELECT * FROM activity_logs WHERE 1=1"
        params = []
        if search:
            sql += " AND (action LIKE ? OR details LIKE ? OR record_type LIKE ?)"
            params += ["%" + search + "%"] * 3
        if user:
            sql += " AND username LIKE ?"
            params.append("%" + user + "%")
        if role and role != "All":
            sql += " AND role = ?"
            params.append(role.lower())
        if action and action != "All":
            sql += " AND action = ?"
            params.append(action)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        return self.db.query(sql, params)

    def actions(self, actor):
        require_role(actor, "admin")
        return [r["action"] for r in self.db.query("SELECT DISTINCT action FROM activity_logs ORDER BY action")]

    def for_user(self, actor, user_id, limit=200):
        require_role(actor, "admin")
        return self.db.query("SELECT * FROM activity_logs WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                             (user_id, limit))


class NotificationService:
    def __init__(self, db):
        self.db = db

    def push(self, user_id, title, message="", kind="info"):
        try:
            self.db.execute("INSERT INTO notifications (user_id, title, message, kind, created_at) "
                            "VALUES (?,?,?,?,?)", (user_id, title, message, kind, now_str()))
        except DatabaseError:
            log.exception("Could not store notification")

    def list(self, actor, limit=50):
        return self.db.query("SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                             (actor["id"], limit))

    def unread_count(self, actor):
        return self.db.scalar("SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0",
                              (actor["id"],), 0)

    def mark_all_read(self, actor):
        self.db.execute("UPDATE notifications SET is_read=1 WHERE user_id=?", (actor["id"],))


class SettingsService:
    SYSTEM_KEYS = set(DEFAULT_SETTINGS) - {"demo_environment"}

    def __init__(self, db, logs):
        self.db = db
        self.logs = logs

    def get(self, key, default=None):
        if key not in DEFAULT_SETTINGS:
            raise PermissionDenied("Unknown setting.")
        value = self.db.scalar("SELECT value FROM settings WHERE key = ?", (key,))
        return DEFAULT_SETTINGS.get(key, default) if value is None else value

    def set(self, actor, key, value):
        require_role(actor, "admin")
        if key not in self.SYSTEM_KEYS:
            raise ValidationError("Unknown setting.")
        self.db.execute("INSERT INTO settings (key, value) VALUES (?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        self.logs.log(actor, "SETTING_CHANGED", "setting", None, "%s=%s" % (key, value))

    def get_user(self, user_id, key):
        value = self.db.scalar("SELECT value FROM settings WHERE key = ?", ("user.%s.%s" % (user_id, key),))
        return USER_PREF_DEFAULTS.get(key) if value is None else value

    def user_prefs(self, actor):
        uid = actor["id"] if isinstance(actor, dict) else actor
        return {k: self.get_user(uid, k) for k in USER_PREF_DEFAULTS}

    def set_user(self, actor, key, value):
        if key not in USER_PREF_DEFAULTS:
            raise ValidationError("Unknown preference.")
        if key == "language" and value not in ("en", "ar"):
            raise ValidationError("Unknown language.")
        self.db.execute("INSERT INTO settings (key, value) VALUES (?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        ("user.%s.%s" % (actor["id"], key), str(value)))

    def is_demo(self):
        return self.get("demo_environment") == "1"


class AuthService:
    MAX_FAILED = 5
    LOCK_SECONDS = 60

    def __init__(self, db, logs, settings):
        self.db = db
        self.logs = logs
        self.settings = settings

    def _profile(self, user_id):
        result = public_user(self.db.one("SELECT * FROM users WHERE id=?", (user_id,)))
        result.update(self.instructor_info(user_id))
        return result

    def login(self, username, password):
        username = clean(username, 64)
        if not username or not password:
            raise ValidationError("Please enter both your username and password.")
        user = self.db.one("SELECT * FROM users WHERE LOWER(username) = LOWER(?)", (username,))
        if user and user.get("locked_until") and parse_ts(user["locked_until"]) and \
                parse_ts(user["locked_until"]) > now_dt():
            self.logs.log(public_user(user), "LOGIN_LOCKED", "user", user["id"], "Temporary lock active")
            raise QMSError("Too many failed attempts. Please wait a minute and try again.")
        if not user or not PasswordHasher.verify(password, user["password_hash"]):
            if user:
                failed = (user.get("failed_logins") or 0) + 1
                locked = None
                if failed >= self.MAX_FAILED:
                    locked, failed = to_str(now_dt() + timedelta(seconds=self.LOCK_SECONDS)), 0
                self.db.execute("UPDATE users SET failed_logins=?, locked_until=? WHERE id=?",
                                (failed, locked, user["id"]))
                self.logs.log(public_user(user), "LOGIN_FAILED", "user", user["id"], "Wrong password")
            else:
                self.logs.log({"username": username, "role": "unknown"}, "LOGIN_FAILED", None, None,
                              "Unknown username")
            raise QMSError("Invalid username or password.")
        return self._complete(user, "password")

    def _complete(self, user, method):
        if not user["is_active"]:
            self.logs.log(public_user(user), "LOGIN_BLOCKED", "user", user["id"], "Account deactivated")
            raise QMSError("This account is deactivated. Please contact the administrator.")
        self.db.execute("UPDATE users SET last_login=?, failed_logins=0, locked_until=NULL WHERE id=?",
                        (now_str(), user["id"]))
        result = self._profile(user["id"])
        self.logs.log(result, "LOGIN_SUCCESS" if method == "password" else "LOGIN_" + method.upper(), "user",
                      user["id"], ROLE_LABELS.get(user["role"], ""))
        return result

    def login_microsoft(self, claims, demo=False):
        """Map verified Microsoft identity claims to an EXISTING active account (no auto-provisioning)."""
        email = clean(claims.get("preferred_username") or claims.get("email") or claims.get("upn"), 200)
        if not email:
            raise QMSError("The Microsoft account did not provide an email address.")
        user = self.db.one("SELECT * FROM users WHERE LOWER(email) = LOWER(?)", (email,))
        if not user:
            self.logs.log({"username": email, "role": "unknown"}, "LOGIN_FAILED", None, None,
                          "Microsoft account not linked")
            raise QMSError("No QMS PRO account is linked to %s. Ask the administrator to set this email on your "
                           "account." % email)
        if demo and not user.get("is_demo"):
            raise PermissionDenied("Demo Microsoft sign-in is only available for demo accounts.")
        return self._complete(user, "microsoft_demo" if demo else "microsoft")

    def login_microsoft_demo(self, email):
        """DEMO ONLY: simulated Microsoft sign-in for demo accounts. No Microsoft server is contacted."""
        if not self.settings.is_demo():
            raise PermissionDenied("Demo Microsoft sign-in is only available in the demo environment.")
        return self.login_microsoft({"preferred_username": email}, demo=True)

    def login_microsoft_token(self, id_token):
        """Real Microsoft Entra sign-in: verify the ID token, then map it to an existing account."""
        return self.login_microsoft(verify_id_token(MicrosoftConfig.from_env(), id_token))

    def demo_microsoft_accounts(self):
        """Demo accounts offered by the simulated Microsoft sign-in (demo environment only)."""
        if not self.settings.is_demo():
            return []
        return self.db.query("SELECT full_name, email, role FROM users WHERE is_demo=1 AND is_active=1 "
                             "AND email <> '' ORDER BY role, full_name")

    def instructor_info(self, user_id):
        row = self.db.one("SELECT title, department, office, full_access FROM instructors WHERE user_id=?",
                          (user_id,))
        return row or {"title": "", "department": "", "office": "", "full_access": 0}

    def me(self, actor):
        return self._profile(actor["id"])

    def logout(self, actor):
        self.logs.log(actor, "LOGOUT", "user", actor["id"])

    def change_password(self, actor, current, new, confirm):
        require_role(actor, "admin", "instructor", "student")
        row = self.db.one("SELECT password_hash FROM users WHERE id=?", (actor["id"],))
        if not row or not PasswordHasher.verify(current, row["password_hash"]):
            raise ValidationError("Your current password is incorrect.")
        if new != confirm:
            raise ValidationError("The new passwords do not match.")
        if new == current:
            raise ValidationError("Choose a password different from the current one.")
        validate_password(new)
        self.db.execute("UPDATE users SET password_hash=? WHERE id=?", (PasswordHasher.hash(new), actor["id"]))
        self.db.execute("DELETE FROM sessions WHERE user_id=?", (actor["id"],))
        self.logs.log(actor, "PASSWORD_CHANGED", "user", actor["id"], "Own password changed")


class Access:
    """Course-level permission helpers (the single source of truth for isolation)."""

    def __init__(self, db):
        self.db = db

    def taught(self, user_id):
        return {r["course_id"] for r in self.db.query(
            "SELECT course_id FROM course_instructors WHERE instructor_id=?", (user_id,))}

    def enrolled(self, user_id):
        return {r["course_id"] for r in self.db.query(
            "SELECT e.course_id FROM course_enrollments e JOIN courses c ON c.id=e.course_id "
            "WHERE e.student_id=? AND c.is_active=1", (user_id,))}

    def can_teach(self, actor, course_id):
        if actor["role"] == "admin":
            return True
        return actor["role"] == "instructor" and course_id in self.taught(actor["id"])

    def require_teach(self, actor, course_id):
        require_role(actor, "admin", "instructor")
        if not self.can_teach(actor, course_id):
            raise PermissionDenied("You are not assigned to this course.")

    @staticmethod
    def can_manage_exam(actor, exam):
        """Instructors manage only their own examinations unless granted broader access."""
        if actor["role"] == "admin":
            return True
        return actor["role"] == "instructor" and (exam["creator_id"] == actor["id"] or bool(actor.get("full_access")))

    def is_enrolled(self, student_id, course_id):
        return bool(self.db.one("SELECT 1 AS x FROM course_enrollments e JOIN courses c ON c.id=e.course_id "
                                "WHERE e.student_id=? AND e.course_id=? AND c.is_active=1", (student_id, course_id)))


class UserService:
    def __init__(self, db, logs, notify, access):
        self.db = db
        self.logs = logs
        self.notify = notify
        self.access = access

    def list(self, actor, role, search="", include_inactive=True, course_id=None):
        if role == "student":
            require_role(actor, "admin", "instructor")
        else:
            require_role(actor, "admin")
        sql = ("SELECT u.id, u.username, u.role, u.full_name, u.email, u.student_number, u.program, u.is_active, "
               "u.is_demo, u.created_at, u.last_login, i.title, i.department, i.office, i.full_access, "
               "(SELECT COUNT(*) FROM exam_attempts a WHERE a.student_id = u.id) AS attempt_count, "
               "(SELECT AVG(r.percentage) FROM results r WHERE r.student_id = u.id) AS avg_pct, "
               "(SELECT COUNT(*) FROM exams e WHERE e.creator_id = u.id) AS exam_count, "
               "(SELECT COUNT(*) FROM course_enrollments ce WHERE ce.student_id = u.id) AS course_count, "
               "(SELECT COUNT(*) FROM course_instructors ci WHERE ci.instructor_id = u.id) AS teach_count "
               "FROM users u LEFT JOIN instructors i ON i.user_id = u.id WHERE u.role = ?")
        params = [role]
        if actor["role"] == "instructor":
            courses = self.access.taught(actor["id"])
            if course_id is not None and course_id not in courses:
                raise PermissionDenied("You are not assigned to this course.")
            scope = [course_id] if course_id is not None else sorted(courses)
            if not scope:
                return []
            sql += " AND u.id IN (SELECT student_id FROM course_enrollments WHERE course_id IN (%s))" % \
                ",".join("?" * len(scope))
            params += scope
        elif course_id is not None:
            sql += " AND u.id IN (SELECT student_id FROM course_enrollments WHERE course_id = ?)"
            params.append(course_id)
        if search:
            sql += (" AND (u.username LIKE ? OR u.full_name LIKE ? OR u.email LIKE ? OR u.student_number LIKE ?"
                    " OR COALESCE(i.department,'') LIKE ? OR u.program LIKE ?)")
            params += ["%" + search + "%"] * 6
        if not include_inactive:
            sql += " AND u.is_active = 1"
        sql += " ORDER BY LOWER(u.full_name)"
        rows = self.db.query(sql, params)
        if actor["role"] != "admin":
            for r in rows:
                for key in ("last_login", "avg_pct", "attempt_count", "course_count"):
                    r.pop(key, None)
        return rows

    def get(self, actor, user_id):
        user = self.db.one("SELECT u.*, i.title, i.department, i.office, i.full_access FROM users u "
                           "LEFT JOIN instructors i ON i.user_id = u.id WHERE u.id = ?", (user_id,))
        if not user:
            raise QMSError("User not found.")
        if actor["role"] != "admin" and actor["id"] != user_id:
            shared = actor["role"] == "instructor" and user["role"] == "student" and bool(
                self.access.taught(actor["id"]) & {r["course_id"] for r in self.db.query(
                    "SELECT course_id FROM course_enrollments WHERE student_id=?", (user_id,))})
            if not shared:
                raise PermissionDenied("You do not have permission to view this profile.")
        return public_user(user)

    def _validate(self, data, role, creating, user_id=None):
        out = {"full_name": clean(data.get("full_name"), 80)}
        if len(out["full_name"]) < 2:
            raise ValidationError("Full name must contain at least 2 characters.")
        out["email"] = clean(data.get("email"), 120)
        if out["email"] and not EMAIL_RE.match(out["email"]):
            raise ValidationError("Please enter a valid email address.")
        if out["email"] and self.db.one("SELECT id FROM users WHERE LOWER(email)=LOWER(?) AND id<>?",
                                        (out["email"], user_id or -1)):
            raise ValidationError("Another account already uses this email address.")
        if creating:
            out["username"] = clean(data.get("username"), 32)
            if not USERNAME_RE.match(out["username"]):
                raise ValidationError("Username must be 3-32 characters: letters, numbers, dot, dash or underscore.")
            if self.db.one("SELECT id FROM users WHERE LOWER(username) = LOWER(?)", (out["username"],)):
                raise ValidationError("The username '%s' is already taken." % out["username"])
            validate_password(data.get("password", ""))
        if role == "student":
            out["student_number"] = clean(data.get("student_number"), 30)
            out["program"] = clean(data.get("program"), 80)
            if out["student_number"] and self.db.one(
                    "SELECT id FROM users WHERE role='student' AND student_number=? AND id<>?",
                    (out["student_number"], user_id or -1)):
                raise ValidationError("Another student already uses that student number.")
        if role == "instructor":
            out["title"] = clean(data.get("title"), 20) or "Dr."
            out["department"] = clean(data.get("department"), 80)
            out["office"] = clean(data.get("office"), 60)
        return out

    def create(self, actor, role, data):
        require_role(actor, "admin")
        if role not in ("student", "instructor", "admin"):
            raise ValidationError("Unknown role.")
        d = self._validate(data, role, creating=True)
        with self.db.transaction():
            uid = self.db.insert(
                "INSERT INTO users (username, password_hash, role, full_name, email, student_number, program, "
                "is_demo, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (d["username"], PasswordHasher.hash(data["password"]), role, d["full_name"], d["email"],
                 d.get("student_number", ""), d.get("program", ""), 1 if data.get("is_demo") else 0, now_str()))
            if role == "instructor":
                self.db.execute("INSERT INTO instructors (user_id, title, department, office) VALUES (?,?,?,?)",
                                (uid, d["title"], d["department"], d["office"]))
            self.logs.log(actor, "%s_CREATED" % role.upper(), "user", uid, "username=%s" % d["username"])
            self.notify.push(uid, "Welcome to QMS PRO", "Your %s account is ready." % ROLE_LABELS[role], "success")
        return uid

    def bulk_import(self, actor, csv_text, default_course_id=None):
        """Create many student accounts from CSV text.

        Columns: username, full_name, email, student_number, program, password (optional).
        Returns a report with the created accounts (incl. generated passwords) and errors per line.
        """
        require_role(actor, "admin")
        reader = csv.DictReader(io.StringIO(csv_text.lstrip("﻿")))
        if not reader.fieldnames or "username" not in [f.strip().lower() for f in reader.fieldnames]:
            raise ValidationError("The CSV needs a header row with at least: username, full_name.")
        created, errors = [], []
        for line_no, raw in enumerate(reader, start=2):
            row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
            if not any(row.values()):
                continue
            password = row.get("password") or generate_password()
            try:
                uid = self.create(actor, "student", dict(row, password=password))
                if default_course_id:
                    self.db.execute("INSERT OR IGNORE INTO course_enrollments VALUES (?,?,?)",
                                    (default_course_id, uid, now_str()))
                created.append({"line": line_no, "username": row.get("username"), "full_name": row.get("full_name"),
                                "password": password})
            except QMSError as exc:
                errors.append({"line": line_no, "username": row.get("username", ""), "error": str(exc)})
        self.logs.log(actor, "STUDENTS_IMPORTED", "user", None, "%d created, %d errors" % (len(created), len(errors)))
        return {"created": created, "errors": errors}

    def update(self, actor, user_id, data):
        target = self.db.one("SELECT * FROM users WHERE id=?", (user_id,))
        if not target:
            raise QMSError("User not found.")
        if actor["role"] != "admin" and actor["id"] != user_id:
            raise PermissionDenied("You can only edit your own profile.")
        role = target["role"] if actor["role"] == "admin" else "self"
        d = self._validate(data, role, creating=False, user_id=user_id)
        with self.db.transaction():
            self.db.execute("UPDATE users SET full_name=?, email=? WHERE id=?", (d["full_name"], d["email"], user_id))
            if role == "student":
                self.db.execute("UPDATE users SET student_number=?, program=? WHERE id=?",
                                (d["student_number"], d["program"], user_id))
            if role == "instructor":
                self.db.execute("INSERT OR IGNORE INTO instructors (user_id) VALUES (?)", (user_id,))
                self.db.execute("UPDATE instructors SET title=?, department=?, office=? WHERE user_id=?",
                                (d["title"], d["department"], d["office"], user_id))
            self.logs.log(actor, "USER_UPDATED", "user", user_id, "Profile information updated")

    def set_active(self, actor, user_id, active):
        require_role(actor, "admin")
        target = self.db.one("SELECT * FROM users WHERE id=?", (user_id,))
        if not target:
            raise QMSError("User not found.")
        if target["id"] == actor["id"]:
            raise ValidationError("You cannot deactivate your own account.")
        self.db.execute("UPDATE users SET is_active=? WHERE id=?", (1 if active else 0, user_id))
        if not active:
            self.db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        self.logs.log(actor, "ACCOUNT_ACTIVATED" if active else "ACCOUNT_DEACTIVATED", "user", user_id,
                      "username=%s" % target["username"])

    def reset_password(self, actor, user_id, new_password):
        require_role(actor, "admin")
        target = self.db.one("SELECT * FROM users WHERE id=?", (user_id,))
        if not target:
            raise QMSError("User not found.")
        validate_password(new_password)
        self.db.execute("UPDATE users SET password_hash=?, failed_logins=0, locked_until=NULL WHERE id=?",
                        (PasswordHasher.hash(new_password), user_id))
        self.db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        self.logs.log(actor, "PASSWORD_RESET", "user", user_id, "username=%s" % target["username"])
        self.notify.push(user_id, "Password reset", "Your password was reset by the administrator.", "warning")

    def delete(self, actor, user_id):
        require_role(actor, "admin")
        target = self.db.one("SELECT * FROM users WHERE id=?", (user_id,))
        if not target:
            raise QMSError("User not found.")
        if target["id"] == actor["id"] or target["role"] == "admin":
            raise ValidationError("Administrator accounts cannot be deleted.")
        if target["role"] == "student" and self.db.scalar(
                "SELECT COUNT(*) FROM exam_attempts WHERE student_id=?", (user_id,), 0):
            raise ValidationError("This student has examination records. Deactivate the account instead "
                                  "so results and audit history are preserved.")
        if target["role"] == "instructor" and self.db.scalar(
                "SELECT COUNT(*) FROM exams WHERE creator_id=?", (user_id,), 0):
            raise ValidationError("This instructor owns examinations. Deactivate the account instead "
                                  "so examinations and grades are preserved.")
        with self.db.transaction():
            self.db.execute("DELETE FROM users WHERE id=?", (user_id,))
            self.logs.log(actor, "USER_DELETED", "user", user_id,
                          "username=%s role=%s" % (target["username"], target["role"]))

    def set_full_access(self, actor, user_id, flag):
        require_role(actor, "admin")
        target = self.db.one("SELECT role FROM users WHERE id=?", (user_id,))
        if not target or target["role"] != "instructor":
            raise QMSError("Instructor not found.")
        self.db.execute("INSERT OR IGNORE INTO instructors (user_id) VALUES (?)", (user_id,))
        self.db.execute("UPDATE instructors SET full_access=? WHERE user_id=?", (1 if flag else 0, user_id))
        self.logs.log(actor, "PERMISSION_CHANGED", "user", user_id,
                      "Broader exam access %s" % ("granted" if flag else "revoked"))


class CourseService:
    def __init__(self, db, logs, notify, access):
        self.db = db
        self.logs = logs
        self.notify = notify
        self.access = access

    BASE = ("SELECT c.*, "
            "(SELECT COUNT(*) FROM course_enrollments e WHERE e.course_id=c.id) AS student_count, "
            "(SELECT COUNT(*) FROM course_instructors i WHERE i.course_id=c.id) AS instructor_count, "
            "(SELECT COUNT(*) FROM exams x WHERE x.course_id=c.id) AS exam_count FROM courses c WHERE 1=1")

    def _names(self, course_id):
        return ", ".join(r["full_name"] for r in self.db.query(
            "SELECT u.full_name FROM course_instructors ci JOIN users u ON u.id=ci.instructor_id "
            "WHERE ci.course_id=? ORDER BY u.full_name", (course_id,)))

    def list(self, actor, search="", include_inactive=True):
        sql, params = self.BASE, []
        if actor["role"] == "instructor":
            sql += " AND c.id IN (SELECT course_id FROM course_instructors WHERE instructor_id=?)"
            params.append(actor["id"])
        elif actor["role"] == "student":
            sql += " AND c.is_active=1 AND c.id IN (SELECT course_id FROM course_enrollments WHERE student_id=?)"
            params.append(actor["id"])
        elif actor["role"] != "admin":
            raise PermissionDenied("Not allowed.")
        if search:
            sql += " AND (c.code LIKE ? OR c.name LIKE ? OR c.department LIKE ?)"
            params += ["%" + search + "%"] * 3
        if not include_inactive:
            sql += " AND c.is_active=1"
        rows = self.db.query(sql + " ORDER BY c.code", params)
        for r in rows:
            r["instructors"] = self._names(r["id"])
        return rows

    def get(self, actor, course_id):
        c = self.db.one(self.BASE + " AND c.id=?", (course_id,))
        if not c:
            raise QMSError("Course not found.")
        if actor["role"] == "instructor" and not self.access.can_teach(actor, course_id):
            raise PermissionDenied("You are not assigned to this course.")
        if actor["role"] == "student" and not self.access.is_enrolled(actor["id"], course_id):
            raise PermissionDenied("You are not enrolled in this course.")
        c["instructors"] = self._names(course_id)
        return c

    def _validate(self, data, course_id=None):
        out = {"code": clean(data.get("code"), 20).upper(), "name": clean(data.get("name"), 120),
               "description": clean(data.get("description"), 2000), "department": clean(data.get("department"), 120),
               "semester": clean(data.get("semester"), 40)}
        if not re.match(r"^[A-Z0-9][A-Z0-9_-]{1,19}$", out["code"]):
            raise ValidationError("Course code must be 2-20 letters, numbers, dash or underscore (e.g. CET111).")
        if len(out["name"]) < 3:
            raise ValidationError("Course name must contain at least 3 characters.")
        if self.db.one("SELECT id FROM courses WHERE code=? AND id<>?", (out["code"], course_id or -1)):
            raise ValidationError("The course code %s already exists." % out["code"])
        return out

    def create(self, actor, data):
        require_role(actor, "admin")
        d = self._validate(data)
        cid = self.db.insert("INSERT INTO courses (code, name, description, department, semester, is_demo, "
                             "created_at) VALUES (?,?,?,?,?,?,?)",
                             (d["code"], d["name"], d["description"], d["department"], d["semester"],
                              1 if data.get("is_demo") else 0, now_str()))
        self.logs.log(actor, "COURSE_CREATED", "course", cid, d["code"])
        return cid

    def update(self, actor, course_id, data):
        require_role(actor, "admin")
        self.get(actor, course_id)
        d = self._validate(data, course_id)
        with self.db.transaction():
            self.db.execute("UPDATE courses SET code=?, name=?, description=?, department=?, semester=? WHERE id=?",
                            (d["code"], d["name"], d["description"], d["department"], d["semester"], course_id))
            self.db.execute("UPDATE exams SET course_code=?, course_name=? WHERE course_id=?",
                            (d["code"], d["name"], course_id))
            self.logs.log(actor, "COURSE_UPDATED", "course", course_id, d["code"])

    def set_active(self, actor, course_id, active):
        require_role(actor, "admin")
        c = self.get(actor, course_id)
        self.db.execute("UPDATE courses SET is_active=? WHERE id=?", (1 if active else 0, course_id))
        self.logs.log(actor, "COURSE_ACTIVATED" if active else "COURSE_DEACTIVATED", "course", course_id, c["code"])

    def delete(self, actor, course_id):
        require_role(actor, "admin")
        c = self.get(actor, course_id)
        if c["exam_count"] or self.db.scalar("SELECT COUNT(*) FROM questions WHERE course_id=?", (course_id,), 0):
            raise ValidationError("This course has examinations or questions. Deactivate it instead.")
        self.db.execute("DELETE FROM courses WHERE id=?", (course_id,))
        self.logs.log(actor, "COURSE_DELETED", "course", course_id, c["code"])

    def instructors(self, actor, course_id):
        self.get(actor, course_id)
        require_role(actor, "admin", "instructor")
        return self.db.query("SELECT u.id, u.username, u.full_name, u.email, i.title FROM course_instructors ci "
                             "JOIN users u ON u.id=ci.instructor_id LEFT JOIN instructors i ON i.user_id=u.id "
                             "WHERE ci.course_id=? ORDER BY u.full_name", (course_id,))

    def set_instructors(self, actor, course_id, instructor_ids):
        require_role(actor, "admin")
        c = self.get(actor, course_id)
        ids = sorted({int(i) for i in instructor_ids})
        for iid in ids:
            if not self.db.one("SELECT id FROM users WHERE id=? AND role='instructor'", (iid,)):
                raise ValidationError("Instructor #%s not found." % iid)
        with self.db.transaction():
            before = {r["instructor_id"] for r in self.db.query(
                "SELECT instructor_id FROM course_instructors WHERE course_id=?", (course_id,))}
            self.db.execute("DELETE FROM course_instructors WHERE course_id=?", (course_id,))
            for iid in ids:
                self.db.execute("INSERT INTO course_instructors (course_id, instructor_id, assigned_at) VALUES (?,?,?)",
                                (course_id, iid, now_str()))
                if iid not in before:
                    self.notify.push(iid, "Course assigned", "You now teach %s %s." % (c["code"], c["name"]), "info")
            self.logs.log(actor, "COURSE_INSTRUCTORS_SET", "course", course_id, "%d instructor(s)" % len(ids))

    def students(self, actor, course_id):
        self.get(actor, course_id)
        require_role(actor, "admin", "instructor")
        return self.db.query("SELECT u.id, u.username, u.full_name, u.email, u.student_number, u.program, "
                             "u.is_active, e.enrolled_at FROM course_enrollments e JOIN users u ON u.id=e.student_id "
                             "WHERE e.course_id=? ORDER BY LOWER(u.full_name)", (course_id,))

    def enroll(self, actor, course_id, student_ids):
        require_role(actor, "admin")
        c = self.get(actor, course_id)
        added = 0
        with self.db.transaction():
            for sid in {int(s) for s in student_ids}:
                if not self.db.one("SELECT id FROM users WHERE id=? AND role='student'", (sid,)):
                    raise ValidationError("Student #%s not found." % sid)
                if not self.db.one("SELECT 1 AS x FROM course_enrollments WHERE course_id=? AND student_id=?",
                                   (course_id, sid)):
                    self.db.execute("INSERT INTO course_enrollments (course_id, student_id, enrolled_at) VALUES (?,?,?)",
                                    (course_id, sid, now_str()))
                    self.notify.push(sid, "Course enrollment", "You were enrolled in %s %s." % (c["code"], c["name"]),
                                     "info")
                    added += 1
            self.logs.log(actor, "STUDENTS_ENROLLED", "course", course_id, "%d added" % added)
        return added

    def enroll_identifiers(self, actor, course_id, text):
        """Enroll students listed by username, email or student number (one per line or comma separated)."""
        require_role(actor, "admin")
        tokens = [t.strip() for t in re.split(r"[\n,;\t]+", text or "") if t.strip()]
        found, missing = [], []
        for t in tokens:
            row = self.db.one("SELECT id FROM users WHERE role='student' AND (LOWER(username)=LOWER(?) OR "
                              "LOWER(email)=LOWER(?) OR student_number=?)", (t, t, t))
            (found if row else missing).append(row["id"] if row else t)
        added = self.enroll(actor, course_id, found) if found else 0
        return {"added": added, "matched": len(found), "missing": missing}

    def unenroll(self, actor, course_id, student_ids):
        require_role(actor, "admin")
        self.get(actor, course_id)
        with self.db.transaction():
            for sid in student_ids:
                self.db.execute("DELETE FROM course_enrollments WHERE course_id=? AND student_id=?", (course_id, sid))
            self.logs.log(actor, "STUDENTS_UNENROLLED", "course", course_id, "%d removed (records kept)"
                          % len(student_ids))


class QuestionService:
    """Question bank with typed questions, options and an instructor-verified answer key."""

    def __init__(self, db, logs, access):
        self.db = db
        self.logs = logs
        self.access = access

    @staticmethod
    def can_edit(actor, question):
        return actor["role"] == "admin" or question.get("creator_id") == actor["id"] or bool(actor.get("full_access"))

    def _visible_clause(self, actor):
        if actor["role"] == "admin":
            return "", []
        courses = sorted(self.access.taught(actor["id"]))
        clause = " AND (q.creator_id = ? OR (q.status <> 'draft' AND (q.course_id IS NULL"
        params = [actor["id"]]
        if courses:
            clause += " OR q.course_id IN (%s)" % ",".join("?" * len(courses))
            params += courses
        return clause + ")))", params

    def options_for(self, question_ids):
        out = {qid: [] for qid in question_ids}
        if not question_ids:
            return out
        ids = list(question_ids)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for o in self.db.query("SELECT * FROM question_options WHERE question_id IN (%s) ORDER BY position, id"
                                   % ",".join("?" * len(chunk)), chunk):
                out[o["question_id"]].append(o)
        return out

    def _decorate(self, rows):
        opts = self.options_for([r["id"] for r in rows])
        for r in rows:
            r["options"] = opts.get(r["id"], [])
            r["accepted_answers"] = jload(r.get("accepted_answers"), [])
            r["review_flags"] = jload(r.get("review_flags"), [])
            r["key_problems"] = self.key_problems(r)
            r["correct_display"] = self.correct_display(r)
        return rows

    def list(self, actor, search="", topic="All", difficulty="All", course_id=None, qtype="All", status="approved",
             batch_id=None):
        require_role(actor, "admin", "instructor")
        sql = ("SELECT q.*, COALESCE(u.full_name, 'Unknown') AS creator_name, c.code AS course_code, "
               "(SELECT COUNT(*) FROM exam_questions eq WHERE eq.question_id = q.id) AS usage_count "
               "FROM questions q LEFT JOIN users u ON u.id = q.creator_id LEFT JOIN courses c ON c.id = q.course_id "
               "WHERE q.status <> 'archived'")
        clause, params = self._visible_clause(actor)
        sql += clause
        if search:
            sql += " AND (q.question_text LIKE ? OR q.topic LIKE ? OR q.section LIKE ?)"
            params += ["%" + search + "%"] * 3
        if topic and topic != "All":
            sql += " AND q.topic = ?"
            params.append(topic)
        if difficulty and difficulty != "All":
            sql += " AND q.difficulty = ?"
            params.append(difficulty)
        if qtype and qtype != "All":
            sql += " AND q.question_type = ?"
            params.append(qtype)
        if status and status != "All":
            sql += " AND q.status = ?"
            params.append(status)
        if course_id == "shared":
            sql += " AND q.course_id IS NULL"
        elif course_id:
            sql += " AND (q.course_id = ? OR q.course_id IS NULL)"
            params.append(course_id)
        if batch_id:
            sql += " AND q.import_batch_id = ?"
            params.append(batch_id)
        sql += " ORDER BY q.import_batch_id, q.position, q.id" if batch_id else " ORDER BY q.id"
        return self._decorate(self.db.query(sql, params))

    def get(self, actor, question_id):
        require_role(actor, "admin", "instructor")
        clause, params = self._visible_clause(actor)
        rows = self.db.query("SELECT q.*, c.code AS course_code FROM questions q LEFT JOIN courses c ON "
                             "c.id=q.course_id WHERE q.id=?" + clause, [question_id] + params)
        if not rows:
            raise QMSError("Question not found.")
        return self._decorate(rows)[0]

    def topics(self, actor, course_id=None):
        rows = self.list(actor, course_id=course_id, status="All")
        return sorted({r["topic"] for r in rows if r["topic"]})

    @staticmethod
    def key_problems(q):
        """Why a question cannot be auto-graded yet (empty list = answer key complete)."""
        qtype = q.get("question_type") or q.get("type")
        options = q.get("options") or []
        correct = [o for o in options if o.get("is_correct")]
        problems = []
        if qtype in ("mcq", "mcq_multi", "tf"):
            if len(options) < 2:
                problems.append("At least two answer options are required.")
            if not correct:
                problems.append("Correct answer not configured.")
            elif qtype in ("mcq", "tf") and len(correct) != 1:
                problems.append("Exactly one correct answer must be selected for this question type.")
            if qtype == "tf" and len(options) != 2:
                problems.append("True/False questions need exactly two options.")
        elif qtype == "short":
            if not [a for a in (q.get("accepted_answers") or []) if str(a).strip()]:
                problems.append("Correct answer not configured.")
        return problems

    @staticmethod
    def correct_display(q):
        qtype = q.get("question_type")
        if qtype == "essay":
            return "Manual grading"
        if qtype == "short":
            acc = q.get("accepted_answers") or []
            return " | ".join(acc) if acc else "-"
        letters = [chr(65 + i) for i, o in enumerate(q.get("options") or []) if o.get("is_correct")]
        return ", ".join(letters) if letters else "-"

    @staticmethod
    def validate(data):
        qtype = clean(data.get("question_type") or "mcq")
        if qtype not in QUESTION_TYPES:
            raise ValidationError("Unknown question type.")
        out = {"question_type": qtype, "question_text": clean(data.get("question_text"), 4000)}
        if len(out["question_text"]) < 2:
            raise ValidationError("Question text cannot be empty.")
        options = []
        if qtype in ("mcq", "mcq_multi", "tf"):
            for o in data.get("options") or []:
                text = clean(o.get("text") if isinstance(o, dict) else o, 1000)
                if text:
                    options.append({"text": text, "is_correct": bool(o.get("is_correct")) if isinstance(o, dict)
                                    else False, "id": o.get("id") if isinstance(o, dict) else None})
            if len({o["text"].casefold() for o in options}) != len(options):
                raise ValidationError("Answer options must be different from each other.")
            if len(options) > 10:
                raise ValidationError("A question can have at most 10 options.")
        out["options"] = options
        out["topic"] = clean(data.get("topic"), 80) or "General"
        out["section"] = clean(data.get("section"), 120)
        out["difficulty"] = clean(data.get("difficulty")) or "Medium"
        if out["difficulty"] not in DIFFICULTIES:
            raise ValidationError("Difficulty must be Easy, Medium or Hard.")
        out["marks"] = to_float(data.get("marks", 1), "Marks", 0, 1000, lo_exclusive=True)
        out["explanation"] = clean(data.get("explanation"), 4000)
        out["model_answer"] = clean(data.get("model_answer"), 8000)
        out["rubric"] = clean(data.get("rubric"), 8000)
        accepted = data.get("accepted_answers") or []
        if isinstance(accepted, str):
            accepted = [a for a in re.split(r"\s*\|\s*|\n", accepted)]
        out["accepted_answers"] = [clean(a, 300) for a in accepted if clean(a)]
        out["grading_rule"] = data.get("grading_rule") if data.get("grading_rule") in ("exact", "numeric") else "exact"
        out["tolerance"] = to_float(data.get("tolerance") or 0, "Tolerance", 0, 1e9)
        if qtype == "short" and out["grading_rule"] == "numeric":
            for a in out["accepted_answers"]:
                if to_number(a) is None:
                    raise ValidationError("Numeric rule: every accepted answer must be a number.")
        out["partial_credit"] = 1 if (qtype == "mcq_multi" and data.get("partial_credit")) else 0
        return out

    def save(self, actor, question_id, data, course_id=None, verify=False):
        """Create (question_id=None) or update a question.

        verify=True means the instructor explicitly confirms the answer key: it is
        refused while the key is incomplete. Any other save leaves the question as a
        draft that cannot enter automatic grading.
        """
        require_role(actor, "admin", "instructor")
        q = self.validate(data)
        problems = self.key_problems(dict(q, options=q["options"]))
        if verify and problems:
            raise ValidationError(problems[0])
        with self.db.transaction():
            if question_id is None:
                if course_id is None and actor["role"] != "admin":
                    raise PermissionDenied("Choose one of your courses for this question.")
                if course_id is not None:
                    self.access.require_teach(actor, course_id)
                question_id = self.db.insert(
                    "INSERT INTO questions (course_id, question_type, question_text, topic, section, difficulty, marks, "
                    "explanation, model_answer, rubric, accepted_answers, grading_rule, tolerance, partial_credit, "
                    "status, key_verified, source, creator_id, created_at) VALUES "
                    "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'draft',0,'manual',?,?)",
                    (course_id, q["question_type"], q["question_text"], q["topic"], q["section"], q["difficulty"],
                     q["marks"], q["explanation"], q["model_answer"], q["rubric"], json.dumps(q["accepted_answers"],
                                                                                              ensure_ascii=False),
                     q["grading_rule"], q["tolerance"], q["partial_credit"], actor["id"], now_str()))
                self.logs.log(actor, "QUESTION_CREATED", "question", question_id, q["question_text"][:80])
            else:
                existing = self.get(actor, question_id)
                if not self.can_edit(actor, existing):
                    raise PermissionDenied("You can only edit questions you created.")
                if self.db.scalar("SELECT COUNT(*) FROM exam_answers WHERE question_id=?", (question_id,), 0) and \
                        self._key_changed(existing, q):
                    raise ValidationError("Students have already answered this question in an examination. Its "
                                          "type, options and answer key are locked - create a new question instead.")
                self.db.execute(
                    "UPDATE questions SET question_type=?, question_text=?, topic=?, section=?, difficulty=?, marks=?, "
                    "explanation=?, model_answer=?, rubric=?, accepted_answers=?, grading_rule=?, tolerance=?, "
                    "partial_credit=?, status='draft', key_verified=0, updated_at=? WHERE id=?",
                    (q["question_type"], q["question_text"], q["topic"], q["section"], q["difficulty"], q["marks"],
                     q["explanation"], q["model_answer"], q["rubric"], json.dumps(q["accepted_answers"],
                                                                                  ensure_ascii=False),
                     q["grading_rule"], q["tolerance"], q["partial_credit"], now_str(), question_id))
                self.logs.log(actor, "QUESTION_MODIFIED", "question", question_id, q["question_text"][:80])
            self._save_options(question_id, q["options"])
            if verify:
                self.db.execute("UPDATE questions SET status='approved', key_verified=1, verified_by=?, verified_at=? "
                                "WHERE id=?", (actor["id"], now_str(), question_id))
                self.logs.log(actor, "ANSWER_KEY_VERIFIED", "question", question_id,
                              "type=%s key=%s" % (q["question_type"], self.correct_display(
                                  dict(q, options=q["options"]))))
        return question_id

    @staticmethod
    def _key_changed(existing, q):
        old = [(o["option_text"], bool(o["is_correct"])) for o in existing["options"]]
        new = [(o["text"], bool(o["is_correct"])) for o in q["options"]]
        return (existing["question_type"] != q["question_type"] or old != new or
                existing["accepted_answers"] != q["accepted_answers"] or
                existing["grading_rule"] != q["grading_rule"])

    def _save_options(self, question_id, options):
        """Keep option ids stable where possible (forms store option ids)."""
        current = self.db.query("SELECT id FROM question_options WHERE question_id=? ORDER BY position, id",
                                (question_id,))
        current_ids = [r["id"] for r in current]
        keep = []
        for pos, o in enumerate(options):
            oid = o.get("id") if o.get("id") in current_ids else None
            if oid is None and pos < len(current_ids) and current_ids[pos] not in keep and \
                    not any(x.get("id") == current_ids[pos] for x in options):
                oid = current_ids[pos]
            if oid:
                self.db.execute("UPDATE question_options SET position=?, option_text=?, is_correct=? WHERE id=?",
                                (pos, o["text"], 1 if o["is_correct"] else 0, oid))
                keep.append(oid)
            else:
                keep.append(self.db.insert("INSERT INTO question_options (question_id, position, option_text, "
                                           "is_correct) VALUES (?,?,?,?)",
                                           (question_id, pos, o["text"], 1 if o["is_correct"] else 0)))
        for oid in current_ids:
            if oid not in keep:
                self.db.execute("DELETE FROM question_options WHERE id=?", (oid,))

    def verify(self, actor, question_id):
        q = self.get(actor, question_id)
        if not self.can_edit(actor, q):
            raise PermissionDenied("You can only verify questions you created.")
        problems = self.key_problems(q)
        if problems:
            raise ValidationError(problems[0])
        self.db.execute("UPDATE questions SET status='approved', key_verified=1, verified_by=?, verified_at=? "
                        "WHERE id=?", (actor["id"], now_str(), question_id))
        self.logs.log(actor, "ANSWER_KEY_VERIFIED", "question", question_id, self.correct_display(q))

    def delete(self, actor, question_id):
        existing = self.get(actor, question_id)
        if not self.can_edit(actor, existing):
            raise PermissionDenied("You can only delete questions you created.")
        used = self.db.query("SELECT e.title FROM exam_questions eq JOIN exams e ON e.id = eq.exam_id "
                             "WHERE eq.question_id = ?", (question_id,))
        used += self.db.query("SELECT e.title FROM exam_form_questions fq JOIN exam_forms f ON f.id=fq.form_id "
                              "JOIN exams e ON e.id=f.exam_id WHERE fq.question_id=?", (question_id,))
        if used:
            raise ValidationError("This question is used in: %s.\nRemove it from those examinations first."
                                  % ", ".join(sorted({u["title"] for u in used})[:5]))
        if self.db.scalar("SELECT COUNT(*) FROM exam_answers WHERE question_id=?", (question_id,), 0):
            self.db.execute("UPDATE questions SET status='archived' WHERE id=?", (question_id,))
        else:
            self.db.execute("DELETE FROM questions WHERE id=?", (question_id,))
        self.logs.log(actor, "QUESTION_DELETED", "question", question_id, existing["question_text"][:80])

    def move(self, actor, question_id, delta):
        """Reorder questions inside an import batch."""
        q = self.get(actor, question_id)
        if not q.get("import_batch_id"):
            return
        rows = self.db.query("SELECT id FROM questions WHERE import_batch_id=? AND status<>'archived' "
                             "ORDER BY position, id", (q["import_batch_id"],))
        ids = [r["id"] for r in rows]
        i = ids.index(question_id)
        j = i + int(delta)
        if 0 <= j < len(ids):
            ids[i], ids[j] = ids[j], ids[i]
            with self.db.transaction():
                for pos, qid in enumerate(ids):
                    self.db.execute("UPDATE questions SET position=? WHERE id=?", (pos, qid))

    def usable(self, q):
        """True when a question may enter an examination pool / automatic grading."""
        return q["status"] == "approved" and (q["question_type"] == "essay" or (q["key_verified"] and
                                                                              not self.key_problems(q)))


class ExamService:
    FIELDS = ("title", "course_name", "course_code", "description", "instructions", "category",
              "duration_minutes", "total_marks", "pass_percentage", "max_attempts", "start_at", "end_at",
              "randomize_questions", "randomize_options", "show_results", "allow_review", "show_correct_answers",
              "show_question_feedback", "answer_key_release", "focus_monitoring", "auto_submit", "assign_all")
    FLAGS = ("randomize_questions", "randomize_options", "show_results", "allow_review", "show_correct_answers",
             "show_question_feedback", "focus_monitoring", "auto_submit", "assign_all")
    LOCKED_AFTER_ATTEMPTS = ("total_marks", "pass_percentage", "randomize_questions", "randomize_options")
    KEY_RELEASE = ("immediate", "after_close", "manual")

    def __init__(self, db, logs, notify, access, questions):
        self.db = db
        self.logs = logs
        self.notify = notify
        self.access = access
        self.questions = questions
        self.attempts = None  # wired by Services
        self.forms = None

    # -- status ------------------------------------------------------------------------
    @staticmethod
    def effective_status(exam, now=None):
        """draft / closed / archived are stored; published becomes scheduled / active / published / closed."""
        status = exam["status"]
        if status != "published":
            return status
        now = now or now_dt()
        start, end = parse_ts(exam.get("start_at")), parse_ts(exam.get("end_at"))
        if start and now < start:
            return "scheduled"
        if end and now >= end:
            return "closed"
        return "active" if end else "published"

    @classmethod
    def is_open(cls, exam):
        return cls.effective_status(exam) in ("published", "active")

    def can_manage(self, actor, exam):
        return Access.can_manage_exam(actor, exam)

    def _load(self, actor, exam_id):
        require_role(actor, "admin", "instructor")
        exam = self.db.one("SELECT * FROM exams WHERE id=?", (exam_id,))
        if not exam:
            raise QMSError("Examination not found.")
        if not self.can_manage(actor, exam):
            raise PermissionDenied("You can only manage your own examinations.")
        return exam

    def attempt_count(self, exam_id):
        return self.db.scalar("SELECT COUNT(*) FROM exam_attempts WHERE exam_id=?", (exam_id,), 0)

    def eligible_students(self, exam):
        """Active students enrolled in the exam's course (and assigned, when not open to all)."""
        sql = ("SELECT u.id, u.full_name, u.username, u.student_number FROM users u JOIN course_enrollments ce "
               "ON ce.student_id=u.id WHERE ce.course_id=? AND u.role='student' AND u.is_active=1")
        params = [exam["course_id"]]
        if not exam["assign_all"]:
            sql += " AND u.id IN (SELECT student_id FROM exam_assignments WHERE exam_id=?)"
            params.append(exam["id"])
        return self.db.query(sql + " ORDER BY LOWER(u.full_name)", params)

    # -- queries -----------------------------------------------------------------------
    def list(self, actor, search="", status="All", creator_id=None, course_id=None):
        require_role(actor, "admin", "instructor")
        sql = ("SELECT e.*, u.full_name AS creator_name, "
               "(SELECT COUNT(*) FROM exam_questions q WHERE q.exam_id = e.id) AS question_count, "
               "(SELECT COALESCE(SUM(q.marks),0) FROM exam_questions q WHERE q.exam_id = e.id) AS question_marks, "
               "(SELECT COUNT(*) FROM exam_forms f WHERE f.exam_id = e.id) AS form_total, "
               "(SELECT COUNT(*) FROM exam_attempts a WHERE a.exam_id = e.id) AS attempt_count, "
               "(SELECT COUNT(*) FROM exam_attempts a WHERE a.exam_id = e.id AND a.status='in_progress') "
               "AS in_progress_count, "
               "(SELECT COUNT(*) FROM results r WHERE r.exam_id = e.id) AS submission_count, "
               "(SELECT COUNT(*) FROM results r WHERE r.exam_id = e.id AND r.grading_status='pending_manual') "
               "AS pending_manual_count, "
               "(SELECT AVG(r.percentage) FROM results r WHERE r.exam_id = e.id) AS avg_pct "
               "FROM exams e JOIN users u ON u.id = e.creator_id WHERE 1=1")
        params = []
        if actor["role"] == "instructor" and not actor.get("full_access"):
            sql += " AND e.creator_id = ?"
            params.append(actor["id"])
        if creator_id:
            sql += " AND e.creator_id = ?"
            params.append(creator_id)
        if course_id:
            sql += " AND e.course_id = ?"
            params.append(course_id)
        if search:
            sql += " AND (e.title LIKE ? OR e.course_name LIKE ? OR e.course_code LIKE ? OR u.full_name LIKE ?)"
            params += ["%" + search + "%"] * 4
        rows = self.db.query(sql + " ORDER BY e.id DESC", params)
        now = now_dt()
        for r in rows:
            r["eff_status"] = self.effective_status(r, now)
        if status and status != "All":
            rows = [r for r in rows if STATUS_LABELS[r["eff_status"]] == status]
        return rows

    def get(self, actor, exam_id):
        exam = self._load(actor, exam_id)
        exam["eff_status"] = self.effective_status(exam)
        exam["attempt_count"] = self.attempt_count(exam_id)
        exam["form_balance"] = jload(exam.get("form_balance"), {})
        return exam

    def questions_for(self, actor, exam_id):
        self._load(actor, exam_id)
        rows = self.db.query("SELECT q.*, eq.marks AS link_marks, eq.position AS link_position FROM exam_questions eq "
                             "JOIN questions q ON q.id = eq.question_id WHERE eq.exam_id = ? ORDER BY eq.position, eq.id",
                             (exam_id,))
        return self.questions._decorate(rows)

    questions_of = questions_for

    def check_publish(self, actor, exam_id):
        self._load(actor, exam_id)
        return self.publish_problems(exam_id)

    def assignments(self, actor, exam_id):
        self._load(actor, exam_id)
        return [r["student_id"] for r in self.db.query("SELECT student_id FROM exam_assignments WHERE exam_id=?",
                                                       (exam_id,))]

    # -- validation ----------------------------------------------------------------------
    def validate(self, data):
        out = {"title": clean(data.get("title"), 120)}
        if len(out["title"]) < 3:
            raise ValidationError("Examination title must contain at least 3 characters.")
        out["description"] = clean(data.get("description"), 2000)
        out["instructions"] = clean(data.get("instructions"), 4000)
        out["category"] = clean(data.get("category")) or "Quiz"
        if out["category"] not in CATEGORIES:
            raise ValidationError("Unknown examination category.")
        out["duration_minutes"] = to_int(data.get("duration_minutes"), "Duration (minutes)", 1, 600)
        out["total_marks"] = to_float(data.get("total_marks"), "Total marks", 0, 10000, lo_exclusive=True)
        out["pass_percentage"] = to_float(data.get("pass_percentage"), "Passing percentage", 0, 100)
        out["max_attempts"] = to_int(data.get("max_attempts"), "Maximum attempts", 1, 50)
        for key, label in (("start_at", "Start date/time"), ("end_at", "End date/time")):
            raw = clean(data.get(key))
            if raw:
                dt = parse_ts(raw)
                if not dt:
                    raise ValidationError("%s must use the format YYYY-MM-DD HH:MM." % label)
                out[key] = to_str(dt)
            else:
                out[key] = None
        if out["start_at"] and out["end_at"] and parse_ts(out["end_at"]) <= parse_ts(out["start_at"]):
            raise ValidationError("The end date/time must be after the start date/time.")
        for flag in self.FLAGS:
            out[flag] = 1 if data.get(flag, 1 if flag != "assign_all" else 1) in (True, 1, "1", "true", "True") else 0
        out["answer_key_release"] = data.get("answer_key_release") or "immediate"
        if out["answer_key_release"] not in self.KEY_RELEASE:
            raise ValidationError("Unknown answer key release option.")
        course_id = data.get("course_id")
        if course_id in (None, ""):
            raise ValidationError("Choose the course this examination belongs to.")
        course = self.db.one("SELECT * FROM courses WHERE id=?", (int(course_id),))
        if not course:
            raise ValidationError("Course not found.")
        out["course_id"] = course["id"]
        out["course_code"], out["course_name"] = course["code"], course["name"]
        return out

    def publish_problems(self, exam_id, exam=None):
        exam = exam or self.db.one("SELECT * FROM exams WHERE id=?", (exam_id,))
        if not exam:
            return ["Examination not found."]
        problems = []
        course = self.db.one("SELECT * FROM courses WHERE id=?", (exam["course_id"],)) if exam["course_id"] else None
        if not course:
            problems.append("The examination is not linked to a course.")
        elif not course["is_active"]:
            problems.append("The course %s is inactive." % course["code"])
        pool = self.questions._decorate(self.db.query(
            "SELECT q.*, eq.position AS link_position FROM exam_questions eq JOIN questions q ON q.id=eq.question_id "
            "WHERE eq.exam_id=? ORDER BY eq.position", (exam_id,)))
        if not pool:
            problems.append("Add at least one approved question.")
        for i, q in enumerate(pool, 1):
            if q["question_type"] in OBJECTIVE_TYPES and (not q["key_verified"] or q["key_problems"]):
                problems.append("Question %d (#%d): Correct answer not configured or not verified." % (i, q["id"]))
            elif q["status"] != "approved":
                problems.append("Question %d (#%d) has not been approved." % (i, q["id"]))
        end = parse_ts(exam.get("end_at"))
        if end and end <= now_dt():
            problems.append("The end date/time is in the past.")
        if exam["course_id"] and not self.eligible_students(exam):
            problems.append("No active enrolled students can take this examination (check enrollment / assignment).")
        if exam["form_mode"] != "none":
            form_problems = self.forms.check(exam_id)
            problems += form_problems
            if not form_problems and not exam["forms_approved"]:
                problems.append("Preview and approve the generated examination forms first.")
        return problems

    # -- mutations -----------------------------------------------------------------------
    def save(self, actor, exam_id, data, question_links, assign_all, student_ids):
        """Create (exam_id=None) or update an examination with its question pool and student subset."""
        require_role(actor, "admin", "instructor")
        d = self.validate(dict(data, assign_all=assign_all))
        self.access.require_teach(actor, d["course_id"]) if actor["role"] == "instructor" else None
        links, seen = [], set()
        for qid, marks in question_links:
            qid = int(qid)
            if qid in seen:
                continue
            seen.add(qid)
            q = self.db.one("SELECT * FROM questions WHERE id=?", (qid,))
            if not q:
                raise ValidationError("Question #%s no longer exists." % qid)
            if q["course_id"] not in (None, d["course_id"]):
                raise PermissionDenied("Question #%s belongs to another course." % qid)
            q = self.questions._decorate([q])[0]
            if not self.questions.usable(q):
                raise ValidationError("Question #%s is not approved or its answer key is not verified." % qid)
            links.append((qid, to_float(marks, "Question marks", 0, 1000, lo_exclusive=True)))
        student_ids = sorted({int(s) for s in student_ids}) if not assign_all else []
        for sid in student_ids:
            if not self.access.is_enrolled(sid, d["course_id"]):
                raise ValidationError("Student #%s is not enrolled in this course." % sid)
        with self.db.transaction():
            fields = list(self.FIELDS) + ["course_id"]
            if exam_id is None:
                exam_id = self.db.insert(
                    "INSERT INTO exams (%s, creator_id, status, created_at) VALUES (%s, ?, 'draft', ?)"
                    % (", ".join(fields), ", ".join("?" * len(fields))),
                    [d[f] for f in fields] + [actor["id"], now_str()])
                self._replace_questions(exam_id, links)
                self.logs.log(actor, "EXAM_CREATED", "exam", exam_id, d["title"])
            else:
                exam = self._load(actor, exam_id)
                if exam["status"] == "archived":
                    raise ValidationError("Archived examinations cannot be edited.")
                attempts = self.attempt_count(exam_id)
                if attempts:
                    if d["course_id"] != exam["course_id"]:
                        raise ValidationError("The course cannot change after students have started attempts.")
                    for key in self.LOCKED_AFTER_ATTEMPTS:
                        if float(d[key]) != float(exam[key]):
                            raise ValidationError(
                                "Students have already attempted this examination, so total marks, passing "
                                "percentage and randomization cannot change.")
                    current = [(q["question_id"], float(q["marks"])) for q in self.db.query(
                        "SELECT question_id, marks FROM exam_questions WHERE exam_id=? ORDER BY position, id",
                        (exam_id,))]
                    if current != [(q, float(m)) for q, m in links]:
                        raise ValidationError("Questions cannot be changed after students have started attempts.")
                self.db.execute("UPDATE exams SET %s, updated_at=? WHERE id=?" % ", ".join(f + "=?" for f in fields),
                                [d[f] for f in fields] + [now_str(), exam_id])
                if not attempts:
                    old = [(q["question_id"], float(q["marks"])) for q in self.db.query(
                        "SELECT question_id, marks FROM exam_questions WHERE exam_id=? ORDER BY position, id",
                        (exam_id,))]
                    if old != [(q, float(m)) for q, m in links]:
                        self._replace_questions(exam_id, links)
                        if exam["form_mode"] != "none":  # the pool changed: forms must be regenerated
                            self.db.execute("DELETE FROM exam_forms WHERE exam_id=?", (exam_id,))
                            self.db.execute("UPDATE exams SET forms_approved=0 WHERE id=?", (exam_id,))
                self.logs.log(actor, "EXAM_UPDATED", "exam", exam_id, d["title"])
            self.db.execute("DELETE FROM exam_assignments WHERE exam_id=?", (exam_id,))
            for sid in student_ids:
                self.db.execute("INSERT INTO exam_assignments (exam_id, student_id) VALUES (?,?)", (exam_id, sid))
        return exam_id

    def _replace_questions(self, exam_id, links):
        self.db.execute("DELETE FROM exam_questions WHERE exam_id=?", (exam_id,))
        for pos, (qid, marks) in enumerate(links):
            self.db.execute("INSERT INTO exam_questions (exam_id, question_id, position, marks) VALUES (?,?,?,?)",
                            (exam_id, qid, pos, marks))

    def publish(self, actor, exam_id, schedule=False):
        exam = self._load(actor, exam_id)
        if exam["status"] == "archived":
            raise ValidationError("Archived examinations cannot be published.")
        problems = self.publish_problems(exam_id, exam)
        if problems:
            raise ValidationError("The examination cannot be published yet:\n- " + "\n- ".join(problems))
        start = parse_ts(exam["start_at"])
        if schedule and (not start or start <= now_dt()):
            raise ValidationError("To schedule, set a start date/time in the future (Step 2).")
        with self.db.transaction():
            self.db.execute("UPDATE exams SET status='published', published_at=?, updated_at=? WHERE id=?",
                            (now_str(), now_str(), exam_id))
            assigned = self.forms.auto_assign(exam_id, actor) if exam["form_mode"] != "none" else 0
            self.logs.log(actor, "EXAM_SCHEDULED" if schedule else "EXAM_PUBLISHED", "exam", exam_id,
                          "%s (%d form assignment(s))" % (exam["title"], assigned))
            when = (" It opens on %s." % fmt_ts(exam["start_at"])) if start and start > now_dt() else ""
            for s in self.eligible_students(exam):
                self.notify.push(s["id"], "New examination: %s" % exam["title"],
                                 "%s %s is now listed in Available Examinations.%s"
                                 % (exam["course_code"], exam["course_name"], when), "info")

    def open_now(self, actor, exam_id):
        exam = self._load(actor, exam_id)
        end = parse_ts(exam["end_at"])
        if end and end <= now_dt():
            raise ValidationError("The end date/time has passed. Edit the examination to extend it first.")
        if exam["status"] != "published":
            self.publish(actor, exam_id)
        start = parse_ts(exam["start_at"])
        with self.db.transaction():
            self.db.execute("UPDATE exams SET status='published', start_at=?, updated_at=? WHERE id=?",
                            (now_str() if start and start > now_dt() else exam["start_at"], now_str(), exam_id))
            self.logs.log(actor, "EXAM_OPENED", "exam", exam_id, exam["title"])

    def close(self, actor, exam_id):
        exam = self._load(actor, exam_id)
        if exam["status"] in ("draft", "archived"):
            raise ValidationError("Only published examinations can be closed.")
        with self.db.transaction():
            self.db.execute("UPDATE exams SET status='closed', updated_at=? WHERE id=?", (now_str(), exam_id))
            finalized = self.attempts.finalize_for_exam(exam_id)
            self.logs.log(actor, "EXAM_CLOSED", "exam", exam_id,
                          "%s (%d running attempt(s) submitted)" % (exam["title"], finalized))
        return finalized

    def archive(self, actor, exam_id):
        exam = self._load(actor, exam_id)
        if exam["status"] == "archived":
            raise ValidationError("This examination is already archived.")
        with self.db.transaction():
            self.db.execute("UPDATE exams SET status='archived', updated_at=? WHERE id=?", (now_str(), exam_id))
            self.attempts.finalize_for_exam(exam_id)
            self.logs.log(actor, "EXAM_ARCHIVED", "exam", exam_id, exam["title"])

    def duplicate(self, actor, exam_id):
        exam = self._load(actor, exam_id)
        if actor["role"] == "instructor":
            self.access.require_teach(actor, exam["course_id"])
        with self.db.transaction():
            fields = list(self.FIELDS) + ["course_id"]
            values = [exam[f] for f in fields]
            values[0] = (exam["title"] + " (Copy)")[:120]
            values[fields.index("start_at")] = values[fields.index("end_at")] = None
            new_id = self.db.insert(
                "INSERT INTO exams (%s, creator_id, status, created_at) VALUES (%s, ?, 'draft', ?)"
                % (", ".join(fields), ", ".join("?" * len(fields))), values + [actor["id"], now_str()])
            for row in self.db.query("SELECT question_id, position, marks FROM exam_questions WHERE exam_id=?",
                                     (exam_id,)):
                self.db.execute("INSERT INTO exam_questions (exam_id, question_id, position, marks) VALUES (?,?,?,?)",
                                (new_id, row["question_id"], row["position"], row["marks"]))
            for row in self.db.query("SELECT student_id FROM exam_assignments WHERE exam_id=?", (exam_id,)):
                self.db.execute("INSERT INTO exam_assignments (exam_id, student_id) VALUES (?,?)",
                                (new_id, row["student_id"]))
            self.logs.log(actor, "EXAM_DUPLICATED", "exam", new_id, "Copy of #%s %s" % (exam_id, exam["title"]))
        return new_id

    def delete(self, actor, exam_id):
        exam = self._load(actor, exam_id)
        if self.attempt_count(exam_id):
            raise ValidationError("Students have attempted this examination. Close or archive it instead; "
                                  "deleting would destroy results.")
        with self.db.transaction():
            self.db.execute("DELETE FROM exams WHERE id=?", (exam_id,))
            self.logs.log(actor, "EXAM_DELETED", "exam", exam_id, exam["title"])

    def release_results(self, actor, exam_id):
        exam = self._load(actor, exam_id)
        with self.db.transaction():
            rows = self.db.query("SELECT id, student_id FROM results WHERE exam_id=? AND released=0", (exam_id,))
            self.db.execute("UPDATE results SET released=1 WHERE exam_id=?", (exam_id,))
            for r in rows:
                self.notify.push(r["student_id"], "Result released", "Your result for %s is now available."
                                 % exam["title"], "success")
            self.logs.log(actor, "RESULTS_RELEASED", "exam", exam_id, "%d result(s)" % len(rows))
        return len(rows)

    def release_answer_key(self, actor, exam_id):
        exam = self._load(actor, exam_id)
        self.db.execute("UPDATE exams SET answer_key_released=1 WHERE id=?", (exam_id,))
        self.logs.log(actor, "ANSWER_KEY_RELEASED", "exam", exam_id, exam["title"])

    def monitor(self, actor, exam_id):
        """Live view of running attempts (staff)."""
        self._load(actor, exam_id)
        rows = self.db.query(
            "SELECT a.*, u.full_name AS student_name, u.student_number, "
            "(SELECT COUNT(*) FROM exam_answers x WHERE x.attempt_id=a.id AND x.answer IS NOT NULL) AS answered, "
            "(SELECT COUNT(*) FROM exam_answers x WHERE x.attempt_id=a.id) AS total "
            "FROM exam_attempts a JOIN users u ON u.id=a.student_id WHERE a.exam_id=? ORDER BY a.status, a.started_at",
            (exam_id,))
        for r in rows:
            r["remaining"] = self.attempts.remaining_seconds(r) if r["status"] == "in_progress" else 0
        return rows

    def statistics(self, actor, exam_id):
        exam = self.get(actor, exam_id)
        agg = self.db.one(
            "SELECT COUNT(*) AS submissions, AVG(percentage) AS avg_pct, MAX(percentage) AS max_pct, "
            "MIN(percentage) AS min_pct, SUM(passed) AS passed, AVG(final_score) AS avg_score "
            "FROM results WHERE exam_id=?", (exam_id,))
        att = self.db.one(
            "SELECT COUNT(*) AS attempts, SUM(CASE WHEN status='in_progress' THEN 1 ELSE 0 END) AS running, "
            "AVG(focus_loss_count) AS avg_focus, SUM(focus_loss_count) AS total_focus "
            "FROM exam_attempts WHERE exam_id=?", (exam_id,))
        per_question = []
        for row in self.db.query(
                "SELECT ans.question_id, MIN(ans.question_snapshot) AS snap, COUNT(*) AS answered, "
                "SUM(CASE WHEN ans.is_correct=1 THEN 1 ELSE 0 END) AS correct, MIN(ans.position) AS pos "
                "FROM exam_answers ans JOIN exam_attempts a ON a.id = ans.attempt_id "
                "WHERE a.exam_id=? AND a.status<>'in_progress' GROUP BY ans.question_id ORDER BY MIN(ans.position)",
                (exam_id,)):
            snap = jload(row["snap"], {})
            rate = (row["correct"] or 0) * 100.0 / row["answered"] if row["answered"] else 0
            per_question.append({"id": row["question_id"], "question": snap.get("text", ""),
                                 "type": snap.get("type", "mcq"), "topic": snap.get("topic", ""),
                                 "answered": row["answered"], "correct": row["correct"] or 0, "rate": round(rate, 1)})
        grades = {g: 0 for g in "ABCF"}
        for r in self.db.query("SELECT letter_grade FROM results WHERE exam_id=?", (exam_id,)):
            grades[r["letter_grade"]] = grades.get(r["letter_grade"], 0) + 1
        subs = agg["submissions"] or 0
        return {"exam": exam, "submissions": subs, "avg_pct": agg["avg_pct"], "max_pct": agg["max_pct"],
                "min_pct": agg["min_pct"], "avg_score": agg["avg_score"],
                "passed": agg["passed"] or 0, "failed": subs - (agg["passed"] or 0),
                "pass_rate": (agg["passed"] or 0) * 100.0 / subs if subs else None,
                "attempts": att["attempts"] or 0, "running": att["running"] or 0,
                "avg_focus": att["avg_focus"], "total_focus": att["total_focus"] or 0,
                "per_question": per_question, "grades": grades}

    # -- student facing ------------------------------------------------------------------
    def student_block_reason(self, exam, student):
        if not student.get("is_active", 1):
            return "Your account is deactivated."
        if exam["status"] != "published":
            return "This examination is not open."
        if not exam["course_id"] or not self.access.is_enrolled(student["id"], exam["course_id"]):
            return "You are not enrolled in this course."
        if not exam["assign_all"] and not self.db.one(
                "SELECT 1 AS x FROM exam_assignments WHERE exam_id=? AND student_id=?", (exam["id"], student["id"])):
            return "This examination is not assigned to you."
        status = self.effective_status(exam)
        if status == "scheduled":
            return "Opens on %s." % fmt_ts(exam["start_at"])
        if status == "closed":
            return "This examination has closed."
        used = self.db.scalar("SELECT COUNT(*) FROM exam_attempts WHERE exam_id=? AND student_id=?",
                              (exam["id"], student["id"]), 0)
        if used >= exam["max_attempts"]:
            return "No attempts remaining (%d of %d used)." % (used, exam["max_attempts"])
        if not self.db.scalar("SELECT COUNT(*) FROM exam_questions WHERE exam_id=?", (exam["id"],), 0):
            return "This examination has no questions yet."
        if exam["form_mode"] != "none" and not exam["forms_approved"]:
            return "The examination forms are not ready yet."
        return None

    def available_for_student(self, student):
        require_role(student, "student")
        rows = self.db.query(
            "SELECT e.*, u.full_name AS creator_name, i.title AS creator_title, "
            "(SELECT COUNT(*) FROM exam_questions q WHERE q.exam_id = e.id) AS question_count "
            "FROM exams e JOIN users u ON u.id = e.creator_id LEFT JOIN instructors i ON i.user_id = u.id "
            "JOIN course_enrollments ce ON ce.course_id = e.course_id AND ce.student_id = ? "
            "JOIN courses c ON c.id = e.course_id AND c.is_active = 1 "
            "WHERE e.status = 'published' AND (e.assign_all = 1 OR EXISTS (SELECT 1 FROM exam_assignments x "
            "WHERE x.exam_id = e.id AND x.student_id = ?)) ORDER BY COALESCE(e.end_at, '9999'), e.id DESC",
            (student["id"], student["id"]))
        fresh = self.db.one("SELECT * FROM users WHERE id=?", (student["id"],)) or student
        safe = []
        for e in rows:
            status = self.effective_status(e)
            running = self.db.one("SELECT id FROM exam_attempts WHERE exam_id=? AND student_id=? AND "
                                  "status='in_progress'", (e["id"], student["id"]))
            if status == "closed" and not running:
                continue
            used = self.db.scalar("SELECT COUNT(*) FROM exam_attempts WHERE exam_id=? AND student_id=?",
                                  (e["id"], student["id"]), 0)
            reason = None if running else self.student_block_reason(e, fresh)
            form = self.db.one("SELECT f.label FROM exam_form_assignments a JOIN exam_forms f ON f.id=a.form_id "
                               "WHERE a.exam_id=? AND a.student_id=?", (e["id"], student["id"]))
            per_form = e["questions_per_form"] if e["form_mode"] == "pool" else 0
            safe.append({  # only fields a student may see - never answer keys or hidden settings
                "id": e["id"], "title": e["title"], "course_name": e["course_name"], "course_code": e["course_code"],
                "description": e["description"], "instructions": e["instructions"], "category": e["category"],
                "duration_minutes": e["duration_minutes"], "total_marks": e["total_marks"],
                "pass_percentage": e["pass_percentage"], "max_attempts": e["max_attempts"],
                "start_at": e["start_at"], "end_at": e["end_at"],
                "question_count": per_form or e["question_count"],
                "creator_name": ("%s %s" % (e["creator_title"] or "", e["creator_name"])).strip(),
                "focus_monitoring": e["focus_monitoring"], "auto_submit": e["auto_submit"],
                "form_label": form["label"] if form else "", "uses_forms": e["form_mode"] != "none",
                "eff_status": status, "attempts_used": used, "running_attempt": running["id"] if running else None,
                "can_start": reason is None, "reason": reason})
        return safe


class FormService:
    """Multiple examination forms (A, B, C ...) with fixed, verifiable answer-key mappings."""
    LABELS = "ABCDEFGHIJ"

    def __init__(self, db, logs, exams, questions):
        self.db = db
        self.logs = logs
        self.exams = exams
        self.questions = questions
        self.rng = random.SystemRandom()

    def _pool(self, exam_id):
        rows = self.db.query("SELECT q.*, eq.marks AS link_marks, eq.position AS link_position FROM exam_questions eq "
                             "JOIN questions q ON q.id=eq.question_id WHERE eq.exam_id=? ORDER BY eq.position",
                             (exam_id,))
        return self.questions._decorate(rows)

    def _select(self, pool, n, balance):
        if n >= len(pool):
            return list(pool)
        keys = [k for k in ("difficulty", "topic", "section") if balance.get(k)]
        if not keys:
            return self.rng.sample(pool, n)
        groups = {}
        for q in pool:
            groups.setdefault(tuple(q.get(k) or "" for k in keys), []).append(q)
        exact = {g: n * len(v) / float(len(pool)) for g, v in groups.items()}
        quota = {g: int(x) for g, x in exact.items()}
        for g in sorted(groups, key=lambda g: exact[g] - quota[g], reverse=True)[:n - sum(quota.values())]:
            quota[g] += 1
        chosen = []
        for g, v in groups.items():
            chosen += self.rng.sample(v, min(quota[g], len(v)))
        return chosen

    def _build_form(self, exam, pool, per, balance, target_marks=None):
        for _attempt in range(400):
            chosen = self._select(pool, per, balance)
            total = round(sum(float(q["link_marks"]) for q in chosen), 2)
            if target_marks is None or abs(total - target_marks) < 1e-6:
                break
        else:
            raise ValidationError("Could not build forms with equal total marks from this pool. Use questions with "
                                  "matching marks, change the questions per form or turn off 'equal total marks'.")
        if exam["randomize_questions"]:
            self.rng.shuffle(chosen)
        else:
            chosen.sort(key=lambda q: q["link_position"])
        rows = []
        for q in chosen:
            order = [o["id"] for o in q["options"]]
            if exam["randomize_options"] and q["question_type"] in ("mcq", "mcq_multi"):
                self.rng.shuffle(order)
            rows.append((q["id"], float(q["link_marks"]), order))
        return rows, total

    def generate(self, actor, exam_id, mode, count=2, per_form=0, balance=None, policy="balanced"):
        exam = self.exams._load(actor, exam_id)
        if mode not in FORM_MODES:
            raise ValidationError("Unknown form mode.")
        if policy not in ("random", "balanced"):
            raise ValidationError("Unknown assignment policy.")
        if self.exams.attempt_count(exam_id):
            raise ValidationError("Forms cannot be regenerated after students have started the examination.")
        balance = {k: bool(v) for k, v in (balance or {}).items()}
        pool = self._pool(exam_id)
        with self.db.transaction():
            self.db.execute("DELETE FROM exam_forms WHERE exam_id=?", (exam_id,))
            if mode == "none":
                self.db.execute("UPDATE exams SET form_mode='none', form_count=0, questions_per_form=0, "
                                "forms_approved=0 WHERE id=?", (exam_id,))
                self.logs.log(actor, "FORMS_DISABLED", "exam", exam_id, exam["title"])
                return []
            if not pool:
                raise ValidationError("Add approved questions to the examination before generating forms.")
            bad = [q["id"] for q in pool if not self.questions.usable(q)]
            if bad:
                raise ValidationError("Correct answer not configured or not verified for question(s): %s."
                                      % ", ".join("#%d" % b for b in bad))
            count = to_int(count, "Number of forms", 1, len(self.LABELS))
            per = len(pool) if mode == "same" else to_int(per_form, "Questions per form", 1, len(pool))
            target = None
            for i in range(count):
                rows, total = self._build_form(exam, pool, per, balance,
                                               target if (mode == "pool" and balance.get("equal_marks")) else None)
                target = total if target is None else target
                fid = self.db.insert("INSERT INTO exam_forms (exam_id, label, position, status, created_at) "
                                     "VALUES (?,?,?,'draft',?)", (exam_id, self.LABELS[i], i, now_str()))
                for pos, (qid, marks, order) in enumerate(rows):
                    self.db.execute("INSERT INTO exam_form_questions (form_id, question_id, position, marks, "
                                    "option_order) VALUES (?,?,?,?,?)", (fid, qid, pos, marks, json.dumps(order)))
            self.db.execute("UPDATE exams SET form_mode=?, form_count=?, questions_per_form=?, form_balance=?, "
                            "assignment_policy=?, forms_approved=0, updated_at=? WHERE id=?",
                            (mode, count, per, json.dumps(balance), policy, now_str(), exam_id))
            self.logs.log(actor, "FORMS_GENERATED", "exam", exam_id, "%d form(s), mode=%s, %d question(s) each"
                          % (count, mode, per))
        return self.check(exam_id)

    def regenerate_form(self, actor, form_id):
        form = self.db.one("SELECT * FROM exam_forms WHERE id=?", (form_id,))
        if not form:
            raise QMSError("Form not found.")
        exam = self.exams._load(actor, form["exam_id"])
        if self.exams.attempt_count(exam["id"]):
            raise ValidationError("Forms cannot be regenerated after students have started the examination.")
        pool = self._pool(exam["id"])
        balance = jload(exam["form_balance"], {})
        target = None
        if exam["form_mode"] == "pool" and balance.get("equal_marks"):
            other = self.db.one("SELECT SUM(fq.marks) AS m FROM exam_form_questions fq JOIN exam_forms f ON "
                                "f.id=fq.form_id WHERE f.exam_id=? AND f.id<>?", (exam["id"], form_id))
            others = self.db.scalar("SELECT COUNT(*) FROM exam_forms WHERE exam_id=? AND id<>?",
                                    (exam["id"], form_id), 0)
            target = round(other["m"] / others, 2) if others and other["m"] else None
        per = len(pool) if exam["form_mode"] == "same" else exam["questions_per_form"]
        rows, _total = self._build_form(exam, pool, per, balance, target)
        with self.db.transaction():
            self.db.execute("DELETE FROM exam_form_questions WHERE form_id=?", (form_id,))
            for pos, (qid, marks, order) in enumerate(rows):
                self.db.execute("INSERT INTO exam_form_questions (form_id, question_id, position, marks, option_order) "
                                "VALUES (?,?,?,?,?)", (form_id, qid, pos, marks, json.dumps(order)))
            self.db.execute("UPDATE exam_forms SET status='draft', approved_at=NULL WHERE id=?", (form_id,))
            self.db.execute("UPDATE exams SET forms_approved=0 WHERE id=?", (exam["id"],))
            self.logs.log(actor, "FORM_REGENERATED", "exam", exam["id"], "Form %s" % form["label"])

    def move(self, actor, form_id, question_id, delta):
        form = self.db.one("SELECT * FROM exam_forms WHERE id=?", (form_id,))
        if not form:
            raise QMSError("Form not found.")
        self.exams._load(actor, form["exam_id"])
        if self.exams.attempt_count(form["exam_id"]):
            raise ValidationError("Forms are locked after students have started the examination.")
        rows = self.db.query("SELECT id, question_id FROM exam_form_questions WHERE form_id=? ORDER BY position",
                             (form_id,))
        ids = [r["question_id"] for r in rows]
        i = ids.index(int(question_id))
        j = i + int(delta)
        if not 0 <= j < len(ids):
            return
        ids[i], ids[j] = ids[j], ids[i]
        with self.db.transaction():
            for pos, qid in enumerate(ids):
                self.db.execute("UPDATE exam_form_questions SET position=? WHERE form_id=? AND question_id=?",
                                (pos, form_id, qid))
            self.db.execute("UPDATE exam_forms SET status='draft' WHERE id=?", (form_id,))
            self.db.execute("UPDATE exams SET forms_approved=0 WHERE id=?", (form["exam_id"],))

    def forms(self, actor, exam_id):
        """Every form with its questions, option letters and form-specific answer key (staff only)."""
        exam = self.exams._load(actor, exam_id)
        out = []
        for f in self.db.query("SELECT * FROM exam_forms WHERE exam_id=? ORDER BY position", (exam_id,)):
            rows = self.db.query("SELECT fq.*, q.question_text, q.question_type, q.topic, q.difficulty, q.section, "
                                 "q.accepted_answers FROM exam_form_questions fq JOIN questions q ON "
                                 "q.id=fq.question_id WHERE fq.form_id=? ORDER BY fq.position", (f["id"],))
            opts = self.questions.options_for([r["question_id"] for r in rows])
            questions = []
            for r in rows:
                by_id = {o["id"]: o for o in opts[r["question_id"]]}
                order = jload(r["option_order"], [])
                shown = [by_id[oid] for oid in order if oid in by_id]
                letters = [{"letter": chr(65 + i), "text": o["option_text"], "option_id": o["id"],
                            "correct": bool(o["is_correct"])} for i, o in enumerate(shown)]
                key = ", ".join(x["letter"] for x in letters if x["correct"]) if r["question_type"] != "short" else \
                    " | ".join(jload(r["accepted_answers"], []))
                questions.append({"position": r["position"] + 1, "question_id": r["question_id"],
                                  "text": r["question_text"], "type": r["question_type"], "topic": r["topic"],
                                  "difficulty": r["difficulty"], "section": r["section"], "marks": r["marks"],
                                  "options": letters, "key": key if r["question_type"] != "essay" else "Manual"})
            count = self.db.scalar("SELECT COUNT(*) FROM exam_form_assignments WHERE form_id=?", (f["id"],), 0)
            out.append(dict(f, questions=questions, total_marks=round(sum(q["marks"] for q in questions), 2),
                            assigned=count))
        return {"exam": dict(exam, form_balance=jload(exam["form_balance"], {})), "forms": out,
                "problems": self.check(exam_id)}

    def check(self, exam_id):
        """Validate forms: counts, duplicates, pool membership, option mappings, keys, totals."""
        exam = self.db.one("SELECT * FROM exams WHERE id=?", (exam_id,))
        if exam["form_mode"] == "none":
            return []
        pool = {q["id"]: q for q in self._pool(exam_id)}
        forms = self.db.query("SELECT * FROM exam_forms WHERE exam_id=? ORDER BY position", (exam_id,))
        if not forms:
            return ["No examination forms have been generated."]
        problems, sets, totals = [], [], []
        expected = len(pool) if exam["form_mode"] == "same" else exam["questions_per_form"]
        for f in forms:
            rows = self.db.query("SELECT * FROM exam_form_questions WHERE form_id=? ORDER BY position", (f["id"],))
            qids = [r["question_id"] for r in rows]
            if len(qids) != expected:
                problems.append("Form %s has %d question(s); %d expected." % (f["label"], len(qids), expected))
            if len(set(qids)) != len(qids):
                problems.append("Form %s contains duplicate questions." % f["label"])
            for r in rows:
                q = pool.get(r["question_id"])
                if not q:
                    problems.append("Form %s uses question #%d which is no longer in the pool." % (f["label"],
                                                                                                   r["question_id"]))
                    continue
                if sorted(jload(r["option_order"], [])) != sorted(o["id"] for o in q["options"]):
                    problems.append("Form %s: option mapping of question #%d is out of date - regenerate."
                                    % (f["label"], q["id"]))
                if not self.questions.usable(q):
                    problems.append("Form %s: question #%d - Correct answer not configured or not verified."
                                    % (f["label"], q["id"]))
            sets.append(frozenset(qids))
            totals.append(round(sum(float(r["marks"]) for r in rows), 2))
        if exam["form_mode"] == "same" and len(set(sets)) > 1:
            problems.append("All forms must contain the same questions in 'same questions' mode.")
        if (exam["form_mode"] == "same" or jload(exam["form_balance"], {}).get("equal_marks")) and len(set(totals)) > 1:
            problems.append("Forms have different total marks: %s." % ", ".join(fmt_num(t) for t in totals))
        return problems

    def approve(self, actor, exam_id):
        exam = self.exams._load(actor, exam_id)
        problems = self.check(exam_id)
        if problems:
            raise ValidationError("The forms cannot be approved:\n- " + "\n- ".join(problems))
        with self.db.transaction():
            self.db.execute("UPDATE exam_forms SET status='approved', approved_by=?, approved_at=? WHERE exam_id=?",
                            (actor["id"], now_str(), exam_id))
            self.db.execute("UPDATE exams SET forms_approved=1 WHERE id=?", (exam_id,))
            if exam["status"] == "published":
                self.auto_assign(exam_id, actor)
            self.logs.log(actor, "FORMS_APPROVED", "exam", exam_id, exam["title"])

    def assignments(self, actor, exam_id):
        exam = self.exams._load(actor, exam_id)
        rows = []
        for s in self.exams.eligible_students(exam):
            a = self.db.one("SELECT a.*, f.label FROM exam_form_assignments a JOIN exam_forms f ON f.id=a.form_id "
                            "WHERE a.exam_id=? AND a.student_id=?", (exam_id, s["id"]))
            started = self.db.scalar("SELECT COUNT(*) FROM exam_attempts WHERE exam_id=? AND student_id=?",
                                     (exam_id, s["id"]), 0)
            rows.append(dict(s, form_label=a["label"] if a else "", form_id=a["form_id"] if a else None,
                             method=a["method"] if a else "", locked=1 if started else 0))
        return rows

    def assign(self, actor, exam_id, student_id, form_id):
        exam = self.exams._load(actor, exam_id)
        form = self.db.one("SELECT * FROM exam_forms WHERE id=? AND exam_id=?", (form_id, exam_id))
        if not form:
            raise ValidationError("That form does not belong to this examination.")
        if student_id not in [s["id"] for s in self.exams.eligible_students(exam)]:
            raise ValidationError("The student is not eligible for this examination.")
        if self.db.scalar("SELECT COUNT(*) FROM exam_attempts WHERE exam_id=? AND student_id=?",
                          (exam_id, student_id), 0):
            raise ValidationError("The student has already started; the assigned form cannot change.")
        with self.db.transaction():
            self.db.execute("DELETE FROM exam_form_assignments WHERE exam_id=? AND student_id=?", (exam_id, student_id))
            self.db.execute("INSERT INTO exam_form_assignments (exam_id, student_id, form_id, method, assigned_by, "
                            "assigned_at) VALUES (?,?,?,'manual',?,?)", (exam_id, student_id, form_id, actor["id"],
                                                                         now_str()))
            self.logs.log(actor, "FORM_ASSIGNED", "exam", exam_id, "student #%s -> form %s" % (student_id,
                                                                                               form["label"]))

    def auto_assign(self, exam_id, actor=None):
        """Give every eligible student without a form one (random or balanced policy)."""
        exam = self.db.one("SELECT * FROM exams WHERE id=?", (exam_id,))
        if exam["form_mode"] == "none":
            return 0
        forms = self.db.query("SELECT id FROM exam_forms WHERE exam_id=? AND status='approved' ORDER BY position",
                              (exam_id,))
        if not forms:
            return 0
        counts = {f["id"]: self.db.scalar("SELECT COUNT(*) FROM exam_form_assignments WHERE form_id=?",
                                          (f["id"],), 0) for f in forms}
        students = [s["id"] for s in self.exams.eligible_students(exam)]
        assigned = {r["student_id"] for r in self.db.query(
            "SELECT student_id FROM exam_form_assignments WHERE exam_id=?", (exam_id,))}
        todo = [s for s in students if s not in assigned]
        self.rng.shuffle(todo)
        with self.db.transaction():
            for sid in todo:
                if exam["assignment_policy"] == "random":
                    fid = self.rng.choice(list(counts))
                else:
                    low = min(counts.values())
                    fid = self.rng.choice([f for f, c in counts.items() if c == low])
                counts[fid] += 1
                self.db.execute("INSERT INTO exam_form_assignments (exam_id, student_id, form_id, method, assigned_by, "
                                "assigned_at) VALUES (?,?,?,?,?,?)",
                                (exam_id, sid, fid, exam["assignment_policy"], (actor or {}).get("id"), now_str()))
        return len(todo)

    def assign_remaining(self, actor, exam_id):
        """Assign forms to eligible students who do not have one yet (e.g. late enrollments)."""
        exam = self.exams._load(actor, exam_id)
        if exam["form_mode"] == "none" or not exam["forms_approved"]:
            raise ValidationError("Approve the examination forms first.")
        count = self.auto_assign(exam_id, actor)
        self.logs.log(actor, "FORMS_AUTO_ASSIGNED", "exam", exam_id, "%d student(s)" % count)
        return count

    def form_for_student(self, exam, student_id):
        row = self.db.one("SELECT f.* FROM exam_form_assignments a JOIN exam_forms f ON f.id=a.form_id "
                          "WHERE a.exam_id=? AND a.student_id=?", (exam["id"], student_id))
        if not row:
            self.auto_assign(exam["id"])
            row = self.db.one("SELECT f.* FROM exam_form_assignments a JOIN exam_forms f ON f.id=a.form_id "
                              "WHERE a.exam_id=? AND a.student_id=?", (exam["id"], student_id))
        if not row:
            raise ValidationError("No examination form could be assigned to you. Contact your instructor.")
        return row


def build_snapshot(q, options):
    """Freeze a question (with its instructor-approved key) for one attempt."""
    return {"v": 2, "type": q["question_type"], "text": q["question_text"], "topic": q.get("topic", ""),
            "section": q.get("section", ""),
            "options": [{"key": str(o["id"]), "text": o["option_text"], "correct": bool(o["is_correct"])}
                        for o in options],
            "accepted": jload(q.get("accepted_answers"), []) if isinstance(q.get("accepted_answers"), str)
            else (q.get("accepted_answers") or []),
            "rule": q.get("grading_rule") or "exact", "tolerance": q.get("tolerance") or 0,
            "partial": bool(q.get("partial_credit")), "explanation": q.get("explanation", ""),
            "model_answer": q.get("model_answer", ""), "rubric": q.get("rubric", "")}


class AttemptService:
    """Starting, answering, timing and submitting attempts, with instant automatic grading."""
    CLOCK_TOLERANCE = 5

    def __init__(self, db, logs, notify, exams, forms, questions):
        self.db = db
        self.logs = logs
        self.notify = notify
        self.exams = exams
        self.forms = forms
        self.questions = questions
        self.rng = random.SystemRandom()

    @staticmethod
    def effective_now(attempt):
        now = now_dt()
        beat = parse_ts(attempt.get("last_heartbeat"))
        return max(now, beat) if beat else now

    def remaining_seconds(self, attempt):
        deadline = parse_ts(attempt["deadline_at"])
        return max(0.0, (deadline - self.effective_now(attempt)).total_seconds())

    def _own(self, student, attempt_id):
        require_role(student, "student")
        attempt = self.db.one("SELECT * FROM exam_attempts WHERE id=?", (attempt_id,))
        if not attempt:
            raise QMSError("Examination attempt not found.")
        if attempt["student_id"] != student["id"]:
            raise PermissionDenied("This attempt belongs to another student.")
        return attempt

    def _ensure_open(self, attempt):
        if attempt["status"] != "in_progress":
            raise AttemptClosed("This examination has already been submitted.")
        if self.remaining_seconds(attempt) <= 0:
            raise AttemptClosed("Time is up. Answers can no longer be changed.")

    def start(self, student, exam_id):
        """Start a new attempt or return the running one (never restarts the timer)."""
        require_role(student, "student")
        self.finalize_expired(student_id=student["id"])
        with self.db.transaction():
            exam = self.db.one("SELECT * FROM exams WHERE id=?", (exam_id,))
            if not exam:
                raise QMSError("Examination not found.")
            running = self.db.one("SELECT id FROM exam_attempts WHERE exam_id=? AND student_id=? AND "
                                  "status='in_progress'", (exam_id, student["id"]))
            if running:
                return running["id"]
            fresh = self.db.one("SELECT * FROM users WHERE id=?", (student["id"],))
            reason = self.exams.student_block_reason(exam, fresh or student)
            if reason:
                raise ValidationError(reason)
            form = None
            if exam["form_mode"] != "none":
                form = self.forms.form_for_student(exam, student["id"])
                rows = self.db.query("SELECT q.*, fq.marks AS link_marks, fq.option_order FROM exam_form_questions fq "
                                     "JOIN questions q ON q.id=fq.question_id WHERE fq.form_id=? ORDER BY fq.position",
                                     (form["id"],))
            else:
                rows = self.db.query("SELECT q.*, eq.marks AS link_marks FROM exam_questions eq JOIN questions q ON "
                                     "q.id = eq.question_id WHERE eq.exam_id=? ORDER BY eq.position, eq.id", (exam_id,))
                if exam["randomize_questions"]:
                    self.rng.shuffle(rows)
            opts = self.questions.options_for([r["id"] for r in rows])
            started = now_dt()
            deadline = started + timedelta(minutes=exam["duration_minutes"])
            end = parse_ts(exam["end_at"])
            if end and end < deadline:
                deadline = end
            if deadline <= started:
                raise ValidationError("There is no time left in this examination window.")
            number = self.db.scalar("SELECT COUNT(*) FROM exam_attempts WHERE exam_id=? AND student_id=?",
                                    (exam_id, student["id"]), 0) + 1
            attempt_id = self.db.insert(
                "INSERT INTO exam_attempts (exam_id, student_id, form_id, form_label, attempt_number, status, "
                "started_at, deadline_at, last_heartbeat, question_order) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (exam_id, student["id"], form["id"] if form else None, form["label"] if form else "", number,
                 "in_progress", to_str(started), to_str(deadline), to_str(started), json.dumps([q["id"] for q in rows])))
            for pos, q in enumerate(rows):
                options = opts.get(q["id"], [])
                if form is not None:
                    order = [str(o) for o in jload(q["option_order"], [])]
                else:
                    order = [str(o["id"]) for o in options]
                    if exam["randomize_options"] and q["question_type"] in ("mcq", "mcq_multi"):
                        self.rng.shuffle(order)
                self.db.insert("INSERT INTO exam_answers (attempt_id, question_id, position, display_order, "
                               "question_snapshot, max_marks) VALUES (?,?,?,?,?,?)",
                               (attempt_id, q["id"], pos, json.dumps(order),
                                json.dumps(build_snapshot(q, options), ensure_ascii=False), q["link_marks"]))
            if form is not None:
                self.db.execute("UPDATE exam_form_assignments SET locked=1 WHERE exam_id=? AND student_id=?",
                                (exam_id, student["id"]))
            self.logs.log(student, "EXAM_STARTED", "attempt", attempt_id, "exam #%s attempt %d%s"
                          % (exam_id, number, (" form %s" % form["label"]) if form else ""))
        return attempt_id

    def view(self, student, attempt_id):
        """Data for the exam screen. Correct answers are NEVER included."""
        attempt = self._own(student, attempt_id)
        exam = self.db.one("SELECT * FROM exams WHERE id=?", (attempt["exam_id"],))
        items = []
        for ans in self.db.query("SELECT * FROM exam_answers WHERE attempt_id=? ORDER BY position", (attempt_id,)):
            snap = jload(ans["question_snapshot"], {})
            by_key = {o["key"]: o for o in snap.get("options", [])}
            order = [k for k in jload(ans["display_order"], []) if k in by_key]
            answer = jload(ans["answer"], None) or {}
            items.append({"position": ans["position"], "type": snap.get("type", "mcq"), "text": snap["text"],
                          "topic": snap.get("topic", ""), "section": snap.get("section", ""),
                          "options": [(chr(65 + i), by_key[k]["text"], k) for i, k in enumerate(order)],
                          "selected": list(answer.get("keys") or []), "text_answer": answer.get("text", ""),
                          "flagged": bool(ans["flagged"]), "marks": ans["max_marks"]})
        return {"attempt_id": attempt_id, "exam_id": exam["id"], "title": exam["title"],
                "course_name": exam["course_name"], "course_code": exam["course_code"],
                "student_name": student["full_name"], "attempt_number": attempt["attempt_number"],
                "form_label": attempt["form_label"], "status": attempt["status"],
                "deadline": parse_ts(attempt["deadline_at"]), "started": parse_ts(attempt["started_at"]),
                "duration": exam["duration_minutes"], "remaining": self.remaining_seconds(attempt),
                "current_index": attempt["current_index"], "focus_loss_count": attempt["focus_loss_count"],
                "focus_monitoring": bool(exam["focus_monitoring"]), "auto_submit": bool(exam["auto_submit"]),
                "total_marks": exam["total_marks"], "items": items}

    def save_answer(self, student, attempt_id, position, answer):
        """answer: option key (str), list of keys, {'text': ...} or None (clear)."""
        with self.db.transaction():
            attempt = self._own(student, attempt_id)
            self._ensure_open(attempt)
            row = self.db.one("SELECT id, question_snapshot FROM exam_answers WHERE attempt_id=? AND position=?",
                              (attempt_id, int(position)))
            if not row:
                raise QMSError("Question not found in this attempt.")
            snap = jload(row["question_snapshot"], {})
            qtype = snap.get("type", "mcq")
            keys = {o["key"] for o in snap.get("options", [])}
            stored = None
            if qtype in ("short", "essay"):
                text = answer.get("text") if isinstance(answer, dict) else answer
                text = clean(text, 20000 if qtype == "essay" else 500)
                stored = {"text": text} if text else None
            else:
                chosen = answer if isinstance(answer, list) else ([answer] if answer else [])
                chosen = [str(c) for c in chosen]
                if any(c not in keys for c in chosen):
                    raise ValidationError("Invalid answer option.")
                if qtype in ("mcq", "tf") and len(chosen) > 1:
                    raise ValidationError("Only one answer can be selected for this question.")
                stored = {"keys": sorted(set(chosen))} if chosen else None
            self.db.execute("UPDATE exam_answers SET answer=?, answered_at=? WHERE id=?",
                            (json.dumps(stored, ensure_ascii=False) if stored else None,
                             now_str() if stored else None, row["id"]))

    def set_flag(self, student, attempt_id, position, flagged):
        with self.db.transaction():
            attempt = self._own(student, attempt_id)
            self._ensure_open(attempt)
            self.db.execute("UPDATE exam_answers SET flagged=? WHERE attempt_id=? AND position=?",
                            (1 if flagged else 0, attempt_id, position))

    def set_current(self, student, attempt_id, index):
        attempt = self._own(student, attempt_id)
        if attempt["status"] == "in_progress":
            self.db.execute("UPDATE exam_attempts SET current_index=? WHERE id=?", (int(index), attempt_id))

    def heartbeat(self, student, attempt_id, elapsed=None):
        """Persist a heartbeat; detect the clock moving backwards. Returns (remaining_seconds, effective_now)."""
        attempt = self._own(student, attempt_id)
        now = now_dt()
        beat = parse_ts(attempt["last_heartbeat"])
        effective = now
        if beat:
            floor = beat + timedelta(seconds=int(elapsed)) if elapsed is not None else beat
            if now + timedelta(seconds=self.CLOCK_TOLERANCE) < floor:
                self.db.execute("UPDATE exam_attempts SET clock_anomalies = clock_anomalies + 1 WHERE id=?",
                                (attempt_id,))
                self.add_event(attempt_id, "clock_rollback",
                               "System clock moved back by %ds" % int((floor - now).total_seconds()))
                self.logs.log(student, "CLOCK_ANOMALY", "attempt", attempt_id, "System clock moved backwards")
            effective = max(now, floor)
        if attempt["status"] == "in_progress":
            self.db.execute("UPDATE exam_attempts SET last_heartbeat=? WHERE id=?", (to_str(effective), attempt_id))
        deadline = parse_ts(attempt["deadline_at"])
        return max(0.0, (deadline - effective).total_seconds()), effective

    def add_event(self, attempt_id, event_type, details=""):
        self.db.execute("INSERT INTO exam_focus_events (attempt_id, event_type, details, occurred_at) "
                        "VALUES (?,?,?,?)", (attempt_id, event_type, details, now_str()))

    def record_focus(self, student, attempt_id, event_type, details=""):
        if event_type not in ("focus_lost", "focus_regained"):
            raise ValidationError("Unknown event.")
        attempt = self._own(student, attempt_id)
        if attempt["status"] != "in_progress":
            return attempt["focus_loss_count"]
        with self.db.transaction():
            self.add_event(attempt_id, event_type, clean(details, 200))
            if event_type == "focus_lost":
                self.db.execute("UPDATE exam_attempts SET focus_loss_count = focus_loss_count + 1 WHERE id=?",
                                (attempt_id,))
                self.logs.log(student, "FOCUS_LOST", "attempt", attempt_id, clean(details, 200))
        return self.db.scalar("SELECT focus_loss_count FROM exam_attempts WHERE id=?", (attempt_id,), 0)

    def focus_events(self, actor, attempt_id):
        require_role(actor, "admin", "instructor")
        attempt = self.db.one("SELECT a.*, e.creator_id FROM exam_attempts a JOIN exams e ON e.id=a.exam_id "
                              "WHERE a.id=?", (attempt_id,))
        if not attempt or not Access.can_manage_exam(actor, attempt):
            raise PermissionDenied("You cannot view this attempt.")
        return self.db.query("SELECT * FROM exam_focus_events WHERE attempt_id=? ORDER BY id", (attempt_id,))

    def leave(self, student, attempt_id):
        self._own(student, attempt_id)
        self.logs.log(student, "EXAM_LEFT", "attempt", attempt_id, "Window closed during attempt")

    def submit(self, actor, attempt_id, auto=False, reason=""):
        """Grade and finalise an attempt exactly once using the instructor-approved key of its form."""
        with self.db.transaction():
            attempt = self.db.one("SELECT * FROM exam_attempts WHERE id=?", (attempt_id,))
            if not attempt:
                raise QMSError("Examination attempt not found.")
            if actor is not None:
                require_role(actor, "student")
                if attempt["student_id"] != actor["id"]:
                    raise PermissionDenied("This attempt belongs to another student.")
            if attempt["status"] != "in_progress":
                raise AttemptClosed("This examination has already been submitted.")
            exam = self.db.one("SELECT * FROM exams WHERE id=?", (attempt["exam_id"],))
            answers = self.db.query("SELECT * FROM exam_answers WHERE attempt_id=? ORDER BY position", (attempt_id,))
            raw_max = earned = pending_raw = 0.0
            counts = {"correct": 0, "incorrect": 0, "unanswered": 0, "pending": 0}
            for ans in answers:
                snap = jload(ans["question_snapshot"], {})
                status, ok, marks, manual = grade_answer(snap, jload(ans["answer"], None), ans["max_marks"])
                raw_max += float(ans["max_marks"])
                if status == "partial":
                    counts["incorrect"] += 1
                else:
                    counts[status] += 1
                if manual:
                    pending_raw += float(ans["max_marks"])
                else:
                    earned += marks
                self.db.execute("UPDATE exam_answers SET is_correct=?, auto_marks=?, awarded_marks=?, needs_manual=? "
                                "WHERE id=?", (ok, marks, marks, 1 if manual else 0, ans["id"]))
            total = float(exam["total_marks"])
            score = round(earned / raw_max * total, 2) if raw_max else 0.0
            pending_marks = round(pending_raw / raw_max * total, 2) if raw_max else 0.0
            pct = round(score / total * 100.0, 2) if total else 0.0
            grade = letter_grade(pct)
            effective = self.effective_now(attempt)
            submitted = min(effective, parse_ts(attempt["deadline_at"])) if auto else effective
            self.db.execute("UPDATE exam_attempts SET status=?, submitted_at=?, last_heartbeat=? WHERE id=?",
                            ("auto_submitted" if auto else "submitted", to_str(submitted), to_str(effective),
                             attempt_id))
            result_id = self.db.insert(
                "INSERT INTO results (attempt_id, exam_id, student_id, form_label, correct_count, incorrect_count, "
                "unanswered_count, pending_count, question_count, auto_score, auto_letter_grade, pending_marks, "
                "is_provisional, final_score, total_marks, percentage, letter_grade, passed, grading_status, released, "
                "submitted_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (attempt_id, exam["id"], attempt["student_id"], attempt["form_label"], counts["correct"],
                 counts["incorrect"], counts["unanswered"], counts["pending"], len(answers), score, grade,
                 pending_marks, 1 if counts["pending"] else 0, score, total, pct, grade,
                 1 if pct >= exam["pass_percentage"] else 0, "pending_manual" if counts["pending"] else "auto",
                 1 if exam["show_results"] else 0, to_str(submitted), now_str()))
            student = self.db.one("SELECT id, username, role, full_name FROM users WHERE id=?",
                                  (attempt["student_id"],))
            self.logs.log(student, "EXAM_AUTO_SUBMITTED" if auto else "EXAM_SUBMITTED", "attempt", attempt_id,
                          "exam #%s score %s/%s%s %s" % (exam["id"], fmt_num(score), fmt_num(total),
                                                         " (provisional)" if counts["pending"] else "", reason))
            self.notify.push(attempt["student_id"], "Submission received",
                             "%s was %s." % (exam["title"], "automatically submitted" if auto else "submitted"),
                             "success")
            self.notify.push(exam["creator_id"], "New submission", "%s submitted %s%s." % (
                student["full_name"], exam["title"], " - manual grading needed" if counts["pending"] else ""), "info")
        return result_id

    def finalize_expired(self, student_id=None):
        sql = ("SELECT a.*, e.status AS exam_status FROM exam_attempts a JOIN exams e ON e.id = a.exam_id "
               "WHERE a.status='in_progress'")
        params = ()
        if student_id is not None:
            sql += " AND a.student_id=?"
            params = (student_id,)
        count = 0
        for attempt in self.db.query(sql, params):
            if self.remaining_seconds(attempt) <= 0 or attempt["exam_status"] in ("closed", "archived"):
                try:
                    self.submit(None, attempt["id"], auto=True, reason="(time expired)")
                    count += 1
                except AttemptClosed:
                    pass
        return count

    def finalize_mine(self, student):
        require_role(student, "student")
        return self.finalize_expired(student_id=student["id"])

    def finalize_for_exam(self, exam_id):
        count = 0
        for attempt in self.db.query("SELECT id FROM exam_attempts WHERE exam_id=? AND status='in_progress'",
                                     (exam_id,)):
            try:
                self.submit(None, attempt["id"], auto=True, reason="(examination closed)")
                count += 1
            except AttemptClosed:
                pass
        return count

    def result_for_attempt(self, student, attempt_id):
        self._own(student, attempt_id)
        return self.db.scalar("SELECT id FROM results WHERE attempt_id=?", (attempt_id,))

    def running_for_student(self, student):
        require_role(student, "student")
        row = self.db.one("SELECT a.*, e.title, e.course_code FROM exam_attempts a JOIN exams e ON e.id=a.exam_id "
                          "WHERE a.student_id=? AND a.status='in_progress' ORDER BY a.id DESC LIMIT 1",
                          (student["id"],))
        if row:
            row["remaining"] = self.remaining_seconds(row)
        return row

    def list_for_student(self, student):
        require_role(student, "student")
        rows = self.db.query(
            "SELECT a.*, e.title, e.course_name, e.course_code, e.total_marks AS exam_total, r.id AS result_id, "
            "r.final_score, r.percentage, r.letter_grade, r.released, r.passed, r.is_provisional FROM exam_attempts a "
            "JOIN exams e ON e.id = a.exam_id LEFT JOIN results r ON r.attempt_id = a.id "
            "WHERE a.student_id=? ORDER BY a.id DESC", (student["id"],))
        for r in rows:
            r.pop("question_order", None)
            if not r["released"]:
                r["final_score"] = r["percentage"] = r["letter_grade"] = r["passed"] = None
        return rows


class GradingService:
    """Results, instant/provisional grading, manual grading with audit trail, leaderboards."""

    RESULT_SQL = (
        "SELECT r.*, e.title AS exam_title, e.course_name, e.course_code, e.course_id, e.creator_id, "
        "e.pass_percentage, e.allow_review, e.show_results, e.show_correct_answers, e.show_question_feedback, "
        "e.answer_key_release, e.answer_key_released, e.status AS exam_status, e.start_at, e.end_at, "
        "u.full_name AS student_name, u.username AS student_username, u.student_number, a.attempt_number, "
        "a.started_at, a.focus_loss_count, a.clock_anomalies, a.status AS attempt_status, g.full_name AS grader_name "
        "FROM results r JOIN exams e ON e.id = r.exam_id JOIN users u ON u.id = r.student_id "
        "JOIN exam_attempts a ON a.id = r.attempt_id LEFT JOIN users g ON g.id = r.graded_by ")

    def __init__(self, db, logs, notify, settings, exams, access):
        self.db = db
        self.logs = logs
        self.notify = notify
        self.settings = settings
        self.exams = exams
        self.access = access

    def _load(self, actor, result_id, manage=True):
        r = self.db.one(self.RESULT_SQL + "WHERE r.id=?", (result_id,))
        if not r:
            raise QMSError("Result not found.")
        role = actor["role"]
        if role == "student":
            if manage or r["student_id"] != actor["id"]:
                raise PermissionDenied("You do not have permission to view this result.")
            if not r["released"]:
                raise QMSError("This result has not been released yet.")
        elif role in ("admin", "instructor"):
            if not Access.can_manage_exam(actor, r):
                raise PermissionDenied("You can only grade submissions for your own examinations.")
        else:
            raise PermissionDenied("You do not have permission to view this result.")
        return r

    @staticmethod
    def key_visible(r):
        if not r["show_correct_answers"]:
            return False
        if r["answer_key_release"] == "immediate" or r["answer_key_released"]:
            return True
        if r["answer_key_release"] == "after_close":
            return ExamService.effective_status({"status": r["exam_status"], "start_at": r["start_at"],
                                                 "end_at": r["end_at"]}) in ("closed", "archived")
        return False

    def detail(self, actor, result_id):
        """Return (result, answers). Students get only what the visibility settings allow."""
        r = self._load(actor, result_id, manage=False)
        staff = actor["role"] in ("admin", "instructor")
        show_key = staff or self.key_visible(r)
        feedback = staff or bool(r["show_question_feedback"])
        answers = None
        if staff or r["allow_review"]:
            answers = []
            for ans in self.db.query("SELECT * FROM exam_answers WHERE attempt_id=? ORDER BY position",
                                     (r["attempt_id"],)):
                snap = jload(ans["question_snapshot"], {})
                a = jload(ans["answer"], None) or {}
                pending = bool(ans["needs_manual"]) and ans["awarded_marks"] is None
                item = {"id": ans["id"], "position": ans["position"], "type": snap.get("type", "mcq"),
                        "text": snap.get("text", ""), "topic": snap.get("topic", ""),
                        "options": [{"key": o["key"], "text": o["text"],
                                     "correct": o.get("correct") if show_key else None}
                                    for o in snap.get("options", [])],
                        "order": jload(ans["display_order"], []), "selected": list(a.get("keys") or []),
                        "text_answer": a.get("text", ""), "max_marks": ans["max_marks"],
                        "flagged": ans["flagged"], "pending": pending}
                if show_key:
                    item["correct_keys"] = [o["key"] for o in snap.get("options", []) if o.get("correct")]
                    item["accepted"] = snap.get("accepted", [])
                    item["explanation"] = snap.get("explanation", "")
                if feedback:
                    item.update({"is_correct": ans["is_correct"], "awarded_marks": ans["awarded_marks"],
                                 "grader_comment": ans["grader_comment"]})
                if staff:
                    item.update({"auto_marks": ans["auto_marks"], "needs_manual": ans["needs_manual"],
                                 "model_answer": snap.get("model_answer", ""), "rubric": snap.get("rubric", "")})
                answers.append(item)
        if not staff:
            r = {k: v for k, v in r.items() if k not in ("clock_anomalies", "creator_id")}
        r["key_visible"] = show_key
        r["feedback_visible"] = feedback
        return r, answers

    @staticmethod
    def _reason(reason):
        reason = clean(reason, 500)
        if len(reason) < 3:
            raise ValidationError("Please enter a reason/comment for this grade change (at least 3 characters).")
        return reason

    def _apply(self, actor, r, new_score, kind, reason, status=None, pending=None):
        total = float(r["total_marks"])
        new_score = round(float(new_score), 2)
        if new_score < 0:
            raise ValidationError("The score cannot be below zero.")
        if new_score > total + 1e-9:
            raise ValidationError("The score cannot exceed the total marks (%s)." % fmt_num(total))
        pct = round(new_score / total * 100.0, 2)
        grade = letter_grade(pct)
        passed = 1 if pct >= float(r["pass_percentage"]) else 0
        self.db.insert("INSERT INTO grade_adjustments (result_id, instructor_id, adjustment_type, previous_score, "
                       "new_score, previous_grade, new_grade, reason, adjusted_at) VALUES (?,?,?,?,?,?,?,?,?)",
                       (r["id"], actor["id"], kind, r["final_score"], new_score, r["letter_grade"], grade, reason,
                        now_str()))
        pending = r["pending_count"] if pending is None else pending
        status = status or ("pending_manual" if pending else "adjusted")
        self.db.execute("UPDATE results SET final_score=?, percentage=?, letter_grade=?, passed=?, grading_status=?, "
                        "pending_count=?, is_provisional=?, pending_marks=CASE WHEN ?=0 THEN 0 ELSE pending_marks END, "
                        "graded_by=?, graded_at=? WHERE id=?",
                        (new_score, pct, grade, passed, status, pending, 1 if pending else 0, pending, actor["id"],
                         now_str(), r["id"]))
        self.logs.log(actor, "GRADE_ADJUSTED", "result", r["id"], "%s: %s -> %s (%s -> %s). %s" % (
            kind, fmt_num(r["final_score"]), fmt_num(new_score), r["letter_grade"], grade, reason))
        if r["released"]:
            self.notify.push(r["student_id"], "Grade updated", "Your grade for %s is now %s (%s)%s."
                             % (r["exam_title"], fmt_num(new_score), grade, " - provisional" if pending else ""),
                             "info")
        return new_score

    def _answers_score(self, r):
        answers = self.db.query("SELECT * FROM exam_answers WHERE attempt_id=?", (r["attempt_id"],))
        raw_max = sum(float(a["max_marks"]) for a in answers)
        earned = sum(float(a["awarded_marks"] or 0) for a in answers)
        pending = sum(1 for a in answers if a["needs_manual"] and a["awarded_marks"] is None)
        score = earned / raw_max * float(r["total_marks"]) if raw_max else 0
        return score, pending

    def adjust_question_marks(self, actor, result_id, marks, reason="", comments=None):
        """Award marks per answer: manual grading of subjective answers, or partial-credit overrides."""
        require_role(actor, "admin", "instructor")
        comments = comments or {}
        with self.db.transaction():
            r = self._load(actor, result_id)
            answers = {a["id"]: a for a in self.db.query("SELECT * FROM exam_answers WHERE attempt_id=?",
                                                          (r["attempt_id"],))}
            changed, first_grading_only = {}, True
            for aid, value in marks.items():
                aid = int(aid)
                if aid not in answers:
                    raise ValidationError("Answer does not belong to this submission.")
                a = answers[aid]
                if value in (None, "") and a["needs_manual"] and a["awarded_marks"] is None:
                    continue  # still pending
                val = to_float(value, "Marks for question %d" % (a["position"] + 1), 0, float(a["max_marks"]))
                if a["awarded_marks"] is None or abs(val - float(a["awarded_marks"])) > 1e-9:
                    changed[aid] = val
                    if not (a["needs_manual"] and a["awarded_marks"] is None):
                        first_grading_only = False
            comment_changes = {int(k): clean(v, 2000) for k, v in comments.items()
                               if int(k) in answers and clean(v, 2000) != answers[int(k)]["grader_comment"]}
            if not changed and not comment_changes:
                raise ValidationError("No question marks were changed.")
            reason = clean(reason, 500) if first_grading_only else self._reason(reason)
            for aid, val in changed.items():
                self.db.execute("UPDATE exam_answers SET awarded_marks=?, graded_by=?, graded_at=? WHERE id=?",
                                (val, actor["id"], now_str(), aid))
            for aid, text in comment_changes.items():
                self.db.execute("UPDATE exam_answers SET grader_comment=? WHERE id=?", (text, aid))
            if not changed:
                return r["final_score"]
            score, pending = self._answers_score(r)
            kind = "manual_grading" if first_grading_only else "question_marks"
            status = "pending_manual" if pending else ("reviewed" if first_grading_only and
                                                       r["grading_status"] != "adjusted" else "adjusted")
            return self._apply(actor, r, score, kind, reason or "Manual grading of subjective answers",
                               status=status, pending=pending)

    def set_score(self, actor, result_id, new_score, reason):
        require_role(actor, "admin", "instructor")
        reason = self._reason(reason)
        with self.db.transaction():
            r = self._load(actor, result_id)
            if r["pending_count"]:
                raise ValidationError("Grade the pending subjective answers before overriding the total score.")
            value = to_float(new_score, "New score", 0, float(r["total_marks"]))
            if abs(value - float(r["final_score"])) < 1e-9:
                raise ValidationError("The new score is the same as the current score.")
            return self._apply(actor, r, value, "manual_score", reason)

    def restore_original(self, actor, result_id, reason):
        """Restore automatic marks for objective answers (manual essay marks are kept)."""
        require_role(actor, "admin", "instructor")
        reason = self._reason(reason)
        with self.db.transaction():
            r = self._load(actor, result_id)
            self.db.execute("UPDATE exam_answers SET awarded_marks = auto_marks WHERE attempt_id=? AND needs_manual=0",
                            (r["attempt_id"],))
            score, pending = self._answers_score(r)
            if abs(score - float(r["final_score"])) < 1e-6 and r["grading_status"] != "adjusted":
                raise ValidationError("This result already shows the original automatic marks.")
            return self._apply(actor, r, score, "restore_original", reason,
                               status="pending_manual" if pending else "reviewed", pending=pending)

    def mark_reviewed(self, actor, result_id):
        require_role(actor, "admin", "instructor")
        r = self._load(actor, result_id)
        if r["grading_status"] == "pending_manual":
            raise ValidationError("Subjective answers are still waiting for manual grading.")
        if r["grading_status"] == "auto":
            self.db.execute("UPDATE results SET grading_status='reviewed', graded_by=?, graded_at=? WHERE id=?",
                            (actor["id"], now_str(), result_id))
            self.logs.log(actor, "SUBMISSION_REVIEWED", "result", result_id, r["exam_title"])

    def save_feedback(self, actor, result_id, feedback, released):
        require_role(actor, "admin", "instructor")
        with self.db.transaction():
            r = self._load(actor, result_id)
            feedback = clean(feedback, 4000)
            self.db.execute("UPDATE results SET feedback=?, released=? WHERE id=?",
                            (feedback, 1 if released else 0, result_id))
            self.logs.log(actor, "FEEDBACK_SAVED", "result", result_id, "released=%s" % ("yes" if released else "no"))
            if released and (not r["released"] or feedback != r["feedback"]):
                self.notify.push(r["student_id"], "Result & feedback available",
                                 "Your instructor released feedback for %s." % r["exam_title"], "success")

    def set_released(self, actor, result_id, released):
        r = self._load(actor, result_id)
        self.save_feedback(actor, result_id, r["feedback"], released)

    def history(self, actor, result_id=None, exam_id=None):
        require_role(actor, "admin", "instructor")
        sql = ("SELECT g.*, r.exam_id, r.student_id, r.total_marks, e.title AS exam_title, e.creator_id, "
               "s.full_name AS student_name, COALESCE(i.full_name, 'Deleted user') AS instructor_name "
               "FROM grade_adjustments g JOIN results r ON r.id = g.result_id JOIN exams e ON e.id = r.exam_id "
               "JOIN users s ON s.id = r.student_id LEFT JOIN users i ON i.id = g.instructor_id WHERE 1=1")
        params = []
        if result_id:
            self._load(actor, result_id)
            sql += " AND g.result_id=?"
            params.append(result_id)
        if exam_id:
            sql += " AND r.exam_id=?"
            params.append(exam_id)
        if actor["role"] == "instructor" and not actor.get("full_access"):
            sql += " AND e.creator_id=?"
            params.append(actor["id"])
        return self.db.query(sql + " ORDER BY g.id DESC", params)

    def list_results(self, actor, exam_id=None, search="", status="All", student_id=None, course_id=None):
        sql = self.RESULT_SQL + "WHERE 1=1"
        params = []
        role = actor["role"]
        if role == "student":
            sql += " AND r.student_id=?"
            params.append(actor["id"])
        elif role == "instructor":
            if not actor.get("full_access"):
                sql += " AND e.creator_id=?"
                params.append(actor["id"])
        elif role != "admin":
            raise PermissionDenied("Not allowed.")
        if exam_id:
            sql += " AND r.exam_id=?"
            params.append(exam_id)
        if course_id:
            sql += " AND e.course_id=?"
            params.append(course_id)
        if student_id and role != "student":
            sql += " AND r.student_id=?"
            params.append(student_id)
        if search:
            sql += " AND (u.full_name LIKE ? OR u.username LIKE ? OR u.student_number LIKE ? OR e.title LIKE ?)"
            params += ["%" + search + "%"] * 4
        if status and status != "All":
            key = {v: k for k, v in GRADING_LABELS.items()}.get(status, status)
            sql += " AND r.grading_status=?"
            params.append(key)
        rows = self.db.query(sql + " ORDER BY r.submitted_at DESC, r.id DESC", params)
        if role == "student":
            for r in rows:
                for k in ("clock_anomalies", "creator_id"):
                    r.pop(k, None)
                if not r["released"]:
                    for key in ("final_score", "percentage", "letter_grade", "passed", "auto_score", "correct_count",
                                "incorrect_count", "unanswered_count", "pending_marks"):
                        r[key] = None
                    r["feedback"] = ""
        return rows

    def leaderboard(self, actor, exam_id=None):
        mode = self.settings.get("leaderboard_mode", "full")
        if actor["role"] == "student" and mode == "hidden":
            raise QMSError("The leaderboard has been disabled by the administrator.")
        sql = ("SELECT r.*, e.title AS exam_title, u.full_name AS student_name FROM results r "
               "JOIN exams e ON e.id = r.exam_id JOIN users u ON u.id = r.student_id WHERE 1=1")
        params = []
        if actor["role"] == "instructor" and not actor.get("full_access"):
            sql += " AND e.creator_id=?"
            params.append(actor["id"])
        if actor["role"] == "student":
            courses = sorted(self.access.enrolled(actor["id"]))
            if not courses:
                return []
            sql += " AND r.released=1 AND r.is_provisional=0 AND e.course_id IN (%s)" % ",".join("?" * len(courses))
            params += courses
        if exam_id:
            sql += " AND r.exam_id=?"
            params.append(exam_id)
        best = {}
        for r in self.db.query(sql, params):
            key = (r["student_id"], r["exam_id"])
            cur = best.get(key)
            if cur is None or (r["final_score"], -self._ts(r)) > (cur["final_score"], -self._ts(cur)):
                best[key] = r
        rows = []
        if exam_id:
            for r in best.values():
                rows.append({"student_id": r["student_id"], "name": r["student_name"], "exam": r["exam_title"],
                             "score": r["final_score"], "total": r["total_marks"], "percentage": r["percentage"],
                             "grade": r["letter_grade"], "submitted_at": r["submitted_at"], "exams": 1})
        else:
            agg = {}
            for r in best.values():
                a = agg.setdefault(r["student_id"], {"student_id": r["student_id"], "name": r["student_name"],
                                                     "pcts": [], "score": 0.0, "total": 0.0, "last": ""})
                a["pcts"].append(r["percentage"])
                a["score"] += r["final_score"]
                a["total"] += r["total_marks"]
                a["last"] = max(a["last"], r["submitted_at"])
            for a in agg.values():
                pct = round(sum(a["pcts"]) / len(a["pcts"]), 2)
                rows.append({"student_id": a["student_id"], "name": a["name"], "exam": "%d examination(s)"
                             % len(a["pcts"]), "score": round(a["score"], 2), "total": round(a["total"], 2),
                             "percentage": pct, "grade": letter_grade(pct), "submitted_at": a["last"],
                             "exams": len(a["pcts"])})
        rows.sort(key=lambda x: (-x["percentage"], -x["score"], x["submitted_at"] or "", x["name"].lower()))
        prev = None
        for i, row in enumerate(rows):
            key = (row["percentage"], row["score"])
            row["rank"] = rows[i - 1]["rank"] if prev == key else i + 1
            prev = key
            row["is_me"] = actor["role"] == "student" and row["student_id"] == actor["id"]
            if actor["role"] == "student":
                if not row["is_me"] and mode == "initials":
                    row["name"] = initials(row["name"]) + "."
                if not row["is_me"]:
                    row.pop("student_id")
            if row.get("is_me"):
                row["name"] += "  (You)"
        return rows

    @staticmethod
    def _ts(r):
        dt = parse_ts(r["submitted_at"])
        return dt.timestamp() if dt else 0


class StatsService:
    def __init__(self, db, exams, grading, access, courses):
        self.db = db
        self.exams = exams
        self.grading = grading
        self.access = access
        self.courses = courses

    def admin(self, actor):
        require_role(actor, "admin")
        exams = self.exams.list(actor)
        res = self.db.one("SELECT AVG(percentage) AS a, COUNT(*) AS n, SUM(passed) AS p FROM results")
        return {"students": self.db.scalar("SELECT COUNT(*) FROM users WHERE role='student'", default=0),
                "instructors": self.db.scalar("SELECT COUNT(*) FROM users WHERE role='instructor'", default=0),
                "courses": self.db.scalar("SELECT COUNT(*) FROM courses", default=0),
                "exams": len(exams),
                "active": sum(1 for e in exams if e["eff_status"] in ("published", "active")),
                "completed": sum(1 for e in exams if e["eff_status"] in ("closed", "archived")),
                "attempts": self.db.scalar("SELECT COUNT(*) FROM exam_attempts", default=0),
                "avg": res["a"] or 0, "pass_rate": (res["p"] or 0) * 100.0 / res["n"] if res["n"] else 0}

    def instructor(self, actor):
        require_role(actor, "instructor", "admin")
        exams = self.exams.list(actor)
        ids = [e["id"] for e in exams]
        avg = None
        if ids:
            avg = self.db.scalar("SELECT AVG(percentage) FROM results WHERE exam_id IN (%s)" % ",".join("?" * len(ids)),
                                 ids)
        return {"courses": len(self.access.taught(actor["id"])) if actor["role"] == "instructor" else 0,
                "exams": len(exams), "drafts": sum(1 for e in exams if e["status"] == "draft"),
                "published": sum(1 for e in exams if e["status"] == "published"),
                "active": sum(1 for e in exams if e["eff_status"] in ("published", "active")),
                "completed": sum(1 for e in exams if e["eff_status"] in ("closed", "archived")),
                "submissions": sum(e["submission_count"] for e in exams), "avg": avg or 0,
                "pending": len(self.grading.list_results(actor, status="Pending review")) +
                len(self.grading.list_results(actor, status="Awaiting manual grading")),
                "manual": len(self.grading.list_results(actor, status="Awaiting manual grading"))}

    def student(self, actor):
        require_role(actor, "student")
        available = self.exams.available_for_student(actor)
        results = self.grading.list_results(actor)
        released = [r for r in results if r["released"]]
        latest = released[0] if released else None
        return {"courses": len(self.access.enrolled(actor["id"])),
                "available": sum(1 for e in available if e["can_start"] or e["running_attempt"]),
                "completed": len({r["exam_id"] for r in results}),
                "pending": sum(1 for e in available if e["can_start"] and e["attempts_used"] == 0),
                "avg": (sum(r["percentage"] for r in released) / len(released)) if released else 0,
                "latest": latest}

    def grade_distribution(self, actor):
        dist = {g: 0 for g in "ABCF"}
        for r in self.grading.list_results(actor):
            if r.get("letter_grade") in dist:
                dist[r["letter_grade"]] += 1
        return dist


class SystemService:
    def __init__(self, db, settings):
        self.db = db
        self.settings = settings

    def info(self, actor):
        require_role(actor, "admin")
        size = None
        if self.db.dialect == "sqlite" and __import__("os").path.exists(self.db.path):
            size = __import__("os").path.getsize(self.db.path) / 1024.0
        return {"app": "%s %s" % (APP_NAME, APP_VERSION), "database": self.db.description,
                "dialect": self.db.dialect, "size_kb": size, "schema": self.db.schema_version(),
                "tables": self.db.table_counts(), "ocr": ocr_status(), "microsoft": MicrosoftConfig.from_env().status(),
                "demo": self.settings.is_demo(), "export_dir": CFG.export_dir}

    def backup(self, actor):
        require_role(actor, "admin")
        import os
        os.makedirs(CFG.export_dir, exist_ok=True)
        target = os.path.join(CFG.export_dir, "qms_backup_%s.db" % now_dt().strftime("%Y%m%d_%H%M%S"))
        self.db.backup(target)
        return target

    def status(self):
        """Public, non-sensitive facts used by the login screen."""
        return {"demo": self.settings.is_demo(), "microsoft": MicrosoftConfig.from_env().status(),
                "ocr": ocr_status()["available"], "version": APP_VERSION, "server_time": now_str()}


class Services:
    """Wires every service to one database."""
    remote = False

    def __init__(self, db):
        self.db = db
        self.logs = ActivityLogService(db)
        self.notify = NotificationService(db)
        self.settings = SettingsService(db, self.logs)
        self.access = Access(db)
        self.auth = AuthService(db, self.logs, self.settings)
        self.users = UserService(db, self.logs, self.notify, self.access)
        self.courses = CourseService(db, self.logs, self.notify, self.access)
        self.questions = QuestionService(db, self.logs, self.access)
        self.exams = ExamService(db, self.logs, self.notify, self.access, self.questions)
        self.forms = FormService(db, self.logs, self.exams, self.questions)
        self.attempts = AttemptService(db, self.logs, self.notify, self.exams, self.forms, self.questions)
        self.exams.attempts, self.exams.forms = self.attempts, self.forms
        self.grading = GradingService(db, self.logs, self.notify, self.settings, self.exams, self.access)
        self.stats = StatsService(db, self.exams, self.grading, self.access, self.courses)
        self.imports = ImportService(db, self.logs, self.access, self.questions)
        self.reports = ReportService(self)
        self.system = SystemService(db, self.settings)


# =============================================================================
# qms/rpc.py
# =============================================================================
"""Client/server bridge.

The desktop client can run against a local database (Services) or against the
central QMS PRO server (RemoteServices). Both expose the same API, so every screen
works unchanged in both modes. The server only executes methods listed in
RPC_METHODS and always injects the authenticated user itself - a client can never
choose whose identity a call runs under.
"""
import os
import json
import base64
import urllib.request
import urllib.error
from datetime import datetime


POL_ACTOR, POL_FILE, POL_PUBLIC = "actor", "file", "public"   # policies
RPC_METHODS = {}
for _svc, _names in {
    "auth": "me logout change_password",
    "logs": "list actions for_user",
    "notify": "list unread_count mark_all_read",
    "settings": "set user_prefs set_user",
    "users": "list get create bulk_import update set_active reset_password delete set_full_access",
    "courses": "list get create update set_active delete instructors set_instructors students enroll "
               "enroll_identifiers unenroll",
    "questions": "list get topics save verify delete move",
    "exams": "list get questions_for assignments save publish open_now close archive duplicate delete "
             "release_results release_answer_key monitor statistics available_for_student check_publish",
    "forms": "generate regenerate_form move forms approve assignments assign assign_remaining",
    "attempts": "start view save_answer set_flag set_current heartbeat record_focus focus_events leave submit "
                "finalize_mine result_for_attempt running_for_student list_for_student",
    "grading": "detail adjust_question_marks set_score restore_original mark_reviewed save_feedback set_released "
               "history list_results leaderboard",
    "stats": "admin instructor student grade_distribution",
    "imports": "ocr_status preview_text analyze_text analyze_pdf batches batch add_question approve_pool delete_batch",
    "reports": "dataset",
    "system": "info",
}.items():
    for _n in _names.split():
        RPC_METHODS["%s.%s" % (_svc, _n)] = POL_ACTOR
for _n in ("export student_results exam_results leaderboard instructor_statistics adjustments activity_logs_filtered "
           "exam_summary_txt student_result_txt performance_txt").split():
    RPC_METHODS["reports.%s" % _n] = POL_FILE
RPC_METHODS["system.backup"] = POL_FILE
RPC_METHODS["settings.get"] = "authenticated"
RPC_METHODS["system.status"] = POL_PUBLIC
RPC_METHODS["auth.demo_microsoft_accounts"] = POL_PUBLIC

ERRORS = {"QMSError": QMSError, "ValidationError": ValidationError, "PermissionDenied": PermissionDenied,
          "AttemptClosed": AttemptClosed}


def encode(obj):
    if isinstance(obj, datetime):
        return {"$dt": obj.strftime(TS_FMT)}
    if isinstance(obj, (bytes, bytearray)):
        return {"$b64": base64.b64encode(bytes(obj)).decode("ascii")}
    if isinstance(obj, dict):
        return {str(k): encode(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [encode(v) for v in obj]
    return obj


def decode(obj):
    if isinstance(obj, dict):
        if set(obj) == {"$dt"}:
            return datetime.strptime(obj["$dt"], TS_FMT)
        if set(obj) == {"$b64"}:
            return base64.b64decode(obj["$b64"])
        return {k: decode(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [decode(v) for v in obj]
    return obj


class RemoteClient:
    """Minimal HTTP JSON client (standard library only)."""

    def __init__(self, base_url, timeout=60):
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.token = None

    def request(self, path, payload=None, method="POST"):
        data = json.dumps(encode(payload or {})).encode("utf-8") if method == "POST" else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            try:
                body = json.loads(exc.read().decode("utf-8"))
            except ValueError:
                body = {}
            err = body.get("error") or {}
            if exc.code == 401:
                self.token = None
                raise QMSError(err.get("message") or "Your session has expired. Please sign in again.")
            raise ERRORS.get(err.get("type"), QMSError)(err.get("message") or "The server rejected the request "
                                                                               "(HTTP %d)." % exc.code)
        except (urllib.error.URLError, OSError) as exc:
            log.warning("Server unreachable: %s", exc)
            raise QMSError("Cannot reach the QMS PRO server at %s. Check the network connection and server address."
                           % self.base)
        return decode(body.get("result"))

    def call(self, method, args, kwargs):
        return self.request("/api/rpc", {"method": method, "args": list(args), "kwargs": kwargs})


class _AuthProxy:
    def __init__(self, client, remote):
        self.client, self.remote = client, remote

    def login(self, username, password):
        out = self.client.request("/api/auth/login", {"username": username, "password": password})
        self.client.token = out["token"]
        return out["user"]

    def login_microsoft_demo(self, email):
        out = self.client.request("/api/auth/microsoft/demo", {"email": email})
        self.client.token = out["token"]
        return out["user"]

    def login_microsoft_token(self, id_token):
        out = self.client.request("/api/auth/microsoft/token", {"id_token": id_token})
        self.client.token = out["token"]
        return out["user"]

    def logout(self, actor=None):
        try:
            self.client.request("/api/auth/logout", {})
        finally:
            self.client.token = None

    def __getattr__(self, name):
        return _Proxy(self.client, "auth").__getattr__(name)


class _Proxy:
    def __init__(self, client, service):
        self.client, self.service = client, service

    def __getattr__(self, name):
        full = "%s.%s" % (self.service, name)
        policy = RPC_METHODS.get(full)
        if policy is None:
            raise AttributeError("%s is not available in server mode." % full)

        def call(*args, **kwargs):
            if policy in (POL_ACTOR, POL_FILE):
                args = args[1:]  # the server injects the authenticated user
            result = self.client.call(full, args, kwargs)
            if policy == POL_FILE and isinstance(result, dict) and "name" in result:
                os.makedirs(CFG.export_dir, exist_ok=True)
                path = os.path.join(CFG.export_dir, os.path.basename(result["name"]))
                with open(path, "wb") as fh:
                    fh.write(result["data"])
                return path
            return result
        return call


class RemoteServices:
    """Same surface as Services, backed by the central server."""
    remote = True

    def __init__(self, base_url):
        self.client = RemoteClient(base_url)
        self.auth = _AuthProxy(self.client, self)
        self.server_url = base_url

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return _Proxy(self.client, name)

    def health(self):
        return self.client.request("/api/health", method="GET")


# =============================================================================
# qms/server.py
# =============================================================================
"""Central QMS PRO REST server (FastAPI).

All university users connect their QMS PRO desktop clients to this server, so they
share one central database (PostgreSQL recommended, SQLite possible for a small pilot).
Authentication, role checks, course isolation, exam timing and grading all run here.

Run:  python server.py --host 0.0.0.0 --port 8000
"""
import os
import time
import hashlib
import secrets
import threading
from collections import defaultdict, deque


try:
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse
except ImportError:  # pragma: no cover
    FastAPI = None


class SessionStore:
    """Opaque bearer tokens; only their SHA-256 hash is stored in the database."""

    def __init__(self, db, svc):
        self.db, self.svc = db, svc

    @staticmethod
    def _hash(token):
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create(self, user, method, client=""):
        token = secrets.token_urlsafe(32)
        self.db.insert("INSERT INTO sessions (token_hash, user_id, auth_method, client, created_at, expires_at, "
                       "last_seen) VALUES (?,?,?,?,?,?,?)",
                       (self._hash(token), user["id"], method, client[:120], now_str(),
                        to_str(now_dt() + timedelta(hours=CFG.session_hours)), now_str()))
        return token

    def actor(self, token):
        if not token:
            return None
        row = self.db.one("SELECT * FROM sessions WHERE token_hash=?", (self._hash(token),))
        if not row or parse_ts(row["expires_at"]) < now_dt():
            return None
        user = self.db.one("SELECT * FROM users WHERE id=?", (row["user_id"],))
        if not user or not user["is_active"]:
            return None
        self.db.execute("UPDATE sessions SET last_seen=? WHERE id=?", (now_str(), row["id"]))
        return self.svc.auth._profile(user["id"])   # fresh role/permissions from the database every request

    def revoke(self, token):
        self.db.execute("DELETE FROM sessions WHERE token_hash=?", (self._hash(token or ""),))

    def purge(self):
        self.db.execute("DELETE FROM sessions WHERE expires_at < ?", (now_str(),))


class RateLimiter:
    def __init__(self, limit=10, window=60):
        self.limit, self.window = limit, window
        self.hits = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key):
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True


def error_response(exc):
    status = 403 if isinstance(exc, PermissionDenied) else 400
    return JSONResponse({"error": {"type": type(exc).__name__, "message": str(exc)}}, status_code=status)


def create_app(db=None, start_background=True):
    if FastAPI is None:
        raise RuntimeError("The server needs FastAPI and uvicorn: pip install -r requirements.txt")
    if db is None:
        os.makedirs(CFG.data_dir, exist_ok=True)
        db = Database()
        db.connect()
        db.migrate()
        db.seed()
    svc = Services(db)
    sessions = SessionStore(db, svc)
    limiter = RateLimiter(limit=10, window=60)
    app = FastAPI(title="QMS PRO API", version="2.0.0", docs_url=None, redoc_url=None)
    app.state.db, app.state.svc, app.state.sessions = db, svc, sessions
    max_body = int((CFG.max_upload_mb * 1.4 + 2) * 1024 * 1024)

    def token_of(request):
        auth = request.headers.get("authorization", "")
        return auth[7:].strip() if auth.lower().startswith("bearer ") else ""

    async def body_of(request):
        if int(request.headers.get("content-length") or 0) > max_body:
            raise ValidationError("The request is too large.")
        raw = await request.body()
        if len(raw) > max_body:
            raise ValidationError("The request is too large.")
        import json
        try:
            return decode(json.loads(raw.decode("utf-8") or "{}"))
        except ValueError:
            raise ValidationError("Malformed request.")

    def issue(user, method, request):
        token = sessions.create(user, method, request.headers.get("user-agent", ""))
        return JSONResponse({"result": encode({"token": token, "user": user})})

    @app.get("/api/health")
    def health():
        return {"result": {"status": "ok", "version": "2.0.0", "server_time": now_str(),
                           "database": db.dialect}}

    @app.post("/api/auth/login")
    async def login(request: Request):
        ip = request.client.host if request.client else "?"
        try:
            body = await body_of(request)
            if not limiter.allow("login:" + ip):
                return JSONResponse({"error": {"type": "QMSError", "message": "Too many login attempts. Wait a "
                                                                             "minute and try again."}},
                                    status_code=429)
            with db.lock:
                user = svc.auth.login(body.get("username", ""), body.get("password", ""))
            return issue(user, "password", request)
        except QMSError as exc:
            return error_response(exc)

    @app.post("/api/auth/microsoft/demo")
    async def ms_demo(request: Request):
        try:
            body = await body_of(request)
            with db.lock:
                user = svc.auth.login_microsoft_demo(body.get("email", ""))
            return issue(user, "microsoft_demo", request)
        except QMSError as exc:
            return error_response(exc)

    @app.post("/api/auth/microsoft/token")
    async def ms_token(request: Request):
        try:
            body = await body_of(request)
            if not limiter.allow("ms:" + (request.client.host if request.client else "?")):
                return JSONResponse({"error": {"type": "QMSError", "message": "Too many attempts."}}, status_code=429)
            with db.lock:
                user = svc.auth.login_microsoft_token(body.get("id_token", ""))
            return issue(user, "microsoft", request)
        except QMSError as exc:
            return error_response(exc)

    @app.post("/api/auth/logout")
    def logout(request: Request):
        token = token_of(request)
        with db.lock:
            actor = sessions.actor(token)
            if actor:
                svc.auth.logout(actor)
            sessions.revoke(token)
        return {"result": True}

    @app.post("/api/rpc")
    async def rpc(request: Request):
        try:
            body = await body_of(request)
            method = body.get("method", "")
            policy = RPC_METHODS.get(method)
            if policy is None:
                return JSONResponse({"error": {"type": "PermissionDenied", "message": "Unknown method."}},
                                    status_code=404)
            args, kwargs = list(body.get("args") or []), dict(body.get("kwargs") or {})
            service, name = method.split(".", 1)
            with db.lock:
                actor = None
                if policy != "public":
                    actor = sessions.actor(token_of(request))
                    if actor is None:
                        return JSONResponse({"error": {"type": "QMSError", "message": "Please sign in again."}},
                                            status_code=401)
                fn = getattr(getattr(svc, service), name)
                result = fn(actor, *args, **kwargs) if policy in ("actor", "file") else fn(*args, **kwargs)
                if policy == "file":
                    with open(result, "rb") as fh:
                        result = {"name": os.path.basename(result), "data": fh.read()}
            return JSONResponse({"result": encode(result)})
        except QMSError as exc:
            return error_response(exc)
        except TypeError as exc:
            log.warning("Bad RPC arguments: %s", exc)
            return JSONResponse({"error": {"type": "ValidationError", "message": "Invalid request arguments."}},
                                status_code=400)
        except Exception:
            log.exception("RPC failure")
            return JSONResponse({"error": {"type": "QMSError", "message": "Internal server error. The administrator "
                                                                         "can find details in the server log."}},
                                status_code=500)

    if start_background:
        def housekeeping():
            while True:
                time.sleep(30)
                try:
                    with db.lock:
                        svc.attempts.finalize_expired()
                        sessions.purge()
                except Exception:
                    log.exception("Housekeeping failed")
        threading.Thread(target=housekeeping, daemon=True, name="qms-housekeeping").start()
    return app


# =============================================================================
# qms/seed.py
# =============================================================================
"""Repeatable DEMO environment (separate database file: qms_demo.db).

Everything is created through the normal services - exactly as the people involved
would do it in the application - so the demo shows the real workflow:
import -> instructor sets answer keys -> forms -> publish -> attempts -> grading.
All demo records are flagged is_demo=1 and the environment shows a DEMO banner.
"""


DEMO_PASSWORD = "Demo12345"
DEMO_ACCOUNTS = [
    # username, role, full name, email, extra
    ("demo.admin", "admin", "Demo Administrator", "admin@demo.qms.edu", {}),
    ("dr.ahmed", "instructor", "Ahmed Hassan", "ahmed.hassan@demo.qms.edu",
     {"title": "Dr.", "department": "Computer Engineering"}),
    ("dr.sara", "instructor", "Sara Ali", "sara.ali@demo.qms.edu", {"title": "Dr.", "department": "Information Systems"}),
    ("student.omar", "student", "Omar Khaled", "omar.khaled@demo.qms.edu",
     {"student_number": "D-1001", "program": "Computer Engineering"}),
    ("student.layla", "student", "Layla Mahmoud", "layla.mahmoud@demo.qms.edu",
     {"student_number": "D-1002", "program": "Information Systems"}),
]

ENGLISH_EXAM = """CS101 Midterm Examination - Python Fundamentals
Instructions: Answer all questions. The marks of each question are shown in brackets.

Section A: Multiple Choice
1. Which keyword defines a function in Python? (1 mark)
A) func
B) def
C) define
D) lambda
2. What is the output of print(type(3.0))? (1 mark)
A) <class 'int'>
B) <class 'float'>
C) <class 'str'>
D) <class 'double'>
3. Which data type is immutable? (1 mark)
A) list
B) dict
C) tuple
D) set
4. What does len([1, 2, 3]) return? (1 mark)
A) 2
B) 3
C) 4
D) 6
5. Which operator performs floor division? (1 mark)
A) /
B) //
C) %
D) **
6. Which statement exits a loop immediately? (1 mark)
A) stop
B) exit
C) break
D) pass
Section B: True or False
7. A Python list can contain items of different types. (True/False) (1 mark)
8. A tuple can be modified after it is created. (True/False) (1 mark)
Section C: Short answer and essay
9. The built-in function that converts the string "42" to an integer is ________. (2 marks)
10. Explain the difference between a list and a tuple and give one use case for each. (4 marks)
"""
ENGLISH_KEYS = {1: 1, 2: 1, 3: 2, 4: 1, 5: 1, 6: 2, 7: 0, 8: 1}

ARABIC_EXAM = """اختبار منتصف الفصل - نظم المعلومات الإدارية
تعليمات: أجب عن جميع الأسئلة.

السؤال الأول: اختر الإجابة الصحيحة
١. ما المكوّن الذي يخزن البيانات بشكل دائم في نظام المعلومات؟
أ) المعالج
ب) قاعدة البيانات
ج) الشاشة
د) لوحة المفاتيح
٢. أي مما يلي يُعد نظاماً لدعم القرار؟
أ) DSS
ب) TPS
ج) CPU
د) RAM
٣. ما وظيفة الشبكة في نظام المعلومات؟
أ) طباعة التقارير فقط
ب) ربط الأجهزة وتبادل البيانات
ج) تخزين الكهرباء
د) تصميم الشعارات
٤. البيانات بعد معالجتها وتنظيمها تسمى:
أ) معلومات
ب) أوامر
ج) ملفات مؤقتة
د) أخطاء
السؤال الثاني: ضع علامة صح أو خطأ
٥. نظام معالجة المعاملات يدعم العمليات اليومية للمؤسسة.
٦. البيانات والمعلومات لهما المعنى نفسه دائماً.
٧. النسخ الاحتياطي يقلل من خطر فقدان البيانات.
السؤال الثالث: أجب عما يلي
٨. اشرح دور نظم المعلومات في دعم اتخاذ القرار. (٣ درجات)
"""
ARABIC_KEYS = {1: 1, 2: 0, 3: 1, 4: 0, 5: 0, 6: 1, 7: 0}


def _set_keys(svc, actor, batch_id, keys, extra=None):
    """The instructor's own answer-key decisions, applied through the normal editor API."""
    extra = extra or {}
    for q in svc.questions.list(actor, status="All", batch_id=batch_id):
        number = int(q["source_number"])
        data = {"question_type": q["question_type"], "question_text": q["question_text"], "topic": q["topic"],
                "section": q["section"], "difficulty": "Medium", "marks": q["marks"],
                "options": [{"id": o["id"], "text": o["option_text"], "is_correct": i == keys.get(number)}
                            for i, o in enumerate(q["options"])]}
        data.update(extra.get(number, {}))
        svc.questions.save(actor, q["id"], data, verify=True)


def _answer_all(svc, student, attempt_id, plan):
    """plan(position, snapshot) -> answer to save."""
    for row in svc.db.query("SELECT position, question_snapshot FROM exam_answers WHERE attempt_id=?", (attempt_id,)):
        answer = plan(row["position"], jload(row["question_snapshot"], {}))
        if answer is not None:
            svc.attempts.save_answer(student, attempt_id, row["position"], answer)


def seed_demo(svc):
    """Create the demo environment once (idempotent)."""
    if svc.settings.is_demo() and svc.db.one("SELECT id FROM users WHERE username='dr.ahmed'"):
        return False
    db = svc.db
    root = svc.auth._profile(db.scalar("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1"))
    db.execute("INSERT INTO settings (key, value) VALUES ('demo_environment','1') "
               "ON CONFLICT(key) DO UPDATE SET value='1'")
    ids = {}
    for username, role, name, email, extra in DEMO_ACCOUNTS:
        ids[username] = svc.users.create(root, role, dict(extra, username=username, full_name=name, email=email,
                                                         password=DEMO_PASSWORD, is_demo=True))
    db.execute("UPDATE users SET is_demo=1, email='student@demo.qms.edu' WHERE username='Student'")
    users = {u: svc.auth._profile(i) for u, i in ids.items()}
    admin = users["demo.admin"]
    cs = svc.courses.create(admin, {"code": "CS101", "name": "Introduction to Python Programming",
                                    "department": "Computer Engineering", "semester": "Fall 2026", "is_demo": True})
    isys = svc.courses.create(admin, {"code": "IS210", "name": "نظم المعلومات الإدارية (Management Information Systems)",
                                      "department": "Information Systems", "semester": "Fall 2026", "is_demo": True})
    db.execute("UPDATE courses SET is_demo=1")
    svc.courses.set_instructors(admin, cs, [ids["dr.ahmed"]])
    svc.courses.set_instructors(admin, isys, [ids["dr.sara"]])
    default_student = db.scalar("SELECT id FROM users WHERE username='Student'")
    svc.courses.enroll(admin, cs, [ids["student.omar"], ids["student.layla"], default_student])
    svc.courses.enroll(admin, isys, [ids["student.omar"]])

    # ---- Instructor A: imports an English exam, sets every answer key, generates 2 forms (same questions)
    dra = users["dr.ahmed"]
    batch = svc.imports.analyze_text(dra, cs, ENGLISH_EXAM)
    _set_keys(svc, dra, batch, ENGLISH_KEYS, {
        9: {"accepted_answers": ["int", "int()"], "grading_rule": "exact"},
        10: {"model_answer": "Lists are mutable (e.g. a shopping cart); tuples are immutable (e.g. coordinates).",
             "rubric": "2 marks: mutability difference. 1 mark each: a valid use case for list and tuple."}})
    pool = svc.imports.approve_pool(dra, batch)
    base = {"title": "CS101 Midterm - Python Fundamentals", "course_id": cs, "category": "Midterm",
            "description": "Official midterm examination (demo).", "instructions": "Answer all questions.",
            "duration_minutes": 30, "total_marks": 14, "pass_percentage": 60, "max_attempts": 1,
            "randomize_questions": True, "randomize_options": True, "show_results": True, "allow_review": True,
            "show_correct_answers": True, "show_question_feedback": True, "answer_key_release": "immediate",
            "focus_monitoring": True, "auto_submit": True}
    marks = {q["id"]: q["marks"] for q in svc.questions.list(dra, status="All", batch_id=batch)}
    exam_a = svc.exams.save(dra, None, base, [(qid, marks[qid]) for qid in pool], True, [])
    svc.forms.generate(dra, exam_a, "same", count=2, policy="balanced")
    svc.forms.approve(dra, exam_a)
    svc.exams.publish(dra, exam_a)

    # ---- Instructor B: imports an Arabic exam, keys, 3 forms drawn from the pool (balanced by section)
    drb = users["dr.sara"]
    batch_b = svc.imports.analyze_text(drb, isys, ARABIC_EXAM)
    _set_keys(svc, drb, batch_b, ARABIC_KEYS, {8: {"model_answer": "توفر المعلومات الدقيقة في الوقت المناسب "
                                                                   "وتساعد على تحليل البدائل."}})
    pool_b = svc.imports.approve_pool(drb, batch_b)
    marks_b = {q["id"]: q["marks"] for q in svc.questions.list(drb, status="All", batch_id=batch_b)}
    exam_b = svc.exams.save(drb, None, dict(base, title="اختبار منتصف الفصل - نظم المعلومات", course_id=isys,
                                            total_marks=10, instructions="أجب عن جميع الأسئلة."),
                            [(qid, marks_b[qid]) for qid in pool_b], True, [])
    svc.forms.generate(drb, exam_b, "pool", count=3, per_form=6, balance={"section": True, "equal_marks": True})
    svc.forms.approve(drb, exam_b)
    svc.exams.publish(drb, exam_b)
    db.execute("UPDATE exams SET is_demo=1")

    # ---- Student attempts (Omar: both exams; default Student: CS101). Layla is assigned a form but not started.
    omar = users["student.omar"]

    def omar_plan(pos, snap):
        correct = [o["key"] for o in snap["options"] if o.get("correct")]
        if snap["type"] == "short":
            return {"text": "int"}
        if snap["type"] == "essay":
            return {"text": "A list can change after creation, a tuple cannot. Lists suit growing collections; "
                            "tuples suit fixed records such as coordinates."}
        if pos == 2:   # one deliberate mistake
            return next(o["key"] for o in snap["options"] if not o.get("correct"))
        return correct[0] if correct else None
    att = svc.attempts.start(omar, exam_a)
    _answer_all(svc, omar, att, omar_plan)
    res_omar = svc.attempts.submit(omar, att)
    att_b = svc.attempts.start(omar, exam_b)
    _answer_all(svc, omar, att_b, lambda p, s: (s["options"][0]["key"] if s["type"] != "essay" else
                                                 {"text": "تساعد نظم المعلومات المدير على اتخاذ قرار أفضل."}))
    svc.attempts.submit(omar, att_b)
    student = svc.auth._profile(default_student)
    att_s = svc.attempts.start(student, exam_a)
    _answer_all(svc, student, att_s, lambda p, s: (s["options"][-1]["key"] if s["options"] else
                                                    ({"text": "A tuple is fixed."} if s["type"] == "essay" else None)))
    svc.attempts.submit(student, att_s)
    # Instructor A grades Omar's essay -> final result recalculated (Student's essay stays pending).
    _r, answers = svc.grading.detail(dra, res_omar)
    essay = [a for a in answers if a["type"] == "essay"][0]
    svc.grading.adjust_question_marks(dra, res_omar, {essay["id"]: 3}, "",
                                      {essay["id"]: "Good comparison; the tuple use case needs more detail."})
    # A second import left in review so the answer-key review screen has work to show.
    svc.imports.analyze_text(dra, cs, "Quiz 2 - Loops\n1. Which loop repeats while a condition is true?\nA) for\n"
                                      "B) while\nC) repeat\nD) until\n2. range(3) produces how many numbers?\nA) 2\n"
                                      "B) 3\nC) 4\nD) 0\nAnswer: B\n3. Explain when to prefer a for loop.")
    svc.logs.log(admin, "DEMO_SEEDED", None, None, "Demo environment created")
    log.info("Demo environment created")
    return True


# =============================================================================
# qms/ui_kit.py
# =============================================================================
"""Tkinter UI toolkit: theme, animations, widgets, dialogs and toasts.

Every widget translates (English -> Arabic) and shapes its own text through
qms.i18n, and mirrors its layout when the interface language is Arabic (RTL).
"""
import math
import time
import random
import tkinter as tk
from tkinter import ttk
from tkinter import font as tkfont




def TF(template, *args):
    """Format first, then translate + shape (shaping a template would scramble its %s markers)."""
    return T(template % args)


BASE_COLORS = {
    "bg": "#0B1120", "bg2": "#111C30", "card": "#17243A", "primary": "#3B82F6", "purple": "#8B5CF6",
    "cyan": "#22D3EE", "success": "#22C55E", "warning": "#F59E0B", "danger": "#EF4444", "text": "#F8FAFC",
    "muted": "#94A3B8", "border": "#293A55", "input": "#0E1729", "hover": "#1F3050",
}
PALETTES = {
    "Midnight Blue": {},
    "Royal Violet": {"primary": "#8B5CF6", "purple": "#EC4899", "cyan": "#A5B4FC"},
    "Aurora Teal": {"primary": "#0EA5E9", "purple": "#14B8A6", "cyan": "#5EEAD4"},
}
C = dict(BASE_COLORS)


def apply_palette(name):
    C.clear()
    C.update(BASE_COLORS)
    C.update(PALETTES.get(name, {}))


def _rgb(color):
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def blend(a, b, t):
    t = max(0.0, min(1.0, t))
    ra, rb = _rgb(a), _rgb(b)
    return "#%02x%02x%02x" % tuple(int(ra[i] + (rb[i] - ra[i]) * t) for i in range(3))


def lighten(color, t=0.15):
    return blend(color, "#FFFFFF", t)


def status_color(status):
    return {"draft": C["muted"], "scheduled": C["cyan"], "published": C["primary"], "active": C["success"],
            "closed": C["warning"], "archived": "#64748B"}.get(status, C["muted"])


def grade_color(grade):
    return {"A": C["success"], "B": C["cyan"], "C": C["warning"], "F": C["danger"]}.get(grade, C["muted"])


class Fonts:
    family = "Helvetica"
    mono = "Courier"
    _cache = {}

    @classmethod
    def init(cls, root):
        cls._cache = {}  # Font objects belong to one Tk interpreter
        families = set(tkfont.families(root))
        for name in ("Segoe UI", "Inter", "SF Pro Text", "Helvetica Neue", "Ubuntu", "Noto Sans", "DejaVu Sans",
                     "Arial", "Helvetica"):
            if name in families:
                cls.family = name
                break
        for name in ("Cascadia Mono", "Consolas", "JetBrains Mono", "DejaVu Sans Mono", "Courier New"):
            if name in families:
                cls.mono = name
                break

    @classmethod
    def measure(cls, font, text):
        key = tuple(font)
        if key not in cls._cache:
            cls._cache[key] = tkfont.Font(family=font[0], size=font[1], weight=font[2] if len(font) > 2 else "normal")
        return cls._cache[key].measure(text)


def F(size, weight="normal"):
    """Pixel-sized font tuple (negative size = pixels, keeps canvas layouts stable)."""
    return (Fonts.family, -size, weight)


def FM(size, weight="normal"):
    return (Fonts.mono, -size, weight)


def bg_of(widget):
    try:
        return widget.cget("bg")
    except tk.TclError:
        return C["bg"]


class Motion:
    """Animation helpers built on after() - never blocks the GUI thread."""
    reduced = False

    @staticmethod
    def ease_out(t):
        return 1 - (1 - t) ** 3

    @staticmethod
    def ease_in_out(t):
        return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2

    @staticmethod
    def ease_back(t):
        c1, c3 = 1.70158, 2.70158
        return 1 + c3 * (t - 1) ** 3 + c1 * (t - 1) ** 2

    @classmethod
    def animate(cls, widget, duration, step, done=None, ease=None, force=False):
        """Call step(progress) for progress 0..1 over `duration` ms. Returns a cancel function."""
        ease = ease or cls.ease_out
        state = {"job": None, "dead": False}

        def finish():
            try:
                step(1.0)
                if done:
                    done()
            except tk.TclError:
                pass

        if (cls.reduced and not force) or duration <= 0:
            finish()
            return lambda: None
        start = time.monotonic()

        def tick():
            state["job"] = None
            if state["dead"]:
                return
            try:
                if not widget.winfo_exists():
                    return
                t = min(1.0, (time.monotonic() - start) * 1000.0 / duration)
                step(ease(t))
                if t < 1.0:
                    state["job"] = widget.after(16, tick)
                elif done:
                    done()
            except tk.TclError:
                return

        def cancel():
            state["dead"] = True
            if state["job"]:
                try:
                    widget.after_cancel(state["job"])
                except tk.TclError:
                    pass

        tick()
        return cancel


class Loop:
    """A single repeating after() loop bound to a widget (cannot accumulate)."""

    def __init__(self, widget, interval, fn):
        self.widget, self.interval, self.fn = widget, interval, fn
        self.job = None
        self.running = False

    def start(self):
        if not self.running:
            self.running = True
            self._schedule()
        return self

    def _schedule(self):
        try:
            self.job = self.widget.after(self.interval, self._run)
        except tk.TclError:
            self.running = False

    def _run(self):
        self.job = None
        if not self.running:
            return
        try:
            if not self.widget.winfo_exists():
                self.running = False
                return
            keep = self.fn()
        except tk.TclError:
            self.running = False
            return
        if keep is False:
            self.running = False
        elif self.running:
            self._schedule()

    def stop(self):
        self.running = False
        if self.job:
            try:
                self.widget.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None


def round_rect(cv, x1, y1, x2, y2, r=12, **kw):
    r = max(0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r, x2, y2 - r, x2, y2 - r,
           x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r,
           x1, y1 + r, x1, y1]
    return cv.create_polygon(pts, smooth=True, **kw)


def label(master, text="", size=13, weight="normal", color=None, bg=None, **kw):
    if "justify" not in kw and ("\n" in str(text or "") or kw.get("wraplength")):
        kw.setdefault("justify", D.JL)
    return tk.Label(master, text=T(text), font=F(size, weight), fg=color or C["text"], bg=bg or bg_of(master), **kw)


class Button(tk.Canvas):
    """Rounded canvas button with animated hover glow and press effect."""

    def __init__(self, master, text, command=None, kind="primary", width=None, height=38, icon=None,
                 font=None, radius=10, padx=18):
        self.base_bg = bg_of(master)
        self.font = font or F(13, "bold")
        self.text = ("%s  %s" % (T(text), icon) if is_rtl() else "%s  %s" % (icon, T(text))) if icon else T(text)
        self.padx = padx
        w = width or Fonts.measure(self.font, self.text) + padx * 2 + 6
        super().__init__(master, width=w, height=height, bg=self.base_bg, highlightthickness=0, bd=0,
                         cursor="hand2", takefocus=1)
        self.command, self.kind, self.radius = command, kind, radius
        self.enabled = True
        self._hover = 0.0
        self._pressed = False
        self._focus = False
        self._cancel = None
        self.bind("<Enter>", lambda e: self._set_hover(1))
        self.bind("<Leave>", lambda e: (self._set_hover(0), self._release_visual()))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Return>", lambda e: self.invoke())
        self.bind("<space>", lambda e: self.invoke())
        self.bind("<FocusIn>", lambda e: self._set_focus(True))
        self.bind("<FocusOut>", lambda e: self._set_focus(False))
        self.bind("<Configure>", lambda e: self._draw())
        self._draw()

    def _palette(self):
        k = self.kind
        solid = {"primary": C["primary"], "success": C["success"], "danger": C["danger"], "warning": C["warning"],
                 "purple": C["purple"], "cyan": C["cyan"]}
        if k in solid:
            base = solid[k]
            fg = "#0B1120" if k in ("warning", "cyan") else "#FFFFFF"
            return base, lighten(base, 0.14), fg, base, lighten(base, 0.35), True
        if k == "ghost":
            return self.base_bg, C["hover"], C["muted"], self.base_bg, C["border"], False
        return C["card"], C["hover"], C["text"], C["border"], C["primary"], False  # secondary

    def _draw(self):
        self.delete("all")
        w = max(self.winfo_width(), int(self.cget("width")))
        h = max(self.winfo_height(), int(self.cget("height")))
        if self.winfo_width() > 1:
            w = self.winfo_width()
        base, hover, fg, border, hborder, solid = self._palette()
        fill = blend(base, hover, self._hover)
        outline = blend(border, hborder, self._hover)
        if self._focus:
            outline = C["cyan"]
        if not self.enabled:
            fill = blend(base, self.base_bg, 0.55)
            fg = blend(fg, self.base_bg, 0.55)
            outline = blend(border, self.base_bg, 0.5)
        off = 1 if self._pressed else 0
        if solid and self._hover > 0 and self.enabled:
            round_rect(self, 0, 0 + off, w, h + off, self.radius + 2,
                       fill=blend(self.base_bg, base, 0.28 * self._hover), outline="")
        round_rect(self, 2, 2 + off, w - 2, h - 2 + off, self.radius, fill=fill, outline=outline, width=1)
        self.create_text(w / 2, h / 2 + off, text=self.text, fill=fg, font=self.font)

    def _set_hover(self, target):
        if not self.enabled:
            return
        if self._cancel:
            self._cancel()
        start = self._hover

        def step(t):
            self._hover = start + (target - start) * t
            self._draw()
        self._cancel = Motion.animate(self, 150, step)

    def _set_focus(self, value):
        self._focus = value
        self._draw()

    def _press(self, _e):
        if self.enabled:
            self._pressed = True
            self._draw()

    def _release_visual(self):
        if self._pressed:
            self._pressed = False
            self._draw()

    def _release(self, e):
        was = self._pressed
        self._release_visual()
        if was and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            self.invoke()

    def invoke(self):
        if self.enabled and self.command:
            self.command()

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        self.configure(cursor="hand2" if enabled else "arrow")
        self._hover = 0.0
        self._draw()

    def set_text(self, text, icon=None):
        self.text = ("%s  %s" % (T(text), icon) if is_rtl() else "%s  %s" % (icon, T(text))) if icon else T(text)
        need = Fonts.measure(self.font, self.text) + self.padx * 2 + 6
        if need > int(self.cget("width")):
            self.configure(width=need)
        self._draw()

    def set_kind(self, kind):
        self.kind = kind
        self._draw()


class Card(tk.Frame):
    def __init__(self, master, pad=18, bg=None, border=True, **kw):
        super().__init__(master, bg=bg or C["card"], highlightthickness=1 if border else 0,
                         highlightbackground=C["border"], highlightcolor=C["border"], **kw)
        self.body = tk.Frame(self, bg=bg or C["card"])
        self.body.pack(fill="both", expand=True, padx=pad, pady=pad)


class Badge(tk.Label):
    def __init__(self, master, text, color, **kw):
        bg = bg_of(master)
        super().__init__(master, text=" %s " % T(text), font=F(11, "bold"), fg=color, bg=blend(bg, color, 0.18),
                         padx=6, pady=2, **kw)


class Field(tk.Frame):
    """Styled entry with focus glow."""

    def __init__(self, master, value="", show=None, width=28, font=None, on_change=None):
        super().__init__(master, bg=C["input"], highlightthickness=1, highlightbackground=C["border"])
        self.var = tk.StringVar(value=value)
        self.entry = tk.Entry(self, textvariable=self.var, show=show or "", bg=C["input"], fg=C["text"],
                              insertbackground=C["text"], relief="flat", font=font or F(13), width=width, bd=0,
                              highlightthickness=0, disabledbackground=C["bg2"], disabledforeground=C["muted"],
                              selectbackground=C["primary"], selectforeground="#FFFFFF", justify=D.JL)
        self.entry.pack(fill="x", padx=10, pady=8)
        self.entry.bind("<FocusIn>", lambda e: self.configure(highlightbackground=C["primary"]))
        self.entry.bind("<FocusOut>", lambda e: self.configure(highlightbackground=C["border"]))
        if on_change:
            self.var.trace_add("write", lambda *a: on_change())

    def get(self):
        return self.var.get()

    def set(self, value):
        self.var.set("" if value is None else str(value))

    def focus(self):
        self.entry.focus_set()

    def set_enabled(self, enabled):
        self.entry.configure(state="normal" if enabled else "disabled")


class TextArea(tk.Frame):
    def __init__(self, master, value="", height=4, width=40):
        super().__init__(master, bg=C["input"], highlightthickness=1, highlightbackground=C["border"])
        self.text = tk.Text(self, height=height, width=width, bg=C["input"], fg=C["text"], insertbackground=C["text"],
                            relief="flat", font=F(13), wrap="word", bd=0, padx=10, pady=8, undo=True,
                            highlightthickness=0,
                            selectbackground=C["primary"], selectforeground="#FFFFFF")
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("dir", justify=D.JL)
        self.text.bind("<KeyRelease>", lambda e: self.text.tag_add("dir", "1.0", "end"), add="+")
        self.text.bind("<FocusIn>", lambda e: self.configure(highlightbackground=C["primary"]))
        self.text.bind("<FocusOut>", lambda e: self.configure(highlightbackground=C["border"]))
        self.text.bind("<Tab>", self._focus_next)
        self.set(value)

    def _focus_next(self, event):
        event.widget.tk_focusNext().focus_set()
        return "break"

    def get(self):
        return self.text.get("1.0", "end").strip()

    def set(self, value):
        state = self.text.cget("state")
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", value or "", "dir")
        self.text.configure(state=state)

    def set_enabled(self, enabled):
        self.text.configure(state="normal" if enabled else "disabled",
                            fg=C["text"] if enabled else C["muted"])


class _MappedVar:
    """StringVar wrapper: the combobox shows translated labels, code reads original values."""

    def __init__(self, var, values, labels=None):
        self._var = var
        self.labels = labels or {}
        self.reset(values)

    def reset(self, values):
        self.fwd = {v: shape(tr(str(self.labels.get(v, v)))) for v in values}
        self.rev = {d: v for v, d in self.fwd.items()}

    def get(self):
        shown = self._var.get()
        return self.rev.get(shown, shown)

    def set(self, value):
        self._var.set(self.fwd.get(value, value))

    def trace_add(self, *a, **k):
        return self._var.trace_add(*a, **k)


def combo(master, values, value=None, width=22, readonly=True, command=None, labels=None):
    values = list(values)
    var = tk.StringVar()
    mapped = _MappedVar(var, values, labels)
    cb = ttk.Combobox(master, textvariable=var, values=[mapped.fwd[v] for v in values], width=width,
                      style="QMS.TCombobox", state="readonly" if readonly else "normal", font=F(13),
                      justify=D.JL)
    mapped.set(value if value is not None else (values[0] if values else ""))
    cb.var = mapped

    def set_values(new_values):
        new_values = list(new_values)
        mapped.reset(new_values)
        cb.configure(values=[mapped.fwd[v] for v in new_values])
    cb.set_values = set_values
    if command:
        cb.bind("<<ComboboxSelected>>", lambda e: command())
    return cb


class Toggle(tk.Canvas):
    """Animated on/off switch bound to a BooleanVar."""

    def __init__(self, master, text="", value=False, command=None):
        self.base_bg = bg_of(master)
        self.text = T(text) if text else ""
        width = 48 + (Fonts.measure(F(13), self.text) + 12 if text else 0)
        super().__init__(master, width=width, height=28, bg=self.base_bg, highlightthickness=0, bd=0,
                         cursor="hand2", takefocus=1)
        self.var = tk.BooleanVar(value=bool(value))
        self.command = command
        self.enabled = True
        self._pos = 1.0 if value else 0.0
        self._cancel = None
        self.bind("<Button-1>", lambda e: self.toggle())
        self.bind("<space>", lambda e: self.toggle())
        self._draw()

    def _draw(self):
        self.delete("all")
        on = blend(C["border"], C["primary"], self._pos)
        if not self.enabled:
            on = blend(on, self.base_bg, 0.5)
        w = int(self.cget("width"))
        x0 = w - 48 if is_rtl() else 0
        round_rect(self, x0 + 2, 4, x0 + 46, 24, 10, fill=on, outline="")
        x = x0 + (34 - 20 * self._pos if is_rtl() else 14 + 20 * self._pos)
        self.create_oval(x - 8, 6, x + 8, 22, fill="#FFFFFF" if self.enabled else C["muted"], outline="")
        if self.text:
            self.create_text(w - 56 if is_rtl() else 56, 14, text=self.text, anchor="e" if is_rtl() else "w",
                             font=F(13), fill=C["text"] if self.enabled else C["muted"])

    def toggle(self):
        if self.enabled:
            self.set(not self.var.get())
            if self.command:
                self.command()

    def get(self):
        return bool(self.var.get())

    def set(self, value):
        self.var.set(bool(value))
        if self._cancel:
            self._cancel()
        start, target = self._pos, 1.0 if value else 0.0

        def step(t):
            self._pos = start + (target - start) * t
            self._draw()
        self._cancel = Motion.animate(self, 180, step)

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()


class ScrollFrame(tk.Frame):
    """Vertically scrollable container; mouse wheel handled globally by the App."""

    def __init__(self, master, bg=None):
        bg = bg or bg_of(master)
        super().__init__(master, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview, style="QMS.Vertical.TScrollbar")
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.canvas.pack(side=D.L, fill="both", expand=True)
        self.vsb.pack(side=D.R, fill="y")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.canvas._qms_scroll = self
        self.inner._qms_scroll = self

    def scroll(self, units):
        first, last = self.canvas.yview()
        if first <= 0.0 and last >= 1.0:
            return
        self.canvas.yview_scroll(units, "units")

    def to_top(self):
        self.canvas.yview_moveto(0)


class Table(tk.Frame):
    """Styled ttk.Treeview with sorting, striping, tags and an empty state."""

    def __init__(self, master, columns, height=12, on_open=None, on_select=None, empty="No records found."):
        super().__init__(master, bg=C["card"], highlightthickness=1, highlightbackground=C["border"])
        self.columns = [tuple(c) + (None,) * (5 - len(c)) for c in columns]
        if is_rtl():
            self.columns = [(k, h, w, {"w": "e", "e": "w"}.get(a or "w", a), f) for k, h, w, a, f in self.columns[::-1]]
        self.on_open, self.on_select = on_open, on_select
        self.tree = ttk.Treeview(self, columns=[c[0] for c in self.columns], show="headings", height=height,
                                 style="QMS.Treeview", selectmode="browse")
        for key, heading, width, anchor, _fmt in self.columns:
            self.tree.heading(key, text=T(heading), anchor=anchor or "w", command=lambda k=key: self.sort(k))
            self.tree.column(key, width=width or 120, minwidth=50, anchor=anchor or "w",
                             stretch=True)
        vsb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview, style="QMS.Vertical.TScrollbar")
        hsb = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview, style="QMS.Horizontal.TScrollbar")
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.tree.tag_configure("odd", background=blend(C["card"], C["bg2"], 0.55))
        for name in ("success", "danger", "warning", "muted", "primary", "cyan", "purple"):
            self.tree.tag_configure(name, foreground=C.get(name, C["muted"]))
        self.tree.tag_configure("me", background=blend(C["card"], C["primary"], 0.25))
        self.empty = tk.Label(self, text=T(empty), font=F(13), fg=C["muted"], bg=C["card"])
        self.rows = {}
        self._sort_state = {}
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.on_select and self.on_select(self.selected()))
        self.tree.bind("<Double-1>", self._open)
        self.tree.bind("<Return>", self._open)

    def _open(self, _e=None):
        row = self.selected()
        if row is not None and self.on_open:
            self.on_open(row)

    def set_rows(self, rows, key="id", tags=None):
        keep = self.selected_key()
        self.tree.delete(*self.tree.get_children())
        self.rows = {}
        for i, row in enumerate(rows):
            iid = str(row.get(key, i)) if key else str(i)
            if iid in self.rows:
                iid = "%s_%d" % (iid, i)
            values = []
            for col, _h, _w, _a, fmt in self.columns:
                v = row.get(col)
                values.append(T(fmt(v, row)) if fmt else ("" if v is None else (shape(v) if isinstance(v, str) else v)))
            row_tags = ["odd"] if i % 2 else []
            if tags:
                extra = tags(row)
                if extra:
                    row_tags += list(extra) if isinstance(extra, (list, tuple)) else [extra]
            self.tree.insert("", "end", iid=iid, values=values, tags=row_tags)
            self.rows[iid] = row
        if rows:
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.5, anchor="center")
        if keep and keep in self.rows:
            self.tree.selection_set(keep)
            self.tree.see(keep)

    def selected_key(self):
        sel = self.tree.selection()
        return sel[0] if sel else None

    def selected(self):
        key = self.selected_key()
        return self.rows.get(key) if key else None

    def sort(self, col):
        desc = not self._sort_state.get(col, False)
        self._sort_state = {col: desc}
        items = list(self.rows.items())

        def keyf(item):
            v = item[1].get(col)
            if v is None:
                return (1, 0, "")
            if isinstance(v, (int, float)):
                return (0, v, "")
            return (0, 0, str(v).lower())
        items.sort(key=keyf, reverse=desc)
        for idx, (iid, _row) in enumerate(items):
            self.tree.move(iid, "", idx)
            tags = [t for t in self.tree.item(iid, "tags") if t != "odd"]
            if idx % 2:
                tags.append("odd")
            self.tree.item(iid, tags=tags)


class ProgressBar(tk.Canvas):
    def __init__(self, master, height=8, color=None, width=200):
        super().__init__(master, height=height, width=width, bg=bg_of(master), highlightthickness=0, bd=0)
        self.color = color or C["primary"]
        self.value = 0.0
        self._cancel = None
        self.bind("<Configure>", lambda e: self._draw())

    def _draw(self):
        self.delete("all")
        w, h = max(self.winfo_width(), 10), int(self.cget("height"))
        round_rect(self, 0, 0, w, h, h / 2, fill=C["border"], outline="")
        if self.value > 0.001:
            x = max(h, w * min(1.0, self.value))
            round_rect(self, 0, 0, x, h, h / 2, fill=self.color, outline="")

    def set(self, value, animate=True, color=None):
        if color:
            self.color = color
        if self._cancel:
            self._cancel()
        start, target = self.value, max(0.0, min(1.0, value))

        def step(t):
            self.value = start + (target - start) * t
            self._draw()
        self._cancel = Motion.animate(self, 500 if animate else 0, step)


class Spinner(tk.Canvas):
    def __init__(self, master, size=36, color=None):
        super().__init__(master, width=size, height=size, bg=bg_of(master), highlightthickness=0, bd=0)
        self.size, self.color, self.angle = size, color or C["cyan"], 0
        self.loop = Loop(self, 30, self._tick).start()
        self._tick()

    def _tick(self):
        self.delete("all")
        s = self.size
        self.create_oval(3, 3, s - 3, s - 3, outline=C["border"], width=3)
        self.create_arc(3, 3, s - 3, s - 3, start=self.angle, extent=100, style="arc", outline=self.color, width=3)
        self.angle = (self.angle - (0 if Motion.reduced else 12)) % 360


class ParticleField(tk.Canvas):
    """Animated network of drifting particles with soft ambient glows."""

    def __init__(self, master, count=42, bg=None, link=130):
        super().__init__(master, bg=bg or C["bg"], highlightthickness=0, bd=0)
        self.count, self.link = count, link
        self.parts = []
        self.rng = random.Random()
        self.loop = Loop(self, 40, self._tick)
        self.bind("<Configure>", self._on_resize)

    def _on_resize(self, _e=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20 or h < 20:
            return
        self.delete("glow")
        for i, (fx, fy, r, col) in enumerate(((0.18, 0.25, 260, C["primary"]), (0.82, 0.78, 300, C["purple"]),
                                              (0.7, 0.15, 180, C["cyan"]))):
            for k in range(8, 0, -1):
                rr = r * k / 8.0
                self.create_oval(w * fx - rr, h * fy - rr, w * fx + rr, h * fy + rr,
                                 fill=blend(bg_of(self), col, 0.035 * (9 - k) / 1.6), outline="", tags="glow")
        self.tag_lower("glow")
        if not self.parts:
            colors = (C["primary"], C["cyan"], C["purple"], C["muted"])
            for _ in range(self.count):
                x, y = self.rng.uniform(0, w), self.rng.uniform(0, h)
                vx, vy = self.rng.uniform(-0.6, 0.6), self.rng.uniform(-0.6, 0.6)
                r = self.rng.uniform(1.2, 2.8)
                col = blend(bg_of(self), self.rng.choice(colors), 0.75)
                item = self.create_oval(x - r, y - r, x + r, y + r, fill=col, outline="", tags="particle")
                self.parts.append([x, y, vx, vy, r, item])
        self._tick(force=True)
        if not Motion.reduced:
            self.loop.start()

    def _tick(self, force=False):
        w, h = self.winfo_width(), self.winfo_height()
        self.delete("link")
        if Motion.reduced and not force:
            return False
        for p in self.parts:
            if not Motion.reduced:
                p[0] += p[2]
                p[1] += p[3]
                if p[0] < 0 or p[0] > w:
                    p[2] = -p[2]
                if p[1] < 0 or p[1] > h:
                    p[3] = -p[3]
            self.coords(p[5], p[0] - p[4], p[1] - p[4], p[0] + p[4], p[1] + p[4])
        link2 = self.link * self.link
        base = bg_of(self)
        for i in range(len(self.parts)):
            a = self.parts[i]
            for j in range(i + 1, len(self.parts)):
                b = self.parts[j]
                dx, dy = a[0] - b[0], a[1] - b[1]
                d2 = dx * dx + dy * dy
                if d2 < link2:
                    t = 1 - d2 / link2
                    self.create_line(a[0], a[1], b[0], b[1], fill=blend(base, C["primary"], 0.35 * t), tags="link")
        self.tag_lower("link")
        self.tag_lower("glow")
        return True

    def stop(self):
        self.loop.stop()


class StatCard(tk.Canvas):
    """Dashboard card with animated counter, entrance slide and hover glow."""

    def __init__(self, master, title, value, icon="*", accent=None, suffix="", decimals=0, delay=0, sub=""):
        super().__init__(master, height=118, width=220, bg=bg_of(master), highlightthickness=0, bd=0)
        self.title, self.icon, self.suffix, self.decimals, self.sub = T(title), icon, suffix, decimals, T(sub)
        self.accent = accent or C["primary"]
        self.target = float(value or 0)
        self.shown = 0.0
        self.offset = 14.0
        self.hover = 0.0
        self._cancel_hover = None
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", lambda e: self._hover_to(1))
        self.bind("<Leave>", lambda e: self._hover_to(0))
        self.after(delay, self._intro)

    def _intro(self):
        def step(t):
            self.shown = self.target * t
            self.offset = 14 * (1 - t)
            self._draw()
        Motion.animate(self, 900, step)

    def _hover_to(self, target):
        if self._cancel_hover:
            self._cancel_hover()
        start = self.hover

        def step(t):
            self.hover = start + (target - start) * t
            self._draw()
        self._cancel_hover = Motion.animate(self, 160, step)

    def set_value(self, value):
        start, self.target = self.shown, float(value or 0)

        def step(t):
            self.shown = start + (self.target - start) * t
            self._draw()
        Motion.animate(self, 700, step)

    def _draw(self):
        self.delete("all")
        w, h = max(self.winfo_width(), 120), int(self.cget("height"))
        rtl = is_rtl()
        o = self.offset - 2 * self.hover
        fill = blend(C["card"], self.accent, 0.04 + 0.04 * self.hover)
        round_rect(self, 2, 2 + o, w - 2, h - 4 + o, 16, fill=fill,
                   outline=blend(C["border"], self.accent, 0.25 + 0.6 * self.hover), width=1)
        frac = self.shown / self.target if self.target else 1
        bar = (w - 36) * frac
        x1, x2 = (w - 18 - bar, w - 18) if rtl else (18, 18 + bar)
        round_rect(self, x1, h - 14 + o, x2, h - 11 + o, 2, fill=blend(C["card"], self.accent, 0.8), outline="")
        cx, cy = (40 if rtl else w - 40), 38 + o
        self.create_oval(cx - 20, cy - 20, cx + 20, cy + 20, fill=blend(C["card"], self.accent, 0.2), outline="")
        self.create_text(cx, cy, text=self.icon, fill=self.accent, font=F(17, "bold"))
        tx, an = (w - 18, "e") if rtl else (18, "w")
        self.create_text(tx, 26 + o, text=self.title.upper(), anchor=an, fill=C["muted"], font=F(11, "bold"))
        if self.decimals:
            txt = ("%." + str(self.decimals) + "f") % self.shown
        else:
            txt = "{:,}".format(int(round(self.shown)))
        self.create_text(tx, 60 + o, text=txt + self.suffix, anchor=an, fill=C["text"], font=F(28, "bold"))
        if self.sub:
            self.create_text(tx, 88 + o, text=shape(self.sub), anchor=an, fill=C["muted"], font=F(11))


class BarChart(tk.Canvas):
    """Animated grade-distribution bar chart."""

    def __init__(self, master, data, colors=None, height=220):
        super().__init__(master, height=height, bg=bg_of(master), highlightthickness=0, bd=0)
        self.data = list(data.items())
        self.colors = colors or {}
        self.progress = 0.0
        self.bind("<Configure>", lambda e: self._draw())
        self.after(150, lambda: Motion.animate(self, 900, self._step, ease=Motion.ease_back))

    def _step(self, t):
        self.progress = t
        self._draw()

    def _draw(self):
        self.delete("all")
        w, h = max(self.winfo_width(), 200), int(self.cget("height"))
        top, bottom = 20, h - 34
        total = sum(v for _k, v in self.data) or 1
        peak = max([v for _k, v in self.data] + [1])
        n = len(self.data)
        slot = (w - 20) / float(n)
        bw = min(70, slot * 0.5)
        for i in range(5):
            y = bottom - (bottom - top) * i / 4.0
            self.create_line(10, y, w - 10, y, fill=blend(bg_of(self), C["border"], 0.6), dash=(2, 4))
        for i, (key, val) in enumerate(self.data):
            cx = 10 + slot * (i + 0.5)
            bh = (bottom - top) * (val / float(peak)) * max(0.0, self.progress)
            col = self.colors.get(key, C["primary"])
            if bh > 1:
                round_rect(self, cx - bw / 2, bottom - bh, cx + bw / 2, bottom, 8, fill=col, outline="")
            self.create_text(cx, bottom - bh - 10, text="%d" % val, fill=C["text"], font=F(12, "bold"))
            self.create_text(cx, bottom + 14, text=T("Grade %s" % key), fill=C["muted"], font=F(11, "bold"))
            self.create_text(cx, bottom + 28, text="%d%%" % round(100.0 * val / total), fill=C["muted"], font=F(10))


class Ring(tk.Canvas):
    """Circular progress ring (exam timer, result gauge)."""

    def __init__(self, master, size=120, thickness=10, bg=None):
        super().__init__(master, width=size, height=size, bg=bg or bg_of(master), highlightthickness=0, bd=0)
        self.size, self.thick = size, thickness

    def draw(self, fraction, text, sub="", color=None, text_size=None, glow=0.0):
        self.delete("all")
        s, t = self.size, self.thick
        color = color or C["primary"]
        pad = t / 2 + 3
        if glow > 0:
            self.create_oval(pad - 3, pad - 3, s - pad + 3, s - pad + 3, outline=blend(bg_of(self), color, glow * 0.5),
                             width=t + 6)
        self.create_oval(pad, pad, s - pad, s - pad, outline=C["border"], width=t)
        extent = -359.99 * max(0.0, min(1.0, fraction))
        if abs(extent) > 0.5:
            self.create_arc(pad, pad, s - pad, s - pad, start=90, extent=extent, style="arc", outline=color, width=t)
        self.create_text(s / 2, s / 2 - (8 if sub else 0), text=text, fill=C["text"],
                         font=F(text_size or int(s / 5), "bold"))
        if sub:
            self.create_text(s / 2, s / 2 + s / 6, text=sub, fill=C["muted"], font=F(max(9, int(s / 12))))


class Confetti:
    """Short celebratory particle burst drawn on an existing canvas."""

    def __init__(self, canvas, count=70):
        self.cv = canvas
        if Motion.reduced:
            return
        w = max(canvas.winfo_width(), int(canvas.cget("width")))
        rng = random.Random()
        colors = (C["primary"], C["cyan"], C["purple"], C["success"], C["warning"], "#F472B6")
        self.bits = []
        for _ in range(count):
            x, y = rng.uniform(0, w), rng.uniform(-120, -5)
            size = rng.uniform(3, 7)
            item = canvas.create_rectangle(x, y, x + size, y + size * 0.6, fill=rng.choice(colors), outline="",
                                           tags="confetti")
            self.bits.append([item, rng.uniform(-1.2, 1.2), rng.uniform(2.0, 4.5)])
        self.frames = 0
        Loop(canvas, 30, self._tick).start()

    def _tick(self):
        self.frames += 1
        for item, vx, vy in self.bits:
            self.cv.move(item, vx, vy)
        if self.frames > 90:
            self.cv.delete("confetti")
            return False
        return True


class ToastManager:
    """Stacked, animated toast notifications for one window."""
    COLORS = {"success": "success", "error": "danger", "warning": "warning", "info": "primary"}
    ICONS = {"success": "✔", "error": "✖", "warning": "⚠", "info": "i"}

    def __init__(self, window, prefs=None):
        self.window = window
        self.prefs = prefs or (lambda: USER_PREF_DEFAULTS)
        self.items = []

    def show(self, message, kind="info", title=None):
        prefs = self.prefs()
        if kind == "success" and prefs.get("toast_success") == "0":
            return
        if kind == "info" and prefs.get("toast_info") == "0":
            return
        try:
            duration = max(1.5, min(10.0, float(prefs.get("toast_duration", 3.5))))
        except (TypeError, ValueError):
            duration = 3.5
        accent = C[self.COLORS.get(kind, "primary")]
        title = T(title or {"success": "Success", "error": "Error", "warning": "Warning", "info": "Information"}[kind])
        message = T(message)
        frame = tk.Frame(self.window, bg=C["card"], highlightthickness=1, highlightbackground=accent)
        tk.Frame(frame, bg=accent, width=4).pack(side=D.L, fill="y")
        icon = tk.Canvas(frame, width=34, height=34, bg=C["card"], highlightthickness=0)
        icon.create_oval(3, 3, 31, 31, fill=blend(C["card"], accent, 0.25), outline="")
        icon.create_text(17, 17, text=self.ICONS.get(kind, "i"), fill=accent, font=F(14, "bold"))
        icon.pack(side=D.L, padx=(10, 6), pady=10, anchor="n")
        body = tk.Frame(frame, bg=C["card"])
        body.pack(side=D.L, fill="both", expand=True, padx=(0, 14), pady=8)
        tk.Label(body, text=title, font=F(13, "bold"), fg=C["text"], bg=C["card"], anchor=D.W).pack(fill="x")
        tk.Label(body, text=message, font=F(12), fg=C["muted"], bg=C["card"], anchor=D.W, justify=D.JL,
                 wraplength=300).pack(fill="x")
        bar = tk.Canvas(body, height=3, width=300, bg=C["card"], highlightthickness=0)
        bar.pack(fill="x", pady=(6, 0))
        entry = {"frame": frame, "x": 380.0, "dead": False}
        self.items.append(entry)
        for w in (frame, body, icon):
            w.bind("<Button-1>", lambda e, en=entry: self._dismiss(en))
        frame.update_idletasks()
        self._layout()

        def slide(t):
            entry["x"] = 380 * (1 - t)
            self._layout()
        Motion.animate(frame, 320, slide)
        start = time.monotonic()

        def countdown():
            if entry["dead"]:
                return False
            left = 1 - (time.monotonic() - start) / duration
            bar.delete("all")
            bar.create_rectangle(0, 0, 300 * max(0, left), 3, fill=accent, outline="")
            if left <= 0:
                self._dismiss(entry)
                return False
            return True
        Loop(frame, 50, countdown).start()

    def _layout(self):
        y = 20
        for entry in reversed(self.items):
            fr = entry["frame"]
            try:
                fr.place(relx=1.0, rely=1.0, x=-20 + entry["x"], y=-y, anchor="se")
                fr.lift()
                y += fr.winfo_reqheight() + 10
            except tk.TclError:
                pass

    def _dismiss(self, entry):
        if entry["dead"]:
            return
        entry["dead"] = True

        def step(t):
            entry["x"] = 380 * t
            self._layout()

        def done():
            try:
                entry["frame"].destroy()
            except tk.TclError:
                pass
            if entry in self.items:
                self.items.remove(entry)
            self._layout()
        Motion.animate(entry["frame"], 260, step, done=done)


class Modal(tk.Toplevel):
    """Themed modal dialog with entrance animation and nested-grab handling."""

    def __init__(self, parent, title, width=520, height=None, subtitle=""):
        self.owner = parent.winfo_toplevel()
        super().__init__(self.owner)
        self.withdraw()
        self.title("%s - %s" % (tr(title), APP_NAME))
        self.configure(bg=C["bg2"])
        self.transient(self.owner)
        self.req_w, self.req_h = width, height
        self.result = None
        self._prev_grab = None
        self.toasts = ToastManager(self, getattr(self.owner, "prefs_getter", None))
        head = tk.Frame(self, bg=C["bg2"])
        head.pack(fill="x", padx=24, pady=(20, 4))
        tk.Label(head, text=T(title), font=F(19, "bold"), fg=C["text"], bg=C["bg2"], anchor=D.W).pack(fill="x")
        if subtitle:
            tk.Label(head, text=T(subtitle), font=F(12), fg=C["muted"], bg=C["bg2"], anchor=D.W, justify=D.JL,
                     wraplength=width - 60).pack(fill="x", pady=(2, 0))
        line = tk.Canvas(self, height=2, bg=C["bg2"], highlightthickness=0)
        line.pack(fill="x", padx=24, pady=(8, 0))
        line.bind("<Configure>", lambda e: (line.delete("all"), line.create_rectangle(
            0, 0, e.width * 0.25, 2, fill=C["primary"], outline=""), line.create_rectangle(
            e.width * 0.25, 0, e.width * 0.4, 2, fill=C["purple"], outline="")))
        self.footer = tk.Frame(self, bg=C["bg2"])
        self.footer.pack(side="bottom", fill="x", padx=24, pady=(10, 20))
        self.body = tk.Frame(self, bg=C["bg2"])
        self.body.pack(fill="both", expand=True, padx=24, pady=(14, 0))
        self.bind("<Escape>", lambda e: self.close())
        self.protocol("WM_DELETE_WINDOW", self.close)

    def add_button(self, text, command, kind="secondary", side=D.R):
        btn = Button(self.footer, text, command, kind=kind)
        btn.pack(side=side, padx=(8, 0) if side == "right" else (0, 8))
        return btn

    def show(self, wait=True):
        self.update_idletasks()
        w = max(self.req_w, self.winfo_reqwidth())
        h = self.req_h or self.winfo_reqheight()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(w, sw - 40), min(h, sh - 80)
        try:
            ox, oy = self.owner.winfo_rootx(), self.owner.winfo_rooty()
            ow, oh = self.owner.winfo_width(), self.owner.winfo_height()
            if not self.owner.winfo_viewable():
                raise tk.TclError
        except tk.TclError:
            ox, oy, ow, oh = 0, 0, sw, sh
        x = max(10, ox + (ow - w) // 2)
        y = max(10, oy + (oh - h) // 2)
        self.geometry("%dx%d+%d+%d" % (w, h, x, y))
        self.minsize(min(w, 360), min(h, 200))
        try:
            self.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.deiconify()
        self.lift()

        def fade(t):
            try:
                self.attributes("-alpha", t)
            except tk.TclError:
                pass
        Motion.animate(self, 180, fade)
        try:
            self._prev_grab = self.grab_current()
            self.grab_set()
        except tk.TclError:
            pass
        self.focus_force()
        if wait:
            self.wait_window()
        return self.result

    def close(self, result=None):
        if result is not None:
            self.result = result
        try:
            self.grab_release()
        except tk.TclError:
            pass
        prev = self._prev_grab
        self.destroy()
        if prev is not None:
            try:
                if prev.winfo_exists():
                    prev.grab_set()
            except (tk.TclError, KeyError):
                pass


class AlertIcon(tk.Canvas):
    """Icon for dialogs; warnings pulse and danger icons shake (warning animation)."""

    def __init__(self, master, kind="info"):
        super().__init__(master, width=64, height=64, bg=bg_of(master), highlightthickness=0, bd=0)
        self.kind = kind
        self.color = C[{"danger": "danger", "warning": "warning", "success": "success"}.get(kind, "primary")]
        self.symbol = {"danger": "!", "warning": "!", "success": "✔", "question": "?"}.get(kind, "i")
        self.phase, self.dx = 0.0, 0
        self._draw()
        if kind == "warning":
            Loop(self, 40, self._pulse).start()
        elif kind == "danger" and not Motion.reduced:
            self._shake([6, -6, 5, -5, 3, -3, 0])

    def _draw(self, glow=0.0):
        self.delete("all")
        d = self.dx
        if glow:
            self.create_oval(2 + d, 2, 62 + d, 62, fill=blend(bg_of(self), self.color, 0.15 * glow), outline="")
        self.create_oval(8 + d, 8, 56 + d, 56, fill=blend(bg_of(self), self.color, 0.25), outline=self.color, width=2)
        self.create_text(32 + d, 32, text=self.symbol, fill=self.color, font=F(24, "bold"))

    def _pulse(self):
        if Motion.reduced:
            return False
        self.phase += 0.12
        self._draw(glow=(math.sin(self.phase) + 1) / 2)
        return True

    def _shake(self, seq):
        if not seq:
            return
        self.dx = seq[0]
        self._draw()
        self.after(45, lambda: self._shake(seq[1:]))


def _message_dialog(parent, title, message, kind, buttons):
    dlg = Modal(parent, title, width=460)
    row = tk.Frame(dlg.body, bg=C["bg2"])
    row.pack(fill="both", expand=True)
    AlertIcon(row, kind).pack(side=D.L, anchor="n", padx=(0, 16))
    tk.Label(row, text=T(message), font=F(13), fg=C["text"], bg=C["bg2"], justify=D.JL, anchor=D.W,
             wraplength=340).pack(side=D.L, fill="both", expand=True)
    first = None
    for text, value, bkind in buttons:
        b = dlg.add_button(text, lambda v=value: dlg.close(v), bkind)
        first = first or b
    dlg.bind("<Return>", lambda e: dlg.close(buttons[0][1]))
    return dlg.show()


def confirm(parent, title, message, ok="Confirm", kind="primary", icon="question"):
    return bool(_message_dialog(parent, title, message, icon if kind == "primary" else kind,
                                [(ok, True, kind), ("Cancel", False, "secondary")]))


def alert(parent, title, message, kind="info"):
    _message_dialog(parent, title, message, kind, [("OK", True, "primary")])


def prompt(parent, title, label_text, initial="", subtitle="", multiline=False, ok="Save"):
    dlg = Modal(parent, title, width=480, subtitle=subtitle)
    tk.Label(dlg.body, text=T(label_text), font=F(12, "bold"), fg=C["muted"], bg=C["bg2"], anchor=D.W).pack(fill="x")
    widget = TextArea(dlg.body, initial, height=4) if multiline else Field(dlg.body, initial)
    widget.pack(fill="x", pady=(6, 0))

    def ok_cmd():
        dlg.close(widget.get())
    dlg.add_button(ok, ok_cmd, "primary")
    dlg.add_button("Cancel", dlg.close, "secondary")
    if not multiline:
        widget.entry.bind("<Return>", lambda e: ok_cmd())
    dlg.after(60, lambda: widget.focus() if not multiline else widget.text.focus_set())
    return dlg.show()


def prompt_new_password(parent, title, subtitle=""):
    """Ask for a new password twice (with a secure generator). Returns the password or None."""
    dlg = Modal(parent, title, width=480, subtitle=subtitle)
    fields = {}
    for key, text in (("p1", "New password"), ("p2", "Confirm password")):
        tk.Label(dlg.body, text=T(text), font=F(12, "bold"), fg=C["muted"], bg=C["bg2"], anchor=D.W).pack(fill="x",
                                                                                                    pady=(6, 0))
        fields[key] = Field(dlg.body, show="•")
        fields[key].pack(fill="x", pady=(4, 0))
    info = tk.Label(dlg.body, text=T("At least 8 characters with letters and numbers."), font=F(11), fg=C["muted"],
                    bg=C["bg2"], anchor=D.W)
    info.pack(fill="x", pady=(8, 0))
    err = tk.Label(dlg.body, text="", font=F(12), fg=C["danger"], bg=C["bg2"], anchor=D.W, justify=D.JL)
    err.pack(fill="x")

    def generate():
        pw = generate_password()
        for f in fields.values():
            f.set(pw)
            f.entry.configure(show="")
        info.configure(text=T("Generated password: %s  (share it securely with the user)" % pw), fg=C["cyan"])

    def ok_cmd():
        a, b = fields["p1"].get(), fields["p2"].get()
        if a != b:
            err.configure(text=T("The passwords do not match."))
            return
        try:
            validate_password(a)
        except ValidationError as e:
            err.configure(text=T(str(e)))
            return
        dlg.close(a)
    dlg.add_button("Save Password", ok_cmd, "primary")
    dlg.add_button("Cancel", dlg.close, "secondary")
    dlg.add_button("Generate Secure Password", generate, "ghost", side=D.L)
    return dlg.show()


class Form(tk.Frame):
    """Grid form builder: label above each field, optional multi-column layout."""

    def __init__(self, master, columns=2, bg=None):
        super().__init__(master, bg=bg or bg_of(master))
        self.cols = columns
        self.fields = {}
        self._r = self._c = 0
        for i in range(columns):
            self.grid_columnconfigure(i, weight=1, uniform="form")

    def _cell(self, key, text, widget_factory, span=1, hint=None):
        if self._c + span > self.cols:
            self._r, self._c = self._r + 1, 0
        cell = tk.Frame(self, bg=bg_of(self))
        col = (self.cols - self._c - span) if is_rtl() else self._c
        cell.grid(row=self._r, column=col, columnspan=span, sticky="nsew", padx=(0 if self._c == 0 else 8, 0),
                  pady=6)
        if text:
            tk.Label(cell, text=T(text), font=F(12, "bold"), fg=C["muted"], bg=bg_of(self), anchor=D.W).pack(fill="x")
        widget = widget_factory(cell)
        widget.pack(fill="x", pady=(4, 0), anchor=D.W)
        if hint:
            tk.Label(cell, text=T(hint), font=F(11), fg=blend(C["muted"], bg_of(self), 0.3), bg=bg_of(self),
                     anchor=D.W, justify=D.JL).pack(fill="x", pady=(2, 0))
        self._c += span
        if self._c >= self.cols:
            self._r, self._c = self._r + 1, 0
        return widget

    def entry(self, key, text, value="", show=None, span=1, hint=None):
        w = self._cell(key, text, lambda p: Field(p, value, show=show), span, hint)
        self.fields[key] = ("entry", w)
        return w

    def text(self, key, text, value="", height=4, span=None, hint=None):
        w = self._cell(key, text, lambda p: TextArea(p, value, height=height), span or self.cols, hint)
        self.fields[key] = ("text", w)
        return w

    def combo(self, key, text, values, value=None, span=1, readonly=True, hint=None, labels=None, command=None):
        w = self._cell(key, text, lambda p: combo(p, values, value, readonly=readonly, labels=labels,
                                                    command=command), span, hint)
        self.fields[key] = ("combo", w)
        return w

    def toggle(self, key, text, value=False, span=1, hint=None, command=None):
        w = self._cell(key, "", lambda p: Toggle(p, text, value, command=command), span, hint)
        self.fields[key] = ("toggle", w)
        return w

    def newline(self):
        if self._c:
            self._r, self._c = self._r + 1, 0

    def values(self):
        out = {}
        for key, (kind, w) in self.fields.items():
            if kind == "toggle":
                out[key] = w.get()
            elif kind == "combo":
                out[key] = w.var.get().strip()
            else:
                out[key] = w.get().strip() if kind == "entry" else w.get()
        return out

    def set(self, key, value):
        kind, w = self.fields[key]
        if kind == "combo":
            w.var.set(value)
        else:
            w.set(value)

    def get(self, key):
        return self.values()[key]

    def widget(self, key):
        return self.fields[key][1]

    def set_enabled(self, key, enabled):
        kind, w = self.fields[key]
        if kind == "combo":
            w.configure(state="readonly" if enabled else "disabled")
        else:
            w.set_enabled(enabled)

    def focus(self, key):
        kind, w = self.fields[key]
        if kind == "entry":
            w.focus()


# =============================================================================
# qms/ui_app.py
# =============================================================================
"""QMS PRO desktop screens (Tkinter). Works in local mode (database on this computer)
and in server mode (central QMS PRO server) through the same service API."""
import os
import re
import csv
import sys
import json
import math
import time
import platform
import tkinter as tk
from tkinter import ttk
from datetime import datetime, timedelta



# =============================================================================
# SCREENS
# =============================================================================
def draw_logo(cv, cx, cy, r, progress=1.0, color_a=None, color_b=None, bg=None):
    """Hexagonal QMS PRO emblem drawn on a canvas."""
    bg = bg or bg_of(cv)
    color_a, color_b = color_a or C["primary"], color_b or C["purple"]
    r = r * (0.6 + 0.4 * progress)
    pts = []
    for i in range(6):
        a = math.pi / 3 * i - math.pi / 2
        pts += [cx + r * math.cos(a), cy + r * math.sin(a)]
    cv.create_polygon(pts, fill=blend(bg, color_a, 0.16 * progress), outline="", tags="logo")
    for k, col in enumerate((color_a, blend(color_a, color_b, 0.5), color_b)):
        rr = r - k * 3
        p2 = []
        for i in range(6):
            a = math.pi / 3 * i - math.pi / 2
            p2 += [cx + rr * math.cos(a), cy + rr * math.sin(a)]
        cv.create_polygon(p2, fill="", outline=blend(bg, col, progress), width=2, tags="logo")
    cv.create_text(cx, cy - r * 0.05, text="Q", fill=blend(bg, C["text"], progress), font=F(int(r * 0.95), "bold"),
                   tags="logo")
    cv.create_oval(cx + r * 0.25, cy + r * 0.25, cx + r * 0.47, cy + r * 0.47, fill=blend(bg, C["cyan"], progress),
                   outline="", tags="logo")


class SplashScreen(tk.Frame):
    """Animated start-up screen that performs the real initialisation steps."""

    def __init__(self, app, steps, on_done):
        super().__init__(app, bg=C["bg"])
        self.app, self.steps, self.on_done = app, steps, on_done
        self.cv = ParticleField(self, count=50)
        self.cv.pack(fill="both", expand=True)
        self.logo_p = self.title_p = self.sub_p = 0.0
        self.progress = 0.0
        self.status = "Starting..."
        self.orbit = 0.0
        self.error = None
        self.cv.bind("<Configure>", lambda e: (self.cv._on_resize(), self._draw()), add="+")
        self.orbit_loop = Loop(self, 30, self._spin)
        self.after(120, self._phase1)

    def _spin(self):
        self.orbit += 0.08
        self._draw()
        return True

    def _phase1(self):
        if not Motion.reduced:
            self.orbit_loop.start()
        Motion.animate(self, 800, lambda t: (setattr(self, "logo_p", t), self._draw()),
                       done=self._phase2, ease=Motion.ease_back)

    def _phase2(self):
        Motion.animate(self, 600, lambda t: (setattr(self, "title_p", t), self._draw()), done=self._phase3)

    def _phase3(self):
        Motion.animate(self, 400, lambda t: (setattr(self, "sub_p", t), self._draw()),
                       done=lambda: self.after(150, lambda: self._run_step(0)))

    def _run_step(self, index):
        if index >= len(self.steps):
            self.status = "Ready"
            self._draw()
            self.after(350, self._finish)
            return
        text, fn = self.steps[index]
        self.status = text
        self._draw()

        def work():
            try:
                fn()
            except Exception as exc:  # show a friendly error, keep details in the log
                log.exception("Start-up step failed: %s", text)
                self._fail(exc)
                return
            start = self.progress
            target = (index + 1) / float(len(self.steps))
            Motion.animate(self, 200, lambda t: (setattr(self, "progress", start + (target - start) * t),
                                                 self._draw()),
                           done=lambda: self._run_step(index + 1))
        self.after(60, work)

    def _fail(self, exc):
        self.error = str(exc) if isinstance(exc, QMSError) else \
            "The application could not start. Details were written to qms.log."
        self.orbit_loop.stop()
        self._draw()
        btn = Button(self, "Exit", self.app.destroy, kind="danger")
        btn.place(relx=0.5, rely=0.86, anchor="center")

    def _finish(self):
        self.orbit_loop.stop()
        self.cv.stop()
        self.on_done()

    def _draw(self):
        cv = self.cv
        cv.delete("ui")
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 50:
            return
        cx, cy = w / 2, h / 2 - 70
        cv.delete("logo")
        if self.logo_p > 0:
            draw_logo(cv, cx, cy, 58, self.logo_p)
            if not Motion.reduced:
                for k in range(3):
                    a = self.orbit + k * 2.1
                    ox, oy = cx + 92 * math.cos(a), cy + 92 * math.sin(a) * 0.45
                    col = (C["cyan"], C["purple"], C["primary"])[k]
                    cv.create_oval(ox - 4, oy - 4, ox + 4, oy + 4, fill=blend(C["bg"], col, self.logo_p), outline="",
                                   tags="ui")
        tp = self.title_p
        if tp > 0:
            y = cy + 104 + 14 * (1 - tp)
            cv.create_text(cx - 34, y, text="QMS", fill=blend(C["bg"], C["text"], tp), font=F(46, "bold"), tags="ui")
            cv.create_text(cx + 70, y, text="PRO", fill=blend(C["bg"], C["cyan"], tp), font=F(46, "bold"), tags="ui")
        if self.sub_p > 0:
            cv.create_text(cx, cy + 150, text=T(APP_SUBTITLE), fill=blend(C["bg"], C["muted"], self.sub_p),
                           font=F(16), tags="ui")
            cv.create_text(cx, cy + 176, text="%s  •  Version %s" % (COURSE_TAG, APP_VERSION),
                           fill=blend(C["bg"], C["border"], self.sub_p), font=F(12), tags="ui")
        bw = min(420, w - 80)
        by = cy + 230
        round_rect(cv, cx - bw / 2, by, cx + bw / 2, by + 6, 3, fill=C["border"], outline="", tags="ui")
        if self.progress > 0:
            round_rect(cv, cx - bw / 2, by, cx - bw / 2 + max(6, bw * self.progress), by + 6, 3,
                       fill=C["primary"], outline="", tags="ui")
        cv.create_text(cx, by + 26, text=T(self.error or self.status), fill=C["danger"] if self.error else C["muted"],
                       font=F(12), tags="ui", width=bw + 100)
        cv.create_text(cx + bw / 2, by - 12, text="%d%%" % int(self.progress * 100), anchor="e",
                       fill=C["muted"], font=F(11, "bold"), tags="ui")


class NavItem(tk.Frame):
    def __init__(self, master, icon, text, command):
        super().__init__(master, bg=C["bg2"], cursor="hand2", height=42)
        self.command = command
        self.active = False
        self.icon = tk.Label(self, text=icon, font=F(15), fg=C["muted"], bg=C["bg2"], width=2)
        self.icon.pack(side=D.L, padx=(18, 8))
        self.lbl = tk.Label(self, text=T(text), font=F(13), fg=C["muted"], bg=C["bg2"], anchor=D.W)
        self.lbl.pack(side=D.L, fill="x", expand=True)
        for w in (self, self.icon, self.lbl):
            w.bind("<Enter>", lambda e: self._paint(hover=True))
            w.bind("<Leave>", lambda e: self._paint(hover=False))
            w.bind("<Button-1>", lambda e: self.command())

    def _paint(self, hover=False):
        if self.active:
            bg, fg, icon = blend(C["bg2"], C["primary"], 0.16), C["text"], C["primary"]
        elif hover:
            bg, fg, icon = C["hover"], C["text"], C["text"]
        else:
            bg, fg, icon = C["bg2"], C["muted"], C["muted"]
        for w in (self, self.icon, self.lbl):
            w.configure(bg=bg)
        self.lbl.configure(fg=fg, font=F(13, "bold" if self.active else "normal"))
        self.icon.configure(fg=icon)

    def set_active(self, active):
        self.active = active
        self._paint()


class Shell(tk.Frame):
    """Dashboard frame: sidebar navigation, top bar and animated page area."""

    def __init__(self, app, user, nav, start="overview", **start_kw):
        super().__init__(app, bg=C["bg"])
        self.app, self.user, self.nav = app, user, nav
        self.routes = {item[0]: item for item in nav}
        self.page = None
        self.current = None
        self.items = {}
        side = tk.Frame(self, bg=C["bg2"], width=258)
        side.pack(side=D.L, fill="y")
        side.pack_propagate(False)
        tk.Frame(self, bg=C["border"], width=1).pack(side=D.L, fill="y")
        logo = tk.Canvas(side, height=78, bg=C["bg2"], highlightthickness=0)
        logo.pack(fill="x")
        draw_logo(logo, 42, 40, 19)
        logo.create_text(70, 31, text="QMS PRO", anchor="w", fill=C["text"], font=F(18, "bold"))
        logo.create_text(70, 52, text=T(ROLE_LABELS[user["role"]]).upper(), anchor="w", fill=C["cyan"],
                         font=F(10, "bold"))
        tk.Label(side, text=T("NAVIGATION"), font=F(10, "bold"), fg=blend(C["muted"], C["bg2"], 0.35),
                 bg=C["bg2"], anchor=D.W).pack(fill="x", padx=22, pady=(6, 6))
        self.nav_box = tk.Frame(side, bg=C["bg2"])
        self.nav_box.pack(fill="x")
        self.indicator = tk.Frame(self.nav_box, bg=C["primary"], width=4, height=30)
        self.ind_y = None
        for key, icon, text, _cls, *rest in nav:
            if rest and rest[0].get("hidden"):
                continue
            item = NavItem(self.nav_box, icon, text, lambda k=key: self.navigate(k))
            item.pack(fill="x", pady=1)
            self.items[key] = item
        bottom = tk.Frame(side, bg=C["bg2"])
        bottom.pack(side="bottom", fill="x", pady=14)
        tk.Frame(bottom, bg=C["border"], height=1).pack(fill="x", padx=18, pady=(0, 12))
        chip = tk.Frame(bottom, bg=C["bg2"])
        chip.pack(fill="x", padx=18)
        av = tk.Canvas(chip, width=40, height=40, bg=C["bg2"], highlightthickness=0)
        av.pack(side=D.L)
        av.create_oval(2, 2, 38, 38, fill=blend(C["bg2"], C["purple"], 0.55), outline=C["purple"])
        av.create_text(20, 20, text=initials(user["full_name"]), fill="#FFFFFF", font=F(13, "bold"))
        info = tk.Frame(chip, bg=C["bg2"])
        info.pack(side=D.L, padx=10, fill="x", expand=True)
        name = user["full_name"] if len(user["full_name"]) <= 22 else user["full_name"][:21] + "…"
        tk.Label(info, text=shape(name), font=F(13, "bold"), fg=C["text"], bg=C["bg2"], anchor=D.W).pack(fill="x")
        tk.Label(info, text="@" + user["username"], font=F(11), fg=C["muted"], bg=C["bg2"], anchor=D.W).pack(fill="x")
        out = NavItem(bottom, "↩", "Logout", self.app.logout)
        out.pack(fill="x", pady=(10, 0))
        main = tk.Frame(self, bg=C["bg"])
        main.pack(side=D.L, fill="both", expand=True)
        top = tk.Frame(main, bg=C["bg"], height=70)
        top.pack(fill="x", padx=30, pady=(16, 0))
        titles = tk.Frame(top, bg=C["bg"])
        titles.pack(side=D.L)
        self.crumb = label(titles, "", 11, "bold", C["muted"])
        self.crumb.pack(anchor=D.W)
        self.title_lbl = label(titles, "", 24, "bold")
        self.title_lbl.pack(anchor=D.W)
        right = tk.Frame(top, bg=C["bg"])
        right.pack(side=D.R)
        Button(right, "English" if is_rtl() else "العربية", lambda: app.set_language("en" if is_rtl() else "ar"),
               kind="ghost", font=F(12, "bold"), height=34).pack(side=D.R, padx=(10, 0))
        if (app.status or {}).get("demo"):
            Badge(right, "DEMO ENVIRONMENT - sample data, not real university records", C["warning"]).pack(
                side=D.R, padx=(10, 0))
        if app.remote:
            Badge(right, "Server mode", C["cyan"]).pack(side=D.R, padx=(10, 0))
        self.bell = Button(right, "Notifications", self.show_notifications, kind="secondary", icon="◉",
                           font=F(12, "bold"))
        self.bell.pack(side=D.R, padx=(10, 0))
        self.clock = label(right, "", 12, color=C["muted"])
        self.clock.pack(side=D.R)
        self.content = tk.Frame(main, bg=C["bg"])
        self.content.pack(fill="both", expand=True, padx=30, pady=(10, 20))
        self.clock_loop = Loop(self, 5000, self._tick_clock).start()
        self._tick_clock()
        self.navigate(start, **start_kw)

    def _tick_clock(self):
        self.clock.configure(text=now_dt().strftime("%Y-%m-%d  •  %H:%M" if is_rtl() else
                                                    "%A, %d %B %Y  •  %H:%M"))
        try:
            n = self.app.svc.notify.unread_count(self.user)
        except (QMSError,) + DatabaseError:
            n = 0
        self.bell.set_text("Notifications (%d)" % n if n else "Notifications", icon="◉")
        self.bell.set_kind("purple" if n else "secondary")
        return True

    def navigate(self, key, **kw):
        route = self.routes.get(key)
        if not route:
            return
        _k, _icon, text, cls, *rest = route
        highlight = rest[0].get("highlight", key) if rest else key
        try:
            page = cls(self.content, self, **kw)
        except QMSError as exc:
            self.app.toast(str(exc), "error")
            return
        except Exception:
            log.exception("Failed to open page %s", key)
            self.app.toast("This page could not be opened. Details were logged.", "error")
            return
        old, self.page, self.current = self.page, page, key
        if old is not None:
            old.destroy()
        page.place(x=40, y=0, relwidth=1, relheight=1)
        Motion.animate(page, 280, lambda t: page.place_configure(x=int(40 * (1 - t))))
        self.title_lbl.configure(text=T(getattr(page, "page_title", None) or text))
        self.crumb.configure(text=("%s  /  %s" % (T(ROLE_LABELS[self.user["role"]]), T(text))).upper())
        for k, item in self.items.items():
            item.set_active(k == highlight)
        self._move_indicator(highlight)

    def _move_indicator(self, key):
        item = self.items.get(key)
        if not item:
            self.indicator.place_forget()
            return
        self.nav_box.update_idletasks()
        target = item.winfo_y() + 6
        start = self.ind_y if self.ind_y is not None else target

        def step(t):
            self.ind_y = start + (target - start) * t
            self.indicator.place(x=0, y=int(self.ind_y), width=4, height=30)
            self.indicator.lift()
        Motion.animate(self.indicator, 260, step)

    def refresh(self):
        if self.current:
            self.navigate(self.current)

    def show_notifications(self):
        NotificationsDialog(self, self.app).show()
        self._tick_clock()


class Page(tk.Frame):
    """Base class for dashboard pages (access to app, services and user)."""
    page_title = None

    def __init__(self, master, shell, **kw):
        super().__init__(master, bg=C["bg"])
        self.shell, self.app, self.svc, self.user = shell, shell.app, shell.app.svc, shell.user
        self.build(**kw)

    def build(self, **kw):
        pass

    def run(self, fn, *args, ok=None, kind="success"):
        """Run a service call with consistent error handling. Returns the result or None."""
        return self.app.run(self, fn, *args, ok=ok, kind=kind)

    def toolbar(self, parent=None):
        bar = tk.Frame(parent or self, bg=C["bg"])
        bar.pack(fill="x", pady=(0, 12))
        return bar

    def search_box(self, parent, placeholder, callback, width=28):
        wrap = tk.Frame(parent, bg=C["bg"])
        label(wrap, "⌕", 16, color=C["muted"]).pack(side=D.L, padx=6)
        field = Field(wrap, width=width)
        field.pack(side=D.L)
        job = {"id": None}

        def changed(*_a):
            if job["id"]:
                self.after_cancel(job["id"])
            job["id"] = self.after(250, callback)
        field.var.trace_add("write", changed)
        wrap.field = field
        return wrap

    def action_bar(self, parent, actions):
        bar = tk.Frame(parent, bg=C["bg"])
        bar.pack(fill="x", pady=(12, 0))
        buttons = {}
        for spec in actions:
            text, cmd, kind = spec[0], spec[1], (spec[2] if len(spec) > 2 else "secondary")
            b = Button(bar, text, cmd, kind=kind, font=F(12, "bold"), height=36)
            b.pack(side=D.L, padx=(0, 8), pady=2)
            buttons[text] = b
        return buttons

    def need(self, table, what="an item"):
        row = table.selected()
        if row is None:
            self.app.toast("Please select %s first." % what, "warning")
        return row

    def section(self, parent, title, subtitle=""):
        head = tk.Frame(parent, bg=bg_of(parent))
        head.pack(fill="x", pady=(0, 8))
        label(head, title, 16, "bold").pack(anchor=D.W)
        if subtitle:
            label(head, subtitle, 12, color=C["muted"]).pack(anchor=D.W)
        return head


def empty_state(parent, title, message, icon="◎"):
    box = tk.Frame(parent, bg=bg_of(parent))
    cv = tk.Canvas(box, width=96, height=96, bg=bg_of(parent), highlightthickness=0)
    cv.pack(pady=(30, 8))
    cv.create_oval(8, 8, 88, 88, fill=blend(bg_of(parent), C["primary"], 0.12), outline=C["border"], dash=(3, 3))
    cv.create_text(48, 48, text=icon, fill=C["primary"], font=F(32, "bold"))
    label(box, title, 16, "bold").pack()
    label(box, message, 12, color=C["muted"], wraplength=420, justify="center").pack(pady=(4, 30))
    return box


def stat_grid(parent, cards, columns=4):
    grid = tk.Frame(parent, bg=bg_of(parent))
    grid.pack(fill="x")
    for i in range(columns):
        grid.grid_columnconfigure(i, weight=1, uniform="stats")
    for i, spec in enumerate(cards):
        title, value, icon, color = spec[:4]
        extra = spec[4] if len(spec) > 4 else {}
        card = StatCard(grid, title, value, icon, color, delay=70 * i, **extra)
        card.grid(row=i // columns, column=(columns - 1 - i % columns) if is_rtl() else i % columns, sticky="ew", padx=(0 if i % columns == 0 else 12, 0),
                  pady=(0, 12))
    return grid


class NotificationsDialog(Modal):
    def __init__(self, parent, app):
        super().__init__(parent, "Notifications", width=560, height=520,
                         subtitle="Recent messages about examinations, submissions and grades.")
        self.app = app
        sf = ScrollFrame(self.body, bg=C["bg2"])
        sf.pack(fill="both", expand=True)
        rows = app.svc.notify.list(app.user, 60)
        if not rows:
            empty_state(sf.inner, "You're all caught up", "There are no notifications yet.").pack(fill="x")
        for n in rows:
            col = C[{"success": "success", "warning": "warning", "error": "danger"}.get(n["kind"], "primary")]
            card = tk.Frame(sf.inner, bg=C["card"], highlightthickness=1,
                            highlightbackground=col if not n["is_read"] else C["border"])
            card.pack(fill="x", pady=4, padx=(0, 6))
            tk.Frame(card, bg=col, width=3).pack(side=D.L, fill="y")
            inner = tk.Frame(card, bg=C["card"])
            inner.pack(side=D.L, fill="x", expand=True, padx=12, pady=8)
            top = tk.Frame(inner, bg=C["card"])
            top.pack(fill="x")
            label(top, n["title"], 13, "bold").pack(side=D.L)
            label(top, fmt_ts(n["created_at"]), 11, color=C["muted"]).pack(side=D.R)
            if n["message"]:
                label(inner, n["message"], 12, color=C["muted"], wraplength=440, justify=D.JL).pack(anchor=D.W)
        app.svc.notify.mark_all_read(app.user)
        self.add_button("Close", self.close, "primary")


# =============================================================================
# 5b. PAGES - overviews, user management, question bank, examinations
# =============================================================================
def grade_palette():
    return {"A": C["success"], "B": C["cyan"], "C": C["warning"], "F": C["danger"]}


def result_tag(row):
    if row.get("letter_grade") in (None, "-"):
        return "muted"
    return {"A": "success", "B": "cyan", "C": "warning", "F": "danger"}.get(row["letter_grade"])


def fmt_score(v, row):
    return "-" if v is None else "%s / %s" % (fmt_num(v), fmt_num(row.get("total_marks") or row.get("exam_total")))


def fmt_pct_cell(v, _row):
    return fmt_pct(v)


def fmt_ts_cell(v, _row):
    return fmt_ts(v)


def fmt_bool(v, _row):
    return "Yes" if v else "No"


class AdminOverviewPage(Page):
    page_title = "Administrator Overview"

    def build(self):
        sf = ScrollFrame(self, bg=C["bg"])
        sf.pack(fill="both", expand=True)
        root = sf.inner
        hero = HeroBanner(root, TF("Welcome back, %s", self.user["full_name"]),
                          "Full oversight of students, instructors, examinations and grades.")
        hero.pack(fill="x", pady=(0, 16))
        s = self.svc.stats.admin(self.user)
        stat_grid(root, [
            ("Total students", s["students"], "◉", C["primary"]),
            ("Total instructors", s["instructors"], "✦", C["purple"]),
            ("Courses", s["courses"], "▦", C["cyan"]),
            ("Total examinations", s["exams"], "▣", C["cyan"]),
            ("Active examinations", s["active"], "▶", C["success"]),
            ("Completed examinations", s["completed"], "✔", C["warning"]),
            ("Examination attempts", s["attempts"], "↻", C["primary"]),
            ("Average performance", s["avg"] or 0, "★", C["success"], {"suffix": "%", "decimals": 1}),
        ])
        label(root, "", 4).pack()
        row = tk.Frame(root, bg=C["bg"])
        row.pack(fill="both", expand=True, pady=(6, 0))
        row.grid_columnconfigure(0, weight=2, uniform="r")
        row.grid_columnconfigure(1, weight=3, uniform="r")
        chart = Card(row)
        chart.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.section(chart.body, "Grade distribution", "All submitted results")
        BarChart(chart.body, self.svc.stats.grade_distribution(self.user), grade_palette()).pack(fill="x")
        act = Card(row)
        act.grid(row=0, column=1, sticky="nsew")
        self.section(act.body, "Recent activity", "Latest audited actions")
        t = Table(act.body, [("created_at", "Time", 140, "w", fmt_ts_cell), ("username", "User", 110),
                             ("action", "Action", 170), ("details", "Details", 260)], height=7)
        t.pack(fill="both", expand=True)
        t.set_rows(self.svc.logs.list(self.user, limit=30))
        recent = Card(root)
        recent.pack(fill="x", pady=(12, 0))
        self.section(recent.body, "Latest submissions")
        rt = Table(recent.body, RESULT_COLUMNS_SHORT, height=6, empty="No submissions yet.")
        rt.pack(fill="x")
        rt.set_rows(self.svc.grading.list_results(self.user)[:20], tags=result_tag)


RESULT_COLUMNS_SHORT = [("student_name", "Student", 170), ("exam_title", "Examination", 220),
                        ("final_score", "Score", 90, "center", fmt_score),
                        ("percentage", "Percent", 80, "center", fmt_pct_cell),
                        ("letter_grade", "Grade", 60, "center"),
                        ("grading_status", "Status", 110, "w", lambda v, r: GRADING_LABELS.get(v, "")),
                        ("submitted_at", "Submitted", 150, "w", fmt_ts_cell)]


def mask_corners(cv, w, h, r, color):
    """Paint the area outside rounded corners so a canvas looks like a rounded card."""
    for cx, cy, sx, sy in ((r, r, -1, -1), (w - r, r, 1, -1), (r, h - r, -1, 1), (w - r, h - r, 1, 1)):
        pts = [cx + sx * r, cy + sy * r]
        for deg in range(0, 91, 10):
            a = math.radians(deg)
            pts += [cx + sx * r * math.cos(a), cy + sy * r * math.sin(a)]
        cv.create_polygon(pts, fill=color, outline=color)


class HeroBanner(tk.Canvas):
    """Gradient welcome banner with drifting decorative circles."""

    def __init__(self, master, title, subtitle, height=118):
        super().__init__(master, height=height, bg=bg_of(master), highlightthickness=0, bd=0)
        self.title, self.subtitle, self.phase = title, subtitle, 0.0
        self.bind("<Configure>", lambda e: self._draw())
        self.loop = Loop(self, 60, self._tick)
        if not Motion.reduced:
            self.loop.start()

    def _tick(self):
        self.phase += 0.03
        self._draw()
        return True

    def _draw(self):
        self.delete("all")
        w, h = max(self.winfo_width(), 200), int(self.cget("height"))
        steps = 24
        for i in range(steps):
            x1, x2 = w * i / steps, w * (i + 1) / steps + 1
            col = blend(blend(C["card"], C["primary"], 0.35), blend(C["card"], C["purple"], 0.35), i / float(steps))
            self.create_rectangle(x1, 0, x2, h, fill=col, outline="")
        for k, (fx, r, col) in enumerate(((0.82, 70, C["cyan"]), (0.93, 44, C["purple"]), (0.7, 30, C["primary"]))):
            cx = w * fx + 12 * math.sin(self.phase + k)
            cy = h * 0.5 + 10 * math.cos(self.phase * 1.3 + k)
            self.create_oval(cx - r, cy - r, cx + r, cy + r, outline=blend(C["card"], col, 0.55), width=2)
        mask_corners(self, w, h, 16, bg_of(self.master))
        x, an = (w - 28, "e") if is_rtl() else (28, "w")
        self.create_text(x, h / 2 - 14, text=T(self.title), anchor=an, fill="#FFFFFF", font=F(24, "bold"))
        self.create_text(x, h / 2 + 18, text=T(self.subtitle), anchor=an, fill=blend(C["text"], C["card"], 0.2),
                         font=F(13))


class InstructorOverviewPage(Page):
    page_title = "Instructor Overview"

    def build(self):
        sf = ScrollFrame(self, bg=C["bg"])
        sf.pack(fill="both", expand=True)
        root = sf.inner
        title = self.user.get("title") or ""
        HeroBanner(root, TF("Welcome, %s", ("%s %s" % (title, self.user["full_name"])).strip()),
                   "Import, verify, publish and grade your examinations.").pack(fill="x", pady=(0, 16))
        s = self.svc.stats.instructor(self.user)
        stat_grid(root, [
            ("My courses", s["courses"], "▦", C["cyan"]),
            ("My examinations", s["exams"], "▣", C["primary"]),
            ("Draft examinations", s["drafts"], "✎", C["muted"]),
            ("Published", s["published"], "↗", C["cyan"]),
            ("Active (open now)", s["active"], "▶", C["success"]),
            ("Completed", s["completed"], "✔", C["warning"]),
            ("Student submissions", s["submissions"], "✉", C["purple"]),
            ("Average student score", s["avg"], "★", C["success"], {"suffix": "%", "decimals": 1}),
            ("Awaiting manual grading", s["manual"], "⏳", C["danger"]),
        ], columns=3)
        row = tk.Frame(root, bg=C["bg"])
        row.pack(fill="both", expand=True, pady=(6, 0))
        row.grid_columnconfigure(0, weight=2, uniform="r")
        row.grid_columnconfigure(1, weight=3, uniform="r")
        qa = Card(row)
        qa.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.section(qa.body, "Quick actions")
        for text, key, kind, icon in (("Import an examination (PDF / text)", "import", "cyan", "⇩"),
                                      ("Review answer keys", "review", "success", "☑"),
                                      ("Create a new examination", "create", "primary", "✚"),
                                      ("Review pending submissions", "grading", "purple", "✎"),
                                      ("Open the question bank", "questions", "secondary", "☰"),
                                      ("Export reports", "reports", "secondary", "⇩")):
            Button(qa.body, text, lambda k=key: self.shell.navigate(k), kind=kind, icon=icon,
                   width=300).pack(anchor=D.W, pady=5)
        chart = Card(row)
        chart.grid(row=0, column=1, sticky="nsew")
        self.section(chart.body, "Grade distribution", "Across your examinations")
        BarChart(chart.body, self.svc.stats.grade_distribution(self.user), grade_palette(), height=200).pack(fill="x")
        recent = Card(root)
        recent.pack(fill="x", pady=(12, 0))
        self.section(recent.body, "Recent submissions")
        rt = Table(recent.body, RESULT_COLUMNS_SHORT, height=6, empty="No submissions yet.",
                   on_open=lambda r: GradingDialog(self, r["id"], self.shell.refresh).show())
        rt.pack(fill="x")
        rt.set_rows(self.svc.grading.list_results(self.user)[:20], tags=result_tag)


# ---------------------------------------------------------------------------- users
class UserDialog(Modal):
    def __init__(self, page, role, user=None):
        self.page, self.role, self.user_row = page, role, user
        noun = "Instructor" if role == "instructor" else "Student"
        super().__init__(page, ("Edit %s" % noun) if user else ("New %s" % noun), width=620,
                         subtitle="Fields marked * are required.")
        u = user or {}
        f = self.form = Form(self.body, 2, bg=C["bg2"])
        f.pack(fill="x")
        if role == "instructor":
            f.combo("title", "Title", ("Dr.", "Prof.", "Assoc. Prof.", "Mr.", "Ms."), u.get("title") or "Dr.",
                    readonly=False)
        f.entry("full_name", "Full name *", u.get("full_name", ""))
        if not user:
            f.entry("username", "Username *", hint="3-32 letters, numbers, . _ -")
        f.entry("email", "Email", u.get("email", ""))
        if role == "student":
            f.entry("student_number", "Student number", u.get("student_number", ""))
            f.entry("program", "Program / Major", u.get("program", ""))
        else:
            f.entry("department", "Department", u.get("department", ""))
            f.entry("office", "Office", u.get("office", ""))
        if not user:
            f.newline()
            f.entry("password", "Initial password *", show="•", hint="Min. 8 characters, letters + numbers")
            f.entry("password2", "Confirm password *", show="•")
        self.add_button("Save", self.save, "primary")
        self.add_button("Cancel", self.close)
        if not user:
            self.add_button("Generate Password", self.generate, "ghost", side=D.L)

    def generate(self):
        pw = generate_password()
        for key in ("password", "password2"):
            self.form.set(key, pw)
            self.form.widget(key).entry.configure(show="")
        self.toasts.show("Generated password: %s - share it securely." % pw, "info", "Password generated")

    def save(self):
        data = self.form.values()
        if not self.user_row and data.get("password") != data.get("password2"):
            self.toasts.show("The passwords do not match.", "error")
            return
        try:
            if self.user_row:
                self.page.svc.users.update(self.page.user, self.user_row["id"], data)
            else:
                self.page.svc.users.create(self.page.user, self.role, data)
        except QMSError as exc:
            self.toasts.show(str(exc), "error")
            return
        self.close(True)


class UserManagementPage(Page):
    role = "student"

    def build(self):
        noun = "Instructor" if self.role == "instructor" else "Student"
        bar = self.toolbar()
        self.search = self.search_box(bar, "Search", self.refresh)
        self.search.pack(side=D.L)
        self.inactive = Toggle(bar, "Show inactive", True, command=self.refresh)
        self.inactive.pack(side=D.L, padx=16)
        Button(bar, "Add %s" % noun, self.add, kind="primary", icon="✚").pack(side=D.R)
        if self.role == "student":
            Button(bar, "Import Students CSV", lambda: (StudentImportDialog(self).show(), self.refresh()),
                   kind="secondary", icon="⇩").pack(side=D.R, padx=8)
        if self.role == "student":
            cols = [("id", "ID", 50, "center"), ("username", "Username", 120), ("full_name", "Full name", 180),
                    ("student_number", "Student No.", 110), ("program", "Program", 160), ("email", "Email", 180),
                    ("course_count", "Courses", 70, "center"), ("attempt_count", "Attempts", 80, "center"),
                    ("avg_pct", "Avg %", 70, "center", fmt_pct_cell),
                    ("is_active", "Status", 80, "center", lambda v, r: "Active" if v else "Inactive"),
                    ("last_login", "Last login", 140, "w", fmt_ts_cell)]
        else:
            cols = [("id", "ID", 50, "center"), ("username", "Username", 120),
                    ("full_name", "Name", 200, "w", lambda v, r: ("%s %s" % (r.get("title") or "", v)).strip()),
                    ("department", "Department", 160), ("email", "Email", 180),
                    ("teach_count", "Courses", 70, "center"), ("exam_count", "Exams", 70, "center"),
                    ("full_access", "All-exam access", 110, "center", fmt_bool),
                    ("is_active", "Status", 80, "center", lambda v, r: "Active" if v else "Inactive"),
                    ("last_login", "Last login", 140, "w", fmt_ts_cell)]
        self.table = Table(self, cols, height=14, on_open=lambda r: self.view(),
                           on_select=lambda r: self._sync_buttons(r), empty="No %ss found." % noun.lower())
        self.table.pack(fill="both", expand=True)
        actions = [("Edit", self.edit), ("Deactivate", self.toggle_active), ("Reset Password", self.reset_pw),
                   ("Delete", self.delete, "danger")]
        if self.role == "student":
            actions.insert(0, ("View Profile & Grades", self.view, "primary"))
        else:
            actions.insert(0, ("Examinations & Activity", self.view, "primary"))
            actions.insert(3, ("Toggle All-Exam Access", self.toggle_access))
        self.buttons = self.action_bar(self, actions)
        self.refresh()

    def _sync_buttons(self, row):
        b = self.buttons.get("Deactivate")
        if b and row:
            b.set_text("Deactivate" if row["is_active"] else "Activate")

    def refresh(self):
        rows = self.run(self.svc.users.list, self.user, self.role, self.search.field.get().strip(),
                        self.inactive.get())
        if rows is not None:
            self.table.set_rows(rows, tags=lambda r: None if r["is_active"] else "muted")

    def add(self):
        if UserDialog(self, self.role).show():
            self.app.toast("Account created.", "success")
            self.refresh()

    def edit(self):
        row = self.need(self.table, "an account")
        if row and UserDialog(self, self.role, self.svc.users.get(self.user, row["id"])).show():
            self.app.toast("Account updated.", "success")
            self.refresh()

    def toggle_active(self):
        row = self.need(self.table, "an account")
        if not row:
            return
        activate = not row["is_active"]
        if not activate and not confirm(self, "Deactivate account",
                                        "Deactivate %s? They will no longer be able to sign in. All records are kept."
                                        % row["full_name"], ok="Deactivate", kind="warning"):
            return
        if self.run(self.svc.users.set_active, self.user, row["id"], activate,
                    ok="Account %s." % ("activated" if activate else "deactivated")) is not False:
            self.refresh()

    def reset_pw(self):
        row = self.need(self.table, "an account")
        if not row:
            return
        pw = prompt_new_password(self, "Reset password", "Set a new password for %s (@%s)."
                                 % (row["full_name"], row["username"]))
        if pw:
            self.run(self.svc.users.reset_password, self.user, row["id"], pw, ok="Password reset successfully.")

    def delete(self):
        row = self.need(self.table, "an account")
        if row and confirm(self, "Delete account", "Permanently delete %s (@%s)?\nAccounts with examination "
                           "history cannot be deleted - deactivate them instead." % (row["full_name"], row["username"]),
                           ok="Delete", kind="danger"):
            self.run(self.svc.users.delete, self.user, row["id"], ok="Account deleted.")
            self.refresh()

    def toggle_access(self):
        row = self.need(self.table, "an instructor")
        if row:
            flag = not row["full_access"]
            if confirm(self, "Instructor permissions", "%s broader permission for %s to manage ALL examinations "
                       "and their submissions?" % ("Grant" if flag else "Revoke", row["full_name"]),
                       ok="Grant" if flag else "Revoke", kind="warning"):
                self.run(self.svc.users.set_full_access, self.user, row["id"], flag, ok="Permissions updated.")
                self.refresh()

    def view(self):
        row = self.need(self.table, "an account")
        if not row:
            return
        if self.role == "student":
            StudentProfileDialog(self, row["id"]).show()
        else:
            InstructorDetailDialog(self, row["id"]).show()


class StudentsPage(UserManagementPage):
    page_title = "Student Management"
    role = "student"


class InstructorsPage(UserManagementPage):
    page_title = "Instructor Management"
    role = "instructor"


class StudentProfileDialog(Modal):
    def __init__(self, page, student_id):
        user = page.svc.users.get(page.user, student_id)
        super().__init__(page, user["full_name"], width=900, height=600,
                         subtitle="@%s  •  %s  •  %s" % (user["username"], user["student_number"] or "No number",
                                                                    user["program"] or "No program"))
        self.page, self.student_id = page, student_id
        info = tk.Frame(self.body, bg=C["bg2"])
        info.pack(fill="x", pady=(0, 10))
        for k, v in (("Email", user["email"] or "-"), ("Status", "Active" if user["is_active"] else "Inactive"),
                     ("Created", fmt_ts(user["created_at"])), ("Last login", fmt_ts(user["last_login"]))):
            cell = tk.Frame(info, bg=C["card"], highlightthickness=1, highlightbackground=C["border"])
            cell.pack(side=D.L, padx=(0, 8), fill="x", expand=True)
            label(cell, k.upper(), 10, "bold", C["muted"]).pack(anchor=D.W, padx=12, pady=(8, 0))
            label(cell, v, 13, "bold").pack(anchor=D.W, padx=12, pady=(0, 8))
        label(self.body, "Examination history & grades", 15, "bold", bg=C["bg2"]).pack(anchor=D.W, pady=(4, 6))
        rows = page.svc.grading.list_results(page.user, student_id=student_id)
        t = Table(self.body, [("exam_title", "Examination", 220), ("course_code", "Course", 80),
                              ("attempt_number", "Attempt", 70, "center"),
                              ("final_score", "Score", 100, "center", fmt_score),
                              ("percentage", "Percent", 80, "center", fmt_pct_cell),
                              ("letter_grade", "Grade", 60, "center"),
                              ("grading_status", "Status", 110, "w", lambda v, r: GRADING_LABELS.get(v, "")),
                              ("submitted_at", "Submitted", 150, "w", fmt_ts_cell)], height=10,
                  empty="This student has no submissions yet.",
                  on_open=lambda r: GradingDialog(self, r["id"]).show())
        t.pack(fill="both", expand=True)
        t.set_rows(rows, tags=result_tag)
        self.add_button("Close", self.close, "primary")
        self.add_button("Export Results CSV", self.export, "secondary", side=D.L)

    def export(self):
        path = self.page.run(self.page.svc.reports.student_results, self.page.user, self.student_id)
        if path:
            self.toasts.show("Saved %s" % os.path.basename(path), "success", "CSV exported")


class InstructorDetailDialog(Modal):
    def __init__(self, page, instructor_id):
        user = page.svc.users.get(page.user, instructor_id)
        super().__init__(page, "%s %s" % (user.get("title") or "", user["full_name"]), width=920, height=620,
                         subtitle="@%s  •  %s" % (user["username"], user.get("department") or "No department"))
        nb = ttk.Notebook(self.body, style="QMS.TNotebook")
        nb.pack(fill="both", expand=True)
        f1, f2 = tk.Frame(nb, bg=C["bg2"]), tk.Frame(nb, bg=C["bg2"])
        nb.add(f1, text=T("Examinations created"))
        nb.add(f2, text=T("Activity"))
        t = Table(f1, [("id", "ID", 50, "center"), ("title", "Title", 240), ("course_code", "Course", 80),
                       ("eff_status", "Status", 90, "w", lambda v, r: STATUS_LABELS[v]),
                       ("question_count", "Questions", 80, "center"), ("submission_count", "Submissions", 90, "center"),
                       ("avg_pct", "Avg %", 70, "center", fmt_pct_cell)], height=12,
                  empty="This instructor has not created any examinations.")
        t.pack(fill="both", expand=True, pady=(10, 0))
        t.set_rows(page.svc.exams.list(page.user, creator_id=instructor_id))
        a = Table(f2, [("created_at", "Time", 150, "w", fmt_ts_cell), ("action", "Action", 180),
                       ("record_type", "Record", 80), ("details", "Details", 380)], height=12,
                  empty="No activity recorded.")
        a.pack(fill="both", expand=True, pady=(10, 0))
        a.set_rows(page.svc.logs.for_user(page.user, instructor_id))
        self.add_button("Close", self.close, "primary")


# ---------------------------------------------------------------------------- questions
def fmt_window(_v, row):
    start, end = row.get("start_at"), row.get("end_at")
    if not start and not end:
        return "Always open"
    return "%s → %s" % (fmt_ts(start, "now"), fmt_ts(end, "no end"))


def exam_tag(row):
    return {"draft": "muted", "scheduled": "cyan", "published": "primary", "active": "success", "closed": "warning",
            "archived": "muted"}.get(row["eff_status"])


class ExamsPage(Page):
    page_title = "Examination Management"

    def build(self, status="All"):
        if self.user["role"] == "instructor":
            self.page_title = "My Examinations"
        bar = self.toolbar()
        self.search = self.search_box(bar, "Search", self.refresh, width=24)
        self.search.pack(side=D.L)
        self.course_map = course_choices(self, "All courses")
        self.course_cb = combo(bar, list(self.course_map), list(self.course_map)[0], width=20, command=self.refresh)
        self.course_cb.pack(side=D.L, padx=(10, 0))
        label(bar, "Status", 12, "bold", C["muted"]).pack(side=D.L, padx=(14, 6))
        self.status = combo(bar, ["All"] + [STATUS_LABELS[k] for k in ("draft", "scheduled", "published", "active",
                                                                        "closed", "archived")],
                            status, width=12, command=self.refresh)
        self.status.pack(side=D.L)
        Button(bar, "New Examination", self.new, kind="primary", icon="✚").pack(side=D.R)
        legend = tk.Frame(self, bg=C["bg"])
        legend.pack(fill="x", pady=(0, 8))
        for key in ("draft", "scheduled", "published", "active", "closed", "archived"):
            Badge(legend, STATUS_LABELS[key], status_color(key)).pack(side=D.L, padx=(0, 6))
        label(legend, "Published = open with no closing date  •  Active = open inside a running time window",
              11, color=C["muted"]).pack(side=D.L, padx=10)
        cols = [("id", "ID", 46, "center"), ("title", "Title", 230), ("course_code", "Course", 80)]
        if self.user["role"] == "admin" or self.user.get("full_access"):
            cols.append(("creator_name", "Owner", 140))
        cols += [("eff_status", "Status", 90, "w", lambda v, r: STATUS_LABELS[v]),
                 ("question_count", "Qs", 46, "center"),
                 ("form_total", "Forms", 56, "center", lambda v, r: str(v) if r["form_mode"] != "none" else "-"),
                 ("duration_minutes", "Duration", 76, "center", lambda v, r: "%d min" % v),
                 ("start_at", "Availability", 230, "w", fmt_window),
                 ("submission_count", "Submissions", 90, "center"),
                 ("avg_pct", "Avg %", 66, "center", fmt_pct_cell)]
        self.table = Table(self, cols, height=13, on_open=lambda r: self.edit(), empty="No examinations found.")
        self.table.pack(fill="both", expand=True)
        self.action_bar(self, [("Edit", self.edit, "primary"), ("Preview", self.preview),
                               ("Forms & Assignment", self.forms_dialog, "purple"), ("Live Monitor", self.monitor),
                               ("Statistics", self.stats), ("Submissions", self.submissions),
                               ("Duplicate", self.duplicate)])
        self.action_bar(self, [("Publish", self.publish, "success"), ("Open Now", self.open_now, "cyan"),
                               ("Close", self.close_exam, "warning"), ("Release Results", self.release, "purple"),
                               ("Release Answer Key", self.release_key),
                               ("Archive", self.archive), ("Delete", self.delete, "danger")])
        self.refresh()

    def refresh(self):
        rows = self.run(self.svc.exams.list, self.user, self.search.field.get().strip(), self.status.var.get(),
                        None, self.course_map.get(self.course_cb.var.get()))
        if rows is not None:
            self.table.set_rows(rows, tags=exam_tag)

    def builder_key(self):
        return "builder" if "builder" in self.shell.routes else "create"

    def new(self):
        self.shell.navigate(self.builder_key())

    def edit(self):
        row = self.need(self.table, "an examination")
        if row:
            if row["status"] == "archived":
                self.app.toast("Archived examinations are read-only. Duplicate it to reuse.", "warning")
                return
            self.shell.navigate(self.builder_key(), exam_id=row["id"])

    def preview(self):
        row = self.need(self.table, "an examination")
        if row:
            ExamPreviewDialog(self, row["id"]).show()

    def forms_dialog(self):
        row = self.need(self.table, "an examination")
        if row:
            FormsDialog(self, row["id"]).show()
            self.refresh()

    def monitor(self):
        row = self.need(self.table, "an examination")
        if row:
            MonitorDialog(self, row["id"]).show()

    def release_key(self):
        row = self.need(self.table, "an examination")
        if row and confirm(self, "Release answer key", "Allow students to see the correct answers of '%s' in their "
                           "answer review?" % row["title"], ok="Release", kind="warning"):
            self.run(self.svc.exams.release_answer_key, self.user, row["id"], ok="Answer key released.")

    def stats(self):
        row = self.need(self.table, "an examination")
        if row:
            ExamStatsDialog(self, row["id"]).show()

    def submissions(self):
        row = self.need(self.table, "an examination")
        if row:
            self.shell.navigate("submissions" if "submissions" in self.shell.routes else "results", exam_id=row["id"])

    def duplicate(self):
        row = self.need(self.table, "an examination")
        if row and self.run(self.svc.exams.duplicate, self.user, row["id"], ok="Examination duplicated as a draft."):
            self.refresh()

    def publish(self):
        row = self.need(self.table, "an examination")
        if row and confirm(self, "Publish examination", "Publish '%s'? Assigned students will be able to see it%s."
                           % (row["title"], " when it opens" if row["start_at"] else ""), ok="Publish", kind="success"):
            self.run(self.svc.exams.publish, self.user, row["id"], ok="Examination published.")
            self.refresh()

    def open_now(self):
        row = self.need(self.table, "an examination")
        if row and confirm(self, "Open examination", "Open '%s' for students immediately?" % row["title"],
                           ok="Open Now", kind="cyan", icon="question"):
            self.run(self.svc.exams.open_now, self.user, row["id"], ok="Examination is now open.")
            self.refresh()

    def close_exam(self):
        row = self.need(self.table, "an examination")
        if row and confirm(self, "Close examination", "Close '%s'? Students can no longer start it and any running "
                           "attempts are submitted automatically." % row["title"], ok="Close", kind="warning"):
            n = self.run(self.svc.exams.close, self.user, row["id"])
            if n is not None:
                self.app.toast("Examination closed. %d running attempt(s) submitted." % n, "success")
            self.refresh()

    def release(self):
        row = self.need(self.table, "an examination")
        if row and confirm(self, "Release results", "Release all results and feedback for '%s' to students?"
                           % row["title"], ok="Release", kind="purple", icon="question"):
            n = self.run(self.svc.exams.release_results, self.user, row["id"])
            if n is not None:
                self.app.toast("%d result(s) released." % n, "success")
            self.refresh()

    def archive(self):
        row = self.need(self.table, "an examination")
        if row and confirm(self, "Archive examination", "Archive '%s'? It becomes read-only and is hidden from "
                           "students. Results are kept." % row["title"], ok="Archive", kind="warning"):
            self.run(self.svc.exams.archive, self.user, row["id"], ok="Examination archived.")
            self.refresh()

    def delete(self):
        row = self.need(self.table, "an examination")
        if row and confirm(self, "Delete examination", "Permanently delete '%s'? This is only possible when no "
                           "student has attempted it." % row["title"], ok="Delete", kind="danger"):
            self.run(self.svc.exams.delete, self.user, row["id"], ok="Examination deleted.")
            self.refresh()


class ExamPreviewDialog(Modal):
    """Shows the examination exactly as students will see it (optionally with the key)."""

    def __init__(self, page, exam_id=None, exam=None, questions=None):
        if exam_id is not None:
            exam = page.svc.exams.get(page.user, exam_id)
            questions = page.svc.exams.questions_for(page.user, exam_id)
            for q in questions:
                q["marks"] = q["link_marks"]
        super().__init__(page, "Student Preview", width=820, height=700,
                         subtitle="This is what students see. Correct answers are hidden unless you show the key.")
        self.exam, self.questions = exam, questions
        top = tk.Frame(self.body, bg=C["bg2"])
        top.pack(fill="x", pady=(0, 8))
        self.key = Toggle(top, "Show answer key (staff only)", False, command=self.render)
        self.key.pack(side=D.L)
        self.sf = ScrollFrame(self.body, bg=C["bg2"])
        self.sf.pack(fill="both", expand=True)
        self.render()
        self.add_button("Close", self.close, "primary")

    def render(self):
        for w in self.sf.inner.winfo_children():
            w.destroy()
        render_exam_preview(self.sf.inner, self.exam, self.questions, self.key.get())


class ExamStatsDialog(Modal):
    def __init__(self, page, exam_id):
        st = page.svc.exams.statistics(page.user, exam_id)
        e = st["exam"]
        super().__init__(page, "Statistics - %s" % e["title"], width=980, height=700,
                         subtitle="%s  •  %s  •  %s" % (e["course_code"], STATUS_LABELS[e["eff_status"]],
                                                                   fmt_window(None, e)))
        grid = tk.Frame(self.body, bg=C["bg2"])
        grid.pack(fill="x")
        stat_grid(grid, [("Submissions", st["submissions"], "✉", C["primary"]),
                         ("Average", st["avg_pct"] or 0, "★", C["cyan"], {"suffix": "%", "decimals": 1}),
                         ("Pass rate", st["pass_rate"] or 0, "✔", C["success"], {"suffix": "%", "decimals": 1}),
                         ("Focus losses", st["total_focus"], "⚠", C["warning"])])
        row = tk.Frame(self.body, bg=C["bg2"])
        row.pack(fill="both", expand=True)
        row.grid_columnconfigure(0, weight=2, uniform="s")
        row.grid_columnconfigure(1, weight=3, uniform="s")
        row.grid_rowconfigure(0, weight=1)
        left = Card(row)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        label(left.body, "Grade distribution", 14, "bold").pack(anchor=D.W)
        BarChart(left.body, st["grades"], grade_palette(), height=200).pack(fill="x")
        label(left.body, "Highest %s  •  Lowest %s  •  Attempts %d (%d running)" % (
            fmt_pct(st["max_pct"]), fmt_pct(st["min_pct"]), st["attempts"], st["running"]), 12,
            color=C["muted"]).pack(anchor=D.W, pady=(6, 0))
        right = Card(row)
        right.grid(row=0, column=1, sticky="nsew")
        label(right.body, "Question performance", 14, "bold").pack(anchor=D.W, pady=(0, 6))
        t = Table(right.body, [("question", "Question", 300), ("type", "Type", 100, "w", lambda v, r: type_label(v)),
                               ("topic", "Topic", 100),
                               ("answered", "Attempts", 70, "center"), ("correct", "Correct", 70, "center"),
                               ("rate", "Correct %", 80, "center", lambda v, r: fmt_pct(v))], height=9,
                  empty="No graded attempts yet.")
        t.pack(fill="both", expand=True)
        t.set_rows(st["per_question"], key=None,
                   tags=lambda r: "success" if r["rate"] >= 70 else ("warning" if r["rate"] >= 40 else "danger"))
        self.add_button("Close", self.close, "primary")


# =============================================================================
# 5c. PAGES - submissions, grading (with audit), results, leaderboard, reports
# =============================================================================
def app_of(widget):
    """The QMSApp instance (Tk root) that owns any widget."""
    return widget._root()


class AnswerReviewDialog(Modal):
    """Read-only answer review (students after release, staff at any time)."""

    def __init__(self, parent, result_id):
        app = app_of(parent)
        r, answers = app.svc.grading.detail(app.user, result_id)
        super().__init__(parent, "Answer Review - %s" % r["exam_title"], width=900, height=720,
                         subtitle="%s  •  attempt %d  •  %s / %s (%s, grade %s)" % (
                             r["student_name"], r["attempt_number"], fmt_num(r["final_score"]),
                             fmt_num(r["total_marks"]), fmt_pct(r["percentage"]), r["letter_grade"]))
        sf = ScrollFrame(self.body, bg=C["bg2"])
        sf.pack(fill="both", expand=True)
        if answers is None:
            empty_state(sf.inner, "Answer review is not available",
                        "Your instructor has not enabled answer review for this examination.").pack(fill="x")
        else:
            for a in answers:
                answer_card(sf.inner, a, staff=app.user["role"] != "student")
        if r.get("feedback"):
            fb = Card(sf.inner, bg=C["card"])
            fb.pack(fill="x", pady=8, padx=(0, 8))
            label(fb.body, "INSTRUCTOR FEEDBACK", 11, "bold", C["purple"]).pack(anchor=D.W)
            label(fb.body, r["feedback"], 13, wraplength=760, justify=D.JL).pack(anchor=D.W, pady=(4, 0))
        self.add_button("Close", self.close, "primary")


class GradingDialog(Modal):
    """Manual grading: partial marks, overall score, restore, feedback, audit history."""

    def __init__(self, parent, result_id, on_change=None):
        self.app = app_of(parent)
        self.svc, self.user, self.result_id, self.on_change = self.app.svc, self.app.user, result_id, on_change
        r, _a = self.svc.grading.detail(self.user, result_id)
        super().__init__(parent, "Manual Grading", width=1040, height=780,
                         subtitle="Every change is recorded in the audit history. The original automatic score is "
                                  "always preserved.")
        self.summary = tk.Frame(self.body, bg=C["bg2"])
        self.summary.pack(fill="x")
        self.nb = ttk.Notebook(self.body, style="QMS.TNotebook")
        self.nb.pack(fill="both", expand=True, pady=(10, 0))
        self.tabs = [tk.Frame(self.nb, bg=C["bg2"]) for _ in range(5)]
        for fr, name in zip(self.tabs, ("Answers & Partial Marks", "Overall Score", "Feedback & Release",
                                        "Adjustment History", "Integrity Log")):
            self.nb.add(fr, text=T(name))
        self.add_button("Close", self.close, "primary")
        self.add_button("Export Result (TXT)", self.export, "secondary", side=D.L)
        self.render()

    def render(self):
        self.r, self.answers = self.svc.grading.detail(self.user, self.result_id)
        r = self.r
        for w in self.summary.winfo_children():
            w.destroy()
        for tab in self.tabs:
            for w in tab.winfo_children():
                w.destroy()
        if r["is_provisional"]:
            box = tk.Frame(self.summary, bg=blend(C["bg2"], C["warning"], 0.15), highlightthickness=1,
                           highlightbackground=C["warning"])
            box.grid(row=2, column=0, columnspan=6, sticky="ew", pady=(6, 0))
            label(box, T("%d written answer(s) awaiting manual grading (%s marks). The result is provisional until "
                         "they are graded." % (r["pending_count"], fmt_num(r["pending_marks"]))), 12, "bold",
                  C["warning"]).pack(anchor=D.W, padx=10, pady=6)
        cells = [("Student", "%s\n%s" % (r["student_name"], r["student_number"] or "@" + r["student_username"]),
                  C["text"]),
                 ("Examination", "%s\n%s %s" % (r["exam_title"][:30], T("Form"), r.get("form_label") or "-"),
                  C["text"]),
                 ("Original auto score", "%s / %s\n%s" % (fmt_num(r["auto_score"]), fmt_num(r["total_marks"]),
                                                          r["auto_letter_grade"]), C["muted"]),
                 ("Current score", "%s / %s\n%s" % (fmt_num(r["final_score"]), fmt_num(r["total_marks"]),
                                                    fmt_pct(r["percentage"])), C["cyan"]),
                 ("Letter grade", "%s\n%s" % (r["letter_grade"], "Passed" if r["passed"] else "Not passed"),
                  grade_color(r["letter_grade"])),
                 ("Status", "%s\n%s" % (GRADING_LABELS[r["grading_status"]],
                                        "Released" if r["released"] else "Not released"), C["purple"])]
        for i, (k, v, col) in enumerate(cells):
            cell = tk.Frame(self.summary, bg=C["card"], highlightthickness=1, highlightbackground=C["border"])
            cell.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0))
            self.summary.grid_columnconfigure(i, weight=1, uniform="sum")
            label(cell, k.upper(), 10, "bold", C["muted"]).pack(anchor=D.W, padx=10, pady=(8, 0))
            label(cell, v, 13, "bold", col, justify=D.JL).pack(anchor=D.W, padx=10, pady=(2, 8))
        label(self.summary, "Submitted %s  •  focus losses: %d  •  clock anomalies: %d%s" % (
            fmt_ts(r["submitted_at"]), r["focus_loss_count"], r.get("clock_anomalies") or 0,
            ("  •  last graded by %s on %s" % (r["grader_name"], fmt_ts(r["graded_at"])))
            if r.get("grader_name") else ""), 11, color=C["muted"], bg=C["bg2"]).grid(
            row=1, column=0, columnspan=6, sticky=D.W, pady=(6, 0))
        self._tab_answers()
        self._tab_overall()
        self._tab_feedback()
        self._tab_history()
        self._tab_integrity()

    def _tab_answers(self):
        tab = self.tabs[0]
        self.mark_fields = {}
        bottom = tk.Frame(tab, bg=C["bg2"])
        bottom.pack(side="bottom", fill="x", pady=(8, 0))
        label(bottom, "Reason (required when changing automatic marks)", 12, "bold", C["muted"],
              bg=C["bg2"]).pack(side=D.L)
        self.q_reason = Field(bottom, width=46)
        self.q_reason.pack(side=D.L, padx=8, fill="x", expand=True)
        Button(bottom, "Save Marks & Comments", self.save_question_marks, kind="primary").pack(side=D.R)
        sf = ScrollFrame(tab, bg=C["bg2"])
        sf.pack(fill="both", expand=True, pady=(8, 0))

        self.comment_fields = {}

        def marks_factory(foot, a):
            label(foot, "Awarded marks", 12, "bold", C["muted"]).pack(side=D.L)
            f = Field(foot, "" if a["awarded_marks"] is None else fmt_num(a["awarded_marks"]), width=6)
            f.pack(side=D.L, padx=8)
            label(foot, T("of %s   (automatic: %s)" % (fmt_num(a["max_marks"]), "manual" if a["needs_manual"]
                                                          else fmt_num(a["auto_marks"]))), 12,
                  color=C["muted"]).pack(side=D.L)
            for frac, txt in ((0, "0"), (0.5, "Half"), (1, "Full")):
                Button(foot, txt, lambda fl=f, v=frac * float(a["max_marks"]): fl.set(fmt_num(v)), kind="ghost",
                       font=F(11, "bold"), height=28, padx=10).pack(side=D.L, padx=2)
            self.mark_fields[a["id"]] = f
            crow = tk.Frame(foot.master, bg=C["card"])
            crow.pack(fill="x", pady=(6, 0))
            label(crow, "Comment to student", 11, "bold", C["muted"]).pack(side=D.L)
            c = Field(crow, a.get("grader_comment", ""), width=60)
            c.pack(side=D.L, fill="x", expand=True, padx=8)
            self.comment_fields[a["id"]] = c
        for a in self.answers or []:
            answer_card(sf.inner, a, staff=True, marks_widget_factory=marks_factory)

    def _tab_overall(self):
        tab = self.tabs[1]
        r = self.r
        card = Card(tab)
        card.pack(fill="x", pady=(10, 0))
        label(card.body, "Set the overall score directly", 15, "bold").pack(anchor=D.W)
        label(card.body, "Use this for bonus marks or corrections. The value must be between 0 and %s."
              % fmt_num(r["total_marks"]), 12, color=C["muted"]).pack(anchor=D.W, pady=(2, 10))
        row = tk.Frame(card.body, bg=C["card"])
        row.pack(fill="x")
        label(row, "New score", 12, "bold", C["muted"]).pack(side=D.L)
        self.new_score = Field(row, fmt_num(r["final_score"]), width=8, on_change=self._preview_score)
        self.new_score.pack(side=D.L, padx=8)
        label(row, "/ %s" % fmt_num(r["total_marks"]), 13, "bold").pack(side=D.L)
        self.score_preview = label(row, "", 13, "bold", C["cyan"])
        self.score_preview.pack(side=D.L, padx=16)
        label(card.body, "Reason / comment *", 12, "bold", C["muted"]).pack(anchor=D.W, pady=(12, 4))
        self.s_reason = TextArea(card.body, height=3)
        self.s_reason.pack(fill="x")
        Button(card.body, "Save Revised Grade", self.save_score, kind="primary").pack(anchor=D.W, pady=(10, 0))
        self._preview_score()
        card2 = Card(tab)
        card2.pack(fill="x", pady=(12, 0))
        label(card2.body, "Restore the original automatic score", 15, "bold").pack(anchor=D.W)
        label(card2.body, "Original: %s / %s (%s). Per-question marks are restored too; the change is audited."
              % (fmt_num(r["auto_score"]), fmt_num(r["total_marks"]), r["auto_letter_grade"]), 12,
              color=C["muted"]).pack(anchor=D.W, pady=(2, 8))
        row2 = tk.Frame(card2.body, bg=C["card"])
        row2.pack(fill="x")
        self.r_reason = Field(row2, "Restored the original automatic score", width=46)
        self.r_reason.pack(side=D.L, fill="x", expand=True)
        Button(row2, "Restore Original", self.restore, kind="warning").pack(side=D.L, padx=8)
        Button(row2, "Mark as Reviewed (no change)", self.mark_reviewed, kind="secondary").pack(side=D.L)

    def _preview_score(self):
        try:
            v = float(self.new_score.get())
            total = float(self.r["total_marks"])
            if v < 0 or v > total:
                raise ValueError
            pct = v / total * 100
            self.score_preview.configure(text=TF("→ %s  •  grade %s", fmt_pct(round(pct, 2)),
                                                                              letter_grade(pct)),
                                         fg=grade_color(letter_grade(pct)))
        except ValueError:
            self.score_preview.configure(text=TF("Enter a number between 0 and %s", fmt_num(self.r["total_marks"])),
                                         fg=C["danger"])

    def _tab_feedback(self):
        tab = self.tabs[2]
        card = Card(tab)
        card.pack(fill="both", expand=True, pady=(10, 0))
        label(card.body, "Feedback for the student", 15, "bold").pack(anchor=D.W)
        label(card.body, "Students see feedback and their grade only when the result is released.", 12,
              color=C["muted"]).pack(anchor=D.W, pady=(2, 8))
        self.feedback = TextArea(card.body, self.r["feedback"], height=8)
        self.feedback.pack(fill="both", expand=True)
        self.release = Toggle(card.body, "Release result & feedback to the student", bool(self.r["released"]))
        self.release.pack(anchor=D.W, pady=10)
        Button(card.body, "Save Feedback", self.save_feedback, kind="primary").pack(anchor=D.W)

    def _tab_history(self):
        rows = self.svc.grading.history(self.user, result_id=self.result_id)
        t = Table(self.tabs[3], [("adjusted_at", "When", 150, "w", fmt_ts_cell),
                                 ("adjustment_type", "Type", 130, "w",
                                  lambda v, r: {"question_marks": "Partial marks", "manual_score": "Manual score",
                                                "restore_original": "Restored original",
                                                "manual_grading": "Manual grading"}.get(v, v)),
                                 ("previous_score", "Previous", 80, "center", lambda v, r: fmt_num(v)),
                                 ("new_score", "New", 70, "center", lambda v, r: fmt_num(v)),
                                 ("previous_grade", "Grade change", 100, "center",
                                  lambda v, r: "%s → %s" % (v, r["new_grade"])),
                                 ("instructor_name", "By", 150), ("reason", "Reason / comment", 340)], height=14,
                  empty="No manual adjustments yet - the automatic score is in effect.")
        t.pack(fill="both", expand=True, pady=(10, 0))
        t.set_rows(rows)

    def _tab_integrity(self):
        rows = self.svc.attempts.focus_events(self.user, self.r["attempt_id"])
        label(self.tabs[4], "Focus monitoring and clock events recorded during the attempt. These are indicators "
                            "for review, not proof of misconduct.", 12, color=C["muted"],
              bg=C["bg2"]).pack(anchor=D.W, pady=(10, 6))
        t = Table(self.tabs[4], [("occurred_at", "Time", 160, "w", fmt_ts_cell), ("event_type", "Event", 160),
                                 ("details", "Details", 480)], height=12, empty="No integrity events recorded.")
        t.pack(fill="both", expand=True)
        t.set_rows(rows, tags=lambda r: "warning" if r["event_type"] in ("focus_lost", "clock_rollback") else None)

    def _done(self, message):
        self.toasts.show(message, "success")
        self.render()
        if self.on_change:
            self.on_change()

    def _call(self, fn, *args):
        try:
            return fn(*args), True
        except QMSError as exc:
            self.toasts.show(str(exc), "error")
        except Exception:
            log.exception("Grading operation failed")
            self.toasts.show("Unexpected error - details were logged.", "error")
        return None, False

    def save_question_marks(self):
        marks = {aid: f.get().strip() for aid, f in self.mark_fields.items()}
        comments = {aid: f.get() for aid, f in self.comment_fields.items()}
        value, ok = self._call(self.svc.grading.adjust_question_marks, self.user, self.result_id, marks,
                               self.q_reason.get(), comments)
        if ok:
            self._done("Grade updated to %s." % fmt_num(value))

    def save_score(self):
        if not confirm(self, "Save revised grade", "Change the score to %s / %s?" % (
                self.new_score.get(), fmt_num(self.r["total_marks"])), ok="Save Grade"):
            return
        value, ok = self._call(self.svc.grading.set_score, self.user, self.result_id, self.new_score.get(),
                               self.s_reason.get())
        if ok:
            self._done("Grade updated to %s." % fmt_num(value))

    def restore(self):
        if confirm(self, "Restore original score", "Restore the original automatic score of %s?" %
                   fmt_num(self.r["auto_score"]), ok="Restore", kind="warning"):
            _v, ok = self._call(self.svc.grading.restore_original, self.user, self.result_id, self.r_reason.get())
            if ok:
                self._done("Original automatic score restored.")

    def mark_reviewed(self):
        _v, ok = self._call(self.svc.grading.mark_reviewed, self.user, self.result_id)
        if ok:
            self._done("Submission marked as reviewed.")

    def save_feedback(self):
        _v, ok = self._call(self.svc.grading.save_feedback, self.user, self.result_id, self.feedback.get(),
                            self.release.get())
        if ok:
            self._done("Feedback saved%s." % (" and released" if self.release.get() else ""))

    def export(self):
        path, ok = self._call(self.svc.reports.student_result_txt, self.user, self.result_id)
        if ok:
            self.toasts.show("Saved %s" % os.path.basename(path), "success", "TXT exported")


def exam_choices(page, all_label="All examinations"):
    """Combobox choices -> exam id mapping for the current user's visible exams."""
    exams = page.svc.exams.list(page.user)
    mapping = {all_label: None}
    for e in exams:
        mapping["#%d  %s (%s)" % (e["id"], e["title"], e["course_code"])] = e["id"]
    return mapping


def duration_cell(_v, row):
    a, b = parse_ts(row.get("started_at")), parse_ts(row.get("submitted_at"))
    return fmt_clock((b - a).total_seconds()) if a and b else "-"


SUBMISSION_COLUMNS = [("id", "Result", 56, "center"), ("student_name", "Student", 160),
                      ("form_label", "Form", 50, "center", lambda v, r: v or "-"),
                      ("student_number", "Student No.", 96), ("exam_title", "Examination", 190),
                      ("attempt_number", "Att.", 44, "center"), ("submitted_at", "Submitted", 140, "w", fmt_ts_cell),
                      ("started_at", "Time used", 76, "center", duration_cell),
                      ("auto_score", "Auto", 60, "center", lambda v, r: fmt_num(v)),
                      ("final_score", "Current", 96, "center", fmt_score),
                      ("percentage", "%", 64, "center", fmt_pct_cell), ("letter_grade", "Grade", 54, "center"),
                      ("focus_loss_count", "Focus", 54, "center"),
                      ("grading_status", "Status", 110, "w", lambda v, r: GRADING_LABELS.get(v, ""))]


class SubmissionsPage(Page):
    page_title = "Student Submissions"
    default_status = "All"

    def build(self, exam_id=None):
        bar = self.toolbar()
        self.exam_map = exam_choices(self)
        names = list(self.exam_map)
        current = next((k for k, v in self.exam_map.items() if v == exam_id), names[0])
        label(bar, "Examination", 12, "bold", C["muted"]).pack(side=D.L, padx=(0, 6))
        self.exam_cb = combo(bar, names, current, width=34, command=self.refresh)
        self.exam_cb.pack(side=D.L)
        label(bar, "Status", 12, "bold", C["muted"]).pack(side=D.L, padx=(14, 6))
        self.status_cb = combo(bar, ["All"] + list(GRADING_LABELS.values()), self.default_status, width=14,
                               command=self.refresh)
        self.status_cb.pack(side=D.L)
        self.search = self.search_box(bar, "Search", self.refresh, width=20)
        self.search.pack(side=D.L, padx=(14, 0))
        self.info = label(self, "", 12, color=C["muted"])
        self.info.pack(anchor=D.W, pady=(0, 6))
        self.table = Table(self, SUBMISSION_COLUMNS, height=14, on_open=lambda r: self.grade(),
                           empty="No submissions match your filters.")
        self.table.pack(fill="both", expand=True)
        self.action_bar(self, [("Open Grading", self.grade, "primary"), ("View Answers", self.view),
                               ("Mark Reviewed", self.reviewed), ("Export Exam Results CSV", self.export)])
        self.refresh()

    def exam_id(self):
        return self.exam_map.get(self.exam_cb.var.get())

    def refresh(self):
        rows = self.run(self.svc.grading.list_results, self.user, self.exam_id(), self.search.field.get().strip(),
                        self.status_cb.var.get())
        if rows is None:
            return
        self.table.set_rows(rows, tags=lambda r: "warning" if r["grading_status"] == "auto" else result_tag(r))
        running = 0
        for e in self.svc.exams.list(self.user):
            if self.exam_id() in (None, e["id"]):
                running += e["in_progress_count"]
        pending = sum(1 for r in rows if r["grading_status"] == "auto")
        self.info.configure(text=T("%d submission(s)  •  %d pending review  •  %d attempt(s) in progress "
                                 "right now" % (len(rows), pending, running)))

    def grade(self):
        row = self.need(self.table, "a submission")
        if row:
            GradingDialog(self, row["id"], self.refresh).show()

    def view(self):
        row = self.need(self.table, "a submission")
        if row:
            AnswerReviewDialog(self, row["id"]).show()

    def reviewed(self):
        row = self.need(self.table, "a submission")
        if row:
            self.run(self.svc.grading.mark_reviewed, self.user, row["id"], ok="Marked as reviewed.")
            self.refresh()

    def export(self):
        if not self.exam_id():
            self.app.toast("Choose a single examination to export its results.", "warning")
            return
        path = self.run(self.svc.reports.exam_results, self.user, self.exam_id())
        if path:
            self.app.toast("Saved %s" % os.path.basename(path), "success", "CSV exported")


class ManualGradingPage(SubmissionsPage):
    page_title = "Manual Grading"
    default_status = "Pending review"


class ResultsPage(Page):
    """Results & Grades (admin) / Grade Management (instructor)."""

    def build(self, exam_id=None):
        self.page_title = "Results & Grades" if self.user["role"] == "admin" else "Grade Management"
        bar = self.toolbar()
        self.exam_map = exam_choices(self)
        names = list(self.exam_map)
        current = next((k for k, v in self.exam_map.items() if v == exam_id), names[0])
        label(bar, "Examination", 12, "bold", C["muted"]).pack(side=D.L, padx=(0, 6))
        self.exam_cb = combo(bar, names, current, width=34, command=self.refresh)
        self.exam_cb.pack(side=D.L)
        label(bar, "Status", 12, "bold", C["muted"]).pack(side=D.L, padx=(14, 6))
        self.status_cb = combo(bar, ["All"] + list(GRADING_LABELS.values()), "All", width=14, command=self.refresh)
        self.status_cb.pack(side=D.L)
        self.search = self.search_box(bar, "Search", self.refresh, width=20)
        self.search.pack(side=D.L, padx=(14, 0))
        nb = ttk.Notebook(self, style="QMS.TNotebook")
        nb.pack(fill="both", expand=True)
        t1, t2 = tk.Frame(nb, bg=C["bg"]), tk.Frame(nb, bg=C["bg"])
        nb.add(t1, text=T("Results"))
        nb.add(t2, text=T("Grade Adjustment History"))
        cols = SUBMISSION_COLUMNS[:7] + SUBMISSION_COLUMNS[8:] + [
            ("released", "Released", 70, "center", fmt_bool)]
        self.table = Table(t1, cols, height=12, on_open=lambda r: self.grade(), empty="No results found.")
        self.table.pack(fill="both", expand=True, pady=(10, 0))
        self.action_bar(t1, [("Open & Grade", self.grade, "primary"), ("View Answers", self.view),
                             ("Release / Withhold", self.toggle_release, "purple"),
                             ("Export Result TXT", self.export_txt), ("Export Results CSV", self.export_csv)])
        self.history = Table(t2, [("adjusted_at", "When", 140, "w", fmt_ts_cell), ("student_name", "Student", 150),
                                  ("exam_title", "Examination", 180), ("adjustment_type", "Type", 120),
                                  ("previous_score", "From", 60, "center", lambda v, r: fmt_num(v)),
                                  ("new_score", "To", 60, "center", lambda v, r: fmt_num(v)),
                                  ("previous_grade", "Grade", 80, "center",
                                   lambda v, r: "%s → %s" % (v, r["new_grade"])),
                                  ("instructor_name", "Adjusted by", 140), ("reason", "Reason", 280)], height=12,
                             on_open=lambda r: GradingDialog(self, r["result_id"], self.refresh).show(),
                             empty="No manual grade adjustments recorded.")
        self.history.pack(fill="both", expand=True, pady=(10, 0))
        self.action_bar(t2, [("Open Result", lambda: self._open_hist(), "primary"),
                             ("Export Adjustment History CSV", self.export_hist)])
        self.refresh()

    def exam_id(self):
        return self.exam_map.get(self.exam_cb.var.get())

    def refresh(self):
        rows = self.run(self.svc.grading.list_results, self.user, self.exam_id(), self.search.field.get().strip(),
                        self.status_cb.var.get())
        if rows is not None:
            self.table.set_rows(rows, tags=result_tag)
        hist = self.run(self.svc.grading.history, self.user, None, self.exam_id())
        if hist is not None:
            self.history.set_rows(hist)

    def _open_hist(self):
        row = self.need(self.history, "an adjustment")
        if row:
            GradingDialog(self, row["result_id"], self.refresh).show()

    def grade(self):
        row = self.need(self.table, "a result")
        if row:
            GradingDialog(self, row["id"], self.refresh).show()

    def view(self):
        row = self.need(self.table, "a result")
        if row:
            AnswerReviewDialog(self, row["id"]).show()

    def toggle_release(self):
        row = self.need(self.table, "a result")
        if row:
            self.run(self.svc.grading.set_released, self.user, row["id"], not row["released"],
                     ok="Result %s." % ("released to the student" if not row["released"] else "withheld"))
            self.refresh()

    def export_txt(self):
        row = self.need(self.table, "a result")
        if row:
            path = self.run(self.svc.reports.student_result_txt, self.user, row["id"])
            if path:
                self.app.toast("Saved %s" % os.path.basename(path), "success", "TXT exported")

    def export_csv(self):
        fn = self.svc.reports.exam_results if self.exam_id() else self.svc.reports.student_results
        path = self.run(fn, self.user, self.exam_id()) if self.exam_id() else self.run(fn, self.user)
        if path:
            self.app.toast("Saved %s" % os.path.basename(path), "success", "CSV exported")

    def export_hist(self):
        path = self.run(self.svc.reports.adjustments, self.user, self.exam_id())
        if path:
            self.app.toast("Saved %s" % os.path.basename(path), "success", "CSV exported")


class Podium(tk.Canvas):
    def __init__(self, master, rows):
        super().__init__(master, height=210, bg=bg_of(master), highlightthickness=0, bd=0)
        self.rows, self.p = rows[:3], 0.0
        self.bind("<Configure>", lambda e: self._draw())
        self.after(100, lambda: Motion.animate(self, 1000, self._step, ease=Motion.ease_back))

    def _step(self, t):
        self.p = t
        self._draw()

    def _draw(self):
        self.delete("all")
        w, h = max(self.winfo_width(), 300), int(self.cget("height"))
        slots = [(1, 0.5, 120, C["warning"]), (0, 0.28, 90, "#CBD5E1"), (2, 0.72, 70, "#D97706")]
        for idx, fx, height, col in slots:
            if idx >= len(self.rows):
                continue
            r = self.rows[idx]
            cx, bw = w * fx, min(150, w * 0.18)
            bh = height * max(0, self.p)
            top = h - 10 - bh
            round_rect(self, cx - bw / 2, top, cx + bw / 2, h - 10, 10, fill=blend(C["card"], col, 0.35),
                       outline=col)
            self.create_text(cx, top + 24, text="#%d" % r["rank"], fill=col, font=F(22, "bold"))
            self.create_text(cx, top - 34, text=r["name"][:22], fill=C["text"], font=F(13, "bold"))
            self.create_text(cx, top - 14, text="%s  •  %s" % (fmt_pct(r["percentage"]), r["grade"]),
                             fill=C["muted"], font=F(12))


class LeaderboardPage(Page):
    page_title = "Leaderboard"

    def build(self):
        bar = self.toolbar()
        if self.user["role"] == "student":
            exams = {}
            for r in self.svc.grading.list_results(self.user):
                if r["released"]:
                    exams["#%d  %s" % (r["exam_id"], r["exam_title"])] = r["exam_id"]
            self.exam_map = {"All examinations (average %)": None}
            self.exam_map.update(exams)
        else:
            self.exam_map = exam_choices(self, "All examinations (average %)")
        label(bar, "Examination", 12, "bold", C["muted"]).pack(side=D.L, padx=(0, 6))
        self.exam_cb = combo(bar, list(self.exam_map), list(self.exam_map)[0], width=40, command=self.refresh)
        self.exam_cb.pack(side=D.L)
        if self.user["role"] != "student":
            Button(bar, "Export CSV", self.export, kind="secondary", icon="⇩").pack(side=D.R)
        label(bar, "Ties share a rank (same percentage and score).", 11, color=C["muted"]).pack(side=D.L, padx=12)
        self.podium_box = tk.Frame(self, bg=C["bg"])
        self.podium_box.pack(fill="x")
        self.table = Table(self, [("rank", "Rank", 60, "center"), ("name", "Student", 220),
                                  ("exam", "Examination", 240),
                                  ("score", "Score", 110, "center",
                                   lambda v, r: "%s / %s" % (fmt_num(v), fmt_num(r["total"]))),
                                  ("percentage", "Percent", 90, "center", fmt_pct_cell),
                                  ("grade", "Grade", 70, "center"),
                                  ("submitted_at", "Submitted", 150, "w", fmt_ts_cell)], height=10,
                           empty="No ranked results yet.")
        self.table.pack(fill="both", expand=True, pady=(8, 0))
        self.refresh()

    def refresh(self):
        rows = self.run(self.svc.grading.leaderboard, self.user, self.exam_map.get(self.exam_cb.var.get()))
        for w in self.podium_box.winfo_children():
            w.destroy()
        if rows is None:
            rows = []
        if rows:
            Podium(self.podium_box, rows).pack(fill="x")
        self.table.set_rows(rows, key=None, tags=lambda r: "me" if r.get("is_me") else (
            "warning" if r["rank"] == 1 else None))

    def export(self):
        path = self.run(self.svc.reports.leaderboard, self.user, self.exam_map.get(self.exam_cb.var.get()))
        if path:
            self.app.toast("Saved %s" % os.path.basename(path), "success", "CSV exported")


class LogsPage(Page):
    page_title = "Activity Logs"

    def build(self):
        bar = self.toolbar()
        self.search = self.search_box(bar, "Search", self.refresh, width=20)
        self.search.pack(side=D.L)
        label(bar, "User", 12, "bold", C["muted"]).pack(side=D.L, padx=(12, 6))
        self.user_f = Field(bar, width=12, on_change=self._debounce)
        self.user_f.pack(side=D.L)
        label(bar, "Role", 12, "bold", C["muted"]).pack(side=D.L, padx=(12, 6))
        self.role_cb = combo(bar, ("All", "Admin", "Instructor", "Student", "System", "Unknown"), "All", width=10,
                             command=self.refresh)
        self.role_cb.pack(side=D.L)
        label(bar, "Action", 12, "bold", C["muted"]).pack(side=D.L, padx=(12, 6))
        self.action_cb = combo(bar, ["All"] + self.svc.logs.actions(self.user), "All", width=20, command=self.refresh)
        self.action_cb.pack(side=D.L)
        self.table = Table(self, [("id", "ID", 56, "center"), ("created_at", "Time", 150, "w", fmt_ts_cell),
                                  ("username", "User", 120), ("role", "Role", 90), ("action", "Action", 180),
                                  ("record_type", "Record", 80),
                                  ("record_id", "Record ID", 76, "center"), ("details", "Details", 360)], height=15)
        self.table.pack(fill="both", expand=True)
        self.count = label(self, "", 12, color=C["muted"])
        self.count.pack(anchor=D.W, pady=(6, 0))
        self.action_bar(self, [("Refresh", self.refresh, "primary"), ("Export Filtered Logs CSV", self.export)])
        self._job = None
        self.refresh()

    def _debounce(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(250, self.refresh)

    def _rows(self, limit=1000):
        return self.svc.logs.list(self.user, self.search.field.get().strip(), self.user_f.get().strip(),
                                  self.role_cb.var.get(), self.action_cb.var.get(), limit)

    def refresh(self):
        rows = self.run(self._rows)
        if rows is not None:
            self.table.set_rows(rows, tags=lambda r: "danger" if "FAILED" in r["action"] or "BLOCKED" in r["action"]
                                else ("warning" if r["action"] in ("FOCUS_LOST", "CLOCK_ANOMALY", "GRADE_ADJUSTED",
                                                                   "ACCOUNT_DEACTIVATED") else None))
            self.count.configure(text=TF("Showing %d most recent matching entries", len(rows)))

    def export(self):
        path = self.run(self.svc.reports.activity_logs_filtered, self.user, self.search.field.get().strip(),
                        self.user_f.get().strip(), self.role_cb.var.get(), self.action_cb.var.get())
        if path:
            self.app.toast("Saved %s" % os.path.basename(path), "success", "CSV exported")


# ---------------------------------------------------------------- settings / profile
class PreferencesCard(Card):
    """Per-user personalisation (theme, motion, notifications)."""

    def __init__(self, master, page):
        super().__init__(master)
        self.page = page
        prefs = page.svc.settings.user_prefs(page.user)
        page.section(self.body, "Appearance & notifications", "Saved for your account on this database.")
        f = self.form = Form(self.body, 2, bg=C["card"])
        f.pack(fill="x")
        f.combo("theme", "Colour theme", list(PALETTES), prefs["theme"] if prefs["theme"] in PALETTES
                else "Midnight Blue")
        f.combo("toast_duration", "Notification duration (seconds)", ("2.5", "3.5", "5", "8"),
                prefs["toast_duration"] if prefs["toast_duration"] in ("2.5", "3.5", "5", "8") else "3.5")
        f.combo("language", "Language", ["en", "ar"], prefs.get("language") or "en",
                labels={"en": "English", "ar": "العربية (Arabic)"})
        f.combo("arabic_shaping", "Arabic text rendering", ["auto", "on", "off"], prefs.get("arabic_shaping") or "auto",
                labels={"auto": "Automatic (recommended)", "on": "Always reshape (Linux style)",
                        "off": "Native (Windows / macOS)"},
                hint="Change only if Arabic letters look disconnected or reversed")
        f.toggle("reduced_motion", "Reduced motion (turn off animations)", prefs["reduced_motion"] == "1",
                 hint="Recommended on slow computers or for motion sensitivity")
        f.newline()
        f.toggle("toast_success", "Show success notifications", prefs["toast_success"] == "1")
        f.toggle("toast_info", "Show information notifications", prefs["toast_info"] == "1",
                 hint="Warnings and errors are always shown")
        Button(self.body, "Save & Apply", self.save, kind="primary").pack(anchor=D.W, pady=(10, 0))

    def save(self):
        v = self.form.values()
        try:
            for key in v:
                val = v[key]
                if isinstance(val, bool):
                    val = "1" if val else "0"
                self.page.svc.settings.set_user(self.page.user, key, val)
        except QMSError as exc:
            self.page.app.toast(str(exc), "error")
            return
        self.page.app.apply_preferences(rebuild=True)
        self.page.app.toast("Preferences applied.", "success")


class PasswordCard(Card):
    def __init__(self, master, page):
        super().__init__(master)
        self.page = page
        page.section(self.body, "Change password", "At least 8 characters with letters and numbers.")
        f = self.form = Form(self.body, 3, bg=C["card"])
        f.pack(fill="x")
        f.entry("current", "Current password", show="•")
        f.entry("new", "New password", show="•")
        f.entry("confirm", "Confirm new password", show="•")
        f.widget("new").var.trace_add("write", lambda *a: self._strength())
        self.meter = ProgressBar(self.body, height=6)
        self.meter.pack(fill="x", pady=(8, 2))
        self.meter_lbl = label(self.body, "Password strength", 11, color=C["muted"])
        self.meter_lbl.pack(anchor=D.W)
        Button(self.body, "Update Password", self.save, kind="primary").pack(anchor=D.W, pady=(10, 0))

    def _strength(self):
        pw = self.form.get("new")
        score = sum([len(pw) >= 8, len(pw) >= 12, bool(re.search(r"[a-z]", pw) and re.search(r"[A-Z]", pw)),
                     bool(re.search(r"\d", pw)), bool(re.search(r"[^A-Za-z0-9]", pw))])
        names = ["Very weak", "Weak", "Fair", "Good", "Strong", "Excellent"]
        cols = [C["danger"], C["danger"], C["warning"], C["warning"], C["success"], C["success"]]
        self.meter.set(score / 5.0, color=cols[score])
        self.meter_lbl.configure(text=TF("Password strength: %s", tr(names[score])), fg=cols[score])

    def save(self):
        v = self.form.values()
        if self.page.run(self.page.svc.auth.change_password, self.page.user, v["current"], v["new"], v["confirm"],
                         ok="Password updated."):
            for key in ("current", "new", "confirm"):
                self.form.set(key, "")


class ProfilePage(Page):
    page_title = "My Profile"

    def build(self):
        sf = ScrollFrame(self, bg=C["bg"])
        sf.pack(fill="both", expand=True)
        root = sf.inner
        u = self.svc.users.get(self.user, self.user["id"])
        head = Card(root)
        head.pack(fill="x", padx=(0, 8))
        row = tk.Frame(head.body, bg=C["card"])
        row.pack(fill="x")
        av = tk.Canvas(row, width=84, height=84, bg=C["card"], highlightthickness=0)
        av.pack(side=D.L)
        av.create_oval(4, 4, 80, 80, fill=blend(C["card"], C["purple"], 0.5), outline=C["purple"], width=2)
        av.create_text(42, 42, text=initials(u["full_name"]), fill="#FFFFFF", font=F(26, "bold"))
        info = tk.Frame(row, bg=C["card"])
        info.pack(side=D.L, padx=18)
        label(info, ("%s %s" % (u.get("title") or "", u["full_name"])).strip() if u["role"] == "instructor"
              else u["full_name"], 22, "bold").pack(anchor=D.W)
        label(info, "@%s  •  %s" % (u["username"], ROLE_LABELS[u["role"]]), 13, color=C["cyan"]).pack(anchor=D.W)
        extra = ["Member since %s" % fmt_ts(u["created_at"]), "Last login %s" % fmt_ts(u["last_login"])]
        if u["role"] == "student" and u["student_number"]:
            extra.insert(0, "Student No. %s" % u["student_number"])
        if u["role"] == "instructor" and u.get("department"):
            extra.insert(0, u["department"])
        label(info, "   •   ".join(extra), 12, color=C["muted"]).pack(anchor=D.W, pady=(4, 0))
        edit = Card(root)
        edit.pack(fill="x", pady=(12, 0), padx=(0, 8))
        self.section(edit.body, "Personal information")
        self.form = Form(edit.body, 2, bg=C["card"])
        self.form.pack(fill="x")
        self.form.entry("full_name", "Full name", u["full_name"])
        self.form.entry("email", "Email", u["email"])
        Button(edit.body, "Save Profile", self.save_profile, kind="primary").pack(anchor=D.W, pady=(8, 0))
        PasswordCard(root, self).pack(fill="x", pady=(12, 0), padx=(0, 8))
        PreferencesCard(root, self).pack(fill="x", pady=(12, 0), padx=(0, 8))

    def save_profile(self):
        v = self.form.values()
        if self.run(self.svc.users.update, self.user, self.user["id"], v, ok="Profile updated."):
            fresh = self.svc.users.get(self.user, self.user["id"])
            self.user["full_name"], self.user["email"] = fresh["full_name"], fresh["email"]


class SettingsPage(Page):
    page_title = "System Settings"

    def build(self):
        sf = ScrollFrame(self, bg=C["bg"])
        sf.pack(fill="both", expand=True)
        root = sf.inner
        PreferencesCard(root, self).pack(fill="x", padx=(0, 8))
        sysc = Card(root)
        sysc.pack(fill="x", pady=(12, 0), padx=(0, 8))
        self.section(sysc.body, "Examination defaults & policies", "Used to pre-fill new examinations.")
        st = self.svc.settings
        f = self.sys_form = Form(sysc.body, 4, bg=C["card"])
        f.pack(fill="x")
        f.entry("default_duration", "Default duration (min)", st.get("default_duration"))
        f.entry("default_total_marks", "Default total marks", st.get("default_total_marks"))
        f.entry("default_pass_percentage", "Default passing %", st.get("default_pass_percentage"))
        f.entry("default_max_attempts", "Default max attempts", st.get("default_max_attempts"))
        modes = {"full": "Full names", "initials": "Initials only", "hidden": "Hidden from students"}
        f.combo("leaderboard_mode", "Leaderboard visibility for students", list(modes.values()),
                modes.get(st.get("leaderboard_mode"), "Full names"), span=2)
        self.modes = {v: k for k, v in modes.items()}
        Button(sysc.body, "Save System Settings", self.save_system, kind="primary").pack(anchor=D.W, pady=(8, 0))
        PasswordCard(root, self).pack(fill="x", pady=(12, 0), padx=(0, 8))
        info = Card(root)
        info.pack(fill="x", pady=(12, 0), padx=(0, 8))
        self.section(info.body, "Application, database and integrations")
        data = self.svc.system.info(self.user)
        facts = [("Application", data["app"]), ("Database", data["database"]),
                 ("Schema version", str(data["schema"])),
                 ("Database size", "%.1f KB" % data["size_kb"] if data["size_kb"] else "-"),
                 ("Connection", TF("University server: %s", self.app.server_url) if self.app.remote
                  else T("Local database on this computer")),
                 ("Local OCR", data["ocr"]["message"]), ("Microsoft sign-in", data["microsoft"]["message"]),
                 ("Environment", "DEMO" if data["demo"] else "Production"),
                 ("Python / Tk", "%s / %s" % (platform.python_version(), tk.TkVersion)),
                 ("Exports folder (this computer)", CFG.export_dir)]
        grid = tk.Frame(info.body, bg=C["card"])
        grid.pack(fill="x")
        for i, (k, v) in enumerate(facts):
            label(grid, k, 12, "bold", C["muted"]).grid(row=i, column=1 if is_rtl() else 0, sticky=D.W, pady=2)
            label(grid, T(v), 12, wraplength=760).grid(row=i, column=0 if is_rtl() else 1, sticky=D.W, padx=16, pady=2)
        counts = "   ".join("%s: %d" % (n, c) for n, c in data["tables"])
        label(info.body, counts, 11, color=C["muted"], wraplength=900).pack(anchor=D.W, pady=(10, 0))
        acts = tk.Frame(info.body, bg=C["card"])
        acts.pack(anchor=D.W, pady=(10, 0))
        if data["dialect"] == "sqlite":
            Button(acts, "Back Up Database", self.backup, kind="secondary", icon="\u21E9").pack(side=D.L)
        Button(acts, "Open Exports Folder", self.open_exports, kind="secondary").pack(side=D.L, padx=8)
        lim = Card(root)
        lim.pack(fill="x", pady=(12, 0), padx=(0, 8))
        self.section(lim.body, "Examination integrity - honest limitations")
        label(lim.body, "• QMS PRO randomizes questions and options, enforces attempt limits, prevents duplicate "
                        "submissions, hides answers during attempts and logs focus changes.\n"
                        "• It runs locally and uses this computer's clock. Clock roll-backs during an open exam "
                        "are detected and logged, but there is no trusted server time.\n"
                        "• Tkinter cannot prevent screenshots, a second device, operating-system tools or other "
                        "outside help. Focus events are indicators for review, not proof.",
              12, color=C["muted"], justify=D.JL, wraplength=900).pack(anchor=D.W)

    def save_system(self):
        v = self.sys_form.values()
        try:
            to_int(v["default_duration"], "Default duration", 1, 600)
            to_float(v["default_total_marks"], "Default total marks", 0, 10000, lo_exclusive=True)
            to_float(v["default_pass_percentage"], "Default passing %", 0, 100)
            to_int(v["default_max_attempts"], "Default max attempts", 1, 50)
            for key in ("default_duration", "default_total_marks", "default_pass_percentage", "default_max_attempts"):
                self.svc.settings.set(self.user, key, v[key])
            self.svc.settings.set(self.user, "leaderboard_mode", self.modes[v["leaderboard_mode"]])
        except QMSError as exc:
            self.app.toast(str(exc), "error")
            return
        self.app.toast("System settings saved.", "success")

    def open_exports(self):
        os.makedirs(CFG.export_dir, exist_ok=True)
        if not open_path(CFG.export_dir):
            alert(self, "Exports folder", "Reports and backups are saved in:\n%s" % CFG.export_dir)

    def backup(self):
        path = self.run(self.svc.system.backup, self.user)
        if isinstance(path, str):
            self.app.toast("Backup saved as %s" % os.path.basename(path), "success")


# =============================================================================
# 5d. STUDENT PAGES
# =============================================================================
class StudentOverviewPage(Page):
    page_title = "Student Overview"

    def build(self):
        sf = ScrollFrame(self, bg=C["bg"])
        sf.pack(fill="both", expand=True)
        root = sf.inner
        HeroBanner(root, "Hello, %s" % self.user["full_name"].split()[0],
                   "Your examinations, results and progress in one place.").pack(fill="x", pady=(0, 16))
        running = self.svc.attempts.running_for_student(self.user)
        if running:
            self._resume_banner(root, running)
        s = self.svc.stats.student(self.user)
        latest = s["latest"]
        stat_grid(root, [
            ("My courses", s["courses"], "▦", C["cyan"]),
            ("Available examinations", s["available"], "▶", C["primary"]),
            ("Completed examinations", s["completed"], "✔", C["success"]),
            ("Pending (not started)", s["pending"], "⏳", C["warning"]),
            ("Average score", s["avg"], "★", C["cyan"], {"suffix": "%", "decimals": 1}),
            ("Latest result", latest["percentage"] if latest else 0, "◆",
             grade_color(latest["letter_grade"]) if latest else C["muted"],
             {"suffix": "%", "decimals": 1, "sub": ("%s • grade %s" % (latest["exam_title"][:22],
                                                                            latest["letter_grade"]))
              if latest else "No released results yet"}),
        ], columns=3)
        row = tk.Frame(root, bg=C["bg"])
        row.pack(fill="both", expand=True, pady=(6, 0))
        row.grid_columnconfigure(0, weight=3, uniform="r")
        row.grid_columnconfigure(1, weight=2, uniform="r")
        res = Card(row)
        res.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.section(res.body, "Latest results", "Only released results are shown with scores.")
        t = Table(res.body, [("exam_title", "Examination", 200), ("attempt_number", "Att.", 44, "center"),
                             ("final_score", "Score", 90, "center", fmt_score),
                             ("percentage", "Percent", 70, "center", fmt_pct_cell),
                             ("letter_grade", "Grade", 56, "center",
                              lambda v, r: v if r["released"] else "Pending"),
                             ("submitted_at", "Submitted", 140, "w", fmt_ts_cell)], height=7,
                  empty="No results yet - take an examination to see it here.",
                  on_open=lambda r: show_result(self, r))
        t.pack(fill="both", expand=True)
        t.set_rows(self.svc.grading.list_results(self.user)[:10], tags=result_tag)
        nt = Card(row)
        nt.grid(row=0, column=1, sticky="nsew")
        self.section(nt.body, "Notifications")
        notes = self.svc.notify.list(self.user, 6)
        if not notes:
            label(nt.body, "You're all caught up.", 12, color=C["muted"]).pack(anchor=D.W)
        for n in notes:
            col = C[{"success": "success", "warning": "warning"}.get(n["kind"], "primary")]
            box = tk.Frame(nt.body, bg=C["card"])
            box.pack(fill="x", pady=3)
            tk.Frame(box, bg=col, width=3).pack(side=D.L, fill="y")
            label(box, "%s\n%s" % (n["title"], fmt_ts(n["created_at"])), 12, justify=D.JL).pack(side=D.L,
                                                                                                 padx=8)
        Button(nt.body, "Open all notifications", self.shell.show_notifications, kind="ghost",
               font=F(12, "bold")).pack(anchor=D.W, pady=(8, 0))

    def _resume_banner(self, root, running):
        box = tk.Frame(root, bg=blend(C["bg"], C["warning"], 0.12), highlightthickness=2,
                       highlightbackground=C["warning"])
        box.pack(fill="x", pady=(0, 14))
        left = running["remaining"]
        label(box, "⏱  Examination in progress: %s (%s)" % (running["title"], running["course_code"]), 15, "bold",
              C["warning"]).pack(side=D.L, padx=16, pady=14)
        label(box, "%s remaining - the timer keeps running." % fmt_clock(left), 12, color=C["text"]).pack(side=D.L)
        Button(box, "Resume Examination", lambda: self.app.open_exam(running["id"]), kind="warning",
               icon="▶").pack(side=D.R, padx=16)
        state = {"p": 0.0}

        def pulse():
            state["p"] += 0.15
            box.configure(highlightbackground=blend(C["bg"], C["warning"], 0.55 + 0.45 * math.sin(state["p"])))
            return not Motion.reduced
        Loop(box, 60, pulse).start()


class ExamCard(tk.Frame):
    def __init__(self, master, page, exam):
        super().__init__(master, bg=C["card"], highlightthickness=1, highlightbackground=C["border"])
        self.page, self.exam = page, exam
        body = tk.Frame(self, bg=C["card"])
        body.pack(fill="both", expand=True, padx=18, pady=16)
        top = tk.Frame(body, bg=C["card"])
        top.pack(fill="x")
        Badge(top, exam["category"], C["purple"]).pack(side=D.L)
        if exam.get("form_label"):
            Badge(top, TF("Form %s", exam["form_label"]), C["cyan"]).pack(side=D.L, padx=6)
        st = exam["eff_status"]
        Badge(top, "In progress" if exam["running_attempt"] else STATUS_LABELS[st],
              C["warning"] if exam["running_attempt"] else status_color(st)).pack(side=D.R)
        label(body, exam["title"], 17, "bold", wraplength=440, justify=D.JL).pack(anchor=D.W, pady=(10, 0))
        label(body, "%s  •  %s  •  %s" % (exam["course_code"], exam["course_name"], exam["creator_name"]),
              12, color=C["cyan"]).pack(anchor=D.W)
        if exam["description"]:
            label(body, exam["description"][:180], 12, color=C["muted"], wraplength=440, justify=D.JL).pack(
                anchor=D.W, pady=(6, 0))
        meta = tk.Frame(body, bg=C["card"])
        meta.pack(fill="x", pady=(10, 0))
        for icon, text in (("⏱", "%d min" % exam["duration_minutes"]), ("?", "%d questions" % exam["question_count"]),
                           ("★", "%s marks" % fmt_num(exam["total_marks"])),
                           ("↻", "%d / %d attempts" % (exam["attempts_used"], exam["max_attempts"]))):
            chip = tk.Frame(meta, bg=C["bg2"])
            chip.pack(side=D.L, padx=(0, 6))
            label(chip, "%s %s" % (icon, text), 11, "bold", C["muted"]).pack(padx=8, pady=4)
        if exam["end_at"] or exam["start_at"]:
            label(body, "Window: %s" % fmt_window(None, exam), 11, color=C["muted"]).pack(anchor=D.W, pady=(8, 0))
        foot = tk.Frame(body, bg=C["card"])
        foot.pack(fill="x", pady=(12, 0))
        if exam["running_attempt"]:
            Button(foot, "Resume Examination", lambda: page.app.open_exam(exam["running_attempt"]), kind="warning",
                   icon="▶").pack(side=D.L)
        else:
            b = Button(foot, "View & Start", self.open, kind="primary", icon="▶")
            b.pack(side=D.L)
            b.set_enabled(exam["can_start"])
            if not exam["can_start"]:
                label(foot, exam["reason"], 12, color=C["warning"]).pack(side=D.L, padx=10)
        for w in (self, body):
            w.bind("<Enter>", lambda e: self.configure(highlightbackground=C["primary"]))
            w.bind("<Leave>", lambda e: self.configure(highlightbackground=C["border"]))

    def open(self):
        ExamIntroDialog(self.page, self.exam).show()


class AvailableExamsPage(Page):
    page_title = "Available Examinations"

    def build(self):
        bar = self.toolbar()
        label(bar, "Examinations assigned to you. Read the instructions carefully before starting.", 12,
              color=C["muted"]).pack(side=D.L)
        Button(bar, "Refresh", self.refresh, kind="secondary", icon="↻").pack(side=D.R)
        self.sf = ScrollFrame(self, bg=C["bg"])
        self.sf.pack(fill="both", expand=True)
        self.refresh()

    def refresh(self):
        for w in self.sf.inner.winfo_children():
            w.destroy()
        self.svc.attempts.finalize_mine(self.user)
        exams = self.run(self.svc.exams.available_for_student, self.user) or []
        if not exams:
            empty_state(self.sf.inner, "No examinations right now",
                        "When an instructor publishes an examination for you it will appear here.",
                        "▣").pack(fill="x")
            return
        grid = tk.Frame(self.sf.inner, bg=C["bg"])
        grid.pack(fill="x", padx=(0, 8))
        grid.grid_columnconfigure(0, weight=1, uniform="ex")
        grid.grid_columnconfigure(1, weight=1, uniform="ex")
        for i, e in enumerate(exams):
            card = ExamCard(grid, self, e)
            card.grid(row=i // 2, column=i % 2, sticky="nsew", padx=(0 if i % 2 == 0 else 12, 0), pady=(0, 12))
            Motion.animate(card, 300 + 60 * i, lambda t, c=card, k=i: c.grid_configure(pady=(int(14 * (1 - t)), 12)))


class ExamIntroDialog(Modal):
    def __init__(self, page, exam):
        super().__init__(page, exam["title"], width=720, height=640,
                         subtitle="%s  •  %s  •  %s" % (exam["course_code"], exam["course_name"],
                                                                   exam["creator_name"]))
        self.page, self.exam = page, exam
        sf = ScrollFrame(self.body, bg=C["bg2"])
        sf.pack(fill="both", expand=True)
        box = sf.inner
        stats = tk.Frame(box, bg=C["bg2"])
        stats.pack(fill="x", pady=(0, 10))
        for k, v in (("Duration", "%d minutes" % exam["duration_minutes"]), ("Questions", exam["question_count"]),
                     ("Total marks", fmt_num(exam["total_marks"])), ("Pass mark", fmt_pct(exam["pass_percentage"])),
                     ("Attempts", "%d of %d used" % (exam["attempts_used"], exam["max_attempts"]))):
            c = tk.Frame(stats, bg=C["card"], highlightthickness=1, highlightbackground=C["border"])
            c.pack(side=D.L, fill="x", expand=True, padx=(0, 6))
            label(c, k.upper(), 10, "bold", C["muted"]).pack(anchor=D.W, padx=10, pady=(8, 0))
            label(c, str(v), 14, "bold").pack(anchor=D.W, padx=10, pady=(0, 8))
        if exam["description"]:
            label(box, exam["description"], 13, wraplength=640, justify=D.JL, bg=C["bg2"]).pack(anchor=D.W,
                                                                                                 pady=(0, 10))
        label(box, "INSTRUCTIONS", 11, "bold", C["cyan"], bg=C["bg2"]).pack(anchor=D.W)
        label(box, exam["instructions"] or "No special instructions.", 13, wraplength=640, justify=D.JL,
              bg=C["bg2"]).pack(anchor=D.W, pady=(4, 12))
        label(box, "RULES", 11, "bold", C["cyan"], bg=C["bg2"]).pack(anchor=D.W)
        rules = ["The timer starts as soon as you press Start and keeps running even if you close the window.",
                 "Your answers are saved automatically every time you select an option.",
                 "When time runs out your examination is submitted %s." % (
                     "automatically" if exam["auto_submit"] else "- answers lock and you must press Submit"),
                 "You can move between questions and mark questions for review."]
        if exam["focus_monitoring"]:
            rules.append("Focus monitoring is ON: leaving the examination window is recorded and reported to "
                         "your instructor.")
        if exam.get("uses_forms"):
            rules.append("This examination uses several forms. Your form is assigned automatically and does not "
                         "change after you start.")
        rules.append("Objective questions are graded automatically as soon as you submit; written answers are "
                     "graded later by your instructor.")
        if exam["end_at"]:
            rules.append("The examination window closes on %s; your time cannot extend beyond it."
                         % fmt_ts(exam["end_at"]))
        for r in rules:
            label(box, "•  " + T(r), 12, color=C["text"], wraplength=640, justify=D.JL, bg=C["bg2"]).pack(
                anchor=D.W, pady=1)
        self.agree = Toggle(box, "I have read and understood the instructions", False, command=self._sync)
        self.agree.pack(anchor=D.W, pady=(14, 0))
        self.start_btn = self.add_button("Start Examination", self.start, "success")
        self.start_btn.set_enabled(False)
        self.add_button("Cancel", self.close)

    def _sync(self):
        self.start_btn.set_enabled(self.agree.get())

    def start(self):
        app = self.page.app
        try:
            attempt_id = app.svc.attempts.start(app.user, self.exam["id"])
        except QMSError as exc:
            self.toasts.show(str(exc), "error")
            return
        self.close(True)
        app.open_exam(attempt_id)


class MyExamsPage(Page):
    page_title = "My Examinations"

    def build(self):
        self.table = Table(self, [("title", "Examination", 240), ("course_code", "Course", 80),
                                  ("attempt_number", "Attempt", 70, "center"),
                                  ("started_at", "Started", 150, "w", fmt_ts_cell),
                                  ("submitted_at", "Submitted", 150, "w", fmt_ts_cell),
                                  ("status", "Status", 120, "w", lambda v, r: {
                                      "in_progress": "In progress", "submitted": "Submitted",
                                      "auto_submitted": "Auto-submitted"}.get(v, v)),
                                  ("final_score", "Score", 100, "center",
                                   lambda v, r: fmt_score(v, r) if r["result_id"] else "-"),
                                  ("letter_grade", "Grade", 70, "center",
                                   lambda v, r: v or ("Pending" if r["result_id"] else "-"))], height=16,
                           on_open=lambda r: self.open(), empty="You have not attempted any examinations yet.")
        self.table.pack(fill="both", expand=True)
        self.action_bar(self, [("Resume", self.resume, "warning"), ("View Result", self.open, "primary"),
                               ("Review Answers", self.review)])
        self.refresh()

    def refresh(self):
        self.svc.attempts.finalize_mine(self.user)
        rows = self.run(self.svc.attempts.list_for_student, self.user)
        if rows is not None:
            self.table.set_rows(rows, tags=lambda r: "warning" if r["status"] == "in_progress" else result_tag(r))

    def resume(self):
        row = self.need(self.table, "an attempt")
        if row:
            if row["status"] != "in_progress":
                self.app.toast("This attempt has already been submitted.", "warning")
            else:
                self.app.open_exam(row["id"])

    def open(self):
        row = self.need(self.table, "an attempt")
        if row:
            if row["status"] == "in_progress":
                self.resume()
            elif row["result_id"]:
                show_result(self, {"id": row["result_id"], "released": row["released"]})

    def review(self):
        row = self.need(self.table, "an attempt")
        if row and row["result_id"]:
            if not row["released"]:
                self.app.toast("This result has not been released yet.", "info")
                return
            self.run(lambda: AnswerReviewDialog(self, row["result_id"]).show())


def show_result(page, row):
    """Open the animated result screen for a student's result (if released)."""
    if not row.get("released"):
        app_of(page).toast("Your instructor has not released this result yet.", "info")
        return
    app = app_of(page)
    try:
        r, answers = app.svc.grading.detail(app.user, row["id"])
    except QMSError as exc:
        app.toast(str(exc), "error")
        return
    ResultRevealDialog(page, r, answers is not None).show()


class MyResultsPage(Page):
    page_title = "My Results"

    def build(self):
        rows = self.svc.grading.list_results(self.user)
        released = [r for r in rows if r["released"]]
        pcts = [r["percentage"] for r in released]
        stat_grid(self, [("Results released", len(released), "✔", C["primary"]),
                         ("Average", sum(pcts) / len(pcts) if pcts else 0, "★", C["cyan"],
                          {"suffix": "%", "decimals": 1}),
                         ("Best", max(pcts) if pcts else 0, "▲", C["success"], {"suffix": "%", "decimals": 1}),
                         ("Passed", sum(1 for r in released if r["passed"]), "⚑", C["purple"])])
        self.table = Table(self, [("exam_title", "Examination", 220), ("course_code", "Course", 80),
                                  ("attempt_number", "Attempt", 64, "center"),
                                  ("final_score", "Score", 100, "center", fmt_score),
                                  ("percentage", "Percent", 80, "center", fmt_pct_cell),
                                  ("letter_grade", "Grade", 60, "center"),
                                  ("passed", "Outcome", 150, "w", lambda v, r: "Pending release" if not r["released"]
                                   else ("Provisional" if r["is_provisional"] else ("Passed" if v else
                                                                                    "Not passed"))),
                                  ("feedback", "Feedback", 160, "w", lambda v, r: (v[:40] + "...") if v and len(v) > 40
                                   else (v or "-")),
                                  ("submitted_at", "Submitted", 140, "w", fmt_ts_cell)], height=11,
                           on_open=lambda r: show_result(self, r), empty="No results yet.")
        self.table.pack(fill="both", expand=True)
        self.table.set_rows(rows, tags=result_tag)
        self.action_bar(self, [("View Result", lambda: self._sel(show_result), "primary"),
                               ("Review Answers", self.review), ("Export Result TXT", self.export_txt),
                               ("Export My Results CSV", self.export_csv),
                               ("Performance Report TXT", self.export_perf)])

    def _sel(self, fn):
        row = self.need(self.table, "a result")
        if row:
            fn(self, row)

    def review(self):
        row = self.need(self.table, "a result")
        if row:
            if not row["released"]:
                self.app.toast("This result has not been released yet.", "info")
            else:
                self.run(lambda: AnswerReviewDialog(self, row["id"]).show())

    def export_txt(self):
        row = self.need(self.table, "a result")
        if row:
            path = self.run(self.svc.reports.student_result_txt, self.user, row["id"])
            if isinstance(path, str):
                self.app.toast("Saved %s" % os.path.basename(path), "success", "TXT exported")

    def export_csv(self):
        path = self.run(self.svc.reports.student_results, self.user)
        if isinstance(path, str):
            self.app.toast("Saved %s" % os.path.basename(path), "success", "CSV exported")

    def export_perf(self):
        path = self.run(self.svc.reports.performance_txt, self.user)
        if isinstance(path, str):
            self.app.toast("Saved %s" % os.path.basename(path), "success", "TXT exported")


class SubmittedDialog(Modal):
    """Success animation after an examination is submitted."""

    def __init__(self, parent, auto, released):
        super().__init__(parent, "Examination Submitted", width=480)
        self.cv = tk.Canvas(self.body, width=420, height=150, bg=C["bg2"], highlightthickness=0)
        self.cv.pack()
        msg = ("Time ran out, so your answers were submitted automatically." if auto
               else "Your answers were submitted successfully.")
        label(self.body, msg, 14, "bold", bg=C["bg2"], wraplength=420).pack(pady=(4, 2))
        label(self.body, "Your result is ready to view." if released else
              "Your result will be available when your instructor releases it.", 12, color=C["muted"],
              bg=C["bg2"], wraplength=420).pack()
        self.released = released
        self.add_button("View Result" if released else "Done", lambda: self.close(True), "success")
        if released:
            self.add_button("Later", lambda: self.close(False))
        Motion.animate(self.cv, 900, self._draw, ease=Motion.ease_out)

    def _draw(self, t):
        cv = self.cv
        cv.delete("all")
        cx, cy = 210, 75
        r = 50 * min(1.0, t * 1.6)
        cv.create_oval(cx - r - 10, cy - r - 10, cx + r + 10, cy + r + 10, fill=blend(C["bg2"], C["success"], 0.12),
                       outline="")
        cv.create_oval(cx - r, cy - r, cx + r, cy + r, fill=blend(C["bg2"], C["success"], 0.3), outline=C["success"],
                       width=3)
        k = max(0.0, (t - 0.45) / 0.55)
        if k > 0:
            p1, p2, p3 = (cx - 22, cy + 2), (cx - 6, cy + 18), (cx + 24, cy - 16)
            if k < 0.4:
                f = k / 0.4
                cv.create_line(p1[0], p1[1], p1[0] + (p2[0] - p1[0]) * f, p1[1] + (p2[1] - p1[1]) * f,
                               fill=C["success"], width=6, capstyle="round")
            else:
                f = (k - 0.4) / 0.6
                cv.create_line(p1[0], p1[1], p2[0], p2[1], p2[0] + (p3[0] - p2[0]) * f, p2[1] + (p3[1] - p2[1]) * f,
                               fill=C["success"], width=6, capstyle="round", joinstyle="round")


# =============================================================================
# 6. EXAMINATION WINDOW (timer, navigator, focus monitoring, auto-submission)
# =============================================================================
class OptionCard(tk.Frame):
    def __init__(self, master, slot, text, on_pick, multi=False):
        super().__init__(master, bg=C["card"], highlightthickness=2, highlightbackground=C["border"], cursor="hand2")
        self.slot, self.multi = slot, multi
        self.selected = self.hover = self.locked = False
        self.badge = tk.Canvas(self, width=36, height=36, bg=C["card"], highlightthickness=0)
        self.badge.pack(side=D.L, padx=14, pady=12)
        self.lbl = tk.Label(self, text=shape(text), font=F(15), fg=C["text"], bg=C["card"], justify=D.JL,
                            anchor=D.W, wraplength=700)
        self.lbl.pack(side=D.L, fill="x", expand=True, padx=(0, 14), pady=10)
        for w in (self, self.badge, self.lbl):
            w.bind("<Button-1>", lambda e: on_pick(self.slot))
            w.bind("<Enter>", lambda e: self._hover(True))
            w.bind("<Leave>", lambda e: self._hover(False))
        self._paint()

    def _hover(self, value):
        self.hover = value
        self._paint()

    def set(self, selected, locked=False):
        self.selected, self.locked = selected, locked
        self._paint()

    def _paint(self):
        if self.selected:
            bg, border, fg = blend(C["card"], C["primary"], 0.22), C["primary"], C["text"]
        elif self.hover and not self.locked:
            bg, border, fg = C["hover"], blend(C["border"], C["primary"], 0.5), C["text"]
        else:
            bg, border, fg = C["card"], C["border"], C["text"] if not self.locked else C["muted"]
        for w in (self, self.badge, self.lbl):
            w.configure(bg=bg)
        self.configure(highlightbackground=border, cursor="arrow" if self.locked else "hand2")
        self.lbl.configure(fg=fg)
        b = self.badge
        b.delete("all")
        if self.multi:
            round_rect(b, 4, 4, 32, 32, 6, fill=C["primary"] if self.selected else bg,
                       outline=C["primary"] if self.selected else C["muted"], width=2)
        else:
            b.create_oval(3, 3, 33, 33, fill=C["primary"] if self.selected else bg,
                          outline=C["primary"] if self.selected else C["muted"], width=2)
        b.create_text(18, 18, text=chr(65 + self.slot), fill="#FFFFFF" if self.selected else C["muted"],
                      font=F(13, "bold"))


class ExamWindow(tk.Toplevel):
    def __init__(self, app, attempt_id, on_finish):
        super().__init__(app)
        self.app, self.svc, self.student, self.attempt_id, self.on_finish = app, app.svc, app.user, attempt_id, on_finish
        self.prefs_getter = app.prefs_getter
        self.toasts = ToastManager(self, app.prefs_getter)
        self.view = self.svc.attempts.view(self.student, attempt_id)
        if self.view["status"] != "in_progress":
            raise AttemptClosed("This examination has already been submitted.")
        self.items = self.view["items"]
        self.idx = min(max(0, self.view["current_index"]), max(0, len(self.items) - 1))
        self.deadline = self.view["deadline"]
        self.rem_anchor, self.anchor_mono = float(self.view["remaining"]), time.monotonic()
        self.text_jobs = {}
        self.last_beat = time.monotonic()
        self.total_seconds = max(1.0, (self.deadline - self.view["started"]).total_seconds())
        self.finished = self.submitting = self.timeup = False
        self.warned5 = self.warned1 = False
        self.has_focus = True
        self.focus_job = None
        self.focus_count = self.view["focus_loss_count"]
        self.title("%s - %s (%s)" % (APP_NAME, self.view["title"], tr("Examination in progress")))
        self.configure(bg=C["bg"])
        self.minsize(1040, 660)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry("%dx%d+20+20" % (min(1400, sw - 40), min(880, sh - 80)))
        try:
            self.state("zoomed")
        except tk.TclError:
            try:
                self.attributes("-zoomed", True)
            except tk.TclError:
                pass
        self.protocol("WM_DELETE_WINDOW", self.request_leave)
        self._build()
        self.show_question(self.idx, animate=False)
        self._refresh_nav()
        if self.view["focus_monitoring"]:
            self.bind("<FocusOut>", self._on_focus_out, add="+")
            self.bind("<FocusIn>", self._on_focus_in, add="+")
        for key, fn in (("<Left>", lambda: self.go(1 if is_rtl() else -1)),
                        ("<Right>", lambda: self.go(-1 if is_rtl() else 1)), ("<Key-f>", self.toggle_flag)):
            self.bind(key, lambda e, f=fn: None if self._typing() else f())
        for n in range(6):
            self.bind("<Key-%d>" % (n + 1), lambda e, k=n: None if self._typing() else self.pick(k))
        self.loop = Loop(self, 500, self.tick).start()
        self.tick()
        self.after(300, self._grab_focus)

    def _grab_focus(self):
        try:
            self.lift()
            self.focus_force()
        except tk.TclError:
            pass

    # -------------------------------------------------------------- layout
    def _build(self):
        v = self.view
        head = tk.Frame(self, bg=C["bg2"])
        head.pack(fill="x")
        self.head_sep = tk.Frame(self, bg=C["border"], height=1)
        self.head_sep.pack(fill="x")
        left = tk.Frame(head, bg=C["bg2"])
        left.pack(side=D.L, padx=24, pady=12)
        label(left, "%s  •  %s" % (v["course_code"], v["course_name"]), 12, "bold", C["cyan"]).pack(anchor=D.W)
        label(left, v["title"], 20, "bold").pack(anchor=D.W)
        label(left, T("Candidate: %s  •  attempt %d" % (v["student_name"], v["attempt_number"])) +
              ("   •   " + TF("Form %s", v["form_label"]) if v.get("form_label") else ""), 12,
              color=C["muted"]).pack(anchor=D.W)
        right = tk.Frame(head, bg=C["bg2"])
        right.pack(side=D.R, padx=24, pady=8)
        self.ring = Ring(right, size=84, thickness=7, bg=C["bg2"])
        self.ring.pack(side=D.R)
        tbox = tk.Frame(right, bg=C["bg2"])
        tbox.pack(side=D.R, padx=12)
        label(tbox, "TIME REMAINING", 10, "bold", C["muted"]).pack(anchor=D.E)
        self.time_lbl = label(tbox, "--:--", 26, "bold")
        self.time_lbl.pack(anchor=D.E)
        self.deadline_lbl = label(tbox, TF("Ends at %s", (now_dt() + timedelta(seconds=self.rem_anchor)).strftime("%H:%M:%S")), 11, color=C["muted"])
        self.deadline_lbl.pack(anchor=D.E)
        mid = tk.Frame(head, bg=C["bg2"])
        mid.pack(side=D.R, padx=30)
        self.progress_lbl = label(mid, "", 12, "bold", C["muted"])
        self.progress_lbl.pack(anchor=D.W)
        self.progress = ProgressBar(mid, height=8, width=240)
        self.progress.pack(anchor=D.W, pady=(6, 6))
        self.focus_lbl = label(mid, "", 12, "bold", C["muted"])
        self.focus_lbl.pack(anchor=D.W)
        self._update_focus_label()
        self.banner = tk.Frame(self, bg=C["bg"])
        self.banner_lbl = tk.Label(self.banner, text="", font=F(14, "bold"), fg="#FFFFFF", bg=C["bg"], pady=8)
        self.banner_lbl.pack(fill="x")
        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=24, pady=18)
        side = tk.Frame(body, bg=C["card"], width=330, highlightthickness=1, highlightbackground=C["border"])
        side.pack(side=D.R, fill="y", padx=(18, 0))
        side.pack_propagate(False)
        label(side, "Question navigator", 15, "bold").pack(anchor=D.W, padx=18, pady=(16, 8))
        nav_sf = ScrollFrame(side, bg=C["card"])
        nav_sf.pack(fill="both", expand=True, padx=12)
        self.cells = []
        for i, _item in enumerate(self.items):
            cv = tk.Canvas(nav_sf.inner, width=48, height=44, bg=C["card"], highlightthickness=0, cursor="hand2")
            cv.grid(row=i // 5, column=i % 5, padx=3, pady=3)
            cv.bind("<Button-1>", lambda e, k=i: self.show_question(k))
            self.cells.append(cv)
        legend = tk.Frame(side, bg=C["card"])
        legend.pack(fill="x", padx=18, pady=(8, 4))
        for text, col, outline in (("Answered", C["primary"], C["primary"]), ("Unanswered", C["card"], C["border"]),
                                   ("Marked for review", C["warning"], C["warning"]),
                                   ("Current", C["card"], C["cyan"])):
            row = tk.Frame(legend, bg=C["card"])
            row.pack(anchor=D.W, pady=1)
            sw_ = tk.Canvas(row, width=16, height=16, bg=C["card"], highlightthickness=0)
            sw_.pack(side=D.L)
            sw_.create_rectangle(2, 2, 14, 14, fill=col, outline=outline, width=2)
            label(row, text, 12, color=C["muted"]).pack(side=D.L, padx=6)
        self.counts_lbl = label(side, "", 12, "bold", C["text"], justify=D.JL)
        self.counts_lbl.pack(anchor=D.W, padx=18, pady=(8, 8))
        self.submit_btn = Button(side, "Submit Examination", self.request_submit, kind="success", width=294,
                                 height=46, icon="✔")
        self.submit_btn.pack(padx=18, pady=(0, 18))
        main = tk.Frame(body, bg=C["bg"])
        main.pack(side=D.L, fill="both", expand=True)
        self.q_holder = tk.Frame(main, bg=C["bg"])
        self.q_holder.pack(fill="both", expand=True)
        nav = tk.Frame(main, bg=C["bg"])
        nav.pack(fill="x", pady=(12, 0))
        self.prev_btn = Button(nav, "Previous", lambda: self.go(-1), kind="secondary", icon="←", width=140)
        self.prev_btn.pack(side=D.L)
        self.flag_btn = Button(nav, "Mark for Review", self.toggle_flag, kind="secondary", icon="⚑", width=200)
        self.flag_btn.pack(side=D.L, padx=10)
        self.clear_btn = Button(nav, "Clear Answer", self.clear_answer, kind="ghost", width=140)
        self.clear_btn.pack(side=D.L)
        self.next_btn = Button(nav, "Next  →", lambda: self.go(1), kind="primary", width=140)
        self.next_btn.pack(side=D.R)
        self.saved_lbl = label(nav, "Answers are saved automatically", 11, color=C["muted"])
        self.saved_lbl.pack(side=D.R, padx=16)

    # -------------------------------------------------------------- questions
    def _typing(self):
        try:
            return isinstance(self.focus_get(), (tk.Entry, tk.Text))
        except (KeyError, tk.TclError):
            return False

    def show_question(self, index, animate=True):
        if not self.items:
            return
        self._flush_text()
        direction = (1 if index >= self.idx else -1) * (-1 if is_rtl() else 1)
        self.idx = max(0, min(index, len(self.items) - 1))
        item = self.items[self.idx]
        for w in self.q_holder.winfo_children():
            w.destroy()
        card = tk.Frame(self.q_holder, bg=C["bg"])
        top = tk.Frame(card, bg=C["bg"])
        top.pack(fill="x")
        label(top, T("QUESTION %d OF %d" % (self.idx + 1, len(self.items))), 13, "bold", C["primary"]).pack(side=D.L)
        Badge(top, T("%s mark(s)" % fmt_num(item["marks"])), C["cyan"]).pack(side=D.R)
        Badge(top, type_label(item["type"]), C["purple"]).pack(side=D.R, padx=6)
        if item["flagged"]:
            Badge(top, "⚑ Marked for review", C["warning"]).pack(side=D.R)
        if item.get("section"):
            label(card, item["section"], 11, color=C["muted"]).pack(anchor=D.W, pady=(6, 0))
        self.q_lbl = label(card, item["text"], 19, "bold", wraplength=760)
        self.q_lbl.pack(anchor=D.W, pady=(12, 18))
        self.option_cards, self.text_widget = [], None
        if item["type"] in ("mcq", "mcq_multi", "tf"):
            if item["type"] == "mcq_multi":
                label(card, "Select ALL correct answers.", 12, "bold", C["warning"]).pack(anchor=D.W, pady=(0, 6))
            for slot, (_letter, text, key) in enumerate(item["options"]):
                oc = OptionCard(card, slot, text, self.pick, multi=item["type"] == "mcq_multi")
                oc.pack(fill="x", pady=5)
                oc.set(key in item["selected"], locked=self.timeup)
                self.option_cards.append(oc)
            hint = "Shortcuts: number keys select an answer  •  ← / → move  •  F mark for review"
        else:
            label(card, "Type your answer below - it is saved automatically." if item["type"] == "short" else
                  "Write your answer below - it is saved automatically and graded by your instructor.", 12,
                  "bold", C["muted"]).pack(anchor=D.W, pady=(0, 6))
            if item["type"] == "short":
                w = Field(card, item["text_answer"], width=60, font=F(16))
                w.pack(fill="x")
                w.entry.bind("<KeyRelease>", lambda e: self._text_changed(), add="+")
                w.entry.bind("<FocusOut>", lambda e: self._flush_text(), add="+")
            else:
                w = TextArea(card, item["text_answer"], height=10)
                w.pack(fill="both", expand=True)
                w.text.bind("<KeyRelease>", lambda e: self._text_changed(), add="+")
                w.text.bind("<FocusOut>", lambda e: self._flush_text(), add="+")
            if self.timeup:
                w.set_enabled(False)
            self.text_widget = w
            hint = "Your answer is saved automatically while you type."
        label(card, hint, 11, color=blend(C["muted"], C["bg"], 0.35)).pack(anchor=D.W, pady=(10, 0))
        card.place(x=0, y=0, relwidth=1, relheight=1)
        self.q_holder.bind("<Configure>", self._rewrap)
        self._rewrap()
        if animate:
            Motion.animate(card, 220, lambda t: card.place_configure(x=int(36 * direction * (1 - t))))
        self.prev_btn.set_enabled(self.idx > 0)
        self.next_btn.set_enabled(self.idx < len(self.items) - 1)
        self.flag_btn.set_text("Marked for Review" if item["flagged"] else "Mark for Review", icon="⚑")
        self.flag_btn.set_kind("warning" if item["flagged"] else "secondary")
        self._refresh_nav()
        try:
            self.svc.attempts.set_current(self.student, self.attempt_id, self.idx)
        except QMSError:
            pass

    def _text_changed(self):
        pos = self.items[self.idx]["position"]
        if pos in self.text_jobs:
            self.after_cancel(self.text_jobs[pos])
        self.saved_lbl.configure(text=T("Typing..."), fg=C["muted"])
        self.text_jobs[pos] = self.after(800, self._flush_text)

    def _flush_text(self):
        """Save the current short/essay answer (debounced while typing)."""
        w = getattr(self, "text_widget", None)
        if w is None or self.finished or self.timeup or not self.items:
            return
        item = self.items[self.idx]
        if item["type"] not in ("short", "essay"):
            return
        job = self.text_jobs.pop(item["position"], None)
        if job:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
        try:
            text = w.get().strip()
        except tk.TclError:
            return
        if text == (item["text_answer"] or "").strip():
            return
        if self._save(item, {"text": text}):
            item["text_answer"] = text
            self._refresh_nav()

    def _rewrap(self, _e=None):
        width = max(400, self.q_holder.winfo_width() - 40)
        try:
            self.q_lbl.configure(wraplength=width)
            for oc in self.option_cards:
                oc.lbl.configure(wraplength=width - 110)
        except tk.TclError:
            pass

    def go(self, delta):
        j = self.idx + delta
        if 0 <= j < len(self.items):
            self.show_question(j)

    def pick(self, slot):
        if self.finished or self.submitting or not self.items:
            return
        if self.timeup:
            self.toasts.show("Time is up - answers can no longer be changed.", "warning")
            return
        item = self.items[self.idx]
        if item["type"] not in ("mcq", "mcq_multi", "tf") or slot >= len(item["options"]):
            return
        key = item["options"][slot][2]
        if item["type"] == "mcq_multi":
            new = [k for k in item["selected"] if k != key] if key in item["selected"] else item["selected"] + [key]
        else:
            if item["selected"] == [key]:
                return
            new = [key]
        if self._save(item, new if item["type"] == "mcq_multi" else key):
            item["selected"] = new
            for oc in self.option_cards:
                oc.set(item["options"][oc.slot][2] in new)
            self._refresh_nav()

    def clear_answer(self):
        item = self.items[self.idx] if self.items else None
        if not item or self.timeup or not (item["selected"] or item["text_answer"]):
            return
        if self._save(item, None):
            item["selected"], item["text_answer"] = [], ""
            if self.text_widget is not None:
                self.text_widget.set("")
            for oc in self.option_cards:
                oc.set(False)
            self._refresh_nav()

    def _save(self, item, option):
        self.saved_lbl.configure(text=T("Saving..."), fg=C["muted"])
        try:
            self.svc.attempts.save_answer(self.student, self.attempt_id, item["position"], option)
        except AttemptClosed as exc:
            self._closed(str(exc))
            return False
        except QMSError as exc:
            self.toasts.show(str(exc), "error")
            return False
        except Exception:
            log.exception("Saving an answer failed")
            self.toasts.show("Your answer could not be saved. Please try again.", "error")
            return False
        self.saved_lbl.configure(text=TF("✔ Answer saved at %s", now_dt().strftime("%H:%M:%S")),
                                 fg=C["success"])
        return True

    def toggle_flag(self):
        if self.finished or self.timeup or not self.items:
            return
        item = self.items[self.idx]
        try:
            self.svc.attempts.set_flag(self.student, self.attempt_id, item["position"], not item["flagged"])
        except AttemptClosed as exc:
            self._closed(str(exc))
            return
        except QMSError as exc:
            self.toasts.show(str(exc), "error")
            return
        item["flagged"] = not item["flagged"]
        self.show_question(self.idx, animate=False)

    def _refresh_nav(self):
        answered = sum(1 for it in self.items if it["selected"] or (it["text_answer"] or "").strip())
        flagged = sum(1 for it in self.items if it["flagged"])
        for i, (cv, it) in enumerate(zip(self.cells, self.items)):
            cv.delete("all")
            cur = i == self.idx
            if it["flagged"]:
                fill, outline, fg = blend(C["card"], C["warning"], 0.75), C["warning"], "#0B1120"
            elif it["selected"] or (it["text_answer"] or "").strip():
                fill, outline, fg = C["primary"], C["primary"], "#FFFFFF"
            else:
                fill, outline, fg = C["bg2"], C["border"], C["muted"]
            if cur:
                round_rect(cv, 1, 1, 47, 43, 10, fill="", outline=C["cyan"], width=3)
            round_rect(cv, 5, 5, 43, 39, 8, fill=fill, outline=outline, width=1)
            cv.create_text(24, 22, text=str(i + 1), fill=fg, font=F(13, "bold"))
            if it["flagged"] and (it["selected"] or it["text_answer"]):
                cv.create_oval(35, 6, 42, 13, fill=C["primary"], outline="")
        total = len(self.items) or 1
        self.progress.set(answered / float(total), color=C["success"] if answered == total else C["primary"])
        self.progress_lbl.configure(text=T("Answered %d of %d" % (answered, len(self.items))))
        self.counts_lbl.configure(text=T("● Answered: %d" % answered) + "\n" + T(
            "○ Unanswered: %d" % (len(self.items) - answered)) + "\n" + T("⚑ Marked for review: %d" % flagged))

    # -------------------------------------------------------------- timer
    def remaining(self):
        """Remaining seconds anchored on the server/database clock, advanced by a monotonic timer."""
        return self.rem_anchor - (time.monotonic() - self.anchor_mono)

    def tick(self):
        if self.finished:
            return False
        mono = time.monotonic()
        if mono - self.last_beat >= 5:
            self.last_beat = mono
            try:
                rem, _eff = self.svc.attempts.heartbeat(self.student, self.attempt_id, mono - self.anchor_mono)
                self.rem_anchor, self.anchor_mono = float(rem), mono
            except Exception:
                log.exception("Heartbeat failed")
        remaining = self.remaining()
        self._draw_timer(remaining)
        if remaining <= 300 and not self.warned5 and remaining > 60:
            self.warned5 = True
            self.show_banner("⚠  5 minutes remaining - review your answers and submit.", C["warning"])
            self.toasts.show("Less than 5 minutes remaining.", "warning", "Time almost finished")
            self.bell()
        if remaining <= 60 and not self.warned1 and remaining > 0:
            self.warned1 = self.warned5 = True
            self.show_banner("⚠  FINAL MINUTE - your examination will be submitted automatically."
                             if self.view["auto_submit"] else "⚠  FINAL MINUTE - submit your examination now.",
                             C["danger"])
            self.toasts.show("Less than 1 minute remaining!", "warning", "Critical warning")
            self.bell()
        if remaining <= 0:
            self._time_up()
            return False
        return True

    def _draw_timer(self, remaining):
        remaining = max(0.0, remaining)
        frac = remaining / self.total_seconds
        if remaining <= 60:
            col, glow = C["danger"], (math.sin(time.monotonic() * 6) + 1) / 2 if not Motion.reduced else 0
        elif remaining <= 300:
            col, glow = C["warning"], 0
        else:
            col, glow = C["cyan"], 0
        self.ring.draw(frac, "⏱", "", color=col, text_size=24, glow=glow)
        self.time_lbl.configure(text=fmt_clock(remaining), fg=col if remaining <= 300 else C["text"])

    def show_banner(self, text, color):
        self.banner.configure(bg=color)
        self.banner_lbl.configure(text=T(text), bg=color, fg="#0B1120" if color == C["warning"] else "#FFFFFF")
        self.banner.pack(fill="x", after=self.head_sep)
        state = {"n": 0}

        def flash():
            state["n"] += 1
            c = color if state["n"] % 2 else blend(color, C["bg"], 0.35)
            self.banner.configure(bg=c)
            self.banner_lbl.configure(bg=c)
            return state["n"] < 8 and not Motion.reduced
        Loop(self.banner, 260, flash).start()

    def _time_up(self):
        if self.timeup:
            return
        self.timeup = True
        self._draw_timer(0)
        for oc in getattr(self, "option_cards", []):
            oc.set(oc.selected, locked=True)
        for b in (self.flag_btn, self.clear_btn):
            b.set_enabled(False)
        if getattr(self, "text_widget", None) is not None:
            self.text_widget.set_enabled(False)
        if self.view["auto_submit"]:
            self.show_banner("⏱  Time is up - submitting your examination automatically...", C["danger"])
            self.after(800, lambda: self.do_submit(auto=True))
        else:
            self.show_banner("⏱  Time is up. Your answers are locked - press Submit Examination.", C["danger"])
            self.toasts.show("Time is up. Please submit your examination.", "warning")

    def _closed(self, message):
        if "already been submitted" in message:
            self.finish(self.svc.attempts.result_for_attempt(self.student, self.attempt_id))
        else:
            self._time_up()

    # -------------------------------------------------------------- focus monitoring
    def _on_focus_out(self, _e=None):
        if self.focus_job is None and not self.finished:
            self.focus_job = self.after(250, self._check_focus)

    def _check_focus(self):
        self.focus_job = None
        if self.finished or self.submitting:
            return
        try:
            focused = self.focus_get()
        except (KeyError, tk.TclError):
            focused = True
        if focused is None and self.has_focus:
            self.has_focus = False
            try:
                self.focus_count = self.svc.attempts.record_focus(self.student, self.attempt_id, "focus_lost",
                                                                  "Examination window lost focus")
            except QMSError:
                return
            self._update_focus_label(flash=True)
            self.show_banner("⚠  Focus lost (%d). Leaving the examination window is recorded and reported."
                             % self.focus_count, C["warning"])
            self.toasts.show("Leaving the examination window was recorded (%d)." % self.focus_count, "warning",
                             "Focus warning")

    def _on_focus_in(self, _e=None):
        if not self.has_focus and not self.finished:
            self.has_focus = True
            try:
                self.svc.attempts.record_focus(self.student, self.attempt_id, "focus_regained",
                                               "Returned to the examination window")
            except QMSError:
                pass

    def _update_focus_label(self, flash=False):
        if not self.view["focus_monitoring"]:
            self.focus_lbl.configure(text=T("Focus monitoring off"), fg=C["muted"])
            return
        col = C["warning"] if self.focus_count else C["success"]
        self.focus_lbl.configure(text=TF("◉ Focus warnings: %d", self.focus_count), fg=col)

    # -------------------------------------------------------------- submit / leave
    def request_submit(self):
        if self.finished or self.submitting:
            return
        self._flush_text()
        unanswered = sum(1 for it in self.items if not (it["selected"] or (it["text_answer"] or "").strip()))
        flagged = sum(1 for it in self.items if it["flagged"])
        parts = ["Submit your examination now? You cannot change answers afterwards."]
        if unanswered:
            parts.append("• %d question(s) are unanswered." % unanswered)
        if flagged:
            parts.append("• %d question(s) are marked for review." % flagged)
        if confirm(self, "Submit examination", "\n".join(parts), ok="Submit Examination",
                   kind="warning" if unanswered or flagged else "success") and not self.finished:
            self.do_submit(auto=False)

    def do_submit(self, auto=False):
        if self.submitting or self.finished:
            return
        if not self.timeup:
            self._flush_text()
        self.submitting = True
        self.submit_btn.set_enabled(False)
        overlay = tk.Frame(self, bg=C["bg"])
        overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
        inner = tk.Frame(overlay, bg=C["bg"])
        inner.place(relx=0.5, rely=0.45, anchor="center")
        Spinner(inner, 56).pack()
        label(inner, "Submitting and grading your examination...", 16, "bold").pack(pady=(14, 2))
        label(inner, "Please do not close the application.", 12, color=C["muted"]).pack()
        self.after(700, lambda: self._finalize(auto, overlay))

    def _finalize(self, auto, overlay):
        try:
            result_id = self.svc.attempts.submit(self.student, self.attempt_id, auto=auto)
        except AttemptClosed:
            result_id = self.svc.attempts.result_for_attempt(self.student, self.attempt_id)
        except Exception:
            log.exception("Submission failed")
            overlay.destroy()
            self.submitting = False
            self.submit_btn.set_enabled(True)
            alert(self, "Submission problem", "Your answers are saved, but the submission could not be completed. "
                                              "Please try again.", "danger")
            return
        self.finish(result_id, auto)

    def request_leave(self):
        if self.finished:
            return
        if self.submitting:
            return
        if confirm(self, "Leave examination", "Leave the examination window?\n\nYour answers are saved, but the "
                   "timer KEEPS RUNNING. You can resume from your dashboard until the time runs out.",
                   ok="Leave", kind="warning"):
            self._flush_text()
            try:
                self.svc.attempts.leave(self.student, self.attempt_id)
            except QMSError:
                pass
            self.finish(None, left=True)

    def finish(self, result_id, auto=False, left=False):
        if self.finished:
            return
        self.finished = True
        self.loop.stop()
        if self.focus_job:
            try:
                self.after_cancel(self.focus_job)
            except tk.TclError:
                pass
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()
        self.on_finish(result_id, auto, left)


# =============================================================================
# 7. APPLICATION
# =============================================================================


class Stepper(tk.Canvas):
    """Animated wizard progress indicator (clickable steps, mirrored in Arabic)."""

    def __init__(self, master, steps, on_click):
        super().__init__(master, height=74, bg=bg_of(master), highlightthickness=0, bd=0)
        self.steps, self.on_click = steps, on_click
        self.current, self.pos = 0, 0.0
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Button-1>", self._click)

    def set(self, index):
        start, self.current = self.pos, index

        def step(t):
            self.pos = start + (index - start) * t
            self._draw()
        Motion.animate(self, 380, step)

    def _xs(self):
        w = max(self.winfo_width(), 400)
        n = len(self.steps)
        xs = [80 + (w - 160) * i / float(n - 1) for i in range(n)]
        return xs[::-1] if is_rtl() else xs

    def _click(self, e):
        for i, x in enumerate(self._xs()):
            if abs(e.x - x) < 40:
                self.on_click(i)
                return

    def _draw(self):
        self.delete("all")
        xs = self._xs()
        y = 24
        self.create_line(xs[0], y, xs[-1], y, fill=C["border"], width=4, capstyle="round")
        frac = self.pos / float(len(xs) - 1)
        self.create_line(xs[0], y, xs[0] + (xs[-1] - xs[0]) * frac, y, fill=C["primary"], width=4, capstyle="round")
        for i, (x, name) in enumerate(zip(xs, self.steps)):
            done, cur = i < self.current, i == self.current
            if cur:
                self.create_oval(x - 20, y - 20, x + 20, y + 20, fill=blend(bg_of(self), C["primary"], 0.25),
                                 outline="")
            on = done or cur
            self.create_oval(x - 14, y - 14, x + 14, y + 14, fill=C["primary"] if on else C["card"],
                             outline=C["primary"] if on else C["border"], width=2)
            self.create_text(x, y, text="✔" if done else str(i + 1), fill="#FFFFFF" if on else C["muted"],
                             font=F(12, "bold"))
            self.create_text(x, y + 34, text=T(name), fill=C["text"] if cur else C["muted"],
                             font=F(12, "bold" if cur else "normal"))


class ExamBuilderPage(Page):
    """Six-step examination builder: basics, settings, questions, forms, preview, publish."""
    STEPS = ("Basic Information", "Settings", "Questions", "Forms", "Preview", "Save & Publish")

    def build(self, exam_id=None, preset=None):
        self.exam_id, self.exam, self.locked, self.links, self.assigned = exam_id, None, False, [], set()
        preset = preset or {}
        self.course_map = course_choices(self, only_active=True)
        if not self.course_map:
            raise QMSError("You are not assigned to any active course yet. Ask the administrator to assign one.")
        if exam_id:
            self.exam = self.svc.exams.get(self.user, exam_id)
            if self.exam["status"] == "archived":
                raise QMSError("Archived examinations are read-only.")
            self.locked = self.exam["attempt_count"] > 0
            for q in self.svc.exams.questions_for(self.user, exam_id):
                q["marks"] = q.pop("link_marks")
                self.links.append(q)
            self.assigned = set(self.svc.exams.assignments(self.user, exam_id))
            self.page_title = TF("Edit Examination - %s", self.exam["title"])
        else:
            self.page_title = "Create Examination"
            if preset.get("question_ids"):
                for qid in preset["question_ids"]:
                    try:
                        q = self.svc.questions.get(self.user, qid)
                    except QMSError:
                        continue
                    if q["status"] == "approved":
                        self.links.append(q)
        self.preset = preset
        self.stepper = Stepper(self, self.STEPS, self.go)
        self.stepper.pack(fill="x")
        if self.locked:
            warn = tk.Frame(self, bg=blend(C["bg"], C["warning"], 0.14), highlightthickness=1,
                            highlightbackground=C["warning"])
            warn.pack(fill="x", pady=(0, 8))
            label(warn, T("⚠  %d student attempt(s) exist. Questions, forms, total marks, passing percentage and "
                          "randomization are locked to protect existing results." % self.exam["attempt_count"]), 12,
                  color=C["warning"], wraplength=1100).pack(anchor=D.W, padx=12, pady=8)
        footer = tk.Frame(self, bg=C["bg"])
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        Button(footer, "Cancel", self.cancel, kind="ghost").pack(side=D.L)
        self.next_btn = Button(footer, "Next  →" if not is_rtl() else "←  Next", self.next, kind="primary",
                               width=130)
        self.next_btn.pack(side=D.R)
        self.back_btn = Button(footer, "←  Back" if not is_rtl() else "Back  →", self.back,
                               kind="secondary", width=120)
        self.back_btn.pack(side=D.R, padx=8)
        draft_text = "Save as Draft" if not self.exam or self.exam["status"] == "draft" else "Save Changes"
        Button(footer, draft_text, lambda: self.save("draft"), kind="secondary").pack(side=D.R, padx=8)
        self.holder = tk.Frame(self, bg=C["bg"])
        self.holder.pack(fill="both", expand=True)
        self.frames = [self._build_basic(), self._build_settings(), self._build_questions(), self._build_forms(),
                       self._build_preview(), self._build_publish()]
        self.step = None
        self.go(0)

    # -------------------------------------------------------------- step 1
    def _build_basic(self):
        sf = ScrollFrame(self.holder, bg=C["bg"])
        e = self.exam or {}
        card = Card(sf.inner)
        card.pack(fill="x", padx=(0, 10))
        self.section(card.body, "Basic information", "Every examination belongs to one of your courses.")
        f = self.basic = Form(card.body, 2, bg=C["card"])
        f.pack(fill="x")
        cid = e.get("course_id") or self.preset.get("course_id")
        current = next((k for k, v in self.course_map.items() if v == cid), list(self.course_map)[0])
        f.combo("course", "Course *", list(self.course_map), current, span=2, command=self._course_changed)
        f.entry("title", "Examination title *", e.get("title", self.preset.get("title", "")))
        f.combo("category", "Category", CATEGORIES, e.get("category", "Quiz"))
        f.text("description", "Description", e.get("description", ""), height=3)
        f.text("instructions", "Instructions for students", e.get("instructions", self.preset.get("instructions") or (
            "Read every question carefully. Your answers are saved automatically. The examination is submitted "
            "automatically when the timer reaches zero.")), height=4)
        if self.locked:
            f.set_enabled("course", False)
        aud = Card(sf.inner)
        aud.pack(fill="x", pady=(12, 0), padx=(0, 10))
        self.section(aud.body, "Students", "Only students enrolled in the course can take the examination.")
        self.assign_all = Toggle(aud.body, "All students enrolled in the course", bool(e.get("assign_all", 1)),
                                 command=self._sync_assign)
        self.assign_all.pack(anchor=D.W, pady=(0, 8))
        top = tk.Frame(aud.body, bg=C["card"])
        top.pack(fill="x", pady=(0, 6))
        self.stu_search = Field(top, width=26, on_change=self._fill_students)
        self.stu_search.pack(side=D.L)
        Button(top, "Select all shown", self._select_all, kind="secondary", font=F(12, "bold")).pack(side=D.L, padx=8)
        Button(top, "Clear", self._clear_students, kind="ghost", font=F(12, "bold")).pack(side=D.L)
        self.stu_count = label(top, "", 12, color=C["muted"])
        self.stu_count.pack(side=D.R)
        wrap = tk.Frame(aud.body, bg=C["input"], highlightthickness=1, highlightbackground=C["border"])
        wrap.pack(fill="x")
        self.stu_list = tk.Listbox(wrap, selectmode="multiple", exportselection=False, height=7, bg=C["input"],
                                   fg=C["text"], selectbackground=C["primary"], selectforeground="#FFFFFF",
                                   relief="flat", font=F(13), highlightthickness=0, activestyle="none",
                                   disabledforeground=C["muted"], justify=D.JL)
        self.stu_list.pack(fill="x", padx=6, pady=6)
        self.stu_list.bind("<<ListboxSelect>>", self._on_stu_select)
        self._visible_students = []
        self._load_students()
        return sf

    def course_id(self):
        return self.course_map.get(self.basic.get("course"))

    def _course_changed(self):
        foreign = [q for q in self.links if q.get("course_id") not in (None, self.course_id())]
        if foreign:
            self.links = [q for q in self.links if q not in foreign]
            self.app.toast(T("%d question(s) from another course were removed." % len(foreign)), "warning")
        self.assigned = set()
        self._load_students()
        if hasattr(self, "bank_table"):
            self._fill_bank()
            self._refresh_links()

    def _load_students(self):
        try:
            self.students = self.svc.courses.students(self.user, self.course_id())
        except QMSError:
            self.students = []
        self._fill_students()

    def _fill_students(self):
        term = self.stu_search.get().strip().lower()
        self.stu_list.configure(state="normal")
        self.stu_list.delete(0, "end")
        self._visible_students = [s for s in self.students if s["is_active"] and (not term or term in (
            "%s %s %s" % (s["full_name"], s["username"], s["student_number"])).lower())]
        for i, s in enumerate(self._visible_students):
            self.stu_list.insert("end", shape("  %s   (@%s)   %s" % (s["full_name"], s["username"],
                                                                     s["student_number"])))
            if s["id"] in self.assigned:
                self.stu_list.selection_set(i)
        self._sync_assign()

    def _on_stu_select(self, _e=None):
        if self.assign_all.get():
            return
        chosen = set(self.stu_list.curselection())
        for i, s in enumerate(self._visible_students):
            (self.assigned.add if i in chosen else self.assigned.discard)(s["id"])
        self._update_count()

    def _select_all(self):
        if not self.assign_all.get():
            self.stu_list.selection_set(0, "end")
            self._on_stu_select()

    def _clear_students(self):
        if not self.assign_all.get():
            self.stu_list.selection_clear(0, "end")
            self._on_stu_select()

    def _update_count(self):
        self.stu_count.configure(text=T("All enrolled students (%d)" % len(self.students)) if self.assign_all.get()
                                 else T("%d student(s) selected" % len(self.assigned)))

    def _sync_assign(self):
        if hasattr(self, "stu_list"):
            self.stu_list.configure(state="disabled" if self.assign_all.get() else "normal")
            self._update_count()

    # -------------------------------------------------------------- step 2
    def _build_settings(self):
        sf = ScrollFrame(self.holder, bg=C["bg"])
        e = self.exam or {}
        st = self.svc.settings
        card = Card(sf.inner)
        card.pack(fill="x", padx=(0, 10))
        self.section(card.body, "Timing & grading", "Each examination has its own independent settings.")
        f = self.settings_form = Form(card.body, 4, bg=C["card"])
        f.pack(fill="x")
        f.entry("duration_minutes", "Duration (minutes) *", e.get("duration_minutes", st.get("default_duration")))
        f.entry("total_marks", "Total marks *", fmt_num(e.get("total_marks", st.get("default_total_marks"))))
        f.entry("pass_percentage", "Passing percentage *",
                fmt_num(e.get("pass_percentage", st.get("default_pass_percentage"))))
        f.entry("max_attempts", "Maximum attempts *", e.get("max_attempts", st.get("default_max_attempts")))
        auto = True
        if self.exam:
            auto = abs(float(self.exam["total_marks"]) - sum(float(q["marks"]) for q in self.links)) < 1e-9
        self.auto_total = Toggle(card.body, "Total marks = sum of question marks (recommended)", auto,
                                 command=self._sync_total)
        self.auto_total.pack(anchor=D.W, pady=(6, 0))
        label(card.body, "Scores are scaled to the total marks. Letter grades: A ≥ 90%, B ≥ 80%, "
                         "C ≥ 70%, F below 70%.", 11, color=C["muted"]).pack(anchor=D.W, pady=(4, 0))
        win = Card(sf.inner)
        win.pack(fill="x", pady=(12, 0), padx=(0, 10))
        self.section(win.body, "Availability window", "Optional. Format: YYYY-MM-DD HH:MM (24-hour). Leave empty "
                                                      "for no limit.")
        grid = tk.Frame(win.body, bg=C["card"])
        grid.pack(fill="x")
        grid.grid_columnconfigure(0, weight=1)
        grid.grid_columnconfigure(1, weight=1)
        self.start_field = self._date_field(grid, 0, "Start date/time", fmt_input_ts(e.get("start_at")),
                                            [("Now", lambda: self.start_field.set(now_dt().strftime(INPUT_TS_FMT))),
                                             ("+1 day", lambda: self._shift(self.start_field, days=1)),
                                             ("Clear", lambda: self.start_field.set(""))])
        self.end_field = self._date_field(grid, 1, "End date/time", fmt_input_ts(e.get("end_at")),
                                          [("+2 hours", lambda: self._shift(self.end_field, hours=2, base=True)),
                                           ("+1 day", lambda: self._shift(self.end_field, days=1, base=True)),
                                           ("+1 week", lambda: self._shift(self.end_field, days=7, base=True)),
                                           ("Clear", lambda: self.end_field.set(""))])
        opts = Card(sf.inner)
        opts.pack(fill="x", pady=(12, 0), padx=(0, 10))
        self.section(opts.body, "Behaviour, integrity and result visibility")
        g = self.flags = Form(opts.body, 2, bg=C["card"])
        g.pack(fill="x")
        flags = [("randomize_questions", "Randomize question order", "Per attempt, or inside each generated form"),
                 ("randomize_options", "Randomize answer options", "The correct answer always follows its option"),
                 ("show_results", "Show results immediately after submission",
                  "Objective questions are graded instantly"),
                 ("allow_review", "Allow students to review their answers", "After the result is visible"),
                 ("show_correct_answers", "Show correct answers in the review", "Subject to the release option below"),
                 ("show_question_feedback", "Show question-by-question feedback", "Correct / incorrect and marks"),
                 ("focus_monitoring", "Enable focus-loss monitoring", "Logs when the exam window loses focus"),
                 ("auto_submit", "Automatic submission at time-out", "Recommended")]
        for key, text, hint in flags:
            g.toggle(key, text, bool(e.get(key, 1)), hint=hint)
        g.combo("answer_key_release", "Release the answer key", ["immediate", "after_close", "manual"],
                e.get("answer_key_release", "immediate"), span=2,
                labels={"immediate": "Immediately with the result", "after_close": "After the examination closes",
                        "manual": "Only when I release it"})
        if self.locked:
            for key in ("total_marks", "pass_percentage"):
                f.set_enabled(key, False)
            for key in ("randomize_questions", "randomize_options"):
                g.set_enabled(key, False)
            self.auto_total.set_enabled(False)
        self._sync_total()
        return sf

    def _date_field(self, grid, col, text, value, quick):
        cell = tk.Frame(grid, bg=C["card"])
        cell.grid(row=0, column=(1 - col) if is_rtl() else col, sticky="ew", padx=5)
        label(cell, text, 12, "bold", C["muted"]).pack(anchor=D.W)
        field = Field(cell, value)
        field.pack(fill="x", pady=(4, 4))
        row = tk.Frame(cell, bg=C["card"])
        row.pack(anchor=D.W)
        for t, cmd in quick:
            Button(row, t, cmd, kind="ghost", font=F(11, "bold"), height=30, padx=10).pack(side=D.L, padx=(0, 4))
        return field

    def _shift(self, field, days=0, hours=0, base=False):
        """Quick date buttons: end dates are relative to the start (or now)."""
        ref = (parse_ts(self.start_field.get()) if base else parse_ts(field.get())) or now_dt()
        field.set((ref + timedelta(days=days, hours=hours)).strftime(INPUT_TS_FMT))

    def _question_sum(self):
        return round(sum(float(q["marks"]) for q in self.links), 2)

    def _sync_total(self):
        if not hasattr(self, "settings_form"):
            return
        if self.auto_total.get() and not self.locked:
            self.settings_form.set_enabled("total_marks", True)
            self.settings_form.set("total_marks", fmt_num(self._question_sum() or 1))
            self.settings_form.set_enabled("total_marks", False)
        elif not self.locked:
            self.settings_form.set_enabled("total_marks", True)

    # -------------------------------------------------------------- step 3
    def _build_questions(self):
        frame = tk.Frame(self.holder, bg=C["bg"])
        frame.grid_columnconfigure(0, weight=1, uniform="q")
        frame.grid_columnconfigure(1, weight=1, uniform="q")
        frame.grid_rowconfigure(0, weight=1)
        left = Card(frame, pad=14)
        left.grid(row=0, column=1 if is_rtl() else 0, sticky="nsew", padx=5)
        head = tk.Frame(left.body, bg=C["card"])
        head.pack(fill="x")
        label(head, "Examination question pool", 15, "bold").pack(side=D.L)
        self.q_summary = label(head, "", 12, "bold", C["cyan"])
        self.q_summary.pack(side=D.R)
        self.exam_table = Table(left.body, [("pos", "#", 36, "center"), ("question_text", "Question", 250),
                                            ("question_type", "Type", 110, "w", lambda v, r: type_label(v)),
                                            ("correct_display", "Key", 70, "center", lambda v, r: v),
                                            ("marks", "Marks", 56, "center", lambda v, r: fmt_num(v))], height=12,
                                empty="No questions yet - add verified questions from the bank.",
                                on_open=lambda r: self._preview_q(r))
        self.exam_table.pack(fill="both", expand=True, pady=(8, 0))
        bar = tk.Frame(left.body, bg=C["card"])
        bar.pack(fill="x", pady=(8, 0))
        self.q_buttons = []
        for text, cmd, kind in (("▲", lambda: self._move(-1), "secondary"),
                                ("▼", lambda: self._move(1), "secondary"),
                                ("Set Marks", self._set_marks, "secondary"), ("Edit", self._edit_q, "secondary"),
                                ("Remove", self._remove_q, "danger")):
            b = Button(bar, text, cmd, kind=kind, font=F(12, "bold"), height=34, padx=12)
            b.pack(side=D.L, padx=(0, 6))
            self.q_buttons.append(b)
        right = Card(frame, pad=14)
        right.grid(row=0, column=0 if is_rtl() else 1, sticky="nsew", padx=5)
        head = tk.Frame(right.body, bg=C["card"])
        head.pack(fill="x")
        label(head, "Verified questions (course bank)", 15, "bold").pack(side=D.L)
        nb = Button(head, "New Question", self._new_q, kind="purple", icon="✚", font=F(12, "bold"), height=32)
        nb.pack(side=D.R)
        self.q_buttons.append(nb)
        filt = tk.Frame(right.body, bg=C["card"])
        filt.pack(fill="x", pady=(8, 0))
        self.bank_search = Field(filt, width=20, on_change=self._fill_bank)
        self.bank_search.pack(side=D.L)
        self.bank_type = combo(filt, ("All",) + QUESTION_TYPES, "All", width=18, command=self._fill_bank,
                               labels=dict(TYPE_LABELS, All="All types"))
        self.bank_type.pack(side=D.L, padx=6)
        self.bank_diff = combo(filt, ("All",) + DIFFICULTIES, "All", width=8, command=self._fill_bank)
        self.bank_diff.pack(side=D.L)
        self.bank_table = Table(right.body, [("id", "ID", 40, "center"), ("question_text", "Question", 240),
                                             ("question_type", "Type", 100, "w", lambda v, r: type_label(v)),
                                             ("topic", "Topic", 90), ("marks", "Marks", 54, "center",
                                                                       lambda v, r: fmt_num(v))], height=11,
                                empty="No verified questions. Import or create questions and verify their keys.",
                                on_open=lambda r: self._add_q())
        self.bank_table.pack(fill="both", expand=True, pady=(8, 0))
        bar2 = tk.Frame(right.body, bg=C["card"])
        bar2.pack(fill="x", pady=(8, 0))
        b1 = Button(bar2, "Add Selected", self._add_q, kind="primary", font=F(12, "bold"), height=34)
        b1.pack(side=D.L, padx=(0, 6))
        b2 = Button(bar2, "Add All Shown", self._add_all, kind="secondary", font=F(12, "bold"), height=34)
        b2.pack(side=D.L)
        Button(bar2, "Preview", lambda: self._preview_q(self.bank_table.selected()), kind="ghost",
               font=F(12, "bold"), height=34).pack(side=D.L, padx=6)
        self.q_buttons += [b1, b2]
        if self.locked:
            for b in self.q_buttons:
                b.set_enabled(False)
        self._fill_bank()
        self._refresh_links()
        return frame

    def _fill_bank(self):
        rows = self.run(self.svc.questions.list, self.user, self.bank_search.get().strip(), "All",
                        self.bank_diff.var.get(), self.course_id(), self.bank_type.var.get(), "approved")
        if rows is not None:
            used = {q["id"] for q in self.links}
            self.bank_table.set_rows([r for r in rows if r["id"] not in used])

    def _refresh_links(self, select=None):
        for i, q in enumerate(self.links):
            q["pos"] = i + 1
        self.exam_table.set_rows(self.links, tags=question_tag)
        if select is not None and str(select) in self.exam_table.rows:
            self.exam_table.tree.selection_set(str(select))
            self.exam_table.tree.see(str(select))
        self.q_summary.configure(text=T("%d question(s)  •  %s marks" % (len(self.links),
                                                                               fmt_num(self._question_sum()))))
        self._sync_total()

    def _add_q(self):
        row = self.need(self.bank_table, "a bank question")
        if row and not self.locked:
            self.links.append(dict(row))
            self._refresh_links()
            self._fill_bank()

    def _add_all(self):
        if self.locked:
            return
        rows = list(self.bank_table.rows.values())
        if not rows:
            self.app.toast("No bank questions to add.", "warning")
            return
        self.links += [dict(r) for r in rows]
        self._refresh_links()
        self._fill_bank()
        self.app.toast(T("%d question(s) added." % len(rows)), "success")

    def _remove_q(self):
        row = self.need(self.exam_table, "an examination question")
        if row:
            self.links = [q for q in self.links if q["id"] != row["id"]]
            self._refresh_links()
            self._fill_bank()

    def _move(self, delta):
        row = self.need(self.exam_table, "an examination question")
        if not row:
            return
        i = next(k for k, q in enumerate(self.links) if q["id"] == row["id"])
        j = i + delta
        if 0 <= j < len(self.links):
            self.links[i], self.links[j] = self.links[j], self.links[i]
            self._refresh_links(select=row["id"])

    def _set_marks(self):
        row = self.need(self.exam_table, "an examination question")
        if not row:
            return
        value = prompt(self, "Question marks", T("Marks for question %d in this examination" % row["pos"]),
                       fmt_num(row["marks"]), subtitle=row["question_text"][:120])
        if value is None:
            return
        try:
            row["marks"] = to_float(value, "Marks", 0, 1000, lo_exclusive=True)
        except ValidationError as exc:
            self.app.toast(str(exc), "error")
            return
        self._refresh_links(select=row["id"])

    def _edit_q(self):
        row = self.need(self.exam_table, "an examination question")
        if not row:
            return
        if not QuestionService.can_edit(self.user, row):
            self.app.toast("You can only edit questions you created. You can change this exam's marks instead.",
                           "warning")
            return
        if QuestionDialog(self, self.svc.questions.get(self.user, row["id"])).show():
            fresh = self.svc.questions.get(self.user, row["id"])
            if fresh["status"] != "approved":
                self.links = [q for q in self.links if q["id"] != row["id"]]
                self.app.toast("The edited question is no longer verified and was removed from the pool.", "warning")
            else:
                row.update({k: fresh[k] for k in fresh if k != "marks"})
            self._refresh_links()
            self._fill_bank()

    def _new_q(self):
        qid = QuestionDialog(self, course_id=self.course_id()).show()
        if qid:
            q = self.svc.questions.get(self.user, qid)
            if q["status"] == "approved":
                self.links.append(q)
                self._refresh_links(select=qid)
            else:
                self.app.toast("Saved as a draft - verify its answer key before adding it to an examination.",
                               "warning")
            self._fill_bank()

    def _preview_q(self, row):
        if row:
            QuestionPreviewDialog(self, row).show()
        else:
            self.app.toast("Please select a question first.", "warning")

    # -------------------------------------------------------------- step 4 forms
    def _build_forms(self):
        self.forms_frame = tk.Frame(self.holder, bg=C["bg"])
        return self.forms_frame

    def _render_forms(self):
        for w in self.forms_frame.winfo_children():
            w.destroy()
        if not self.exam_id:
            box = Card(self.forms_frame)
            box.pack(fill="x")
            label(box.body, "Multiple examination forms (A, B, C ...)", 16, "bold").pack(anchor=D.W)
            label(box.body, "Forms are generated from the saved question pool. Save the examination as a draft "
                            "first, then generate, preview and approve the forms. You can also skip this step to "
                            "use a single version with per-attempt shuffling.", 12, color=C["muted"],
                  wraplength=900).pack(anchor=D.W, pady=(4, 10))
            Button(box.body, "Save Draft and Set Up Forms", lambda: self.save("draft", stay=True), kind="primary"
                   ).pack(anchor=D.W)
            return
        FormsPanel(self.forms_frame, self, self.exam_id).pack(fill="both", expand=True)

    # -------------------------------------------------------------- step 5 & 6
    def _build_preview(self):
        frame = tk.Frame(self.holder, bg=C["bg"])
        top = tk.Frame(frame, bg=C["bg"])
        top.pack(fill="x", pady=(0, 6))
        label(top, "Student view of the question pool (each form may order questions and options differently).",
              12, color=C["muted"]).pack(side=D.L)
        self.key_toggle = Toggle(top, "Show answer key", False, command=self._render_preview)
        self.key_toggle.pack(side=D.R)
        self.preview_sf = ScrollFrame(frame, bg=C["bg"])
        self.preview_sf.pack(fill="both", expand=True)
        return frame

    def _render_preview(self):
        for w in self.preview_sf.inner.winfo_children():
            w.destroy()
        render_exam_preview(self.preview_sf.inner, self.collect(), self.links, self.key_toggle.get())
        self.preview_sf.to_top()

    def _build_publish(self):
        sf = ScrollFrame(self.holder, bg=C["bg"])
        self.publish_box = sf.inner
        return sf

    def _render_publish(self):
        box = self.publish_box
        for w in box.winfo_children():
            w.destroy()
        data = self.collect()
        card = Card(box)
        card.pack(fill="x", padx=(0, 10))
        status = self.exam["eff_status"] if self.exam else "draft"
        head = tk.Frame(card.body, bg=C["card"])
        head.pack(fill="x")
        label(head, data["title"] or "(untitled examination)", 20, "bold").pack(side=D.L)
        Badge(head, STATUS_LABELS[status], status_color(status)).pack(side=D.R)
        label(card.body, self.basic.get("course"), 12, color=C["muted"]).pack(anchor=D.W)
        checks = []
        try:
            self.svc.exams.validate(dict(data, assign_all=self.assign_all.get()))
            checks.append((True, "Basic information and settings are valid"))
        except ValidationError as exc:
            checks.append((False, str(exc)))
        unverified = [q for q in self.links if q["question_type"] in OBJECTIVE_TYPES and q.get("key_problems")]
        checks.append((bool(self.links) and not unverified, T("%d question(s), %s marks in total" % (
            len(self.links), fmt_num(self._question_sum()))) + (
            "" if not unverified else " - " + T("Correct answer not configured."))))
        end = parse_ts(data["end_at"])
        checks.append((not end or end > now_dt(), TF("Availability: %s", tr(fmt_window(None, data)))))
        checks.append((self.assign_all.get() or bool(self.assigned), T("Audience: all enrolled students")
                       if self.assign_all.get() else T("Audience: %d selected student(s)" % len(self.assigned))))
        server_problems = []
        if self.exam_id:
            server_problems = self.run(self.svc.exams.check_publish, self.user, self.exam_id) or []
            if server_problems is True:
                server_problems = []
            for p in server_problems:
                checks.append((False, p))
        else:
            checks.append((False, "Save the examination to run the full publication checks (forms, enrollment)."))
        lst = tk.Frame(card.body, bg=C["card"])
        lst.pack(fill="x", pady=(14, 6))
        for ok, text in checks:
            row = tk.Frame(lst, bg=C["card"])
            row.pack(fill="x", pady=3)
            label(row, "✔" if ok else "✖", 14, "bold", C["success"] if ok else C["danger"]).pack(side=D.L)
            label(row, text, 13, color=C["text"] if ok else C["danger"], wraplength=900).pack(side=D.L, padx=8)
        ready = all(ok for ok, _t in checks[:4]) and not server_problems
        start = parse_ts(data["start_at"])
        acts = Card(box)
        acts.pack(fill="x", pady=(12, 0), padx=(0, 10))
        self.section(acts.body, "Choose what to do", "Publishing requires every check above to pass. Saved changes "
                                                     "are re-checked by the server.")
        grid = tk.Frame(acts.body, bg=C["card"])
        grid.pack(fill="x")
        options = [("Save as Draft" if status == "draft" else "Save Changes", "Keep editing later. Students cannot "
                    "see drafts.", "secondary", lambda: self.save("draft"), True),
                   ("Publish Examination", "Visible to the course's students now (or at the start time). Forms are "
                    "assigned automatically.", "success", lambda: self.save("publish"), ready or not self.exam_id),
                   ("Schedule Examination", "Requires a future start date/time. Opens automatically.", "cyan",
                    lambda: self.save("schedule"), (ready or not self.exam_id) and bool(start and start > now_dt())),
                   ("Cancel", "Discard unsaved changes and go back.", "ghost", self.cancel, True)]
        for i, (title, desc, kind, cmd, enabled) in enumerate(options):
            cell = tk.Frame(grid, bg=C["bg2"], highlightthickness=1, highlightbackground=C["border"])
            col = (3 - i) if is_rtl() else i
            cell.grid(row=0, column=col, sticky="nsew", padx=5)
            grid.grid_columnconfigure(col, weight=1, uniform="pub")
            label(cell, desc, 12, color=C["muted"], wraplength=200).pack(anchor=D.W, padx=12, pady=(12, 8))
            b = Button(cell, title, cmd, kind=kind, font=F(12, "bold"))
            b.pack(anchor=D.W, padx=12, pady=(0, 12))
            b.set_enabled(enabled)

    # -------------------------------------------------------------- navigation
    def go(self, index):
        if self.step is not None and index > self.step and not self._validate_step(self.step):
            return
        old, self.step = self.step, index
        for i, fr in enumerate(self.frames):
            if i != index:
                fr.place_forget()
        if index == 2:
            self._sync_total()
        if index == 3:
            self._render_forms()
        if index == 4:
            self._render_preview()
        if index == 5:
            self._render_publish()
        fr = self.frames[index]
        direction = (1 if old is None or index >= old else -1) * (-1 if is_rtl() else 1)
        fr.place(x=30 * direction, y=0, relwidth=1, relheight=1)
        Motion.animate(fr, 260, lambda t: fr.place_configure(x=int(30 * direction * (1 - t))))
        self.stepper.set(index)
        self.back_btn.set_enabled(index > 0)
        self.next_btn.set_enabled(index < len(self.frames) - 1)

    def _validate_step(self, step):
        if step in (0, 1):
            data = self.collect()
            try:
                if step == 0:
                    if len(data["title"]) < 3:
                        raise ValidationError("Examination title must contain at least 3 characters.")
                    if not self.assign_all.get() and not self.assigned:
                        raise ValidationError("Select at least one student or make it available to all students.")
                else:
                    self.svc.exams.validate(dict(data, assign_all=self.assign_all.get()))
            except ValidationError as exc:
                self.app.toast(str(exc), "error", "Please check this step")
                return False
        if step == 2 and not self.links:
            self.app.toast("No questions added yet. You can save a draft, but publishing needs questions.",
                           "warning")
        return True

    def next(self):
        if self.step < len(self.frames) - 1:
            self.go(self.step + 1)

    def back(self):
        if self.step > 0:
            self.go(self.step - 1)

    def collect(self):
        data = self.basic.values()
        data["course_id"] = self.course_id()
        data.pop("course", None)
        data.update(self.settings_form.values())
        data.update(self.flags.values())
        data["start_at"] = self.start_field.get().strip()
        data["end_at"] = self.end_field.get().strip()
        cname = self.basic.get("course")
        data["course_code"], _sep, data["course_name"] = cname.partition(" - ")
        if self.auto_total.get() and not self.locked:
            data["total_marks"] = fmt_num(self._question_sum() or 1)
        if self.locked:
            for key in ("total_marks", "pass_percentage", "randomize_questions", "randomize_options"):
                data[key] = self.exam[key]
        return data

    def save(self, mode, stay=False):
        data = self.collect()
        links = [(q["id"], q["marks"]) for q in self.links]
        assign_all, students = self.assign_all.get(), sorted(self.assigned)

        def work():
            eid = self.svc.exams.save(self.user, self.exam_id, data, links, assign_all, students)
            self.exam_id = eid
            if mode == "publish":
                self.svc.exams.publish(self.user, eid)
            elif mode == "schedule":
                self.svc.exams.publish(self.user, eid, schedule=True)
            return eid
        if mode == "publish" and not confirm(self, "Publish examination", "Publish '%s' now? Students of the course "
                                             "will see it in Available Examinations." % data["title"], ok="Publish",
                                             kind="success"):
            return
        eid = self.run(work)
        if eid:
            msg = {"draft": "Examination saved.", "publish": "Examination published.",
                   "schedule": "Examination scheduled for %s." % fmt_ts(data["start_at"])}[mode]
            self.app.toast(msg, "success")
            self.exam = self.svc.exams.get(self.user, self.exam_id)
            if stay:
                self.go(self.step)
            else:
                self.shell.navigate("exams")
        elif self.exam_id:
            self.exam = self.svc.exams.get(self.user, self.exam_id)
            if self.step in (3, 5):
                self.go(self.step)

    def cancel(self):
        if confirm(self, "Leave the builder", "Discard unsaved changes?", ok="Discard", kind="warning"):
            self.shell.navigate("exams")


# =============================================================================
# 6. NEW IN v2 - login, courses, import, answer-key review, forms, monitoring
# =============================================================================
def type_label(qtype):
    return TYPE_LABELS.get(qtype, qtype)


def selection_dialog(parent, title, rows, columns, selected_ids=(), subtitle=""):
    """Multi-select picker built on a Treeview. Returns the list of chosen ids or None."""
    dlg = Modal(parent, title, width=720, height=560, subtitle=subtitle)
    search = Field(dlg.body, width=30)
    search.pack(fill="x", pady=(0, 8))
    t = Table(dlg.body, columns, height=12)
    t.tree.configure(selectmode="extended")
    t.pack(fill="both", expand=True)
    chosen = set(selected_ids)

    def fill():
        term = search.get().strip().lower()
        shown = [r for r in rows if not term or term in " ".join(str(v) for v in r.values()).lower()]
        t.set_rows(shown)
        t.tree.selection_set([str(r["id"]) for r in shown if r["id"] in chosen])
    search.var.trace_add("write", lambda *a: fill())

    def on_select(_e=None):
        visible = {int(i) for i in t.rows}
        sel = {int(i) for i in t.tree.selection()}
        chosen.difference_update(visible - sel)
        chosen.update(sel)
        count.configure(text=T("%d selected" % len(chosen)))
    t.tree.bind("<<TreeviewSelect>>", on_select, add="+")
    count = label(dlg.body, "", 12, color=C["muted"], bg=C["bg2"])
    count.pack(anchor=D.W, pady=(6, 0))
    fill()
    on_select()
    dlg.add_button("Save", lambda: dlg.close(sorted(chosen)), "primary")
    dlg.add_button("Cancel", dlg.close)
    result = dlg.show()
    return result


class LoginScreen(tk.Frame):
    def __init__(self, app):
        super().__init__(app, bg=C["bg"])
        self.app = app
        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=2, minsize=460)
        self.grid_rowconfigure(0, weight=1)
        self.brand = ParticleField(self, count=46)
        self.brand.grid(row=0, column=1 if is_rtl() else 0, sticky="nsew")
        self.brand.bind("<Configure>", lambda e: self._draw_brand(), add="+")
        right = tk.Frame(self, bg=C["bg2"])
        right.grid(row=0, column=0 if is_rtl() else 1, sticky="nsew")
        top = tk.Frame(right, bg=C["bg2"])
        top.pack(fill="x", padx=16, pady=12)
        Button(top, "English" if is_rtl() else "العربية", self._toggle_lang, kind="secondary",
               font=F(12, "bold"), height=32).pack(side=D.R)
        Button(top, "Connection", self._connection, kind="ghost", icon="⚙", font=F(12, "bold"),
               height=32).pack(side=D.R, padx=6)
        status = app.status or {}
        if status.get("demo"):
            Badge(top, "DEMO ENVIRONMENT - sample data only", C["warning"]).pack(side=D.L)
        self.card = Card(right, pad=32, bg=C["card"])
        self.card.place(relx=0.5, rely=0.5, anchor="center", width=420)
        b = self.card.body
        label(b, "Welcome back", 26, "bold").pack(anchor=D.W)
        mode = T("University server: %s" % app.server_url) if app.remote else T("Local database on this computer")
        label(b, mode, 11, color=C["cyan"]).pack(anchor=D.W, pady=(2, 18))
        label(b, "USERNAME", 11, "bold", C["muted"]).pack(anchor=D.W)
        self.user = Field(b, width=30)
        self.user.pack(fill="x", pady=(4, 14))
        label(b, "PASSWORD", 11, "bold", C["muted"]).pack(anchor=D.W)
        row = tk.Frame(b, bg=C["card"])
        row.pack(fill="x", pady=(4, 4))
        self.pw = Field(row, show="•", width=24)
        self.pw.pack(side=D.L, fill="x", expand=True)
        self.eye = Button(row, "Show", self._toggle_pw, kind="secondary", height=38, width=80, font=F(12, "bold"))
        self.eye.pack(side=D.L, padx=(8, 0))
        self.caps = label(b, "", 11, color=C["warning"])
        self.caps.pack(anchor=D.W)
        self.err = label(b, "", 12, color=C["danger"], wraplength=350)
        self.err.pack(anchor=D.W, pady=(2, 8))
        self.btn = Button(b, "Sign In", self._login, kind="primary", height=44, width=356, icon="→")
        self.btn.pack(fill="x", pady=(4, 0))
        ms = status.get("microsoft") or {}
        if status.get("demo") or ms.get("configured"):
            sep = tk.Frame(b, bg=C["card"])
            sep.pack(fill="x", pady=(14, 6))
            label(sep, "or", 11, color=C["muted"]).pack()
            text = "Sign in with Microsoft (DEMO ONLY - simulated)" if status.get("demo") and not ms.get("configured") \
                else "Sign in with Microsoft (experimental)"
            Button(b, text, self._microsoft, kind="secondary", height=40, width=356, font=F(12, "bold")).pack(fill="x")
        label(b, "Administrator  •  Doctor / Instructor  •  Student", 11, color=C["muted"]).pack(pady=(16, 0))
        label(right, "%s v%s  •  %s" % (APP_NAME, APP_VERSION, COURSE_TAG), 11,
              color=blend(C["muted"], C["bg2"], 0.4)).place(relx=0.5, rely=0.97, anchor="s")
        for w in (self.user.entry, self.pw.entry):
            w.bind("<Return>", lambda e: self._login())
            w.bind("<KeyRelease>", self._caps_check)
        self.after(200, self.user.focus)

    def _draw_brand(self):
        cv = self.brand
        cv.delete("brand")
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 100:
            return
        rtl = is_rtl()
        x, y = (w - 70, h / 2 - 140) if rtl else (70, h / 2 - 140)
        an = "e" if rtl else "w"
        cv.delete("logo")
        draw_logo(cv, x - 34 if rtl else x + 34, y, 34)
        cv.create_text(x - 86 if rtl else x + 86, y - 10, text="QMS PRO", anchor=an, fill=C["text"],
                       font=F(30, "bold"), tags="brand")
        cv.create_text(x - 88 if rtl else x + 88, y + 20, text=T(APP_SUBTITLE), anchor=an, fill=C["muted"],
                       font=F(13), tags="brand")
        cv.create_text(x, y + 100, text=T("Examinations,\nreimagined for campus."), anchor=an, fill=C["text"],
                       font=F(34, "bold"), tags="brand", width=w - 120, justify="right" if rtl else "left")
        features = [("◆", "Courses, enrolment and strict course isolation", C["primary"]),
                    ("⇩", "Import PDF or pasted exams - Arabic and English", C["cyan"]),
                    ("✔", "Instructor-approved answer keys and multiple forms", C["success"]),
                    ("★", "Instant automatic grading with audited manual review", C["warning"])]
        fy = y + 200
        for icon, text, col in features:
            ix = x - 15 if rtl else x + 15
            cv.create_oval(ix - 15, fy - 15, ix + 15, fy + 15, fill=blend(C["bg"], col, 0.2), outline="", tags="brand")
            cv.create_text(ix, fy, text=icon, fill=col, font=F(13, "bold"), tags="brand")
            cv.create_text(x - 46 if rtl else x + 46, fy, text=T(text), anchor=an, fill=C["muted"], font=F(14),
                           tags="brand")
            fy += 46
        cv.tag_raise("brand")
        cv.tag_raise("logo")

    def _toggle_lang(self):
        self.app.set_language("en" if is_rtl() else "ar")

    def _connection(self):
        if ConnectionDialog(self, self.app).show():
            self.app.reconnect()

    def _toggle_pw(self):
        hidden = self.pw.entry.cget("show") != ""
        self.pw.entry.configure(show="" if hidden else "•")
        self.eye.set_text("Hide" if hidden else "Show")

    def _caps_check(self, event):
        caps = bool(event.state & 0x2) if sys.platform != "darwin" else bool(event.state & 0x10)
        self.caps.configure(text=T("⚠ Caps Lock is on") if caps else "")

    def _shake(self, seq=(14, -12, 10, -8, 6, -4, 2, 0)):
        if Motion.reduced or not seq:
            return
        self.card.place_configure(x=seq[0])
        self.after(38, lambda: self._shake(seq[1:]))

    def _login(self):
        if not self.btn.enabled:
            return
        self.err.configure(text="")
        self.btn.set_enabled(False)
        self.btn.set_text("Signing in...")
        self.after(40, lambda: self._finish(lambda: self.app.svc.auth.login(self.user.get(), self.pw.get())))

    def _finish(self, fn):
        try:
            user = fn()
        except QMSError as exc:
            self.err.configure(text=T(str(exc)))
            self.btn.set_enabled(True)
            self.btn.set_text("Sign In", icon="→")
            self.pw.set("")
            self.pw.focus()
            self._shake()
            return
        except Exception:
            log.exception("Login failed unexpectedly")
            self.err.configure(text=T("An unexpected error occurred. Please try again."))
            self.btn.set_enabled(True)
            self.btn.set_text("Sign In", icon="→")
            return
        self.brand.stop()
        self.app.login_success(user)

    def _microsoft(self):
        status = self.app.status or {}
        ms = status.get("microsoft") or {}
        if ms.get("configured"):
            try:
                token = interactive_token(MicrosoftConfig.from_env())
            except QMSError as exc:
                self.err.configure(text=T(str(exc)))
                return
            self._finish(lambda: self.app.svc.auth.login_microsoft_token(token))
            return
        email = MicrosoftDemoDialog(self, self.app).show()
        if email:
            self._finish(lambda: self.app.svc.auth.login_microsoft_demo(email))


class MicrosoftDemoDialog(Modal):
    """Clearly-labelled SIMULATED Microsoft sign-in for the demo environment."""

    def __init__(self, parent, app):
        super().__init__(parent, "Microsoft sign-in - DEMO ONLY", width=600, height=520,
                         subtitle="This is a simulation for demonstrations. No Microsoft server is contacted and "
                                  "this is NOT real authentication. Real Microsoft Entra ID sign-in needs university "
                                  "approval and the MS_TENANT_ID / MS_CLIENT_ID settings.")
        warn = tk.Frame(self.body, bg=blend(C["bg2"], C["warning"], 0.15), highlightthickness=1,
                        highlightbackground=C["warning"])
        warn.pack(fill="x", pady=(0, 10))
        label(warn, "⚠  SIMULATED - choose a demo account", 13, "bold", C["warning"]).pack(anchor=D.W, padx=12,
                                                                                               pady=8)
        try:
            rows = app.svc.auth.demo_microsoft_accounts()
        except QMSError:
            rows = []
        for i, r in enumerate(rows):
            r["id"] = i
            r["role"] = ROLE_LABELS.get(r["role"], r["role"])
        self.table = Table(self.body, [("full_name", "Name", 180), ("email", "Microsoft account (simulated)", 240),
                                       ("role", "Role", 140, "w", lambda v, r: v)], height=8,
                           on_open=lambda r: self.close(r["email"]), empty="No demo accounts.")
        self.table.pack(fill="both", expand=True)
        self.table.set_rows(rows)
        self.add_button("Continue", lambda: self.close(self.table.selected()["email"]) if self.table.selected()
                        else None, "primary")
        self.add_button("Cancel", self.close)


class ConnectionDialog(Modal):
    def __init__(self, parent, app):
        super().__init__(parent, "Connection settings", width=600,
                         subtitle="Local mode stores data in a database on this computer (single device / demo). "
                                  "Server mode connects every device to the central QMS PRO server.")
        self.app = app
        cfg = app.client_cfg
        self.mode = combo(self.body, ["local", "remote"], cfg.get("mode", "local"), width=40,
                          labels={"local": "Local database on this computer",
                                  "remote": "University server (central database)"})
        self.mode.pack(fill="x")
        label(self.body, "Server address", 12, "bold", C["muted"], bg=C["bg2"]).pack(anchor=D.W, pady=(12, 4))
        self.url = Field(self.body, cfg.get("server_url", "") or "http://127.0.0.1:8000")
        self.url.pack(fill="x")
        self.msg = label(self.body, "", 12, color=C["muted"], bg=C["bg2"], wraplength=540)
        self.msg.pack(anchor=D.W, pady=(10, 0))
        self.add_button("Save", self.save, "primary")
        self.add_button("Cancel", self.close)
        self.add_button("Test connection", self.test, "ghost", side=D.L)

    def test(self):
        try:
            info = RemoteServices(self.url.get().strip()).health()
            self.msg.configure(text=T("Connected - server time %s, database %s" % (info["server_time"],
                                                                                    info["database"])),
                               fg=C["success"])
        except QMSError as exc:
            self.msg.configure(text=T(str(exc)), fg=C["danger"])

    def save(self):
        mode, url = self.mode.var.get(), self.url.get().strip().rstrip("/")
        if mode == "remote" and not re.match(r"^https?://[^\s/]+", url):
            self.msg.configure(text=T("Enter a server address such as http://192.168.1.10:8000"), fg=C["danger"])
            return
        self.app.client_cfg.update(mode=mode, server_url=url)
        self.app.save_client_cfg()
        self.close(True)


# ---------------------------------------------------------------------------- question editor
class KeyMark(tk.Canvas):
    """Clickable correct-answer marker: a radio dot (single answer) or a check box (several answers)."""

    def __init__(self, master, multi, selected, command):
        super().__init__(master, width=30, height=30, bg=bg_of(master), highlightthickness=0, cursor="hand2")
        self.multi, self.selected, self.command = multi, selected, command
        self.bind("<Button-1>", lambda e: self.command(self))
        self.draw()

    def draw(self):
        self.delete("all")
        col = C["success"] if self.selected else C["muted"]
        if self.multi:
            round_rect(self, 5, 5, 25, 25, 5, fill=C["success"] if self.selected else "", outline=col, width=2)
            if self.selected:
                self.create_text(15, 15, text="✔", fill="#FFFFFF", font=F(12, "bold"))
        else:
            self.create_oval(5, 5, 25, 25, outline=col, width=2)
            if self.selected:
                self.create_oval(10, 10, 20, 20, fill=C["success"], outline="")


class QuestionEditor(tk.Frame):
    """Editor for one question. The INSTRUCTOR chooses the correct answer(s); nothing is guessed."""

    def __init__(self, master, page, question=None, course_id=None, on_saved=None, bg=None):
        bg = bg or C["card"]
        super().__init__(master, bg=bg)
        self.page, self.svc, self.user = page, page.app.svc, page.app.user
        self.q = question or {}
        self.course_id = self.q.get("course_id", course_id)
        self.on_saved = on_saved
        q = self.q
        f = self.form = Form(self, 4, bg=bg)
        f.pack(fill="x")
        f.combo("question_type", "Question type", QUESTION_TYPES, q.get("question_type", "mcq"),
                labels=TYPE_LABELS, span=2, command=self._type_changed)
        f.entry("marks", "Marks", fmt_num(q.get("marks", 1)))
        f.combo("difficulty", "Difficulty", DIFFICULTIES, q.get("difficulty", "Medium"))
        topics = sorted(set(self._topics() + [q.get("topic") or "General"]))
        f.combo("topic", "Topic", topics, q.get("topic") or "General", readonly=False, span=2)
        f.entry("section", "Section", q.get("section", ""), span=2)
        f.text("question_text", "Question text", q.get("question_text", ""), height=3)
        self.key_status = label(self, "", 13, "bold", bg=bg)
        self.key_status.pack(anchor=D.W, pady=(8, 2))
        self.area = tk.Frame(self, bg=bg)
        self.area.pack(fill="x")
        self.options = [{"id": o.get("id"), "text": o.get("option_text", o.get("text", "")),
                         "correct": bool(o.get("is_correct"))} for o in q.get("options", [])]
        g = self.extra = Form(self, 2, bg=bg)
        g.pack(fill="x", pady=(8, 0))
        g.text("explanation", "Explanation (shown in answer review when allowed)", q.get("explanation", ""), height=2)
        if q.get("import_batch_id") or q.get("review_flags") or q.get("source_answer"):
            self._source_panel(bg)
        self._type_changed(initial=True)

    def _topics(self):
        try:
            return self.svc.questions.topics(self.user, self.course_id) or []
        except QMSError:
            return []

    def _source_panel(self, bg):
        q = self.q
        box = tk.Frame(self, bg=blend(bg, C["cyan"], 0.08), highlightthickness=1, highlightbackground=C["border"])
        box.pack(fill="x", pady=(10, 0))
        conf = q.get("confidence", 1)
        col = C["success"] if conf >= 0.85 else (C["warning"] if conf >= 0.6 else C["danger"])
        head = tk.Frame(box, bg=bg_of(box))
        head.pack(fill="x", padx=10, pady=(8, 2))
        label(head, "Extraction source", 12, "bold", C["cyan"]).pack(side=D.L)
        label(head, "%s %s  •  %s %s  •  %s %d%%" % (
            T("Page"), q.get("source_page") or "-", T("No."), q.get("source_number") or "-", T("Confidence"),
            int(round(conf * 100))), 11, "bold", col).pack(side=D.R)
        for flag in q.get("review_flags") or []:
            label(box, "⚠ " + T(flag), 11, color=C["warning"], wraplength=640).pack(anchor=D.W, padx=10)
        if q.get("source_answer"):
            row = tk.Frame(box, bg=bg_of(box))
            row.pack(fill="x", padx=10, pady=4)
            label(row, TF("The source states: %s", q["source_answer"]), 11, color=C["text"]).pack(side=D.L)
            Button(row, "Select it (you must still verify)", self._use_source, kind="ghost", font=F(11, "bold"),
                   height=28).pack(side=D.R)
        if q.get("raw_text"):
            label(box, T("Original extracted text:") + "\n" + shape(q["raw_text"][:600]), 10, color=C["muted"],
                  wraplength=660).pack(anchor=D.W, padx=10, pady=(2, 8))

    def _use_source(self):
        src = (self.q.get("source_answer") or "").strip()
        qtype = self.form.get("question_type")
        if qtype in ("mcq", "mcq_multi", "tf"):
            m = re.match(r"^([A-H])\)", src)
            idx = ord(m.group(1)) - 65 if m else next((i for i, o in enumerate(self.options)
                                                        if o["text"].strip() == src), None)
            if idx is not None and idx < len(self.options):
                for i, o in enumerate(self.options):
                    o["correct"] = i == idx if qtype != "mcq_multi" else (o["correct"] or i == idx)
                self._render_area()
                return
        elif qtype == "short":
            self.short.set(src)
            self._update_status()
            return
        self.page.app.toast("The source answer could not be matched to an option. Select it manually.", "warning")

    def _type_changed(self, initial=False):
        qtype = self.form.get("question_type")
        if qtype == "tf" and (not initial or not self.options):
            arabic = has_arabic(self.form.get("question_text"))
            texts = ["صح", "خطأ"] if arabic else ["True", "False"]
            old = {o["text"]: o for o in self.options}
            self.options = [{"id": (old.get(t) or {}).get("id"), "text": t, "correct": (old.get(t) or {}).get("correct",
                                                                                                         False)}
                            for t in texts]
        if qtype in ("mcq", "mcq_multi") and not self.options:
            self.options = [{"id": None, "text": "", "correct": False} for _ in range(4)]
        if qtype == "mcq" and sum(o["correct"] for o in self.options) > 1:
            for o in self.options:
                o["correct"] = False
        self._render_area()

    def _render_area(self):
        for w in self.area.winfo_children():
            w.destroy()
        qtype = self.form.get("question_type")
        bg = bg_of(self)
        if qtype in ("mcq", "mcq_multi", "tf"):
            label(self.area, "Answer options - click the markers to select ALL correct answers" if qtype == "mcq_multi"
                  else "Answer options - click the marker to select the CORRECT answer", 12, "bold", C["muted"]).pack(anchor=D.W, pady=(4, 4))
            self.option_fields = []
            for i, o in enumerate(self.options):
                row = tk.Frame(self.area, bg=bg)
                row.pack(fill="x", pady=2)
                KeyMark(row, qtype == "mcq_multi", o["correct"], lambda m, k=i: self._mark(k)).pack(side=D.L)
                label(row, chr(65 + i), 13, "bold", C["primary"]).pack(side=D.L, padx=6)
                fld = Field(row, o["text"], width=50, on_change=lambda k=i: self._opt_text(k))
                fld.pack(side=D.L, fill="x", expand=True)
                if qtype != "tf":
                    Button(row, "✖", lambda k=i: self._remove(k), kind="ghost", width=36, height=32).pack(
                        side=D.L, padx=4)
                self.option_fields.append(fld)
            if qtype != "tf":
                Button(self.area, "Add option", self._add, kind="ghost", icon="✚", font=F(12, "bold"),
                       height=32).pack(anchor=D.W, pady=4)
            if qtype == "mcq_multi":
                self.partial = Toggle(self.area, "Partial credit (right minus wrong selections)",
                                      bool(self.q.get("partial_credit")))
                self.partial.pack(anchor=D.W, pady=4)
        elif qtype == "short":
            label(self.area, "Accepted answers (separate with |). The instructor defines what is correct.", 12,
                  "bold", C["muted"]).pack(anchor=D.W, pady=(4, 4))
            self.short = Field(self.area, " | ".join(self.q.get("accepted_answers") or []),
                               on_change=self._update_status)
            self.short.pack(fill="x")
            row = tk.Frame(self.area, bg=bg)
            row.pack(fill="x", pady=6)
            label(row, "Grading rule", 12, "bold", C["muted"]).pack(side=D.L)
            self.rule = combo(row, ["exact", "numeric"], self.q.get("grading_rule") or "exact", width=34,
                              labels={"exact": "Exact text (ignores case, spaces, Arabic diacritics)",
                                      "numeric": "Numeric value with tolerance"})
            self.rule.pack(side=D.L, padx=8)
            label(row, "Tolerance", 12, "bold", C["muted"]).pack(side=D.L, padx=(8, 4))
            self.tol = Field(row, fmt_num(self.q.get("tolerance") or 0), width=8)
            self.tol.pack(side=D.L)
        else:
            label(self.area, "Essay / subjective: graded manually by the instructor. Results stay provisional "
                             "until it is graded.", 12, "bold", C["warning"], wraplength=640).pack(anchor=D.W, pady=4)
            self.model = TextArea(self.area, self.q.get("model_answer", ""), height=3)
            label(self.area, "Model answer (optional, staff only)", 11, "bold", C["muted"]).pack(anchor=D.W)
            self.model.pack(fill="x")
            label(self.area, "Grading rubric (optional, staff only)", 11, "bold", C["muted"]).pack(anchor=D.W,
                                                                                                    pady=(6, 0))
            self.rubric = TextArea(self.area, self.q.get("rubric", ""), height=3)
            self.rubric.pack(fill="x")
        self._update_status()

    def _mark(self, index):
        multi = self.form.get("question_type") == "mcq_multi"
        for i, o in enumerate(self.options):
            if multi:
                o["correct"] = (not o["correct"]) if i == index else o["correct"]
            else:
                o["correct"] = i == index
        self._render_area()

    def _opt_text(self, index):
        self.options[index]["text"] = self.option_fields[index].get()

    def _add(self):
        if len(self.options) < 10:
            self.options.append({"id": None, "text": "", "correct": False})
            self._render_area()

    def _remove(self, index):
        if len(self.options) > 2:
            self.options.pop(index)
            self._render_area()

    def data(self):
        v = self.form.values()
        v.update(self.extra.values())
        qtype = v["question_type"]
        if qtype in ("mcq", "mcq_multi", "tf"):
            v["options"] = [{"id": o["id"], "text": o["text"], "is_correct": o["correct"]} for o in self.options]
            v["partial_credit"] = qtype == "mcq_multi" and getattr(self, "partial", None) is not None and \
                self.partial.get()
        elif qtype == "short":
            v["accepted_answers"] = self.short.get()
            v["grading_rule"] = self.rule.var.get()
            v["tolerance"] = self.tol.get() or 0
        else:
            v["model_answer"] = self.model.get()
            v["rubric"] = self.rubric.get()
        return v

    def _update_status(self, *_a):
        try:
            v = self.data()
        except AttributeError:
            return
        probe = {"question_type": v["question_type"],
                 "options": [{"is_correct": o["is_correct"]} for o in v.get("options", []) if o["text"].strip()],
                 "accepted_answers": [a for a in re.split(r"\s*\|\s*", v.get("accepted_answers") or "") if a]
                 if isinstance(v.get("accepted_answers"), str) else v.get("accepted_answers")}
        problems = QuestionService.key_problems(probe)
        if v["question_type"] == "essay":
            self.key_status.configure(text=T("◎ Manual grading - no answer key needed"), fg=C["cyan"])
        elif problems:
            self.key_status.configure(text="✖ " + T(problems[0]), fg=C["danger"])
        else:
            self.key_status.configure(text=T("✔ Answer key set by you - press 'Save & Verify' to approve"),
                                      fg=C["success"])

    def save(self, verify):
        data = self.data()
        qid = self.page.run(self.svc.questions.save, self.user, self.q.get("id"), data, self.course_id, verify,
                            ok="Question verified and approved." if verify else "Draft saved (not yet approved).")
        if qid and qid is not True:
            if self.on_saved:
                self.on_saved(qid)
        return qid


class QuestionDialog(Modal):
    def __init__(self, page, question=None, on_saved=None, course_id=None):
        super().__init__(page, "Edit Question" if question else "New Question", width=860, height=760,
                         subtitle="Choose the type, write the options and select the correct answer yourself. "
                                  "Only verified questions can be used in examinations.")
        self.page = page
        sf = ScrollFrame(self.body, bg=C["bg2"])
        sf.pack(fill="both", expand=True)
        self.editor = QuestionEditor(sf.inner, page, question, course_id, bg=C["bg2"])
        self.editor.pack(fill="x", padx=(0, 10))
        self.add_button("Save & Verify", lambda: self._save(True), "success")
        self.add_button("Save Draft", lambda: self._save(False), "secondary")
        self.add_button("Cancel", self.close)
        self.on_saved = on_saved

    def _save(self, verify):
        qid = self.editor.save(verify)
        if qid and qid is not True:
            if self.on_saved:
                self.on_saved(qid)
            self.close(qid)


class QuestionPreviewDialog(Modal):
    def __init__(self, parent, q, show_answer=True):
        super().__init__(parent, "Question Preview", width=680,
                         subtitle="%s  •  %s  •  %s  •  %s" % (
                             T(type_label(q.get("question_type"))), shape(q.get("topic", "")),
                             T(q.get("difficulty", "")), T("%s mark(s)" % fmt_num(q.get("marks", 1)))))
        label(self.body, q["question_text"], 16, "bold", wraplength=620, bg=C["bg2"]).pack(anchor=D.W, pady=(0, 12))
        for i, o in enumerate(q.get("options") or []):
            ok = show_answer and o["is_correct"]
            box = tk.Frame(self.body, bg=blend(C["card"], C["success"], 0.18) if ok else C["card"],
                           highlightthickness=1, highlightbackground=C["success"] if ok else C["border"])
            box.pack(fill="x", pady=4)
            label(box, " %s " % chr(65 + i), 13, "bold", C["success"] if ok else C["primary"]).pack(side=D.L, padx=10,
                                                                                                pady=10)
            label(box, o["option_text"], 13, wraplength=520).pack(side=D.L)
            if ok:
                label(box, "✔ Correct", 12, "bold", C["success"]).pack(side=D.R, padx=12)
        if show_answer and q.get("question_type") == "short":
            label(self.body, TF("Accepted answers: %s", " | ".join(q.get("accepted_answers") or ["-"])), 13,
                  color=C["success"], bg=C["bg2"]).pack(anchor=D.W)
        if q.get("key_problems"):
            label(self.body, "✖ " + T(q["key_problems"][0]), 13, "bold", C["danger"], bg=C["bg2"]).pack(anchor=D.W)
        if show_answer and q.get("explanation"):
            label(self.body, T("Explanation: ") + shape(q["explanation"]), 12, color=C["muted"], wraplength=620,
                  bg=C["bg2"]).pack(anchor=D.W, pady=(10, 0))
        self.add_button("Close", self.close, "primary")


def question_status(q):
    if q["status"] == "approved":
        return "Verified"
    if q["key_problems"]:
        return "Correct answer not configured."
    return "Draft - not verified"


def question_tag(q):
    return "success" if q["status"] == "approved" else ("danger" if q["key_problems"] else "warning")


class QuestionBankPage(Page):
    page_title = "Question Bank"

    def build(self):
        bar = self.toolbar()
        self.search = self.search_box(bar, "Search", self.refresh, width=20)
        self.search.pack(side=D.L)
        self.course_map = course_choices(self, "All my courses")
        self.course_cb = combo(bar, list(self.course_map), list(self.course_map)[0], width=22, command=self.refresh)
        self.course_cb.pack(side=D.L, padx=(10, 0))
        self.type_cb = combo(bar, ("All",) + QUESTION_TYPES, "All", width=18, command=self.refresh,
                             labels=dict(TYPE_LABELS, All="All types"))
        self.type_cb.pack(side=D.L, padx=(8, 0))
        self.diff = combo(bar, ("All",) + DIFFICULTIES, "All", width=9, command=self.refresh)
        self.diff.pack(side=D.L, padx=(8, 0))
        self.status_cb = combo(bar, ("approved", "draft", "All"), "approved", width=14, command=self.refresh,
                               labels={"approved": "Verified only", "draft": "Drafts", "All": "All statuses"})
        self.status_cb.pack(side=D.L, padx=(8, 0))
        Button(bar, "Add Question", self.add, kind="primary", icon="✚").pack(side=D.R)
        self.table = Table(self, [("id", "ID", 50, "center"), ("question_text", "Question", 340),
                                  ("question_type", "Type", 150, "w", lambda v, r: type_label(v)),
                                  ("course_code", "Course", 80, "w", lambda v, r: v or "Shared"),
                                  ("topic", "Topic", 110), ("difficulty", "Difficulty", 80, "center",
                                                            lambda v, r: v),
                                  ("marks", "Marks", 56, "center", lambda v, r: fmt_num(v)),
                                  ("correct_display", "Answer key", 100, "center", lambda v, r: v),
                                  ("status", "Status", 170, "w", lambda v, r: question_status(r)),
                                  ("usage_count", "Used in", 60, "center")],
                           height=15, on_open=lambda r: self.preview(), empty="No questions match your filters.")
        self.table.pack(fill="both", expand=True)
        self.count = label(self, "", 12, color=C["muted"])
        self.count.pack(anchor=D.W, pady=(8, 0))
        self.action_bar(self, [("Preview", self.preview, "primary"), ("Edit", self.edit),
                               ("Verify Answer Key", self.verify, "success"), ("Delete", self.delete, "danger")])
        self.refresh()

    def refresh(self):
        cid = self.course_map.get(self.course_cb.var.get())
        rows = self.run(self.svc.questions.list, self.user, self.search.field.get().strip(), "All",
                        self.diff.var.get(), cid, self.type_cb.var.get(), self.status_cb.var.get())
        if rows is not None:
            self.table.set_rows(rows, tags=question_tag)
            self.count.configure(text=T("%d question(s)  •  %s total marks" % (
                len(rows), fmt_num(sum(r["marks"] for r in rows)))))

    def add(self):
        cid = self.course_map.get(self.course_cb.var.get())
        if cid is None and self.user["role"] != "admin":
            mine = [v for v in self.course_map.values() if v]
            if not mine:
                self.app.toast("You are not assigned to any course yet.", "warning")
                return
            cid = mine[0]
        if QuestionDialog(self, course_id=cid).show():
            self.refresh()

    def edit(self):
        row = self.need(self.table, "a question")
        if not row:
            return
        if not QuestionService.can_edit(self.user, row):
            self.app.toast("You can only edit questions you created.", "warning")
            return
        if QuestionDialog(self, self.svc.questions.get(self.user, row["id"])).show():
            self.refresh()

    def verify(self):
        row = self.need(self.table, "a question")
        if row and self.run(self.svc.questions.verify, self.user, row["id"], ok="Answer key verified."):
            self.refresh()

    def preview(self):
        row = self.need(self.table, "a question")
        if row:
            QuestionPreviewDialog(self, row).show()

    def delete(self):
        row = self.need(self.table, "a question")
        if row and confirm(self, "Delete question", "Delete question #%d from the bank?" % row["id"], ok="Delete",
                           kind="danger"):
            self.run(self.svc.questions.delete, self.user, row["id"], ok="Question deleted.")
            self.refresh()


def course_choices(page, all_label=None, only_active=False):
    mapping = {all_label: None} if all_label else {}
    try:
        for c in page.svc.courses.list(page.user, include_inactive=not only_active):
            mapping["%s - %s" % (c["code"], c["name"])] = c["id"]
    except QMSError:
        pass
    return mapping


def render_exam_preview(parent, exam, questions, show_key=False):
    head = Card(parent, bg=C["card"])
    head.pack(fill="x", pady=(0, 10), padx=(0, 8))
    b = head.body
    label(b, "%s  •  %s" % (exam.get("course_code", ""), exam.get("course_name", "")), 12, "bold",
          C["cyan"]).pack(anchor=D.W)
    label(b, exam.get("title") or "(untitled)", 22, "bold").pack(anchor=D.W)
    total_q = sum(float(q.get("marks", 1)) for q in questions)
    meta = T("⏱ %s min   •   %d questions   •   %s marks   •   pass at %s%%" % (
        exam.get("duration_minutes", "?"), len(questions), fmt_num(exam.get("total_marks") or total_q),
        fmt_num(exam.get("pass_percentage", 0))))
    label(b, meta, 12, color=C["muted"]).pack(anchor=D.W, pady=(4, 0))
    if exam.get("instructions"):
        label(b, "INSTRUCTIONS", 11, "bold", C["muted"]).pack(anchor=D.W, pady=(12, 2))
        label(b, exam["instructions"], 13, wraplength=700).pack(anchor=D.W)
    if not questions:
        empty_state(parent, "No questions yet", "Add approved questions in the Questions step.").pack(fill="x")
    for i, q in enumerate(questions, 1):
        card = Card(parent, pad=16)
        card.pack(fill="x", pady=5, padx=(0, 8))
        top = tk.Frame(card.body, bg=C["card"])
        top.pack(fill="x")
        label(top, T("QUESTION %d" % i), 11, "bold", C["primary"]).pack(side=D.L)
        Badge(top, type_label(q["question_type"]), C["purple"]).pack(side=D.L, padx=8)
        label(top, T("%s mark(s)" % fmt_num(q.get("marks", 1))), 11, "bold", C["muted"]).pack(side=D.R)
        label(card.body, q["question_text"], 14, "bold", wraplength=700).pack(anchor=D.W, pady=(4, 8))
        for j, o in enumerate(q.get("options") or []):
            ok = show_key and o["is_correct"]
            row = tk.Frame(card.body, bg=blend(C["card"], C["success"], 0.18) if ok else C["bg2"],
                           highlightthickness=1, highlightbackground=C["success"] if ok else C["border"])
            row.pack(fill="x", pady=2)
            label(row, chr(65 + j), 12, "bold", C["success"] if ok else C["muted"]).pack(side=D.L, padx=(12, 10), pady=7)
            label(row, o["option_text"], 13, wraplength=620).pack(side=D.L)
        if q["question_type"] == "short":
            label(card.body, TF("Accepted answers: %s", (" | ".join(q.get("accepted_answers") or [])
                                                         if show_key else "•••")), 12,
                  color=C["success"] if show_key else C["muted"]).pack(anchor=D.W)
        if q["question_type"] == "essay":
            label(card.body, "Written answer box - graded manually", 12, color=C["muted"]).pack(anchor=D.W)


# ---------------------------------------------------------------------------- courses
class CourseDialog(Modal):
    def __init__(self, page, course=None):
        super().__init__(page, "Edit Course" if course else "New Course", width=620)
        self.page, self.course = page, course
        c = course or {}
        f = self.form = Form(self.body, 2, bg=C["bg2"])
        f.pack(fill="x")
        f.entry("code", "Course code *", c.get("code", ""), hint="e.g. CET111")
        f.entry("semester", "Semester", c.get("semester", ""))
        f.entry("name", "Course name *", c.get("name", ""), span=2)
        f.entry("department", "Department", c.get("department", ""), span=2)
        f.text("description", "Description", c.get("description", ""), height=3)
        self.add_button("Save", self.save, "primary")
        self.add_button("Cancel", self.close)

    def save(self):
        try:
            if self.course:
                self.page.svc.courses.update(self.page.user, self.course["id"], self.form.values())
            else:
                self.page.svc.courses.create(self.page.user, self.form.values())
        except QMSError as exc:
            self.toasts.show(str(exc), "error")
            return
        self.close(True)


class CourseMembersDialog(Modal):
    """Instructors and enrolled students of one course."""

    def __init__(self, page, course_id):
        self.page, self.svc, self.user, self.cid = page, page.svc, page.user, course_id
        c = self.svc.courses.get(self.user, course_id)
        super().__init__(page, "%s - %s" % (c["code"], c["name"]), width=920, height=640,
                         subtitle=TF("Instructors: %s", c["instructors"] or "-"))
        admin = self.user["role"] == "admin"
        bar = tk.Frame(self.body, bg=C["bg2"])
        bar.pack(fill="x", pady=(0, 8))
        self.count = label(bar, "", 13, "bold", bg=C["bg2"])
        self.count.pack(side=D.L)
        if admin:
            Button(bar, "Assign Instructors", self.instructors, kind="purple", font=F(12, "bold")).pack(side=D.R)
            Button(bar, "Enroll Students", self.enroll, kind="primary", font=F(12, "bold")).pack(side=D.R, padx=6)
            Button(bar, "Enroll by List", self.enroll_list, kind="secondary", font=F(12, "bold")).pack(side=D.R)
        self.table = Table(self.body, [("full_name", "Student", 200), ("username", "Username", 130),
                                       ("student_number", "Student No.", 110), ("program", "Program", 170),
                                       ("enrolled_at", "Enrolled", 150, "w", fmt_ts_cell)], height=14,
                           empty="No students are enrolled yet.")
        self.table.pack(fill="both", expand=True)
        if admin:
            self.add_button("Remove Selected Student", self.remove, "danger", side=D.L)
        self.add_button("Close", self.close, "primary")
        self.refresh()

    def refresh(self):
        rows = self.svc.courses.students(self.user, self.cid)
        self.table.set_rows(rows)
        self.count.configure(text=T("%d enrolled student(s)" % len(rows)))

    def instructors(self):
        rows = self.svc.users.list(self.user, "instructor", include_inactive=False)
        current = [r["id"] for r in self.svc.courses.instructors(self.user, self.cid)]
        chosen = selection_dialog(self, "Assign instructors", rows, [("full_name", "Instructor", 220),
                                                                      ("department", "Department", 200),
                                                                      ("username", "Username", 130)], current)
        if chosen is not None:
            try:
                self.svc.courses.set_instructors(self.user, self.cid, chosen)
                self.toasts.show("Instructors updated.", "success")
            except QMSError as exc:
                self.toasts.show(str(exc), "error")

    def enroll(self):
        enrolled = {r["id"] for r in self.svc.courses.students(self.user, self.cid)}
        rows = [r for r in self.svc.users.list(self.user, "student", include_inactive=False) if r["id"] not in enrolled]
        chosen = selection_dialog(self, "Enroll students", rows, [("full_name", "Student", 220),
                                                                   ("student_number", "Student No.", 120),
                                                                   ("program", "Program", 180)])
        if chosen:
            n = self.svc.courses.enroll(self.user, self.cid, chosen)
            self.toasts.show(T("%d student(s) enrolled." % n), "success")
            self.refresh()

    def enroll_list(self):
        text = prompt(self, "Enroll by list", "Usernames, emails or student numbers (one per line or comma "
                                              "separated)", multiline=True, ok="Enroll")
        if text:
            try:
                res = self.svc.courses.enroll_identifiers(self.user, self.cid, text)
            except QMSError as exc:
                self.toasts.show(str(exc), "error")
                return
            msg = T("%d enrolled, %d matched." % (res["added"], res["matched"]))
            if res["missing"]:
                msg += "\n" + tr("Not found: %s" % ", ".join(res["missing"][:15]))
            alert(self, "Enrollment", msg, "warning" if res["missing"] else "success")
            self.refresh()

    def remove(self):
        row = self.table.selected()
        if row and confirm(self, "Remove enrollment", "Remove %s from this course? Their examination records are "
                                                      "kept." % row["full_name"], ok="Remove", kind="warning"):
            self.svc.courses.unenroll(self.user, self.cid, [row["id"]])
            self.refresh()


class CoursesPage(Page):
    page_title = "Courses & Enrollment"

    def build(self):
        bar = self.toolbar()
        self.search = self.search_box(bar, "Search", self.refresh)
        self.search.pack(side=D.L)
        admin = self.user["role"] == "admin"
        if admin:
            Button(bar, "Add Course", self.add, kind="primary", icon="✚").pack(side=D.R)
        self.table = Table(self, [("code", "Code", 90), ("name", "Course", 280), ("instructors", "Instructors", 220),
                                  ("student_count", "Students", 80, "center"), ("exam_count", "Exams", 70, "center"),
                                  ("semester", "Semester", 110),
                                  ("is_active", "Status", 80, "center", lambda v, r: "Active" if v else "Inactive")],
                           height=14, on_open=lambda r: self.members(), empty="No courses yet.")
        self.table.pack(fill="both", expand=True)
        actions = [("Students & Instructors", self.members, "primary")]
        if admin:
            actions += [("Edit", self.edit), ("Activate / Deactivate", self.toggle), ("Delete", self.delete, "danger")]
        else:
            actions += [("Question Bank", lambda: self.shell.navigate("questions")),
                        ("Import Examination", lambda: self.shell.navigate("import"))]
        self.action_bar(self, actions)
        self.refresh()

    def refresh(self):
        rows = self.run(self.svc.courses.list, self.user, self.search.field.get().strip())
        if rows is not None:
            self.table.set_rows(rows, tags=lambda r: None if r["is_active"] else "muted")

    def add(self):
        if CourseDialog(self).show():
            self.app.toast("Course created.", "success")
            self.refresh()

    def edit(self):
        row = self.need(self.table, "a course")
        if row and CourseDialog(self, row).show():
            self.refresh()

    def toggle(self):
        row = self.need(self.table, "a course")
        if row:
            self.run(self.svc.courses.set_active, self.user, row["id"], not row["is_active"], ok="Course updated.")
            self.refresh()

    def delete(self):
        row = self.need(self.table, "a course")
        if row and confirm(self, "Delete course", "Delete %s?" % row["code"], ok="Delete", kind="danger"):
            self.run(self.svc.courses.delete, self.user, row["id"], ok="Course deleted.")
            self.refresh()

    def members(self):
        row = self.need(self.table, "a course")
        if row:
            CourseMembersDialog(self, row["id"]).show()
            self.refresh()


class StudentCoursesPage(Page):
    page_title = "My Courses"

    def build(self):
        rows = self.svc.courses.list(self.user)
        if not rows:
            empty_state(self, "No courses yet", "The administrator has not enrolled you in a course.").pack(fill="x")
            return
        sf = ScrollFrame(self, bg=C["bg"])
        sf.pack(fill="both", expand=True)
        grid = tk.Frame(sf.inner, bg=C["bg"])
        grid.pack(fill="x", padx=(0, 8))
        for i in range(2):
            grid.grid_columnconfigure(i, weight=1, uniform="c")
        for i, c in enumerate(rows):
            card = Card(grid)
            card.grid(row=i // 2, column=(1 - i % 2) if is_rtl() else i % 2, sticky="nsew", padx=6, pady=6)
            label(card.body, c["code"], 12, "bold", C["cyan"]).pack(anchor=D.W)
            label(card.body, c["name"], 17, "bold", wraplength=420).pack(anchor=D.W)
            label(card.body, TF("Instructors: %s", c["instructors"] or "-"), 12,
                  color=C["muted"]).pack(anchor=D.W, pady=(6, 0))
            label(card.body, T("%d examination(s)  •  %s" % (c["exam_count"], c["semester"] or "")), 12,
                  color=C["muted"]).pack(anchor=D.W)


# ---------------------------------------------------------------------------- import + review
class ImportPage(Page):
    page_title = "Import Examination"

    def build(self):
        self.course_map = course_choices(self, only_active=True)
        if not self.course_map:
            empty_state(self, "No assigned courses", "Ask the administrator to assign you to a course first.").pack(
                fill="x")
            return
        bar = self.toolbar()
        label(bar, "Course", 12, "bold", C["muted"]).pack(side=D.L, padx=(0, 6))
        self.course_cb = combo(bar, list(self.course_map), list(self.course_map)[0], width=40)
        self.course_cb.pack(side=D.L)
        ocr = self.svc.imports.ocr_status(self.user)
        label(bar, ("✔ " if ocr["available"] else "⚠ ") + T(ocr["message"]), 11,
              color=C["success"] if ocr["available"] else C["warning"], wraplength=560).pack(side=D.R)
        label(self, "Everything runs locally with Python - no internet or AI service is used. Extracted questions are "
                    "drafts: you will set and verify every correct answer in the next step.", 12, color=C["muted"],
              wraplength=1100).pack(anchor=D.W, pady=(0, 8))
        nb = ttk.Notebook(self, style="QMS.TNotebook")
        nb.pack(fill="both", expand=True)
        paste, pdf = tk.Frame(nb, bg=C["bg"]), tk.Frame(nb, bg=C["bg"])
        nb.add(paste, text=T("Paste Text"))
        nb.add(pdf, text=T("Upload PDF"))
        top = tk.Frame(paste, bg=C["bg"])
        top.pack(fill="x", pady=(10, 6))
        self.detect = label(top, "", 12, "bold", C["cyan"])
        self.detect.pack(side=D.L)
        Button(top, "Analyze Examination  /  تحليل الامتحان", self.analyze_text, kind="primary", icon="⚙"
               ).pack(side=D.R)
        Button(top, "Load Sample", self.sample, kind="ghost", font=F(12, "bold")).pack(side=D.R, padx=8)
        self.text = TextArea(paste, height=18)
        self.text.pack(fill="both", expand=True)
        self.text.text.bind("<KeyRelease>", lambda e: self._schedule(), add="+")
        self._job = None
        box = Card(pdf)
        box.pack(fill="x", pady=12)
        label(box.body, "Upload a PDF examination (selectable text; scanned pages use local OCR when installed).", 13
              ).pack(anchor=D.W)
        row = tk.Frame(box.body, bg=C["card"])
        row.pack(fill="x", pady=10)
        Button(row, "Choose PDF...", self.choose, kind="secondary", icon="▤").pack(side=D.L)
        self.file_lbl = label(row, "No file selected", 12, color=C["muted"])
        self.file_lbl.pack(side=D.L, padx=10)
        self.use_ocr = Toggle(box.body, "Use local OCR for scanned pages", ocr["available"])
        self.use_ocr.pack(anchor=D.W)
        if not ocr["available"]:
            self.use_ocr.set_enabled(False)
        Button(box.body, "Analyze Examination  /  تحليل الامتحان", self.analyze_pdf, kind="primary", icon="⚙"
               ).pack(anchor=D.W, pady=(12, 0))
        self.pdf_path = None
        self.section(self, "Recent imports")
        self.recent = Table(self, [("id", "ID", 50, "center"), ("title", "Title", 280), ("course_code", "Course", 90),
                                   ("source_type", "Source", 70, "center", lambda v, r: v.upper()),
                                   ("total", "Questions", 80, "center"), ("approved", "Verified", 80, "center"),
                                   ("status", "Status", 120, "w", lambda v, r: "Pool approved" if v == "approved"
                                    else "Needs review"), ("created_at", "Imported", 140, "w", fmt_ts_cell)],
                            height=5, on_open=lambda r: self.shell.navigate("review", batch_id=r["id"]),
                            empty="No imports yet.")
        self.recent.pack(fill="x")
        self.recent.set_rows(self.svc.imports.batches(self.user))

    def _course(self):
        return self.course_map.get(self.course_cb.var.get())

    def _schedule(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(500, self._preview)

    def _preview(self):
        self._job = None
        text = self.text.get()
        if len(text) < 10:
            self.detect.configure(text="")
            return
        try:
            p = self.svc.imports.preview_text(self.user, text)
        except QMSError:
            return
        types = {}
        for q in p["questions"]:
            types[q["type"]] = types.get(q["type"], 0) + 1
        self.detect.configure(text=T("%d question(s) detected" % len(p["questions"])) + "  (" + ", ".join(
            "%s: %d" % (T(type_label(k)), v) for k, v in types.items()) + ")")

    def sample(self):
        self.text.set(ARABIC_EXAM if is_rtl() else ENGLISH_EXAM)
        self._preview()

    def analyze_text(self):
        bid = self._busy(lambda: self.svc.imports.analyze_text(self.user, self._course(), self.text.get()))
        if bid:
            self.app.toast("Examination analysed. Review each question and set the correct answers.", "success")
            self.shell.navigate("review", batch_id=bid)

    def choose(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(parent=self, title=T("Choose PDF"), filetypes=[("PDF", "*.pdf")])
        if path:
            self.pdf_path = path
            self.file_lbl.configure(text=shape(os.path.basename(path)), fg=C["text"])

    def analyze_pdf(self):
        if not self.pdf_path:
            self.app.toast("Choose a PDF file first.", "warning")
            return
        try:
            with open(self.pdf_path, "rb") as fh:
                data = fh.read()
        except OSError:
            self.app.toast("The file could not be read.", "error")
            return
        bid = self._busy(lambda: self.svc.imports.analyze_pdf(self.user, self._course(),
                                                               os.path.basename(self.pdf_path), data,
                                                               self.use_ocr.get()))
        if bid:
            self.app.toast("PDF analysed. Review each question and set the correct answers.", "success")
            self.shell.navigate("review", batch_id=bid)

    def _busy(self, fn):
        overlay = tk.Frame(self, bg=C["bg"])
        overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
        Spinner(overlay, 48).place(relx=0.5, rely=0.42, anchor="center")
        label(overlay, "Analysing the examination locally...", 15, "bold").place(relx=0.5, rely=0.52,
                                                                               anchor="center")
        self.update()
        try:
            return self.run(fn)
        finally:
            if overlay.winfo_exists():
                overlay.destroy()


class ReviewPage(Page):
    """Answer Key Review: the instructor checks every extracted question and sets its correct answer."""
    page_title = "Answer Key Review"

    def build(self, batch_id=None):
        batches = self.svc.imports.batches(self.user)
        if not batches:
            empty_state(self, "Nothing to review", "Import an examination first (PDF or pasted text).").pack(fill="x")
            Button(self, "Import Examination", lambda: self.shell.navigate("import"), kind="primary").pack()
            return
        self.batch_map = {"#%d  %s (%s)" % (b["id"], b["title"], b["course_code"] or "-"): b["id"] for b in batches}
        current = next((k for k, v in self.batch_map.items() if v == batch_id), list(self.batch_map)[0])
        bar = self.toolbar()
        label(bar, "Import", 12, "bold", C["muted"]).pack(side=D.L, padx=(0, 6))
        self.batch_cb = combo(bar, list(self.batch_map), current, width=46, command=self.load)
        self.batch_cb.pack(side=D.L)
        Button(bar, "Create Examination from Pool", self.create_exam, kind="success").pack(side=D.R)
        Button(bar, "Approve Question Pool", self.approve_pool, kind="purple").pack(side=D.R, padx=6)
        self.info = tk.Frame(self, bg=C["bg"])
        self.info.pack(fill="x", pady=(0, 8))
        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(1 if is_rtl() else 0, weight=2, uniform="rv")
        body.grid_columnconfigure(0 if is_rtl() else 1, weight=3, uniform="rv")
        body.grid_rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=C["bg"])
        left.grid(row=0, column=1 if is_rtl() else 0, sticky="nsew", padx=(0, 10))
        self.list = Table(left, [("position", "#", 36, "center", lambda v, r: r["source_number"] or v + 1),
                                 ("status", "Status", 160, "w", lambda v, r: question_status(r)),
                                 ("question_type", "Type", 110, "w", lambda v, r: type_label(v)),
                                 ("confidence", "Conf.", 56, "center", lambda v, r: "%d%%" % round(v * 100)),
                                 ("question_text", "Question", 260)], height=14,
                          on_select=lambda r: self.open(r))
        self.list.pack(fill="both", expand=True)
        acts = tk.Frame(left, bg=C["bg"])
        acts.pack(fill="x", pady=(8, 0))
        for text, cmd, kind in (("▲", lambda: self.move(-1), "secondary"), ("▼", lambda: self.move(1),
                                                                                  "secondary"),
                                ("Add Question", self.add, "secondary"), ("Delete", self.delete, "danger"),
                                ("Unassigned Text", self.unassigned, "ghost")):
            Button(acts, text, cmd, kind=kind, font=F(12, "bold"), height=34, padx=12).pack(side=D.L, padx=(0, 6))
        right = Card(body, pad=12)
        right.grid(row=0, column=0 if is_rtl() else 1, sticky="nsew")
        self.editor_box = ScrollFrame(right.body, bg=C["card"])
        self.editor_box.pack(fill="both", expand=True)
        foot = tk.Frame(right.body, bg=C["card"])
        foot.pack(fill="x", pady=(8, 0))
        self.verify_btn = Button(foot, "Save & Verify (answer key confirmed)", lambda: self.save(True), kind="success")
        self.verify_btn.pack(side=D.R)
        Button(foot, "Save Draft", lambda: self.save(False), kind="secondary").pack(side=D.R, padx=6)
        self.editor = None
        self.load()

    def batch_id(self):
        return self.batch_map.get(self.batch_cb.var.get())

    def load(self, select=None):
        b = self.run(self.svc.imports.batch, self.user, self.batch_id())
        if not b:
            return
        self.batch = b
        for w in self.info.winfo_children():
            w.destroy()
        s = b["summary"]
        for text, col in ((T("%d questions" % s["total"]), C["primary"]), (T("%d verified" % s["approved"]),
                                                                           C["success"]),
                          (T("%d missing answer key" % s["missing_key"]), C["danger"]),
                          (T("%d flagged for review" % s["needs_review"]), C["warning"]),
                          (T("Pool approved") if b["status"] == "approved" else T("Pool not approved yet"),
                           C["purple"])):
            Badge(self.info, text, col).pack(side=D.L, padx=(0, 6))
        if b["warnings"]:
            Button(self.info, TF("%d warning(s)", len(b["warnings"])), self.warnings, kind="warning",
                   font=F(11, "bold"), height=28).pack(side=D.R)
        self.list.set_rows(b["questions"], tags=question_tag)
        rows = b["questions"]
        target = select or (self.editor.q.get("id") if self.editor and self.editor.q else None)
        if target is None and rows:
            pending = [q for q in rows if q["status"] != "approved"]
            target = (pending or rows)[0]["id"]
        if target is not None and str(target) in self.list.rows:
            self.list.tree.selection_set(str(target))
            self.list.tree.see(str(target))
            self.open(self.list.rows[str(target)])

    def open(self, row):
        if not row:
            return
        for w in self.editor_box.inner.winfo_children():
            w.destroy()
        q = self.svc.questions.get(self.user, row["id"])
        self.editor = QuestionEditor(self.editor_box.inner, self, q)
        self.editor.pack(fill="x", padx=(0, 10))
        self.editor_box.to_top()

    def save(self, verify):
        if not self.editor:
            return
        qid = self.editor.save(verify)
        if qid and qid is not True:
            rows = list(self.list.rows.values())
            nxt = None
            if verify:
                ids = [r["id"] for r in rows]
                after = ids[ids.index(qid) + 1:] + ids[:ids.index(qid)] if qid in ids else ids
                pending = [i for i in after if self.list.rows[str(i)]["status"] != "approved"]
                nxt = pending[0] if pending else qid
            self.load(select=nxt or qid)

    def move(self, delta):
        row = self.need(self.list, "a question")
        if row:
            self.run(self.svc.questions.move, self.user, row["id"], delta)
            self.load(select=row["id"])

    def add(self):
        qid = self.run(self.svc.imports.add_question, self.user, self.batch_id())
        if qid:
            self.load(select=qid)

    def delete(self):
        row = self.need(self.list, "a question")
        if row and confirm(self, "Delete question", "Delete this extracted question?", ok="Delete", kind="danger"):
            self.run(self.svc.questions.delete, self.user, row["id"], ok="Question deleted.")
            self.editor = None
            self.load()

    def warnings(self):
        alert(self, "Extraction warnings", "\n".join("- " + T(w) for w in self.batch["warnings"]), "warning")

    def unassigned(self):
        text = self.batch.get("unassigned_text") or T("All extracted text was attached to questions.")
        dlg = Modal(self, "Unassigned text", width=720, height=480,
                    subtitle="Lines that could not be attached to a question. Nothing is discarded - copy anything "
                             "missing into a question.")
        box = TextArea(dlg.body, text, height=14)
        box.pack(fill="both", expand=True)
        dlg.add_button("Close", dlg.close, "primary")
        dlg.show()

    def approve_pool(self):
        ids = self.run(self.svc.imports.approve_pool, self.user, self.batch_id(),
                       ok="Question pool approved. All questions are in your question bank.")
        if ids:
            self.load()

    def create_exam(self):
        b = self.batch
        if b["status"] != "approved":
            self.app.toast("Approve the question pool first.", "warning")
            return
        self.shell.navigate("create", preset={"course_id": b["course_id"], "title": b["title"],
                                              "instructions": b.get("instructions", ""),
                                              "question_ids": [q["id"] for q in b["questions"]]})


# ---------------------------------------------------------------------------- forms
class FormsPanel(tk.Frame):
    """Generate, validate, preview, compare and approve examination forms."""

    def __init__(self, master, page, exam_id, on_change=None):
        super().__init__(master, bg=bg_of(master))
        self.page, self.svc, self.user, self.exam_id, self.on_change = page, page.svc, page.user, exam_id, on_change
        data = self.svc.forms.forms(self.user, exam_id)
        e = data["exam"]
        bal = e.get("form_balance") or {}
        top = Card(self)
        top.pack(fill="x")
        f = self.form = Form(top.body, 4, bg=C["card"])
        f.pack(fill="x")
        f.combo("mode", "Form mode", list(FORM_MODES), e["form_mode"], labels=FORM_MODES, span=2,
                command=self._mode_changed)
        f.entry("count", "Number of forms", e["form_count"] or 2)
        f.entry("per_form", "Questions per form", e["questions_per_form"] or "")
        f.toggle("difficulty", "Balance difficulty", bal.get("difficulty", False))
        f.toggle("topic", "Balance topics", bal.get("topic", False))
        f.toggle("section", "Balance sections", bal.get("section", False))
        f.toggle("equal_marks", "Equal total marks", bal.get("equal_marks", True))
        f.combo("policy", "Student assignment", ["balanced", "random"], e["assignment_policy"],
                labels={"balanced": "Balanced (equal numbers per form)", "random": "Random"}, span=2)
        row = tk.Frame(top.body, bg=C["card"])
        row.pack(fill="x", pady=(8, 0))
        self.gen_btn = Button(row, "Generate Forms", self.generate, kind="primary", icon="↻")
        self.gen_btn.pack(side=D.L)
        self.approve_btn = Button(row, "Approve All Forms", self.approve, kind="success", icon="✔")
        self.approve_btn.pack(side=D.L, padx=8)
        Button(row, "Compare Answer Keys", self.compare, kind="secondary").pack(side=D.L)
        self.status = label(top.body, "", 12, "bold", wraplength=1000)
        self.status.pack(anchor=D.W, pady=(8, 0))
        body = tk.Frame(self, bg=bg_of(master))
        body.pack(fill="both", expand=True, pady=(10, 0))
        body.grid_columnconfigure(0, weight=1, uniform="fp")
        body.grid_columnconfigure(1, weight=3, uniform="fp")
        body.grid_rowconfigure(0, weight=1)
        self.forms_table = Table(body, [("label", "Form", 60, "center"),
                                        ("status", "Status", 90, "w", lambda v, r: "Approved" if v == "approved"
                                         else "Draft"),
                                        ("total_marks", "Marks", 60, "center", lambda v, r: fmt_num(v)),
                                        ("assigned", "Students", 70, "center")], height=8,
                                 on_select=lambda r: self.show_form(r), empty="No forms generated.")
        self.forms_table.grid(row=0, column=1 if is_rtl() else 0, sticky="nsew", padx=(0, 8))
        right = tk.Frame(body, bg=bg_of(master))
        right.grid(row=0, column=0 if is_rtl() else 1, sticky="nsew")
        self.q_table = Table(right, [("position", "#", 40, "center"), ("text", "Question", 300),
                                     ("type", "Type", 110, "w", lambda v, r: type_label(v)),
                                     ("options", "Options (form order)", 260, "w", lambda v, r: " | ".join(
                                         "%s) %s" % (o["letter"], o["text"]) for o in v)),
                                     ("key", "Key", 60, "center"), ("marks", "Marks", 50, "center",
                                                                    lambda v, r: fmt_num(v))], height=8)
        self.q_table.pack(fill="both", expand=True)
        acts = tk.Frame(right, bg=bg_of(master))
        acts.pack(fill="x", pady=(6, 0))
        for text, cmd in (("▲", lambda: self.move(-1)), ("▼", lambda: self.move(1)),
                          ("Regenerate This Form", self.regenerate)):
            Button(acts, text, cmd, kind="secondary", font=F(12, "bold"), height=32, padx=12).pack(side=D.L, padx=(0, 6))
        self.render(data)

    def _mode_changed(self):
        mode = self.form.get("mode")
        self.form.set_enabled("per_form", mode == "pool")
        for k in ("difficulty", "topic", "section", "equal_marks"):
            self.form.set_enabled(k, mode == "pool")

    def render(self, data=None):
        data = data or self.svc.forms.forms(self.user, self.exam_id)
        self.data = data
        self._mode_changed()
        self.forms_table.set_rows(data["forms"], tags=lambda r: "success" if r["status"] == "approved" else "warning")
        e = data["exam"]
        if e["form_mode"] == "none":
            self.status.configure(text=T("Single version: every student gets the pool with per-attempt shuffling."),
                                  fg=C["muted"])
        elif data["problems"]:
            self.status.configure(text="✖ " + "\n✖ ".join(T(p) for p in data["problems"]), fg=C["danger"])
        elif e["forms_approved"]:
            self.status.configure(text=T("✔ All forms validated and approved."), fg=C["success"])
        else:
            self.status.configure(text=T("✔ All checks passed - preview the forms and approve them."),
                                  fg=C["cyan"])
        self.approve_btn.set_enabled(e["form_mode"] != "none" and not data["problems"] and not e["forms_approved"])
        if data["forms"]:
            first = str(data["forms"][0]["id"])
            self.forms_table.tree.selection_set(first)
            self.show_form(data["forms"][0])
        else:
            self.q_table.set_rows([])

    def show_form(self, form):
        if form:
            self.current_form = form
            self.q_table.set_rows(form["questions"], key="question_id")

    def generate(self):
        v = self.form.values()
        balance = {k: v[k] for k in ("difficulty", "topic", "section", "equal_marks")}
        res = self.page.run(self.svc.forms.generate, self.user, self.exam_id, v["mode"], v["count"],
                            v["per_form"] or 0, balance, v["policy"], ok="Forms generated - preview and approve them.")
        if res is not None:
            self.render()
            if self.on_change:
                self.on_change()

    def approve(self):
        if self.page.run(self.svc.forms.approve, self.user, self.exam_id, ok="All forms approved."):
            self.render()
            if self.on_change:
                self.on_change()

    def regenerate(self):
        form = getattr(self, "current_form", None)
        if form and self.page.run(self.svc.forms.regenerate_form, self.user, form["id"],
                                  ok="Form %s regenerated." % form["label"]):
            self.render()

    def move(self, delta):
        form, row = getattr(self, "current_form", None), self.q_table.selected()
        if form and row and self.page.run(self.svc.forms.move, self.user, form["id"], row["question_id"], delta):
            self.render()
            for f in self.data["forms"]:
                if f["id"] == form["id"]:
                    self.forms_table.tree.selection_set(str(f["id"]))
                    self.show_form(f)
                    self.q_table.tree.selection_set(str(row["question_id"]))

    def compare(self):
        forms = self.data["forms"]
        if not forms:
            self.page.app.toast("Generate forms first.", "warning")
            return
        rows = {}
        for f in forms:
            for q in f["questions"]:
                r = rows.setdefault(q["question_id"], {"id": q["question_id"], "text": q["text"]})
                r[f["label"]] = "Q%d: %s" % (q["position"], q["key"])
        cols = [("id", "ID", 50, "center"), ("text", "Question", 320)] + [(f["label"], T("Form %s" % f["label"]), 110,
                                                                           "center") for f in forms]
        dlg = Modal(self, "Answer keys by form", width=980, height=560,
                    subtitle="Each question keeps its instructor-approved answer; only the letter changes when "
                             "options are shuffled.")
        t = Table(dlg.body, cols, height=14)
        t.pack(fill="both", expand=True)
        t.set_rows(list(rows.values()))
        dlg.add_button("Close", dlg.close, "primary")
        dlg.show()


class FormsDialog(Modal):
    def __init__(self, page, exam_id):
        e = page.svc.exams.get(page.user, exam_id)
        super().__init__(page, "Examination forms - %s" % e["title"], width=1180, height=760)
        FormsPanel(self.body, page, exam_id).pack(fill="both", expand=True)
        self.add_button("Close", self.close, "primary")
        self.add_button("Student Assignments", lambda: FormAssignmentsDialog(page, exam_id).show(), "secondary",
                        side=D.L)


class FormAssignmentsDialog(Modal):
    def __init__(self, page, exam_id):
        self.page, self.svc, self.user, self.exam_id = page, page.svc, page.user, exam_id
        super().__init__(page, "Form assignments", width=860, height=600,
                         subtitle="Each student keeps the same form for the whole attempt. A form cannot change "
                                  "after the student has started.")
        self.table = Table(self.body, [("full_name", "Student", 200), ("student_number", "Student No.", 110),
                                       ("form_label", "Form", 70, "center", lambda v, r: v or "-"),
                                       ("method", "Assigned by", 110, "w", lambda v, r: v or "-"),
                                       ("locked", "Started", 80, "center", fmt_bool)], height=13,
                           empty="No eligible students.")
        self.table.pack(fill="both", expand=True)
        row = tk.Frame(self.body, bg=C["bg2"])
        row.pack(fill="x", pady=(8, 0))
        forms = self.svc.forms.forms(self.user, exam_id)["forms"]
        self.form_map = {T("Form %s" % f["label"]): f["id"] for f in forms}
        self.form_cb = combo(row, list(self.form_map) or ["-"], width=14)
        self.form_cb.pack(side=D.L)
        Button(row, "Assign Selected Student", self.assign, kind="primary", font=F(12, "bold")).pack(side=D.L, padx=6)
        Button(row, "Assign Remaining Automatically", self.auto, kind="secondary", font=F(12, "bold")).pack(side=D.L)
        self.add_button("Close", self.close, "primary")
        self.refresh()

    def refresh(self):
        self.table.set_rows(self.svc.forms.assignments(self.user, self.exam_id),
                            tags=lambda r: "muted" if r["locked"] else None)

    def assign(self):
        row = self.table.selected()
        fid = self.form_map.get(self.form_cb.var.get())
        if row and fid:
            try:
                self.svc.forms.assign(self.user, self.exam_id, row["id"], fid)
                self.toasts.show("Form assigned.", "success")
            except QMSError as exc:
                self.toasts.show(str(exc), "error")
            self.refresh()

    def auto(self):
        try:
            n = self.svc.forms.assign_remaining(self.user, self.exam_id)
            self.toasts.show(T("%d student(s) assigned." % n), "success")
        except QMSError as exc:
            self.toasts.show(str(exc), "error")
        self.refresh()


class MonitorDialog(Modal):
    """Live monitor of examination attempts (refreshes every 5 seconds)."""

    def __init__(self, page, exam_id):
        self.page, self.svc, self.user, self.exam_id = page, page.svc, page.user, exam_id
        e = self.svc.exams.get(self.user, exam_id)
        super().__init__(page, "Live monitor - %s" % e["title"], width=1000, height=600,
                         subtitle="Remaining time is calculated by the server clock. Focus losses are indicators, "
                                  "not proof of misconduct.")
        self.summary = label(self.body, "", 13, "bold", bg=C["bg2"])
        self.summary.pack(anchor=D.W, pady=(0, 6))
        self.table = Table(self.body, [("student_name", "Student", 180), ("student_number", "Student No.", 100),
                                       ("form_label", "Form", 60, "center", lambda v, r: v or "-"),
                                       ("status", "Status", 110, "w", lambda v, r: {
                                           "in_progress": "In progress", "submitted": "Submitted",
                                           "auto_submitted": "Auto-submitted"}.get(v, v)),
                                       ("started_at", "Started", 140, "w", fmt_ts_cell),
                                       ("remaining", "Remaining", 90, "center",
                                        lambda v, r: fmt_clock(v) if r["status"] == "in_progress" else "-"),
                                       ("answered", "Answered", 80, "center",
                                        lambda v, r: "%d/%d" % (v, r["total"])),
                                       ("focus_loss_count", "Focus losses", 90, "center")], height=13,
                           empty="No attempts yet.")
        self.table.pack(fill="both", expand=True)
        self.add_button("Close", self.close, "primary")
        self.loop = Loop(self, 5000, self.refresh).start()
        self.refresh()

    def refresh(self):
        try:
            rows = self.svc.exams.monitor(self.user, self.exam_id)
        except QMSError:
            return False
        self.table.set_rows(rows, tags=lambda r: "warning" if r["focus_loss_count"] else (
            "success" if r["status"] == "in_progress" else "muted"))
        running = sum(1 for r in rows if r["status"] == "in_progress")
        self.summary.configure(text=T("%d in progress  •  %d submitted  •  updated %s" % (
            running, len(rows) - running, now_dt().strftime("%H:%M:%S"))))
        return True


class StudentImportDialog(Modal):
    """Create many student accounts from a CSV file (administrator)."""

    def __init__(self, page):
        self.page = page
        super().__init__(page, "Import students from CSV", width=860, height=640,
                         subtitle="CSV header: username, full_name, email, student_number, program, password "
                                  "(password optional - a secure one is generated). Optionally enroll everyone "
                                  "in a course.")
        row = tk.Frame(self.body, bg=C["bg2"])
        row.pack(fill="x")
        Button(row, "Choose CSV...", self.choose, kind="secondary").pack(side=D.L)
        self.course_map = course_choices(page, "(no course)", only_active=True)
        self.course_cb = combo(row, list(self.course_map), list(self.course_map)[0], width=34)
        self.course_cb.pack(side=D.L, padx=8)
        self.text = TextArea(self.body, "username,full_name,email,student_number,program\n", height=10)
        self.text.pack(fill="both", expand=True, pady=8)
        self.result = Table(self.body, [("line", "Line", 50, "center"), ("username", "Username", 140),
                                        ("full_name", "Name", 200), ("password", "Initial password", 160),
                                        ("error", "Problem", 260)], height=6)
        self.result.pack(fill="x")
        self.created = []
        self.add_button("Import", self.do_import, "primary")
        self.add_button("Save Credentials CSV", self.save_creds, "secondary")
        self.add_button("Close", self.close)

    def choose(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(parent=self, filetypes=[("CSV", "*.csv"), ("Text", "*.txt")])
        if path:
            with open(path, encoding="utf-8-sig") as fh:
                self.text.set(fh.read())

    def do_import(self):
        try:
            res = self.page.svc.users.bulk_import(self.page.user, self.text.get(),
                                                  self.course_map.get(self.course_cb.var.get()))
        except QMSError as exc:
            self.toasts.show(str(exc), "error")
            return
        self.created = res["created"]
        rows = [dict(r, error="") for r in res["created"]] + [dict(r, full_name="", password="") for r in res["errors"]]
        self.result.set_rows(rows, key="line", tags=lambda r: "danger" if r["error"] else "success")
        self.toasts.show(T("%d created, %d errors" % (len(res["created"]), len(res["errors"]))),
                         "warning" if res["errors"] else "success")

    def save_creds(self):
        if not self.created:
            self.toasts.show("Import students first.", "warning")
            return
        os.makedirs(CFG.export_dir, exist_ok=True)
        path = os.path.join(CFG.export_dir, "student_credentials_%s.csv" % now_dt().strftime("%Y%m%d_%H%M%S"))
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["username", "full_name", "initial_password"])
            for r in self.created:
                w.writerow([r["username"], r["full_name"], r["password"]])
        self.toasts.show(TF("Saved %s - store it securely and delete it after distribution.", os.path.basename(path)),
                         "success")


# ---------------------------------------------------------------------------- results
def answer_card(parent, a, staff=False, marks_widget_factory=None):
    """Render one answer exactly as the student saw it, with feedback the viewer may see."""
    pending = a.get("pending")
    status_known = "is_correct" in a or staff
    if pending:
        status, accent = "Awaiting manual grading", C["warning"]
    elif not (a["selected"] or a["text_answer"]):
        status, accent = "Not answered", C["muted"]
    elif a.get("is_correct"):
        status, accent = "Correct", C["success"]
    elif a["type"] == "essay":
        status, accent = "Graded", C["cyan"]
    elif a.get("awarded_marks"):
        status, accent = "Partially correct", C["warning"]
    else:
        status, accent = "Incorrect", C["danger"]
    if not status_known:
        accent = C["primary"]
    card = tk.Frame(parent, bg=C["card"], highlightthickness=1, highlightbackground=blend(C["border"], accent, 0.5))
    card.pack(fill="x", pady=5, padx=(0, 8))
    tk.Frame(card, bg=accent, width=4).pack(side=D.L, fill="y")
    body = tk.Frame(card, bg=C["card"])
    body.pack(side=D.L, fill="both", expand=True, padx=14, pady=12)
    head = tk.Frame(body, bg=C["card"])
    head.pack(fill="x")
    label(head, T("QUESTION %d" % (a["position"] + 1)), 11, "bold", C["primary"]).pack(side=D.L)
    Badge(head, type_label(a["type"]), C["purple"]).pack(side=D.L, padx=6)
    if a.get("flagged"):
        Badge(head, "Marked for review", C["warning"]).pack(side=D.L)
    if status_known:
        Badge(head, status, accent).pack(side=D.R)
    label(body, a["text"], 14, "bold", wraplength=760).pack(anchor=D.W, pady=(4, 6))
    correct = set(a.get("correct_keys") or [])
    opts = {o["key"]: o for o in a["options"]}
    for slot, key in enumerate(a.get("order") or [o["key"] for o in a["options"]]):
        if key not in opts:
            continue
        chosen, right = key in a["selected"], key in correct
        if right:
            bg, border, fg = blend(C["card"], C["success"], 0.16), C["success"], C["success"]
        elif chosen:
            col = C["danger"] if correct else C["primary"]
            bg, border, fg = blend(C["card"], col, 0.16), col, col
        else:
            bg, border, fg = C["bg2"], C["border"], C["muted"]
        row = tk.Frame(body, bg=bg, highlightthickness=1, highlightbackground=border)
        row.pack(fill="x", pady=2)
        label(row, chr(65 + slot), 12, "bold", fg).pack(side=D.L, padx=(12, 10), pady=6)
        label(row, opts[key]["text"], 13, wraplength=560).pack(side=D.L)
        tags = (["Student's answer"] if chosen else []) + (["✔ Correct answer"] if right else [])
        if tags:
            label(row, "  •  ".join(T(t) for t in tags), 11, "bold", fg).pack(side=D.R, padx=10)
    if a["type"] in ("short", "essay"):
        label(body, "Answer", 11, "bold", C["muted"]).pack(anchor=D.W)
        box = tk.Frame(body, bg=C["bg2"], highlightthickness=1, highlightbackground=C["border"])
        box.pack(fill="x", pady=(2, 4))
        label(box, a["text_answer"] or T("(not answered)"), 13, wraplength=740).pack(anchor=D.W, padx=10, pady=8)
        if a.get("accepted"):
            label(body, TF("Accepted answers: %s", " | ".join(a["accepted"])), 12, color=C["success"]).pack(anchor=D.W)
    if staff and a["type"] == "essay":
        for key, title in (("model_answer", "Model answer"), ("rubric", "Rubric")):
            if a.get(key):
                label(body, T(title) + ": " + shape(a[key]), 12, color=C["cyan"], wraplength=740).pack(anchor=D.W)
    if a.get("explanation"):
        label(body, T("Explanation: ") + shape(a["explanation"]), 12, color=C["muted"], wraplength=760).pack(
            anchor=D.W, pady=(6, 0))
    if a.get("grader_comment") and not marks_widget_factory:
        label(body, T("Instructor comment: ") + shape(a["grader_comment"]), 12, color=C["purple"],
              wraplength=760).pack(anchor=D.W, pady=(4, 0))
    foot = tk.Frame(body, bg=C["card"])
    foot.pack(fill="x", pady=(8, 0))
    if marks_widget_factory:
        marks_widget_factory(foot, a)
    elif "awarded_marks" in a:
        text = TF("Marks: pending / %s", fmt_num(a["max_marks"])) if pending else \
            T("Marks: %s / %s" % (fmt_num(a["awarded_marks"]), fmt_num(a["max_marks"])))
        label(foot, text, 12, "bold", C["cyan"]).pack(side=D.L)
    return card


class ResultRevealDialog(Modal):
    """Immediate result screen: score, percentage, pass/fail, counts, form - provisional when needed."""

    def __init__(self, parent, r, can_review=False):
        super().__init__(parent, "Your Result", width=660,
                         subtitle="%s  •  %s  •  %s" % (shape(r["exam_title"]), r["course_code"],
                                                                   shape(r["student_name"])))
        self.r = r
        if r.get("is_provisional"):
            box = tk.Frame(self.body, bg=blend(C["bg2"], C["warning"], 0.15), highlightthickness=1,
                           highlightbackground=C["warning"])
            box.pack(fill="x", pady=(0, 6))
            label(box, T("PROVISIONAL RESULT - %s mark(s) from %d written answer(s) are awaiting manual grading. "
                         "Your final result will update automatically." % (fmt_num(r["pending_marks"]),
                                                                           r["pending_count"])), 12, "bold",
                  C["warning"], wraplength=600).pack(anchor=D.W, padx=12, pady=8)
        self.cv = tk.Canvas(self.body, width=600, height=250, bg=C["bg2"], highlightthickness=0)
        self.cv.pack()
        grid = tk.Frame(self.body, bg=C["bg2"])
        grid.pack(fill="x", pady=(6, 0))
        cells = [("Score", "%s / %s" % (fmt_num(r["final_score"]), fmt_num(r["total_marks"]))),
                 ("Correct", str(r["correct_count"])), ("Incorrect", str(r["incorrect_count"])),
                 ("Unanswered", str(r["unanswered_count"])), ("Form", r.get("form_label") or "-"),
                 ("Submitted", fmt_ts(r["submitted_at"]))]
        for i, (k, v) in enumerate(cells):
            c = tk.Frame(grid, bg=C["card"], highlightthickness=1, highlightbackground=C["border"])
            col = (len(cells) - 1 - i) if is_rtl() else i
            c.grid(row=0, column=col, sticky="nsew", padx=3)
            grid.grid_columnconfigure(col, weight=1, uniform="res")
            label(c, k.upper(), 10, "bold", C["muted"]).pack(anchor=D.W, padx=8, pady=(8, 0))
            label(c, v, 13, "bold").pack(anchor=D.W, padx=8, pady=(0, 8))
        if r.get("feedback"):
            fb = tk.Frame(self.body, bg=C["card"], highlightthickness=1, highlightbackground=C["purple"])
            fb.pack(fill="x", pady=(10, 0))
            label(fb, "INSTRUCTOR FEEDBACK", 10, "bold", C["purple"]).pack(anchor=D.W, padx=12, pady=(8, 0))
            label(fb, r["feedback"], 12, wraplength=560).pack(anchor=D.W, padx=12, pady=(2, 10))
        self.add_button("Close", self.close, "primary")
        if can_review:
            self.add_button("Review Answers", lambda: AnswerReviewDialog(self, r["id"]).show(), "secondary")
        self.p = 0.0
        self.after(200, lambda: Motion.animate(self.cv, 1500, self._step, done=self._done, ease=Motion.ease_in_out))
        self._draw()

    def _step(self, t):
        self.p = t
        self._draw()

    def _draw(self):
        cv, r = self.cv, self.r
        cv.delete("gauge")
        cx, cy, rad = 300, 122, 96
        pct = float(r["percentage"]) * self.p
        col = grade_color(r["letter_grade"])
        cv.create_oval(cx - rad, cy - rad, cx + rad, cy + rad, outline=C["border"], width=14, tags="gauge")
        if pct > 0.2:
            cv.create_arc(cx - rad, cy - rad, cx + rad, cy + rad, start=90, extent=-3.5999 * pct, style="arc",
                          outline=col, width=14, tags="gauge")
        cv.create_text(cx, cy - 12, text=fmt_pct(round(pct, 1)), fill=C["text"], font=F(34, "bold"), tags="gauge")
        if self.p >= 1:
            cv.create_text(cx, cy + 30, text=T("Grade %s" % r["letter_grade"]), fill=col, font=F(20, "bold"),
                           tags="gauge")
            txt = T("✔  PASSED") if r["passed"] else T("NOT PASSED")
            if r.get("is_provisional"):
                txt += "  (%s)" % T("provisional")
            cv.create_text(cx, cy + 116, text=txt, fill=C["success"] if r["passed"] else C["danger"],
                           font=F(15, "bold"), tags="gauge")

    def _done(self):
        if self.r["passed"] and not self.r.get("is_provisional"):
            Confetti(self.cv)


class ReportsPage(Page):
    page_title = "Reports & Exports"

    def build(self):
        bar = self.toolbar()
        self.exam_map = exam_choices(self, "(all examinations)") if self.user["role"] != "student" else \
            {"(all examinations)": None}
        self.course_map = course_choices(self, "(all courses)")
        label(bar, "Examination", 12, "bold", C["muted"]).pack(side=D.L, padx=(0, 6))
        self.exam_cb = combo(bar, list(self.exam_map), list(self.exam_map)[0], width=34)
        self.exam_cb.pack(side=D.L)
        label(bar, "Course", 12, "bold", C["muted"]).pack(side=D.L, padx=(12, 6))
        self.course_cb = combo(bar, list(self.course_map), list(self.course_map)[0], width=26)
        self.course_cb.pack(side=D.L)
        Button(bar, "Open Exports Folder", self.open_folder, kind="secondary", icon="▤").pack(side=D.R)
        sf = ScrollFrame(self, bg=C["bg"])
        sf.pack(fill="both", expand=True)
        grid = tk.Frame(sf.inner, bg=C["bg"])
        grid.pack(fill="x", padx=(0, 8))
        for i in range(3):
            grid.grid_columnconfigure(i, weight=1, uniform="rep")
        descriptions = {
            "system": "Users, courses, examinations, attempts, average and pass rate.",
            "courses": "Per course: instructors, students, examinations, averages.",
            "exams": "Per examination: forms, attempts, averages, pass rate, focus losses.",
            "instructors": "Per instructor: courses, examinations, submissions.",
            "students": "Per student: results, average, best, passed and failed.",
            "passfail": "Pass and fail counts per examination.",
            "attempts": "Every attempt with form, status, answered questions and focus losses.",
            "questions": "Correct-answer rate of every question (select an examination).",
            "grades": "All grades with auto and final scores, counts and status.",
            "adjustments": "Complete audit trail of manual grade changes.",
            "logs": "The complete activity log."}
        i = 0
        for kind, (title, roles) in REPORTS.items():
            if self.user["role"] not in roles:
                continue
            card = Card(grid, pad=14)
            col = (2 - i % 3) if is_rtl() else i % 3
            card.grid(row=i // 3, column=col, sticky="nsew", padx=6, pady=6)
            label(card.body, title, 15, "bold").pack(anchor=D.W)
            label(card.body, descriptions[kind], 12, color=C["muted"], wraplength=300).pack(anchor=D.W, pady=(2, 8))
            row = tk.Frame(card.body, bg=C["card"])
            row.pack(anchor=D.W)
            for fmt, kindc in (("PDF", "danger"), ("Excel", "success"), ("CSV", "secondary")):
                Button(row, fmt, lambda k=kind, f=fmt: self.export(k, {"PDF": "pdf", "Excel": "xlsx",
                                                                        "CSV": "csv"}[f]),
                       kind=kindc, font=F(12, "bold"), height=32, padx=12).pack(side=D.L, padx=(0, 6))
            i += 1
        legacy = Card(sf.inner)
        legacy.pack(fill="x", pady=(8, 0), padx=(0, 8))
        self.section(legacy.body, "Readable text reports (TXT)")
        row = tk.Frame(legacy.body, bg=C["card"])
        row.pack(anchor=D.W)
        u, R = self.user, self.svc.reports
        items = [("General performance report", lambda: R.performance_txt(u))]
        if u["role"] != "student":
            items.insert(0, ("Examination summary", lambda: R.exam_summary_txt(u, self._exam())))
            items.append(("Leaderboard CSV", lambda: R.leaderboard(u, self._exam())))
        for text, fn in items:
            Button(row, text, lambda f=fn: self._save(f), kind="secondary", font=F(12, "bold")).pack(side=D.L, padx=(0, 6))
        self.section(sf.inner, "Recent exports", CFG.export_dir)
        self.recent = Table(sf.inner, [("name", "File", 420), ("size", "Size", 90, "e"), ("modified", "Created", 170)],
                            height=7, on_open=lambda r: open_path(r["path"]), empty="No exports yet.")
        self.recent.pack(fill="x", padx=(0, 8))
        self.action_bar(sf.inner, [("Open Selected File", self.open_file, "secondary")])
        self.refresh_files()

    def _exam(self):
        return self.exam_map.get(self.exam_cb.var.get())

    def export(self, kind, fmt):
        self._save(lambda: self.svc.reports.export(self.user, kind, fmt, exam_id=self._exam(),
                                                   course_id=self.course_map.get(self.course_cb.var.get())))

    def _save(self, fn):
        path = self.run(fn)
        if isinstance(path, str):
            self.app.toast(TF("Saved %s", os.path.basename(path)), "success", "Report exported")
            self.refresh_files()

    def refresh_files(self):
        rows = []
        if os.path.isdir(CFG.export_dir):
            for name in os.listdir(CFG.export_dir):
                p = os.path.join(CFG.export_dir, name)
                if os.path.isfile(p):
                    st = os.stat(p)
                    rows.append({"name": name, "path": p, "size": "%.1f KB" % (st.st_size / 1024.0),
                                 "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                                 "mt": st.st_mtime})
        rows.sort(key=lambda r: -r["mt"])
        self.recent.set_rows(rows[:30], key="name")

    def open_folder(self):
        os.makedirs(CFG.export_dir, exist_ok=True)
        if not open_path(CFG.export_dir):
            alert(self, "Exports folder", tr("Your reports are saved in:\n%s" % CFG.export_dir))

    def open_file(self):
        row = self.need(self.recent, "a file")
        if row and not open_path(row["path"]):
            alert(self, "Open file", tr("The file is saved at:\n%s" % row["path"]))


# =============================================================================
# 7. APPLICATION
# =============================================================================
def navigation_for(role):
    if role == "admin":
        return [("overview", "⌂", "Overview", AdminOverviewPage),
                ("students", "◉", "Student Management", StudentsPage),
                ("instructors", "✦", "Instructor Management", InstructorsPage),
                ("courses", "▦", "Courses & Enrollment", CoursesPage),
                ("exams", "▣", "Examination Management", ExamsPage),
                ("builder", "✚", "Examination Builder", ExamBuilderPage, {"hidden": True, "highlight": "exams"}),
                ("questions", "☰", "Question Bank", QuestionBankPage),
                ("results", "✔", "Results & Grades", ResultsPage),
                ("leaderboard", "★", "Leaderboard", LeaderboardPage),
                ("reports", "⇩", "Reports & Exports", ReportsPage),
                ("logs", "≡", "Activity Logs", LogsPage),
                ("settings", "⚙", "System Settings", SettingsPage)]
    if role == "instructor":
        return [("overview", "⌂", "Overview", InstructorOverviewPage),
                ("courses", "▦", "My Courses", CoursesPage),
                ("import", "⇩", "Import Examination", ImportPage),
                ("review", "☑", "Answer Key Review", ReviewPage),
                ("create", "✚", "Create Examination", ExamBuilderPage),
                ("exams", "▣", "My Examinations", ExamsPage),
                ("questions", "☰", "Question Bank", QuestionBankPage),
                ("submissions", "✉", "Student Submissions", SubmissionsPage),
                ("grading", "✎", "Manual Grading", ManualGradingPage),
                ("grades", "◆", "Grade Management", ResultsPage),
                ("reports", "⭳", "Reports", ReportsPage),
                ("profile", "●", "Profile", ProfilePage)]
    return [("overview", "⌂", "Overview", StudentOverviewPage),
            ("courses", "▦", "My Courses", StudentCoursesPage),
            ("available", "▶", "Available Examinations", AvailableExamsPage),
            ("myexams", "▤", "My Examinations", MyExamsPage),
            ("results", "✔", "My Results", MyResultsPage),
            ("leaderboard", "★", "Leaderboard", LeaderboardPage),
            ("profile", "●", "Profile", ProfilePage)]


class QMSApp(tk.Tk):
    """Desktop client. Local mode: database on this computer. Server mode: central QMS PRO server."""

    def __init__(self, demo=False, server_url=None, data_dir=None):
        super().__init__()
        self.withdraw()
        if data_dir:
            CFG.set_data_dir(data_dir)
        self.demo = demo
        self.client_cfg = self.load_client_cfg()
        if server_url:
            self.client_cfg.update(mode="remote", server_url=server_url)
        elif CFG.server_url and not self.client_cfg.get("mode"):
            self.client_cfg.update(mode="remote", server_url=CFG.server_url)
        if demo:
            self.client_cfg["mode"] = "local"
            CFG.set_data_dir(CFG.data_dir, "qms_demo.db")
        set_language(self.client_cfg.get("language", "en"), self.client_cfg.get("arabic_shaping", "auto"))
        self.title("%s - %s" % (APP_NAME, tr(APP_SUBTITLE)))
        Fonts.init(self)
        self.db = self.svc = self.user = self.screen = self.exam_window = None
        self.status = {}
        self.prefs = dict(USER_PREF_DEFAULTS)
        self.configure(bg=C["bg"])
        self.style = ttk.Style(self)
        self.setup_styles()
        self.toasts = ToastManager(self, self.prefs_getter)
        self.report_callback_exception = self._tk_error
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(seq, self._wheel, add="+")
        self.protocol("WM_DELETE_WINDOW", self.quit_app)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(1440, sw - 60), min(880, sh - 90)
        self.geometry("%dx%d+%d+%d" % (w, h, max(0, (sw - w) // 2), max(0, (sh - h) // 3)))
        self.minsize(min(1120, sw - 40), min(680, sh - 80))
        self.deiconify()
        self.switch(lambda: SplashScreen(self, self.boot_steps(), self.show_login), fade=False)

    # -------------------------------------------------------------- configuration
    @property
    def remote(self):
        return self.client_cfg.get("mode") == "remote"

    @property
    def server_url(self):
        return self.client_cfg.get("server_url", "")

    def load_client_cfg(self):
        try:
            with open(CFG.client_file, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {"mode": "", "language": "en", "server_url": ""}

    def save_client_cfg(self):
        try:
            os.makedirs(os.path.dirname(CFG.client_file), exist_ok=True)
            with open(CFG.client_file, "w", encoding="utf-8") as fh:
                json.dump(self.client_cfg, fh, indent=2)
        except OSError:
            log.exception("Could not save client settings")

    def prefs_getter(self):
        return self.prefs

    # -------------------------------------------------------------- startup
    def boot_steps(self):
        if self.remote:
            return [("Connecting to the QMS PRO server...", self._connect_remote),
                    ("Loading interface...", lambda: None)]
        return [("Preparing workspace...", lambda: os.makedirs(CFG.export_dir, exist_ok=True)),
                ("Connecting to the database...", self._connect),
                ("Applying schema and safe migrations...", lambda: self.db.migrate()),
                ("Creating default accounts and sample questions...", lambda: self.db.seed()),
                ("Starting services...", self._start_services),
                ("Finalising expired examination attempts...", lambda: self.svc.attempts.finalize_expired()),
                ("Loading interface...", lambda: None)]

    def _connect(self):
        if self.db is not None:
            self.db.close()
        self.db = Database()
        try:
            self.db.connect()
        except DatabaseError:
            log.exception("Database connection failed")
            raise QMSError("The database could not be opened. Check that the folder is writable.")

    def _start_services(self):
        self.svc = Services(self.db)
        if self.demo:
            seed_demo(self.svc)
        self.status = self.svc.system.status()

    def _connect_remote(self):
        self.svc = RemoteServices(self.server_url)
        self.svc.health()
        self.status = self.svc.system.status()

    def reconnect(self):
        self.user = None
        self.switch(lambda: SplashScreen(self, self.boot_steps(), self.show_login), fade=False)

    def set_language(self, lang):
        self.client_cfg["language"] = lang
        self.save_client_cfg()
        set_language(lang, self.prefs.get("arabic_shaping", self.client_cfg.get("arabic_shaping", "auto")))
        self.title("%s - %s" % (APP_NAME, tr(APP_SUBTITLE)))
        if self.user and self.svc:
            try:
                self.svc.settings.set_user(self.user, "language", lang)
            except QMSError:
                pass
            self.apply_preferences(rebuild=True)
        else:
            self.switch(lambda: LoginScreen(self), fade=False)

    def setup_styles(self):
        s = self.style
        try:
            s.theme_use("clam")
        except tk.TclError:
            pass
        s.configure(".", background=C["bg"], foreground=C["text"], fieldbackground=C["input"],
                    bordercolor=C["border"], lightcolor=C["border"], darkcolor=C["border"], troughcolor=C["bg2"],
                    focuscolor=C["primary"], font=F(12))
        s.configure("QMS.Treeview", background=C["card"], fieldbackground=C["card"], foreground=C["text"],
                    rowheight=32, borderwidth=0, relief="flat", font=F(12))
        s.map("QMS.Treeview", background=[("selected", blend(C["card"], C["primary"], 0.55))],
              foreground=[("selected", "#FFFFFF")])
        s.configure("QMS.Treeview.Heading", background=C["bg2"], foreground=C["muted"], relief="flat",
                    font=F(12, "bold"), padding=(8, 8), borderwidth=0)
        s.map("QMS.Treeview.Heading", background=[("active", C["hover"])], foreground=[("active", C["text"])])
        s.layout("QMS.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        for orient in ("Vertical", "Horizontal"):
            name = "QMS.%s.TScrollbar" % orient
            s.configure(name, background=C["border"], troughcolor=C["bg2"], bordercolor=C["bg2"],
                        arrowcolor=C["muted"], lightcolor=C["border"], darkcolor=C["border"], gripcount=0,
                        relief="flat")
            s.map(name, background=[("active", C["primary"]), ("pressed", C["primary"])])
        s.configure("QMS.TCombobox", fieldbackground=C["input"], background=C["card"], foreground=C["text"],
                    arrowcolor=C["text"], bordercolor=C["border"], lightcolor=C["input"], darkcolor=C["input"],
                    padding=6, selectbackground=C["input"], selectforeground=C["text"], insertcolor=C["text"])
        s.map("QMS.TCombobox", fieldbackground=[("readonly", C["input"]), ("disabled", C["bg2"])],
              foreground=[("readonly", C["text"]), ("disabled", C["muted"])],
              selectbackground=[("readonly", C["input"])], selectforeground=[("readonly", C["text"])],
              background=[("active", C["hover"])], bordercolor=[("focus", C["primary"])])
        self.option_add("*TCombobox*Listbox.background", C["card"])
        self.option_add("*TCombobox*Listbox.foreground", C["text"])
        self.option_add("*TCombobox*Listbox.selectBackground", C["primary"])
        self.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")
        self.option_add("*TCombobox*Listbox.font", "{%s} -13" % Fonts.family)
        s.configure("QMS.TNotebook", background=C["bg2"], borderwidth=0, tabmargins=(0, 0, 0, 0))
        s.configure("QMS.TNotebook.Tab", background=C["bg2"], foreground=C["muted"], padding=(16, 8),
                    font=F(12, "bold"), borderwidth=0, lightcolor=C["bg2"], bordercolor=C["bg2"])
        s.map("QMS.TNotebook.Tab", background=[("selected", C["card"]), ("active", C["hover"])],
              foreground=[("selected", C["text"]), ("active", C["text"])])

    # -------------------------------------------------------------- screens
    def switch(self, factory, fade=True):
        def swap():
            if self.screen is not None:
                self.screen.destroy()
            self.screen = factory()
            self.screen.pack(fill="both", expand=True)
        if not fade or Motion.reduced:
            swap()
            return
        try:
            self.attributes("-alpha", 1.0)
        except tk.TclError:
            swap()
            return

        def alpha(v):
            try:
                self.attributes("-alpha", v)
            except tk.TclError:
                pass
        Motion.animate(self, 170, lambda t: alpha(1 - 0.85 * t), done=lambda: (
            swap(), Motion.animate(self, 240, lambda t: alpha(0.15 + 0.85 * t))))

    def show_login(self):
        self.switch(lambda: LoginScreen(self))

    def login_success(self, user):
        self.user = user
        try:  # the language chosen on the login screen becomes the account preference
            self.svc.settings.set_user(user, "language", self.client_cfg.get("language") or "en")
        except QMSError:
            pass
        self.apply_preferences(rebuild=False)
        self.switch(lambda: Shell(self, user, navigation_for(user["role"])))
        self.toast("Signed in as %s (%s)." % (user["full_name"], ROLE_LABELS[user["role"]]), "success",
                   "Login successful")
        if user["role"] == "student":
            self.svc.attempts.finalize_mine(user)
            if self.svc.attempts.running_for_student(user):
                self.after(900, lambda: self.toast("You have an examination in progress. Resume it from the "
                                                   "Overview page - the timer is still running.", "warning",
                                                   "Examination in progress"))

    def logout(self):
        if not confirm(self, "Sign out", "Sign out of QMS PRO?", ok="Sign Out"):
            return
        try:
            self.svc.auth.logout(self.user)
        except QMSError:
            pass
        self.user = None
        self.prefs = dict(USER_PREF_DEFAULTS)
        Motion.reduced = False
        apply_palette("Midnight Blue")
        self.setup_styles()
        self.show_login()

    def apply_preferences(self, rebuild=True):
        if not self.user:
            return
        self.prefs = self.svc.settings.user_prefs(self.user)
        Motion.reduced = self.prefs.get("reduced_motion") == "1"
        apply_palette(self.prefs.get("theme", "Midnight Blue"))
        lang = self.prefs.get("language") or "en"
        self.client_cfg.update(language=lang, arabic_shaping=self.prefs.get("arabic_shaping", "auto"))
        self.save_client_cfg()
        set_language(lang, self.prefs.get("arabic_shaping", "auto"))
        self.title("%s - %s" % (APP_NAME, tr(APP_SUBTITLE)))
        self.setup_styles()
        self.configure(bg=C["bg"])
        if rebuild and isinstance(self.screen, Shell):
            current = self.screen.current or "overview"
            self.switch(lambda: Shell(self, self.user, navigation_for(self.user["role"]), start=current), fade=False)

    def refresh_page(self):
        if isinstance(self.screen, Shell):
            self.screen.refresh()

    # -------------------------------------------------------------- examinations
    def open_exam(self, attempt_id):
        if self.exam_window is not None:
            return
        try:
            win = ExamWindow(self, attempt_id, self._exam_finished)
        except QMSError as exc:
            self.toast(str(exc), "error")
            self.refresh_page()
            return
        except Exception:
            log.exception("Could not open the examination window")
            self.toast("The examination could not be opened. Details were logged.", "error")
            return
        self.exam_window = win
        self.withdraw()

    def _exam_finished(self, result_id, auto, left):
        self.exam_window = None
        self.deiconify()
        self.lift()
        self.refresh_page()
        if left:
            self.toast("Examination paused. The timer is still running - resume it from the Overview page.",
                       "warning", "Examination left")
            return
        if result_id:
            self.toast("Examination %s." % ("automatically submitted" if auto else "submitted successfully"),
                       "success", "Submission successful")
            try:
                r, answers = self.svc.grading.detail(self.user, result_id)
                released = True
            except QMSError:
                r, answers, released = None, None, False
            if SubmittedDialog(self, auto, released).show() and released:
                ResultRevealDialog(self, r, answers is not None).show()

    # -------------------------------------------------------------- helpers
    def toast(self, message, kind="info", title=None):
        target = self.exam_window if self.exam_window is not None else self
        (target.toasts if target is not self else self.toasts).show(message, kind, title)

    def run(self, widget, fn, *args, ok=None, kind="success"):
        """Central error handling for UI actions. Returns the result (True for None) or None on failure."""
        try:
            result = fn(*args)
        except ValidationError as exc:
            msg = str(exc)
            if "\n" in msg:
                alert(widget, "Please review", msg, "warning")
            else:
                self.toast(msg, "warning", "Please check")
            return None
        except QMSError as exc:
            self.toast(str(exc), "error")
            return None
        except DatabaseError:
            log.exception("Database error")
            self.toast("A database error occurred. Details were written to qms.log.", "error")
            return None
        except Exception:
            log.exception("Unexpected error")
            self.toast("An unexpected error occurred. Details were written to qms.log.", "error")
            return None
        if ok:
            self.toast(ok, kind)
        return True if result is None else result

    def _tk_error(self, exc, val, tb):
        log.error("Unhandled UI error", exc_info=(exc, val, tb))
        try:
            self.toast("Something went wrong. The error was logged and the application keeps running.", "error")
        except Exception:
            pass

    def _wheel(self, event):
        try:
            widget = self.winfo_containing(event.x_root, event.y_root)
        except (KeyError, tk.TclError):
            return
        if getattr(event, "num", None) == 4:
            units = -1
        elif getattr(event, "num", None) == 5:
            units = 1
        else:
            d = event.delta
            units = -int(d / 120) if abs(d) >= 120 else (-1 if d > 0 else 1)
        while widget is not None:
            if isinstance(widget, (ttk.Treeview, tk.Text, tk.Listbox)):
                return
            target = getattr(widget, "_qms_scroll", None)
            if target is not None:
                target.scroll(units * 2)
                return
            widget = getattr(widget, "master", None)

    def quit_app(self):
        if self.user and not confirm(self, "Exit QMS PRO", "Close the application?", ok="Exit", kind="warning"):
            return
        if self.user and self.svc:
            try:
                self.svc.auth.logout(self.user)
            except QMSError:
                pass
        if self.db is not None:
            self.db.close()
        self.destroy()


# =============================================================================
# ENTRY POINT
# =============================================================================
def _open_database(demo=False, data_dir=None):
    if data_dir:
        CFG.set_data_dir(data_dir)
    if demo:
        CFG.set_data_dir(CFG.data_dir, "qms_demo.db")
    db = Database()
    db.connect()
    db.migrate()
    db.seed()
    if demo:
        seed_demo(Services(db))
    return db


def main():
    import argparse
    parser = argparse.ArgumentParser(description="QMS PRO - University Examination Management System")
    parser.add_argument("--demo", action="store_true", help="demo environment with sample data (qms_demo.db)")
    parser.add_argument("--server", metavar="URL", help="connect the desktop app to a central server")
    parser.add_argument("--serve", action="store_true", help="run the central server instead of the desktop app")
    parser.add_argument("--host", default="127.0.0.1", help="server host (0.0.0.0 = accept other devices)")
    parser.add_argument("--port", type=int, default=8000, help="server port")
    parser.add_argument("--data-dir", metavar="PATH", help="folder for the database, exports and logs")
    parser.add_argument("--init-db", action="store_true", help="initialise / migrate the database and exit")
    args = parser.parse_args()
    if args.init_db:
        db = _open_database(args.demo, args.data_dir)
        print("Database ready:", db.description, "(schema v%d)" % db.schema_version())
        db.close()
        return
    if args.serve:
        try:
            import uvicorn
        except ImportError:
            raise SystemExit("The server needs: pip install fastapi uvicorn (and psycopg[binary] for PostgreSQL)")
        db = _open_database(args.demo, args.data_dir)
        print("QMS PRO server - database:", db.description)
        uvicorn.run(create_app(db), host=args.host, port=args.port, log_level="info")
        return
    app = QMSApp(demo=args.demo, server_url=args.server, data_dir=args.data_dir)
    app.mainloop()


if __name__ == "__main__":
    main()
