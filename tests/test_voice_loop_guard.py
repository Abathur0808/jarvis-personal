"""Tests del bucle infinito de voz: la respuesta de JARVIS nunca debe
volver como consulta del usuario.

Causa raíz corregida: durante el calentamiento del AEC el eco residual
disparaba un barge-in falso (JARVIS se interrumpía a sí mismo) y su
propia voz se transcribía como consulta -> ciclo infinito. Corrección:
- `barge_in_warmup_ms`: no interrumpir durante la convergencia del AEC.
- Guarda anti-eco: transcript ≈ texto hablado -> se descarta.
"""

from __future__ import annotations

import time

import numpy as np
import pytest

from backend.voice.manager import VoiceConfig, VoiceManager
from backend.voice.state import VoiceState


class FakeSTT:
    name = "fake"; model_size = "x"; last_transcribe_ms = 1.0

    def __init__(self, transcript: str = ""):
        self._transcript = transcript

    def transcribe(self, s, sample_rate=16000):
        return self._transcript

    def is_ready(self):
        return True

    def status(self):
        return {}


class FakeTTS:
    name = "fake-tts"; sample_rate = 16000

    def synthesize(self, text):
        return np.zeros(1600, dtype=np.float32)

    def synthesize_stream(self, text):
        yield np.zeros(1600, dtype=np.float32)

    def is_ready(self):
        return True


class FakeAudio:
    def __init__(self):
        self.played = []
        self.stopped = 0
        self._ref = np.zeros(0, dtype=np.float32)

    def start_capture(self, cb):
        pass

    def stop_capture(self):
        pass

    def stop_playback(self):
        self.stopped += 1

    def set_devices(self, **kw):
        pass

    def restart_capture(self):
        pass

    def play(self, audio, *, sample_rate=None, cancel_check=None):
        self.played.append((audio, sample_rate or 16000))
        self._ref = np.concatenate([self._ref, audio.astype(np.float32)])
        if self._ref.size > 96000:
            self._ref = self._ref[-96000:]

    def playback_reference(self, n):
        if self._ref.size < n:
            return None
        return self._ref[-n:].copy()


def _manager(tmp_path, *, transcript="", warmup_ms=1500, aec_enabled=True,
             echo_tail_ms=1, vad_silence_ms=30):
    audio = FakeAudio()
    stt = FakeSTT(transcript)
    tts = FakeTTS()
    queries: list[str] = []

    async def chat_fn(u, t):
        queries.append(t)
        return {"reply": "respuesta de prueba", "provider": "fake"}

    cfg = VoiceConfig(
        wake_mode="whisper", wake_word="yarvis", tts_enabled=True,
        conversation_mode=True, echo_tail_ms=echo_tail_ms,
        progress_enabled=False, listen_timeout_s=15,
        allow_barge_in=True, aec_enabled=aec_enabled,
        barge_in_min_ms=0, barge_in_warmup_ms=warmup_ms,
        vad_silence_ms=vad_silence_ms, input_gain=1.0,
    )
    vm = VoiceManager(audio=audio, stt=stt, tts=tts, chat_fn=chat_fn, config=cfg)
    vm._ack_cache_dir = tmp_path / "wake_ack"
    vm._progress_cache_dir = tmp_path / "wake_progress"
    return vm, audio, stt, queries


def _events_of(vm, name):
    return [e for e in vm._cycle_log if e["event"] == name]


def _loud_block(amp=0.5, n=512):
    return np.full(n, amp, dtype=np.float32)


def _silence_block(n=512):
    return np.zeros(n, dtype=np.float32)


def _feed_echo(vm, audio, spoken, *, delay=300, gain=0.5, n_blocks=100,
               start=2000):
    """Alimenta bloques de mic con el eco retardado de `spoken`,
    avanzando la referencia de reproducción en sincronía (como el
    callback real del OutputStream)."""
    n = 512
    need = 4096 + n + 64
    for i in range(n_blocks):
        end = start + i * n + n  # fin del bloque de mic en la línea de tiempo
        if end + 10 > len(spoken):
            break
        # Referencia: ventana que TERMINA en el instante actual
        audio._ref = spoken[max(0, end - need):end].copy()
        # Eco: lo que sonó `delay` muestras antes
        mic = gain * spoken[end - n - delay:end - delay].astype(np.float32)
        vm._on_audio_block(mic)


