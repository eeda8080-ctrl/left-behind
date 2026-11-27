# -*- coding: utf-8 -*-
"""Tkinter UI toolkit: theme, animations, widgets, dialogs and toasts.

Every widget translates (English -> Arabic) and shapes its own text through
qms.i18n, and mirrors its layout when the interface language is Arabic (RTL).
"""
import math
import time
import random
import tkinter as tk
from tkinter import ttk
from tkinter import font as tkfont

from .core import APP_NAME, ValidationError, validate_password, generate_password
from .i18n import T, tr, D, is_rtl, shape



def TF(template, *args):
    """Format first, then translate + shape (shaping a template would scramble its %s markers)."""
    return T(template % args)


USER_PREF_DEFAULTS = {"toast_success": "1", "toast_info": "1", "toast_duration": "3.5"}
BASE_COLORS = {
    "bg": "#0B1120", "bg2": "#111C30", "card": "#17243A", "primary": "#3B82F6", "purple": "#8B5CF6",
    "cyan": "#22D3EE", "success": "#22C55E", "warning": "#F59E0B", "danger": "#EF4444", "text": "#F8FAFC",
    "muted": "#94A3B8", "border": "#293A55", "input": "#0E1729", "hover": "#1F3050",
}
PALETTES = {
    "Midnight Blue": {},
    "Royal Violet": {"primary": "#8B5CF6", "purple": "#EC4899", "cyan": "#A5B4FC"},
    "Aurora Teal": {"primary": "#0EA5E9", "purple": "#14B8A6", "cyan": "#5EEAD4"},
}
C = dict(BASE_COLORS)


def apply_palette(name):
    C.clear()
    C.update(BASE_COLORS)
    C.update(PALETTES.get(name, {}))


def _rgb(color):
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def blend(a, b, t):
    t = max(0.0, min(1.0, t))
    ra, rb = _rgb(a), _rgb(b)
    return "#%02x%02x%02x" % tuple(int(ra[i] + (rb[i] - ra[i]) * t) for i in range(3))


def lighten(color, t=0.15):
    return blend(color, "#FFFFFF", t)


def status_color(status):
    return {"draft": C["muted"], "scheduled": C["cyan"], "published": C["primary"], "active": C["success"],
            "closed": C["warning"], "archived": "#64748B"}.get(status, C["muted"])


def grade_color(grade):
    return {"A": C["success"], "B": C["cyan"], "C": C["warning"], "F": C["danger"]}.get(grade, C["muted"])


class Fonts:
    family = "Helvetica"
    mono = "Courier"
    _cache = {}

    @classmethod
    def init(cls, root):
        cls._cache = {}  # Font objects belong to one Tk interpreter
        families = set(tkfont.families(root))
        for name in ("Segoe UI", "Inter", "SF Pro Text", "Helvetica Neue", "Ubuntu", "Noto Sans", "DejaVu Sans",
                     "Arial", "Helvetica"):
            if name in families:
                cls.family = name
                break
        for name in ("Cascadia Mono", "Consolas", "JetBrains Mono", "DejaVu Sans Mono", "Courier New"):
            if name in families:
                cls.mono = name
                break

    @classmethod
    def measure(cls, font, text):
        key = tuple(font)
        if key not in cls._cache:
            cls._cache[key] = tkfont.Font(family=font[0], size=font[1], weight=font[2] if len(font) > 2 else "normal")
        return cls._cache[key].measure(text)


def F(size, weight="normal"):
    """Pixel-sized font tuple (negative size = pixels, keeps canvas layouts stable)."""
    return (Fonts.family, -size, weight)


def FM(size, weight="normal"):
    return (Fonts.mono, -size, weight)


def bg_of(widget):
    try:
        return widget.cget("bg")
    except tk.TclError:
        return C["bg"]


class Motion:
    """Animation helpers built on after() - never blocks the GUI thread."""
    reduced = False

    @staticmethod
    def ease_out(t):
        return 1 - (1 - t) ** 3

    @staticmethod
    def ease_in_out(t):
        return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2

    @staticmethod
    def ease_back(t):
        c1, c3 = 1.70158, 2.70158
        return 1 + c3 * (t - 1) ** 3 + c1 * (t - 1) ** 2

    @classmethod
    def animate(cls, widget, duration, step, done=None, ease=None, force=False):
        """Call step(progress) for progress 0..1 over `duration` ms. Returns a cancel function."""
        ease = ease or cls.ease_out
        state = {"job": None, "dead": False}

        def finish():
            try:
                step(1.0)
                if done:
                    done()
            except tk.TclError:
                pass

        if (cls.reduced and not force) or duration <= 0:
            finish()
            return lambda: None
        start = time.monotonic()

        def tick():
            state["job"] = None
            if state["dead"]:
                return
            try:
                if not widget.winfo_exists():
                    return
                t = min(1.0, (time.monotonic() - start) * 1000.0 / duration)
                step(ease(t))
                if t < 1.0:
                    state["job"] = widget.after(16, tick)
                elif done:
                    done()
            except tk.TclError:
                return

        def cancel():
            state["dead"] = True
            if state["job"]:
                try:
                    widget.after_cancel(state["job"])
                except tk.TclError:
                    pass

        tick()
        return cancel


class Loop:
    """A single repeating after() loop bound to a widget (cannot accumulate)."""

    def __init__(self, widget, interval, fn):
        self.widget, self.interval, self.fn = widget, interval, fn
        self.job = None
        self.running = False

    def start(self):
        if not self.running:
            self.running = True
            self._schedule()
        return self

    def _schedule(self):
        try:
            self.job = self.widget.after(self.interval, self._run)
        except tk.TclError:
            self.running = False

    def _run(self):
        self.job = None
        if not self.running:
            return
        try:
            if not self.widget.winfo_exists():
                self.running = False
                return
            keep = self.fn()
        except tk.TclError:
            self.running = False
            return
        if keep is False:
            self.running = False
        elif self.running:
            self._schedule()

    def stop(self):
        self.running = False
        if self.job:
            try:
                self.widget.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None


def round_rect(cv, x1, y1, x2, y2, r=12, **kw):
    r = max(0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r, x2, y2 - r, x2, y2 - r,
           x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r,
           x1, y1 + r, x1, y1]
    return cv.create_polygon(pts, smooth=True, **kw)


