# -*- coding: utf-8 -*-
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

from .core import (CFG, SCHEMA_VERSION, QMSError, PasswordHasher, log, now_dt, now_str)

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
