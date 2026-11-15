"""Gestión de conversaciones: une memoria + cerebro.

Orquesta el flujo de un turno de chat:
1. Persiste el mensaje del usuario y extrae recuerdos (Fase 2).
2. Recupera historial + recuerdos relevantes del usuario y del hogar.
3. Construye el contexto.
4. Llama al BrainManager (con fallback de proveedores).
5. Persiste la respuesta.
6. Opcionalmente extrae recuerdos con LLM (JARVIS_LLM_MEMORY=1).
"""

from __future__ import annotations

import os
import re
import unicodedata
from typing import Any

from backend.brain.context import (
    DEFAULT_SYSTEM_PROMPT,
    build_messages,
    identity_block,
)
from backend.brain.manager import BrainManager
from backend.memory.repository import MemoryRepository
from backend.memory.service import MemoryService

_LLM_MEMORY_ENABLED = os.environ.get("JARVIS_LLM_MEMORY", "").lower() in (
    "1", "true", "yes", "on",
)

# Charla informal: saludos, agradecimientos, risas. Para estos mensajes no
# se recuperan recuerdos (evita que un «hola» arrastre datos técnicos o
# memories ajenas a la conversación).
_SMALLTALK_RE = re.compile(
    r"^\s*[¿¡]*\s*(hola+|buen[oa]s?(\s+(d[ií]as|tardes|noches))?|qu[eé] tal|"
    r"c[oó]mo (est[aá]s|va todo|te va)|qu[eé] pasa|gracias|muchas gracias|"
    r"jaja+|jeje+|ok|vale|s[ií]|no|chau|adi[oó]s|hasta luego|"
    r"cu[eé]ntame algo|qu[eé] bueno|qu[eé] alegr[ií]a)\b[\s\S]{0,40}$",
    re.IGNORECASE,
)


def _is_smalltalk(text: str) -> bool:
    return bool(_SMALLTALK_RE.match(text or ""))


# E6-M1.2: entrada degenerada = solo wake word / activación sin consulta.
# No contiene pregunta ni solicitud clara -> no recuperar recuerdos.
_WAKE_WORDS_RE = re.compile(r"\b(jarvis|yarvis|yarbis)\b", re.IGNORECASE)


def _is_degenerate_input(text: str) -> bool:
    """True si el texto no contiene contenido tras quitar wake words
    y puntuación (p. ej. «JARVIS.» solo)."""
    t = _WAKE_WORDS_RE.sub(" ", text or "")
    words = [w for w in re.split(r"\W+", t) if w]
    return len(words) == 0


# ---------------------------------------------------------------------------
# Recuperación de memoria relevante (optimización conversacional)
# ---------------------------------------------------------------------------

# Consulta explícita de memoria: el usuario PIDE ver/recordar lo guardado.
# Solo en ese caso se recupera la memoria de forma amplia.
_MEMORY_QUERY_RE = re.compile(
    r"\b(?:qu[eé]\s+(?:recuerdas?|tienes\s+guardad[oa]|sabes\s+de\s+m[ií]|"
    r"memorias?\s+tienes)|recuerdos?\s+(?:m[ií]os|del\s+usuario)|"
    r"qu[eé]\s+has\s+aprendido\s+de\s+m[ií]|"
    r"qu[eé]\s+sabes\s+sobre\s+m[ií]|"
    r"what\s+do\s+you\s+remember)\b",
    re.IGNORECASE,
)

# La memoria heredada KV solo se consulta ante una petición explícita.


def _is_memory_query(text: str) -> bool:
    """Indica si el usuario solicita explícitamente revisar sus recuerdos."""
    return bool(_MEMORY_QUERY_RE.search(text or ""))


