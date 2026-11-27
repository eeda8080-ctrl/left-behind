# -*- coding: utf-8 -*-
"""QMS PRO desktop screens (Tkinter). Works in local mode (database on this computer)
and in server mode (central QMS PRO server) through the same service API."""
import os
import re
import csv
import sys
import json
import math
import time
import platform
import tkinter as tk
from tkinter import ttk
from datetime import datetime, timedelta

from .core import (CFG, APP_NAME, APP_SUBTITLE, APP_VERSION, COURSE_TAG, INPUT_TS_FMT, ROLE_LABELS, STATUS_LABELS,
                   GRADING_LABELS, DIFFICULTIES, CATEGORIES, QUESTION_TYPES, OBJECTIVE_TYPES, TYPE_LABELS, FORM_MODES,
                   QMSError, ValidationError, AttemptClosed, log, now_dt, parse_ts, fmt_ts, fmt_input_ts, fmt_clock,
                   fmt_num, fmt_pct, letter_grade, initials, to_float, to_int, open_path, generate_password)
from .db import Database, DatabaseError
from .services import Services, QuestionService
from .i18n import T, tr, D, is_rtl, shape, has_arabic, set_language
from .msauth import MicrosoftConfig, interactive_token
from .ui_kit import (C, F, Fonts, Motion, Loop, apply_palette, blend, bg_of, status_color, grade_color, round_rect,
                     label, Button, Card, Badge, Field, TextArea, combo, Toggle, ScrollFrame, Table, ProgressBar,
                     Spinner, ParticleField, StatCard, BarChart, Ring, Confetti, ToastManager, Modal, TF,
                     confirm, alert, prompt, prompt_new_password, Form, USER_PREF_DEFAULTS, PALETTES)


# =============================================================================
# SCREENS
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
            cv.create_text(cx, cy + 150, text=T(APP_SUBTITLE), fill=blend(C["bg"], C["muted"], self.sub_p),
                           font=F(16), tags="ui")
            cv.create_text(cx, cy + 176, text="%s  •  Version %s" % (COURSE_TAG, APP_VERSION),
                           fill=blend(C["bg"], C["border"], self.sub_p), font=F(12), tags="ui")
        bw = min(420, w - 80)
        by = cy + 230
        round_rect(cv, cx - bw / 2, by, cx + bw / 2, by + 6, 3, fill=C["border"], outline="", tags="ui")
        if self.progress > 0:
            round_rect(cv, cx - bw / 2, by, cx - bw / 2 + max(6, bw * self.progress), by + 6, 3,
                       fill=C["primary"], outline="", tags="ui")
        cv.create_text(cx, by + 26, text=T(self.error or self.status), fill=C["danger"] if self.error else C["muted"],
                       font=F(12), tags="ui", width=bw + 100)
        cv.create_text(cx + bw / 2, by - 12, text="%d%%" % int(self.progress * 100), anchor="e",
                       fill=C["muted"], font=F(11, "bold"), tags="ui")


