"""Account-scoped, opt-in proactive inbox. No external actions or LLM polling.

The first worker turns explicitly scheduled reminders into durable alerts.
Future connectors must produce verified events, never executable instructions.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import time
from contextlib import closing
from datetime import datetime

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

ROUTES = {
    ("GET", "/device/initiative"), ("GET", "/account/initiative"),
    ("POST", "/device/initiative/reminder"),
    ("POST", "/device/initiative/cancel"),
    ("POST", "/device/initiative/ack"),
}
LOG = logging.getLogger(__name__)
MAX_PENDING = 100
MAX_HORIZON = 366 * 86400

SCHEMA = """
CREATE TABLE IF NOT EXISTS initiative_reminders (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
    title TEXT NOT NULL, body TEXT NOT NULL, due_at INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending', created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS initiative_due ON initiative_reminders(state,due_at);
CREATE INDEX IF NOT EXISTS initiative_owner ON initiative_reminders(user_id,state);
CREATE TABLE IF NOT EXISTS initiative_alerts (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
    title TEXT NOT NULL, body TEXT NOT NULL, created_at INTEGER NOT NULL,
    read_at INTEGER
);
CREATE INDEX IF NOT EXISTS initiative_alert_owner ON initiative_alerts(user_id,created_at);
"""


class ReminderInput(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(default="", max_length=1500)
    due_at: datetime


class ItemInput(BaseModel):
    id: str = Field(min_length=32, max_length=32, pattern=r"^[a-f0-9]+$")


class Initiative:
    def __init__(self, accounts):
        self.accounts = accounts
        self.worker = None

    def connect(self):
        db = self.accounts._connect()
        try:
            db.executescript(SCHEMA)
            return db
        except BaseException:
            db.close()
            raise

    def create(self, uid, data, now=None):
        now = int(time.time()) if now is None else now
        if data.due_at.utcoffset() is None:
            raise HTTPException(422, "Indique fecha con zona horaria")
        due = int(data.due_at.timestamp())
        if not now < due <= now + MAX_HORIZON:
            raise HTTPException(422, "Fecha fuera del intervalo permitido")
        title = data.title.strip()
        if not title:
            raise HTTPException(422, "Título vacío")
        rid = secrets.token_hex(16)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            count = db.execute(
                "SELECT COUNT(*) FROM initiative_reminders WHERE user_id=? AND state='pending'",
                (uid,),
            ).fetchone()[0]
            if count >= MAX_PENDING:
                raise HTTPException(429, "Demasiados recordatorios pendientes")
            db.execute("INSERT INTO initiative_reminders VALUES (?,?,?,?,?,'pending',?)",
                       (rid, uid, title, data.body.strip(), due, now))
        return rid

    def tick(self, now=None):
        """Atomically materialize due reminders; safe to repeat after a restart."""
        now = int(time.time()) if now is None else now
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("""
                SELECT r.*,a.email FROM initiative_reminders r
                JOIN accounts a ON a.user_id=r.user_id
                WHERE r.state='pending' AND r.due_at<=?
                ORDER BY r.due_at LIMIT 100
            """, (now,)).fetchall()
            delivered = 0
            for row in rows:
                if row["email"].casefold() not in self.accounts.allowed:
                    db.execute("UPDATE initiative_reminders SET state='cancelled' WHERE id=?",
                               (row["id"],))
                    continue
                db.execute("""INSERT OR IGNORE INTO initiative_alerts
                    (id,user_id,title,body,created_at) VALUES (?,?,?,?,?)""",
                    (row["id"], row["user_id"], row["title"], row["body"], now))
                db.execute("UPDATE initiative_reminders SET state='delivered' WHERE id=?", (row["id"],))
                delivered += 1
            return delivered

    def snapshot(self, uid):
        with closing(self.connect()) as db:
            reminders = db.execute("""SELECT id,title,body,due_at,state FROM initiative_reminders
                WHERE user_id=? AND state='pending' ORDER BY due_at LIMIT 100""", (uid,)).fetchall()
            alerts = db.execute("""SELECT id,title,body,created_at,read_at FROM initiative_alerts
                WHERE user_id=? ORDER BY (read_at IS NOT NULL),created_at DESC,id LIMIT 100""", (uid,)).fetchall()
            unread = db.execute("SELECT COUNT(*) FROM initiative_alerts WHERE user_id=? AND read_at IS NULL",
                                (uid,)).fetchone()[0]
        return {"user_id": uid, "reminders": [dict(r) for r in reminders],
                "alerts": [dict(r) for r in alerts], "unread": unread}

    def cancel(self, uid, rid):
        with closing(self.connect()) as db, db:
            return db.execute("""UPDATE initiative_reminders SET state='cancelled'
                WHERE user_id=? AND id=? AND state='pending'""", (uid, rid)).rowcount == 1

    def acknowledge(self, uid, rid):
        with closing(self.connect()) as db, db:
            return db.execute("""UPDATE initiative_alerts SET read_at=COALESCE(read_at,?)
                WHERE user_id=? AND id=?""", (int(time.time()), uid, rid)).rowcount == 1

    async def loop(self):
        while True:
            try:
                # No network requests or model calls. Small bounded SQLite batch.
                await asyncio.to_thread(self.tick)
            except Exception as exc:
                LOG.warning("initiative tick failed: %s", type(exc).__name__)
            await asyncio.sleep(15)

    def start(self):
        if self.accounts.enabled and self.worker is None:
            self.worker = asyncio.create_task(self.loop())
            gmail = getattr(self.accounts, 'gmail', None)
            if gmail is not None:
                gmail.start()

    async def stop(self):
        gmail = getattr(self.accounts, 'gmail', None)
        if gmail is not None:
            await gmail.stop()
        task, self.worker = self.worker, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def install(accounts):
    service = Initiative(accounts)
    app = accounts.app

    @app.get("/account/initiative")
    async def web_snapshot(request: Request):
        return service.snapshot(accounts._user(request)["user_id"])

    @app.get("/device/initiative")
    async def snapshot(request: Request):
        uid = accounts._device_user(request)["user_id"]
        return service.snapshot(uid)

    @app.post("/device/initiative/reminder")
    async def reminder(request: Request, body: ReminderInput):
        uid = accounts._device_user(request)["user_id"]
        return {"user_id": uid, "id": service.create(uid, body)}

    @app.post("/device/initiative/cancel")
    async def cancel(request: Request, body: ItemInput):
        uid = accounts._device_user(request)["user_id"]
        if not service.cancel(uid, body.id):
            raise HTTPException(404, "Recordatorio pendiente no encontrado")
        return {"user_id": uid, "ok": True}

    @app.post("/device/initiative/ack")
    async def acknowledge(request: Request, body: ItemInput):
        uid = accounts._device_user(request)["user_id"]
        if not service.acknowledge(uid, body.id):
            raise HTTPException(404, "Aviso no encontrado")
        return {"user_id": uid, "ok": True}

    return service
