from pathlib import Path
from unittest.mock import Mock
import pytest
from backend.computer import actions as a


@pytest.mark.parametrize("text", [
    "Mueve un archivo que se llama cap1.png que está en mi escritorio a la papelera de reciclaje",
    "Mueve cap1.png de mi escritorio a la papelera",
    "Mueve cap uno punto png de mi escritorio a la papelera",
])
def test_filename(text):
    assert a.action_kind(text) == "recycle"
    assert a.filename_from(text) == "cap1.png"


def test_no_path_or_multiple():
    assert a.filename_from("mueve ../cap1.png") is None
    assert a.filename_from("mueve cap1.png y cap2.png") is None
    assert a.filename_from("mueve C:\\cap1.png") is None


def test_exact_confirmation_and_one_shot(monkeypatch):
    router = a.VoiceActions()
    target = a.Target(Path("cap1.png"), (1,))
    monkeypatch.setattr(a, "desktop_target", lambda name: target)
    recycle = Mock(return_value=True)
    monkeypatch.setattr(a, "recycle_target", recycle)
    allowed = lambda: True
    reply = router.run("u", "t", "mueve cap1.png de mi escritorio a la papelera", allowed)
    assert "Autoriza" in reply and not recycle.called
    assert router.pending("u") is not None
    router.run("u", "t", "claro", allowed)
    assert not recycle.called
    reply = router.run("u", "t", "sí autorizo", allowed)
    assert "comprobé" in reply
    assert recycle.call_count == 1 and router.pending("u") is None
    router.run("u", "t", "sí autorizo", allowed)
    assert recycle.call_count == 1


def test_denial_and_scope(monkeypatch):
    router = a.VoiceActions()
    monkeypatch.setattr(a, "desktop_target", lambda name: a.Target(Path(name), (1,)))
    recycle = Mock(return_value=True)
    monkeypatch.setattr(a, "recycle_target", recycle)
    cmd = "mueve cap1.png de mi escritorio a la papelera"
    router.run("u", "t", cmd, lambda: True)
    router.run("u", "other", "sí", lambda: True)
    assert not recycle.called
    router.run("u", "t", cmd, lambda: True)
    router.run("u", "t", "no", lambda: True)
    assert not recycle.called and router.pending("u") is None
    router.run("u", "t", cmd, lambda: True)
    router.clear()
    router.run("u", "t", "sí", lambda: True)
    assert not recycle.called


def test_browser_verified_and_unsupported(monkeypatch):
    router = a.VoiceActions()
    open_browser = Mock(return_value="https://www.youtube.com/")
    monkeypatch.setattr(a, "open_browser", open_browser)
    assert "comprobé" in router.run("u", "t", "abre YouTube", lambda: True)
    assert open_browser.call_args.args[0] == "https://www.youtube.com/"
    assert "no está habilitada" in router.run("u", "t", "borra todo", lambda: True)
    assert open_browser.call_count == 1
    assert "puedo abrir" in router.run("u", "t", "puedes navegar por internet", lambda: True)
    assert a.browser_url("abre documento de google", "open") is None


def test_recycle_unverified_never_claim_success(monkeypatch):
    router = a.VoiceActions()
    monkeypatch.setattr(a, "desktop_target", lambda name: a.Target(Path(name), (1,)))
    monkeypatch.setattr(a, "recycle_target", Mock(return_value=False))
    router.run("u", "t", "mueve cap1.png de mi escritorio a la papelera", lambda: True)
    assert "no pude verificar" in router.run("u", "t", "sí autorizo", lambda: True)


def test_normal_creative_request_not_intercepted():
    assert a.action_kind("escribe un poema") is None
    assert a.action_kind("ejecuta una tarea") is None
