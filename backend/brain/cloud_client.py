"""Opt-in desktop bridge to the personal cloud API; never exposes secrets."""
from __future__ import annotations

import os
import re
from urllib.parse import urlsplit

import httpx


class CloudUnavailable(Exception):
    """Connection could not be established; safe to use local fallback."""


class CloudRequestError(Exception):
    """Request may have reached cloud; do not replay automatically."""


class CloudChatClient:
    def __init__(self, url: str, token: str, *, transport=None, account_id: str | None = None):
        url = url.rstrip("/")
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.path or parsed.query or parsed.fragment):
            raise ValueError("JARVIS_CLOUD_URL must be an HTTPS origin")
        if len(token) < 32 or not token.isascii() or any(c.isspace() for c in token):
            raise ValueError("JARVIS_CLOUD_TOKEN missing or invalid")
        if account_id is not None:
            if (url != "https://jarvis-personal.chilecentral.cloudapp.azure.com"
                    or not re.fullmatch(r"g_[a-f0-9]{64}", account_id)
                    or not re.fullmatch(r"d_[A-Za-z0-9_-]{43}", token)):
                raise ValueError("Vínculo cloud inválido")
        self.account_id = account_id
        self._url = url
        self._token = token
        self._transport = transport

    @classmethod
    def from_env(cls):
        if os.getenv("JARVIS_REMOTE_CHAT", "0") != "1":
            return None
        if os.getenv("JARVIS_REMOTE_ACCOUNT", "0") == "1":
            from backend.brain.cloud_credential import read_device_credential
            record = read_device_credential()
            return cls(record["origin"], record["token"], account_id=record["user_id"])
        return cls(
            os.getenv("JARVIS_CLOUD_URL", ""),
            os.getenv("JARVIS_CLOUD_TOKEN", ""),
        )

    async def account_snapshot(self) -> dict:
        if self.account_id is None:
            raise CloudRequestError("No hay una cuenta vinculada activa")
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(12.0, connect=3.0),
                follow_redirects=False, trust_env=False, transport=self._transport,
            ) as client:
                response = await client.get(self._url + "/device/snapshot",
                                            headers={"Authorization": "Bearer " + self._token})
            if response.status_code != 200:
                raise CloudRequestError(f"Cloud respondió HTTP {response.status_code}")
            data = response.json()
            if (not isinstance(data, dict) or data.get("user_id") != self.account_id
                    or not all(isinstance(data.get(k), str) for k in ("email", "display_name", "device_name"))
                    or not isinstance(data.get("messages"), list)
                    or not isinstance(data.get("memories"), dict)
                    or not isinstance(data.get("items"), list)):
                raise ValueError()
            # Only explicit public-to-this-account fields; never forward credentials.
            return {k: data[k] for k in ("user_id", "email", "display_name", "device_name",
                                         "messages", "memories", "items")}
        except (httpx.HTTPError, ValueError, TypeError):
            raise CloudRequestError("No se pudo consultar la cuenta cloud") from None

    async def chat(self, message: str, thread_id: str | None = None) -> dict[str, str]:
        if self.account_id is not None:
            from contextlib import aclosing
            async with aclosing(self.stream(message, thread_id)) as events:
                async for event in events:
                    if event["type"] == "done":
                        return {"reply": event["reply"], "provider": event["provider"]}
            raise CloudRequestError("Streaming de cuenta incompleto")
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
                    or not reply.strip() or provider not in {"groq", "memory", "web", "echo", "clock", "local", "gmail", "brief", "weather"}):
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
                    "POST", self._url + ("/device/chat/stream" if self.account_id else "/chat/stream"),
                    headers={"Authorization": "Bearer " + self._token,
                             "Accept": "application/x-ndjson"},
                    json=({"message": message, "thread_id": thread_id} if self.account_id else
                          {"user_id": "default", "message": message,
                           "thread_id": thread_id, "mode": "chat"}),
                ) as response:
                    received_response = True
                    if response.status_code == 404 and self.account_id is None:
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
                        if self.account_id is not None and event.get("user_id") != self.account_id:
                            raise CloudRequestError("Identidad cloud inválida")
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
                                    or event.get("provider") not in {"groq", "memory", "web", "echo", "clock", "local", "gmail", "brief", "weather"}):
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
            if not received_response and self.account_id is None:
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
