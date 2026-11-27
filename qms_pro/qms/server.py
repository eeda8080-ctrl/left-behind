# -*- coding: utf-8 -*-
"""Central QMS PRO REST server (FastAPI).

All university users connect their QMS PRO desktop clients to this server, so they
share one central database (PostgreSQL recommended, SQLite possible for a small pilot).
Authentication, role checks, course isolation, exam timing and grading all run here.

Run:  python server.py --host 0.0.0.0 --port 8000
"""
import os
import time
import hashlib
import secrets
import threading
from collections import defaultdict, deque

from .core import CFG, QMSError, PermissionDenied, ValidationError, log, now_dt, now_str, to_str, parse_ts, timedelta
from .db import Database
from .services import Services
from .rpc import RPC_METHODS, encode, decode

try:
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse
except ImportError:  # pragma: no cover
    FastAPI = None


class SessionStore:
    """Opaque bearer tokens; only their SHA-256 hash is stored in the database."""

    def __init__(self, db, svc):
        self.db, self.svc = db, svc

    @staticmethod
    def _hash(token):
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create(self, user, method, client=""):
        token = secrets.token_urlsafe(32)
        self.db.insert("INSERT INTO sessions (token_hash, user_id, auth_method, client, created_at, expires_at, "
                       "last_seen) VALUES (?,?,?,?,?,?,?)",
                       (self._hash(token), user["id"], method, client[:120], now_str(),
                        to_str(now_dt() + timedelta(hours=CFG.session_hours)), now_str()))
        return token

    def actor(self, token):
        if not token:
            return None
        row = self.db.one("SELECT * FROM sessions WHERE token_hash=?", (self._hash(token),))
        if not row or parse_ts(row["expires_at"]) < now_dt():
            return None
        user = self.db.one("SELECT * FROM users WHERE id=?", (row["user_id"],))
        if not user or not user["is_active"]:
            return None
        self.db.execute("UPDATE sessions SET last_seen=? WHERE id=?", (now_str(), row["id"]))
        return self.svc.auth._profile(user["id"])   # fresh role/permissions from the database every request

    def revoke(self, token):
        self.db.execute("DELETE FROM sessions WHERE token_hash=?", (self._hash(token or ""),))

    def purge(self):
        self.db.execute("DELETE FROM sessions WHERE expires_at < ?", (now_str(),))


class RateLimiter:
    def __init__(self, limit=10, window=60):
        self.limit, self.window = limit, window
        self.hits = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key):
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True


def error_response(exc):
    status = 403 if isinstance(exc, PermissionDenied) else 400
    return JSONResponse({"error": {"type": type(exc).__name__, "message": str(exc)}}, status_code=status)


def create_app(db=None, start_background=True):
    if FastAPI is None:
        raise RuntimeError("The server needs FastAPI and uvicorn: pip install -r requirements.txt")
    if db is None:
        os.makedirs(CFG.data_dir, exist_ok=True)
        db = Database()
        db.connect()
        db.migrate()
        db.seed()
    svc = Services(db)
    sessions = SessionStore(db, svc)
    limiter = RateLimiter(limit=10, window=60)
    app = FastAPI(title="QMS PRO API", version="2.0.0", docs_url=None, redoc_url=None)
    app.state.db, app.state.svc, app.state.sessions = db, svc, sessions
    max_body = int((CFG.max_upload_mb * 1.4 + 2) * 1024 * 1024)

    def token_of(request):
        auth = request.headers.get("authorization", "")
        return auth[7:].strip() if auth.lower().startswith("bearer ") else ""

    async def body_of(request):
        if int(request.headers.get("content-length") or 0) > max_body:
            raise ValidationError("The request is too large.")
        raw = await request.body()
        if len(raw) > max_body:
            raise ValidationError("The request is too large.")
        import json
        try:
            return decode(json.loads(raw.decode("utf-8") or "{}"))
        except ValueError:
            raise ValidationError("Malformed request.")

    def issue(user, method, request):
        token = sessions.create(user, method, request.headers.get("user-agent", ""))
        return JSONResponse({"result": encode({"token": token, "user": user})})

    @app.get("/api/health")
    def health():
        return {"result": {"status": "ok", "version": "2.0.0", "server_time": now_str(),
                           "database": db.dialect}}

    @app.post("/api/auth/login")
    async def login(request: Request):
        ip = request.client.host if request.client else "?"
        try:
            body = await body_of(request)
            if not limiter.allow("login:" + ip):
                return JSONResponse({"error": {"type": "QMSError", "message": "Too many login attempts. Wait a "
                                                                             "minute and try again."}},
                                    status_code=429)
            with db.lock:
                user = svc.auth.login(body.get("username", ""), body.get("password", ""))
            return issue(user, "password", request)
        except QMSError as exc:
            return error_response(exc)

    @app.post("/api/auth/microsoft/demo")
    async def ms_demo(request: Request):
        try:
            body = await body_of(request)
            with db.lock:
                user = svc.auth.login_microsoft_demo(body.get("email", ""))
            return issue(user, "microsoft_demo", request)
        except QMSError as exc:
            return error_response(exc)

    @app.post("/api/auth/microsoft/token")
    async def ms_token(request: Request):
        try:
            body = await body_of(request)
            if not limiter.allow("ms:" + (request.client.host if request.client else "?")):
                return JSONResponse({"error": {"type": "QMSError", "message": "Too many attempts."}}, status_code=429)
            with db.lock:
                user = svc.auth.login_microsoft_token(body.get("id_token", ""))
            return issue(user, "microsoft", request)
        except QMSError as exc:
            return error_response(exc)

    @app.post("/api/auth/logout")
    def logout(request: Request):
        token = token_of(request)
        with db.lock:
            actor = sessions.actor(token)
            if actor:
                svc.auth.logout(actor)
            sessions.revoke(token)
        return {"result": True}

    @app.post("/api/rpc")
    async def rpc(request: Request):
        try:
            body = await body_of(request)
            method = body.get("method", "")
            policy = RPC_METHODS.get(method)
            if policy is None:
                return JSONResponse({"error": {"type": "PermissionDenied", "message": "Unknown method."}},
                                    status_code=404)
            args, kwargs = list(body.get("args") or []), dict(body.get("kwargs") or {})
            service, name = method.split(".", 1)
            with db.lock:
                actor = None
                if policy != "public":
                    actor = sessions.actor(token_of(request))
                    if actor is None:
                        return JSONResponse({"error": {"type": "QMSError", "message": "Please sign in again."}},
                                            status_code=401)
                fn = getattr(getattr(svc, service), name)
                result = fn(actor, *args, **kwargs) if policy in ("actor", "file") else fn(*args, **kwargs)
                if policy == "file":
                    with open(result, "rb") as fh:
                        result = {"name": os.path.basename(result), "data": fh.read()}
            return JSONResponse({"result": encode(result)})
        except QMSError as exc:
            return error_response(exc)
        except TypeError as exc:
            log.warning("Bad RPC arguments: %s", exc)
            return JSONResponse({"error": {"type": "ValidationError", "message": "Invalid request arguments."}},
                                status_code=400)
        except Exception:
            log.exception("RPC failure")
            return JSONResponse({"error": {"type": "QMSError", "message": "Internal server error. The administrator "
                                                                         "can find details in the server log."}},
                                status_code=500)

    if start_background:
        def housekeeping():
            while True:
                time.sleep(30)
                try:
                    with db.lock:
                        svc.attempts.finalize_expired()
                        sessions.purge()
                except Exception:
                    log.exception("Housekeeping failed")
        threading.Thread(target=housekeeping, daemon=True, name="qms-housekeeping").start()
    return app
