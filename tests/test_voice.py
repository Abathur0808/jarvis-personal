"""Pruebas de la Fase 3: voz.

Automatizadas: VAD, wake detector, máquina de estados, orquestador
con componentes simulados, endpoints API.
Integración real (micrófono/altavoces): checklist manual en docs.
"""

from __future__ import annotations

import numpy as np
import pytest

from backend.voice.state import VoiceState, VoiceStateManager
from backend.voice.vad.detector import VadConfig, VoiceActivityDetector
from backend.voice.wake.detector import WhisperWakeDetector, ManualWakeDetector


SR = 16000


def _tone(seconds: float, freq: float = 440.0, amp: float = 0.2) -> np.ndarray:
    t = np.linspace(0, seconds, int(SR * seconds), endpoint=False)
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _silence(seconds: float) -> np.ndarray:
    return np.zeros(int(SR * seconds), dtype=np.float32)


# ---------------- VAD ----------------

def test_vad_detects_speech_start_and_end():
    vad = VoiceActivityDetector(
        VadConfig(sample_rate=SR, silence_ms=300, min_speech_ms=100)
    )
    block = _silence(0.1)
    assert vad.process(block) == (None, None)

    # Inicio de voz
    event, seg = vad.process(_tone(0.2))
    assert event == "speech_start"

    # Seguimos hablando
    assert vad.process(_tone(0.2))[0] is None

    # Silencio -> fin de habla con segmento
    event, seg = vad.process(_silence(0.4))
    assert event == "speech_end"
    assert seg is not None and len(seg) > 0


def test_vad_ignores_short_noise():
    vad = VoiceActivityDetector(
        VadConfig(sample_rate=SR, silence_ms=200, min_speech_ms=500)
    )
    vad.process(_tone(0.1))  # speech_start
    event, seg = vad.process(_silence(0.3))
    # Segmento más corto que min_speech -> no se emite
    assert seg is None


def test_vad_reset():
    vad = VoiceActivityDetector(VadConfig(sample_rate=SR))
    vad.process(_tone(0.2))
    vad.reset()
    assert vad.process(_silence(0.1)) == (None, None)


# ---------------- Wake word ----------------

def test_wake_detector_check():
    w = WhisperWakeDetector("jarvis")
    assert w.check("Jarvis, qué hora es")
    assert w.check("hey jarvis dime algo")
    assert not w.check("hola cómo estás")


def test_wake_detector_strip():
    w = WhisperWakeDetector("jarvis")
    assert w.strip_wake_word("Jarvis, qué hora es") == "qué hora es"
    assert w.strip_wake_word("hola jarvis dime algo") == "dime algo"
    assert w.strip_wake_word("¡Oye, JÁRVIS! ¿Qué hora es?") == "Qué hora es?"
    assert w.strip_wake_word("  Y   ARVIS, ¿cómo estás?") == "cómo estás?"


def test_manual_wake_always_true():
    m = ManualWakeDetector()
    assert m.check("cualquier cosa")
    assert m.strip_wake_word("  texto  ") == "texto"


def test_wake_detector_real_whisper_outputs():
    """Salidas reales de Whisper small+prompt observadas en diagnóstico."""
    w = WhisperWakeDetector("jarvis")
    # small/int8 con initial_prompt produce estas salidas (verificado)
    assert w.check("¡JARVIS!")
    assert w.check("JARVIS, ¿Qué hora es?")
    assert w.check("¡Ode JARVIS!")
    assert w.strip_wake_word("JARVIS, ¿Qué hora es?") == "Qué hora es?"
    assert w.strip_wake_word("¡JARVIS!") == ""
    assert w.strip_wake_word("¡Ode JARVIS!") == ""
    # Sin wake word -> no detecta
    assert not w.check("¡Buenos días!")
    assert not w.check("¡Para mí!")


