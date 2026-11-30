"""Offline Google OAuth simulations and real SQLite isolation checks."""
import re
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.cloud_accounts import AccountAPI, SESSION_COOKIE, STATE_COOKIE
from backend.api.cloud_gate import CloudGate

ORIGIN = "https://jarvis.example"
TOKEN = "a" * 48


def test_two_accounts(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_CLOUD_MODE", "1")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "fake")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", ORIGIN + "/auth/google/callback")
    monkeypatch.setenv("JARVIS_GOOGLE_ALLOWED_EMAILS", "a@gmail.com,b@gmail.com")
    from backend.brain import manager
    monkeypatch.setattr(manager, "BrainManager", lambda config: object())
    core = FastAPI()
    core.state.settings = SimpleNamespace(data_dir=tmp_path, brain=None, history_limit=20)
    accounts = AccountAPI(core)
    identity = {}
    async def claims(code, verifier):
        assert len(verifier) >= 43
        return dict(identity)
    monkeypatch.setattr(accounts, "_claims", claims)

    @core.get("/chat/history")
    async def legacy_history(user_id: str = "default"):
        return {"user_id": user_id}

    def login(client, sub, email, name):
        start = client.get("/auth/google/start", follow_redirects=False)
        assert start.status_code == 303
        assert "Secure" in start.headers["set-cookie"]
        args = parse_qs(urlsplit(start.headers["location"]).query)
        assert args["code_challenge_method"] == ["S256"]
        identity.update(sub=sub, email=email, email_verified=True,
                        name=name, nonce=args["nonce"][0])
        callback = client.get("/auth/google/callback",
                              params={"state": args["state"][0], "code": "fake"},
                              follow_redirects=False)
        assert callback.status_code == 303, callback.text
        session = client.cookies.get(SESSION_COOKIE)
        # A callback code/state cannot be replayed, even with the cookie restored.
        client.cookies.set(STATE_COOKIE, args["state"][0])
        replay = client.get("/auth/google/callback",
                            params={"state": args["state"][0], "code": "fake"},
                            follow_redirects=False)
        assert replay.status_code == 400
        return client.get("/auth/me").json(), session

    def form_token(client):
        page = client.get("/account/test")
        assert page.status_code == 200
        return re.search(r'name="csrf" value="([a-f0-9]{64})"', page.text).group(1)

    with TestClient(CloudGate(core, TOKEN, accounts=accounts), base_url=ORIGIN) as c:
        assert c.get("/account/test", follow_redirects=False).headers["location"] == "/auth"
        assert c.get("/auth/me").status_code == 401
        assert c.get("/account/memory", headers={"Authorization": "Bearer "+TOKEN}).status_code == 401
        assert c.get("/auth/google/callback?state=fake&code=fake").status_code == 400
        a, a_token = login(c, "id-a", "a@gmail.com", "A")
        assert a["permissions"] == "standard"
        assert "Sin recuerdo guardado" in c.get("/account/test").text
        csrf_a = form_token(c)
        assert c.post("/account/test", data={"value":"Interestelar"}).status_code == 403
        assert c.post("/account/test", headers={"Origin":"null"},
                      data={"value":"Interestelar", "csrf":"bad"}).status_code == 403
        assert c.post("/account/test", headers={"Origin":"https://foreign.example"},
                      data={"value":"Interestelar", "csrf":csrf_a}).status_code == 403
        assert c.post("/account/test", headers={"Origin":"null","Sec-Fetch-Site":"cross-site"},
                      data={"value":"Interestelar", "csrf":csrf_a}).status_code == 403
        assert c.post("/account/test", headers={"Origin":ORIGIN}, data={"value":"<script>","csrf":csrf_a}).status_code == 200
        assert "&lt;script&gt;" in c.get("/account/test").text
        assert "<script>" not in c.get("/account/test").text
        assert c.post("/account/test", headers={"Origin":"null","Sec-Fetch-Site":"same-origin"}, data={"value":"Interestelar","csrf":csrf_a}, follow_redirects=False).status_code == 303
        assert c.post("/account/memory/remember", json={"key":"color","value":"blue"}).status_code == 403
        assert c.post("/account/memory/remember", headers={"Origin":ORIGIN},
                      json={"key":"color","value":"blue"}).status_code == 200
        accounts.runtimes[a["user_id"]][2].add_message(a["user_id"], "user", "private A")
        c.cookies.clear()
        b, b_token = login(c, "id-b", "b@gmail.com", "B")
        assert a["user_id"] != b["user_id"]
        assert "Interestelar" not in c.get("/account/test").text
        assert "Sin recuerdo guardado" in c.get("/account/test").text
        assert c.get("/account/memory", params={"user_id":a["user_id"]}).json()["memories"] == {}
        assert c.get("/account/history", params={"user_id":a["user_id"]}).json()["messages"] == []
        accounts.runtimes[b["user_id"]][2].add_message(b["user_id"], "user", "private B")
        assert c.post("/account/memory/remember", headers={"Origin":ORIGIN},
                      json={"key":"color","value":"red"}).status_code == 200
        assert c.get("/account/memory").json()["memories"] == {"color":"red"}
        csrf_b = form_token(c)
        assert csrf_b != csrf_a
        assert c.post("/account/test", headers={"Origin":"null"},
                      data={"value":"Matrix","csrf":csrf_a}).status_code == 403
        assert c.post("/account/test", data={"value":"Matrix","csrf":csrf_b}).status_code == 200
        assert "Matrix" in c.get("/account/test").text
        assert c.get("/memory/default", headers={}).status_code == 401
        assert c.get("/chat/history", params={"user_id":a["user_id"]},
                     headers={"Authorization":"Bearer "+TOKEN}).status_code == 403
        assert c.get("/account/history").headers["cache-control"] == "no-store"
        assert c.post("/auth/logout", headers={"Origin":ORIGIN}).status_code == 200
        c.cookies.clear()
        c.cookies.set(SESSION_COOKIE, b_token)
        assert c.get("/auth/me").status_code == 401
        c.cookies.clear()
        c.cookies.set(SESSION_COOKIE, a_token)
        assert c.get("/account/memory").json()["memories"] == {"color":"blue","pelicula_favorita":"Interestelar"}
        # Independent databases must expose early history rows as well.
        assert [m["content"] for m in c.get("/account/history").json()["messages"]] == ["private A"]
        assert accounts.runtimes[a["user_id"]][0].query_one("SELECT text FROM messages")["text"] == "private A"
        assert accounts.runtimes[b["user_id"]][0].query_one("SELECT text FROM messages")["text"] == "private B"
        c.cookies.clear()
        again, _ = login(c, "id-a", "a@gmail.com", "Changed name")
        assert again["user_id"] == a["user_id"]
        assert again["display_name"] == "A"
        assert c.get("/account/memory").json()["memories"] == {"color":"blue","pelicula_favorita":"Interestelar"}
        assert (tmp_path / "accounts" / a["user_id"] / "jarvis.db").is_file()
        assert (tmp_path / "accounts" / b["user_id"] / "jarvis.db").is_file()
        # Device credentials are independent from browser and legacy credentials.
        def device_form(action):
            page = c.get("/account/devices")
            csrf = re.search(r'name="csrf" value="([a-f0-9]{64})"', page.text).group(1)
            return c.post("/account/devices", headers={"Origin":"null","Sec-Fetch-Site":"same-origin"},
                          data={"csrf":csrf,"action":action})

        assert c.get("/device/me", headers={"Authorization":"Bearer "+TOKEN}).status_code == 401
        assert c.get("/device/me").status_code == 401
        assert c.post("/account/devices", data={"action":"generate"}).status_code == 403
        generated = device_form("generate")
        assert generated.status_code == 200
        code = re.search(r'<strong>([A-Za-z0-9_-]{43})</strong>', generated.text).group(1)
        pair = c.post("/device/pair", json={"code":code,"name":"OMEN"})
        assert pair.status_code == 200, pair.text
        device = pair.json()
        assert device["user_id"] == a["user_id"]
        assert c.post("/device/pair", json={"code":code,"name":"replay"}).status_code == 401
        headers = {"Authorization":"Bearer "+device["device_token"]}
        c.cookies.clear()
        assert c.get("/device/me", headers=headers).json()["user_id"] == a["user_id"]
        assert c.get("/device/memory", params={"user_id":b["user_id"]}, headers=headers).json()["memories"] == {
            "color":"blue","pelicula_favorita":"Interestelar"}
        assert c.get("/account/memory", headers=headers).status_code == 401
        assert c.get("/memory/default", headers=headers).status_code == 401
        payload = {"message":"Qué recuerdas sobre pelicula_favorita", "user_id":b["user_id"]}
        assert c.post("/device/chat/stream", json=payload).status_code == 401
        assert c.post("/device/chat/stream", headers={"Authorization":"Bearer "+TOKEN}, json=payload).status_code == 401
        result = c.post("/device/chat/stream", headers=headers, json=payload)
        assert result.status_code == 200, result.text
        assert result.headers["content-type"].startswith("application/x-ndjson")
        events = [json.loads(line) for line in result.text.splitlines()]
        assert events[-1]["type"] == "done", events
        assert events[-1]["provider"] == "memory"
        assert events[-1]["reply"] == "Interestelar"
        assert all(e["user_id"] == a["user_id"] for e in events)
        assert [m["content"] for m in accounts.runtimes[b["user_id"]][2].list_messages(b["user_id"])] == ["private B"]
        assert accounts.runtimes[a["user_id"]][2].list_messages(a["user_id"])[-1]["content"] == "Interestelar"
        assert c.get("/device/snapshot").status_code == 401
        assert c.get("/device/snapshot", headers={"Authorization":"Bearer "+TOKEN}).status_code == 401
        snap = c.get("/device/snapshot", headers=headers, params={"user_id":b["user_id"]})
        assert snap.status_code == 200
        assert snap.headers["cache-control"] == "no-store"
        snapshot = snap.json()
        assert snapshot["user_id"] == a["user_id"]
        assert snapshot["email"] == "a@gmail.com"
        assert snapshot["display_name"] == "A"
        assert snapshot["device_name"] == "OMEN"
        assert snapshot["memories"]["pelicula_favorita"] == "Interestelar"
        assert "private B" not in str(snapshot)
        assert snapshot["messages"][-1]["content"] == "Interestelar"
        migration = {
            "expected_user_id": a["user_id"],
            "preferences": {"color":"overwrite forbidden","new_pref":"blue"},
            "memories": [
                {"key":"test_migrated","value":"a confirmed fact","category":"fact",
                 "status":"approved","source":"explicit","confidence":0.9,
                 "created_at":"2026-01-01","updated_at":"2026-01-01"},
                {"key":"test_pending","value":"not confirmed","category":"note",
                 "status":"pending","source":"inferred","confidence":0.5,
                 "created_at":"2026-01-01","updated_at":"2026-01-01"},
            ],
        }
        path = "/device/memory/import"
        assert c.post(path,json=migration).status_code == 401
        assert c.post(path,headers={"Authorization":"Bearer "+TOKEN},json=migration).status_code == 401
        assert c.post(path,headers=headers,json={**migration,"expected_user_id":b["user_id"]}).status_code == 403
        assert c.post(path,headers=headers,json={**migration,"memories":[{**migration["memories"][0],"owner_id":b["user_id"]}]}).status_code == 422
        imported = c.post(path,headers=headers,json=migration)
        assert imported.status_code == 200, imported.text
        result = imported.json()
        assert result["memories_added"] == 2 and result["preferences_added"] == 1
        assert result["preferences_existing"] == 1
        import sqlite3
        from contextlib import closing
        backup = tmp_path / "accounts" / a["user_id"] / "backups" / (result["backup_id"]+".db")
        with closing(sqlite3.connect(backup)) as saved:
            assert saved.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert saved.execute("SELECT COUNT(*) FROM memories WHERE key='test_migrated'").fetchone()[0] == 0
        again = c.post(path,headers=headers,json=migration).json()
        assert again["memories_added"] == 0 and again["preferences_added"] == 0
        imported_snap = c.get("/device/snapshot",headers=headers).json()
        assert imported_snap["memories"]["color"] == "blue"
        assert imported_snap["memories"]["new_pref"] == "blue"
        assert {i["key"]:i["status"] for i in imported_snap["items"]}["test_pending"] == "pending"
        assert accounts.runtimes[b["user_id"]][2].list_memories(b["user_id"],shared=False)["color"] == "red"



        # Normal conversation must use the account runtime and its own identity.
        async def fake_stream(uid, message, **kwargs):
            assert uid == a["user_id"]
            assert kwargs["allow_shared_memory"] is False
            assert kwargs["user_name"] == "A"
            yield {"type":"fragment","text":"Hola"}
            yield {"type":"done","reply":"Hola","provider":"groq","stats":{}}
        monkeypatch.setattr(accounts.runtimes[a["user_id"]][5], "chat_stream", fake_stream)
        response = c.post("/device/chat/stream", headers=headers, json={"message":"hola"})
        assert [json.loads(line)["type"] for line in response.text.splitlines()] == ["fragment","done"]
        c.cookies.set(SESSION_COOKIE, a_token)
        assert device_form("revoke").status_code == 200
        assert c.get("/device/me", headers=headers).status_code == 401
        assert c.post("/device/chat/stream", headers=headers, json=payload).status_code == 401
        assert c.get("/device/snapshot", headers=headers).status_code == 401
        assert c.post("/device/memory/import", headers=headers, json=migration).status_code == 401



