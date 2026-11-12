"""Proveedor Ollama — modelos locales gratuitos.

Requiere Ollama instalado (https://ollama.com) y un modelo descargado
manualmente por el usuario (este código NUNCA descarga modelos).

API: POST {base_url}/api/chat con {model, messages, stream:false}.
"""

from __future__ import annotations

import json

import httpx


class ProviderError(RuntimeError):
    """Error de un proveedor de IA; el manager lo usa para fallback."""


class OllamaProvider:
    name = "ollama"

    @property
    def model(self) -> str:
        return self._model

    def __init__(self, base_url: str, model: str, timeout: float = 60.0,
                 keep_alive: str = "30m") -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout
        # E5: evita que Ollama descargue el modelo tras ~5 min de
        # inactividad (cold start de ~2-5 s en la siguiente consulta).
        self._keep_alive = keep_alive

    async def generate(
        self,
        messages: list[dict[str, str]],
        *,
        system: str = "",
        max_tokens: int = 1024,
    ) -> str:
        payload_messages = []
        if system:
            payload_messages.append({"role": "system", "content": system})
        payload_messages.extend(messages)

        # Ollama/llama3.2 puede devolver HTTP 200 con `message.content`
        # vacío cuando el modelo muestrea un token EOS como primer token
        # de generación (observado en producción: eval=1 token, done=stop).
        # Es un fallo de generación, no una respuesta: se reintenta un
        # número limitado de veces antes de declarar error.
        last_detail = ""
        for attempt in range(3):
            # En reintentos se añade una nota neutra al system para romper
            # la similitud de prefijo con la respuesta vacía anterior: el
            # caché de Ollama reutiliza el contexto y puede repetir el EOS
            # inmediato si el prompt es idéntico.
            attempt_system = system
            if attempt:
                attempt_system = (
                    (system + "\n" if system else "")
                    + "(Nota interna: responde de forma breve y directa.)"
                )
            attempt_messages = []
            if attempt_system:
                attempt_messages.append({"role": "system", "content": attempt_system})
            attempt_messages.extend(messages)
            try:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    resp = await client.post(
                        f"{self._base_url}/api/chat",
                        json={
                            "model": self._model,
                            "messages": attempt_messages,
                            "stream": False,
                            "keep_alive": self._keep_alive,
                            "options": {"num_predict": max_tokens},
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
            except httpx.HTTPError as exc:
                raise ProviderError(f"ollama: {exc}") from exc

            try:
                content = data["message"]["content"]
            except (KeyError, TypeError) as exc:
                raise ProviderError(
                    f"ollama: respuesta inesperada: {data!r}"
                ) from exc
            if (content or "").strip():
                return content
            last_detail = (
                f"done_reason={data.get('done_reason')!r} "
                f"eval_count={data.get('eval_count')} "
                f"prompt_eval_count={data.get('prompt_eval_count')}"
            )
        raise ProviderError(f"ollama: respuesta vacía tras 3 intentos ({last_detail})")

    async def generate_stream(
        self,
        messages: list[dict[str, str]],
        *,
        system: str = "",
        max_tokens: int = 1024,
    ):
        """Genera la respuesta de forma incremental (stream=true).

        Devuelve un async generator de fragmentos de texto (deltas de
        `message.content`). Lanza ProviderError si la conexión falla
        antes del primer token. Expone `last_stats` al agotarse:
        {"eval_count": int, "eval_duration_s": float, "tokens_per_s": float}.
        """
        payload_messages = []
        if system:
            payload_messages.append({"role": "system", "content": system})
        payload_messages.extend(messages)
        self.last_stats: dict = {}
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                async with client.stream(
                    "POST",
                    f"{self._base_url}/api/chat",
                    json={
                        "model": self._model,
                        "messages": payload_messages,
                        "stream": True,
                        "keep_alive": self._keep_alive,
                        "options": {"num_predict": max_tokens},
                    },
                ) as resp:
                    resp.raise_for_status()
                    got_any = False
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        try:
                            data = json.loads(line)
                        except ValueError:
                            continue
                        content = (data.get("message") or {}).get("content") or ""
                        if content:
                            got_any = True
                            yield content
                        if data.get("done"):
                            eval_count = data.get("eval_count") or 0
                            eval_dur_s = (data.get("eval_duration") or 0) / 1e9
                            self.last_stats = {
                                "eval_count": eval_count,
                                "eval_duration_s": round(eval_dur_s, 3),
                                "tokens_per_s": (
                                    round(eval_count / eval_dur_s, 1)
                                    if eval_dur_s > 0 else None
                                ),
                            }
                    if not got_any:
                        raise ProviderError("ollama: stream vacío")
        except httpx.HTTPError as exc:
            raise ProviderError(f"ollama: {exc}") from exc
