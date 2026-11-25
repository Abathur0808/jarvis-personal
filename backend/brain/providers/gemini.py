"""Proveedor Gemini — Google AI Studio.

Usa el SDK oficial google-genai para integración con Gemini.
API Key: se lee de GEMINI_API_KEY o JARVIS_GEMINI_API_KEY.
Modelo: configurable via JARVIS_GEMINI_MODEL.
"""

from __future__ import annotations

from google import genai
from google.genai import types

from backend.core.security import get_secret
from backend.brain.providers.ollama import ProviderError


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        model: str = "gemini-2.0-flash-exp",
        api_key_env: str = "GEMINI_API_KEY",
        timeout: float = 60.0,
    ) -> None:
        self._model = model
        self._api_key_env = api_key_env
        self._timeout = timeout
        self._client: genai.Client | None = None
        self.last_stats: dict = {}

    @property
    def model(self) -> str:
        return self._model

    async def _get_client(self) -> genai.Client:
        """Obtiene o crea el cliente de Gemini."""
        if self._client is None:
            api_key = get_secret(self._api_key_env, "JARVIS_GEMINI_API_KEY")
            if not api_key:
                raise ProviderError(
                    f"gemini: falta la API key ({self._api_key_env} o JARVIS_GEMINI_API_KEY)"
                )
            self._client = genai.Client(api_key=api_key)
        return self._client

    def _convert_messages(self, messages: list[dict[str, str]], system: str = "") -> list[types.Content]:
        """Convierte mensajes de JARVIS al formato de Gemini."""
        # Las instrucciones se envían con GenerateContentConfig.system_instruction,
        # NUNCA como un mensaje "user": eso altera el orden de conversación.
        contents = []

        # Convertir mensajes del historial
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            
            # Gemini usa "user" y "model" en lugar de "user" y "assistant"
            if role == "assistant":
                role = "model"
            
            contents.append(
                types.Content(
                    role=role,
                    parts=[types.Part(text=content)],
                )
            )
        
        return contents

    async def generate(
        self,
        messages: list[dict[str, str]],
        *,
        system: str = "",
        max_tokens: int = 1024,
    ) -> str:
        """Genera una respuesta usando Gemini API."""
        client = await self._get_client()
        contents = self._convert_messages(messages, system)
        
        try:
            response = await client.aio.models.generate_content(
                model=self._model,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system or None,
                    max_output_tokens=max_tokens,
                    temperature=0.7,
                    top_p=0.9,
                ),
            )
            
            # response.text reúne las partes textuales visibles (no solo
            # parts[0], que puede ser razonamiento u otra parte sin texto).
            text = (response.text or "").strip()
            if not text:
                raise ProviderError("gemini: respuesta vacía")
            if response.usage_metadata:
                self.last_stats = {
                    "prompt_tokens": response.usage_metadata.prompt_token_count or 0,
                    "completion_tokens": response.usage_metadata.candidates_token_count or 0,
                    "total_tokens": response.usage_metadata.total_token_count or 0,
                }
            return text
                
        except Exception as exc:
            raise ProviderError(f"gemini: {exc}") from exc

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
        client = await self._get_client()
        contents = self._convert_messages(messages, system)
        
        self.last_stats = {}
        got_any = False
        
        try:
            async for chunk in await client.aio.models.generate_content_stream(
                model=self._model,
                contents=contents,
                config=types.GenerateContentConfig(
                    # El primer texto visible alimenta la síntesis de voz.
                    thinking_config=(
                        types.ThinkingConfig(thinking_level="MINIMAL")
                        if self._model.removeprefix("models/") == "gemini-3.5-flash"
                        else None
                    ),
                    system_instruction=system or None,
                    max_output_tokens=max_tokens,
                    temperature=0.7,
                    top_p=0.9,
                ),
            ):
                if chunk.text:
                    got_any = True
                    yield chunk.text
                    
                    # Guardar estadísticas si están disponibles
                    if chunk.usage_metadata:
                        self.last_stats = {
                            "prompt_tokens": chunk.usage_metadata.prompt_token_count or 0,
                            "completion_tokens": chunk.usage_metadata.candidates_token_count or 0,
                            "total_tokens": chunk.usage_metadata.total_token_count or 0,
                        }
                        
        except Exception as exc:
            raise ProviderError(f"gemini: {exc}") from exc
            
        if not got_any:
            raise ProviderError("gemini: stream vacío")

    async def list_models(self) -> list[dict]:
        """Lista los modelos disponibles en la cuenta de Gemini."""
        client = await self._get_client()
        try:
            models = await client.aio.models.list()
            return [
                {
                    "name": model.name,
                    "display_name": getattr(model, "display_name", model.name),
                    "description": getattr(model, "description", ""),
                }
                for model in models
            ]
        except Exception as exc:
            raise ProviderError(f"gemini: error listando modelos: {exc}") from exc
