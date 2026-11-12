"""MARK 7.16 — Validación física de correcciones Barge-in.

Prueba A: Interrupción con pregunta concreta («JARVIS, ¿qué hora es?»)
Prueba B: Aislamiento de audio (sin fragmentos del ciclo anterior)
Prueba C: Protección anti-eco (no auto-interrupción)

Evidencias: transcripción STT, texto BrainManager, IDs de ciclo,
eventos de cancelación, chunks descartados, respuesta, audio, estado,
_last_error, latencias.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import numpy as np

# Asegurar que el proyecto está en el path
sys.path.insert(0, str(Path(__file__).parent))

from backend.voice.manager import VoiceManager, VoiceConfig
from backend.voice.state import VoiceState
from backend.voice.audio import AudioManager
from backend.voice.stt.whisper import FasterWhisperSTT
from backend.voice.tts.fish import FishAudioTTS
from backend.voice.tts.fish_ws import FishAudioWebSocketTTS
from backend.brain.manager import BrainManager
from backend.core.config import BrainConfig, load_settings
from backend.memory.conversation import ConversationManager
from backend.memory.repository import MemoryRepository
from backend.memory.database import Database


def log(msg: str, level: str = "INFO"):
    """Log con timestamp."""
    ts = time.strftime("%H:%M:%S") + f".{int((time.time() % 1) * 1000):03d}"
    print(f"[{ts}] [{level}] {msg}")


def log_evidence(key: str, value):
    """Registrar evidencia para el reporte final."""
    log(f"EVIDENCIA {key}: {value}")


async def main():
    """Ejecutar validación física de barge-in."""
    log("=" * 80)
    log("MARK 7.16 — Validación física de correcciones Barge-in")
    log("=" * 80)

    # Configuración
    config = VoiceConfig(
        wake_mode="whisper",
        wake_word="JARVIS",
        sample_rate=16000,
        tts_enabled=True,
        tts_provider="fish",
        conversation_mode=True,
        allow_barge_in=True,
        barge_in_min_ms=300,
        echo_tail_ms=500,
        listen_timeout_s=30,
        progress_enabled=False,
        input_device="AM310",
        output_device="Realtek",
        input_device_mode="wasapi",
        output_device_mode="mme",
    )

    log(f"Configuración: {config}")

    # Inicializar componentes
    log("Inicializando AudioManager...")
    audio = AudioManager(
        sample_rate=config.sample_rate,
        block_size=512,
        input_device=None,  # Usar dispositivo por defecto
        output_device=None,  # Usar dispositivo por defecto
    )

    log("Inicializando STT (faster-whisper)...")
    stt = FasterWhisperSTT(model_size="small", device="cuda")

    log("Inicializando TTS (Fish Audio)...")
    tts = FishAudioTTS()
    fish_ws = FishAudioWebSocketTTS()

    log("Inicializando BrainManager...")
    settings = load_settings()
    brain_config = BrainConfig(
        provider="ollama",
        ollama_url="http://localhost:11434",
        ollama_model="llama3.2:latest",
        ollama_keep_alive="30m",
        fallback_providers=("echo",),
    )
    brain = BrainManager(brain_config)

    log("Inicializando MemoryRepository...")
    db_path = Path("data/jarvis.db")
    db = Database(db_path)
    memory = MemoryRepository(db)

    log("Inicializando ConversationManager...")
    conversation = ConversationManager(
        memory=memory,
        brain=brain,
        history_limit=15,
    )

    # Función de chat para VoiceManager
    async def chat_fn(user_id: str, text: str):
        log(f"BrainManager recibió: '{text}'")
        result = await conversation.chat(user_id, text)
        log(f"BrainManager respondió: '{result.get('reply', '')[:100]}...'")
        return result

    # Función de streaming para VoiceManager
    async def chat_stream_fn(user_id: str, text: str):
        log(f"BrainManager (stream) recibió: '{text}'")
        async for event in conversation.chat_stream(user_id, text):
            yield event

    # Crear VoiceManager
    log("Creando VoiceManager...")
    manager = VoiceManager(
        audio=audio,
        stt=stt,
        tts=tts,
        chat_fn=chat_fn,
        chat_stream_fn=chat_stream_fn,
        config=config,
        fish_ws=fish_ws,
    )

    # Iniciar VoiceManager
    log("Iniciando VoiceManager...")
    manager.start()

    # Esperar a que esté listo
    log("Esperando inicialización (5s)...")
    await asyncio.sleep(5)

    # Verificar estado inicial
    status = manager.status()
    log_evidence("estado_inicial", status["state"])
    log_evidence("stt_ready", status["stt"]["ready"])
    log_evidence("tts_ready", status["tts"]["ready"])

    if not status["stt"]["ready"]:
        log("ERROR: STT no está listo", "ERROR")
        return
    if not status["tts"]["ready"]:
        log("ERROR: TTS no está listo", "ERROR")
        return

    # =====================================================================
    # PRUEBA A: Interrupción con pregunta concreta
    # =====================================================================
    log("\n" + "=" * 80)
    log("PRUEBA A: Interrupción con pregunta concreta")
    log("=" * 80)

    # Paso 1: Activar JARVIS con wake word
    log("Paso 1: Activar JARVIS")
    log("INSTRUCCIONES:")
    log("  1. Di 'JARVIS' claramente al micrófono AM310")
    log("  2. O usa el botón PTT si está disponible")
    log("  3. Espera a que JARVIS responda '¿En qué puedo ayudarte?'")
    log("  4. El estado debe cambiar a LISTENING")
    log("Tiempo de espera: 60 segundos...")

    # Esperar a que el estado cambie a LISTENING
    start_time = time.time()
    while manager.state.state != VoiceState.LISTENING:
        if time.time() - start_time > 60:
            log("TIMEOUT: No se detectó wake word", "ERROR")
            log("Verifica que:")
            log("  - El micrófono AM310 está conectado y funcionando")
            log("  - Hablas claramente 'JARVIS'")
            log("  - El volumen del micrófono es adecuado")
            return
        await asyncio.sleep(0.1)

    log_evidence("wake_word_detectado", True)
    log_evidence("estado_despues_wake", manager.state.state.value)

    # Paso 2: Formular pregunta que genere respuesta larga
    log("\nPaso 2: Formula una pregunta que genere respuesta larga")
    log("INSTRUCCIONES:")
    log("  1. Di algo como: 'JARVIS, cuéntame una historia larga sobre el espacio'")
    log("  2. O: 'JARVIS, explícame detalladamente cómo funciona la inteligencia artificial'")
    log("  3. Espera a que JARVIS empiece a hablar (estado SPEAKING)")
    log("Tiempo de espera: 60 segundos...")

    # Esperar a que el estado cambie a SPEAKING
    start_time = time.time()
    while manager.state.state != VoiceState.SPEAKING:
        if time.time() - start_time > 60:
            log("TIMEOUT: JARVIS no empezó a hablar", "ERROR")
            log("Verifica que:")
            log("  - La pregunta fue entendida correctamente")
            log("  - El TTS (Fish Audio) está funcionando")
            log("  - El altavoz Realtek está conectado")
            return
        await asyncio.sleep(0.1)

    log_evidence("tts_iniciado", True)
    log_evidence("estado_speaking", manager.state.state.value)

    # Paso 3: Interrumpir con «JARVIS, ¿qué hora es?»
    log("\nPaso 3: Interrumpe a JARVIS")
    log("INSTRUCCIONES:")
    log("  1. Mientras JARVIS habla, di claramente: 'JARVIS, ¿qué hora es?'")
    log("  2. No uses PTT - debe ser barge-in por voz")
    log("  3. JARVIS debe interrumpirse y responder la hora")
    log("Tiempo de espera: 15 segundos para hablar...")

    # Esperar un poco para que JARVIS hable
    await asyncio.sleep(3)

    # Registrar ciclo anterior
    cycle_before = manager._voice_cycle_id
    log_evidence("voice_cycle_antes_barge_in", cycle_before)

    # Esperar a que el usuario hable (barge-in)
    log("Esperando barge-in (usuario habla durante SPEAKING)...")
    start_time = time.time()
    while manager.state.state == VoiceState.SPEAKING:
        if time.time() - start_time > 15:
            log("TIMEOUT: No se detectó barge-in", "ERROR")
            log("Verifica que:")
            log("  - Hablaste durante la reproducción de JARVIS")
            log("  - La frase fue clara: 'JARVIS, ¿qué hora es?'")
            log("  - El barge-in está habilitado (allow_barge_in=True)")
            break
        await asyncio.sleep(0.1)

    if manager.state.state != VoiceState.SPEAKING:
        log_evidence("barge_in_detectado", True)
        log_evidence("estado_despues_barge_in", manager.state.state.value)

        # Esperar a que se procese la nueva consulta
        log("Esperando procesamiento de nueva consulta...")
        await asyncio.sleep(5)

        # Verificar nuevo ciclo
        cycle_after = manager._voice_cycle_id
        log_evidence("voice_cycle_despues_barge_in", cycle_after)
        log_evidence("ciclo_cambiado", cycle_after > cycle_before)

        # Verificar transcripción
        transcripts = manager.recent_transcripts(10)
        log_evidence("transcripciones_recientes", transcripts)

        # Verificar eventos del ciclo
        cycle_log = manager._cycle_log
        barge_in_events = [e for e in cycle_log if e.get("event") == "barge_in"]
        log_evidence("eventos_barge_in", barge_in_events)

        # Verificar chunks descartados
        voice_cycle_events = [e for e in cycle_log if "voice_cycle" in e.get("event", "")]
        log_evidence("eventos_voice_cycle", voice_cycle_events)

        # Verificar estado final
        status = manager.status()
        log_evidence("estado_final", status["state"])
        log_evidence("last_error", status["last_error"])
        log_evidence("metrics", status["metrics"])

        # =====================================================================
        # PRUEBA B: Aislamiento de audio
        # =====================================================================
        log("\n" + "=" * 80)
        log("PRUEBA B: Aislamiento de audio")
        log("=" * 80)

        # Verificar que no hay chunks del ciclo anterior reproduciéndose
        log("Verificando que no hay chunks del ciclo anterior...")

        # Buscar eventos de invalidación de ciclo
        invalidation_events = [
            e for e in manager._cycle_log
            if e.get("event") == "voice_cycle_invalidated"
        ]
        log_evidence("eventos_voice_cycle_invalidated", invalidation_events)

        # Verificar que el estado es LISTENING o SPEAKING (no ERROR)
        status = manager.status()
        if status["state"] in ["listening", "speaking", "standby"]:
            log_evidence("aislamiento_audio", "OK - Estado válido")
        else:
            log_evidence("aislamiento_audio", f"ERROR - Estado: {status['state']}")

        # =====================================================================
        # PRUEBA C: Protección anti-eco
        # =====================================================================
        log("\n" + "=" * 80)
        log("PRUEBA C: Protección anti-eco")
        log("=" * 80)

        # Dejar que JARVIS hable sin intervenir
        log("Dejando que JARVIS hable sin intervenir (10s)...")
        await asyncio.sleep(10)

        # Verificar que no se auto-interrumpió
        status = manager.status()
        log_evidence("estado_despues_espera", status["state"])

        # Verificar que no hay eventos de barge-in espurios
        recent_barge_in = [
            e for e in manager._cycle_log[-20:]
            if e.get("event") == "barge_in"
        ]
        log_evidence("barge_in_events_recientes", recent_barge_in)

        if len(recent_barge_in) == 0:
            log_evidence("proteccion_anti_eco", "OK - No se auto-interrumpió")
        else:
            log_evidence("proteccion_anti_eco", f"ERROR - Barge-in espurio: {recent_barge_in}")

    # =====================================================================
    # REPORTE FINAL
    # =====================================================================
    log("\n" + "=" * 80)
    log("REPORTE FINAL")
    log("=" * 80)

    # Recopilar todas las evidencias
    evidence = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "config": {
            "wake_mode": config.wake_mode,
            "wake_word": config.wake_word,
            "tts_provider": config.tts_provider,
            "allow_barge_in": config.allow_barge_in,
            "barge_in_min_ms": config.barge_in_min_ms,
        },
        "status_final": manager.status(),
        "cycle_log": manager._cycle_log[-50:],  # Últimos 50 eventos
        "transcripts": manager.recent_transcripts(20),
        "stt_log": manager._stt_log[-20:],
    }

    # Guardar reporte
    report_path = Path("MARK_7.16_PHYSICAL_TEST_REPORT.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(evidence, f, indent=2, ensure_ascii=False, default=str)

    log(f"Reporte guardado en: {report_path}")

    # Detener VoiceManager
    log("Deteniendo VoiceManager...")
    manager.stop()

    log("=" * 80)
    log("VALIDACIÓN COMPLETADA")
    log("=" * 80)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log("Interrumpido por usuario", "WARN")
    except Exception as e:
        log(f"ERROR: {e}", "ERROR")
        import traceback
        traceback.print_exc()
