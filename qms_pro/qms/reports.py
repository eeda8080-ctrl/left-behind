# -*- coding: utf-8 -*-
"""Reports: each report builds a permission-checked dataset that can be rendered as CSV,
Excel (openpyxl) or PDF (ReportLab, with Arabic shaping). The v1 TXT reports are kept."""
import os
import re
import csv

from .core import (CFG, BASE_DIR, APP_NAME, APP_SUBTITLE, ROLE_LABELS, STATUS_LABELS, GRADING_LABELS, QMSError,
                   ValidationError, require_role, now_dt, now_str, fmt_ts, fmt_num, fmt_pct, slugify)
from .i18n import tr, shape_for_pdf, has_arabic

REPORTS = {
    "system": ("System statistics", ("admin",)),
    "courses": ("Course statistics", ("admin", "instructor")),
    "exams": ("Examination statistics", ("admin", "instructor")),
    "instructors": ("Instructor report", ("admin",)),
    "students": ("Student performance", ("admin", "instructor", "student")),
    "passfail": ("Pass / fail rates", ("admin", "instructor")),
    "attempts": ("Examination attempts", ("admin", "instructor")),
    "questions": ("Question-level statistics", ("admin", "instructor")),
    "grades": ("Grades", ("admin", "instructor", "student")),
    "adjustments": ("Grade adjustment history", ("admin", "instructor")),
    "logs": ("Activity logs", ("admin",)),
}
FORMATS = ("csv", "xlsx", "pdf")


def find_font():
    """A TTF font with Arabic glyphs for PDF output (bundled DejaVu first, then system fonts)."""
    candidates = [os.path.join(BASE_DIR, "assets", "fonts", "DejaVuSans.ttf"),
                  "C:\\Windows\\Fonts\\arial.ttf", "C:\\Windows\\Fonts\\tahoma.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/Library/Fonts/Arial Unicode.ttf",
                  "/System/Library/Fonts/Supplemental/Arial.ttf", "/usr/share/fonts/TTF/DejaVuSans.ttf"]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


