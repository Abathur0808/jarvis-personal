"""Single-shot native WinForms fixture; no real-app actions or physical input."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import uuid

from backend.computer.adapters import ComputerError, DesktopAdapter

_SLOT = threading.Lock()
_FIXTURE = Path(__file__).with_name("desktop_fixture.ps1")


def fixture_ref(snapshot):
    if not isinstance(snapshot, dict) or snapshot.get("complete") is not True:
        raise ComputerError("Incomplete fixture snapshot")
    sid = snapshot.get("snapshot_id")
    if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", sid):
        raise ComputerError("Invalid snapshot identity")
    pending = [snapshot.get("tree")]
    refs = []
    while pending:
        node = pending.pop()
        if not isinstance(node, dict):
            continue
        if (node.get("name") == "JARVIS Test Button"
                and str(node.get("role", "")).lower() == "button"
                and "click" in [str(a).lower() for a in node.get("available_actions", [])]):
            ref = node.get("ref_id")
            if isinstance(ref, str) and re.fullmatch(r"@" + re.escape(sid) + r":e[0-9]+", ref):
                refs.append(ref)
        pending.extend(node.get("children") or [])
    if len(refs) != 1:
        raise ComputerError("Fixture button not uniquely actionable")
    return refs[0]


def _wait_window(desktop, pid, title, timeout=8, *, cancel_check=lambda: False):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cancel_check():
            raise ComputerError("Fixture cancelled")
        matches = [w for w in desktop.list_windows()
                   if w.get("pid") == pid and w.get("title") == title
                   and w.get("accessible") is True and not w.get("minimized")]
        if len(matches) == 1:
            return matches[0]["id"]
        if len(matches) > 1:
            raise ComputerError("Ambiguous fixture window")
        time.sleep(0.2)
    raise ComputerError("Fixture window not found")


def desktop_demo(*, cancel_check=lambda: False):
    if cancel_check():
        return {"ok": False, "error": "Fixture cancelled"}
    if os.name != "nt":
        return {"ok": False, "error": "Windows fixture required"}
    if not _SLOT.acquire(blocking=False):
        return {"ok": False, "error": "Desktop fixture busy"}
    started = time.perf_counter()
    proc = None
    try:
        desktop = DesktopAdapter()
        with tempfile.TemporaryDirectory(prefix="jarvis-desktop-") as temp:
            marker = Path(temp) / "clicked.txt"
            title = "JARVIS Lab " + uuid.uuid4().hex[:12]
            exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            if cancel_check():
                raise ComputerError("Fixture cancelled")
            proc = subprocess.Popen(
                [str(exe), "-NoProfile", "-NonInteractive", "-STA", "-File",
                 str(_FIXTURE), "-Title", title, "-Marker", str(marker)],
                shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                window = _wait_window(desktop, proc.pid, title, cancel_check=cancel_check)
                ref = fixture_ref(desktop.snapshot(window))
                # Revalidate exact process/window identity. No --headed, no
                # global mouse/keyboard, no other app. One invocation only.
                if proc.poll() is not None or _wait_window(desktop, proc.pid, title, 2, cancel_check=cancel_check) != window:
                    raise ComputerError("Fixture identity changed")
                if cancel_check():
                    raise ComputerError("Fixture cancelled")
                desktop._json(["click", ref])
                _wait_window(desktop, proc.pid, title + " OK", 4, cancel_check=cancel_check)
                verified = marker.is_file() and marker.read_text(encoding="utf-8") == title
                if not verified:
                    raise ComputerError("Fixture click not independently verified")
                return {"ok": True, "verified": True, "action": "fixture_button_click",
                        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3)
    except (ComputerError, OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": str(exc) if isinstance(exc, ComputerError) else type(exc).__name__}
    finally:
        _SLOT.release()
