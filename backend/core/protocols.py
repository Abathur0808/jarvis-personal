"""Protocolos estructurales del sistema.

Solo tipado estructural (typing.Protocol): los proveedores y herramientas
no necesitan heredar de una clase base, solo cumplir la interfaz.
"""

from __future__ import annotations

from typing import AsyncIterator, Protocol, runtime_checkable


@runtime_checkable
class BrainProvider(Protocol):
    """Proveedor de modelo de IA intercambiable."""

    name: str

    async def generate(
        self,
        messages: list[dict[str, str]],
        *,
        system: str = "",
        max_tokens: int = 1024,
    ) -> str:
        """Genera una respuesta de texto a partir de mensajes de chat."""
        ...


@runtime_checkable
class StreamingBrainProvider(Protocol):
    """Proveedor con salida en streaming (futuras fases)."""

    name: str

    def stream(
        self,
        messages: list[dict[str, str]],
        *,
        system: str = "",
    ) -> AsyncIterator[str]:
        ...


@runtime_checkable
class Tool(Protocol):
    """Herramienta ejecutable por el asistente (Fase 4)."""

    name: str
    risk_level: str  # "low" | "medium" | "high" | "critical"

    async def run(self, **kwargs: object) -> str:
        ...
