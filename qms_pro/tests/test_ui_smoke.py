# -*- coding: utf-8 -*-
"""End-to-end desktop UI smoke test (English and Arabic) in the demo environment.

Needs a display (on Linux CI: xvfb-run -a python -m pytest tests/test_ui_smoke.py). Skipped otherwise.
Drives the real windows: every page for every role, import -> answer keys -> pool -> forms -> publish,
a student attempt, instant result, manual grading and report exports.
"""
import os
import json
import time
import logging
import traceback

import pytest

tk = pytest.importorskip("tkinter")
if os.name != "nt" and not os.environ.get("DISPLAY"):
    pytest.skip("no display available", allow_module_level=True)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_full_desktop_workflow(tmp_path, lang):
    from qms.core import CFG
    CFG.set_data_dir(str(tmp_path))
    json.dump({"mode": "local", "language": lang}, open(CFG.client_file, "w"))
    from qms import ui_app as U
    errors = []

    class Catch(logging.Handler):
        def emit(self, rec):
            if rec.levelno >= logging.ERROR:
                errors.append(rec.getMessage())
    handler = Catch()
    logging.getLogger("qms").addHandler(handler)
    app = U.QMSApp(demo=True)
    app.report_callback_exception = lambda e, v, tb: errors.append("".join(traceback.format_exception(e, v, tb)))
    confirm = U.confirm
    U.confirm = lambda *a, **k: True

    def pump(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.update()
            time.sleep(0.01)

    def login(username):
        for _ in range(200):
            if isinstance(app.screen, U.LoginScreen):
                break
            pump(0.1)
        pump(0.3)
        app.screen.user.set(username)
        app.screen.pw.set("Demo12345")
        app.screen._login()
        pump(1.2)
        assert isinstance(app.screen, U.Shell), "login failed for %s" % username
        return app.screen

    def logout():
        app.user = None
        app.show_login()
        pump(0.6)
    try:
        sh = login("demo.admin")
        for key in ["students", "instructors", "courses", "exams", "questions", "results", "leaderboard", "reports",
                    "logs", "settings"]:
            sh.navigate(key)
            pump(0.3)
        assert not errors, errors
        logout()
        sh = login("dr.ahmed")
        for key in ["courses", "import", "review", "exams", "questions", "submissions", "grading", "grades",
                    "reports", "profile"]:
            sh.navigate(key)
            pump(0.3)
        sh.navigate("import")
        pump(0.3)
        sh.page.sample()
        sh.page.analyze_text()
        pump(1.0)
        review = sh.page
        assert isinstance(review, U.ReviewPage)
        for qid in list(review.list.rows):
            review.list.tree.selection_set(qid)
            pump(0.15)
            ed = review.editor
            qtype = ed.form.get("question_type")
            if qtype in ("mcq", "tf", "mcq_multi"):
                ed._mark(0)
            elif qtype == "short":
                ed.short.set("int")
            review.save(True)
            pump(0.15)
        review.approve_pool()
        review.create_exam()
        pump(0.8)
        b = sh.page
        b.basic.set("title", "Smoke Test Exam")
        for _ in range(3):
            b.next()
            pump(0.3)
        b.save("draft", stay=True)
        pump(0.6)
        panel = [w for w in b.forms_frame.winfo_children() if isinstance(w, U.FormsPanel)][0]
        panel.form.set("mode", "same")
        panel.form.set("count", "2")
        panel.generate()
        panel.approve()
        b.next()
        pump(0.3)
        b.next()
        pump(0.3)
        b.save("publish")
        pump(0.8)
        assert not errors, errors
        logout()
        sh = login("student.layla")
        for key in ["courses", "available", "myexams", "results", "leaderboard", "profile"]:
            sh.navigate(key)
            pump(0.3)
        exam = [e for e in app.svc.exams.available_for_student(app.user) if e["title"] == "Smoke Test Exam"][0]
        attempt = app.svc.attempts.start(app.user, exam["id"])
        app.open_exam(attempt)
        pump(1.0)
        ew = app.exam_window
        for i, item in enumerate(ew.items):
            ew.show_question(i, animate=False)
            if item["type"] in ("mcq", "tf", "mcq_multi"):
                ew.pick(0)
            else:
                ew.text_widget.set("An answer")
                ew._flush_text()
        closed = []

        def closer():
            for w in app.winfo_children():
                if isinstance(w, U.Modal):
                    closed.append(type(w).__name__)
                    w.close(True)
            if len(closed) < 2:
                app.after(800, closer)
        app.after(800, closer)
        ew.do_submit(False)
        pump(5)
        assert closed == ["SubmittedDialog", "ResultRevealDialog"]
        result = app.svc.grading.list_results(app.user)[0]
        assert result["exam_title"] == "Smoke Test Exam" and result["is_provisional"] == 1
        logout()
        sh = login("dr.ahmed")
        rid = [r for r in app.svc.grading.list_results(app.user) if r["exam_title"] == "Smoke Test Exam"][0]["id"]
        dlg = U.GradingDialog(sh.page, rid)
        dlg.show(wait=False)
        pump(0.5)
        for field in dlg.mark_fields.values():
            if not field.get().strip():
                field.set("1")
        dlg.save_question_marks()
        dlg.close()
        assert app.svc.grading.detail(app.user, rid)[0]["is_provisional"] == 0
        sh.navigate("reports")
        pump(0.3)
        for kind, fmt in (("grades", "pdf"), ("exams", "xlsx"), ("students", "csv")):
            sh.page.export(kind, fmt)
        assert len(os.listdir(CFG.export_dir)) >= 3
        assert not errors, errors
    finally:
        U.confirm = confirm
        logging.getLogger("qms").removeHandler(handler)
        app.destroy()
