# -*- coding: utf-8 -*-
"""Central server (FastAPI), remote client, reports, v1 -> v2 migration and static guarantees."""
import os
import re
import glob
import shutil
import socket
import threading
import time

import pytest

from qms.core import CFG, QMSError, PermissionDenied
from qms.db import Database
from qms.services import Services
from conftest import World, correct_keys, make_db

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from qms.server import create_app  # noqa: E402
from qms.rpc import RemoteServices, RPC_METHODS  # noqa: E402


@pytest.fixture
def api(tmp_path):
    db = make_db("sqlite", tmp_path)
    world = World(Services(db))
    app = create_app(db, start_background=False)
    return TestClient(app), world


def login(client, user, pw):
    r = client.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["result"]["token"]}


def rpc(client, headers, method, *args, **kwargs):
    return client.post("/api/rpc", json={"method": method, "args": list(args), "kwargs": kwargs}, headers=headers)


def test_api_auth_and_permissions(api):
    client, world = api
    assert client.get("/api/health").json()["result"]["status"] == "ok"
    assert client.post("/api/auth/login", json={"username": "Admin", "password": "bad"}).status_code == 400
    assert rpc(client, {}, "users.list", "student").status_code == 401                 # no session
    stu = login(client, "alice", "Student123")
    r = rpc(client, stu, "users.list", "student")
    assert r.status_code == 403 and r.json()["error"]["type"] == "PermissionDenied"
    assert rpc(client, stu, "db.execute", "DELETE FROM users").status_code == 404        # not whitelisted
    assert rpc(client, stu, "logs.log", None, "HACK").status_code == 404
    # the client cannot smuggle another identity: the server injects the session user
    adm = login(client, "Admin", "Admin12345")
    assert rpc(client, adm, "users.list", "student").status_code == 200
    me = rpc(client, stu, "auth.me").json()["result"]
    assert me["username"] == "alice" and me["role"] == "student"
    # logout revokes the token
    client.post("/api/auth/logout", headers=stu)
    assert rpc(client, stu, "auth.me").status_code == 401


def test_api_rate_limit(api):
    client, _world = api
    codes = [client.post("/api/auth/login", json={"username": "nobody", "password": "x"}).status_code
             for _ in range(12)]
    assert 429 in codes


def test_api_full_exam_flow_and_file_download(api):
    client, w = api
    q = w.question(w.dra, w.ca, correct=(2,))
    essay = w.question(w.dra, w.ca, "essay", marks=3)
    exam = w.exam(w.dra, w.ca, [q, essay], marks=[1, 3])
    dra = login(client, "dra", "Doctor123")
    assert rpc(client, dra, "forms.generate", exam, "same", count=2).status_code == 200
    assert rpc(client, dra, "forms.approve", exam).status_code == 200
    assert rpc(client, dra, "exams.publish", exam).status_code == 200
    drb = login(client, "drb", "Doctor123")
    assert rpc(client, drb, "exams.get", exam).status_code == 403                       # course isolation over HTTP
    alice = login(client, "alice", "Student123")
    att = rpc(client, alice, "attempts.start", exam).json()["result"]
    view = rpc(client, alice, "attempts.view", att).json()["result"]
    assert "correct" not in str(view)
    keys = correct_keys(w.svc, att)
    for pos, (snap, k) in keys.items():
        ans = k[0] if snap["type"] != "essay" else {"text": "essay"}
        assert rpc(client, alice, "attempts.save_answer", att, pos, ans).status_code == 200
    rid = rpc(client, alice, "attempts.submit", att).json()["result"]
    assert rpc(client, alice, "attempts.submit", att).json()["error"]["type"] == "AttemptClosed"
    detail = rpc(client, alice, "grading.detail", rid).json()["result"]
    assert detail[0]["final_score"] == 1 and detail[0]["is_provisional"] == 1          # instant, provisional
    bob = login(client, "bob", "Student123")
    assert rpc(client, bob, "grading.detail", rid).status_code == 403
    f = rpc(client, dra, "reports.export", "grades", "xlsx", exam_id=exam).json()["result"]
    assert f["name"].endswith(".xlsx") and f["data"]["$b64"]


