# -*- coding: utf-8 -*-
"""Localisation: translation coverage of every visible UI literal, templates, RTL helpers, shaping."""
import ast
import os
import re

import pytest

from qms import i18n
from qms.translations_ar import AR

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI_CALLS = {"label": 1, "Button": 1, "Badge": 1, "Toggle": 1, "add_button": 0, "toast": 0, "section": 1,
            "empty_state": 1, "confirm": 1, "alert": 1, "prompt": 1, "Modal": 1, "show": 0, "entry": 1, "text": 1,
            "combo": 1, "toggle": 1, "StatCard": 1, "HeroBanner": 1, "QuestionDialog": -1}
SYMBOLS_ONLY = re.compile(r"^[\W\d_A-Z]{0,3}$|^[\s\W\d]*$")


def visible_literals():
    found = set()
    for name in ("ui_app.py", "ui_kit.py"):
        tree = ast.parse(open(os.path.join(ROOT, "qms", name), encoding="utf-8").read())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fname = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if fname not in UI_CALLS or UI_CALLS[fname] < 0:
                continue
            args = node.args[UI_CALLS[fname]:UI_CALLS[fname] + 2]
            for a in args:
                if isinstance(a, ast.Constant) and isinstance(a.value, str) and re.search("[A-Za-z]{2}", a.value):
                    found.add(a.value)
            if fname == "Table" or fname in ("Table",):
                pass
        for node in ast.walk(tree):     # table column headings: ("key", "Heading", width, ...)
            if isinstance(node, ast.Tuple) and len(node.elts) >= 3 and all(isinstance(e, ast.Constant)
                                                                           for e in node.elts[:3]):
                k, h, w = (e.value for e in node.elts[:3])
                if isinstance(k, str) and isinstance(h, str) and isinstance(w, int) and re.match(r"^[a-z_]+$", k):
                    found.add(h)
    return {s for s in found if not SYMBOLS_ONLY.match(s) and not s.startswith(("QMS PRO", "http"))
            and not re.match(r"^[a-z_]+$", s)}


def test_every_visible_ui_literal_is_translated():
    allowed = {"English", "Excel", "CSV", "PDF", "TXT", "Python / Tk", "OK", "e.g. CET111", "Dr.", "Prof.", "Mr.",
               "Ms.", "Assoc. Prof."}
    missing = sorted(s for s in visible_literals() if s not in allowed and i18n.tr(s, "ar") == s)
    assert not missing, "Untranslated UI strings:\n" + "\n".join(missing)


def test_templates_and_nested_values():
    assert i18n.tr("Opens on %s." % "27 Nov 2026", "ar") == "يُفتح في 27 Nov 2026."
    assert i18n.tr("%d question(s) detected" % 7, "ar") == "تم اكتشاف 7 سؤال"
    # nested: the role inside a notification template is translated too
    assert i18n.tr("Your %s account is ready." % "Student", "ar") == "حسابك بصفة الطالب جاهز."
    assert i18n.tr("Unknown text that is data", "ar") == "Unknown text that is data"
    assert i18n.tr("Overview", "en") == "Overview"


def test_rtl_helpers_and_shaping_idempotent():
    i18n.set_language("ar", "on")
    try:
        assert i18n.is_rtl() and i18n.D.L == "right" and i18n.D.W == "e"
        shaped = i18n.shape("مرحبا بكم")
        if i18n.HAVE_SHAPER:
            assert shaped != "مرحبا بكم" and i18n.shape(shaped) == shaped   # never shaped twice
    finally:
        i18n.set_language("en")
    assert i18n.D.L == "left" and i18n.shape("مرحبا") == "مرحبا" or i18n.shaping_active()


def test_status_and_type_labels_translated():
    from qms.core import STATUS_LABELS, GRADING_LABELS, TYPE_LABELS, FORM_MODES, ROLE_LABELS, CATEGORIES
    for group in (STATUS_LABELS, GRADING_LABELS, TYPE_LABELS, FORM_MODES, ROLE_LABELS):
        for v in group.values():
            assert v in AR, v
    for c in CATEGORIES:
        assert c in AR
