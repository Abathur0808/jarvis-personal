"""Explicit one-time pairing for the desktop pilot. No legacy-token access."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import time
from contextlib import closing, aclosing
from html import escape
from urllib.parse import parse_qs

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field

ROUTES = {("GET", "/account/devices"), ("POST", "/account/devices"),
          ("POST", "/device/pair"), ("GET", "/device/me"), ("GET", "/device/memory"),
          ("GET", "/device/brief"), ("POST", "/device/chat/stream"), ("GET", "/device/snapshot"), ("POST", "/device/memory/import")}
PAIR_TTL = 600
DEVICE_TTL = 30 * 86400


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class PairInput(BaseModel):
    code: str = Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=80)


class DeviceChatInput(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    thread_id: str | None = Field(default=None, max_length=100)


def install(accounts):
    app = accounts.app

    def connect():
        db = accounts._connect()
        db.executescript("""
            CREATE TABLE IF NOT EXISTS device_pair_codes (
                code_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL UNIQUE, expires INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS linked_devices (
                token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                name TEXT NOT NULL, expires INTEGER NOT NULL);
        """)
        return db

    def form_token(request):
        return hmac.new(request.cookies.get("__Host-jarvis_session", "").encode(),
                        b"jarvis:device:pair:v1", hashlib.sha256).hexdigest()

    def page(user, request, count, code=""):
        shown = (f"<p>Código de un solo uso (10 minutos): <strong>{escape(code)}</strong></p>"
                 "<p>Cópialo únicamente en tu terminal local. No lo compartas.</p>") if code else ""
        csrf = form_token(request)
        return HTMLResponse(f"""<!doctype html><html lang="es"><meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <title>JARVIS - Dispositivos</title><h1>Vincular dispositivo</h1>
        <p>Cuenta: {escape(user["email"])}</p><p>Dispositivos activos: {count}</p>
        {shown}
        <form method="post" action="/account/devices">
        <input type="hidden" name="csrf" value="{csrf}">
        <button name="action" value="generate">Generar código de vinculación</button>
        <button name="action" value="revoke">Revocar todos mis dispositivos</button>
        </form><p><a href="/auth">Volver al portal</a></p></html>""")

    def device_user(request):
        auth = request.headers.getlist("authorization")
        if len(auth) != 1 or not auth[0].startswith("Bearer d_") or len(auth[0]) != 52:
            raise HTTPException(401, "Dispositivo no autorizado")
        token = auth[0][7:]
        with closing(connect()) as db:
            row = db.execute("""SELECT a.*, d.name AS device_name FROM linked_devices d
                JOIN accounts a ON a.user_id=d.user_id
                WHERE d.token_hash=? AND d.expires>?""",
                             (digest(token), int(time.time()))).fetchone()
        if row is None or row["email"].casefold() not in accounts.allowed:
            raise HTTPException(401, "Dispositivo no autorizado")
        return dict(row)

    accounts._device_user = device_user

    @app.get("/account/devices")
    async def devices(request: Request):
        try:
            user = accounts._user(request)
        except HTTPException as exc:
            if exc.status_code == 401:
                return RedirectResponse("/auth", 303)
            raise
        with closing(connect()) as db:
            count = db.execute("SELECT COUNT(*) FROM linked_devices WHERE user_id=? AND expires>?",
                               (user["user_id"], int(time.time()))).fetchone()[0]
        return page(user, request, count)

    @app.post("/account/devices")
    async def devices_action(request: Request):
        user = accounts._user(request)
        if (request.headers.get("origin") not in (None, "null", accounts.origin)
                or request.headers.get("sec-fetch-site") in ("cross-site", "same-site")):
            raise HTTPException(403, "Origen no autorizado")
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
            raise HTTPException(415, "Formato no admitido")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 1024:
                raise HTTPException(413, "Solicitud demasiado larga")
            raw.extend(chunk)
        try:
            fields = parse_qs(raw.decode("utf-8"), strict_parsing=True, max_num_fields=2)
            csrf = fields.get("csrf", [])
            action = fields.get("action", [])
            if len(csrf) != 1 or not hmac.compare_digest(csrf[0].encode(), form_token(request).encode()):
                raise ValueError()
            if action not in (["generate"], ["revoke"]):
                raise ValueError()
        except (ValueError, UnicodeError):
            raise HTTPException(403, "Formulario no autorizado") from None
        uid = user["user_id"]
        now = int(time.time())
        code = ""
        with closing(connect()) as db, db:
            db.execute("DELETE FROM device_pair_codes WHERE expires<=? OR user_id=?", (now, uid))
            db.execute("DELETE FROM linked_devices WHERE expires<=?", (now,))
            if action == ["generate"]:
                code = secrets.token_urlsafe(32)
                db.execute("INSERT INTO device_pair_codes VALUES (?,?,?)", (digest(code), uid, now + PAIR_TTL))
            else:
                db.execute("DELETE FROM linked_devices WHERE user_id=?", (uid,))
            count = db.execute("SELECT COUNT(*) FROM linked_devices WHERE user_id=?", (uid,)).fetchone()[0]
        return page(user, request, count, code)

    @app.post("/device/pair")
    async def pair(body: PairInput):
        now = int(time.time())
        token = "d_" + secrets.token_urlsafe(32)
        with closing(connect()) as db, db:
            row = db.execute("DELETE FROM device_pair_codes WHERE code_hash=? AND expires>? RETURNING user_id",
                             (digest(body.code), now)).fetchone()
            if row is None:
                raise HTTPException(401, "Código inválido o vencido")
            user = db.execute("SELECT * FROM accounts WHERE user_id=?", (row["user_id"],)).fetchone()
            if user is None or user["email"].casefold() not in accounts.allowed:
                raise HTTPException(401, "Cuenta no autorizada")
            db.execute("INSERT INTO linked_devices VALUES (?,?,?,?)",
                       (digest(token), user["user_id"], body.name, now + DEVICE_TTL))
        return {"device_token": token, "user_id": user["user_id"], "expires_in": DEVICE_TTL}

    @app.get("/device/me")
    async def me(request: Request):
        user = device_user(request)
        return {"user_id": user["user_id"], "email": user["email"],
                "device_name": user["device_name"]}

    @app.get("/device/memory")
    async def memory(request: Request):
        user = device_user(request)
        uid = user["user_id"]
        return {"user_id": uid, "memories": accounts._runtime(user)[2].list_memories(uid, shared=False)}


    @app.get("/device/brief")
    async def daily_brief(request: Request):
        from backend.api.cloud_capabilities import brief
        user = device_user(request)
        reply = await brief(accounts, user)
        device_user(request)
        return {"user_id": user["user_id"], "reply": reply, "provider": "brief"}

    @app.post("/device/chat/stream")
    async def chat_stream(request: Request, body: DeviceChatInput):
        # The account comes only from the device credential, not the payload.
        user = device_user(request)
        uid = user["user_id"]
        _, profile, memory, _, brain, conv, lock = accounts._runtime(user)
        from backend.brain.web import research_with_status
        from backend.api.cloud_query import route, clock_reply, previous_question
        from backend.memory.conversation import _CLOUD_KEY_QUERY
        from backend.api.cloud_capabilities import KINDS, answer

        async def exact():
            result = await conv.chat(
                uid, body.message, thread_id=body.thread_id,
                is_minor=profile.is_minor, allow_shared_memory=False,
                user_name=profile.display_name,
            )
            yield {"type": "fragment", "text": result["reply"]}
            yield {"type": "done", **result, "stats": {}}

        async def local_reply(reply, provider):
            memory.add_message(uid, "user", body.message, thread_id=body.thread_id)
            memory.add_message(uid, "assistant", reply, thread_id=body.thread_id, provider=provider)
            yield {"type": "fragment", "text": reply}
            yield {"type": "done", "reply": reply, "provider": provider, "stats": {}}

        async def capability(kind):
            # Do not save private mail metadata in model-visible conversation history.
            reply, provider = await answer(kind, accounts, user)
            yield {"type": "fragment", "text": reply}
            yield {"type": "done", "reply": reply, "provider": provider, "stats": {}}

        async def web(query):
            memory.add_message(uid, "user", body.message, thread_id=body.thread_id)
            spoken, full, outcome = await research_with_status(query, brain, private=False)
            conv.observe_cognitive(uid, "web", outcome)
            memory.add_message(uid, "assistant", full, thread_id=body.thread_id, provider="web")
            yield {"type": "fragment", "text": spoken}
            yield {"type": "done", "reply": full, "provider": "web", "stats": {}}

        async def events():
            from backend.api.cloud_diagnostics import classify, MESSAGES
            reference = secrets.token_hex(6)
            started = time.monotonic()
            stage = "waiting"
            fragments = 0
            kind = "chat"
            try:
                async with lock:
                    stage = "routing"
                    # Recheck revocation after waiting for another conversation.
                    device_user(request)
                    kind, query = route(body.message, previous_question(memory, uid, body.thread_id))
                    notice = conv.adaptive_notice(uid,kind)
                    if notice is not None:
                        # Deferred work is neither a successful search nor a new failure.
                        yield json.dumps({"type":"fragment","text":notice,"user_id":uid},ensure_ascii=False)+"\n"
                        yield json.dumps({"type":"done","reply":notice,"provider":"local","stats":{},"user_id":uid},ensure_ascii=False)+"\n"
                        return
                    if kind == "cognitive" or _CLOUD_KEY_QUERY.fullmatch(body.message):
                        source = exact()
                    elif kind in KINDS:
                        source = capability(kind)
                    elif kind == "clock":
                        source = local_reply(clock_reply(), "clock")
                    elif kind == "clarify":
                        source = local_reply("Señor, indique qué desea buscar, sin incluir información privada.", "local")
                    elif kind == "web":
                        source = web(query)
                    else:
                        source = conv.chat_stream(
                            uid, body.message, thread_id=body.thread_id,
                            is_minor=profile.is_minor, allow_shared_memory=False,
                            user_name=profile.display_name,
                        )
                    stage = "generation"
                    async with aclosing(source):
                        async for event in source:
                            event_type = event.get("type")
                            if event_type == "mark" and event.get("name") in (
                                "memory_user_done", "prompt_ready", "llm_first_token", "llm_done"
                            ):
                                stage = event["name"]
                            if event_type == "fragment":
                                from backend.brain.speech_text import spoken_text
                                clean = spoken_text(event.get("text", ""))
                                if not clean:
                                    continue
                                event = {**event, "text": clean}
                                fragments += 1
                            if event_type == "done" and kind != "web":
                                conv.observe_cognitive(uid, kind, "completed")
                            if event_type in {"mark", "fragment", "done"}:
                                yield json.dumps({**event, "user_id": uid}, ensure_ascii=False) + "\n"
            except Exception as exc:
                code, status = classify(exc)
                conv.observe_cognitive(uid, kind, code)
                logging.getLogger(__name__).warning(
                    "CLOUD_TURN_FAILED ref=%s stage=%s code=%s upstream=%s type=%s fragments=%d elapsed_ms=%d",
                    reference, stage, code, status, type(exc).__name__, fragments,
                    int((time.monotonic()-started)*1000))
                yield json.dumps({"type": "error", "user_id": uid, "error": MESSAGES[code],
                                  "code": code, "reference": reference, "partial": fragments > 0}) + "\n"

        return StreamingResponse(events(), media_type="application/x-ndjson",
                                 headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"})


    @app.get("/device/snapshot")
    async def snapshot(request: Request):
        """Read-only account view for the paired desktop; no client-supplied UID."""
        user = device_user(request)
        uid = user["user_id"]
        _, profile, memory, service, *_ = accounts._runtime(user)
        return {
            "user_id": uid,
            "email": user["email"],
            "display_name": profile.display_name,
            "device_name": user["device_name"],
            "messages": memory.list_messages(uid, limit=100),
            "memories": memory.list_memories(uid, shared=False),
            "items": [item.to_dict() for item in service.list_memories(uid, include_shared=False)],
        }


    @app.post("/device/memory/import")
    async def import_private_memory(request: Request):
        from pydantic import ValidationError
        from backend.memory.account_import import ImportInput, import_memory
        user = device_user(request)
        uid = user["user_id"]
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            raise HTTPException(415, "Formato no admitido")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 524288:
                raise HTTPException(413, "Importación demasiado grande")
            raw.extend(chunk)
        try:
            payload = ImportInput.model_validate_json(raw)
        except ValidationError:
            raise HTTPException(422, "Formato de importación inválido") from None
        if payload.expected_user_id != uid:
            raise HTTPException(403, "La cuenta no coincide")
        db, *_, lock = accounts._runtime(user)
        async with lock:
            device_user(request)
            try:
                return import_memory(db.path, uid, payload)
            except Exception:
                raise HTTPException(500, "No se pudo completar la importación") from None
