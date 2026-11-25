"""Audio del catálogo, direccionado por voz y texto y reutilizable entre sesiones."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from zipfile import BadZipFile

import numpy as np

from backend.voice.phrases import get_phrase_count


class PhraseCache:
    def __init__(self, cache_dir: Path | None = None):
        self._cache_dir = cache_dir or Path("data/phrase_cache")
        self._memory_cache: dict[str, tuple[np.ndarray, int]] = {}

    @classmethod
    def for_voice(cls, root: Path, voice_key: str) -> PhraseCache:
        return cls(root / hashlib.sha256(voice_key.encode()).hexdigest())

    def get_phrase_path(self, phrase: str) -> Path:
        return self._cache_dir / (hashlib.sha256(phrase.encode()).hexdigest() + ".npz")

    def is_cached(self, phrase: str) -> bool:
        return phrase in self._memory_cache or self.get_phrase_path(phrase).is_file()

    def in_memory(self, phrase: str) -> tuple[np.ndarray, int] | None:
        return self._memory_cache.get(phrase)

    def get_cached_audio(self, phrase: str) -> tuple[np.ndarray, int] | None:
        entry = self.in_memory(phrase)
        if entry is not None:
            return entry
        path = self.get_phrase_path(phrase)
        if not path.is_file():
            return None
        try:
            with np.load(path, allow_pickle=False) as saved:
                audio, rate = saved["audio"], int(saved["sample_rate"])
            if audio.ndim != 1 or not audio.size or rate <= 0:
                return None
        except (OSError, ValueError, KeyError, EOFError, BadZipFile):
            return None
        self._memory_cache[phrase] = (audio, rate)
        return audio, rate

    def cache_phrase(self, phrase: str, audio: np.ndarray, sample_rate: int) -> None:
        if audio.ndim != 1 or not audio.size or sample_rate <= 0:
            raise ValueError("Audio de frase inválido")
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        path = self.get_phrase_path(phrase)
        with tempfile.NamedTemporaryFile(dir=self._cache_dir, delete=False) as temp:
            name = Path(temp.name)
        try:
            with name.open("wb") as target:
                np.savez(target, audio=audio, sample_rate=sample_rate)
            os.replace(name, path)
        finally:
            name.unlink(missing_ok=True)
        self._memory_cache[phrase] = (audio, sample_rate)

    @property
    def ready_count(self) -> int:
        return len(self._memory_cache)

    def get_cache_stats(self) -> dict:
        return {
            "total_phrases": get_phrase_count(),
            "cached_phrases": self.ready_count,
            "disk_cached": sum(1 for _ in self._cache_dir.glob("*.npz")),
            "cache_dir": str(self._cache_dir),
            "memory_usage_mb": sum(a.nbytes for a, _ in self._memory_cache.values()) / 1024**2,
        }

    def clear_cache(self) -> None:
        self._memory_cache.clear()
        for path in self._cache_dir.glob("*.npz"):
            path.unlink(missing_ok=True)
