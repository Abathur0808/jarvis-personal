from contextlib import closing
from datetime import datetime, timezone
import sqlite3

import pytest
from fastapi import HTTPException
from backend.api.cloud_initiative import Initiative, ReminderInput


class Accounts:
    enabled = True
    allowed = {"a@example.test", "b@example.test"}

    def __init__(self, path):
        self.path = path
        with closing(self._connect()) as db, db:
            db.executemany("INSERT INTO accounts VALUES (?,?)",
                           [("a", "a@example.test"), ("b", "b@example.test")])

    def _connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE IF NOT EXISTS accounts(user_id TEXT PRIMARY KEY,email TEXT)")
        return db


def test_due_once_and_restart(tmp_path):
    accounts = Accounts(tmp_path / "test.db")
    first = Initiative(accounts)
    data = ReminderInput(title="Reunión", due_at=datetime.fromtimestamp(1200, timezone.utc))
    rid = first.create("a", data, now=1000)
    assert first.tick(now=1199) == 0
    assert first.snapshot("a")["unread"] == 0
    assert first.tick(now=1200) == 1
    resumed = Initiative(accounts)
    assert resumed.tick(now=1300) == 0
    assert resumed.snapshot("a")["alerts"][0]["id"] == rid
    assert resumed.snapshot("b")["alerts"] == []
    assert not resumed.acknowledge("b", rid)
    assert resumed.acknowledge("a", rid)
    assert resumed.snapshot("a")["unread"] == 0


def test_cancel_and_revoke(tmp_path):
    accounts = Accounts(tmp_path / "test.db")
    service = Initiative(accounts)
    data = ReminderInput(title="Revisión", due_at=datetime.fromtimestamp(1200, timezone.utc))
    rid = service.create("a", data, now=1000)
    assert not service.cancel("b", rid)
    assert service.cancel("a", rid)
    service.create("b", data, now=1000)
    accounts.allowed = {"a@example.test"}
    assert service.tick(now=1200) == 0
    assert not service.snapshot("a")["alerts"]
    assert not service.snapshot("b")["alerts"]


def test_requires_timezone_and_future_date(tmp_path):
    service = Initiative(Accounts(tmp_path / "test.db"))
    with pytest.raises(HTTPException):
        service.create("a", ReminderInput(title="A", due_at=datetime(2027,1,1)), now=1000)
    with pytest.raises(HTTPException):
        service.create("a", ReminderInput(title="A", due_at=datetime.fromtimestamp(999,timezone.utc)), now=1000)
