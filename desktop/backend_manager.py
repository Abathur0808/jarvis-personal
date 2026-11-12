"""Gestión del backend FastAPI para la app de escritorio.

- Detecta si el backend ya está corriendo (GET /health).
- Si no, lo inicia como subproceso (uvicorn) y espera a que responda.
- Al cerrar, detiene el subproceso SOLO si lo inició esta app.
- Previene instancias duplicadas con un archivo de bloqueo (PID).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
LOCK_FILE = DATA_DIR / "desktop.lock"
HEALTH_URL = "http://127.0.0.1:47821/health"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class SingleInstance:
    """Mutex por archivo de bloqueo con PID."""

    def __init__(self) -> None:
        self.acquired = False

    def acquire(self) -> bool:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if LOCK_FILE.exists():
            try:
                pid = json.loads(LOCK_FILE.read_text()).get("pid", 0)
                if _pid_alive(pid):
                    return False
            except Exception:  # noqa: BLE001
                pass
        LOCK_FILE.write_text(json.dumps({"pid": os.getpid()}))
        self.acquired = True
        return True

    def release(self) -> None:
        if self.acquired and LOCK_FILE.exists():
            try:
                LOCK_FILE.unlink()
            except OSError:
                pass


class BackendManager:
    def __init__(self, host: str = "127.0.0.1", port: int = 47821) -> None:
        self.host = host
        self.port = port
        self.base_url = f"http://{host}:{port}"
        self._proc: subprocess.Popen | None = None
        self.started_by_us = False

    def is_running(self, timeout: float = 2.0) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base_url}/health", timeout=timeout) as r:
                return r.status == 200
        except Exception:  # noqa: BLE001
            return False

    def wait_ready(self, timeout: float = 30.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.is_running(timeout=1.5):
                return True
            time.sleep(0.5)
        return False

    def start(self) -> bool:
        """Inicia el backend si no está corriendo. Devuelve True si está listo."""
        if self.is_running():
            self.started_by_us = False
            return True
        python = sys.executable
        cmd = [
            python, "-m", "uvicorn", "backend.api.main:app",
            "--host", self.host, "--port", str(self.port),
        ]
        creationflags = 0
        if os.name == "nt":
            creationflags = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        self._proc = subprocess.Popen(
            cmd,
            cwd=str(PROJECT_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        self.started_by_us = True
        return self.wait_ready(timeout=45.0)

    def stop(self) -> None:
        """Detiene el backend SOLO si esta app lo inició."""
        if self.started_by_us and self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                try:
                    self._proc.kill()
                except Exception:  # noqa: BLE001
                    pass
            self._proc = None
            self.started_by_us = False
