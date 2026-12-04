"""Proveedor Groq — API compatible con OpenAI.

Groq ofrece una API rápida y gratuita con modelos como Llama, Mixtral,
Gemma, etc. La API es compatible con OpenAI, por lo que se puede usar
el endpoint /chat/completions.

API Key: se lee de GROQ_API_KEY o JARVIS_GROQ_API_KEY.
Endpoint: https://api.groq.com/openai/v1
"""

from __future__ import annotations

import logging
import httpx

from backend.core.security import get_secret
from backend.brain.providers.ollama import ProviderError


LOG = logging.getLogger(__name__)


class GroqProvider:
    name = "groq"

    def __init__(
        self,
        model: str = "llama-3.3-70b-versatile",
        api_key_env: str = "GROQ_API_KEY",
        timeout: float = 30.0,
    ) -> None:
        self._model = model
        self._api_key_env = api_key_env
        self._timeout = timeout
        self._base_url = "https://api.groq.com/openai/v1"
        self.last_stats: dict = {}

    @property
    def model(self) -> str:
        return self._model

    def _payload(self, messages, max_tokens, *, stream=False):
        payload = {"model": self._model, "messages": messages,
                   "temperature": 0.7, "top_p": 0.9}
        if self._model in ("openai/gpt-oss-120b", "openai/gpt-oss-20b"):
            # Completion budget includes hidden reasoning, not only spoken text.
            payload.update(max_completion_tokens=max(512, max_tokens),
                           reasoning_effort="low", include_reasoning=False)
        else:
            payload["max_tokens"] = max_tokens
        if stream:
            payload["stream"] = True
        return payload

    async def _get_api_key(self) -> str:
        """Obtiene la API key de Groq."""
        api_key = get_secret(self._api_key_env, "JARVIS_GROQ_API_KEY")
        if not api_key:
            raise ProviderError(
                f"groq: falta la API key ({self._api_key_env} o JARVIS_GROQ_API_KEY)"
            )
        return api_key

    async def generate(
        self,
        messages: list[dict[str, str]],
        *,
        system: str = "",
        max_tokens: int = 1024,
    ) -> str:
        """Genera una respuesta usando Groq API."""
        api_key = await self._get_api_key()

        payload_messages = []
        if system:
            payload_messages.append({"role": "system", "content": system})
        payload_messages.extend(messages)

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=self._payload(payload_messages, max_tokens),
                )
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPStatusError as exc:
            LOG.warning("GROQ_HTTP_FAILURE status=%d", exc.response.status_code)
            if exc.response.status_code == 429:
                raise ProviderError("groq: rate limit excedido (429)") from exc
            elif exc.response.status_code == 401:
                raise ProviderError("groq: API key inválida (401)") from exc
            elif exc.response.status_code == 403:
                raise ProviderError("groq: acceso denegado (403)") from exc
            else:
                raise ProviderError(f"groq: HTTP {exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"groq: {exc}") from exc

        try:
            content = data["choices"][0]["message"]["content"]
            # Guardar estadísticas de uso
            usage = data.get("usage", {})
            self.last_stats = {
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
                "total_tokens": usage.get("total_tokens", 0),
            }
            finish = data["choices"][0].get("finish_reason")
            if finish in ("stop", "length", "tool_calls", "content_filter"):
                self.last_stats["finish_reason"] = finish
            if not isinstance(content, str) or not content.strip():
                LOG.warning("GROQ_EMPTY mode=complete finish=%s", self.last_stats.get("finish_reason", "unknown"))
                raise ProviderError("groq: respuesta vacía")
            return content
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"groq: respuesta inesperada") from exc

    async def generate_stream(
        self,
        messages: list[dict[str, str]],
        *,
        system: str = "",
        max_tokens: int = 1024,
    ):
        """Genera la respuesta de forma incremental (streaming).

        Devuelve un async generator de fragmentos de texto.
        """
        api_key = await self._get_api_key()

        payload_messages = []
        if system:
            payload_messages.append({"role": "system", "content": system})
        payload_messages.extend(messages)

        self.last_stats = {}
        got_any = False

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                async with client.stream(
                    "POST",
                    f"{self._base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=self._payload(payload_messages, max_tokens, stream=True),
                ) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data: "):
                            continue
                        data_str = line[6:]  # Remove "data: "
                        if data_str == "[DONE]":
                            break
                        try:
                            import json
                            data = json.loads(data_str)
                            choices = data.get("choices") or []
                            usage = data.get("usage") or (data.get("x_groq") or {}).get("usage") or {}
                            if usage:
                                for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                                    if key in usage:
                                        self.last_stats[key] = usage[key]
                            if not choices:
                                continue
                            choice = choices[0]
                            if choice.get("finish_reason") in ("stop", "length", "tool_calls", "content_filter"):
                                self.last_stats["finish_reason"] = choice["finish_reason"]
                            delta = choice.get("delta") or {}
                            content = delta.get("content", "")
                            if isinstance(content, str) and (content.strip() or got_any):
                                got_any = True
                                yield content
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue
        except httpx.HTTPStatusError as exc:
            LOG.warning("GROQ_HTTP_FAILURE status=%d", exc.response.status_code)
            if exc.response.status_code == 429:
                raise ProviderError("groq: rate limit excedido (429)") from exc
            elif exc.response.status_code == 401:
                raise ProviderError("groq: API key inválida (401)") from exc
            else:
                raise ProviderError(f"groq: HTTP {exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"groq: {exc}") from exc

        if not got_any:
            LOG.warning("GROQ_EMPTY mode=stream finish=%s", self.last_stats.get("finish_reason", "unknown"))
            # No content reached the client: one bounded nonstream recovery is safe.
            if self._model in ("openai/gpt-oss-120b", "openai/gpt-oss-20b"):
                LOG.warning("GROQ_RECOVERY mode=complete")
                yield await self.generate(messages, system=system, max_tokens=max_tokens)
                return
            raise ProviderError("groq: stream vacío")

    async def list_models(self) -> list[dict]:
        """Lista los modelos disponibles en la cuenta de Groq."""
        api_key = await self._get_api_key()
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.get(
                    f"{self._base_url}/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                resp.raise_for_status()
                data = resp.json()
                return data.get("data", [])
        except httpx.HTTPError as exc:
            raise ProviderError(f"groq: error listando modelos: {exc}") from exc