def test_wake_detector_chilean_pronunciation():
    """Variantes de pronunciación chilena (yeísmo) y separaciones del STT."""
    w = WhisperWakeDetector("jarvis")
    # check: todas las variantes activan
    for variant in [
        "YARVIS", "yarvis", "LLARVIS", "llarvis",
        "I ARVIS", "i arvis", "Y ARVIS", "y arvis",
        "Jarvis", "JARVIS",
    ]:
        assert w.check(variant), f"no detectó {variant!r}"
        assert w.check(f"{variant}, ¿qué hora es?"), f"no detectó {variant!r} con consulta"

    # strip: la consulta posterior se conserva
    assert w.strip_wake_word("YARVIS, ¿qué hora es?") == "qué hora es?"
    assert w.strip_wake_word("LLARVIS, dime un chiste") == "dime un chiste"
    assert w.strip_wake_word("I ARVIS, qué día es hoy") == "qué día es hoy"
    assert w.strip_wake_word("y arvis apaga la luz") == "apaga la luz"
    assert w.strip_wake_word("¡YARVIS!") == ""
    assert w.strip_wake_word("oye llarvis") == ""


def test_wake_detector_normalization():
    """Puntuación, mayúsculas, diacríticos y espacios se toleran."""
    w = WhisperWakeDetector("jarvis")
    # Los diacríticos se ignoran en el matching (JÁRVIS -> jarvis)
    assert w.check("  ¡JÁRVIS!  ")
    assert w.check("¡YARVIS!")
    assert w.check("...yarvis...")
    assert w.check("YARVIS???")
    # Mayúsculas/espacios extra
    assert w.check("  y   arvis  ")


def test_wake_detector_no_false_positives():
    """Palabras parecidas NO deben activar la wake word."""
    w = WhisperWakeDetector("jarvis")
    for text in [
        "el arnés está roto",      # contiene 'arv' pero no variante
        "parvis es un nombre raro",
        "el servicio al cliente",
        "llar es un verbo",
        "y arvejas en la ensalada",
        "jarvisito",               # sin límite de palabra
        "soy javierito",           # 'javier' con límite? 'javierito' no casa \b
    ]:
        assert not w.check(text), f"falso positivo: {text!r}"


# ---------------- Estado ----------------

def test_state_manager_transitions():
    sm = VoiceStateManager()
    seen = []
    sm.subscribe(seen.append)
    sm.set(VoiceState.STANDBY)
    sm.set(VoiceState.LISTENING)
    sm.set(VoiceState.LISTENING)  # sin cambio -> no notifica
    assert [s.value for s in seen] == ["standby", "listening"]
    assert sm.is_listening()
    sm.set(VoiceState.DISABLED)
    assert not sm.is_listening()


# ---------------- Orquestador con componentes simulados ----------------

class FakeSTT:
    name = "fake"
    model_size = "fake"
    last_transcribe_ms = 1.0

    def __init__(self, texts):
        self._texts = list(texts)

    def transcribe(self, audio, *, sample_rate):
        return self._texts.pop(0) if self._texts else ""

    def is_ready(self):
        return True


class FakeTTS:
    name = "fake"
    sample_rate = 22050

    def synthesize(self, text):
        return np.zeros(2205, dtype=np.float32)

    def is_ready(self):
        return True


class FakeAudio:
    def __init__(self):
        self.played = []
        self.started = False

    def start_capture(self, cb):
        self.started = True
        self._cb = cb

    def stop_capture(self):
        self.started = False

    def stop_playback(self):
        pass

    def play(self, audio, *, sample_rate=None, cancel_check=None):
        self.played.append(len(audio))


def _make_manager(stt_texts, chat_results, wake_mode="whisper"):
    from backend.voice.manager import VoiceConfig, VoiceManager

    audio = FakeAudio()
    stt = FakeSTT(stt_texts)
    tts = FakeTTS()
    chat_calls = []

    async def chat_fn(user_id, text):
        chat_calls.append((user_id, text))
        return chat_results.pop(0) if chat_results else {"reply": "ok", "provider": "fake"}

    cfg = VoiceConfig(wake_mode=wake_mode, wake_word="jarvis")
    mgr = VoiceManager(audio=audio, stt=stt, tts=tts, chat_fn=chat_fn, config=cfg)
    return mgr, audio, chat_calls


def _feed_segment(mgr, audio, seconds=0.5):
    """Simula un segmento de voz completo a través del VAD."""
    block = _tone(0.1)
    silence = _silence(1.0)
    mgr._on_audio_block(block)          # speech_start
    mgr._on_audio_block(_tone(seconds)) # voz
    mgr._on_audio_block(silence)        # speech_end -> encola
    import time
    time.sleep(0.2)                     # dejar al worker procesar


