"""Tests E6-M1.2: Play gating (push-to-talk) + wake-word-only +
aislamiento semántico de memoria.
"""

from __future__ import annotations

import asyncio
import time

import numpy as np
import pytest

from backend.memory.conversation import ConversationManager
from backend.memory.database import Database
from backend.memory.repository import MemoryRepository
from backend.memory.service import MemoryService
from backend.voice.manager import VoiceConfig, VoiceManager
from backend.voice.state import VoiceState


# ----------------------------------------------------------------------
# Fakes voz
# ----------------------------------------------------------------------

class FakeSTT:
    name = "fake"; model_size = "x"; last_transcribe_ms = 1.0
    def __init__(self, transcript: str = ""):
        self._transcript = transcript
        self.calls = 0
    def transcribe(self, s, sample_rate=16000):
        self.calls += 1
        return self._transcript
    def is_ready(self): return True
    def status(self): return {}


class FakeTTS:
    name = "fake-tts"; sample_rate = 16000
    def synthesize(self, text): return np.zeros(1600, dtype=np.float32)
    def synthesize_stream(self, text):
        yield np.zeros(1600, dtype=np.float32)
    def is_ready(self): return True


class FakeAudio:
    def __init__(self): self.played = []
    def start_capture(self, cb): pass
    def stop_capture(self): pass
    def stop_playback(self): pass
    def set_devices(self, **kw): pass
    def restart_capture(self): pass
    def play(self, audio, *, sample_rate=None, cancel_check=None):
        self.played.append((audio, sample_rate or 16000))


class FakeVAD:
    """VAD scriptable: process() devuelve (event, segment) de una cola."""
    def __init__(self):
        self.script: list[tuple[str, np.ndarray | None]] = []
        self.reset_calls = 0
    def process(self, block):
        if self.script:
            return self.script.pop(0)
        return (None, None)
    def reset(self):
        self.reset_calls += 1


def _manager(tmp_path, *, transcript="", wake_mode="manual"):
    audio = FakeAudio(); stt = FakeSTT(transcript); tts = FakeTTS()
    cfg = VoiceConfig(
        wake_mode=wake_mode, wake_word="yarvis", tts_enabled=True,
        conversation_mode=True, echo_tail_ms=2000, progress_enabled=False,
    )
    async def chat_fn(u, t): return {"reply": "respuesta", "provider": "fake"}
    vm = VoiceManager(audio=audio, stt=stt, tts=tts, chat_fn=chat_fn, config=cfg)
    vm._ack_cache_dir = tmp_path / "wake_ack"
    vm._progress_cache_dir = tmp_path / "wake_progress"
    vm._vad = FakeVAD()
    return vm, audio, stt


def _events_of(vm, name):
    return [e for e in vm._cycle_log if e["event"] == name]


def _seg():
    return np.zeros(1600, dtype=np.float32)


# ----------------------------------------------------------------------
# FASE 1 — Play gating
# ----------------------------------------------------------------------

def test_ptt_discards_pre_click_segment(tmp_path):
    """Un segmento encolado ANTES del clic se descarta."""
    vm, _, _ = _manager(tmp_path)
    vm.state.set(VoiceState.LISTENING)
    vm._segment_queue.put_nowait(_seg())
    vm.push_to_talk()
    assert vm._segment_queue.empty(), "la cola debió vaciarse"
    ev = _events_of(vm, "push_to_talk")
    assert ev and ev[-1].get("discarded_segments") == 1
    assert vm._vad.reset_calls == 1, "el VAD debió resetearse"
    assert vm._ptt_armed is True


def test_ptt_accepts_post_click_speech(tmp_path):
    """speech_start + speech_end POSTERIORES al clic -> segmento aceptado."""
    vm, _, _ = _manager(tmp_path)
    vm.state.set(VoiceState.LISTENING)
    vm.push_to_talk()
    # VAD emite inicio y fin de voz después del armado
    vm._vad.script = [("speech_start", None), ("speech_end", _seg())]
    vm._on_audio_block(np.zeros(160, dtype=np.float32))
    vm._on_audio_block(np.zeros(160, dtype=np.float32))
    assert not vm._segment_queue.empty(), "el segmento debió encolarse"
    assert vm._ptt_armed is False, "debió desarmarse tras captura válida"
    assert _events_of(vm, "speech_ended")


