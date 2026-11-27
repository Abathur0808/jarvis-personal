"""Bounded local Vercel CLI adapters, experimental Windows-first POC.

No shell, no generic command tool, no real browser profile or raw UI to LLM.
Only the diagnostic status is registered in the production tool registry.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from urllib.parse import urlsplit

class ComputerError(RuntimeError):
    pass


def resolve_native(name: str) -> Path:
    if name not in ("agent-desktop", "agent-browser"):
        raise ComputerError("Unsupported executable")
    if os.name != "nt":
        found = shutil.which(name)
        if found:
            return Path(found).resolve()
        raise ComputerError(f"{name} not installed")
    prefix = Path(os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming"))) / "npm"
    roots = [prefix / "node_modules"]
    # npm global prefix can differ; derive it from the installed shim.
    shim = shutil.which(name + ".cmd")
    if shim:
        root = Path(shim).parent / "node_modules"
        if root not in roots:
            roots.insert(0, root)
    candidates = []
    for root in roots:
        bindir = root / name / "bin"
        if name == "agent-desktop":
            candidates.extend([bindir / "agent-desktop.exe",
                               bindir / "agent-desktop-windows-x64.exe",
                               bindir / "agent-desktop-windows-arm64.exe",
                               bindir / "agent-desktop-win32-x64.exe"])
            candidates.extend(sorted(bindir.glob("agent-desktop-windows*.exe")))
            candidates.extend(sorted(bindir.glob("agent-desktop-win32*.exe")))
        else:
            candidates.extend([bindir / "agent-browser-win32-x64.exe",
                               bindir / "agent-browser-win32-arm64.exe",
                               bindir / "agent-browser.exe",
                               root / "@agent-browser/cli-win32-x64-msvc/bin/agent-browser.exe",
                               root / name / "node_modules/@agent-browser/cli-win32-x64-msvc/bin/agent-browser.exe"])
    found = shutil.which(name + ".exe")
    if found:
        candidates.append(Path(found))
    for path in candidates:
        if path.is_file() and path.stat().st_size > 0:
            return path.resolve()
    raise ComputerError(f"Native {name} executable not found; check npm installation")


def _run(executable: Path, args: list[str], *, timeout: float = 10) -> str:
    # Do not run npm .cmd shims or user-supplied commands via shell.
    if os.name == "nt" and executable.suffix.lower() != ".exe":
        raise ComputerError("Only native .exe is allowed on Windows")
    try:
        result = subprocess.run([str(executable), *args], shell=False,
                                capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=timeout,
                                stdin=subprocess.DEVNULL,
                                creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
                                check=False)
    except subprocess.TimeoutExpired as exc:
        raise ComputerError("CLI timeout; do not retry blindly") from exc
    except OSError as exc:
        raise ComputerError("CLI could not start") from exc
    if result.returncode != 0:
        # No raw stderr, URLs, window titles or credentials in agent logs.
        raise ComputerError(f"CLI failed (exit {result.returncode})")
    if len(result.stdout) > 1_000_000:
        raise ComputerError("CLI output exceeds limit")
    return result.stdout.strip()


class DesktopAdapter:
    def __init__(self):
        self.exe = resolve_native("agent-desktop")

    def _json(self, args):
        try:
            envelope = json.loads(_run(self.exe, args))
        except ValueError as exc:
            raise ComputerError("Invalid desktop JSON") from exc
        if not isinstance(envelope, dict) or envelope.get("ok") is not True:
            raise ComputerError("Desktop command unsuccessful")
        return envelope.get("data")

    def status(self):
        return self._json(["status"])

    def list_windows(self):
        data = self._json(["list-windows"])
        if not isinstance(data, list):
            raise ComputerError("Unexpected window list")
        return data

    def snapshot(self, window_id: str):
        if not isinstance(window_id, str) or not re.fullmatch(r"w-[0-9]{1,20}", window_id):
            raise ComputerError("Invalid Windows window ID")
        return self._json(["snapshot", "--window-id", window_id, "-i"])


class BrowserAdapter:
    """Isolated POC session. Navigation/actions only on loopback fixture."""
    def __init__(self, session: str, origin: str):
        if not re.fullmatch(r"jarvis-poc-[a-f0-9]{12}", session):
            raise ComputerError("Invalid POC session")
        parsed = urlsplit(origin)
        if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1"
                or not parsed.port or parsed.username or parsed.password
                or parsed.path or parsed.query or parsed.fragment):
            raise ComputerError("Only loopback fixture permitted")
        self.exe = resolve_native("agent-browser")
        self.session = session
        self.origin = origin
        self._ref = None

    def _call(self, args, timeout=10):
        return _run(self.exe, ["--session", self.session, *args], timeout=timeout)

    def open_fixture(self):
        self._ref = None
        self._call(["open", self.origin + "/"], timeout=20)
        self._assert_url("/")

    def _assert_url(self, path):
        actual = self._call(["get", "url"])
        if actual != self.origin + path:
            raise ComputerError("Unexpected page URL")
        return actual

    def snapshot_fixture(self):
        self._assert_url("/")
        data = self._call(["snapshot", "-i"])
        matches = re.findall(r'link "JARVIS test link" \[ref=(e[0-9]+)\]', data)
        if len(matches) != 1:
            raise ComputerError("Fixture link not uniquely observed")
        self._ref = "@" + matches[0]
        return data

    def click_fixture(self):
        self._assert_url("/")
        ref, self._ref = self._ref, None
        if ref is None:
            raise ComputerError("Fresh fixture snapshot required")
        self._call(["click", ref])
        return self._assert_url("/done")

    def close(self):
        self._ref = None
        self._call(["close"])


def computer_status():
    """Only sanitized health data exposed to existing AgentManager."""
    result = {}
    for name in ("agent-desktop", "agent-browser"):
        started = time.perf_counter()
        try:
            if name == "agent-desktop":
                data = DesktopAdapter().status()
                if not isinstance(data, dict):
                    raise ComputerError("Invalid desktop status")
                version = data.get("version", "")
                ready = ((data.get("permissions") or {}).get("accessibility") or {}).get("state") == "granted"
            else:
                raw = _run(resolve_native(name), ["--version"], timeout=5)
                version = raw.removeprefix("agent-browser ").strip()
                ready = True  # CLI availability only, not browser-launch readiness
            if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][a-zA-Z0-9.-]+)?", version):
                version = "unknown"
            result[name] = {"ready": ready, "version": version,
                            "ms": round((time.perf_counter() - started) * 1000, 1)}
        except Exception:
            result[name] = {"ready": False, "error": "CLI unavailable or invalid response"}
    return {"ok": all(v["ready"] for v in result.values()), "engines": result,
            "scope": "CLI availability only; no desktop or browser actions"}
