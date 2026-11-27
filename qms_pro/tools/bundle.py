# -*- coding: utf-8 -*-
"""Build the single-file edition: standalone/main.py (all of qms/ + entry point in one file).

    python tools/bundle.py

The package in qms/ stays the source of truth; this script concatenates the modules in
dependency order, removes the package-internal imports and refuses to build if two
modules define the same top-level name (that would silently change behaviour).
"""
import os
import re
import ast
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ORDER = ["core", "translations_ar", "i18n", "db", "msauth", "importer", "reports", "services", "rpc", "server",
         "seed", "ui_kit", "ui_app"]
OUT = os.path.join(ROOT, "standalone", "main.py")

HEADER = '''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
==============================================================================
 QMS PRO 2.0 - University Examination Management System (single-file edition)
 CET111 - generated from the qms/ package by tools/bundle.py - do not edit here
==============================================================================
 Desktop app (local database):        python main.py
 Demo environment (sample data):      python main.py --demo
 Desktop app connected to a server:   python main.py --server http://SERVER-IP:8000
 Central server (multi-device):       python main.py --serve --host 0.0.0.0 --port 8000
 Create / migrate the database only:  python main.py --init-db

 Python 3.9+ with Tkinter. The desktop app starts with the standard library only;
 optional features need: pip install pymupdf pdfplumber pypdf pytesseract Pillow
 arabic-reshaper python-bidi reportlab openpyxl fastapi uvicorn "psycopg[binary]"
 msal "PyJWT[crypto]"   (each feature explains what to install when it is used)

 Default accounts: Admin / Admin12345 and Student / Student12345.
 Demo accounts (--demo, password Demo12345): demo.admin, dr.ahmed, dr.sara,
 student.omar, student.layla.
 Data (qms.db, exports/, uploads/, backups/, qms.log) is created next to this file.
==============================================================================
"""
'''

ENTRY = '''

# =============================================================================
# ENTRY POINT
# =============================================================================
def _open_database(demo=False, data_dir=None):
    if data_dir:
        CFG.set_data_dir(data_dir)
    if demo:
        CFG.set_data_dir(CFG.data_dir, "qms_demo.db")
    db = Database()
    db.connect()
    db.migrate()
    db.seed()
    if demo:
        seed_demo(Services(db))
    return db


def main():
    import argparse
    parser = argparse.ArgumentParser(description="QMS PRO - University Examination Management System")
    parser.add_argument("--demo", action="store_true", help="demo environment with sample data (qms_demo.db)")
    parser.add_argument("--server", metavar="URL", help="connect the desktop app to a central server")
    parser.add_argument("--serve", action="store_true", help="run the central server instead of the desktop app")
    parser.add_argument("--host", default="127.0.0.1", help="server host (0.0.0.0 = accept other devices)")
    parser.add_argument("--port", type=int, default=8000, help="server port")
    parser.add_argument("--data-dir", metavar="PATH", help="folder for the database, exports and logs")
    parser.add_argument("--init-db", action="store_true", help="initialise / migrate the database and exit")
    args = parser.parse_args()
    if args.init_db:
        db = _open_database(args.demo, args.data_dir)
        print("Database ready:", db.description, "(schema v%d)" % db.schema_version())
        db.close()
        return
    if args.serve:
        try:
            import uvicorn
        except ImportError:
            raise SystemExit("The server needs: pip install fastapi uvicorn (and psycopg[binary] for PostgreSQL)")
        db = _open_database(args.demo, args.data_dir)
        print("QMS PRO server - database:", db.description)
        uvicorn.run(create_app(db), host=args.host, port=args.port, log_level="info")
        return
    app = QMSApp(demo=args.demo, server_url=args.server, data_dir=args.data_dir)
    app.mainloop()


if __name__ == "__main__":
    main()
'''


def strip_internal_imports(src):
    """Remove `from .x import ...` statements (single- or multi-line, at any indentation)."""
    out, skipping = [], False
    for line in src.split("\n"):
        if skipping:
            if ")" in line:
                skipping = False
            continue
        if re.match(r"^\s*from \.[\w]* import ", line):
            if "(" in line and ")" not in line:
                skipping = True
            continue
        out.append(line)
    return "\n".join(out)


def top_level_names(src):
    names = []
    for node in ast.parse(src).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                names += [e.id for e in (t.elts if isinstance(t, ast.Tuple) else [t]) if isinstance(e, ast.Name)]
    return names


def build():
    parts, owners = [HEADER], {}
    for name in ORDER:
        src = open(os.path.join(ROOT, "qms", name + ".py"), encoding="utf-8").read()
        src = re.sub(r"^# -\*- coding: utf-8 -\*-\n", "", src)
        if name == "core":   # the single file lives next to its data, not one folder up
            src = src.replace("BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))",
                              "BASE_DIR = os.path.dirname(os.path.abspath(__file__))")
        src = strip_internal_imports(src)
        for n in top_level_names(src):
            if n in owners and not n.startswith("_"):
                raise SystemExit("Name collision: %s defined in %s and %s" % (n, owners[n], name))
            owners[n] = name
        parts.append("\n# " + "=" * 77 + "\n# qms/%s.py\n# " % name + "=" * 77 + "\n" + src.strip("\n") + "\n")
    text = "\n".join(parts) + ENTRY
    ast.parse(text)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    print("Wrote %s (%d lines, %.0f KB)" % (OUT, text.count("\n") + 1, len(text.encode("utf-8")) / 1024.0))


if __name__ == "__main__":
    sys.exit(build())
