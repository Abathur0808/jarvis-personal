"""Voice Engine Manager para adaptación universal de hardware.

Gestiona la selección automática de motores de voz según las capacidades
del hardware disponible, con soporte para CUDA, DirectML, ONNX Runtime y CPU.
"""

from __future__ import annotations

import platform
import subprocess
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

import psutil


class RuntimeType(Enum):
    """Tipos de runtime disponibles."""
    CUDA = "cuda"
    DIRECTML = "directml"
    ONNX = "onnx"
    CPU = "cpu"


class EngineType(Enum):
    """Tipos de motores de voz."""
    SPEAKER_VERIFICATION = "speaker_verification"
    VAD = "vad"
    WAKE_WORD = "wake_word"
    STT = "stt"
    TTS = "tts"
    DIARIZATION = "diarization"


@dataclass
class HardwareCapabilities:
    """Capacidades de hardware detectadas."""
    cpu_model: str
    cpu_cores: int
    cpu_threads: int
    ram_total_gb: float
    ram_available_gb: float
    gpu_dedicated: bool
    gpu_integrated: bool
    gpu_name: str | None
    gpu_vram_gb: float | None
    cuda_available: bool
    cuda_version: str | None
    directml_available: bool
    onnx_available: bool
    platform: str
    architecture: str


@dataclass
class EngineConfig:
    """Configuración de un motor de voz."""
    engine_type: EngineType
    runtime: RuntimeType
    model_name: str
    model_path: str | None
    device: str
    precision: str  # "fp32", "fp16", "int8"
    quantization: str | None
    batch_size: int
    max_concurrent: int
    memory_required_gb: float
    latency_ms: float
    quality_score: float  # 0.0 - 1.0


