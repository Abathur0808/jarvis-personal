"""Gestión del backend FastAPI para la app de escritorio.

- Detecta si el backend ya está corriendo (GET /health).
- Si no, lo inicia como subproceso (uvicorn) y espera a que responda.
- Al cerrar, detiene el subproceso SOLO si lo inició esta app.
- Previene instancias duplicadas con un archivo de bloqueo (PID).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from backend.core.runtime_revision import backend_revision

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
LOCK_FILE = DATA_DIR / "desktop.lock"
HEALTH_URL = "http://127.0.0.1:47821/health"
BACKEND_LOG = DATA_DIR / "backend.log"
LOG_MAX_BYTES = 5 * 1024 * 1024


def _open_backend_log():
    """Conservar fallos reales de FastAPI/torch sin consola de Windows.

    Solo guarda la salida del subproceso, nunca audio PCM ni API keys
    explícitamente. La rotación evita crecimiento ilimitado.
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    try:
        if BACKEND_LOG.exists() and BACKEND_LOG.stat().st_size > LOG_MAX_BYTES:
            old = BACKEND_LOG.with_suffix(".log.1")
            old.unlink(missing_ok=True)
            BACKEND_LOG.replace(old)
        return open(BACKEND_LOG, "a", encoding="utf-8", buffering=1)
    except OSError:
        return open(os.devnull, "w")


def _pid_alive(pid: int) -> bool:
    if type(pid) is not int or not 0 < pid <= 0xFFFFFFFF:
        return False
    if os.name == "nt":
        # On Windows os.kill(pid, 0) terminates the process. Wait without
        # requesting permission to change it, even when the lock is stale.
        import _winapi
        try:
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
        except PermissionError:
            return True
        except OSError:
            return False
        try:
            return _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT
        finally:
            _winapi.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except (OSError, OverflowError):
        return False