def test_disabled_without_allowlist(monkeypatch):
    monkeypatch.delenv("JARVIS_GOOGLE_ALLOWED_EMAILS", raising=False)
    accounts = AccountAPI(FastAPI())
    assert not accounts.enabled
    with TestClient(CloudGate(FastAPI(), TOKEN, accounts=accounts)) as c:
        assert c.get("/auth").status_code == 503
        assert c.get("/health").json()["ok"] is True


def test_mobile_google_exchange(tmp_path, monkeypatch):
    import base64
    import hashlib
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "fake")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", ORIGIN + "/auth/google/callback")
    monkeypatch.setenv("JARVIS_GOOGLE_ALLOWED_EMAILS", "a@gmail.com")
    from backend.brain import manager
    monkeypatch.setattr(manager, "BrainManager", lambda config: object())
    core = FastAPI()
    core.state.settings = SimpleNamespace(data_dir=tmp_path, brain=None, history_limit=20)
    accounts = AccountAPI(core)
    identity = {}
    async def claims(code, verifier):
        return dict(identity)
    monkeypatch.setattr(accounts, "_claims", claims)
    verifier = "v"*43
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    app_state = "s"*43
    with TestClient(CloudGate(core, TOKEN, accounts=accounts), base_url=ORIGIN) as c:
        assert c.get("/auth/mobile/status").json()["available"]
        assert c.get("/auth/mobile/start").status_code == 400
        start = c.get("/auth/mobile/start",params={"challenge":challenge,"app_state":app_state},follow_redirects=False)
        args = parse_qs(urlsplit(start.headers["location"]).query)
        identity.update(sub="id-a",email="a@gmail.com",email_verified=True,name="A",nonce=args["nonce"][0])
        cb = c.get("/auth/google/callback",params={"state":args["state"][0],"code":"fake"},follow_redirects=False)
        assert cb.status_code == 303, cb.text
        callback = urlsplit(cb.headers["location"])
        assert callback.scheme == "cl.jarvis.personal.mobile" and callback.netloc == "oauth"
        result = parse_qs(callback.query)
        assert result["state"] == [app_state]
        assert c.cookies.get(SESSION_COOKIE) is None
        code = result["code"][0]
        assert c.post("/auth/mobile/exchange",json={"code":code,"verifier":"x"*43}).status_code == 401
        r = c.post("/auth/mobile/exchange",json={"code":code,"verifier":verifier})
        assert r.status_code == 200, r.text
        data = r.json()
        assert c.post("/auth/mobile/exchange",json={"code":code,"verifier":verifier}).status_code == 401
        h = {"Authorization":"Bearer "+data["device_token"]}
        assert c.get("/device/snapshot",headers=h).json()["user_id"] == data["user_id"]
        assert c.get("/auth/me",headers=h).status_code == 401