def label(master, text="", size=13, weight="normal", color=None, bg=None, **kw):
    if "justify" not in kw and ("\n" in str(text or "") or kw.get("wraplength")):
        kw.setdefault("justify", D.JL)
    return tk.Label(master, text=T(text), font=F(size, weight), fg=color or C["text"], bg=bg or bg_of(master), **kw)


class Button(tk.Canvas):
    """Rounded canvas button with animated hover glow and press effect."""

    def __init__(self, master, text, command=None, kind="primary", width=None, height=38, icon=None,
                 font=None, radius=10, padx=18):
        self.base_bg = bg_of(master)
        self.font = font or F(13, "bold")
        self.text = ("%s  %s" % (T(text), icon) if is_rtl() else "%s  %s" % (icon, T(text))) if icon else T(text)
        self.padx = padx
        w = width or Fonts.measure(self.font, self.text) + padx * 2 + 6
        super().__init__(master, width=w, height=height, bg=self.base_bg, highlightthickness=0, bd=0,
                         cursor="hand2", takefocus=1)
        self.command, self.kind, self.radius = command, kind, radius
        self.enabled = True
        self._hover = 0.0
        self._pressed = False
        self._focus = False
        self._cancel = None
        self.bind("<Enter>", lambda e: self._set_hover(1))
        self.bind("<Leave>", lambda e: (self._set_hover(0), self._release_visual()))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Return>", lambda e: self.invoke())
        self.bind("<space>", lambda e: self.invoke())
        self.bind("<FocusIn>", lambda e: self._set_focus(True))
        self.bind("<FocusOut>", lambda e: self._set_focus(False))
        self.bind("<Configure>", lambda e: self._draw())
        self._draw()

    def _palette(self):
        k = self.kind
        solid = {"primary": C["primary"], "success": C["success"], "danger": C["danger"], "warning": C["warning"],
                 "purple": C["purple"], "cyan": C["cyan"]}
        if k in solid:
            base = solid[k]
            fg = "#0B1120" if k in ("warning", "cyan") else "#FFFFFF"
            return base, lighten(base, 0.14), fg, base, lighten(base, 0.35), True
        if k == "ghost":
            return self.base_bg, C["hover"], C["muted"], self.base_bg, C["border"], False
        return C["card"], C["hover"], C["text"], C["border"], C["primary"], False  # secondary

    def _draw(self):
        self.delete("all")
        w = max(self.winfo_width(), int(self.cget("width")))
        h = max(self.winfo_height(), int(self.cget("height")))
        if self.winfo_width() > 1:
            w = self.winfo_width()
        base, hover, fg, border, hborder, solid = self._palette()
        fill = blend(base, hover, self._hover)
        outline = blend(border, hborder, self._hover)
        if self._focus:
            outline = C["cyan"]
        if not self.enabled:
            fill = blend(base, self.base_bg, 0.55)
            fg = blend(fg, self.base_bg, 0.55)
            outline = blend(border, self.base_bg, 0.5)
        off = 1 if self._pressed else 0
        if solid and self._hover > 0 and self.enabled:
            round_rect(self, 0, 0 + off, w, h + off, self.radius + 2,
                       fill=blend(self.base_bg, base, 0.28 * self._hover), outline="")
        round_rect(self, 2, 2 + off, w - 2, h - 2 + off, self.radius, fill=fill, outline=outline, width=1)
        self.create_text(w / 2, h / 2 + off, text=self.text, fill=fg, font=self.font)

    def _set_hover(self, target):
        if not self.enabled:
            return
        if self._cancel:
            self._cancel()
        start = self._hover

        def step(t):
            self._hover = start + (target - start) * t
            self._draw()
        self._cancel = Motion.animate(self, 150, step)

    def _set_focus(self, value):
        self._focus = value
        self._draw()

    def _press(self, _e):
        if self.enabled:
            self._pressed = True
            self._draw()

    def _release_visual(self):
        if self._pressed:
            self._pressed = False
            self._draw()

    def _release(self, e):
        was = self._pressed
        self._release_visual()
        if was and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            self.invoke()

    def invoke(self):
        if self.enabled and self.command:
            self.command()

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        self.configure(cursor="hand2" if enabled else "arrow")
        self._hover = 0.0
        self._draw()

    def set_text(self, text, icon=None):
        self.text = ("%s  %s" % (T(text), icon) if is_rtl() else "%s  %s" % (icon, T(text))) if icon else T(text)
        need = Fonts.measure(self.font, self.text) + self.padx * 2 + 6
        if need > int(self.cget("width")):
            self.configure(width=need)
        self._draw()

    def set_kind(self, kind):
        self.kind = kind
        self._draw()


class Card(tk.Frame):
    def __init__(self, master, pad=18, bg=None, border=True, **kw):
        super().__init__(master, bg=bg or C["card"], highlightthickness=1 if border else 0,
                         highlightbackground=C["border"], highlightcolor=C["border"], **kw)
        self.body = tk.Frame(self, bg=bg or C["card"])
        self.body.pack(fill="both", expand=True, padx=pad, pady=pad)


class Badge(tk.Label):
    def __init__(self, master, text, color, **kw):
        bg = bg_of(master)
        super().__init__(master, text=" %s " % T(text), font=F(11, "bold"), fg=color, bg=blend(bg, color, 0.18),
                         padx=6, pady=2, **kw)


class Field(tk.Frame):
    """Styled entry with focus glow."""

    def __init__(self, master, value="", show=None, width=28, font=None, on_change=None):
        super().__init__(master, bg=C["input"], highlightthickness=1, highlightbackground=C["border"])
        self.var = tk.StringVar(value=value)
        self.entry = tk.Entry(self, textvariable=self.var, show=show or "", bg=C["input"], fg=C["text"],
                              insertbackground=C["text"], relief="flat", font=font or F(13), width=width, bd=0,
                              highlightthickness=0, disabledbackground=C["bg2"], disabledforeground=C["muted"],
                              selectbackground=C["primary"], selectforeground="#FFFFFF", justify=D.JL)
        self.entry.pack(fill="x", padx=10, pady=8)
        self.entry.bind("<FocusIn>", lambda e: self.configure(highlightbackground=C["primary"]))
        self.entry.bind("<FocusOut>", lambda e: self.configure(highlightbackground=C["border"]))
        if on_change:
            self.var.trace_add("write", lambda *a: on_change())

    def get(self):
        return self.var.get()

    def set(self, value):
        self.var.set("" if value is None else str(value))

    def focus(self):
        self.entry.focus_set()

    def set_enabled(self, enabled):
        self.entry.configure(state="normal" if enabled else "disabled")