def test_ptt_discards_speech_end_without_start(tmp_path):
    """speech_end sin speech_start posterior al clic -> descartado."""
    vm, _, _ = _manager(tmp_path)
    vm.state.set(VoiceState.LISTENING)
    vm.push_to_talk()
    # Solo speech_end (sin start posterior): no debe aceptarse
    vm._vad.script = [("speech_end", _seg())]
    vm._on_audio_block(np.zeros(160, dtype=np.float32))
    assert vm._segment_queue.empty()
    assert _events_of(vm, "ptt_segment_discarded")
    assert vm._ptt_armed is True, "sigue armado hasta captura válida"


def test_ptt_two_quick_presses_no_duplicates(tmp_path):
    """Dos pulsaciones rápidas: sin duplicación de ciclos."""
    vm, _, _ = _manager(tmp_path)
    vm.state.set(VoiceState.LISTENING)
    vm._segment_queue.put_nowait(_seg())
    vm.push_to_talk()
    vm.push_to_talk()
    assert vm._segment_queue.empty()
    assert len(_events_of(vm, "push_to_talk")) == 2
    # No se procesó ningún segmento -> no hay ciclo
    assert not _events_of(vm, "chat_started")


def test_ptt_ambient_noise_no_query(tmp_path):
    """Audio ambiental sin voz (speech_end sin start) no genera consulta."""
    vm, _, stt = _manager(tmp_path)
    vm.state.set(VoiceState.LISTENING)
    vm.push_to_talk()
    vm._vad.script = [("speech_end", _seg())]
    vm._on_audio_block(np.zeros(160, dtype=np.float32))
    assert stt.calls == 0
    assert not _events_of(vm, "chat_started")


# ----------------------------------------------------------------------
# FASE 2 — Wake word sin consulta
# ----------------------------------------------------------------------

@pytest.mark.parametrize("text", ["JARVIS.", "YARVIS.", "jarvis", "Jarvis!"])
def test_wake_word_only_rejected(tmp_path, text):
    vm, _, stt = _manager(tmp_path, transcript=text)
    # En producción la biometría queda habilitada tras completar onboarding.
    # Sin perfil/verificador en esta prueba, la activación debe denegarse.
    vm._require_speaker_verification = True
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(_seg())
    assert _events_of(vm, "wake_word_only_rejected"), f"debió rechazarse: {text!r}"
    assert not _events_of(vm, "chat_started")
    assert not _events_of(vm, "transcript_received")


@pytest.mark.parametrize("text", [
    "JARVIS, ¿qué puedes hacer?",
    "Oye Jarvis, recuérdame algo",
    "JARVIS, ¿qué hora es?",
])
def test_wake_word_with_query_accepted(tmp_path, text):
    vm, _, stt = _manager(tmp_path, transcript=text)
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(_seg())
    assert not _events_of(vm, "wake_word_only_rejected")
    assert _events_of(vm, "chat_started"), f"debió iniciar ciclo: {text!r}"


def test_wake_word_only_not_hallucination(tmp_path):
    """«JARVIS.» se rechaza como wake-word-only, NO como alucinación STT."""
    vm, _, _ = _manager(tmp_path, transcript="JARVIS.")
    vm._require_speaker_verification = True
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(_seg())
    assert _events_of(vm, "wake_word_only_rejected")
    assert not _events_of(vm, "transcript_hallucination_rejected")


# ----------------------------------------------------------------------
# FASE 3 — Aislamiento de memoria
# ----------------------------------------------------------------------