def test_whisper_mode_wake_then_query():
    mgr, audio, calls = _make_manager(
        stt_texts=["jarvis hola", "qué hora es"],
        chat_results=[{"reply": "son las 5", "provider": "echo"}],
    )
    mgr.start()
    try:
        _feed_segment(mgr, audio)   # "jarvis hola" -> wake + remainder? 
        # "jarvis hola": strip -> "hola" -> query directa
        import time
        time.sleep(0.5)
        assert mgr.metrics["wake_detections"] >= 1
        assert len(calls) >= 1
        assert calls[0][1] in ("hola", "qué hora es")
        assert audio.played  # TTS reproducido
    finally:
        mgr.stop()


def test_manual_mode_no_wake_needed():
    mgr, audio, calls = _make_manager(
        stt_texts=["hola jarvis"],
        chat_results=[{"reply": "buenas", "provider": "echo"}],
        wake_mode="manual",
    )
    mgr.start()
    try:
        _feed_segment(mgr, audio)
        import time
        time.sleep(0.5)
        assert len(calls) == 1
        assert calls[0][1] == "hola jarvis"
    finally:
        mgr.stop()


def test_stop_releases_state():
    mgr, audio, _ = _make_manager([], [])
    mgr.start()
    mgr.stop()
    assert mgr.state.state == VoiceState.DISABLED
    assert not audio.started


def test_fallback_tts_uses_primary_then_secondary():
    from backend.voice.tts.fallback import FallbackTTS
    from backend.voice.tts.base import TTSError

    class OkTTS:
        name = "ok"
        sample_rate = 24000
        def is_ready(self): return True
        def synthesize(self, text): return np.ones(100, dtype=np.float32)

    class FailTTS:
        name = "fail"
        sample_rate = 22050
        def is_ready(self): return True
        def synthesize(self, text): raise TTSError("sin red")

    fb = FallbackTTS(OkTTS(), FailTTS())
    audio = fb.synthesize("hola")
    assert len(audio) == 100
    assert fb.sample_rate == 24000

    fb2 = FallbackTTS(FailTTS(), OkTTS())
    audio2 = fb2.synthesize("hola")
    assert len(audio2) == 100
    assert fb2.sample_rate == 24000  # secondary activo
    assert fb2.last_error is not None


def test_edge_tts_decode_mp3():
    """Decodificación mp3->float32 sin red (usa un mp3 real de samples)."""
    from pathlib import Path
    from backend.voice.tts.edge import EdgeTTS

    sample = Path("data/voices/samples/lorenzo_cl.mp3")
    if not sample.exists():
        pytest.skip("muestra edge no disponible")
    audio = EdgeTTS._decode(sample.read_bytes())
    assert audio.dtype == np.float32
    assert audio.size > 1000
    assert EdgeTTS.sample_rate == 24000


async def test_edge_tts_synthesize_from_async_context():
    """Regresión: synthesize debe funcionar dentro de un event loop activo
    (endpoint FastAPI). Requiere internet; se omite si edge-tts falla."""
    from backend.voice.tts.edge import EdgeTTS
    from backend.voice.tts.base import TTSError

    tts = EdgeTTS(voice="es-CL-LorenzoNeural")
    if not tts.is_ready():
        pytest.skip("edge-tts no instalado")
    try:
        audio = tts.synthesize("prueba")
    except TTSError as exc:
        pytest.skip(f"sin internet o edge-tts no disponible: {exc}")
    assert audio.size > 100
    assert audio.dtype == np.float32


def test_stt_transcripts_are_logged_and_exposed():
    """Las transcripciones de standby (sin wake word) deben quedar registradas."""
    mgr, audio, calls = _make_manager(
        stt_texts=["buenos días", "qué hora es"],
        chat_results=[{"reply": "las 5", "provider": "echo"}],
    )
    mgr.start()
    try:
        _feed_segment(mgr, audio)   # "buenos días" -> standby, sin wake
        _feed_segment(mgr, audio)   # "qué hora es" -> standby tambien
        import time
        time.sleep(0.5)
        transcripts = mgr.recent_transcripts(10)
        stt_entries = [t for t in transcripts if t.get("kind") == "stt"]
        assert len(stt_entries) >= 2
        assert any("buenos" in t["text"] for t in stt_entries)
        # No debe haber consulta al cerebro (no hubo wake word)
        assert len(calls) == 0
        assert mgr.metrics["wake_detections"] == 0
    finally:
        mgr.stop()


