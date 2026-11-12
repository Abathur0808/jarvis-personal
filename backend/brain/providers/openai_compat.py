"""Proveedor compatible con la API de OpenAI (Groq, Gemini AI Studio,
OpenRouter free tier, etc.).

La API key se lee del entorno con core.security.get_secret; nunca se
almacena en el código ni en la configuración del repo.
"""

from __future__ import annotations

import httpx

from backend.core.security import get_secret
from backend.brain.providers.ollama import ProviderError


class OpenAICompatProvider:
    name = "openai_compat"

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key_env: str = "JARVIS_OPENAI_API_KEY",
        timeout: float = 60.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._api_key_env = api_key_env
        self._timeout = timeout

    async def generate(
        self,
        messages: list[dict[str, str]],
        *,
        system: str = "",
        max_tokens: int = 1024,
    ) -> str:
        api_key = get_secret(self._api_key_env, "OPENAI_API_KEY")
        if not api_key:
            raise ProviderError(
                f"openai_compat: falta la API key ({self._api_key_env})"
            )
        if not self._base_url or not self._model:
            raise ProviderError("openai_compat: base_url o model no configurados")

        payload_messages = []
        if system:
            payload_messages.append({"role": "system", "content": system})
        payload_messages.extend(messages)

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": self._model,
                        "messages": payload_messages,
                        "max_tokens": max_tokens,
                    },
                )
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPError as exc:
            raise ProviderError(f"openai_compat: {exc}") from exc

        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"openai_compat: respuesta inesperada") from exc
