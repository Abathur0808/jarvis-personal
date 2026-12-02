"""Pruebas de la barrera cloud sin hardware ni claves de proveedores."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.cloud_gate import CloudGate

TOKEN = "a" * 48


def test_cloud_gate():
    core = FastAPI()

    @core.post("/chat")
    def chat():
        return {"reply": "test"}

    @core.post("/chat/stream")
    def stream():
        return {"type": "done"}

    @core.post("/tools/shutdown/run")
    def tool():
        raise AssertionError("Una ruta local no debe alcanzarse")

    with TestClient(CloudGate(core, TOKEN)) as client:
        assert client.get("/health").json() == {"ok": True, "mode": "cloud"}
        assert client.post("/chat").status_code == 401
        assert client.post("/chat", headers={"Authorization": "Bearer wrong"}).status_code == 401
        headers = {"Authorization": "Bearer " + TOKEN}
        response = client.post("/chat", headers=headers)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert client.post("/tools/shutdown/run", headers=headers).status_code == 404
        assert client.get("/docs", headers=headers).status_code == 404
        assert client.post("/chat/stream").status_code == 401
        stream = client.post("/chat/stream", headers=headers)
        assert stream.status_code == 200
        assert stream.headers["cache-control"] == "no-store"
        assert client.get("/chat/stream", headers=headers).status_code == 404


def test_token_required():
    with pytest.raises(RuntimeError):
        CloudGate(FastAPI(), "")


def test_gmail_portal_referrer_policy():
    class Accounts:
        ROUTES = {("GET", "/account/gmail"), ("GET", "/auth/gmail/callback")}
        app = FastAPI()

        def close(self):
            pass

    accounts = Accounts()

    @accounts.app.get("/account/gmail")
    @accounts.app.get("/auth/gmail/callback")
    def page():
        return {"ok": True}

    with TestClient(CloudGate(FastAPI(), TOKEN, accounts)) as client:
        portal = client.get("/account/gmail")
        assert portal.headers["referrer-policy"] == "same-origin"
        assert "form-action 'self'" in portal.headers["content-security-policy"]
        assert portal.headers["cache-control"] == "no-store"
        assert client.get("/auth/gmail/callback").headers["referrer-policy"] == "no-referrer"