def _echo_blocks(vm, audio, n_blocks, amp=0.5):
    """Compat: eco de la referencia actual (tests simples)."""
    ref = audio._ref
    if ref.size < 4096 + 512:
        return
    delay = 300
    for _ in range(n_blocks):
        tail = ref[-(4096 + 512):]
        mic = np.zeros(512, dtype=np.float32)
        mic[:] = amp * tail[-512 - delay:-delay] if tail.size > 812 else 0.0
        vm._on_audio_block(mic)


# ----------------------------------------------------------------------
# 1. TTS + eco: no genera segunda consulta
# ----------------------------------------------------------------------

def test_tts_echo_does_not_create_second_query(tmp_path):
    """Reproduce una respuesta y alimenta el mic con su eco: no debe
    haber barge-in falso ni segmento procesado."""
    vm, audio, stt, queries = _manager(tmp_path)
    # Señal "hablada" realista (ruido filtrado), 12 s @16 kHz
    rng = np.random.default_rng(7)
    spoken = (rng.standard_normal(16000 * 12) * 0.15).astype(np.float32)
    vm.state.set(VoiceState.SPEAKING)
    # ~6 s de eco continuo (más que el warmup de 1.5 s)
    _feed_echo(vm, audio, spoken, n_blocks=190)
    assert not _events_of(vm, "barge_in"), "eco no debe disparar barge-in"
    assert vm._segment_queue.empty(), "eco no debe encolar segmentos"
    assert queries == [], "el eco no debe generar consultas"
    assert vm.state.state == VoiceState.SPEAKING


def test_warmup_blocks_early_barge_in(tmp_path):
    """Durante el warmup AEC, habla sostenida NO interrumpe (es el eco
    residual); tras el warmup, sí."""
    vm, audio, stt, queries = _manager(tmp_path, warmup_ms=1500, aec_enabled=False)
    audio.play(np.ones(16000, dtype=np.float32) * 0.2, sample_rate=16000)
    vm.state.set(VoiceState.SPEAKING)
    # 1 s de habla sostenida (< warmup): no debe interrumpir
    for _ in range(31):
        vm._on_audio_block(_loud_block())
    assert not _events_of(vm, "barge_in")
    assert vm.state.state == VoiceState.SPEAKING
    # Envejecer el inicio de SPEAKING más allá del warmup
    vm._speaking_since = time.monotonic() - 2.0
    # Cerrar el habla actual (silencio) y empezar una NUEVA: el
    # barge-in exige un speech_start posterior al warmup.
    for _ in range(25):
        vm._on_audio_block(_silence_block())
    for _ in range(31):
        vm._on_audio_block(_loud_block())
    assert _events_of(vm, "barge_in"), "tras warmup el barge-in debe funcionar"
    assert vm.state.state == VoiceState.LISTENING


# ----------------------------------------------------------------------
# 2. 30 s de silencio: nada ocurre
# ----------------------------------------------------------------------

def test_30s_silence_no_queries(tmp_path):
    vm, audio, stt, queries = _manager(tmp_path)
    vm.state.set(VoiceState.LISTENING)
    for _ in range(940):  # ~30 s a 32 ms/bloque
        vm._on_audio_block(_silence_block())
    assert queries == []
    assert vm._segment_queue.empty()


# ----------------------------------------------------------------------
# 3. Respuesta larga: no hay bucle
# ----------------------------------------------------------------------

def test_long_response_no_loop(tmp_path):
    """Una respuesta larga con eco continuo no reinicia el ciclo."""
    vm, audio, stt, queries = _manager(tmp_path)
    rng = np.random.default_rng(11)
    spoken = (rng.standard_normal(16000 * 14) * 0.15).astype(np.float32)
    vm.state.set(VoiceState.SPEAKING)
    _feed_echo(vm, audio, spoken, n_blocks=400)  # ~13 s de eco
    assert not _events_of(vm, "barge_in")
    assert queries == []
    assert vm._segment_queue.empty()


