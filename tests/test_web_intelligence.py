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


def test_chilean_voice_variants_route_public_research():
    assert wants_web("Que sabrís del club Cobre Loa.")
    assert wants_web("Que sabes del equipo de fútbol")
    assert not wants_web("Qué sabes de mí")
    assert not wants_web("Abre Opera y busca noticias")


def test_news_retry_keeps_strict_date_filter():
    from backend.brain.web import _news_queries
    q = "cuáles son las noticias más importantes de Chile hoy?"
    assert _news_queries(q, q) == [("noticias Chile hoy", "d"), ("noticias Chile hoy", "w")]


def test_news_second_attempt_uses_real_today_only():
    import os
    import sys
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    from unittest.mock import Mock
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo(os.getenv("JARVIS_CLOUD_TIMEZONE", "America/Santiago"))).date()
    old = {"title": "Chile ayer", "url": "https://example.cl/old",
           "body": "old evidence", "date": (today - timedelta(days=1)).isoformat()}
    new = {"title": "Chile hoy", "url": "https://example.cl/new",
           "body": "new evidence", "date": today.isoformat()}
    engine = Mock()
    engine.news.side_effect = [[old], [old, new]]
    with patch.dict(os.environ, {"JARVIS_SEARXNG_URL": ""}), patch.dict(sys.modules, {"ddgs": SimpleNamespace(DDGS=lambda **kw: engine)}):
        result = search_web("cuáles son las noticias más importantes de Chile hoy?", news=True)
    assert result["ok"]
    assert [r["title"] for r in result["sources"]] == ["Chile hoy"]
    assert engine.news.call_count == 2
    assert engine.news.call_args_list[0].kwargs["timelimit"] == "d"
    assert engine.news.call_args_list[1].kwargs["timelimit"] == "w"


def test_singular_news_routes_to_web():
    assert wants_web("cuál es la noticia más importante de Chile hoy?")


def test_search_retries_transient_ddgs_failure():
    import os
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock
    engine = Mock()
    engine.text.side_effect = [TimeoutError(), [{"title": "Cobreloa", "href": "https://cobreloa.cl/", "body": "Club chileno"}]]
    with patch.dict(os.environ, {"JARVIS_SEARXNG_URL": ""}), patch.dict(sys.modules, {"ddgs": SimpleNamespace(DDGS=lambda **kw: engine)}):
        result = search_web("Qué sabes del club Cobre Loa?")
    assert result["ok"]
    assert engine.text.call_count == 2
    assert engine.text.call_args.args[0] == "club Cobreloa"


def test_search_failure_reports_safe_error_type():
    import os
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock
    engine = Mock()
    engine.text.side_effect = TimeoutError("do not expose this detail")
    with patch.dict(os.environ, {"JARVIS_SEARXNG_URL": ""}), patch.dict(sys.modules, {"ddgs": SimpleNamespace(DDGS=lambda **kw: engine)}):
        result = search_web("Cobreloa")
    assert not result["ok"]
    assert result["error_type"] == "TimeoutError"
    assert "do not expose" not in str(result)
    assert engine.text.call_count == 2


def test_registry_only_uses_available_backends(monkeypatch):
    import sys
    from types import SimpleNamespace
    from backend.brain.web import _ddgs_backends
    monkeypatch.setitem(sys.modules, "ddgs.engines", SimpleNamespace(ENGINES={"text":{"yahoo":object()}, "news":{"yahoo":object()}}))
    assert _ddgs_backends(False)==["yahoo","auto"]
    assert _ddgs_backends(True)==["yahoo","auto"]


def test_searx_failure_falls_back_to_ddgs(monkeypatch):
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock
    monkeypatch.setenv("JARVIS_SEARXNG_URL","http://127.0.0.1:8080")
    engine=Mock()
    engine.text.return_value=[{"title":"Cobreloa","href":"https://cobreloa.cl/","body":"Club chileno"}]
    monkeypatch.setitem(sys.modules,"ddgs",SimpleNamespace(DDGS=lambda **kw:engine))
    monkeypatch.setitem(sys.modules,"ddgs.engines",SimpleNamespace(ENGINES={"text":{"yahoo":object()}}))
    with patch("backend.brain.web.httpx.Client",side_effect=TimeoutError):
        result=search_web("Cobreloa")
    assert result["ok"] and result["provider"]=="ddgs" and result["backend"]=="yahoo"
    assert engine.text.call_args.kwargs["backend"]=="yahoo"


def test_research_returns_real_failure_outcome():
    from backend.brain.web import research_with_status
    with patch("backend.brain.web.search_web",return_value={"ok":False,"error":"offline","outcome":"provider"}):
        spoken,full,outcome=asyncio.run(research_with_status("Cobreloa",object()))
    assert spoken==full and outcome=="provider"


def test_rss_news_independent_fallback(monkeypatch):
    import sys
    from types import SimpleNamespace
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from unittest.mock import Mock
    today = datetime.now(ZoneInfo("America/Santiago")).date().isoformat()
    monkeypatch.setenv("JARVIS_CLOUD_TIMEZONE","America/Santiago")
    monkeypatch.setenv("JARVIS_SEARXNG_URL","")
    engine = Mock()
    engine.news.side_effect = RuntimeError("offline")
    monkeypatch.setitem(sys.modules,"ddgs",SimpleNamespace(DDGS=lambda **kw:engine))
    monkeypatch.setitem(sys.modules,"ddgs.engines",SimpleNamespace(ENGINES={"news":{"yahoo":object(),"bing":object()}}))
    rows = [{"title":"Titular actual","url":"https://news.google.com/rss/articles/example","body":"Titular solamente","date":today,"publisher_url":"https://example.cl"}]
    with patch("backend.brain.web._google_news_rss",return_value=rows) as rss:
        result = search_web("noticias de Chile hoy",news=True)
    assert result["ok"] and result["provider"]=="google_news_rss"
    assert engine.news.call_count==2 and rss.call_count==1
    assert result["sources"][0]["title"]=="Titular actual"


def test_rss_date_and_country_filter_remain_strict():
    from datetime import date
    from backend.brain.web import _relevant_sources
    rows = [{"title":"Titular antiguo","url":"https://news.google.com/a","excerpt":"Titular","published":"2026-12-02","publisher_url":"https://example.cl"},
            {"title":"Titular extranjero","url":"https://news.google.com/b","excerpt":"Titular","published":"2026-12-03","publisher_url":"https://example.pe"},
            {"title":"Titular actual","url":"https://news.google.com/c","excerpt":"Titular","published":"2026-12-03","publisher_url":"https://example.cl"}]
    assert _relevant_sources(rows,"noticias Chile hoy",news=True,local_fx=False,limit=6,today=date(2026,12,3))==rows[2:]


def test_google_rss_parse_no_article_claim(monkeypatch):
    import httpx
    from backend.brain import web
    real_client = httpx.Client
    xml = b'<rss><channel><item><title>Headline</title><link>https://news.google.com/rss/articles/example</link><pubDate>Thu, 03 Dec 2026 12:00:00 GMT</pubDate><source url="https://example.cl">Medio</source></item></channel></rss>'
    def handle(request):
        assert request.url.host=="news.google.com"
        return httpx.Response(200,content=xml)
    monkeypatch.setattr(web.httpx,"Client",lambda **kw:real_client(transport=httpx.MockTransport(handle),**kw))
    row = web._google_news_rss("noticias Chile")[0]
    assert row["date"]=="2026-12-03T12:00:00+00:00"
    assert "no artículo leído" in row["body"] and row["publisher_url"]=="https://example.cl"
