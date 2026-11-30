"""Google OIDC pilot. Separate account databases; legacy token never authenticates accounts."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing
from html import escape
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import verify_oauth2_token
from pydantic import BaseModel, Field

from backend.api import cloud_devices, cloud_voice, cloud_voice_diagnostic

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


class MobileExchangeInput(BaseModel):
    code: str = Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")
    verifier: str = Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")


class AccountAPI:
    ROUTES = {
        ("GET", "/auth"), ("GET", "/auth/google/start"),
        ("GET", "/auth/google/callback"), ("GET", "/auth/me"),
        ("GET", "/auth/mobile/status"), ("GET", "/auth/mobile/start"), ("POST", "/auth/mobile/exchange"),
        ("POST", "/auth/logout"), ("POST", "/account/chat"),
        ("GET", "/account/history"), ("GET", "/account/memory"),
        ("POST", "/account/memory/remember"),
        ("GET", "/account/test"), ("POST", "/account/test"),
    } | cloud_devices.ROUTES | cloud_voice.ROUTES | cloud_voice_diagnostic.ROUTES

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
        cloud_devices.install(self)
        cloud_voice.install(self)
        cloud_voice_diagnostic.install(self)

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
            CREATE TABLE IF NOT EXISTS mobile_oauth_state (
                state_hash TEXT PRIMARY KEY, challenge TEXT NOT NULL,
                app_state TEXT NOT NULL, expires INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS mobile_oauth_exchange (
                code_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                challenge TEXT NOT NULL, expires INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS linked_devices (
                token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                name TEXT NOT NULL, expires INTEGER NOT NULL);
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
                memory = MemoryRepository(db, excluded_message_ids=())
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

    def _form_token(self, request):
        # Separate purpose-bound token; never expose the HttpOnly session itself.
        return hmac.new(request.cookies.get(SESSION_COOKIE, "").encode(),
                        b"jarvis:account:test:v1", hashlib.sha256).hexdigest()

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
            <p><a href="/account/devices">Vincular dispositivo</a></p>
            <p><a href="/account/test">Probar memoria privada</a></p>
            <p><a href="/account/memory">Consultar memoria privada</a></p>
            <p><a href="/account/history">Consultar historial privado</a></p></html>""")

        async def start_google(mobile=None):
            state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            now = int(time.time())
            with closing(self._connect()) as db, db:
                db.execute("DELETE FROM oauth_state WHERE expires<=?", (now,))
                db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
                db.execute("DELETE FROM mobile_oauth_state WHERE expires<=?", (now,))
                db.execute("DELETE FROM mobile_oauth_exchange WHERE expires<=?", (now,))
                db.execute("INSERT INTO oauth_state VALUES (?,?,?,?)",
                           (digest(state), nonce, verifier, now + STATE_TTL))
                if mobile is not None:
                    db.execute("INSERT INTO mobile_oauth_state VALUES (?,?,?,?)",
                               (digest(state), mobile[0], mobile[1], now + STATE_TTL))
            target = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
                "client_id": self.client_id, "redirect_uri": self.redirect_uri,
                "response_type": "code", "scope": "openid email profile",
                "state": state, "nonce": nonce, "code_challenge": challenge,
                "code_challenge_method": "S256", "prompt": "select_account",
            })
            response = RedirectResponse(target, 303)
            cookie(response, STATE_COOKIE, state, STATE_TTL)
            return response

        @app.get("/auth/google/start")
        async def start():
            return await start_google()

        @app.get("/auth/mobile/status")
        async def mobile_status():
            return {"available": self.enabled, "version": 1}

        @app.get("/auth/mobile/start")
        async def mobile_start(challenge: str = "", app_state: str = ""):
            if not re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", app_state):
                raise HTTPException(400, "Solicitud móvil inválida")
            return await start_google((challenge, app_state))

        @app.post("/auth/mobile/exchange")
        async def mobile_exchange(body: MobileExchangeInput):
            now = int(time.time())
            challenge = base64.urlsafe_b64encode(hashlib.sha256(body.verifier.encode()).digest()).decode().rstrip("=")
            token = "d_" + secrets.token_urlsafe(32)
            with closing(self._connect()) as db, db:
                row = db.execute("""DELETE FROM mobile_oauth_exchange
                    WHERE code_hash=? AND challenge=? AND expires>? RETURNING user_id""",
                    (digest(body.code), challenge, now)).fetchone()
                if row is None:
                    raise HTTPException(401, "Vinculación inválida o vencida")
                user = db.execute("SELECT * FROM accounts WHERE user_id=?", (row["user_id"],)).fetchone()
                if user is None or user["email"].casefold() not in self.allowed:
                    raise HTTPException(401, "Cuenta no autorizada")
                db.execute("INSERT INTO linked_devices VALUES (?,?,?,?)",
                           (digest(token), row["user_id"], "JARVIS iPhone", now + cloud_devices.DEVICE_TTL))
            return {"device_token": token, "user_id": row["user_id"], "expires_in": cloud_devices.DEVICE_TTL}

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
                mobile = db.execute("DELETE FROM mobile_oauth_state WHERE state_hash=? AND expires>? RETURNING challenge, app_state",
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
                    if mobile is not None:
                        exchange = secrets.token_urlsafe(32)
                        db.execute("INSERT INTO mobile_oauth_exchange VALUES (?,?,?,?)",
                                   (digest(exchange), uid, mobile["challenge"], int(time.time()) + 120))
                    else:
                        if old:
                            db.execute("DELETE FROM sessions WHERE token_hash=?", (digest(old),))
                        db.execute("INSERT INTO sessions VALUES (?,?,?)",
                                   (digest(token), uid, int(time.time()) + SESSION_TTL))
            except Exception:
                # No credential, callback URL, provider response, or traceback in HTTP output.
                return fail(502)
            if mobile is not None:
                response = RedirectResponse("cl.jarvis.personal.mobile://oauth?" + urlencode({"code":exchange,"state":mobile["app_state"]}), 303)
                erase(response, STATE_COOKIE)
                return response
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

        @app.get("/account/test")
        async def memory_test(request: Request):
            try:
                user = self._user(request)
            except HTTPException as exc:
                if exc.status_code == 401:
                    return RedirectResponse("/auth", 303)
                raise
            uid = user["user_id"]
            memory = self._runtime(user)[2]
            value = memory.list_memories(uid, shared=False).get("pelicula_favorita", "")
            shown = escape(str(value)) if value else "Sin recuerdo guardado"
            name = escape(user["display_name"])
            email = escape(user["email"])
            csrf = self._form_token(request)
            return HTMLResponse(f"""<!doctype html><html lang="es"><meta charset="utf-8">
            <meta name="viewport" content="width=device-width,initial-scale=1">
            <title>JARVIS - prueba de memoria</title>
            <h1>JARVIS PERSONAL</h1><h2>Prueba de memoria privada</h2>
            <p>Cuenta: {name} ({email})</p>
            <p>Película favorita guardada: <strong>{shown}</strong></p>
            <form method="post" action="/account/test">
            <input type="hidden" name="csrf" value="{csrf}">
            <label for="value">Película favorita</label>
            <input id="value" name="value" maxlength="200" required>
            <button type="submit">Guardar recuerdo</button>
            </form>
            <p><a href="/account/test">Actualizar memoria</a></p>
            <p><a href="/account/memory">Ver memoria en JSON</a></p>
            <p><a href="/auth">Volver al portal</a></p></html>""",
                headers={"Content-Security-Policy": "default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"})

        @app.post("/account/test")
        async def memory_test_save(request: Request):
            user = self._user(request)
            # With Referrer-Policy: no-referrer, browsers may send Origin: null
            # on HTML navigation POSTs. Require a session-bound CSRF token in
            # every case, and reject explicitly foreign origins/fetch metadata.
            if (request.headers.get("origin") not in (None, "null", self.origin)
                    or request.headers.get("sec-fetch-site") in ("cross-site", "same-site")):
                raise HTTPException(403, "Origen no autorizado")
            if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
                raise HTTPException(415, "Formato no admitido")
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw) + len(chunk) > 4096:
                    raise HTTPException(413, "Recuerdo demasiado largo")
                raw.extend(chunk)
            try:
                fields = parse_qs(raw.decode("utf-8"), strict_parsing=True,
                                  max_num_fields=2, encoding="utf-8", errors="strict")
                values = fields.get("value", [])
                if len(values) != 1 or not values[0].strip() or len(values[0]) > 200:
                    raise ValueError("invalid")
            except (ValueError, UnicodeError):
                raise HTTPException(400, "Escribe una película válida") from None
            tokens = fields.get("csrf", [])
            if (len(tokens) != 1 or not hmac.compare_digest(
                    tokens[0].encode("utf-8"), self._form_token(request).encode("ascii"))):
                raise HTTPException(403, "Formulario vencido o no autorizado. Vuelve a abrir la prueba.")
            uid = user["user_id"]
            self._runtime(user)[2].remember(uid, "pelicula_favorita", values[0].strip(), shared=False)
            return RedirectResponse("/account/test", 303)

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
