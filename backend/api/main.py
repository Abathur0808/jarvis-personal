"""Aplicación FastAPI de JARVIS Personal.

Expone:
- GET  /health
- POST /chat                 {user_id, message, thread_id?}
- GET  /memory/{user_id}     recuerdos kv del usuario (?shared=true hogar)
- POST /memory/{user_id}/remember  {key, value, shared?}
- DELETE /memory/{user_id}/remember/{key}
- GET  /memory/{user_id}/search
- GET  /memory/{user_id}/items      recuerdos estructurados (?status=&scope=)
- POST /memory/{user_id}/memories/{id}/approve|reject
- PATCH /memory/{user_id}/memories/{id}   {value?, key?}
- DELETE /memory/{user_id}/memories/{id}
- GET/POST /users            perfiles familiares
- GET  /users/{user_id}

Estado compartido en app.state: settings, db, memory, memory_service,
profiles, brain, conversations.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.agent.executor import AgentManager
from backend.brain.manager import BrainManager
from backend.brain.providers.gemini import GeminiProvider
from backend.brain.tools import ToolRegistry
from backend.core.config import BrainConfig, Settings, load_settings
from backend.memory.conversation import ConversationManager
from backend.memory.database import Database
from backend.memory.repository import MemoryRepository
from backend.memory.service import MemoryService
from backend.users.profiles import ProfileStore

# Modelos Pydantic a nivel de módulo para que FastAPI pueda resolverlos correctamente
class BrainConfigRequest(BaseModel):
    provider: str | None = None
    model: str | None = None
    reason: str | None = None
    fallback_providers: list[str] | None = None

# Voz (Fase 3) — imports tolerantes: la API funciona aunque falte hardware
try:
    from backend.voice.audio import AudioManager
    from backend.voice.manager import VoiceConfig, VoiceManager
    from backend.voice.stt.whisper import FasterWhisperSTT
    from backend.voice.tts.edge import EdgeTTS
    from backend.voice.tts.fallback import FallbackTTS
    from backend.voice.tts.fish import FishAudioTTS
    from backend.voice.tts.fish_ws import FishAudioWebSocketTTS
    from backend.voice.tts.local import PiperTTS
    _VOICE_AVAILABLE = True
except Exception:  # noqa: BLE001
    _VOICE_AVAILABLE = False


class ChatRequest(BaseModel):
    user_id: str = "default"
    message: str = Field(min_length=1, max_length=8000)
    thread_id: str | None = None
    mode: str = "auto"  # auto | chat | agent


class ChatResponse(BaseModel):
    reply: str
    provider: str
    user_id: str
    task_id: str | None = None


class RememberRequest(BaseModel):
    key: str = Field(min_length=1, max_length=200)
    value: Any
    shared: bool = False


class UserCreateRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=120)
    is_minor: bool = False
    permissions: str = "standard"


class MemoryCorrectRequest(BaseModel):
    value: str | None = Field(default=None, max_length=2000)
    key: str | None = Field(default=None, max_length=200)


class VoiceConfigRequest(BaseModel):
    wake_mode: str | None = None
    wake_word: str | None = None
    user_id: str | None = None
    conversation_mode: bool | None = None
    stt_model: str | None = None
    stt_device: str | None = None
    input_gain: float | None = None
    greeting_enabled: bool | None = None
    tts_enabled: bool | None = None
    tts_rate: str | None = None
    tts_provider: str | None = None
    private_mode: bool | None = None
    vad_start: float | None = None
    vad_end: float | None = None
    vad_silence_ms: int | None = None
    input_device: str | None = None    # stable_id | 'auto' | 'system'
    output_device: str | None = None
    mic_preference: str | None = None  # 'auto' | 'aver' | 'intel'
    output_follow_windows: bool | None = None
    listen_timeout_s: float | None = None
    echo_tail_ms: int | None = None
    barge_in_min_ms: int | None = None
    full_duplex_engine: bool | None = None
    aec3_delay_ms: float | None = None


class VoiceSpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class ToolRunRequest(BaseModel):
    confirm: bool = False
    params: dict[str, Any] = Field(default_factory=dict)


class AgentRunRequest(BaseModel):
    user_id: str = "default"
    objective: str = Field(min_length=3, max_length=1000)
    confirm_high: bool = False


class AuthDecisionRequest(BaseModel):
    user_id: str = "default"


class TaskMemoryRequest(BaseModel):
    user_id: str = "default"
    key: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=2000)
    scope: str = "private"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()

    def _resolve_user_name(user_id: str) -> str | None:
        """Nombre dinámico del usuario: perfil o recuerdo aprobado 'name'."""
        try:
            profile = app.state.profiles.get(user_id)
            if profile is not None and profile.display_name and profile.display_name != user_id:
                return profile.display_name
        except Exception:  # noqa: BLE001
            pass
        # El onboarding conserva el nombre junto al user_id que luego
        # adopta VoiceManager. Consultarlo aquí evita que el cerebro olvide
        # la identidad recién registrada antes de que exista un recuerdo KV.
        try:
            onboarding = getattr(app.state, "onboarding_manager", None)
            onboarding_state = getattr(onboarding, "state", None)
            if (
                onboarding_state is not None
                and getattr(onboarding_state, "user_id", None) == user_id
                and getattr(onboarding_state, "user_name", None)
            ):
                return str(onboarding_state.user_name)
        except Exception:  # noqa: BLE001
            pass
        try:
            for it in app.state.memory_service.list_memories(
                user_id, status="approved", include_shared=False
            ):
                if it.key == "name" and it.value:
                    return str(it.value)
        except Exception:  # noqa: BLE001
            pass
        return None

    def _can_access_shared_memory(user_id: str) -> bool:
        """Solo perfiles adultos admin pueden leer o gestionar memoria del hogar."""
        try:
            profile = app.state.profiles.get(user_id)
            return bool(
                profile is not None
                and not profile.is_minor
                and profile.permissions == "admin"
            )
        except Exception:  # noqa: BLE001 - fallo cerrado ante permisos desconocidos
            return False

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = Database(settings.data_dir / "jarvis.db")
        app.state.settings = settings
        app.state.db = db
        app.state.memory = MemoryRepository(db)
        app.state.memory_service = MemoryService(db)
        app.state.profiles = ProfileStore(db)
        app.state.brain = BrainManager(settings.brain)
        app.state.conversations = {}

        def _recall_for_profile(user_id: str, key: str):
            profile = app.state.profiles.get(user_id)
            allow_shared = bool(
                profile and not profile.is_minor
                and profile.permissions == "admin"
            )
            return app.state.memory_service.recall_key(
                user_id, key, allow_shared=allow_shared
            )

        # Registro de herramientas (Fase: evolución de la inteligencia)
        app.state.tools = ToolRegistry()
        def _brain_status() -> dict[str, Any]:
            """Estado del cerebro: proveedor activo, cadena y sondeo de Ollama."""
            brain = app.state.brain
            cfg = app.state.settings.brain
            out: dict[str, Any] = {
                "active_provider": brain.active_provider_name,
                "providers": brain.provider_names,
                "private_mode": brain.private_mode,
            }
            gemini = GeminiProvider(model=cfg.gemini_model)
            out["gemini"] = {
                "model": cfg.gemini_model,
                "sdk_installed": gemini.sdk_installed,
                "sdk_error": gemini.sdk_error,
                "api_key_configured": gemini.api_key_configured,
                "ready_for_request": gemini.ready,
                "connection_tested": False,
            }
            if cfg.provider == "ollama" or "ollama" in brain.provider_names:
                import httpx as _httpx
                try:
                    r = _httpx.get(f"{cfg.ollama_url}/api/tags", timeout=1.5)
                    out["ollama"] = {
                        "url": cfg.ollama_url,
                        "model": cfg.ollama_model,
                        "reachable": r.status_code == 200,
                    }
                except Exception:  # noqa: BLE001
                    out["ollama"] = {
                        "url": cfg.ollama_url,
                        "model": cfg.ollama_model,
                        "reachable": False,
                    }
            return out

        app.state.tools.bind(
            voice_status=lambda: (
                app.state.voice.status() if app.state.voice else {}
            ),
            memory_recall=lambda key, user_id=None: _recall_for_profile(
                user_id or (app.state.voice.config.user_id if app.state.voice else "default"),
                key,
            ),
            brain_status=_brain_status,
            commitments_list=lambda user_id=None, status="pending": (
                app.state.memory_service.list_commitments(
                    user_id or (app.state.voice.config.user_id if app.state.voice else "default"),
                    status=status,
                )
            ),
        )

        # Motor de agente (Fase 7 + 7.1)
        import asyncio as _asyncio

        # Fan-out por usuario: cada suscriptor SSE recibe solo sus eventos.
        # user_id -> lista de colas (un cliente por conexión).
        app.state.agent_events: dict[str, list[_asyncio.Queue]] = {}

        async def _agent_generate(messages, system="", max_tokens=1024):
            text, _provider = await app.state.brain.generate(
                messages, system=system, max_tokens=max_tokens
            )
            return text

        async def _agent_context(user_id: str, query: str = "") -> str:
            """Contexto del agente: identidad + recuerdos aprobados pertinentes.

            No vuelca la memoria completa ni el historial global en cada tarea.
            La memoria compartida requiere permiso explícito del perfil activo.
            """
            parts: list[str] = []
            user_name = _resolve_user_name(user_id)
            if user_name:
                parts.append(
                    f"Identidad: el usuario es {user_name}. Tú eres Yarbis, "
                    "su asistente. Su nombre se escribe y pronuncia Yarbis, "
                    "nunca Jarvis con jota. Nunca atribuyas el nombre del usuario "
                    "al asistente."
                )
            try:
                profile = app.state.profiles.get(user_id)
                allow_shared = bool(
                    profile and not profile.is_minor
                    and profile.permissions == "admin"
                )
                if query:
                    records = app.state.memory_service.retrieve_context_records(
                        user_id, query, limit=5, allow_shared=allow_shared
                    )
                    for item in records:
                        parts.append(
                            f"- [RECUERDO APROBADO | {item.get('category') or 'sin_clasificar'}"
                            f" | {item.get('kind') or 'fact'}"
                            f" | {item.get('epistemic') or 'desconocida'}"
                            f" | {item.get('scope') or 'private'}] "
                            f"{item['key']}: {str(item['value'])[:160]}"
                        )
            except Exception:  # noqa: BLE001 - el agente puede operar sin memoria
                pass
            return "\n".join(parts)

        _LEVELS = {"restricted": 0, "standard": 1, "admin": 2}

        def _agent_permission(user_id: str, risk: str) -> bool:
            """Permisos por perfil, verificados en backend (nunca desde el LLM)."""
            profile = app.state.profiles.get(user_id)
            if profile is None:
                return risk == "low"
            level = "restricted" if profile.is_minor else profile.permissions
            required = AgentManager.RISK_PERMISSION.get(risk, "admin")
            return _LEVELS.get(level, 0) >= _LEVELS.get(required, 2)

        def _agent_event(event: dict) -> None:
            try:
                uid = event.get("user_id") or "default"
                for queue in app.state.agent_events.get(uid, []):
                    queue.put_nowait(event)
            except Exception:  # noqa: BLE001
                pass
            # Persistir el resultado final de la tarea en el historial
            # conversacional (una sola vez: el evento se emite una vez).
            if event.get("type") in ("task_finished", "task_cancelled", "task_error"):
                try:
                    task = app.state.agent.get(event.get("task_id", ""))
                    if task is not None:
                        text = task.summary or task.error or "Tarea finalizada."
                        app.state.memory.add_message(
                            task.user_id, "assistant", text, provider="agent"
                        )
                except Exception:  # noqa: BLE001
                    pass

        # Persistencia de tareas (Fase 7.2)
        def _agent_store(task) -> None:
            app.state.db.execute(
                """INSERT INTO agent_tasks
                   (id, user_id, objective, state, summary, error, steps_json, llm_calls, created_at, finished_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     state=excluded.state, summary=excluded.summary, error=excluded.error,
                     steps_json=excluded.steps_json, llm_calls=excluded.llm_calls,
                     finished_at=excluded.finished_at""",
                (
                    task.id, task.user_id, task.objective, task.state.value,
                    task.summary, task.error,
                    json.dumps([s.to_dict() for s in task.steps], ensure_ascii=False),
                    task.llm_calls, task.created_at, task.finished_at,
                ),
            )

        def _agent_load() -> list[dict]:
            rows = app.state.db.query(
                "SELECT * FROM agent_tasks ORDER BY created_at DESC LIMIT 200"
            )
            out = []
            for r in rows:
                try:
                    steps = json.loads(r["steps_json"] or "[]")
                except Exception:  # noqa: BLE001
                    steps = []
                out.append({
                    "id": r["id"], "user_id": r["user_id"], "objective": r["objective"],
                    "state": r["state"], "summary": r["summary"], "error": r["error"],
                    "steps": steps, "llm_calls": r["llm_calls"],
                    "created_at": r["created_at"], "finished_at": r["finished_at"],
                })
            return out

        app.state.agent = AgentManager(
            app.state.tools,
            _agent_generate,
            context_fn=_agent_context,
            permission_fn=_agent_permission,
            event_fn=_agent_event,
            store_fn=_agent_store,
            load_fn=_agent_load,
        )
        app.state.agent.restore()

        # Sistema de voz (opcional: requiere sounddevice + micrófono)
        app.state.voice = None
        if _VOICE_AVAILABLE:
            try:
                voices_dir = settings.data_dir / "voices"
                tts_voice = os.environ.get(
                    "JARVIS_TTS_VOICE", "es_ES-davefx-medium"
                )
                voice_cfg = VoiceConfig(
                    wake_mode=os.environ.get("JARVIS_WAKE_MODE", "whisper"),
                    wake_word=os.environ.get("JARVIS_WAKE_WORD", "jarvis"),
                    user_id=os.environ.get("JARVIS_VOICE_USER", "default"),
                    stt_model=os.environ.get("JARVIS_STT_MODEL", "small"),
                    stt_device=os.environ.get("JARVIS_STT_DEVICE", "auto"),
                    tts_voice=tts_voice,
                )
                stt = FasterWhisperSTT(
                    model_size=voice_cfg.stt_model,
                    device=voice_cfg.stt_device,
                    download_root=settings.data_dir / "models",
                )
                # Proveedores TTS seleccionables:
                #   fish  -> Fish Audio (voz oficial JARVIS) -> Edge -> Piper
                #   edge  -> Edge TTS (neural online) -> Piper
                #   piper -> Piper local
                # Fish requiere FISH_API_KEY; sin ella, FishAudioTTS no está
                # listo y la cadena cae a Edge/Piper automáticamente.
                tts_provider = os.environ.get("JARVIS_TTS_PROVIDER", "fish")
                piper = PiperTTS(voices_dir / f"{tts_voice}.onnx")
                edge_voice = os.environ.get(
                    "JARVIS_TTS_EDGE_VOICE", "es-CL-LorenzoNeural"
                )
                edge = EdgeTTS(voice=edge_voice)
                fish = FishAudioTTS()
                # E2: sesión WebSocket por turno (misma voz/modelo que HTTP).
                fish_ws = FishAudioWebSocketTTS(
                    reference_id=fish.reference_id, model=fish.model
                )
                edge_chain = FallbackTTS(edge, piper)
                fish_chain = FallbackTTS(fish, edge_chain)
                if tts_provider == "fish":
                    tts = fish_chain
                    voice_cfg.tts_voice = fish.reference_id
                elif tts_provider == "edge":
                    tts = edge_chain
                    voice_cfg.tts_voice = edge_voice
                else:
                    tts = piper
                audio = AudioManager(sample_rate=voice_cfg.sample_rate)

                async def _voice_chat(user_id: str, text: str, thread_id: str | None = None):
                    profile = app.state.profiles.ensure(user_id)
                    conv = _conversation(user_id)
                    # Generar thread_id único si no se proporciona
                    if thread_id is None:
                        import uuid
                        thread_id = f"voice_{uuid.uuid4().hex[:8]}"
                    return await conv.chat(
                        user_id,
                        text,
                        thread_id=thread_id,
                        is_minor=profile.is_minor,
                        allow_shared_memory=(profile.permissions == "admin"),
                        user_name=_resolve_user_name(user_id),
                    )

                def _voice_chat_stream(user_id: str, text: str, thread_id: str | None = None):
                    """E1: async generator de eventos del turno (streaming)."""
                    profile = app.state.profiles.ensure(user_id)
                    conv = _conversation(user_id)
                    # Generar thread_id único si no se proporciona
                    # Esto aísla cada sesión de voz para evitar contaminación
                    if thread_id is None:
                        import uuid
                        thread_id = f"voice_{uuid.uuid4().hex[:8]}"
                    return conv.chat_stream(
                        user_id,
                        text,
                        thread_id=thread_id,
                        is_minor=profile.is_minor,
                        allow_shared_memory=(profile.permissions == "admin"),
                        user_name=_resolve_user_name(user_id),
                    )

                voice_cfg.tts_provider = tts_provider
                app.state.voice = VoiceManager(
                    audio=audio,
                    stt=stt,
                    tts=tts,
                    chat_fn=_voice_chat,
                    config=voice_cfg,
                    voices_dir=voices_dir,
                    tts_alt=piper if tts_provider != "piper" else None,
                    tts_engines={
                        "fish": fish_chain,
                        # Fish estricto (sin fallback Edge/Piper): el
                        # proveedor fish es obligatorio (corrección 5F).
                        "fish_strict": fish,
                        "edge": edge_chain,
                        "piper": piper,
                    },
                    chat_stream_fn=_voice_chat_stream,
                    fish_ws=fish_ws,
                    config_path=settings.data_dir / "voice_config.json",
                )
                # Asignar el conversation_manager al voice manager para limpiar historial
                # Usar el primer conversation_manager disponible
                if hasattr(app.state, 'conversations') and app.state.conversations:
                    if "default" in app.state.conversations:
                        app.state.voice._conversation_manager = app.state.conversations["default"]
                    elif app.state.conversations:
                        app.state.voice._conversation_manager = next(iter(app.state.conversations.values()))
                app.state.voice.load_persisted_config()
                # Calentar Piper en segundo plano: si se usa como motor
                # principal o como fallback, la primera síntesis no paga
                # la carga del modelo ONNX.
                if piper.is_ready():
                    threading.Thread(
                        target=lambda: piper.load(),
                        name="jarvis-piper-warmup", daemon=True,
                    ).start()
                _resolve_audio_devices(app.state.voice, audio)
            except Exception:  # noqa: BLE001 - voz opcional
                app.state.voice = None
        yield
        db.close()

    def _resolve_audio_devices(voice, audio) -> list[str]:
        """Resuelve las preferencias de dispositivos a índices actuales.

        MARK 7.5: delega en ``VoiceManager._apply_devices`` que implementa
        la selección independiente de micrófono (AVerMedia/Intel/auto) y la
        salida que sigue el predeterminado de Windows. Devuelve avisos si un
        dispositivo manual guardado ya no existe.
        """
        warnings: list[str] = []
        cfg = voice.config
        # Detectar dispositivo manual desaparecido antes de aplicar.
        devices = AudioManager.list_devices()
        by_id = {d.stable_id: d for d in devices}
        for kind in ("input", "output"):
            mode = getattr(cfg, f"{kind}_device_mode", "auto")
            stable = getattr(cfg, f"{kind}_device_id", None)
            if mode == "manual" and stable and stable not in by_id:
                warnings.append(
                    f"{kind}: dispositivo guardado ya no existe "
                    f"({stable}); usando selección automática"
                )
        # Aplicar resolución completa (mic + salida) vía VoiceManager.
        try:
            voice._apply_devices()
        except Exception:  # noqa: BLE001 - fallback al comportamiento previo
            in_idx = AudioManager.default_input_device()
            out_idx = AudioManager.default_output_device()
            audio.set_devices(input_device=in_idx, output_device=out_idx)
            cfg.input_device = in_idx
            cfg.output_device = out_idx
        # Aplicar calibración AEC3 de la combinación activa.
        try:
            voice._apply_calibration_profile()
        except Exception:  # noqa: BLE001
            pass
        return warnings

    app = FastAPI(title="JARVIS Personal", version="0.2.0", lifespan=lifespan)

    # Anti-caché del frontend: el HTML siempre se revalida y los assets
    # versionados (?v=) se cachean solo 1 h. Evita que el navegador/shell
    # muestre un app.js antiguo tras actualizar el código.
    @app.middleware("http")
    async def _frontend_cache_control(request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path.endswith(".html") or path in ("/", ""):
            response.headers["Cache-Control"] = "no-cache"
        elif path.startswith(("/js/", "/css/")):
            response.headers["Cache-Control"] = "public, max-age=3600"
        return response

    def _conversation(user_id: str) -> ConversationManager:
        convs: dict[str, ConversationManager] = app.state.conversations
        if user_id not in convs:
            convs[user_id] = ConversationManager(
                app.state.memory,
                app.state.brain,
                history_limit=settings.history_limit,
                memory_service=app.state.memory_service,
            )
        return convs[user_id]

    def _profile_or_404(user_id: str):
        profile = app.state.profiles.get(user_id)
        if profile is None:
            raise HTTPException(status_code=404, detail="usuario no encontrado")
        return profile

    # ---------- Salud ----------
    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "version": "0.2.0",
            "provider": app.state.brain.active_provider_name,
        }

    @app.get("/chat/history")
    async def chat_history(user_id: str = "default", limit: int = 50) -> dict[str, Any]:
        """Historial persistente del CHAT (sin efectos secundarios ni TTS)."""
        profile = app.state.profiles.ensure(user_id)
        messages = app.state.memory.list_messages(user_id, limit=min(limit, 200))
        return {"user_id": user_id, "messages": messages}

    # ---------- Chat ----------
    # Clasificador de intención: decide chat normal vs motor de agente.
    _TASK_RE = re.compile(
        r"\b(revisa|revisar|revisión|estado del sistema|cómo está el sistema|"
        r"planifica|planificar|ejecuta|ejecutar|tarea|paso a paso|investiga|"
        r"analiza|comprueba|verifica el estado|diagnostica|informe|"
        r"qué herramientas|usa la herramienta|busca|buscar|memoria)\b",
        re.IGNORECASE,
    )
    _SENSITIVE_RE = re.compile(
        r"\b(borra|elimina|apaga|reinicia|formatea|borra|desinstala|cierra)\b",
        re.IGNORECASE,
    )

    # Continuidad contextual: referencias a tareas anteriores
    _CONTINUITY_RE = re.compile(
        r"\b(continúa|continuar|retoma|retomar|sigue con|qué quedó pendiente|"
        r"lo de ayer|el proyecto anterior|retoma el proyecto)\b",
        re.IGNORECASE,
    )

    def _resolve_continuity(user_id: str, message: str) -> str:
        """Si el mensaje pide continuidad, anexa el objetivo de la última tarea."""
        if not _CONTINUITY_RE.search(message):
            return message
        tasks = [t for t in app.state.agent.list_tasks(5) if t.user_id == user_id]
        if not tasks:
            return message + " (no hay tareas anteriores registradas)"
        last = tasks[0]
        return f"{message}\n[Contexto: última tarea del usuario: «{last.objective}» → {last.state.value}. Resumen: {last.summary[:300]}]"

    @app.post("/chat", response_model=ChatResponse)
    async def chat(req: ChatRequest) -> ChatResponse:
        profile = app.state.profiles.ensure(req.user_id)

        # Enrutamiento: modo manual o clasificador automático
        use_agent = req.mode == "agent" or (req.mode == "auto" and bool(_TASK_RE.search(req.message)))
        if use_agent:
            objective = _resolve_continuity(req.user_id, req.message)
            # Persistir el mensaje del usuario (el resultado se persiste
            # al finalizar la tarea, ver _agent_event).
            app.state.memory.add_message(
                req.user_id, "user", req.message, provider="agent"
            )
            task = app.state.agent.run(req.user_id, objective)
            # Asíncrono: no bloquear la conversación. El resultado llega por SSE.
            return ChatResponse(
                reply=f"He iniciado una tarea en segundo plano (ID: {task.id}). Te avisaré cuando termine.",
                provider="agent",
                user_id=req.user_id,
                task_id=task.id,
            )

        try:
            result = await _conversation(req.user_id).chat(
                req.user_id,
                req.message,
                thread_id=req.thread_id,
                is_minor=profile.is_minor,
                allow_shared_memory=(profile.permissions == "admin"),
                user_name=_resolve_user_name(req.user_id),
            )
        except Exception as exc:  # noqa: BLE001 - error honesto al cliente
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return ChatResponse(
            reply=result["reply"],
            provider=result["provider"],
            user_id=req.user_id,
        )

    # ---------- Memoria kv (preferencias/recuerdos simples) ----------
    @app.get("/memory/{user_id}")
    async def get_memories(user_id: str, shared: bool = False) -> dict[str, Any]:
        if shared and not _can_access_shared_memory(user_id):
            raise HTTPException(status_code=403, detail="permiso de memoria compartida requerido")
        return {
            "user_id": user_id,
            "shared": shared,
            "memories": app.state.memory.list_memories(user_id, shared=shared),
        }

    @app.post("/memory/{user_id}/remember")
    async def remember(user_id: str, req: RememberRequest) -> dict[str, Any]:
        profile = app.state.profiles.ensure(user_id)
        if req.shared and (
            profile.is_minor or not _can_access_shared_memory(user_id)
        ):
            raise HTTPException(
                status_code=403,
                detail="solo un perfil adulto administrador puede escribir memoria compartida",
            )
        try:
            app.state.memory.remember(
                user_id, req.key, req.value, shared=req.shared
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True, "user_id": user_id, "key": req.key}

    @app.delete("/memory/{user_id}/remember/{key}")
    async def forget(user_id: str, key: str, shared: bool = False) -> dict[str, Any]:
        if shared and not _can_access_shared_memory(user_id):
            raise HTTPException(status_code=403, detail="permiso de memoria compartida requerido")
        deleted = app.state.memory.forget(user_id, key, shared=shared)
        return {"ok": deleted, "user_id": user_id, "key": key}

    @app.get("/memory/{user_id}/search")
    async def search_memory(user_id: str, q: str) -> dict[str, Any]:
        return {
            "user_id": user_id,
            "query": q,
            "results": app.state.memory.search_messages(user_id, q),
        }

    # ---------- Compromisos del usuario (E5 Etapa 4B) ----------
    @app.get("/memory/{user_id}/commitments")
    async def list_commitments(
        user_id: str, status: str = "pending"
    ) -> dict[str, Any]:
        return {
            "user_id": user_id,
            "status": status,
            "commitments": app.state.memory_service.list_commitments(
                user_id, status=status
            ),
        }

    # ---------- Recuerdos estructurados (Fase 2) ----------
    @app.get("/memory/{user_id}/items")
    async def list_memory_items(
        user_id: str,
        status: str | None = None,
        scope: str | None = None,
    ) -> dict[str, Any]:
        allow_shared = _can_access_shared_memory(user_id)
        if scope == "shared" and not allow_shared:
            raise HTTPException(status_code=403, detail="permiso de memoria compartida requerido")
        items = app.state.memory_service.list_memories(
            user_id, status=status, scope=scope, include_shared=allow_shared
        )
        return {"user_id": user_id, "items": [i.to_dict() for i in items]}

    @app.post("/memory/{user_id}/memories/{memory_id}/approve")
    async def approve_memory(user_id: str, memory_id: int) -> dict[str, Any]:
        item = app.state.memory_service.approve(
            memory_id, user_id, allow_shared=_can_access_shared_memory(user_id)
        )
        if item is None:
            raise HTTPException(status_code=404, detail="recuerdo no encontrado o no modificable")
        return {"ok": True, "memory": item.to_dict()}

    @app.post("/memory/{user_id}/memories/{memory_id}/reject")
    async def reject_memory(user_id: str, memory_id: int) -> dict[str, Any]:
        item = app.state.memory_service.reject(
            memory_id, user_id, allow_shared=_can_access_shared_memory(user_id)
        )
        if item is None:
            raise HTTPException(status_code=404, detail="recuerdo no encontrado o no modificable")
        return {"ok": True, "memory": item.to_dict()}

    @app.patch("/memory/{user_id}/memories/{memory_id}")
    async def correct_memory(
        user_id: str, memory_id: int, req: MemoryCorrectRequest
    ) -> dict[str, Any]:
        try:
            item = app.state.memory_service.correct(
                memory_id, user_id, value=req.value, key=req.key,
                allow_shared=_can_access_shared_memory(user_id)
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if item is None:
            raise HTTPException(status_code=404, detail="recuerdo no encontrado")
        return {"ok": True, "memory": item.to_dict()}

    @app.delete("/memory/{user_id}/memories/{memory_id}")
    async def delete_memory(user_id: str, memory_id: int) -> dict[str, Any]:
        deleted = app.state.memory_service.delete(
            memory_id, user_id, allow_shared=_can_access_shared_memory(user_id)
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="recuerdo no encontrado")
        return {"ok": True, "memory_id": memory_id}

    # ---------- E6-M1: archivado, auditoría y propuesta de voz ----------
    @app.post("/memory/{user_id}/memories/{memory_id}/archive")
    async def archive_memory(user_id: str, memory_id: int) -> dict[str, Any]:
        item = app.state.memory_service.archive(
            memory_id, user_id, allow_shared=_can_access_shared_memory(user_id)
        )
        if item is None:
            raise HTTPException(status_code=404, detail="recuerdo no encontrado o no archivable")
        return {"ok": True, "memory": item.to_dict()}

    @app.post("/memory/{user_id}/memories/{memory_id}/unarchive")
    async def unarchive_memory(user_id: str, memory_id: int) -> dict[str, Any]:
        item = app.state.memory_service.unarchive(
            memory_id, user_id, allow_shared=_can_access_shared_memory(user_id)
        )
        if item is None:
            raise HTTPException(status_code=404, detail="recuerdo no encontrado o no archivado")
        return {"ok": True, "memory": item.to_dict()}

    @app.get("/memory/{user_id}/events")
    async def memory_events(
        user_id: str, memory_id: int | None = None, limit: int = 100
    ) -> dict[str, Any]:
        return {
            "user_id": user_id,
            "events": app.state.memory_service.list_events(
                user_id, memory_id=memory_id, limit=min(limit, 500),
                allow_shared=_can_access_shared_memory(user_id)
            ),
        }

    @app.get("/memory/{user_id}/pending_proposal")
    async def pending_proposal(user_id: str) -> dict[str, Any]:
        item = app.state.memory_service.pending_voice_proposal(user_id)
        return {
            "user_id": user_id,
            "proposal": item.to_dict() if item else None,
        }

    # ---------- Motor de agente (Fase 7) ----------
    @app.post("/agent/run")
    async def agent_run(req: AgentRunRequest) -> dict[str, Any]:
        task = app.state.agent.run(
            req.user_id, req.objective, confirm_high=req.confirm_high
        )
        return {"task_id": task.id, "state": task.state.value}

    @app.get("/agent/tasks")
    async def agent_tasks(limit: int = 20) -> dict[str, Any]:
        return {"tasks": [t.to_dict() for t in app.state.agent.list_tasks(limit)]}

    @app.get("/agent/tasks/{task_id}")
    async def agent_task(task_id: str) -> dict[str, Any]:
        task = app.state.agent.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="tarea no encontrada")
        return task.to_dict()

    @app.post("/agent/tasks/{task_id}/cancel")
    async def agent_cancel(task_id: str) -> dict[str, Any]:
        ok = app.state.agent.cancel(task_id)
        return {"ok": ok}

    # ---------- Autorizaciones interactivas (Fase 7.2) ----------
    @app.get("/agent/auth/pending")
    async def agent_auth_pending(user_id: str = "default") -> dict[str, Any]:
        return {"pending": app.state.agent.pending_auths(user_id)}

    @app.post("/agent/auth/{auth_id}/approve")
    async def agent_auth_approve(auth_id: str, req: AuthDecisionRequest) -> dict[str, Any]:
        ok = app.state.agent.approve_auth(auth_id, user_id=req.user_id)
        if not ok:
            raise HTTPException(status_code=404, detail="autorización no encontrada o expirada")
        return {"ok": True}

    @app.post("/agent/auth/{auth_id}/reject")
    async def agent_auth_reject(auth_id: str, req: AuthDecisionRequest) -> dict[str, Any]:
        ok = app.state.agent.reject_auth(auth_id, user_id=req.user_id)
        if not ok:
            raise HTTPException(status_code=404, detail="autorización no encontrada o expirada")
        return {"ok": True}

    # ---------- Guardar resultado de tarea en memoria (Fase 7.2) ----------
    @app.post("/agent/tasks/{task_id}/save_memory")
    async def agent_save_memory(task_id: str, req: TaskMemoryRequest) -> dict[str, Any]:
        task = app.state.agent.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="tarea no encontrada")
        if task.user_id != req.user_id:
            raise HTTPException(status_code=403, detail="tarea de otro usuario")
        if task.state.value not in ("completed", "failed"):
            raise HTTPException(status_code=409, detail="la tarea aún no ha finalizado")
        profile = app.state.profiles.ensure(req.user_id)
        if req.scope == "shared" and profile.is_minor:
            raise HTTPException(status_code=403, detail="menores no pueden escribir memoria compartida")
        try:
            item = app.state.memory_service.store_manual(
                req.user_id, req.key, req.value,
                category="note", scope=req.scope, is_minor=profile.is_minor,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True, "memory": item.to_dict() if item else None}

    @app.get("/agent/stream")
    async def agent_stream(user_id: str = "default") -> StreamingResponse:
        """SSE: eventos del motor de agente, filtrados por user_id.

        El filtrado se realiza en el servidor: cada conexión solo recibe
        eventos cuyo `user_id` coincide con el solicitado. Nota: el
        user_id es autodeclarado (no hay sesión autenticada en esta
        fase); el filtrado evita fugas accidentales entre perfiles del
        mismo cliente, pero no sustituye a una autenticación real.
        """
        async def gen():
            uid = user_id
            queue = asyncio.Queue()
            subs = app.state.agent_events.setdefault(uid, [])
            subs.append(queue)
            try:
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15)
                        yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                try:
                    subs.remove(queue)
                    if not subs:
                        app.state.agent_events.pop(uid, None)
                except Exception:  # noqa: BLE001
                    pass
        return StreamingResponse(gen(), media_type="text/event-stream")

    # ---------- Usuarios ----------
    @app.get("/users")
    async def list_users() -> dict[str, Any]:
        users = app.state.profiles.list()
        return {
            "users": [
                {
                    "user_id": u.user_id,
                    "display_name": u.display_name,
                    "is_minor": u.is_minor,
                    "permissions": u.permissions,
                }
                for u in users
            ]
        }

    @app.post("/users", status_code=201)
    async def create_user(req: UserCreateRequest) -> dict[str, Any]:
        if app.state.profiles.get(req.user_id) is not None:
            raise HTTPException(status_code=409, detail="el perfil ya existe")
        # La API no tiene todavía autenticación de administrador: aceptar
        # "admin" aquí permitiría autoelevar permisos enviando un JSON.
        if req.permissions == "admin" and not req.is_minor:
            raise HTTPException(
                status_code=403,
                detail="los permisos admin deben asignarse mediante un proceso local autorizado",
            )
        try:
            profile = app.state.profiles.create(
                req.user_id,
                req.display_name,
                is_minor=req.is_minor,
                permissions=req.permissions,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        # La identidad del creador pertenece a la identidad del sistema,
        # no a la memoria compartida que se replica para cada perfil.
        
        return {
            "user_id": profile.user_id,
            "display_name": profile.display_name,
            "is_minor": profile.is_minor,
            "permissions": profile.permissions,
        }

    @app.get("/users/{user_id}")
    async def get_user(user_id: str) -> dict[str, Any]:
        profile = _profile_or_404(user_id)
        return {
            "user_id": profile.user_id,
            "display_name": profile.display_name,
            "is_minor": profile.is_minor,
            "permissions": profile.permissions,
        }

    # ---------- Voz (Fase 3) ----------
    def _voice() -> VoiceManager:
        voice = app.state.voice
        if voice is None:
            raise HTTPException(
                status_code=503,
                detail="sistema de voz no disponible en este equipo",
            )
        return voice

    def _require_completed_voice_onboarding() -> None:
        onboarding = app.state.onboarding_manager
        if onboarding is None or not onboarding.get_status().get("is_completed"):
            raise HTTPException(
                status_code=409,
                detail="completa el onboarding de voz y la verificación de hablante antes de activar el micrófono",
            )

    @app.get("/voice/status")
    async def voice_status() -> dict[str, Any]:
        _init_onboarding_components()
        voice = app.state.voice
        onboarding = app.state.onboarding_manager
        onboarding_completed = bool(
            onboarding and onboarding.get_status().get("is_completed")
        )
        if voice is None:
            return {
                "available": False,
                "state": "disabled",
                "onboarding_completed": onboarding_completed,
                "activation_blocked": not onboarding_completed,
            }
        return {
            "available": True,
            **voice.status(),
            "onboarding_completed": onboarding_completed,
            "activation_blocked": not onboarding_completed,
        }

    @app.post("/voice/start")
    async def voice_start() -> dict[str, Any]:
        _init_onboarding_components()
        voice = _voice()
        _require_completed_voice_onboarding()
        try:
            voice.start()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {"ok": True, "state": voice.state.state.value}

    @app.post("/voice/stop")
    async def voice_stop() -> dict[str, Any]:
        voice = _voice()
        voice.stop()
        return {"ok": True, "state": voice.state.state.value}

    @app.post("/voice/push-to-talk")
    async def voice_push_to_talk() -> dict[str, Any]:
        _init_onboarding_components()
        voice = _voice()
        _require_completed_voice_onboarding()
        voice.push_to_talk()
        return {"ok": True, "state": voice.state.state.value}

    @app.get("/voice/devices")
    async def voice_devices() -> dict[str, Any]:
        if not _VOICE_AVAILABLE:
            raise HTTPException(status_code=503, detail="audio no disponible")
        devices = AudioManager.list_devices()
        default_in = AudioManager.default_input_device()
        default_out = AudioManager.default_output_device()
        inputs = [
            d.to_dict() for d in devices
            if d.max_input_channels > 0
        ]
        outputs = [
            d.to_dict() for d in devices
            if d.max_output_channels > 0
        ]
        return {
            "inputs": inputs,
            "outputs": outputs,
            "default_input": default_in,
            "default_output": default_out,
            "default_input_id": next(
                (d.stable_id for d in devices if d.index == default_in), None
            ),
            "default_output_id": next(
                (d.stable_id for d in devices if d.index == default_out), None
            ),
        }

    @app.get("/voice/devices/status")
    async def voice_devices_status() -> dict[str, Any]:
        """Estado completo de dispositivos (MARK 7.5): micrófono activo,
        salida predeterminada de Windows, salida usada, calibración."""
        voice = _voice()
        status = voice.device_status()
        status["calibration"] = voice.calibration_status()
        return status

    @app.get("/voice/calibration")
    async def voice_calibration_status() -> dict[str, Any]:
        """Estado de calibración AEC3 de la combinación activa."""
        voice = _voice()
        return voice.calibration_status()

    @app.get("/voice/calibration/profiles")
    async def voice_calibration_profiles() -> dict[str, Any]:
        """Lista todos los perfiles de calibración guardados."""
        voice = _voice()
        store = voice._calibration_store
        profiles = [p.to_dict() for p in store.list_profiles()]
        return {"profiles": profiles, "count": len(profiles)}

    @app.get("/voice/config")
    async def voice_get_config() -> dict[str, Any]:
        voice = _voice()
        c = voice.config
        return {
            "wake_mode": c.wake_mode,
            "wake_word": c.wake_word,
            "user_id": c.user_id,
            "conversation_mode": c.conversation_mode,
            "stt_model": c.stt_model,
            "tts_voice": c.tts_voice,
            "input_gain": c.input_gain,
            "greeting_enabled": c.greeting_enabled,
            "tts_enabled": c.tts_enabled,
            "tts_rate": c.tts_rate,
            "tts_provider": c.tts_provider,
            "private_mode": c.private_mode,
            "vad_start": c.vad_start,
            "vad_end": c.vad_end,
            "vad_silence_ms": c.vad_silence_ms,
            "input_device": c.input_device,
            "output_device": c.output_device,
            "input_device_id": c.input_device_id,
            "output_device_id": c.output_device_id,
            "input_device_mode": c.input_device_mode,
            "output_device_mode": c.output_device_mode,
            "mic_preference": getattr(c, "mic_preference", "auto"),
            "output_follow_windows": getattr(c, "output_follow_windows", True),
            "listen_timeout_s": c.listen_timeout_s,
            "echo_tail_ms": c.echo_tail_ms,
            "barge_in_min_ms": c.barge_in_min_ms,
            "full_duplex_engine": c.full_duplex_engine,
            "aec3_delay_ms": c.aec3_delay_ms,
            "full_duplex_active": getattr(voice, "_fd_engine", None) is not None,
        }

    @app.post("/voice/config")
    async def voice_set_config(req: VoiceConfigRequest) -> dict[str, Any]:
        voice = _voice()
        updates = {k: v for k, v in req.model_dump().items() if v is not None}
        if "user_id" in updates and app.state.profiles.get(updates["user_id"]) is None:
            raise HTTPException(status_code=404, detail="perfil activo no encontrado")
        if "tts_provider" in updates and updates["tts_provider"] not in (
            "fish", "edge", "piper",
        ):
            raise HTTPException(
                status_code=400,
                detail="tts_provider debe ser 'fish', 'edge' o 'piper'",
            )
        if "mic_preference" in updates and updates["mic_preference"] not in (
            "auto", "aver", "intel",
        ):
            raise HTTPException(
                status_code=400,
                detail="mic_preference debe ser 'auto', 'aver' o 'intel'",
            )
        # Dispositivos: el cliente envía stable_id | 'auto' | 'system'.
        device_warnings: list[str] = []
        for kind in ("input", "output"):
            key = f"{kind}_device"
            if key not in updates:
                continue
            sel = str(updates.pop(key))
            mode_key = f"{kind}_device_mode"
            id_key = f"{kind}_device_id"
            if sel == "auto":
                updates[mode_key] = "auto"
                updates[id_key] = None
            elif sel == "system":
                updates[mode_key] = "system"
                updates[id_key] = None
            else:
                idx = AudioManager.resolve_device(sel)
                if idx is None:
                    raise HTTPException(
                        status_code=400,
                        detail=f"dispositivo de {kind} no encontrado: {sel}",
                    )
                updates[mode_key] = "manual"
                updates[id_key] = sel
                updates[key] = idx
        voice.update_config(**updates)
        # Re-resolver por si cambió el modo a auto/system
        if any(k.endswith("_device_mode") for k in updates):
            device_warnings = _resolve_audio_devices(voice, voice._audio)
        # Modo privado también afecta al cerebro (bloquea proveedores externos)
        if "private_mode" in updates:
            app.state.brain.set_private_mode(bool(updates["private_mode"]))
        voice._persist_config()
        # MARK 7.1: el motor full-duplex se crea en el arranque; cambiar el
        # flag en caliente NO lo activa/desactiva. Informarlo explícitamente
        # y exponer el estado real (motor instanciado o no).
        restart_warnings: list[str] = []
        if "full_duplex_engine" in updates:
            active = getattr(voice, "_fd_engine", None) is not None
            desired = bool(voice.config.full_duplex_engine)
            if active != desired:
                restart_warnings.append(
                    "full_duplex_engine requiere reiniciar el backend para "
                    f"aplicar el cambio (activo ahora: {active}, "
                    f"configurado: {desired})."
                )
        return {
            "ok": True,
            "config": await voice_get_config(),
            "warnings": device_warnings + restart_warnings,
            "full_duplex_active": getattr(voice, "_fd_engine", None) is not None,
        }

    @app.post("/voice/test/mic")
    async def voice_test_mic(duration_s: float = 1.5) -> dict[str, Any]:
        """Prueba de entrada: captura breve del micrófono configurado y
        devuelve nivel pico/RMS. No almacena audio."""
        voice = _voice()
        import numpy as _np
        import sounddevice as _sd

        device = voice.config.input_device
        try:
            # La prueba debe abrir el dispositivo como lo hace AudioManager:
            # a su frecuencia nativa. Forzar VoiceConfig.sample_rate (16 kHz)
            # falla en varios drivers WASAPI/MME que solo aceptan 44.1/48 kHz.
            info = _sd.query_devices(device, "input")
            native_sr = float(info["default_samplerate"])
            channels = min(2, int(info["max_input_channels"]))
            if channels < 1 or native_sr <= 0:
                raise RuntimeError("el dispositivo no informa canales/frecuencia de entrada válidos")
            rec = _sd.rec(
                int(duration_s * native_sr), samplerate=native_sr,
                channels=channels, dtype="float32", device=device,
            )
            _sd.wait()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"fallo al capturar: {exc}") from exc
        data = _np.asarray(rec, dtype=_np.float32)
        peak = float(_np.abs(data).max()) if data.size else 0.0
        # RMS sobre todos los canales evita cancelar artificialmente una
        # señal estéreo si los canales tienen fases distintas.
        rms = float(_np.sqrt(_np.mean(data.astype(_np.float64) ** 2))) if data.size else 0.0
        return {
            "ok": True,
            "device_index": device,
            "device_name": info.get("name"),
            "hostapi": info.get("hostapi"),
            "sample_rate": int(native_sr),
            "processing_sample_rate": voice.config.sample_rate,
            "channels": channels,
            "duration_s": duration_s,
            "samples": int(data.shape[0]) if data.ndim else int(data.size),
            "peak": round(peak, 4),
            "rms": round(rms, 4),
            "heard": peak > 0.01,
        }

    @app.post("/voice/test/speaker")
    async def voice_test_speaker() -> dict[str, Any]:
        """Prueba de salida: reproduce una frase fija por el dispositivo
        configurado y reporta el resultado real de la reproducción."""
        voice = _voice()
        text = "Hola Diego. Soy JARVIS. El dispositivo de audio está funcionando correctamente."
        import asyncio as _aio

        def _run() -> None:
            voice.speak_text(text)

        await _aio.to_thread(_run)
        return {
            "ok": voice._last_error is None,
            "output_device": voice.config.output_device,
            "error": voice._last_error,
        }

    @app.post("/voice/stt/warmup")
    async def voice_stt_warmup() -> dict[str, Any]:
        """Carga el modelo STT en memoria (prueba segura, sin micrófono)."""
        voice = _voice()
        stt = getattr(voice, "_stt", None)
        if stt is None or not hasattr(stt, "load"):
            raise HTTPException(status_code=503, detail="STT no disponible")
        import asyncio as _aio
        import time as _time
        start = _time.perf_counter()
        try:
            await _aio.to_thread(stt.load)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"fallo al cargar STT: {exc}") from exc
        ms = round((_time.perf_counter() - start) * 1000, 1)
        return {"ok": True, "load_ms": ms, "stt": stt.status() if hasattr(stt, "status") else {"ready": stt.is_ready()}}

    @app.get("/voice/transcripts")
    async def voice_transcripts(limit: int = 20) -> dict[str, Any]:
        voice = _voice()
        return {"transcripts": voice.recent_transcripts(limit)}

    @app.get("/voice/diag")
    async def voice_diag(seconds: float = 60.0) -> dict[str, Any]:
        """MARK 7: diagnóstico de interrupciones — métricas por bloque
        durante SPEAKING + intentos de barge-in + contadores de rechazo
        + telemetría del motor full-duplex (AEC3)."""
        voice = _voice()
        snap = voice.diag_snapshot(seconds) if hasattr(voice, "diag_snapshot") else {"entries": [], "summary": {}, "reject_counts": {}}
        fd = getattr(voice, "_fd_engine", None)
        if fd is not None:
            try:
                snap["full_duplex"] = fd.telemetry()
            except Exception:  # noqa: BLE001
                snap["full_duplex"] = {"error": "telemetry_failed"}
        # MARK 7.5: dispositivos activos, calibración y último cambio.
        try:
            snap["devices"] = voice.device_status()
        except Exception:  # noqa: BLE001
            snap["devices"] = {"error": "device_status_failed"}
        try:
            snap["calibration"] = voice.calibration_status()
        except Exception:  # noqa: BLE001
            snap["calibration"] = {"error": "calibration_status_failed"}
        return snap

    @app.get("/voice/stream")
    async def voice_stream() -> StreamingResponse:
        """SSE: estado de voz + telemetría en tiempo real para la UI."""

        async def gen():
            last: str | None = None
            while True:
                voice = app.state.voice
                if voice is None or not _VOICE_AVAILABLE:
                    payload = {"available": False, "state": "disabled"}
                else:
                    payload = voice.status()
                    payload["transcripts"] = voice.recent_transcripts(12)
                blob = json.dumps(payload, ensure_ascii=False)
                if blob != last:
                    last = blob
                    yield f"data: {blob}\n\n"
                await asyncio.sleep(0.25)

        return StreamingResponse(
            gen(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/voice/speak")
    async def voice_speak(req: VoiceSpeakRequest) -> dict[str, Any]:
        """Sintetiza y reproduce un texto (prueba manual de TTS).

        Usa VoiceManager.speak_text: serializado con la voz del asistente
        (nunca se mezclan dos respuestas) y con estado SPEAKING real.
        """
        voice = _voice()
        try:
            await asyncio.to_thread(voice.speak_text, req.text)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {"ok": True}

    # ---------- Centro de inteligencia ----------
    @app.get("/brain/status")
    async def brain_status() -> dict[str, Any]:
        brain = app.state.brain
        cfg = app.state.settings.brain
        # Latencia aproximada: media de los últimos intentos exitosos
        ok = [e for e in brain.usage_log if e.get("ok") == "true"]
        fails = [e for e in brain.usage_log if e.get("ok") == "false"]
        # Determinar el modelo correcto según el proveedor activo
        active_provider = brain.active_provider_name
        if active_provider == "ollama":
            model_name = cfg.ollama_model
        elif active_provider == "groq":
            model_name = cfg.groq_model
        elif active_provider == "gemini":
            model_name = cfg.gemini_model
        elif active_provider == "openai_compat":
            model_name = cfg.openai_model or "echo"
        else:
            model_name = "echo"
        
        gemini = GeminiProvider(model=cfg.gemini_model)
        return {
            "provider": active_provider,
            "providers": brain.provider_names,
            "model": model_name,
            "gemini": {
                "model": cfg.gemini_model,
                "sdk_installed": gemini.sdk_installed,
                "sdk_error": gemini.sdk_error,
                "api_key_configured": gemini.api_key_configured,
                "ready_for_request": gemini.ready,
                "connection_tested": False,
            },
            "private_mode": brain.private_mode,
            "local": active_provider in {"ollama", "echo"},
            "attempts_ok": len(ok),
            "attempts_failed": len(fails),
            "last_error": fails[-1].get("error") if fails else None,
            "note": "llama3.2 es un modelo local liviano; no es un modelo de frontera.",
        }

    @app.post("/brain/config")
    async def brain_set_config(req: BrainConfigRequest) -> dict[str, Any]:
        """Cambia el proveedor/modelo de cerebro.

        Registra el motivo del cambio y conserva el contexto de la conversación.
        """
        brain = app.state.brain
        cfg = app.state.settings.brain
        updates = {k: v for k, v in req.model_dump().items() if v is not None}
        
        # Determinar el provider final (puede ser el actual o el nuevo)
        final_provider = updates.get("provider", brain.active_provider_name)
        if final_provider not in {"echo", "ollama", "openai_compat", "groq", "gemini"}:
            raise HTTPException(
                status_code=400,
                detail="provider debe ser 'echo', 'ollama', 'openai_compat', 'groq' o 'gemini'",
            )
        
        # Crear la nueva configuración base con el provider final
        fallback_providers = updates.get("fallback_providers", cfg.fallback_providers)
        if isinstance(fallback_providers, list):
            fallback_providers = tuple(fallback_providers)
        
        new_config = BrainConfig(
            provider=final_provider,
            ollama_url=cfg.ollama_url,
            ollama_model=cfg.ollama_model,
            ollama_keep_alive=cfg.ollama_keep_alive,
            openai_base_url=cfg.openai_base_url,
            openai_model=cfg.openai_model,
            groq_model=cfg.groq_model,
            gemini_model=cfg.gemini_model,
            fallback_providers=fallback_providers,
        )
        
        # Determinar el modelo final según el provider
        if "model" in updates:
            model = updates["model"]
            # Actualizar new_config con el nuevo modelo
            if final_provider == "ollama":
                new_config = BrainConfig(
                    provider=final_provider,
                    ollama_url=cfg.ollama_url,
                    ollama_model=model,
                    ollama_keep_alive=cfg.ollama_keep_alive,
                    openai_base_url=cfg.openai_base_url,
                    openai_model=cfg.openai_model,
                    groq_model=cfg.groq_model,
                    gemini_model=cfg.gemini_model,
                    fallback_providers=fallback_providers,
                )
            elif final_provider == "groq":
                new_config = BrainConfig(
                    provider=final_provider,
                    ollama_url=cfg.ollama_url,
                    ollama_model=cfg.ollama_model,
                    ollama_keep_alive=cfg.ollama_keep_alive,
                    openai_base_url=cfg.openai_base_url,
                    openai_model=cfg.openai_model,
                    groq_model=model,
                    gemini_model=cfg.gemini_model,
                    fallback_providers=fallback_providers,
                )
            elif final_provider == "gemini":
                new_config = BrainConfig(
                    provider=final_provider,
                    ollama_url=cfg.ollama_url,
                    ollama_model=cfg.ollama_model,
                    ollama_keep_alive=cfg.ollama_keep_alive,
                    openai_base_url=cfg.openai_base_url,
                    openai_model=cfg.openai_model,
                    groq_model=cfg.groq_model,
                    gemini_model=model,
                    fallback_providers=fallback_providers,
                )
            elif final_provider == "openai_compat":
                new_config = BrainConfig(
                    provider=final_provider,
                    ollama_url=cfg.ollama_url,
                    ollama_model=cfg.ollama_model,
                    ollama_keep_alive=cfg.ollama_keep_alive,
                    openai_base_url=cfg.openai_base_url,
                    openai_model=model,
                    groq_model=cfg.groq_model,
                    gemini_model=cfg.gemini_model,
                    fallback_providers=fallback_providers,
                )
        else:
            # Usar el modelo actual del provider
            if final_provider == "ollama":
                model = new_config.ollama_model
            elif final_provider == "groq":
                model = new_config.groq_model
            elif final_provider == "gemini":
                model = new_config.gemini_model
            elif final_provider == "openai_compat":
                model = new_config.openai_model or "echo"
            else:
                model = "echo"
        
        # Cambiar de proveedor no debe desactivar silenciosamente el modo
        # privado. Si está activo, el proveedor externo seleccionado quedará
        # excluido hasta que el usuario desactive explícitamente ese modo.
        preserve_private_mode = brain.private_mode
        new_brain = BrainManager(new_config)
        if preserve_private_mode:
            new_brain.set_private_mode(True)
        app.state.brain = new_brain
        # Crear un nuevo objeto Settings con la nueva configuración de brain
        from dataclasses import replace
        app.state.settings = replace(app.state.settings, brain=new_config)
        brain = app.state.brain
        
        # Registrar los cambios
        reason = updates.get("reason", "Cambio manual de configuración")
        if "provider" in updates:
            app.state.brain.usage_log.append({
                "provider": final_provider,
                "ok": "true",
                "event": "provider_change",
                "reason": reason,
                "timestamp": str(__import__('time').time()),
            })
        if "model" in updates:
            app.state.brain.usage_log.append({
                "provider": final_provider,
                "ok": "true",
                "event": "model_change",
                "model": model,
                "reason": reason,
                "timestamp": str(__import__('time').time()),
            })
        
        # Determinar el modelo correcto según el proveedor activo
        active_provider = app.state.brain.active_provider_name
        if active_provider == "ollama":
            model_name = app.state.settings.brain.ollama_model
        elif active_provider == "groq":
            model_name = app.state.settings.brain.groq_model
        elif active_provider == "gemini":
            model_name = app.state.settings.brain.gemini_model
        elif active_provider == "openai_compat":
            model_name = app.state.settings.brain.openai_model or "echo"
        else:
            model_name = "echo"
        
        gemini = GeminiProvider(model=app.state.settings.brain.gemini_model)
        return {
            "ok": True,
            "provider": active_provider,
            "providers": app.state.brain.provider_names,
            "model": model_name,
            "configured_provider": final_provider,
            "private_mode": app.state.brain.private_mode,
            "provider_ready": (
                gemini.ready if final_provider == "gemini" else True
            ),
            "warning": (
                "Modo privado activo: Gemini está excluido; desactiva el modo "
                "privado para enviar consultas a Google."
                if app.state.brain.private_mode and final_provider in BrainManager.EXTERNAL_PROVIDERS
                else (
                    "Gemini requiere google-genai importable y una clave en GEMINI_API_KEY, "
                    "JARVIS_GEMINI_API_KEY o GOOGLE_API_KEY."
                    if final_provider == "gemini" and not gemini.ready else None
                )
            ),
        }

    @app.get("/brain/models")
    async def brain_models() -> dict[str, Any]:
        """Lista los modelos disponibles para cada proveedor."""
        models = {
            "ollama": ["llama3.2:latest", "llama3.2:1b", "mistral:latest", "codellama:latest"],
            "groq": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "mixtral-8x7b-32768", "gemma2-9b-it"],
            "gemini": ["gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.5-flash-lite"],
            "openai_compat": ["gpt-4", "gpt-3.5-turbo", "gpt-4-turbo"],
            "echo": ["echo"],
        }
        return {"models": models}

    
    class ToolRunRequest(BaseModel):
        confirm: bool = False
        params: dict[str, Any] = Field(default_factory=dict)

    @app.post("/tools/{name}/run")
    async def tools_run(name: str, req: ToolRunRequest = Body(...)) -> dict[str, Any]:
        return app.state.tools.execute(name, confirm=req.confirm, **req.params)

    # ---------- Onboarding de voz ----------
    try:
        from backend.voice.onboarding.manager import OnboardingManager
        from backend.voice.onboarding.state import OnboardingStateManager, OnboardingStep
        from backend.voice.speaker.verification import SpeakerVerifier
        from backend.voice.speaker.profiles import SpeakerProfileManager
        from backend.voice.vad.silero import SileroVAD
        
        # Inicializar componentes de onboarding
        app.state.onboarding_manager = None
        app.state.speaker_verifier = None
        app.state.speaker_profile_manager = None
        app.state.vad = None
        app.state.onboarding_init_error = None

        def _init_onboarding_components():
            """Inicializa el onboarding una sola vez y no deja instancias parciales."""
            if (
                app.state.onboarding_manager is not None
                or app.state.onboarding_init_error is not None
            ):
                return

            try:
                # Inicializar VAD
                app.state.vad = SileroVAD(sample_rate=16000, threshold=0.5)
                
                # Inicializar speaker verification
                app.state.speaker_verifier = SpeakerVerifier(
                    device="auto",
                    threshold=0.5,
                    model_cache_dir=settings.data_dir / "speaker_models",
                )
                
                # Inicializar speaker profiles
                app.state.speaker_profile_manager = SpeakerProfileManager(
                    profiles_dir=settings.data_dir / "speaker_profiles"
                )
                
                # Inicializar onboarding manager
                # Obtener el conversation_manager para el usuario por defecto
                conv_manager = None
                if hasattr(app.state, 'conversations') and app.state.conversations:
                    # Usar el primer conversation_manager disponible o crear uno para "default"
                    if "default" in app.state.conversations:
                        conv_manager = app.state.conversations["default"]
                    elif app.state.conversations:
                        conv_manager = next(iter(app.state.conversations.values()))
                
                app.state.onboarding_manager = OnboardingManager(
                    audio_manager=app.state.voice._audio if app.state.voice else None,
                    speaker_verifier=app.state.speaker_verifier,
                    speaker_profile_manager=app.state.speaker_profile_manager,
                    vad=app.state.vad,
                    profile_store=app.state.profiles,
                    voice_manager=app.state.voice if app.state.voice else None,
                    stt_engine=app.state.voice._stt if app.state.voice else None,
                    state_manager=OnboardingStateManager(
                        state_file=settings.data_dir / "onboarding_state.json"
                    ),
                )
                # Recuperar la identidad persistida antes de activar la
                # política biométrica. Migra instalaciones que completaron
                # onboarding antes de que el perfil se persistiera en SQLite.
                onboarding_state = app.state.onboarding_manager.state
                onboarding_user_id = onboarding_state.user_id
                onboarding_user_name = onboarding_state.user_name
                if onboarding_user_id:
                    existing_user = app.state.profiles.get(onboarding_user_id)
                    if existing_user is None:
                        app.state.profiles.create(
                            onboarding_user_id,
                            onboarding_user_name or onboarding_user_id,
                        )
                    elif (
                        onboarding_user_name
                        and existing_user.display_name == onboarding_user_id
                    ):
                        app.state.profiles.create(
                            onboarding_user_id,
                            onboarding_user_name,
                            is_minor=existing_user.is_minor,
                            permissions=existing_user.permissions,
                        )
                    if app.state.voice is not None:
                        app.state.voice.update_config(user_id=onboarding_user_id)

                # Migrar el vínculo biométrico de instalaciones previas:
                # validar que el perfil externo exista y esté autorizado antes
                # de copiar su ID al perfil personal de SQLite.
                if onboarding_user_id:
                    profile = app.state.profiles.get(onboarding_user_id)
                    speaker_id = onboarding_state.primary_speaker_id or f"speaker_{onboarding_user_id}"
                    speaker_profile = app.state.speaker_profile_manager.get_profile(speaker_id)
                    if (
                        profile is not None
                        and speaker_profile is not None
                        and speaker_profile.is_primary
                        and speaker_profile.is_authorized
                        and profile.voice_prefs.get("primary_speaker_id") != speaker_id
                    ):
                        app.state.profiles.update_voice_prefs(
                            onboarding_user_id,
                            {
                                "primary_speaker_id": speaker_id,
                                "speaker_enrolled": True,
                            },
                        )

                # Al iniciar con onboarding ya completado, restaurar también
                # la barrera biométrica del runtime de voz.
                if app.state.voice is not None:
                    app.state.voice.configure_speaker_verification(
                        app.state.speaker_verifier,
                        app.state.speaker_profile_manager,
                        required=(
                            app.state.onboarding_manager.state.status.value == "completed"
                        ),
                    )
                # Asignar el conversation_manager al onboarding manager
                if conv_manager:
                    app.state.onboarding_manager._conversation_manager = conv_manager
                
            except Exception as exc:
                # No dejar componentes parcialmente inicializados disponibles.
                # La voz queda bloqueada y el detalle se expone a la UI para
                # diagnosticar archivos JSON/modelos dañados sin borrarlos.
                app.state.onboarding_manager = None
                app.state.speaker_verifier = None
                app.state.speaker_profile_manager = None
                app.state.vad = None
                app.state.onboarding_init_error = f"{type(exc).__name__}: {exc}"
                if app.state.voice is not None:
                    app.state.voice.configure_speaker_verification(
                        None, None, required=True
                    )
                print(
                    "Warning: Failed to initialize onboarding components: "
                    f"{app.state.onboarding_init_error}"
                )

        @app.get("/onboarding/status")
        async def onboarding_status() -> dict[str, Any]:
            """Obtiene el estado actual del onboarding."""
            _init_onboarding_components()
            if app.state.onboarding_manager is None:
                return {
                    "available": False,
                    "error": "onboarding_initialization_failed",
                    "detail": app.state.onboarding_init_error or "onboarding_not_available",
                }
            
            return {
                "available": True,
                **app.state.onboarding_manager.get_status(),
            }
        
        @app.post("/onboarding/start")
        async def onboarding_start() -> dict[str, Any]:
            """Inicia el proceso de onboarding."""
            _init_onboarding_components()
            if app.state.onboarding_manager is None:
                raise HTTPException(
                    status_code=503,
                    detail=app.state.onboarding_init_error or "onboarding_not_available",
                )

            result = await app.state.onboarding_manager.start_onboarding()
            return {
                "success": result.success,
                "message": result.message,
                "error": result.error,
                "data": result.data,
            }
        
        @app.post("/onboarding/step/{step_name}")
        async def onboarding_run_step(step_name: str) -> dict[str, Any]:
            """Ejecuta un solo paso del onboarding."""
            _init_onboarding_components()
            if app.state.onboarding_manager is None:
                raise HTTPException(status_code=503, detail="onboarding_not_available")
            
            try:
                step = OnboardingStep(step_name)
            except ValueError:
                raise HTTPException(status_code=400, detail=f"Invalid step: {step_name}")
            
            result = await app.state.onboarding_manager.run_single_step(step)
            return {
                "success": result.success,
                "message": result.message,
                "error": result.error,
                "data": result.data,
            }
        
        @app.post("/onboarding/reset")
        async def onboarding_reset() -> dict[str, Any]:
            """Reinicia el onboarding."""
            _init_onboarding_components()
            if app.state.onboarding_manager is None:
                raise HTTPException(status_code=503, detail="onboarding_not_available")
            
            app.state.onboarding_manager.reset_onboarding()
            return {"ok": True, "message": "Onboarding reset"}
        
        @app.post("/onboarding/cancel")
        async def onboarding_cancel() -> dict[str, Any]:
            """Cancela el trabajo de onboarding en backend, no solo su vista."""
            _init_onboarding_components()
            if app.state.onboarding_manager is None:
                raise HTTPException(status_code=503, detail="onboarding_not_available")
            cancelled = app.state.onboarding_manager.cancel_onboarding()
            return {
                "ok": cancelled,
                "message": "Cancelación solicitada" if cancelled else "No hay una configuración activa",
            }

        @app.post("/onboarding/user_response")
        async def onboarding_user_response() -> dict[str, Any]:
            """Notifica que el usuario ha respondido durante el onboarding."""
            _init_onboarding_components()
            if app.state.onboarding_manager is None:
                raise HTTPException(status_code=503, detail="onboarding_not_available")
            
            app.state.onboarding_manager.notify_user_response()
            return {"ok": True, "message": "User response received"}
        
        @app.get("/onboarding/speakers")
        async def onboarding_speakers() -> dict[str, Any]:
            """Lista los hablantes registrados."""
            _init_onboarding_components()
            if app.state.speaker_profile_manager is None:
                return {"speakers": [], "count": 0}
            
            profiles = app.state.speaker_profile_manager.list_profiles()
            return {
                "speakers": [p.to_dict() for p in profiles],
                "count": len(profiles),
            }
        
        @app.post("/onboarding/speakers/{speaker_id}/delete")
        async def onboarding_delete_speaker(speaker_id: str) -> dict[str, Any]:
            """Elimina un hablante registrado."""
            _init_onboarding_components()
            if app.state.speaker_profile_manager is None:
                raise HTTPException(status_code=503, detail="speaker_profiles_not_available")
            
            success = app.state.speaker_profile_manager.delete_profile(speaker_id)
            if app.state.speaker_verifier:
                app.state.speaker_verifier.delete_speaker(speaker_id)
            
            return {"ok": success, "speaker_id": speaker_id}
        
        @app.get("/onboarding/diagnostics")
        async def onboarding_diagnostics() -> dict[str, Any]:
            """Obtiene los diagnósticos del onboarding."""
            _init_onboarding_components()
            if app.state.onboarding_manager is None:
                return {"available": False}
            
            state = app.state.onboarding_manager.state
            return {
                "available": True,
                "diagnostics": state.diagnostics,
                "test_results": state.test_results,
            }
        
        # ---------- Voice Engine Manager ----------
        try:
            from backend.voice.engine_manager import VoiceEngineManager, EngineType
            
            app.state.engine_manager = None
            
            def _init_engine_manager():
                """Inicializa el Voice Engine Manager si no está inicializado."""
                if app.state.engine_manager is not None:
                    return
                try:
                    app.state.engine_manager = VoiceEngineManager()
                except Exception as exc:
                    print(f"Warning: Failed to initialize Voice Engine Manager: {exc}")
            
            @app.get("/voice/engines/status")
            async def voice_engines_status() -> dict[str, Any]:
                """Obtiene el estado de todos los motores de voz."""
                _init_engine_manager()
                if app.state.engine_manager is None:
                    return {"available": False, "error": "engine_manager_not_available"}
                
                return {
                    "available": True,
                    **app.state.engine_manager.get_engine_status(),
                }
            
            @app.get("/voice/engines/hardware")
            async def voice_engines_hardware() -> dict[str, Any]:
                """Obtiene las capacidades de hardware detectadas."""
                _init_engine_manager()
                if app.state.engine_manager is None:
                    return {"available": False, "error": "engine_manager_not_available"}
                
                hardware = app.state.engine_manager.get_hardware_capabilities()
                if hardware is None:
                    return {"available": False, "error": "hardware_not_detected"}
                
                return {
                    "available": True,
                    "cpu_model": hardware.cpu_model,
                    "cpu_cores": hardware.cpu_cores,
                    "cpu_threads": hardware.cpu_threads,
                    "ram_total_gb": hardware.ram_total_gb,
                    "ram_available_gb": hardware.ram_available_gb,
                    "gpu_dedicated": hardware.gpu_dedicated,
                    "gpu_integrated": hardware.gpu_integrated,
                    "gpu_name": hardware.gpu_name,
                    "gpu_vram_gb": hardware.gpu_vram_gb,
                    "cuda_available": hardware.cuda_available,
                    "cuda_version": hardware.cuda_version,
                    "directml_available": hardware.directml_available,
                    "onnx_available": hardware.onnx_available,
                    "platform": hardware.platform,
                    "architecture": hardware.architecture,
                    "profile": app.state.engine_manager.get_hardware_profile(),
                }
            
            @app.get("/voice/engines/{engine_type}")
            async def voice_engine_config(engine_type: str) -> dict[str, Any]:
                """Obtiene la configuración de un motor específico."""
                _init_engine_manager()
                if app.state.engine_manager is None:
                    raise HTTPException(status_code=503, detail="engine_manager_not_available")
                
                try:
                    et = EngineType(engine_type)
                except ValueError:
                    raise HTTPException(status_code=400, detail=f"Invalid engine type: {engine_type}")
                
                config = app.state.engine_manager.get_engine_config(et)
                if config is None:
                    raise HTTPException(status_code=404, detail=f"Engine not found: {engine_type}")
                
                return {
                    "engine_type": config.engine_type.value,
                    "runtime": config.runtime.value,
                    "model_name": config.model_name,
                    "model_path": config.model_path,
                    "device": config.device,
                    "precision": config.precision,
                    "quantization": config.quantization,
                    "batch_size": config.batch_size,
                    "max_concurrent": config.max_concurrent,
                    "memory_required_gb": config.memory_required_gb,
                    "latency_ms": config.latency_ms,
                    "quality_score": config.quality_score,
                }
            
            @app.post("/voice/engines/{engine_type}/reselect")
            async def voice_engine_reselect(engine_type: str) -> dict[str, Any]:
                """Re-selecciona un motor según el hardware actual."""
                _init_engine_manager()
                if app.state.engine_manager is None:
                    raise HTTPException(status_code=503, detail="engine_manager_not_available")
                
                try:
                    et = EngineType(engine_type)
                except ValueError:
                    raise HTTPException(status_code=400, detail=f"Invalid engine type: {engine_type}")
                
                config = app.state.engine_manager.select_engine_for_hardware(et)
                if config is None:
                    raise HTTPException(status_code=404, detail=f"Engine not found: {engine_type}")
                
                return {
                    "engine_type": config.engine_type.value,
                    "runtime": config.runtime.value,
                    "model_name": config.model_name,
                    "device": config.device,
                    "precision": config.precision,
                    "message": "Engine reselected successfully",
                }
        
        except Exception as exc:
            # Si falla la importación, registrar error pero no bloquear la API
            print(f"Warning: Failed to initialize Voice Engine Manager API: {exc}")
        
    except Exception as exc:
        # Si falla la importación, registrar error pero no bloquear la API
        print(f"Warning: Failed to initialize onboarding API: {exc}")

    # ---------- Frontend holográfico (Fase 5) ----------
    project_root = Path(__file__).resolve().parents[2]
    # Prioriza el build de React/Three.js; conserva el frontend clásico como fallback.
    frontend_next_dist = project_root / "frontend-next" / "dist"
    frontend_legacy = project_root / "frontend"
    frontend_dir = (
        frontend_next_dist
        if (frontend_next_dist / "index.html").is_file()
        else frontend_legacy
    )
    if frontend_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="ui")

    return app


app = create_app()