# Contract regression: retain the original fixtures above unchanged.
def test_voice_callback_passes_thread_id_to_modern_provider():
    from backend.voice.manager import _call_chat

    def modern(user_id, text, thread_id=None):
        return user_id, text, thread_id

    def keyword_only(user_id, text, *, thread_id):
        return user_id, text, thread_id

    def legacy(user_id, text):
        return user_id, text

    assert _call_chat(modern, "u", "hola", "voice_test") == ("u", "hola", "voice_test")
    assert _call_chat(keyword_only, "u", "hola", "voice_test") == ("u", "hola", "voice_test")
    assert _call_chat(legacy, "u", "hola", "voice_test") == ("u", "hola")


def test_voice_callback_internal_typeerror_is_not_retried():
    from backend.voice.manager import _call_chat

    calls = []

    def modern(user_id, text, thread_id=None):
        calls.append(thread_id)
        raise TypeError("provider implementation error")

    with pytest.raises(TypeError, match="provider implementation error"):
        _call_chat(modern, "u", "hola", "voice_test")
    assert calls == ["voice_test"]


def test_stt_optional_prompt_contract():
    from backend.voice.manager import _call_compatible

    calls = []
    audio = np.zeros(1600, dtype=np.float32)

    def modern(audio, *, sample_rate, initial_prompt=None):
        calls.append((sample_rate, initial_prompt))
        return "hola"

    def legacy(audio, *, sample_rate):
        calls.append((sample_rate, "legacy"))
        return "hola"

    variants = (
        ((audio,), {"sample_rate": 16000, "initial_prompt": "Transcripción en español."}),
        ((audio,), {"sample_rate": 16000}),
    )
    assert _call_compatible(modern, *variants) == "hola"
    assert _call_compatible(legacy, *variants) == "hola"
    assert calls == [(16000, "Transcripción en español."), (16000, "legacy")]


@pytest.mark.parametrize("alias", ["Gerbys", "Gervis", "Yarbis", "Gervies", "Gerbis"])
def test_wake_observed_prefix_aliases(alias):
    detector = WhisperWakeDetector("jarvis")
    for phrase in (f"¡{alias}!", f"¿{alias}?", f"Oye {alias}."):
        assert detector.check(phrase)
        assert detector.strip_wake_word(phrase) == ""
    phrase = f"¡{alias}! ¿Puedes contarme algo?"
    assert detector.check(phrase)
    assert detector.strip_wake_word(phrase) == "Puedes contarme algo?"
    assert not detector.check(f"El nombre {alias} aparece en un vídeo.")
    assert not detector.check(f"{alias}ito")


@pytest.mark.parametrize("phrase", ["¿Ya ves? ¿Puede decirme la hora?", "¡Suscríbete!", ""])
def test_wake_does_not_accept_common_words_or_noise(phrase):
    assert not WhisperWakeDetector("jarvis").check(phrase)


def test_implicit_manager_never_touches_runtime_voice_config(tmp_path, monkeypatch):
    import json
    from backend.voice.manager import VoiceManager

    path = tmp_path / "voice_config.json"
    original = json.dumps({"tts_provider": "fish", "full_duplex_engine": True})
    path.write_text(original, encoding="utf-8")
    monkeypatch.setattr(VoiceManager, "_config_path", property(lambda self: path))
    mgr, _, _ = _make_manager([], [])
    mgr.config.tts_provider = "edge"
    mgr.load_persisted_config()
    assert mgr.config.tts_provider == "edge"
    mgr.update_config(tts_provider="edge", full_duplex_engine=False)
    mgr._apply_devices()
    assert path.read_text(encoding="utf-8") == original


def test_explicit_manager_persists_voice_config(tmp_path):
    import json
    from backend.voice.manager import VoiceManager, VoiceConfig

    path = tmp_path / "voice_config.json"
    async def chat_fn(user_id, text):
        return {"reply": "ok", "provider": "fake"}

    mgr = VoiceManager(audio=FakeAudio(), stt=FakeSTT([]), tts=FakeTTS(),
                       chat_fn=chat_fn, config=VoiceConfig(), config_path=path)
    mgr.update_config(tts_provider="fish", full_duplex_engine=True)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["tts_provider"] == "fish"
    assert saved["full_duplex_engine"] is True
    mgr.config.tts_provider = "edge"
    mgr.load_persisted_config()
    assert mgr.config.tts_provider == "fish"


