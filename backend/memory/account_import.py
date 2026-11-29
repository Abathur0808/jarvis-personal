"""Bounded, insert-only import into an authenticated account database."""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class MemoryRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=1000)
    value: str = Field(min_length=1, max_length=16000)
    category: Literal["preference","project","goal","fact","note"]
    confidence: float = Field(ge=0, le=1)
    status: Literal["pending","approved","rejected","conflict","superseded"]
    source: Literal["explicit","inferred","manual","llm"]
    created_at: str = Field(max_length=80)
    updated_at: str = Field(max_length=80)
    kind: str | None = Field(default=None, max_length=80)
    importance: str | None = Field(default=None, max_length=80)
    epistemic: str | None = Field(default=None, max_length=80)
    valid_from: str | None = Field(default=None, max_length=80)
    valid_to: str | None = Field(default=None, max_length=80)
    last_confirmed_at: str | None = Field(default=None, max_length=80)
    archived_at: str | None = Field(default=None, max_length=80)


class ImportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_user_id: str = Field(pattern=r"^g_[a-f0-9]{64}$")
    memories: list[MemoryRow] = Field(max_length=500)
    preferences: dict[str, Any] = Field(max_length=500)


def import_memory(db_path: Path, uid: str, payload: ImportInput) -> dict:
    if payload.expected_user_id != uid:
        raise ValueError("Account mismatch")
    # Separate connection; one transaction for the entire import.
    with closing(sqlite3.connect(str(db_path), timeout=5)) as db:
        db.execute("PRAGMA busy_timeout=5000")
        # Back up the existing account before any writes, including WAL data.
        folder = db_path.parent / "backups"
        folder.mkdir(mode=0o700, exist_ok=True)
        backup_id = "pre-import-" + uuid.uuid4().hex
        target = folder / (backup_id + ".db")
        with closing(sqlite3.connect(str(target))) as dst:
            db.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Backup integrity failure")
        counts = {"memories_added":0,"memories_existing":0,
                  "preferences_added":0,"preferences_existing":0}
        fields = tuple(MemoryRow.model_fields)
        with db:
            db.execute("BEGIN IMMEDIATE")
            for row in payload.memories:
                values = row.model_dump()
                cols = ("owner_id", "scope") + fields
                sql = ("INSERT INTO memories (" + ",".join(cols) + ") VALUES ("
                       + ",".join("?" for _ in cols) + ") "
                       "ON CONFLICT(owner_id,scope,key) DO NOTHING")
                cur = db.execute(sql, (uid,"private") + tuple(values[k] for k in fields))
                counts["memories_added" if cur.rowcount else "memories_existing"] += 1
                if cur.rowcount:
                    db.execute("INSERT INTO memory_events (memory_id,owner_id,event,actor,detail) VALUES (?,?,?,?,?)",
                               (cur.lastrowid,uid,"imported","device",json.dumps({"source":"local_backup"})))
            for key, value in payload.preferences.items():
                if not key or len(key)>1000:
                    raise ValueError("Invalid preference key")
                cur = db.execute("INSERT INTO kv_store (namespace,key,value_json) VALUES (?,?,?) "
                                 "ON CONFLICT(namespace,key) DO NOTHING",
                                 ("user:"+uid,key,json.dumps(value,ensure_ascii=False,allow_nan=False)))
                counts["preferences_added" if cur.rowcount else "preferences_existing"] += 1
        return {"user_id":uid, "backup_id":backup_id, **counts}
