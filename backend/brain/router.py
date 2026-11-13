"""Enrutador de capacidades.

Decide QUÉ proveedor usar según la capacidad requerida (texto, visión,
streaming...) y la configuración disponible. Nunca compara nombres de
modelos hardcodeados: trabaja con capacidades declaradas.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderCapabilities:
    name: str
    supports_text: bool = True
    supports_vision: bool = False
    supports_streaming: bool = False
    supports_tools: bool = False


def capabilities_for(provider_name: str) -> ProviderCapabilities:
    """Capacidades conocidas por proveedor (Fase 1: solo texto)."""
    table = {
        "echo": ProviderCapabilities(name="echo"),
        "ollama": ProviderCapabilities(name="ollama"),
        "openai_compat": ProviderCapabilities(
            name="openai_compat", supports_vision=True, supports_tools=True
        ),
        "groq": ProviderCapabilities(
            name="groq", supports_vision=True, supports_tools=True, supports_streaming=True
        ),
        # Gemini implementa generación incremental; visión y tools no se
        # anuncian hasta que el adaptador soporte esos payloads.
        "gemini": ProviderCapabilities(name="gemini", supports_streaming=True),
    }
    return table.get(provider_name, ProviderCapabilities(name=provider_name))


def select_provider(
    required: ProviderCapabilities,
    available: list[str],
) -> str | None:
    """Devuelve el primer proveedor disponible que cubre `required`."""
    for name in available:
        caps = capabilities_for(name)
        if (
            (not required.supports_vision or caps.supports_vision)
            and (not required.supports_tools or caps.supports_tools)
            and (not required.supports_streaming or caps.supports_streaming)
        ):
            return name
    return None