class VoiceEngineManager:
    """Gestor centralizado de motores de voz con adaptación automática."""
    
    def __init__(self) -> None:
        self._hardware: HardwareCapabilities | None = None
        self._engines: dict[EngineType, EngineConfig] = {}
        self._runtime_priority: list[RuntimeType] = []
        self._detect_hardware()
        self._detect_runtimes()
        self._initialize_engines()
    
    def _detect_hardware(self) -> None:
        """Detecta las capacidades del hardware."""
        # CPU
        cpu_info = platform.processor() or platform.machine()
        cpu_cores = psutil.cpu_count(logical=False) or 1
        cpu_threads = psutil.cpu_count(logical=True) or 1
        
        # RAM
        ram = psutil.virtual_memory()
        ram_total_gb = ram.total / (1024**3)
        ram_available_gb = ram.available / (1024**3)
        
        # GPU (detección básica)
        gpu_dedicated = False
        gpu_integrated = False
        gpu_name = None
        gpu_vram_gb = None
        
        try:
            import torch
            if torch.cuda.is_available():
                gpu_dedicated = True
                gpu_name = torch.cuda.get_device_name(0)
                gpu_vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
        except ImportError:
            pass
        
        # Detectar GPU integrada (heurística)
        if not gpu_dedicated:
            try:
                # Intentar detectar GPU integrada en Windows
                result = subprocess.run(
                    ["wmic", "path", "win32_VideoController", "get", "name"],
                    capture_output=True,
                    text=True,
                    timeout=5
                )
                if "Intel" in result.stdout or "AMD" in result.stdout:
                    gpu_integrated = True
                    gpu_name = "Integrated GPU"
            except Exception:
                pass
        
        # CUDA
        cuda_available = False
        cuda_version = None
        try:
            import torch
            if torch.cuda.is_available():
                cuda_available = True
                cuda_version = torch.version.cuda
        except ImportError:
            pass
        
        # DirectML (heurística para Windows)
        directml_available = platform.system() == "Windows"
        
        # ONNX Runtime
        onnx_available = False
        try:
            import onnxruntime
            onnx_available = True
        except ImportError:
            pass
        
        self._hardware = HardwareCapabilities(
            cpu_model=cpu_info,
            cpu_cores=cpu_cores,
            cpu_threads=cpu_threads,
            ram_total_gb=ram_total_gb,
            ram_available_gb=ram_available_gb,
            gpu_dedicated=gpu_dedicated,
            gpu_integrated=gpu_integrated,
            gpu_name=gpu_name,
            gpu_vram_gb=gpu_vram_gb,
            cuda_available=cuda_available,
            cuda_version=cuda_version,
            directml_available=directml_available,
            onnx_available=onnx_available,
            platform=platform.system(),
            architecture=platform.machine(),
        )
    
    def _detect_runtimes(self) -> None:
        """Detecta los runtimes disponibles y establece prioridad."""
        if not self._hardware:
            return
        
        self._runtime_priority = []
        
        # CUDA tiene prioridad si está disponible
        if self._hardware.cuda_available:
            self._runtime_priority.append(RuntimeType.CUDA)
        
        # DirectML para Windows con GPU
        if self._hardware.directml_available and (self._hardware.gpu_dedicated or self._hardware.gpu_integrated):
            self._runtime_priority.append(RuntimeType.DIRECTML)
        
        # ONNX Runtime como alternativa
        if self._hardware.onnx_available:
            self._runtime_priority.append(RuntimeType.ONNX)
        
        # CPU siempre disponible como fallback
        self._runtime_priority.append(RuntimeType.CPU)
    
    def _initialize_engines(self) -> None:
        """Inicializa la configuración de motores según hardware."""
        if not self._hardware:
            return
        
        # Speaker Verification
        self._engines[EngineType.SPEAKER_VERIFICATION] = self._select_speaker_verification_engine()
        
        # VAD
        self._engines[EngineType.VAD] = self._select_vad_engine()
        
        # Wake Word
        self._engines[EngineType.WAKE_WORD] = self._select_wake_word_engine()
        
        # STT
        self._engines[EngineType.STT] = self._select_stt_engine()
        
        # TTS
        self._engines[EngineType.TTS] = self._select_tts_engine()
        
        # Diarization (opcional)
        self._engines[EngineType.DIARIZATION] = self._select_diarization_engine()
    
    def _select_speaker_verification_engine(self) -> EngineConfig:
        """Selecciona el motor de verificación de hablantes."""
        # SpeechBrain ECAPA-TDNN es el estándar
        runtime = self._runtime_priority[0] if self._runtime_priority else RuntimeType.CPU
        
        # Ajustar precisión según hardware
        if self._hardware and self._hardware.gpu_vram_gb and self._hardware.gpu_vram_gb > 4:
            precision = "fp16"
        else:
            precision = "fp32"
        
        return EngineConfig(
            engine_type=EngineType.SPEAKER_VERIFICATION,
            runtime=runtime,
            model_name="speechbrain/spkrec-ecapa-voxceleb",
            model_path=None,  # Se descarga automáticamente
            device="cuda" if runtime == RuntimeType.CUDA else "cpu",
            precision=precision,
            quantization=None,
            batch_size=1,
            max_concurrent=1,
            memory_required_gb=2.0,
            latency_ms=50.0,
            quality_score=0.95,
        )
    
    def _select_vad_engine(self) -> EngineConfig:
        """Selecciona el motor de VAD."""
        runtime = self._runtime_priority[0] if self._runtime_priority else RuntimeType.CPU
        
        return EngineConfig(
            engine_type=EngineType.VAD,
            runtime=runtime,
            model_name="silero-vad",
            model_path=None,
            device="cuda" if runtime == RuntimeType.CUDA else "cpu",
            precision="fp32",
            quantization=None,
            batch_size=1,
            max_concurrent=1,
            memory_required_gb=0.5,
            latency_ms=10.0,
            quality_score=0.90,
        )
    
    def _select_wake_word_engine(self) -> EngineConfig:
        """Selecciona el motor de wake word."""
        # openWakeWord es ligero y funciona en CPU
        return EngineConfig(
            engine_type=EngineType.WAKE_WORD,
            runtime=RuntimeType.CPU,
            model_name="openwakeword",
            model_path=None,
            device="cpu",
            precision="fp32",
            quantization=None,
            batch_size=1,
            max_concurrent=1,
            memory_required_gb=0.2,
            latency_ms=5.0,
            quality_score=0.85,
        )
    
    def _select_stt_engine(self) -> EngineConfig:
        """Selecciona el motor de STT."""
        # Faster-Whisper es el estándar
        runtime = self._runtime_priority[0] if self._runtime_priority else RuntimeType.CPU
        
        # Ajustar modelo según hardware
        if self._hardware and self._hardware.gpu_vram_gb and self._hardware.gpu_vram_gb > 6:
            model_size = "small"
        elif self._hardware and self._hardware.ram_total_gb > 8:
            model_size = "base"
        else:
            model_size = "tiny"
        
        return EngineConfig(
            engine_type=EngineType.STT,
            runtime=runtime,
            model_name=f"faster-whisper-{model_size}",
            model_path=None,
            device="cuda" if runtime == RuntimeType.CUDA else "cpu",
            precision="fp16" if runtime == RuntimeType.CUDA else "fp32",
            quantization=None,
            batch_size=1,
            max_concurrent=1,
            memory_required_gb=1.5,
            latency_ms=200.0,
            quality_score=0.90,
        )
    
    def _select_tts_engine(self) -> EngineConfig:
        """Selecciona el motor de TTS."""
        # Fish Audio es el estándar actual
        return EngineConfig(
            engine_type=EngineType.TTS,
            runtime=RuntimeType.CPU,  # API externa
            model_name="fish-audio",
            model_path=None,
            device="cpu",
            precision="fp32",
            quantization=None,
            batch_size=1,
            max_concurrent=1,
            memory_required_gb=0.1,
            latency_ms=500.0,
            quality_score=0.95,
        )
    
    def _select_diarization_engine(self) -> EngineConfig:
        """Selecciona el motor de diarización (opcional)."""
        # pyannote.audio para diarización
        runtime = self._runtime_priority[0] if self._runtime_priority else RuntimeType.CPU
        
        return EngineConfig(
            engine_type=EngineType.DIARIZATION,
            runtime=runtime,
            model_name="pyannote/speaker-diarization",
            model_path=None,
            device="cuda" if runtime == RuntimeType.CUDA else "cpu",
            precision="fp32",
            quantization=None,
            batch_size=1,
            max_concurrent=1,
            memory_required_gb=3.0,
            latency_ms=1000.0,
            quality_score=0.85,
        )
    
    def get_hardware_capabilities(self) -> HardwareCapabilities | None:
        """Obtiene las capacidades de hardware detectadas."""
        return self._hardware
    
    def get_engine_config(self, engine_type: EngineType) -> EngineConfig | None:
        """Obtiene la configuración de un motor específico."""
        return self._engines.get(engine_type)
    
    def get_all_engines(self) -> dict[EngineType, EngineConfig]:
        """Obtiene la configuración de todos los motores."""
        return self._engines.copy()
    
    def get_runtime_priority(self) -> list[RuntimeType]:
        """Obtiene la prioridad de runtimes."""
        return self._runtime_priority.copy()
    
    def select_engine_for_hardware(self, engine_type: EngineType) -> EngineConfig | None:
        """Selecciona dinámicamente un motor según el hardware actual."""
        # Re-detectar hardware por si cambió
        self._detect_hardware()
        self._detect_runtimes()
        
        # Re-seleccionar motor
        if engine_type == EngineType.SPEAKER_VERIFICATION:
            return self._select_speaker_verification_engine()
        elif engine_type == EngineType.VAD:
            return self._select_vad_engine()
        elif engine_type == EngineType.WAKE_WORD:
            return self._select_wake_word_engine()
        elif engine_type == EngineType.STT:
            return self._select_stt_engine()
        elif engine_type == EngineType.TTS:
            return self._select_tts_engine()
        elif engine_type == EngineType.DIARIZATION:
            return self._select_diarization_engine()
        
        return None
    
    def get_hardware_profile(self) -> str:
        """Obtiene el perfil de hardware (alto rendimiento, GPU limitada, etc.)."""
        if not self._hardware:
            return "unknown"
        
        if self._hardware.gpu_dedicated and self._hardware.gpu_vram_gb and self._hardware.gpu_vram_gb > 6:
            return "high_performance"
        elif self._hardware.gpu_dedicated and self._hardware.gpu_vram_gb and self._hardware.gpu_vram_gb > 2:
            return "limited_gpu"
        elif self._hardware.gpu_integrated:
            return "integrated_graphics"
        elif self._hardware.ram_total_gb > 8:
            return "cpu_only"
        else:
            return "limited_resources"
    
    def get_engine_status(self) -> dict[str, Any]:
        """Obtiene el estado de todos los motores."""
        status = {
            "hardware": {
                "cpu_model": self._hardware.cpu_model if self._hardware else "unknown",
                "cpu_cores": self._hardware.cpu_cores if self._hardware else 0,
                "ram_total_gb": self._hardware.ram_total_gb if self._hardware else 0,
                "gpu_dedicated": self._hardware.gpu_dedicated if self._hardware else False,
                "gpu_name": self._hardware.gpu_name if self._hardware else None,
                "cuda_available": self._hardware.cuda_available if self._hardware else False,
                "profile": self.get_hardware_profile(),
            },
            "runtimes": [rt.value for rt in self._runtime_priority],
            "engines": {},
        }
        
        for engine_type, config in self._engines.items():
            status["engines"][engine_type.value] = {
                "runtime": config.runtime.value,
                "model": config.model_name,
                "device": config.device,
                "precision": config.precision,
                "memory_required_gb": config.memory_required_gb,
                "latency_ms": config.latency_ms,
                "quality_score": config.quality_score,
            }
        
        return status
