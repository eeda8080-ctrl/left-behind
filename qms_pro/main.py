#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
==============================================================================
 QMS PRO - University Examination Management System
 CET111 - Python Desktop Application (single file: main.py)
==============================================================================
 Run:    python main.py
 Needs:  Python 3.8+ with Tkinter (included with the official python.org
         installers for Windows and macOS). No third-party packages.

 Created automatically next to this file:
   qms.db     SQLite database (users, exams, attempts, results, logs, ...)
   exports/   CSV / TXT reports and database backups
   qms.log    Technical log (errors and important actions)

 Default accounts (created on first run only if they do not exist):
   Administrator : Admin   / Admin12345
   Student       : Student / Student12345
 Doctor / Instructor accounts are created by the Administrator.

 ARCHITECTURE (top to bottom in this file)
   1. Configuration, logging, helpers, password hashing
   2. Database (schema, safe migration, seeding)
   3. Services = business logic with permission checks
      (Auth, Users, Questions, Exams, Attempts, Grading, Stats, Reports, ...)
   4. UI toolkit (theme, animations, buttons, cards, tables, dialogs, toasts)
   5. Screens (splash, login, dashboard shell, pages for every role)
   6. Examination window (timer, navigator, focus monitoring)
   7. Application class and entry point

 HONEST LIMITATIONS
   * This is a local desktop program. Time comes from this computer's clock;
     there is no trusted server time. QMS PRO keeps a per-attempt heartbeat,
     never lets an attempt's clock run backwards while the exam window is
     open and logs clock roll-backs, but a user with full control of the
     computer can still tamper with the clock or with the database file.
   * Focus monitoring DETECTS and LOGS when the exam window loses focus.
     Tkinter cannot block screenshots, a second device, OS tools, virtual
     machines or other outside help. Treat the logs as evidence for review.
==============================================================================
"""

import os
import re
import sys
import csv
import json
import math
import time
import random
import hashlib
import secrets
import logging
import sqlite3
import platform
import subprocess
from contextlib import contextmanager
from datetime import datetime, timedelta

try:
    import tkinter as tk
    from tkinter import ttk
    from tkinter import font as tkfont
except ImportError:  # pragma: no cover - depends on the local Python build
    print("Tkinter is not available in this Python installation.\n"
          "Windows/macOS: reinstall Python from python.org (Tk is included).\n"
          "Ubuntu/Debian: sudo apt install python3-tk")
    sys.exit(1)

# =============================================================================
# 1. CONFIGURATION, LOGGING AND HELPERS
# =============================================================================
APP_NAME = "QMS PRO"
APP_SUBTITLE = "University Examination Management System"
APP_VERSION = "1.0.0"
COURSE_TAG = "CET111"
SCHEMA_VERSION = 1

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "qms.db")
EXPORT_DIR = os.path.join(BASE_DIR, "exports")
LOG_PATH = os.path.join(BASE_DIR, "qms.log")
TS_FMT = "%Y-%m-%d %H:%M:%S"
INPUT_TS_FMT = "%Y-%m-%d %H:%M"


def setup_logging():
    """Configure the technical log file (falls back to the console)."""
    logger = logging.getLogger("qms")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    try:
        handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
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
GRADING_LABELS = {"auto": "Pending review", "reviewed": "Reviewed", "adjusted": "Adjusted"}
DIFFICULTIES = ("Easy", "Medium", "Hard")
CATEGORIES = ("Quiz", "Midterm", "Final", "Assignment", "Practice")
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
# 2. DATABASE
# =============================================================================
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash   TEXT NOT NULL,
    role            TEXT NOT NULL CHECK (role IN ('admin','instructor','student')),
    full_name       TEXT NOT NULL,
    email           TEXT NOT NULL DEFAULT '',
    student_number  TEXT NOT NULL DEFAULT '',
    program         TEXT NOT NULL DEFAULT '',
    is_active       INTEGER NOT NULL DEFAULT 1,
    failed_logins   INTEGER NOT NULL DEFAULT 0,
    locked_until    TEXT,
    created_at      TEXT NOT NULL,
    last_login      TEXT
);
CREATE TABLE IF NOT EXISTS instructors (
    user_id     INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    title       TEXT NOT NULL DEFAULT 'Dr.',
    department  TEXT NOT NULL DEFAULT '',
    office      TEXT NOT NULL DEFAULT '',
    full_access INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS questions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    question_type   TEXT NOT NULL DEFAULT 'MCQ',
    question_text   TEXT NOT NULL,
    option_a        TEXT NOT NULL,
    option_b        TEXT NOT NULL,
    option_c        TEXT NOT NULL,
    option_d        TEXT NOT NULL,
    correct_option  TEXT NOT NULL CHECK (correct_option IN ('A','B','C','D')),
    topic           TEXT NOT NULL DEFAULT 'General',
    difficulty      TEXT NOT NULL DEFAULT 'Easy' CHECK (difficulty IN ('Easy','Medium','Hard')),
    marks           REAL NOT NULL DEFAULT 1 CHECK (marks > 0),
    explanation     TEXT NOT NULL DEFAULT '',
    creator_id      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT
);
CREATE TABLE IF NOT EXISTS exams (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    title               TEXT NOT NULL,
    course_name         TEXT NOT NULL DEFAULT '',
    course_code         TEXT NOT NULL DEFAULT '',
    description         TEXT NOT NULL DEFAULT '',
    instructions        TEXT NOT NULL DEFAULT '',
    category            TEXT NOT NULL DEFAULT 'Quiz',
    creator_id          INTEGER NOT NULL REFERENCES users(id),
    duration_minutes    INTEGER NOT NULL DEFAULT 30 CHECK (duration_minutes > 0),
    total_marks         REAL NOT NULL DEFAULT 100 CHECK (total_marks > 0),
    pass_percentage     REAL NOT NULL DEFAULT 50 CHECK (pass_percentage >= 0 AND pass_percentage <= 100),
    max_attempts        INTEGER NOT NULL DEFAULT 1 CHECK (max_attempts > 0),
    start_at            TEXT,
    end_at              TEXT,
    randomize_questions INTEGER NOT NULL DEFAULT 1,
    randomize_options   INTEGER NOT NULL DEFAULT 1,
    show_results        INTEGER NOT NULL DEFAULT 1,
    allow_review        INTEGER NOT NULL DEFAULT 1,
    focus_monitoring    INTEGER NOT NULL DEFAULT 1,
    auto_submit         INTEGER NOT NULL DEFAULT 1,
    assign_all          INTEGER NOT NULL DEFAULT 1,
    status              TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','closed','archived')),
    created_at          TEXT NOT NULL,
    updated_at          TEXT,
    published_at        TEXT
);
CREATE TABLE IF NOT EXISTS exam_questions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    exam_id     INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE RESTRICT,
    position    INTEGER NOT NULL DEFAULT 0,
    marks       REAL NOT NULL DEFAULT 1 CHECK (marks > 0),
    UNIQUE (exam_id, question_id)
);
CREATE TABLE IF NOT EXISTS exam_assignments (
    exam_id    INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
    student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (exam_id, student_id)
);
CREATE TABLE IF NOT EXISTS exam_attempts (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    exam_id          INTEGER NOT NULL REFERENCES exams(id) ON DELETE RESTRICT,
    student_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    attempt_number   INTEGER NOT NULL,
    status           TEXT NOT NULL DEFAULT 'in_progress' CHECK (status IN ('in_progress','submitted','auto_submitted')),
    started_at       TEXT NOT NULL,
    deadline_at      TEXT NOT NULL,
    submitted_at     TEXT,
    last_heartbeat   TEXT,
    question_order   TEXT NOT NULL DEFAULT '[]',
    current_index    INTEGER NOT NULL DEFAULT 0,
    focus_loss_count INTEGER NOT NULL DEFAULT 0,
    clock_anomalies  INTEGER NOT NULL DEFAULT 0,
    UNIQUE (exam_id, student_id, attempt_number)
);
CREATE TABLE IF NOT EXISTS exam_answers (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id        INTEGER NOT NULL REFERENCES exam_attempts(id) ON DELETE CASCADE,
    question_id       INTEGER REFERENCES questions(id) ON DELETE SET NULL,
    position          INTEGER NOT NULL,
    option_order      TEXT NOT NULL DEFAULT 'ABCD',
    question_snapshot TEXT NOT NULL,
    selected_option   TEXT CHECK (selected_option IS NULL OR selected_option IN ('A','B','C','D')),
    is_correct        INTEGER,
    max_marks         REAL NOT NULL DEFAULT 1,
    auto_marks        REAL,
    awarded_marks     REAL,
    flagged           INTEGER NOT NULL DEFAULT 0,
    answered_at       TEXT,
    UNIQUE (attempt_id, position)
);
CREATE TABLE IF NOT EXISTS results (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id        INTEGER NOT NULL UNIQUE REFERENCES exam_attempts(id) ON DELETE CASCADE,
    exam_id           INTEGER NOT NULL REFERENCES exams(id) ON DELETE RESTRICT,
    student_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    correct_count     INTEGER NOT NULL DEFAULT 0,
    question_count    INTEGER NOT NULL DEFAULT 0,
    auto_score        REAL NOT NULL,
    auto_letter_grade TEXT NOT NULL DEFAULT 'F',
    final_score       REAL NOT NULL,
    total_marks       REAL NOT NULL,
    percentage        REAL NOT NULL,
    letter_grade      TEXT NOT NULL,
    passed            INTEGER NOT NULL DEFAULT 0,
    grading_status    TEXT NOT NULL DEFAULT 'auto' CHECK (grading_status IN ('auto','reviewed','adjusted')),
    feedback          TEXT NOT NULL DEFAULT '',
    released          INTEGER NOT NULL DEFAULT 0,
    graded_by         INTEGER REFERENCES users(id) ON DELETE SET NULL,
    graded_at         TEXT,
    submitted_at      TEXT NOT NULL,
    created_at        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS grade_adjustments (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    result_id       INTEGER NOT NULL REFERENCES results(id) ON DELETE CASCADE,
    instructor_id   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    adjustment_type TEXT NOT NULL,
    previous_score  REAL NOT NULL,
    new_score       REAL NOT NULL,
    previous_grade  TEXT NOT NULL,
    new_grade       TEXT NOT NULL,
    reason          TEXT NOT NULL,
    adjusted_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS activity_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    username    TEXT NOT NULL DEFAULT '',
    role        TEXT NOT NULL DEFAULT '',
    action      TEXT NOT NULL,
    record_type TEXT,
    record_id   INTEGER,
    details     TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS exam_focus_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id  INTEGER NOT NULL REFERENCES exam_attempts(id) ON DELETE CASCADE,
    event_type  TEXT NOT NULL,
    details     TEXT NOT NULL DEFAULT '',
    occurred_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title      TEXT NOT NULL,
    message    TEXT NOT NULL DEFAULT '',
    kind       TEXT NOT NULL DEFAULT 'info',
    is_read    INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE INDEX IF NOT EXISTS idx_users_role        ON users(role);
CREATE INDEX IF NOT EXISTS idx_users_name        ON users(full_name);
CREATE INDEX IF NOT EXISTS idx_questions_topic   ON questions(topic);
CREATE INDEX IF NOT EXISTS idx_questions_diff    ON questions(difficulty);
CREATE INDEX IF NOT EXISTS idx_exams_creator     ON exams(creator_id);
CREATE INDEX IF NOT EXISTS idx_exams_status      ON exams(status);
CREATE INDEX IF NOT EXISTS idx_eq_exam           ON exam_questions(exam_id);
CREATE INDEX IF NOT EXISTS idx_eq_question       ON exam_questions(question_id);
CREATE INDEX IF NOT EXISTS idx_attempts_exam     ON exam_attempts(exam_id);
CREATE INDEX IF NOT EXISTS idx_attempts_student  ON exam_attempts(student_id, status);
CREATE INDEX IF NOT EXISTS idx_answers_attempt   ON exam_answers(attempt_id);
CREATE INDEX IF NOT EXISTS idx_results_exam      ON results(exam_id);
CREATE INDEX IF NOT EXISTS idx_results_student   ON results(student_id);
CREATE INDEX IF NOT EXISTS idx_adjust_result     ON grade_adjustments(result_id);
CREATE INDEX IF NOT EXISTS idx_logs_created      ON activity_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_logs_action       ON activity_logs(action);
CREATE INDEX IF NOT EXISTS idx_focus_attempt     ON exam_focus_events(attempt_id);
CREATE INDEX IF NOT EXISTS idx_notif_user        ON notifications(user_id, is_read);
"""

SAMPLE_QUESTIONS = [
    ("What is the file extension of a Python source file?", (".java", ".py", ".html", ".cpp"), "B",
     "Python Basics", "Easy", "Python source files use the .py extension."),
    ("Which keyword is used to define a function in Python?", ("function", "define", "def", "func"), "C",
     "Functions", "Easy", "Functions are defined with the def keyword."),
    ("Which of the following is a Boolean value?", ('"True"', "1", "True", '"False"'), "C",
     "Data Types", "Easy", "True (without quotes) is a bool; the quoted values are strings."),
    ("What is the output of print(2 + 3 * 4)?", ("20", "14", "24", "11"), "B",
     "Operators", "Easy", "Multiplication happens first: 3 * 4 = 12, then 2 + 12 = 14."),
    ("Which function is used to display output in Python?", ("input()", "print()", "display()", "output()"), "B",
     "Python Basics", "Easy", "print() writes values to standard output."),
    ("Which symbol starts a single-line comment in Python?", ("//", "<!--", "#", "**"), "C",
     "Python Basics", "Easy", "Everything after # on a line is a comment."),
    ("Which data structure stores key-value pairs?", ("List", "Tuple", "Dictionary", "Set"), "C",
     "Data Structures", "Easy", "A dictionary maps unique keys to values."),
    ("Which loop is commonly used to iterate over a sequence?", ("for", "repeat", "loop", "iterate"), "A",
     "Control Flow", "Easy", "A for loop visits each item of a sequence."),
    ('What does len("Python") return?', ("5", "6", "7", "8"), "B",
     "Data Types", "Easy", '"Python" has six characters.'),
    ("Which module provides random number generation?", ("math", "random", "time", "os"), "B",
     "Modules", "Easy", "The random module generates pseudo-random numbers."),
    ("Which SQL command retrieves records from a table?", ("INSERT", "DELETE", "SELECT", "UPDATE"), "C",
     "Databases", "Medium", "SELECT queries read rows from a table."),
    ("Which Python module provides SQLite database support?", ("sqlite3", "database", "sql", "dbconnect"), "A",
     "Databases", "Medium", "sqlite3 is part of the Python standard library."),
    ("Which list method adds an element to the end?", ("add()", "insert()", "append()", "push()"), "C",
     "Data Structures", "Easy", "list.append(x) adds x to the end of the list."),
    ("What is the result of 10 // 3?", ("3.33", "3", "4", "1"), "B",
     "Operators", "Medium", "// is floor division: 10 // 3 == 3."),
    ("Which keyword is used for conditional execution?", ("if", "when", "check", "switch"), "A",
     "Control Flow", "Easy", "if executes a block only when its condition is true."),
]

DEFAULT_SETTINGS = {
    "default_duration": "30",
    "default_total_marks": "15",
    "default_pass_percentage": "70",
    "default_max_attempts": "1",
    "leaderboard_mode": "full",
}
USER_PREF_DEFAULTS = {
    "theme": "Midnight Blue",
    "reduced_motion": "0",
    "toast_success": "1",
    "toast_info": "1",
    "toast_duration": "3.5",
}


