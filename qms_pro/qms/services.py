# -*- coding: utf-8 -*-
"""Business logic. Every public method that takes `actor` enforces permissions itself,
so the same rules apply to the desktop client (local mode) and the REST server."""
import re
import csv
import io
import json
import random
import unicodedata

from .core import (QMSError, ValidationError, PermissionDenied, AttemptClosed, ROLE_LABELS, STATUS_LABELS,
                   GRADING_LABELS, DIFFICULTIES, CATEGORIES, QUESTION_TYPES, OBJECTIVE_TYPES, FORM_MODES,
                   USERNAME_RE, EMAIL_RE, PasswordHasher, require_role, now_dt, now_str, to_str, parse_ts, fmt_ts,
                   fmt_num, letter_grade, clean, to_int, to_float, validate_password, generate_password, initials,
                   timedelta, log, APP_NAME, APP_VERSION, CFG)
from .db import DEFAULT_SETTINGS, DatabaseError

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
        from .msauth import MicrosoftConfig, verify_id_token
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
        from .importer import ocr_status
        from .msauth import MicrosoftConfig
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
        from .importer import ocr_status
        from .msauth import MicrosoftConfig
        return {"demo": self.settings.is_demo(), "microsoft": MicrosoftConfig.from_env().status(),
                "ocr": ocr_status()["available"], "version": APP_VERSION, "server_time": now_str()}


class Services:
    """Wires every service to one database."""
    remote = False

    def __init__(self, db):
        from .importer import ImportService
        from .reports import ReportService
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
