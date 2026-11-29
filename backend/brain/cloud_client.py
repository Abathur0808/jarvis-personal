"""Opt-in desktop bridge to the personal cloud API; never exposes secrets."""
from __future__ import annotations

import os
from urllib.parse import urlsplit

import httpx


class CloudUnavailable(Exception):
    """Connection could not be established; safe to use local fallback."""


class CloudRequestError(Exception):
    """Request may have reached cloud; do not replay automatically."""


class CloudChatClient:
    def __init__(self, url: str, token: str, *, transport=None):
        url = url.rstrip("/")
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.path or parsed.query or parsed.fragment):
            raise ValueError("JARVIS_CLOUD_URL must be an HTTPS origin")
        if len(token) < 32 or not token.isascii() or any(c.isspace() for c in token):
            raise ValueError("JARVIS_CLOUD_TOKEN missing or invalid")
        self._url = url
        self._token = token
        self._transport = transport

    @classmethod
    def from_env(cls):
        if os.getenv("JARVIS_REMOTE_CHAT", "0") != "1":
            return None
        return cls(
            os.getenv("JARVIS_CLOUD_URL", ""),
            os.getenv("JARVIS_CLOUD_TOKEN", ""),
        )

    async def chat(self, message: str, thread_id: str | None = None) -> dict[str, str]:
        # Voice callbacks can run in different event loops: avoid sharing
        # an AsyncClient across those loops. No redirects or retry of POST.
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(60.0, connect=3.0),
                follow_redirects=False, trust_env=False, transport=self._transport,
            ) as client:
                response = await client.post(
                    self._url + "/chat",
                    headers={"Authorization": "Bearer " + self._token},
                    json={"user_id": "default", "message": message,
                          "thread_id": thread_id, "mode": "chat"},
                )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            raise CloudUnavailable("No se pudo conectar al servidor cloud") from None
        except httpx.HTTPError:
            raise CloudRequestError("La respuesta cloud se interrumpió; no se reenvió el turno") from None
        if response.status_code != 200:
            raise CloudRequestError(f"Cloud respondió HTTP {response.status_code}") from None
        try:
            data = response.json()
            reply = data["reply"]
            provider = data["provider"]
            if (data["user_id"] != "default" or not isinstance(reply, str)
                    or not reply.strip() or provider not in {"groq", "memory", "web", "echo"}):
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            raise CloudRequestError("Respuesta cloud inválida") from None
        return {"reply": reply, "provider": provider}


    async def stream(self, message: str, thread_id: str | None = None):
        """Read NDJSON, never retry after a response may have been generated."""
        import json
        received_response = False
        done = False
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(30.0, connect=3.0),
                follow_redirects=False, trust_env=False, transport=self._transport,
            ) as client:
                async with client.stream(
                    "POST", self._url + "/chat/stream",
                    headers={"Authorization": "Bearer " + self._token,
                             "Accept": "application/x-ndjson"},
                    json={"user_id": "default", "message": message,
                          "thread_id": thread_id, "mode": "chat"},
                ) as response:
                    received_response = True
                    if response.status_code == 404:
                        raise CloudStreamUnsupported()
                    if response.status_code != 200:
                        raise CloudRequestError(f"Cloud respondió HTTP {response.status_code}")
                    if not response.headers.get("content-type", "").startswith("application/x-ndjson"):
                        raise CloudRequestError("Formato de streaming cloud inesperado")
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        event = json.loads(line)
                        if not isinstance(event, dict):
                            raise ValueError()
                        kind = event.get("type")
                        if kind == "mark":
                            if isinstance(event.get("name"), str) and isinstance(event.get("ms"), (int, float)):
                                yield event
                        elif kind == "fragment":
                            if not isinstance(event.get("text"), str):
                                raise ValueError()
                            if event["text"].strip():
                                yield event
                        elif kind == "done":
                            if (not isinstance(event.get("reply"), str)
                                    or event.get("provider") not in {"groq", "memory", "web", "echo"}):
                                raise ValueError()
                            if not isinstance(event.get("stats"), dict):
                                event["stats"] = {}
                            done = True
                            yield event
                            break
                        elif kind == "error":
                            raise CloudRequestError("La generación cloud se interrumpió")
                        else:
                            raise ValueError()
            if not done:
                raise CloudRequestError("Streaming cloud terminó sin respuesta final")
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            if not received_response:
                raise CloudUnavailable("No se pudo conectar al servidor cloud") from None
            raise CloudRequestError("Streaming cloud interrumpido") from None
        except (httpx.HTTPError, ValueError, TypeError):
            raise CloudRequestError("Streaming cloud inválido o interrumpido") from None


class CloudStreamUnsupported(Exception):
    """Old cloud gateway returned 404 before accepting the request."""


def eligible(client, *, user_id: str, private: bool, is_minor: bool) -> bool:
    return client is not None and user_id == "default" and not private and not is_minor


def spoken_reply(result: dict[str, str]) -> str:
    # Preserve source links in chat history but avoid reading the entire
    # source list aloud. Ordinary answers are unchanged.
    if result["provider"] == "web":
        return result["reply"].split("Resultados consultados:", 1)[0].strip() or result["reply"]
    return result["reply"]
