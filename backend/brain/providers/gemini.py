"""Proveedor Gemini para Google AI Studio mediante el SDK oficial google-genai.

La API key se lee desde GEMINI_API_KEY o JARVIS_GEMINI_API_KEY. El SDK
se trata como dependencia opcional en tiempo de importación para que una
instalación incompleta de Gemini no impida arrancar el resto de JARVIS.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from backend.core.security import get_secret
from backend.brain.providers.ollama import ProviderError

try:
    from google import genai
    from google.genai import types
    _SDK_IMPORT_ERROR: Exception | None = None
except ImportError as exc:  # permite arrancar JARVIS y reportar el fallo claramente
    genai = None  # type: ignore[assignment]
    types = None  # type: ignore[assignment]
    _SDK_IMPORT_ERROR = exc


DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        model: str = DEFAULT_GEMINI_MODEL,
        api_key_env: str = "GEMINI_API_KEY",
        timeout: float = 60.0,
    ) -> None:
        self._model = (model or DEFAULT_GEMINI_MODEL).strip()
        self._api_key_env = api_key_env
        self._timeout = max(1.0, float(timeout))
        self._client: Any | None = None
        self.last_stats: dict[str, int] = {}

    @property
    def model(self) -> str:
        return self._model

    @property
    def sdk_installed(self) -> bool:
        return genai is not None and types is not None

    @property
    def sdk_error(self) -> str | None:
        return str(_SDK_IMPORT_ERROR) if _SDK_IMPORT_ERROR else None

    def _resolve_api_key(self) -> str:
        """Acepta los nombres estándar y el alias histórico del proyecto."""
        candidates = (
            self._api_key_env,
            "GEMINI_API_KEY",
            "JARVIS_GEMINI_API_KEY",
            "GOOGLE_API_KEY",
        )
        for name in dict.fromkeys(candidates):
            value = get_secret(name)
            if value and value.strip():
                return value.strip()
        return ""

    @property
    def api_key_configured(self) -> bool:
        return bool(self._resolve_api_key())

    @property
    def ready(self) -> bool:
        """Preparación local; no implica que se haya probado la conexión remota."""
        return self.sdk_installed and self.api_key_configured

    async def _get_client(self) -> Any:
        """Crea el cliente oficial una sola vez, con timeout real en milisegundos."""
        if not self.sdk_installed:
            detail = f": {_SDK_IMPORT_ERROR}" if _SDK_IMPORT_ERROR else ""
            raise ProviderError(
                "gemini: google-genai no está instalado o no se pudo importar"
                f"{detail}. Ejecuta python -m pip install -e '.[dev]' "
                "dentro del entorno .venv."
            )
        if self._client is None:
            api_key = self._resolve_api_key()
            if not api_key:
                raise ProviderError(
                    "gemini: falta la API key. Configura GEMINI_API_KEY o "
                    "JARVIS_GEMINI_API_KEY en el archivo .env o en el entorno."
                )
            try:
                self._client = genai.Client(
                    api_key=api_key,
                    # El SDK gestiona la versión estable de Gemini Developer API.
                    # HttpOptions.timeout se expresa en milisegundos.
                    http_options=types.HttpOptions(
                        timeout=int(self._timeout * 1000),
                    ),
                )
            except Exception as exc:  # SDK/configuración local
                raise ProviderError(f"gemini: no se pudo inicializar el cliente: {exc}") from exc
        return self._client

    @staticmethod
    def _convert_messages(messages: list[dict[str, str]]) -> list[Any]:
        """Convierte el historial al formato user/model aceptado por Gemini.

        El system prompt se envía por separado como system_instruction; nunca
        se inserta como un falso mensaje del usuario.
        """
        contents: list[Any] = []
        for msg in messages:
            role = (msg.get("role") or "user").strip().lower()
            if role == "assistant":
                role = "model"
            if role not in {"user", "model"}:
                # Los mensajes de sistema se gestionan en system_instruction.
                continue
            content = msg.get("content", "")
            if not isinstance(content, str) or not content.strip():
                continue
            contents.append(
                types.Content(
                    role=role,
                    parts=[types.Part(text=content)],
                )
            )
        if not contents:
            raise ProviderError("gemini: el historial no contiene mensajes de texto válidos")
        return contents

    def _generation_config(self, system: str, max_tokens: int) -> Any:
        return types.GenerateContentConfig(
            system_instruction=system.strip() or None,
            max_output_tokens=max(1, int(max_tokens)),
            temperature=0.7,
            top_p=0.9,
        )

    @staticmethod
    def _extract_text(response: Any) -> str:
        """Extrae todo el texto disponible sin asumir que la primera parte es textual."""
        try:
            text = getattr(response, "text", None)
        except Exception:
            text = None
        if isinstance(text, str) and text.strip():
            return text

        chunks: list[str] = []
        for candidate in getattr(response, "candidates", None) or []:
            content = getattr(candidate, "content", None)
            for part in getattr(content, "parts", None) or []:
                try:
                    part_text = getattr(part, "text", None)
                except Exception:
                    part_text = None
                if isinstance(part_text, str) and part_text:
                    chunks.append(part_text)
        return "".join(chunks)

    @staticmethod
    def _usage_stats(response: Any) -> dict[str, int]:
        usage = getattr(response, "usage_metadata", None)
        if usage is None:
            return {}

        def number(name: str) -> int:
            value = getattr(usage, name, 0)
            try:
                return max(0, int(value or 0))
            except (TypeError, ValueError):
                return 0

        return {
            "prompt_tokens": number("prompt_token_count"),
            "completion_tokens": number("candidates_token_count"),
            "total_tokens": number("total_token_count"),
        }

    async def generate(
        self,
        messages: list[dict[str, str]],
        *,
        system: str = "",
        max_tokens: int = 1024,
    ) -> str:
        """Genera una respuesta completa mediante Gemini Developer API."""
        client = await self._get_client()
        contents = self._convert_messages(messages)
        self.last_stats = {}
        try:
            response = await client.aio.models.generate_content(
                model=self._model,
                contents=contents,
                config=self._generation_config(system, max_tokens),
            )
            text = self._extract_text(response).strip()
            if not text:
                finish = ""
                candidates = getattr(response, "candidates", None) or []
                if candidates:
                    finish = str(getattr(candidates[0], "finish_reason", "") or "")
                raise ProviderError(
                    "gemini: la API no devolvió texto"
                    + (f" (finish_reason={finish})" if finish else "")
                )
            self.last_stats = self._usage_stats(response)
            return text
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(f"gemini: error en generate_content: {exc}") from exc

    async def generate_stream(
        self,
        messages: list[dict[str, str]],
        *,
        system: str = "",
        max_tokens: int = 1024,
    ) -> AsyncIterator[str]:
        """Genera fragmentos de texto incrementales mediante el SDK asíncrono."""
        client = await self._get_client()
        contents = self._convert_messages(messages)
        self.last_stats = {}
        got_any = False
        try:
            stream = await client.aio.models.generate_content_stream(
                model=self._model,
                contents=contents,
                config=self._generation_config(system, max_tokens),
            )
            async for chunk in stream:
                text = self._extract_text(chunk)
                if text:
                    got_any = True
                    yield text
                stats = self._usage_stats(chunk)
                if stats:
                    self.last_stats = stats
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(f"gemini: error durante generate_content_stream: {exc}") from exc

        if not got_any:
            raise ProviderError("gemini: el stream terminó sin entregar texto")

    async def list_models(self) -> list[dict[str, str]]:
        """Lista modelos que la API key puede consultar (paginación async del SDK)."""
        client = await self._get_client()
        try:
            pager = await client.aio.models.list()
            result: list[dict[str, str]] = []
            if hasattr(pager, "__aiter__"):
                async for model in pager:
                    result.append(self._model_info(model))
            else:
                for model in pager:
                    result.append(self._model_info(model))
            return result
        except Exception as exc:
            raise ProviderError(f"gemini: error listando modelos: {exc}") from exc

    @staticmethod
    def _model_info(model: Any) -> dict[str, str]:
        name = str(getattr(model, "name", "") or "")
        return {
            "name": name.removeprefix("models/"),
            "display_name": str(getattr(model, "display_name", "") or name),
            "description": str(getattr(model, "description", "") or ""),
        }

    async def aclose(self) -> None:
        """Libera el cliente HTTP asíncrono cuando el proveedor se descarta."""
        if self._client is None:
            return
        aio = getattr(self._client, "aio", None)
        close = getattr(aio, "aclose", None)
        if callable(close):
            await close()
        self._client = None
