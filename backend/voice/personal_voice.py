"""A local voice reference and speaker profile for VoxLock."""

from __future__ import annotations

import os
import tempfile
import threading
from zipfile import BadZipFile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from backend.voice.speaker.live_gate import GateResult

SAMPLE_RATE = 16000
SPEAKER_THRESHOLD = 0.5
MATCHED_AUDIO_VERSION = 2


def _speaker_audio(pcm: np.ndarray) -> np.ndarray | None:
    """Trim the quiet edges without cutting pauses inside the utterance."""
    if pcm.size < SAMPLE_RATE // 2 or not np.isfinite(pcm).all():
        return None
    frame = SAMPLE_RATE // 50
    blocks = pcm[: pcm.size // frame * frame].reshape(-1, frame)
    rms = np.sqrt(np.mean(blocks ** 2, axis=1))
    floor = max(0.0007, 0.08 * float(np.percentile(rms, 95)))
    voiced = np.flatnonzero(rms >= floor)
    if voiced.size < 3:
        return None
    pad = SAMPLE_RATE // 8
    start = max(0, int(voiced[0]) * frame - pad)
    end = min(pcm.size, (int(voiced[-1]) + 1) * frame + pad)
    # Keep at least half a second for short replies such as confirmations.
    if end - start < SAMPLE_RATE // 2:
        start = max(0, min(start, pcm.size - SAMPLE_RATE // 2))
        end = max(end, start + SAMPLE_RATE // 2)
    return pcm[start:end]


@dataclass(frozen=True)
class VoiceProfile:
    user_id: str
    device_id: str
    reference: np.ndarray
    embedding: np.ndarray
    version: int = 1


class PersonalVoice:
    def __init__(self, data_dir: Path):
        self.path = data_dir / "voice_setup" / "profile.npz"
        self._model = None
        self._verifier = None
        self._lock = threading.RLock()
        self.profile = None
        self.load_error = None
        if self.path.is_file():
            try:
                with np.load(self.path, allow_pickle=False) as data:
                    self.profile = VoiceProfile(
                        str(data["user_id"].item()), str(data["device_id"].item()),
                        np.asarray(data["reference"], dtype=np.float32),
                        np.asarray(data["embedding"], dtype=np.float32),
                        int(data["version"].item()) if "version" in data else 1,
                    )
                self._validate(self.profile)
            except (OSError, ValueError, KeyError, EOFError, BadZipFile):
                self.profile = None
                self.load_error = "No pude leer el perfil de aislamiento guardado."

    @staticmethod
    def _validate(profile: VoiceProfile) -> None:
        if (profile.version not in (1, MATCHED_AUDIO_VERSION)
                or profile.reference.shape != (3 * SAMPLE_RATE,)
                or not np.isfinite(profile.reference).all()
                or profile.embedding.ndim != 1 or not profile.embedding.size
                or not np.isfinite(profile.embedding).all()
                or not 0.99 <= np.linalg.norm(profile.embedding) <= 1.01):
            raise ValueError("Perfil de voz inválido.")

    def prepare(self) -> None:
        with self._lock:
            if self._model is None:
                from voxlock import VoxLock
                model = VoxLock(precision="int8", threads=1)
                for session in (model.enroll, model.chunk):
                    if session.get_providers() != ["CPUExecutionProvider"]:
                        session.set_providers(["CPUExecutionProvider"])
                self._model = model
            if self._verifier is None:
                from backend.voice.speaker.verification import SpeakerVerifier
                verifier = SpeakerVerifier(
                    device="cpu", threshold=SPEAKER_THRESHOLD,
                    model_cache_dir=Path("data/speaker_models"),
                )
                verifier._load_model()
                self._verifier = verifier

    def embedding(self, pcm: np.ndarray) -> np.ndarray:
        with self._lock:
            self.prepare()
            vector = np.asarray(
                self._verifier.extract_embedding(pcm, SAMPLE_RATE), dtype=np.float32,
            ).ravel()
        norm = np.linalg.norm(vector)
        if not np.isfinite(norm) or norm < 1e-6:
            raise ValueError("La muestra no produjo una referencia de voz válida.")
        return vector / norm

    def _isolate(self, reference: np.ndarray, pcm: np.ndarray) -> np.ndarray:
        with self._lock:
            self.prepare()
            result = np.asarray(self._model.isolate(pcm, sample=reference), dtype=np.float32)
        if result.shape != pcm.shape or not np.isfinite(result).all():
            raise ValueError("VoxLock devolvió audio inválido.")
        return result

    def isolate(self, profile: VoiceProfile, pcm: np.ndarray) -> np.ndarray:
        return self._isolate(profile.reference, pcm)

    def enroll(self, user_id: str, device_id: str, reference: np.ndarray, pcm: np.ndarray) -> VoiceProfile:
        # Match the verification path: the same gain, VoxLock reference and
        # edge trimming are used for the enrollment and the incoming query.
        processed = _speaker_audio(self._isolate(reference, pcm))
        if processed is None:
            raise ValueError("No quedó suficiente voz en la referencia después del aislamiento. Grábala de nuevo.")
        profile = VoiceProfile(user_id, device_id, reference, self.embedding(processed), MATCHED_AUDIO_VERSION)
        self._validate(profile)
        return profile

    def check(self, profile: VoiceProfile, pcm: np.ndarray) -> GateResult:
        if profile.version == MATCHED_AUDIO_VERSION:
            audio = _speaker_audio(pcm)
        else:
            audio = pcm if (pcm.size >= SAMPLE_RATE // 2 and np.isfinite(pcm).all()
                            and np.sqrt(np.mean(pcm ** 2)) >= 0.0007) else None
        if audio is None:
            return GateResult(False, "insufficient_audio")
        score = float(np.dot(self.embedding(audio), profile.embedding))
        accepted = score >= SPEAKER_THRESHOLD
        return GateResult(accepted, "accepted" if accepted else "different_or_uncertain_speaker", score)

    def save(self, profile: VoiceProfile) -> None:
        self._validate(profile)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, suffix=".npz", delete=False) as tmp:
                staged = Path(tmp.name)
                try:
                    np.savez(
                        tmp, user_id=profile.user_id, device_id=profile.device_id,
                        reference=profile.reference, embedding=profile.embedding,
                        version=profile.version,
                    )
                except Exception:
                    tmp.close()
                    staged.unlink(missing_ok=True)
                    raise
            try:
                os.replace(staged, self.path)
            finally:
                staged.unlink(missing_ok=True)
            self.profile = profile
            self.load_error = None

    def matching(self, user_id: str, device_id: str | None) -> VoiceProfile | None:
        profile = self.profile
        if profile and profile.user_id == user_id and profile.device_id == device_id:
            return profile
        return None