def test_wake_replays_latest_physical_diagnostic():
    detector = WhisperWakeDetector("jarvis")
    assert detector.check("¡Gervies!")
    assert detector.strip_wake_word("¡Gervies!") == ""
    assert detector.check("¡Gerbis que eres!")
    assert detector.strip_wake_word("¡Gerbis que eres!") == "que eres"
    assert not detector.check("Ya veis")
    assert not detector.check("Ya ves")
    assert not detector.check("¡Suscríbete!")


def test_start_refuses_to_resurrect_stopping_worker():
    import threading
    from backend.voice.audio import AudioError

    mgr, _, _ = _make_manager([], [])
    release = threading.Event()
    old = threading.Thread(target=release.wait, daemon=True)
    old.start()
    mgr._worker = old
    mgr._stop_event.set()
    try:
        with pytest.raises(AudioError, match="todavía se está cerrando"):
            mgr.start()
        assert mgr._worker is old
        assert mgr._stop_event.is_set()
    finally:
        release.set()
        old.join(timeout=1)


def test_wake_again_while_listening_then_real_question():
    mgr, audio, calls = _make_manager(["Yarbis", "¡Yarbis!", "¿Qué hora es?"], [])
    mgr.config.echo_tail_ms = 0
    mgr.state.set(VoiceState.STANDBY)
    mgr._ack_cache[4] = (_tone(0.1), 16000)
    mgr._handle_segment(_tone(0.8))
    assert mgr.state.state == VoiceState.LISTENING
    mgr._handle_segment(_tone(0.8))
    assert audio.played == [1600, 1600]
    assert mgr.metrics["wake_detections"] == 2
    assert mgr.state.state == VoiceState.LISTENING
    assert not calls
    mgr._handle_segment(_tone(1.5))
    assert mgr.metrics["queries_answered"] == 1
    assert len(audio.played) > 2
    assert not calls


@pytest.mark.parametrize("rejected", ["", "Transcripción en español", "Mmm"])
def test_rejected_segment_after_wake_leaves_time_for_question(rejected):
    mgr, audio, calls = _make_manager(["Yarbis", rejected, "¿Qué hora es?"], [])
    mgr._ack_cache[0] = (_tone(0.1), 16000)
    mgr.state.set(VoiceState.STANDBY)
    mgr._handle_segment(_tone(0.8))
    started = mgr._listening_since
    mgr._handle_segment(_tone(0.8))
    assert mgr.state.state == VoiceState.LISTENING
    assert mgr._listening_since == started
    assert not calls and len(audio.played) == 1
    mgr._handle_segment(_tone(1.5))
    assert mgr.metrics["queries_answered"] == 1
    assert len(audio.played) > 1


def test_wake_ack_keeps_ambient_baseline_for_the_next_question():
    mgr, _, _ = _make_manager(["Yarbis", "¿Qué hora es?"], [])
    mgr._ack_cache[0] = (_tone(0.1), 16000)
    mgr.state.set(VoiceState.STANDBY)
    fan = _tone(0.032, freq=62.5, amp=0.0014)
    for _ in range(160):
        mgr._on_audio_block(fan)
    assert not mgr._vad.in_speech

    def capture_utterance():
        mgr._on_audio_block(_tone(0.8, amp=0.03))
        for _ in range(24):
            mgr._on_audio_block(fan)
        segment, barge_in = mgr._segment_queue.get_nowait()
        mgr._handle_segment(segment, is_barge_in=barge_in)

    capture_utterance()
    assert mgr.state.state == VoiceState.LISTENING
    capture_utterance()
    assert mgr.metrics["queries_answered"] == 1