def test_remote_client_against_live_server(tmp_path):
    import uvicorn
    db = make_db("sqlite", tmp_path)
    w = World(Services(db))
    q = w.question(w.dra, w.ca, correct=(0,))
    exam = w.exam(w.dra, w.ca, [q])
    w.svc.exams.publish(w.dra, exam)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(create_app(db, start_background=False), port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    try:
        remote = RemoteServices("http://127.0.0.1:%d" % port)
        assert remote.health()["status"] == "ok"
        alice = remote.auth.login("alice", "Student123")
        exams = remote.exams.available_for_student(alice)
        assert [e["id"] for e in exams] == [exam]
        att = remote.attempts.start(alice, exam)
        view = remote.attempts.view(alice, att)
        assert view["deadline"].year >= 2020                     # datetimes survive the round trip
        rem, eff = remote.attempts.heartbeat(alice, att, 1)
        assert rem > 0
        rid = remote.attempts.submit(alice, att)
        CFG.set_data_dir(str(tmp_path / "client"))
        path = remote.reports.student_result_txt(alice, rid)    # file downloaded to the client
        assert os.path.exists(path) and path.startswith(str(tmp_path / "client"))
        with pytest.raises(PermissionDenied):
            remote.users.list(alice, "student")
        with pytest.raises(QMSError):
            remote.auth.login("alice", "wrong")
    finally:
        server.should_exit = True
        thread.join(timeout=5)


@pytest.mark.parametrize("fmt", ["csv", "xlsx", "pdf"])
def test_reports_all_formats_with_arabic(world, fmt):
    svc = world.svc
    course = svc.courses.create(world.admin, {"code": "AR100", "name": "مقرر عربي"})
    svc.courses.set_instructors(world.admin, course, [world.dra["id"]])
    svc.courses.enroll(world.admin, course, [world.alice["id"]])
    q = svc.questions.save(world.dra, None, {"question_type": "tf", "question_text": "السؤال الأول صحيح؟",
                                             "options": [{"text": "صح", "is_correct": 1}, {"text": "خطأ"}]},
                           course_id=course, verify=True)
    exam = world.exam(world.dra, course, [q], title="اختبار تجريبي")
    svc.exams.publish(world.dra, exam)
    svc.attempts.submit(world.alice, svc.attempts.start(world.alice, exam))
    svc.settings.set_user(world.admin, "language", "ar")
    for kind in ("system", "courses", "exams", "instructors", "students", "passfail", "attempts", "grades", "logs"):
        path = svc.reports.export(world.admin, kind, fmt)
        assert os.path.getsize(path) > 0
    path = svc.reports.export(world.admin, "questions", fmt, exam_id=exam)
    if fmt == "xlsx":
        from openpyxl import load_workbook
        ws = load_workbook(path).active
        assert ws.sheet_view.rightToLeft
        assert any("السؤال الأول" in str(c.value) for row in ws.iter_rows() for c in row)
    if fmt == "pdf":
        import pymupdf
        text = pymupdf.open(path)[0].get_text()
        assert "اﻟﺴﺆال" in text or "السؤال" in __import__("unicodedata").normalize("NFKC", text)
    with pytest.raises(PermissionDenied):
        svc.reports.export(world.alice, "system", fmt)
    with pytest.raises(PermissionDenied):
        svc.reports.export(world.drb, "questions", fmt, exam_id=exam)


def test_v1_database_migrates_without_data_loss(tmp_path):
    src = os.path.join(ROOT, "tests", "fixtures", "qms_v1_sample.db")
    path = str(tmp_path / "qms.db")
    shutil.copy(src, path)
    CFG.set_data_dir(str(tmp_path))
    db = Database(path, url="")
    db.connect()
    db.migrate()
    db.seed()
    assert db.schema_version() == 2
    assert glob.glob(str(tmp_path / "backups" / "qms_before_v2_migration_*.db"))       # backup first
    svc = Services(db)
    admin = svc.auth.login("Admin", "Admin12345")
    doctor = svc.auth.login("drv1", "Doctor123")                                       # v1 accounts still work
    student = svc.auth.login("Student", "Student12345")
    q = svc.questions.list(admin)
    assert len(q) == 15 and all(len(x["options"]) == 4 and x["key_verified"] for x in q)
    course = svc.courses.list(admin)[0]
    assert course["code"] == "CET111" and course["student_count"] >= 1
    exam = svc.exams.list(doctor)[0]
    assert exam["category"] == "Quiz" and exam["course_id"] == course["id"]           # "Practice" removed
    res = svc.grading.list_results(student)[0]
    assert res["final_score"] == 8 and res["auto_score"] == 7                           # grades preserved
    r, answers = svc.grading.detail(doctor, res["id"])
    assert len(answers) == 10 and sum(1 for a in answers if a["is_correct"]) == 7
    assert svc.grading.history(doctor, res["id"])[0]["reason"] == "legacy bonus"
    db.migrate()                                                                        # idempotent


SOURCE_FILES = glob.glob(os.path.join(ROOT, "qms", "*.py")) + [os.path.join(ROOT, "main.py"),
                                                                os.path.join(ROOT, "server.py")]


def test_no_external_ai_services():
    banned = re.compile(r"\b(openai|anthropic|google\.generativeai|gemini|grok|cohere)\b|api\.openai\.com", re.I)
    for path in SOURCE_FILES:
        if os.path.exists(path):
            assert not banned.search(open(path, encoding="utf-8").read()), path


def test_no_practice_examinations():
    for path in SOURCE_FILES + glob.glob(os.path.join(ROOT, "*.md")):
        if os.path.exists(path):
            assert "practice" not in open(path, encoding="utf-8").read().lower(), path


def test_rpc_whitelist_is_explicit():
    assert all(m.count(".") == 1 for m in RPC_METHODS)
    assert not any(m.startswith(("db.", "logs.log", "notify.push")) for m in RPC_METHODS)