class ReportService:
    def __init__(self, svc):
        self.svc = svc

    # -------------------------------------------------------------- helpers
    @staticmethod
    def _path(name, ext):
        os.makedirs(CFG.export_dir, exist_ok=True)
        return os.path.join(CFG.export_dir, "%s_%s.%s" % (slugify(name), now_dt().strftime("%Y%m%d_%H%M%S"), ext))

    @staticmethod
    def _cell(value):
        """Prevent spreadsheet formula injection."""
        text = "" if value is None else str(value)
        if text[:1] in ("=", "+", "@", "\t", "\r") or (text[:1] == "-" and not re.match(r"^-?\d+(\.\d+)?$", text)):
            return "'" + text
        return text

    def _lang(self, actor):
        try:
            return self.svc.settings.get_user(actor["id"], "language") or "en"
        except Exception:
            return "en"

    # -------------------------------------------------------------- datasets
    def dataset(self, actor, kind, exam_id=None, course_id=None):
        if kind not in REPORTS:
            raise ValidationError("Unknown report.")
        title, roles = REPORTS[kind]
        require_role(actor, *roles)
        g, e = self.svc.grading, self.svc.exams
        summary = []
        if kind == "system":
            s = self.svc.stats.admin(actor)
            headers = ["Metric", "Value"]
            rows = [["Students", s["students"]], ["Instructors", s["instructors"]], ["Courses", s["courses"]],
                    ["Examinations", s["exams"]], ["Active examinations", s["active"]],
                    ["Completed examinations", s["completed"]], ["Examination attempts", s["attempts"]],
                    ["Average performance", fmt_pct(s["avg"])], ["Pass rate", fmt_pct(s["pass_rate"])]]
        elif kind == "courses":
            headers = ["Code", "Course", "Instructors", "Students", "Examinations", "Submissions", "Average %",
                       "Pass rate %"]
            rows = []
            for c in self.svc.courses.list(actor):
                res = [r for r in g.list_results(actor, course_id=c["id"])]
                pcts = [r["percentage"] for r in res]
                rows.append([c["code"], c["name"], c["instructors"], c["student_count"], c["exam_count"], len(res),
                             fmt_num(sum(pcts) / len(pcts)) if pcts else "",
                             fmt_num(100.0 * sum(1 for r in res if r["passed"]) / len(res)) if res else ""])
        elif kind in ("exams", "passfail"):
            exams = e.list(actor, course_id=course_id)
            if exam_id:
                exams = [x for x in exams if x["id"] == exam_id]
            if kind == "exams":
                headers = ["Exam ID", "Examination", "Course", "Owner", "Status", "Questions", "Forms", "Attempts",
                           "Submissions", "Average %", "Highest %", "Lowest %", "Pass rate %", "Focus losses"]
            else:
                headers = ["Examination", "Course", "Submissions", "Passed", "Failed", "Pass rate %"]
            rows = []
            for x in exams:
                st = e.statistics(actor, x["id"])
                if kind == "exams":
                    rows.append([x["id"], x["title"], x["course_code"], x["creator_name"],
                                 tr(STATUS_LABELS[x["eff_status"]], self._lang(actor)), x["question_count"],
                                 x["form_total"], x["attempt_count"], st["submissions"], fmt_num(st["avg_pct"], ""),
                                 fmt_num(st["max_pct"], ""), fmt_num(st["min_pct"], ""), fmt_num(st["pass_rate"], ""),
                                 st["total_focus"]])
                else:
                    rows.append([x["title"], x["course_code"], st["submissions"], st["passed"], st["failed"],
                                 fmt_num(st["pass_rate"], "")])
        elif kind == "instructors":
            headers = ["Instructor", "Username", "Department", "Courses", "Examinations", "Submissions", "Average %",
                       "Status"]
            rows = []
            for i in self.svc.users.list(actor, "instructor"):
                exams = e.list(actor, creator_id=i["id"])
                subs = sum(x["submission_count"] for x in exams)
                pcts = [x["avg_pct"] for x in exams if x["avg_pct"] is not None]
                rows.append([("%s %s" % (i.get("title") or "", i["full_name"])).strip(), i["username"],
                             i.get("department") or "", i["teach_count"], len(exams), subs,
                             fmt_num(sum(pcts) / len(pcts)) if pcts else "", "Active" if i["is_active"] else "Inactive"])
        elif kind == "students":
            res = g.list_results(actor, exam_id=exam_id, course_id=course_id)
            by = {}
            for r in res:
                if r["percentage"] is None:
                    continue
                b = by.setdefault(r["student_id"], {"name": r["student_name"], "no": r["student_number"], "p": []})
                b["p"].append((r["percentage"], r["passed"]))
            headers = ["Student", "Student No.", "Results", "Average %", "Best %", "Lowest %", "Passed", "Failed"]
            rows = [[b["name"], b["no"], len(b["p"]), fmt_num(sum(p for p, _ in b["p"]) / len(b["p"])),
                     fmt_num(max(p for p, _ in b["p"])), fmt_num(min(p for p, _ in b["p"])),
                     sum(1 for _, ok in b["p"] if ok), sum(1 for _, ok in b["p"] if not ok)]
                    for b in sorted(by.values(), key=lambda x: x["name"].lower())]
        elif kind == "attempts":
            exams = e.list(actor, course_id=course_id)
            if exam_id:
                exams = [x for x in exams if x["id"] == exam_id]
            headers = ["Examination", "Student", "Student No.", "Form", "Attempt", "Status", "Started", "Submitted",
                       "Answered", "Focus losses"]
            rows = []
            for x in exams:
                for a in e.monitor(actor, x["id"]):
                    rows.append([x["title"], a["student_name"], a["student_number"], a["form_label"],
                                 a["attempt_number"], a["status"], a["started_at"], a["submitted_at"] or "",
                                 "%d/%d" % (a["answered"], a["total"]), a["focus_loss_count"]])
        elif kind == "questions":
            if not exam_id:
                raise ValidationError("Select an examination first.")
            st = e.statistics(actor, exam_id)
            headers = ["#", "Question", "Type", "Topic", "Answered", "Correct", "Correct %"]
            rows = [[i, q["question"], q["type"], q["topic"], q["answered"], q["correct"], fmt_num(q["rate"])]
                    for i, q in enumerate(st["per_question"], 1)]
            summary.append("%s - %s" % (st["exam"]["title"], st["exam"]["course_code"]))
        elif kind == "grades":
            res = g.list_results(actor, exam_id=exam_id, course_id=course_id)
            headers = ["Result ID", "Student", "Student No.", "Examination", "Course", "Form", "Attempt", "Auto score",
                       "Final score", "Total", "Percentage", "Grade", "Passed", "Correct", "Incorrect", "Unanswered",
                       "Pending (manual)", "Status", "Released", "Submitted"]
            rows = [[r["id"], r["student_name"], r["student_number"], r["exam_title"], r["course_code"],
                     r.get("form_label") or "", r["attempt_number"], fmt_num(r["auto_score"], ""),
                     fmt_num(r["final_score"], ""), fmt_num(r["total_marks"]), fmt_num(r["percentage"], ""),
                     r["letter_grade"] or "", "" if r["passed"] is None else ("Yes" if r["passed"] else "No"),
                     r["correct_count"] if r["correct_count"] is not None else "", r.get("incorrect_count") or 0,
                     r.get("unanswered_count") or 0, r.get("pending_count") or 0,
                     tr(GRADING_LABELS.get(r["grading_status"], ""), self._lang(actor)),
                     "Yes" if r["released"] else "No", r["submitted_at"]] for r in res]
        elif kind == "adjustments":
            res = g.history(actor, exam_id=exam_id)
            headers = ["When", "Student", "Examination", "Type", "Previous score", "New score", "Previous grade",
                       "New grade", "Adjusted by", "Reason"]
            rows = [[x["adjusted_at"], x["student_name"], x["exam_title"], x["adjustment_type"],
                     fmt_num(x["previous_score"]), fmt_num(x["new_score"]), x["previous_grade"], x["new_grade"],
                     x["instructor_name"], x["reason"]] for x in res]
        else:  # logs
            res = self.svc.logs.list(actor, limit=100000)
            headers = ["ID", "Time", "User", "Role", "Action", "Record", "Record ID", "Details"]
            rows = [[x["id"], x["created_at"], x["username"], x["role"], x["action"], x["record_type"] or "",
                     x["record_id"] or "", x["details"]] for x in res]
        return {"title": title, "headers": headers, "rows": rows, "summary": summary}

    def export(self, actor, kind, fmt="csv", exam_id=None, course_id=None):
        """Build a report and write it to exports/. Returns the file path."""
        if fmt not in FORMATS:
            raise ValidationError("Unknown report format.")
        data = self.dataset(actor, kind, exam_id, course_id)
        lang = self._lang(actor)
        title = tr(data["title"], lang)
        headers = [tr(h, lang) for h in data["headers"]]
        rows = [[tr(c, lang) if c in ("Yes", "No", "Active", "Inactive") else c for c in r] for r in data["rows"]]
        meta = "%s - %s | %s %s | %s" % (APP_NAME, tr(APP_SUBTITLE, lang), tr("Generated", lang), fmt_ts(now_str()),
                                         actor["full_name"])
        path = self._path(data["title"], fmt)
        if fmt == "csv":
            with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.writer(fh)
                w.writerow(headers)
                for r in rows:
                    w.writerow([self._cell(v) for v in r])
        elif fmt == "xlsx":
            self._xlsx(path, title, meta, headers, rows, lang)
        else:
            self._pdf(path, title, meta, headers, rows, data["summary"], lang)
        self.svc.logs.log(actor, "REPORT_EXPORTED", "report", None, "%s (%s) -> %s" % (kind, fmt,
                                                                                         os.path.basename(path)))
        return path

    @staticmethod
    def _xlsx(path, title, meta, headers, rows, lang):
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill, Alignment
        except ImportError:
            raise QMSError("Excel export needs openpyxl (pip install openpyxl).")
        wb = Workbook()
        ws = wb.active
        ws.title = re.sub(r"[\[\]\*\?/\\:]", "", title)[:30] or "Report"
        if lang == "ar":
            ws.sheet_view.rightToLeft = True
        ws.append([title])
        ws["A1"].font = Font(bold=True, size=14)
        ws.append([meta])
        ws.append([])
        ws.append(headers)
        for cell in ws[4]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F3A68")
            cell.alignment = Alignment(horizontal="center")
        for r in rows:
            ws.append([ReportService._xl_value(v) for v in r])
        for i, h in enumerate(headers, 1):
            width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows[:500]]) + 2
            ws.column_dimensions[ws.cell(row=4, column=i).column_letter].width = min(60, max(8, width))
        ws.freeze_panes = "A5"
        wb.save(path)

    @staticmethod
    def _xl_value(v):
        if isinstance(v, (int, float)):
            return v
        text = "" if v is None else str(v)
        if re.match(r"^-?\d+(\.\d+)?$", text):
            return float(text) if "." in text else int(text)
        return ReportService._cell(text)

    @staticmethod
    def _pdf(path, title, meta, headers, rows, summary, lang):
        try:
            from reportlab.lib import colors
            from reportlab.lib.pagesizes import A4, landscape
            from reportlab.lib.styles import ParagraphStyle
            from reportlab.lib.enums import TA_RIGHT, TA_LEFT
            from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
        except ImportError:
            raise QMSError("PDF export needs reportlab (pip install reportlab).")
        font = "Helvetica"
        font_path = find_font()
        if font_path:
            try:
                pdfmetrics.registerFont(TTFont("QMSFont", font_path))
                font = "QMSFont"
            except Exception:
                font = "Helvetica"
        rtl = lang == "ar"
        align = TA_RIGHT if rtl else TA_LEFT
        cell_style = ParagraphStyle("c", fontName=font, fontSize=7.5, leading=9.5, alignment=align)
        head_style = ParagraphStyle("h", parent=cell_style, textColor=colors.white, fontSize=8)
        title_style = ParagraphStyle("t", fontName=font, fontSize=16, leading=20, alignment=align)
        meta_style = ParagraphStyle("m", fontName=font, fontSize=8, textColor=colors.grey, alignment=align)

        def P(text, style):
            text = "" if text is None else str(text)
            text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            return Paragraph(shape_for_pdf(text) if has_arabic(text) else text, style)
        wide = len(headers) > 6
        doc = SimpleDocTemplate(path, pagesize=landscape(A4) if wide else A4, leftMargin=28, rightMargin=28,
                                topMargin=28, bottomMargin=28, title=title)
        story = [P(title, title_style), P(meta, meta_style), Spacer(1, 10)]
        for s in summary:
            story += [P(s, meta_style), Spacer(1, 4)]
        hdr = list(headers)
        body = [list(r) for r in rows]
        if rtl:
            hdr = hdr[::-1]
            body = [r[::-1] for r in body]
        data = [[P(h, head_style) for h in hdr]] + [[P(c, cell_style) for c in r] for r in body]
        if not rows:
            data.append([P(tr("No records found.", lang), cell_style)] + [""] * (len(hdr) - 1))
        avail = doc.width
        widths = [max(1, len(str(h))) for h in hdr]
        for r in body[:300]:
            for i, c in enumerate(r):
                widths[i] = max(widths[i], min(40, len(str(c))))
        total = float(sum(widths))
        table = Table(data, colWidths=[avail * w / total for w in widths], repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F3A68")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#EEF2F8")]),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#B8C2D6")),
            ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story.append(table)
        doc.build(story)

    # -------------------------------------------------------------- legacy CSV/TXT (v1, kept)
    RESULT_HEADER = ["Result ID", "Student", "Username", "Student No.", "Examination", "Course Code", "Course",
                     "Form", "Attempt", "Auto Score", "Final Score", "Total Marks", "Percentage", "Letter Grade",
                     "Passed", "Grading Status", "Released", "Focus Losses", "Submitted At"]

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

    def _result_rows(self, rows):
        for r in rows:
            yield [r["id"], r["student_name"], r["student_username"], r["student_number"], r["exam_title"],
                   r["course_code"], r["course_name"], r.get("form_label") or "", r["attempt_number"],
                   fmt_num(r["auto_score"], ""), fmt_num(r["final_score"], ""), fmt_num(r["total_marks"]),
                   fmt_num(r["percentage"], ""), r["letter_grade"] or "",
                   "" if r["passed"] is None else ("Yes" if r["passed"] else "No"),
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
        return self.export(actor, "exams", "csv")

    def adjustments(self, actor, exam_id=None):
        if not self.svc.grading.history(actor, exam_id=exam_id):
            raise QMSError("There are no grade adjustments to export.")
        return self.export(actor, "adjustments", "csv", exam_id=exam_id)

    def activity_logs(self, actor, rows=None):
        require_role(actor, "admin")
        rows = rows if rows is not None else self.svc.logs.list(actor, limit=100000)
        return self._csv(actor, "activity_logs", ["ID", "Time", "User", "Role", "Action", "Record Type", "Record ID",
                                                   "Details"],
                         ([r["id"], r["created_at"], r["username"], r["role"], r["action"], r["record_type"] or "",
                           r["record_id"] or "", r["details"]] for r in rows))

    def activity_logs_filtered(self, actor, search="", user="", role="All", action="All"):
        return self.activity_logs(actor, self.svc.logs.list(actor, search, user, role, action, 100000))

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
                  "Forms          : %s" % (e["form_mode"] if e["form_mode"] != "none" else "single version"), "",
                  "Attempts       : %d (%d still running)" % (st["attempts"], st["running"]),
                  "Submissions    : %d" % st["submissions"], "Average        : %s" % fmt_pct(st["avg_pct"]),
                  "Highest        : %s" % fmt_pct(st["max_pct"]), "Lowest         : %s" % fmt_pct(st["min_pct"]),
                  "Pass rate      : %s" % fmt_pct(st["pass_rate"]), "Focus losses   : %d" % st["total_focus"], "",
                  "Grade distribution: " + ", ".join("%s=%d" % (gr, n) for gr, n in st["grades"].items()), "",
                  "QUESTION PERFORMANCE", "-" * 72]
        for i, q in enumerate(st["per_question"], 1):
            lines.append("%2d. [%5s%% correct] %s" % (i, fmt_num(q["rate"]), q["question"][:58]))
        lines += ["", "RESULTS", "-" * 72]
        for r in self.svc.grading.list_results(actor, exam_id=exam_id):
            lines.append("%-28s form %-2s attempt %d  %6s/%-6s %6s%%  %s  %s" % (
                r["student_name"][:28], r.get("form_label") or "-", r["attempt_number"], fmt_num(r["final_score"]),
                fmt_num(r["total_marks"]), fmt_num(r["percentage"]), r["letter_grade"],
                GRADING_LABELS[r["grading_status"]]))
        return self._txt(actor, "exam_summary_%s" % e["course_code"], lines)

    def student_result_txt(self, actor, result_id):
        r, answers = self.svc.grading.detail(actor, result_id)
        lines = self._banner("INDIVIDUAL STUDENT RESULT", actor)
        lines += ["Student        : %s (%s)" % (r["student_name"], r["student_number"] or r["student_username"]),
                  "Examination    : %s" % r["exam_title"], "Course         : %s - %s" % (r["course_code"],
                                                                                         r["course_name"]),
                  "Form           : %s" % (r.get("form_label") or "-"), "Attempt        : %d" % r["attempt_number"],
                  "Submitted      : %s" % fmt_ts(r["submitted_at"]),
                  "Score          : %s / %s%s" % (fmt_num(r["final_score"]), fmt_num(r["total_marks"]),
                                                   "  (PROVISIONAL - %s mark(s) awaiting manual grading)"
                                                   % fmt_num(r["pending_marks"]) if r["is_provisional"] else ""),
                  "Percentage     : %s" % fmt_pct(r["percentage"]), "Letter grade   : %s" % r["letter_grade"],
                  "Outcome        : %s" % ("PASSED" if r["passed"] else "NOT PASSED"),
                  "Correct        : %d   Incorrect: %d   Unanswered: %d   Pending: %d of %d" % (
                      r["correct_count"], r["incorrect_count"], r["unanswered_count"], r["pending_count"],
                      r["question_count"])]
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
                opts = {o["key"]: o["text"] for o in a["options"]}
                given = a["text_answer"] or ", ".join(opts.get(k, k) for k in a["selected"]) or "(not answered)"
                lines.append("   Answer      : %s" % given)
                if a.get("correct_keys") is not None and a["type"] != "essay":
                    lines.append("   Correct     : %s" % (", ".join(opts[k] for k in a["correct_keys"] if k in opts)
                                                         or " | ".join(a.get("accepted") or [])))
                if "awarded_marks" in a:
                    lines.append("   Marks       : %s / %s" % ("pending" if a["pending"] else fmt_num(a["awarded_marks"]),
                                                               fmt_num(a["max_marks"])))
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
                      "Published/open : %d" % sum(1 for x in exams if x["eff_status"] in ("published", "active"))]
        lines += ["Results        : %d" % len(visible)]
        if visible:
            pcts = [r["percentage"] for r in visible]
            lines += ["Average        : %s" % fmt_pct(sum(pcts) / len(pcts)), "Highest        : %s" % fmt_pct(max(pcts)),
                      "Lowest         : %s" % fmt_pct(min(pcts)),
                      "Pass rate      : %s" % fmt_pct(100.0 * sum(1 for r in visible if r["passed"]) / len(visible))]
            dist = {gr: 0 for gr in "ABCF"}
            for r in visible:
                dist[r["letter_grade"]] = dist.get(r["letter_grade"], 0) + 1
            lines += ["", "GRADE DISTRIBUTION", "-" * 72]
            for gr, n in dist.items():
                lines.append("  %s  %-40s %d" % (gr, "#" * int(40 * n / len(visible)), n))
        else:
            lines.append("No released results yet.")
        return self._txt(actor, "performance_report", lines)
