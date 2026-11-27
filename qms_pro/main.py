#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""QMS PRO - University Examination Management System (desktop client).

    python main.py                      local mode (database on this computer)
    python main.py --demo               demo environment (separate qms_demo.db with sample data)
    python main.py --server URL         connect to a central QMS PRO server (multi-device)
    python main.py --init-db            create / migrate the database and exit
"""
import argparse
import sys


def main():
    parser = argparse.ArgumentParser(description="QMS PRO - University Examination Management System")
    parser.add_argument("--demo", action="store_true", help="open the demo environment (sample data)")
    parser.add_argument("--server", metavar="URL", help="central server address, e.g. http://10.0.0.5:8000")
    parser.add_argument("--data-dir", metavar="PATH", help="folder for the database, exports and logs")
    parser.add_argument("--init-db", action="store_true", help="initialise / migrate the database and exit")
    args = parser.parse_args()
    if args.init_db:
        from qms.core import CFG
        from qms.db import Database
        if args.data_dir:
            CFG.set_data_dir(args.data_dir)
        if args.demo:
            CFG.set_data_dir(CFG.data_dir, "qms_demo.db")
        db = Database()
        db.connect()
        db.migrate()
        db.seed()
        if args.demo:
            from qms.services import Services
            from qms.seed import seed_demo
            seed_demo(Services(db))
        print("Database ready:", db.description, "(schema v%d)" % db.schema_version())
        db.close()
        return
    try:
        import tkinter
        assert tkinter.TkVersion
    except ImportError:
        print("Tkinter is not available. Windows/macOS: reinstall Python from python.org. "
              "Ubuntu/Debian: sudo apt install python3-tk")
        sys.exit(1)
    from qms.ui_app import QMSApp
    app = QMSApp(demo=args.demo, server_url=args.server, data_dir=args.data_dir)
    app.mainloop()


if __name__ == "__main__":
    main()
