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

    def __init__(self, app, token: str, accounts=None):
        if len(token) < 32 or not token.isascii() or any(c.isspace() for c in token):
            raise RuntimeError("Configure JARVIS_CLOUD_TOKEN: al menos 32 caracteres ASCII sin espacios")
        self.app = app
        self.accounts = accounts
        self.token = ("Bearer " + token).encode("ascii")

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind == "lifespan":
            initiative = getattr(self.accounts, "initiative", None)

            async def lifecycle_send(message):
                if initiative is not None and message["type"] == "lifespan.startup.complete":
                    initiative.start()
                await send(message)

            async def lifecycle_receive():
                message = await receive()
                if initiative is not None and message["type"] == "lifespan.shutdown":
                    await initiative.stop()
                return message

            try:
                await self.app(scope, lifecycle_receive, lifecycle_send)
            finally:
                if initiative is not None:
                    await initiative.stop()
                if self.accounts is not None:
                    self.accounts.close()
            return
        if kind == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if kind != "http":
            return
        route = (scope["method"], scope["path"])
        if route == ("GET", "/health"):
            response = JSONResponse({"ok": True, "mode": "cloud"})
        elif self.accounts is not None and route in self.accounts.ROUTES:
            diagnostic = route == ("GET", "/account/voice/test")
            policy = (b"default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; media-src blob:; form-action 'none'; frame-ancestors 'none'; base-uri 'none'" if diagnostic else
                      b"default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
            if route == ("GET", "/account/voice/fish-test") or scope["path"] == "/account/voice/fish-test/audio":
                policy = b"default-src 'none'; media-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
            async def account_send(message):
                if message["type"] == "http.response.start":
                    headers = [(k, v) for k, v in message.get("headers", [])
                               if k.lower() not in {b"cache-control", b"referrer-policy",
                                                   b"x-content-type-options", b"content-security-policy"}]
                    headers += [
                        (b"cache-control", b"no-store"),
                        (b"referrer-policy", b"same-origin" if diagnostic or route == ("GET", "/account/gmail") else b"no-referrer"),
                        (b"x-content-type-options", b"nosniff"),
                        (b"content-security-policy", policy),
                    ]
                    message = {**message, "headers": headers}
                await send(message)
            await self.accounts.app(scope, receive, account_send)
            return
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
                # The legacy desktop token may access only the default profile.
                # Account routes never accept it as authentication.
                if route == ("GET", "/chat/history"):
                    from urllib.parse import parse_qs
                    params = parse_qs(scope.get("query_string", b"").decode("utf-8", "replace"), keep_blank_values=True)
                    if any(value != "default" for value in params.get("user_id", [])):
                        await JSONResponse({"detail": "Forbidden"}, status_code=403)(scope, receive, send)
                        return
                async def private_send(message):
                    if message["type"] == "http.response.start":
                        headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"]
                        message = {**message, "headers": headers + [(b"cache-control", b"no-store")]}
                    await send(message)
                await self.app(scope, receive, private_send)
                return
        await response(scope, receive, send)
