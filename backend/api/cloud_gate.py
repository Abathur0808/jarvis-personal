"""Restricción de superficie HTTP para el despliegue personal inicial."""
import hmac

from starlette.responses import JSONResponse


class CloudGate:
    ALLOWED = {
        ("POST", "/chat"),
        ("POST", "/chat/stream"),
        ("GET", "/chat/history"),
        ("GET", "/memory/default"),
        ("GET", "/memory/default/items"),
        ("GET", "/memory/default/search"),
        ("POST", "/memory/default/remember"),
    }

    def __init__(self, app, token: str):
        if len(token) < 32 or not token.isascii() or any(c.isspace() for c in token):
            raise RuntimeError("Configure JARVIS_CLOUD_TOKEN: al menos 32 caracteres ASCII sin espacios")
        self.app = app
        self.token = ("Bearer " + token).encode("ascii")

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind == "lifespan":
            await self.app(scope, receive, send)
            return
        if kind == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if kind != "http":
            return
        route = (scope["method"], scope["path"])
        if route == ("GET", "/health"):
            response = JSONResponse({"ok": True, "mode": "cloud"})
        elif route not in self.ALLOWED:
            response = JSONResponse({"detail": "Not found"}, status_code=404)
        else:
            auth = [v for k, v in scope["headers"] if k.lower() == b"authorization"]
            if len(auth) != 1 or not hmac.compare_digest(auth[0], self.token):
                response = JSONResponse(
                    {"detail": "Unauthorized"}, status_code=401,
                    headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
                )
            else:
                async def private_send(message):
                    if message["type"] == "http.response.start":
                        headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"]
                        message = {**message, "headers": headers + [(b"cache-control", b"no-store")]}
                    await send(message)
                await self.app(scope, receive, private_send)
                return
        await response(scope, receive, send)
