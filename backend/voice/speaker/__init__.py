"""Speaker intelligence: verificación y perfiles de hablantes."""

from backend.voice.speaker.verification import SpeakerVerifier
from backend.voice.speaker.profiles import SpeakerProfile, SpeakerProfileManager

__all__ = ["SpeakerVerifier", "SpeakerProfile", "SpeakerProfileManager"]
