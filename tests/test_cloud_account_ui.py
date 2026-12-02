"""The account UI must never disclose credentials or silently use local history."""
import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.brain.cloud_client import CloudChatClient, CloudRequestError

ORIGIN = "https://jarvis-personal.chilecentral.cloudapp.azure.com"
ACCOUNT = "g_" + "a"*64
TOKEN = "d_" + "b"*43
SNAPSHOT = {"user_id":ACCOUNT,"email":"a@example.com","display_name":"A",
            "device_name":"OMEN","messages":[],"memories":{"movie":"Interestelar"},"items":[]}


def test_snapshot_transport():
    def handle(req):
        assert str(req.url) == ORIGIN + "/device/snapshot"
        assert req.headers["authorization"] == "Bearer " + TOKEN
        return httpx.Response(200,json={**SNAPSHOT,"token":TOKEN})
    client = CloudChatClient(ORIGIN,TOKEN,account_id=ACCOUNT,transport=httpx.MockTransport(handle))
    assert asyncio.run(client.account_snapshot()) == SNAPSHOT


def test_snapshot_rejects_other_identity():
    client = CloudChatClient(ORIGIN,TOKEN,account_id=ACCOUNT,transport=httpx.MockTransport(
        lambda req:httpx.Response(200,json={**SNAPSHOT,"user_id":"g_"+"c"*64})))
    with pytest.raises(CloudRequestError):
        asyncio.run(client.account_snapshot())


def test_local_account_privacy_and_host_guard(settings):
    app = create_app(settings)
    class Fake:
        account_id = ACCOUNT
        calls = 0
        async def account_snapshot(self):
            self.calls += 1
            return SNAPSHOT
    remote = Fake()
    app.state.cloud_client = remote
    app.state.brain = SimpleNamespace(private_mode=False)
    app.state.voice = None
    headers = {"X-JARVIS-UI":"1"}
    # No lifespan: the fake account never opens audio devices or network sockets.
    with httpx.Client() as unused:
        c = TestClient(app,base_url="http://127.0.0.1:47821")
        assert c.get("/cloud/account").status_code == 403
        assert c.get("/cloud/account",headers={**headers,"Host":"foreign.example"}).status_code == 403
        assert c.get("/cloud/account",headers={**headers,"Origin":"http://foreign.example"}).status_code == 403
        assert remote.calls == 0
        r = c.get("/cloud/account",headers=headers)
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-store"
        assert r.json() == {"linked":True,"state":"connected",**SNAPSHOT}
        app.state.brain.private_mode = True
        assert c.get("/cloud/account",headers=headers).json() == {"linked":True,"state":"private"}
        assert remote.calls == 1
        app.state.brain.private_mode = False
        app.state.cloud_client = None
        assert c.get("/cloud/account",headers=headers).json() == {"linked":False,"state":"disabled"}
        c.close()
