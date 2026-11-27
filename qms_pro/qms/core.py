# -*- coding: utf-8 -*-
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
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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