# ----------------------------------------------------------------------
# 4. Intervención humana durante SPEAKING (tras warmup) sigue funcionando
# ----------------------------------------------------------------------

def test_human_barge_in_after_warmup(tmp_path):
    vm, audio, stt, queries = _manager(tmp_path, warmup_ms=100)
    vm.state.set(VoiceState.SPEAKING)
    vm._speaking_since = time.monotonic() - 1.0  # warmup superado
    for _ in range(40):
        vm._on_audio_block(_loud_block())
    assert _events_of(vm, "barge_in")
    assert vm.state.state == VoiceState.LISTENING
    assert audio.stopped >= 1


# ----------------------------------------------------------------------
# 5. Transcripción fantasma / eco de la propia voz
# ----------------------------------------------------------------------

def test_self_echo_transcript_rejected(tmp_path):
    """Si Whisper transcribe la propia voz de JARVIS, se descarta."""
    spoken = "El clima hoy está soleado y cálido en la ciudad"
    vm, audio, stt, queries = _manager(
        tmp_path, transcript="el clima hoy está soleado y cálido en la ciudad"
    )
    vm._last_spoken_text = spoken
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert queries == [], "el eco de la propia voz no debe generar consulta"
    assert _events_of(vm, "self_echo_rejected")
    assert vm.state.state in (VoiceState.LISTENING, VoiceState.STANDBY)


def test_ghost_transcript_rejected(tmp_path):
    """Alucinación conocida de Whisper sobre silencio -> descartada."""
    vm, audio, stt, queries = _manager(
        tmp_path, transcript="transcripción en español"
    )
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert queries == []
    assert _events_of(vm, "transcript_hallucination_rejected")


def test_user_question_not_rejected_as_echo(tmp_path):
    """Una pregunta real del usuario NO se descarta por la guarda anti-eco."""
    vm, audio, stt, queries = _manager(
        tmp_path, transcript="¿cuál es mi comida favorita?"
    )
    vm._last_spoken_text = "El clima hoy está soleado y cálido en la ciudad"
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert queries == ["¿cuál es mi comida favorita?"]


# ----------------------------------------------------------------------
# 6. Dos turn_ended consecutivos: no duplican ciclos
# ----------------------------------------------------------------------

def test_double_turn_ended_no_duplicate(tmp_path):
    vm, audio, stt, queries = _manager(tmp_path)
    vm.state.set(VoiceState.SPEAKING)
    vm._resume_after_speech()
    vm._resume_after_speech()
    # El estado es estable y no hay consultas fantasma
    assert vm.state.state in (VoiceState.LISTENING, VoiceState.STANDBY)
    assert queries == []


# ----------------------------------------------------------------------
# 8. Eco parcial en ventana sospechosa post-TTS
# ----------------------------------------------------------------------

def test_partial_echo_in_suspicious_window(tmp_path):
    """Un fragmento de 2-3 tokens contenido en lo hablado, llegado
    justo tras SPEAKING, se descarta como eco."""
    vm, audio, stt, queries = _manager(
        tmp_path, transcript="clima soleado"
    )
    vm._last_spoken_text = "El clima hoy está soleado y cálido en la ciudad"
    vm._speaking_ended_ts = time.monotonic()  # ventana sospechosa activa
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert queries == []
    assert _events_of(vm, "self_echo_rejected")


def test_partial_echo_outside_window_accepted(tmp_path):
    """El mismo fragmento FUERA de la ventana sospechosa no se descarta
    por la regla parcial (puede ser una consulta real del usuario)."""
    vm, audio, stt, queries = _manager(
        tmp_path, transcript="clima soleado"
    )
    vm._last_spoken_text = "El clima hoy está soleado y cálido en la ciudad"
    vm._speaking_ended_ts = time.monotonic() - 60.0  # fuera de ventana
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert queries == ["clima soleado"]


# ----------------------------------------------------------------------
# 9. Loop breaker: 2 rechazos -> guard 10 s
# ----------------------------------------------------------------------

