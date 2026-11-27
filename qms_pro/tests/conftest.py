# -*- coding: utf-8 -*-
"""Shared fixtures. Every service test runs on SQLite, and also on PostgreSQL when
QMS_TEST_PG_URL is set (e.g. postgresql://qms:qms@localhost/qms_test)."""
import os
import sys
import json

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from qms.core import CFG  # noqa: E402
from qms.db import Database  # noqa: E402
from qms.services import Services, jload  # noqa: E402

PG_URL = os.environ.get("QMS_TEST_PG_URL", "")
BACKENDS = ["sqlite"] + (["postgres"] if PG_URL else [])


def make_db(backend, tmp_path):
    CFG.set_data_dir(str(tmp_path))
    if backend == "postgres":
        import psycopg
        with psycopg.connect(PG_URL, autocommit=True) as conn:
            conn.execute("DROP SCHEMA public CASCADE")
            conn.execute("CREATE SCHEMA public")
        db = Database(url=PG_URL)
    else:
        db = Database(os.path.join(str(tmp_path), "qms.db"), url="")
    db.connect()
    db.migrate()
    db.seed()
    return db


@pytest.fixture(params=BACKENDS)
def svc(request, tmp_path):
    db = make_db(request.param, tmp_path)
    s = Services(db)
    yield s
    db.close()


class World:
    """A small university: 2 courses, 2 instructors, 3 students, verified questions."""

    def __init__(self, svc):
        self.svc = svc
        self.admin = svc.auth.login("Admin", "Admin12345")
        u = svc.users
        u.create(self.admin, "instructor", dict(username="dra", full_name="Instructor A", password="Doctor123",
                                                 email="a@uni.edu"))
        u.create(self.admin, "instructor", dict(username="drb", full_name="Instructor B", password="Doctor123",
                                                 email="b@uni.edu"))
        for name in ("alice", "bob", "carol"):
            u.create(self.admin, "student", dict(username=name, full_name=name.title() + " Student",
                                                  password="Student123"))
        self.dra = svc.auth.login("dra", "Doctor123")
        self.drb = svc.auth.login("drb", "Doctor123")
        self.alice = svc.auth.login("alice", "Student123")
        self.bob = svc.auth.login("bob", "Student123")
        self.carol = svc.auth.login("carol", "Student123")
        c = svc.courses
        self.ca = c.create(self.admin, {"code": "CSA101", "name": "Course A"})
        self.cb = c.create(self.admin, {"code": "CSB202", "name": "Course B"})
        c.set_instructors(self.admin, self.ca, [self.dra["id"]])
        c.set_instructors(self.admin, self.cb, [self.drb["id"]])
        c.enroll(self.admin, self.ca, [self.alice["id"], self.bob["id"]])
        c.enroll(self.admin, self.cb, [self.carol["id"]])

    def question(self, actor, course, qtype="mcq", correct=(1,), n_opts=4, marks=1, **extra):
        opts = [{"text": "Option %d" % i, "is_correct": i in correct} for i in range(n_opts)]
        if qtype == "tf":
            opts = [{"text": "True", "is_correct": 0 in correct}, {"text": "False", "is_correct": 1 in correct}]
        if qtype in ("short", "essay"):
            opts = []
        data = dict({"question_type": qtype, "question_text": "Question %s %s" % (qtype, extra.get("tag", "")),
                     "options": opts, "marks": marks}, **extra)
        return self.svc.questions.save(actor, None, data, course_id=course, verify=True)

    def exam(self, actor, course, qids, marks=None, **settings):
        data = dict(title="Exam %s" % course, course_id=course, category="Quiz", duration_minutes=30,
                    total_marks=sum(marks or [1] * len(qids)), pass_percentage=50, max_attempts=1,
                    randomize_questions=True, randomize_options=True, show_results=True, allow_review=True,
                    show_correct_answers=True, show_question_feedback=True, focus_monitoring=True, auto_submit=True)
        data.update(settings)
        return self.svc.exams.save(actor, None, data, list(zip(qids, marks or [1] * len(qids))), True, [])


@pytest.fixture
def world(svc):
    return World(svc)


def correct_keys(svc, attempt_id):
    """Map position -> correct option keys, read from the attempt snapshot (test helper only)."""
    out = {}
    for r in svc.db.query("SELECT position, question_snapshot FROM exam_answers WHERE attempt_id=?", (attempt_id,)):
        snap = jload(r["question_snapshot"], {})
        out[r["position"]] = (snap, [o["key"] for o in snap.get("options", []) if o.get("correct")])
    return out