class NavItem(tk.Frame):
    def __init__(self, master, icon, text, command):
        super().__init__(master, bg=C["bg2"], cursor="hand2", height=42)
        self.command = command
        self.active = False
        self.icon = tk.Label(self, text=icon, font=F(15), fg=C["muted"], bg=C["bg2"], width=2)
        self.icon.pack(side=D.L, padx=(18, 8))
        self.lbl = tk.Label(self, text=T(text), font=F(13), fg=C["muted"], bg=C["bg2"], anchor=D.W)
        self.lbl.pack(side=D.L, fill="x", expand=True)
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
        side.pack(side=D.L, fill="y")
        side.pack_propagate(False)
        tk.Frame(self, bg=C["border"], width=1).pack(side=D.L, fill="y")
        logo = tk.Canvas(side, height=78, bg=C["bg2"], highlightthickness=0)
        logo.pack(fill="x")
        draw_logo(logo, 42, 40, 19)
        logo.create_text(70, 31, text="QMS PRO", anchor="w", fill=C["text"], font=F(18, "bold"))
        logo.create_text(70, 52, text=T(ROLE_LABELS[user["role"]]).upper(), anchor="w", fill=C["cyan"],
                         font=F(10, "bold"))
        tk.Label(side, text=T("NAVIGATION"), font=F(10, "bold"), fg=blend(C["muted"], C["bg2"], 0.35),
                 bg=C["bg2"], anchor=D.W).pack(fill="x", padx=22, pady=(6, 6))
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
        av.pack(side=D.L)
        av.create_oval(2, 2, 38, 38, fill=blend(C["bg2"], C["purple"], 0.55), outline=C["purple"])
        av.create_text(20, 20, text=initials(user["full_name"]), fill="#FFFFFF", font=F(13, "bold"))
        info = tk.Frame(chip, bg=C["bg2"])
        info.pack(side=D.L, padx=10, fill="x", expand=True)
        name = user["full_name"] if len(user["full_name"]) <= 22 else user["full_name"][:21] + "…"
        tk.Label(info, text=shape(name), font=F(13, "bold"), fg=C["text"], bg=C["bg2"], anchor=D.W).pack(fill="x")
        tk.Label(info, text="@" + user["username"], font=F(11), fg=C["muted"], bg=C["bg2"], anchor=D.W).pack(fill="x")
        out = NavItem(bottom, "↩", "Logout", self.app.logout)
        out.pack(fill="x", pady=(10, 0))
        main = tk.Frame(self, bg=C["bg"])
        main.pack(side=D.L, fill="both", expand=True)
        top = tk.Frame(main, bg=C["bg"], height=70)
        top.pack(fill="x", padx=30, pady=(16, 0))
        titles = tk.Frame(top, bg=C["bg"])
        titles.pack(side=D.L)
        self.crumb = label(titles, "", 11, "bold", C["muted"])
        self.crumb.pack(anchor=D.W)
        self.title_lbl = label(titles, "", 24, "bold")
        self.title_lbl.pack(anchor=D.W)
        right = tk.Frame(top, bg=C["bg"])
        right.pack(side=D.R)
        Button(right, "English" if is_rtl() else "العربية", lambda: app.set_language("en" if is_rtl() else "ar"),
               kind="ghost", font=F(12, "bold"), height=34).pack(side=D.R, padx=(10, 0))
        if (app.status or {}).get("demo"):
            Badge(right, "DEMO ENVIRONMENT - sample data, not real university records", C["warning"]).pack(
                side=D.R, padx=(10, 0))
        if app.remote:
            Badge(right, "Server mode", C["cyan"]).pack(side=D.R, padx=(10, 0))
        self.bell = Button(right, "Notifications", self.show_notifications, kind="secondary", icon="◉",
                           font=F(12, "bold"))
        self.bell.pack(side=D.R, padx=(10, 0))
        self.clock = label(right, "", 12, color=C["muted"])
        self.clock.pack(side=D.R)
        self.content = tk.Frame(main, bg=C["bg"])
        self.content.pack(fill="both", expand=True, padx=30, pady=(10, 20))
        self.clock_loop = Loop(self, 5000, self._tick_clock).start()
        self._tick_clock()
        self.navigate(start, **start_kw)

    def _tick_clock(self):
        self.clock.configure(text=now_dt().strftime("%Y-%m-%d  •  %H:%M" if is_rtl() else
                                                    "%A, %d %B %Y  •  %H:%M"))
        try:
            n = self.app.svc.notify.unread_count(self.user)
        except (QMSError,) + DatabaseError:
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
        self.title_lbl.configure(text=T(getattr(page, "page_title", None) or text))
        self.crumb.configure(text=("%s  /  %s" % (T(ROLE_LABELS[self.user["role"]]), T(text))).upper())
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
        label(wrap, "⌕", 16, color=C["muted"]).pack(side=D.L, padx=6)
        field = Field(wrap, width=width)
        field.pack(side=D.L)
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
            b.pack(side=D.L, padx=(0, 8), pady=2)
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
        label(head, title, 16, "bold").pack(anchor=D.W)
        if subtitle:
            label(head, subtitle, 12, color=C["muted"]).pack(anchor=D.W)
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
        card.grid(row=i // columns, column=(columns - 1 - i % columns) if is_rtl() else i % columns, sticky="ew", padx=(0 if i % columns == 0 else 12, 0),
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
            tk.Frame(card, bg=col, width=3).pack(side=D.L, fill="y")
            inner = tk.Frame(card, bg=C["card"])
            inner.pack(side=D.L, fill="x", expand=True, padx=12, pady=8)
            top = tk.Frame(inner, bg=C["card"])
            top.pack(fill="x")
            label(top, n["title"], 13, "bold").pack(side=D.L)
            label(top, fmt_ts(n["created_at"]), 11, color=C["muted"]).pack(side=D.R)
            if n["message"]:
                label(inner, n["message"], 12, color=C["muted"], wraplength=440, justify=D.JL).pack(anchor=D.W)
        app.svc.notify.mark_all_read(app.user)
        self.add_button("Close", self.close, "primary")


# =============================================================================
# 5b. PAGES - overviews, user management, question bank, examinations
# =============================================================================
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
        hero = HeroBanner(root, TF("Welcome back, %s", self.user["full_name"]),
                          "Full oversight of students, instructors, examinations and grades.")
        hero.pack(fill="x", pady=(0, 16))
        s = self.svc.stats.admin(self.user)
        stat_grid(root, [
            ("Total students", s["students"], "◉", C["primary"]),
            ("Total instructors", s["instructors"], "✦", C["purple"]),
            ("Courses", s["courses"], "▦", C["cyan"]),
            ("Total examinations", s["exams"], "▣", C["cyan"]),
            ("Active examinations", s["active"], "▶", C["success"]),
            ("Completed examinations", s["completed"], "✔", C["warning"]),
            ("Examination attempts", s["attempts"], "↻", C["primary"]),
            ("Average performance", s["avg"] or 0, "★", C["success"], {"suffix": "%", "decimals": 1}),
        ])
        label(root, "", 4).pack()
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
        x, an = (w - 28, "e") if is_rtl() else (28, "w")
        self.create_text(x, h / 2 - 14, text=T(self.title), anchor=an, fill="#FFFFFF", font=F(24, "bold"))
        self.create_text(x, h / 2 + 18, text=T(self.subtitle), anchor=an, fill=blend(C["text"], C["card"], 0.2),
                         font=F(13))


class InstructorOverviewPage(Page):
    page_title = "Instructor Overview"

    def build(self):
        sf = ScrollFrame(self, bg=C["bg"])
        sf.pack(fill="both", expand=True)
        root = sf.inner
        title = self.user.get("title") or ""
        HeroBanner(root, TF("Welcome, %s", ("%s %s" % (title, self.user["full_name"])).strip()),
                   "Import, verify, publish and grade your examinations.").pack(fill="x", pady=(0, 16))
        s = self.svc.stats.instructor(self.user)
        stat_grid(root, [
            ("My courses", s["courses"], "▦", C["cyan"]),
            ("My examinations", s["exams"], "▣", C["primary"]),
            ("Draft examinations", s["drafts"], "✎", C["muted"]),
            ("Published", s["published"], "↗", C["cyan"]),
            ("Active (open now)", s["active"], "▶", C["success"]),
            ("Completed", s["completed"], "✔", C["warning"]),
            ("Student submissions", s["submissions"], "✉", C["purple"]),
            ("Average student score", s["avg"], "★", C["success"], {"suffix": "%", "decimals": 1}),
            ("Awaiting manual grading", s["manual"], "⏳", C["danger"]),
        ], columns=3)
        row = tk.Frame(root, bg=C["bg"])
        row.pack(fill="both", expand=True, pady=(6, 0))
        row.grid_columnconfigure(0, weight=2, uniform="r")
        row.grid_columnconfigure(1, weight=3, uniform="r")
        qa = Card(row)
        qa.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.section(qa.body, "Quick actions")
        for text, key, kind, icon in (("Import an examination (PDF / text)", "import", "cyan", "⇩"),
                                      ("Review answer keys", "review", "success", "☑"),
                                      ("Create a new examination", "create", "primary", "✚"),
                                      ("Review pending submissions", "grading", "purple", "✎"),
                                      ("Open the question bank", "questions", "secondary", "☰"),
                                      ("Export reports", "reports", "secondary", "⇩")):
            Button(qa.body, text, lambda k=key: self.shell.navigate(k), kind=kind, icon=icon,
                   width=300).pack(anchor=D.W, pady=5)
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
            self.add_button("Generate Password", self.generate, "ghost", side=D.L)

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
        self.search.pack(side=D.L)
        self.inactive = Toggle(bar, "Show inactive", True, command=self.refresh)
        self.inactive.pack(side=D.L, padx=16)
        Button(bar, "Add %s" % noun, self.add, kind="primary", icon="✚").pack(side=D.R)
        if self.role == "student":
            Button(bar, "Import Students CSV", lambda: (StudentImportDialog(self).show(), self.refresh()),
                   kind="secondary", icon="⇩").pack(side=D.R, padx=8)
        if self.role == "student":
            cols = [("id", "ID", 50, "center"), ("username", "Username", 120), ("full_name", "Full name", 180),
                    ("student_number", "Student No.", 110), ("program", "Program", 160), ("email", "Email", 180),
                    ("course_count", "Courses", 70, "center"), ("attempt_count", "Attempts", 80, "center"),
                    ("avg_pct", "Avg %", 70, "center", fmt_pct_cell),
                    ("is_active", "Status", 80, "center", lambda v, r: "Active" if v else "Inactive"),
                    ("last_login", "Last login", 140, "w", fmt_ts_cell)]
        else:
            cols = [("id", "ID", 50, "center"), ("username", "Username", 120),
                    ("full_name", "Name", 200, "w", lambda v, r: ("%s %s" % (r.get("title") or "", v)).strip()),
                    ("department", "Department", 160), ("email", "Email", 180),
                    ("teach_count", "Courses", 70, "center"), ("exam_count", "Exams", 70, "center"),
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
            self.app.toast("Account created.", "success")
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
            cell.pack(side=D.L, padx=(0, 8), fill="x", expand=True)
            label(cell, k.upper(), 10, "bold", C["muted"]).pack(anchor=D.W, padx=12, pady=(8, 0))
            label(cell, v, 13, "bold").pack(anchor=D.W, padx=12, pady=(0, 8))
        label(self.body, "Examination history & grades", 15, "bold", bg=C["bg2"]).pack(anchor=D.W, pady=(4, 6))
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
        self.add_button("Export Results CSV", self.export, "secondary", side=D.L)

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
        nb.add(f1, text=T("Examinations created"))
        nb.add(f2, text=T("Activity"))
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
        self.search.pack(side=D.L)
        self.course_map = course_choices(self, "All courses")
        self.course_cb = combo(bar, list(self.course_map), list(self.course_map)[0], width=20, command=self.refresh)
        self.course_cb.pack(side=D.L, padx=(10, 0))
        label(bar, "Status", 12, "bold", C["muted"]).pack(side=D.L, padx=(14, 6))
        self.status = combo(bar, ["All"] + [STATUS_LABELS[k] for k in ("draft", "scheduled", "published", "active",
                                                                        "closed", "archived")],
                            status, width=12, command=self.refresh)
        self.status.pack(side=D.L)
        Button(bar, "New Examination", self.new, kind="primary", icon="✚").pack(side=D.R)
        legend = tk.Frame(self, bg=C["bg"])
        legend.pack(fill="x", pady=(0, 8))
        for key in ("draft", "scheduled", "published", "active", "closed", "archived"):
            Badge(legend, STATUS_LABELS[key], status_color(key)).pack(side=D.L, padx=(0, 6))
        label(legend, "Published = open with no closing date  •  Active = open inside a running time window",
              11, color=C["muted"]).pack(side=D.L, padx=10)
        cols = [("id", "ID", 46, "center"), ("title", "Title", 230), ("course_code", "Course", 80)]
        if self.user["role"] == "admin" or self.user.get("full_access"):
            cols.append(("creator_name", "Owner", 140))
        cols += [("eff_status", "Status", 90, "w", lambda v, r: STATUS_LABELS[v]),
                 ("question_count", "Qs", 46, "center"),
                 ("form_total", "Forms", 56, "center", lambda v, r: str(v) if r["form_mode"] != "none" else "-"),
                 ("duration_minutes", "Duration", 76, "center", lambda v, r: "%d min" % v),
                 ("start_at", "Availability", 230, "w", fmt_window),
                 ("submission_count", "Submissions", 90, "center"),
                 ("avg_pct", "Avg %", 66, "center", fmt_pct_cell)]
        self.table = Table(self, cols, height=13, on_open=lambda r: self.edit(), empty="No examinations found.")
        self.table.pack(fill="both", expand=True)
        self.action_bar(self, [("Edit", self.edit, "primary"), ("Preview", self.preview),
                               ("Forms & Assignment", self.forms_dialog, "purple"), ("Live Monitor", self.monitor),
                               ("Statistics", self.stats), ("Submissions", self.submissions),
                               ("Duplicate", self.duplicate)])
        self.action_bar(self, [("Publish", self.publish, "success"), ("Open Now", self.open_now, "cyan"),
                               ("Close", self.close_exam, "warning"), ("Release Results", self.release, "purple"),
                               ("Release Answer Key", self.release_key),
                               ("Archive", self.archive), ("Delete", self.delete, "danger")])
        self.refresh()

    def refresh(self):
        rows = self.run(self.svc.exams.list, self.user, self.search.field.get().strip(), self.status.var.get(),
                        None, self.course_map.get(self.course_cb.var.get()))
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

    def forms_dialog(self):
        row = self.need(self.table, "an examination")
        if row:
            FormsDialog(self, row["id"]).show()
            self.refresh()

    def monitor(self):
        row = self.need(self.table, "an examination")
        if row:
            MonitorDialog(self, row["id"]).show()

    def release_key(self):
        row = self.need(self.table, "an examination")
        if row and confirm(self, "Release answer key", "Allow students to see the correct answers of '%s' in their "
                           "answer review?" % row["title"], ok="Release", kind="warning"):
            self.run(self.svc.exams.release_answer_key, self.user, row["id"], ok="Answer key released.")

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
            questions = page.svc.exams.questions_for(page.user, exam_id)
            for q in questions:
                q["marks"] = q["link_marks"]
        super().__init__(page, "Student Preview", width=820, height=700,
                         subtitle="This is what students see. Correct answers are hidden unless you show the key.")
        self.exam, self.questions = exam, questions
        top = tk.Frame(self.body, bg=C["bg2"])
        top.pack(fill="x", pady=(0, 8))
        self.key = Toggle(top, "Show answer key (staff only)", False, command=self.render)
        self.key.pack(side=D.L)
        self.sf = ScrollFrame(self.body, bg=C["bg2"])
        self.sf.pack(fill="both", expand=True)
        self.render()
        self.add_button("Close", self.close, "primary")

    def render(self):
        for w in self.sf.inner.winfo_children():
            w.destroy()
        render_exam_preview(self.sf.inner, self.exam, self.questions, self.key.get())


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
        label(left.body, "Grade distribution", 14, "bold").pack(anchor=D.W)
        BarChart(left.body, st["grades"], grade_palette(), height=200).pack(fill="x")
        label(left.body, "Highest %s  •  Lowest %s  •  Attempts %d (%d running)" % (
            fmt_pct(st["max_pct"]), fmt_pct(st["min_pct"]), st["attempts"], st["running"]), 12,
            color=C["muted"]).pack(anchor=D.W, pady=(6, 0))
        right = Card(row)
        right.grid(row=0, column=1, sticky="nsew")
        label(right.body, "Question performance", 14, "bold").pack(anchor=D.W, pady=(0, 6))
        t = Table(right.body, [("question", "Question", 300), ("type", "Type", 100, "w", lambda v, r: type_label(v)),
                               ("topic", "Topic", 100),
                               ("answered", "Attempts", 70, "center"), ("correct", "Correct", 70, "center"),
                               ("rate", "Correct %", 80, "center", lambda v, r: fmt_pct(v))], height=9,
                  empty="No graded attempts yet.")
        t.pack(fill="both", expand=True)
        t.set_rows(st["per_question"], key=None,
                   tags=lambda r: "success" if r["rate"] >= 70 else ("warning" if r["rate"] >= 40 else "danger"))
        self.add_button("Close", self.close, "primary")


# =============================================================================
# 5c. PAGES - submissions, grading (with audit), results, leaderboard, reports
# =============================================================================
def app_of(widget):
    """The QMSApp instance (Tk root) that owns any widget."""
    return widget._root()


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
                answer_card(sf.inner, a, staff=app.user["role"] != "student")
        if r.get("feedback"):
            fb = Card(sf.inner, bg=C["card"])
            fb.pack(fill="x", pady=8, padx=(0, 8))
            label(fb.body, "INSTRUCTOR FEEDBACK", 11, "bold", C["purple"]).pack(anchor=D.W)
            label(fb.body, r["feedback"], 13, wraplength=760, justify=D.JL).pack(anchor=D.W, pady=(4, 0))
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
            self.nb.add(fr, text=T(name))
        self.add_button("Close", self.close, "primary")
        self.add_button("Export Result (TXT)", self.export, "secondary", side=D.L)
        self.render()

    def render(self):
        self.r, self.answers = self.svc.grading.detail(self.user, self.result_id)
        r = self.r
        for w in self.summary.winfo_children():
            w.destroy()
        for tab in self.tabs:
            for w in tab.winfo_children():
                w.destroy()
        if r["is_provisional"]:
            box = tk.Frame(self.summary, bg=blend(C["bg2"], C["warning"], 0.15), highlightthickness=1,
                           highlightbackground=C["warning"])
            box.grid(row=2, column=0, columnspan=6, sticky="ew", pady=(6, 0))
            label(box, T("%d written answer(s) awaiting manual grading (%s marks). The result is provisional until "
                         "they are graded." % (r["pending_count"], fmt_num(r["pending_marks"]))), 12, "bold",
                  C["warning"]).pack(anchor=D.W, padx=10, pady=6)
        cells = [("Student", "%s\n%s" % (r["student_name"], r["student_number"] or "@" + r["student_username"]),
                  C["text"]),
                 ("Examination", "%s\n%s %s" % (r["exam_title"][:30], T("Form"), r.get("form_label") or "-"),
                  C["text"]),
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
            label(cell, k.upper(), 10, "bold", C["muted"]).pack(anchor=D.W, padx=10, pady=(8, 0))
            label(cell, v, 13, "bold", col, justify=D.JL).pack(anchor=D.W, padx=10, pady=(2, 8))
        label(self.summary, "Submitted %s  •  focus losses: %d  •  clock anomalies: %d%s" % (
            fmt_ts(r["submitted_at"]), r["focus_loss_count"], r.get("clock_anomalies") or 0,
            ("  •  last graded by %s on %s" % (r["grader_name"], fmt_ts(r["graded_at"])))
            if r.get("grader_name") else ""), 11, color=C["muted"], bg=C["bg2"]).grid(
            row=1, column=0, columnspan=6, sticky=D.W, pady=(6, 0))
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
        label(bottom, "Reason (required when changing automatic marks)", 12, "bold", C["muted"],
              bg=C["bg2"]).pack(side=D.L)
        self.q_reason = Field(bottom, width=46)
        self.q_reason.pack(side=D.L, padx=8, fill="x", expand=True)
        Button(bottom, "Save Marks & Comments", self.save_question_marks, kind="primary").pack(side=D.R)
        sf = ScrollFrame(tab, bg=C["bg2"])
        sf.pack(fill="both", expand=True, pady=(8, 0))

        self.comment_fields = {}

        def marks_factory(foot, a):
            label(foot, "Awarded marks", 12, "bold", C["muted"]).pack(side=D.L)
            f = Field(foot, "" if a["awarded_marks"] is None else fmt_num(a["awarded_marks"]), width=6)
            f.pack(side=D.L, padx=8)
            label(foot, T("of %s   (automatic: %s)" % (fmt_num(a["max_marks"]), "manual" if a["needs_manual"]
                                                          else fmt_num(a["auto_marks"]))), 12,
                  color=C["muted"]).pack(side=D.L)
            for frac, txt in ((0, "0"), (0.5, "Half"), (1, "Full")):
                Button(foot, txt, lambda fl=f, v=frac * float(a["max_marks"]): fl.set(fmt_num(v)), kind="ghost",
                       font=F(11, "bold"), height=28, padx=10).pack(side=D.L, padx=2)
            self.mark_fields[a["id"]] = f
            crow = tk.Frame(foot.master, bg=C["card"])
            crow.pack(fill="x", pady=(6, 0))
            label(crow, "Comment to student", 11, "bold", C["muted"]).pack(side=D.L)
            c = Field(crow, a.get("grader_comment", ""), width=60)
            c.pack(side=D.L, fill="x", expand=True, padx=8)
            self.comment_fields[a["id"]] = c
        for a in self.answers or []:
            answer_card(sf.inner, a, staff=True, marks_widget_factory=marks_factory)

    def _tab_overall(self):
        tab = self.tabs[1]
        r = self.r
        card = Card(tab)
        card.pack(fill="x", pady=(10, 0))
        label(card.body, "Set the overall score directly", 15, "bold").pack(anchor=D.W)
        label(card.body, "Use this for bonus marks or corrections. The value must be between 0 and %s."
              % fmt_num(r["total_marks"]), 12, color=C["muted"]).pack(anchor=D.W, pady=(2, 10))
        row = tk.Frame(card.body, bg=C["card"])
        row.pack(fill="x")
        label(row, "New score", 12, "bold", C["muted"]).pack(side=D.L)
        self.new_score = Field(row, fmt_num(r["final_score"]), width=8, on_change=self._preview_score)
        self.new_score.pack(side=D.L, padx=8)
        label(row, "/ %s" % fmt_num(r["total_marks"]), 13, "bold").pack(side=D.L)
        self.score_preview = label(row, "", 13, "bold", C["cyan"])
        self.score_preview.pack(side=D.L, padx=16)
        label(card.body, "Reason / comment *", 12, "bold", C["muted"]).pack(anchor=D.W, pady=(12, 4))
        self.s_reason = TextArea(card.body, height=3)
        self.s_reason.pack(fill="x")
        Button(card.body, "Save Revised Grade", self.save_score, kind="primary").pack(anchor=D.W, pady=(10, 0))
        self._preview_score()
        card2 = Card(tab)
        card2.pack(fill="x", pady=(12, 0))
        label(card2.body, "Restore the original automatic score", 15, "bold").pack(anchor=D.W)
        label(card2.body, "Original: %s / %s (%s). Per-question marks are restored too; the change is audited."
              % (fmt_num(r["auto_score"]), fmt_num(r["total_marks"]), r["auto_letter_grade"]), 12,
              color=C["muted"]).pack(anchor=D.W, pady=(2, 8))
        row2 = tk.Frame(card2.body, bg=C["card"])
        row2.pack(fill="x")
        self.r_reason = Field(row2, "Restored the original automatic score", width=46)
        self.r_reason.pack(side=D.L, fill="x", expand=True)
        Button(row2, "Restore Original", self.restore, kind="warning").pack(side=D.L, padx=8)
        Button(row2, "Mark as Reviewed (no change)", self.mark_reviewed, kind="secondary").pack(side=D.L)

    def _preview_score(self):
        try:
            v = float(self.new_score.get())
            total = float(self.r["total_marks"])
            if v < 0 or v > total:
                raise ValueError
            pct = v / total * 100
            self.score_preview.configure(text=TF("→ %s  •  grade %s", fmt_pct(round(pct, 2)),
                                                                              letter_grade(pct)),
                                         fg=grade_color(letter_grade(pct)))
        except ValueError:
            self.score_preview.configure(text=TF("Enter a number between 0 and %s", fmt_num(self.r["total_marks"])),
                                         fg=C["danger"])

    def _tab_feedback(self):
        tab = self.tabs[2]
        card = Card(tab)
        card.pack(fill="both", expand=True, pady=(10, 0))
        label(card.body, "Feedback for the student", 15, "bold").pack(anchor=D.W)
        label(card.body, "Students see feedback and their grade only when the result is released.", 12,
              color=C["muted"]).pack(anchor=D.W, pady=(2, 8))
        self.feedback = TextArea(card.body, self.r["feedback"], height=8)
        self.feedback.pack(fill="both", expand=True)
        self.release = Toggle(card.body, "Release result & feedback to the student", bool(self.r["released"]))
        self.release.pack(anchor=D.W, pady=10)
        Button(card.body, "Save Feedback", self.save_feedback, kind="primary").pack(anchor=D.W)

    def _tab_history(self):
        rows = self.svc.grading.history(self.user, result_id=self.result_id)
        t = Table(self.tabs[3], [("adjusted_at", "When", 150, "w", fmt_ts_cell),
                                 ("adjustment_type", "Type", 130, "w",
                                  lambda v, r: {"question_marks": "Partial marks", "manual_score": "Manual score",
                                                "restore_original": "Restored original",
                                                "manual_grading": "Manual grading"}.get(v, v)),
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
              bg=C["bg2"]).pack(anchor=D.W, pady=(10, 6))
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
        marks = {aid: f.get().strip() for aid, f in self.mark_fields.items()}
        comments = {aid: f.get() for aid, f in self.comment_fields.items()}
        value, ok = self._call(self.svc.grading.adjust_question_marks, self.user, self.result_id, marks,
                               self.q_reason.get(), comments)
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
                      ("form_label", "Form", 50, "center", lambda v, r: v or "-"),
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
        label(bar, "Examination", 12, "bold", C["muted"]).pack(side=D.L, padx=(0, 6))
        self.exam_cb = combo(bar, names, current, width=34, command=self.refresh)
        self.exam_cb.pack(side=D.L)
        label(bar, "Status", 12, "bold", C["muted"]).pack(side=D.L, padx=(14, 6))
        self.status_cb = combo(bar, ["All"] + list(GRADING_LABELS.values()), self.default_status, width=14,
                               command=self.refresh)
        self.status_cb.pack(side=D.L)
        self.search = self.search_box(bar, "Search", self.refresh, width=20)
        self.search.pack(side=D.L, padx=(14, 0))
        self.info = label(self, "", 12, color=C["muted"])
        self.info.pack(anchor=D.W, pady=(0, 6))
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
        self.info.configure(text=T("%d submission(s)  •  %d pending review  •  %d attempt(s) in progress "
                                 "right now" % (len(rows), pending, running)))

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
        label(bar, "Examination", 12, "bold", C["muted"]).pack(side=D.L, padx=(0, 6))
        self.exam_cb = combo(bar, names, current, width=34, command=self.refresh)
        self.exam_cb.pack(side=D.L)
        label(bar, "Status", 12, "bold", C["muted"]).pack(side=D.L, padx=(14, 6))
        self.status_cb = combo(bar, ["All"] + list(GRADING_LABELS.values()), "All", width=14, command=self.refresh)
        self.status_cb.pack(side=D.L)
        self.search = self.search_box(bar, "Search", self.refresh, width=20)
        self.search.pack(side=D.L, padx=(14, 0))
        nb = ttk.Notebook(self, style="QMS.TNotebook")
        nb.pack(fill="both", expand=True)
        t1, t2 = tk.Frame(nb, bg=C["bg"]), tk.Frame(nb, bg=C["bg"])
        nb.add(t1, text=T("Results"))
        nb.add(t2, text=T("Grade Adjustment History"))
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
        label(bar, "Examination", 12, "bold", C["muted"]).pack(side=D.L, padx=(0, 6))
        self.exam_cb = combo(bar, list(self.exam_map), list(self.exam_map)[0], width=40, command=self.refresh)
        self.exam_cb.pack(side=D.L)
        if self.user["role"] != "student":
            Button(bar, "Export CSV", self.export, kind="secondary", icon="⇩").pack(side=D.R)
        label(bar, "Ties share a rank (same percentage and score).", 11, color=C["muted"]).pack(side=D.L, padx=12)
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


class LogsPage(Page):
    page_title = "Activity Logs"

    def build(self):
        bar = self.toolbar()
        self.search = self.search_box(bar, "Search", self.refresh, width=20)
        self.search.pack(side=D.L)
        label(bar, "User", 12, "bold", C["muted"]).pack(side=D.L, padx=(12, 6))
        self.user_f = Field(bar, width=12, on_change=self._debounce)
        self.user_f.pack(side=D.L)
        label(bar, "Role", 12, "bold", C["muted"]).pack(side=D.L, padx=(12, 6))
        self.role_cb = combo(bar, ("All", "Admin", "Instructor", "Student", "System", "Unknown"), "All", width=10,
                             command=self.refresh)
        self.role_cb.pack(side=D.L)
        label(bar, "Action", 12, "bold", C["muted"]).pack(side=D.L, padx=(12, 6))
        self.action_cb = combo(bar, ["All"] + self.svc.logs.actions(self.user), "All", width=20, command=self.refresh)
        self.action_cb.pack(side=D.L)
        self.table = Table(self, [("id", "ID", 56, "center"), ("created_at", "Time", 150, "w", fmt_ts_cell),
                                  ("username", "User", 120), ("role", "Role", 90), ("action", "Action", 180),
                                  ("record_type", "Record", 80),
                                  ("record_id", "Record ID", 76, "center"), ("details", "Details", 360)], height=15)
        self.table.pack(fill="both", expand=True)
        self.count = label(self, "", 12, color=C["muted"])
        self.count.pack(anchor=D.W, pady=(6, 0))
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
            self.count.configure(text=TF("Showing %d most recent matching entries", len(rows)))

    def export(self):
        path = self.run(self.svc.reports.activity_logs_filtered, self.user, self.search.field.get().strip(),
                        self.user_f.get().strip(), self.role_cb.var.get(), self.action_cb.var.get())
        if path:
            self.app.toast("Saved %s" % os.path.basename(path), "success", "CSV exported")


# ---------------------------------------------------------------- settings / profile
class PreferencesCard(Card):
    """Per-user personalisation (theme, motion, notifications)."""

    def __init__(self, master, page):
        super().__init__(master)
        self.page = page
        prefs = page.svc.settings.user_prefs(page.user)
        page.section(self.body, "Appearance & notifications", "Saved for your account on this database.")
        f = self.form = Form(self.body, 2, bg=C["card"])
        f.pack(fill="x")
        f.combo("theme", "Colour theme", list(PALETTES), prefs["theme"] if prefs["theme"] in PALETTES
                else "Midnight Blue")
        f.combo("toast_duration", "Notification duration (seconds)", ("2.5", "3.5", "5", "8"),
                prefs["toast_duration"] if prefs["toast_duration"] in ("2.5", "3.5", "5", "8") else "3.5")
        f.combo("language", "Language", ["en", "ar"], prefs.get("language") or "en",
                labels={"en": "English", "ar": "العربية (Arabic)"})
        f.combo("arabic_shaping", "Arabic text rendering", ["auto", "on", "off"], prefs.get("arabic_shaping") or "auto",
                labels={"auto": "Automatic (recommended)", "on": "Always reshape (Linux style)",
                        "off": "Native (Windows / macOS)"},
                hint="Change only if Arabic letters look disconnected or reversed")
        f.toggle("reduced_motion", "Reduced motion (turn off animations)", prefs["reduced_motion"] == "1",
                 hint="Recommended on slow computers or for motion sensitivity")
        f.newline()
        f.toggle("toast_success", "Show success notifications", prefs["toast_success"] == "1")
        f.toggle("toast_info", "Show information notifications", prefs["toast_info"] == "1",
                 hint="Warnings and errors are always shown")
        Button(self.body, "Save & Apply", self.save, kind="primary").pack(anchor=D.W, pady=(10, 0))

    def save(self):
        v = self.form.values()
        try:
            for key in v:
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
        self.meter_lbl.pack(anchor=D.W)
        Button(self.body, "Update Password", self.save, kind="primary").pack(anchor=D.W, pady=(10, 0))

    def _strength(self):
        pw = self.form.get("new")
        score = sum([len(pw) >= 8, len(pw) >= 12, bool(re.search(r"[a-z]", pw) and re.search(r"[A-Z]", pw)),
                     bool(re.search(r"\d", pw)), bool(re.search(r"[^A-Za-z0-9]", pw))])
        names = ["Very weak", "Weak", "Fair", "Good", "Strong", "Excellent"]
        cols = [C["danger"], C["danger"], C["warning"], C["warning"], C["success"], C["success"]]
        self.meter.set(score / 5.0, color=cols[score])
        self.meter_lbl.configure(text=TF("Password strength: %s", tr(names[score])), fg=cols[score])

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
        av.pack(side=D.L)
        av.create_oval(4, 4, 80, 80, fill=blend(C["card"], C["purple"], 0.5), outline=C["purple"], width=2)
        av.create_text(42, 42, text=initials(u["full_name"]), fill="#FFFFFF", font=F(26, "bold"))
        info = tk.Frame(row, bg=C["card"])
        info.pack(side=D.L, padx=18)
        label(info, ("%s %s" % (u.get("title") or "", u["full_name"])).strip() if u["role"] == "instructor"
              else u["full_name"], 22, "bold").pack(anchor=D.W)
        label(info, "@%s  •  %s" % (u["username"], ROLE_LABELS[u["role"]]), 13, color=C["cyan"]).pack(anchor=D.W)
        extra = ["Member since %s" % fmt_ts(u["created_at"]), "Last login %s" % fmt_ts(u["last_login"])]
        if u["role"] == "student" and u["student_number"]:
            extra.insert(0, "Student No. %s" % u["student_number"])
        if u["role"] == "instructor" and u.get("department"):
            extra.insert(0, u["department"])
        label(info, "   •   ".join(extra), 12, color=C["muted"]).pack(anchor=D.W, pady=(4, 0))
        edit = Card(root)
        edit.pack(fill="x", pady=(12, 0), padx=(0, 8))
        self.section(edit.body, "Personal information")
        self.form = Form(edit.body, 2, bg=C["card"])
        self.form.pack(fill="x")
        self.form.entry("full_name", "Full name", u["full_name"])
        self.form.entry("email", "Email", u["email"])
        Button(edit.body, "Save Profile", self.save_profile, kind="primary").pack(anchor=D.W, pady=(8, 0))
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
        Button(sysc.body, "Save System Settings", self.save_system, kind="primary").pack(anchor=D.W, pady=(8, 0))
        PasswordCard(root, self).pack(fill="x", pady=(12, 0), padx=(0, 8))
        info = Card(root)
        info.pack(fill="x", pady=(12, 0), padx=(0, 8))
        self.section(info.body, "Application, database and integrations")
        data = self.svc.system.info(self.user)
        facts = [("Application", data["app"]), ("Database", data["database"]),
                 ("Schema version", str(data["schema"])),
                 ("Database size", "%.1f KB" % data["size_kb"] if data["size_kb"] else "-"),
                 ("Connection", TF("University server: %s", self.app.server_url) if self.app.remote
                  else T("Local database on this computer")),
                 ("Local OCR", data["ocr"]["message"]), ("Microsoft sign-in", data["microsoft"]["message"]),
                 ("Environment", "DEMO" if data["demo"] else "Production"),
                 ("Python / Tk", "%s / %s" % (platform.python_version(), tk.TkVersion)),
                 ("Exports folder (this computer)", CFG.export_dir)]
        grid = tk.Frame(info.body, bg=C["card"])
        grid.pack(fill="x")
        for i, (k, v) in enumerate(facts):
            label(grid, k, 12, "bold", C["muted"]).grid(row=i, column=1 if is_rtl() else 0, sticky=D.W, pady=2)
            label(grid, T(v), 12, wraplength=760).grid(row=i, column=0 if is_rtl() else 1, sticky=D.W, padx=16, pady=2)
        counts = "   ".join("%s: %d" % (n, c) for n, c in data["tables"])
        label(info.body, counts, 11, color=C["muted"], wraplength=900).pack(anchor=D.W, pady=(10, 0))
        acts = tk.Frame(info.body, bg=C["card"])
        acts.pack(anchor=D.W, pady=(10, 0))
        if data["dialect"] == "sqlite":
            Button(acts, "Back Up Database", self.backup, kind="secondary", icon="\u21E9").pack(side=D.L)
        Button(acts, "Open Exports Folder", self.open_exports, kind="secondary").pack(side=D.L, padx=8)
        lim = Card(root)
        lim.pack(fill="x", pady=(12, 0), padx=(0, 8))
        self.section(lim.body, "Examination integrity - honest limitations")
        label(lim.body, "• QMS PRO randomizes questions and options, enforces attempt limits, prevents duplicate "
                        "submissions, hides answers during attempts and logs focus changes.\n"
                        "• It runs locally and uses this computer's clock. Clock roll-backs during an open exam "
                        "are detected and logged, but there is no trusted server time.\n"
                        "• Tkinter cannot prevent screenshots, a second device, operating-system tools or other "
                        "outside help. Focus events are indicators for review, not proof.",
              12, color=C["muted"], justify=D.JL, wraplength=900).pack(anchor=D.W)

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
        os.makedirs(CFG.export_dir, exist_ok=True)
        if not open_path(CFG.export_dir):
            alert(self, "Exports folder", "Reports and backups are saved in:\n%s" % CFG.export_dir)

    def backup(self):
        path = self.run(self.svc.system.backup, self.user)
        if isinstance(path, str):
            self.app.toast("Backup saved as %s" % os.path.basename(path), "success")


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
            ("My courses", s["courses"], "▦", C["cyan"]),
            ("Available examinations", s["available"], "▶", C["primary"]),
            ("Completed examinations", s["completed"], "✔", C["success"]),
            ("Pending (not started)", s["pending"], "⏳", C["warning"]),
            ("Average score", s["avg"], "★", C["cyan"], {"suffix": "%", "decimals": 1}),
            ("Latest result", latest["percentage"] if latest else 0, "◆",
             grade_color(latest["letter_grade"]) if latest else C["muted"],
             {"suffix": "%", "decimals": 1, "sub": ("%s • grade %s" % (latest["exam_title"][:22],
                                                                            latest["letter_grade"]))
              if latest else "No released results yet"}),
        ], columns=3)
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
            label(nt.body, "You're all caught up.", 12, color=C["muted"]).pack(anchor=D.W)
        for n in notes:
            col = C[{"success": "success", "warning": "warning"}.get(n["kind"], "primary")]
            box = tk.Frame(nt.body, bg=C["card"])
            box.pack(fill="x", pady=3)
            tk.Frame(box, bg=col, width=3).pack(side=D.L, fill="y")
            label(box, "%s\n%s" % (n["title"], fmt_ts(n["created_at"])), 12, justify=D.JL).pack(side=D.L,
                                                                                                 padx=8)
        Button(nt.body, "Open all notifications", self.shell.show_notifications, kind="ghost",
               font=F(12, "bold")).pack(anchor=D.W, pady=(8, 0))

    def _resume_banner(self, root, running):
        box = tk.Frame(root, bg=blend(C["bg"], C["warning"], 0.12), highlightthickness=2,
                       highlightbackground=C["warning"])
        box.pack(fill="x", pady=(0, 14))
        left = running["remaining"]
        label(box, "⏱  Examination in progress: %s (%s)" % (running["title"], running["course_code"]), 15, "bold",
              C["warning"]).pack(side=D.L, padx=16, pady=14)
        label(box, "%s remaining - the timer keeps running." % fmt_clock(left), 12, color=C["text"]).pack(side=D.L)
        Button(box, "Resume Examination", lambda: self.app.open_exam(running["id"]), kind="warning",
               icon="▶").pack(side=D.R, padx=16)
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
        Badge(top, exam["category"], C["purple"]).pack(side=D.L)
        if exam.get("form_label"):
            Badge(top, TF("Form %s", exam["form_label"]), C["cyan"]).pack(side=D.L, padx=6)
        st = exam["eff_status"]
        Badge(top, "In progress" if exam["running_attempt"] else STATUS_LABELS[st],
              C["warning"] if exam["running_attempt"] else status_color(st)).pack(side=D.R)
        label(body, exam["title"], 17, "bold", wraplength=440, justify=D.JL).pack(anchor=D.W, pady=(10, 0))
        label(body, "%s  •  %s  •  %s" % (exam["course_code"], exam["course_name"], exam["creator_name"]),
              12, color=C["cyan"]).pack(anchor=D.W)
        if exam["description"]:
            label(body, exam["description"][:180], 12, color=C["muted"], wraplength=440, justify=D.JL).pack(
                anchor=D.W, pady=(6, 0))
        meta = tk.Frame(body, bg=C["card"])
        meta.pack(fill="x", pady=(10, 0))
        for icon, text in (("⏱", "%d min" % exam["duration_minutes"]), ("?", "%d questions" % exam["question_count"]),
                           ("★", "%s marks" % fmt_num(exam["total_marks"])),
                           ("↻", "%d / %d attempts" % (exam["attempts_used"], exam["max_attempts"]))):
            chip = tk.Frame(meta, bg=C["bg2"])
            chip.pack(side=D.L, padx=(0, 6))
            label(chip, "%s %s" % (icon, text), 11, "bold", C["muted"]).pack(padx=8, pady=4)
        if exam["end_at"] or exam["start_at"]:
            label(body, "Window: %s" % fmt_window(None, exam), 11, color=C["muted"]).pack(anchor=D.W, pady=(8, 0))
        foot = tk.Frame(body, bg=C["card"])
        foot.pack(fill="x", pady=(12, 0))
        if exam["running_attempt"]:
            Button(foot, "Resume Examination", lambda: page.app.open_exam(exam["running_attempt"]), kind="warning",
                   icon="▶").pack(side=D.L)
        else:
            b = Button(foot, "View & Start", self.open, kind="primary", icon="▶")
            b.pack(side=D.L)
            b.set_enabled(exam["can_start"])
            if not exam["can_start"]:
                label(foot, exam["reason"], 12, color=C["warning"]).pack(side=D.L, padx=10)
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
              color=C["muted"]).pack(side=D.L)
        Button(bar, "Refresh", self.refresh, kind="secondary", icon="↻").pack(side=D.R)
        self.sf = ScrollFrame(self, bg=C["bg"])
        self.sf.pack(fill="both", expand=True)
        self.refresh()

    def refresh(self):
        for w in self.sf.inner.winfo_children():
            w.destroy()
        self.svc.attempts.finalize_mine(self.user)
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
            c.pack(side=D.L, fill="x", expand=True, padx=(0, 6))
            label(c, k.upper(), 10, "bold", C["muted"]).pack(anchor=D.W, padx=10, pady=(8, 0))
            label(c, str(v), 14, "bold").pack(anchor=D.W, padx=10, pady=(0, 8))
        if exam["description"]:
            label(box, exam["description"], 13, wraplength=640, justify=D.JL, bg=C["bg2"]).pack(anchor=D.W,
                                                                                                 pady=(0, 10))
        label(box, "INSTRUCTIONS", 11, "bold", C["cyan"], bg=C["bg2"]).pack(anchor=D.W)
        label(box, exam["instructions"] or "No special instructions.", 13, wraplength=640, justify=D.JL,
              bg=C["bg2"]).pack(anchor=D.W, pady=(4, 12))
        label(box, "RULES", 11, "bold", C["cyan"], bg=C["bg2"]).pack(anchor=D.W)
        rules = ["The timer starts as soon as you press Start and keeps running even if you close the window.",
                 "Your answers are saved automatically every time you select an option.",
                 "When time runs out your examination is submitted %s." % (
                     "automatically" if exam["auto_submit"] else "- answers lock and you must press Submit"),
                 "You can move between questions and mark questions for review."]
        if exam["focus_monitoring"]:
            rules.append("Focus monitoring is ON: leaving the examination window is recorded and reported to "
                         "your instructor.")
        if exam.get("uses_forms"):
            rules.append("This examination uses several forms. Your form is assigned automatically and does not "
                         "change after you start.")
        rules.append("Objective questions are graded automatically as soon as you submit; written answers are "
                     "graded later by your instructor.")
        if exam["end_at"]:
            rules.append("The examination window closes on %s; your time cannot extend beyond it."
                         % fmt_ts(exam["end_at"]))
        for r in rules:
            label(box, "•  " + T(r), 12, color=C["text"], wraplength=640, justify=D.JL, bg=C["bg2"]).pack(
                anchor=D.W, pady=1)
        self.agree = Toggle(box, "I have read and understood the instructions", False, command=self._sync)
        self.agree.pack(anchor=D.W, pady=(14, 0))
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
        self.svc.attempts.finalize_mine(self.user)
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
                                  ("passed", "Outcome", 150, "w", lambda v, r: "Pending release" if not r["released"]
                                   else ("Provisional" if r["is_provisional"] else ("Passed" if v else
                                                                                    "Not passed"))),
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
    def __init__(self, master, slot, text, on_pick, multi=False):
        super().__init__(master, bg=C["card"], highlightthickness=2, highlightbackground=C["border"], cursor="hand2")
        self.slot, self.multi = slot, multi
        self.selected = self.hover = self.locked = False
        self.badge = tk.Canvas(self, width=36, height=36, bg=C["card"], highlightthickness=0)
        self.badge.pack(side=D.L, padx=14, pady=12)
        self.lbl = tk.Label(self, text=shape(text), font=F(15), fg=C["text"], bg=C["card"], justify=D.JL,
                            anchor=D.W, wraplength=700)
        self.lbl.pack(side=D.L, fill="x", expand=True, padx=(0, 14), pady=10)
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
        if self.multi:
            round_rect(b, 4, 4, 32, 32, 6, fill=C["primary"] if self.selected else bg,
                       outline=C["primary"] if self.selected else C["muted"], width=2)
        else:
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
        self.rem_anchor, self.anchor_mono = float(self.view["remaining"]), time.monotonic()
        self.text_jobs = {}
        self.last_beat = time.monotonic()
        self.total_seconds = max(1.0, (self.deadline - self.view["started"]).total_seconds())
        self.finished = self.submitting = self.timeup = False
        self.warned5 = self.warned1 = False
        self.has_focus = True
        self.focus_job = None
        self.focus_count = self.view["focus_loss_count"]
        self.title("%s - %s (%s)" % (APP_NAME, self.view["title"], tr("Examination in progress")))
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
        for key, fn in (("<Left>", lambda: self.go(1 if is_rtl() else -1)),
                        ("<Right>", lambda: self.go(-1 if is_rtl() else 1)), ("<Key-f>", self.toggle_flag)):
            self.bind(key, lambda e, f=fn: None if self._typing() else f())
        for n in range(6):
            self.bind("<Key-%d>" % (n + 1), lambda e, k=n: None if self._typing() else self.pick(k))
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
        left.pack(side=D.L, padx=24, pady=12)
        label(left, "%s  •  %s" % (v["course_code"], v["course_name"]), 12, "bold", C["cyan"]).pack(anchor=D.W)
        label(left, v["title"], 20, "bold").pack(anchor=D.W)
        label(left, T("Candidate: %s  •  attempt %d" % (v["student_name"], v["attempt_number"])) +
              ("   •   " + TF("Form %s", v["form_label"]) if v.get("form_label") else ""), 12,
              color=C["muted"]).pack(anchor=D.W)
        right = tk.Frame(head, bg=C["bg2"])
        right.pack(side=D.R, padx=24, pady=8)
        self.ring = Ring(right, size=84, thickness=7, bg=C["bg2"])
        self.ring.pack(side=D.R)
        tbox = tk.Frame(right, bg=C["bg2"])
        tbox.pack(side=D.R, padx=12)
        label(tbox, "TIME REMAINING", 10, "bold", C["muted"]).pack(anchor=D.E)
        self.time_lbl = label(tbox, "--:--", 26, "bold")
        self.time_lbl.pack(anchor=D.E)
        self.deadline_lbl = label(tbox, TF("Ends at %s", (now_dt() + timedelta(seconds=self.rem_anchor)).strftime("%H:%M:%S")), 11, color=C["muted"])
        self.deadline_lbl.pack(anchor=D.E)
        mid = tk.Frame(head, bg=C["bg2"])
        mid.pack(side=D.R, padx=30)
        self.progress_lbl = label(mid, "", 12, "bold", C["muted"])
        self.progress_lbl.pack(anchor=D.W)
        self.progress = ProgressBar(mid, height=8, width=240)
        self.progress.pack(anchor=D.W, pady=(6, 6))
        self.focus_lbl = label(mid, "", 12, "bold", C["muted"])
        self.focus_lbl.pack(anchor=D.W)
        self._update_focus_label()
        self.banner = tk.Frame(self, bg=C["bg"])
        self.banner_lbl = tk.Label(self.banner, text="", font=F(14, "bold"), fg="#FFFFFF", bg=C["bg"], pady=8)
        self.banner_lbl.pack(fill="x")
        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=24, pady=18)
        side = tk.Frame(body, bg=C["card"], width=330, highlightthickness=1, highlightbackground=C["border"])
        side.pack(side=D.R, fill="y", padx=(18, 0))
        side.pack_propagate(False)
        label(side, "Question navigator", 15, "bold").pack(anchor=D.W, padx=18, pady=(16, 8))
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
            row.pack(anchor=D.W, pady=1)
            sw_ = tk.Canvas(row, width=16, height=16, bg=C["card"], highlightthickness=0)
            sw_.pack(side=D.L)
            sw_.create_rectangle(2, 2, 14, 14, fill=col, outline=outline, width=2)
            label(row, text, 12, color=C["muted"]).pack(side=D.L, padx=6)
        self.counts_lbl = label(side, "", 12, "bold", C["text"], justify=D.JL)
        self.counts_lbl.pack(anchor=D.W, padx=18, pady=(8, 8))
        self.submit_btn = Button(side, "Submit Examination", self.request_submit, kind="success", width=294,
                                 height=46, icon="✔")
        self.submit_btn.pack(padx=18, pady=(0, 18))
        main = tk.Frame(body, bg=C["bg"])
        main.pack(side=D.L, fill="both", expand=True)
        self.q_holder = tk.Frame(main, bg=C["bg"])
        self.q_holder.pack(fill="both", expand=True)
        nav = tk.Frame(main, bg=C["bg"])
        nav.pack(fill="x", pady=(12, 0))
        self.prev_btn = Button(nav, "Previous", lambda: self.go(-1), kind="secondary", icon="←", width=140)
        self.prev_btn.pack(side=D.L)
        self.flag_btn = Button(nav, "Mark for Review", self.toggle_flag, kind="secondary", icon="⚑", width=200)
        self.flag_btn.pack(side=D.L, padx=10)
        self.clear_btn = Button(nav, "Clear Answer", self.clear_answer, kind="ghost", width=140)
        self.clear_btn.pack(side=D.L)
        self.next_btn = Button(nav, "Next  →", lambda: self.go(1), kind="primary", width=140)
        self.next_btn.pack(side=D.R)
        self.saved_lbl = label(nav, "Answers are saved automatically", 11, color=C["muted"])
        self.saved_lbl.pack(side=D.R, padx=16)

    # -------------------------------------------------------------- questions
    def _typing(self):
        try:
            return isinstance(self.focus_get(), (tk.Entry, tk.Text))
        except (KeyError, tk.TclError):
            return False

    def show_question(self, index, animate=True):
        if not self.items:
            return
        self._flush_text()
        direction = (1 if index >= self.idx else -1) * (-1 if is_rtl() else 1)
        self.idx = max(0, min(index, len(self.items) - 1))
        item = self.items[self.idx]
        for w in self.q_holder.winfo_children():
            w.destroy()
        card = tk.Frame(self.q_holder, bg=C["bg"])
        top = tk.Frame(card, bg=C["bg"])
        top.pack(fill="x")
        label(top, T("QUESTION %d OF %d" % (self.idx + 1, len(self.items))), 13, "bold", C["primary"]).pack(side=D.L)
        Badge(top, T("%s mark(s)" % fmt_num(item["marks"])), C["cyan"]).pack(side=D.R)
        Badge(top, type_label(item["type"]), C["purple"]).pack(side=D.R, padx=6)
        if item["flagged"]:
            Badge(top, "⚑ Marked for review", C["warning"]).pack(side=D.R)
        if item.get("section"):
            label(card, item["section"], 11, color=C["muted"]).pack(anchor=D.W, pady=(6, 0))
        self.q_lbl = label(card, item["text"], 19, "bold", wraplength=760)
        self.q_lbl.pack(anchor=D.W, pady=(12, 18))
        self.option_cards, self.text_widget = [], None
        if item["type"] in ("mcq", "mcq_multi", "tf"):
            if item["type"] == "mcq_multi":
                label(card, "Select ALL correct answers.", 12, "bold", C["warning"]).pack(anchor=D.W, pady=(0, 6))
            for slot, (_letter, text, key) in enumerate(item["options"]):
                oc = OptionCard(card, slot, text, self.pick, multi=item["type"] == "mcq_multi")
                oc.pack(fill="x", pady=5)
                oc.set(key in item["selected"], locked=self.timeup)
                self.option_cards.append(oc)
            hint = "Shortcuts: number keys select an answer  •  ← / → move  •  F mark for review"
        else:
            label(card, "Type your answer below - it is saved automatically." if item["type"] == "short" else
                  "Write your answer below - it is saved automatically and graded by your instructor.", 12,
                  "bold", C["muted"]).pack(anchor=D.W, pady=(0, 6))
            if item["type"] == "short":
                w = Field(card, item["text_answer"], width=60, font=F(16))
                w.pack(fill="x")
                w.entry.bind("<KeyRelease>", lambda e: self._text_changed(), add="+")
                w.entry.bind("<FocusOut>", lambda e: self._flush_text(), add="+")
            else:
                w = TextArea(card, item["text_answer"], height=10)
                w.pack(fill="both", expand=True)
                w.text.bind("<KeyRelease>", lambda e: self._text_changed(), add="+")
                w.text.bind("<FocusOut>", lambda e: self._flush_text(), add="+")
            if self.timeup:
                w.set_enabled(False)
            self.text_widget = w
            hint = "Your answer is saved automatically while you type."
        label(card, hint, 11, color=blend(C["muted"], C["bg"], 0.35)).pack(anchor=D.W, pady=(10, 0))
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

    def _text_changed(self):
        pos = self.items[self.idx]["position"]
        if pos in self.text_jobs:
            self.after_cancel(self.text_jobs[pos])
        self.saved_lbl.configure(text=T("Typing..."), fg=C["muted"])
        self.text_jobs[pos] = self.after(800, self._flush_text)

    def _flush_text(self):
        """Save the current short/essay answer (debounced while typing)."""
        w = getattr(self, "text_widget", None)
        if w is None or self.finished or self.timeup or not self.items:
            return
        item = self.items[self.idx]
        if item["type"] not in ("short", "essay"):
            return
        job = self.text_jobs.pop(item["position"], None)
        if job:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
        try:
            text = w.get().strip()
        except tk.TclError:
            return
        if text == (item["text_answer"] or "").strip():
            return
        if self._save(item, {"text": text}):
            item["text_answer"] = text
            self._refresh_nav()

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
        if item["type"] not in ("mcq", "mcq_multi", "tf") or slot >= len(item["options"]):
            return
        key = item["options"][slot][2]
        if item["type"] == "mcq_multi":
            new = [k for k in item["selected"] if k != key] if key in item["selected"] else item["selected"] + [key]
        else:
            if item["selected"] == [key]:
                return
            new = [key]
        if self._save(item, new if item["type"] == "mcq_multi" else key):
            item["selected"] = new
            for oc in self.option_cards:
                oc.set(item["options"][oc.slot][2] in new)
            self._refresh_nav()

    def clear_answer(self):
        item = self.items[self.idx] if self.items else None
        if not item or self.timeup or not (item["selected"] or item["text_answer"]):
            return
        if self._save(item, None):
            item["selected"], item["text_answer"] = [], ""
            if self.text_widget is not None:
                self.text_widget.set("")
            for oc in self.option_cards:
                oc.set(False)
            self._refresh_nav()

    def _save(self, item, option):
        self.saved_lbl.configure(text=T("Saving..."), fg=C["muted"])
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
        self.saved_lbl.configure(text=TF("✔ Answer saved at %s", now_dt().strftime("%H:%M:%S")),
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
        answered = sum(1 for it in self.items if it["selected"] or (it["text_answer"] or "").strip())
        flagged = sum(1 for it in self.items if it["flagged"])
        for i, (cv, it) in enumerate(zip(self.cells, self.items)):
            cv.delete("all")
            cur = i == self.idx
            if it["flagged"]:
                fill, outline, fg = blend(C["card"], C["warning"], 0.75), C["warning"], "#0B1120"
            elif it["selected"] or (it["text_answer"] or "").strip():
                fill, outline, fg = C["primary"], C["primary"], "#FFFFFF"
            else:
                fill, outline, fg = C["bg2"], C["border"], C["muted"]
            if cur:
                round_rect(cv, 1, 1, 47, 43, 10, fill="", outline=C["cyan"], width=3)
            round_rect(cv, 5, 5, 43, 39, 8, fill=fill, outline=outline, width=1)
            cv.create_text(24, 22, text=str(i + 1), fill=fg, font=F(13, "bold"))
            if it["flagged"] and (it["selected"] or it["text_answer"]):
                cv.create_oval(35, 6, 42, 13, fill=C["primary"], outline="")
        total = len(self.items) or 1
        self.progress.set(answered / float(total), color=C["success"] if answered == total else C["primary"])
        self.progress_lbl.configure(text=T("Answered %d of %d" % (answered, len(self.items))))
        self.counts_lbl.configure(text=T("● Answered: %d" % answered) + "\n" + T(
            "○ Unanswered: %d" % (len(self.items) - answered)) + "\n" + T("⚑ Marked for review: %d" % flagged))

    # -------------------------------------------------------------- timer
    def remaining(self):
        """Remaining seconds anchored on the server/database clock, advanced by a monotonic timer."""
        return self.rem_anchor - (time.monotonic() - self.anchor_mono)

    def tick(self):
        if self.finished:
            return False
        mono = time.monotonic()
        if mono - self.last_beat >= 5:
            self.last_beat = mono
            try:
                rem, _eff = self.svc.attempts.heartbeat(self.student, self.attempt_id, mono - self.anchor_mono)
                self.rem_anchor, self.anchor_mono = float(rem), mono
            except Exception:
                log.exception("Heartbeat failed")
        remaining = self.remaining()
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
        self.banner_lbl.configure(text=T(text), bg=color, fg="#0B1120" if color == C["warning"] else "#FFFFFF")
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
        if getattr(self, "text_widget", None) is not None:
            self.text_widget.set_enabled(False)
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
            self.focus_lbl.configure(text=T("Focus monitoring off"), fg=C["muted"])
            return
        col = C["warning"] if self.focus_count else C["success"]
        self.focus_lbl.configure(text=TF("◉ Focus warnings: %d", self.focus_count), fg=col)

    # -------------------------------------------------------------- submit / leave
    def request_submit(self):
        if self.finished or self.submitting:
            return
        self._flush_text()
        unanswered = sum(1 for it in self.items if not (it["selected"] or (it["text_answer"] or "").strip()))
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
        if not self.timeup:
            self._flush_text()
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
            self._flush_text()
            try:
                self.svc.attempts.leave(self.student, self.attempt_id)
            except QMSError:
                pass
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


class Stepper(tk.Canvas):
    """Animated wizard progress indicator (clickable steps, mirrored in Arabic)."""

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
        xs = [80 + (w - 160) * i / float(n - 1) for i in range(n)]
        return xs[::-1] if is_rtl() else xs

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
            on = done or cur
            self.create_oval(x - 14, y - 14, x + 14, y + 14, fill=C["primary"] if on else C["card"],
                             outline=C["primary"] if on else C["border"], width=2)
            self.create_text(x, y, text="✔" if done else str(i + 1), fill="#FFFFFF" if on else C["muted"],
                             font=F(12, "bold"))
            self.create_text(x, y + 34, text=T(name), fill=C["text"] if cur else C["muted"],
                             font=F(12, "bold" if cur else "normal"))


class ExamBuilderPage(Page):
    """Six-step examination builder: basics, settings, questions, forms, preview, publish."""
    STEPS = ("Basic Information", "Settings", "Questions", "Forms", "Preview", "Save & Publish")

    def build(self, exam_id=None, preset=None):
        self.exam_id, self.exam, self.locked, self.links, self.assigned = exam_id, None, False, [], set()
        preset = preset or {}
        self.course_map = course_choices(self, only_active=True)
        if not self.course_map:
            raise QMSError("You are not assigned to any active course yet. Ask the administrator to assign one.")
        if exam_id:
            self.exam = self.svc.exams.get(self.user, exam_id)
            if self.exam["status"] == "archived":
                raise QMSError("Archived examinations are read-only.")
            self.locked = self.exam["attempt_count"] > 0
            for q in self.svc.exams.questions_for(self.user, exam_id):
                q["marks"] = q.pop("link_marks")
                self.links.append(q)
            self.assigned = set(self.svc.exams.assignments(self.user, exam_id))
            self.page_title = TF("Edit Examination - %s", self.exam["title"])
        else:
            self.page_title = "Create Examination"
            if preset.get("question_ids"):
                for qid in preset["question_ids"]:
                    try:
                        q = self.svc.questions.get(self.user, qid)
                    except QMSError:
                        continue
                    if q["status"] == "approved":
                        self.links.append(q)
        self.preset = preset
        self.stepper = Stepper(self, self.STEPS, self.go)
        self.stepper.pack(fill="x")
        if self.locked:
            warn = tk.Frame(self, bg=blend(C["bg"], C["warning"], 0.14), highlightthickness=1,
                            highlightbackground=C["warning"])
            warn.pack(fill="x", pady=(0, 8))
            label(warn, T("⚠  %d student attempt(s) exist. Questions, forms, total marks, passing percentage and "
                          "randomization are locked to protect existing results." % self.exam["attempt_count"]), 12,
                  color=C["warning"], wraplength=1100).pack(anchor=D.W, padx=12, pady=8)
        footer = tk.Frame(self, bg=C["bg"])
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        Button(footer, "Cancel", self.cancel, kind="ghost").pack(side=D.L)
        self.next_btn = Button(footer, "Next  →" if not is_rtl() else "←  Next", self.next, kind="primary",
                               width=130)
        self.next_btn.pack(side=D.R)
        self.back_btn = Button(footer, "←  Back" if not is_rtl() else "Back  →", self.back,
                               kind="secondary", width=120)
        self.back_btn.pack(side=D.R, padx=8)
        draft_text = "Save as Draft" if not self.exam or self.exam["status"] == "draft" else "Save Changes"
        Button(footer, draft_text, lambda: self.save("draft"), kind="secondary").pack(side=D.R, padx=8)
        self.holder = tk.Frame(self, bg=C["bg"])
        self.holder.pack(fill="both", expand=True)
        self.frames = [self._build_basic(), self._build_settings(), self._build_questions(), self._build_forms(),
                       self._build_preview(), self._build_publish()]
        self.step = None
        self.go(0)

    # -------------------------------------------------------------- step 1
    def _build_basic(self):
        sf = ScrollFrame(self.holder, bg=C["bg"])
        e = self.exam or {}
        card = Card(sf.inner)
        card.pack(fill="x", padx=(0, 10))
        self.section(card.body, "Basic information", "Every examination belongs to one of your courses.")
        f = self.basic = Form(card.body, 2, bg=C["card"])
        f.pack(fill="x")
        cid = e.get("course_id") or self.preset.get("course_id")
        current = next((k for k, v in self.course_map.items() if v == cid), list(self.course_map)[0])
        f.combo("course", "Course *", list(self.course_map), current, span=2, command=self._course_changed)
        f.entry("title", "Examination title *", e.get("title", self.preset.get("title", "")))
        f.combo("category", "Category", CATEGORIES, e.get("category", "Quiz"))
        f.text("description", "Description", e.get("description", ""), height=3)
        f.text("instructions", "Instructions for students", e.get("instructions", self.preset.get("instructions") or (
            "Read every question carefully. Your answers are saved automatically. The examination is submitted "
            "automatically when the timer reaches zero.")), height=4)
        if self.locked:
            f.set_enabled("course", False)
        aud = Card(sf.inner)
        aud.pack(fill="x", pady=(12, 0), padx=(0, 10))
        self.section(aud.body, "Students", "Only students enrolled in the course can take the examination.")
        self.assign_all = Toggle(aud.body, "All students enrolled in the course", bool(e.get("assign_all", 1)),
                                 command=self._sync_assign)
        self.assign_all.pack(anchor=D.W, pady=(0, 8))
        top = tk.Frame(aud.body, bg=C["card"])
        top.pack(fill="x", pady=(0, 6))
        self.stu_search = Field(top, width=26, on_change=self._fill_students)
        self.stu_search.pack(side=D.L)
        Button(top, "Select all shown", self._select_all, kind="secondary", font=F(12, "bold")).pack(side=D.L, padx=8)
        Button(top, "Clear", self._clear_students, kind="ghost", font=F(12, "bold")).pack(side=D.L)
        self.stu_count = label(top, "", 12, color=C["muted"])
        self.stu_count.pack(side=D.R)
        wrap = tk.Frame(aud.body, bg=C["input"], highlightthickness=1, highlightbackground=C["border"])
        wrap.pack(fill="x")
        self.stu_list = tk.Listbox(wrap, selectmode="multiple", exportselection=False, height=7, bg=C["input"],
                                   fg=C["text"], selectbackground=C["primary"], selectforeground="#FFFFFF",
                                   relief="flat", font=F(13), highlightthickness=0, activestyle="none",
                                   disabledforeground=C["muted"], justify=D.JL)
        self.stu_list.pack(fill="x", padx=6, pady=6)
        self.stu_list.bind("<<ListboxSelect>>", self._on_stu_select)
        self._visible_students = []
        self._load_students()
        return sf

    def course_id(self):
        return self.course_map.get(self.basic.get("course"))

    def _course_changed(self):
        foreign = [q for q in self.links if q.get("course_id") not in (None, self.course_id())]
        if foreign:
            self.links = [q for q in self.links if q not in foreign]
            self.app.toast(T("%d question(s) from another course were removed." % len(foreign)), "warning")
        self.assigned = set()
        self._load_students()
        if hasattr(self, "bank_table"):
            self._fill_bank()
            self._refresh_links()

    def _load_students(self):
        try:
            self.students = self.svc.courses.students(self.user, self.course_id())
        except QMSError:
            self.students = []
        self._fill_students()

    def _fill_students(self):
        term = self.stu_search.get().strip().lower()
        self.stu_list.configure(state="normal")
        self.stu_list.delete(0, "end")
        self._visible_students = [s for s in self.students if s["is_active"] and (not term or term in (
            "%s %s %s" % (s["full_name"], s["username"], s["student_number"])).lower())]
        for i, s in enumerate(self._visible_students):
            self.stu_list.insert("end", shape("  %s   (@%s)   %s" % (s["full_name"], s["username"],
                                                                     s["student_number"])))
            if s["id"] in self.assigned:
                self.stu_list.selection_set(i)
        self._sync_assign()

    def _on_stu_select(self, _e=None):
        if self.assign_all.get():
            return
        chosen = set(self.stu_list.curselection())
        for i, s in enumerate(self._visible_students):
            (self.assigned.add if i in chosen else self.assigned.discard)(s["id"])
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
        self.stu_count.configure(text=T("All enrolled students (%d)" % len(self.students)) if self.assign_all.get()
                                 else T("%d student(s) selected" % len(self.assigned)))

    def _sync_assign(self):
        if hasattr(self, "stu_list"):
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
        self.auto_total.pack(anchor=D.W, pady=(6, 0))
        label(card.body, "Scores are scaled to the total marks. Letter grades: A ≥ 90%, B ≥ 80%, "
                         "C ≥ 70%, F below 70%.", 11, color=C["muted"]).pack(anchor=D.W, pady=(4, 0))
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
        self.section(opts.body, "Behaviour, integrity and result visibility")
        g = self.flags = Form(opts.body, 2, bg=C["card"])
        g.pack(fill="x")
        flags = [("randomize_questions", "Randomize question order", "Per attempt, or inside each generated form"),
                 ("randomize_options", "Randomize answer options", "The correct answer always follows its option"),
                 ("show_results", "Show results immediately after submission",
                  "Objective questions are graded instantly"),
                 ("allow_review", "Allow students to review their answers", "After the result is visible"),
                 ("show_correct_answers", "Show correct answers in the review", "Subject to the release option below"),
                 ("show_question_feedback", "Show question-by-question feedback", "Correct / incorrect and marks"),
                 ("focus_monitoring", "Enable focus-loss monitoring", "Logs when the exam window loses focus"),
                 ("auto_submit", "Automatic submission at time-out", "Recommended")]
        for key, text, hint in flags:
            g.toggle(key, text, bool(e.get(key, 1)), hint=hint)
        g.combo("answer_key_release", "Release the answer key", ["immediate", "after_close", "manual"],
                e.get("answer_key_release", "immediate"), span=2,
                labels={"immediate": "Immediately with the result", "after_close": "After the examination closes",
                        "manual": "Only when I release it"})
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
        cell.grid(row=0, column=(1 - col) if is_rtl() else col, sticky="ew", padx=5)
        label(cell, text, 12, "bold", C["muted"]).pack(anchor=D.W)
        field = Field(cell, value)
        field.pack(fill="x", pady=(4, 4))
        row = tk.Frame(cell, bg=C["card"])
        row.pack(anchor=D.W)
        for t, cmd in quick:
            Button(row, t, cmd, kind="ghost", font=F(11, "bold"), height=30, padx=10).pack(side=D.L, padx=(0, 4))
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
        left.grid(row=0, column=1 if is_rtl() else 0, sticky="nsew", padx=5)
        head = tk.Frame(left.body, bg=C["card"])
        head.pack(fill="x")
        label(head, "Examination question pool", 15, "bold").pack(side=D.L)
        self.q_summary = label(head, "", 12, "bold", C["cyan"])
        self.q_summary.pack(side=D.R)
        self.exam_table = Table(left.body, [("pos", "#", 36, "center"), ("question_text", "Question", 250),
                                            ("question_type", "Type", 110, "w", lambda v, r: type_label(v)),
                                            ("correct_display", "Key", 70, "center", lambda v, r: v),
                                            ("marks", "Marks", 56, "center", lambda v, r: fmt_num(v))], height=12,
                                empty="No questions yet - add verified questions from the bank.",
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
            b.pack(side=D.L, padx=(0, 6))
            self.q_buttons.append(b)
        right = Card(frame, pad=14)
        right.grid(row=0, column=0 if is_rtl() else 1, sticky="nsew", padx=5)
        head = tk.Frame(right.body, bg=C["card"])
        head.pack(fill="x")
        label(head, "Verified questions (course bank)", 15, "bold").pack(side=D.L)
        nb = Button(head, "New Question", self._new_q, kind="purple", icon="✚", font=F(12, "bold"), height=32)
        nb.pack(side=D.R)
        self.q_buttons.append(nb)
        filt = tk.Frame(right.body, bg=C["card"])
        filt.pack(fill="x", pady=(8, 0))
        self.bank_search = Field(filt, width=20, on_change=self._fill_bank)
        self.bank_search.pack(side=D.L)
        self.bank_type = combo(filt, ("All",) + QUESTION_TYPES, "All", width=18, command=self._fill_bank,
                               labels=dict(TYPE_LABELS, All="All types"))
        self.bank_type.pack(side=D.L, padx=6)
        self.bank_diff = combo(filt, ("All",) + DIFFICULTIES, "All", width=8, command=self._fill_bank)
        self.bank_diff.pack(side=D.L)
        self.bank_table = Table(right.body, [("id", "ID", 40, "center"), ("question_text", "Question", 240),
                                             ("question_type", "Type", 100, "w", lambda v, r: type_label(v)),
                                             ("topic", "Topic", 90), ("marks", "Marks", 54, "center",
                                                                       lambda v, r: fmt_num(v))], height=11,
                                empty="No verified questions. Import or create questions and verify their keys.",
                                on_open=lambda r: self._add_q())
        self.bank_table.pack(fill="both", expand=True, pady=(8, 0))
        bar2 = tk.Frame(right.body, bg=C["card"])
        bar2.pack(fill="x", pady=(8, 0))
        b1 = Button(bar2, "Add Selected", self._add_q, kind="primary", font=F(12, "bold"), height=34)
        b1.pack(side=D.L, padx=(0, 6))
        b2 = Button(bar2, "Add All Shown", self._add_all, kind="secondary", font=F(12, "bold"), height=34)
        b2.pack(side=D.L)
        Button(bar2, "Preview", lambda: self._preview_q(self.bank_table.selected()), kind="ghost",
               font=F(12, "bold"), height=34).pack(side=D.L, padx=6)
        self.q_buttons += [b1, b2]
        if self.locked:
            for b in self.q_buttons:
                b.set_enabled(False)
        self._fill_bank()
        self._refresh_links()
        return frame

    def _fill_bank(self):
        rows = self.run(self.svc.questions.list, self.user, self.bank_search.get().strip(), "All",
                        self.bank_diff.var.get(), self.course_id(), self.bank_type.var.get(), "approved")
        if rows is not None:
            used = {q["id"] for q in self.links}
            self.bank_table.set_rows([r for r in rows if r["id"] not in used])

    def _refresh_links(self, select=None):
        for i, q in enumerate(self.links):
            q["pos"] = i + 1
        self.exam_table.set_rows(self.links, tags=question_tag)
        if select is not None and str(select) in self.exam_table.rows:
            self.exam_table.tree.selection_set(str(select))
            self.exam_table.tree.see(str(select))
        self.q_summary.configure(text=T("%d question(s)  •  %s marks" % (len(self.links),
                                                                               fmt_num(self._question_sum()))))
        self._sync_total()

    def _add_q(self):
        row = self.need(self.bank_table, "a bank question")
        if row and not self.locked:
            self.links.append(dict(row))
            self._refresh_links()
            self._fill_bank()

    def _add_all(self):
        if self.locked:
            return
        rows = list(self.bank_table.rows.values())
        if not rows:
            self.app.toast("No bank questions to add.", "warning")
            return
        self.links += [dict(r) for r in rows]
        self._refresh_links()
        self._fill_bank()
        self.app.toast(T("%d question(s) added." % len(rows)), "success")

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
        value = prompt(self, "Question marks", T("Marks for question %d in this examination" % row["pos"]),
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
        if QuestionDialog(self, self.svc.questions.get(self.user, row["id"])).show():
            fresh = self.svc.questions.get(self.user, row["id"])
            if fresh["status"] != "approved":
                self.links = [q for q in self.links if q["id"] != row["id"]]
                self.app.toast("The edited question is no longer verified and was removed from the pool.", "warning")
            else:
                row.update({k: fresh[k] for k in fresh if k != "marks"})
            self._refresh_links()
            self._fill_bank()

    def _new_q(self):
        qid = QuestionDialog(self, course_id=self.course_id()).show()
        if qid:
            q = self.svc.questions.get(self.user, qid)
            if q["status"] == "approved":
                self.links.append(q)
                self._refresh_links(select=qid)
            else:
                self.app.toast("Saved as a draft - verify its answer key before adding it to an examination.",
                               "warning")
            self._fill_bank()

    def _preview_q(self, row):
        if row:
            QuestionPreviewDialog(self, row).show()
        else:
            self.app.toast("Please select a question first.", "warning")

    # -------------------------------------------------------------- step 4 forms
    def _build_forms(self):
        self.forms_frame = tk.Frame(self.holder, bg=C["bg"])
        return self.forms_frame

    def _render_forms(self):
        for w in self.forms_frame.winfo_children():
            w.destroy()
        if not self.exam_id:
            box = Card(self.forms_frame)
            box.pack(fill="x")
            label(box.body, "Multiple examination forms (A, B, C ...)", 16, "bold").pack(anchor=D.W)
            label(box.body, "Forms are generated from the saved question pool. Save the examination as a draft "
                            "first, then generate, preview and approve the forms. You can also skip this step to "
                            "use a single version with per-attempt shuffling.", 12, color=C["muted"],
                  wraplength=900).pack(anchor=D.W, pady=(4, 10))
            Button(box.body, "Save Draft and Set Up Forms", lambda: self.save("draft", stay=True), kind="primary"
                   ).pack(anchor=D.W)
            return
        FormsPanel(self.forms_frame, self, self.exam_id).pack(fill="both", expand=True)

    # -------------------------------------------------------------- step 5 & 6
    def _build_preview(self):
        frame = tk.Frame(self.holder, bg=C["bg"])
        top = tk.Frame(frame, bg=C["bg"])
        top.pack(fill="x", pady=(0, 6))
        label(top, "Student view of the question pool (each form may order questions and options differently).",
              12, color=C["muted"]).pack(side=D.L)
        self.key_toggle = Toggle(top, "Show answer key", False, command=self._render_preview)
        self.key_toggle.pack(side=D.R)
        self.preview_sf = ScrollFrame(frame, bg=C["bg"])
        self.preview_sf.pack(fill="both", expand=True)
        return frame

    def _render_preview(self):
        for w in self.preview_sf.inner.winfo_children():
            w.destroy()
        render_exam_preview(self.preview_sf.inner, self.collect(), self.links, self.key_toggle.get())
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
        label(head, data["title"] or "(untitled examination)", 20, "bold").pack(side=D.L)
        Badge(head, STATUS_LABELS[status], status_color(status)).pack(side=D.R)
        label(card.body, self.basic.get("course"), 12, color=C["muted"]).pack(anchor=D.W)
        checks = []
        try:
            self.svc.exams.validate(dict(data, assign_all=self.assign_all.get()))
            checks.append((True, "Basic information and settings are valid"))
        except ValidationError as exc:
            checks.append((False, str(exc)))
        unverified = [q for q in self.links if q["question_type"] in OBJECTIVE_TYPES and q.get("key_problems")]
        checks.append((bool(self.links) and not unverified, T("%d question(s), %s marks in total" % (
            len(self.links), fmt_num(self._question_sum()))) + (
            "" if not unverified else " - " + T("Correct answer not configured."))))
        end = parse_ts(data["end_at"])
        checks.append((not end or end > now_dt(), TF("Availability: %s", tr(fmt_window(None, data)))))
        checks.append((self.assign_all.get() or bool(self.assigned), T("Audience: all enrolled students")
                       if self.assign_all.get() else T("Audience: %d selected student(s)" % len(self.assigned))))
        server_problems = []
        if self.exam_id:
            server_problems = self.run(self.svc.exams.check_publish, self.user, self.exam_id) or []
            if server_problems is True:
                server_problems = []
            for p in server_problems:
                checks.append((False, p))
        else:
            checks.append((False, "Save the examination to run the full publication checks (forms, enrollment)."))
        lst = tk.Frame(card.body, bg=C["card"])
        lst.pack(fill="x", pady=(14, 6))
        for ok, text in checks:
            row = tk.Frame(lst, bg=C["card"])
            row.pack(fill="x", pady=3)
            label(row, "✔" if ok else "✖", 14, "bold", C["success"] if ok else C["danger"]).pack(side=D.L)
            label(row, text, 13, color=C["text"] if ok else C["danger"], wraplength=900).pack(side=D.L, padx=8)
        ready = all(ok for ok, _t in checks[:4]) and not server_problems
        start = parse_ts(data["start_at"])
        acts = Card(box)
        acts.pack(fill="x", pady=(12, 0), padx=(0, 10))
        self.section(acts.body, "Choose what to do", "Publishing requires every check above to pass. Saved changes "
                                                     "are re-checked by the server.")
        grid = tk.Frame(acts.body, bg=C["card"])
        grid.pack(fill="x")
        options = [("Save as Draft" if status == "draft" else "Save Changes", "Keep editing later. Students cannot "
                    "see drafts.", "secondary", lambda: self.save("draft"), True),
                   ("Publish Examination", "Visible to the course's students now (or at the start time). Forms are "
                    "assigned automatically.", "success", lambda: self.save("publish"), ready or not self.exam_id),
                   ("Schedule Examination", "Requires a future start date/time. Opens automatically.", "cyan",
                    lambda: self.save("schedule"), (ready or not self.exam_id) and bool(start and start > now_dt())),
                   ("Cancel", "Discard unsaved changes and go back.", "ghost", self.cancel, True)]
        for i, (title, desc, kind, cmd, enabled) in enumerate(options):
            cell = tk.Frame(grid, bg=C["bg2"], highlightthickness=1, highlightbackground=C["border"])
            col = (3 - i) if is_rtl() else i
            cell.grid(row=0, column=col, sticky="nsew", padx=5)
            grid.grid_columnconfigure(col, weight=1, uniform="pub")
            label(cell, desc, 12, color=C["muted"], wraplength=200).pack(anchor=D.W, padx=12, pady=(12, 8))
            b = Button(cell, title, cmd, kind=kind, font=F(12, "bold"))
            b.pack(anchor=D.W, padx=12, pady=(0, 12))
            b.set_enabled(enabled)

    # -------------------------------------------------------------- navigation
    def go(self, index):
        if self.step is not None and index > self.step and not self._validate_step(self.step):
            return
        old, self.step = self.step, index
        for i, fr in enumerate(self.frames):
            if i != index:
                fr.place_forget()
        if index == 2:
            self._sync_total()
        if index == 3:
            self._render_forms()
        if index == 4:
            self._render_preview()
        if index == 5:
            self._render_publish()
        fr = self.frames[index]
        direction = (1 if old is None or index >= old else -1) * (-1 if is_rtl() else 1)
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
        data["course_id"] = self.course_id()
        data.pop("course", None)
        data.update(self.settings_form.values())
        data.update(self.flags.values())
        data["start_at"] = self.start_field.get().strip()
        data["end_at"] = self.end_field.get().strip()
        cname = self.basic.get("course")
        data["course_code"], _sep, data["course_name"] = cname.partition(" - ")
        if self.auto_total.get() and not self.locked:
            data["total_marks"] = fmt_num(self._question_sum() or 1)
        if self.locked:
            for key in ("total_marks", "pass_percentage", "randomize_questions", "randomize_options"):
                data[key] = self.exam[key]
        return data

    def save(self, mode, stay=False):
        data = self.collect()
        links = [(q["id"], q["marks"]) for q in self.links]
        assign_all, students = self.assign_all.get(), sorted(self.assigned)

        def work():
            eid = self.svc.exams.save(self.user, self.exam_id, data, links, assign_all, students)
            self.exam_id = eid
            if mode == "publish":
                self.svc.exams.publish(self.user, eid)
            elif mode == "schedule":
                self.svc.exams.publish(self.user, eid, schedule=True)
            return eid
        if mode == "publish" and not confirm(self, "Publish examination", "Publish '%s' now? Students of the course "
                                             "will see it in Available Examinations." % data["title"], ok="Publish",
                                             kind="success"):
            return
        eid = self.run(work)
        if eid:
            msg = {"draft": "Examination saved.", "publish": "Examination published.",
                   "schedule": "Examination scheduled for %s." % fmt_ts(data["start_at"])}[mode]
            self.app.toast(msg, "success")
            self.exam = self.svc.exams.get(self.user, self.exam_id)
            if stay:
                self.go(self.step)
            else:
                self.shell.navigate("exams")
        elif self.exam_id:
            self.exam = self.svc.exams.get(self.user, self.exam_id)
            if self.step in (3, 5):
                self.go(self.step)

    def cancel(self):
        if confirm(self, "Leave the builder", "Discard unsaved changes?", ok="Discard", kind="warning"):
            self.shell.navigate("exams")


# =============================================================================
# 6. NEW IN v2 - login, courses, import, answer-key review, forms, monitoring
# =============================================================================
def type_label(qtype):
    return TYPE_LABELS.get(qtype, qtype)


def selection_dialog(parent, title, rows, columns, selected_ids=(), subtitle=""):
    """Multi-select picker built on a Treeview. Returns the list of chosen ids or None."""
    dlg = Modal(parent, title, width=720, height=560, subtitle=subtitle)
    search = Field(dlg.body, width=30)
    search.pack(fill="x", pady=(0, 8))
    t = Table(dlg.body, columns, height=12)
    t.tree.configure(selectmode="extended")
    t.pack(fill="both", expand=True)
    chosen = set(selected_ids)

    def fill():
        term = search.get().strip().lower()
        shown = [r for r in rows if not term or term in " ".join(str(v) for v in r.values()).lower()]
        t.set_rows(shown)
        t.tree.selection_set([str(r["id"]) for r in shown if r["id"] in chosen])
    search.var.trace_add("write", lambda *a: fill())

    def on_select(_e=None):
        visible = {int(i) for i in t.rows}
        sel = {int(i) for i in t.tree.selection()}
        chosen.difference_update(visible - sel)
        chosen.update(sel)
        count.configure(text=T("%d selected" % len(chosen)))
    t.tree.bind("<<TreeviewSelect>>", on_select, add="+")
    count = label(dlg.body, "", 12, color=C["muted"], bg=C["bg2"])
    count.pack(anchor=D.W, pady=(6, 0))
    fill()
    on_select()
    dlg.add_button("Save", lambda: dlg.close(sorted(chosen)), "primary")
    dlg.add_button("Cancel", dlg.close)
    result = dlg.show()
    return result


class LoginScreen(tk.Frame):
    def __init__(self, app):
        super().__init__(app, bg=C["bg"])
        self.app = app
        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=2, minsize=460)
        self.grid_rowconfigure(0, weight=1)
        self.brand = ParticleField(self, count=46)
        self.brand.grid(row=0, column=1 if is_rtl() else 0, sticky="nsew")
        self.brand.bind("<Configure>", lambda e: self._draw_brand(), add="+")
        right = tk.Frame(self, bg=C["bg2"])
        right.grid(row=0, column=0 if is_rtl() else 1, sticky="nsew")
        top = tk.Frame(right, bg=C["bg2"])
        top.pack(fill="x", padx=16, pady=12)
        Button(top, "English" if is_rtl() else "العربية", self._toggle_lang, kind="secondary",
               font=F(12, "bold"), height=32).pack(side=D.R)
        Button(top, "Connection", self._connection, kind="ghost", icon="⚙", font=F(12, "bold"),
               height=32).pack(side=D.R, padx=6)
        status = app.status or {}
        if status.get("demo"):
            Badge(top, "DEMO ENVIRONMENT - sample data only", C["warning"]).pack(side=D.L)
        self.card = Card(right, pad=32, bg=C["card"])
        self.card.place(relx=0.5, rely=0.5, anchor="center", width=420)
        b = self.card.body
        label(b, "Welcome back", 26, "bold").pack(anchor=D.W)
        mode = T("University server: %s" % app.server_url) if app.remote else T("Local database on this computer")
        label(b, mode, 11, color=C["cyan"]).pack(anchor=D.W, pady=(2, 18))
        label(b, "USERNAME", 11, "bold", C["muted"]).pack(anchor=D.W)
        self.user = Field(b, width=30)
        self.user.pack(fill="x", pady=(4, 14))
        label(b, "PASSWORD", 11, "bold", C["muted"]).pack(anchor=D.W)
        row = tk.Frame(b, bg=C["card"])
        row.pack(fill="x", pady=(4, 4))
        self.pw = Field(row, show="•", width=24)
        self.pw.pack(side=D.L, fill="x", expand=True)
        self.eye = Button(row, "Show", self._toggle_pw, kind="secondary", height=38, width=80, font=F(12, "bold"))
        self.eye.pack(side=D.L, padx=(8, 0))
        self.caps = label(b, "", 11, color=C["warning"])
        self.caps.pack(anchor=D.W)
        self.err = label(b, "", 12, color=C["danger"], wraplength=350)
        self.err.pack(anchor=D.W, pady=(2, 8))
        self.btn = Button(b, "Sign In", self._login, kind="primary", height=44, width=356, icon="→")
        self.btn.pack(fill="x", pady=(4, 0))
        ms = status.get("microsoft") or {}
        if status.get("demo") or ms.get("configured"):
            sep = tk.Frame(b, bg=C["card"])
            sep.pack(fill="x", pady=(14, 6))
            label(sep, "or", 11, color=C["muted"]).pack()
            text = "Sign in with Microsoft (DEMO ONLY - simulated)" if status.get("demo") and not ms.get("configured") \
                else "Sign in with Microsoft (experimental)"
            Button(b, text, self._microsoft, kind="secondary", height=40, width=356, font=F(12, "bold")).pack(fill="x")
        label(b, "Administrator  •  Doctor / Instructor  •  Student", 11, color=C["muted"]).pack(pady=(16, 0))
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
        rtl = is_rtl()
        x, y = (w - 70, h / 2 - 140) if rtl else (70, h / 2 - 140)
        an = "e" if rtl else "w"
        cv.delete("logo")
        draw_logo(cv, x - 34 if rtl else x + 34, y, 34)
        cv.create_text(x - 86 if rtl else x + 86, y - 10, text="QMS PRO", anchor=an, fill=C["text"],
                       font=F(30, "bold"), tags="brand")
        cv.create_text(x - 88 if rtl else x + 88, y + 20, text=T(APP_SUBTITLE), anchor=an, fill=C["muted"],
                       font=F(13), tags="brand")
        cv.create_text(x, y + 100, text=T("Examinations,\nreimagined for campus."), anchor=an, fill=C["text"],
                       font=F(34, "bold"), tags="brand", width=w - 120, justify="right" if rtl else "left")
        features = [("◆", "Courses, enrolment and strict course isolation", C["primary"]),
                    ("⇩", "Import PDF or pasted exams - Arabic and English", C["cyan"]),
                    ("✔", "Instructor-approved answer keys and multiple forms", C["success"]),
                    ("★", "Instant automatic grading with audited manual review", C["warning"])]
        fy = y + 200
        for icon, text, col in features:
            ix = x - 15 if rtl else x + 15
            cv.create_oval(ix - 15, fy - 15, ix + 15, fy + 15, fill=blend(C["bg"], col, 0.2), outline="", tags="brand")
            cv.create_text(ix, fy, text=icon, fill=col, font=F(13, "bold"), tags="brand")
            cv.create_text(x - 46 if rtl else x + 46, fy, text=T(text), anchor=an, fill=C["muted"], font=F(14),
                           tags="brand")
            fy += 46
        cv.tag_raise("brand")
        cv.tag_raise("logo")

    def _toggle_lang(self):
        self.app.set_language("en" if is_rtl() else "ar")

    def _connection(self):
        if ConnectionDialog(self, self.app).show():
            self.app.reconnect()

    def _toggle_pw(self):
        hidden = self.pw.entry.cget("show") != ""
        self.pw.entry.configure(show="" if hidden else "•")
        self.eye.set_text("Hide" if hidden else "Show")

    def _caps_check(self, event):
        caps = bool(event.state & 0x2) if sys.platform != "darwin" else bool(event.state & 0x10)
        self.caps.configure(text=T("⚠ Caps Lock is on") if caps else "")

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
        self.after(40, lambda: self._finish(lambda: self.app.svc.auth.login(self.user.get(), self.pw.get())))

    def _finish(self, fn):
        try:
            user = fn()
        except QMSError as exc:
            self.err.configure(text=T(str(exc)))
            self.btn.set_enabled(True)
            self.btn.set_text("Sign In", icon="→")
            self.pw.set("")
            self.pw.focus()
            self._shake()
            return
        except Exception:
            log.exception("Login failed unexpectedly")
            self.err.configure(text=T("An unexpected error occurred. Please try again."))
            self.btn.set_enabled(True)
            self.btn.set_text("Sign In", icon="→")
            return
        self.brand.stop()
        self.app.login_success(user)

    def _microsoft(self):
        status = self.app.status or {}
        ms = status.get("microsoft") or {}
        if ms.get("configured"):
            try:
                token = interactive_token(MicrosoftConfig.from_env())
            except QMSError as exc:
                self.err.configure(text=T(str(exc)))
                return
            self._finish(lambda: self.app.svc.auth.login_microsoft_token(token))
            return
        email = MicrosoftDemoDialog(self, self.app).show()
        if email:
            self._finish(lambda: self.app.svc.auth.login_microsoft_demo(email))


class MicrosoftDemoDialog(Modal):
    """Clearly-labelled SIMULATED Microsoft sign-in for the demo environment."""

    def __init__(self, parent, app):
        super().__init__(parent, "Microsoft sign-in - DEMO ONLY", width=600, height=520,
                         subtitle="This is a simulation for demonstrations. No Microsoft server is contacted and "
                                  "this is NOT real authentication. Real Microsoft Entra ID sign-in needs university "
                                  "approval and the MS_TENANT_ID / MS_CLIENT_ID settings.")
        warn = tk.Frame(self.body, bg=blend(C["bg2"], C["warning"], 0.15), highlightthickness=1,
                        highlightbackground=C["warning"])
        warn.pack(fill="x", pady=(0, 10))
        label(warn, "⚠  SIMULATED - choose a demo account", 13, "bold", C["warning"]).pack(anchor=D.W, padx=12,
                                                                                               pady=8)
        try:
            rows = app.svc.auth.demo_microsoft_accounts()
        except QMSError:
            rows = []
        for i, r in enumerate(rows):
            r["id"] = i
            r["role"] = ROLE_LABELS.get(r["role"], r["role"])
        self.table = Table(self.body, [("full_name", "Name", 180), ("email", "Microsoft account (simulated)", 240),
                                       ("role", "Role", 140, "w", lambda v, r: v)], height=8,
                           on_open=lambda r: self.close(r["email"]), empty="No demo accounts.")
        self.table.pack(fill="both", expand=True)
        self.table.set_rows(rows)
        self.add_button("Continue", lambda: self.close(self.table.selected()["email"]) if self.table.selected()
                        else None, "primary")
        self.add_button("Cancel", self.close)


class ConnectionDialog(Modal):
    def __init__(self, parent, app):
        super().__init__(parent, "Connection settings", width=600,
                         subtitle="Local mode stores data in a database on this computer (single device / demo). "
                                  "Server mode connects every device to the central QMS PRO server.")
        self.app = app
        cfg = app.client_cfg
        self.mode = combo(self.body, ["local", "remote"], cfg.get("mode", "local"), width=40,
                          labels={"local": "Local database on this computer",
                                  "remote": "University server (central database)"})
        self.mode.pack(fill="x")
        label(self.body, "Server address", 12, "bold", C["muted"], bg=C["bg2"]).pack(anchor=D.W, pady=(12, 4))
        self.url = Field(self.body, cfg.get("server_url", "") or "http://127.0.0.1:8000")
        self.url.pack(fill="x")
        self.msg = label(self.body, "", 12, color=C["muted"], bg=C["bg2"], wraplength=540)
        self.msg.pack(anchor=D.W, pady=(10, 0))
        self.add_button("Save", self.save, "primary")
        self.add_button("Cancel", self.close)
        self.add_button("Test connection", self.test, "ghost", side=D.L)

    def test(self):
        from .rpc import RemoteServices
        try:
            info = RemoteServices(self.url.get().strip()).health()
            self.msg.configure(text=T("Connected - server time %s, database %s" % (info["server_time"],
                                                                                    info["database"])),
                               fg=C["success"])
        except QMSError as exc:
            self.msg.configure(text=T(str(exc)), fg=C["danger"])

    def save(self):
        mode, url = self.mode.var.get(), self.url.get().strip().rstrip("/")
        if mode == "remote" and not re.match(r"^https?://[^\s/]+", url):
            self.msg.configure(text=T("Enter a server address such as http://192.168.1.10:8000"), fg=C["danger"])
            return
        self.app.client_cfg.update(mode=mode, server_url=url)
        self.app.save_client_cfg()
        self.close(True)


# ---------------------------------------------------------------------------- question editor
class KeyMark(tk.Canvas):
    """Clickable correct-answer marker: a radio dot (single answer) or a check box (several answers)."""

    def __init__(self, master, multi, selected, command):
        super().__init__(master, width=30, height=30, bg=bg_of(master), highlightthickness=0, cursor="hand2")
        self.multi, self.selected, self.command = multi, selected, command
        self.bind("<Button-1>", lambda e: self.command(self))
        self.draw()

    def draw(self):
        self.delete("all")
        col = C["success"] if self.selected else C["muted"]
        if self.multi:
            round_rect(self, 5, 5, 25, 25, 5, fill=C["success"] if self.selected else "", outline=col, width=2)
            if self.selected:
                self.create_text(15, 15, text="✔", fill="#FFFFFF", font=F(12, "bold"))
        else:
            self.create_oval(5, 5, 25, 25, outline=col, width=2)
            if self.selected:
                self.create_oval(10, 10, 20, 20, fill=C["success"], outline="")


class QuestionEditor(tk.Frame):
    """Editor for one question. The INSTRUCTOR chooses the correct answer(s); nothing is guessed."""

    def __init__(self, master, page, question=None, course_id=None, on_saved=None, bg=None):
        bg = bg or C["card"]
        super().__init__(master, bg=bg)
        self.page, self.svc, self.user = page, page.app.svc, page.app.user
        self.q = question or {}
        self.course_id = self.q.get("course_id", course_id)
        self.on_saved = on_saved
        q = self.q
        f = self.form = Form(self, 4, bg=bg)
        f.pack(fill="x")
        f.combo("question_type", "Question type", QUESTION_TYPES, q.get("question_type", "mcq"),
                labels=TYPE_LABELS, span=2, command=self._type_changed)
        f.entry("marks", "Marks", fmt_num(q.get("marks", 1)))
        f.combo("difficulty", "Difficulty", DIFFICULTIES, q.get("difficulty", "Medium"))
        topics = sorted(set(self._topics() + [q.get("topic") or "General"]))
        f.combo("topic", "Topic", topics, q.get("topic") or "General", readonly=False, span=2)
        f.entry("section", "Section", q.get("section", ""), span=2)
        f.text("question_text", "Question text", q.get("question_text", ""), height=3)
        self.key_status = label(self, "", 13, "bold", bg=bg)
        self.key_status.pack(anchor=D.W, pady=(8, 2))
        self.area = tk.Frame(self, bg=bg)
        self.area.pack(fill="x")
        self.options = [{"id": o.get("id"), "text": o.get("option_text", o.get("text", "")),
                         "correct": bool(o.get("is_correct"))} for o in q.get("options", [])]
        g = self.extra = Form(self, 2, bg=bg)
        g.pack(fill="x", pady=(8, 0))
        g.text("explanation", "Explanation (shown in answer review when allowed)", q.get("explanation", ""), height=2)
        if q.get("import_batch_id") or q.get("review_flags") or q.get("source_answer"):
            self._source_panel(bg)
        self._type_changed(initial=True)

    def _topics(self):
        try:
            return self.svc.questions.topics(self.user, self.course_id) or []
        except QMSError:
            return []

    def _source_panel(self, bg):
        q = self.q
        box = tk.Frame(self, bg=blend(bg, C["cyan"], 0.08), highlightthickness=1, highlightbackground=C["border"])
        box.pack(fill="x", pady=(10, 0))
        conf = q.get("confidence", 1)
        col = C["success"] if conf >= 0.85 else (C["warning"] if conf >= 0.6 else C["danger"])
        head = tk.Frame(box, bg=bg_of(box))
        head.pack(fill="x", padx=10, pady=(8, 2))
        label(head, "Extraction source", 12, "bold", C["cyan"]).pack(side=D.L)
        label(head, "%s %s  •  %s %s  •  %s %d%%" % (
            T("Page"), q.get("source_page") or "-", T("No."), q.get("source_number") or "-", T("Confidence"),
            int(round(conf * 100))), 11, "bold", col).pack(side=D.R)
        for flag in q.get("review_flags") or []:
            label(box, "⚠ " + T(flag), 11, color=C["warning"], wraplength=640).pack(anchor=D.W, padx=10)
        if q.get("source_answer"):
            row = tk.Frame(box, bg=bg_of(box))
            row.pack(fill="x", padx=10, pady=4)
            label(row, TF("The source states: %s", q["source_answer"]), 11, color=C["text"]).pack(side=D.L)
            Button(row, "Select it (you must still verify)", self._use_source, kind="ghost", font=F(11, "bold"),
                   height=28).pack(side=D.R)
        if q.get("raw_text"):
            label(box, T("Original extracted text:") + "\n" + shape(q["raw_text"][:600]), 10, color=C["muted"],
                  wraplength=660).pack(anchor=D.W, padx=10, pady=(2, 8))

    def _use_source(self):
        src = (self.q.get("source_answer") or "").strip()
        qtype = self.form.get("question_type")
        if qtype in ("mcq", "mcq_multi", "tf"):
            m = re.match(r"^([A-H])\)", src)
            idx = ord(m.group(1)) - 65 if m else next((i for i, o in enumerate(self.options)
                                                        if o["text"].strip() == src), None)
            if idx is not None and idx < len(self.options):
                for i, o in enumerate(self.options):
                    o["correct"] = i == idx if qtype != "mcq_multi" else (o["correct"] or i == idx)
                self._render_area()
                return
        elif qtype == "short":
            self.short.set(src)
            self._update_status()
            return
        self.page.app.toast("The source answer could not be matched to an option. Select it manually.", "warning")

    def _type_changed(self, initial=False):
        qtype = self.form.get("question_type")
        if qtype == "tf" and (not initial or not self.options):
            arabic = has_arabic(self.form.get("question_text"))
            texts = ["صح", "خطأ"] if arabic else ["True", "False"]
            old = {o["text"]: o for o in self.options}
            self.options = [{"id": (old.get(t) or {}).get("id"), "text": t, "correct": (old.get(t) or {}).get("correct",
                                                                                                         False)}
                            for t in texts]
        if qtype in ("mcq", "mcq_multi") and not self.options:
            self.options = [{"id": None, "text": "", "correct": False} for _ in range(4)]
        if qtype == "mcq" and sum(o["correct"] for o in self.options) > 1:
            for o in self.options:
                o["correct"] = False
        self._render_area()

    def _render_area(self):
        for w in self.area.winfo_children():
            w.destroy()
        qtype = self.form.get("question_type")
        bg = bg_of(self)
        if qtype in ("mcq", "mcq_multi", "tf"):
            label(self.area, "Answer options - click the markers to select ALL correct answers" if qtype == "mcq_multi"
                  else "Answer options - click the marker to select the CORRECT answer", 12, "bold", C["muted"]).pack(anchor=D.W, pady=(4, 4))
            self.option_fields = []
            for i, o in enumerate(self.options):
                row = tk.Frame(self.area, bg=bg)
                row.pack(fill="x", pady=2)
                KeyMark(row, qtype == "mcq_multi", o["correct"], lambda m, k=i: self._mark(k)).pack(side=D.L)
                label(row, chr(65 + i), 13, "bold", C["primary"]).pack(side=D.L, padx=6)
                fld = Field(row, o["text"], width=50, on_change=lambda k=i: self._opt_text(k))
                fld.pack(side=D.L, fill="x", expand=True)
                if qtype != "tf":
                    Button(row, "✖", lambda k=i: self._remove(k), kind="ghost", width=36, height=32).pack(
                        side=D.L, padx=4)
                self.option_fields.append(fld)
            if qtype != "tf":
                Button(self.area, "Add option", self._add, kind="ghost", icon="✚", font=F(12, "bold"),
                       height=32).pack(anchor=D.W, pady=4)
            if qtype == "mcq_multi":
                self.partial = Toggle(self.area, "Partial credit (right minus wrong selections)",
                                      bool(self.q.get("partial_credit")))
                self.partial.pack(anchor=D.W, pady=4)
        elif qtype == "short":
            label(self.area, "Accepted answers (separate with |). The instructor defines what is correct.", 12,
                  "bold", C["muted"]).pack(anchor=D.W, pady=(4, 4))
            self.short = Field(self.area, " | ".join(self.q.get("accepted_answers") or []),
                               on_change=self._update_status)
            self.short.pack(fill="x")
            row = tk.Frame(self.area, bg=bg)
            row.pack(fill="x", pady=6)
            label(row, "Grading rule", 12, "bold", C["muted"]).pack(side=D.L)
            self.rule = combo(row, ["exact", "numeric"], self.q.get("grading_rule") or "exact", width=34,
                              labels={"exact": "Exact text (ignores case, spaces, Arabic diacritics)",
                                      "numeric": "Numeric value with tolerance"})
            self.rule.pack(side=D.L, padx=8)
            label(row, "Tolerance", 12, "bold", C["muted"]).pack(side=D.L, padx=(8, 4))
            self.tol = Field(row, fmt_num(self.q.get("tolerance") or 0), width=8)
            self.tol.pack(side=D.L)
        else:
            label(self.area, "Essay / subjective: graded manually by the instructor. Results stay provisional "
                             "until it is graded.", 12, "bold", C["warning"], wraplength=640).pack(anchor=D.W, pady=4)
            self.model = TextArea(self.area, self.q.get("model_answer", ""), height=3)
            label(self.area, "Model answer (optional, staff only)", 11, "bold", C["muted"]).pack(anchor=D.W)
            self.model.pack(fill="x")
            label(self.area, "Grading rubric (optional, staff only)", 11, "bold", C["muted"]).pack(anchor=D.W,
                                                                                                    pady=(6, 0))
            self.rubric = TextArea(self.area, self.q.get("rubric", ""), height=3)
            self.rubric.pack(fill="x")
        self._update_status()

    def _mark(self, index):
        multi = self.form.get("question_type") == "mcq_multi"
        for i, o in enumerate(self.options):
            if multi:
                o["correct"] = (not o["correct"]) if i == index else o["correct"]
            else:
                o["correct"] = i == index
        self._render_area()

    def _opt_text(self, index):
        self.options[index]["text"] = self.option_fields[index].get()

    def _add(self):
        if len(self.options) < 10:
            self.options.append({"id": None, "text": "", "correct": False})
            self._render_area()

    def _remove(self, index):
        if len(self.options) > 2:
            self.options.pop(index)
            self._render_area()

    def data(self):
        v = self.form.values()
        v.update(self.extra.values())
        qtype = v["question_type"]
        if qtype in ("mcq", "mcq_multi", "tf"):
            v["options"] = [{"id": o["id"], "text": o["text"], "is_correct": o["correct"]} for o in self.options]
            v["partial_credit"] = qtype == "mcq_multi" and getattr(self, "partial", None) is not None and \
                self.partial.get()
        elif qtype == "short":
            v["accepted_answers"] = self.short.get()
            v["grading_rule"] = self.rule.var.get()
            v["tolerance"] = self.tol.get() or 0
        else:
            v["model_answer"] = self.model.get()
            v["rubric"] = self.rubric.get()
        return v

    def _update_status(self, *_a):
        try:
            v = self.data()
        except AttributeError:
            return
        probe = {"question_type": v["question_type"],
                 "options": [{"is_correct": o["is_correct"]} for o in v.get("options", []) if o["text"].strip()],
                 "accepted_answers": [a for a in re.split(r"\s*\|\s*", v.get("accepted_answers") or "") if a]
                 if isinstance(v.get("accepted_answers"), str) else v.get("accepted_answers")}
        problems = QuestionService.key_problems(probe)
        if v["question_type"] == "essay":
            self.key_status.configure(text=T("◎ Manual grading - no answer key needed"), fg=C["cyan"])
        elif problems:
            self.key_status.configure(text="✖ " + T(problems[0]), fg=C["danger"])
        else:
            self.key_status.configure(text=T("✔ Answer key set by you - press 'Save & Verify' to approve"),
                                      fg=C["success"])

    def save(self, verify):
        data = self.data()
        qid = self.page.run(self.svc.questions.save, self.user, self.q.get("id"), data, self.course_id, verify,
                            ok="Question verified and approved." if verify else "Draft saved (not yet approved).")
        if qid and qid is not True:
            if self.on_saved:
                self.on_saved(qid)
        return qid


class QuestionDialog(Modal):
    def __init__(self, page, question=None, on_saved=None, course_id=None):
        super().__init__(page, "Edit Question" if question else "New Question", width=860, height=760,
                         subtitle="Choose the type, write the options and select the correct answer yourself. "
                                  "Only verified questions can be used in examinations.")
        self.page = page
        sf = ScrollFrame(self.body, bg=C["bg2"])
        sf.pack(fill="both", expand=True)
        self.editor = QuestionEditor(sf.inner, page, question, course_id, bg=C["bg2"])
        self.editor.pack(fill="x", padx=(0, 10))
        self.add_button("Save & Verify", lambda: self._save(True), "success")
        self.add_button("Save Draft", lambda: self._save(False), "secondary")
        self.add_button("Cancel", self.close)
        self.on_saved = on_saved

    def _save(self, verify):
        qid = self.editor.save(verify)
        if qid and qid is not True:
            if self.on_saved:
                self.on_saved(qid)
            self.close(qid)


class QuestionPreviewDialog(Modal):
    def __init__(self, parent, q, show_answer=True):
        super().__init__(parent, "Question Preview", width=680,
                         subtitle="%s  •  %s  •  %s  •  %s" % (
                             T(type_label(q.get("question_type"))), shape(q.get("topic", "")),
                             T(q.get("difficulty", "")), T("%s mark(s)" % fmt_num(q.get("marks", 1)))))
        label(self.body, q["question_text"], 16, "bold", wraplength=620, bg=C["bg2"]).pack(anchor=D.W, pady=(0, 12))
        for i, o in enumerate(q.get("options") or []):
            ok = show_answer and o["is_correct"]
            box = tk.Frame(self.body, bg=blend(C["card"], C["success"], 0.18) if ok else C["card"],
                           highlightthickness=1, highlightbackground=C["success"] if ok else C["border"])
            box.pack(fill="x", pady=4)
            label(box, " %s " % chr(65 + i), 13, "bold", C["success"] if ok else C["primary"]).pack(side=D.L, padx=10,
                                                                                                pady=10)
            label(box, o["option_text"], 13, wraplength=520).pack(side=D.L)
            if ok:
                label(box, "✔ Correct", 12, "bold", C["success"]).pack(side=D.R, padx=12)
        if show_answer and q.get("question_type") == "short":
            label(self.body, TF("Accepted answers: %s", " | ".join(q.get("accepted_answers") or ["-"])), 13,
                  color=C["success"], bg=C["bg2"]).pack(anchor=D.W)
        if q.get("key_problems"):
            label(self.body, "✖ " + T(q["key_problems"][0]), 13, "bold", C["danger"], bg=C["bg2"]).pack(anchor=D.W)
        if show_answer and q.get("explanation"):
            label(self.body, T("Explanation: ") + shape(q["explanation"]), 12, color=C["muted"], wraplength=620,
                  bg=C["bg2"]).pack(anchor=D.W, pady=(10, 0))
        self.add_button("Close", self.close, "primary")


def question_status(q):
    if q["status"] == "approved":
        return "Verified"
    if q["key_problems"]:
        return "Correct answer not configured."
    return "Draft - not verified"


def question_tag(q):
    return "success" if q["status"] == "approved" else ("danger" if q["key_problems"] else "warning")


class QuestionBankPage(Page):
    page_title = "Question Bank"

    def build(self):
        bar = self.toolbar()
        self.search = self.search_box(bar, "Search", self.refresh, width=20)
        self.search.pack(side=D.L)
        self.course_map = course_choices(self, "All my courses")
        self.course_cb = combo(bar, list(self.course_map), list(self.course_map)[0], width=22, command=self.refresh)
        self.course_cb.pack(side=D.L, padx=(10, 0))
        self.type_cb = combo(bar, ("All",) + QUESTION_TYPES, "All", width=18, command=self.refresh,
                             labels=dict(TYPE_LABELS, All="All types"))
        self.type_cb.pack(side=D.L, padx=(8, 0))
        self.diff = combo(bar, ("All",) + DIFFICULTIES, "All", width=9, command=self.refresh)
        self.diff.pack(side=D.L, padx=(8, 0))
        self.status_cb = combo(bar, ("approved", "draft", "All"), "approved", width=14, command=self.refresh,
                               labels={"approved": "Verified only", "draft": "Drafts", "All": "All statuses"})
        self.status_cb.pack(side=D.L, padx=(8, 0))
        Button(bar, "Add Question", self.add, kind="primary", icon="✚").pack(side=D.R)
        self.table = Table(self, [("id", "ID", 50, "center"), ("question_text", "Question", 340),
                                  ("question_type", "Type", 150, "w", lambda v, r: type_label(v)),
                                  ("course_code", "Course", 80, "w", lambda v, r: v or "Shared"),
                                  ("topic", "Topic", 110), ("difficulty", "Difficulty", 80, "center",
                                                            lambda v, r: v),
                                  ("marks", "Marks", 56, "center", lambda v, r: fmt_num(v)),
                                  ("correct_display", "Answer key", 100, "center", lambda v, r: v),
                                  ("status", "Status", 170, "w", lambda v, r: question_status(r)),
                                  ("usage_count", "Used in", 60, "center")],
                           height=15, on_open=lambda r: self.preview(), empty="No questions match your filters.")
        self.table.pack(fill="both", expand=True)
        self.count = label(self, "", 12, color=C["muted"])
        self.count.pack(anchor=D.W, pady=(8, 0))
        self.action_bar(self, [("Preview", self.preview, "primary"), ("Edit", self.edit),
                               ("Verify Answer Key", self.verify, "success"), ("Delete", self.delete, "danger")])
        self.refresh()

    def refresh(self):
        cid = self.course_map.get(self.course_cb.var.get())
        rows = self.run(self.svc.questions.list, self.user, self.search.field.get().strip(), "All",
                        self.diff.var.get(), cid, self.type_cb.var.get(), self.status_cb.var.get())
        if rows is not None:
            self.table.set_rows(rows, tags=question_tag)
            self.count.configure(text=T("%d question(s)  •  %s total marks" % (
                len(rows), fmt_num(sum(r["marks"] for r in rows)))))

    def add(self):
        cid = self.course_map.get(self.course_cb.var.get())
        if cid is None and self.user["role"] != "admin":
            mine = [v for v in self.course_map.values() if v]
            if not mine:
                self.app.toast("You are not assigned to any course yet.", "warning")
                return
            cid = mine[0]
        if QuestionDialog(self, course_id=cid).show():
            self.refresh()

    def edit(self):
        row = self.need(self.table, "a question")
        if not row:
            return
        if not QuestionService.can_edit(self.user, row):
            self.app.toast("You can only edit questions you created.", "warning")
            return
        if QuestionDialog(self, self.svc.questions.get(self.user, row["id"])).show():
            self.refresh()

    def verify(self):
        row = self.need(self.table, "a question")
        if row and self.run(self.svc.questions.verify, self.user, row["id"], ok="Answer key verified."):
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


def course_choices(page, all_label=None, only_active=False):
    mapping = {all_label: None} if all_label else {}
    try:
        for c in page.svc.courses.list(page.user, include_inactive=not only_active):
            mapping["%s - %s" % (c["code"], c["name"])] = c["id"]
    except QMSError:
        pass
    return mapping


def render_exam_preview(parent, exam, questions, show_key=False):
    head = Card(parent, bg=C["card"])
    head.pack(fill="x", pady=(0, 10), padx=(0, 8))
    b = head.body
    label(b, "%s  •  %s" % (exam.get("course_code", ""), exam.get("course_name", "")), 12, "bold",
          C["cyan"]).pack(anchor=D.W)
    label(b, exam.get("title") or "(untitled)", 22, "bold").pack(anchor=D.W)
    total_q = sum(float(q.get("marks", 1)) for q in questions)
    meta = T("⏱ %s min   •   %d questions   •   %s marks   •   pass at %s%%" % (
        exam.get("duration_minutes", "?"), len(questions), fmt_num(exam.get("total_marks") or total_q),
        fmt_num(exam.get("pass_percentage", 0))))
    label(b, meta, 12, color=C["muted"]).pack(anchor=D.W, pady=(4, 0))
    if exam.get("instructions"):
        label(b, "INSTRUCTIONS", 11, "bold", C["muted"]).pack(anchor=D.W, pady=(12, 2))
        label(b, exam["instructions"], 13, wraplength=700).pack(anchor=D.W)
    if not questions:
        empty_state(parent, "No questions yet", "Add approved questions in the Questions step.").pack(fill="x")
    for i, q in enumerate(questions, 1):
        card = Card(parent, pad=16)
        card.pack(fill="x", pady=5, padx=(0, 8))
        top = tk.Frame(card.body, bg=C["card"])
        top.pack(fill="x")
        label(top, T("QUESTION %d" % i), 11, "bold", C["primary"]).pack(side=D.L)
        Badge(top, type_label(q["question_type"]), C["purple"]).pack(side=D.L, padx=8)
        label(top, T("%s mark(s)" % fmt_num(q.get("marks", 1))), 11, "bold", C["muted"]).pack(side=D.R)
        label(card.body, q["question_text"], 14, "bold", wraplength=700).pack(anchor=D.W, pady=(4, 8))
        for j, o in enumerate(q.get("options") or []):
            ok = show_key and o["is_correct"]
            row = tk.Frame(card.body, bg=blend(C["card"], C["success"], 0.18) if ok else C["bg2"],
                           highlightthickness=1, highlightbackground=C["success"] if ok else C["border"])
            row.pack(fill="x", pady=2)
            label(row, chr(65 + j), 12, "bold", C["success"] if ok else C["muted"]).pack(side=D.L, padx=(12, 10), pady=7)
            label(row, o["option_text"], 13, wraplength=620).pack(side=D.L)
        if q["question_type"] == "short":
            label(card.body, TF("Accepted answers: %s", (" | ".join(q.get("accepted_answers") or [])
                                                         if show_key else "•••")), 12,
                  color=C["success"] if show_key else C["muted"]).pack(anchor=D.W)
        if q["question_type"] == "essay":
            label(card.body, "Written answer box - graded manually", 12, color=C["muted"]).pack(anchor=D.W)


# ---------------------------------------------------------------------------- courses
class CourseDialog(Modal):
    def __init__(self, page, course=None):
        super().__init__(page, "Edit Course" if course else "New Course", width=620)
        self.page, self.course = page, course
        c = course or {}
        f = self.form = Form(self.body, 2, bg=C["bg2"])
        f.pack(fill="x")
        f.entry("code", "Course code *", c.get("code", ""), hint="e.g. CET111")
        f.entry("semester", "Semester", c.get("semester", ""))
        f.entry("name", "Course name *", c.get("name", ""), span=2)
        f.entry("department", "Department", c.get("department", ""), span=2)
        f.text("description", "Description", c.get("description", ""), height=3)
        self.add_button("Save", self.save, "primary")
        self.add_button("Cancel", self.close)

    def save(self):
        try:
            if self.course:
                self.page.svc.courses.update(self.page.user, self.course["id"], self.form.values())
            else:
                self.page.svc.courses.create(self.page.user, self.form.values())
        except QMSError as exc:
            self.toasts.show(str(exc), "error")
            return
        self.close(True)


class CourseMembersDialog(Modal):
    """Instructors and enrolled students of one course."""

    def __init__(self, page, course_id):
        self.page, self.svc, self.user, self.cid = page, page.svc, page.user, course_id
        c = self.svc.courses.get(self.user, course_id)
        super().__init__(page, "%s - %s" % (c["code"], c["name"]), width=920, height=640,
                         subtitle=TF("Instructors: %s", c["instructors"] or "-"))
        admin = self.user["role"] == "admin"
        bar = tk.Frame(self.body, bg=C["bg2"])
        bar.pack(fill="x", pady=(0, 8))
        self.count = label(bar, "", 13, "bold", bg=C["bg2"])
        self.count.pack(side=D.L)
        if admin:
            Button(bar, "Assign Instructors", self.instructors, kind="purple", font=F(12, "bold")).pack(side=D.R)
            Button(bar, "Enroll Students", self.enroll, kind="primary", font=F(12, "bold")).pack(side=D.R, padx=6)
            Button(bar, "Enroll by List", self.enroll_list, kind="secondary", font=F(12, "bold")).pack(side=D.R)
        self.table = Table(self.body, [("full_name", "Student", 200), ("username", "Username", 130),
                                       ("student_number", "Student No.", 110), ("program", "Program", 170),
                                       ("enrolled_at", "Enrolled", 150, "w", fmt_ts_cell)], height=14,
                           empty="No students are enrolled yet.")
        self.table.pack(fill="both", expand=True)
        if admin:
            self.add_button("Remove Selected Student", self.remove, "danger", side=D.L)
        self.add_button("Close", self.close, "primary")
        self.refresh()

    def refresh(self):
        rows = self.svc.courses.students(self.user, self.cid)
        self.table.set_rows(rows)
        self.count.configure(text=T("%d enrolled student(s)" % len(rows)))

    def instructors(self):
        rows = self.svc.users.list(self.user, "instructor", include_inactive=False)
        current = [r["id"] for r in self.svc.courses.instructors(self.user, self.cid)]
        chosen = selection_dialog(self, "Assign instructors", rows, [("full_name", "Instructor", 220),
                                                                      ("department", "Department", 200),
                                                                      ("username", "Username", 130)], current)
        if chosen is not None:
            try:
                self.svc.courses.set_instructors(self.user, self.cid, chosen)
                self.toasts.show("Instructors updated.", "success")
            except QMSError as exc:
                self.toasts.show(str(exc), "error")

    def enroll(self):
        enrolled = {r["id"] for r in self.svc.courses.students(self.user, self.cid)}
        rows = [r for r in self.svc.users.list(self.user, "student", include_inactive=False) if r["id"] not in enrolled]
        chosen = selection_dialog(self, "Enroll students", rows, [("full_name", "Student", 220),
                                                                   ("student_number", "Student No.", 120),
                                                                   ("program", "Program", 180)])
        if chosen:
            n = self.svc.courses.enroll(self.user, self.cid, chosen)
            self.toasts.show(T("%d student(s) enrolled." % n), "success")
            self.refresh()

    def enroll_list(self):
        text = prompt(self, "Enroll by list", "Usernames, emails or student numbers (one per line or comma "
                                              "separated)", multiline=True, ok="Enroll")
        if text:
            try:
                res = self.svc.courses.enroll_identifiers(self.user, self.cid, text)
            except QMSError as exc:
                self.toasts.show(str(exc), "error")
                return
            msg = T("%d enrolled, %d matched." % (res["added"], res["matched"]))
            if res["missing"]:
                msg += "\n" + tr("Not found: %s" % ", ".join(res["missing"][:15]))
            alert(self, "Enrollment", msg, "warning" if res["missing"] else "success")
            self.refresh()

    def remove(self):
        row = self.table.selected()
        if row and confirm(self, "Remove enrollment", "Remove %s from this course? Their examination records are "
                                                      "kept." % row["full_name"], ok="Remove", kind="warning"):
            self.svc.courses.unenroll(self.user, self.cid, [row["id"]])
            self.refresh()


class CoursesPage(Page):
    page_title = "Courses & Enrollment"

    def build(self):
        bar = self.toolbar()
        self.search = self.search_box(bar, "Search", self.refresh)
        self.search.pack(side=D.L)
        admin = self.user["role"] == "admin"
        if admin:
            Button(bar, "Add Course", self.add, kind="primary", icon="✚").pack(side=D.R)
        self.table = Table(self, [("code", "Code", 90), ("name", "Course", 280), ("instructors", "Instructors", 220),
                                  ("student_count", "Students", 80, "center"), ("exam_count", "Exams", 70, "center"),
                                  ("semester", "Semester", 110),
                                  ("is_active", "Status", 80, "center", lambda v, r: "Active" if v else "Inactive")],
                           height=14, on_open=lambda r: self.members(), empty="No courses yet.")
        self.table.pack(fill="both", expand=True)
        actions = [("Students & Instructors", self.members, "primary")]
        if admin:
            actions += [("Edit", self.edit), ("Activate / Deactivate", self.toggle), ("Delete", self.delete, "danger")]
        else:
            actions += [("Question Bank", lambda: self.shell.navigate("questions")),
                        ("Import Examination", lambda: self.shell.navigate("import"))]
        self.action_bar(self, actions)
        self.refresh()

    def refresh(self):
        rows = self.run(self.svc.courses.list, self.user, self.search.field.get().strip())
        if rows is not None:
            self.table.set_rows(rows, tags=lambda r: None if r["is_active"] else "muted")

    def add(self):
        if CourseDialog(self).show():
            self.app.toast("Course created.", "success")
            self.refresh()

    def edit(self):
        row = self.need(self.table, "a course")
        if row and CourseDialog(self, row).show():
            self.refresh()

    def toggle(self):
        row = self.need(self.table, "a course")
        if row:
            self.run(self.svc.courses.set_active, self.user, row["id"], not row["is_active"], ok="Course updated.")
            self.refresh()

    def delete(self):
        row = self.need(self.table, "a course")
        if row and confirm(self, "Delete course", "Delete %s?" % row["code"], ok="Delete", kind="danger"):
            self.run(self.svc.courses.delete, self.user, row["id"], ok="Course deleted.")
            self.refresh()

    def members(self):
        row = self.need(self.table, "a course")
        if row:
            CourseMembersDialog(self, row["id"]).show()
            self.refresh()


class StudentCoursesPage(Page):
    page_title = "My Courses"

    def build(self):
        rows = self.svc.courses.list(self.user)
        if not rows:
            empty_state(self, "No courses yet", "The administrator has not enrolled you in a course.").pack(fill="x")
            return
        sf = ScrollFrame(self, bg=C["bg"])
        sf.pack(fill="both", expand=True)
        grid = tk.Frame(sf.inner, bg=C["bg"])
        grid.pack(fill="x", padx=(0, 8))
        for i in range(2):
            grid.grid_columnconfigure(i, weight=1, uniform="c")
        for i, c in enumerate(rows):
            card = Card(grid)
            card.grid(row=i // 2, column=(1 - i % 2) if is_rtl() else i % 2, sticky="nsew", padx=6, pady=6)
            label(card.body, c["code"], 12, "bold", C["cyan"]).pack(anchor=D.W)
            label(card.body, c["name"], 17, "bold", wraplength=420).pack(anchor=D.W)
            label(card.body, TF("Instructors: %s", c["instructors"] or "-"), 12,
                  color=C["muted"]).pack(anchor=D.W, pady=(6, 0))
            label(card.body, T("%d examination(s)  •  %s" % (c["exam_count"], c["semester"] or "")), 12,
                  color=C["muted"]).pack(anchor=D.W)


# ---------------------------------------------------------------------------- import + review
class ImportPage(Page):
    page_title = "Import Examination"

    def build(self):
        self.course_map = course_choices(self, only_active=True)
        if not self.course_map:
            empty_state(self, "No assigned courses", "Ask the administrator to assign you to a course first.").pack(
                fill="x")
            return
        bar = self.toolbar()
        label(bar, "Course", 12, "bold", C["muted"]).pack(side=D.L, padx=(0, 6))
        self.course_cb = combo(bar, list(self.course_map), list(self.course_map)[0], width=40)
        self.course_cb.pack(side=D.L)
        ocr = self.svc.imports.ocr_status(self.user)
        label(bar, ("✔ " if ocr["available"] else "⚠ ") + T(ocr["message"]), 11,
              color=C["success"] if ocr["available"] else C["warning"], wraplength=560).pack(side=D.R)
        label(self, "Everything runs locally with Python - no internet or AI service is used. Extracted questions are "
                    "drafts: you will set and verify every correct answer in the next step.", 12, color=C["muted"],
              wraplength=1100).pack(anchor=D.W, pady=(0, 8))
        nb = ttk.Notebook(self, style="QMS.TNotebook")
        nb.pack(fill="both", expand=True)
        paste, pdf = tk.Frame(nb, bg=C["bg"]), tk.Frame(nb, bg=C["bg"])
        nb.add(paste, text=T("Paste Text"))
        nb.add(pdf, text=T("Upload PDF"))
        top = tk.Frame(paste, bg=C["bg"])
        top.pack(fill="x", pady=(10, 6))
        self.detect = label(top, "", 12, "bold", C["cyan"])
        self.detect.pack(side=D.L)
        Button(top, "Analyze Examination  /  تحليل الامتحان", self.analyze_text, kind="primary", icon="⚙"
               ).pack(side=D.R)
        Button(top, "Load Sample", self.sample, kind="ghost", font=F(12, "bold")).pack(side=D.R, padx=8)
        self.text = TextArea(paste, height=18)
        self.text.pack(fill="both", expand=True)
        self.text.text.bind("<KeyRelease>", lambda e: self._schedule(), add="+")
        self._job = None
        box = Card(pdf)
        box.pack(fill="x", pady=12)
        label(box.body, "Upload a PDF examination (selectable text; scanned pages use local OCR when installed).", 13
              ).pack(anchor=D.W)
        row = tk.Frame(box.body, bg=C["card"])
        row.pack(fill="x", pady=10)
        Button(row, "Choose PDF...", self.choose, kind="secondary", icon="▤").pack(side=D.L)
        self.file_lbl = label(row, "No file selected", 12, color=C["muted"])
        self.file_lbl.pack(side=D.L, padx=10)
        self.use_ocr = Toggle(box.body, "Use local OCR for scanned pages", ocr["available"])
        self.use_ocr.pack(anchor=D.W)
        if not ocr["available"]:
            self.use_ocr.set_enabled(False)
        Button(box.body, "Analyze Examination  /  تحليل الامتحان", self.analyze_pdf, kind="primary", icon="⚙"
               ).pack(anchor=D.W, pady=(12, 0))
        self.pdf_path = None
        self.section(self, "Recent imports")
        self.recent = Table(self, [("id", "ID", 50, "center"), ("title", "Title", 280), ("course_code", "Course", 90),
                                   ("source_type", "Source", 70, "center", lambda v, r: v.upper()),
                                   ("total", "Questions", 80, "center"), ("approved", "Verified", 80, "center"),
                                   ("status", "Status", 120, "w", lambda v, r: "Pool approved" if v == "approved"
                                    else "Needs review"), ("created_at", "Imported", 140, "w", fmt_ts_cell)],
                            height=5, on_open=lambda r: self.shell.navigate("review", batch_id=r["id"]),
                            empty="No imports yet.")
        self.recent.pack(fill="x")
        self.recent.set_rows(self.svc.imports.batches(self.user))

    def _course(self):
        return self.course_map.get(self.course_cb.var.get())

    def _schedule(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(500, self._preview)

    def _preview(self):
        self._job = None
        text = self.text.get()
        if len(text) < 10:
            self.detect.configure(text="")
            return
        try:
            p = self.svc.imports.preview_text(self.user, text)
        except QMSError:
            return
        types = {}
        for q in p["questions"]:
            types[q["type"]] = types.get(q["type"], 0) + 1
        self.detect.configure(text=T("%d question(s) detected" % len(p["questions"])) + "  (" + ", ".join(
            "%s: %d" % (T(type_label(k)), v) for k, v in types.items()) + ")")

    def sample(self):
        from .seed import ENGLISH_EXAM, ARABIC_EXAM
        self.text.set(ARABIC_EXAM if is_rtl() else ENGLISH_EXAM)
        self._preview()

    def analyze_text(self):
        bid = self._busy(lambda: self.svc.imports.analyze_text(self.user, self._course(), self.text.get()))
        if bid:
            self.app.toast("Examination analysed. Review each question and set the correct answers.", "success")
            self.shell.navigate("review", batch_id=bid)

    def choose(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(parent=self, title=T("Choose PDF"), filetypes=[("PDF", "*.pdf")])
        if path:
            self.pdf_path = path
            self.file_lbl.configure(text=shape(os.path.basename(path)), fg=C["text"])

    def analyze_pdf(self):
        if not self.pdf_path:
            self.app.toast("Choose a PDF file first.", "warning")
            return
        try:
            with open(self.pdf_path, "rb") as fh:
                data = fh.read()
        except OSError:
            self.app.toast("The file could not be read.", "error")
            return
        bid = self._busy(lambda: self.svc.imports.analyze_pdf(self.user, self._course(),
                                                               os.path.basename(self.pdf_path), data,
                                                               self.use_ocr.get()))
        if bid:
            self.app.toast("PDF analysed. Review each question and set the correct answers.", "success")
            self.shell.navigate("review", batch_id=bid)

    def _busy(self, fn):
        overlay = tk.Frame(self, bg=C["bg"])
        overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
        Spinner(overlay, 48).place(relx=0.5, rely=0.42, anchor="center")
        label(overlay, "Analysing the examination locally...", 15, "bold").place(relx=0.5, rely=0.52,
                                                                               anchor="center")
        self.update()
        try:
            return self.run(fn)
        finally:
            if overlay.winfo_exists():
                overlay.destroy()


class ReviewPage(Page):
    """Answer Key Review: the instructor checks every extracted question and sets its correct answer."""
    page_title = "Answer Key Review"

    def build(self, batch_id=None):
        batches = self.svc.imports.batches(self.user)
        if not batches:
            empty_state(self, "Nothing to review", "Import an examination first (PDF or pasted text).").pack(fill="x")
            Button(self, "Import Examination", lambda: self.shell.navigate("import"), kind="primary").pack()
            return
        self.batch_map = {"#%d  %s (%s)" % (b["id"], b["title"], b["course_code"] or "-"): b["id"] for b in batches}
        current = next((k for k, v in self.batch_map.items() if v == batch_id), list(self.batch_map)[0])
        bar = self.toolbar()
        label(bar, "Import", 12, "bold", C["muted"]).pack(side=D.L, padx=(0, 6))
        self.batch_cb = combo(bar, list(self.batch_map), current, width=46, command=self.load)
        self.batch_cb.pack(side=D.L)
        Button(bar, "Create Examination from Pool", self.create_exam, kind="success").pack(side=D.R)
        Button(bar, "Approve Question Pool", self.approve_pool, kind="purple").pack(side=D.R, padx=6)
        self.info = tk.Frame(self, bg=C["bg"])
        self.info.pack(fill="x", pady=(0, 8))
        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(1 if is_rtl() else 0, weight=2, uniform="rv")
        body.grid_columnconfigure(0 if is_rtl() else 1, weight=3, uniform="rv")
        body.grid_rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=C["bg"])
        left.grid(row=0, column=1 if is_rtl() else 0, sticky="nsew", padx=(0, 10))
        self.list = Table(left, [("position", "#", 36, "center", lambda v, r: r["source_number"] or v + 1),
                                 ("status", "Status", 160, "w", lambda v, r: question_status(r)),
                                 ("question_type", "Type", 110, "w", lambda v, r: type_label(v)),
                                 ("confidence", "Conf.", 56, "center", lambda v, r: "%d%%" % round(v * 100)),
                                 ("question_text", "Question", 260)], height=14,
                          on_select=lambda r: self.open(r))
        self.list.pack(fill="both", expand=True)
        acts = tk.Frame(left, bg=C["bg"])
        acts.pack(fill="x", pady=(8, 0))
        for text, cmd, kind in (("▲", lambda: self.move(-1), "secondary"), ("▼", lambda: self.move(1),
                                                                                  "secondary"),
                                ("Add Question", self.add, "secondary"), ("Delete", self.delete, "danger"),
                                ("Unassigned Text", self.unassigned, "ghost")):
            Button(acts, text, cmd, kind=kind, font=F(12, "bold"), height=34, padx=12).pack(side=D.L, padx=(0, 6))
        right = Card(body, pad=12)
        right.grid(row=0, column=0 if is_rtl() else 1, sticky="nsew")
        self.editor_box = ScrollFrame(right.body, bg=C["card"])
        self.editor_box.pack(fill="both", expand=True)
        foot = tk.Frame(right.body, bg=C["card"])
        foot.pack(fill="x", pady=(8, 0))
        self.verify_btn = Button(foot, "Save & Verify (answer key confirmed)", lambda: self.save(True), kind="success")
        self.verify_btn.pack(side=D.R)
        Button(foot, "Save Draft", lambda: self.save(False), kind="secondary").pack(side=D.R, padx=6)
        self.editor = None
        self.load()

    def batch_id(self):
        return self.batch_map.get(self.batch_cb.var.get())

    def load(self, select=None):
        b = self.run(self.svc.imports.batch, self.user, self.batch_id())
        if not b:
            return
        self.batch = b
        for w in self.info.winfo_children():
            w.destroy()
        s = b["summary"]
        for text, col in ((T("%d questions" % s["total"]), C["primary"]), (T("%d verified" % s["approved"]),
                                                                           C["success"]),
                          (T("%d missing answer key" % s["missing_key"]), C["danger"]),
                          (T("%d flagged for review" % s["needs_review"]), C["warning"]),
                          (T("Pool approved") if b["status"] == "approved" else T("Pool not approved yet"),
                           C["purple"])):
            Badge(self.info, text, col).pack(side=D.L, padx=(0, 6))
        if b["warnings"]:
            Button(self.info, TF("%d warning(s)", len(b["warnings"])), self.warnings, kind="warning",
                   font=F(11, "bold"), height=28).pack(side=D.R)
        self.list.set_rows(b["questions"], tags=question_tag)
        rows = b["questions"]
        target = select or (self.editor.q.get("id") if self.editor and self.editor.q else None)
        if target is None and rows:
            pending = [q for q in rows if q["status"] != "approved"]
            target = (pending or rows)[0]["id"]
        if target is not None and str(target) in self.list.rows:
            self.list.tree.selection_set(str(target))
            self.list.tree.see(str(target))
            self.open(self.list.rows[str(target)])

    def open(self, row):
        if not row:
            return
        for w in self.editor_box.inner.winfo_children():
            w.destroy()
        q = self.svc.questions.get(self.user, row["id"])
        self.editor = QuestionEditor(self.editor_box.inner, self, q)
        self.editor.pack(fill="x", padx=(0, 10))
        self.editor_box.to_top()

    def save(self, verify):
        if not self.editor:
            return
        qid = self.editor.save(verify)
        if qid and qid is not True:
            rows = list(self.list.rows.values())
            nxt = None
            if verify:
                ids = [r["id"] for r in rows]
                after = ids[ids.index(qid) + 1:] + ids[:ids.index(qid)] if qid in ids else ids
                pending = [i for i in after if self.list.rows[str(i)]["status"] != "approved"]
                nxt = pending[0] if pending else qid
            self.load(select=nxt or qid)

    def move(self, delta):
        row = self.need(self.list, "a question")
        if row:
            self.run(self.svc.questions.move, self.user, row["id"], delta)
            self.load(select=row["id"])

    def add(self):
        qid = self.run(self.svc.imports.add_question, self.user, self.batch_id())
        if qid:
            self.load(select=qid)

    def delete(self):
        row = self.need(self.list, "a question")
        if row and confirm(self, "Delete question", "Delete this extracted question?", ok="Delete", kind="danger"):
            self.run(self.svc.questions.delete, self.user, row["id"], ok="Question deleted.")
            self.editor = None
            self.load()

    def warnings(self):
        alert(self, "Extraction warnings", "\n".join("- " + T(w) for w in self.batch["warnings"]), "warning")

    def unassigned(self):
        text = self.batch.get("unassigned_text") or T("All extracted text was attached to questions.")
        dlg = Modal(self, "Unassigned text", width=720, height=480,
                    subtitle="Lines that could not be attached to a question. Nothing is discarded - copy anything "
                             "missing into a question.")
        box = TextArea(dlg.body, text, height=14)
        box.pack(fill="both", expand=True)
        dlg.add_button("Close", dlg.close, "primary")
        dlg.show()

    def approve_pool(self):
        ids = self.run(self.svc.imports.approve_pool, self.user, self.batch_id(),
                       ok="Question pool approved. All questions are in your question bank.")
        if ids:
            self.load()

    def create_exam(self):
        b = self.batch
        if b["status"] != "approved":
            self.app.toast("Approve the question pool first.", "warning")
            return
        self.shell.navigate("create", preset={"course_id": b["course_id"], "title": b["title"],
                                              "instructions": b.get("instructions", ""),
                                              "question_ids": [q["id"] for q in b["questions"]]})


# ---------------------------------------------------------------------------- forms
class FormsPanel(tk.Frame):
    """Generate, validate, preview, compare and approve examination forms."""

    def __init__(self, master, page, exam_id, on_change=None):
        super().__init__(master, bg=bg_of(master))
        self.page, self.svc, self.user, self.exam_id, self.on_change = page, page.svc, page.user, exam_id, on_change
        data = self.svc.forms.forms(self.user, exam_id)
        e = data["exam"]
        bal = e.get("form_balance") or {}
        top = Card(self)
        top.pack(fill="x")
        f = self.form = Form(top.body, 4, bg=C["card"])
        f.pack(fill="x")
        f.combo("mode", "Form mode", list(FORM_MODES), e["form_mode"], labels=FORM_MODES, span=2,
                command=self._mode_changed)
        f.entry("count", "Number of forms", e["form_count"] or 2)
        f.entry("per_form", "Questions per form", e["questions_per_form"] or "")
        f.toggle("difficulty", "Balance difficulty", bal.get("difficulty", False))
        f.toggle("topic", "Balance topics", bal.get("topic", False))
        f.toggle("section", "Balance sections", bal.get("section", False))
        f.toggle("equal_marks", "Equal total marks", bal.get("equal_marks", True))
        f.combo("policy", "Student assignment", ["balanced", "random"], e["assignment_policy"],
                labels={"balanced": "Balanced (equal numbers per form)", "random": "Random"}, span=2)
        row = tk.Frame(top.body, bg=C["card"])
        row.pack(fill="x", pady=(8, 0))
        self.gen_btn = Button(row, "Generate Forms", self.generate, kind="primary", icon="↻")
        self.gen_btn.pack(side=D.L)
        self.approve_btn = Button(row, "Approve All Forms", self.approve, kind="success", icon="✔")
        self.approve_btn.pack(side=D.L, padx=8)
        Button(row, "Compare Answer Keys", self.compare, kind="secondary").pack(side=D.L)
        self.status = label(top.body, "", 12, "bold", wraplength=1000)
        self.status.pack(anchor=D.W, pady=(8, 0))
        body = tk.Frame(self, bg=bg_of(master))
        body.pack(fill="both", expand=True, pady=(10, 0))
        body.grid_columnconfigure(0, weight=1, uniform="fp")
        body.grid_columnconfigure(1, weight=3, uniform="fp")
        body.grid_rowconfigure(0, weight=1)
        self.forms_table = Table(body, [("label", "Form", 60, "center"),
                                        ("status", "Status", 90, "w", lambda v, r: "Approved" if v == "approved"
                                         else "Draft"),
                                        ("total_marks", "Marks", 60, "center", lambda v, r: fmt_num(v)),
                                        ("assigned", "Students", 70, "center")], height=8,
                                 on_select=lambda r: self.show_form(r), empty="No forms generated.")
        self.forms_table.grid(row=0, column=1 if is_rtl() else 0, sticky="nsew", padx=(0, 8))
        right = tk.Frame(body, bg=bg_of(master))
        right.grid(row=0, column=0 if is_rtl() else 1, sticky="nsew")
        self.q_table = Table(right, [("position", "#", 40, "center"), ("text", "Question", 300),
                                     ("type", "Type", 110, "w", lambda v, r: type_label(v)),
                                     ("options", "Options (form order)", 260, "w", lambda v, r: " | ".join(
                                         "%s) %s" % (o["letter"], o["text"]) for o in v)),
                                     ("key", "Key", 60, "center"), ("marks", "Marks", 50, "center",
                                                                    lambda v, r: fmt_num(v))], height=8)
        self.q_table.pack(fill="both", expand=True)
        acts = tk.Frame(right, bg=bg_of(master))
        acts.pack(fill="x", pady=(6, 0))
        for text, cmd in (("▲", lambda: self.move(-1)), ("▼", lambda: self.move(1)),
                          ("Regenerate This Form", self.regenerate)):
            Button(acts, text, cmd, kind="secondary", font=F(12, "bold"), height=32, padx=12).pack(side=D.L, padx=(0, 6))
        self.render(data)

    def _mode_changed(self):
        mode = self.form.get("mode")
        self.form.set_enabled("per_form", mode == "pool")
        for k in ("difficulty", "topic", "section", "equal_marks"):
            self.form.set_enabled(k, mode == "pool")

    def render(self, data=None):
        data = data or self.svc.forms.forms(self.user, self.exam_id)
        self.data = data
        self._mode_changed()
        self.forms_table.set_rows(data["forms"], tags=lambda r: "success" if r["status"] == "approved" else "warning")
        e = data["exam"]
        if e["form_mode"] == "none":
            self.status.configure(text=T("Single version: every student gets the pool with per-attempt shuffling."),
                                  fg=C["muted"])
        elif data["problems"]:
            self.status.configure(text="✖ " + "\n✖ ".join(T(p) for p in data["problems"]), fg=C["danger"])
        elif e["forms_approved"]:
            self.status.configure(text=T("✔ All forms validated and approved."), fg=C["success"])
        else:
            self.status.configure(text=T("✔ All checks passed - preview the forms and approve them."),
                                  fg=C["cyan"])
        self.approve_btn.set_enabled(e["form_mode"] != "none" and not data["problems"] and not e["forms_approved"])
        if data["forms"]:
            first = str(data["forms"][0]["id"])
            self.forms_table.tree.selection_set(first)
            self.show_form(data["forms"][0])
        else:
            self.q_table.set_rows([])

    def show_form(self, form):
        if form:
            self.current_form = form
            self.q_table.set_rows(form["questions"], key="question_id")

    def generate(self):
        v = self.form.values()
        balance = {k: v[k] for k in ("difficulty", "topic", "section", "equal_marks")}
        res = self.page.run(self.svc.forms.generate, self.user, self.exam_id, v["mode"], v["count"],
                            v["per_form"] or 0, balance, v["policy"], ok="Forms generated - preview and approve them.")
        if res is not None:
            self.render()
            if self.on_change:
                self.on_change()

    def approve(self):
        if self.page.run(self.svc.forms.approve, self.user, self.exam_id, ok="All forms approved."):
            self.render()
            if self.on_change:
                self.on_change()

    def regenerate(self):
        form = getattr(self, "current_form", None)
        if form and self.page.run(self.svc.forms.regenerate_form, self.user, form["id"],
                                  ok="Form %s regenerated." % form["label"]):
            self.render()

    def move(self, delta):
        form, row = getattr(self, "current_form", None), self.q_table.selected()
        if form and row and self.page.run(self.svc.forms.move, self.user, form["id"], row["question_id"], delta):
            self.render()
            for f in self.data["forms"]:
                if f["id"] == form["id"]:
                    self.forms_table.tree.selection_set(str(f["id"]))
                    self.show_form(f)
                    self.q_table.tree.selection_set(str(row["question_id"]))

    def compare(self):
        forms = self.data["forms"]
        if not forms:
            self.page.app.toast("Generate forms first.", "warning")
            return
        rows = {}
        for f in forms:
            for q in f["questions"]:
                r = rows.setdefault(q["question_id"], {"id": q["question_id"], "text": q["text"]})
                r[f["label"]] = "Q%d: %s" % (q["position"], q["key"])
        cols = [("id", "ID", 50, "center"), ("text", "Question", 320)] + [(f["label"], T("Form %s" % f["label"]), 110,
                                                                           "center") for f in forms]
        dlg = Modal(self, "Answer keys by form", width=980, height=560,
                    subtitle="Each question keeps its instructor-approved answer; only the letter changes when "
                             "options are shuffled.")
        t = Table(dlg.body, cols, height=14)
        t.pack(fill="both", expand=True)
        t.set_rows(list(rows.values()))
        dlg.add_button("Close", dlg.close, "primary")
        dlg.show()


class FormsDialog(Modal):
    def __init__(self, page, exam_id):
        e = page.svc.exams.get(page.user, exam_id)
        super().__init__(page, "Examination forms - %s" % e["title"], width=1180, height=760)
        FormsPanel(self.body, page, exam_id).pack(fill="both", expand=True)
        self.add_button("Close", self.close, "primary")
        self.add_button("Student Assignments", lambda: FormAssignmentsDialog(page, exam_id).show(), "secondary",
                        side=D.L)


class FormAssignmentsDialog(Modal):
    def __init__(self, page, exam_id):
        self.page, self.svc, self.user, self.exam_id = page, page.svc, page.user, exam_id
        super().__init__(page, "Form assignments", width=860, height=600,
                         subtitle="Each student keeps the same form for the whole attempt. A form cannot change "
                                  "after the student has started.")
        self.table = Table(self.body, [("full_name", "Student", 200), ("student_number", "Student No.", 110),
                                       ("form_label", "Form", 70, "center", lambda v, r: v or "-"),
                                       ("method", "Assigned by", 110, "w", lambda v, r: v or "-"),
                                       ("locked", "Started", 80, "center", fmt_bool)], height=13,
                           empty="No eligible students.")
        self.table.pack(fill="both", expand=True)
        row = tk.Frame(self.body, bg=C["bg2"])
        row.pack(fill="x", pady=(8, 0))
        forms = self.svc.forms.forms(self.user, exam_id)["forms"]
        self.form_map = {T("Form %s" % f["label"]): f["id"] for f in forms}
        self.form_cb = combo(row, list(self.form_map) or ["-"], width=14)
        self.form_cb.pack(side=D.L)
        Button(row, "Assign Selected Student", self.assign, kind="primary", font=F(12, "bold")).pack(side=D.L, padx=6)
        Button(row, "Assign Remaining Automatically", self.auto, kind="secondary", font=F(12, "bold")).pack(side=D.L)
        self.add_button("Close", self.close, "primary")
        self.refresh()

    def refresh(self):
        self.table.set_rows(self.svc.forms.assignments(self.user, self.exam_id),
                            tags=lambda r: "muted" if r["locked"] else None)

    def assign(self):
        row = self.table.selected()
        fid = self.form_map.get(self.form_cb.var.get())
        if row and fid:
            try:
                self.svc.forms.assign(self.user, self.exam_id, row["id"], fid)
                self.toasts.show("Form assigned.", "success")
            except QMSError as exc:
                self.toasts.show(str(exc), "error")
            self.refresh()

    def auto(self):
        try:
            n = self.svc.forms.assign_remaining(self.user, self.exam_id)
            self.toasts.show(T("%d student(s) assigned." % n), "success")
        except QMSError as exc:
            self.toasts.show(str(exc), "error")
        self.refresh()


class MonitorDialog(Modal):
    """Live monitor of examination attempts (refreshes every 5 seconds)."""

    def __init__(self, page, exam_id):
        self.page, self.svc, self.user, self.exam_id = page, page.svc, page.user, exam_id
        e = self.svc.exams.get(self.user, exam_id)
        super().__init__(page, "Live monitor - %s" % e["title"], width=1000, height=600,
                         subtitle="Remaining time is calculated by the server clock. Focus losses are indicators, "
                                  "not proof of misconduct.")
        self.summary = label(self.body, "", 13, "bold", bg=C["bg2"])
        self.summary.pack(anchor=D.W, pady=(0, 6))
        self.table = Table(self.body, [("student_name", "Student", 180), ("student_number", "Student No.", 100),
                                       ("form_label", "Form", 60, "center", lambda v, r: v or "-"),
                                       ("status", "Status", 110, "w", lambda v, r: {
                                           "in_progress": "In progress", "submitted": "Submitted",
                                           "auto_submitted": "Auto-submitted"}.get(v, v)),
                                       ("started_at", "Started", 140, "w", fmt_ts_cell),
                                       ("remaining", "Remaining", 90, "center",
                                        lambda v, r: fmt_clock(v) if r["status"] == "in_progress" else "-"),
                                       ("answered", "Answered", 80, "center",
                                        lambda v, r: "%d/%d" % (v, r["total"])),
                                       ("focus_loss_count", "Focus losses", 90, "center")], height=13,
                           empty="No attempts yet.")
        self.table.pack(fill="both", expand=True)
        self.add_button("Close", self.close, "primary")
        self.loop = Loop(self, 5000, self.refresh).start()
        self.refresh()

    def refresh(self):
        try:
            rows = self.svc.exams.monitor(self.user, self.exam_id)
        except QMSError:
            return False
        self.table.set_rows(rows, tags=lambda r: "warning" if r["focus_loss_count"] else (
            "success" if r["status"] == "in_progress" else "muted"))
        running = sum(1 for r in rows if r["status"] == "in_progress")
        self.summary.configure(text=T("%d in progress  •  %d submitted  •  updated %s" % (
            running, len(rows) - running, now_dt().strftime("%H:%M:%S"))))
        return True


class StudentImportDialog(Modal):
    """Create many student accounts from a CSV file (administrator)."""

    def __init__(self, page):
        self.page = page
        super().__init__(page, "Import students from CSV", width=860, height=640,
                         subtitle="CSV header: username, full_name, email, student_number, program, password "
                                  "(password optional - a secure one is generated). Optionally enroll everyone "
                                  "in a course.")
        row = tk.Frame(self.body, bg=C["bg2"])
        row.pack(fill="x")
        Button(row, "Choose CSV...", self.choose, kind="secondary").pack(side=D.L)
        self.course_map = course_choices(page, "(no course)", only_active=True)
        self.course_cb = combo(row, list(self.course_map), list(self.course_map)[0], width=34)
        self.course_cb.pack(side=D.L, padx=8)
        self.text = TextArea(self.body, "username,full_name,email,student_number,program\n", height=10)
        self.text.pack(fill="both", expand=True, pady=8)
        self.result = Table(self.body, [("line", "Line", 50, "center"), ("username", "Username", 140),
                                        ("full_name", "Name", 200), ("password", "Initial password", 160),
                                        ("error", "Problem", 260)], height=6)
        self.result.pack(fill="x")
        self.created = []
        self.add_button("Import", self.do_import, "primary")
        self.add_button("Save Credentials CSV", self.save_creds, "secondary")
        self.add_button("Close", self.close)

    def choose(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(parent=self, filetypes=[("CSV", "*.csv"), ("Text", "*.txt")])
        if path:
            with open(path, encoding="utf-8-sig") as fh:
                self.text.set(fh.read())

    def do_import(self):
        try:
            res = self.page.svc.users.bulk_import(self.page.user, self.text.get(),
                                                  self.course_map.get(self.course_cb.var.get()))
        except QMSError as exc:
            self.toasts.show(str(exc), "error")
            return
        self.created = res["created"]
        rows = [dict(r, error="") for r in res["created"]] + [dict(r, full_name="", password="") for r in res["errors"]]
        self.result.set_rows(rows, key="line", tags=lambda r: "danger" if r["error"] else "success")
        self.toasts.show(T("%d created, %d errors" % (len(res["created"]), len(res["errors"]))),
                         "warning" if res["errors"] else "success")

    def save_creds(self):
        if not self.created:
            self.toasts.show("Import students first.", "warning")
            return
        os.makedirs(CFG.export_dir, exist_ok=True)
        path = os.path.join(CFG.export_dir, "student_credentials_%s.csv" % now_dt().strftime("%Y%m%d_%H%M%S"))
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["username", "full_name", "initial_password"])
            for r in self.created:
                w.writerow([r["username"], r["full_name"], r["password"]])
        self.toasts.show(TF("Saved %s - store it securely and delete it after distribution.", os.path.basename(path)),
                         "success")


# ---------------------------------------------------------------------------- results
def answer_card(parent, a, staff=False, marks_widget_factory=None):
    """Render one answer exactly as the student saw it, with feedback the viewer may see."""
    pending = a.get("pending")
    status_known = "is_correct" in a or staff
    if pending:
        status, accent = "Awaiting manual grading", C["warning"]
    elif not (a["selected"] or a["text_answer"]):
        status, accent = "Not answered", C["muted"]
    elif a.get("is_correct"):
        status, accent = "Correct", C["success"]
    elif a["type"] == "essay":
        status, accent = "Graded", C["cyan"]
    elif a.get("awarded_marks"):
        status, accent = "Partially correct", C["warning"]
    else:
        status, accent = "Incorrect", C["danger"]
    if not status_known:
        accent = C["primary"]
    card = tk.Frame(parent, bg=C["card"], highlightthickness=1, highlightbackground=blend(C["border"], accent, 0.5))
    card.pack(fill="x", pady=5, padx=(0, 8))
    tk.Frame(card, bg=accent, width=4).pack(side=D.L, fill="y")
    body = tk.Frame(card, bg=C["card"])
    body.pack(side=D.L, fill="both", expand=True, padx=14, pady=12)
    head = tk.Frame(body, bg=C["card"])
    head.pack(fill="x")
    label(head, T("QUESTION %d" % (a["position"] + 1)), 11, "bold", C["primary"]).pack(side=D.L)
    Badge(head, type_label(a["type"]), C["purple"]).pack(side=D.L, padx=6)
    if a.get("flagged"):
        Badge(head, "Marked for review", C["warning"]).pack(side=D.L)
    if status_known:
        Badge(head, status, accent).pack(side=D.R)
    label(body, a["text"], 14, "bold", wraplength=760).pack(anchor=D.W, pady=(4, 6))
    correct = set(a.get("correct_keys") or [])
    opts = {o["key"]: o for o in a["options"]}
    for slot, key in enumerate(a.get("order") or [o["key"] for o in a["options"]]):
        if key not in opts:
            continue
        chosen, right = key in a["selected"], key in correct
        if right:
            bg, border, fg = blend(C["card"], C["success"], 0.16), C["success"], C["success"]
        elif chosen:
            col = C["danger"] if correct else C["primary"]
            bg, border, fg = blend(C["card"], col, 0.16), col, col
        else:
            bg, border, fg = C["bg2"], C["border"], C["muted"]
        row = tk.Frame(body, bg=bg, highlightthickness=1, highlightbackground=border)
        row.pack(fill="x", pady=2)
        label(row, chr(65 + slot), 12, "bold", fg).pack(side=D.L, padx=(12, 10), pady=6)
        label(row, opts[key]["text"], 13, wraplength=560).pack(side=D.L)
        tags = (["Student's answer"] if chosen else []) + (["✔ Correct answer"] if right else [])
        if tags:
            label(row, "  •  ".join(T(t) for t in tags), 11, "bold", fg).pack(side=D.R, padx=10)
    if a["type"] in ("short", "essay"):
        label(body, "Answer", 11, "bold", C["muted"]).pack(anchor=D.W)
        box = tk.Frame(body, bg=C["bg2"], highlightthickness=1, highlightbackground=C["border"])
        box.pack(fill="x", pady=(2, 4))
        label(box, a["text_answer"] or T("(not answered)"), 13, wraplength=740).pack(anchor=D.W, padx=10, pady=8)
        if a.get("accepted"):
            label(body, TF("Accepted answers: %s", " | ".join(a["accepted"])), 12, color=C["success"]).pack(anchor=D.W)
    if staff and a["type"] == "essay":
        for key, title in (("model_answer", "Model answer"), ("rubric", "Rubric")):
            if a.get(key):
                label(body, T(title) + ": " + shape(a[key]), 12, color=C["cyan"], wraplength=740).pack(anchor=D.W)
    if a.get("explanation"):
        label(body, T("Explanation: ") + shape(a["explanation"]), 12, color=C["muted"], wraplength=760).pack(
            anchor=D.W, pady=(6, 0))
    if a.get("grader_comment") and not marks_widget_factory:
        label(body, T("Instructor comment: ") + shape(a["grader_comment"]), 12, color=C["purple"],
              wraplength=760).pack(anchor=D.W, pady=(4, 0))
    foot = tk.Frame(body, bg=C["card"])
    foot.pack(fill="x", pady=(8, 0))
    if marks_widget_factory:
        marks_widget_factory(foot, a)
    elif "awarded_marks" in a:
        text = TF("Marks: pending / %s", fmt_num(a["max_marks"])) if pending else \
            T("Marks: %s / %s" % (fmt_num(a["awarded_marks"]), fmt_num(a["max_marks"])))
        label(foot, text, 12, "bold", C["cyan"]).pack(side=D.L)
    return card


class ResultRevealDialog(Modal):
    """Immediate result screen: score, percentage, pass/fail, counts, form - provisional when needed."""

    def __init__(self, parent, r, can_review=False):
        super().__init__(parent, "Your Result", width=660,
                         subtitle="%s  •  %s  •  %s" % (shape(r["exam_title"]), r["course_code"],
                                                                   shape(r["student_name"])))
        self.r = r
        if r.get("is_provisional"):
            box = tk.Frame(self.body, bg=blend(C["bg2"], C["warning"], 0.15), highlightthickness=1,
                           highlightbackground=C["warning"])
            box.pack(fill="x", pady=(0, 6))
            label(box, T("PROVISIONAL RESULT - %s mark(s) from %d written answer(s) are awaiting manual grading. "
                         "Your final result will update automatically." % (fmt_num(r["pending_marks"]),
                                                                           r["pending_count"])), 12, "bold",
                  C["warning"], wraplength=600).pack(anchor=D.W, padx=12, pady=8)
        self.cv = tk.Canvas(self.body, width=600, height=250, bg=C["bg2"], highlightthickness=0)
        self.cv.pack()
        grid = tk.Frame(self.body, bg=C["bg2"])
        grid.pack(fill="x", pady=(6, 0))
        cells = [("Score", "%s / %s" % (fmt_num(r["final_score"]), fmt_num(r["total_marks"]))),
                 ("Correct", str(r["correct_count"])), ("Incorrect", str(r["incorrect_count"])),
                 ("Unanswered", str(r["unanswered_count"])), ("Form", r.get("form_label") or "-"),
                 ("Submitted", fmt_ts(r["submitted_at"]))]
        for i, (k, v) in enumerate(cells):
            c = tk.Frame(grid, bg=C["card"], highlightthickness=1, highlightbackground=C["border"])
            col = (len(cells) - 1 - i) if is_rtl() else i
            c.grid(row=0, column=col, sticky="nsew", padx=3)
            grid.grid_columnconfigure(col, weight=1, uniform="res")
            label(c, k.upper(), 10, "bold", C["muted"]).pack(anchor=D.W, padx=8, pady=(8, 0))
            label(c, v, 13, "bold").pack(anchor=D.W, padx=8, pady=(0, 8))
        if r.get("feedback"):
            fb = tk.Frame(self.body, bg=C["card"], highlightthickness=1, highlightbackground=C["purple"])
            fb.pack(fill="x", pady=(10, 0))
            label(fb, "INSTRUCTOR FEEDBACK", 10, "bold", C["purple"]).pack(anchor=D.W, padx=12, pady=(8, 0))
            label(fb, r["feedback"], 12, wraplength=560).pack(anchor=D.W, padx=12, pady=(2, 10))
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
        cx, cy, rad = 300, 122, 96
        pct = float(r["percentage"]) * self.p
        col = grade_color(r["letter_grade"])
        cv.create_oval(cx - rad, cy - rad, cx + rad, cy + rad, outline=C["border"], width=14, tags="gauge")
        if pct > 0.2:
            cv.create_arc(cx - rad, cy - rad, cx + rad, cy + rad, start=90, extent=-3.5999 * pct, style="arc",
                          outline=col, width=14, tags="gauge")
        cv.create_text(cx, cy - 12, text=fmt_pct(round(pct, 1)), fill=C["text"], font=F(34, "bold"), tags="gauge")
        if self.p >= 1:
            cv.create_text(cx, cy + 30, text=T("Grade %s" % r["letter_grade"]), fill=col, font=F(20, "bold"),
                           tags="gauge")
            txt = T("✔  PASSED") if r["passed"] else T("NOT PASSED")
            if r.get("is_provisional"):
                txt += "  (%s)" % T("provisional")
            cv.create_text(cx, cy + 116, text=txt, fill=C["success"] if r["passed"] else C["danger"],
                           font=F(15, "bold"), tags="gauge")

    def _done(self):
        if self.r["passed"] and not self.r.get("is_provisional"):
            Confetti(self.cv)


class ReportsPage(Page):
    page_title = "Reports & Exports"

    def build(self):
        bar = self.toolbar()
        self.exam_map = exam_choices(self, "(all examinations)") if self.user["role"] != "student" else \
            {"(all examinations)": None}
        self.course_map = course_choices(self, "(all courses)")
        label(bar, "Examination", 12, "bold", C["muted"]).pack(side=D.L, padx=(0, 6))
        self.exam_cb = combo(bar, list(self.exam_map), list(self.exam_map)[0], width=34)
        self.exam_cb.pack(side=D.L)
        label(bar, "Course", 12, "bold", C["muted"]).pack(side=D.L, padx=(12, 6))
        self.course_cb = combo(bar, list(self.course_map), list(self.course_map)[0], width=26)
        self.course_cb.pack(side=D.L)
        Button(bar, "Open Exports Folder", self.open_folder, kind="secondary", icon="▤").pack(side=D.R)
        sf = ScrollFrame(self, bg=C["bg"])
        sf.pack(fill="both", expand=True)
        grid = tk.Frame(sf.inner, bg=C["bg"])
        grid.pack(fill="x", padx=(0, 8))
        for i in range(3):
            grid.grid_columnconfigure(i, weight=1, uniform="rep")
        from .reports import REPORTS
        descriptions = {
            "system": "Users, courses, examinations, attempts, average and pass rate.",
            "courses": "Per course: instructors, students, examinations, averages.",
            "exams": "Per examination: forms, attempts, averages, pass rate, focus losses.",
            "instructors": "Per instructor: courses, examinations, submissions.",
            "students": "Per student: results, average, best, passed and failed.",
            "passfail": "Pass and fail counts per examination.",
            "attempts": "Every attempt with form, status, answered questions and focus losses.",
            "questions": "Correct-answer rate of every question (select an examination).",
            "grades": "All grades with auto and final scores, counts and status.",
            "adjustments": "Complete audit trail of manual grade changes.",
            "logs": "The complete activity log."}
        i = 0
        for kind, (title, roles) in REPORTS.items():
            if self.user["role"] not in roles:
                continue
            card = Card(grid, pad=14)
            col = (2 - i % 3) if is_rtl() else i % 3
            card.grid(row=i // 3, column=col, sticky="nsew", padx=6, pady=6)
            label(card.body, title, 15, "bold").pack(anchor=D.W)
            label(card.body, descriptions[kind], 12, color=C["muted"], wraplength=300).pack(anchor=D.W, pady=(2, 8))
            row = tk.Frame(card.body, bg=C["card"])
            row.pack(anchor=D.W)
            for fmt, kindc in (("PDF", "danger"), ("Excel", "success"), ("CSV", "secondary")):
                Button(row, fmt, lambda k=kind, f=fmt: self.export(k, {"PDF": "pdf", "Excel": "xlsx",
                                                                        "CSV": "csv"}[f]),
                       kind=kindc, font=F(12, "bold"), height=32, padx=12).pack(side=D.L, padx=(0, 6))
            i += 1
        legacy = Card(sf.inner)
        legacy.pack(fill="x", pady=(8, 0), padx=(0, 8))
        self.section(legacy.body, "Readable text reports (TXT)")
        row = tk.Frame(legacy.body, bg=C["card"])
        row.pack(anchor=D.W)
        u, R = self.user, self.svc.reports
        items = [("General performance report", lambda: R.performance_txt(u))]
        if u["role"] != "student":
            items.insert(0, ("Examination summary", lambda: R.exam_summary_txt(u, self._exam())))
            items.append(("Leaderboard CSV", lambda: R.leaderboard(u, self._exam())))
        for text, fn in items:
            Button(row, text, lambda f=fn: self._save(f), kind="secondary", font=F(12, "bold")).pack(side=D.L, padx=(0, 6))
        self.section(sf.inner, "Recent exports", CFG.export_dir)
        self.recent = Table(sf.inner, [("name", "File", 420), ("size", "Size", 90, "e"), ("modified", "Created", 170)],
                            height=7, on_open=lambda r: open_path(r["path"]), empty="No exports yet.")
        self.recent.pack(fill="x", padx=(0, 8))
        self.action_bar(sf.inner, [("Open Selected File", self.open_file, "secondary")])
        self.refresh_files()

    def _exam(self):
        return self.exam_map.get(self.exam_cb.var.get())

    def export(self, kind, fmt):
        self._save(lambda: self.svc.reports.export(self.user, kind, fmt, exam_id=self._exam(),
                                                   course_id=self.course_map.get(self.course_cb.var.get())))

    def _save(self, fn):
        path = self.run(fn)
        if isinstance(path, str):
            self.app.toast(TF("Saved %s", os.path.basename(path)), "success", "Report exported")
            self.refresh_files()

    def refresh_files(self):
        rows = []
        if os.path.isdir(CFG.export_dir):
            for name in os.listdir(CFG.export_dir):
                p = os.path.join(CFG.export_dir, name)
                if os.path.isfile(p):
                    st = os.stat(p)
                    rows.append({"name": name, "path": p, "size": "%.1f KB" % (st.st_size / 1024.0),
                                 "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                                 "mt": st.st_mtime})
        rows.sort(key=lambda r: -r["mt"])
        self.recent.set_rows(rows[:30], key="name")

    def open_folder(self):
        os.makedirs(CFG.export_dir, exist_ok=True)
        if not open_path(CFG.export_dir):
            alert(self, "Exports folder", tr("Your reports are saved in:\n%s" % CFG.export_dir))

    def open_file(self):
        row = self.need(self.recent, "a file")
        if row and not open_path(row["path"]):
            alert(self, "Open file", tr("The file is saved at:\n%s" % row["path"]))


# =============================================================================
# 7. APPLICATION
# =============================================================================
def navigation_for(role):
    if role == "admin":
        return [("overview", "⌂", "Overview", AdminOverviewPage),
                ("students", "◉", "Student Management", StudentsPage),
                ("instructors", "✦", "Instructor Management", InstructorsPage),
                ("courses", "▦", "Courses & Enrollment", CoursesPage),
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
                ("courses", "▦", "My Courses", CoursesPage),
                ("import", "⇩", "Import Examination", ImportPage),
                ("review", "☑", "Answer Key Review", ReviewPage),
                ("create", "✚", "Create Examination", ExamBuilderPage),
                ("exams", "▣", "My Examinations", ExamsPage),
                ("questions", "☰", "Question Bank", QuestionBankPage),
                ("submissions", "✉", "Student Submissions", SubmissionsPage),
                ("grading", "✎", "Manual Grading", ManualGradingPage),
                ("grades", "◆", "Grade Management", ResultsPage),
                ("reports", "⭳", "Reports", ReportsPage),
                ("profile", "●", "Profile", ProfilePage)]
    return [("overview", "⌂", "Overview", StudentOverviewPage),
            ("courses", "▦", "My Courses", StudentCoursesPage),
            ("available", "▶", "Available Examinations", AvailableExamsPage),
            ("myexams", "▤", "My Examinations", MyExamsPage),
            ("results", "✔", "My Results", MyResultsPage),
            ("leaderboard", "★", "Leaderboard", LeaderboardPage),
            ("profile", "●", "Profile", ProfilePage)]


class QMSApp(tk.Tk):
    """Desktop client. Local mode: database on this computer. Server mode: central QMS PRO server."""

    def __init__(self, demo=False, server_url=None, data_dir=None):
        super().__init__()
        self.withdraw()
        if data_dir:
            CFG.set_data_dir(data_dir)
        self.demo = demo
        self.client_cfg = self.load_client_cfg()
        if server_url:
            self.client_cfg.update(mode="remote", server_url=server_url)
        elif CFG.server_url and not self.client_cfg.get("mode"):
            self.client_cfg.update(mode="remote", server_url=CFG.server_url)
        if demo:
            self.client_cfg["mode"] = "local"
            CFG.set_data_dir(CFG.data_dir, "qms_demo.db")
        set_language(self.client_cfg.get("language", "en"), self.client_cfg.get("arabic_shaping", "auto"))
        self.title("%s - %s" % (APP_NAME, tr(APP_SUBTITLE)))
        Fonts.init(self)
        self.db = self.svc = self.user = self.screen = self.exam_window = None
        self.status = {}
        self.prefs = dict(USER_PREF_DEFAULTS)
        self.configure(bg=C["bg"])
        self.style = ttk.Style(self)
        self.setup_styles()
        self.toasts = ToastManager(self, self.prefs_getter)
        self.report_callback_exception = self._tk_error
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(seq, self._wheel, add="+")
        self.protocol("WM_DELETE_WINDOW", self.quit_app)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(1440, sw - 60), min(880, sh - 90)
        self.geometry("%dx%d+%d+%d" % (w, h, max(0, (sw - w) // 2), max(0, (sh - h) // 3)))
        self.minsize(min(1120, sw - 40), min(680, sh - 80))
        self.deiconify()
        self.switch(lambda: SplashScreen(self, self.boot_steps(), self.show_login), fade=False)

    # -------------------------------------------------------------- configuration
    @property
    def remote(self):
        return self.client_cfg.get("mode") == "remote"

    @property
    def server_url(self):
        return self.client_cfg.get("server_url", "")

    def load_client_cfg(self):
        try:
            with open(CFG.client_file, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {"mode": "", "language": "en", "server_url": ""}

    def save_client_cfg(self):
        try:
            os.makedirs(os.path.dirname(CFG.client_file), exist_ok=True)
            with open(CFG.client_file, "w", encoding="utf-8") as fh:
                json.dump(self.client_cfg, fh, indent=2)
        except OSError:
            log.exception("Could not save client settings")

    def prefs_getter(self):
        return self.prefs

    # -------------------------------------------------------------- startup
    def boot_steps(self):
        if self.remote:
            return [("Connecting to the QMS PRO server...", self._connect_remote),
                    ("Loading interface...", lambda: None)]
        return [("Preparing workspace...", lambda: os.makedirs(CFG.export_dir, exist_ok=True)),
                ("Connecting to the database...", self._connect),
                ("Applying schema and safe migrations...", lambda: self.db.migrate()),
                ("Creating default accounts and sample questions...", lambda: self.db.seed()),
                ("Starting services...", self._start_services),
                ("Finalising expired examination attempts...", lambda: self.svc.attempts.finalize_expired()),
                ("Loading interface...", lambda: None)]

    def _connect(self):
        if self.db is not None:
            self.db.close()
        self.db = Database()
        try:
            self.db.connect()
        except DatabaseError:
            log.exception("Database connection failed")
            raise QMSError("The database could not be opened. Check that the folder is writable.")

    def _start_services(self):
        self.svc = Services(self.db)
        if self.demo:
            from .seed import seed_demo
            seed_demo(self.svc)
        self.status = self.svc.system.status()

    def _connect_remote(self):
        from .rpc import RemoteServices
        self.svc = RemoteServices(self.server_url)
        self.svc.health()
        self.status = self.svc.system.status()

    def reconnect(self):
        self.user = None
        self.switch(lambda: SplashScreen(self, self.boot_steps(), self.show_login), fade=False)

    def set_language(self, lang):
        self.client_cfg["language"] = lang
        self.save_client_cfg()
        set_language(lang, self.prefs.get("arabic_shaping", self.client_cfg.get("arabic_shaping", "auto")))
        self.title("%s - %s" % (APP_NAME, tr(APP_SUBTITLE)))
        if self.user and self.svc:
            try:
                self.svc.settings.set_user(self.user, "language", lang)
            except QMSError:
                pass
            self.apply_preferences(rebuild=True)
        else:
            self.switch(lambda: LoginScreen(self), fade=False)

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
        try:  # the language chosen on the login screen becomes the account preference
            self.svc.settings.set_user(user, "language", self.client_cfg.get("language") or "en")
        except QMSError:
            pass
        self.apply_preferences(rebuild=False)
        self.switch(lambda: Shell(self, user, navigation_for(user["role"])))
        self.toast("Signed in as %s (%s)." % (user["full_name"], ROLE_LABELS[user["role"]]), "success",
                   "Login successful")
        if user["role"] == "student":
            self.svc.attempts.finalize_mine(user)
            if self.svc.attempts.running_for_student(user):
                self.after(900, lambda: self.toast("You have an examination in progress. Resume it from the "
                                                   "Overview page - the timer is still running.", "warning",
                                                   "Examination in progress"))

    def logout(self):
        if not confirm(self, "Sign out", "Sign out of QMS PRO?", ok="Sign Out"):
            return
        try:
            self.svc.auth.logout(self.user)
        except QMSError:
            pass
        self.user = None
        self.prefs = dict(USER_PREF_DEFAULTS)
        Motion.reduced = False
        apply_palette("Midnight Blue")
        self.setup_styles()
        self.show_login()

    def apply_preferences(self, rebuild=True):
        if not self.user:
            return
        self.prefs = self.svc.settings.user_prefs(self.user)
        Motion.reduced = self.prefs.get("reduced_motion") == "1"
        apply_palette(self.prefs.get("theme", "Midnight Blue"))
        lang = self.prefs.get("language") or "en"
        self.client_cfg.update(language=lang, arabic_shaping=self.prefs.get("arabic_shaping", "auto"))
        self.save_client_cfg()
        set_language(lang, self.prefs.get("arabic_shaping", "auto"))
        self.title("%s - %s" % (APP_NAME, tr(APP_SUBTITLE)))
        self.setup_styles()
        self.configure(bg=C["bg"])
        if rebuild and isinstance(self.screen, Shell):
            current = self.screen.current or "overview"
            self.switch(lambda: Shell(self, self.user, navigation_for(self.user["role"]), start=current), fade=False)

    def refresh_page(self):
        if isinstance(self.screen, Shell):
            self.screen.refresh()

    # -------------------------------------------------------------- examinations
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
        self.withdraw()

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
        except DatabaseError:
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
            try:
                self.svc.auth.logout(self.user)
            except QMSError:
                pass
        if self.db is not None:
            self.db.close()
        self.destroy()