def test_verified_question_ends_when_the_tv_keeps_playing():
    from types import SimpleNamespace

    from backend.voice.speaker.live_gate import GateResult

    mgr, audio, calls = _make_manager(["Yarbis", "¿Qué hora es?"], [])
    checked = []

    def verify(user_id, segment, sample_rate):
        checked.append(segment)
        return GateResult(True, "accepted", 0.85)

    mgr._speaker_gate = SimpleNamespace(check=verify)
    mgr._ack_cache[0] = (_tone(0.1), 16000)
    mgr.state.set(VoiceState.STANDBY)
    mgr._handle_segment(_tone(0.8))
    assert mgr.state.state == VoiceState.LISTENING

    # La tele permanece por encima del umbral fijo de fin de voz
    # incluso después de que el usuario termina la pregunta.
    tv = _tone(0.032, freq=250.0, amp=0.004)
    speech = tv + _tone(0.032, freq=375.0, amp=0.032)
    for _ in range(28):
        mgr._on_audio_block(speech)
    for _ in range(24):
        mgr._on_audio_block(tv)
    segment, barge_in = mgr._segment_queue.get_nowait()
    mgr._handle_segment(segment, is_barge_in=barge_in)

    assert len(checked) == 1
    assert mgr.metrics["queries_answered"] == 1
    assert len(audio.played) > 1
    assert not calls


def test_wake_name_inside_tv_dialogue_does_not_submit_a_query():
    tv = "Ella explicó lo que pasó, Jarvis, y prefirió regresar. Era un sueldo, Jarvis."
    mgr, audio, calls = _make_manager([tv, "Oye, Yarbis, ¿qué hora es?"], [])
    mgr.state.set(VoiceState.STANDBY)
    mgr._handle_segment(_tone(2.0))
    assert mgr.state.state == VoiceState.STANDBY
    assert mgr.metrics["wake_detections"] == 0
    assert not calls and not audio.played
    assert not any(row["kind"] == "conversation" for row in mgr.recent_transcripts())

    mgr._handle_segment(_tone(1.5))
    assert mgr.metrics["queries_answered"] == 1
    assert audio.played


def test_voice_isolation_checks_filtered_pcm_and_decodes_it_locally(monkeypatch):
    from types import SimpleNamespace
    from backend.voice.speaker.live_gate import GateResult

    mgr, _, _ = _make_manager([], [])
    source = _tone(1.0)
    clean = source * 0.4
    profile = object()
    matcher = SimpleNamespace(
        profile=profile, matching=lambda user, device: profile,
        isolate=lambda p, pcm: clean,
        check=lambda p, pcm: GateResult(pcm is clean, "accepted", 0.8),
    )
    mgr._personal_voice = matcher
    monkeypatch.setattr(mgr, "device_status", lambda: {"effective_input_id": "Intel"})
    submitted = []
    matcher.profile = SimpleNamespace(user_id=mgr.config.user_id)

    def transcribe(pcm, **kwargs):
        assert pcm is clean and kwargs.get("stream_ticket") is None
        return "¿Qué hora es?"

    monkeypatch.setattr(mgr, "_transcribe", transcribe)
    monkeypatch.setattr(mgr, "_run_query", submitted.append)
    mgr.state.set(VoiceState.LISTENING)
    mgr._handle_segment(source, stream_ticket=object())
    assert submitted == ["¿Qué hora es?"]

    matcher.check = lambda p, pcm: GateResult(False, "other", 0.1)
    mgr.state.set(VoiceState.LISTENING)
    mgr._handle_segment(source)
    assert submitted == ["¿Qué hora es?"]


def test_repeated_wake_does_not_bypass_speaker_or_echo_guards(monkeypatch):
    mgr, audio, calls = _make_manager(["Yarbis", "Yarbis"], [])
    mgr.config.conversation_mode = True
    mgr.state.set(VoiceState.LISTENING)
    monkeypatch.setattr(mgr, "_speaker_allowed", lambda segment: False)
    mgr._handle_segment(_tone(0.9))
    monkeypatch.setattr(mgr, "_speaker_allowed", lambda segment: True)
    mgr._handle_segment(_tone(0.9), is_barge_in=True)
    mgr._handle_segment(_tone(0.2))
    assert not audio.played and not calls


