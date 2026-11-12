"""Gestión de secretos.

Regla del proyecto: ningún secreto en el código ni en archivos del repo.
Orden de resolución: variable de entorno -> (futuro) almacén de
credenciales del SO. Nunca se escribe un secreto a disco desde aquí.
"""

from __future__ import annotations

import os


def get_secret(name: str, env_fallback: str = "") -> str:
    """Devuelve el secreto `name` desde el entorno o '' si no existe.

    `env_fallback` permite una variable de entorno alternativa (p. ej.
    JARVIS_OPENAI_API_KEY -> OPENAI_API_KEY).
    """
    value = os.environ.get(name, "")
    if value:
        return value
    if env_fallback:
        return os.environ.get(env_fallback, "")
    return ""
