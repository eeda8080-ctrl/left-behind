# -*- coding: utf-8 -*-
"""Extract candidate user-facing strings from the source (AST) into tools/strings.json."""
import ast, re, json, sys
import os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
files = [os.path.join(ROOT, f) for f in ["qms/ui_kit.py", "qms/ui_app.py", "qms/services.py", "qms/importer.py", "qms/core.py", "qms/reports.py", "qms/db.py", "qms/msauth.py", "qms/rpc.py", "qms/server.py"]]
SKIP_CALLS = {"execute", "query", "one", "scalar", "insert", "strftime", "strptime", "compile", "match", "search", "sub", "findall", "split", "get", "pop", "bind", "after", "configure", "tag_configure", "option_add", "style", "map", "layout", "theme_use", "log", "info", "warning", "exception", "error", "join", "startswith", "endswith", "replace", "attributes", "itemconfigure", "create_text", "geometry", "state", "setdefault", "index", "count", "format", "encode", "decode", "rstrip", "lstrip", "strip", "getattr", "hasattr", "isinstance", "open", "makedirs", "path", "Fonts"}
strings = set()
for f in files:
    tree = ast.parse(open(f, encoding="utf-8").read())
    parents = {}
    for node in ast.walk(tree):
        for ch in ast.iter_child_nodes(node):
            parents[ch] = node
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            s = node.value
            p = parents.get(node)
            if isinstance(p, ast.Call) and isinstance(p.func, ast.Attribute) and p.func.attr in SKIP_CALLS and not f.endswith("services.py"):
                if p.func.attr not in ("get",): continue
            if isinstance(p, ast.Expr): continue  # docstrings
            if not re.search(r"[A-Za-z]{2}", s): continue
            if re.match(r"^[a-z_0-9.]+$", s): continue           # identifiers / keys
            if re.match(r"^[A-Z_]+$", s) and "_" in s: continue  # LOG ACTIONS
            if re.search(r"\b(SELECT|INSERT|UPDATE|DELETE|CREATE|PRAGMA|FROM|WHERE)\b", s): continue
            if s.startswith(("#", "<", "%Y", "*", "{", "QMS.", "qms", "http", "user.", "pbkdf2")): continue
            if re.match(r"^[\w\-]+\.(py|db|pdf|csv|txt|ttf|log|json|xlsx)$", s): continue
            if s in ("Helvetica", "DejaVu Sans", "Segoe UI"): continue
            strings.add(s)
json.dump(sorted(strings), open(os.path.join(ROOT, "tools", "strings.json"), "w"), ensure_ascii=False, indent=0)
print(len(strings))
