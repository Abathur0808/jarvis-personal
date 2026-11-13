"""Estado y persistencia del onboarding de voz."""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class OnboardingStep(Enum):
    """Pasos del proceso de onboarding."""
    
    WELCOME = "welcome"
    IDENTITY = "identity"
    BIOMETRIC_TRAINING = "biometric_training"
    MICROPHONE_SETUP = "microphone_setup"
    ENVIRONMENTAL_CALIBRATION = "environmental_calibration"
    WAKE_WORD_SETUP = "wake_word_setup"
    RESISTANCE_TESTS = "resistance_tests"
    DIAGNOSTICS = "diagnostics"
    COMPLETION = "completion"


class OnboardingStatus(Enum):
    """Estado del onboarding."""
    
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class OnboardingState:
    """Estado persistente del onboarding."""
    
    status: OnboardingStatus = OnboardingStatus.NOT_STARTED
    current_step: OnboardingStep = OnboardingStep.WELCOME
    completed_steps: set[OnboardingStep] = field(default_factory=set)
    failed_steps: set[OnboardingStep] = field(default_factory=set)
    
    # Datos del usuario
    user_name: str | None = None
    user_id: str | None = None
    
    # Configuración de dispositivos
    selected_input_device: str | None = None
    selected_output_device: str | None = None
    
    # Perfiles de hablantes
    primary_speaker_id: str | None = None
    registered_speakers: list[str] = field(default_factory=list)
    
    # Resultados de pruebas
    test_results: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    
    # Timestamps
    started_at: float | None = None
    completed_at: float | None = None
    last_updated: float = field(default_factory=time.time)
    
    # Progreso
    progress_percent: float = 0.0
    current_step_progress: float = 0.0
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte el estado a diccionario para persistencia."""
        return {
            "status": self.status.value,
            "current_step": self.current_step.value,
            "completed_steps": [s.value for s in self.completed_steps],
            "failed_steps": [s.value for s in self.failed_steps],
            "user_name": self.user_name,
            "user_id": self.user_id,
            "selected_input_device": self.selected_input_device,
            "selected_output_device": self.selected_output_device,
            "primary_speaker_id": self.primary_speaker_id,
            "registered_speakers": self.registered_speakers,
            "test_results": self.test_results,
            "diagnostics": self.diagnostics,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "last_updated": self.last_updated,
            "progress_percent": self.progress_percent,
            "current_step_progress": self.current_step_progress,
        }
    
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OnboardingState":
        """Crea un estado desde diccionario."""
        return cls(
            status=OnboardingStatus(data.get("status", "not_started")),
            current_step=OnboardingStep(data.get("current_step", "welcome")),
            completed_steps=set(OnboardingStep(s) for s in data.get("completed_steps", [])),
            failed_steps=set(OnboardingStep(s) for s in data.get("failed_steps", [])),
            user_name=data.get("user_name"),
            user_id=data.get("user_id"),
            selected_input_device=data.get("selected_input_device"),
            selected_output_device=data.get("selected_output_device"),
            primary_speaker_id=data.get("primary_speaker_id"),
            registered_speakers=data.get("registered_speakers", []),
            test_results=data.get("test_results", {}),
            diagnostics=data.get("diagnostics", {}),
            started_at=data.get("started_at"),
            completed_at=data.get("completed_at"),
            last_updated=data.get("last_updated", time.time()),
            progress_percent=data.get("progress_percent", 0.0),
            current_step_progress=data.get("current_step_progress", 0.0),
        )
    
    def mark_step_completed(self, step: OnboardingStep) -> None:
        """Marca un paso como completado."""
        self.completed_steps.add(step)
        self.failed_steps.discard(step)
        self.last_updated = time.time()
        self._update_progress()
    
    def mark_step_failed(self, step: OnboardingStep) -> None:
        """Marca un paso como fallido."""
        self.failed_steps.add(step)
        self.completed_steps.discard(step)
        self.last_updated = time.time()
    
    def _update_progress(self) -> None:
        """Actualiza el porcentaje de progreso."""
        total_steps = len(OnboardingStep)
        completed = len(self.completed_steps)
        self.progress_percent = (completed / total_steps) * 100
    
    def can_proceed(self) -> bool:
        """Verifica si se puede proceder al siguiente paso."""
        # Verificar que el paso actual no está fallido
        return self.current_step not in self.failed_steps
    
    def is_completed(self) -> bool:
        """Verifica si el onboarding está completado."""
        return self.status == OnboardingStatus.COMPLETED
    
    def reset(self) -> None:
        """Reinicia el estado del onboarding."""
        self.status = OnboardingStatus.NOT_STARTED
        self.current_step = OnboardingStep.WELCOME
        self.completed_steps.clear()
        self.failed_steps.clear()
        self.user_name = None
        self.user_id = None
        self.selected_input_device = None
        self.selected_output_device = None
        self.primary_speaker_id = None
        self.registered_speakers.clear()
        self.test_results.clear()
        self.diagnostics.clear()
        self.started_at = None
        self.completed_at = None
        self.last_updated = time.time()
        self.progress_percent = 0.0
        self.current_step_progress = 0.0


class OnboardingStateManager:
    """Gestiona la persistencia del estado de onboarding."""
    
    def __init__(self, state_file: Path | None = None) -> None:
        self._state_file = state_file or Path("data/onboarding_state.json")
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        self._state = self._load_state()
    
    def _load_state(self) -> OnboardingState:
        """Carga el estado; una corrupción no debe borrar identidad en silencio."""
        if not self._state_file.exists():
            return OnboardingState()
        try:
            with open(self._state_file, "r", encoding="utf-8") as stream:
                data = json.load(stream)
            if not isinstance(data, dict):
                raise ValueError("la raíz debe ser un objeto JSON")
            return OnboardingState.from_dict(data)
        except Exception as exc:
            raise RuntimeError(
                f"No se pudo cargar el estado de onboarding desde {self._state_file}; "
                "el archivo original se conserva y no se reiniciará la identidad automáticamente."
            ) from exc

    def _save_state(self) -> None:
        """Persiste el estado mediante reemplazo atómico."""
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self._state_file.parent,
                prefix=f".{self._state_file.name}.",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temp_path = Path(stream.name)
                json.dump(self._state.to_dict(), stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, self._state_file)
        finally:
            if temp_path is not None and temp_path.exists():
                temp_path.unlink()
    
    @property
    def state(self) -> OnboardingState:
        """Obtiene el estado actual."""
        return self._state
    
    def start_onboarding(self) -> None:
        """Inicia un intento completo limpio, conservando el micrófono elegido."""
        if self._state.status == OnboardingStatus.COMPLETED:
            return

        # Un intento anterior fallido/pausado no debe contaminar el nuevo:
        # ni pasos marcados como completos, ni resultados ni identidad parcial.
        if self._state.status in (
            OnboardingStatus.FAILED,
            OnboardingStatus.PAUSED,
            OnboardingStatus.IN_PROGRESS,
        ):
            self._state.completed_steps.clear()
            self._state.failed_steps.clear()
            # La identidad ya registrada sobrevive a una pausa, fallo o
            # reintento. Solo reset_onboarding() explícito permite iniciar
            # el asistente con otra persona.
            self._state.primary_speaker_id = None
            self._state.registered_speakers.clear()
            self._state.test_results.clear()
            self._state.diagnostics.clear()
            self._state.progress_percent = 0.0
            self._state.current_step_progress = 0.0
            self._state.completed_at = None

        self._state.status = OnboardingStatus.IN_PROGRESS
        self._state.started_at = time.time()
        self._state.current_step = OnboardingStep.WELCOME
        self._state.last_updated = time.time()
        self._save_state()

    def begin_step(self, step: OnboardingStep) -> None:
        """Marca un paso individual como activo para que el polling refleje su ejecución."""
        if self._state.status != OnboardingStatus.COMPLETED:
            self._state.status = OnboardingStatus.IN_PROGRESS
        self._state.started_at = self._state.started_at or time.time()
        self._state.current_step = step
        self._state.failed_steps.discard(step)
        self._state.completed_steps.discard(step)
        self._state.current_step_progress = 0.0
        steps = max(1, len(OnboardingStep))
        self._state.progress_percent = min(
            99.0,
            (len(self._state.completed_steps) / steps) * 100.0,
        )
        self._state.last_updated = time.time()
        self._save_state()
    
    def pause_onboarding(self) -> None:
        """Pausa el onboarding."""
        if self._state.status == OnboardingStatus.IN_PROGRESS:
            self._state.status = OnboardingStatus.PAUSED
            self._state.last_updated = time.time()
            self._save_state()
    
    def resume_onboarding(self) -> None:
        """Reanuda el onboarding."""
        if self._state.status == OnboardingStatus.PAUSED:
            self._state.status = OnboardingStatus.IN_PROGRESS
            self._save_state()
    
    def complete_onboarding(self) -> None:
        """Marca el onboarding como completado."""
        self._state.status = OnboardingStatus.COMPLETED
        self._state.completed_at = time.time()
        self._state.progress_percent = 100.0
        self._state.last_updated = time.time()
        self._save_state()
    
    def fail_onboarding(self) -> None:
        """Marca el onboarding como fallido."""
        self._state.status = OnboardingStatus.FAILED
        self._state.last_updated = time.time()
        self._save_state()
    
    def update_step(self, step: OnboardingStep) -> None:
        """Actualiza el paso actual."""
        self._state.current_step = step
        self._state.current_step_progress = 0.0
        self._save_state()
    
    def update_step_progress(self, progress: float) -> None:
        """Actualiza progreso total y del paso para que el asistente no parezca congelado."""
        self._state.current_step_progress = min(max(progress, 0.0), 100.0)
        steps = list(OnboardingStep)
        total = max(1, len(steps))
        completed = len(self._state.completed_steps)
        # Progreso ponderado: pasos completos + avance dentro del paso activo.
        self._state.progress_percent = min(
            99.0,
            ((completed + self._state.current_step_progress / 100.0) / total) * 100.0,
        )
        self._state.last_updated = time.time()
        self._save_state()
    
    def mark_step_completed(self, step: OnboardingStep) -> None:
        """Marca un paso como completado."""
        self._state.mark_step_completed(step)
        self._save_state()
    
    def mark_step_failed(self, step: OnboardingStep) -> None:
        """Marca un paso como fallido."""
        self._state.mark_step_failed(step)
        self._save_state()
    
    def set_user_info(self, name: str, user_id: str) -> None:
        """Establece información del usuario."""
        self._state.user_name = name
        self._state.user_id = user_id
        self._save_state()
    
    def set_devices(self, input_device: str, output_device: str) -> None:
        """Establece dispositivos seleccionados."""
        self._state.selected_input_device = input_device
        self._state.selected_output_device = output_device
        self._save_state()
    
    def set_primary_speaker(self, speaker_id: str) -> None:
        """Establece el hablante primario."""
        self._state.primary_speaker_id = speaker_id
        self._save_state()
    
    def add_registered_speaker(self, speaker_id: str) -> None:
        """Agrega un hablante registrado."""
        if speaker_id not in self._state.registered_speakers:
            self._state.registered_speakers.append(speaker_id)
            self._save_state()
    
    def set_test_result(self, test_name: str, result: dict[str, Any]) -> None:
        """Establece resultado de una prueba."""
        self._state.test_results[test_name] = result
        self._save_state()
    
    def set_diagnostics(self, diagnostics: dict[str, Any]) -> None:
        """Establece diagnósticos."""
        self._state.diagnostics = diagnostics
        self._save_state()
    
    def reset_onboarding(self) -> None:
        """Reinicia el onboarding."""
        self._state.reset()
        self._save_state()
    
    def is_first_run(self) -> bool:
        """Verifica si es la primera ejecución."""
        return self._state.status == OnboardingStatus.NOT_STARTED
    
    def is_completed(self) -> bool:
        """Verifica si el onboarding está completado."""
        return self._state.is_completed()
