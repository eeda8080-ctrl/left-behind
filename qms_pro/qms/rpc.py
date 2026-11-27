# -*- coding: utf-8 -*-
"""Client/server bridge.

The desktop client can run against a local database (Services) or against the
central QMS PRO server (RemoteServices). Both expose the same API, so every screen
works unchanged in both modes. The server only executes methods listed in
RPC_METHODS and always injects the authenticated user itself - a client can never
choose whose identity a call runs under.
"""
import os
import json
import base64
import urllib.request
import urllib.error
from datetime import datetime

from .core import CFG, QMSError, ValidationError, PermissionDenied, AttemptClosed, TS_FMT, log

POL_ACTOR, POL_FILE, POL_PUBLIC = "actor", "file", "public"   # policies
RPC_METHODS = {}
for _svc, _names in {
    "auth": "me logout change_password",
    "logs": "list actions for_user",
    "notify": "list unread_count mark_all_read",
    "settings": "set user_prefs set_user",
    "users": "list get create bulk_import update set_active reset_password delete set_full_access",
    "courses": "list get create update set_active delete instructors set_instructors students enroll "
               "enroll_identifiers unenroll",
    "questions": "list get topics save verify delete move",
    "exams": "list get questions_for assignments save publish open_now close archive duplicate delete "
             "release_results release_answer_key monitor statistics available_for_student check_publish",
    "forms": "generate regenerate_form move forms approve assignments assign assign_remaining",
    "attempts": "start view save_answer set_flag set_current heartbeat record_focus focus_events leave submit "
                "finalize_mine result_for_attempt running_for_student list_for_student",
    "grading": "detail adjust_question_marks set_score restore_original mark_reviewed save_feedback set_released "
               "history list_results leaderboard",
    "stats": "admin instructor student grade_distribution",
    "imports": "ocr_status preview_text analyze_text analyze_pdf batches batch add_question approve_pool delete_batch",
    "reports": "dataset",
    "system": "info",
}.items():
    for _n in _names.split():
        RPC_METHODS["%s.%s" % (_svc, _n)] = POL_ACTOR
for _n in ("export student_results exam_results leaderboard instructor_statistics adjustments activity_logs_filtered "
           "exam_summary_txt student_result_txt performance_txt").split():
    RPC_METHODS["reports.%s" % _n] = POL_FILE
RPC_METHODS["system.backup"] = POL_FILE
RPC_METHODS["settings.get"] = "authenticated"
RPC_METHODS["system.status"] = POL_PUBLIC
RPC_METHODS["auth.demo_microsoft_accounts"] = POL_PUBLIC

ERRORS = {"QMSError": QMSError, "ValidationError": ValidationError, "PermissionDenied": PermissionDenied,
          "AttemptClosed": AttemptClosed}


def encode(obj):
    if isinstance(obj, datetime):
        return {"$dt": obj.strftime(TS_FMT)}
    if isinstance(obj, (bytes, bytearray)):
        return {"$b64": base64.b64encode(bytes(obj)).decode("ascii")}
    if isinstance(obj, dict):
        return {str(k): encode(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [encode(v) for v in obj]
    return obj


def decode(obj):
    if isinstance(obj, dict):
        if set(obj) == {"$dt"}:
            return datetime.strptime(obj["$dt"], TS_FMT)
        if set(obj) == {"$b64"}:
            return base64.b64decode(obj["$b64"])
        return {k: decode(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [decode(v) for v in obj]
    return obj


class RemoteClient:
    """Minimal HTTP JSON client (standard library only)."""

    def __init__(self, base_url, timeout=60):
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.token = None

    def request(self, path, payload=None, method="POST"):
        data = json.dumps(encode(payload or {})).encode("utf-8") if method == "POST" else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            try:
                body = json.loads(exc.read().decode("utf-8"))
            except ValueError:
                body = {}
            err = body.get("error") or {}
            if exc.code == 401:
                self.token = None
                raise QMSError(err.get("message") or "Your session has expired. Please sign in again.")
            raise ERRORS.get(err.get("type"), QMSError)(err.get("message") or "The server rejected the request "
                                                                               "(HTTP %d)." % exc.code)
        except (urllib.error.URLError, OSError) as exc:
            log.warning("Server unreachable: %s", exc)
            raise QMSError("Cannot reach the QMS PRO server at %s. Check the network connection and server address."
                           % self.base)
        return decode(body.get("result"))

    def call(self, method, args, kwargs):
        return self.request("/api/rpc", {"method": method, "args": list(args), "kwargs": kwargs})


class _AuthProxy:
    def __init__(self, client, remote):
        self.client, self.remote = client, remote

    def login(self, username, password):
        out = self.client.request("/api/auth/login", {"username": username, "password": password})
        self.client.token = out["token"]
        return out["user"]

    def login_microsoft_demo(self, email):
        out = self.client.request("/api/auth/microsoft/demo", {"email": email})
        self.client.token = out["token"]
        return out["user"]

    def login_microsoft_token(self, id_token):
        out = self.client.request("/api/auth/microsoft/token", {"id_token": id_token})
        self.client.token = out["token"]
        return out["user"]

    def logout(self, actor=None):
        try:
            self.client.request("/api/auth/logout", {})
        finally:
            self.client.token = None

    def __getattr__(self, name):
        return _Proxy(self.client, "auth").__getattr__(name)


class _Proxy:
    def __init__(self, client, service):
        self.client, self.service = client, service

    def __getattr__(self, name):
        full = "%s.%s" % (self.service, name)
        policy = RPC_METHODS.get(full)
        if policy is None:
            raise AttributeError("%s is not available in server mode." % full)

        def call(*args, **kwargs):
            if policy in (POL_ACTOR, POL_FILE):
                args = args[1:]  # the server injects the authenticated user
            result = self.client.call(full, args, kwargs)
            if policy == POL_FILE and isinstance(result, dict) and "name" in result:
                os.makedirs(CFG.export_dir, exist_ok=True)
                path = os.path.join(CFG.export_dir, os.path.basename(result["name"]))
                with open(path, "wb") as fh:
                    fh.write(result["data"])
                return path
            return result
        return call


class RemoteServices:
    """Same surface as Services, backed by the central server."""
    remote = True

    def __init__(self, base_url):
        self.client = RemoteClient(base_url)
        self.auth = _AuthProxy(self.client, self)
        self.server_url = base_url

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return _Proxy(self.client, name)

    def health(self):
        return self.client.request("/api/health", method="GET")
