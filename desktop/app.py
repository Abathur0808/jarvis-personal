"""JARVIS Desktop — ventana nativa Windows con pywebview (WebView2).

Uso:
    python -m desktop.app            # ventana completa
    python -m desktop.app --center   # recuperar en la pantalla principal
    python -m desktop.app --minimized # inicia minimizado a bandeja
    python -m desktop.app --listen   # activar la escucha al abrir

Ciclo de vida:
- Instancia única (lock file con PID).
- Inicia el backend FastAPI si no está corriendo; espera /health.
- Carga la interfaz holográfica desde el backend local.
- Minimiza a bandeja; cerrar detiene voz y backend (si lo inició).
"""

from __future__ import annotations

import json
import inspect
import os
import sys
import threading
import time
import urllib.request
from pathlib import Path

import webview

from desktop.backend_manager import BackendManager, SingleInstance
from desktop.tray import create_tray
from desktop.window_position import show_desktop_window

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SETTINGS_FILE = PROJECT_ROOT / "data" / "desktop_settings.json"
APP_NAME = "JARVIS PERSONAL"


def _load_settings() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _save_settings(**kwargs) -> None:
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    data = _load_settings()
    data.update(kwargs)
    SETTINGS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _post(path: str, body: dict | None = None) -> None:
    """POST fire-and-forget al backend local."""
    try:
        data = json.dumps(body or {}).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:47821{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=5).read()
    except Exception:  # noqa: BLE001
        pass


def main() -> None:
    minimized = "--minimized" in sys.argv
    center = "--center" in sys.argv
    listen = "--listen" in sys.argv
    settings = {} if center else _load_settings()
    backend = BackendManager()

    # 1. Instancia única
    lock = SingleInstance()
    if not lock.acquire():
        if backend.is_running():
            if not backend.verify_running_revision():
                return
            if listen:
                backend.start_listening()
        if not minimized and lock.owner_pid and show_desktop_window(APP_NAME, lock.owner_pid, center=center):
            print("JARVIS ya estaba abierto. Recuperé la ventana.")
        else:
            print("JARVIS ya está en ejecución. Abre JARVIS desde el icono junto al reloj.")
        return

    # 2. Backend
    if not backend.start():
        print("ERROR: backend no disponible, antiguo o sirviendo otra interfaz. Consulte el diagnóstico anterior.")
        lock.release()
        return
    if listen:
        threading.Thread(
            target=backend.start_listening, name="jarvis-start-listening", daemon=True,
        ).start()

    # 3. Ventana pywebview
    window = webview.create_window(
        APP_NAME,
        # URL distinta por build: WebView2 no reutiliza index.html antiguo.
        url=f"{backend.base_url}/?jarvis_build={backend.local_ui_build()}",
        width=settings.get("width", 1280),
        height=settings.get("height", 800),
        x=settings.get("x"),
        y=settings.get("y"),
        min_size=(900, 600),
        resizable=True,
        fullscreen=False,
        text_select=True,
    )

    tray = None
    quitting = False

    def on_closing() -> bool:
        """Devuelve False para interceptar el cierre y minimizar a bandeja."""
        nonlocal quitting
        if quitting:
            return True
        # Guardar geometría
        try:
            _save_settings(
                width=window.width, height=window.height,
                x=window.x, y=window.y,
            )
        except Exception:  # noqa: BLE001
            pass
        # Keep the window reachable if the tray failed to initialize.
        if tray is None:
            window.minimize()
            return False
        window.hide()
        return False

    def do_quit() -> None:
        nonlocal quitting
        quitting = True
        # Detener voz y backend si lo iniciamos
        _post("/voice/stop")
        backend.stop()
        if tray is not None:
            tray.stop()
        lock.release()
        try:
            window.destroy()
        except Exception:  # noqa: BLE001
            pass
        sys.exit(0)

    def toggle_listen() -> None:
        _post("/voice/push-to-talk")

    def on_open() -> None:
        try:
            window.show()
            window.restore()
        except Exception as exc:
            print(f"JARVIS: error al mostrar la ventana: {exc}")
        show_desktop_window(APP_NAME, os.getpid())

    def open_voice_setup() -> None:
        on_open()
        window.evaluate_js("window.dispatchEvent(new Event('jarvis:open-voice-setup'))")

    def on_shown() -> None:
        if not minimized:
            show_desktop_window(APP_NAME, os.getpid(), center=center)

    window.events.closing += on_closing
    window.events.shown += on_shown

    # 4. Bandeja
    try:
        tray = create_tray(
            on_open, do_quit, toggle_listen,
            on_voice_setup=open_voice_setup,
        )
        tray_thread = threading.Thread(target=tray.run, daemon=True)
        tray_thread.start()
    except Exception as exc:  # noqa: BLE001
        print(f"Bandeja no disponible: {exc}")
        tray = None

    # 5. Iniciar webview (bloquea hasta cerrar)
    try:
        icon_path = PROJECT_ROOT / "desktop" / "jarvis.ico"
        icon_options = {"icon": str(icon_path)} if icon_path.is_file() and "icon" in inspect.signature(webview.start).parameters else {}
        webview.start(
            gui="edgechromium",  # WebView2 (Edge) — nativo en Windows 11
            private_mode=False,
            storage_path=str(PROJECT_ROOT / "data" / "webview"),
            **icon_options,
        )
    finally:
        # Si webview termina sin do_quit (p. ej. error), limpiar
        if not quitting:
            _post("/voice/stop")
            backend.stop()
            lock.release()


if __name__ == "__main__":
    main()