class TextArea(tk.Frame):
    def __init__(self, master, value="", height=4, width=40):
        super().__init__(master, bg=C["input"], highlightthickness=1, highlightbackground=C["border"])
        self.text = tk.Text(self, height=height, width=width, bg=C["input"], fg=C["text"], insertbackground=C["text"],
                            relief="flat", font=F(13), wrap="word", bd=0, padx=10, pady=8, undo=True,
                            highlightthickness=0,
                            selectbackground=C["primary"], selectforeground="#FFFFFF")
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("dir", justify=D.JL)
        self.text.bind("<KeyRelease>", lambda e: self.text.tag_add("dir", "1.0", "end"), add="+")
        self.text.bind("<FocusIn>", lambda e: self.configure(highlightbackground=C["primary"]))
        self.text.bind("<FocusOut>", lambda e: self.configure(highlightbackground=C["border"]))
        self.text.bind("<Tab>", self._focus_next)
        self.set(value)

    def _focus_next(self, event):
        event.widget.tk_focusNext().focus_set()
        return "break"

    def get(self):
        return self.text.get("1.0", "end").strip()

    def set(self, value):
        state = self.text.cget("state")
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", value or "", "dir")
        self.text.configure(state=state)

    def set_enabled(self, enabled):
        self.text.configure(state="normal" if enabled else "disabled",
                            fg=C["text"] if enabled else C["muted"])


class _MappedVar:
    """StringVar wrapper: the combobox shows translated labels, code reads original values."""

    def __init__(self, var, values, labels=None):
        self._var = var
        self.labels = labels or {}
        self.reset(values)

    def reset(self, values):
        self.fwd = {v: shape(tr(str(self.labels.get(v, v)))) for v in values}
        self.rev = {d: v for v, d in self.fwd.items()}

    def get(self):
        shown = self._var.get()
        return self.rev.get(shown, shown)

    def set(self, value):
        self._var.set(self.fwd.get(value, value))

    def trace_add(self, *a, **k):
        return self._var.trace_add(*a, **k)


def combo(master, values, value=None, width=22, readonly=True, command=None, labels=None):
    values = list(values)
    var = tk.StringVar()
    mapped = _MappedVar(var, values, labels)
    cb = ttk.Combobox(master, textvariable=var, values=[mapped.fwd[v] for v in values], width=width,
                      style="QMS.TCombobox", state="readonly" if readonly else "normal", font=F(13),
                      justify=D.JL)
    mapped.set(value if value is not None else (values[0] if values else ""))
    cb.var = mapped

    def set_values(new_values):
        new_values = list(new_values)
        mapped.reset(new_values)
        cb.configure(values=[mapped.fwd[v] for v in new_values])
    cb.set_values = set_values
    if command:
        cb.bind("<<ComboboxSelected>>", lambda e: command())
    return cb


class Toggle(tk.Canvas):
    """Animated on/off switch bound to a BooleanVar."""

    def __init__(self, master, text="", value=False, command=None):
        self.base_bg = bg_of(master)
        self.text = T(text) if text else ""
        width = 48 + (Fonts.measure(F(13), self.text) + 12 if text else 0)
        super().__init__(master, width=width, height=28, bg=self.base_bg, highlightthickness=0, bd=0,
                         cursor="hand2", takefocus=1)
        self.var = tk.BooleanVar(value=bool(value))
        self.command = command
        self.enabled = True
        self._pos = 1.0 if value else 0.0
        self._cancel = None
        self.bind("<Button-1>", lambda e: self.toggle())
        self.bind("<space>", lambda e: self.toggle())
        self._draw()

    def _draw(self):
        self.delete("all")
        on = blend(C["border"], C["primary"], self._pos)
        if not self.enabled:
            on = blend(on, self.base_bg, 0.5)
        w = int(self.cget("width"))
        x0 = w - 48 if is_rtl() else 0
        round_rect(self, x0 + 2, 4, x0 + 46, 24, 10, fill=on, outline="")
        x = x0 + (34 - 20 * self._pos if is_rtl() else 14 + 20 * self._pos)
        self.create_oval(x - 8, 6, x + 8, 22, fill="#FFFFFF" if self.enabled else C["muted"], outline="")
        if self.text:
            self.create_text(w - 56 if is_rtl() else 56, 14, text=self.text, anchor="e" if is_rtl() else "w",
                             font=F(13), fill=C["text"] if self.enabled else C["muted"])

    def toggle(self):
        if self.enabled:
            self.set(not self.var.get())
            if self.command:
                self.command()

    def get(self):
        return bool(self.var.get())

    def set(self, value):
        self.var.set(bool(value))
        if self._cancel:
            self._cancel()
        start, target = self._pos, 1.0 if value else 0.0

        def step(t):
            self._pos = start + (target - start) * t
            self._draw()
        self._cancel = Motion.animate(self, 180, step)

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()


class ScrollFrame(tk.Frame):
    """Vertically scrollable container; mouse wheel handled globally by the App."""

    def __init__(self, master, bg=None):
        bg = bg or bg_of(master)
        super().__init__(master, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview, style="QMS.Vertical.TScrollbar")
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.canvas.pack(side=D.L, fill="both", expand=True)
        self.vsb.pack(side=D.R, fill="y")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.canvas._qms_scroll = self
        self.inner._qms_scroll = self

    def scroll(self, units):
        first, last = self.canvas.yview()
        if first <= 0.0 and last >= 1.0:
            return
        self.canvas.yview_scroll(units, "units")

    def to_top(self):
        self.canvas.yview_moveto(0)


