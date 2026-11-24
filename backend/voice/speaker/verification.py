"""Verificación de hablantes usando SpeechBrain ECAPA-TDNN.

Implementa speaker verification local con embeddings de voz.
No utiliza transcripciones STT como sustituto de biometría.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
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
            "speaker_id": str(self.speaker_id),
            "embedding": np.asarray(self.embedding, dtype=np.float32).reshape(-1).tolist(),
            "created_at": float(self.created_at),
            "sample_count": int(self.sample_count),
            # np.mean(float32[]) devuelve np.float32: json.dump() no lo admite.
            "quality_score": float(self.quality_score),
        }
    
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SpeakerEmbedding":
        return cls(
            speaker_id=data["speaker_id"],
            embedding=np.array(data["embedding"], dtype=np.float32),
            created_at=float(data["created_at"]),
            sample_count=int(data.get("sample_count", 1)),
            quality_score=float(data.get("quality_score", 0.0)),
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
            "confidence": float(self.confidence),
            "speaker_id": self.speaker_id,
            "best_match_id": self.best_match_id,
            "best_match_score": float(self.best_match_score),
            "threshold": float(self.threshold),
        }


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
        self._load_embeddings()
    
    def _resolve_device(self, device: str) -> torch.device:
        """Resuelve el dispositivo de cómputo."""
        if device == "auto":
            if torch.cuda.is_available():
                return torch.device("cuda")
            return torch.device("cpu")
        return torch.device(device)
    
    def _load_model(self) -> None:
        """Carga el modelo ECAPA-TDNN de SpeechBrain."""
        if self._model is not None:
            return
        
        try:
            # SpeechBrain 1.x trasladó esta API a inference.classifiers.
            # Mantener compatibilidad con instalaciones anteriores.
            try:
                from speechbrain.inference.classifiers import EncoderClassifier
            except ImportError:
                from speechbrain.pretrained import EncoderClassifier

            kwargs: dict[str, Any] = {
                "source": self.MODEL_ID,
                "savedir": str(self._model_cache_dir / "ecapa_tdnn"),
                "run_opts": {"device": str(self._device)},
            }
            # En Windows sin permisos de administrador los enlaces
            # simbólicos del cache de Hugging Face pueden fallar con
            # WinError 1314. COPY es la política soportada por SpeechBrain
            # cuando from_hparams expone local_strategy.
            import os
            import inspect
            if os.name == "nt":
                try:
                    from speechbrain.utils.fetching import LocalStrategy
                    if "local_strategy" in inspect.signature(
                        EncoderClassifier.from_hparams
                    ).parameters:
                        kwargs["local_strategy"] = LocalStrategy.COPY
                except (ImportError, ValueError, TypeError):
                    pass

            self._model = EncoderClassifier.from_hparams(**kwargs)
        except Exception as exc:
            detail = str(exc)
            if "1314" in detail or "privilege" in detail.lower():
                detail = (
                    "SpeechBrain no pudo preparar archivos del modelo en Windows "
                    "(WinError 1314, enlaces simbólicos). Revise la versión "
                    "de SpeechBrain o habilite la compatibilidad de copia. "
                    + detail[:200]
                )
            raise RuntimeError(
                "No se pudo cargar ECAPA-TDNN para registrar la voz: "
                f"{type(exc).__name__}: {detail[:320]}"
            ) from exc
    
    def _load_embeddings(self) -> None:
        """Carga embeddings guardados desde disco."""
        embeddings_file = self._model_cache_dir / "embeddings.json"
        if embeddings_file.exists():
            try:
                with open(embeddings_file, "r") as f:
                    data = json.load(f)
                for speaker_id, emb_data in data.items():
                    self._embeddings[speaker_id] = SpeakerEmbedding.from_dict(emb_data)
            except Exception:
                pass  # Si falla, empezar con embeddings vacíos
    
    def _save_embeddings(self) -> None:
        """Persistir embeddings como JSON válido, sin truncar el original.

        Serializar primero para detectar tipos NumPy incompatibles ANTES
        de abrir el archivo de destino. Un reemplazo atómico protege
        cualquier perfil anterior si ocurre un error de escritura.
        """
        embeddings_file = self._model_cache_dir / "embeddings.json"
        data = {sid: emb.to_dict() for sid, emb in self._embeddings.items()}
        serialized = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False)
        self._model_cache_dir.mkdir(parents=True, exist_ok=True)

        pending: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8",
                dir=self._model_cache_dir, prefix=".embeddings-",
                suffix=".tmp", delete=False,
            ) as output:
                pending = output.name
                output.write(serialized)
                output.flush()
                os.fsync(output.fileno())

            # En el fallo reportado, json.dump() pudo dejar el archivo
            # original TRUNCADO. Preservar esos bytes para diagnóstico.
            if embeddings_file.is_file():
                try:
                    json.loads(embeddings_file.read_text(encoding="utf-8"))
                except (ValueError, UnicodeError):
                    invalid = embeddings_file.with_name(
                        f"embeddings.invalid-{int(time.time() * 1000)}.json"
                    )
                    embeddings_file.replace(invalid)
            os.replace(pending, embeddings_file)
            pending = None
        finally:
            if pending is not None:
                try:
                    os.unlink(pending)
                except OSError:
                    pass
    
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
    
    def register_speaker(
        self,
        speaker_id: str,
        audio_samples: list[np.ndarray],
        sample_rate: int = 16000,
        quality_threshold: float = 0.0007,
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
        
        # MARK VIII: verificar con la MISMA escala física (PCM normalizado)
        # que el onboarding. El umbral anterior (RMS 0.3) descartaba casi
        # cualquier voz normal. Un quality score 0..1 NO es un nivel RMS.
        if sample_rate <= 0:
            raise ValueError("sample_rate inválido")
        if not 0 < quality_threshold < 1:
            raise ValueError("quality_threshold debe ser un nivel RMS PCM entre 0 y 1")
        valid_samples: list[np.ndarray] = []
        diagnostics: list[str] = []
        for index, original in enumerate(audio_samples, 1):
            sample = np.asarray(original, dtype=np.float32).reshape(-1)
            if sample.size < sample_rate // 2:
                diagnostics.append(f"{index}:duración_insuficiente")
                continue
            if not np.all(np.isfinite(sample)):
                diagnostics.append(f"{index}:muestras_no_finitas")
                continue
            peak = float(np.max(np.abs(sample)))
            if peak > 1.05:
                diagnostics.append(f"{index}:clipping_{peak:.3f}")
                continue
            rms = float(np.sqrt(np.mean(sample.astype(np.float64) ** 2)))
            # Alineado con OnboardingManager._validate_audio_quality:
            # RMS >= 0.0007 y pico >= 0.003. Una muestra demasiado
            # débil puede ser silencio/ruido ambiente; no se inscribe.
            if rms < quality_threshold or peak < 0.003:
                diagnostics.append(f"{index}:rms_{rms:.4f}_pico_{peak:.4f}")
                continue
            valid_samples.append(sample)

        if not valid_samples:
            raise ValueError(
                "No valid audio samples after quality check "
                f"(umbral RMS {quality_threshold:.4f}, pico 0.003; "
                f"muestras: {', '.join(diagnostics)})"
            )
        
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
        
        avg_quality = float(np.mean(quality_scores)) if quality_scores else 0.0
        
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
    
    def delete_speaker(self, speaker_id: str) -> bool:
        """Elimina un hablante registrado."""
        if speaker_id in self._embeddings:
            del self._embeddings[speaker_id]
            self._save_embeddings()
            return True
        return False
    
    def list_speakers(self) -> list[str]:
        """Lista todos los hablantes registrados."""
        return list(self._embeddings.keys())
    
    def get_speaker_info(self, speaker_id: str) -> dict[str, Any] | None:
        """Obtiene información de un hablante."""
        if speaker_id not in self._embeddings:
            return None
        
        emb = self._embeddings[speaker_id]
        return {
            "speaker_id": speaker_id,
            "sample_count": int(emb.sample_count),
            "quality_score": float(emb.quality_score),
            "created_at": float(emb.created_at),
            "embedding_dim": len(emb.embedding),
        }
    
    def clear_all(self) -> None:
        """Elimina todos los perfiles de hablantes."""
        self._embeddings.clear()
        self._save_embeddings()
