"""Opt-in, local, fail-closed speaker gate for voice turns.

Reuses the explicit enrollment created by onboarding. This is a speaker
filter, not liveness detection or strong authentication. Runs only in the
voice worker, never in the audio callback. No audio or embeddings leave PC.
"""
from dataclasses import dataclass
import json
from pathlib import Path
import math
import numpy as np


@dataclass(frozen=True)
class GateResult:
    accepted: bool
    reason: str
    score: float = 0.0


class LiveSpeakerGate:
    def __init__(self, data_dir, threshold=0.5):
        self.data_dir = Path(data_dir)
        self.threshold = float(threshold)
        self._verifier = None
        self._version = None

    def check(self, user_id, audio, sample_rate):
        try:
            state_path = self.data_dir / "onboarding_state.json"
            # These are the same paths used by the onboarding API.
            models = Path("data/speaker_models")
            profiles_path = Path("data/speaker_profiles/profiles.json")
            embeddings_path = models / "embeddings.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            speaker_id = state.get("primary_speaker_id")
            if (state.get("status") != "completed"
                    or (state.get("user_id") or "default") != user_id
                    or speaker_id != f"speaker_{user_id}"):
                return GateResult(False, "profile_missing_or_mismatch")
            profiles = json.loads(profiles_path.read_text(encoding="utf-8"))
            profile = profiles.get(speaker_id, {})
            if profile.get("is_authorized") is not True:
                return GateResult(False, "profile_not_authorized")
            pcm = np.asarray(audio, dtype=np.float32).reshape(-1)
            if sample_rate <= 0 or pcm.size < sample_rate // 2 or not np.isfinite(pcm).all():
                return GateResult(False, "insufficient_audio")
            # Reload if enrollment is changed; never accept a stale embedding.
            version = embeddings_path.stat().st_mtime_ns
            if self._verifier is None or version != self._version:
                from backend.voice.speaker.verification import SpeakerVerifier
                self._verifier = SpeakerVerifier(device="cpu", threshold=self.threshold,
                                                 model_cache_dir=models)
                self._version = version
            if speaker_id not in self._verifier.list_speakers():
                return GateResult(False, "embedding_missing")
            result = self._verifier.verify_speaker(pcm, sample_rate=sample_rate,
                                                   threshold=self.threshold)
            score = float(result.best_match_score)
            if not math.isfinite(score):
                return GateResult(False, "invalid_score")
            accepted = bool(result.is_verified and result.speaker_id == speaker_id)
            return GateResult(accepted, "accepted" if accepted else "different_or_uncertain_speaker", score)
        except Exception:
            return GateResult(False, "verification_unavailable")
