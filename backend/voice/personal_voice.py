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


@dataclass(frozen=True)
class VoiceProfile:
    user_id: str
    device_id: str
    reference: np.ndarray
    embedding: np.ndarray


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
                    )
                self._validate(self.profile)
            except (OSError, ValueError, KeyError, EOFError, BadZipFile):
                self.profile = None
                self.load_error = "No pude leer el perfil de aislamiento guardado."

    @staticmethod
    def _validate(profile: VoiceProfile) -> None:
        if (profile.reference.shape != (3 * SAMPLE_RATE,)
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

    def isolate(self, profile: VoiceProfile, pcm: np.ndarray) -> np.ndarray:
        with self._lock:
            self.prepare()
            result = np.asarray(self._model.isolate(pcm, sample=profile.reference), dtype=np.float32)
        if result.shape != pcm.shape or not np.isfinite(result).all():
            raise ValueError("VoxLock devolvió audio inválido.")
        return result

    def check(self, profile: VoiceProfile, pcm: np.ndarray) -> GateResult:
        if pcm.size < SAMPLE_RATE // 2 or np.sqrt(np.mean(pcm ** 2)) < 0.0007:
            return GateResult(False, "insufficient_audio")
        score = float(np.dot(self.embedding(pcm), profile.embedding))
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
