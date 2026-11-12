"""Gestor de proveedores de IA.

Responsabilidades:
- Construir la cadena de proveedores según configuración.
- Ejecutar generate() con fallback automático si un proveedor falla.
- Registrar cada intento (evento ProviderFallbackEvent en el bus).

Regla del proyecto: la selección es por CAPACIDAD/configuración, nunca
por nombre de proveedor hardcodeado en la lógica de negocio.
"""

from __future__ import annotations

from backend.brain.providers.echo import EchoProvider
from backend.brain.providers.ollama import OllamaProvider, ProviderError
from backend.brain.providers.openai_compat import OpenAICompatProvider
from backend.brain.providers.groq import GroqProvider
from backend.brain.providers.gemini import GeminiProvider
from backend.core.config import BrainConfig
from backend.core.events import ProviderFallbackEvent, bus


class BrainManager:
    # Proveedores considerados EXTERNOS (nube). En modo privado se excluyen.
    EXTERNAL_PROVIDERS = {"openai_compat", "groq", "gemini"}

    def __init__(self, config: BrainConfig) -> None:
        self._config = config
        self._private_mode = False
        self._providers = self._build_chain(config)
        self.usage_log: list[dict[str, str]] = []
        self.last_provider: str | None = None
        self.last_provider_stats: dict = {}

    @staticmethod
    def _build_chain(config: BrainConfig, *, private: bool = False) -> list:
        """Construye la lista ordenada de proveedores disponibles."""
        chain: list = []

        def add(name: str) -> None:
            if private and name in BrainManager.EXTERNAL_PROVIDERS:
                return  # modo privado: no se instancia proveedor externo
            if name == "echo":
                chain.append(EchoProvider())
            elif name == "ollama":
                chain.append(
                    OllamaProvider(
                        config.ollama_url, config.ollama_model,
                        keep_alive=config.ollama_keep_alive,
                    )
                )
            elif name == "openai_compat":
                if config.openai_base_url and config.openai_model:
                    chain.append(
                        OpenAICompatProvider(
                            config.openai_base_url, config.openai_model
                        )
                    )
            elif name == "groq":
                chain.append(GroqProvider(model=config.groq_model))
            elif name == "gemini":
                chain.append(GeminiProvider(model=config.gemini_model))

        add(config.provider)
        for fallback in config.fallback_providers:
            if fallback != config.provider:
                add(fallback)
        # Garantía mínima: siempre hay al menos el proveedor echo.
        if not chain:
            chain.append(EchoProvider())
        return chain

    def set_private_mode(self, enabled: bool) -> None:
        """Activa/desactiva el modo privado reconstruyendo la cadena.

        En modo privado se excluyen los proveedores externos (nube);
        solo quedan los locales (ollama, echo).
        """
        self._private_mode = enabled
        self._providers = self._build_chain(self._config, private=enabled)

    @property
    def private_mode(self) -> bool:
        return self._private_mode

    @property
    def provider_names(self) -> list[str]:
        return [p.name for p in self._providers]

    @property
    def active_provider_name(self) -> str:
        return self._providers[0].name if self._providers else "none"

    def describe(self) -> str:
        """Descripción real del cerebro activo (proveedor + modelo).

        Se inyecta en el system prompt para que JARVIS responda con datos
        veraces sobre sí mismo en lugar de inventarlos.
        """
        if not self._providers:
            return "ninguno"
        p = self._providers[0]
        model = getattr(p, "model", None) or getattr(p, "_model", None)
        if model:
            return f"{p.name} ({model})"
        return p.name

    async def generate(
        self,
        messages: list[dict[str, str]],
        *,
        system: str = "",
        max_tokens: int = 1024,
    ) -> tuple[str, str]:
        """Genera una respuesta probando cada proveedor en orden.

        Devuelve (texto, nombre_del_proveedor_que_respondió).
        Lanza ProviderError solo si TODOS los proveedores fallan.
        """
        last_error: Exception | None = None
        for index, provider in enumerate(self._providers):
            try:
                text = await provider.generate(
                    messages, system=system, max_tokens=max_tokens
                )
                # Respuesta vacía = fallo de generación (Ollama a veces
                # devuelve content vacío). No se acepta: se prueba el
                # siguiente proveedor en lugar de persistir un vacío.
                if not (text or "").strip():
                    raise ProviderError(f"{provider.name}: respuesta vacía")
                self.usage_log.append(
                    {"provider": provider.name, "ok": "true"}
                )
                return text, provider.name
            except Exception as exc:  # noqa: BLE001 - fallback controlado
                last_error = exc
                self.usage_log.append(
                    {"provider": provider.name, "ok": "false", "error": str(exc)}
                )
                if index + 1 < len(self._providers):
                    bus.publish(
                        ProviderFallbackEvent(
                            failed_provider=provider.name,
                            next_provider=self._providers[index + 1].name,
                            error=str(exc)[:200],
                        )
                    )
        raise ProviderError(
            f"Todos los proveedores fallaron. Último error: {last_error}"
        )

    async def generate_stream(
        self,
        messages: list[dict[str, str]],
        *,
        system: str = "",
        max_tokens: int = 1024,
    ):
        """Genera la respuesta de forma incremental (async generator).

        Devuelve fragmentos de texto (tokens/deltas). Fallback: si un
        proveedor falla ANTES de emitir el primer fragmento, se prueba
        el siguiente. Una vez emitido contenido no hay fallback (evita
        respuestas duplicadas/contradictorias).

        El proveedor que respondió queda en `self.last_provider` y sus
        estadísticas (si las expone) en `self.last_provider_stats`.
        """
        last_error: Exception | None = None
        for index, provider in enumerate(self._providers):
            stream_fn = getattr(provider, "generate_stream", None)
            yielded = False
            try:
                if stream_fn is not None:
                    agen = stream_fn(messages, system=system, max_tokens=max_tokens)
                    async for tok in agen:
                        yielded = True
                        yield tok
                    self.last_provider = provider.name
                    stats = getattr(provider, "last_stats", None)
                    self.last_provider_stats = stats if isinstance(stats, dict) else {}
                    self.usage_log.append({"provider": provider.name, "ok": "true", "stream": "true"})
                    return
                # Proveedor sin streaming: respuesta completa como un solo fragmento
                text = await provider.generate(messages, system=system, max_tokens=max_tokens)
                if not (text or "").strip():
                    raise ProviderError(f"{provider.name}: respuesta vacía")
                yielded = True
                yield text
                self.last_provider = provider.name
                self.last_provider_stats = {}
                self.usage_log.append({"provider": provider.name, "ok": "true", "stream": "false"})
                return
            except Exception as exc:  # noqa: BLE001 - fallback controlado
                last_error = exc
                self.usage_log.append(
                    {"provider": provider.name, "ok": "false", "error": str(exc)[:200], "stream": "true"}
                )
                if yielded:
                    # Error a mitad de stream: no se puede cambiar de
                    # proveedor sin duplicar/contradecir lo ya emitido.
                    raise ProviderError(
                        f"{provider.name}: error durante el stream: {exc}"
                    ) from exc
                if index + 1 < len(self._providers):
                    bus.publish(
                        ProviderFallbackEvent(
                            failed_provider=provider.name,
                            next_provider=self._providers[index + 1].name,
                            error=str(exc)[:200],
                        )
                    )
        raise ProviderError(
            f"Todos los proveedores fallaron. Último error: {last_error}"
        )