class Database:
    """Thin, safe wrapper around sqlite3 (parameterized queries + transactions)."""

    def __init__(self, path=DB_PATH):
        self.path = path
        self.conn = None
        self._depth = 0

    def connect(self):
        created = not os.path.exists(self.path)
        self.conn = sqlite3.connect(self.path, isolation_level=None, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        return created

    def close(self):
        if self.conn is not None:
            try:
                self.conn.close()
            except sqlite3.Error:
                pass
            self.conn = None

    # -- query helpers -------------------------------------------------------
    def execute(self, sql, params=()):
        return self.conn.execute(sql, params)

    def insert(self, sql, params=()):
        return self.conn.execute(sql, params).lastrowid

    def query(self, sql, params=()):
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql, params=()):
        row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def scalar(self, sql, params=(), default=None):
        row = self.conn.execute(sql, params).fetchone()
        return row[0] if row and row[0] is not None else default

    @contextmanager
    def transaction(self):
        """Nestable transaction: only the outermost level commits/rolls back."""
        if self._depth == 0:
            self.conn.execute("BEGIN IMMEDIATE")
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

    # -- schema & migration --------------------------------------------------
    def migrate(self):
        """Create missing tables, add missing columns, never delete user data.

        A table that exists but is incompatible (e.g. from an older project
        version with required columns QMS PRO does not know) is renamed to
        legacy_<name>_<timestamp> so its data is preserved, then recreated.
        """
        reference = sqlite3.connect(":memory:")
        reference.executescript(SCHEMA)
        tables = [r[0] for r in reference.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("PRAGMA legacy_alter_table = ON")
        try:
            existing = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            stamp = now_dt().strftime("%Y%m%d%H%M%S")
            for table in tables:
                if table not in existing:
                    continue
                want = {r[1]: tuple(r) for r in reference.execute('PRAGMA table_info("%s")' % table)}
                have = {r[1]: tuple(r) for r in self.conn.execute('PRAGMA table_info("%s")' % table)}
                missing = [want[c] for c in want if c not in have]
                incompatible = any(c not in want and r[3] and r[4] is None and not r[5] for c, r in have.items())
                incompatible = incompatible or any(col[5] or (col[3] and col[4] is None) for col in missing)
                if incompatible:
                    legacy = "legacy_%s_%s" % (table, stamp)
                    self.conn.execute('ALTER TABLE "%s" RENAME TO "%s"' % (table, legacy))
                    log.warning("Incompatible table %s preserved as %s", table, legacy)
                    continue
                for _cid, name, ctype, notnull, default, _pk in missing:
                    ddl = 'ALTER TABLE "%s" ADD COLUMN "%s" %s' % (table, name, ctype)
                    if default is not None:
                        ddl += " %sDEFAULT %s" % ("NOT NULL " if notnull else "", default)
                    self.conn.execute(ddl)
                    log.info("Migrated: added column %s.%s", table, name)
            self.conn.executescript(SCHEMA)
            self.conn.execute("PRAGMA user_version = %d" % SCHEMA_VERSION)
        finally:
            self.conn.execute("PRAGMA legacy_alter_table = OFF")
            self.conn.execute("PRAGMA foreign_keys = ON")
            reference.close()

    def seed(self):
        """Create default accounts, settings and sample questions (only if absent)."""
        with self.transaction():
            created = now_str()
            if not self.one("SELECT id FROM users WHERE username = ?", ("Admin",)):
                self.insert("INSERT INTO users (username, password_hash, role, full_name, email, created_at) "
                            "VALUES (?,?,?,?,?,?)",
                            ("Admin", PasswordHasher.hash("Admin12345"), "admin",
                             "System Administrator", "admin@university.edu", created))
                log.info("Default administrator account created")
            if not self.one("SELECT id FROM users WHERE username = ?", ("Student",)):
                self.insert("INSERT INTO users (username, password_hash, role, full_name, email, student_number, "
                            "program, created_at) VALUES (?,?,?,?,?,?,?,?)",
                            ("Student", PasswordHasher.hash("Student12345"), "student", "Default Student",
                             "student@university.edu", "S-0001", "Computer Engineering", created))
                log.info("Default student account created")
            for key, value in DEFAULT_SETTINGS.items():
                self.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, value))
            if self.scalar("SELECT COUNT(*) FROM questions", default=0) == 0:
                admin_id = self.scalar("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1")
                for text, opts, correct, topic, diff, expl in SAMPLE_QUESTIONS:
                    self.insert("INSERT INTO questions (question_text, option_a, option_b, option_c, option_d, "
                                "correct_option, topic, difficulty, marks, explanation, creator_id, created_at) "
                                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                                (text, opts[0], opts[1], opts[2], opts[3], correct, topic, diff, 1, expl,
                                 admin_id, created))
                log.info("Seeded %d sample questions", len(SAMPLE_QUESTIONS))

    def table_counts(self):
        names = [r[0] for r in self.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return [(n, self.scalar('SELECT COUNT(*) FROM "%s"' % n, default=0)) for n in names]

    def backup(self, target):
        dest = sqlite3.connect(target)
        try:
            self.conn.backup(dest)
        finally:
            dest.close()


# =============================================================================
# 3. SERVICES (business logic - every public method checks permissions)
# =============================================================================
def public_user(row):
    user = dict(row)
    user.pop("password_hash", None)
    return user


class ActivityLogService:
    def __init__(self, db):
        self.db = db

    def log(self, actor, action, record_type=None, record_id=None, details=""):
        """Record an action. Never pass passwords here."""
        try:
            self.db.execute(
                "INSERT INTO activity_logs (user_id, username, role, action, record_type, record_id, details, "
                "created_at) VALUES (?,?,?,?,?,?,?,?)",
                (actor.get("id") if actor else None, (actor or {}).get("username", "system") or "system",
                 (actor or {}).get("role", "system") or "system", action, record_type, record_id,
                 clean(details, 1000), now_str()))
        except sqlite3.Error:
            log.exception("Could not write activity log entry")
        log.info("%s | %s | %s#%s | %s", (actor or {}).get("username", "system"), action,
                 record_type, record_id, details)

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
        except sqlite3.Error:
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
    SYSTEM_KEYS = set(DEFAULT_SETTINGS)

    def __init__(self, db, logs):
        self.db = db
        self.logs = logs

    def get(self, key, default=None):
        value = self.db.scalar("SELECT value FROM settings WHERE key = ?", (key,))
        if value is None:
            return DEFAULT_SETTINGS.get(key, default)
        return value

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

    def user_prefs(self, user_id):
        return {k: self.get_user(user_id, k) for k in USER_PREF_DEFAULTS}

    def set_user(self, actor, key, value):
        if key not in USER_PREF_DEFAULTS:
            raise ValidationError("Unknown preference.")
        self.db.execute("INSERT INTO settings (key, value) VALUES (?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        ("user.%s.%s" % (actor["id"], key), str(value)))


class AuthService:
    MAX_FAILED = 5
    LOCK_SECONDS = 60

    def __init__(self, db, logs):
        self.db = db
        self.logs = logs

    def login(self, username, password):
        username = clean(username, 64)
        if not username or not password:
            raise ValidationError("Please enter both your username and password.")
        user = self.db.one("SELECT * FROM users WHERE username = ?", (username,))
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
        if not user["is_active"]:
            self.logs.log(public_user(user), "LOGIN_BLOCKED", "user", user["id"], "Account deactivated")
            raise QMSError("This account is deactivated. Please contact the administrator.")
        self.db.execute("UPDATE users SET last_login=?, failed_logins=0, locked_until=NULL WHERE id=?",
                        (now_str(), user["id"]))
        result = public_user(self.db.one("SELECT * FROM users WHERE id=?", (user["id"],)))
        result.update(self.instructor_info(user["id"]))
        self.logs.log(result, "LOGIN_SUCCESS", "user", user["id"], ROLE_LABELS.get(user["role"], ""))
        return result

    def instructor_info(self, user_id):
        row = self.db.one("SELECT title, department, office, full_access FROM instructors WHERE user_id=?",
                          (user_id,))
        return row or {"title": "", "department": "", "office": "", "full_access": 0}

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
        self.logs.log(actor, "PASSWORD_CHANGED", "user", actor["id"], "Own password changed")


class UserService:
    def __init__(self, db, logs, notify):
        self.db = db
        self.logs = logs
        self.notify = notify

    def list(self, actor, role, search="", include_inactive=True):
        if role == "student":
            require_role(actor, "admin", "instructor")
        else:
            require_role(actor, "admin")
        sql = ("SELECT u.id, u.username, u.role, u.full_name, u.email, u.student_number, u.program, u.is_active, "
               "u.created_at, u.last_login, i.title, i.department, i.office, i.full_access, "
               "(SELECT COUNT(*) FROM exam_attempts a WHERE a.student_id = u.id) AS attempt_count, "
               "(SELECT AVG(r.percentage) FROM results r WHERE r.student_id = u.id) AS avg_pct, "
               "(SELECT COUNT(*) FROM exams e WHERE e.creator_id = u.id) AS exam_count "
               "FROM users u LEFT JOIN instructors i ON i.user_id = u.id WHERE u.role = ?")
        params = [role]
        if search:
            sql += (" AND (u.username LIKE ? OR u.full_name LIKE ? OR u.email LIKE ? OR u.student_number LIKE ?"
                    " OR IFNULL(i.department,'') LIKE ? OR u.program LIKE ?)")
            params += ["%" + search + "%"] * 6
        if not include_inactive:
            sql += " AND u.is_active = 1"
        sql += " ORDER BY u.full_name COLLATE NOCASE"
        rows = self.db.query(sql, params)
        if actor["role"] != "admin":  # instructors only need public student info
            for r in rows:
                r.pop("last_login", None)
        return rows

    def get(self, actor, user_id):
        user = self.db.one("SELECT u.*, i.title, i.department, i.office, i.full_access FROM users u "
                           "LEFT JOIN instructors i ON i.user_id = u.id WHERE u.id = ?", (user_id,))
        if not user:
            raise QMSError("User not found.")
        if actor["role"] != "admin" and actor["id"] != user_id:
            if not (actor["role"] == "instructor" and user["role"] == "student"):
                raise PermissionDenied("You do not have permission to view this profile.")
        return public_user(user)

    def _validate(self, data, role, creating, user_id=None):
        out = {}
        out["full_name"] = clean(data.get("full_name"), 80)
        if len(out["full_name"]) < 2:
            raise ValidationError("Full name must contain at least 2 characters.")
        out["email"] = clean(data.get("email"), 120)
        if out["email"] and not EMAIL_RE.match(out["email"]):
            raise ValidationError("Please enter a valid email address.")
        if creating:
            out["username"] = clean(data.get("username"), 32)
            if not USERNAME_RE.match(out["username"]):
                raise ValidationError("Username must be 3-32 characters: letters, numbers, dot, dash or underscore.")
            if self.db.one("SELECT id FROM users WHERE username = ?", (out["username"],)):
                raise ValidationError("The username '%s' is already taken." % out["username"])
            validate_password(data.get("password", ""))
        if role == "student":
            out["student_number"] = clean(data.get("student_number"), 30)
            out["program"] = clean(data.get("program"), 80)
            if out["student_number"]:
                dup = self.db.one("SELECT id FROM users WHERE role='student' AND student_number=? AND id<>?",
                                  (out["student_number"], user_id or -1))
                if dup:
                    raise ValidationError("Another student already uses that student number.")
        if role == "instructor":
            out["title"] = clean(data.get("title"), 20) or "Dr."
            out["department"] = clean(data.get("department"), 80)
            out["office"] = clean(data.get("office"), 60)
        return out

    def create(self, actor, role, data):
        require_role(actor, "admin")
        if role not in ("student", "instructor"):
            raise ValidationError("Only student and instructor accounts can be created here.")
        clean_data = self._validate(data, role, creating=True)
        with self.db.transaction():
            uid = self.db.insert(
                "INSERT INTO users (username, password_hash, role, full_name, email, student_number, program, "
                "created_at) VALUES (?,?,?,?,?,?,?,?)",
                (clean_data["username"], PasswordHasher.hash(data["password"]), role, clean_data["full_name"],
                 clean_data["email"], clean_data.get("student_number", ""), clean_data.get("program", ""),
                 now_str()))
            if role == "instructor":
                self.db.execute("INSERT INTO instructors (user_id, title, department, office) VALUES (?,?,?,?)",
                                (uid, clean_data["title"], clean_data["department"], clean_data["office"]))
            self.logs.log(actor, "INSTRUCTOR_CREATED" if role == "instructor" else "STUDENT_CREATED", "user", uid,
                          "username=%s" % clean_data["username"])
            self.notify.push(uid, "Welcome to QMS PRO", "Your %s account is ready." % ROLE_LABELS[role], "success")
        return uid

    def update(self, actor, user_id, data):
        target = self.db.one("SELECT * FROM users WHERE id=?", (user_id,))
        if not target:
            raise QMSError("User not found.")
        if actor["role"] != "admin" and actor["id"] != user_id:
            raise PermissionDenied("You can only edit your own profile.")
        role = target["role"] if actor["role"] == "admin" else "self"
        clean_data = self._validate(data, role, creating=False, user_id=user_id)
        with self.db.transaction():
            self.db.execute("UPDATE users SET full_name=?, email=? WHERE id=?",
                            (clean_data["full_name"], clean_data["email"], user_id))
            if role == "student":
                self.db.execute("UPDATE users SET student_number=?, program=? WHERE id=?",
                                (clean_data["student_number"], clean_data["program"], user_id))
            if role == "instructor":
                self.db.execute("INSERT OR IGNORE INTO instructors (user_id) VALUES (?)", (user_id,))
                self.db.execute("UPDATE instructors SET title=?, department=?, office=? WHERE user_id=?",
                                (clean_data["title"], clean_data["department"], clean_data["office"], user_id))
            self.logs.log(actor, "USER_UPDATED", "user", user_id, "Profile information updated")

    def set_active(self, actor, user_id, active):
        require_role(actor, "admin")
        target = self.db.one("SELECT * FROM users WHERE id=?", (user_id,))
        if not target:
            raise QMSError("User not found.")
        if target["id"] == actor["id"]:
            raise ValidationError("You cannot deactivate your own account.")
        if target["role"] == "admin" and not active:
            raise ValidationError("Administrator accounts cannot be deactivated here.")
        self.db.execute("UPDATE users SET is_active=? WHERE id=?", (1 if active else 0, user_id))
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


class QuestionService:
    def __init__(self, db, logs):
        self.db = db
        self.logs = logs

    @staticmethod
    def can_edit(actor, question):
        return actor["role"] == "admin" or question.get("creator_id") == actor["id"] or bool(actor.get("full_access"))

    def list(self, actor, search="", topic="All", difficulty="All"):
        require_role(actor, "admin", "instructor")
        sql = ("SELECT q.*, IFNULL(u.full_name, 'Unknown') AS creator_name, "
               "(SELECT COUNT(*) FROM exam_questions eq WHERE eq.question_id = q.id) AS usage_count "
               "FROM questions q LEFT JOIN users u ON u.id = q.creator_id WHERE 1=1")
        params = []
        if search:
            sql += " AND (q.question_text LIKE ? OR q.topic LIKE ? OR q.explanation LIKE ?)"
            params += ["%" + search + "%"] * 3
        if topic and topic != "All":
            sql += " AND q.topic = ?"
            params.append(topic)
        if difficulty and difficulty != "All":
            sql += " AND q.difficulty = ?"
            params.append(difficulty)
        sql += " ORDER BY q.id"
        return self.db.query(sql, params)

    def get(self, actor, question_id):
        require_role(actor, "admin", "instructor")
        q = self.db.one("SELECT * FROM questions WHERE id=?", (question_id,))
        if not q:
            raise QMSError("Question not found.")
        return q

    def topics(self, actor):
        require_role(actor, "admin", "instructor")
        return [r["topic"] for r in self.db.query("SELECT DISTINCT topic FROM questions ORDER BY topic")]

    @staticmethod
    def validate(data):
        out = {"question_text": clean(data.get("question_text"), 2000)}
        if len(out["question_text"]) < 5:
            raise ValidationError("Question text must contain at least 5 characters.")
        options = []
        for letter in "abcd":
            value = clean(data.get("option_" + letter), 500)
            if not value:
                raise ValidationError("Option %s cannot be empty." % letter.upper())
            out["option_" + letter] = value
            options.append(value.lower())
        if len(set(options)) != 4:
            raise ValidationError("The four answer options must be different.")
        out["correct_option"] = clean(data.get("correct_option")).upper()[:1]
        if out["correct_option"] not in ("A", "B", "C", "D"):
            raise ValidationError("Select the correct answer (A, B, C or D).")
        out["topic"] = clean(data.get("topic"), 60) or "General"
        out["difficulty"] = clean(data.get("difficulty")) or "Easy"
        if out["difficulty"] not in DIFFICULTIES:
            raise ValidationError("Difficulty must be Easy, Medium or Hard.")
        out["marks"] = to_float(data.get("marks", 1), "Marks", 0, 100, lo_exclusive=True)
        out["explanation"] = clean(data.get("explanation"), 2000)
        out["question_type"] = "MCQ"   # architecture ready for more types
        return out

    def create(self, actor, data):
        require_role(actor, "admin", "instructor")
        q = self.validate(data)
        qid = self.db.insert(
            "INSERT INTO questions (question_type, question_text, option_a, option_b, option_c, option_d, "
            "correct_option, topic, difficulty, marks, explanation, creator_id, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (q["question_type"], q["question_text"], q["option_a"], q["option_b"], q["option_c"], q["option_d"],
             q["correct_option"], q["topic"], q["difficulty"], q["marks"], q["explanation"], actor["id"],
             now_str()))
        self.logs.log(actor, "QUESTION_CREATED", "question", qid, q["question_text"][:80])
        return qid

    def update(self, actor, question_id, data):
        existing = self.get(actor, question_id)
        if not self.can_edit(actor, existing):
            raise PermissionDenied("You can only edit questions you created.")
        q = self.validate(data)
        self.db.execute(
            "UPDATE questions SET question_text=?, option_a=?, option_b=?, option_c=?, option_d=?, "
            "correct_option=?, topic=?, difficulty=?, marks=?, explanation=?, updated_at=? WHERE id=?",
            (q["question_text"], q["option_a"], q["option_b"], q["option_c"], q["option_d"], q["correct_option"],
             q["topic"], q["difficulty"], q["marks"], q["explanation"], now_str(), question_id))
        self.logs.log(actor, "QUESTION_MODIFIED", "question", question_id, q["question_text"][:80])

    def delete(self, actor, question_id):
        existing = self.get(actor, question_id)
        if not self.can_edit(actor, existing):
            raise PermissionDenied("You can only delete questions you created.")
        used = self.db.query("SELECT e.title FROM exam_questions eq JOIN exams e ON e.id = eq.exam_id "
                             "WHERE eq.question_id = ?", (question_id,))
        if used:
            raise ValidationError("This question is used in: %s.\nRemove it from those examinations first."
                                  % ", ".join(u["title"] for u in used[:5]))
        self.db.execute("DELETE FROM questions WHERE id=?", (question_id,))
        self.logs.log(actor, "QUESTION_DELETED", "question", question_id, existing["question_text"][:80])


class ExamService:
    FIELDS = ("title", "course_name", "course_code", "description", "instructions", "category",
              "duration_minutes", "total_marks", "pass_percentage", "max_attempts", "start_at", "end_at",
              "randomize_questions", "randomize_options", "show_results", "allow_review", "focus_monitoring",
              "auto_submit", "assign_all")
    FLAGS = ("randomize_questions", "randomize_options", "show_results", "allow_review", "focus_monitoring",
             "auto_submit", "assign_all")
    LOCKED_AFTER_ATTEMPTS = ("total_marks", "pass_percentage", "randomize_questions", "randomize_options")

    def __init__(self, db, logs, notify):
        self.db = db
        self.logs = logs
        self.notify = notify
        self.attempts = None  # set by Services (needed to close exams safely)

    # -- status helpers --------------------------------------------------------
    @staticmethod
    def effective_status(exam, now=None):
        """Stored status + schedule -> displayed status.

        draft / closed / archived are stored directly. A published exam is
        'scheduled' before its start time, 'closed' after its end time,
        'active' while a defined time window is running, and 'published'
        when it is open with no closing date.
        """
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

    @staticmethod
    def can_manage(actor, exam):
        if actor["role"] == "admin":
            return True
        return actor["role"] == "instructor" and (exam["creator_id"] == actor["id"] or bool(actor.get("full_access")))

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

    # -- queries -------------------------------------------------------------------
    def list(self, actor, search="", status="All", creator_id=None):
        require_role(actor, "admin", "instructor")
        sql = ("SELECT e.*, u.full_name AS creator_name, "
               "(SELECT COUNT(*) FROM exam_questions q WHERE q.exam_id = e.id) AS question_count, "
               "(SELECT IFNULL(SUM(q.marks),0) FROM exam_questions q WHERE q.exam_id = e.id) AS question_marks, "
               "(SELECT COUNT(*) FROM exam_attempts a WHERE a.exam_id = e.id) AS attempt_count, "
               "(SELECT COUNT(*) FROM exam_attempts a WHERE a.exam_id = e.id AND a.status='in_progress') "
               "AS in_progress_count, "
               "(SELECT COUNT(*) FROM results r WHERE r.exam_id = e.id) AS submission_count, "
               "(SELECT AVG(r.percentage) FROM results r WHERE r.exam_id = e.id) AS avg_pct "
               "FROM exams e JOIN users u ON u.id = e.creator_id WHERE 1=1")
        params = []
        if actor["role"] == "instructor" and not actor.get("full_access"):
            sql += " AND e.creator_id = ?"
            params.append(actor["id"])
        if creator_id:
            sql += " AND e.creator_id = ?"
            params.append(creator_id)
        if search:
            sql += " AND (e.title LIKE ? OR e.course_name LIKE ? OR e.course_code LIKE ? OR u.full_name LIKE ?)"
            params += ["%" + search + "%"] * 4
        sql += " ORDER BY e.id DESC"
        rows = self.db.query(sql, params)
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
        return exam

    def questions(self, actor, exam_id):
        self._load(actor, exam_id)
        return self.db.query(
            "SELECT q.*, eq.marks AS link_marks, eq.position FROM exam_questions eq "
            "JOIN questions q ON q.id = eq.question_id WHERE eq.exam_id = ? ORDER BY eq.position, eq.id",
            (exam_id,))

    def assignments(self, actor, exam_id):
        self._load(actor, exam_id)
        return [r["student_id"] for r in self.db.query(
            "SELECT student_id FROM exam_assignments WHERE exam_id=?", (exam_id,))]

    # -- validation ------------------------------------------------------------------
    def validate(self, data):
        out = {}
        out["title"] = clean(data.get("title"), 120)
        if len(out["title"]) < 3:
            raise ValidationError("Examination title must contain at least 3 characters.")
        out["course_name"] = clean(data.get("course_name"), 120)
        out["course_code"] = clean(data.get("course_code"), 20).upper()
        if not out["course_name"]:
            raise ValidationError("Course name is required.")
        if not out["course_code"]:
            raise ValidationError("Course code is required.")
        out["description"] = clean(data.get("description"), 2000)
        out["instructions"] = clean(data.get("instructions"), 4000)
        out["category"] = clean(data.get("category")) or "Quiz"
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
            out[flag] = 1 if data.get(flag) in (True, 1, "1", "true", "True") else 0
        return out

    def publish_problems(self, exam_id, exam=None):
        exam = exam or self.db.one("SELECT * FROM exams WHERE id=?", (exam_id,))
        problems = []
        if not exam:
            return ["Examination not found."]
        count = self.db.scalar("SELECT COUNT(*) FROM exam_questions WHERE exam_id=?", (exam_id,), 0)
        if count == 0:
            problems.append("Add at least one valid question.")
        if not exam["course_name"] or not exam["course_code"]:
            problems.append("Course name and code are required.")
        end = parse_ts(exam.get("end_at"))
        if end and end <= now_dt():
            problems.append("The end date/time is in the past.")
        if not exam["assign_all"] and not self.db.scalar(
                "SELECT COUNT(*) FROM exam_assignments WHERE exam_id=?", (exam_id,), 0):
            problems.append("Assign at least one student or make it available to all students.")
        return problems

    # -- mutations ----------------------------------------------------------------------
    def save(self, actor, exam_id, data, question_links, assign_all, student_ids):
        """Create (exam_id=None) or update an examination with its questions and assignments.

        question_links: list of (question_id, marks) in display order.
        """
        require_role(actor, "admin", "instructor")
        clean_data = self.validate(dict(data, assign_all=assign_all))
        links = []
        seen = set()
        for qid, marks in question_links:
            if qid in seen:
                continue
            seen.add(qid)
            if not self.db.one("SELECT id FROM questions WHERE id=?", (qid,)):
                raise ValidationError("Question #%s no longer exists." % qid)
            links.append((qid, to_float(marks, "Question marks", 0, 1000, lo_exclusive=True)))
        student_ids = sorted({int(s) for s in student_ids}) if not assign_all else []
        for sid in student_ids:
            if not self.db.one("SELECT id FROM users WHERE id=? AND role='student'", (sid,)):
                raise ValidationError("Assigned student #%s not found." % sid)
        with self.db.transaction():
            if exam_id is None:
                fields = list(self.FIELDS)
                exam_id = self.db.insert(
                    "INSERT INTO exams (%s, creator_id, status, created_at) VALUES (%s, ?, 'draft', ?)"
                    % (", ".join(fields), ", ".join("?" * len(fields))),
                    [clean_data[f] for f in fields] + [actor["id"], now_str()])
                self._replace_questions(exam_id, links)
                self.logs.log(actor, "EXAM_CREATED", "exam", exam_id, clean_data["title"])
            else:
                exam = self._load(actor, exam_id)
                if exam["status"] == "archived":
                    raise ValidationError("Archived examinations cannot be edited.")
                attempts = self.attempt_count(exam_id)
                if attempts:
                    for key in self.LOCKED_AFTER_ATTEMPTS:
                        if float(clean_data[key]) != float(exam[key]):
                            raise ValidationError(
                                "Students have already attempted this examination, so total marks, passing "
                                "percentage and randomization cannot change.")
                    current = [(q["question_id"], float(q["marks"])) for q in self.db.query(
                        "SELECT question_id, marks FROM exam_questions WHERE exam_id=? ORDER BY position, id",
                        (exam_id,))]
                    if current != [(q, float(m)) for q, m in links]:
                        raise ValidationError("Questions cannot be changed after students have started attempts.")
                fields = list(self.FIELDS)
                self.db.execute("UPDATE exams SET %s, updated_at=? WHERE id=?" % ", ".join(f + "=?" for f in fields),
                                [clean_data[f] for f in fields] + [now_str(), exam_id])
                if not attempts:
                    self._replace_questions(exam_id, links)
                self.logs.log(actor, "EXAM_UPDATED", "exam", exam_id, clean_data["title"])
            self.db.execute("DELETE FROM exam_assignments WHERE exam_id=?", (exam_id,))
            for sid in student_ids:
                self.db.execute("INSERT INTO exam_assignments (exam_id, student_id) VALUES (?,?)", (exam_id, sid))
        return exam_id

    def _replace_questions(self, exam_id, links):
        self.db.execute("DELETE FROM exam_questions WHERE exam_id=?", (exam_id,))
        for pos, (qid, marks) in enumerate(links):
            self.db.execute("INSERT INTO exam_questions (exam_id, question_id, position, marks) VALUES (?,?,?,?)",
                            (exam_id, qid, pos, marks))

    def _audience(self, exam):
        if exam["assign_all"]:
            return [r["id"] for r in self.db.query("SELECT id FROM users WHERE role='student' AND is_active=1")]
        return [r["student_id"] for r in self.db.query(
            "SELECT student_id FROM exam_assignments WHERE exam_id=?", (exam["id"],))]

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
            self.logs.log(actor, "EXAM_SCHEDULED" if schedule else "EXAM_PUBLISHED", "exam", exam_id, exam["title"])
            when = (" It opens on %s." % fmt_ts(exam["start_at"])) if start and start > now_dt() else ""
            for sid in self._audience(exam):
                self.notify.push(sid, "New examination: %s" % exam["title"],
                                 "%s %s is now listed in Available Examinations.%s"
                                 % (exam["course_code"], exam["course_name"], when), "info")

    def open_now(self, actor, exam_id):
        exam = self._load(actor, exam_id)
        end = parse_ts(exam["end_at"])
        if end and end <= now_dt():
            raise ValidationError("The end date/time has passed. Edit the examination to extend it first.")
        if exam["status"] == "draft":
            self.publish(actor, exam_id)
        problems = self.publish_problems(exam_id)
        if problems:
            raise ValidationError("The examination cannot be opened:\n- " + "\n- ".join(problems))
        start = parse_ts(exam["start_at"])
        new_start = now_str() if start and start > now_dt() else exam["start_at"]
        with self.db.transaction():
            self.db.execute("UPDATE exams SET status='published', start_at=?, updated_at=? WHERE id=?",
                            (new_start, now_str(), exam_id))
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
        with self.db.transaction():
            fields = list(self.FIELDS)
            values = [exam[f] for f in fields]
            values[0] = (exam["title"] + " (Copy)")[:120]
            values[fields.index("start_at")] = None
            values[fields.index("end_at")] = None
            new_id = self.db.insert(
                "INSERT INTO exams (%s, creator_id, status, created_at) VALUES (%s, ?, 'draft', ?)"
                % (", ".join(fields), ", ".join("?" * len(fields))), values + [actor["id"], now_str()])
            self.db.execute("INSERT INTO exam_questions (exam_id, question_id, position, marks) "
                            "SELECT ?, question_id, position, marks FROM exam_questions WHERE exam_id=?",
                            (new_id, exam_id))
            self.db.execute("INSERT INTO exam_assignments (exam_id, student_id) "
                            "SELECT ?, student_id FROM exam_assignments WHERE exam_id=?", (new_id, exam_id))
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

    def statistics(self, actor, exam_id):
        exam = self.get(actor, exam_id)
        agg = self.db.one(
            "SELECT COUNT(*) AS submissions, AVG(percentage) AS avg_pct, MAX(percentage) AS max_pct, "
            "MIN(percentage) AS min_pct, SUM(passed) AS passed, AVG(final_score) AS avg_score "
            "FROM results WHERE exam_id=?", (exam_id,))
        att = self.db.one(
            "SELECT COUNT(*) AS attempts, SUM(status='in_progress') AS running, AVG(focus_loss_count) AS avg_focus, "
            "SUM(focus_loss_count) AS total_focus FROM exam_attempts WHERE exam_id=?", (exam_id,))
        per_question = []
        for row in self.db.query(
                "SELECT ans.position, ans.question_snapshot, ans.question_id, COUNT(*) AS answered, "
                "SUM(ans.is_correct) AS correct FROM exam_answers ans JOIN exam_attempts a ON a.id = ans.attempt_id "
                "WHERE a.exam_id=? AND a.status<>'in_progress' GROUP BY ans.question_id ORDER BY MIN(ans.position)",
                (exam_id,)):
            snap = json.loads(row["question_snapshot"])
            rate = (row["correct"] or 0) * 100.0 / row["answered"] if row["answered"] else 0
            per_question.append({"id": row["question_id"], "question": snap.get("text", ""),
                                 "topic": snap.get("topic", ""), "answered": row["answered"],
                                 "correct": row["correct"] or 0, "rate": round(rate, 1)})
        grades = {g: 0 for g in "ABCF"}
        for r in self.db.query("SELECT letter_grade FROM results WHERE exam_id=?", (exam_id,)):
            grades[r["letter_grade"]] = grades.get(r["letter_grade"], 0) + 1
        subs = agg["submissions"] or 0
        return {"exam": exam, "submissions": subs, "avg_pct": agg["avg_pct"], "max_pct": agg["max_pct"],
                "min_pct": agg["min_pct"], "avg_score": agg["avg_score"],
                "pass_rate": (agg["passed"] or 0) * 100.0 / subs if subs else None,
                "attempts": att["attempts"] or 0, "running": att["running"] or 0,
                "avg_focus": att["avg_focus"], "total_focus": att["total_focus"] or 0,
                "per_question": per_question, "grades": grades}

    # -- student-facing ----------------------------------------------------------------
    def student_block_reason(self, exam, student):
        """Return None when the student may start the exam, otherwise a readable reason."""
        if not student.get("is_active", 1):
            return "Your account is deactivated."
        if exam["status"] != "published":
            return "This examination is not open."
        if not exam["assign_all"] and not self.db.one(
                "SELECT 1 FROM exam_assignments WHERE exam_id=? AND student_id=?", (exam["id"], student["id"])):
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
        return None

    def available_for_student(self, student):
        require_role(student, "student")
        rows = self.db.query(
            "SELECT e.*, u.full_name AS creator_name, i.title AS creator_title, "
            "(SELECT COUNT(*) FROM exam_questions q WHERE q.exam_id = e.id) AS question_count "
            "FROM exams e JOIN users u ON u.id = e.creator_id LEFT JOIN instructors i ON i.user_id = u.id "
            "WHERE e.status = 'published' AND (e.assign_all = 1 OR EXISTS (SELECT 1 FROM exam_assignments x "
            "WHERE x.exam_id = e.id AND x.student_id = ?)) ORDER BY COALESCE(e.end_at, '9999'), e.id DESC",
            (student["id"],))
        safe = []
        for e in rows:
            status = self.effective_status(e)
            running = self.db.one("SELECT id FROM exam_attempts WHERE exam_id=? AND student_id=? AND "
                                  "status='in_progress'", (e["id"], student["id"]))
            if status == "closed" and not running:
                continue
            used = self.db.scalar("SELECT COUNT(*) FROM exam_attempts WHERE exam_id=? AND student_id=?",
                                  (e["id"], student["id"]), 0)
            reason = None if running else self.student_block_reason(e, student)
            # Only fields a student may see - no answer keys, no hidden settings.
            safe.append({
                "id": e["id"], "title": e["title"], "course_name": e["course_name"], "course_code": e["course_code"],
                "description": e["description"], "instructions": e["instructions"], "category": e["category"],
                "duration_minutes": e["duration_minutes"], "total_marks": e["total_marks"],
                "pass_percentage": e["pass_percentage"], "max_attempts": e["max_attempts"],
                "start_at": e["start_at"], "end_at": e["end_at"], "question_count": e["question_count"],
                "creator_name": ("%s %s" % (e["creator_title"] or "", e["creator_name"])).strip(),
                "focus_monitoring": e["focus_monitoring"], "auto_submit": e["auto_submit"],
                "eff_status": status, "attempts_used": used, "running_attempt": running["id"] if running else None,
                "can_start": reason is None, "reason": reason})
        return safe


class AttemptService:
    """Starting, answering, timing and submitting examination attempts."""
    CLOCK_TOLERANCE = 5  # seconds

    def __init__(self, db, logs, notify, exams):
        self.db = db
        self.logs = logs
        self.notify = notify
        self.exams = exams
        self.rng = random.SystemRandom()

    # -- time ---------------------------------------------------------------------
    @staticmethod
    def effective_now(attempt):
        """Never earlier than the last recorded heartbeat (clock cannot run backwards)."""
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

    # -- lifecycle ----------------------------------------------------------------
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
            links = self.db.query(
                "SELECT q.*, eq.marks AS link_marks FROM exam_questions eq JOIN questions q ON q.id = eq.question_id "
                "WHERE eq.exam_id=? ORDER BY eq.position, eq.id", (exam_id,))
            if exam["randomize_questions"]:
                self.rng.shuffle(links)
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
                "INSERT INTO exam_attempts (exam_id, student_id, attempt_number, status, started_at, deadline_at, "
                "last_heartbeat, question_order) VALUES (?,?,?,?,?,?,?,?)",
                (exam_id, student["id"], number, "in_progress", to_str(started), to_str(deadline), to_str(started),
                 json.dumps([q["id"] for q in links])))
            for pos, q in enumerate(links):
                order = list("ABCD")
                if exam["randomize_options"]:
                    self.rng.shuffle(order)
                snapshot = {"text": q["question_text"], "type": q["question_type"], "topic": q["topic"],
                            "options": {"A": q["option_a"], "B": q["option_b"], "C": q["option_c"],
                                        "D": q["option_d"]},
                            "correct": q["correct_option"], "explanation": q["explanation"]}
                self.db.insert(
                    "INSERT INTO exam_answers (attempt_id, question_id, position, option_order, question_snapshot, "
                    "max_marks) VALUES (?,?,?,?,?,?)",
                    (attempt_id, q["id"], pos, "".join(order), json.dumps(snapshot), q["link_marks"]))
            self.logs.log(student, "EXAM_STARTED", "attempt", attempt_id,
                          "exam #%s attempt %d" % (exam_id, number))
        return attempt_id

    def view(self, student, attempt_id):
        """Data for the exam screen. Correct answers are NEVER included."""
        attempt = self._own(student, attempt_id)
        exam = self.db.one("SELECT * FROM exams WHERE id=?", (attempt["exam_id"],))
        items = []
        for ans in self.db.query("SELECT * FROM exam_answers WHERE attempt_id=? ORDER BY position", (attempt_id,)):
            snap = json.loads(ans["question_snapshot"])
            options = [(chr(65 + slot), snap["options"][orig], orig) for slot, orig in enumerate(ans["option_order"])]
            items.append({"position": ans["position"], "text": snap["text"], "topic": snap.get("topic", ""),
                          "options": options, "selected": ans["selected_option"], "flagged": bool(ans["flagged"]),
                          "marks": ans["max_marks"]})
        return {"attempt_id": attempt_id, "exam_id": exam["id"], "title": exam["title"],
                "course_name": exam["course_name"], "course_code": exam["course_code"],
                "student_name": student["full_name"], "attempt_number": attempt["attempt_number"],
                "status": attempt["status"], "deadline": parse_ts(attempt["deadline_at"]),
                "started": parse_ts(attempt["started_at"]), "duration": exam["duration_minutes"],
                "last_heartbeat": self.effective_now(attempt), "remaining": self.remaining_seconds(attempt),
                "current_index": attempt["current_index"], "focus_loss_count": attempt["focus_loss_count"],
                "focus_monitoring": bool(exam["focus_monitoring"]), "auto_submit": bool(exam["auto_submit"]),
                "total_marks": exam["total_marks"], "items": items}

    def save_answer(self, student, attempt_id, position, option):
        if option not in (None, "A", "B", "C", "D"):
            raise ValidationError("Invalid answer option.")
        with self.db.transaction():
            attempt = self._own(student, attempt_id)
            self._ensure_open(attempt)
            cur = self.db.execute("UPDATE exam_answers SET selected_option=?, answered_at=? WHERE attempt_id=? "
                                  "AND position=?", (option, now_str() if option else None, attempt_id, position))
            if cur.rowcount != 1:
                raise QMSError("Question not found in this attempt.")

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
        """Persist a heartbeat; detect the system clock moving backwards.

        `elapsed` is the monotonic time (seconds) since the previous heartbeat
        as measured by the exam window - it keeps time flowing correctly even
        if the wall clock is changed while the exam is open.
        Returns (remaining_seconds, effective_now).
        """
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
        attempt = self._own(student, attempt_id)
        if attempt["status"] != "in_progress":
            return attempt["focus_loss_count"]
        with self.db.transaction():
            self.add_event(attempt_id, event_type, details)
            if event_type == "focus_lost":
                self.db.execute("UPDATE exam_attempts SET focus_loss_count = focus_loss_count + 1 WHERE id=?",
                                (attempt_id,))
                self.logs.log(student, "FOCUS_LOST", "attempt", attempt_id, details)
        return self.db.scalar("SELECT focus_loss_count FROM exam_attempts WHERE id=?", (attempt_id,), 0)

    def focus_events(self, actor, attempt_id):
        require_role(actor, "admin", "instructor")
        attempt = self.db.one("SELECT a.*, e.creator_id FROM exam_attempts a JOIN exams e ON e.id=a.exam_id "
                              "WHERE a.id=?", (attempt_id,))
        if not attempt or not self.exams.can_manage(actor, attempt):
            raise PermissionDenied("You cannot view this attempt.")
        return self.db.query("SELECT * FROM exam_focus_events WHERE attempt_id=? ORDER BY id", (attempt_id,))

    def submit(self, actor, attempt_id, auto=False, reason=""):
        """Grade and finalise an attempt exactly once (duplicate submissions are rejected)."""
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
            raw_max = raw_earned = 0.0
            correct = 0
            for ans in answers:
                snap = json.loads(ans["question_snapshot"])
                ok = ans["selected_option"] is not None and ans["selected_option"] == snap["correct"]
                marks = float(ans["max_marks"]) if ok else 0.0
                raw_max += float(ans["max_marks"])
                raw_earned += marks
                correct += 1 if ok else 0
                self.db.execute("UPDATE exam_answers SET is_correct=?, auto_marks=?, awarded_marks=? WHERE id=?",
                                (1 if ok else 0, marks, marks, ans["id"]))
            total = float(exam["total_marks"])
            score = round(raw_earned / raw_max * total, 2) if raw_max else 0.0
            pct = round(score / total * 100.0, 2) if total else 0.0
            grade = letter_grade(pct)
            effective = self.effective_now(attempt)
            deadline = parse_ts(attempt["deadline_at"])
            submitted = min(effective, deadline) if auto else effective
            self.db.execute("UPDATE exam_attempts SET status=?, submitted_at=?, last_heartbeat=? WHERE id=?",
                            ("auto_submitted" if auto else "submitted", to_str(submitted), to_str(effective),
                             attempt_id))
            result_id = self.db.insert(
                "INSERT INTO results (attempt_id, exam_id, student_id, correct_count, question_count, auto_score, "
                "auto_letter_grade, final_score, total_marks, percentage, letter_grade, passed, grading_status, "
                "released, submitted_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (attempt_id, exam["id"], attempt["student_id"], correct, len(answers), score, grade, score, total,
                 pct, grade, 1 if pct >= exam["pass_percentage"] else 0, "auto", 1 if exam["show_results"] else 0,
                 to_str(submitted), now_str()))
            student = self.db.one("SELECT id, username, role, full_name FROM users WHERE id=?",
                                  (attempt["student_id"],))
            self.logs.log(student, "EXAM_AUTO_SUBMITTED" if auto else "EXAM_SUBMITTED", "attempt", attempt_id,
                          "exam #%s score %s/%s %s" % (exam["id"], fmt_num(score), fmt_num(total),
                                                       reason or ""))
            self.notify.push(attempt["student_id"], "Submission received",
                             "%s was %s." % (exam["title"], "automatically submitted" if auto else "submitted"),
                             "success")
            self.notify.push(exam["creator_id"], "New submission",
                             "%s submitted %s." % (student["full_name"], exam["title"]), "info")
        return result_id

    def finalize_expired(self, student_id=None):
        """Auto-submit attempts whose time ran out (e.g. the app was closed)."""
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
        return self.db.one("SELECT a.*, e.title, e.course_code FROM exam_attempts a JOIN exams e ON e.id=a.exam_id "
                           "WHERE a.student_id=? AND a.status='in_progress' ORDER BY a.id DESC LIMIT 1",
                           (student["id"],))

    def list_for_student(self, student):
        require_role(student, "student")
        rows = self.db.query(
            "SELECT a.*, e.title, e.course_name, e.course_code, e.total_marks AS exam_total, r.id AS result_id, "
            "r.final_score, r.percentage, r.letter_grade, r.released, r.passed FROM exam_attempts a "
            "JOIN exams e ON e.id = a.exam_id LEFT JOIN results r ON r.attempt_id = a.id "
            "WHERE a.student_id=? ORDER BY a.id DESC", (student["id"],))
        for r in rows:
            if not r["released"]:
                r["final_score"] = r["percentage"] = r["letter_grade"] = r["passed"] = None
        return rows


