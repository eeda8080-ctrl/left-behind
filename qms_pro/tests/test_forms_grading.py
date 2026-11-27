# -*- coding: utf-8 -*-
"""Answer keys, forms, form assignment, instant grading, manual grading, visibility."""
import pytest

from qms.core import QMSError, ValidationError, AttemptClosed
from conftest import correct_keys


def answer_correctly(svc, student, attempt_id, wrong_positions=()):
    for pos, (snap, keys) in correct_keys(svc, attempt_id).items():
        if snap["type"] == "essay":
            svc.attempts.save_answer(student, attempt_id, pos, {"text": "My essay answer"})
        elif snap["type"] == "short":
            svc.attempts.save_answer(student, attempt_id, pos, {"text": snap["accepted"][0]})
        elif pos in wrong_positions:
            svc.attempts.save_answer(student, attempt_id, pos, [k for k in
                                                                  (o["key"] for o in snap["options"]) if k not in keys][:1])
        else:
            svc.attempts.save_answer(student, attempt_id, pos, keys if snap["type"] == "mcq_multi" else keys[0])


def test_answer_key_must_be_set_by_instructor(world):
    svc = world.svc
    data = {"question_type": "mcq", "question_text": "Pick one", "marks": 1,
            "options": [{"text": "a"}, {"text": "b"}, {"text": "c"}]}
    with pytest.raises(ValidationError, match="Correct answer not configured"):
        svc.questions.save(world.dra, None, data, course_id=world.ca, verify=True)
    qid = svc.questions.save(world.dra, None, data, course_id=world.ca)    # saved as a draft only
    q = svc.questions.get(world.dra, qid)
    assert q["status"] == "draft" and not q["key_verified"] and "Correct answer not configured." in q["key_problems"]
    with pytest.raises(ValidationError, match="not approved or its answer key is not verified"):
        world.exam(world.dra, world.ca, [qid])
    with pytest.raises(ValidationError, match="Exactly one"):
        svc.questions.save(world.dra, qid, dict(data, options=[{"text": "a", "is_correct": 1},
                                                                {"text": "b", "is_correct": 1}]), verify=True)
    svc.questions.save(world.dra, qid, dict(data, options=[{"text": "a"}, {"text": "b", "is_correct": 1}]), verify=True)
    assert svc.questions.get(world.dra, qid)["key_verified"] == 1
    # multi / tf / short / essay rules
    world.question(world.dra, world.ca, "mcq_multi", correct=(0, 2))
    world.question(world.dra, world.ca, "tf", correct=(1,))
    with pytest.raises(ValidationError, match="Correct answer not configured"):
        svc.questions.save(world.dra, None, {"question_type": "short", "question_text": "2+2?", "marks": 1},
                           course_id=world.ca, verify=True)
    world.question(world.dra, world.ca, "short", accepted_answers=["4"], grading_rule="numeric")
    world.question(world.dra, world.ca, "essay", model_answer="Anything sensible")


def test_editing_a_key_unverifies_and_blocks_publishing(world):
    svc = world.svc
    q1, q2 = world.question(world.dra, world.ca), world.question(world.dra, world.ca)
    exam = world.exam(world.dra, world.ca, [q1, q2])
    q = svc.questions.get(world.dra, q2)
    svc.questions.save(world.dra, q2, {"question_type": "mcq", "question_text": q["question_text"], "marks": 1,
                                       "options": [{"id": o["id"], "text": o["option_text"],
                                                    "is_correct": i == 3} for i, o in enumerate(q["options"])]})
    with pytest.raises(ValidationError, match="Correct answer not configured"):
        svc.exams.publish(world.dra, exam)
    svc.questions.verify(world.dra, q2)
    svc.exams.publish(world.dra, exam)