def test_loop_breaker_arms_after_two_rejects(tmp_path):
    vm, audio, stt, queries = _manager(
        tmp_path,
        transcript="el clima hoy está soleado y cálido en la ciudad",
    )
    vm._last_spoken_text = "El clima hoy está soleado y cálido en la ciudad"
    vm._speaking_ended_ts = time.monotonic()
    for _ in range(2):
        vm.state.set(VoiceState.LISTENING)
        vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert _events_of(vm, "loop_guard_armed")
    assert vm._loop_guard_until > time.monotonic()
    # Tercer segmento: descartado por el guard sin llegar al LLM
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert _events_of(vm, "loop_guard_drop")
    assert queries == []


def _assert_direct_time_answer(vm, expected_query):
    turns = [e for e in vm.recent_transcripts(30) if e.get("kind") == "conversation"]
    direct = [e for e in turns if e.get("provider") == "direct"]
    assert len(direct) == 1
    reply = direct[0]
    assert reply["direction"] == "assistant"
    assert reply["text"].startswith("Son ")
    assert reply["text"].endswith("señor.")
    idx = turns.index(reply)
    assert idx > 0
    assert turns[idx - 1]["direction"] == "user"
    assert turns[idx - 1]["text"] == expected_query


def test_loop_breaker_resets_on_human_query(tmp_path):
    vm, audio, stt, queries = _manager(tmp_path)
    vm._echo_reject_streak = 1
    stt._transcript = "hola, ¿qué hora es?"
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    # La hora se resuelve localmente, sin invocar chat_fn.
    assert queries == []
    assert vm._echo_reject_streak == 0
    _assert_direct_time_answer(vm, "hola, ¿qué hora es?")
    assert audio.played
    assert vm.state.state == VoiceState.LISTENING


# ----------------------------------------------------------------------
# 10. Barge-in solo con playback activo (huecos de síntesis)
# ----------------------------------------------------------------------

def test_barge_in_blocked_during_synthesis_gap(tmp_path):
    """Estado SPEAKING pero altavoz en silencio (hueco de síntesis):
    la reverb del chunk anterior no debe interrumpir."""
    vm, audio, stt, queries = _manager(tmp_path, warmup_ms=0)
    audio.is_playing = lambda: False  # hueco de síntesis
    vm.state.set(VoiceState.SPEAKING)
    vm._speaking_since = time.monotonic() - 5.0
    for _ in range(30):  # ~1 s: menos que la cola de reverberación (1.2 s)
        vm._on_audio_block(_loud_block())
    assert not _events_of(vm, "barge_in")
    assert vm.state.state == VoiceState.SPEAKING


def test_barge_in_allowed_while_playing(tmp_path):
    vm, audio, stt, queries = _manager(tmp_path, warmup_ms=0)
    audio.is_playing = lambda: True
    vm.state.set(VoiceState.SPEAKING)
    vm._speaking_since = time.monotonic() - 5.0
    for _ in range(60):
        vm._on_audio_block(_loud_block())
    assert _events_of(vm, "barge_in")
    assert vm.state.state == VoiceState.LISTENING


# ----------------------------------------------------------------------
# 11. AEC degradado: se registra y no oculta el problema
# ----------------------------------------------------------------------

def test_aec_degraded_detection(tmp_path):
    """Si el AEC no reduce el eco (ratio residual/mic > 0.6 tras
    warmup), se emite el evento aec_degraded."""
    vm, audio, stt, queries = _manager(tmp_path, warmup_ms=100)
    vm.config.allow_barge_in = False  # mantener SPEAKING durante la medición
    # Eco correlacionado con la referencia pero con retardo MAYOR que
    # filter_len (4096): el NLMS no puede cancelarlo -> residual alto.
    # (Ruido independiente del ref ahora se clasifica como doble habla
    # y no debe usarse para simular AEC degradado.)
    rng = np.random.default_rng(3)
    ref_noise = (rng.standard_normal(16000) * 0.1).astype(np.float32)
    audio._ref = np.concatenate([np.zeros(96000 - ref_noise.size, np.float32), ref_noise])
    vm.state.set(VoiceState.SPEAKING)
    vm._speaking_since = time.monotonic() - 2.0
    delay = 5000  # > filter_len
    mic_src = np.concatenate(
        [np.zeros(delay, np.float32), np.tile(ref_noise * 0.8, 3)]
    )
    pos = 0
    for _ in range(80):
        blk = mic_src[pos:pos + 512]
        if blk.size < 512:
            blk = np.pad(blk, (0, 512 - blk.size))
        vm._on_audio_block(blk.astype(np.float32))
        pos += 512
    assert _events_of(vm, "aec_degraded")
    assert vm._aec_degraded


