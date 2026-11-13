"""Sistema de precarga y caché del banco de frases.

Precarga las frases más frecuentes al iniciar JARVIS y las mantiene
disponibles para reproducción inmediata sin latencia de síntesis.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from backend.voice.phrases import PHRASE_BANK, get_phrase_count


class PhraseCache:
    """Caché de frases sintetizadas para reproducción inmediata."""
    
    def __init__(self, cache_dir: Path | None = None):
        self._cache_dir = cache_dir or Path("data/phrase_cache")
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._memory_cache: dict[str, tuple[np.ndarray, int]] = {}
        self._metadata: dict[str, Any] = {}
        self._load_metadata()
    
    def _load_metadata(self) -> None:
        """Carga los metadatos de la caché desde disco."""
        meta_path = self._cache_dir / "metadata.json"
        if meta_path.exists():
            try:
                with open(meta_path, 'r', encoding='utf-8') as f:
                    self._metadata = json.load(f)
            except Exception:
                self._metadata = {}
    
    def _save_metadata(self) -> None:
        """Guarda los metadatos de la caché en disco."""
        meta_path = self._cache_dir / "metadata.json"
        try:
            with open(meta_path, 'w', encoding='utf-8') as f:
                json.dump(self._metadata, f, indent=2, ensure_ascii=False)
        except Exception:
            pass
    
    def get_phrase_path(self, phrase: str) -> Path:
        """Obtiene la ruta del archivo de audio para una frase."""
        # Crear un hash simple de la frase para el nombre de archivo
        import hashlib
        phrase_hash = hashlib.md5(phrase.encode('utf-8')).hexdigest()[:16]
        return self._cache_dir / f"phrase_{phrase_hash}.npy"
    
    def is_cached(self, phrase: str) -> bool:
        """Verifica si una frase está en caché."""
        return phrase in self._memory_cache or self.get_phrase_path(phrase).exists()
    
    def get_cached_audio(self, phrase: str) -> tuple[np.ndarray, int] | None:
        """Obtiene el audio cacheado de una frase."""
        if phrase in self._memory_cache:
            return self._memory_cache[phrase]
        
        phrase_path = self.get_phrase_path(phrase)
        if phrase_path.exists():
            try:
                audio = np.load(phrase_path).astype(np.float32, copy=False)
                # Cada entrada ya conserva su frecuencia en metadata.json.
                # Forzar 16 kHz al reabrirla deformaba velocidad/tono en
                # voces que sintetizan a 22.05/24 kHz u otra frecuencia.
                info = self._metadata.get(phrase, {})
                sample_rate = int(info.get("sample_rate", 16000)) if isinstance(info, dict) else 16000
                if sample_rate <= 0:
                    sample_rate = 16000
                self._memory_cache[phrase] = (audio, sample_rate)
                return (audio, sample_rate)
            except Exception:
                return None
        
        return None
    
    def cache_phrase(self, phrase: str, audio: np.ndarray, sample_rate: int) -> None:
        """Cachea el audio de una frase."""
        self._memory_cache[phrase] = (audio, sample_rate)
        
        # Guardar en disco
        phrase_path = self.get_phrase_path(phrase)
        try:
            np.save(phrase_path, audio)
            self._metadata[phrase] = {
                "path": str(phrase_path),
                "sample_rate": sample_rate,
                "cached_at": time.time(),
                "size": len(audio)
            }
            self._save_metadata()
        except Exception:
            pass
    
    def get_cache_stats(self) -> dict[str, Any]:
        """Obtiene estadísticas de la caché."""
        return {
            "total_phrases": get_phrase_count(),
            "cached_phrases": len(self._memory_cache),
            "disk_cached": len(self._metadata),
            "cache_dir": str(self._cache_dir),
            "memory_usage_mb": sum(
                len(audio) * 4 / (1024 * 1024)  # float32 = 4 bytes
                for audio, _ in self._memory_cache.values()
            )
        }
    
    def clear_cache(self) -> None:
        """Limpia toda la caché."""
        self._memory_cache.clear()
        self._metadata.clear()
        self._save_metadata()
        
        # Eliminar archivos del disco
        for file in self._cache_dir.glob("phrase_*.npy"):
            try:
                file.unlink()
            except Exception:
                pass


class PhrasePreloader:
    """Precargador de frases frecuentes."""
    
    def __init__(self, tts_engine: Any, cache: PhraseCache):
        self._tts = tts_engine
        self._cache = cache
        self._is_loading = False
        self._load_task: asyncio.Task | None = None
    
    async def preload_frequent_phrases(self, max_phrases: int = 50) -> None:
        """Precarga las frases más frecuentes."""
        if self._is_loading:
            return
        
        self._is_loading = True
        try:
            # Obtener las frases más importantes para precargar
            frequent_phrases = self._get_frequent_phrases(max_phrases)
            
            # Sintetizar y cachear cada frase
            for phrase in frequent_phrases:
                if self._cache.is_cached(phrase):
                    continue
                
                try:
                    # Sintetizar la frase
                    audio = await asyncio.to_thread(self._tts.synthesize, phrase)
                    sample_rate = getattr(self._tts, 'sample_rate', 16000)
                    
                    # Cachear el audio
                    self._cache.cache_phrase(phrase, audio, sample_rate)
                    
                    # Pequeña pausa para no saturar el TTS
                    await asyncio.sleep(0.1)
                    
                except Exception as e:
                    print(f"Warning: Failed to preload phrase '{phrase}': {e}")
                    continue
        
        finally:
            self._is_loading = False
    
    def _get_frequent_phrases(self, max_phrases: int) -> list[str]:
        """Obtiene las frases más frecuentes para precargar."""
        frequent = []
        
        # Prioridad 1: Frases de onboarding (críticas para la primera experiencia)
        onboarding_phrases = PHRASE_BANK.get("onboarding", [])[:10]
        frequent.extend(onboarding_phrases)
        
        # Prioridad 2: Saludos y confirmaciones (usados frecuentemente)
        greetings = PHRASE_BANK.get("greetings", [])[:5]
        confirmations = PHRASE_BANK.get("confirmations", [])[:5]
        frequent.extend(greetings)
        frequent.extend(confirmations)
        
        # Prioridad 3: Inicios de respuesta (para continuidad de voz)
        response_starters = PHRASE_BANK.get("response_starters", [])[:10]
        frequent.extend(response_starters)
        
        # Prioridad 4: Transiciones y conectores
        transitions = PHRASE_BANK.get("transitions", [])[:5]
        connectors = PHRASE_BANK.get("connectors", [])[:5]
        frequent.extend(transitions)
        frequent.extend(connectors)
        
        # Prioridad 5: Progreso y acciones
        progress = PHRASE_BANK.get("progress", [])[:5]
        actions = PHRASE_BANK.get("actions", [])[:5]
        frequent.extend(progress)
        frequent.extend(actions)
        
        # Limitar al máximo solicitado
        return frequent[:max_phrases]
    
    def start_preloading(self, max_phrases: int = 50) -> None:
        """Inicia la precarga en segundo plano."""
        if self._load_task is not None and not self._load_task.done():
            return
        
        self._load_task = asyncio.create_task(
            self.preload_frequent_phrases(max_phrases)
        )
    
    def is_loading(self) -> bool:
        """Verifica si la precarga está en curso."""
        return self._is_loading
    
    async def wait_for_preload(self) -> None:
        """Espera a que termine la precarga."""
        if self._load_task is not None:
            await self._load_task


# Instancia global del caché
_phrase_cache: PhraseCache | None = None
_phrase_preloader: PhrasePreloader | None = None


def get_phrase_cache() -> PhraseCache:
    """Obtiene la instancia global del caché de frases."""
    global _phrase_cache
    if _phrase_cache is None:
        _phrase_cache = PhraseCache()
    return _phrase_cache


def get_phrase_preloader(tts_engine: Any) -> PhrasePreloader:
    """Obtiene la instancia global del precargador."""
    global _phrase_preloader
    if _phrase_preloader is None:
        cache = get_phrase_cache()
        _phrase_preloader = PhrasePreloader(tts_engine, cache)
    return _phrase_preloader


def initialize_phrase_system(tts_engine: Any) -> None:
    """Inicializa el sistema de frases."""
    cache = get_phrase_cache()
    preloader = get_phrase_preloader(tts_engine)
    
    # Iniciar precarga en segundo plano (solo si hay event loop)
    try:
        import asyncio
        asyncio.get_running_loop()
        preloader.start_preloading(max_phrases=50)
    except RuntimeError:
        # No hay event loop, la precarga se hará manualmente
        pass
    
    print(f"Phrase system initialized: {get_phrase_count()} phrases available")
    print(f"Cache stats: {cache.get_cache_stats()}")
