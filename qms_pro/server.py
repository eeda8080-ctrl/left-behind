#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run the central QMS PRO server (FastAPI + uvicorn).

    python server.py --host 0.0.0.0 --port 8000
Configure the database with QMS_DATABASE_URL (PostgreSQL) in .env; without it a
SQLite file (qms.db) in the data folder is used.
"""
import argparse


def main():
    parser = argparse.ArgumentParser(description="QMS PRO central server")
    parser.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to accept connections from other devices")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--demo", action="store_true", help="serve the demo environment (qms_demo.db)")
    args = parser.parse_args()
    try:
        import uvicorn
    except ImportError:
        raise SystemExit("Install the server requirements first: pip install -r requirements.txt")
    from qms.core import CFG
    from qms.db import Database
    from qms.server import create_app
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
    print("QMS PRO server - database:", db.description)
    uvicorn.run(create_app(db), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
