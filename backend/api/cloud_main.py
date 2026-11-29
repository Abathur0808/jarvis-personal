"""Punto de entrada exclusivo para Linux/Altare."""
import os
import traceback


def _log(message):
    print("[jarvis-cloud] " + message, flush=True)


def _report(exc):
    # No volcar variables de entorno, valores de tokens ni locales de frames.
    _log("Error: " + type(exc).__name__)
    if isinstance(exc, ModuleNotFoundError) and exc.name:
        _log("Modulo faltante: " + exc.name)
    for frame in traceback.extract_tb(exc.__traceback__):
        _log(f"{frame.filename}:{frame.lineno} en {frame.name}")


def _create():
    _log("BOOT: comprobando configuracion")
    token = os.environ.get("JARVIS_CLOUD_TOKEN", "")
    if not token:
        _log("TOKEN_MISSING: JARVIS_CLOUD_TOKEN no llega al proceso")
        raise RuntimeError("Falta un JARVIS_CLOUD_TOKEN seguro")
    if len(token) < 32 or not token.isascii() or any(c.isspace() for c in token):
        _log("TOKEN_INVALID: requiere 32 caracteres ASCII como minimo, sin espacios")
        raise RuntimeError("Falta un JARVIS_CLOUD_TOKEN seguro")
    _log("TOKEN_OK (valor oculto)")
    os.environ["JARVIS_CLOUD_MODE"] = "1"
    os.environ.setdefault("JARVIS_BRAIN_PROVIDER", "groq")
    os.environ.setdefault("JARVIS_BRAIN_FALLBACKS", "")
    _log("IMPORT_GATE")
    from backend.api.cloud_gate import CloudGate
    _log("IMPORT_CORE")
    from backend.api.main import app as core_app
    _log("IMPORT_OK")
    from backend.api.cloud_accounts import AccountAPI
    # Uvicorn access logs include OAuth codes in callback query strings.
    # Disable them for this headless process; startup/error logs remain.
    import logging
    logging.getLogger("uvicorn.access").disabled = True
    accounts = AccountAPI(core_app)
    _log("GOOGLE_AUTH_" + ("READY" if accounts.enabled else "DISABLED"))
    return CloudGate(core_app, token, accounts=accounts)


class StartupDiagnostics:
    def __init__(self, core):
        self.core = core

    async def __call__(self, scope, receive, send):
        if scope["type"] != "lifespan":
            await self.core(scope, receive, send)
            return

        async def report_send(message):
            if message["type"] == "lifespan.startup.complete":
                _log("STARTUP_OK")
            elif message["type"] == "lifespan.startup.failed":
                _log("STARTUP_FAILED: revisar las lineas de error del proceso")
            await send(message)

        try:
            _log("LIFESPAN_START")
            await self.core(scope, receive, report_send)
        except Exception as exc:
            _report(exc)
            raise


try:
    app = StartupDiagnostics(_create())
except Exception as exc:
    _report(exc)
    raise