class Table(tk.Frame):
    """Styled ttk.Treeview with sorting, striping, tags and an empty state."""

    def __init__(self, master, columns, height=12, on_open=None, on_select=None, empty="No records found."):
        super().__init__(master, bg=C["card"], highlightthickness=1, highlightbackground=C["border"])
        self.columns = [tuple(c) + (None,) * (5 - len(c)) for c in columns]
        if is_rtl():
            self.columns = [(k, h, w, {"w": "e", "e": "w"}.get(a or "w", a), f) for k, h, w, a, f in self.columns[::-1]]
        self.on_open, self.on_select = on_open, on_select
        self.tree = ttk.Treeview(self, columns=[c[0] for c in self.columns], show="headings", height=height,
                                 style="QMS.Treeview", selectmode="browse")
        for key, heading, width, anchor, _fmt in self.columns:
            self.tree.heading(key, text=T(heading), anchor=anchor or "w", command=lambda k=key: self.sort(k))
            self.tree.column(key, width=width or 120, minwidth=50, anchor=anchor or "w",
                             stretch=True)
        vsb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview, style="QMS.Vertical.TScrollbar")
        hsb = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview, style="QMS.Horizontal.TScrollbar")
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.tree.tag_configure("odd", background=blend(C["card"], C["bg2"], 0.55))
        for name in ("success", "danger", "warning", "muted", "primary", "cyan", "purple"):
            self.tree.tag_configure(name, foreground=C.get(name, C["muted"]))
        self.tree.tag_configure("me", background=blend(C["card"], C["primary"], 0.25))
        self.empty = tk.Label(self, text=T(empty), font=F(13), fg=C["muted"], bg=C["card"])
        self.rows = {}
        self._sort_state = {}
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.on_select and self.on_select(self.selected()))
        self.tree.bind("<Double-1>", self._open)
        self.tree.bind("<Return>", self._open)

    def _open(self, _e=None):
        row = self.selected()
        if row is not None and self.on_open:
            self.on_open(row)

    def set_rows(self, rows, key="id", tags=None):
        keep = self.selected_key()
        self.tree.delete(*self.tree.get_children())
        self.rows = {}
        for i, row in enumerate(rows):
            iid = str(row.get(key, i)) if key else str(i)
            if iid in self.rows:
                iid = "%s_%d" % (iid, i)
            values = []
            for col, _h, _w, _a, fmt in self.columns:
                v = row.get(col)
                values.append(T(fmt(v, row)) if fmt else ("" if v is None else (shape(v) if isinstance(v, str) else v)))
            row_tags = ["odd"] if i % 2 else []
            if tags:
                extra = tags(row)
                if extra:
                    row_tags += list(extra) if isinstance(extra, (list, tuple)) else [extra]
            self.tree.insert("", "end", iid=iid, values=values, tags=row_tags)
            self.rows[iid] = row
        if rows:
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.5, anchor="center")
        if keep and keep in self.rows:
            self.tree.selection_set(keep)
            self.tree.see(keep)

    def selected_key(self):
        sel = self.tree.selection()
        return sel[0] if sel else None

    def selected(self):
        key = self.selected_key()
        return self.rows.get(key) if key else None

    def sort(self, col):
        desc = not self._sort_state.get(col, False)
        self._sort_state = {col: desc}
        items = list(self.rows.items())

        def keyf(item):
            v = item[1].get(col)
            if v is None:
                return (1, 0, "")
            if isinstance(v, (int, float)):
                return (0, v, "")
            return (0, 0, str(v).lower())
        items.sort(key=keyf, reverse=desc)
        for idx, (iid, _row) in enumerate(items):
            self.tree.move(iid, "", idx)
            tags = [t for t in self.tree.item(iid, "tags") if t != "odd"]
            if idx % 2:
                tags.append("odd")
            self.tree.item(iid, tags=tags)


class ProgressBar(tk.Canvas):
    def __init__(self, master, height=8, color=None, width=200):
        super().__init__(master, height=height, width=width, bg=bg_of(master), highlightthickness=0, bd=0)
        self.color = color or C["primary"]
        self.value = 0.0
        self._cancel = None
        self.bind("<Configure>", lambda e: self._draw())

    def _draw(self):
        self.delete("all")
        w, h = max(self.winfo_width(), 10), int(self.cget("height"))
        round_rect(self, 0, 0, w, h, h / 2, fill=C["border"], outline="")
        if self.value > 0.001:
            x = max(h, w * min(1.0, self.value))
            round_rect(self, 0, 0, x, h, h / 2, fill=self.color, outline="")

    def set(self, value, animate=True, color=None):
        if color:
            self.color = color
        if self._cancel:
            self._cancel()
        start, target = self.value, max(0.0, min(1.0, value))

        def step(t):
            self.value = start + (target - start) * t
            self._draw()
        self._cancel = Motion.animate(self, 500 if animate else 0, step)


class Spinner(tk.Canvas):
    def __init__(self, master, size=36, color=None):
        super().__init__(master, width=size, height=size, bg=bg_of(master), highlightthickness=0, bd=0)
        self.size, self.color, self.angle = size, color or C["cyan"], 0
        self.loop = Loop(self, 30, self._tick).start()
        self._tick()

    def _tick(self):
        self.delete("all")
        s = self.size
        self.create_oval(3, 3, s - 3, s - 3, outline=C["border"], width=3)
        self.create_arc(3, 3, s - 3, s - 3, start=self.angle, extent=100, style="arc", outline=self.color, width=3)
        self.angle = (self.angle - (0 if Motion.reduced else 12)) % 360