class GradingService:
    """Results, manual grading with a complete audit trail, and leaderboards."""

    def __init__(self, db, logs, notify, settings, exams):
        self.db = db
        self.logs = logs
        self.notify = notify
        self.settings = settings
        self.exams = exams

    RESULT_SQL = (
        "SELECT r.*, e.title AS exam_title, e.course_name, e.course_code, e.creator_id, e.pass_percentage, "
        "e.allow_review, e.show_results, u.full_name AS student_name, u.username AS student_username, "
        "u.student_number, a.attempt_number, a.started_at, a.focus_loss_count, a.clock_anomalies, "
        "a.status AS attempt_status, g.full_name AS grader_name FROM results r "
        "JOIN exams e ON e.id = r.exam_id JOIN users u ON u.id = r.student_id "
        "JOIN exam_attempts a ON a.id = r.attempt_id LEFT JOIN users g ON g.id = r.graded_by ")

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
            if not self.exams.can_manage(actor, r):
                raise PermissionDenied("You can only grade submissions for your own examinations.")
        else:
            raise PermissionDenied("You do not have permission to view this result.")
        return r

    def detail(self, actor, result_id):
        """Return (result, answers). Students only get answers when review is allowed."""
        r = self._load(actor, result_id, manage=False)
        staff = actor["role"] in ("admin", "instructor")
        answers = None
        if staff or r["allow_review"]:
            answers = []
            for ans in self.db.query("SELECT * FROM exam_answers WHERE attempt_id=? ORDER BY position",
                                     (r["attempt_id"],)):
                snap = json.loads(ans["question_snapshot"])
                answers.append({"id": ans["id"], "position": ans["position"], "text": snap["text"],
                                "topic": snap.get("topic", ""), "options": snap["options"],
                                "order": ans["option_order"], "selected": ans["selected_option"],
                                "correct": snap["correct"], "explanation": snap.get("explanation", ""),
                                "is_correct": ans["is_correct"], "max_marks": ans["max_marks"],
                                "auto_marks": ans["auto_marks"], "awarded_marks": ans["awarded_marks"],
                                "flagged": ans["flagged"]})
        if not staff:
            r = dict(r)
            r.pop("clock_anomalies", None)
        return r, answers

    @staticmethod
    def _reason(reason):
        reason = clean(reason, 500)
        if len(reason) < 3:
            raise ValidationError("Please enter a reason/comment for this grade change (at least 3 characters).")
        return reason

    def _apply(self, actor, r, new_score, kind, reason, status="adjusted"):
        total = float(r["total_marks"])
        new_score = round(float(new_score), 2)
        if new_score < 0:
            raise ValidationError("The score cannot be below zero.")
        if new_score > total:
            raise ValidationError("The score cannot exceed the total marks (%s)." % fmt_num(total))
        pct = round(new_score / total * 100.0, 2)
        grade = letter_grade(pct)
        passed = 1 if pct >= float(r["pass_percentage"]) else 0
        self.db.insert("INSERT INTO grade_adjustments (result_id, instructor_id, adjustment_type, previous_score, "
                       "new_score, previous_grade, new_grade, reason, adjusted_at) VALUES (?,?,?,?,?,?,?,?,?)",
                       (r["id"], actor["id"], kind, r["final_score"], new_score, r["letter_grade"], grade, reason,
                        now_str()))
        self.db.execute("UPDATE results SET final_score=?, percentage=?, letter_grade=?, passed=?, grading_status=?, "
                        "graded_by=?, graded_at=? WHERE id=?",
                        (new_score, pct, grade, passed, status, actor["id"], now_str(), r["id"]))
        self.logs.log(actor, "GRADE_ADJUSTED", "result", r["id"], "%s: %s -> %s (%s -> %s). %s" % (
            kind, fmt_num(r["final_score"]), fmt_num(new_score), r["letter_grade"], grade, reason))
        if r["released"]:
            self.notify.push(r["student_id"], "Grade updated", "Your grade for %s was updated to %s (%s)."
                             % (r["exam_title"], fmt_num(new_score), grade), "info")
        return new_score

    def adjust_question_marks(self, actor, result_id, marks, reason):
        """marks: {answer_id: awarded marks}. Partial marks are allowed."""
        require_role(actor, "admin", "instructor")
        reason = self._reason(reason)
        with self.db.transaction():
            r = self._load(actor, result_id)
            answers = {a["id"]: a for a in self.db.query("SELECT * FROM exam_answers WHERE attempt_id=?",
                                                          (r["attempt_id"],))}
            changed = False
            new_values = {}
            for aid, value in marks.items():
                if aid not in answers:
                    raise ValidationError("Answer does not belong to this submission.")
                q = answers[aid]
                val = to_float(value, "Marks for question %d" % (q["position"] + 1), 0, float(q["max_marks"]))
                new_values[aid] = val
                if abs(val - float(q["awarded_marks"] or 0)) > 1e-9:
                    changed = True
            if not changed:
                raise ValidationError("No question marks were changed.")
            for aid, val in new_values.items():
                self.db.execute("UPDATE exam_answers SET awarded_marks=? WHERE id=?", (val, aid))
            raw_max = sum(float(a["max_marks"]) for a in answers.values())
            raw = sum(new_values.get(aid, float(a["awarded_marks"] or 0)) for aid, a in answers.items())
            new_score = raw / raw_max * float(r["total_marks"]) if raw_max else 0
            return self._apply(actor, r, new_score, "question_marks", reason)

    def set_score(self, actor, result_id, new_score, reason):
        require_role(actor, "admin", "instructor")
        reason = self._reason(reason)
        with self.db.transaction():
            r = self._load(actor, result_id)
            value = to_float(new_score, "New score", 0, float(r["total_marks"]))
            if abs(value - float(r["final_score"])) < 1e-9:
                raise ValidationError("The new score is the same as the current score.")
            return self._apply(actor, r, value, "manual_score", reason)

    def restore_original(self, actor, result_id, reason):
        require_role(actor, "admin", "instructor")
        reason = self._reason(reason)
        with self.db.transaction():
            r = self._load(actor, result_id)
            if r["grading_status"] != "adjusted" and abs(float(r["final_score"]) - float(r["auto_score"])) < 1e-9:
                raise ValidationError("This result already shows the original automatic score.")
            self.db.execute("UPDATE exam_answers SET awarded_marks = auto_marks WHERE attempt_id=?", (r["attempt_id"],))
            return self._apply(actor, r, r["auto_score"], "restore_original", reason, status="reviewed")

    def mark_reviewed(self, actor, result_id):
        require_role(actor, "admin", "instructor")
        r = self._load(actor, result_id)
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
            self.logs.log(actor, "FEEDBACK_SAVED", "result", result_id,
                          "released=%s" % ("yes" if released else "no"))
            if released and (not r["released"] or feedback != r["feedback"]):
                self.notify.push(r["student_id"], "Result & feedback available",
                                 "Your instructor released feedback for %s." % r["exam_title"], "success")

    def set_released(self, actor, result_id, released):
        r = self._load(actor, result_id)
        self.save_feedback(actor, result_id, r["feedback"], released)

    def history(self, actor, result_id=None, exam_id=None):
        require_role(actor, "admin", "instructor")
        sql = ("SELECT g.*, r.exam_id, r.student_id, r.total_marks, e.title AS exam_title, e.creator_id, "
               "s.full_name AS student_name, IFNULL(i.full_name, 'Deleted user') AS instructor_name "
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
        sql += " ORDER BY g.id DESC"
        return self.db.query(sql, params)

    def list_results(self, actor, exam_id=None, search="", status="All", student_id=None):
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
        sql += " ORDER BY r.submitted_at DESC, r.id DESC"
        rows = self.db.query(sql, params)
        if role == "student":
            for r in rows:
                r.pop("clock_anomalies", None)
                if not r["released"]:
                    for key in ("final_score", "percentage", "letter_grade", "passed", "auto_score", "correct_count"):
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
            sql += " AND r.released=1"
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
                rows.append({"student_id": a["student_id"], "name": a["name"],
                             "exam": "%d examination(s)" % len(a["pcts"]), "score": round(a["score"], 2),
                             "total": round(a["total"], 2), "percentage": pct, "grade": letter_grade(pct),
                             "submitted_at": a["last"], "exams": len(a["pcts"])})
        # Consistent tie handling: equal percentage AND score share a rank (1, 1, 3 ...);
        # display order inside a tie: earlier submission first, then name.
        rows.sort(key=lambda x: (-x["percentage"], -x["score"], x["submitted_at"] or "", x["name"].lower()))
        prev = None
        for i, row in enumerate(rows):
            key = (row["percentage"], row["score"])
            row["rank"] = rows[i - 1]["rank"] if prev == key else i + 1
            prev = key
            row["is_me"] = actor["role"] == "student" and row["student_id"] == actor["id"]
            if actor["role"] == "student" and not row["is_me"] and mode == "initials":
                row["name"] = initials(row["name"]) + "."
            if row["is_me"]:
                row["name"] += "  (You)"
        return rows

    @staticmethod
    def _ts(r):
        dt = parse_ts(r["submitted_at"])
        return dt.timestamp() if dt else 0


class StatsService:
    def __init__(self, db, exams, attempts, grading):
        self.db = db
        self.exams = exams
        self.attempts = attempts
        self.grading = grading

    def admin(self, actor):
        require_role(actor, "admin")
        exams = self.exams.list(actor)
        return {"students": self.db.scalar("SELECT COUNT(*) FROM users WHERE role='student'", default=0),
                "instructors": self.db.scalar("SELECT COUNT(*) FROM users WHERE role='instructor'", default=0),
                "exams": len(exams),
                "active": sum(1 for e in exams if e["eff_status"] in ("published", "active")),
                "completed": sum(1 for e in exams if e["eff_status"] in ("closed", "archived")),
                "attempts": self.db.scalar("SELECT COUNT(*) FROM exam_attempts", default=0),
                "avg": self.db.scalar("SELECT AVG(percentage) FROM results", default=0)}

    def instructor(self, actor):
        require_role(actor, "instructor", "admin")
        exams = self.exams.list(actor)
        ids = [e["id"] for e in exams]
        subs = sum(e["submission_count"] for e in exams)
        avg = None
        if ids:
            avg = self.db.scalar("SELECT AVG(percentage) FROM results WHERE exam_id IN (%s)"
                                 % ",".join("?" * len(ids)), ids)
        pending = len(self.grading.list_results(actor, status="Pending review"))
        return {"exams": len(exams), "drafts": sum(1 for e in exams if e["status"] == "draft"),
                "published": sum(1 for e in exams if e["status"] == "published"),
                "active": sum(1 for e in exams if e["eff_status"] in ("published", "active")),
                "completed": sum(1 for e in exams if e["eff_status"] in ("closed", "archived")),
                "submissions": subs, "avg": avg or 0, "pending": pending}

    def student(self, actor):
        require_role(actor, "student")
        available = self.exams.available_for_student(actor)
        results = self.grading.list_results(actor)
        released = [r for r in results if r["released"]]
        completed_exams = {r["exam_id"] for r in results}
        latest = released[0] if released else None
        return {"available": sum(1 for e in available if e["can_start"] or e["running_attempt"]),
                "completed": len(completed_exams),
                "pending": sum(1 for e in available if e["can_start"] and e["attempts_used"] == 0),
                "avg": (sum(r["percentage"] for r in released) / len(released)) if released else 0,
                "latest": latest}

    def grade_distribution(self, actor):
        rows = self.grading.list_results(actor)
        dist = {g: 0 for g in "ABCF"}
        for r in rows:
            if r.get("letter_grade") in dist:
                dist[r["letter_grade"]] += 1
        return dist


class ReportService:
    """Real CSV/TXT exports written to the exports/ folder."""

    def __init__(self, svc):
        self.svc = svc

    @staticmethod
    def _path(name, ext):
        os.makedirs(EXPORT_DIR, exist_ok=True)
        return os.path.join(EXPORT_DIR, "%s_%s.%s" % (slugify(name), now_dt().strftime("%Y%m%d_%H%M%S"), ext))

    @staticmethod
    def _cell(value):
        """Prevent spreadsheet formula injection in exported CSV files."""
        text = "" if value is None else str(value)
        if text[:1] in ("=", "+", "@", "\t", "\r") or (text[:1] == "-" and not re.match(r"^-?\d+(\.\d+)?$", text)):
            return "'" + text
        return text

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

    RESULT_HEADER = ["Result ID", "Student", "Username", "Student No.", "Examination", "Course Code", "Course",
                     "Attempt", "Auto Score", "Final Score", "Total Marks", "Percentage", "Letter Grade", "Passed",
                     "Grading Status", "Released", "Focus Losses", "Submitted At"]

    def _result_rows(self, rows):
        for r in rows:
            yield [r["id"], r["student_name"], r["student_username"], r["student_number"], r["exam_title"],
                   r["course_code"], r["course_name"], r["attempt_number"], fmt_num(r["auto_score"], ""),
                   fmt_num(r["final_score"], ""), fmt_num(r["total_marks"]), fmt_num(r["percentage"], ""),
                   r["letter_grade"] or "", "" if r["passed"] is None else ("Yes" if r["passed"] else "No"),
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
        require_role(actor, "admin", "instructor")
        exams = self.svc.exams.list(actor)
        rows = []
        for e in exams:
            stats = self.svc.exams.statistics(actor, e["id"])
            rows.append([e["creator_name"], e["id"], e["title"], e["course_code"], STATUS_LABELS[e["eff_status"]],
                         e["question_count"], e["attempt_count"], stats["submissions"], fmt_num(stats["avg_pct"], ""),
                         fmt_num(stats["max_pct"], ""), fmt_num(stats["min_pct"], ""),
                         fmt_num(stats["pass_rate"], ""), stats["total_focus"]])
        if not rows:
            raise QMSError("There are no examinations to report on.")
        return self._csv(actor, "instructor_exam_statistics",
                         ["Instructor", "Exam ID", "Examination", "Course Code", "Status", "Questions", "Attempts",
                          "Submissions", "Average %", "Highest %", "Lowest %", "Pass Rate %", "Focus Losses"], rows)

    def adjustments(self, actor, exam_id=None):
        rows = self.svc.grading.history(actor, exam_id=exam_id)
        if not rows:
            raise QMSError("There are no grade adjustments to export.")
        return self._csv(actor, "grade_adjustments",
                         ["Adjustment ID", "Result ID", "Student", "Examination", "Type", "Previous Score",
                          "New Score", "Previous Grade", "New Grade", "Adjusted By", "Reason", "Adjusted At"],
                         ([g["id"], g["result_id"], g["student_name"], g["exam_title"], g["adjustment_type"],
                           fmt_num(g["previous_score"]), fmt_num(g["new_score"]), g["previous_grade"], g["new_grade"],
                           g["instructor_name"], g["reason"], g["adjusted_at"]] for g in rows))

    def activity_logs(self, actor, rows=None):
        rows = rows if rows is not None else self.svc.logs.list(actor, limit=100000)
        return self._csv(actor, "activity_logs", ["ID", "Time", "User", "Role", "Action", "Record Type", "Record ID",
                                                   "Details"],
                         ([r["id"], r["created_at"], r["username"], r["role"], r["action"], r["record_type"] or "",
                           r["record_id"] or "", r["details"]] for r in rows))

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
                  "Max attempts   : %d" % e["max_attempts"], "",
                  "Attempts       : %d (%d still running)" % (st["attempts"], st["running"]),
                  "Submissions    : %d" % st["submissions"],
                  "Average        : %s" % fmt_pct(st["avg_pct"]), "Highest        : %s" % fmt_pct(st["max_pct"]),
                  "Lowest         : %s" % fmt_pct(st["min_pct"]), "Pass rate      : %s" % fmt_pct(st["pass_rate"]),
                  "Focus losses   : %d" % st["total_focus"], "",
                  "Grade distribution: " + ", ".join("%s=%d" % (g, n) for g, n in st["grades"].items()), "",
                  "QUESTION PERFORMANCE", "-" * 72]
        for i, q in enumerate(st["per_question"], 1):
            lines.append("%2d. [%5s%% correct] %s" % (i, fmt_num(q["rate"]), q["question"][:58]))
        lines += ["", "RESULTS", "-" * 72]
        for r in self.svc.grading.list_results(actor, exam_id=exam_id):
            lines.append("%-28s attempt %d  %6s/%-6s %6s%%  %s  %s" % (
                r["student_name"][:28], r["attempt_number"], fmt_num(r["final_score"]), fmt_num(r["total_marks"]),
                fmt_num(r["percentage"]), r["letter_grade"], GRADING_LABELS[r["grading_status"]]))
        return self._txt(actor, "exam_summary_%s" % e["course_code"], lines)

    def student_result_txt(self, actor, result_id):
        r, answers = self.svc.grading.detail(actor, result_id)
        lines = self._banner("INDIVIDUAL STUDENT RESULT", actor)
        lines += ["Student        : %s (%s)" % (r["student_name"], r["student_number"] or r["student_username"]),
                  "Examination    : %s" % r["exam_title"], "Course         : %s - %s" % (r["course_code"], r["course_name"]),
                  "Attempt        : %d" % r["attempt_number"], "Submitted      : %s" % fmt_ts(r["submitted_at"]),
                  "Score          : %s / %s" % (fmt_num(r["final_score"]), fmt_num(r["total_marks"])),
                  "Percentage     : %s" % fmt_pct(r["percentage"]), "Letter grade   : %s" % r["letter_grade"],
                  "Outcome        : %s" % ("PASSED" if r["passed"] else "NOT PASSED"),
                  "Correct        : %d of %d questions" % (r["correct_count"], r["question_count"])]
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
                sel = a["selected"]
                lines.append("   Your answer : %s" % (("%s" % a["options"][sel]) if sel else "(not answered)"))
                lines.append("   Correct     : %s" % a["options"][a["correct"]])
                lines.append("   Marks       : %s / %s" % (fmt_num(a["awarded_marks"]), fmt_num(a["max_marks"])))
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
                      "Published/open : %d" % sum(1 for e in exams if e["eff_status"] in ("published", "active"))]
        lines += ["Results        : %d" % len(visible)]
        if visible:
            pcts = [r["percentage"] for r in visible]
            lines += ["Average        : %s" % fmt_pct(sum(pcts) / len(pcts)), "Highest        : %s" % fmt_pct(max(pcts)),
                      "Lowest         : %s" % fmt_pct(min(pcts)),
                      "Pass rate      : %s" % fmt_pct(100.0 * sum(1 for r in visible if r["passed"]) / len(visible))]
            dist = {g: 0 for g in "ABCF"}
            for r in visible:
                dist[r["letter_grade"]] = dist.get(r["letter_grade"], 0) + 1
            lines += ["", "GRADE DISTRIBUTION", "-" * 72]
            for g, n in dist.items():
                lines.append("  %s  %-40s %d" % (g, "#" * int(40 * n / len(visible)), n))
            lines += ["", "BY EXAMINATION", "-" * 72]
            by_exam = {}
            for r in visible:
                by_exam.setdefault(r["exam_title"], []).append(r["percentage"])
            for title, vals in sorted(by_exam.items()):
                lines.append("  %-46s n=%-4d avg %s" % (title[:46], len(vals), fmt_pct(sum(vals) / len(vals))))
        else:
            lines.append("No released results yet.")
        return self._txt(actor, "performance_report", lines)