# ----------------------------------------------------------------------
# 12. Guardia anti-activación espontánea en STANDBY
# ----------------------------------------------------------------------

def test_standby_short_segment_no_wake(tmp_path):
    """Un segmento <500 ms en STANDBY no se transcribe ni busca wake
    word: el ruido no puede activar a JARVIS."""
    vm, audio, stt, queries = _manager(tmp_path, transcript="JARVIS, hola")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(np.zeros(4000, dtype=np.float32))  # 250 ms
    assert _events_of(vm, "standby_segment_too_short")
    assert not _events_of(vm, "wake_word_detected")
    assert queries == []
    assert vm.state.state == VoiceState.STANDBY


def test_standby_long_segment_wake_works(tmp_path):
    """Un segmento >=500 ms con wake word sigue activando."""
    vm, audio, stt, queries = _manager(tmp_path, transcript="JARVIS, ¿qué hora es?")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(np.zeros(16000, dtype=np.float32))  # 1 s
    assert _events_of(vm, "wake_word_detected")
    assert _events_of(vm, "wake_query_accepted")
    assert queries == []
    _assert_direct_time_answer(vm, "qué hora es?")
    assert audio.played
    assert vm.state.state == VoiceState.LISTENING


def test_standby_hallucination_boundary_with_wake_rejected(tmp_path):
    """Eco del TTS alucinado como «Transcripción en español. ... JARVIS»
    en STANDBY: tras el strip de la wake word fantasma, el resto empieza
    con una frase alucinada -> debe rechazarse, no llegar al LLM."""
    vm, audio, stt, queries = _manager(
        tmp_path,
        transcript="Transcripción en español. El asistente se llama JARVIS.",
    )
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(np.zeros(16000, dtype=np.float32))  # 1 s
    assert _events_of(vm, "wake_word_detected")
    assert _events_of(vm, "wake_query_rejected")
    assert queries == []


# ----------------------------------------------------------------------
# 13. Batch de reproducción: chunks consecutivos se agrupan
# ----------------------------------------------------------------------

def test_playback_batches_queued_chunks(tmp_path):
    """Varios chunks encolados del mismo sr se reproducen en una sola
    llamada a play() (menos gaps entre fragmentos)."""
    vm, audio, stt, queries = _manager(tmp_path)
    stt._transcript = "hola"
    # Stream falso: 3 fragmentos
    async def fake_stream(user_id, text):
        for frag in ["Primera parte. ", "Segunda parte. ", "Tercera parte."]:
            yield {"type": "fragment", "text": frag}
        yield {"type": "done", "reply": "x", "provider": "fake", "stats": {}}

    vm._chat_stream_fn = lambda u, t: fake_stream(u, t)
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    # FakeTTS.synthesize_stream devuelve 1 chunk por llamada; el batch
    # agrupa los chunks encolados. Verificar que se reprodujo todo:
    played_samples = sum(len(a) for a, _ in audio.played)
    assert played_samples >= 3 * 1600
    assert queries == []  # el stream falso no pasa por chat_fn


def test_suscribete_hallucination_rejected(tmp_path):
    """«¡Suscríbete!» es una alucinación clásica de Whisper sobre
    silencio/ruido: no debe iniciar un turno ni llegar al LLM."""
    vm, audio, stt, queries = _manager(tmp_path, transcript="¡Suscríbete!")
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert _events_of(vm, "transcript_hallucination_rejected")
    assert queries == []


