import json
from pathlib import Path
import pytest

from backend.computer import adapters as a
from backend.brain.tools import ToolRegistry


def test_desktop_status_and_window_validation(monkeypatch):
    monkeypatch.setattr(a, "resolve_native", lambda name: Path(name + ".exe"))
    calls = []
    def run(exe, args, **kw):
        calls.append(args)
        return json.dumps({"ok": True, "data": {"version": "1.3.1"}})
    monkeypatch.setattr(a, "_run", run)
    desktop = a.DesktopAdapter()
    assert desktop.status()["version"] == "1.3.1"
    with pytest.raises(a.ComputerError):
        desktop.snapshot("--headed")
    assert calls == [["status"]]


def test_browser_fixture_requires_fresh_ref_and_verifies(monkeypatch):
    monkeypatch.setattr(a, "resolve_native", lambda name: Path(name + ".exe"))
    url = "http://127.0.0.1:12345/"
    calls = []
    def run(exe, args, **kw):
        nonlocal url
        calls.append(args)
        assert args[:2] == ["--session", "jarvis-poc-123456abcdef"]
        if args[2:] == ["get", "url"]:
            return url
        if args[2:] == ["snapshot", "-i"]:
            return '- link "JARVIS test link" [ref=e1]'
        if args[2:] == ["click", "@e1"]:
            url += "done"
        return ""
    monkeypatch.setattr(a, "_run", run)
    browser = a.BrowserAdapter("jarvis-poc-123456abcdef", url.rstrip("/"))
    with pytest.raises(a.ComputerError):
        browser.click_fixture()
    browser.open_fixture()
    browser.snapshot_fixture()
    assert browser.click_fixture().endswith("/done")
    with pytest.raises(a.ComputerError):
        browser.click_fixture()
    assert sum(x[2] == "click" for x in calls) == 1


def test_browser_rejects_real_sites(monkeypatch):
    with pytest.raises(a.ComputerError):
        a.BrowserAdapter("jarvis-poc-123456abcdef", "https://example.com")


def test_registry_is_opt_in(monkeypatch):
    monkeypatch.delenv("JARVIS_COMPUTER_USE", raising=False)
    assert ToolRegistry().get("computer_status") is None
    monkeypatch.setenv("JARVIS_COMPUTER_USE", "1")
    r = ToolRegistry()
    assert r.get("computer_status").risk == "low"
    assert r.get("desktop_click") is None
    assert r.get("browser_click") is None