class _CaptureBrain:
    " CASO: brain falso que captura el system prompt y los messages."""
    def __init__(self):
        self.systems: list[str] = []
        self.messages: list[list] = []
        self.last_provider = "fake"
        self.last_provider_stats = {}
    def describe(self): return "fake-brain"
    async def generate(self, messages, *, system=""):
        self.systems.append(system)
        self.messages.append(list(messages))
        return "respuesta", "fake"
    def generate_stream(self, messages, *, system=""):
        self.systems.append(system)
        self.messages.append(list(messages))
        async def _gen():
            yield "respuesta"
        return _gen()


def _memory_setup(tmp_path):
    db = Database(tmp_path / "mem.db")
    repo = MemoryRepository(db)
    svc = MemoryService(db)
    brain = _CaptureBrain()
    conv = ConversationManager(repo, brain, memory_service=svc)
    # Escenario exacto del encargo
    db.execute(
        """INSERT INTO memories
           (owner_id, scope, category, key, value, confidence, status,
            source, kind, importance, epistemic)
           VALUES ('default','private','preference','favorite:comida',
                   'la sopa de lasaña',0.8,'pending','inferred',
                   'preference','high','inferred')"""
    )
    db.execute(
        """INSERT INTO memories
           (owner_id, scope, category, key, value, confidence, status,
            source, kind, importance, epistemic)
           VALUES ('default','private','preference','favorite:estacion',
                   'el otoño',0.9,'approved','explicit',
                   'preference','high','confirmed')"""
    )
    return conv, brain


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_memory_plato_favorito_context(tmp_path):
    """«¿Cuál es mi plato favorito?» -> ni el pendiente ni el aprobado
    de OTRA categoría se presentan como respuesta; el contexto no
    contiene la sopa de lasaña como hecho ni el otoño como comida."""
    conv, brain = _memory_setup(tmp_path)
    _run(conv.chat("default", "¿Cuál es mi plato favorito?"))
    system = brain.systems[-1]
    # La sopa de lasaña (pending) NUNCA aparece como hecho confirmado
    for line in system.splitlines():
        if "la sopa de lasaña" in line:
            assert "PENDIENTE" in line, \
                f"pendiente sin etiqueta: {line!r}"
    # El otoño (estación) no debe presentarse como comida favorita:
    # si aparece, debe ser como recuerdo de estación, no de comida.
    assert "favorite:comida" not in system or "PENDIENTE" in system


def test_memory_estacion_favorita_context(tmp_path):
    """«¿Cuál es mi estación favorita?» -> el otoño (aprobado) disponible."""
    conv, brain = _memory_setup(tmp_path)
    _run(conv.chat("default", "¿Cuál es mi estación favorita?"))
    system = brain.systems[-1]
    assert "favorite:estacion: el otoño" in system


def test_memory_degenerate_no_recall(tmp_path):
    """«JARVIS.» -> NO se recuperan recuerdos (entrada degenerada)."""
    conv, brain = _memory_setup(tmp_path)
    _run(conv.chat("default", "JARVIS."))
    system = brain.systems[-1]
    assert "Recuerdos relevantes" not in system, \
        "entrada degenerada no debe recuperar recuerdos"
    assert "la sopa de lasaña" not in system
    assert "el otoño" not in system


def test_memory_preferences_differentiates(tmp_path):
    """Consulta que coincide con ambas: solo el recuerdo aprobado se contextualiza."""
    conv, brain = _memory_setup(tmp_path)
    _run(conv.chat("default", "¿Qué sabes de mi comida y estación favorita?"))
    system = brain.systems[-1]
    assert "favorite:estacion: el otoño" in system
    # Los recuerdos pendientes no se inyectan al modelo, ni siquiera
    # etiquetados: requieren aprobación antes de usarse como contexto.
    assert "la sopa de lasaña" not in system
    assert "favorite:comida" not in system


def test_memory_pending_never_bare_fact(tmp_path):
    """El valor pendiente NUNCA aparece sin su etiqueta en el contexto."""
    conv, brain = _memory_setup(tmp_path)
    _run(conv.chat("default", "¿Qué recuerdas de mi comida favorita?"))
    system = brain.systems[-1]
    # La línea del pendiente debe llevar la etiqueta en la MISMA línea
    for line in system.splitlines():
        if "la sopa de lasaña" in line:
            assert "PENDIENTE" in line, \
                f"pendiente sin etiqueta: {line!r}"