def test_hallucination_boundary_rejected(tmp_path):
    """«Transcripción en español. El asistente se llama» (eco de TTS
    transcrito por Whisper) debe rechazarse aunque tenga texto extra."""
    vm, audio, stt, queries = _manager(
        tmp_path, transcript="Transcripción en español. El asistente se llama"
    )
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert _events_of(vm, "transcript_hallucination_boundary_rejected")
    assert queries == []


def test_legit_query_containing_phrase_not_rejected(tmp_path):
    """Una consulta real que CONTIENE la frase en medio no se descarta."""
    vm, audio, stt, queries = _manager(
        tmp_path, transcript="¿Qué significa transcripción en español?"
    )
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert not _events_of(vm, "transcript_hallucination_boundary_rejected")
    assert queries == ["¿Qué significa transcripción en español?"]


def test_barge_in_blocked_when_aec_degraded(tmp_path):
    """Con AEC degradado, el eco no debe interrumpir a JARVIS: el
    barge-in se bloquea durante ese turno."""
    vm, audio, stt, queries = _manager(tmp_path, warmup_ms=100)
    vm.state.set(VoiceState.SPEAKING)
    vm._speaking_since = time.monotonic() - 2.0
    vm._aec_degraded = True
    for _ in range(80):
        vm._on_audio_block(_loud_block(amp=0.4))
    assert not _events_of(vm, "barge_in")
    assert vm.state.state == VoiceState.SPEAKING


def test_multiple_normal_turns(tmp_path):
    vm, audio, stt, queries = _manager(tmp_path)
    vm._last_spoken_text = ""
    for q in ["hola", "¿qué hora es?", "cuéntame algo"]:
        stt._transcript = q
        vm.state.set(VoiceState.LISTENING)
        vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert queries == ["hola", "cuéntame algo"]
    _assert_direct_time_answer(vm, "¿qué hora es?")
    turns = [e for e in vm.recent_transcripts(30) if e.get("kind") == "conversation"]
    assert [e["text"] for e in turns if e["direction"] == "user"] == [
        "hola", "¿qué hora es?", "cuéntame algo"
    ]
    assert [e["provider"] for e in turns if e["direction"] == "assistant"] == [
        "fake", "direct", "fake"
    ]
    assert vm.metrics["queries_answered"] == 3
    assert len(audio.played) >= 3
    assert vm.state.state == VoiceState.LISTENING


@pytest.mark.parametrize("transcript", [
    "El asistente se llama JARVIS.",
    "JARVIS, el asistente se llama.",
])
def test_legacy_stt_prompt_does_not_trigger_query(tmp_path, transcript):
    vm, audio, stt, queries = _manager(tmp_path, transcript=transcript)
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(np.zeros(16000, dtype=np.float32))
    assert queries == []
    assert _events_of(vm, "wake_query_rejected")


def test_legitimate_assistant_name_question_still_works(tmp_path):
    vm, audio, stt, queries = _manager(tmp_path, transcript="JARVIS, ¿cómo se llama el asistente?")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(np.zeros(16000, dtype=np.float32))
    assert queries == ["cómo se llama el asistente?"]


@pytest.mark.parametrize("alias", ["Gerbys", "Gervis", "Yarbis", "Gervies", "Gerbis"])
def test_observed_wake_alias_opens_listening_without_llm(tmp_path, alias):
    vm, audio, stt, queries = _manager(tmp_path, transcript=f"¡{alias}!")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(np.zeros(16000, dtype=np.float32))
    assert vm.state.state == VoiceState.LISTENING
    assert vm.metrics["wake_detections"] == 1
    assert queries == []
    assert _events_of(vm, "wake_query_empty_rejected")
    stt._transcript = "cuéntame algo"
    vm._handle_segment(np.zeros(16000, dtype=np.float32))
    assert queries == ["cuéntame algo"]


@pytest.mark.parametrize("alias", ["Gerbys", "Gervis", "Yarbis", "Gervies", "Gerbis"])
def test_observed_wake_alias_with_query(tmp_path, alias):
    vm, audio, stt, queries = _manager(tmp_path, transcript=f"{alias}, cuéntame algo")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(np.zeros(16000, dtype=np.float32))
    assert queries == ["cuéntame algo"]
    assert _events_of(vm, "wake_query_accepted")