def test_same_question_forms_keep_correct_mapping(world):
    svc = world.svc
    qids = [world.question(world.dra, world.ca, correct=(i % 4,), tag=i) for i in range(6)]
    exam = world.exam(world.dra, world.ca, qids, randomize_questions=True, randomize_options=True)
    svc.forms.generate(world.dra, exam, "same", count=4)
    data = svc.forms.forms(world.dra, exam)
    assert data["problems"] == []
    sets = {frozenset(q["question_id"] for q in f["questions"]) for f in data["forms"]}
    assert len(sets) == 1 and len(data["forms"]) == 4
    assert len({f["total_marks"] for f in data["forms"]}) == 1
    for f in data["forms"]:
        for q in f["questions"]:
            original = svc.questions.get(world.dra, q["question_id"])
            right = [o["option_text"] for o in original["options"] if o["is_correct"]]
            shown = [o["text"] for o in q["options"] if o["correct"]]
            assert shown == right                                    # key follows its original option
            letter = q["key"]
            assert q["options"][ord(letter) - 65]["text"] == right[0]
    with pytest.raises(ValidationError, match="approve"):
        svc.exams.publish(world.dra, exam)
    svc.forms.approve(world.dra, exam)
    svc.exams.publish(world.dra, exam)
    assignments = svc.forms.assignments(world.dra, exam)
    assert {a["username"] for a in assignments} == {"alice", "bob"} and all(a["form_label"] for a in assignments)


def test_pool_forms_with_distribution_and_equal_marks(world):
    svc = world.svc
    qids = []
    for i in range(12):
        qids.append(world.question(world.dra, world.ca, correct=(0,), tag=i, difficulty=("Easy", "Hard")[i % 2],
                                   topic=("Loops", "Lists", "Sets")[i % 3]))
    exam = world.exam(world.dra, world.ca, qids)
    svc.forms.generate(world.dra, exam, "pool", count=3, per_form=6, balance={"difficulty": True, "equal_marks": True})
    data = svc.forms.forms(world.dra, exam)
    assert data["problems"] == []
    for f in data["forms"]:
        assert len(f["questions"]) == 6 and len({q["question_id"] for q in f["questions"]}) == 6
        diffs = [q["difficulty"] for q in f["questions"]]
        assert diffs.count("Easy") == 3 and diffs.count("Hard") == 3
    with pytest.raises(ValidationError):
        svc.forms.generate(world.dra, exam, "pool", count=2, per_form=50)


def test_form_assignment_is_fixed_and_grading_uses_form_key(world):
    svc = world.svc
    qids = [world.question(world.dra, world.ca, correct=(i % 4,), tag=i) for i in range(5)]
    exam = world.exam(world.dra, world.ca, qids, max_attempts=2)
    svc.forms.generate(world.dra, exam, "same", count=2)
    svc.forms.approve(world.dra, exam)
    svc.exams.publish(world.dra, exam)
    forms = svc.forms.forms(world.dra, exam)["forms"]
    assigned = {a["username"]: a for a in svc.forms.assignments(world.dra, exam)}
    att = svc.attempts.start(world.alice, exam)
    assert svc.attempts.start(world.alice, exam) == att            # resuming never changes the form
    view = svc.attempts.view(world.alice, att)
    assert view["form_label"] == assigned["alice"]["form_label"]
    form = [f for f in forms if f["label"] == view["form_label"]][0]
    assert [i["text"] for i in view["items"]] == [q["text"] for q in form["questions"]]
    other = [f for f in forms if f["label"] != view["form_label"]][0]
    with pytest.raises(ValidationError, match="already started"):
        svc.forms.assign(world.dra, exam, world.alice["id"], other["id"])
    with pytest.raises(ValidationError, match="cannot be regenerated"):
        svc.forms.generate(world.dra, exam, "same", count=3)
    # answer using the letters of the student's own form key
    for pos, item in enumerate(view["items"]):
        letter = form["questions"][pos]["key"]
        key = [k for (lt, _t, k) in item["options"] if lt == letter][0]
        svc.attempts.save_answer(world.alice, att, item["position"], key)
    rid = svc.attempts.submit(world.alice, att)
    r, _ = svc.grading.detail(world.alice, rid)
    assert r["final_score"] == 5 and r["correct_count"] == 5 and r["form_label"] == view["form_label"]


