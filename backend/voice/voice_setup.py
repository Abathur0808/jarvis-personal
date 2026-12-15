"""Guided, local enrollment for the desktop microphone."""

from __future__ import annotations

import secrets
import threading
import time
import unicodedata
from pathlib import Path
from typing import Literal

import numpy as np
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from backend.voice.personal_voice import SAMPLE_RATE, PersonalVoice, VoiceProfile
from backend.voice.state import VoiceState


def _words(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", text.lower())
    return "".join(c if c.isalnum() else " " for c in folded if not unicodedata.combining(c)).split()


class VoiceSetup:
    def __init__(self, voice, personal_voice: PersonalVoice):
        self.voice = voice
        self.personal = personal_voice
        self._lock = threading.Lock()
        self._candidate = None
        self._passed = False
        self._expires = 0.0
        self._owns_capture_pause = False

    def _identity(self) -> tuple[str, str]:
        device = self.voice.device_status()["effective_input_id"]
        if not device:
            raise ValueError("Primero selecciona un micrófono en la configuración de voz de JARVIS.")
        return self.voice.config.user_id, device

    def _capture(self, seconds: float, identity: tuple[str, str]) -> np.ndarray:
        voice = self.voice
        if (voice._onboarding_audio_pause.is_set()
                or voice.state.state in (VoiceState.PROCESSING, VoiceState.THINKING, VoiceState.SPEAKING)):
            raise ValueError("Espera a que termine la otra prueba o respuesta de JARVIS.")
        voice.pause_for_onboarding()
        self._owns_capture_pause = True
        voice.start()
        if not voice._capture_active():
            raise ValueError("El micrófono seleccionado está cerrado.")
        pcm = voice._audio.record_from_active_capture(seconds)
        if self._identity() != identity:
            raise ValueError("Cambió el micrófono durante la prueba. Vuelve a grabar.")
        if voice._stop_event.is_set():
            raise ValueError("Se detuvo la captura durante la prueba.")
        pcm = np.asarray(pcm, dtype=np.float32)
        if pcm.size < SAMPLE_RATE or not np.isfinite(pcm).all():
            raise ValueError("No llegó una grabación válida desde el micrófono.")
        return pcm

    def _live_pcm(self, pcm: np.ndarray) -> np.ndarray:
        return np.clip(pcm * self.voice.config.input_gain, -1.0, 1.0)

    def _decode(self, pcm: np.ndarray) -> list[str]:
        # No alimentar el historial ni enviar audio o texto al proveedor de IA.
        return _words(self.voice._stt.transcribe(pcm, sample_rate=SAMPLE_RATE))

    def run(self, action: str) -> dict:
        if not self._lock.acquire(blocking=False):
            raise ValueError("Ya hay una prueba de voz en curso.")
        try:
            if action == "prepare":
                user, device = self._identity()
                self.personal.prepare()
                self._candidate = None
                self._passed = False
                return {"stage": "reference", "device": device, "user": user}
            identity = self._identity()
            if action == "reference":
                self._candidate = None
                self._passed = False
                self.personal.prepare()
                pcm = self._capture(5.0, identity)
                rms = float(np.sqrt(np.mean(pcm ** 2)))
                peak = float(np.max(np.abs(pcm)))
                if rms < 0.0007 or peak < 0.003:
                    raise ValueError("La señal del micrófono fue muy baja. Revisa la entrada y repite.")
                if np.mean(np.abs(pcm) >= 0.99) > 0.001:
                    raise ValueError("El micrófono está saturando. Baja su nivel y repite la grabación.")
                spoken = set(self._decode(pcm))
                if not {"configurando", "voz", "microfono"} <= spoken:
                    raise ValueError("No reconocí la frase de registro. Repítela con voz normal y la tele apagada.")
                # La red usa exactamente tres segundos. Elegir la ventana de
                # mayor energía y descartar el resto de la grabación.
                frames = pcm[: pcm.size // 160 * 160].reshape(-1, 160)
                power = np.mean(frames ** 2, axis=1)
                start = int(np.argmax(np.convolve(power, np.ones(300), mode="valid"))) * 160
                ref = pcm[start : start + 3 * SAMPLE_RATE].copy()
                self._candidate = self.personal.enroll(*identity, ref, self._live_pcm(pcm))
                self._expires = time.monotonic() + 600
                return {"stage": "question", "rms": round(rms, 5), "peak": round(peak, 5)}
            profile = self._candidate
            if (profile is None or time.monotonic() > self._expires
                    or identity != (profile.user_id, profile.device_id)):
                raise ValueError("La referencia expiró o cambió el micrófono. Graba una nueva.")
            if action == "background" and not self._passed:
                raise ValueError("Primero debe pasar la prueba con tu pregunta.")
            pcm = self._capture(5.0 if action == "question" else 4.0, identity)
            if action == "question":
                self._passed = False
                isolated = self.personal.isolate(profile, self._live_pcm(pcm))
                result = self.personal.check(profile, isolated)
                spoken = " ".join(self._decode(isolated)) if result.accepted else ""
                if spoken not in (
                    "que hora es", "dime que hora es", "dime que hora es ahora", "que hora es ahora",
                    "dime que hora es en este momento", "por favor dime que hora es en este momento",
                ):
                    if not result.accepted:
                        if result.reason == "insufficient_audio":
                            raise ValueError("Quedó muy poca voz después del aislamiento. Di la frase completa cerca del micrófono.")
                        raise ValueError(
                            f"La voz coincidió {result.score:.2f} con la referencia (mínimo 0.50). "
                            "Si vuelve a ocurrir, graba la referencia de nuevo con el mismo micrófono."
                        )
                    raise ValueError("Te reconocí, pero no entendí la pregunta de prueba. Repite la frase indicada.")
                self._passed = True
                return {"stage": "background", "score": round(result.score, 3),
                        "answer": self.voice._handle_direct_query("qué hora es")}
            if len(self._decode(pcm)) < 3:
                raise ValueError("La muestra de fondo debe contener diálogo. Sube un poco la tele y guarda silencio.")
            result = self.personal.check(profile, self.personal.isolate(profile, self._live_pcm(pcm)))
            if result.accepted:
                raise ValueError("El perfil confundió el diálogo de fondo con tu voz. Vuelve a grabar la referencia en silencio.")
            if self._identity() != identity:
                raise ValueError("Cambió el micrófono durante la prueba. Vuelve a grabar.")
            self.personal.save(profile)
            self.voice._speaker_gate_status = "waiting_for_sample"
            self._candidate = None
            self._passed = False
            return {"stage": "ready", "background_score": round(result.score, 3)}
        finally:
            try:
                if self._owns_capture_pause:
                    self._owns_capture_pause = False
                    self.voice.resume_after_onboarding()
            finally:
                self._lock.release()


def voice_setup_router() -> APIRouter:
    router = APIRouter()
    token = secrets.token_urlsafe(32)

    def local(request: Request) -> None:
        if (request.client is None or request.client.host not in ("127.0.0.1", "::1")
                or request.url.hostname not in ("127.0.0.1", "::1", "localhost")):
            raise HTTPException(status_code=403, detail="Abre esta página desde JARVIS Escritorio en el mismo PC.")
        origin = request.headers.get("origin")
        if origin is not None and origin != f"{request.url.scheme}://{request.url.netloc}":
            raise HTTPException(status_code=403, detail="Origen de la solicitud inválido.")

    @router.get("/voice/setup", response_class=HTMLResponse)
    def page(request: Request, embedded: bool = False):
        local(request)
        nonce = secrets.token_urlsafe(24)
        frame_ancestors = "'self'" if embedded else "'none'"
        layout = "embedded" if embedded else "standalone"
        html = Path(__file__).with_name("voice_setup.html").read_text(encoding="utf-8")
        html = html.replace("__SETUP_TOKEN__", token).replace("__SCRIPT_NONCE__", nonce)
        return HTMLResponse(html.replace("__SETUP_LAYOUT__", layout), headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": (
                f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; "
                f"connect-src 'self'; frame-ancestors {frame_ancestors}; base-uri 'none'"
            ),
        })

    @router.post("/voice/setup/{action}")
    def step(request: Request, action: Literal["prepare", "reference", "question", "background"]):
        local(request)
        if not secrets.compare_digest(request.headers.get("x-jarvis-voice-setup", ""), token):
            raise HTTPException(status_code=403, detail="Abre de nuevo la página de configuración de voz.")
        setup = getattr(request.app.state, "voice_setup", None)
        if setup is None:
            raise HTTPException(status_code=503, detail="El motor de voz de JARVIS no está disponible.")
        try:
            return setup.run(action)
        except ModuleNotFoundError as exc:
            raise HTTPException(status_code=503, detail=f"Falta instalar el componente de voz {exc.name}.") from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)[:250]) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Falló la prueba local de voz ({type(exc).__name__}).") from exc

    return router
