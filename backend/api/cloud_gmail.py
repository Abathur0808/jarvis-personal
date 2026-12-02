"""Separate Gmail consent for the already authenticated cloud account.

Credentials stay in the cloud. No mail content is sent to the LLM or logged.
The initial integration exposes a bounded, read-only inbox preview.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import time
from contextlib import closing
from html import escape
from pathlib import Path
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import verify_oauth2_token

SCOPE = "https://www.googleapis.com/auth/gmail.modify"
TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
ROUTES = {
    ("GET", "/account/gmail"), ("POST", "/account/gmail/connect"),
    ("GET", "/auth/gmail/callback"), ("GET", "/account/gmail/inbox"),
    ("POST", "/account/gmail/disconnect"), ("GET", "/device/gmail"),
}
TTL = 600
WATCH_INTERVAL = 120
LOG = logging.getLogger(__name__)
WATCH_FILTER = '{is:important subject:entrevista subject:reunión subject:interview subject:meeting subject:urgente subject:deadline subject:vencimiento subject:postulación}'


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def same_account(claims, user, nonce):
    return (claims.get("sub") == user["google_sub"]
            and claims.get("email_verified") is True
            and isinstance(claims.get("email"), str)
            and claims["email"].casefold() == user["email"].casefold()
            and claims.get("nonce") == nonce)


class Gmail:
    def __init__(self, accounts):
        self.accounts = accounts
        self.locks = {}
        self.worker = None

    @property
    def redirect(self):
        return self.accounts.origin + "/auth/gmail/callback"

    def connect(self):
        db = self.accounts._connect()
        try:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS gmail_state(
                    state_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                    session_hash TEXT NOT NULL, nonce TEXT NOT NULL,
                    verifier TEXT NOT NULL, expires INTEGER NOT NULL);
            """)
            db.execute('''CREATE TABLE IF NOT EXISTS gmail_watch (
                user_id TEXT PRIMARY KEY, since INTEGER NOT NULL, started INTEGER NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS gmail_seen (
                user_id TEXT NOT NULL, message_hash TEXT NOT NULL, seen_at INTEGER NOT NULL,
                PRIMARY KEY(user_id,message_hash))''')
            return db
        except BaseException:
            db.close()
            raise

    def lock(self, uid):
        return self.locks.setdefault(uid, asyncio.Lock())

    def path(self, uid):
        if not re.fullmatch(r"g_[a-f0-9]{64}", uid):
            raise HTTPException(403, "Cuenta inválida")
        root = Path(self.accounts.core.state.settings.data_dir) / "gmail-private"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        root.chmod(0o700)
        return root / (uid + ".token")

    def cipher(self):
        # Separate installation secret; never stored with account backups.
        from cryptography.fernet import Fernet
        key = os.environ.get("JARVIS_GMAIL_KEY", "")
        if not key:
            raise HTTPException(503, "Falta la clave de almacenamiento de Gmail")
        try:
            return Fernet(key.encode("ascii"))
        except (ValueError, UnicodeError):
            raise HTTPException(503, "Clave de Gmail inválida") from None

    def save(self, uid, refresh):
        encrypted = self.cipher().encrypt(refresh.encode())
        path = self.path(uid)
        temp = path.with_name(path.name + "." + secrets.token_hex(8))
        try:
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as file:
                file.write(encrypted)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)

    def load(self, uid):
        path = self.path(uid)
        if not path.is_file():
            raise HTTPException(409, "Vincula Gmail desde el portal")
        try:
            return self.cipher().decrypt(path.read_bytes()).decode()
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, "No se pudo leer la autorización de Gmail") from None

    async def exchange(self, client, data):
        try:
            response = await client.post(TOKEN_URL, data={
                "client_id": self.accounts.client_id,
                "client_secret": self.accounts.client_secret, **data})
            if response.status_code == 400 and response.json().get("error") == "invalid_grant":
                raise HTTPException(409, "Autorización de Gmail vencida o revocada. Vuelve a vincularla.")
            response.raise_for_status()
            return response.json()
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(502, "Google no pudo completar la autorización") from None

    async def inbox(self, user):
        uid = user["user_id"]
        async with self.lock(uid):
            refresh = self.load(uid)
            async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
                token = await self.exchange(client, {"grant_type": "refresh_token", "refresh_token": refresh})
                access = token.get("access_token")
                if not isinstance(access, str) or not access:
                    raise HTTPException(502, "Google no entregó acceso")
                if token.get("refresh_token"):
                    self.save(uid, token["refresh_token"])
                headers = {"Authorization": "Bearer " + access}
                try:
                    profile = await client.get(GMAIL + "/profile", headers=headers)
                    profile.raise_for_status()
                    if profile.json().get("emailAddress", "").casefold() != user["email"].casefold():
                        raise HTTPException(403, "Cuenta de Gmail distinta de la vinculada")
                    response = await client.get(GMAIL + "/messages", headers=headers,
                        params={"labelIds": "INBOX", "maxResults": 10})
                    response.raise_for_status()
                    rows = response.json().get("messages", [])
                    messages = []
                    for item in rows[:10]:
                        mid = item.get("id", "")
                        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", mid):
                            continue
                        result = await client.get(GMAIL + "/messages/" + mid, headers=headers,
                            params=[("format", "metadata"), ("metadataHeaders", "From"),
                                    ("metadataHeaders", "Subject"), ("metadataHeaders", "Date")])
                        result.raise_for_status()
                        msg = result.json()
                        fields = {str(x.get("name", "")).casefold(): str(x.get("value", ""))[:500]
                                  for x in msg.get("payload", {}).get("headers", [])}
                        messages.append({"id": mid, "from": fields.get("from", ""),
                                         "subject": fields.get("subject", ""), "date": fields.get("date", ""),
                                         "unread": "UNREAD" in msg.get("labelIds", [])})
                    return {"user_id": uid, "connected": True, "messages": messages}
                except HTTPException:
                    raise
                except Exception:
                    raise HTTPException(502, "No se pudo consultar la bandeja de Gmail") from None


    def watched_users(self):
        with closing(self.connect()) as db:
            rows = db.execute("SELECT * FROM accounts").fetchall()
        return [dict(row) for row in rows if row["email"].casefold() in self.accounts.allowed
                and self.path(row["user_id"]).is_file()]

    def watermark(self, uid, now):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO gmail_watch VALUES (?,?,?)", (uid, now, now))
            row = db.execute("SELECT since,started FROM gmail_watch WHERE user_id=?", (uid,)).fetchone()
        return max(row["started"], row["since"] - 120)

    def record_matches(self, uid, ids, now):
        # Never persist headers/body or send mail to an LLM. Only hashes and a
        # generic private alert. The user can open the actual inbox separately.
        with closing(self.accounts.initiative.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for mid in ids:
                key = digest("gmail:" + uid + ":" + mid)
                inserted = db.execute(
                    "INSERT OR IGNORE INTO gmail_seen VALUES (?,?,?)", (uid,key,now)).rowcount
                if inserted:
                    db.execute("""INSERT OR IGNORE INTO initiative_alerts
                        (id,user_id,title,body,created_at) VALUES (?,?,?,?,?)""",
                        (key[:32], uid, "Correo importante",
                         "Gmail recibió un mensaje que coincide con tus filtros. Consulta tu bandeja de entrada.", now))
            db.execute("UPDATE gmail_watch SET since=MAX(since,?) WHERE user_id=?", (now,uid))
            db.execute("DELETE FROM gmail_seen WHERE user_id=? AND seen_at<?",
                       (uid,now-30*86400))

    async def watch_once(self, user):
        uid = user["user_id"]
        async with self.lock(uid):
            if user["email"].casefold() not in self.accounts.allowed or not self.path(uid).is_file():
                return
            now = int(time.time())
            since = self.watermark(uid,now)
            async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
                token = await self.exchange(client, {"grant_type":"refresh_token","refresh_token":self.load(uid)})
                access = token.get("access_token")
                if not isinstance(access,str) or not access:
                    raise HTTPException(502,"Google no entregó acceso")
                if token.get("refresh_token"):
                    self.save(uid,token["refresh_token"])
                headers = {"Authorization":"Bearer "+access}
                profile = await client.get(GMAIL+"/profile",headers=headers)
                profile.raise_for_status()
                if profile.json().get("emailAddress","").casefold() != user["email"].casefold():
                    raise HTTPException(403,"Cuenta Gmail distinta")
                params = {"labelIds":"INBOX","q":f"after:{since} before:{now+1} "+WATCH_FILTER,
                          "maxResults":100}
                ids = set()
                for _ in range(10):
                    response = await client.get(GMAIL+"/messages",headers=headers,params=params)
                    response.raise_for_status()
                    data = response.json()
                    for item in data.get("messages",[]):
                        mid = item.get("id","")
                        if isinstance(mid,str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}",mid):
                            ids.add(mid)
                    page = data.get("nextPageToken")
                    if not page:
                        self.record_matches(uid,sorted(ids),now)
                        return
                    params["pageToken"] = page
                # Do not advance a cursor if a full window was not read.
                LOG.warning("Gmail watch window exceeds bounded page limit")

    async def watch_loop(self):
        while True:
            try:
                for user in self.watched_users():
                    try:
                        await self.watch_once(user)
                    except Exception as exc:
                        LOG.warning("Gmail watch failed: %s",type(exc).__name__)
            except Exception as exc:
                LOG.warning("Gmail watch scan failed: %s",type(exc).__name__)
            await asyncio.sleep(WATCH_INTERVAL)

    def start(self):
        if self.accounts.enabled and self.worker is None:
            self.worker = asyncio.create_task(self.watch_loop())

    async def stop(self):
        task,self.worker = self.worker,None
        if task is not None:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)