def test_instant_grading_counts_and_unanswered(world):
    svc = world.svc
    qids = [world.question(world.dra, world.ca, correct=(1,), tag=i) for i in range(4)]
    qids.append(world.question(world.dra, world.ca, "tf", correct=(0,)))
    exam = world.exam(world.dra, world.ca, qids, total_marks=10, pass_percentage=60)
    svc.exams.publish(world.dra, exam)
    att = svc.attempts.start(world.alice, exam)
    keys = correct_keys(svc, att)
    positions = sorted(keys)
    for pos in positions[:3]:
        svc.attempts.save_answer(world.alice, att, pos, keys[pos][1][0])
    wrong = [o["key"] for o in keys[positions[3]][0]["options"] if o["key"] not in keys[positions[3]][1]][0]
    svc.attempts.save_answer(world.alice, att, positions[3], wrong)
    rid = svc.attempts.submit(world.alice, att)
    r, answers = svc.grading.detail(world.alice, rid)           # visible immediately (show_results)
    assert (r["correct_count"], r["incorrect_count"], r["unanswered_count"]) == (3, 1, 1)
    assert r["final_score"] == 6 and r["percentage"] == 60 and r["passed"] == 1 and r["letter_grade"] == "F"
    assert not r["is_provisional"] and r["grading_status"] == "auto"
    with pytest.raises(AttemptClosed):
        svc.attempts.submit(world.alice, att)                        # no duplicate submission
    with pytest.raises(AttemptClosed):
        svc.attempts.save_answer(world.alice, att, 0, None)


def test_multi_short_and_arabic_answers(world):
    svc = world.svc
    multi = world.question(world.dra, world.ca, "mcq_multi", correct=(0, 2), partial_credit=True, marks=2)
    num = world.question(world.dra, world.ca, "short", accepted_answers=["3.14"], grading_rule="numeric",
                         tolerance=0.01)
    ar = world.question(world.dra, world.ca, "short", accepted_answers=["قاعدة البيانات"])
    exam = world.exam(world.dra, world.ca, [multi, num, ar], marks=[2, 1, 1])
    svc.exams.publish(world.dra, exam)
    att = svc.attempts.start(world.alice, exam)
    for pos, (snap, keys) in correct_keys(svc, att).items():
        if snap["type"] == "mcq_multi":
            svc.attempts.save_answer(world.alice, att, pos, keys[:1])       # half of the right options
        elif snap["accepted"] == ["3.14"]:
            svc.attempts.save_answer(world.alice, att, pos, {"text": "٣٫١٤"})  # Arabic digits + separator
        else:
            svc.attempts.save_answer(world.alice, att, pos, {"text": "قاعدة  البيانات"})
    r, _ = svc.grading.detail(world.alice, svc.attempts.submit(world.alice, att))
    assert r["final_score"] == 3.0     # 1 (partial multi) + 1 + 1


def test_subjective_pending_then_manual_grading(world):
    svc = world.svc
    mcq = world.question(world.dra, world.ca, correct=(0,), marks=2)
    essay = world.question(world.dra, world.ca, "essay", marks=8, model_answer="Expected points")
    exam = world.exam(world.dra, world.ca, [mcq, essay], marks=[2, 8])
    svc.exams.publish(world.dra, exam)
    att = svc.attempts.start(world.alice, exam)
    answer_correctly(svc, world.alice, att)
    rid = svc.attempts.submit(world.alice, att)
    r, answers = svc.grading.detail(world.alice, rid)
    assert r["is_provisional"] == 1 and r["pending_count"] == 1 and r["pending_marks"] == 8
    assert r["final_score"] == 2 and r["grading_status"] == "pending_manual"
    assert [a for a in answers if a["type"] == "essay"][0]["pending"] is True
    with pytest.raises(ValidationError, match="pending"):
        svc.grading.set_score(world.dra, rid, 9, "override")
    with pytest.raises(ValidationError):
        svc.grading.mark_reviewed(world.dra, rid)
    _r, staff_answers = svc.grading.detail(world.dra, rid)
    essay_answer = [a for a in staff_answers if a["type"] == "essay"][0]
    with pytest.raises(ValidationError):
        svc.grading.adjust_question_marks(world.dra, rid, {essay_answer["id"]: 9})   # above max marks
    svc.grading.adjust_question_marks(world.dra, rid, {essay_answer["id"]: 6}, "",
                                      {essay_answer["id"]: "Good structure"})
    r, answers = svc.grading.detail(world.alice, rid)
    assert r["final_score"] == 8 and r["percentage"] == 80 and not r["is_provisional"]
    assert r["grading_status"] == "reviewed" and r["auto_score"] == 2         # original auto score kept
    assert [a for a in answers if a["type"] == "essay"][0]["grader_comment"] == "Good structure"
    hist = svc.grading.history(world.dra, rid)
    assert hist[0]["adjustment_type"] == "manual_grading" and hist[0]["new_score"] == 8
    svc.grading.set_score(world.dra, rid, 9, "Bonus")
    svc.grading.restore_original(world.dra, rid, "Undo bonus")
    assert svc.grading.detail(world.dra, rid)[0]["final_score"] == 8          # essay marks survive restore