# Identidad conversacional efímera: una presentación explícita puede
# utilizarse en la conversación reciente sin aprobarla ni persistirla
# como recuerdo definitivo.
_USER_NAME_STATEMENT_RE = re.compile(
    r"^\s*(?:me llamo|mi nombre es)\s+([A-ZÁÉÍÓÚÑa-záéíóúñ]+)\b",
    re.IGNORECASE,
)
_USER_NAME_QUERY_RE = re.compile(
    r"^\s*[¿¡]*(?:y\s+)?(?:c[oó]mo\s+me\s+llamo|c[uú]al\s+es\s+mi\s+nombre)\s*[?!.]*\s*$",
    re.IGNORECASE,
)


# Identidad del creador: respuesta determinista para evitar que el LLM
# confunda la pregunta con la regla de recuperación del nombre del usuario.
_CREATOR_QUERY_RE = re.compile(
    r"^\\s*[¿¡]*(?:qui[eé]n)\\s+te\\s+(?:cre[oó]|desarroll[oó]|program[oó]|construy[oó]|hizo)\\s*[?!.]*\\s*$",
    re.IGNORECASE,
)


def _creator_identity_reply(text: str) -> str | None:
    """Responde preguntas directas sobre quién creó JARVIS con el dato verificado."""
    if not _CREATOR_QUERY_RE.match(text or ""):
        return None
    return "Me creó Diego como parte del proyecto JARVIS PERSONAL, señor."


def _recent_user_name(history: list[dict[str, str]]) -> str | None:
    """Obtiene la última autoidentificación explícita del historial reciente."""
    for message in reversed(history[-20:]):
        if message.get("role") != "user":
            continue
        match = _USER_NAME_STATEMENT_RE.match(message.get("content") or "")
        if match:
            name = match.group(1).strip()
            return name[:1].upper() + name[1:]
    return None


def _name_recall_reply(
    text: str,
    history: list[dict[str, str]],
    user_name: str | None,
) -> str | None:
    """Responde una consulta de nombre solo con una fuente explícita."""
    if not _USER_NAME_QUERY_RE.match(text or ""):
        return None
    name = user_name or _recent_user_name(history)
    return f"Usted se llama {name}, señor." if name else None


