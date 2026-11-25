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


def test_local_currency_query_and_explicit_foreign_country():
    from backend.brain.web import _search_query
    q, local = _search_query("¿Cuál es el precio del dólar hoy?")
    assert local and "Chile USD CLP" in q
    q, local = _search_query("Precio del dólar hoy en México")
    assert not local and "Chile" not in q


def test_public_club_and_typo_normalization():
    from backend.brain.web import _search_query
    assert wants_web("Qué sabes del club Cobre Loa?")
    assert "Cobreloa" in _search_query("Qué sabes del club Cobre Loa?")[0]
    assert _search_query("buca en internet las noticias de Chile hoy")[0] == "las noticias de Chile hoy"


def test_news_today_excludes_old_and_foreign():
    from datetime import date
    from backend.brain.web import _relevant_sources
    rows = [
        {"title": "Chile hoy", "excerpt": "Actualidad", "url": "https://a.cl/1", "published": "2026-11-25"},
        {"title": "Chile antes", "excerpt": "Antigua", "url": "https://a.cl/2", "published": "2026-11-04"},
        {"title": "Perú hoy", "excerpt": "Noticia", "url": "https://b.pe/1", "published": "2026-11-25"},
    ]
    result = _relevant_sources(rows, "noticias Chile hoy", news=True, local_fx=False, limit=6, today=date(2026, 11, 25))
    assert [r["title"] for r in result] == ["Chile hoy"]


def test_currency_filters_foreign_only_results():
    from backend.brain.web import _relevant_sources
    rows = [
        {"title": "Dólar México", "excerpt": "MXN", "url": "https://a.mx/1", "published": ""},
        {"title": "Dólar Chile", "excerpt": "CLP", "url": "https://b.cl/1", "published": ""},
    ]
    assert _relevant_sources(rows, "dólar hoy", news=False, local_fx=True, limit=6) == rows[1:]


def test_false_refusal_uses_evidence_fallback():
    class Brain:
        private_mode = False

        async def generate(self, *args, **kwargs):
            return "No puedo proporcionar noticias en tiempo real.", "ollama"

    result = {"ok": True, "retrieved_at": "2026-11-25T00:00:00Z",
              "sources": [{"title": "A", "url": "https://example.org/a",
                           "excerpt": "Evidence", "published": ""}]}
    with patch("backend.brain.web.search_web", return_value=result):
        spoken, full = asyncio.run(research("Noticias hoy", Brain()))
    assert "Evidence" in spoken and "No puedo" not in spoken