class Services:
    """Container wiring all services to one database connection."""

    def __init__(self, db):
        self.db = db
        self.logs = ActivityLogService(db)
        self.notify = NotificationService(db)
        self.settings = SettingsService(db, self.logs)
        self.auth = AuthService(db, self.logs)
        self.users = UserService(db, self.logs, self.notify)
        self.questions = QuestionService(db, self.logs)
        self.exams = ExamService(db, self.logs, self.notify)
        self.attempts = AttemptService(db, self.logs, self.notify, self.exams)
        self.exams.attempts = self.attempts
        self.grading = GradingService(db, self.logs, self.notify, self.settings, self.exams)
        self.stats = StatsService(db, self.exams, self.attempts, self.grading)
        self.reports = ReportService(self)


# =============================================================================
# 4. UI TOOLKIT - theme, motion, widgets, dialogs, toasts
# =============================================================================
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
    return tk.Label(master, text=text, font=F(size, weight), fg=color or C["text"], bg=bg or bg_of(master), **kw)


class Button(tk.Canvas):
    """Rounded canvas button with animated hover glow and press effect."""

    def __init__(self, master, text, command=None, kind="primary", width=None, height=38, icon=None,
                 font=None, radius=10, padx=18):
        self.base_bg = bg_of(master)
        self.font = font or F(13, "bold")
        self.text = "%s  %s" % (icon, text) if icon else text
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
        self.text = "%s  %s" % (icon, text) if icon else text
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
        super().__init__(master, text=" %s " % text, font=F(11, "bold"), fg=color, bg=blend(bg, color, 0.18),
                         padx=6, pady=2, **kw)


class Field(tk.Frame):
    """Styled entry with focus glow."""

    def __init__(self, master, value="", show=None, width=28, font=None, on_change=None):
        super().__init__(master, bg=C["input"], highlightthickness=1, highlightbackground=C["border"])
        self.var = tk.StringVar(value=value)
        self.entry = tk.Entry(self, textvariable=self.var, show=show or "", bg=C["input"], fg=C["text"],
                              insertbackground=C["text"], relief="flat", font=font or F(13), width=width, bd=0,
                              highlightthickness=0, disabledbackground=C["bg2"], disabledforeground=C["muted"],
                              selectbackground=C["primary"], selectforeground="#FFFFFF")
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
        self.text.insert("1.0", value or "")
        self.text.configure(state=state)

    def set_enabled(self, enabled):
        self.text.configure(state="normal" if enabled else "disabled",
                            fg=C["text"] if enabled else C["muted"])


def combo(master, values, value=None, width=22, readonly=True, command=None):
    var = tk.StringVar(value=value if value is not None else (values[0] if values else ""))
    cb = ttk.Combobox(master, textvariable=var, values=list(values), width=width, style="QMS.TCombobox",
                      state="readonly" if readonly else "normal", font=F(13))
    cb.var = var
    if command:
        cb.bind("<<ComboboxSelected>>", lambda e: command())
    return cb


