import asyncio
from unittest.mock import patch

from backend.brain.web import wants_web, search_web, research, _sources


def test_routing_preserves_normal_conversation():
    for q in ("Hola", "Qué hora es", "Cuéntame un chiste", "Abre Opera y busca noticias"):
        assert not wants_web(q)
    for q in ("Busca en internet Python", "Noticias de Chile hoy", "Precio del dólar hoy"):
        assert wants_web(q)


def test_private_search_never_contacts_provider():
    with patch("backend.brain.web.httpx.Client", side_effect=AssertionError):
        assert not search_web("noticias", private=True)["ok"]
        assert not search_web("busca mi contraseña")["ok"]


def test_normalize_dedup_and_unsafe_scheme():
    rows = [{"title": "A", "href": "https://example.org/a", "body": "Evidence"},
            {"title": "A", "href": "https://example.org/a", "body": "Duplicate"},
            {"title": "B", "href": "file:///secret", "body": "No"}]
    assert len(_sources(rows, 6)) == 1


def test_research_preserves_links_and_spoken_result():
    class Brain:
        private_mode = False

        async def generate(self, *args, **kwargs):
            return "Señor, según la fuente 1, hay evidencia.", "gemini"

    result = {"ok": True, "retrieved_at": "2026-11-25T00:00:00Z",
              "sources": [{"title": "A", "url": "https://example.org/a",
                           "excerpt": "Evidence", "published": ""}]}
    with patch("backend.brain.web.search_web", return_value=result):
        spoken, full = asyncio.run(research("Noticias hoy", Brain()))
    assert "https://" not in spoken
    assert "https://example.org/a" in full


def test_failure_does_not_ask_model_to_invent():
    class Brain:
        async def generate(self, *args, **kwargs):
            raise AssertionError("must not generate")

    with patch("backend.brain.web.search_web", return_value={"ok": False, "error": "offline"}):
        spoken, full = asyncio.run(research("Noticias hoy", Brain()))
    assert spoken == full and "no pude verificar" in full