class ParticleField(tk.Canvas):
    """Animated network of drifting particles with soft ambient glows."""

    def __init__(self, master, count=42, bg=None, link=130):
        super().__init__(master, bg=bg or C["bg"], highlightthickness=0, bd=0)
        self.count, self.link = count, link
        self.parts = []
        self.rng = random.Random()
        self.loop = Loop(self, 40, self._tick)
        self.bind("<Configure>", self._on_resize)

    def _on_resize(self, _e=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20 or h < 20:
            return
        self.delete("glow")
        for i, (fx, fy, r, col) in enumerate(((0.18, 0.25, 260, C["primary"]), (0.82, 0.78, 300, C["purple"]),
                                              (0.7, 0.15, 180, C["cyan"]))):
            for k in range(8, 0, -1):
                rr = r * k / 8.0
                self.create_oval(w * fx - rr, h * fy - rr, w * fx + rr, h * fy + rr,
                                 fill=blend(bg_of(self), col, 0.035 * (9 - k) / 1.6), outline="", tags="glow")
        self.tag_lower("glow")
        if not self.parts:
            colors = (C["primary"], C["cyan"], C["purple"], C["muted"])
            for _ in range(self.count):
                x, y = self.rng.uniform(0, w), self.rng.uniform(0, h)
                vx, vy = self.rng.uniform(-0.6, 0.6), self.rng.uniform(-0.6, 0.6)
                r = self.rng.uniform(1.2, 2.8)
                col = blend(bg_of(self), self.rng.choice(colors), 0.75)
                item = self.create_oval(x - r, y - r, x + r, y + r, fill=col, outline="", tags="particle")
                self.parts.append([x, y, vx, vy, r, item])
        self._tick(force=True)
        if not Motion.reduced:
            self.loop.start()

    def _tick(self, force=False):
        w, h = self.winfo_width(), self.winfo_height()
        self.delete("link")
        if Motion.reduced and not force:
            return False
        for p in self.parts:
            if not Motion.reduced:
                p[0] += p[2]
                p[1] += p[3]
                if p[0] < 0 or p[0] > w:
                    p[2] = -p[2]
                if p[1] < 0 or p[1] > h:
                    p[3] = -p[3]
            self.coords(p[5], p[0] - p[4], p[1] - p[4], p[0] + p[4], p[1] + p[4])
        link2 = self.link * self.link
        base = bg_of(self)
        for i in range(len(self.parts)):
            a = self.parts[i]
            for j in range(i + 1, len(self.parts)):
                b = self.parts[j]
                dx, dy = a[0] - b[0], a[1] - b[1]
                d2 = dx * dx + dy * dy
                if d2 < link2:
                    t = 1 - d2 / link2
                    self.create_line(a[0], a[1], b[0], b[1], fill=blend(base, C["primary"], 0.35 * t), tags="link")
        self.tag_lower("link")
        self.tag_lower("glow")
        return True

    def stop(self):
        self.loop.stop()


class StatCard(tk.Canvas):
    """Dashboard card with animated counter, entrance slide and hover glow."""

    def __init__(self, master, title, value, icon="*", accent=None, suffix="", decimals=0, delay=0, sub=""):
        super().__init__(master, height=118, width=220, bg=bg_of(master), highlightthickness=0, bd=0)
        self.title, self.icon, self.suffix, self.decimals, self.sub = T(title), icon, suffix, decimals, T(sub)
        self.accent = accent or C["primary"]
        self.target = float(value or 0)
        self.shown = 0.0
        self.offset = 14.0
        self.hover = 0.0
        self._cancel_hover = None
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", lambda e: self._hover_to(1))
        self.bind("<Leave>", lambda e: self._hover_to(0))
        self.after(delay, self._intro)

    def _intro(self):
        def step(t):
            self.shown = self.target * t
            self.offset = 14 * (1 - t)
            self._draw()
        Motion.animate(self, 900, step)

    def _hover_to(self, target):
        if self._cancel_hover:
            self._cancel_hover()
        start = self.hover

        def step(t):
            self.hover = start + (target - start) * t
            self._draw()
        self._cancel_hover = Motion.animate(self, 160, step)

    def set_value(self, value):
        start, self.target = self.shown, float(value or 0)

        def step(t):
            self.shown = start + (self.target - start) * t
            self._draw()
        Motion.animate(self, 700, step)

    def _draw(self):
        self.delete("all")
        w, h = max(self.winfo_width(), 120), int(self.cget("height"))
        rtl = is_rtl()
        o = self.offset - 2 * self.hover
        fill = blend(C["card"], self.accent, 0.04 + 0.04 * self.hover)
        round_rect(self, 2, 2 + o, w - 2, h - 4 + o, 16, fill=fill,
                   outline=blend(C["border"], self.accent, 0.25 + 0.6 * self.hover), width=1)
        frac = self.shown / self.target if self.target else 1
        bar = (w - 36) * frac
        x1, x2 = (w - 18 - bar, w - 18) if rtl else (18, 18 + bar)
        round_rect(self, x1, h - 14 + o, x2, h - 11 + o, 2, fill=blend(C["card"], self.accent, 0.8), outline="")
        cx, cy = (40 if rtl else w - 40), 38 + o
        self.create_oval(cx - 20, cy - 20, cx + 20, cy + 20, fill=blend(C["card"], self.accent, 0.2), outline="")
        self.create_text(cx, cy, text=self.icon, fill=self.accent, font=F(17, "bold"))
        tx, an = (w - 18, "e") if rtl else (18, "w")
        self.create_text(tx, 26 + o, text=self.title.upper(), anchor=an, fill=C["muted"], font=F(11, "bold"))
        if self.decimals:
            txt = ("%." + str(self.decimals) + "f") % self.shown
        else:
            txt = "{:,}".format(int(round(self.shown)))
        self.create_text(tx, 60 + o, text=txt + self.suffix, anchor=an, fill=C["text"], font=F(28, "bold"))
        if self.sub:
            self.create_text(tx, 88 + o, text=shape(self.sub), anchor=an, fill=C["muted"], font=F(11))


class BarChart(tk.Canvas):
    """Animated grade-distribution bar chart."""

    def __init__(self, master, data, colors=None, height=220):
        super().__init__(master, height=height, bg=bg_of(master), highlightthickness=0, bd=0)
        self.data = list(data.items())
        self.colors = colors or {}
        self.progress = 0.0
        self.bind("<Configure>", lambda e: self._draw())
        self.after(150, lambda: Motion.animate(self, 900, self._step, ease=Motion.ease_back))

    def _step(self, t):
        self.progress = t
        self._draw()

    def _draw(self):
        self.delete("all")
        w, h = max(self.winfo_width(), 200), int(self.cget("height"))
        top, bottom = 20, h - 34
        total = sum(v for _k, v in self.data) or 1
        peak = max([v for _k, v in self.data] + [1])
        n = len(self.data)
        slot = (w - 20) / float(n)
        bw = min(70, slot * 0.5)
        for i in range(5):
            y = bottom - (bottom - top) * i / 4.0
            self.create_line(10, y, w - 10, y, fill=blend(bg_of(self), C["border"], 0.6), dash=(2, 4))
        for i, (key, val) in enumerate(self.data):
            cx = 10 + slot * (i + 0.5)
            bh = (bottom - top) * (val / float(peak)) * max(0.0, self.progress)
            col = self.colors.get(key, C["primary"])
            if bh > 1:
                round_rect(self, cx - bw / 2, bottom - bh, cx + bw / 2, bottom, 8, fill=col, outline="")
            self.create_text(cx, bottom - bh - 10, text="%d" % val, fill=C["text"], font=F(12, "bold"))
            self.create_text(cx, bottom + 14, text=T("Grade %s" % key), fill=C["muted"], font=F(11, "bold"))
            self.create_text(cx, bottom + 28, text="%d%%" % round(100.0 * val / total), fill=C["muted"], font=F(10))


class Ring(tk.Canvas):
    """Circular progress ring (exam timer, result gauge)."""

    def __init__(self, master, size=120, thickness=10, bg=None):
        super().__init__(master, width=size, height=size, bg=bg or bg_of(master), highlightthickness=0, bd=0)
        self.size, self.thick = size, thickness

    def draw(self, fraction, text, sub="", color=None, text_size=None, glow=0.0):
        self.delete("all")
        s, t = self.size, self.thick
        color = color or C["primary"]
        pad = t / 2 + 3
        if glow > 0:
            self.create_oval(pad - 3, pad - 3, s - pad + 3, s - pad + 3, outline=blend(bg_of(self), color, glow * 0.5),
                             width=t + 6)
        self.create_oval(pad, pad, s - pad, s - pad, outline=C["border"], width=t)
        extent = -359.99 * max(0.0, min(1.0, fraction))
        if abs(extent) > 0.5:
            self.create_arc(pad, pad, s - pad, s - pad, start=90, extent=extent, style="arc", outline=color, width=t)
        self.create_text(s / 2, s / 2 - (8 if sub else 0), text=text, fill=C["text"],
                         font=F(text_size or int(s / 5), "bold"))
        if sub:
            self.create_text(s / 2, s / 2 + s / 6, text=sub, fill=C["muted"], font=F(max(9, int(s / 12))))


class Confetti:
    """Short celebratory particle burst drawn on an existing canvas."""

    def __init__(self, canvas, count=70):
        self.cv = canvas
        if Motion.reduced:
            return
        w = max(canvas.winfo_width(), int(canvas.cget("width")))
        rng = random.Random()
        colors = (C["primary"], C["cyan"], C["purple"], C["success"], C["warning"], "#F472B6")
        self.bits = []
        for _ in range(count):
            x, y = rng.uniform(0, w), rng.uniform(-120, -5)
            size = rng.uniform(3, 7)
            item = canvas.create_rectangle(x, y, x + size, y + size * 0.6, fill=rng.choice(colors), outline="",
                                           tags="confetti")
            self.bits.append([item, rng.uniform(-1.2, 1.2), rng.uniform(2.0, 4.5)])
        self.frames = 0
        Loop(canvas, 30, self._tick).start()

    def _tick(self):
        self.frames += 1
        for item, vx, vy in self.bits:
            self.cv.move(item, vx, vy)
        if self.frames > 90:
            self.cv.delete("confetti")
            return False
        return True


class ToastManager:
    """Stacked, animated toast notifications for one window."""
    COLORS = {"success": "success", "error": "danger", "warning": "warning", "info": "primary"}
    ICONS = {"success": "✔", "error": "✖", "warning": "⚠", "info": "i"}

    def __init__(self, window, prefs=None):
        self.window = window
        self.prefs = prefs or (lambda: USER_PREF_DEFAULTS)
        self.items = []

    def show(self, message, kind="info", title=None):
        prefs = self.prefs()
        if kind == "success" and prefs.get("toast_success") == "0":
            return
        if kind == "info" and prefs.get("toast_info") == "0":
            return
        try:
            duration = max(1.5, min(10.0, float(prefs.get("toast_duration", 3.5))))
        except (TypeError, ValueError):
            duration = 3.5
        accent = C[self.COLORS.get(kind, "primary")]
        title = T(title or {"success": "Success", "error": "Error", "warning": "Warning", "info": "Information"}[kind])
        message = T(message)
        frame = tk.Frame(self.window, bg=C["card"], highlightthickness=1, highlightbackground=accent)
        tk.Frame(frame, bg=accent, width=4).pack(side=D.L, fill="y")
        icon = tk.Canvas(frame, width=34, height=34, bg=C["card"], highlightthickness=0)
        icon.create_oval(3, 3, 31, 31, fill=blend(C["card"], accent, 0.25), outline="")
        icon.create_text(17, 17, text=self.ICONS.get(kind, "i"), fill=accent, font=F(14, "bold"))
        icon.pack(side=D.L, padx=(10, 6), pady=10, anchor="n")
        body = tk.Frame(frame, bg=C["card"])
        body.pack(side=D.L, fill="both", expand=True, padx=(0, 14), pady=8)
        tk.Label(body, text=title, font=F(13, "bold"), fg=C["text"], bg=C["card"], anchor=D.W).pack(fill="x")
        tk.Label(body, text=message, font=F(12), fg=C["muted"], bg=C["card"], anchor=D.W, justify=D.JL,
                 wraplength=300).pack(fill="x")
        bar = tk.Canvas(body, height=3, width=300, bg=C["card"], highlightthickness=0)
        bar.pack(fill="x", pady=(6, 0))
        entry = {"frame": frame, "x": 380.0, "dead": False}
        self.items.append(entry)
        for w in (frame, body, icon):
            w.bind("<Button-1>", lambda e, en=entry: self._dismiss(en))
        frame.update_idletasks()
        self._layout()

        def slide(t):
            entry["x"] = 380 * (1 - t)
            self._layout()
        Motion.animate(frame, 320, slide)
        start = time.monotonic()

        def countdown():
            if entry["dead"]:
                return False
            left = 1 - (time.monotonic() - start) / duration
            bar.delete("all")
            bar.create_rectangle(0, 0, 300 * max(0, left), 3, fill=accent, outline="")
            if left <= 0:
                self._dismiss(entry)
                return False
            return True
        Loop(frame, 50, countdown).start()

    def _layout(self):
        y = 20
        for entry in reversed(self.items):
            fr = entry["frame"]
            try:
                fr.place(relx=1.0, rely=1.0, x=-20 + entry["x"], y=-y, anchor="se")
                fr.lift()
                y += fr.winfo_reqheight() + 10
            except tk.TclError:
                pass

    def _dismiss(self, entry):
        if entry["dead"]:
            return
        entry["dead"] = True

        def step(t):
            entry["x"] = 380 * t
            self._layout()

        def done():
            try:
                entry["frame"].destroy()
            except tk.TclError:
                pass
            if entry in self.items:
                self.items.remove(entry)
            self._layout()
        Motion.animate(entry["frame"], 260, step, done=done)


class Modal(tk.Toplevel):
    """Themed modal dialog with entrance animation and nested-grab handling."""

    def __init__(self, parent, title, width=520, height=None, subtitle=""):
        self.owner = parent.winfo_toplevel()
        super().__init__(self.owner)
        self.withdraw()
        self.title("%s - %s" % (tr(title), APP_NAME))
        self.configure(bg=C["bg2"])
        self.transient(self.owner)
        self.req_w, self.req_h = width, height
        self.result = None
        self._prev_grab = None
        self.toasts = ToastManager(self, getattr(self.owner, "prefs_getter", None))
        head = tk.Frame(self, bg=C["bg2"])
        head.pack(fill="x", padx=24, pady=(20, 4))
        tk.Label(head, text=T(title), font=F(19, "bold"), fg=C["text"], bg=C["bg2"], anchor=D.W).pack(fill="x")
        if subtitle:
            tk.Label(head, text=T(subtitle), font=F(12), fg=C["muted"], bg=C["bg2"], anchor=D.W, justify=D.JL,
                     wraplength=width - 60).pack(fill="x", pady=(2, 0))
        line = tk.Canvas(self, height=2, bg=C["bg2"], highlightthickness=0)
        line.pack(fill="x", padx=24, pady=(8, 0))
        line.bind("<Configure>", lambda e: (line.delete("all"), line.create_rectangle(
            0, 0, e.width * 0.25, 2, fill=C["primary"], outline=""), line.create_rectangle(
            e.width * 0.25, 0, e.width * 0.4, 2, fill=C["purple"], outline="")))
        self.footer = tk.Frame(self, bg=C["bg2"])
        self.footer.pack(side="bottom", fill="x", padx=24, pady=(10, 20))
        self.body = tk.Frame(self, bg=C["bg2"])
        self.body.pack(fill="both", expand=True, padx=24, pady=(14, 0))
        self.bind("<Escape>", lambda e: self.close())
        self.protocol("WM_DELETE_WINDOW", self.close)

    def add_button(self, text, command, kind="secondary", side=D.R):
        btn = Button(self.footer, text, command, kind=kind)
        btn.pack(side=side, padx=(8, 0) if side == "right" else (0, 8))
        return btn

    def show(self, wait=True):
        self.update_idletasks()
        w = max(self.req_w, self.winfo_reqwidth())
        h = self.req_h or self.winfo_reqheight()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(w, sw - 40), min(h, sh - 80)
        try:
            ox, oy = self.owner.winfo_rootx(), self.owner.winfo_rooty()
            ow, oh = self.owner.winfo_width(), self.owner.winfo_height()
            if not self.owner.winfo_viewable():
                raise tk.TclError
        except tk.TclError:
            ox, oy, ow, oh = 0, 0, sw, sh
        x = max(10, ox + (ow - w) // 2)
        y = max(10, oy + (oh - h) // 2)
        self.geometry("%dx%d+%d+%d" % (w, h, x, y))
        self.minsize(min(w, 360), min(h, 200))
        try:
            self.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.deiconify()
        self.lift()

        def fade(t):
            try:
                self.attributes("-alpha", t)
            except tk.TclError:
                pass
        Motion.animate(self, 180, fade)
        try:
            self._prev_grab = self.grab_current()
            self.grab_set()
        except tk.TclError:
            pass
        self.focus_force()
        if wait:
            self.wait_window()
        return self.result

    def close(self, result=None):
        if result is not None:
            self.result = result
        try:
            self.grab_release()
        except tk.TclError:
            pass
        prev = self._prev_grab
        self.destroy()
        if prev is not None:
            try:
                if prev.winfo_exists():
                    prev.grab_set()
            except (tk.TclError, KeyError):
                pass


class AlertIcon(tk.Canvas):
    """Icon for dialogs; warnings pulse and danger icons shake (warning animation)."""

    def __init__(self, master, kind="info"):
        super().__init__(master, width=64, height=64, bg=bg_of(master), highlightthickness=0, bd=0)
        self.kind = kind
        self.color = C[{"danger": "danger", "warning": "warning", "success": "success"}.get(kind, "primary")]
        self.symbol = {"danger": "!", "warning": "!", "success": "✔", "question": "?"}.get(kind, "i")
        self.phase, self.dx = 0.0, 0
        self._draw()
        if kind == "warning":
            Loop(self, 40, self._pulse).start()
        elif kind == "danger" and not Motion.reduced:
            self._shake([6, -6, 5, -5, 3, -3, 0])

    def _draw(self, glow=0.0):
        self.delete("all")
        d = self.dx
        if glow:
            self.create_oval(2 + d, 2, 62 + d, 62, fill=blend(bg_of(self), self.color, 0.15 * glow), outline="")
        self.create_oval(8 + d, 8, 56 + d, 56, fill=blend(bg_of(self), self.color, 0.25), outline=self.color, width=2)
        self.create_text(32 + d, 32, text=self.symbol, fill=self.color, font=F(24, "bold"))

    def _pulse(self):
        if Motion.reduced:
            return False
        self.phase += 0.12
        self._draw(glow=(math.sin(self.phase) + 1) / 2)
        return True

    def _shake(self, seq):
        if not seq:
            return
        self.dx = seq[0]
        self._draw()
        self.after(45, lambda: self._shake(seq[1:]))


def _message_dialog(parent, title, message, kind, buttons):
    dlg = Modal(parent, title, width=460)
    row = tk.Frame(dlg.body, bg=C["bg2"])
    row.pack(fill="both", expand=True)
    AlertIcon(row, kind).pack(side=D.L, anchor="n", padx=(0, 16))
    tk.Label(row, text=T(message), font=F(13), fg=C["text"], bg=C["bg2"], justify=D.JL, anchor=D.W,
             wraplength=340).pack(side=D.L, fill="both", expand=True)
    first = None
    for text, value, bkind in buttons:
        b = dlg.add_button(text, lambda v=value: dlg.close(v), bkind)
        first = first or b
    dlg.bind("<Return>", lambda e: dlg.close(buttons[0][1]))
    return dlg.show()


def confirm(parent, title, message, ok="Confirm", kind="primary", icon="question"):
    return bool(_message_dialog(parent, title, message, icon if kind == "primary" else kind,
                                [(ok, True, kind), ("Cancel", False, "secondary")]))


def alert(parent, title, message, kind="info"):
    _message_dialog(parent, title, message, kind, [("OK", True, "primary")])


def prompt(parent, title, label_text, initial="", subtitle="", multiline=False, ok="Save"):
    dlg = Modal(parent, title, width=480, subtitle=subtitle)
    tk.Label(dlg.body, text=T(label_text), font=F(12, "bold"), fg=C["muted"], bg=C["bg2"], anchor=D.W).pack(fill="x")
    widget = TextArea(dlg.body, initial, height=4) if multiline else Field(dlg.body, initial)
    widget.pack(fill="x", pady=(6, 0))

    def ok_cmd():
        dlg.close(widget.get())
    dlg.add_button(ok, ok_cmd, "primary")
    dlg.add_button("Cancel", dlg.close, "secondary")
    if not multiline:
        widget.entry.bind("<Return>", lambda e: ok_cmd())
    dlg.after(60, lambda: widget.focus() if not multiline else widget.text.focus_set())
    return dlg.show()


def prompt_new_password(parent, title, subtitle=""):
    """Ask for a new password twice (with a secure generator). Returns the password or None."""
    dlg = Modal(parent, title, width=480, subtitle=subtitle)
    fields = {}
    for key, text in (("p1", "New password"), ("p2", "Confirm password")):
        tk.Label(dlg.body, text=T(text), font=F(12, "bold"), fg=C["muted"], bg=C["bg2"], anchor=D.W).pack(fill="x",
                                                                                                    pady=(6, 0))
        fields[key] = Field(dlg.body, show="•")
        fields[key].pack(fill="x", pady=(4, 0))
    info = tk.Label(dlg.body, text=T("At least 8 characters with letters and numbers."), font=F(11), fg=C["muted"],
                    bg=C["bg2"], anchor=D.W)
    info.pack(fill="x", pady=(8, 0))
    err = tk.Label(dlg.body, text="", font=F(12), fg=C["danger"], bg=C["bg2"], anchor=D.W, justify=D.JL)
    err.pack(fill="x")

    def generate():
        pw = generate_password()
        for f in fields.values():
            f.set(pw)
            f.entry.configure(show="")
        info.configure(text=T("Generated password: %s  (share it securely with the user)" % pw), fg=C["cyan"])

    def ok_cmd():
        a, b = fields["p1"].get(), fields["p2"].get()
        if a != b:
            err.configure(text=T("The passwords do not match."))
            return
        try:
            validate_password(a)
        except ValidationError as e:
            err.configure(text=T(str(e)))
            return
        dlg.close(a)
    dlg.add_button("Save Password", ok_cmd, "primary")
    dlg.add_button("Cancel", dlg.close, "secondary")
    dlg.add_button("Generate Secure Password", generate, "ghost", side=D.L)
    return dlg.show()


class Form(tk.Frame):
    """Grid form builder: label above each field, optional multi-column layout."""

    def __init__(self, master, columns=2, bg=None):
        super().__init__(master, bg=bg or bg_of(master))
        self.cols = columns
        self.fields = {}
        self._r = self._c = 0
        for i in range(columns):
            self.grid_columnconfigure(i, weight=1, uniform="form")

    def _cell(self, key, text, widget_factory, span=1, hint=None):
        if self._c + span > self.cols:
            self._r, self._c = self._r + 1, 0
        cell = tk.Frame(self, bg=bg_of(self))
        col = (self.cols - self._c - span) if is_rtl() else self._c
        cell.grid(row=self._r, column=col, columnspan=span, sticky="nsew", padx=(0 if self._c == 0 else 8, 0),
                  pady=6)
        if text:
            tk.Label(cell, text=T(text), font=F(12, "bold"), fg=C["muted"], bg=bg_of(self), anchor=D.W).pack(fill="x")
        widget = widget_factory(cell)
        widget.pack(fill="x", pady=(4, 0), anchor=D.W)
        if hint:
            tk.Label(cell, text=T(hint), font=F(11), fg=blend(C["muted"], bg_of(self), 0.3), bg=bg_of(self),
                     anchor=D.W, justify=D.JL).pack(fill="x", pady=(2, 0))
        self._c += span
        if self._c >= self.cols:
            self._r, self._c = self._r + 1, 0
        return widget

    def entry(self, key, text, value="", show=None, span=1, hint=None):
        w = self._cell(key, text, lambda p: Field(p, value, show=show), span, hint)
        self.fields[key] = ("entry", w)
        return w

    def text(self, key, text, value="", height=4, span=None, hint=None):
        w = self._cell(key, text, lambda p: TextArea(p, value, height=height), span or self.cols, hint)
        self.fields[key] = ("text", w)
        return w

    def combo(self, key, text, values, value=None, span=1, readonly=True, hint=None, labels=None, command=None):
        w = self._cell(key, text, lambda p: combo(p, values, value, readonly=readonly, labels=labels,
                                                    command=command), span, hint)
        self.fields[key] = ("combo", w)
        return w

    def toggle(self, key, text, value=False, span=1, hint=None, command=None):
        w = self._cell(key, "", lambda p: Toggle(p, text, value, command=command), span, hint)
        self.fields[key] = ("toggle", w)
        return w

    def newline(self):
        if self._c:
            self._r, self._c = self._r + 1, 0

    def values(self):
        out = {}
        for key, (kind, w) in self.fields.items():
            if kind == "toggle":
                out[key] = w.get()
            elif kind == "combo":
                out[key] = w.var.get().strip()
            else:
                out[key] = w.get().strip() if kind == "entry" else w.get()
        return out

    def set(self, key, value):
        kind, w = self.fields[key]
        if kind == "combo":
            w.var.set(value)
        else:
            w.set(value)

    def get(self, key):
        return self.values()[key]

    def widget(self, key):
        return self.fields[key][1]

    def set_enabled(self, key, enabled):
        kind, w = self.fields[key]
        if kind == "combo":
            w.configure(state="readonly" if enabled else "disabled")
        else:
            w.set_enabled(enabled)

    def focus(self, key):
        kind, w = self.fields[key]
        if kind == "entry":
            w.focus()