class Toggle(tk.Canvas):
    """Animated on/off switch bound to a BooleanVar."""

    def __init__(self, master, text="", value=False, command=None):
        self.base_bg = bg_of(master)
        self.text = text
        width = 48 + (Fonts.measure(F(13), text) + 12 if text else 0)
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
        round_rect(self, 2, 4, 46, 24, 10, fill=on, outline="")
        x = 14 + 20 * self._pos
        self.create_oval(x - 8, 6, x + 8, 22, fill="#FFFFFF" if self.enabled else C["muted"], outline="")
        if self.text:
            self.create_text(56, 14, text=self.text, anchor="w", font=F(13),
                             fill=C["text"] if self.enabled else C["muted"])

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
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vsb.pack(side="right", fill="y")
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
        self.on_open, self.on_select = on_open, on_select
        self.tree = ttk.Treeview(self, columns=[c[0] for c in self.columns], show="headings", height=height,
                                 style="QMS.Treeview", selectmode="browse")
        for key, heading, width, anchor, _fmt in self.columns:
            self.tree.heading(key, text=heading, anchor=anchor or "w", command=lambda k=key: self.sort(k))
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
        self.empty = tk.Label(self, text=empty, font=F(13), fg=C["muted"], bg=C["card"])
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
                values.append(fmt(v, row) if fmt else ("" if v is None else v))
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
        self.title, self.icon, self.suffix, self.decimals, self.sub = title, icon, suffix, decimals, sub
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
        o = self.offset - 2 * self.hover
        fill = blend(C["card"], self.accent, 0.04 + 0.04 * self.hover)
        round_rect(self, 2, 2 + o, w - 2, h - 4 + o, 16, fill=fill,
                   outline=blend(C["border"], self.accent, 0.25 + 0.6 * self.hover), width=1)
        round_rect(self, 18, h - 14 + o, 18 + (w - 36) * (self.shown / self.target if self.target else 1), h - 11 + o,
                   2, fill=blend(C["card"], self.accent, 0.8), outline="")
        cx, cy = w - 40, 38 + o
        self.create_oval(cx - 20, cy - 20, cx + 20, cy + 20, fill=blend(C["card"], self.accent, 0.2), outline="")
        self.create_text(cx, cy, text=self.icon, fill=self.accent, font=F(17, "bold"))
        self.create_text(18, 26 + o, text=self.title.upper(), anchor="w", fill=C["muted"], font=F(11, "bold"))
        if self.decimals:
            txt = ("%." + str(self.decimals) + "f") % self.shown
        else:
            txt = "{:,}".format(int(round(self.shown)))
        self.create_text(18, 60 + o, text=txt + self.suffix, anchor="w", fill=C["text"], font=F(28, "bold"))
        if self.sub:
            self.create_text(18, 88 + o, text=self.sub, anchor="w", fill=C["muted"], font=F(11))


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
            self.create_text(cx, bottom + 14, text="Grade %s" % key, fill=C["muted"], font=F(11, "bold"))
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
        title = title or {"success": "Success", "error": "Error", "warning": "Warning", "info": "Information"}[kind]
        frame = tk.Frame(self.window, bg=C["card"], highlightthickness=1, highlightbackground=accent)
        tk.Frame(frame, bg=accent, width=4).pack(side="left", fill="y")
        icon = tk.Canvas(frame, width=34, height=34, bg=C["card"], highlightthickness=0)
        icon.create_oval(3, 3, 31, 31, fill=blend(C["card"], accent, 0.25), outline="")
        icon.create_text(17, 17, text=self.ICONS.get(kind, "i"), fill=accent, font=F(14, "bold"))
        icon.pack(side="left", padx=(10, 6), pady=10, anchor="n")
        body = tk.Frame(frame, bg=C["card"])
        body.pack(side="left", fill="both", expand=True, padx=(0, 14), pady=8)
        tk.Label(body, text=title, font=F(13, "bold"), fg=C["text"], bg=C["card"], anchor="w").pack(fill="x")
        tk.Label(body, text=message, font=F(12), fg=C["muted"], bg=C["card"], anchor="w", justify="left",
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
        self.title("%s - %s" % (title, APP_NAME))
        self.configure(bg=C["bg2"])
        self.transient(self.owner)
        self.req_w, self.req_h = width, height
        self.result = None
        self._prev_grab = None
        self.toasts = ToastManager(self, getattr(self.owner, "prefs_getter", None))
        head = tk.Frame(self, bg=C["bg2"])
        head.pack(fill="x", padx=24, pady=(20, 4))
        tk.Label(head, text=title, font=F(19, "bold"), fg=C["text"], bg=C["bg2"], anchor="w").pack(fill="x")
        if subtitle:
            tk.Label(head, text=subtitle, font=F(12), fg=C["muted"], bg=C["bg2"], anchor="w", justify="left",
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

    def add_button(self, text, command, kind="secondary", side="right"):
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
    AlertIcon(row, kind).pack(side="left", anchor="n", padx=(0, 16))
    tk.Label(row, text=message, font=F(13), fg=C["text"], bg=C["bg2"], justify="left", anchor="w",
             wraplength=340).pack(side="left", fill="both", expand=True)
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
    tk.Label(dlg.body, text=label_text, font=F(12, "bold"), fg=C["muted"], bg=C["bg2"], anchor="w").pack(fill="x")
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
        tk.Label(dlg.body, text=text, font=F(12, "bold"), fg=C["muted"], bg=C["bg2"], anchor="w").pack(fill="x",
                                                                                                    pady=(6, 0))
        fields[key] = Field(dlg.body, show="•")
        fields[key].pack(fill="x", pady=(4, 0))
    info = tk.Label(dlg.body, text="At least 8 characters with letters and numbers.", font=F(11), fg=C["muted"],
                    bg=C["bg2"], anchor="w")
    info.pack(fill="x", pady=(8, 0))
    err = tk.Label(dlg.body, text="", font=F(12), fg=C["danger"], bg=C["bg2"], anchor="w", justify="left")
    err.pack(fill="x")

    def generate():
        pw = generate_password()
        for f in fields.values():
            f.set(pw)
            f.entry.configure(show="")
        info.configure(text="Generated password: %s  (share it securely with the user)" % pw, fg=C["cyan"])

    def ok_cmd():
        a, b = fields["p1"].get(), fields["p2"].get()
        if a != b:
            err.configure(text="The passwords do not match.")
            return
        try:
            validate_password(a)
        except ValidationError as e:
            err.configure(text=str(e))
            return
        dlg.close(a)
    dlg.add_button("Save Password", ok_cmd, "primary")
    dlg.add_button("Cancel", dlg.close, "secondary")
    dlg.add_button("Generate Secure Password", generate, "ghost", side="left")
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
        cell.grid(row=self._r, column=self._c, columnspan=span, sticky="nsew", padx=(0 if self._c == 0 else 8, 0),
                  pady=6)
        if text:
            tk.Label(cell, text=text, font=F(12, "bold"), fg=C["muted"], bg=bg_of(self), anchor="w").pack(fill="x")
        widget = widget_factory(cell)
        widget.pack(fill="x", pady=(4, 0), anchor="w")
        if hint:
            tk.Label(cell, text=hint, font=F(11), fg=blend(C["muted"], bg_of(self), 0.3), bg=bg_of(self),
                     anchor="w", justify="left").pack(fill="x", pady=(2, 0))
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

    def combo(self, key, text, values, value=None, span=1, readonly=True, hint=None):
        w = self._cell(key, text, lambda p: combo(p, values, value, readonly=readonly), span, hint)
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
# 5. SCREENS - splash, login, dashboard shell, shared page infrastructure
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
            cv.create_text(cx, cy + 150, text=APP_SUBTITLE, fill=blend(C["bg"], C["muted"], self.sub_p),
                           font=F(16), tags="ui")
            cv.create_text(cx, cy + 176, text="%s  •  Version %s" % (COURSE_TAG, APP_VERSION),
                           fill=blend(C["bg"], C["border"], self.sub_p), font=F(12), tags="ui")
        bw = min(420, w - 80)
        by = cy + 230
        round_rect(cv, cx - bw / 2, by, cx + bw / 2, by + 6, 3, fill=C["border"], outline="", tags="ui")
        if self.progress > 0:
            round_rect(cv, cx - bw / 2, by, cx - bw / 2 + max(6, bw * self.progress), by + 6, 3,
                       fill=C["primary"], outline="", tags="ui")
        cv.create_text(cx, by + 26, text=self.error or self.status, fill=C["danger"] if self.error else C["muted"],
                       font=F(12), tags="ui", width=bw + 100)
        cv.create_text(cx + bw / 2, by - 12, text="%d%%" % int(self.progress * 100), anchor="e",
                       fill=C["muted"], font=F(11, "bold"), tags="ui")


class LoginScreen(tk.Frame):
    def __init__(self, app):
        super().__init__(app, bg=C["bg"])
        self.app = app
        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=2, minsize=440)
        self.grid_rowconfigure(0, weight=1)
        self.brand = ParticleField(self, count=46)
        self.brand.grid(row=0, column=0, sticky="nsew")
        self.brand.bind("<Configure>", lambda e: self._draw_brand(), add="+")
        right = tk.Frame(self, bg=C["bg2"])
        right.grid(row=0, column=1, sticky="nsew")
        self.card = Card(right, pad=34, bg=C["card"])
        self.card_x = 0
        self.card.place(relx=0.5, rely=0.5, anchor="center", width=400)
        b = self.card.body
        label(b, "Welcome back", 26, "bold").pack(anchor="w")
        label(b, "Sign in to your QMS PRO account", 13, color=C["muted"]).pack(anchor="w", pady=(2, 22))
        label(b, "USERNAME", 11, "bold", C["muted"]).pack(anchor="w")
        self.user = Field(b, width=30)
        self.user.pack(fill="x", pady=(4, 14))
        label(b, "PASSWORD", 11, "bold", C["muted"]).pack(anchor="w")
        row = tk.Frame(b, bg=C["card"])
        row.pack(fill="x", pady=(4, 4))
        self.pw = Field(row, show="•", width=24)
        self.pw.pack(side="left", fill="x", expand=True)
        self.eye = Button(row, "Show", self._toggle_pw, kind="secondary", height=38, width=72, font=F(12, "bold"))
        self.eye.pack(side="left", padx=(8, 0))
        self.caps = label(b, "", 11, color=C["warning"])
        self.caps.pack(anchor="w")
        self.err = label(b, "", 12, color=C["danger"], justify="left", wraplength=330)
        self.err.pack(anchor="w", pady=(2, 8))
        self.btn = Button(b, "Sign In", self._login, kind="primary", height=44, width=332, icon="→")
        self.btn.pack(fill="x", pady=(4, 0))
        label(b, "Administrator  •  Doctor / Instructor  •  Student", 11, color=C["muted"]).pack(pady=(20, 0))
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
        x, y = 70, h / 2 - 130
        cv.delete("logo")
        draw_logo(cv, x + 34, y, 34)
        cv.create_text(x + 86, y - 10, text="QMS PRO", anchor="w", fill=C["text"], font=F(30, "bold"), tags="brand")
        cv.create_text(x + 88, y + 20, text=APP_SUBTITLE, anchor="w", fill=C["muted"], font=F(13), tags="brand")
        cv.create_text(x, y + 100, text="Examinations,\nreimagined for campus.", anchor="w", fill=C["text"],
                       font=F(36, "bold"), tags="brand", width=w - 120)
        features = [("◆", "Multi-role platform for administrators, doctors and students", C["primary"]),
                    ("⏱", "Reliable timed examinations with auto-submission", C["cyan"]),
                    ("✔", "Automatic grading with an audited manual review", C["success"]),
                    ("★", "Leaderboards, analytics and CSV / TXT reports", C["warning"])]
        fy = y + 200
        for icon, text, col in features:
            cv.create_oval(x, fy - 15, x + 30, fy + 15, fill=blend(C["bg"], col, 0.2), outline="", tags="brand")
            cv.create_text(x + 15, fy, text=icon, fill=col, font=F(13, "bold"), tags="brand")
            cv.create_text(x + 46, fy, text=text, anchor="w", fill=C["muted"], font=F(14), tags="brand")
            fy += 46
        cv.tag_raise("brand")
        cv.tag_raise("logo")

    def _toggle_pw(self):
        hidden = self.pw.entry.cget("show") != ""
        self.pw.entry.configure(show="" if hidden else "•")
        self.eye.set_text("Hide" if hidden else "Show")

    def _caps_check(self, event):
        caps = bool(event.state & 0x2) if sys.platform != "darwin" else bool(event.state & 0x10)
        self.caps.configure(text="⚠ Caps Lock is on" if caps else "")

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
        self.after(40, self._do_login)

    def _do_login(self):
        try:
            user = self.app.svc.auth.login(self.user.get(), self.pw.get())
        except QMSError as exc:
            self.err.configure(text=str(exc))
            self.btn.set_enabled(True)
            self.btn.set_text("Sign In", icon="→")
            self.pw.set("")
            self.pw.focus()
            self._shake()
            return
        except Exception:
            log.exception("Login failed unexpectedly")
            self.err.configure(text="An unexpected error occurred. Please try again.")
            self.btn.set_enabled(True)
            self.btn.set_text("Sign In", icon="→")
            return
        self.brand.stop()
        self.app.login_success(user)


class NavItem(tk.Frame):
    def __init__(self, master, icon, text, command):
        super().__init__(master, bg=C["bg2"], cursor="hand2", height=42)
        self.command = command
        self.active = False
        self.icon = tk.Label(self, text=icon, font=F(15), fg=C["muted"], bg=C["bg2"], width=2)
        self.icon.pack(side="left", padx=(18, 8))
        self.lbl = tk.Label(self, text=text, font=F(13), fg=C["muted"], bg=C["bg2"], anchor="w")
        self.lbl.pack(side="left", fill="x", expand=True)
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
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Frame(self, bg=C["border"], width=1).pack(side="left", fill="y")
        logo = tk.Canvas(side, height=78, bg=C["bg2"], highlightthickness=0)
        logo.pack(fill="x")
        draw_logo(logo, 42, 40, 19)
        logo.create_text(70, 31, text="QMS PRO", anchor="w", fill=C["text"], font=F(18, "bold"))
        logo.create_text(70, 52, text=ROLE_LABELS[user["role"]].upper(), anchor="w", fill=C["cyan"],
                         font=F(10, "bold"))
        tk.Label(side, text="NAVIGATION", font=F(10, "bold"), fg=blend(C["muted"], C["bg2"], 0.35),
                 bg=C["bg2"], anchor="w").pack(fill="x", padx=22, pady=(6, 6))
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
        av.pack(side="left")
        av.create_oval(2, 2, 38, 38, fill=blend(C["bg2"], C["purple"], 0.55), outline=C["purple"])
        av.create_text(20, 20, text=initials(user["full_name"]), fill="#FFFFFF", font=F(13, "bold"))
        info = tk.Frame(chip, bg=C["bg2"])
        info.pack(side="left", padx=10, fill="x", expand=True)
        name = user["full_name"] if len(user["full_name"]) <= 22 else user["full_name"][:21] + "…"
        tk.Label(info, text=name, font=F(13, "bold"), fg=C["text"], bg=C["bg2"], anchor="w").pack(fill="x")
        tk.Label(info, text="@" + user["username"], font=F(11), fg=C["muted"], bg=C["bg2"], anchor="w").pack(fill="x")
        out = NavItem(bottom, "↩", "Logout", self.app.logout)
        out.pack(fill="x", pady=(10, 0))
        main = tk.Frame(self, bg=C["bg"])
        main.pack(side="left", fill="both", expand=True)
        top = tk.Frame(main, bg=C["bg"], height=70)
        top.pack(fill="x", padx=30, pady=(16, 0))
        titles = tk.Frame(top, bg=C["bg"])
        titles.pack(side="left")
        self.crumb = label(titles, "", 11, "bold", C["muted"])
        self.crumb.pack(anchor="w")
        self.title_lbl = label(titles, "", 24, "bold")
        self.title_lbl.pack(anchor="w")
        right = tk.Frame(top, bg=C["bg"])
        right.pack(side="right")
        self.bell = Button(right, "Notifications", self.show_notifications, kind="secondary", icon="◉",
                           font=F(12, "bold"))
        self.bell.pack(side="right", padx=(10, 0))
        self.clock = label(right, "", 12, color=C["muted"])
        self.clock.pack(side="right")
        self.content = tk.Frame(main, bg=C["bg"])
        self.content.pack(fill="both", expand=True, padx=30, pady=(10, 20))
        self.clock_loop = Loop(self, 5000, self._tick_clock).start()
        self._tick_clock()
        self.navigate(start, **start_kw)

    def _tick_clock(self):
        self.clock.configure(text=now_dt().strftime("%A, %d %B %Y  •  %H:%M"))
        try:
            n = self.app.svc.notify.unread_count(self.user)
        except sqlite3.Error:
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
        self.title_lbl.configure(text=getattr(page, "page_title", None) or text)
        self.crumb.configure(text=("%s  /  %s" % (ROLE_LABELS[self.user["role"]], text)).upper())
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
        label(wrap, "⌕", 16, color=C["muted"]).pack(side="left", padx=(0, 6))
        field = Field(wrap, width=width)
        field.pack(side="left")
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
            b.pack(side="left", padx=(0, 8), pady=2)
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
        label(head, title, 16, "bold").pack(anchor="w")
        if subtitle:
            label(head, subtitle, 12, color=C["muted"]).pack(anchor="w")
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
        card.grid(row=i // columns, column=i % columns, sticky="ew", padx=(0 if i % columns == 0 else 12, 0),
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
            tk.Frame(card, bg=col, width=3).pack(side="left", fill="y")
            inner = tk.Frame(card, bg=C["card"])
            inner.pack(side="left", fill="x", expand=True, padx=12, pady=8)
            top = tk.Frame(inner, bg=C["card"])
            top.pack(fill="x")
            label(top, n["title"], 13, "bold").pack(side="left")
            label(top, fmt_ts(n["created_at"]), 11, color=C["muted"]).pack(side="right")
            if n["message"]:
                label(inner, n["message"], 12, color=C["muted"], wraplength=440, justify="left").pack(anchor="w")
        app.svc.notify.mark_all_read(app.user)
        self.add_button("Close", self.close, "primary")


# =============================================================================
# 5b. PAGES - overviews, user management, question bank, examinations
# =============================================================================
GRADE_COLORS = None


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
        hero = HeroBanner(root, "Welcome back, %s" % self.user["full_name"],
                          "Full oversight of students, instructors, examinations and grades.")
        hero.pack(fill="x", pady=(0, 16))
        s = self.svc.stats.admin(self.user)
        stat_grid(root, [
            ("Total students", s["students"], "◉", C["primary"]),
            ("Total instructors", s["instructors"], "✦", C["purple"]),
            ("Total examinations", s["exams"], "▣", C["cyan"]),
            ("Active examinations", s["active"], "▶", C["success"]),
            ("Completed examinations", s["completed"], "✔", C["warning"]),
            ("Examination attempts", s["attempts"], "↻", C["primary"]),
            ("Average performance", s["avg"] or 0, "★", C["success"], {"suffix": "%", "decimals": 1}),
        ])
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
        self.create_text(28, h / 2 - 14, text=self.title, anchor="w", fill="#FFFFFF", font=F(24, "bold"))
        self.create_text(28, h / 2 + 18, text=self.subtitle, anchor="w", fill=blend(C["text"], C["card"], 0.2),
                         font=F(13))


class InstructorOverviewPage(Page):
    page_title = "Instructor Overview"

    def build(self):
        sf = ScrollFrame(self, bg=C["bg"])
        sf.pack(fill="both", expand=True)
        root = sf.inner
        title = self.user.get("title") or ""
        HeroBanner(root, "Welcome, %s %s" % (title, self.user["full_name"]),
                   "Create, publish and grade your examinations.").pack(fill="x", pady=(0, 16))
        s = self.svc.stats.instructor(self.user)
        stat_grid(root, [
            ("My examinations", s["exams"], "▣", C["primary"]),
            ("Draft examinations", s["drafts"], "✎", C["muted"]),
            ("Published", s["published"], "↗", C["cyan"]),
            ("Active (open now)", s["active"], "▶", C["success"]),
            ("Completed", s["completed"], "✔", C["warning"]),
            ("Student submissions", s["submissions"], "✉", C["purple"]),
            ("Average student score", s["avg"], "★", C["success"], {"suffix": "%", "decimals": 1}),
            ("Pending review", s["pending"], "⏳", C["danger"]),
        ])
        row = tk.Frame(root, bg=C["bg"])
        row.pack(fill="both", expand=True, pady=(6, 0))
        row.grid_columnconfigure(0, weight=2, uniform="r")
        row.grid_columnconfigure(1, weight=3, uniform="r")
        qa = Card(row)
        qa.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.section(qa.body, "Quick actions")
        for text, key, kind, icon in (("Create a new examination", "create", "primary", "✚"),
                                      ("Review pending submissions", "grading", "purple", "✎"),
                                      ("Open the question bank", "questions", "secondary", "☰"),
                                      ("Export reports", "reports", "secondary", "⇩")):
            Button(qa.body, text, lambda k=key: self.shell.navigate(k), kind=kind, icon=icon,
                   width=300).pack(anchor="w", pady=5)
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
            self.add_button("Generate Password", self.generate, "ghost", side="left")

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
        self.search.pack(side="left")
        self.inactive = Toggle(bar, "Show inactive", True, command=self.refresh)
        self.inactive.pack(side="left", padx=16)
        Button(bar, "Add %s" % noun, self.add, kind="primary", icon="✚").pack(side="right")
        if self.role == "student":
            cols = [("id", "ID", 50, "center"), ("username", "Username", 120), ("full_name", "Full name", 180),
                    ("student_number", "Student No.", 110), ("program", "Program", 160), ("email", "Email", 180),
                    ("attempt_count", "Attempts", 80, "center"), ("avg_pct", "Avg %", 70, "center", fmt_pct_cell),
                    ("is_active", "Status", 80, "center", lambda v, r: "Active" if v else "Inactive"),
                    ("last_login", "Last login", 140, "w", fmt_ts_cell)]
        else:
            cols = [("id", "ID", 50, "center"), ("username", "Username", 120),
                    ("full_name", "Name", 200, "w", lambda v, r: ("%s %s" % (r.get("title") or "", v)).strip()),
                    ("department", "Department", 160), ("email", "Email", 180),
                    ("exam_count", "Exams", 70, "center"),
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
            self.app.toast("%s account created." % self.role.title(), "success")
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
            cell.pack(side="left", padx=(0, 8), fill="x", expand=True)
            label(cell, k.upper(), 10, "bold", C["muted"]).pack(anchor="w", padx=12, pady=(8, 0))
            label(cell, v, 13, "bold").pack(anchor="w", padx=12, pady=(0, 8))
        label(self.body, "Examination history & grades", 15, "bold", bg=C["bg2"]).pack(anchor="w", pady=(4, 6))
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
        self.add_button("Export Results CSV", self.export, "secondary", side="left")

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
        nb.add(f1, text="Examinations created")
        nb.add(f2, text="Activity")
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
class QuestionDialog(Modal):
    def __init__(self, page, question=None, on_saved=None):
        self.page, self.q, self.on_saved = page, question, on_saved
        super().__init__(page, "Edit Question" if question else "New Question", width=760, height=720,
                         subtitle="Multiple-choice question (MCQ). Mark the correct answer and give marks.")
        q = question or {}
        sf = ScrollFrame(self.body, bg=C["bg2"])
        sf.pack(fill="both", expand=True)
        f = self.form = Form(sf.inner, 2, bg=C["bg2"])
        f.pack(fill="x", padx=(0, 10))
        f.text("question_text", "Question text *", q.get("question_text", ""), height=3)
        for letter in "abcd":
            f.entry("option_" + letter, "Option %s *" % letter.upper(), q.get("option_" + letter, ""))
        f.combo("correct_option", "Correct answer *", ("A", "B", "C", "D"), q.get("correct_option", "A"))
        topics = page.svc.questions.topics(page.user) or ["General"]
        f.combo("topic", "Topic", topics, q.get("topic", topics[0]), readonly=False, hint="Pick or type a new topic")
        f.combo("difficulty", "Difficulty", DIFFICULTIES, q.get("difficulty", "Easy"))
        f.entry("marks", "Marks *", fmt_num(q.get("marks", 1)))
        f.text("explanation", "Explanation (shown during answer review)", q.get("explanation", ""), height=3)
        self.add_button("Save Question", self.save, "primary")
        self.add_button("Cancel", self.close)
        self.add_button("Preview", self.preview, "ghost", side="left")

    def preview(self):
        try:
            data = QuestionService.validate(self.form.values())
        except QMSError as exc:
            self.toasts.show(str(exc), "error")
            return
        QuestionPreviewDialog(self, data).show()

    def save(self):
        data = self.form.values()
        try:
            if self.q:
                self.page.svc.questions.update(self.page.user, self.q["id"], data)
                qid = self.q["id"]
            else:
                qid = self.page.svc.questions.create(self.page.user, data)
        except QMSError as exc:
            self.toasts.show(str(exc), "error")
            return
        if self.on_saved:
            self.on_saved(qid)
        self.close(qid)


class QuestionPreviewDialog(Modal):
    def __init__(self, parent, q, show_answer=True):
        super().__init__(parent, "Question Preview", width=640,
                         subtitle="%s  •  %s  •  %s mark(s)" % (q.get("topic", ""), q.get("difficulty", ""),
                                                                          fmt_num(q.get("marks", 1))))
        label(self.body, q["question_text"], 16, "bold", wraplength=580, justify="left", bg=C["bg2"]).pack(
            anchor="w", pady=(0, 12))
        for letter in "ABCD":
            ok = show_answer and q["correct_option"] == letter
            box = tk.Frame(self.body, bg=blend(C["card"], C["success"], 0.18) if ok else C["card"],
                           highlightthickness=1, highlightbackground=C["success"] if ok else C["border"])
            box.pack(fill="x", pady=4)
            label(box, " %s " % letter, 13, "bold", C["success"] if ok else C["primary"]).pack(side="left", padx=10,
                                                                                              pady=10)
            label(box, q["option_" + letter.lower()], 13, wraplength=480, justify="left").pack(side="left")
            if ok:
                label(box, "✔ Correct", 12, "bold", C["success"]).pack(side="right", padx=12)
        if show_answer and q.get("explanation"):
            label(self.body, "Explanation: " + q["explanation"], 12, color=C["muted"], wraplength=580,
                  justify="left", bg=C["bg2"]).pack(anchor="w", pady=(10, 0))
        self.add_button("Close", self.close, "primary")


class QuestionBankPage(Page):
    page_title = "Python Question Bank"

    def build(self):
        bar = self.toolbar()
        self.search = self.search_box(bar, "Search", self.refresh, width=24)
        self.search.pack(side="left")
        topics = ["All"] + self.svc.questions.topics(self.user)
        label(bar, "Topic", 12, "bold", C["muted"]).pack(side="left", padx=(14, 6))
        self.topic = combo(bar, topics, "All", width=16, command=self.refresh)
        self.topic.pack(side="left")
        label(bar, "Difficulty", 12, "bold", C["muted"]).pack(side="left", padx=(14, 6))
        self.diff = combo(bar, ("All",) + DIFFICULTIES, "All", width=10, command=self.refresh)
        self.diff.pack(side="left")
        Button(bar, "Add Question", self.add, kind="primary", icon="✚").pack(side="right")
        self.table = Table(self, [("id", "ID", 50, "center"), ("question_text", "Question", 380),
                                  ("topic", "Topic", 130), ("difficulty", "Difficulty", 90, "center"),
                                  ("marks", "Marks", 60, "center", lambda v, r: fmt_num(v)),
                                  ("correct_option", "Answer", 70, "center"),
                                  ("usage_count", "Used in", 70, "center"), ("creator_name", "Created by", 150)],
                           height=15, on_open=lambda r: self.preview(), empty="No questions match your filters.")
        self.table.pack(fill="both", expand=True)
        self.count = label(self, "", 12, color=C["muted"])
        self.count.pack(anchor="w", pady=(8, 0))
        self.action_bar(self, [("Preview", self.preview, "primary"), ("Edit", self.edit),
                               ("Delete", self.delete, "danger")])
        self.refresh()

    def refresh(self):
        rows = self.run(self.svc.questions.list, self.user, self.search.field.get().strip(), self.topic.var.get(),
                        self.diff.var.get())
        if rows is not None:
            self.table.set_rows(rows, tags=lambda r: {"Easy": None, "Medium": "warning", "Hard": "danger"}.get(
                r["difficulty"]))
            self.count.configure(text="%d question(s)  •  %s total marks" % (
                len(rows), fmt_num(sum(r["marks"] for r in rows))))

    def add(self):
        if QuestionDialog(self).show():
            self.app.toast("Question saved to the bank.", "success")
            self.refresh()

    def edit(self):
        row = self.need(self.table, "a question")
        if not row:
            return
        if not QuestionService.can_edit(self.user, row):
            self.app.toast("You can only edit questions you created.", "warning")
            return
        if QuestionDialog(self, row).show():
            self.app.toast("Question updated.", "success")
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


# ---------------------------------------------------------------------------- exams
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
        self.search.pack(side="left")
        label(bar, "Status", 12, "bold", C["muted"]).pack(side="left", padx=(14, 6))
        self.status = combo(bar, ["All"] + [STATUS_LABELS[k] for k in ("draft", "scheduled", "published", "active",
                                                                        "closed", "archived")],
                            status, width=12, command=self.refresh)
        self.status.pack(side="left")
        Button(bar, "New Examination", self.new, kind="primary", icon="✚").pack(side="right")
        legend = tk.Frame(self, bg=C["bg"])
        legend.pack(fill="x", pady=(0, 8))
        for key in ("draft", "scheduled", "published", "active", "closed", "archived"):
            Badge(legend, STATUS_LABELS[key], status_color(key)).pack(side="left", padx=(0, 6))
        label(legend, "Published = open with no closing date  •  Active = open inside a running time window",
              11, color=C["muted"]).pack(side="left", padx=10)
        cols = [("id", "ID", 46, "center"), ("title", "Title", 230), ("course_code", "Course", 80)]
        if self.user["role"] == "admin" or self.user.get("full_access"):
            cols.append(("creator_name", "Owner", 140))
        cols += [("eff_status", "Status", 90, "w", lambda v, r: STATUS_LABELS[v]),
                 ("question_count", "Qs", 46, "center"),
                 ("duration_minutes", "Duration", 76, "center", lambda v, r: "%d min" % v),
                 ("start_at", "Availability", 230, "w", fmt_window),
                 ("submission_count", "Submissions", 90, "center"),
                 ("avg_pct", "Avg %", 66, "center", fmt_pct_cell)]
        self.table = Table(self, cols, height=13, on_open=lambda r: self.edit(), empty="No examinations found.")
        self.table.pack(fill="both", expand=True)
        self.action_bar(self, [("Edit", self.edit, "primary"), ("Preview", self.preview), ("Statistics", self.stats),
                               ("Submissions", self.submissions), ("Duplicate", self.duplicate)])
        self.action_bar(self, [("Publish", self.publish, "success"), ("Open Now", self.open_now, "cyan"),
                               ("Close", self.close_exam, "warning"), ("Release Results", self.release, "purple"),
                               ("Archive", self.archive), ("Delete", self.delete, "danger")])
        self.refresh()

    def refresh(self):
        rows = self.run(self.svc.exams.list, self.user, self.search.field.get().strip(), self.status.var.get())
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
            questions = page.svc.exams.questions(page.user, exam_id)
        super().__init__(page, "Student Preview", width=820, height=700,
                         subtitle="This is what students see. Correct answers are hidden unless you show the key.")
        self.exam, self.questions = exam, questions
        top = tk.Frame(self.body, bg=C["bg2"])
        top.pack(fill="x", pady=(0, 8))
        self.key = Toggle(top, "Show answer key (staff only)", False, command=self.render)
        self.key.pack(side="left")
        self.sf = ScrollFrame(self.body, bg=C["bg2"])
        self.sf.pack(fill="both", expand=True)
        self.render()
        self.add_button("Close", self.close, "primary")

    def render(self):
        for w in self.sf.inner.winfo_children():
            w.destroy()
        render_exam_preview(self.sf.inner, self.exam, self.questions, self.key.get())


def render_exam_preview(parent, exam, questions, show_key=False):
    head = Card(parent, bg=C["card"])
    head.pack(fill="x", pady=(0, 10), padx=(0, 8))
    b = head.body
    label(b, "%s  •  %s" % (exam.get("course_code", ""), exam.get("course_name", "")), 12, "bold",
          C["cyan"]).pack(anchor="w")
    label(b, exam.get("title") or "(untitled)", 22, "bold").pack(anchor="w")
    total_q = sum(float(q.get("link_marks", q.get("marks", 1))) for q in questions)
    meta = "⏱ %s min   •   %d questions   •   %s marks   •   pass at %s%%   •   %s attempt(s)" % (
        exam.get("duration_minutes", "?"), len(questions), fmt_num(exam.get("total_marks", total_q)),
        fmt_num(exam.get("pass_percentage", 0)), exam.get("max_attempts", 1))
    label(b, meta, 12, color=C["muted"]).pack(anchor="w", pady=(4, 0))
    if exam.get("description"):
        label(b, exam["description"], 13, wraplength=700, justify="left").pack(anchor="w", pady=(10, 0))
    if exam.get("instructions"):
        label(b, "INSTRUCTIONS", 11, "bold", C["muted"]).pack(anchor="w", pady=(12, 2))
        label(b, exam["instructions"], 13, wraplength=700, justify="left").pack(anchor="w")
    if not questions:
        empty_state(parent, "No questions yet", "Add questions in Step 3 to see them here.").pack(fill="x")
    for i, q in enumerate(questions, 1):
        card = Card(parent, pad=16)
        card.pack(fill="x", pady=5, padx=(0, 8))
        top = tk.Frame(card.body, bg=C["card"])
        top.pack(fill="x")
        label(top, "QUESTION %d" % i, 11, "bold", C["primary"]).pack(side="left")
        label(top, "%s mark(s)" % fmt_num(q.get("link_marks", q.get("marks", 1))), 11, "bold",
              C["muted"]).pack(side="right")
        label(card.body, q["question_text"], 14, "bold", wraplength=700, justify="left").pack(anchor="w", pady=(4, 8))
        for letter in "ABCD":
            ok = show_key and q["correct_option"] == letter
            row = tk.Frame(card.body, bg=blend(C["card"], C["success"], 0.18) if ok else C["bg2"],
                           highlightthickness=1, highlightbackground=C["success"] if ok else C["border"])
            row.pack(fill="x", pady=2)
            label(row, letter, 12, "bold", C["success"] if ok else C["muted"]).pack(side="left", padx=(12, 10), pady=7)
            label(row, q["option_" + letter.lower()], 13, wraplength=620, justify="left").pack(side="left")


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
        label(left.body, "Grade distribution", 14, "bold").pack(anchor="w")
        BarChart(left.body, st["grades"], grade_palette(), height=200).pack(fill="x")
        label(left.body, "Highest %s  •  Lowest %s  •  Attempts %d (%d running)" % (
            fmt_pct(st["max_pct"]), fmt_pct(st["min_pct"]), st["attempts"], st["running"]), 12,
            color=C["muted"]).pack(anchor="w", pady=(6, 0))
        right = Card(row)
        right.grid(row=0, column=1, sticky="nsew")
        label(right.body, "Question performance", 14, "bold").pack(anchor="w", pady=(0, 6))
        t = Table(right.body, [("question", "Question", 330), ("topic", "Topic", 110),
                               ("answered", "Attempts", 70, "center"), ("correct", "Correct", 70, "center"),
                               ("rate", "Correct %", 80, "center", lambda v, r: fmt_pct(v))], height=9,
                  empty="No graded attempts yet.")
        t.pack(fill="both", expand=True)
        t.set_rows(st["per_question"], key=None,
                   tags=lambda r: "success" if r["rate"] >= 70 else ("warning" if r["rate"] >= 40 else "danger"))
        self.add_button("Close", self.close, "primary")


class Stepper(tk.Canvas):
    """Animated wizard progress indicator (clickable steps)."""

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
        return [80 + (w - 160) * i / float(n - 1) for i in range(n)]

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
            fill = C["primary"] if (done or cur) else C["card"]
            self.create_oval(x - 14, y - 14, x + 14, y + 14, fill=fill, outline=C["primary"] if (done or cur)
                             else C["border"], width=2)
            self.create_text(x, y, text="✔" if done else str(i + 1), fill="#FFFFFF" if (done or cur)
                             else C["muted"], font=F(12, "bold"))
            self.create_text(x, y + 34, text=name, fill=C["text"] if cur else C["muted"],
                             font=F(12, "bold" if cur else "normal"))


class ExamBuilderPage(Page):
    """Five-step examination builder used for creating and editing."""
    STEPS = ("Basic Information", "Settings", "Questions", "Preview", "Save & Publish")

    def build(self, exam_id=None):
        self.exam_id = exam_id
        self.exam = None
        self.locked = False
        self.links = []
        self.assigned = set()
        if exam_id:
            self.exam = self.svc.exams.get(self.user, exam_id)
            if self.exam["status"] == "archived":
                raise QMSError("Archived examinations are read-only.")
            self.locked = self.exam["attempt_count"] > 0
            for q in self.svc.exams.questions(self.user, exam_id):
                q["marks"] = q.pop("link_marks")  # marks used in THIS examination
                self.links.append(q)
            self.assigned = set(self.svc.exams.assignments(self.user, exam_id))
            self.page_title = "Edit Examination - %s" % self.exam["title"]
        else:
            self.page_title = "Create Examination"
        self.stepper = Stepper(self, self.STEPS, self.go)
        self.stepper.pack(fill="x")
        if self.locked:
            warn = tk.Frame(self, bg=blend(C["bg"], C["warning"], 0.14), highlightthickness=1,
                            highlightbackground=C["warning"])
            warn.pack(fill="x", pady=(0, 8))
            label(warn, "⚠  %d student attempt(s) exist. Questions, total marks, passing percentage and "
                        "randomization are locked to protect existing results." % self.exam["attempt_count"], 12,
                  color=C["warning"]).pack(anchor="w", padx=12, pady=8)
        footer = tk.Frame(self, bg=C["bg"])
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        Button(footer, "Cancel", self.cancel, kind="ghost").pack(side="left")
        self.next_btn = Button(footer, "Next  →", self.next, kind="primary", width=130)
        self.next_btn.pack(side="right")
        self.back_btn = Button(footer, "←  Back", self.back, kind="secondary", width=120)
        self.back_btn.pack(side="right", padx=8)
        draft_text = "Save as Draft" if not self.exam or self.exam["status"] == "draft" else "Save Changes"
        Button(footer, draft_text, lambda: self.save("draft"), kind="secondary").pack(side="right", padx=8)
        self.holder = tk.Frame(self, bg=C["bg"])
        self.holder.pack(fill="both", expand=True)
        self.frames = [self._build_basic(), self._build_settings(), self._build_questions(), self._build_preview(),
                       self._build_publish()]
        self.step = None
        self.go(0)

    # -------------------------------------------------------------- step 1
    def _build_basic(self):
        sf = ScrollFrame(self.holder, bg=C["bg"])
        e = self.exam or {}
        card = Card(sf.inner)
        card.pack(fill="x", padx=(0, 10))
        self.section(card.body, "Basic information", "What the examination is and who it is for.")
        f = self.basic = Form(card.body, 2, bg=C["card"])
        f.pack(fill="x")
        f.entry("title", "Examination title *", e.get("title", ""))
        f.combo("category", "Category", CATEGORIES, e.get("category", "Quiz"))
        f.entry("course_name", "Course name *", e.get("course_name", ""))
        f.entry("course_code", "Course code *", e.get("course_code", ""), hint="e.g. CET111")
        f.text("description", "Description", e.get("description", ""), height=3)
        f.text("instructions", "Instructions for students", e.get("instructions",
               "Read every question carefully. Select one answer per question. Your answers are saved "
               "automatically. The examination is submitted automatically when the timer reaches zero."), height=4)
        aud = Card(sf.inner)
        aud.pack(fill="x", pady=(12, 0), padx=(0, 10))
        self.section(aud.body, "Students", "Make it available to everyone or assign it to selected students.")
        self.assign_all = Toggle(aud.body, "Available to all students", bool(e.get("assign_all", 1)),
                                 command=self._sync_assign)
        self.assign_all.pack(anchor="w", pady=(0, 8))
        picker = tk.Frame(aud.body, bg=C["card"])
        picker.pack(fill="x")
        top = tk.Frame(picker, bg=C["card"])
        top.pack(fill="x", pady=(0, 6))
        self.stu_search = Field(top, width=26, on_change=self._fill_students)
        self.stu_search.pack(side="left")
        Button(top, "Select all shown", self._select_all, kind="secondary", font=F(12, "bold")).pack(side="left",
                                                                                                    padx=8)
        Button(top, "Clear", self._clear_students, kind="ghost", font=F(12, "bold")).pack(side="left")
        self.stu_count = label(top, "", 12, color=C["muted"])
        self.stu_count.pack(side="right")
        lb_wrap = tk.Frame(picker, bg=C["input"], highlightthickness=1, highlightbackground=C["border"])
        lb_wrap.pack(fill="x")
        self.stu_list = tk.Listbox(lb_wrap, selectmode="multiple", exportselection=False, height=7, bg=C["input"],
                                   fg=C["text"], selectbackground=C["primary"], selectforeground="#FFFFFF",
                                   relief="flat", font=F(13), highlightthickness=0, activestyle="none",
                                   disabledforeground=C["muted"])
        self.stu_list.pack(fill="x", padx=6, pady=6)
        self.stu_list.bind("<<ListboxSelect>>", self._on_stu_select)
        self.students = self.svc.users.list(self.user, "student", include_inactive=False)
        self._visible_students = []
        self._fill_students()
        self._sync_assign()
        return sf

    def _fill_students(self):
        term = self.stu_search.get().strip().lower()
        self.stu_list.configure(state="normal")
        self.stu_list.delete(0, "end")
        self._visible_students = [s for s in self.students if not term or term in (
            "%s %s %s" % (s["full_name"], s["username"], s["student_number"])).lower()]
        for i, s in enumerate(self._visible_students):
            self.stu_list.insert("end", "  %s   (@%s)   %s" % (s["full_name"], s["username"], s["student_number"]))
            if s["id"] in self.assigned:
                self.stu_list.selection_set(i)
        self._sync_assign()

    def _on_stu_select(self, _e=None):
        if self.assign_all.get():
            return
        chosen = set(self.stu_list.curselection())
        for i, s in enumerate(self._visible_students):
            if i in chosen:
                self.assigned.add(s["id"])
            else:
                self.assigned.discard(s["id"])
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
        self.stu_count.configure(text="All active students (%d)" % len(self.students) if self.assign_all.get()
                                 else "%d student(s) selected" % len(self.assigned))

    def _sync_assign(self):
        if not hasattr(self, "stu_list"):
            return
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
        self.auto_total.pack(anchor="w", pady=(6, 0))
        label(card.body, "Scores are scaled to the total marks. Letter grades: A ≥ 90%, B ≥ 80%, "
                         "C ≥ 70%, F below 70%.", 11, color=C["muted"]).pack(anchor="w", pady=(4, 0))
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
        self.section(opts.body, "Behaviour & integrity")
        g = self.flags = Form(opts.body, 2, bg=C["card"])
        g.pack(fill="x")
        flags = [("randomize_questions", "Randomize question order", "A different order for every attempt"),
                 ("randomize_options", "Randomize answer options", "Correct answers stay mapped correctly"),
                 ("show_results", "Show results after submission", "Otherwise release them manually later"),
                 ("allow_review", "Allow students to review answers", "After results are released"),
                 ("focus_monitoring", "Enable focus-loss monitoring", "Logs when the exam window loses focus"),
                 ("auto_submit", "Automatic submission at time-out", "Recommended")]
        for key, text, hint in flags:
            g.toggle(key, text, bool(e.get(key, 1)), hint=hint)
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
        cell.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 10, 0))
        label(cell, text, 12, "bold", C["muted"]).pack(anchor="w")
        field = Field(cell, value)
        field.pack(fill="x", pady=(4, 4))
        row = tk.Frame(cell, bg=C["card"])
        row.pack(anchor="w")
        for t, cmd in quick:
            Button(row, t, cmd, kind="ghost", font=F(11, "bold"), height=30, padx=10).pack(side="left", padx=(0, 4))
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
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        head = tk.Frame(left.body, bg=C["card"])
        head.pack(fill="x")
        label(head, "Examination questions", 15, "bold").pack(side="left")
        self.q_summary = label(head, "", 12, "bold", C["cyan"])
        self.q_summary.pack(side="right")
        self.exam_table = Table(left.body, [("pos", "#", 36, "center"), ("question_text", "Question", 280),
                                            ("topic", "Topic", 100),
                                            ("marks", "Marks", 60, "center", lambda v, r: fmt_num(v))], height=12,
                                empty="No questions yet - add some from the bank →",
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
            b.pack(side="left", padx=(0, 6))
            self.q_buttons.append(b)
        Button(bar, "Preview", lambda: self._preview_q(self.exam_table.selected()), kind="ghost",
               font=F(12, "bold"), height=34, padx=12).pack(side="left")
        right = Card(frame, pad=14)
        right.grid(row=0, column=1, sticky="nsew")
        head = tk.Frame(right.body, bg=C["card"])
        head.pack(fill="x")
        label(head, "Question bank", 15, "bold").pack(side="left")
        nb = Button(head, "New Question", self._new_q, kind="purple", icon="✚", font=F(12, "bold"), height=32)
        nb.pack(side="right")
        self.q_buttons.append(nb)
        filt = tk.Frame(right.body, bg=C["card"])
        filt.pack(fill="x", pady=(8, 0))
        self.bank_search = Field(filt, width=20, on_change=self._fill_bank)
        self.bank_search.pack(side="left")
        self.bank_topic = combo(filt, ["All"] + self.svc.questions.topics(self.user), "All", width=14,
                                command=self._fill_bank)
        self.bank_topic.pack(side="left", padx=6)
        self.bank_diff = combo(filt, ("All",) + DIFFICULTIES, "All", width=8, command=self._fill_bank)
        self.bank_diff.pack(side="left")
        self.bank_table = Table(right.body, [("id", "ID", 40, "center"), ("question_text", "Question", 260),
                                             ("topic", "Topic", 100), ("difficulty", "Level", 70, "center"),
                                             ("marks", "Marks", 54, "center", lambda v, r: fmt_num(v))], height=11,
                                empty="No matching questions.", on_open=lambda r: self._add_q())
        self.bank_table.pack(fill="both", expand=True, pady=(8, 0))
        bar2 = tk.Frame(right.body, bg=C["card"])
        bar2.pack(fill="x", pady=(8, 0))
        b1 = Button(bar2, "←  Add Selected", self._add_q, kind="primary", font=F(12, "bold"), height=34)
        b1.pack(side="left", padx=(0, 6))
        b2 = Button(bar2, "Add All Shown", self._add_all, kind="secondary", font=F(12, "bold"), height=34)
        b2.pack(side="left")
        Button(bar2, "Preview", lambda: self._preview_q(self.bank_table.selected()), kind="ghost",
               font=F(12, "bold"), height=34).pack(side="left", padx=6)
        self.q_buttons += [b1, b2]
        if self.locked:
            for b in self.q_buttons:
                b.set_enabled(False)
        self._fill_bank()
        self._refresh_links()
        return frame

    def _fill_bank(self):
        rows = self.run(self.svc.questions.list, self.user, self.bank_search.get().strip(), self.bank_topic.var.get(),
                        self.bank_diff.var.get())
        if rows is not None:
            used = {q["id"] for q in self.links}
            self.bank_table.set_rows([r for r in rows if r["id"] not in used])

    def _refresh_links(self, select=None):
        for i, q in enumerate(self.links):
            q["pos"] = i + 1
        self.exam_table.set_rows(self.links)
        if select is not None and str(select) in self.exam_table.rows:
            self.exam_table.tree.selection_set(str(select))
            self.exam_table.tree.see(str(select))
        self.q_summary.configure(text="%d question(s)  •  %s marks" % (len(self.links),
                                                                           fmt_num(self._question_sum())))
        self._sync_total()

    def _add_q(self):
        row = self.need(self.bank_table, "a bank question")
        if row and not self.locked:
            self.links.append(dict(row, marks=row["marks"]))
            self._refresh_links()
            self._fill_bank()

    def _add_all(self):
        if self.locked:
            return
        rows = list(self.bank_table.rows.values())
        if not rows:
            self.app.toast("No bank questions to add.", "warning")
            return
        for row in rows:
            self.links.append(dict(row, marks=row["marks"]))
        self._refresh_links()
        self._fill_bank()
        self.app.toast("%d question(s) added." % len(rows), "success")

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
        value = prompt(self, "Question marks", "Marks for question %d in this examination" % row["pos"],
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
        q = self.svc.questions.get(self.user, row["id"])
        if QuestionDialog(self, q).show():
            fresh = self.svc.questions.get(self.user, row["id"])
            row.update({k: fresh[k] for k in fresh if k != "marks"})
            self._refresh_links(select=row["id"])
            self.app.toast("Question updated in the bank.", "success")

    def _new_q(self):
        qid = QuestionDialog(self).show()
        if qid:
            q = self.svc.questions.get(self.user, qid)
            self.links.append(dict(q, marks=q["marks"]))
            self._refresh_links(select=qid)
            self.app.toast("Question created and added to this examination.", "success")

    def _preview_q(self, row):
        if row:
            QuestionPreviewDialog(self, row).show()
        else:
            self.app.toast("Please select a question first.", "warning")

    # -------------------------------------------------------------- step 4 & 5
    def _build_preview(self):
        frame = tk.Frame(self.holder, bg=C["bg"])
        top = tk.Frame(frame, bg=C["bg"])
        top.pack(fill="x", pady=(0, 6))
        label(top, "Student view of the examination (answer order may be randomized per attempt).", 12,
              color=C["muted"]).pack(side="left")
        self.key_toggle = Toggle(top, "Show answer key", False, command=self._render_preview)
        self.key_toggle.pack(side="right")
        self.preview_sf = ScrollFrame(frame, bg=C["bg"])
        self.preview_sf.pack(fill="both", expand=True)
        return frame

    def _render_preview(self):
        for w in self.preview_sf.inner.winfo_children():
            w.destroy()
        data = self.collect()
        render_exam_preview(self.preview_sf.inner, data, self.links, self.key_toggle.get())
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
        label(head, data["title"] or "(untitled examination)", 20, "bold").pack(side="left")
        Badge(head, STATUS_LABELS[status], status_color(status)).pack(side="right")
        label(card.body, "%s  •  %s  •  %s" % (data["course_code"] or "-", data["course_name"] or "-",
                                                         data["category"]), 12, color=C["muted"]).pack(anchor="w")
        checks = []
        try:
            self.svc.exams.validate(dict(data, assign_all=self.assign_all.get()))
            checks.append((True, "Basic information and settings are valid"))
        except ValidationError as exc:
            checks.append((False, str(exc)))
        checks.append((bool(self.links), "%d question(s), %s marks in total (scaled to %s)" % (
            len(self.links), fmt_num(self._question_sum()), data["total_marks"])))
        end = parse_ts(data["end_at"])
        checks.append((not end or end > now_dt(), "Availability: %s" % fmt_window(None, data)))
        checks.append((self.assign_all.get() or bool(self.assigned), "Audience: %s" % (
            "all active students" if self.assign_all.get() else "%d selected student(s)" % len(self.assigned))))
        start = parse_ts(data["start_at"])
        checks.append((True, "Duration %s min  •  pass at %s%%  •  %s attempt(s)" % (
            data["duration_minutes"], data["pass_percentage"], data["max_attempts"])))
        lst = tk.Frame(card.body, bg=C["card"])
        lst.pack(fill="x", pady=(14, 6))
        for ok, text in checks:
            row = tk.Frame(lst, bg=C["card"])
            row.pack(fill="x", pady=3)
            label(row, "✔" if ok else "✖", 14, "bold", C["success"] if ok else C["danger"]).pack(side="left")
            label(row, text, 13, color=C["text"] if ok else C["danger"]).pack(side="left", padx=8)
        ready = all(ok for ok, _t in checks)
        acts = Card(box)
        acts.pack(fill="x", pady=(12, 0), padx=(0, 10))
        self.section(acts.body, "Choose what to do", "Publishing requires every check above to pass.")
        grid = tk.Frame(acts.body, bg=C["card"])
        grid.pack(fill="x")
        options = [("Save as Draft" if status == "draft" else "Save Changes", "Keep editing later. Students cannot "
                    "see drafts.", "secondary", lambda: self.save("draft"), True),
                   ("Publish Examination", "Visible to assigned students immediately (or at its start time).",
                    "success", lambda: self.save("publish"), ready),
                   ("Schedule Examination", "Requires a future start date/time. Opens automatically.", "cyan",
                    lambda: self.save("schedule"), ready and bool(start and start > now_dt())),
                   ("Cancel", "Discard unsaved changes and go back.", "ghost", self.cancel, True)]
        for i, (title, desc, kind, cmd, enabled) in enumerate(options):
            cell = tk.Frame(grid, bg=C["bg2"], highlightthickness=1, highlightbackground=C["border"])
            cell.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
            grid.grid_columnconfigure(i, weight=1, uniform="pub")
            label(cell, desc, 12, color=C["muted"], wraplength=190, justify="left").pack(anchor="w", padx=12,
                                                                                       pady=(12, 8))
            b = Button(cell, title, cmd, kind=kind, font=F(12, "bold"))
            b.pack(anchor="w", padx=12, pady=(0, 12))
            b.set_enabled(enabled)

    # -------------------------------------------------------------- navigation
    def go(self, index):
        if self.step is not None and index > self.step:
            if not self._validate_step(self.step):
                return
        old = self.step
        self.step = index
        for i, fr in enumerate(self.frames):
            if i != index:
                fr.place_forget()
        if index == 2:
            self._sync_total()
        if index == 3:
            self._render_preview()
        if index == 4:
            self._render_publish()
        fr = self.frames[index]
        direction = 1 if old is None or index >= old else -1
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
                    if not data["course_name"] or not data["course_code"]:
                        raise ValidationError("Course name and course code are required.")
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
        data.update(self.settings_form.values())
        data.update(self.flags.values())
        data["start_at"] = self.start_field.get().strip()
        data["end_at"] = self.end_field.get().strip()
        if self.auto_total.get() and not self.locked:
            data["total_marks"] = fmt_num(self._question_sum() or 1)
        if self.locked:
            for key in ("total_marks", "pass_percentage", "randomize_questions", "randomize_options"):
                data[key] = self.exam[key]
        return data

    def save(self, mode):
        data = self.collect()
        links = [(q["id"], q["marks"]) for q in self.links]
        assign_all = self.assign_all.get()
        students = sorted(self.assigned)

        def work():
            eid = self.svc.exams.save(self.user, self.exam_id, data, links, assign_all, students)
            self.exam_id = eid
            if mode == "publish":
                self.svc.exams.publish(self.user, eid)
            elif mode == "schedule":
                self.svc.exams.publish(self.user, eid, schedule=True)
            return eid
        if mode == "publish" and not confirm(self, "Publish examination", "Publish '%s' now? Assigned students "
                                             "will see it in Available Examinations." % data["title"], ok="Publish",
                                             kind="success"):
            return
        eid = self.run(work)
        if eid:
            msg = {"draft": "Examination saved.", "publish": "Examination published.",
                   "schedule": "Examination scheduled for %s." % fmt_ts(data["start_at"])}[mode]
            self.app.toast(msg, "success")
            self.shell.navigate("exams")
        elif self.exam_id and mode != "draft":
            # The save succeeded but publishing was refused - continue editing the saved draft.
            self.exam = self.svc.exams.get(self.user, self.exam_id)

    def cancel(self):
        if confirm(self, "Leave the builder", "Discard unsaved changes?", ok="Discard", kind="warning"):
            self.shell.navigate("exams")


# =============================================================================
# 5c. PAGES - submissions, grading (with audit), results, leaderboard, reports
# =============================================================================
def app_of(widget):
    """The QMSApp instance (Tk root) that owns any widget."""
    return widget._root()


def answer_card(parent, a, show_correct=True, marks_widget_factory=None):
    """Render one answered question in the order the student saw the options."""
    ok = a["selected"] is not None and a["selected"] == a["correct"]
    accent = C["success"] if ok else (C["danger"] if a["selected"] else C["warning"])
    card = tk.Frame(parent, bg=C["card"], highlightthickness=1,
                    highlightbackground=blend(C["border"], accent, 0.5) if show_correct else C["border"])
    card.pack(fill="x", pady=5, padx=(0, 8))
    tk.Frame(card, bg=accent if show_correct else C["primary"], width=4).pack(side="left", fill="y")
    body = tk.Frame(card, bg=C["card"])
    body.pack(side="left", fill="both", expand=True, padx=14, pady=12)
    head = tk.Frame(body, bg=C["card"])
    head.pack(fill="x")
    label(head, "QUESTION %d" % (a["position"] + 1), 11, "bold", C["primary"]).pack(side="left")
    if a.get("topic"):
        label(head, "  •  " + a["topic"], 11, color=C["muted"]).pack(side="left")
    if a.get("flagged"):
        Badge(head, "Marked for review", C["warning"]).pack(side="left", padx=8)
    status = "Correct" if ok else ("Incorrect" if a["selected"] else "Not answered")
    if show_correct:
        Badge(head, status, accent).pack(side="right")
    label(body, a["text"], 14, "bold", wraplength=760, justify="left").pack(anchor="w", pady=(4, 6))
    for slot, orig in enumerate(a["order"]):
        chosen, right = orig == a["selected"], orig == a["correct"]
        if show_correct and right:
            bg, border, fg = blend(C["card"], C["success"], 0.16), C["success"], C["success"]
        elif chosen:
            bg, border = blend(C["card"], C["danger"] if show_correct else C["primary"], 0.16), \
                C["danger"] if show_correct else C["primary"]
            fg = border
        else:
            bg, border, fg = C["bg2"], C["border"], C["muted"]
        row = tk.Frame(body, bg=bg, highlightthickness=1, highlightbackground=border)
        row.pack(fill="x", pady=2)
        label(row, chr(65 + slot), 12, "bold", fg).pack(side="left", padx=(12, 10), pady=6)
        label(row, a["options"][orig], 13, wraplength=600, justify="left").pack(side="left")
        tags = []
        if chosen:
            tags.append("Student's answer")
        if show_correct and right:
            tags.append("✔ Correct answer")
        if tags:
            label(row, "  •  ".join(tags), 11, "bold", fg).pack(side="right", padx=10)
    if show_correct and a.get("explanation"):
        label(body, "Explanation: " + a["explanation"], 12, color=C["muted"], wraplength=760,
              justify="left").pack(anchor="w", pady=(6, 0))
    foot = tk.Frame(body, bg=C["card"])
    foot.pack(fill="x", pady=(8, 0))
    if marks_widget_factory:
        marks_widget_factory(foot, a)
    elif a.get("awarded_marks") is not None:
        label(foot, "Marks: %s / %s" % (fmt_num(a["awarded_marks"]), fmt_num(a["max_marks"])), 12, "bold",
              C["cyan"]).pack(side="left")
    return card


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
                answer_card(sf.inner, a, show_correct=True)
        if r.get("feedback"):
            fb = Card(sf.inner, bg=C["card"])
            fb.pack(fill="x", pady=8, padx=(0, 8))
            label(fb.body, "INSTRUCTOR FEEDBACK", 11, "bold", C["purple"]).pack(anchor="w")
            label(fb.body, r["feedback"], 13, wraplength=760, justify="left").pack(anchor="w", pady=(4, 0))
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
            self.nb.add(fr, text=name)
        self.add_button("Close", self.close, "primary")
        self.add_button("Export Result (TXT)", self.export, "secondary", side="left")
        self.render()

    def render(self):
        self.r, self.answers = self.svc.grading.detail(self.user, self.result_id)
        r = self.r
        for w in self.summary.winfo_children():
            w.destroy()
        for tab in self.tabs:
            for w in tab.winfo_children():
                w.destroy()
        cells = [("Student", "%s\n%s" % (r["student_name"], r["student_number"] or "@" + r["student_username"]),
                  C["text"]),
                 ("Examination", "%s\nattempt %d" % (r["exam_title"][:30], r["attempt_number"]), C["text"]),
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
            label(cell, k.upper(), 10, "bold", C["muted"]).pack(anchor="w", padx=10, pady=(8, 0))
            label(cell, v, 13, "bold", col, justify="left").pack(anchor="w", padx=10, pady=(2, 8))
        label(self.summary, "Submitted %s  •  focus losses: %d  •  clock anomalies: %d%s" % (
            fmt_ts(r["submitted_at"]), r["focus_loss_count"], r.get("clock_anomalies") or 0,
            ("  •  last graded by %s on %s" % (r["grader_name"], fmt_ts(r["graded_at"])))
            if r.get("grader_name") else ""), 11, color=C["muted"], bg=C["bg2"]).grid(
            row=1, column=0, columnspan=6, sticky="w", pady=(6, 0))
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
        label(bottom, "Reason / comment *", 12, "bold", C["muted"], bg=C["bg2"]).pack(side="left")
        self.q_reason = Field(bottom, width=46)
        self.q_reason.pack(side="left", padx=8, fill="x", expand=True)
        Button(bottom, "Save Question Marks", self.save_question_marks, kind="primary").pack(side="right")
        sf = ScrollFrame(tab, bg=C["bg2"])
        sf.pack(fill="both", expand=True, pady=(8, 0))

        def marks_factory(foot, a):
            label(foot, "Awarded marks", 12, "bold", C["muted"]).pack(side="left")
            f = Field(foot, fmt_num(a["awarded_marks"]), width=6)
            f.pack(side="left", padx=8)
            label(foot, "of %s   (automatic: %s)" % (fmt_num(a["max_marks"]), fmt_num(a["auto_marks"])), 12,
                  color=C["muted"]).pack(side="left")
            for frac, txt in ((0, "0"), (0.5, "Half"), (1, "Full")):
                Button(foot, txt, lambda fl=f, v=frac * float(a["max_marks"]): fl.set(fmt_num(v)), kind="ghost",
                       font=F(11, "bold"), height=28, padx=10).pack(side="left", padx=2)
            self.mark_fields[a["id"]] = f
        for a in self.answers or []:
            answer_card(sf.inner, a, True, marks_factory)

    def _tab_overall(self):
        tab = self.tabs[1]
        r = self.r
        card = Card(tab)
        card.pack(fill="x", pady=(10, 0))
        label(card.body, "Set the overall score directly", 15, "bold").pack(anchor="w")
        label(card.body, "Use this for bonus marks or corrections. The value must be between 0 and %s."
              % fmt_num(r["total_marks"]), 12, color=C["muted"]).pack(anchor="w", pady=(2, 10))
        row = tk.Frame(card.body, bg=C["card"])
        row.pack(fill="x")
        label(row, "New score", 12, "bold", C["muted"]).pack(side="left")
        self.new_score = Field(row, fmt_num(r["final_score"]), width=8, on_change=self._preview_score)
        self.new_score.pack(side="left", padx=8)
        label(row, "/ %s" % fmt_num(r["total_marks"]), 13, "bold").pack(side="left")
        self.score_preview = label(row, "", 13, "bold", C["cyan"])
        self.score_preview.pack(side="left", padx=16)
        label(card.body, "Reason / comment *", 12, "bold", C["muted"]).pack(anchor="w", pady=(12, 4))
        self.s_reason = TextArea(card.body, height=3)
        self.s_reason.pack(fill="x")
        Button(card.body, "Save Revised Grade", self.save_score, kind="primary").pack(anchor="w", pady=(10, 0))
        self._preview_score()
        card2 = Card(tab)
        card2.pack(fill="x", pady=(12, 0))
        label(card2.body, "Restore the original automatic score", 15, "bold").pack(anchor="w")
        label(card2.body, "Original: %s / %s (%s). Per-question marks are restored too; the change is audited."
              % (fmt_num(r["auto_score"]), fmt_num(r["total_marks"]), r["auto_letter_grade"]), 12,
              color=C["muted"]).pack(anchor="w", pady=(2, 8))
        row2 = tk.Frame(card2.body, bg=C["card"])
        row2.pack(fill="x")
        self.r_reason = Field(row2, "Restored the original automatic score", width=46)
        self.r_reason.pack(side="left", fill="x", expand=True)
        Button(row2, "Restore Original", self.restore, kind="warning").pack(side="left", padx=8)
        Button(row2, "Mark as Reviewed (no change)", self.mark_reviewed, kind="secondary").pack(side="left")

    def _preview_score(self):
        try:
            v = float(self.new_score.get())
            total = float(self.r["total_marks"])
            if v < 0 or v > total:
                raise ValueError
            pct = v / total * 100
            self.score_preview.configure(text="→ %s  •  grade %s" % (fmt_pct(round(pct, 2)),
                                                                              letter_grade(pct)),
                                         fg=grade_color(letter_grade(pct)))
        except ValueError:
            self.score_preview.configure(text="Enter a number between 0 and %s" % fmt_num(self.r["total_marks"]),
                                         fg=C["danger"])

    def _tab_feedback(self):
        tab = self.tabs[2]
        card = Card(tab)
        card.pack(fill="both", expand=True, pady=(10, 0))
        label(card.body, "Feedback for the student", 15, "bold").pack(anchor="w")
        label(card.body, "Students see feedback and their grade only when the result is released.", 12,
              color=C["muted"]).pack(anchor="w", pady=(2, 8))
        self.feedback = TextArea(card.body, self.r["feedback"], height=8)
        self.feedback.pack(fill="both", expand=True)
        self.release = Toggle(card.body, "Release result & feedback to the student", bool(self.r["released"]))
        self.release.pack(anchor="w", pady=10)
        Button(card.body, "Save Feedback", self.save_feedback, kind="primary").pack(anchor="w")

    def _tab_history(self):
        rows = self.svc.grading.history(self.user, result_id=self.result_id)
        t = Table(self.tabs[3], [("adjusted_at", "When", 150, "w", fmt_ts_cell),
                                 ("adjustment_type", "Type", 130, "w",
                                  lambda v, r: {"question_marks": "Partial marks", "manual_score": "Manual score",
                                                "restore_original": "Restored original"}.get(v, v)),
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
              bg=C["bg2"]).pack(anchor="w", pady=(10, 6))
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
        marks = {aid: f.get() for aid, f in self.mark_fields.items()}
        value, ok = self._call(self.svc.grading.adjust_question_marks, self.user, self.result_id, marks,
                               self.q_reason.get())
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
        label(bar, "Examination", 12, "bold", C["muted"]).pack(side="left", padx=(0, 6))
        self.exam_cb = combo(bar, names, current, width=34, command=self.refresh)
        self.exam_cb.pack(side="left")
        label(bar, "Status", 12, "bold", C["muted"]).pack(side="left", padx=(14, 6))
        self.status_cb = combo(bar, ["All"] + list(GRADING_LABELS.values()), self.default_status, width=14,
                               command=self.refresh)
        self.status_cb.pack(side="left")
        self.search = self.search_box(bar, "Search", self.refresh, width=20)
        self.search.pack(side="left", padx=(14, 0))
        self.info = label(self, "", 12, color=C["muted"])
        self.info.pack(anchor="w", pady=(0, 6))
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
        self.info.configure(text="%d submission(s)  •  %d pending review  •  %d attempt(s) in progress "
                                 "right now" % (len(rows), pending, running))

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
        label(bar, "Examination", 12, "bold", C["muted"]).pack(side="left", padx=(0, 6))
        self.exam_cb = combo(bar, names, current, width=34, command=self.refresh)
        self.exam_cb.pack(side="left")
        label(bar, "Status", 12, "bold", C["muted"]).pack(side="left", padx=(14, 6))
        self.status_cb = combo(bar, ["All"] + list(GRADING_LABELS.values()), "All", width=14, command=self.refresh)
        self.status_cb.pack(side="left")
        self.search = self.search_box(bar, "Search", self.refresh, width=20)
        self.search.pack(side="left", padx=(14, 0))
        nb = ttk.Notebook(self, style="QMS.TNotebook")
        nb.pack(fill="both", expand=True)
        t1, t2 = tk.Frame(nb, bg=C["bg"]), tk.Frame(nb, bg=C["bg"])
        nb.add(t1, text="Results")
        nb.add(t2, text="Grade Adjustment History")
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
        label(bar, "Examination", 12, "bold", C["muted"]).pack(side="left", padx=(0, 6))
        self.exam_cb = combo(bar, list(self.exam_map), list(self.exam_map)[0], width=40, command=self.refresh)
        self.exam_cb.pack(side="left")
        if self.user["role"] != "student":
            Button(bar, "Export CSV", self.export, kind="secondary", icon="⇩").pack(side="right")
        label(bar, "Ties share a rank (same percentage and score).", 11, color=C["muted"]).pack(side="left", padx=12)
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


class ReportsPage(Page):
    page_title = "Reports & Exports"

    def build(self):
        bar = self.toolbar()
        self.exam_map = exam_choices(self, "(choose an examination)")
        label(bar, "Examination for exam-specific reports", 12, "bold", C["muted"]).pack(side="left", padx=(0, 8))
        self.exam_cb = combo(bar, list(self.exam_map), list(self.exam_map)[0], width=40)
        self.exam_cb.pack(side="left")
        Button(bar, "Open Exports Folder", self.open_folder, kind="secondary", icon="▤").pack(side="right")
        sf = ScrollFrame(self, bg=C["bg"])
        sf.pack(fill="both", expand=True)
        grid = tk.Frame(sf.inner, bg=C["bg"])
        grid.pack(fill="x", padx=(0, 8))
        for i in range(3):
            grid.grid_columnconfigure(i, weight=1, uniform="rep")
        u = self.user
        R = self.svc.reports
        reports = [
            ("CSV", "Student results", "Every result you can see, with auto and final scores.",
             lambda: R.student_results(u)),
            ("CSV", "Examination results", "All submissions for the selected examination.",
             lambda: R.exam_results(u, self._exam())),
            ("CSV", "Leaderboard", "Ranking for the selected examination (or overall).",
             lambda: R.leaderboard(u, self._exam())),
            ("CSV", "Instructor examination statistics", "Per-exam attempts, averages, pass rate, focus losses.",
             lambda: R.instructor_statistics(u)),
            ("CSV", "Grade adjustment history", "Complete audit trail of manual grade changes.",
             lambda: R.adjustments(u, self._exam())),
            ("TXT", "Examination summary", "Readable summary with question performance and results.",
             lambda: R.exam_summary_txt(u, self._exam())),
            ("TXT", "Individual student result", "Pick a submission and export its full result sheet.",
             self._pick_result),
            ("TXT", "General performance report", "Averages, pass rate and grade distribution.",
             lambda: R.performance_txt(u)),
        ]
        if u["role"] == "admin":
            reports.append(("CSV", "Activity logs", "The complete audit log of system actions.",
                            lambda: R.activity_logs(u)))
        for i, (fmt, title, desc, fn) in enumerate(reports):
            card = Card(grid, pad=16)
            card.grid(row=i // 3, column=i % 3, sticky="nsew", padx=(0 if i % 3 == 0 else 12, 0), pady=(0, 12))
            Badge(card.body, fmt, C["cyan"] if fmt == "CSV" else C["purple"]).pack(anchor="w")
            label(card.body, title, 15, "bold").pack(anchor="w", pady=(8, 2))
            label(card.body, desc, 12, color=C["muted"], wraplength=260, justify="left").pack(anchor="w")
            Button(card.body, "Export", lambda f=fn: self.export(f), kind="primary", icon="⇩",
                   font=F(12, "bold"), height=34).pack(anchor="w", pady=(12, 0))
        self.section(sf.inner, "Recent exports", EXPORT_DIR)
        self.recent = Table(sf.inner, [("name", "File", 380), ("size", "Size", 90, "e"),
                                       ("modified", "Created", 170)], height=7,
                            on_open=lambda r: open_path(r["path"]), empty="No exports yet.")
        self.recent.pack(fill="x", padx=(0, 8))
        self.action_bar(sf.inner, [("Open Selected File", self.open_file, "secondary")])
        self.refresh_files()

    def _exam(self):
        return self.exam_map.get(self.exam_cb.var.get())

    def _pick_result(self):
        rows = self.svc.grading.list_results(self.user, exam_id=self._exam())
        if not rows:
            raise QMSError("There are no results to export.")
        dlg = Modal(self, "Choose a result", width=760, height=520, subtitle="Double-click a submission to export it.")
        chosen = {}
        t = Table(dlg.body, SUBMISSION_COLUMNS[:6] + [SUBMISSION_COLUMNS[8], SUBMISSION_COLUMNS[10]], height=12,
                  on_open=lambda r: (chosen.update(r=r), dlg.close(True)))
        t.pack(fill="both", expand=True)
        t.set_rows(rows)
        dlg.add_button("Export", lambda: (chosen.update(r=t.selected()), dlg.close(True)) if t.selected() else None,
                       "primary")
        dlg.add_button("Cancel", dlg.close)
        if dlg.show() and chosen.get("r"):
            return self.svc.reports.student_result_txt(self.user, chosen["r"]["id"])
        return None

    def export(self, fn):
        path = self.run(fn)
        if isinstance(path, str):
            self.app.toast("Saved %s" % os.path.basename(path), "success", "Report exported")
            self.refresh_files()

    def refresh_files(self):
        rows = []
        if os.path.isdir(EXPORT_DIR):
            for name in os.listdir(EXPORT_DIR):
                p = os.path.join(EXPORT_DIR, name)
                if os.path.isfile(p):
                    st = os.stat(p)
                    rows.append({"name": name, "path": p, "size": "%.1f KB" % (st.st_size / 1024.0),
                                 "modified": datetime.fromtimestamp(st.st_mtime).strftime("%d %b %Y, %H:%M:%S"),
                                 "mt": st.st_mtime})
        rows.sort(key=lambda r: -r["mt"])
        self.recent.set_rows(rows[:30], key="name")

    def open_folder(self):
        os.makedirs(EXPORT_DIR, exist_ok=True)
        if not open_path(EXPORT_DIR):
            alert(self, "Exports folder", "Your reports are saved in:\n%s" % EXPORT_DIR)

    def open_file(self):
        row = self.need(self.recent, "a file")
        if row and not open_path(row["path"]):
            alert(self, "Open file", "The file is saved at:\n%s" % row["path"])


class LogsPage(Page):
    page_title = "Activity Logs"

    def build(self):
        bar = self.toolbar()
        self.search = self.search_box(bar, "Search", self.refresh, width=20)
        self.search.pack(side="left")
        label(bar, "User", 12, "bold", C["muted"]).pack(side="left", padx=(12, 6))
        self.user_f = Field(bar, width=12, on_change=self._debounce)
        self.user_f.pack(side="left")
        label(bar, "Role", 12, "bold", C["muted"]).pack(side="left", padx=(12, 6))
        self.role_cb = combo(bar, ("All", "Admin", "Instructor", "Student", "System", "Unknown"), "All", width=10,
                             command=self.refresh)
        self.role_cb.pack(side="left")
        label(bar, "Action", 12, "bold", C["muted"]).pack(side="left", padx=(12, 6))
        self.action_cb = combo(bar, ["All"] + self.svc.logs.actions(self.user), "All", width=20, command=self.refresh)
        self.action_cb.pack(side="left")
        self.table = Table(self, [("id", "ID", 56, "center"), ("created_at", "Time", 150, "w", fmt_ts_cell),
                                  ("username", "User", 120), ("role", "Role", 90), ("action", "Action", 180),
                                  ("record_type", "Record", 80),
                                  ("record_id", "Record ID", 76, "center"), ("details", "Details", 360)], height=15)
        self.table.pack(fill="both", expand=True)
        self.count = label(self, "", 12, color=C["muted"])
        self.count.pack(anchor="w", pady=(6, 0))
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
            self.count.configure(text="Showing %d most recent matching entries" % len(rows))

    def export(self):
        path = self.run(lambda: self.svc.reports.activity_logs(self.user, self._rows(100000)))
        if path:
            self.app.toast("Saved %s" % os.path.basename(path), "success", "CSV exported")


# ---------------------------------------------------------------- settings / profile
class PreferencesCard(Card):
    """Per-user personalisation (theme, motion, notifications)."""

    def __init__(self, master, page):
        super().__init__(master)
        self.page = page
        prefs = page.svc.settings.user_prefs(page.user["id"])
        page.section(self.body, "Appearance & notifications", "Saved for your account on this database.")
        f = self.form = Form(self.body, 2, bg=C["card"])
        f.pack(fill="x")
        f.combo("theme", "Colour theme", list(PALETTES), prefs["theme"] if prefs["theme"] in PALETTES
                else "Midnight Blue")
        f.combo("toast_duration", "Notification duration (seconds)", ("2.5", "3.5", "5", "8"),
                prefs["toast_duration"] if prefs["toast_duration"] in ("2.5", "3.5", "5", "8") else "3.5")
        f.toggle("reduced_motion", "Reduced motion (turn off animations)", prefs["reduced_motion"] == "1",
                 hint="Recommended on slow computers or for motion sensitivity")
        f.newline()
        f.toggle("toast_success", "Show success notifications", prefs["toast_success"] == "1")
        f.toggle("toast_info", "Show information notifications", prefs["toast_info"] == "1",
                 hint="Warnings and errors are always shown")
        Button(self.body, "Save & Apply", self.save, kind="primary").pack(anchor="w", pady=(10, 0))

    def save(self):
        v = self.form.values()
        try:
            for key in USER_PREF_DEFAULTS:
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
        self.meter_lbl.pack(anchor="w")
        Button(self.body, "Update Password", self.save, kind="primary").pack(anchor="w", pady=(10, 0))

    def _strength(self):
        pw = self.form.get("new")
        score = sum([len(pw) >= 8, len(pw) >= 12, bool(re.search(r"[a-z]", pw) and re.search(r"[A-Z]", pw)),
                     bool(re.search(r"\d", pw)), bool(re.search(r"[^A-Za-z0-9]", pw))])
        names = ["Very weak", "Weak", "Fair", "Good", "Strong", "Excellent"]
        cols = [C["danger"], C["danger"], C["warning"], C["warning"], C["success"], C["success"]]
        self.meter.set(score / 5.0, color=cols[score])
        self.meter_lbl.configure(text="Password strength: %s" % names[score], fg=cols[score])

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
        av.pack(side="left")
        av.create_oval(4, 4, 80, 80, fill=blend(C["card"], C["purple"], 0.5), outline=C["purple"], width=2)
        av.create_text(42, 42, text=initials(u["full_name"]), fill="#FFFFFF", font=F(26, "bold"))
        info = tk.Frame(row, bg=C["card"])
        info.pack(side="left", padx=18)
        label(info, ("%s %s" % (u.get("title") or "", u["full_name"])).strip() if u["role"] == "instructor"
              else u["full_name"], 22, "bold").pack(anchor="w")
        label(info, "@%s  •  %s" % (u["username"], ROLE_LABELS[u["role"]]), 13, color=C["cyan"]).pack(anchor="w")
        extra = ["Member since %s" % fmt_ts(u["created_at"]), "Last login %s" % fmt_ts(u["last_login"])]
        if u["role"] == "student" and u["student_number"]:
            extra.insert(0, "Student No. %s" % u["student_number"])
        if u["role"] == "instructor" and u.get("department"):
            extra.insert(0, u["department"])
        label(info, "   •   ".join(extra), 12, color=C["muted"]).pack(anchor="w", pady=(4, 0))
        edit = Card(root)
        edit.pack(fill="x", pady=(12, 0), padx=(0, 8))
        self.section(edit.body, "Personal information")
        self.form = Form(edit.body, 2, bg=C["card"])
        self.form.pack(fill="x")
        self.form.entry("full_name", "Full name", u["full_name"])
        self.form.entry("email", "Email", u["email"])
        Button(edit.body, "Save Profile", self.save_profile, kind="primary").pack(anchor="w", pady=(8, 0))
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
        Button(sysc.body, "Save System Settings", self.save_system, kind="primary").pack(anchor="w", pady=(8, 0))
        PasswordCard(root, self).pack(fill="x", pady=(12, 0), padx=(0, 8))
        info = Card(root)
        info.pack(fill="x", pady=(12, 0), padx=(0, 8))
        self.section(info.body, "Application & database information")
        size = os.path.getsize(DB_PATH) / 1024.0 if os.path.exists(DB_PATH) else 0
        facts = [("Application", "%s %s - %s" % (APP_NAME, APP_VERSION, APP_SUBTITLE)),
                 ("Python", "%s (%s)" % (platform.python_version(), platform.system())),
                 ("Tk version", str(tk.TkVersion)), ("SQLite", sqlite3.sqlite_version),
                 ("Database file", DB_PATH), ("Database size", "%.1f KB  •  schema v%d" % (size, SCHEMA_VERSION)),
                 ("Exports folder", EXPORT_DIR), ("Log file", LOG_PATH)]
        grid = tk.Frame(info.body, bg=C["card"])
        grid.pack(fill="x")
        for i, (k, v) in enumerate(facts):
            label(grid, k, 12, "bold", C["muted"]).grid(row=i, column=0, sticky="w", pady=2)
            label(grid, v, 12).grid(row=i, column=1, sticky="w", padx=16, pady=2)
        counts = "   ".join("%s: %d" % (n, c) for n, c in self.svc.db.table_counts() if not n.startswith("legacy"))
        label(info.body, counts, 11, color=C["muted"], wraplength=900, justify="left").pack(anchor="w", pady=(10, 0))
        acts = tk.Frame(info.body, bg=C["card"])
        acts.pack(anchor="w", pady=(10, 0))
        Button(acts, "Back Up Database", self.backup, kind="secondary", icon="⇩").pack(side="left")
        Button(acts, "Open Exports Folder", self.open_exports, kind="secondary").pack(side="left", padx=8)
        lim = Card(root)
        lim.pack(fill="x", pady=(12, 0), padx=(0, 8))
        self.section(lim.body, "Examination integrity - honest limitations")
        label(lim.body, "• QMS PRO randomizes questions and options, enforces attempt limits, prevents duplicate "
                        "submissions, hides answers during attempts and logs focus changes.\n"
                        "• It runs locally and uses this computer's clock. Clock roll-backs during an open exam "
                        "are detected and logged, but there is no trusted server time.\n"
                        "• Tkinter cannot prevent screenshots, a second device, operating-system tools or other "
                        "outside help. Focus events are indicators for review, not proof.",
              12, color=C["muted"], justify="left", wraplength=900).pack(anchor="w")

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
        os.makedirs(EXPORT_DIR, exist_ok=True)
        if not open_path(EXPORT_DIR):
            alert(self, "Exports folder", "Reports and backups are saved in:\n%s" % EXPORT_DIR)

    def backup(self):
        os.makedirs(EXPORT_DIR, exist_ok=True)
        target = os.path.join(EXPORT_DIR, "qms_backup_%s.db" % now_dt().strftime("%Y%m%d_%H%M%S"))
        try:
            self.svc.db.backup(target)
        except sqlite3.Error:
            log.exception("Backup failed")
            self.app.toast("The backup could not be created.", "error")
            return
        self.svc.logs.log(self.user, "DATABASE_BACKUP", None, None, os.path.basename(target))
        self.app.toast("Backup saved as %s" % os.path.basename(target), "success")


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
            ("Available examinations", s["available"], "▶", C["primary"]),
            ("Completed examinations", s["completed"], "✔", C["success"]),
            ("Pending (not started)", s["pending"], "⏳", C["warning"]),
            ("Average score", s["avg"], "★", C["cyan"], {"suffix": "%", "decimals": 1}),
            ("Latest result", latest["percentage"] if latest else 0, "◆",
             grade_color(latest["letter_grade"]) if latest else C["muted"],
             {"suffix": "%", "decimals": 1, "sub": ("%s • grade %s" % (latest["exam_title"][:22],
                                                                            latest["letter_grade"]))
              if latest else "No released results yet"}),
        ], columns=5)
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
            label(nt.body, "You're all caught up.", 12, color=C["muted"]).pack(anchor="w")
        for n in notes:
            col = C[{"success": "success", "warning": "warning"}.get(n["kind"], "primary")]
            box = tk.Frame(nt.body, bg=C["card"])
            box.pack(fill="x", pady=3)
            tk.Frame(box, bg=col, width=3).pack(side="left", fill="y")
            label(box, "%s\n%s" % (n["title"], fmt_ts(n["created_at"])), 12, justify="left").pack(side="left",
                                                                                                 padx=8)
        Button(nt.body, "Open all notifications", self.shell.show_notifications, kind="ghost",
               font=F(12, "bold")).pack(anchor="w", pady=(8, 0))

    def _resume_banner(self, root, running):
        box = tk.Frame(root, bg=blend(C["bg"], C["warning"], 0.12), highlightthickness=2,
                       highlightbackground=C["warning"])
        box.pack(fill="x", pady=(0, 14))
        left = self.svc.attempts.remaining_seconds(running)
        label(box, "⏱  Examination in progress: %s (%s)" % (running["title"], running["course_code"]), 15, "bold",
              C["warning"]).pack(side="left", padx=16, pady=14)
        label(box, "%s remaining - the timer keeps running." % fmt_clock(left), 12, color=C["text"]).pack(side="left")
        Button(box, "Resume Examination", lambda: self.app.open_exam(running["id"]), kind="warning",
               icon="▶").pack(side="right", padx=16)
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
        Badge(top, exam["category"], C["purple"]).pack(side="left")
        st = exam["eff_status"]
        Badge(top, "In progress" if exam["running_attempt"] else STATUS_LABELS[st],
              C["warning"] if exam["running_attempt"] else status_color(st)).pack(side="right")
        label(body, exam["title"], 17, "bold", wraplength=440, justify="left").pack(anchor="w", pady=(10, 0))
        label(body, "%s  •  %s  •  %s" % (exam["course_code"], exam["course_name"], exam["creator_name"]),
              12, color=C["cyan"]).pack(anchor="w")
        if exam["description"]:
            label(body, exam["description"][:180], 12, color=C["muted"], wraplength=440, justify="left").pack(
                anchor="w", pady=(6, 0))
        meta = tk.Frame(body, bg=C["card"])
        meta.pack(fill="x", pady=(10, 0))
        for icon, text in (("⏱", "%d min" % exam["duration_minutes"]), ("?", "%d questions" % exam["question_count"]),
                           ("★", "%s marks" % fmt_num(exam["total_marks"])),
                           ("↻", "%d / %d attempts" % (exam["attempts_used"], exam["max_attempts"]))):
            chip = tk.Frame(meta, bg=C["bg2"])
            chip.pack(side="left", padx=(0, 6))
            label(chip, "%s %s" % (icon, text), 11, "bold", C["muted"]).pack(padx=8, pady=4)
        if exam["end_at"] or exam["start_at"]:
            label(body, "Window: %s" % fmt_window(None, exam), 11, color=C["muted"]).pack(anchor="w", pady=(8, 0))
        foot = tk.Frame(body, bg=C["card"])
        foot.pack(fill="x", pady=(12, 0))
        if exam["running_attempt"]:
            Button(foot, "Resume Examination", lambda: page.app.open_exam(exam["running_attempt"]), kind="warning",
                   icon="▶").pack(side="left")
        else:
            b = Button(foot, "View & Start", self.open, kind="primary", icon="▶")
            b.pack(side="left")
            b.set_enabled(exam["can_start"])
            if not exam["can_start"]:
                label(foot, exam["reason"], 12, color=C["warning"]).pack(side="left", padx=10)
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
              color=C["muted"]).pack(side="left")
        Button(bar, "Refresh", self.refresh, kind="secondary", icon="↻").pack(side="right")
        self.sf = ScrollFrame(self, bg=C["bg"])
        self.sf.pack(fill="both", expand=True)
        self.refresh()

    def refresh(self):
        for w in self.sf.inner.winfo_children():
            w.destroy()
        self.svc.attempts.finalize_expired(student_id=self.user["id"])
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
            c.pack(side="left", fill="x", expand=True, padx=(0, 6))
            label(c, k.upper(), 10, "bold", C["muted"]).pack(anchor="w", padx=10, pady=(8, 0))
            label(c, str(v), 14, "bold").pack(anchor="w", padx=10, pady=(0, 8))
        if exam["description"]:
            label(box, exam["description"], 13, wraplength=640, justify="left", bg=C["bg2"]).pack(anchor="w",
                                                                                                 pady=(0, 10))
        label(box, "INSTRUCTIONS", 11, "bold", C["cyan"], bg=C["bg2"]).pack(anchor="w")
        label(box, exam["instructions"] or "No special instructions.", 13, wraplength=640, justify="left",
              bg=C["bg2"]).pack(anchor="w", pady=(4, 12))
        label(box, "RULES", 11, "bold", C["cyan"], bg=C["bg2"]).pack(anchor="w")
        rules = ["The timer starts as soon as you press Start and keeps running even if you close the window.",
                 "Your answers are saved automatically every time you select an option.",
                 "When time runs out your examination is submitted %s." % (
                     "automatically" if exam["auto_submit"] else "- answers lock and you must press Submit"),
                 "You can move between questions and mark questions for review."]
        if exam["focus_monitoring"]:
            rules.append("Focus monitoring is ON: leaving the examination window is recorded and reported to "
                         "your instructor.")
        if exam["end_at"]:
            rules.append("The examination window closes on %s; your time cannot extend beyond it."
                         % fmt_ts(exam["end_at"]))
        for r in rules:
            label(box, "•  " + r, 12, color=C["text"], wraplength=640, justify="left", bg=C["bg2"]).pack(
                anchor="w", pady=1)
        self.agree = Toggle(box, "I have read and understood the instructions", False, command=self._sync)
        self.agree.pack(anchor="w", pady=(14, 0))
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
        self.svc.attempts.finalize_expired(student_id=self.user["id"])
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
                                  ("passed", "Outcome", 120, "w", lambda v, r: "Pending release" if not r["released"]
                                   else ("Passed" if v else "Not passed")),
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


class ResultRevealDialog(Modal):
    """Animated result reveal: gauge, counter, grade pop and confetti on success."""

    def __init__(self, parent, r, can_review=False):
        super().__init__(parent, "Your Result", width=600, subtitle="%s  •  %s" % (r["exam_title"],
                                                                                         r["course_code"]))
        self.r = r
        self.cv = tk.Canvas(self.body, width=550, height=270, bg=C["bg2"], highlightthickness=0)
        self.cv.pack()
        grid = tk.Frame(self.body, bg=C["bg2"])
        grid.pack(fill="x", pady=(6, 0))
        for i, (k, v) in enumerate((("Score", "%s / %s" % (fmt_num(r["final_score"]), fmt_num(r["total_marks"]))),
                                    ("Correct", "%d of %d" % (r["correct_count"], r["question_count"])),
                                    ("Attempt", str(r["attempt_number"])), ("Submitted", fmt_ts(r["submitted_at"])))):
            c = tk.Frame(grid, bg=C["card"], highlightthickness=1, highlightbackground=C["border"])
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 6, 0))
            grid.grid_columnconfigure(i, weight=1, uniform="res")
            label(c, k.upper(), 10, "bold", C["muted"]).pack(anchor="w", padx=10, pady=(8, 0))
            label(c, v, 13, "bold").pack(anchor="w", padx=10, pady=(0, 8))
        if r.get("feedback"):
            fb = tk.Frame(self.body, bg=C["card"], highlightthickness=1, highlightbackground=C["purple"])
            fb.pack(fill="x", pady=(10, 0))
            label(fb, "INSTRUCTOR FEEDBACK", 10, "bold", C["purple"]).pack(anchor="w", padx=12, pady=(8, 0))
            label(fb, r["feedback"], 12, wraplength=520, justify="left").pack(anchor="w", padx=12, pady=(2, 10))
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
        cx, cy, rad = 275, 130, 98
        pct = float(r["percentage"]) * self.p
        col = grade_color(r["letter_grade"])
        cv.create_oval(cx - rad, cy - rad, cx + rad, cy + rad, outline=C["border"], width=14, tags="gauge")
        if pct > 0.2:
            cv.create_arc(cx - rad, cy - rad, cx + rad, cy + rad, start=90, extent=-3.5999 * pct, style="arc",
                          outline=col, width=14, tags="gauge")
        cv.create_text(cx, cy - 12, text=fmt_pct(round(pct, 1)), fill=C["text"], font=F(34, "bold"), tags="gauge")
        if self.p >= 1:
            cv.create_text(cx, cy + 30, text="Grade %s" % r["letter_grade"], fill=col, font=F(20, "bold"),
                           tags="gauge")
            cv.create_text(cx, cy + 118, text="✔  PASSED" if r["passed"] else "NOT PASSED  •  keep going!",
                           fill=C["success"] if r["passed"] else C["danger"], font=F(15, "bold"), tags="gauge")

    def _done(self):
        if self.r["passed"]:
            Confetti(self.cv)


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
    def __init__(self, master, slot, text, on_pick):
        super().__init__(master, bg=C["card"], highlightthickness=2, highlightbackground=C["border"], cursor="hand2")
        self.slot = slot
        self.selected = self.hover = self.locked = False
        self.badge = tk.Canvas(self, width=36, height=36, bg=C["card"], highlightthickness=0)
        self.badge.pack(side="left", padx=14, pady=12)
        self.lbl = tk.Label(self, text=text, font=F(15), fg=C["text"], bg=C["card"], justify="left", anchor="w",
                            wraplength=700)
        self.lbl.pack(side="left", fill="x", expand=True, padx=(0, 14), pady=10)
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
        self.anchor_time, self.anchor_mono = self.view["last_heartbeat"], time.monotonic()
        self.last_beat = time.monotonic()
        self.total_seconds = max(1.0, (self.deadline - self.view["started"]).total_seconds())
        self.finished = self.submitting = self.timeup = False
        self.warned5 = self.warned1 = False
        self.has_focus = True
        self.focus_job = None
        self.focus_count = self.view["focus_loss_count"]
        self.title("%s - %s (Examination in progress)" % (APP_NAME, self.view["title"]))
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
        for key, fn in (("<Left>", lambda e: self.go(-1)), ("<Right>", lambda e: self.go(1)),
                        ("<Key-f>", lambda e: self.toggle_flag())):
            self.bind(key, fn)
        for n in range(4):
            self.bind("<Key-%d>" % (n + 1), lambda e, k=n: self.pick(k))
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
        left.pack(side="left", padx=24, pady=12)
        label(left, "%s  •  %s" % (v["course_code"], v["course_name"]), 12, "bold", C["cyan"]).pack(anchor="w")
        label(left, v["title"], 20, "bold").pack(anchor="w")
        label(left, "Candidate: %s  •  attempt %d" % (v["student_name"], v["attempt_number"]), 12,
              color=C["muted"]).pack(anchor="w")
        right = tk.Frame(head, bg=C["bg2"])
        right.pack(side="right", padx=24, pady=8)
        self.ring = Ring(right, size=84, thickness=7, bg=C["bg2"])
        self.ring.pack(side="right")
        tbox = tk.Frame(right, bg=C["bg2"])
        tbox.pack(side="right", padx=12)
        label(tbox, "TIME REMAINING", 10, "bold", C["muted"]).pack(anchor="e")
        self.time_lbl = label(tbox, "--:--", 26, "bold")
        self.time_lbl.pack(anchor="e")
        self.deadline_lbl = label(tbox, "Ends at %s" % self.deadline.strftime("%H:%M:%S"), 11, color=C["muted"])
        self.deadline_lbl.pack(anchor="e")
        mid = tk.Frame(head, bg=C["bg2"])
        mid.pack(side="right", padx=30)
        self.progress_lbl = label(mid, "", 12, "bold", C["muted"])
        self.progress_lbl.pack(anchor="w")
        self.progress = ProgressBar(mid, height=8, width=240)
        self.progress.pack(anchor="w", pady=(6, 6))
        self.focus_lbl = label(mid, "", 12, "bold", C["muted"])
        self.focus_lbl.pack(anchor="w")
        self._update_focus_label()
        self.banner = tk.Frame(self, bg=C["bg"])
        self.banner_lbl = tk.Label(self.banner, text="", font=F(14, "bold"), fg="#FFFFFF", bg=C["bg"], pady=8)
        self.banner_lbl.pack(fill="x")
        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=24, pady=18)
        side = tk.Frame(body, bg=C["card"], width=330, highlightthickness=1, highlightbackground=C["border"])
        side.pack(side="right", fill="y", padx=(18, 0))
        side.pack_propagate(False)
        label(side, "Question navigator", 15, "bold").pack(anchor="w", padx=18, pady=(16, 8))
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
            row.pack(anchor="w", pady=1)
            sw_ = tk.Canvas(row, width=16, height=16, bg=C["card"], highlightthickness=0)
            sw_.pack(side="left")
            sw_.create_rectangle(2, 2, 14, 14, fill=col, outline=outline, width=2)
            label(row, text, 12, color=C["muted"]).pack(side="left", padx=6)
        self.counts_lbl = label(side, "", 12, "bold", C["text"], justify="left")
        self.counts_lbl.pack(anchor="w", padx=18, pady=(8, 8))
        self.submit_btn = Button(side, "Submit Examination", self.request_submit, kind="success", width=294,
                                 height=46, icon="✔")
        self.submit_btn.pack(padx=18, pady=(0, 18))
        main = tk.Frame(body, bg=C["bg"])
        main.pack(side="left", fill="both", expand=True)
        self.q_holder = tk.Frame(main, bg=C["bg"])
        self.q_holder.pack(fill="both", expand=True)
        nav = tk.Frame(main, bg=C["bg"])
        nav.pack(fill="x", pady=(12, 0))
        self.prev_btn = Button(nav, "Previous", lambda: self.go(-1), kind="secondary", icon="←", width=140)
        self.prev_btn.pack(side="left")
        self.flag_btn = Button(nav, "Mark for Review", self.toggle_flag, kind="secondary", icon="⚑", width=200)
        self.flag_btn.pack(side="left", padx=10)
        self.clear_btn = Button(nav, "Clear Answer", self.clear_answer, kind="ghost", width=140)
        self.clear_btn.pack(side="left")
        self.next_btn = Button(nav, "Next  →", lambda: self.go(1), kind="primary", width=140)
        self.next_btn.pack(side="right")
        self.saved_lbl = label(nav, "Answers are saved automatically", 11, color=C["muted"])
        self.saved_lbl.pack(side="right", padx=16)

    # -------------------------------------------------------------- questions
    def show_question(self, index, animate=True):
        if not self.items:
            return
        direction = 1 if index >= self.idx else -1
        self.idx = max(0, min(index, len(self.items) - 1))
        item = self.items[self.idx]
        for w in self.q_holder.winfo_children():
            w.destroy()
        card = tk.Frame(self.q_holder, bg=C["bg"])
        top = tk.Frame(card, bg=C["bg"])
        top.pack(fill="x")
        label(top, "QUESTION %d OF %d" % (self.idx + 1, len(self.items)), 13, "bold", C["primary"]).pack(side="left")
        Badge(top, "%s mark(s)" % fmt_num(item["marks"]), C["cyan"]).pack(side="right")
        if item.get("topic"):
            Badge(top, item["topic"], C["purple"]).pack(side="right", padx=6)
        if item["flagged"]:
            Badge(top, "⚑ Marked for review", C["warning"]).pack(side="right")
        self.q_lbl = label(card, item["text"], 19, "bold", wraplength=760, justify="left")
        self.q_lbl.pack(anchor="w", pady=(12, 18))
        self.option_cards = []
        for slot, (_letter, text, orig) in enumerate(item["options"]):
            oc = OptionCard(card, slot, text, self.pick)
            oc.pack(fill="x", pady=5)
            oc.set(item["selected"] == orig, locked=self.timeup)
            self.option_cards.append(oc)
        label(card, "Shortcuts: 1-4 select an answer  •  ← / → move  •  F mark for review", 11,
              color=blend(C["muted"], C["bg"], 0.35)).pack(anchor="w", pady=(10, 0))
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
        if slot >= len(item["options"]):
            return
        orig = item["options"][slot][2]
        if item["selected"] == orig:
            return
        if self._save(item, orig):
            item["selected"] = orig
            for oc in self.option_cards:
                oc.set(oc.slot == slot)
            self._refresh_nav()

    def clear_answer(self):
        item = self.items[self.idx] if self.items else None
        if not item or item["selected"] is None or self.timeup:
            return
        if self._save(item, None):
            item["selected"] = None
            for oc in self.option_cards:
                oc.set(False)
            self._refresh_nav()

    def _save(self, item, option):
        self.saved_lbl.configure(text="Saving...", fg=C["muted"])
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
        self.saved_lbl.configure(text="✔ Answer saved at %s" % now_dt().strftime("%H:%M:%S"),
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
        answered = sum(1 for it in self.items if it["selected"])
        flagged = sum(1 for it in self.items if it["flagged"])
        for i, (cv, it) in enumerate(zip(self.cells, self.items)):
            cv.delete("all")
            cur = i == self.idx
            if it["flagged"]:
                fill, outline, fg = blend(C["card"], C["warning"], 0.75), C["warning"], "#0B1120"
            elif it["selected"]:
                fill, outline, fg = C["primary"], C["primary"], "#FFFFFF"
            else:
                fill, outline, fg = C["bg2"], C["border"], C["muted"]
            if cur:
                round_rect(cv, 1, 1, 47, 43, 10, fill="", outline=C["cyan"], width=3)
            round_rect(cv, 5, 5, 43, 39, 8, fill=fill, outline=outline, width=1)
            cv.create_text(24, 22, text=str(i + 1), fill=fg, font=F(13, "bold"))
            if it["flagged"] and it["selected"]:
                cv.create_oval(35, 6, 42, 13, fill=C["primary"], outline="")
        total = len(self.items) or 1
        self.progress.set(answered / float(total), color=C["success"] if answered == total else C["primary"])
        self.progress_lbl.configure(text="Answered %d of %d" % (answered, len(self.items)))
        self.counts_lbl.configure(text="● Answered: %d\n○ Unanswered: %d\n⚑ Marked for review: %d" % (
            answered, len(self.items) - answered, flagged))

    # -------------------------------------------------------------- timer
    def effective_now(self):
        return max(now_dt(), self.anchor_time + timedelta(seconds=time.monotonic() - self.anchor_mono))

    def tick(self):
        if self.finished:
            return False
        mono = time.monotonic()
        if mono - self.last_beat >= 5:
            self.last_beat = mono
            try:
                _rem, eff = self.svc.attempts.heartbeat(self.student, self.attempt_id, mono - self.anchor_mono)
                self.anchor_time, self.anchor_mono = eff, mono
            except Exception:
                log.exception("Heartbeat failed")
        remaining = (self.deadline - self.effective_now()).total_seconds()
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
        self.banner_lbl.configure(text=text, bg=color, fg="#0B1120" if color == C["warning"] else "#FFFFFF")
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
            self.focus_lbl.configure(text="Focus monitoring off", fg=C["muted"])
            return
        col = C["warning"] if self.focus_count else C["success"]
        self.focus_lbl.configure(text="◉ Focus warnings: %d" % self.focus_count, fg=col)

    # -------------------------------------------------------------- submit / leave
    def request_submit(self):
        if self.finished or self.submitting:
            return
        unanswered = sum(1 for it in self.items if not it["selected"])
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
            self.svc.logs.log(self.student, "EXAM_LEFT", "attempt", self.attempt_id, "Window closed during attempt")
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
def navigation_for(role):
    if role == "admin":
        return [("overview", "⌂", "Overview", AdminOverviewPage),
                ("students", "◉", "Student Management", StudentsPage),
                ("instructors", "✦", "Instructor Management", InstructorsPage),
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
                ("create", "✚", "Create Examination", ExamBuilderPage),
                ("exams", "▣", "My Examinations", ExamsPage),
                ("questions", "☰", "Question Bank", QuestionBankPage),
                ("submissions", "✉", "Student Submissions", SubmissionsPage),
                ("grading", "✎", "Manual Grading", ManualGradingPage),
                ("grades", "◆", "Grade Management", ResultsPage),
                ("reports", "⇩", "Reports", ReportsPage),
                ("profile", "●", "Profile", ProfilePage)]
    return [("overview", "⌂", "Overview", StudentOverviewPage),
            ("available", "▶", "Available Examinations", AvailableExamsPage),
            ("myexams", "▤", "My Examinations", MyExamsPage),
            ("results", "✔", "My Results", MyResultsPage),
            ("leaderboard", "★", "Leaderboard", LeaderboardPage),
            ("profile", "●", "Profile", ProfilePage)]


class QMSApp(tk.Tk):
    def __init__(self, db_path=DB_PATH):
        super().__init__()
        self.withdraw()
        self.title("%s - %s" % (APP_NAME, APP_SUBTITLE))
        Fonts.init(self)
        self.db = Database(db_path)
        self.svc = None
        self.user = None
        self.prefs = dict(USER_PREF_DEFAULTS)
        self.screen = None
        self.exam_window = None
        self.configure(bg=C["bg"])
        self.style = ttk.Style(self)
        self.setup_styles()
        self.toasts = ToastManager(self, self.prefs_getter)
        self.report_callback_exception = self._tk_error
        self.bind_all("<MouseWheel>", self._wheel, add="+")
        self.bind_all("<Button-4>", self._wheel, add="+")
        self.bind_all("<Button-5>", self._wheel, add="+")
        self.protocol("WM_DELETE_WINDOW", self.quit_app)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(1400, sw - 60), min(860, sh - 90)
        self.geometry("%dx%d+%d+%d" % (w, h, max(0, (sw - w) // 2), max(0, (sh - h) // 3)))
        self.minsize(min(1100, sw - 40), min(680, sh - 80))
        self.deiconify()
        self.switch(lambda: SplashScreen(self, self.boot_steps(), self.show_login), fade=False)

    # -------------------------------------------------------------- startup
    def boot_steps(self):
        return [("Preparing workspace...", lambda: os.makedirs(EXPORT_DIR, exist_ok=True)),
                ("Connecting to the SQLite database...", self._connect),
                ("Applying schema and safe migrations...", self.db.migrate),
                ("Creating default accounts and sample questions...", self.db.seed),
                ("Starting services...", lambda: setattr(self, "svc", Services(self.db))),
                ("Finalising expired examination attempts...", lambda: self.svc.attempts.finalize_expired()),
                ("Loading interface...", lambda: None)]

    def _connect(self):
        try:
            created = self.db.connect()
        except sqlite3.Error:
            log.exception("Database connection failed")
            raise QMSError("The database file could not be opened. Check that the folder is writable.")
        log.info("Database %s (%s)", DB_PATH, "created" if created else "opened")

    def prefs_getter(self):
        return self.prefs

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
        self.apply_preferences(rebuild=False)
        self.switch(lambda: Shell(self, user, navigation_for(user["role"])))
        self.toast("Signed in as %s (%s)." % (user["full_name"], ROLE_LABELS[user["role"]]), "success",
                   "Login successful")
        if user["role"] == "student":
            self.svc.attempts.finalize_expired(student_id=user["id"])
            if self.svc.attempts.running_for_student(user):
                self.after(900, lambda: self.toast("You have an examination in progress. Resume it from the "
                                                   "Overview page - the timer is still running.", "warning",
                                                   "Examination in progress"))

    def logout(self):
        if not confirm(self, "Sign out", "Sign out of QMS PRO?", ok="Sign Out"):
            return
        self.svc.logs.log(self.user, "LOGOUT", "user", self.user["id"])
        self.user = None
        self.prefs = dict(USER_PREF_DEFAULTS)
        Motion.reduced = False
        apply_palette("Midnight Blue")
        self.setup_styles()
        self.show_login()

    def apply_preferences(self, rebuild=True):
        if not self.user:
            return
        self.prefs = self.svc.settings.user_prefs(self.user["id"])
        Motion.reduced = self.prefs.get("reduced_motion") == "1"
        apply_palette(self.prefs.get("theme", "Midnight Blue"))
        self.setup_styles()
        self.configure(bg=C["bg"])
        if rebuild and isinstance(self.screen, Shell):
            current = self.screen.current or "overview"
            self.switch(lambda: Shell(self, self.user, navigation_for(self.user["role"]), start=current), fade=False)

    def refresh_page(self):
        if isinstance(self.screen, Shell):
            self.screen.refresh()

    # -------------------------------------------------------------- exams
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
        self.withdraw()  # only the exam window stays visible during an attempt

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
        except sqlite3.Error:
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
            self.svc.logs.log(self.user, "APP_CLOSED", "user", self.user["id"])
        self.db.close()
        self.destroy()


def main():
    try:
        app = QMSApp()
        app.mainloop()
    except Exception:
        log.exception("Fatal error")
        print("QMS PRO stopped because of an unexpected error. See qms.log for details.")
        raise


if __name__ == "__main__":
    main()