class ConversationManager:
    def __init__(
        self,
        memory: MemoryRepository,
        brain: BrainManager,
        *,
        history_limit: int = 20,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        memory_service: MemoryService | None = None,
    ) -> None:
        self._memory = memory
        self._brain = brain
        self._history_limit = history_limit
        self._system_prompt = system_prompt
        self._memory_service = memory_service

    async def chat(
        self,
        user_id: str,
        text: str,
        *,
        thread_id: str | None = None,
        is_minor: bool = False,
        allow_shared_memory: bool = False,
        user_name: str | None = None,
    ) -> dict[str, str]:
        # 0. E6-M1: ¿el mensaje es una decisión sobre una propuesta de voz?
        if self._memory_service is not None:
            decision = self._memory_service.handle_voice_decision(user_id, text)
            if decision is not None:
                reply = self._voice_decision_reply(decision)
                msg_id = self._memory.add_message(
                    user_id, "user", text, thread_id=thread_id
                )
                self._memory.add_message(
                    user_id, "assistant", reply, thread_id=thread_id,
                    provider="memory",
                )
                return {"reply": reply, "provider": "memory"}

        # 1. Persistir el mensaje del usuario y extraer recuerdos
        msg_id = self._memory.add_message(
            user_id, "user", text, thread_id=thread_id
        )
        stored_items: list = []
        if self._memory_service is not None:
            stored_items = self._memory_service.process_user_message(
                user_id,
                text,
                source_message_id=msg_id,
                is_minor=is_minor,
                allow_shared=allow_shared_memory,
            )

        # 2. Contexto: historial + recuerdos relevantes.
        # Los resúmenes de tareas del agente (provider="agent") se excluyen:
        # son informes técnicos que contaminan la conversación normal
        # (un saludo terminaba respondiéndose con estado de Whisper/STT).
        history = self._memory.get_history(
            user_id,
            limit=self._history_limit,
            thread_id=thread_id,
            exclude_providers=("agent",),
        )
        creator_reply = _creator_identity_reply(text)
        if creator_reply is not None:
            self._memory.add_message(
                user_id, "assistant", creator_reply,
                thread_id=thread_id, provider="identity",
            )
            return {"reply": creator_reply, "provider": "identity"}

        creator_reply = _creator_identity_reply(text)
        if creator_reply is not None:
            self._memory.add_message(
                user_id, "assistant", creator_reply,
                thread_id=thread_id, provider="identity",
            )
            yield {
                "type": "fragment",
                "text": creator_reply,
            }
            yield {
                "type": "done",
                "reply": creator_reply,
                "provider": "identity",
                "stats": {"llm_total_ms": 0.0},
            }
            return

        name_reply = _name_recall_reply(text, history, user_name)
        if name_reply is not None:
            self._memory.add_message(
                user_id, "assistant", name_reply,
                thread_id=thread_id, provider="memory",
            )
            return {"reply": name_reply, "provider": "memory"}

        memories = (
            []
            if _is_smalltalk(text) or _is_degenerate_input(text)
            else self._collect_memories(
                user_id, text, allow_shared=allow_shared_memory
            )
        )
        system, messages = build_messages(
            history, system=self._system_prompt, memories=memories,
            user_name=user_name,
        )
        # Identidad verificable: sin esto el modelo inventa su creador
        # o se niega a decir qué modelo usa.
        describe = getattr(self._brain, "describe", None)
        brain_desc = describe() if callable(describe) else "desconocido"
        system = identity_block(brain_desc) + "\n\n" + system
        # E5 4C: compromisos como bloque estructurado propio (registro
        # real de BD), nunca mezclados con los recuerdos.
        cblock = self._commitments_block(user_id, text)
        if cblock:
            system += "\n\n" + cblock

        # 3. Generar respuesta con fallback de proveedores
        reply, provider = await self._brain.generate(
            messages, system=system
        )

        # 4. Persistir la respuesta. Las propuestas de memoria nunca se
        # añaden espontáneamente a una respuesta conversacional.
        self._memory.add_message(
            user_id,
            "assistant",
            reply,
            thread_id=thread_id,
            provider=provider,
        )

        # 5. Extracción LLM opcional (solo con proveedor real)
        if (
            _LLM_MEMORY_ENABLED
            and self._memory_service is not None
            and provider != "echo"
        ):
            await self._memory_service.extract_with_llm(
                user_id,
                text,
                provider_name=provider,
                generate_fn=self._brain.generate,
                is_minor=is_minor,
                source_message_id=msg_id,
            )

        return {"reply": reply, "provider": provider}

    async def chat_stream(
        self,
        user_id: str,
        text: str,
        *,
        thread_id: str | None = None,
        is_minor: bool = False,
        allow_shared_memory: bool = False,
        user_name: str | None = None,
    ):
        """Versión streaming de chat() (E1).

        Async generator que emite eventos de instrumentación y fragmentos:
          {"type": "mark", "name": str, "ms": float}   # hitos del turno
          {"type": "fragment", "text": str}            # fragmento para TTS
          {"type": "done", "reply": str, "provider": str, "stats": dict}

        El texto completo se persiste igual que en chat(); la extracción
        LLM de memoria (si está habilitada) se ejecuta tras el último
        fragmento, sin bloquear la voz.
        """
        import time

        t_start = time.perf_counter()

        def _mark(name: str) -> dict:
            return {
                "type": "mark",
                "name": name,
                "ms": round((time.perf_counter() - t_start) * 1000, 1),
            }

        # 0. E6-M1: decisión sobre propuesta de voz pendiente
        if self._memory_service is not None:
            decision = self._memory_service.handle_voice_decision(user_id, text)
            if decision is not None:
                reply = self._voice_decision_reply(decision)
                self._memory.add_message(user_id, "user", text, thread_id=thread_id)
                self._memory.add_message(
                    user_id, "assistant", reply, thread_id=thread_id,
                    provider="memory",
                )
                yield {"type": "fragment", "text": reply}
                yield {
                    "type": "done", "reply": reply, "provider": "memory",
                    "stats": {"llm_total_ms": 0.0},
                }
                return

        # 1. Persistir mensaje del usuario y extraer recuerdos
        msg_id = self._memory.add_message(
            user_id, "user", text, thread_id=thread_id
        )
        stored_items: list = []
        if self._memory_service is not None:
            stored_items = self._memory_service.process_user_message(
                user_id,
                text,
                source_message_id=msg_id,
                is_minor=is_minor,
                allow_shared=allow_shared_memory,
            )
        yield _mark("memory_user_done")

        # 2. Contexto: historial + recuerdos relevantes
        history = self._memory.get_history(
            user_id,
            limit=self._history_limit,
            thread_id=thread_id,
            exclude_providers=("agent",),
        )
        name_reply = _name_recall_reply(text, history, user_name)
        if name_reply is not None:
            self._memory.add_message(
                user_id, "assistant", name_reply,
                thread_id=thread_id, provider="memory",
            )
            yield {
                "type": "fragment",
                "text": name_reply,
            }
            yield {
                "type": "done",
                "reply": name_reply,
                "provider": "memory",
                "stats": {"llm_total_ms": 0.0},
            }
            return

        memories = (
            []
            if _is_smalltalk(text) or _is_degenerate_input(text)
            else self._collect_memories(
                user_id, text, allow_shared=allow_shared_memory
            )
        )
        system, messages = build_messages(
            history, system=self._system_prompt, memories=memories,
            user_name=user_name,
        )
        describe = getattr(self._brain, "describe", None)
        brain_desc = describe() if callable(describe) else "desconocido"
        system = identity_block(brain_desc) + "\n\n" + system
        cblock = self._commitments_block(user_id, text)
        if cblock:
            system += "\n\n" + cblock
        yield _mark("prompt_ready")

        # 3. Generación incremental con segmentación semántica
        from backend.brain.segmenter import semantic_fragments

        # La voz prioriza respuestas breves para reducir generación y TTS.
        # Las peticiones de análisis, tutorial o detalle conservan su profundidad.
        system += (
            "\n\nMODO VOZ: responde de forma directa y natural. En consultas "
            "cotidianas, prioriza 1 a 3 frases y aproximadamente 20 a 60 palabras; "
            "evita introducciones de relleno y no repitas la pregunta. Amplía cuando "
            "el usuario pida análisis, explicación, tutorial, pasos o detalle. Nunca "
            "sacrifiques precisión, contexto necesario ni advertencias importantes. "
            "Mantén siempre el trato formal de usted y señor."
        )

        t_llm = time.perf_counter()
        token_stream = self._brain.generate_stream(
            messages, system=system, max_tokens=512
        )
        first_token_ms: float | None = None
        reply_parts: list[str] = []

        async def _timed_tokens():
            nonlocal first_token_ms
            async for tok in token_stream:
                if first_token_ms is None:
                    first_token_ms = round(
                        (time.perf_counter() - t_start) * 1000, 1
                    )
                yield tok

        mark_emitted = False
        async for frag in semantic_fragments(
            _timed_tokens(), first_min_chars=14, first_max_chars=56
        ):
            if not mark_emitted and first_token_ms is not None:
                mark_emitted = True
                yield {
                    "type": "mark",
                    "name": "llm_first_token",
                    "ms": first_token_ms,
                }
            reply_parts.append(frag)
            yield {"type": "fragment", "text": frag}

        reply = " ".join(p for p in reply_parts if p).strip()
        provider = getattr(self._brain, "last_provider", None) or "?"
        stats = dict(getattr(self._brain, "last_provider_stats", {}) or {})
        stats["llm_total_ms"] = round((time.perf_counter() - t_llm) * 1000, 1)
        yield _mark("llm_done")

        # 4. Persistir la respuesta completa. Las propuestas de memoria
        # quedan en la interfaz de gestión; no interrumpen la conversación.
        self._memory.add_message(
            user_id,
            "assistant",
            reply,
            thread_id=thread_id,
            provider=provider,
        )

        # 5. Extracción LLM opcional (tras emitir todo el texto)
        if (
            _LLM_MEMORY_ENABLED
            and self._memory_service is not None
            and provider != "echo"
        ):
            await self._memory_service.extract_with_llm(
                user_id,
                text,
                provider_name=provider,
                generate_fn=self._brain.generate,
                is_minor=is_minor,
                source_message_id=msg_id,
            )

        yield {
            "type": "done",
            "reply": reply,
            "provider": provider,
            "stats": stats,
        }

    # ------------------------------------------------------------------
    # E6-M1: propuesta y decisión de memoria por voz
    # ------------------------------------------------------------------

    @staticmethod
    def _voice_decision_reply(decision: dict) -> str:
        action = decision.get("action")
        item = decision.get("memory")
        value = (item.value if item else "").strip().rstrip(".")
        if action == "approved":
            return f"Entendido. Lo recordaré: {value}."
        if action == "rejected":
            return "De acuerdo, lo descarto. No lo recordaré."
        if action == "corrected":
            return f"Corregido: {value}. ¿Desea que lo recuerde así?"
        if action == "correct_failed":
            return "No he podido aplicar esa corrección. ¿Puede repetirla?"
        return "Entendido."

    # Etiquetas de aislamiento semántico (E6-M1.2): el LLM distingue
    # hechos confirmados de propuestas pendientes y de fragmentos
    # históricos no verificados.
    _HISTORY_LABEL = "[CONTEXTO DE CONVERSACIÓN ANTERIOR — NO VERIFICADO]"

    def _collect_memories(
        self, user_id: str, query: str, *, allow_shared: bool = False
    ) -> list[str]:
        """Recuerdos relevantes, aislados por categoría:

        - Recuerdos estructurados aprobados, vigentes y dentro del ámbito permitido.
        - Se conserva categoría, tipo, certeza, origen y vigencia.
        - Los recuerdos pendientes, rechazados, conflictivos y archivados
          quedan fuera de la recuperación contextual.
        - El historial antiguo y el KV legado solo se consultan ante una
          petición explícita de revisar recuerdos.
        """
        memories: list[str] = []
        explicit_memory_query = _is_memory_query(query)
        # El historial antiguo no se mezcla automáticamente con una charla
        # normal. Solo se consulta FTS cuando el usuario pide recordar o
        # revisar explícitamente conversaciones anteriores.
        if explicit_memory_query:
            try:
                fragments = self._memory.search_messages(user_id, query, limit=10)
                memories.extend(
                    f"{self._HISTORY_LABEL} {f}" for f in fragments
                )
            except Exception:  # noqa: BLE001 - FTS puede fallar con queries raros
                pass
        # kv_store y preferencias son un formato legado sin estado de
        # aprobación ni procedencia verificable. Por seguridad NO se
        # inyectan por coincidencia léxica en conversaciones normales:
        # solo se muestran cuando el usuario pide explícitamente revisar
        # qué información tiene guardada JARVIS.
        if explicit_memory_query:
            try:
                from backend.memory.extractor import is_sensitive

                kv = self._memory.list_memories(user_id, shared=False)
                memories.extend(
                    f"[MEMORIA LEGADA PRIVADA] {k}: {v}"
                    for k, v in list(kv.items())[:20]
                    if not is_sensitive(str(k)) and not is_sensitive(str(v))
                )
                if allow_shared:
                    kv_shared = self._memory.list_memories(user_id, shared=True)
                    memories.extend(
                        f"[MEMORIA LEGADA COMPARTIDA] {k}: {v}"
                        for k, v in list(kv_shared.items())[:20]
                        if not is_sensitive(str(k)) and not is_sensitive(str(v))
                    )
                prefs = self._memory.recall(user_id, "preferences")
                if isinstance(prefs, dict):
                    memories.extend(
                        f"[PREFERENCIA LEGADA] {k}: {v}"
                        for k, v in list(prefs.items())[:10]
                        if not is_sensitive(str(k)) and not is_sensitive(str(v))
                    )
            except Exception:  # noqa: BLE001
                pass
        # Recuerdos estructurados: solo aprobados, vigentes y visibles
        # para el perfil. Preservar metadatos evita que el LLM confunda
        # preferencias, hipótesis, proyectos y hechos.
        if self._memory_service is not None:
            try:
                records = self._memory_service.retrieve_context_records(
                    user_id, query, limit=5, allow_shared=allow_shared
                )
                for item in records:
                    labels = [
                        "RECUERDO APROBADO",
                        f"categoria={item.get('category') or 'sin_clasificar'}",
                        f"tipo={item.get('kind') or 'fact'}",
                        f"certeza={item.get('epistemic') or 'desconocida'}",
                        f"origen={item.get('source') or 'desconocido'}",
                        f"alcance={item.get('scope') or 'private'}",
                    ]
                    if item.get("valid_from"):
                        labels.append(f"vigente_desde={item['valid_from']}")
                    if item.get("valid_to"):
                        labels.append(f"vigente_hasta={item['valid_to']}")
                    memories.append(f"[{' | '.join(labels)}] {item['key']}: {item['value']}")
            except Exception:  # noqa: BLE001 - memoria no debe romper el turno
                pass
            # Consulta explícita de memoria: recuperar los aprobados
            # visibles de forma amplia (la FTS por tokens de la pregunta
            # no encontraría nada útil).
            if explicit_memory_query:
                try:
                    approved = self._memory_service.list_memories(
                        user_id, status="approved", include_shared=allow_shared
                    )
                    memories.extend(
                        f"[{'RECUERDO ARCHIVADO' if i.archived_at else 'RECUERDO APROBADO'} | alcance={i.scope} | categoria={i.category} | tipo={i.kind or 'fact'} | certeza={i.epistemic or 'desconocida'} | origen={i.source} | vigencia={i.valid_from or 'sin_inicio'}..{i.valid_to or 'abierta'}] {i.key}: {i.value}"
                        for i in approved[:10]
                    )
                except Exception:  # noqa: BLE001
                    pass
            # Los recuerdos pending/conflict nunca forman parte del contexto
            # del modelo. Solo se muestran en la UI de gestión y requieren
            # una acción explícita del usuario para aprobarlos.
        # Dedup + tope: la memoria nunca debe desplazar al contexto
        # reciente ni inflar el prompt.
        memories = list(dict.fromkeys(memories))
        return memories[:14]

    def _commitments_block(self, user_id: str, query: str) -> str | None:
        """Bloque estructurado de compromisos (E5 4C).

        Se inyecta como sección propia del system prompt (no mezclado con
        los recuerdos): el modelo distingue registros reales de BD de
        contexto conversacional y no puede inventarlos.
        """
        if self._memory_service is None:
            return None
        try:
            return self._memory_service.commitments_block(user_id, query)
        except Exception:  # noqa: BLE001
            return None

    def clear_conversation_history(self, user_id: str, thread_id: str | None = None) -> None:
        """Limpia el historial de conversación para un usuario.
        
        Se usa al completar el onboarding para evitar que el contexto
        del onboarding contamine las conversaciones normales.
        """
        try:
            # Eliminar todos los mensajes del usuario en el thread especificado
            # o en todos los threads si no se especifica
            self._memory.clear_history(user_id, thread_id=thread_id)
        except Exception as exc:  # noqa: BLE001
            print(f"Warning: Failed to clear conversation history: {exc}")
