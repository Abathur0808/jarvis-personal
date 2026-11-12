"""Proveedor offline para desarrollo y pruebas.

No requiere Internet ni modelos: devuelve una respuesta determinista
basada en el último mensaje del usuario. Sirve para verificar toda la
cadena (API -> memoria -> contexto) sin costo ni dependencias externas.
"""

from __future__ import annotations


class EchoProvider:
    name = "echo"

    async def generate(
        self,
        messages: list[dict[str, str]],
        *,
        system: str = "",
        max_tokens: int = 1024,
    ) -> str:
        last_user = next(
            (m["content"] for m in reversed(messages) if m.get("role") == "user"),
            "",
        )
        return f"[eco] Recibí: {last_user}"
