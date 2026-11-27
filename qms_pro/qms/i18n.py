# -*- coding: utf-8 -*-
"""Centralised localisation (English / Arabic) and Arabic text shaping.

* tr(text, lang) translates an English UI string. Keys are the English text; keys
  containing %s / %d / %.1f act as templates, so formatted messages such as
  "Opens on %s." are translated too (the values are kept).
* T(text) uses the current UI language.
* Tk on Windows and macOS shapes Arabic natively; Tk on Linux/X11 does not, so
  shape() reshapes + reorders Arabic for display there (arabic-reshaper + python-bidi).
  The behaviour can be forced in Preferences ("Arabic text rendering").
"""
import re
import sys

from .translations_ar import AR

ARABIC_CHARS = re.compile("[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")
PRESENTATION_FORMS = re.compile("[\uFB50-\uFDFF\uFE70-\uFEFF]")  # only in already-shaped text
_STATE = {"lang": "en", "shaping": "auto"}
_TEMPLATES = None
_CACHE = {}

try:
    import arabic_reshaper
    from bidi.algorithm import get_display
    HAVE_SHAPER = True
except ImportError:  # pragma: no cover
    HAVE_SHAPER = False


def has_arabic(text):
    return bool(text) and bool(ARABIC_CHARS.search(str(text)))


def _compile():
    global _TEMPLATES
    _TEMPLATES = []
    for key, value in AR.items():
        if "%" not in key:
            continue
        parts = re.split(r"(%(?:\.\d+)?[sdf])", key)
        pattern = "".join("(.+?)" if re.match(r"%(?:\.\d+)?[sdf]$", p) else re.escape(p) for p in parts)
        _TEMPLATES.append((re.compile("^" + pattern + "$", re.S), value, len(re.sub(r"%(?:\.\d+)?[sdf]", "", key))))
    # most specific first: "QUESTION %d OF %d" must win over "QUESTION %d"
    _TEMPLATES.sort(key=lambda t: -t[2])


def tr(text, lang=None):
    """Translate English UI text into `lang` (default: current language)."""
    lang = lang or _STATE["lang"]
    if lang != "ar" or text is None or not isinstance(text, str) or not text.strip():
        return text
    hit = AR.get(text)
    if hit is not None:
        return hit
    if text in _CACHE:
        return _CACHE[text]
    stripped = text.strip()
    if stripped != text and stripped in AR:
        result = text.replace(stripped, AR[stripped])
    else:
        result = text
        if any(ch.isascii() and ch.isalpha() for ch in text):
            if _TEMPLATES is None:
                _compile()
            for pattern, value, _size in _TEMPLATES:
                m = pattern.match(text)
                if m:
                    vals = [tr(g, lang) for g in m.groups()]
                    try:
                        result = re.sub(r"%(?:\.\d+)?[sdf]", lambda _m, it=iter(vals): next(it), value)
                    except StopIteration:
                        result = text
                    break
            else:
                if "\n" in text:  # translate multi-line messages line by line
                    result = "\n".join(tr(line, lang) for line in text.split("\n"))
                elif text.startswith("- ") and text[2:] in AR:
                    result = "- " + AR[text[2:]]
    if len(_CACHE) < 20000:
        _CACHE[text] = result
    return result


def set_language(lang, shaping="auto"):
    _STATE["lang"] = "ar" if lang == "ar" else "en"
    _STATE["shaping"] = shaping if shaping in ("auto", "on", "off") else "auto"
    _SHAPE_CACHE.clear()


def language():
    return _STATE["lang"]


def is_rtl():
    return _STATE["lang"] == "ar"


def shaping_active():
    mode = _STATE["shaping"]
    if mode == "on":
        return HAVE_SHAPER
    if mode == "off":
        return False
    # Tk on X11 (Linux/BSD) has no Arabic shaping; Windows and macOS shape natively.
    return HAVE_SHAPER and not sys.platform.startswith(("win", "darwin"))


_SHAPE_CACHE = {}


def shape(text):
    """Prepare text for display in Tk widgets (only changes strings that contain Arabic)."""
    if not text or not isinstance(text, str) or not shaping_active() or not has_arabic(text):
        return text
    if PRESENTATION_FORMS.search(text):     # already shaped - shaping twice would reverse it again
        return text
    hit = _SHAPE_CACHE.get(text)
    if hit is None:
        lines = text.split("\n")
        hit = "\n".join(get_display(arabic_reshaper.reshape(line)) if has_arabic(line) else line for line in lines)
        if len(_SHAPE_CACHE) < 20000:
            _SHAPE_CACHE[text] = hit
    return hit


def shape_for_pdf(text):
    """ReportLab never shapes Arabic, so PDFs always need reshaping + visual reordering."""
    if not HAVE_SHAPER or not has_arabic(text):
        return text
    return get_display(arabic_reshaper.reshape(text))


def T(text):
    """Translate + shape for display."""
    return shape(tr(text))


class Dir:
    """Layout direction helpers: values flip automatically in Arabic (RTL)."""

    @property
    def L(self):
        return "right" if is_rtl() else "left"

    @property
    def R(self):
        return "left" if is_rtl() else "right"

    @property
    def W(self):
        return "e" if is_rtl() else "w"

    @property
    def E(self):
        return "w" if is_rtl() else "e"

    @property
    def NW(self):
        return "ne" if is_rtl() else "nw"

    @property
    def JL(self):
        return "right" if is_rtl() else "left"


D = Dir()
