"""Ejecutor del motor de agente.

Ciclo controlado: COMPRENDER → PLANIFICAR → EJECUTAR → VERIFICAR → RESPONDER.

Límites configurables (sin tocar código):
- JARVIS_AGENT_MAX_STEPS (def. 5)
- JARVIS_AGENT_MAX_RETRIES (def. 2)
- JARVIS_AGENT_TASK_TIMEOUT_S (def. 120)
- JARVIS_AGENT_MAX_LLM_CALLS (def. 8)

Reglas de seguridad:
- Solo herramientas registradas; riesgo HIGH exige confirmación; CRITICAL bloqueado.
- Dependencias: un paso BLOCKED si depende de un paso fallido.
- Cancelación cooperativa entre pasos.
- Verificación: si la herramienta declara verify, se ejecuta tras el paso.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any, Callable

from backend.agent.models import Step, StepState, Task, TaskState, new_task_id
from backend.agent.planner import plan_objective
from backend.brain.context import DEFAULT_SYSTEM_PROMPT
from backend.brain.tools import ToolRegistry


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


class AgentLimits:
    def __init__(self) -> None:
        self.max_steps = _env_int("JARVIS_AGENT_MAX_STEPS", 5)
        self.max_retries = _env_int("JARVIS_AGENT_MAX_RETRIES", 2)
        self.task_timeout_s = _env_int("JARVIS_AGENT_TASK_TIMEOUT_S", 120)
        self.max_llm_calls = _env_int("JARVIS_AGENT_MAX_LLM_CALLS", 8)
        self.auth_timeout_s = _env_int("JARVIS_AGENT_AUTH_TIMEOUT_S", 120)


class AgentManager:
    # Nivel de permiso mínimo por riesgo de herramienta
    RISK_PERMISSION = {"low": "restricted", "medium": "standard", "high": "admin"}

    def __init__(
        self,
        registry: ToolRegistry,
        generate_fn: Callable,
        limits: AgentLimits | None = None,
        *,
        context_fn: Callable | None = None,       # async (user_id) -> str
        permission_fn: Callable | None = None,    # (user_id, risk) -> bool
        event_fn: Callable | None = None,         # (event: dict) -> None
        store_fn: Callable | None = None,         # (task: Task) -> None  (persistencia)
        load_fn: Callable | None = None,          # () -> list[dict]       (recuperación)
    ) -> None:
        self._tools = registry
        self._generate = generate_fn  # async (messages, system, max_tokens) -> str
        self._context_fn = context_fn
        self._permission_fn = permission_fn
        self._event_fn = event_fn
        self._store_fn = store_fn
        self._load_fn = load_fn
        self.limits = limits or AgentLimits()
        self.tasks: dict[str, Task] = {}
        self._running: dict[str, asyncio.Task] = {}
        self.denied_log: list[dict[str, Any]] = []
        self.auth_log: list[dict[str, Any]] = []
        # Autorizaciones pendientes: auth_id -> {task_id, step_id, event, expires, decision}
        self._auths: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Eventos SSE
    # ------------------------------------------------------------------

    def _emit(self, task: Task, kind: str, **data: Any) -> None:
        event = {
            "type": kind,
            "task_id": task.id,
            "user_id": task.user_id,
            "ts": time.time(),
            **data,
        }
        task.events.append(event)  # type: ignore[attr-defined]
        if self._event_fn:
            try:
                self._event_fn(event)
            except Exception:  # noqa: BLE001
                pass

    def events_since(self, task_id: str, index: int = 0) -> list[dict[str, Any]]:
        task = self.tasks.get(task_id)
        if task is None:
            return []
        return list(task.events)[index:]  # type: ignore[attr-defined]

    async def run_and_wait(self, user_id: str, objective: str, *, confirm_high: bool = False, timeout: float | None = None) -> Task:
        """Ejecuta una tarea y espera su finalización (para integración con chat)."""
        task = self.run(user_id, objective, confirm_high=confirm_high)
        coro = self._running[task.id]
        try:
            await asyncio.wait_for(asyncio.shield(coro), timeout=timeout or self.limits.task_timeout_s + 10)
        except asyncio.TimeoutError:
            self.cancel(task.id)
        return task

    # ------------------------------------------------------------------
    # API
    # ------------------------------------------------------------------

    def run(self, user_id: str, objective: str, *, confirm_high: bool = False) -> Task:
        """Lanza una tarea en segundo plano y devuelve el Task inicial.

        Deduplicación: si ya hay una tarea en ejecución del mismo usuario
        con el mismo objetivo, devuelve la existente.
        """
        objective = objective.strip()
        for t in self.tasks.values():
            if (
                t.user_id == user_id
                and t.objective == objective
                and t.state in (TaskState.PLANNING, TaskState.RUNNING, TaskState.VERIFYING)
            ):
                return t
        task = Task(id=new_task_id(), user_id=user_id, objective=objective)
        task.events = []  # type: ignore[attr-defined]
        self.tasks[task.id] = task
        self._emit(task, "task_created", objective=objective)
        self._running[task.id] = asyncio.create_task(
            self._execute(task, confirm_high=confirm_high)
        )
        return task

    # ------------------------------------------------------------------
    # Autorizaciones interactivas (riesgo HIGH)
    # ------------------------------------------------------------------

    def _request_auth(self, task: Task, step: Step) -> str:
        """Crea una solicitud de autorización para un paso HIGH."""
        import uuid
        auth_id = uuid.uuid4().hex[:12]
        ev = asyncio.Event()
        self._auths[auth_id] = {
            "task_id": task.id,
            "user_id": task.user_id,
            "step_id": step.id,
            "tool": step.tool,
            "description": step.description,
            "event": ev,
            "expires": time.time() + self.limits.auth_timeout_s,
            "decision": None,
        }
        self._emit(task, "authorization_requested", auth_id=auth_id, step_id=step.id, tool=step.tool)
        return auth_id

    async def _wait_auth(self, auth_id: str) -> str:
        """Espera la decisión. Devuelve 'approved' | 'rejected' | 'expired'."""
        auth = self._auths.get(auth_id)
        if auth is None:
            return "expired"
        remaining = auth["expires"] - time.time()
        if remaining <= 0:
            self._auths.pop(auth_id, None)
            return "expired"
        try:
            await asyncio.wait_for(auth["event"].wait(), timeout=remaining)
        except asyncio.TimeoutError:
            self._auths.pop(auth_id, None)
            return "expired"
        decision = auth.get("decision") or "rejected"
        self._auths.pop(auth_id, None)  # un solo uso
        return decision

    def approve_auth(self, auth_id: str, *, user_id: str | None = None) -> bool:
        auth = self._auths.get(auth_id)
        if auth is None or time.time() > auth["expires"]:
            return False
        if user_id is not None and auth.get("user_id") != user_id:
            return False
        auth["decision"] = "approved"
        auth["event"].set()
        self.auth_log.append({"auth_id": auth_id, "decision": "approved", "ts": time.time()})
        task = self.tasks.get(auth["task_id"])
        if task is not None:
            self._emit(task, "authorization_approved", auth_id=auth_id, step_id=auth["step_id"])
        return True

    def reject_auth(self, auth_id: str, *, user_id: str | None = None) -> bool:
        auth = self._auths.get(auth_id)
        if auth is None or time.time() > auth["expires"]:
            return False
        if user_id is not None and auth.get("user_id") != user_id:
            return False
        auth["decision"] = "rejected"
        auth["event"].set()
        self.auth_log.append({"auth_id": auth_id, "decision": "rejected", "ts": time.time()})
        task = self.tasks.get(auth["task_id"])
        if task is not None:
            self._emit(task, "authorization_rejected", auth_id=auth_id, step_id=auth["step_id"])
        return True

    def pending_auths(self, user_id: str | None = None) -> list[dict[str, Any]]:
        out = []
        for aid, a in self._auths.items():
            if time.time() > a["expires"]:
                continue
            if user_id is not None and a.get("user_id") != user_id:
                continue
            out.append({
                "auth_id": aid, "task_id": a["task_id"], "step_id": a["step_id"],
                "tool": a["tool"], "description": a["description"],
                "expires_in": max(0, int(a["expires"] - time.time())),
            })
        return out

    # ------------------------------------------------------------------
    # Persistencia / recuperación
    # ------------------------------------------------------------------

    def _persist(self, task: Task) -> None:
        if self._store_fn is None:
            return
        try:
            self._store_fn(task)
        except Exception:  # noqa: BLE001
            pass

    def restore(self) -> int:
        """Recarga tareas persistidas. Las que quedaron en ejecución se marcan fallidas."""
        if self._load_fn is None:
            return 0
        try:
            rows = self._load_fn() or []
        except Exception:  # noqa: BLE001
            return 0
        count = 0
        for row in rows:
            tid = row.get("id")
            if not tid or tid in self.tasks:
                continue
            try:
                state = TaskState(row.get("state", "failed"))
            except ValueError:
                state = TaskState.FAILED
            interrupted = state in (TaskState.PLANNING, TaskState.RUNNING, TaskState.VERIFYING)
            if interrupted:
                state = TaskState.FAILED  # interrumpida por reinicio
            steps = []
            for s in row.get("steps") or []:
                try:
                    steps.append(Step(
                        id=s.get("id", "s?"), description=s.get("description", ""),
                        tool=s.get("tool", ""), params=s.get("params") or {},
                        risk=s.get("risk", "low"),
                        state=StepState(s.get("state", "pending")),
                        result=s.get("result"), error=s.get("error"),
                    ))
                except Exception:  # noqa: BLE001
                    continue
            task = Task(
                id=tid, user_id=row.get("user_id", "default"),
                objective=row.get("objective", ""), state=state,
                steps=steps, summary=row.get("summary") or "",
                error=row.get("error"),
                created_at=row.get("created_at") or time.time(),
                finished_at=row.get("finished_at"),
                llm_calls=row.get("llm_calls") or 0,
            )
            task.events = []  # type: ignore[attr-defined]
            if interrupted:
                task.error = task.error or "interrumpida por reinicio de la aplicación"
            self.tasks[tid] = task
            if interrupted:
                self._persist(task)  # reflejar el estado real en SQLite
            count += 1
        return count

    def cancel(self, task_id: str) -> bool:
        task = self.tasks.get(task_id)
        if task is None or task.state in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
            return False
        task.cancel_requested = True
        return True

    def get(self, task_id: str) -> Task | None:
        return self.tasks.get(task_id)

    def list_tasks(self, limit: int = 20) -> list[Task]:
        return sorted(self.tasks.values(), key=lambda t: t.created_at, reverse=True)[:limit]

    # ------------------------------------------------------------------
    # Ciclo principal
    # ------------------------------------------------------------------

    async def _execute(self, task: Task, *, confirm_high: bool) -> None:
        deadline = time.time() + self.limits.task_timeout_s
        try:
            # 0. MEMORIA CONTEXTUAL: recuperar recuerdos aprobados + conversación
            context = ""
            if self._context_fn is not None:
                try:
                    context = await self._context_fn(task.user_id) or ""
                except Exception:  # noqa: BLE001
                    context = ""
            if context:
                self._emit(task, "context_loaded", chars=len(context))

            # The local actions have a dedicated explicit voice route. Do not
            # plan unrelated tools or fabricate success for a computer command.
            from backend.computer.actions import action_kind
            from backend.computer.voice_route import desktop_demo_intent
            if action_kind(task.objective) in ("recycle", "open", "search") and not desktop_demo_intent(task.objective):
                task.state = TaskState.FAILED
                task.error = "Acción disponible únicamente por la ruta local de voz; ninguna herramienta fue ejecutada aquí."
                task.summary = task.error
                task.finished_at = time.time()
                self._emit(task, "task_finished", state=task.state.value, summary=task.summary)
                self._persist(task)
                return
            # 1. COMPRENDER + PLANIFICAR
            task.state = TaskState.PLANNING
            self._emit(task, "planning", objective=task.objective)
            steps, llm_calls = await plan_objective(
                task.objective, self._tools, self._generate,
                max_llm_calls=self.limits.max_llm_calls, context=context,
            )
            task.llm_calls += llm_calls
            task.steps = steps[: self.limits.max_steps]
            self._emit(task, "plan_generated", steps=[s.to_dict() for s in task.steps])

            # Cancelación durante la planificación (llamada LLM en curso)
            if task.cancel_requested:
                self._finish_cancelled(task)
                return

            if not task.steps:
                # Sin herramientas: respuesta normal del cerebro
                task.state = TaskState.RUNNING
                reply = await self._chat_reply(task)
                # Cancelación durante la respuesta del modelo
                if task.cancel_requested:
                    self._finish_cancelled(task)
                    return
                task.summary = reply
                task.state = TaskState.COMPLETED
                task.finished_at = time.time()
                self._emit(task, "task_finished", state=task.state.value, summary=task.summary)
                self._persist(task)
                return

            # 2. EJECUTAR + VERIFICAR
            task.state = TaskState.RUNNING
            await self._run_steps(task, deadline, confirm_high=confirm_high)

            # Cancelación solicitada durante la ejecución
            if task.cancel_requested:
                task.state = TaskState.CANCELLED
                task.finished_at = time.time()
                self._emit(task, "task_cancelled")
                self._persist(task)
                return

            # 3. RESPONDER (verificación final de cancelación)
            if task.cancel_requested:
                self._finish_cancelled(task)
                return
            task.state = TaskState.VERIFYING
            task.summary = self._final_answer(task)
            failed = [s for s in task.steps if s.state == StepState.FAILED]
            blocked = [s for s in task.steps if s.state == StepState.BLOCKED]
            # Protección de estados terminales: nunca sobrescribir CANCELLED
            if task.cancel_requested:
                self._finish_cancelled(task)
                return
            # Un paso bloqueado (permiso denegado, autorización rechazada,
            # dependencia no completada) significa que la tarea NO logró su
            # objetivo: no puede reportarse como completada.
            task.state = (
                TaskState.COMPLETED if not failed and not blocked else TaskState.FAILED
            )
            if failed or blocked:
                detalle = (failed or blocked)[0].error or "error desconocido"
                task.error = f"{len(failed)} fallido(s), {len(blocked)} bloqueado(s): {detalle}"[:300]
            task.finished_at = time.time()
            self._emit(task, "task_finished", state=task.state.value, summary=task.summary)
            self._persist(task)
        except asyncio.CancelledError:
            self._finish_cancelled(task)
        except Exception as exc:  # noqa: BLE001
            if task.cancel_requested:
                self._finish_cancelled(task)
                return
            task.state = TaskState.FAILED
            task.error = str(exc)[:300]
            task.finished_at = time.time()
            self._emit(task, "task_error", error=task.error)
            self._persist(task)
        finally:
            self._running.pop(task.id, None)

    def _finish_cancelled(self, task: Task) -> None:
        """Transición terminal única a CANCELLED (idempotente)."""
        if task.state == TaskState.CANCELLED:
            return
        task.state = TaskState.CANCELLED
        task.finished_at = time.time()
        self._emit(task, "task_cancelled")
        self._persist(task)

    async def _chat_reply(self, task: Task) -> str:
        """Respuesta normal cuando no se necesitan herramientas.

        Incluye el contexto de memoria/historial del usuario (si está
        disponible) para mantener continuidad con la conversación.
        """
        task.llm_calls += 1
        if task.llm_calls > self.limits.max_llm_calls:
            return "Límite de llamadas al modelo alcanzado."
        # Mismo prompt de identidad/memoria que el chat normal (contexto
        # central único): evita contradicciones entre ambos canales.
        system = DEFAULT_SYSTEM_PROMPT
        if self._context_fn is not None:
            try:
                context = await self._context_fn(task.user_id) or ""
                if context:
                    system += (
                        "\n\nContexto del usuario (memoria aprobada y "
                        "conversación reciente; úsalo solo si es pertinente, "
                        "nunca inventes datos):\n" + context[:1500]
                    )
            except Exception:  # noqa: BLE001
                pass
        text = await self._generate(
            [{"role": "user", "content": task.objective}],
            system=system,
            max_tokens=400,
        )
        return text.strip()

    async def _run_steps(self, task: Task, deadline: float, *, confirm_high: bool) -> None:
        completed_ids: set[str] = set()
        for step in task.steps:
            if task.cancel_requested:
                step.state = StepState.CANCELLED
                continue
            if time.time() > deadline:
                step.state = StepState.BLOCKED
                step.error = "tiempo máximo de tarea agotado"
                continue
            # Dependencias: si depende de un paso fallido, bloquear
            if any(dep not in completed_ids for dep in step.depends_on):
                step.state = StepState.BLOCKED
                step.error = "dependencia no completada"
                continue
            # Riesgo
            tool = self._tools.get(step.tool)
            if tool is None:
                step.state = StepState.FAILED
                step.error = "herramienta no registrada"
                continue
            if tool.risk == "critical":
                step.state = StepState.BLOCKED
                step.error = "riesgo crítico: bloqueado"
                continue
            # Permisos por perfil (backend, nunca desde el LLM/UI)
            if self._permission_fn is not None:
                try:
                    allowed = self._permission_fn(task.user_id, tool.risk)
                except Exception:  # noqa: BLE001
                    allowed = False
                if not allowed:
                    step.state = StepState.BLOCKED
                    step.error = f"permiso denegado para riesgo {tool.risk}"
                    self.denied_log.append({
                        "ts": time.time(), "task_id": task.id, "user_id": task.user_id,
                        "tool": step.tool, "risk": tool.risk,
                    })
                    self._emit(task, "permission_denied", step_id=step.id, tool=step.tool, risk=tool.risk)
                    continue

            if tool.risk == "high" and not confirm_high:
                # Autorización interactiva: detener, pedir aprobación, esperar
                auth_id = self._request_auth(task, step)
                decision = await self._wait_auth(auth_id)
                if decision != "approved":
                    step.state = StepState.BLOCKED
                    step.error = f"autorización {decision} para riesgo alto"
                    self._emit(task, "step_blocked", step_id=step.id, tool=step.tool, reason=step.error)
                    continue
                # Autorización aprobada: un solo uso, solo para este paso
                self._emit(task, "authorization_consumed", auth_id=auth_id, step_id=step.id)
                step_confirm = True
            else:
                step_confirm = confirm_high

            # Ejecutar con reintentos
            step.state = StepState.RUNNING
            self._emit(task, "step_started", step_id=step.id, tool=step.tool, description=step.description)
            # recall_memory/commitments_list necesitan el user_id de la
            # tarea (aislamiento de perfil)
            exec_params = dict(step.params)
            if step.tool in ("recall_memory", "commitments_list"):
                exec_params["user_id"] = task.user_id
            if step.tool == "computer_desktop_demo":
                exec_params["cancel_check"] = lambda: task.cancel_requested or time.time() > deadline
            last_error: str | None = None
            # Side-effecting laboratory action is single-shot; never retry a click.
            attempts = 1 if step.tool == "computer_desktop_demo" else self.limits.max_retries + 1
            for attempt in range(1, attempts + 1):
                step.attempts = attempt
                try:
                    # En hilo: una herramienta lenta/bloqueante no debe
                    # congelar el event loop (la cancelación debe poder
                    # procesarse mientras tanto).
                    result = await asyncio.to_thread(
                        self._tools.execute, step.tool, confirm=step_confirm, **exec_params
                    )
                    step.result = result
                    if result.get("ok"):
                        # Verificación opcional
                        verify = getattr(tool, "verify", None)
                        if verify is not None:
                            try:
                                v = verify(result)
                                step.result["verified"] = bool(v)
                            except Exception:  # noqa: BLE001
                                step.result["verified"] = None
                        step.state = StepState.COMPLETED
                        completed_ids.add(step.id)
                        last_error = None
                        self._emit(task, "step_completed", step_id=step.id, tool=step.tool, result=step.result)
                        break
                    last_error = result.get("error", "fallo desconocido")
                    self._emit(task, "step_retry", step_id=step.id, attempt=attempt, error=last_error)
                except Exception as exc:  # noqa: BLE001
                    last_error = str(exc)
                if task.cancel_requested:
                    step.state = StepState.CANCELLED
                    break
                await asyncio.sleep(0.2)
            if step.state == StepState.RUNNING:
                step.state = StepState.FAILED
                step.error = last_error or "fallo tras reintentos"
                self._emit(task, "step_failed", step_id=step.id, tool=step.tool, error=step.error)

    def _final_answer(self, task: Task) -> str:
        """Respuesta final: determinista cuando una herramienta devuelve un valor concreto.

        Regla: si recall_memory devolvió un valor, la respuesta ES ese valor
        (nunca se contradice ni se omite). Para el resto, resumen de pasos.
        """
        for s in task.steps:
            if s.tool == "computer_desktop_demo" and s.state == StepState.COMPLETED:
                if (s.result or {}).get("verified") is True:
                    return "Señor, he pulsado el botón de la ventana de prueba mediante accesibilidad y he verificado el resultado. No he manipulado sus otras aplicaciones."
        for s in task.steps:
            if s.tool == "system_status" and s.state == StepState.COMPLETED:
                res = s.result or {}
                if res.get("ok"):
                    voice = res.get("voice", {})
                    brain = res.get("brain", {})
                    partes = []
                    if "state" in voice:
                        stt_det = []
                        if voice.get("stt_engine_installed") is not None:
                            stt_det.append("motor " + ("instalado" if voice.get("stt_engine_installed") else "NO instalado"))
                        if voice.get("stt_model_downloaded") is not None:
                            stt_det.append("modelo " + ("descargado" if voice.get("stt_model_downloaded") else "NO descargado"))
                        if voice.get("stt_loaded") is not None:
                            stt_det.append("cargado " + ("sí" if voice.get("stt_loaded") else "no"))
                        stt_txt = f" ({', '.join(stt_det)})" if stt_det else ""
                        partes.append(
                            f"Voz: {voice.get('state')} (escucha {'activa' if voice.get('state') == 'listening' else 'inactiva'}, "
                            f"STT {'listo' if voice.get('stt_ready') else 'no listo'}{stt_txt}, "
                            f"TTS {'listo' if voice.get('tts_ready') else 'no listo'})"
                        )
                    if "active_provider" in brain:
                        ollama = brain.get("ollama") or {}
                        ollama_txt = f", Ollama {'conectado' if ollama.get('reachable') else 'sin conexión'}" if ollama else ""
                        partes.append(f"Cerebro: {brain.get('active_provider')}{ollama_txt}")
                    if partes:
                        return " · ".join(partes)
        for s in task.steps:
            if s.tool == "recall_memory" and s.state == StepState.COMPLETED:
                res = s.result or {}
                if res.get("ok") and res.get("value") is not None:
                    key = res.get("key") or (s.params or {}).get("key", "")
                    return f"El valor almacenado en «{key}» es: {res['value']}"
                if res.get("ok") is False:
                    return f"No encontré el recuerdo «{(s.params or {}).get('key', '')}» ({res.get('error', 'no disponible')})."
        return self._summarize(task)

    def _summarize(self, task: Task) -> str:
        """Resumen breve para el usuario (sin razonamiento interno)."""
        parts = []
        for s in task.steps:
            icon = {"completed": "✓", "failed": "✗", "blocked": "⊘", "cancelled": "■"}.get(s.state.value, "·")
            detail = ""
            if s.result and s.result.get("ok"):
                # Resumen corto del resultado
                res = s.result
                for key in ("time", "date", "voice_state", "value"):
                    if key in res:
                        detail = f" → {res[key]}"
                        break
            parts.append(f"{icon} {s.description}{detail}")
        if not parts:
            return task.summary or "Tarea completada."
        return "\n".join(parts)
