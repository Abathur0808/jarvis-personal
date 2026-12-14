import asyncio
import socket
from email.message import Message
from unittest.mock import AsyncMock, Mock

import pytest

from backend.brain import page_reader, web
from backend.computer import actions
from backend.computer import browser_steps as steps


class Surface(steps.VisibleBrowser):
    def __init__(self, *args):
        self.path = "/direct/t/123/"
        self.origin = "https://www.instagram.com"
        self.value = ""
        self.clicks = 0
        self.allowed = lambda: True

    def current(self):
        return self.origin + self.path

    def call(self, *args, **kwargs):
        if args[:2] == ("get", "count"):
            return "1"
        if args[:2] == ("get", "text"):
            return self.value
        if args[0] == "fill":
            self.value = args[-1]
            return ""
        raise AssertionError(args)

    def confirm_message(self, path, message, *, before=None):
        if before is None:
            self.clicks += 1
            self.value = ""
            return {"state": "clicked", "before": 0}
        return {"state": "observed"}


@pytest.fixture
def voice(monkeypatch):
    surface = Surface()
    monkeypatch.setattr(actions, "VisibleBrowser", lambda *args: surface)
    router = actions.VoiceActions()

    def say(text, user="u", thread="t", allow=True):
        return router.run(user, thread, text, lambda: allow)

    return surface, say


def test_same_draft_and_conversation_required(voice):
    surface, say = voice
    say("Prepara un borrador en Instagram Hola, ¿cómo estás?")
    assert surface.value == "Hola, ¿cómo estás?" and surface.clicks == 0
    say(steps._SEND, user="other")
    say(steps._SEND, thread="other")
    assert surface.clicks == 0
    assert "mostró" in say(steps._SEND)
    say(steps._SEND)
    assert surface.clicks == 1


@pytest.mark.parametrize("change", ["path", "value", "origin", "cancel"])
def test_confirmation_is_consumed_on_change(voice, change):
    surface, say = voice
    say("Prepara un borrador en Instagram, Texto ORIGINAL")
    if change == "cancel":
        say(steps._CANCEL)
    else:
        setattr(surface, change, {"path": "/direct/t/456/", "value": "otro", "origin": "https://otro.test"}[change])
    say(steps._SEND)
    say(steps._SEND)
    assert surface.clicks == 0


def test_protect_existing_draft_and_private_mode(voice):
    surface, say = voice
    surface.value = "mío"
    assert "Ya hay un borrador" in say("Redacta un borrador en Instagram: Otro")
    assert surface.value == "mío"
    say("prepara un borrador en Instagram: otro", allow=False)
    assert surface.clicks == 0
    assert steps.session("u") != steps.session("u", True) != steps.session("v", True)


def test_links_use_fresh_unique_name():
    b = Surface()
    b.current = lambda: "https://example.com/articulo"
    b.call = Mock(side_effect=['- link "Notas" [ref=e1]\n- link "Notas" [ref=e2]'])
    assert "una sola vez" in b.public_step("sigue el enlace notas", actions.normalize)
    b.call = Mock(side_effect=['- link "Fuente" [ref=e2]', "/articulo", ""])
    assert "example.com" in b.public_step("sigue el enlace fuente", actions.normalize)
    assert b.call.call_args_list[-1].args == ("open", "https://example.com/articulo")


def test_open_profile_and_login_handoff():
    b = Surface()
    b.path = "/accounts/login/"
    b.call = Mock()
    reply = b.instagram("abre @diego en Instagram", "abre @diego en instagram", {}, ("u", "t"))
    assert "Completa el acceso" in reply
    assert b.call.call_args.args == ("open", "https://www.instagram.com/diego/")


def test_html_reader_uses_paragraphs_only(monkeypatch):
    passage = "Este es un párrafo suficientemente extenso para estudiar las fuentes con JARVIS."
    html = ("<nav><p>" + passage + "</p></nav><p>" + passage + "</p>").encode()
    resp = Mock(status=200, headers=Message())
    resp.headers["Content-Type"] = "text/html; charset=utf-8"
    resp.read1.side_effect = [html, b""]
    conn = Mock()
    conn.getresponse.return_value = resp
    monkeypatch.setattr(page_reader, "PublicHTTPS", Mock(return_value=conn))
    assert page_reader.read_passage("https://example.cl/nota") == passage
    assert not page_reader.read_passage("file:///a")
    conn.close.assert_called_once()


@pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "::1", "10.2.1.1"])
def test_non_public_address_is_rejected(monkeypatch, address):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", (address, 443))])
    with pytest.raises(ValueError):
        page_reader.public_endpoint("example.org")


def test_deep_research_passages_and_source_provenance(monkeypatch):
    result = {"ok": True, "retrieved_at": "today", "sources": [
        {"title": "Sitio", "excerpt": "Titular", "url": "https://example.cl/", "published": ""}]}
    monkeypatch.setattr(web, "search_web", lambda *a, **k: result)
    monkeypatch.setattr(page_reader, "read_passage", lambda url: "Información de la página")
    brain = Mock(private_mode=False)
    brain.generate = AsyncMock(return_value=("Respuesta", "groq"))
    assert web.wants_web("Investiga a fondo las mareas")
    _, full = asyncio.run(web.research("Investiga a fondo las mareas", brain, read_pages=True))
    assert "pasajes leídos: 1" in full and "https://example.cl/" in full
    assert "Información de la página" in str(brain.generate.call_args)


def test_deep_research_private_mode_skips_read(monkeypatch):
    fetch = Mock(side_effect=AssertionError)
    monkeypatch.setattr(page_reader, "read_passage", fetch)
    asyncio.run(web.research("investiga a fondo JARVIS", Mock(private_mode=True), private=True, read_pages=True))
    fetch.assert_not_called()


def test_paired_desktop_routes_explicit_research_and_social_controls_locally(settings, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.api import main

    app = main.create_app(settings)
    app.state.brain = Mock(private_mode=False)
    app.state.profiles = Mock()
    app.state.profiles.ensure.return_value.is_minor = False
    app.state.memory = Mock()
    app.state.voice = None
    app.state.cloud_client = Mock()
    app.state.cloud_client.chat = AsyncMock(return_value={"reply": "Cloud", "provider": "cloud"})
    research = AsyncMock(return_value=("Resumen", "Resumen y enlaces"))
    monkeypatch.setattr(main, "research", research)
    client = TestClient(app)
    try:
        response = client.post("/chat", json={"message": "Investiga a fondo Cobreloa"})
        assert response.json()["reply"] == "Resumen y enlaces"
        assert research.await_args.kwargs["read_pages"] is True
        assert app.state.cloud_last_route == "local"
        response = client.post("/chat", json={"message": "Abre mis mensajes de Instagram"})
        assert "voz" in response.json()["reply"]
        app.state.cloud_client.chat.assert_not_awaited()
        response = client.post("/chat", json={"message": "Hola"})
        assert response.json()["reply"] == "Cloud"
        app.state.cloud_client.chat.assert_awaited_once()
    finally:
        client.close()