def install(accounts):
    gmail = Gmail(accounts)
    app = accounts.app

    @app.get("/account/gmail")
    async def portal(request: Request):
        user = accounts._user(request)
        connected = gmail.path(user["user_id"]).is_file()
        status = "Vinculado" if connected else "Sin vincular"
        return HTMLResponse(f"""<!doctype html><html lang="es"><meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <title>JARVIS - Gmail</title><h1>Integración Gmail</h1><p>Estado: {status}</p>
        <p>Se solicita acceso de gestión a Gmail. Esta versión solo consulta los encabezados de los
        diez correos más recientes de la bandeja de entrada. No envía ni modifica mensajes.</p>
        <form method="post" action="/account/gmail/connect"><button>Autorizar Gmail</button></form>
        <p><a href="/account/gmail/inbox">Consultar bandeja de entrada</a></p>
        <p>Vigilancia automática de correos importantes cada dos minutos mientras la cuenta esté vinculada.</p>
        <p><a href="/account/initiative">Consultar avisos privados</a></p>
        <form method="post" action="/account/gmail/disconnect"><button>Desconectar Gmail de JARVIS</button></form>
        <p>Para revocar el permiso en Google: <a href="https://myaccount.google.com/connections">Conexiones de cuenta</a>.</p>
        <p><a href="/auth">Volver al portal</a></p></html>""")

    @app.post("/account/gmail/connect")
    async def start(request: Request):
        accounts._csrf(request)
        user = accounts._user(request)
        gmail.cipher()  # Fail before asking for consent if not configured.
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        now = int(time.time())
        session = digest(request.cookies["__Host-jarvis_session"])
        with closing(gmail.connect()) as db, db:
            db.execute("DELETE FROM gmail_state WHERE expires<=? OR user_id=?", (now, user["user_id"]))
            db.execute("INSERT INTO gmail_state VALUES (?,?,?,?,?,?)",
                       (digest(state), user["user_id"], session, nonce, verifier, now+TTL))
        target = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
            "client_id": accounts.client_id, "redirect_uri": gmail.redirect,
            "response_type": "code", "scope": "openid email " + SCOPE,
            "access_type": "offline", "prompt": "consent select_account",
            "login_hint": user["email"], "state": state, "nonce": nonce,
            "code_challenge": challenge, "code_challenge_method": "S256",
        })
        # Separate navigation from the protected POST; CSP form-action stays self-only.
        url = escape(target, quote=True)
        return HTMLResponse(f'<!doctype html><html lang="es"><meta charset="utf-8">'
                            f'<meta http-equiv="refresh" content="0;url={url}">'
                            f'<p><a href="{url}">Continuar con Google</a></p></html>')

    @app.get("/auth/gmail/callback")
    async def callback(request: Request, state: str = "", code: str = "", error: str = ""):
        user = accounts._user(request)
        uid = user["user_id"]
        session = digest(request.cookies["__Host-jarvis_session"])
        if not state or len(state) > 128:
            raise HTTPException(400, "Autorización inválida")
        async with gmail.lock(uid):
            with closing(gmail.connect()) as db, db:
                row = db.execute("""DELETE FROM gmail_state WHERE state_hash=? AND user_id=?
                    AND session_hash=? AND expires>? RETURNING nonce,verifier""",
                    (digest(state), uid, session, int(time.time()))).fetchone()
            if row is None or error or not code or len(code)>4096:
                raise HTTPException(400, "Autorización cancelada o inválida. Vuelve al portal.")
            async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
                result = await gmail.exchange(client, {"code": code, "grant_type": "authorization_code",
                    "redirect_uri": gmail.redirect, "code_verifier": row["verifier"]})
            try:
                claims = await asyncio.wait_for(asyncio.to_thread(
                    verify_oauth2_token, result["id_token"], GoogleRequest(), accounts.client_id), timeout=20)
            except Exception:
                raise HTTPException(403, "Identidad de Google no verificada") from None
            if not same_account(claims, user, row["nonce"]):
                raise HTTPException(403, "Autoriza la misma cuenta que usas en JARVIS")
            if SCOPE not in result.get("scope", "").split():
                raise HTTPException(403, "No se concedió el permiso de Gmail")
            refresh = result.get("refresh_token")
            if not isinstance(refresh, str) or not refresh:
                raise HTTPException(409, "Google no entregó autorización sin conexión")
            gmail.save(uid, refresh)
        return RedirectResponse("/account/gmail", 303)

    @app.get("/account/gmail/inbox")
    async def inbox(request: Request):
        return await gmail.inbox(accounts._user(request))

    @app.get("/device/gmail")
    async def device(request: Request):
        return await gmail.inbox(accounts._device_user(request))

    @app.post("/account/gmail/disconnect")
    async def disconnect(request: Request):
        accounts._csrf(request)
        uid = accounts._user(request)["user_id"]
        async with gmail.lock(uid):
            with closing(gmail.connect()) as db, db:
                db.execute("DELETE FROM gmail_state WHERE user_id=?", (uid,))
                db.execute("DELETE FROM gmail_watch WHERE user_id=?", (uid,))
                db.execute("DELETE FROM gmail_seen WHERE user_id=?", (uid,))
            gmail.path(uid).unlink(missing_ok=True)
        return RedirectResponse("/account/gmail", 303)

    return gmail
