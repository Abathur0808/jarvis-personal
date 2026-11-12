"""Gestión de perfiles de hablantes con persistencia."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class SpeakerProfile:
    """Perfil de un hablante registrado."""
    
    speaker_id: str
    name: str
    created_at: float
    updated_at: float
    is_primary: bool = False
    is_authorized: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> dict[str, Any]:
        return {
            "speaker_id": self.speaker_id,
            "name": self.name,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "is_primary": self.is_primary,
            "is_authorized": self.is_authorized,
            "metadata": self.metadata,
        }
    
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SpeakerProfile":
        return cls(
            speaker_id=data["speaker_id"],
            name=data["name"],
            created_at=data["created_at"],
            updated_at=data["updated_at"],
            is_primary=data.get("is_primary", False),
            is_authorized=data.get("is_authorized", True),
            metadata=data.get("metadata", {}),
        )


class SpeakerProfileManager:
    """Gestiona perfiles de hablantes con persistencia en disco."""
    
    def __init__(self, profiles_dir: Path | None = None) -> None:
        self._profiles_dir = profiles_dir or Path("data/speaker_profiles")
        self._profiles_dir.mkdir(parents=True, exist_ok=True)
        self._profiles: dict[str, SpeakerProfile] = {}
        self._load_profiles()
    
    def _load_profiles(self) -> None:
        """Carga perfiles desde disco."""
        profiles_file = self._profiles_dir / "profiles.json"
        if profiles_file.exists():
            try:
                with open(profiles_file, "r") as f:
                    data = json.load(f)
                for speaker_id, profile_data in data.items():
                    self._profiles[speaker_id] = SpeakerProfile.from_dict(profile_data)
            except Exception:
                pass  # Si falla, empezar con perfiles vacíos
    
    def _save_profiles(self) -> None:
        """Guarda perfiles a disco."""
        profiles_file = self._profiles_dir / "profiles.json"
        data = {sid: profile.to_dict() for sid, profile in self._profiles.items()}
        with open(profiles_file, "w") as f:
            json.dump(data, f, indent=2)
    
    def create_profile(
        self,
        speaker_id: str,
        name: str,
        *,
        is_primary: bool = False,
        is_authorized: bool = True,
        metadata: dict[str, Any] | None = None,
    ) -> SpeakerProfile:
        """Crea un nuevo perfil de hablante."""
        if speaker_id in self._profiles:
            raise ValueError(f"Profile {speaker_id} already exists")
        
        now = time.time()
        profile = SpeakerProfile(
            speaker_id=speaker_id,
            name=name,
            created_at=now,
            updated_at=now,
            is_primary=is_primary,
            is_authorized=is_authorized,
            metadata=metadata or {},
        )
        
        # Si es primario, desmarcar otros primarios
        if is_primary:
            for p in self._profiles.values():
                if p.is_primary:
                    p.is_primary = False
                    p.updated_at = now
        
        self._profiles[speaker_id] = profile
        self._save_profiles()
        
        return profile
    
    def get_profile(self, speaker_id: str) -> SpeakerProfile | None:
        """Obtiene un perfil por ID."""
        return self._profiles.get(speaker_id)
    
    def update_profile(
        self,
        speaker_id: str,
        *,
        name: str | None = None,
        is_primary: bool | None = None,
        is_authorized: bool | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> SpeakerProfile | None:
        """Actualiza un perfil existente."""
        if speaker_id not in self._profiles:
            return None
        
        profile = self._profiles[speaker_id]
        now = time.time()
        
        if name is not None:
            profile.name = name
        if is_primary is not None:
            profile.is_primary = is_primary
            # Si es primario, desmarcar otros
            if is_primary:
                for p in self._profiles.values():
                    if p.speaker_id != speaker_id and p.is_primary:
                        p.is_primary = False
                        p.updated_at = now
        if is_authorized is not None:
            profile.is_authorized = is_authorized
        if metadata is not None:
            profile.metadata.update(metadata)
        
        profile.updated_at = now
        self._save_profiles()
        
        return profile
    
    def delete_profile(self, speaker_id: str) -> bool:
        """Elimina un perfil."""
        if speaker_id in self._profiles:
            del self._profiles[speaker_id]
            self._save_profiles()
            return True
        return False
    
    def list_profiles(self) -> list[SpeakerProfile]:
        """Lista todos los perfiles."""
        return list(self._profiles.values())
    
    def get_primary_profile(self) -> SpeakerProfile | None:
        """Obtiene el perfil primario."""
        for profile in self._profiles.values():
            if profile.is_primary:
                return profile
        return None
    
    def clear_all(self) -> None:
        """Elimina todos los perfiles."""
        self._profiles.clear()
        self._save_profiles()