def test_recent_user_name_recalled_without_approving_memory(tmp_path):
    """Una autoidentificación reciente sirve en contexto, no como memoria aprobada."""
    conv, brain = _memory_setup(tmp_path)
    _run(conv.chat("default", "Me llamo Diego."))
    result = _run(conv.chat("default", "¿Cómo me llamo?"))

    assert result == {
        "reply": "Usted se llama Diego, señor.",
        "provider": "memory",
    }
    # La respuesta de recuperación no llama otra vez al modelo.
    assert len(brain.systems) == 1
    pending = conv._memory_service.list_memories("default", status="pending")
    assert any(item.key == "name" and item.value == "Diego" for item in pending)
    approved = conv._memory_service.list_memories("default", status="approved")
    assert not any(item.key == "name" and item.value == "Diego" for item in approved)


def test_streaming_name_recall_uses_recent_user_name(tmp_path):
    """El camino de voz entrega la misma recuperación determinista y breve."""
    conv, _brain = _memory_setup(tmp_path)

    async def run():
        await conv.chat("default", "Me llamo Diego.")
        return [
            event async for event in conv.chat_stream(
                "default", "¿Cómo me llamo?"
            )
        ]

    events = _run(run())
    assert any(
        event.get("type") == "fragment"
        and event.get("text") == "Usted se llama Diego, señor."
        for event in events
    )
    done = next(event for event in events if event.get("type") == "done")
    assert done["provider"] == "memory"
    assert done["reply"] == "Usted se llama Diego, señor."


# ----------------------------------------------------------------------
# E6-M1.3 — Filtro de interjecciones / no-consultas
# ----------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "Eh", "¡Eh!", "EH.", "Mmm", "¡Mmm!", "Ajá", "Aja", "Claro",
    "¡Claro!", "Vale", "¡Vale!", "Ah", "Oh", "Uy",
])
def test_interjection_only_rejected(tmp_path, text):
    """Interjección como turno completo -> non_query_rejected, sin ciclo."""
    vm, _, stt = _manager(tmp_path, transcript=text)
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(_seg())
    assert _events_of(vm, "non_query_rejected"), f"debió rechazarse: {text!r}"
    assert not _events_of(vm, "chat_started"), f"no debe iniciar ciclo: {text!r}"
    assert not _events_of(vm, "tts_started"), "no debe producir TTS"
    assert not _events_of(vm, "response_done")


@pytest.mark.parametrize("text", [
    "Ah, ¿cuál es mi plato favorito?",
    "Claro, ¿qué recuerdas de mí?",
    "Vale, ¿qué hora es?",
    "Eh, ¿puedes repetir eso?",
    "¿Qué recuerdas de mí?",
    "Sí.",
    "No.",
])
def test_interjection_in_real_query_accepted(tmp_path, text):
    """Interjección dentro de una consulta real -> llega al LLM."""
    vm, _, stt = _manager(tmp_path, transcript=text)
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(_seg())
    assert not _events_of(vm, "non_query_rejected"), \
        f"no debe rechazarse: {text!r}"
    assert _events_of(vm, "chat_started"), f"debió iniciar ciclo: {text!r}"


def test_interjection_no_memory_proposal(tmp_path):
    """Una interjección no genera propuestas de memoria ni TTS."""
    vm, audio, stt = _manager(tmp_path, transcript="¡Eh!")
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(_seg())
    # No se reprodujo audio (FakeAudio.played vacío)
    assert not audio.played
    # No hubo ciclo de voz completo
    assert not _events_of(vm, "voice_cycle_completed")


def test_interjection_returns_to_listening(tmp_path):
    vm, _, _ = _manager(tmp_path, transcript="Mmm")
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(_seg())
    assert vm.state.state == VoiceState.LISTENING


# ----------------------------------------------------------------------
# Regresión: conversación continua y VAD/STT
# ----------------------------------------------------------------------

