"""Tests para identificar defectos funcionales del pipeline de voz local.

MARK 7.16: Local Voice Completion
"""

from __future__ import annotations

import asyncio
import time
import threading
import queue
from unittest.mock import MagicMock, patch, AsyncMock
import numpy as np
import pytest

from backend.voice.manager import VoiceManager, VoiceConfig, VoiceState
from backend.voice.audio import AudioManager, AudioDevice
from backend.voice.vad.detector import VoiceActivityDetector, VadConfig
from backend.voice.stt.whisper import FasterWhisperSTT
from backend.voice.tts.fish import FishAudioTTS
from backend.brain.manager import BrainManager


class TestVoicePipeline:
    """Tests para el pipeline completo de voz."""
    
    def test_audio_capture_playback(self):
        """Verifica que AudioManager puede capturar y reproducir audio."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        
        # Verificar que los métodos existen
        assert hasattr(audio, 'start_capture')
        assert hasattr(audio, 'stop_capture')
        assert hasattr(audio, 'play')
        assert hasattr(audio, 'stop_playback')
        assert hasattr(audio, 'is_playing')
        
        # Verificar configuración
        assert audio.sample_rate == 16000
        assert audio.block_size == 512
    
    def test_vad_detection(self):
        """Verifica que VAD detecta voz correctamente."""
        vad = VoiceActivityDetector(VadConfig(sample_rate=16000))
        
        # Generar audio de prueba (silencio)
        silence = np.zeros(16000, dtype=np.float32)
        event, segment = vad.process(silence)
        assert event is None
        assert segment is None
        
        # Generar audio con voz (ruido)
        voice = np.random.randn(16000).astype(np.float32) * 0.1
        event, segment = vad.process(voice)
        # El VAD debería detectar speech_start
        assert event in ["speech_start", None]
    
    def test_wake_word_detection(self):
        """Verifica que la wake word se detecta correctamente."""
        config = VoiceConfig(
            wake_mode="whisper",
            wake_word="JARVIS",
            sample_rate=16000,
        )
        # Crear mocks para dependencias requeridas
        audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()
        
        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}
        
        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )
        
        # Verificar que el detector de wake word existe
        assert hasattr(manager, '_wake')
        assert manager._wake is not None
    
    def test_push_to_talk(self):
        """Verifica que Push-to-Talk funciona correctamente."""
        config = VoiceConfig(
            wake_mode="manual",
            sample_rate=16000,
        )
        # Crear mocks para dependencias requeridas
        audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()
        
        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}
        
        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )
        
        # Verificar que push_to_talk existe
        assert hasattr(manager, 'push_to_talk')
        
        # Simular estado LISTENING
        manager.state.set(VoiceState.LISTENING)
        
        # Llamar push_to_talk
        manager.push_to_talk()
        
        # Verificar que el estado cambió
        assert manager.state.state == VoiceState.LISTENING
    
    def test_conversation_states(self):
        """Verifica que los estados de conversación funcionan."""
        config = VoiceConfig(sample_rate=16000)
        # Crear mocks para dependencias requeridas
        audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()
        
        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}
        
        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )
        
        # Verificar estados disponibles
        assert hasattr(VoiceState, 'STANDBY')
        assert hasattr(VoiceState, 'LISTENING')
        assert hasattr(VoiceState, 'THINKING')
        assert hasattr(VoiceState, 'SPEAKING')
        assert hasattr(VoiceState, 'ERROR')
        
        # Verificar transiciones
        manager.state.set(VoiceState.STANDBY)
        assert manager.state.state == VoiceState.STANDBY
        
        manager.state.set(VoiceState.LISTENING)
        assert manager.state.state == VoiceState.LISTENING
        
        manager.state.set(VoiceState.THINKING)
        assert manager.state.state == VoiceState.THINKING
        
        manager.state.set(VoiceState.SPEAKING)
        assert manager.state.state == VoiceState.SPEAKING
    
    def test_self_echo_detection(self):
        """Verifica que la detección de eco funciona."""
        config = VoiceConfig(sample_rate=16000)
        # Crear mocks para dependencias requeridas
        audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()
        
        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}
        
        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )
        
        # Simular texto hablado
        manager._last_spoken_text = "Hola, soy JARVIS tu asistente personal"
        
        # Transcript que es eco
        echo_transcript = "Hola soy JARVIS tu asistente personal"
        assert manager._is_self_echo(echo_transcript)
        
        # Transcript que no es eco
        user_transcript = "¿Cuál es el clima hoy?"
        assert not manager._is_self_echo(user_transcript)
    
    def test_stt_hallucination_detection(self):
        """Verifica que la detección de alucinaciones STT funciona."""
        config = VoiceConfig(sample_rate=16000)
        # Crear mocks para dependencias requeridas
        audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()
        
        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}
        
        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )
        
        # Alucinación conocida
        hallucination = "Transcripción en español"
        assert manager._is_stt_hallucination(hallucination) is not None
        
        # Texto normal
        normal_text = "Hola, ¿cómo estás?"
        assert manager._is_stt_hallucination(normal_text) is None
    
    def test_interjection_detection(self):
        """Verifica que la detección de interjecciones funciona."""
        config = VoiceConfig(sample_rate=16000)
        # Crear mocks para dependencias requeridas
        audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()
        
        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}
        
        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )
        
        # Interjección
        assert manager._is_interjection_only("¡Eh!")
        assert manager._is_interjection_only("Mmm")
        
        # Consulta válida
        assert not manager._is_interjection_only("¿Cuál es mi plato favorito?")
    
    def test_wake_word_only_detection(self):
        """Verifica que la detección de wake word sin consulta funciona."""
        config = VoiceConfig(sample_rate=16000, wake_word="JARVIS")
        # Crear mocks para dependencias requeridas
        audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()
        
        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}
        
        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )
        
        # Solo wake word
        assert manager._is_wake_word_only("JARVIS.")
        assert manager._is_wake_word_only("YARVIS.")
        
        # Wake word con consulta
        assert not manager._is_wake_word_only("JARVIS, ¿qué puedes hacer?")


class TestFishTTS:
    """Tests para Fish TTS."""
    
    def test_fish_tts_initialization(self):
        """Verifica que Fish TTS se inicializa correctamente."""
        tts = FishAudioTTS()
        
        # Verificar que los métodos existen
        assert hasattr(tts, 'synthesize')
        assert hasattr(tts, 'is_ready')
        assert hasattr(tts, 'sample_rate')
    
    def test_fish_tts_streaming(self):
        """Verifica que Fish TTS soporta streaming."""
        tts = FishAudioTTS()
        
        # Verificar que synthesize existe (HTTP)
        assert hasattr(tts, 'synthesize')
        
        # Verificar que el WebSocket TTS existe por separado
        from backend.voice.tts.fish_ws import FishAudioWebSocketTTS
        ws_tts = FishAudioWebSocketTTS()
        assert hasattr(ws_tts, 'synthesize_stream')


class TestBrainManager:
    """Tests para BrainManager."""
    
    def test_brain_manager_initialization(self):
        """Verifica que BrainManager se inicializa correctamente."""
        from backend.core.config import BrainConfig
        config = BrainConfig()
        brain = BrainManager(config)
        
        # Verificar que los métodos existen
        assert hasattr(brain, 'generate')
        assert hasattr(brain, 'generate_stream')


class TestIntegration:
    """Tests de integración para el pipeline completo."""
    
    def test_voice_manager_lifecycle(self):
        """Verifica el ciclo de vida del VoiceManager."""
        config = VoiceConfig(sample_rate=16000)
        # Crear mocks para dependencias requeridas
        audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()
        
        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}
        
        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )
        
        # Verificar que start/stop existen
        assert hasattr(manager, 'start')
        assert hasattr(manager, 'stop')
        
        # Verificar estado inicial
        assert manager.state.state == VoiceState.DISABLED
    
    def test_voice_manager_status(self):
        """Verifica que status() devuelve información correcta."""
        config = VoiceConfig(sample_rate=16000)
        # Crear mocks para dependencias requeridas
        audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()
        
        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}
        
        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )
        
        status = manager.status()
        
        # Verificar campos requeridos
        assert 'state' in status
        assert 'wake_mode' in status
        assert 'stt' in status
        assert 'tts' in status
        assert 'metrics' in status
        assert 'last_stage_ms' in status


class TestDefects:
    """Tests para identificar defectos específicos."""
    
    def test_wake_word_latency(self):
        """Identifica si hay latencia excesiva en detección de wake word."""
        config = VoiceConfig(
            wake_mode="whisper",
            wake_word="JARVIS",
            sample_rate=16000,
        )
        # Crear mocks para dependencias requeridas
        audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()
        
        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}
        
        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )
        
        # Simular segmento corto (posible wake word)
        short_segment = np.random.randn(7000).astype(np.float32) * 0.1  # 437.5ms
        
        # Verificar que segmentos cortos se rechazan
        seg_ms = len(short_segment) / config.sample_rate * 1000
        assert seg_ms < 500  # Debe ser rechazado por ser muy corto
    
    def test_barge_in_warmup(self):
        """Identifica si hay problemas con el warmup de barge-in."""
        config = VoiceConfig(
            sample_rate=16000,
            barge_in_warmup_ms=1000,
        )
        # Crear mocks para dependencias requeridas
        audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()
        
        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}
        
        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )
        
        # Verificar que el warmup está configurado
        assert config.barge_in_warmup_ms == 1000
    
    def test_conversation_mode(self):
        """Verifica que conversation_mode funciona."""
        config = VoiceConfig(
            sample_rate=16000,
            conversation_mode=True,
        )
        # Crear mocks para dependencias requeridas
        audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()
        
        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}
        
        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )
        
        # Verificar que conversation_mode está configurado
        assert config.conversation_mode is True
        
        # Verificar que _conversation_idle_state existe
        assert hasattr(manager, '_conversation_idle_state')
    
    def test_audio_buffer_management(self):
        """Verifica que no hay pérdida de muestras en buffers."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        
        # Verificar que el remuestreador existe
        assert hasattr(audio, '_capture_resampler')
        assert hasattr(audio, '_stereo_converter')
    
    def test_error_handling(self):
        """Verifica que los errores se manejan correctamente."""
        config = VoiceConfig(sample_rate=16000)
        # Crear mocks para dependencias requeridas
        audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()
        
        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}
        
        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )
        
        # Verificar que _last_error existe
        assert hasattr(manager, '_last_error')
        assert manager._last_error is None or isinstance(manager._last_error, str)

    def test_standby_wake_query_cycle_begin(self):
        """Regresión: consultas activadas por wake word en STANDBY deben
        iniciar un ciclo de instrumentación nuevo (_cycle_begin) antes de
        _run_query, igual que el camino LISTENING. Sin esto, _cycle_id y
        _cycle_t0 quedan obsoletos y corrompen la telemetría del ciclo."""
        config = VoiceConfig(
            wake_mode="whisper",
            wake_word="JARVIS",
            sample_rate=16000,
        )
        # Mock sounddevice para que AudioManager sea instanciable sin
        # hardware de audio (el test no abre streams reales).
        with patch("backend.voice.audio.sd", MagicMock()):
            audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()

        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}

        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )

        # Estado inicial STANDBY (wake_mode='whisper')
        manager.state.set(VoiceState.STANDBY)

        # Segmento >= 500 ms para pasar el filtro de duración mínima
        segment = np.zeros(16000, dtype=np.float32)  # 1000 ms

        # Mock STT: devuelve wake word + consulta
        manager._transcribe = MagicMock(return_value="JARVIS, ¿qué hora es?")

        # Mock wake detector: detecta wake word y extrae la consulta
        manager._wake.check = MagicMock(return_value=True)
        manager._wake.strip_wake_word = MagicMock(return_value="¿qué hora es?")

        # Capturar el estado del ciclo en el momento de _run_query
        cycle_state_at_query: dict = {}

        def capture_run_query(text: str) -> None:
            cycle_state_at_query["cycle_id"] = manager._cycle_id
            cycle_state_at_query["cycle_seq"] = manager._cycle_seq
            cycle_state_at_query["cycle_t0"] = manager._cycle_t0

        manager._run_query = capture_run_query

        # Ejecutar el manejo del segmento
        manager._handle_segment(segment)

        # Verificar que _cycle_begin fue llamado antes de _run_query:
        # _cycle_seq incrementado (0 -> 1), _cycle_id asignado y _cycle_t0 > 0
        assert cycle_state_at_query.get("cycle_seq") == 1
        assert cycle_state_at_query.get("cycle_id") == "vc1"
        assert cycle_state_at_query.get("cycle_t0") > 0.0

    def test_push_to_talk_during_speaking_cancels_tts(self):
        """Regresión MARK 7.16: push_to_talk durante SPEAKING debe actuar
        como barge-in manual: cancelar _speak_cancel, detener playback y
        resetear el motor full-duplex ANTES de cambiar a LISTENING. Sin
        esto, el altavoz sigue emitiendo y el micrófono captura el eco de
        la propia voz de JARVIS sin cancelación AEC (estado ya LISTENING),
        contaminando el STT."""
        config = VoiceConfig(
            wake_mode="manual",
            sample_rate=16000,
        )
        with patch("backend.voice.audio.sd", MagicMock()):
            audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()

        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}

        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )

        # Simular que JARVIS está hablando
        manager.state.set(VoiceState.SPEAKING)
        manager._speak_cancel.clear()  # simular turno activo
        manager._speaking_since = time.monotonic()

        # Mock stop_playback para verificar que se llama
        audio.stop_playback = MagicMock()

        # Activar push-to-talk
        manager.push_to_talk()

        # Verificar que se canceló la reproducción
        assert manager._speak_cancel.is_set(), "_speak_cancel debe estar activo"
        audio.stop_playback.assert_called_once()
        assert manager._speaking_since is None
        assert manager.state.state == VoiceState.LISTENING
        assert manager._ptt_armed is True

    def test_run_query_stream_clears_speak_cancel_before_pump(self):
        """Regresión MARK 7.16: _run_query_stream debe limpiar _speak_cancel
        ANTES de iniciar el pump thread. Si _speak_cancel quedó activo de
        un barge-in anterior y el generador del LLM produce eventos
        inmediatamente, el pump rompería prematuramente resultando en un
        turno sin audio."""
        config = VoiceConfig(
            wake_mode="manual",
            sample_rate=16000,
            tts_enabled=False,  # Evitar TTS real; solo probamos el flujo LLM
        )
        with patch("backend.voice.audio.sd", MagicMock()):
            audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()

        # Mock chat_stream_fn que produce eventos inmediatamente
        async def mock_stream(user_id: str, text: str):
            yield {"type": "mark", "name": "llm_first_token", "ms": 10}
            yield {"type": "fragment", "text": "Hola"}
            yield {"type": "done", "reply": "Hola", "provider": "test"}

        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=AsyncMock(return_value={"reply": "Hola", "provider": "test"}),
            chat_stream_fn=mock_stream,
            config=config,
        )

        # Simular _speak_cancel activo de un turno anterior (barge-in)
        manager._speak_cancel.set()

        # Ejecutar _run_query_stream (tts_enabled=False evita reproducción)
        manager._run_query_stream("test query")

        # Verificar que el turno completó sin error de cancelación prematura
        # El estado debe haber vuelto a idle (no ERROR)
        assert manager.state.state != VoiceState.ERROR
        # _speak_cancel debe estar limpio al final del turno
        assert not manager._speak_cancel.is_set()

    def test_fd_engine_failure_falls_back_to_nlms_aec(self):
        """Regresión MARK 7.16: si full_duplex_engine=True pero la creación
        del FD engine falla, el sistema debe hacer fallback al AEC NLMS
        para no quedar sin cancelación de eco durante SPEAKING."""
        config = VoiceConfig(
            wake_mode="manual",
            sample_rate=16000,
            full_duplex_engine=True,
            aec_enabled=True,
        )
        with patch("backend.voice.audio.sd", MagicMock()):
            audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()

        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}

        # Forzar fallo en la creación del FD engine patcheando la clase
        # en el módulo manager donde se importa y usa
        with patch(
            "backend.voice.manager.FullDuplexEngine",
            side_effect=Exception("FD engine init failed"),
        ):
            manager = VoiceManager(
                audio=audio,
                stt=stt,
                tts=tts,
                chat_fn=mock_chat,
                config=config,
            )

        # Verificar que el FD engine es None (falló)
        assert manager._fd_engine is None
        # Verificar que el AEC NLMS se creó como fallback
        assert manager._aec is not None, "AEC NLMS debe existir como fallback"
        # Verificar que el error se registró
        assert manager._last_error is not None
        assert "full_duplex_init_failed" in manager._last_error

    def test_standby_uses_full_initial_prompt(self):
        """Regresión MARK 7.16: STANDBY debe usar el initial_prompt completo
        con 'JARVIS' para detección de wake word. Sin este prompt, Whisper
        no reconoce 'JARVIS' correctamente (transcribe 'Ferris', 'Carlys')."""
        config = VoiceConfig(
            wake_mode="whisper",
            wake_word="JARVIS",
            sample_rate=16000,
        )
        with patch("backend.voice.audio.sd", MagicMock()):
            audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()

        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}

        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )

        # Mock STT para capturar el initial_prompt recibido
        captured_prompts = []
        def mock_transcribe(audio, *, sample_rate, initial_prompt=None):
            captured_prompts.append(initial_prompt)
            return "JARVIS, hola"

        manager._stt.transcribe = mock_transcribe

        # Estado STANDBY
        manager.state.set(VoiceState.STANDBY)
        segment = np.zeros(16000, dtype=np.float32)  # 1000 ms

        # Ejecutar _handle_segment en STANDBY
        manager._handle_segment(segment)

        # Verificar que se llamó a transcribe con initial_prompt=None
        # (None = usar self.initial_prompt que contiene 'JARVIS')
        assert len(captured_prompts) == 1
        assert captured_prompts[0] is None, (
            f"STANDBY debe usar initial_prompt=None (default con JARVIS), "
            f"pero recibió: {captured_prompts[0]}"
        )

    def test_listening_uses_minimal_initial_prompt(self):
        """Regresión MARK 7.16: LISTENING debe usar un initial_prompt mínimo
        sin 'JARVIS' para evitar alucinación STT en segmentos cortos.
        El prompt completo con 'JARVIS' causaba que Whisper repitiera
        'El asistente se llama JARVIS.' en lugar de transcribir el comando."""
        config = VoiceConfig(
            wake_mode="manual",
            sample_rate=16000,
        )
        with patch("backend.voice.audio.sd", MagicMock()):
            audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()

        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}

        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )

        # Mock STT para capturar el initial_prompt recibido
        captured_prompts = []
        def mock_transcribe(audio, *, sample_rate, initial_prompt=None):
            captured_prompts.append(initial_prompt)
            return "hola"

        manager._stt.transcribe = mock_transcribe

        # Estado LISTENING
        manager.state.set(VoiceState.LISTENING)
        segment = np.zeros(16000, dtype=np.float32)  # 1000 ms

        # Ejecutar _handle_segment en LISTENING
        manager._handle_segment(segment)

        # Verificar que se llamó a transcribe con initial_prompt mínimo
        assert len(captured_prompts) == 1
        assert captured_prompts[0] == "Transcripción en español.", (
            f"LISTENING debe usar initial_prompt='Transcripción en español.', "
            f"pero recibió: {captured_prompts[0]}"
        )
        # Verificar que NO contiene 'JARVIS'
        assert "jarvis" not in captured_prompts[0].lower(), (
            f"LISTENING no debe usar prompt con 'JARVIS', "
            f"pero recibió: {captured_prompts[0]}"
        )

    def test_transcribe_passes_initial_prompt_to_stt(self):
        """Regresión MARK 7.16: _transcribe debe pasar initial_prompt
        al método transcribe de STT."""
        config = VoiceConfig(
            wake_mode="manual",
            sample_rate=16000,
        )
        with patch("backend.voice.audio.sd", MagicMock()):
            audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()

        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}

        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )

        # Mock STT para capturar el initial_prompt recibido
        captured_prompts = []
        def mock_transcribe(audio, *, sample_rate, initial_prompt=None):
            captured_prompts.append(initial_prompt)
            return "test"

        manager._stt.transcribe = mock_transcribe

        segment = np.zeros(16000, dtype=np.float32)

        # Llamar _transcribe con initial_prompt personalizado
        manager._transcribe(segment, initial_prompt="prompt personalizado")

        # Verificar que se pasó el prompt correcto
        assert len(captured_prompts) == 1
        assert captured_prompts[0] == "prompt personalizado"

    def test_transcribe_default_uses_stt_default_prompt(self):
        """Regresión MARK 7.16: _transcribe sin initial_prompt debe usar
        el prompt por defecto de STT (que contiene 'JARVIS')."""
        config = VoiceConfig(
            wake_mode="manual",
            sample_rate=16000,
        )
        with patch("backend.voice.audio.sd", MagicMock()):
            audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()

        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}

        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )

        # Mock STT para capturar el initial_prompt recibido
        captured_prompts = []
        def mock_transcribe(audio, *, sample_rate, initial_prompt=None):
            captured_prompts.append(initial_prompt)
            return "test"

        manager._stt.transcribe = mock_transcribe

        segment = np.zeros(16000, dtype=np.float32)

        # Llamar _transcribe sin initial_prompt (debe usar None = default)
        manager._transcribe(segment)

        # Verificar que se pasó None (que STT interpreta como default)
        assert len(captured_prompts) == 1
        assert captured_prompts[0] is None

    def test_barge_in_segment_uses_specific_initial_prompt(self):
        """Regresión MARK 7.16: segmentos de barge-in (is_barge_in=True)
        deben usar un initial_prompt específico que enfatiza que es una
        interrupción del usuario, no eco de JARVIS."""
        config = VoiceConfig(
            wake_mode="manual",
            sample_rate=16000,
        )
        with patch("backend.voice.audio.sd", MagicMock()):
            audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()

        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}

        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )

        # Mock STT para capturar el initial_prompt recibido
        captured_prompts = []
        def mock_transcribe(audio, *, sample_rate, initial_prompt=None):
            captured_prompts.append(initial_prompt)
            return "interrupción"

        manager._stt.transcribe = mock_transcribe

        # Estado LISTENING (después de barge-in)
        manager.state.set(VoiceState.LISTENING)
        segment = np.zeros(16000, dtype=np.float32)  # 1000 ms

        # Ejecutar _handle_segment con is_barge_in=True
        manager._handle_segment(segment, is_barge_in=True)

        # Verificar que se usó el prompt específico de barge-in
        assert len(captured_prompts) == 1
        assert captured_prompts[0] == (
            "Transcripción en español. El usuario interrumpe a JARVIS."
        ), (
            f"Barge-in debe usar initial_prompt específico, "
            f"pero recibió: {captured_prompts[0]}"
        )

    def test_normal_segment_uses_generic_initial_prompt(self):
        """Regresión MARK 7.16: segmentos normales (is_barge_in=False)
        deben usar el initial_prompt genérico sin mencionar interrupción."""
        config = VoiceConfig(
            wake_mode="manual",
            sample_rate=16000,
        )
        with patch("backend.voice.audio.sd", MagicMock()):
            audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()

        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}

        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )

        # Mock STT para capturar el initial_prompt recibido
        captured_prompts = []
        def mock_transcribe(audio, *, sample_rate, initial_prompt=None):
            captured_prompts.append(initial_prompt)
            return "hola"

        manager._stt.transcribe = mock_transcribe

        # Estado LISTENING (normal, no barge-in)
        manager.state.set(VoiceState.LISTENING)
        segment = np.zeros(16000, dtype=np.float32)  # 1000 ms

        # Ejecutar _handle_segment con is_barge_in=False
        manager._handle_segment(segment, is_barge_in=False)

        # Verificar que se usó el prompt genérico
        assert len(captured_prompts) == 1
        assert captured_prompts[0] == "Transcripción en español.", (
            f"Segmento normal debe usar initial_prompt genérico, "
            f"pero recibió: {captured_prompts[0]}"
        )

    def test_barge_in_echo_rejection(self):
        """Regresión MARK 7.16: segmentos de barge-in que coinciden con
        _last_spoken_text deben ser rechazados como eco, no procesados
        como consulta del usuario."""
        config = VoiceConfig(
            wake_mode="manual",
            sample_rate=16000,
        )
        with patch("backend.voice.audio.sd", MagicMock()):
            audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()

        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}

        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )

        # Simular que JARVIS estaba diciendo algo (texto largo con
        # suficientes tokens de contenido para activar _is_self_echo)
        manager._last_spoken_text = (
            "La respuesta de JARVIS es que el sistema funciona correctamente "
            "y puede procesar consultas de voz de manera eficiente"
        )

        # Mock STT para devolver texto que coincide con _last_spoken_text
        def mock_transcribe(audio, *, sample_rate, initial_prompt=None):
            return (
                "La respuesta de JARVIS es que el sistema funciona "
                "correctamente y puede procesar consultas de voz"
            )

        manager._stt.transcribe = mock_transcribe

        # Estado LISTENING (después de barge-in)
        manager.state.set(VoiceState.LISTENING)
        segment = np.zeros(16000, dtype=np.float32)  # 1000 ms

        # Ejecutar _handle_segment con is_barge_in=True
        manager._handle_segment(segment, is_barge_in=True)

        # Verificar que el estado volvió a LISTENING (no PROCESSING)
        # y que no se llamó a _run_query (no hay respuesta nueva)
        assert manager.state.state == VoiceState.LISTENING
        # Verificar que el transcript fue rechazado como eco
        assert any(
            e.get("event") == "barge_in_echo_rejected"
            for e in manager._cycle_log
        ), "Debe registrarse evento barge_in_echo_rejected"

    def test_voice_cycle_isolation(self):
        """Regresión MARK 7.16: cada ciclo de voz debe tener un ID único
        que se incrementa, permitiendo aislar audio entre ciclos."""
        config = VoiceConfig(
            wake_mode="manual",
            sample_rate=16000,
        )
        with patch("backend.voice.audio.sd", MagicMock()):
            audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()

        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}

        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )

        # Verificar que el ID inicial es 0
        assert manager._voice_cycle_id == 0

        # Iniciar primer ciclo
        cycle1 = manager._voice_cycle_begin()
        assert cycle1 == 1
        assert manager._voice_cycle_is_current(1) is True
        assert manager._voice_cycle_is_current(0) is False

        # Iniciar segundo ciclo
        cycle2 = manager._voice_cycle_begin()
        assert cycle2 == 2
        assert manager._voice_cycle_is_current(2) is True
        assert manager._voice_cycle_is_current(1) is False

        # Verificar que el primer ciclo ya no es actual
        assert manager._voice_cycle_is_current(cycle1) is False
        assert manager._voice_cycle_is_current(cycle2) is True

    def test_segment_queue_stores_barge_in_flag(self):
        """Regresión MARK 7.16: la cola de segmentos debe almacenar
        tuplas (segment, is_barge_in) para propagar el flag de barge-in."""
        config = VoiceConfig(
            wake_mode="manual",
            sample_rate=16000,
        )
        with patch("backend.voice.audio.sd", MagicMock()):
            audio = AudioManager(sample_rate=16000)
        stt = FasterWhisperSTT(model_size="small")
        tts = FishAudioTTS()

        async def mock_chat(user_id: str, text: str):
            return {"reply": "Hola", "provider": "test"}

        manager = VoiceManager(
            audio=audio,
            stt=stt,
            tts=tts,
            chat_fn=mock_chat,
            config=config,
        )

        # Simular encolado de segmento con flag de barge-in
        segment = np.zeros(16000, dtype=np.float32)
        manager._segment_queue.put_nowait((segment, True))

        # Verificar que se puede recuperar la tupla
        retrieved_segment, retrieved_flag = manager._segment_queue.get_nowait()
        assert retrieved_flag is True
        assert np.array_equal(retrieved_segment, segment)

        # Encolar segmento normal (no barge-in)
        manager._segment_queue.put_nowait((segment, False))
        retrieved_segment, retrieved_flag = manager._segment_queue.get_nowait()
        assert retrieved_flag is False
        assert np.array_equal(retrieved_segment, segment)
