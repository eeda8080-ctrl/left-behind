# -*- coding: utf-8 -*-
"""Authentication, role permissions, course isolation and student data isolation."""
import pytest

from qms.core import QMSError, PermissionDenied, ValidationError
from qms.msauth import MicrosoftConfig


def test_default_accounts_and_hashing(svc):
    admin = svc.auth.login("Admin", "Admin12345")
    student = svc.auth.login("student", "Student12345")   # usernames are case-insensitive
    assert admin["role"] == "admin" and student["role"] == "student"
    assert "password_hash" not in admin
    row = svc.db.one("SELECT password_hash FROM users WHERE username='Admin'")
    assert row["password_hash"].startswith("pbkdf2_sha256$") and "Admin12345" not in row["password_hash"]
    with pytest.raises(QMSError):
        svc.auth.login("Admin", "wrong")


def test_lockout_and_deactivation(world):
    svc = world.svc
    for _ in range(5):
        with pytest.raises(QMSError):
            svc.auth.login("bob", "nope")
    with pytest.raises(QMSError, match="Too many failed attempts"):
        svc.auth.login("bob", "Student123")
    svc.db.execute("UPDATE users SET locked_until=NULL WHERE username='bob'")
    svc.users.set_active(world.admin, world.bob["id"], False)
    with pytest.raises(QMSError, match="deactivated"):
        svc.auth.login("bob", "Student123")


def test_role_permissions(world):
    svc = world.svc
    with pytest.raises(PermissionDenied):
        svc.users.create(world.dra, "student", dict(username="x1", full_name="X One", password="abc12345"))
    with pytest.raises(PermissionDenied):
        svc.courses.create(world.dra, {"code": "HACK1", "name": "Nope"})
    with pytest.raises(PermissionDenied):
        svc.logs.list(world.alice)
    with pytest.raises(PermissionDenied):
        svc.questions.list(world.alice)
    with pytest.raises(PermissionDenied):
        svc.exams.list(world.alice)
    with pytest.raises(PermissionDenied):
        svc.stats.admin(world.dra)


def test_instructor_course_isolation(world):
    svc = world.svc
    qa = world.question(world.dra, world.ca)
    qb = world.question(world.drb, world.cb)
    exam_b = world.exam(world.drb, world.cb, [qb])
    # B's exam, questions, forms, monitor, statistics and results are invisible to A
    for call in (lambda: svc.exams.get(world.dra, exam_b), lambda: svc.exams.statistics(world.dra, exam_b),
                 lambda: svc.exams.monitor(world.dra, exam_b), lambda: svc.forms.forms(world.dra, exam_b),
                 lambda: svc.exams.publish(world.dra, exam_b), lambda: svc.questions.get(world.dra, qb)):
        with pytest.raises(QMSError):
            call()
    assert [e["id"] for e in svc.exams.list(world.dra)] == []
    assert qb not in [q["id"] for q in svc.questions.list(world.dra)]
    # A cannot create exams or questions in B's course, nor use B's questions
    with pytest.raises(PermissionDenied):
        world.exam(world.dra, world.cb, [qa])
    with pytest.raises(PermissionDenied):
        world.question(world.dra, world.cb)
    with pytest.raises(PermissionDenied):
        world.exam(world.dra, world.ca, [qb])
    # students listed to A are only those enrolled in A's courses
    names = {s["username"] for s in svc.users.list(world.dra, "student")}
    assert names == {"alice", "bob"}
    with pytest.raises(PermissionDenied):
        svc.users.get(world.dra, world.carol["id"])
    # B's submissions/grades stay private
    svc.exams.publish(world.drb, exam_b)
    att = svc.attempts.start(world.carol, exam_b)
    rid = svc.attempts.submit(world.carol, att)
    with pytest.raises(PermissionDenied):
        svc.grading.detail(world.dra, rid)
    with pytest.raises(PermissionDenied):
        svc.grading.set_score(world.dra, rid, 0, "not mine")
    assert svc.grading.list_results(world.dra) == []
    assert all(r["title"] != "Exam %s" % world.cb for r in svc.reports.dataset(world.dra, "exams")["rows"])
    # explicit authorisation by the administrator grants broader access
    svc.users.set_full_access(world.admin, world.dra["id"], True)
    dra_full = svc.auth.login("dra", "Doctor123")
    assert svc.grading.detail(dra_full, rid)[0]["id"] == rid


def test_student_isolation_and_enrollment(world):
    svc = world.svc
    q = world.question(world.dra, world.ca)
    exam = world.exam(world.dra, world.ca, [q])
    svc.exams.publish(world.dra, exam)
    # carol is not enrolled in course A: she cannot see or start the exam
    assert svc.exams.available_for_student(world.carol) == []
    with pytest.raises(ValidationError, match="not enrolled"):
        svc.attempts.start(world.carol, exam)
    a1 = svc.attempts.start(world.alice, exam)
    r1 = svc.attempts.submit(world.alice, a1)
    # bob cannot read alice's attempt or result
    with pytest.raises(PermissionDenied):
        svc.attempts.view(world.bob, a1)
    with pytest.raises(PermissionDenied):
        svc.attempts.save_answer(world.bob, a1, 0, None)
    with pytest.raises(PermissionDenied):
        svc.grading.detail(world.bob, r1)
    assert svc.grading.list_results(world.bob) == []
    assert all(r["student_id"] == world.alice["id"] for r in svc.grading.list_results(world.alice))
    # leaderboard for students hides other students' ids and only covers enrolled courses
    rows = svc.grading.leaderboard(world.bob, exam)
    assert all("student_id" not in r for r in rows if not r["is_me"])
    assert svc.grading.leaderboard(world.carol, exam) == []


def test_student_view_never_contains_answer_key(world):
    svc = world.svc
    q = world.question(world.dra, world.ca, correct=(2,))
    exam = world.exam(world.dra, world.ca, [q])
    svc.exams.publish(world.dra, exam)
    att = svc.attempts.start(world.alice, exam)
    view = svc.attempts.view(world.alice, att)
    text = repr(view)
    assert "correct" not in text and "accepted" not in text and "explanation" not in text
    assert all("correct" not in str(e) for e in svc.exams.available_for_student(world.alice))


def test_microsoft_optional(world):
    svc = world.svc
    assert MicrosoftConfig("", "").status()["configured"] is False
    # demo sign-in is refused outside the demo environment and never blocks password login
    with pytest.raises(PermissionDenied):
        svc.auth.login_microsoft_demo("a@uni.edu")
    with pytest.raises(QMSError):
        svc.auth.login_microsoft_token("not-a-token")
    assert svc.auth.login("Admin", "Admin12345")["role"] == "admin"
    # in the demo environment the simulated sign-in maps only to demo accounts
    svc.db.execute("UPDATE settings SET value='1' WHERE key='demo_environment'")
    with pytest.raises(PermissionDenied):
        svc.auth.login_microsoft_demo("a@uni.edu")       # real (non-demo) account
    svc.db.execute("UPDATE users SET is_demo=1 WHERE username='dra'")
    assert svc.auth.login_microsoft_demo("a@uni.edu")["username"] == "dra"
    with pytest.raises(QMSError, match="No QMS PRO account"):
        svc.auth.login_microsoft({"preferred_username": "nobody@uni.edu"})
