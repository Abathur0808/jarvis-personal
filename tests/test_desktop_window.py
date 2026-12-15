"""Exercise Windows recovery without touching the user's running desktop."""

import json
import io
import sys
import urllib.error
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from desktop import backend_manager, window_position


@pytest.fixture
def win32(monkeypatch):
    api = Mock()
    api.FindWindowW.return_value = 123
    api.IsWindowVisible.return_value = True
    api.IsIconic.return_value = False
    api.IsZoomed.return_value = False
    api.MonitorFromRect.return_value = 1

    def owner(hwnd, pid):
        pid._obj.value = 52

    def rect(pointer, left, top, right, bottom):
        box = pointer._obj
        box.left, box.top, box.right, box.bottom = left, top, right, bottom
        return True

    api.GetWindowThreadProcessId.side_effect = owner
    api.GetWindowRect.side_effect = lambda hwnd, ptr: rect(ptr, -1550, 80, -270, 880)
    api.SystemParametersInfoW.side_effect = lambda _, flags, ptr, data: rect(ptr, 0, 0, 1920, 1040)
    monkeypatch.setattr(window_position, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(window_position.ctypes, "windll", SimpleNamespace(user32=api), raising=False)
    return api


def test_connected_secondary_display_is_kept(win32):
    assert window_position.show_desktop_window("JARVIS PERSONAL", 52)
    win32.SetWindowPos.assert_not_called()
    win32.SetForegroundWindow.assert_called_once()


@pytest.mark.parametrize("force,connected", [(True, 1), (False, 0)])
def test_recover_on_primary_screen(win32, force, connected):
    win32.MonitorFromRect.return_value = connected
    win32.IsIconic.return_value = True
    assert window_position.show_desktop_window("JARVIS PERSONAL", 52, center=force)
    assert win32.ShowWindow.call_args.args[1] == 9
    assert win32.SetWindowPos.call_args.args[2:6] == (320, 120, 1280, 800)


def test_hidden_window_and_foreign_window(win32):
    win32.IsWindowVisible.side_effect = [False, True]
    assert not window_position.show_desktop_window("JARVIS PERSONAL", 53, center=True)
    win32.ShowWindow.assert_not_called()
    win32.SetWindowPos.assert_not_called()
    assert window_position.show_desktop_window("JARVIS PERSONAL", 52)
    assert win32.ShowWindow.call_args.args[1] == 5


def test_second_launch_checks_existing_process_without_signalling(tmp_path, monkeypatch):
    path = tmp_path / "desktop.lock"
    path.write_text(json.dumps({"pid": 52}))
    api = Mock(SYNCHRONIZE=0x100000, WAIT_TIMEOUT=258)
    api.WaitForSingleObject.return_value = api.WAIT_TIMEOUT
    monkeypatch.setitem(sys.modules, "_winapi", api)
    monkeypatch.setattr(backend_manager, "DATA_DIR", tmp_path)
    monkeypatch.setattr(backend_manager, "LOCK_FILE", path)
    monkeypatch.setattr(backend_manager, "os", Mock(name="os"))
    backend_manager.os.name = "nt"
    instance = backend_manager.SingleInstance()
    assert not instance.acquire()
    assert instance.owner_pid == 52
    api.OpenProcess.assert_called_once_with(api.SYNCHRONIZE, False, 52)
    api.CloseHandle.assert_called_once_with(api.OpenProcess.return_value)
    backend_manager.os.kill.assert_not_called()


def test_backend_with_same_ui_and_old_code_is_rejected(monkeypatch, capsys):
    manager = backend_manager.BackendManager()
    health = {
        "runtime_build": "mark-viii-identity-confirm-v1",
        "ui_build": "same-ui",
        "backend_revision": "old-code",
        "pid": 52,
    }
    monkeypatch.setattr(manager, "local_ui_build", lambda: "same-ui")
    probe = Mock(return_value=io.BytesIO(json.dumps(health).encode()))
    monkeypatch.setattr(backend_manager.urllib.request, "urlopen", probe)
    assert manager.verify_running_revision() is False
    assert "PID 52" in capsys.readouterr().out
    probe.assert_called_once()


def test_listen_asks_backend_to_open_capture(monkeypatch, capsys):
    manager = backend_manager.BackendManager()
    probe = Mock(return_value=io.BytesIO(b'{"stream_connected": true}'))
    monkeypatch.setattr(backend_manager.urllib.request, "urlopen", probe)
    assert manager.start_listening() is True
    request = probe.call_args.args[0]
    assert request.get_method() == "POST"
    assert request.full_url == manager.base_url + "/voice/start"
    assert "micrófono está conectado" in capsys.readouterr().out


def test_listen_reports_capture_failure(monkeypatch, capsys):
    manager = backend_manager.BackendManager()
    response = urllib.error.HTTPError(
        manager.base_url, 500, "Error", None, io.BytesIO(b'{"detail":"No hay entrada disponible"}'),
    )
    monkeypatch.setattr(backend_manager.urllib.request, "urlopen", Mock(side_effect=response))
    assert manager.start_listening() is False
    assert "No hay entrada disponible" in capsys.readouterr().out
