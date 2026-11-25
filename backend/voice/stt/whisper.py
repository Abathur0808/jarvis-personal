"""STT local con faster-whisper (CTranslate2).

- Modelo configurable: 'tiny' (~75MB), 'base' (~145MB), 'small' (~460MB).
- `device='auto'`: CPU int8 en Windows para evitar abortos nativos por DLL cuDNN mezcladas; en otros sistemas CUDA si está disponible. `device='cuda'` explícito conserva GPU.
- GPU CUDA con float16 (~10-14x más rápido que CPU int8 en RTX 2070,
  ver e3-stt-optimizacion-informe.md). Fallback automático a CPU.
- Idioma español por defecto; VAD interno de whisper desactivado porque
  nosotros ya segmentamos con nuestro VAD.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import numpy as np

from backend.voice.stt.base import STTError


def _ensure_cuda_dlls() -> bool:
    """Añade las DLL de los paquetes pip `nvidia-*-cu12` al cargador.

    ctranslate2 en Windows no encuentra cublas64_12.dll / cudnn64_9.dll
    salvo que estén en PATH o registradas con add_dll_directory.
    Devuelve True si al menos cublas está disponible.
    """
    try:
        import ctranslate2  # noqa: F401
    except ImportError:
        return False
    venv = Path(__file__).resolve().parents[3] / ".venv" / "Lib" / "site-packages" / "nvidia"
    if not venv.is_dir():
        # Entorno sin .venv local (p.ej. instalación global): confiar en PATH
        return True
    found = False
    for pkg in ("cublas", "cudnn", "cuda_nvrtc"):
        bin_dir = venv / pkg / "bin"
        if bin_dir.is_dir():
            os.add_dll_directory(str(bin_dir))
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
            if pkg == "cublas":
                found = True
    return found


def cuda_available() -> bool:
    """True si ctranslate2 ve al menos un dispositivo CUDA usable."""
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() < 1:
            return False
        return _ensure_cuda_dlls()
    except Exception:  # noqa: BLE001
        return False


class FasterWhisperSTT:
    name = "faster-whisper"

    def __init__(
        self,
        model_size: str = "small",
        *,
        device: str = "auto",
        compute_type: str | None = None,
        language: str = "es",
        download_root: str | Path | None = None,
        initial_prompt: str | None = None,
        pad_ms: int = 400,
        beam_size: int = 5,
    ) -> None:
        self.model_size = model_size
        self.device = device
        # Resolución perezosa en load(): 'auto' -> cuda/float16 o cpu/int8.
        self.compute_type = compute_type
        self._resolved_device = device
        self._resolved_compute = compute_type
        self.language = language
        self.download_root = Path(download_root) if download_root else None
        # Sesgo del nombre propio: sin esto Whisper transcribe «Jarvis»
        # como «Ferris», «Carlys», «Pudries», etc. (verificado en Fase 3).
        self.initial_prompt = initial_prompt or (
            "Transcripción en español. El asistente se llama JARVIS."
        )
        self.pad_ms = pad_ms
        self.beam_size = beam_size
        self._load_lock = threading.Lock()
        self._model = None
        self.last_transcribe_ms: float = 0.0

    def load(self) -> None:
        with self._load_lock:
            self._load_once()

    def _load_once(self) -> None:
        if self._model is not None:
            return
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise STTError(
                "faster-whisper no está instalado: pip install faster-whisper"
            ) from exc
        kwargs = {}
        if self.download_root is not None:
            kwargs["download_root"] = str(self.download_root)
        device, compute_type = self._resolve_device()
        try:
            self._model = WhisperModel(
                self.model_size,
                device=device,
                compute_type=compute_type,
                **kwargs,
            )
            self._resolved_device = device
            self._resolved_compute = compute_type
        except Exception:
            # CUDA falló en runtime (driver/DLL): reintentar en CPU int8
            if device == "cpu":
                raise
            self._model = WhisperModel(
                self.model_size,
                device="cpu",
                compute_type="int8",
                **kwargs,
            )
            self._resolved_device = "cpu"
            self._resolved_compute = "int8"

    def _resolve_device(self) -> tuple[str, str]:
        """'auto' -> ('cuda','float16') si hay GPU; si no ('cpu','int8').
        Valores explícitos se respetan (compute_type por defecto según
        dispositivo: float16 en cuda, int8 en cpu)."""
        if self.device != "auto":
            ct = self.compute_type or ("float16" if self.device == "cuda" else "int8")
            return self.device, ct
        # Seguridad Windows: CTranslate2 puede cargar el modelo CUDA
        # correctamente y abortar Python SIN EXCEPCIÓN en la primera
        # transcripción cuando otra DLL cuDNN aparece antes en PATH.
        # El usuario reprodujo: "Could not load symbol cudnnGetLibConfig.
        # Error code 127" y desaparición completa de FastAPI.
        # `auto` debe elegir una ruta estable: CPU/int8 mientras la
        # instalación CUDA/cuDNN de Windows no esté validada. Si una
        # instalación ya funciona en GPU, el usuario puede seleccionar
        # explícitamente `JARVIS_STT_DEVICE=cuda` para conservarla.
        if os.name == "nt":
            return "cpu", "int8"
        if cuda_available():
            return "cuda", self.compute_type or "float16"
        return "cpu", self.compute_type or "int8"

    def is_ready(self) -> bool:
        return self._model is not None

    def status(self) -> dict:
        """Disponibilidad STT en tres niveles (sin cargar el modelo).

        - engine_installed: paquete faster-whisper importable.
        - model_downloaded: archivos del modelo presentes en download_root.
        - loaded: modelo cargado en memoria (is_ready).
        """
        engine_installed = False
        try:
            import faster_whisper  # noqa: F401
            engine_installed = True
        except ImportError:
            pass
        model_downloaded = False
        if self.download_root is not None:
            model_dir = self.download_root / f"models--Systran--faster-whisper-{self.model_size}"
            model_downloaded = model_dir.is_dir()
        return {
            "engine": self.name,
            "model": self.model_size,
            "device": self._resolved_device,
            "compute_type": self._resolved_compute,
            "engine_installed": engine_installed,
            "model_downloaded": model_downloaded,
            "loaded": self._model is not None,
            "ready": self._model is not None,
        }

    def transcribe_conversation(self, audio: np.ndarray, *, sample_rate: int, initial_prompt: str | None) -> str:
        return self.transcribe(audio, sample_rate=sample_rate, initial_prompt=initial_prompt, conversational=True)

    def transcribe(
        self,
        audio: np.ndarray,
        *,
        sample_rate: int,
        initial_prompt: str | None = None,
        conversational: bool = False,
    ) -> str:
        if self._model is None:
            self.load()
        if audio.size == 0:
            return ""
        # faster-whisper espera 16kHz float32
        if sample_rate != 16000:
            audio = _resample(audio, sample_rate, 16000)
        audio = audio.astype(np.float32)
        # Padding de silencio: Whisper rinde mal con clips <1s sin contexto
        if self.pad_ms > 0 and (not conversational or audio.size < 16000):
            n = int(16000 * self.pad_ms / 1000)
            audio = np.concatenate(
                [np.zeros(n, np.float32), audio, np.zeros(n, np.float32)]
            )
        # Normalizar a [-1, 1] por seguridad
        peak = float(np.max(np.abs(audio))) if audio.size else 0.0
        if peak > 1.5:
            audio = audio / peak
        # MARK 7.16: initial_prompt opcional por llamada. Permite usar un
        # prompt diferente para transcripción de comandos (LISTENING) vs
        # detección de wake word (STANDBY). Si es None, usa self.initial_prompt.
        prompt = initial_prompt if initial_prompt is not None else self.initial_prompt
        start = time.perf_counter()
        try:
            options = dict(language=self.language, vad_filter=False,
                           condition_on_previous_text=False, initial_prompt=prompt)
            fast = conversational and self.beam_size > 1
            if fast:
                segments, _ = self._model.transcribe(audio, beam_size=1, temperature=0.0, **options)
                decoded = list(segments)
                # Un fragmento dudoso merece la misma búsqueda que antes.
                fast = bool(decoded) and all(seg.text.strip() and seg.avg_logprob >= -1.0
                                             and seg.compression_ratio <= 2.4 for seg in decoded)
            if not fast:
                segments, _ = self._model.transcribe(audio, beam_size=self.beam_size, **options)
                decoded = list(segments)
            text = " ".join(seg.text.strip() for seg in decoded).strip()
        except Exception as exc:  # noqa: BLE001
            raise STTError(f"error de transcripción: {exc}") from exc
        self.last_transcribe_ms = (time.perf_counter() - start) * 1000
        return text


def _resample(audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """Remuestreo lineal simple (suficiente para voz)."""
    if src_sr == dst_sr:
        return audio
    ratio = dst_sr / src_sr
    n_out = int(len(audio) * ratio)
    if n_out == 0:
        return audio[:0]
    x_old = np.linspace(0, 1, len(audio), endpoint=False)
    x_new = np.linspace(0, 1, n_out, endpoint=False)
    return np.interp(x_new, x_old, audio).astype(np.float32)