@pytest.mark.parametrize("enrolled", [False, True])
def test_desktop_speaker_gate_uses_only_an_existing_enrollment(settings, tmp_path, monkeypatch, enrolled):
    import json
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from backend.api import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JARVIS_SPEAKER_GATE", "auto")
    monkeypatch.setenv("JARVIS_VOICE_USER", "default")
    monkeypatch.setattr(main.VoiceManager, "start", lambda self: None)
    embeddings = tmp_path / "data/speaker_models/embeddings.json"
    if enrolled:
        documents = {
            settings.data_dir / "onboarding_state.json": {
                "status": "completed", "user_id": "default",
                "primary_speaker_id": "speaker_default",
            },
            tmp_path / "data/speaker_profiles/profiles.json": {
                "speaker_default": {"is_authorized": True},
            },
            embeddings: {"speaker_default": {"embedding": [1.0]}},
        }
        for path, doc in documents.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(doc), encoding="utf-8")

    app = main.create_app(settings)
    with TestClient(app) as client:
        assert client.get("/voice/status").json()["speaker_gate"] == {
            "enabled": enrolled,
            "status": "waiting_for_sample" if enrolled else "profile_files_missing",
        }
        if not enrolled:
            return

        voice = app.state.voice
        gate = voice._speaker_gate
        gate._version = embeddings.stat().st_mtime_ns
        gate._verifier = SimpleNamespace(
            list_speakers=lambda: ["speaker_default"],
            verify_speaker=lambda *args, **kwargs: SimpleNamespace(
                speaker_id="speaker_default", is_verified=False, best_match_score=0.1,
            ),
        )
        submitted = []
        monkeypatch.setattr(voice, "_run_query", submitted.append)
        voice._stt = FakeSTT(["JARVIS, diálogo mezclado", "¿Qué hora es?"])
        voice.state.set(VoiceState.STANDBY)
        voice._handle_segment(_tone(1.0))
        voice.state.set(VoiceState.LISTENING)
        voice._handle_segment(_tone(1.0))
        assert submitted == []
        assert voice.status()["speaker_gate"]["status"] == "different_or_uncertain_speaker"
        gate._verifier.verify_speaker = lambda *args, **kwargs: SimpleNamespace(
            speaker_id="speaker_default", is_verified=True, best_match_score=0.8,
        )
        voice._handle_segment(_tone(1.0))
        assert submitted == ["¿Qué hora es?"]


def test_live_worker_reconnects_input_once_and_handles_next_turn(monkeypatch):
    import threading
    from types import SimpleNamespace

    mgr, audio, calls = _make_manager(["Yarbis, hola"], [])
    mgr.config.tts_enabled = False
    recovered = threading.Event()
    answered = threading.Event()
    starts = []

    def open_input(callback):
        starts.append(callback)
        audio._stream = SimpleNamespace(active=True)
        recovered.set()

    def answer(text):
        calls.append(text)
        answered.set()

    audio._stream = SimpleNamespace(active=False)
    monkeypatch.setattr(audio, "start_capture", open_input)
    monkeypatch.setattr(mgr, "_run_query", answer)
    mgr.state.set(VoiceState.STANDBY)
    worker = threading.Thread(target=mgr._worker_loop, daemon=True)
    mgr._worker = worker
    worker.start()
    try:
        assert recovered.wait(2)
        mgr.start()
        assert mgr._worker is worker and len(starts) == 1
        assert mgr.status()["worker_alive"] and mgr.status()["stream_connected"]
        starts[0](_tone(0.1))
        starts[0](_tone(0.6))
        starts[0](_silence(1.0))
        assert answered.wait(2) and calls == ["hola"]
        assert mgr.status()["input_age_ms"] is not None
    finally:
        mgr.stop()
    assert not worker.is_alive()


def test_reconnect_skips_onboarding_and_stop(monkeypatch):
    mgr, audio, _ = _make_manager([], [])
    audio._stream = None
    monkeypatch.setattr(audio, "start_capture", lambda callback: pytest.fail("mic reopened"))
    mgr._onboarding_audio_pause.set()
    mgr._reopen_input_locked()
    mgr._onboarding_audio_pause.clear()
    mgr._stop_event.set()
    mgr._reopen_input_locked()


def test_old_progress_default_is_migrated(tmp_path):
    import json
    from backend.voice.manager import VoiceConfig, VoiceManager

    path = tmp_path / "voice_config.json"
    async def chat_fn(user_id, text):
        return {"reply": "ok", "provider": "fake"}
    mgr = VoiceManager(audio=FakeAudio(), stt=FakeSTT([]), tts=FakeTTS(),
                       chat_fn=chat_fn, config=VoiceConfig(), config_path=path)
    for old, expected in [(8000.0, 1500.0), (3000.0, 3000.0)]:
        path.write_text(json.dumps({"progress_delay_ms": old}), encoding="utf-8")
        mgr.load_persisted_config()
        assert mgr.config.progress_delay_ms == expected