def test_result_visibility_settings(world):
    svc = world.svc
    q = world.question(world.dra, world.ca, correct=(0,))
    hidden = world.exam(world.dra, world.ca, [q], show_results=False)
    svc.exams.publish(world.dra, hidden)
    rid = svc.attempts.submit(world.alice, svc.attempts.start(world.alice, hidden))
    with pytest.raises(QMSError, match="not been released"):
        svc.grading.detail(world.alice, rid)
    assert svc.grading.list_results(world.alice)[0]["final_score"] is None
    svc.exams.release_results(world.dra, hidden)
    assert svc.grading.detail(world.alice, rid)[0]["final_score"] is not None
    nokey = world.exam(world.dra, world.ca, [q], show_correct_answers=True, answer_key_release="manual",
                       show_question_feedback=False)
    svc.exams.publish(world.dra, nokey)
    rid2 = svc.attempts.submit(world.bob, svc.attempts.start(world.bob, nokey))
    _r, answers = svc.grading.detail(world.bob, rid2)
    assert "correct_keys" not in answers[0] and answers[0]["options"][0]["correct"] is None
    assert "awarded_marks" not in answers[0]
    svc.exams.release_answer_key(world.dra, nokey)
    _r, answers = svc.grading.detail(world.bob, rid2)
    assert answers[0]["correct_keys"]
    noreview = world.exam(world.dra, world.ca, [q], allow_review=False)
    svc.exams.publish(world.dra, noreview)
    rid3 = svc.attempts.submit(world.alice, svc.attempts.start(world.alice, noreview))
    assert svc.grading.detail(world.alice, rid3)[1] is None


def test_timer_expiry_auto_submits(world):
    svc = world.svc
    q = world.question(world.dra, world.ca)
    exam = world.exam(world.dra, world.ca, [q])
    svc.exams.publish(world.dra, exam)
    att = svc.attempts.start(world.alice, exam)
    svc.db.execute("UPDATE exam_attempts SET deadline_at='2000-01-01 00:00:00' WHERE id=?", (att,))
    with pytest.raises(AttemptClosed):
        svc.attempts.save_answer(world.alice, att, 0, None)
    assert svc.attempts.finalize_expired() == 1
    assert svc.db.one("SELECT status FROM exam_attempts WHERE id=?", (att,))["status"] == "auto_submitted"


def test_import_creates_drafts_without_keys(world):
    svc = world.svc
    text = "Quiz\n1. Capital of France?\nA) Paris\nB) Rome\nAnswer: A\n2) 2+2 = ?\na. 3\nb. 4\n"
    batch = svc.imports.analyze_text(world.dra, world.ca, text)
    b = svc.imports.batch(world.dra, batch)
    assert len(b["questions"]) == 2
    assert all(q["status"] == "draft" and not q["key_verified"] for q in b["questions"])
    assert all(not any(o["is_correct"] for o in q["options"]) for q in b["questions"])
    assert b["questions"][0]["source_answer"].startswith("A)")       # suggestion only
    with pytest.raises(ValidationError, match="not verified"):
        svc.imports.approve_pool(world.dra, batch)
    with pytest.raises(QMSError):
        svc.imports.batch(world.drb, batch)                            # other instructor
    with pytest.raises(QMSError):
        svc.imports.analyze_text(world.dra, world.cb, text)            # course not assigned
    for q in b["questions"]:
        svc.questions.save(world.dra, q["id"], {"question_type": "mcq", "question_text": q["question_text"],
                                                "marks": 1, "options": [{"id": o["id"], "text": o["option_text"],
                                                                         "is_correct": i == 0}
                                                                        for i, o in enumerate(q["options"])]},
                           verify=True)
    assert len(svc.imports.approve_pool(world.dra, batch)) == 2