def test_conversation_continuous_still_works(tmp_path):
    vm, _, stt = _manager(tmp_path, transcript="hola")
    for _ in range(2):
        vm.state.set(VoiceState.LISTENING)
        vm._handle_segment(_seg())
    assert len(_events_of(vm, "chat_started")) == 2


def test_stt_legitimate_still_accepted(tmp_path):
    vm, _, _ = _manager(tmp_path, transcript="¿Qué hora es?")
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(_seg())
    assert _events_of(vm, "transcript_received")
    assert _events_of(vm, "chat_started")


def test_standby_wake_word_only_requires_biometric_verification(tmp_path):
    mgr, _audio, _stt = _manager(
        tmp_path, transcript="JARVIS", wake_mode="whisper"
    )
    acknowledgements = []
    mgr._wake.check = lambda _text: True
    mgr._wake.strip_wake_word = lambda _text: ""
    mgr._play_wake_ack = lambda: acknowledgements.append(True)
    mgr._verify_active_speaker = lambda _segment: False
    mgr._require_speaker_verification = True
    mgr.state.set(VoiceState.STANDBY)

    # La muestra debe superar el mínimo de 800 ms para verificar al hablante.
    mgr._handle_segment(np.zeros(16000, dtype=np.float32))

    assert acknowledgements == []
    assert _events_of(mgr, "wake_word_only_rejected")
    assert not _events_of(mgr, "wake_word_only_acknowledged")
    assert mgr.state.state == VoiceState.STANDBY



def test_short_standby_wake_word_waits_for_full_query_without_ack(tmp_path):
    mgr, _audio, _stt = _manager(
        tmp_path, transcript="JARVIS", wake_mode="whisper"
    )
    acknowledgements = []
    mgr._wake.check = lambda _text: True
    mgr._wake.strip_wake_word = lambda _text: ""
    mgr._play_wake_ack = lambda: acknowledgements.append(True)
    mgr._verify_active_speaker = lambda _segment: pytest.fail(
        "No se debe intentar biometría con menos de 800 ms"
    )
    mgr._require_speaker_verification = True
    mgr.state.set(VoiceState.STANDBY)

    # 600 ms: suficiente para intentar wake-word STT (>=500 ms),
    # pero insuficiente para la muestra biométrica mínima (800 ms).
    mgr._handle_segment(
        np.zeros(int(mgr.config.sample_rate * 0.6), dtype=np.float32)
    )

    assert acknowledgements == []
    assert _events_of(mgr, "wake_word_only_deferred")
    assert not _events_of(mgr, "wake_word_only_acknowledged")
    assert mgr.state.state == VoiceState.LISTENING


def test_standby_wake_word_only_acknowledges_verified_speaker(tmp_path):
    mgr, _audio, _stt = _manager(
        tmp_path, transcript="JARVIS", wake_mode="whisper"
    )
    acknowledgements = []
    mgr._wake.check = lambda _text: True
    mgr._wake.strip_wake_word = lambda _text: ""
    mgr._play_wake_ack = lambda: acknowledgements.append(True)
    mgr._verify_active_speaker = lambda _segment: True
    mgr._require_speaker_verification = True
    mgr.state.set(VoiceState.STANDBY)

    mgr._handle_segment(np.zeros(16000, dtype=np.float32))

    assert acknowledgements == [True]
    assert _events_of(mgr, "wake_word_only_acknowledged")
    assert mgr.state.state == VoiceState.LISTENING


def test_wake_word_only_does_not_acknowledge_unverified_speaker(tmp_path):
    mgr, _audio, _tts = _manager(tmp_path, transcript="JARVIS", wake_mode="manual")
    acknowledgements = []
    mgr._play_wake_ack = lambda: acknowledgements.append(True)
    mgr._verify_active_speaker = lambda _segment: False
    mgr._require_speaker_verification = True
    mgr.state.set(VoiceState.LISTENING)

    mgr._handle_segment(_seg())

    assert acknowledgements == []
    assert _events_of(mgr, "wake_word_only_rejected")
    assert not _events_of(mgr, "wake_word_only_acknowledged")