class SingleInstance:
    """Mutex por archivo de bloqueo con PID."""

    def __init__(self) -> None:
        self.acquired = False
        self.owner_pid: int | None = None

    def acquire(self) -> bool:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if LOCK_FILE.exists():
            try:
                pid = json.loads(LOCK_FILE.read_text()).get("pid", 0)
                if _pid_alive(pid):
                    self.owner_pid = pid
                    return False
            except (OSError, ValueError, AttributeError):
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
        self._stopping = threading.Event()

    def _monitor_backend_exit(self, proc: subprocess.Popen) -> None:
        """Guardar código de salida incluso ante crash nativo de Torch/PortAudio.

        Un Access Violation de Windows puede matar Python sin traceback:
        este monitor corre en el proceso desktop y sigue vivo para
        registrar el exit code y que podamos diferenciarlo de un cierre.
        """
        code = proc.wait()
        intentional = self._stopping.is_set()
        try:
            with _open_backend_log() as out:
                out.write(
                    f"=== BACKEND EXIT {time.strftime('%Y-%m-%d %H:%M:%S')} "
                    f"code={code} intentional={intentional} ===\n"
                )
        except OSError:
            pass
        if not intentional:
            print(
                "JARVIS: backend terminado inesperadamente "
                f"(código {code}); detalles en {BACKEND_LOG}"
            )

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

    @staticmethod
    def local_ui_build() -> str | None:
        index = PROJECT_ROOT / "frontend-next" / "dist" / "index.html"
        return hashlib.sha256(index.read_bytes()).hexdigest()[:16] if index.is_file() else None

    def verify_running_revision(self) -> bool:
        """No conectar una ventana nueva a un backend viejo o ajeno.

        Un /health 200 NO garantiza que esté sirviendo nuestro React:
        el proceso pudo arrancar antes de actualizar Git, o desde otro
        proyecto que utiliza el mismo puerto. No se elimina ese proceso.
        """
        expected = self.local_ui_build()
        if expected is None:
            print("JARVIS: falta frontend-next/dist/index.html; ejecute npm run build.")
            return False
        try:
            req = urllib.request.Request(
                f"{self.base_url}/health",
                headers={"Cache-Control": "no-cache"},
            )
            with urllib.request.urlopen(req, timeout=3) as res:
                health = json.loads(res.read().decode("utf-8"))
            if health.get("runtime_build") != "mark-viii-identity-confirm-v1":
                print("JARVIS: otro backend o una versión antigua ocupa el puerto 47821.")
                print("Cierre JARVIS por completo y compruebe el PID del servidor.")
                return False
            if health.get("backend_revision") != backend_revision():
                pid = health.get("pid")
                owner = f" (PID {pid})" if type(pid) is int else ""
                print(f"JARVIS: el backend en el puerto {self.port}{owner} cargó otra revisión del código.")
                print("Cierre esa instancia de JARVIS desde la bandeja y vuelva a abrirla.")
                return False
            if health.get("ui_build") != expected:
                print("JARVIS: el backend carga un frontend distinto al dist compilado.")
                print(f"  Local: {expected} | Servidor: {health.get('ui_build')}")
                return False
            root_req = urllib.request.Request(
                f"{self.base_url}/?jarvis_ui_check={expected}",
                headers={"Cache-Control": "no-cache, no-store"},
            )
            with urllib.request.urlopen(root_req, timeout=3) as res:
                served = res.read()
            if hashlib.sha256(served).hexdigest()[:16] != expected:
                print("JARVIS: la página servida en / no coincide con React MARK VIII.")
                return False
            return True
        except Exception as exc:
            print(f"JARVIS: error comprobando el frontend activo: {exc}")
            return False

    def start(self) -> bool:
        """Inicia o verifica un backend de ESTA versión del proyecto."""
        if self.is_running():
            self.started_by_us = False
            return self.verify_running_revision()
        python = sys.executable
        cmd = [
            python, "-m", "uvicorn", "backend.api.main:app",
            "--host", self.host, "--port", str(self.port),
        ]
        creationflags = 0
        if os.name == "nt":
            creationflags = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        log_file = _open_backend_log()
        try:
            log_file.write(
                "\n=== JARVIS BACKEND START " +
                time.strftime("%Y-%m-%d %H:%M:%S") +
                " ===\n"
            )
            self._proc = subprocess.Popen(
                cmd,
                cwd=str(PROJECT_ROOT),
                env={"JARVIS_TTS_GAIN": "2.0", "JARVIS_SPEAKER_GATE": "auto", **os.environ},
                stdout=log_file,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
        finally:
            # El hijo conserva su propio handle de stdout; el padre no
            # mantiene archivos bloqueados innecesariamente en Windows.
            log_file.close()
        self.started_by_us = True
        self._stopping.clear()
        threading.Thread(
            target=self._monitor_backend_exit, args=(self._proc,),
            name="jarvis-backend-exit-monitor", daemon=True,
        ).start()
        if not self.wait_ready(timeout=45.0):
            status = self._proc.poll() if self._proc else None
            print(
                "JARVIS: backend no inició o dejó de responder "
                f"(código de salida: {status}). "
                f"Registro: {BACKEND_LOG}"
            )
            self.stop()
            return False
        if not self.verify_running_revision():
            self.stop()
            return False
        return True

    def start_listening(self) -> bool:
        """Solicita captura real y muestra cualquier fallo del backend."""
        request = urllib.request.Request(
            f"{self.base_url}/voice/start", data=b"{}", method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                status = json.load(response)
            if not status.get("stream_connected"):
                print("JARVIS: el micrófono sigue desconectado.", flush=True)
                return False
            print("JARVIS: escucha activada. El micrófono está conectado.", flush=True)
            return True
        except urllib.error.HTTPError as exc:
            try:
                detail = json.load(exc).get("detail", exc.reason)
            except (ValueError, OSError):
                detail = exc.reason
            print(f"JARVIS: no pudo iniciar la escucha. {detail}", flush=True)
        except (OSError, ValueError) as exc:
            print(f"JARVIS: no pudo iniciar la escucha. {exc}", flush=True)
        return False

    def stop(self) -> None:
        """Detiene el backend SOLO si esta app lo inició."""
        if self.started_by_us and self._proc is not None:
            self._stopping.set()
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
