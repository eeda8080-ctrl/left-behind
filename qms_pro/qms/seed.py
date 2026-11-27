# -*- coding: utf-8 -*-
"""Repeatable DEMO environment (separate database file: qms_demo.db).

Everything is created through the normal services - exactly as the people involved
would do it in the application - so the demo shows the real workflow:
import -> instructor sets answer keys -> forms -> publish -> attempts -> grading.
All demo records are flagged is_demo=1 and the environment shows a DEMO banner.
"""

from .core import log
from .services import jload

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
