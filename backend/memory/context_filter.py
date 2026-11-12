"""Exclusiones centralizadas del contexto del modelo.

Mensajes de prueba generados durante el desarrollo que contaminan el
historial que recibe el LLM (p. ej. formulaciones incorrectas de
identidad que el modelo imita). Los registros permanecen intactos en
SQLite; solo se excluyen del historial enviado al modelo, de forma
centralizada para que el chat normal y el agente se comporten igual.
"""

from __future__ import annotations

# IDs de mensajes de prueba (perfil default) a excluir del contexto.
# - Rangos de tests automatizados: 103-110, 117-124, 127-132.
# - Turnos del asistente con atribución incorrecta de identidad
#   ("Me llamas Diego" / "me has llamado Diego") en la conversación
#   real 96-116: 96, 98, 102, 114, 116 (110 ya estaba en el rango).
# Los registros permanecen intactos en SQLite.
EXCLUDED_MESSAGE_IDS: frozenset[int] = frozenset(
    list(range(103, 111))
    + list(range(117, 125))
    + list(range(127, 133))
    + [96, 98, 102, 114, 116]
)


DEFAULT_EXCLUDED_PROFILE_ID = "default"


def is_excluded(
    message_id: int,
    user_id: str,
    excluded_ids: frozenset[int] | None = None,
) -> bool:
    """Excluye IDs de depuración solo del perfil al que pertenecen.

    Los IDs SQLite son globales para la base de datos; aplicar esta lista a
    todos los usuarios ocultaría mensajes legítimos de otros perfiles.
    excluded_ids permite inyectar un conjunto en pruebas sin mutar estado global.
    """
    ids = EXCLUDED_MESSAGE_IDS if excluded_ids is None else excluded_ids
    return user_id == DEFAULT_EXCLUDED_PROFILE_ID and message_id in ids
