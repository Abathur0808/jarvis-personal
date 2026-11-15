"""Verificación de hablantes usando SpeechBrain ECAPA-TDNN.

Implementa speaker verification local con embeddings de voz.
No utiliza transcripciones STT como sustituto de biometría.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
from functools import wraps
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torchaudio


@dataclass
class SpeakerEmbedding:
    """Embedding de voz de un hablante."""
    
    speaker_id: str
    embedding: np.ndarray
    created_at: float
    sample_count: int = 1
    quality_score: float = 0.0
    
    def to_dict(self) -> dict[str, Any]:
        return {
            "speaker_id": self.speaker_id,
            "embedding": self.embedding.tolist(),
            "created_at": float(self.created_at),
            "sample_count": int(self.sample_count),
            "quality_score": float(self.quality_score),
        }
    
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SpeakerEmbedding":
        return cls(
            speaker_id=data["speaker_id"],
            embedding=np.array(data["embedding"], dtype=np.float32),
            created_at=data["created_at"],
            sample_count=data.get("sample_count", 1),
            quality_score=data.get("quality_score", 0.0),
        )


@dataclass
class VerificationResult:
    """Resultado de verificación de hablante."""
    
    is_verified: bool
    confidence: float
    speaker_id: str | None = None
    best_match_id: str | None = None
    best_match_score: float = 0.0
    threshold: float = 0.5
    
    def to_dict(self) -> dict[str, Any]:
        return {
            "is_verified": self.is_verified,
            "confidence": self.confidence,
            "speaker_id": self.speaker_id,
            "best_match_id": self.best_match_id,
            "best_match_score": self.best_match_score,
            "threshold": self.threshold,
        }


def _locked(method):
    @wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapper


class SpeakerVerifier:
    """Verificador de hablantes usando SpeechBrain ECAPA-TDNN.
    
    Modelo: speechbrain/spkrec-ecapa-voxceleb
    Licencia: Apache 2.0
    """
    
    # Modelo pre-entrenado de SpeechBrain
    MODEL_ID = "speechbrain/spkrec-ecapa-voxceleb"
    
    def __init__(
        self,
        *,
        device: str = "auto",
        threshold: float = 0.5,
        model_cache_dir: Path | None = None,
    ) -> None:
        self._device = self._resolve_device(device)
        self._threshold = threshold
        self._model_cache_dir = model_cache_dir or Path("data/speaker_models")
        self._model_cache_dir.mkdir(parents=True, exist_ok=True)
        
        self._model = None
        self._embeddings: dict[str, SpeakerEmbedding] = {}
        self._lock = threading.RLock()
        self._load_embeddings()
    
    def _resolve_device(self, device: str) -> torch.device:
        """Resuelve el dispositivo de cómputo."""
        if device == "auto":
            if torch.cuda.is_available():
                return torch.device("cuda")
            return torch.device("cpu")
        return torch.device(device)
    
    @_locked
    def prepare(self) -> None:
        """Carga y prepara ECAPA-TDNN antes de iniciar una captura biométrica.

        La descarga/carga inicial puede tardar; debe ejecutarse en un worker
        y mostrarse como una etapa explícita del onboarding, no después de
        capturar la última frase.
        """
        self._load_model()

    @_locked
    def _load_model(self) -> None:
        """Carga el modelo ECAPA-TDNN de SpeechBrain."""
        if self._model is not None:
            return
        
        try:
            from speechbrain.pretrained import EncoderClassifier
            
            # Cargar modelo pre-entrenado
            self._model = EncoderClassifier.from_hparams(
                source=self.MODEL_ID,
                savedir=str(self._model_cache_dir / "ecapa_tdnn"),
                run_opts={"device": str(self._device)},
            )
        except Exception as exc:
            raise RuntimeError(f"Failed to load speaker verification model: {exc}") from exc
    
    def _load_embeddings(self) -> None:
        """Carga embeddings; nunca convierte corrupción silenciosa en pérdida de identidad."""
        embeddings_file = self._model_cache_dir / "embeddings.json"
        if not embeddings_file.exists():
            return
        try:
            with open(embeddings_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("la raíz debe ser un objeto JSON")
            loaded: dict[str, SpeakerEmbedding] = {}
            for speaker_id, emb_data in data.items():
                if not isinstance(emb_data, dict):
                    raise ValueError(f"embedding inválido para {speaker_id}")
                embedding = SpeakerEmbedding.from_dict(emb_data)
                if embedding.speaker_id != speaker_id:
                    raise ValueError(f"ID inconsistente para {speaker_id}")
                if (
                    embedding.embedding.ndim != 1
                    or embedding.embedding.size == 0
                    or not np.all(np.isfinite(embedding.embedding))
                ):
                    raise ValueError(f"vector inválido para {speaker_id}")
                loaded[speaker_id] = embedding
            self._embeddings = loaded
        except Exception as exc:
            raise RuntimeError(
                f"No se pudieron cargar las huellas biométricas desde {embeddings_file}; "
                "el archivo original se conserva y la verificación debe permanecer bloqueada."
            ) from exc

    @_locked
    def _save_embeddings(self) -> None:
        """Guarda embeddings con reemplazo atómico para evitar JSON truncados."""
        embeddings_file = self._model_cache_dir / "embeddings.json"
        data = {sid: emb.to_dict() for sid, emb in self._embeddings.items()}
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=embeddings_file.parent,
                prefix=f".{embeddings_file.name}.",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temp_path = Path(stream.name)
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, embeddings_file)
        finally:
            if temp_path is not None and temp_path.exists():
                temp_path.unlink()
    
    def extract_embedding(self, audio: np.ndarray, sample_rate: int = 16000) -> np.ndarray:
        """Extrae embedding de voz de un segmento de audio.
        
        Args:
            audio: Array numpy de audio (float32, mono)
            sample_rate: Tasa de muestreo en Hz
            
        Returns:
            Embedding vector (numpy array)
        """
        self._load_model()
        
        # Convertir a tensor de PyTorch
        waveform = torch.from_numpy(audio).float().unsqueeze(0).to(self._device)
        
        # Asegurar sample rate correcto
        if sample_rate != 16000:
            # Resamplear si es necesario
            waveform = torchaudio.functional.resample(waveform, sample_rate, 16000)
        
        # Extraer embedding
        with torch.no_grad():
            embedding = self._model.encode_batch(waveform)
            embedding = embedding.squeeze().cpu().numpy()
        
        # Normalizar embedding
        embedding = embedding / (np.linalg.norm(embedding) + 1e-8)
        
        return embedding
    
    @_locked
    def register_speaker(
        self,
        speaker_id: str,
        audio_samples: list[np.ndarray],
        sample_rate: int = 16000,
        quality_threshold: float = 0.002,
    ) -> SpeakerEmbedding:
        """Registra un nuevo hablante con múltiples muestras.
        
        Args:
            speaker_id: ID único del hablante
            audio_samples: Lista de arrays numpy con muestras de audio
            sample_rate: Tasa de muestreo
            quality_threshold: Umbral mínimo de calidad de audio
            
        Returns:
            SpeakerEmbedding del hablante registrado
        """
        if not audio_samples:
            raise ValueError("No audio samples provided")
        if sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        if not 0.0 <= quality_threshold <= 1.0:
            raise ValueError("quality_threshold must be between 0 and 1")

        # Validar calidad en audio float32 normalizado (-1..1). El umbral
        # por defecto debe representar una señal útil de micrófono, no exigir
        # RMS 0.3, que es una amplitud extraordinariamente alta para voz real.
        valid_samples = []
        for sample in audio_samples:
            signal = np.asarray(sample, dtype=np.float32).reshape(-1)
            if signal.size < int(0.5 * sample_rate):
                continue
            if not np.all(np.isfinite(signal)):
                continue

            peak = float(np.max(np.abs(signal)))
            rms = float(np.sqrt(np.mean(np.square(signal), dtype=np.float64)))
            clipped_ratio = float(np.mean(np.abs(signal) >= 0.999))
            if (
                rms < quality_threshold
                or peak < 0.005
                or peak > 1.0
                or clipped_ratio > 0.01
            ):
                continue

            valid_samples.append(signal)
        
        if not valid_samples:
            raise ValueError("No valid audio samples after quality check")
        
        # Extraer embeddings de cada muestra
        embeddings = []
        for sample in valid_samples:
            emb = self.extract_embedding(sample, sample_rate)
            embeddings.append(emb)
        
        # Promediar embeddings
        avg_embedding = np.mean(embeddings, axis=0)
        avg_embedding = avg_embedding / (np.linalg.norm(avg_embedding) + 1e-8)
        
        # Calcular score de calidad promedio
        quality_scores = []
        for sample in valid_samples:
            rms = np.sqrt(np.mean(sample ** 2))
            peak = np.max(np.abs(sample))
            # Score basado en RMS y peak
            score = min(rms * 10, 1.0) * min(peak * 5, 1.0)
            quality_scores.append(score)
        
        avg_quality = np.mean(quality_scores) if quality_scores else 0.0
        
        # Crear embedding del hablante
        speaker_embedding = SpeakerEmbedding(
            speaker_id=speaker_id,
            embedding=avg_embedding,
            created_at=time.time(),
            sample_count=len(valid_samples),
            quality_score=avg_quality,
        )
        
        # Guardar
        self._embeddings[speaker_id] = speaker_embedding
        self._save_embeddings()
        
        return speaker_embedding
    
    @_locked
    def verify_speaker(
        self,
        audio: np.ndarray,
        sample_rate: int = 16000,
        threshold: float | None = None,
    ) -> VerificationResult:
        """Verifica si el audio corresponde a un hablante registrado.
        
        Args:
            audio: Array numpy de audio
            sample_rate: Tasa de muestreo
            threshold: Umbral de confianza (usa el configurado si None)
            
        Returns:
            VerificationResult con resultado de verificación
        """
        if not self._embeddings:
            return VerificationResult(
                is_verified=False,
                confidence=0.0,
                threshold=threshold or self._threshold,
            )
        
        # Extraer embedding del audio de prueba
        test_embedding = self.extract_embedding(audio, sample_rate)
        
        # Calcular similitud con cada hablante registrado
        similarities = {}
        for speaker_id, speaker_emb in self._embeddings.items():
            # Similitud coseno
            similarity = np.dot(test_embedding, speaker_emb.embedding)
            similarities[speaker_id] = float(similarity)
        
        # Encontrar mejor coincidencia
        best_match_id = max(similarities, key=similarities.get)
        best_match_score = similarities[best_match_id]
        
        # Determinar si está verificado
        threshold = threshold or self._threshold
        is_verified = best_match_score >= threshold
        
        # Calcular confianza normalizada
        confidence = min(best_match_score / threshold, 1.0) if threshold > 0 else 0.0
        
        return VerificationResult(
            is_verified=is_verified,
            confidence=confidence,
            speaker_id=best_match_id if is_verified else None,
            best_match_id=best_match_id,
            best_match_score=best_match_score,
            threshold=threshold,
        )
    
    @_locked
    def update_speaker(
        self,
        speaker_id: str,
        audio: np.ndarray,
        sample_rate: int = 16000,
        weight: float = 0.3,
    ) -> SpeakerEmbedding:
        """Actualiza el perfil de un hablante con nueva muestra.
        
        Args:
            speaker_id: ID del hablante
            audio: Nueva muestra de audio
            sample_rate: Tasa de muestreo
            weight: Peso de la nueva muestra (0-1)
            
        Returns:
            SpeakerEmbedding actualizado
        """
        if speaker_id not in self._embeddings:
            raise ValueError(f"Speaker {speaker_id} not found")
        
        # Extraer embedding de la nueva muestra
        new_embedding = self.extract_embedding(audio, sample_rate)
        
        # Actualizar embedding con promedio ponderado
        old_embedding = self._embeddings[speaker_id].embedding
        updated_embedding = (1 - weight) * old_embedding + weight * new_embedding
        updated_embedding = updated_embedding / (np.linalg.norm(updated_embedding) + 1e-8)
        
        # Actualizar
        self._embeddings[speaker_id].embedding = updated_embedding
        self._embeddings[speaker_id].sample_count += 1
        self._embeddings[speaker_id].created_at = time.time()
        
        self._save_embeddings()
        
        return self._embeddings[speaker_id]
    
    @_locked
    def delete_speaker(self, speaker_id: str) -> bool:
        """Elimina un hablante registrado."""
        if speaker_id in self._embeddings:
            del self._embeddings[speaker_id]
            self._save_embeddings()
            return True
        return False
    
    @_locked
    def list_speakers(self) -> list[str]:
        """Lista todos los hablantes registrados."""
        return list(self._embeddings.keys())
    
    @_locked
    def get_speaker_info(self, speaker_id: str) -> dict[str, Any] | None:
        """Obtiene información de un hablante."""
        if speaker_id not in self._embeddings:
            return None
        
        emb = self._embeddings[speaker_id]
        return {
            "speaker_id": speaker_id,
            "sample_count": emb.sample_count,
            "quality_score": emb.quality_score,
            "created_at": emb.created_at,
            "embedding_dim": len(emb.embedding),
        }
    
    @_locked
    def clear_all(self) -> None:
        """Elimina todos los perfiles de hablantes."""
        self._embeddings.clear()
        self._save_embeddings()
