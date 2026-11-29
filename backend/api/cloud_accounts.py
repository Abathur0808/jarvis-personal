"""Google OIDC pilot. Separate account databases; legacy token never authenticates accounts."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import verify_oauth2_token
from pydantic import BaseModel, Field

STATE_COOKIE = "__Host-jarvis_oauth"
SESSION_COOKIE = "__Host-jarvis_session"
SESSION_TTL = 7 * 86400
STATE_TTL = 600


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def account_id(sub: str) -> str:
    return "g_" + digest("google:" + sub)


def cookie(response, name, value, age):
    response.set_cookie(name, value, max_age=age, path="/", secure=True,
                        httponly=True, samesite="lax")


def erase(response, name):
    response.delete_cookie(name, path="/", secure=True, httponly=True, samesite="lax")


class ChatInput(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    thread_id: str | None = Field(default=None, max_length=100)


class MemoryInput(BaseModel):
    key: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=4000)


class AccountAPI:
    ROUTES = {
        ("GET", "/auth"), ("GET", "/auth/google/start"),
        ("GET", "/auth/google/callback"), ("GET", "/auth/me"),
        ("POST", "/auth/logout"), ("POST", "/account/chat"),
        ("GET", "/account/history"), ("GET", "/account/memory"),
        ("POST", "/account/memory/remember"),
    }

    def __init__(self, core):
        self.core = core
        self.client_id = os.getenv("GOOGLE_CLIENT_ID", "")
        self.client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "")
        self.redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "")
        parsed = urlsplit(self.redirect_uri)
        self.origin = f"{parsed.scheme}://{parsed.netloc}"
        self.allowed = {v.strip().casefold() for v in
                        os.getenv("JARVIS_GOOGLE_ALLOWED_EMAILS", "").split(",") if v.strip()}
        self.enabled = bool(
            self.client_id and self.client_secret and self.allowed
            and parsed.scheme == "https" and parsed.hostname
            and not parsed.username and not parsed.password
            and parsed.path == "/auth/google/callback"
            and not parsed.query and not parsed.fragment
        )
        self.runtimes = {}
        self.app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        self._routes()

    def _connect(self):
        if not self.enabled:
            raise HTTPException(503, "Autenticación no configurada")
        root = Path(self.core.state.settings.data_dir)
        root.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(root / "cloud_accounts.db"), timeout=5)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS oauth_state (
                state_hash TEXT PRIMARY KEY, nonce TEXT NOT NULL,
                verifier TEXT NOT NULL, expires INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS accounts (
                user_id TEXT PRIMARY KEY, google_sub TEXT UNIQUE NOT NULL,
                email TEXT NOT NULL, display_name TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                expires INTEGER NOT NULL);
        """)
        return db

    def _runtime(self, user):
        uid = user["user_id"]
        if uid not in self.runtimes:
            from backend.memory.database import Database
            from backend.memory.repository import MemoryRepository
            from backend.memory.service import MemoryService
            from backend.users.profiles import ProfileStore
            from backend.memory.conversation import ConversationManager
            from backend.brain.manager import BrainManager
            settings = self.core.state.settings
            db = Database(Path(settings.data_dir) / "accounts" / uid / "jarvis.db")
            try:
                profile = ProfileStore(db).ensure(uid, user["display_name"])
                memory = MemoryRepository(db)
                service = MemoryService(db)
                brain = BrainManager(settings.brain)
                conv = ConversationManager(memory, brain, history_limit=settings.history_limit,
                                           memory_service=service)
                self.runtimes[uid] = (db, profile, memory, service, brain, conv, asyncio.Lock())
            except BaseException:
                db.close()
                raise
        return self.runtimes[uid]

    def close(self):
        for runtime in self.runtimes.values():
            runtime[0].close()
        self.runtimes.clear()

    def _user(self, request):
        token = request.cookies.get(SESSION_COOKIE, "")
        if not token or len(token) > 128:
            raise HTTPException(401, "Inicia sesión con Google")
        with closing(self._connect()) as db:
            row = db.execute("""SELECT a.* FROM accounts a JOIN sessions s
                ON a.user_id=s.user_id WHERE s.token_hash=? AND s.expires>?""",
                             (digest(token), int(time.time()))).fetchone()
        if row is None or row["email"].casefold() not in self.allowed:
            raise HTTPException(401, "Sesión inválida o vencida")
        return dict(row)

    def _csrf(self, request):
        if request.headers.get("origin") != self.origin:
            raise HTTPException(403, "Origen no autorizado")

    async def _claims(self, code, verifier):
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
            result = await client.post("https://oauth2.googleapis.com/token", data={
                "code": code, "client_id": self.client_id, "client_secret": self.client_secret,
                "redirect_uri": self.redirect_uri, "grant_type": "authorization_code",
                "code_verifier": verifier,
            })
            result.raise_for_status()
            token = result.json()["id_token"]
        return await asyncio.wait_for(asyncio.to_thread(
            verify_oauth2_token, token, GoogleRequest(), self.client_id), timeout=20)

    def _routes(self):
        app = self.app

        @app.get("/auth")
        async def landing():
            if not self.enabled:
                raise HTTPException(503, "Autenticación no configurada")
            return HTMLResponse("""<!doctype html><html lang="es"><meta charset="utf-8">
            <meta name="viewport" content="width=device-width,initial-scale=1">
            <title>JARVIS - acceso de prueba</title><h1>JARVIS PERSONAL</h1>
            <p>Autenticación de cuentas (piloto).</p>
            <p><a href="/auth/google/start">Iniciar sesión con Google</a></p>
            <p><a href="/auth/me">Consultar sesión actual</a></p>
            <p><a href="/account/memory">Consultar memoria privada</a></p>
            <p><a href="/account/history">Consultar historial privado</a></p></html>""")

        @app.get("/auth/google/start")
        async def start():
            state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            now = int(time.time())
            with closing(self._connect()) as db, db:
                db.execute("DELETE FROM oauth_state WHERE expires<=?", (now,))
                db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
                db.execute("INSERT INTO oauth_state VALUES (?,?,?,?)",
                           (digest(state), nonce, verifier, now + STATE_TTL))
            target = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
                "client_id": self.client_id, "redirect_uri": self.redirect_uri,
                "response_type": "code", "scope": "openid email profile",
                "state": state, "nonce": nonce, "code_challenge": challenge,
                "code_challenge_method": "S256", "prompt": "select_account",
            })
            response = RedirectResponse(target, 303)
            cookie(response, STATE_COOKIE, state, STATE_TTL)
            return response

        @app.get("/auth/google/callback")
        async def callback(request: Request, state: str = "", code: str = "", error: str = ""):
            def fail(status=400):
                response = JSONResponse({"detail": "Inicio de sesión no válido. Vuelve a /auth."}, status)
                erase(response, STATE_COOKIE)
                return response
            browser_state = request.cookies.get(STATE_COOKIE, "")
            if not state or len(state) > 128 or not hmac.compare_digest(
                    state.encode(), browser_state.encode()):
                return fail()
            with closing(self._connect()) as db, db:
                # Consume atomically, even when Google returns an error.
                row = db.execute("DELETE FROM oauth_state WHERE state_hash=? AND expires>? RETURNING nonce, verifier",
                                 (digest(state), int(time.time()))).fetchone()
            if row is None or error or not code or len(code) > 4096:
                return fail()
            try:
                claims = await self._claims(code, row["verifier"])
                sub = claims.get("sub")
                email = claims.get("email")
                if (not isinstance(sub, str) or not sub or len(sub) > 255
                        or not isinstance(email, str) or claims.get("email_verified") is not True
                        or claims.get("nonce") != row["nonce"]):
                    return fail()
                if email.casefold() not in self.allowed:
                    return fail(403)
                uid = account_id(sub)
                name = str(claims.get("name") or email.split("@")[0])[:120]
                token = secrets.token_urlsafe(32)
                old = request.cookies.get(SESSION_COOKIE, "")
                with closing(self._connect()) as db, db:
                    db.execute("""INSERT INTO accounts VALUES (?,?,?,?)
                        ON CONFLICT(google_sub) DO UPDATE SET email=excluded.email""",
                               (uid, sub, email, name))
                    user = dict(db.execute("SELECT * FROM accounts WHERE user_id=?", (uid,)).fetchone())
                    self._runtime(user)
                    if old:
                        db.execute("DELETE FROM sessions WHERE token_hash=?", (digest(old),))
                    db.execute("INSERT INTO sessions VALUES (?,?,?)",
                               (digest(token), uid, int(time.time()) + SESSION_TTL))
            except Exception:
                # No credential, callback URL, provider response, or traceback in HTTP output.
                return fail(502)
            response = RedirectResponse("/auth/me", 303)
            erase(response, STATE_COOKIE)
            cookie(response, SESSION_COOKIE, token, SESSION_TTL)
            return response

        @app.get("/auth/me")
        async def me(request: Request):
            user = self._user(request)
            profile = self._runtime(user)[1]
            return {"user_id": user["user_id"], "email": user["email"],
                    "display_name": profile.display_name, "permissions": profile.permissions,
                    "device_onboarding_linked": False}

        @app.post("/auth/logout")
        async def logout(request: Request):
            self._csrf(request)
            token = request.cookies.get(SESSION_COOKIE, "")
            with closing(self._connect()) as db, db:
                if token:
                    db.execute("DELETE FROM sessions WHERE token_hash=?", (digest(token),))
            response = JSONResponse({"ok": True})
            erase(response, SESSION_COOKIE)
            return response

        @app.get("/account/history")
        async def history(request: Request):
            user = self._user(request)
            memory = self._runtime(user)[2]
            return {"user_id": user["user_id"], "messages": memory.list_messages(user["user_id"], limit=100)}

        @app.get("/account/memory")
        async def memories(request: Request):
            user = self._user(request)
            uid = user["user_id"]
            _, _, memory, service, *_ = self._runtime(user)
            return {"user_id": uid, "memories": memory.list_memories(uid, shared=False),
                    "items": [i.to_dict() for i in service.list_memories(uid, include_shared=False)]}

        @app.post("/account/memory/remember")
        async def remember(request: Request, body: MemoryInput):
            self._csrf(request)
            user = self._user(request)
            uid = user["user_id"]
            memory = self._runtime(user)[2]
            memory.remember(uid, body.key, body.value, shared=False)
            return {"ok": True, "user_id": uid, "key": body.key}

        @app.post("/account/chat")
        async def chat(request: Request, body: ChatInput):
            self._csrf(request)
            user = self._user(request)
            uid = user["user_id"]
            _, profile, memory, _, brain, conv, lock = self._runtime(user)
            from backend.brain.web import research, wants_web
            async with lock:
                try:
                    if wants_web(body.message):
                        memory.add_message(uid, "user", body.message, thread_id=body.thread_id)
                        _, full = await research(body.message, brain, private=False)
                        memory.add_message(uid, "assistant", full, thread_id=body.thread_id, provider="web")
                        result = {"reply": full, "provider": "web"}
                    else:
                        result = await conv.chat(uid, body.message, thread_id=body.thread_id,
                                                 is_minor=profile.is_minor, allow_shared_memory=False,
                                                 user_name=profile.display_name)
                except Exception:
                    raise HTTPException(502, "Error al generar respuesta") from None
            return {**result, "user_id": uid}
