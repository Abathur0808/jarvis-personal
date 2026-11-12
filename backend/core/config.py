"""Configuración central de JARVIS Personal.

Toda la configuración se lee de variables de entorno con prefijo JARVIS_
(o del archivo .env si python-dotenv está disponible). Nunca se guardan
secretos en el código: los secretos se leen con core.security.get_secret.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Carga .env si existe (opcional, no es dependencia obligatoria)
try:  # pragma: no cover - depende del entorno
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class BrainConfig:
    """Proveedor de IA activo y cadena de fallback."""

    provider: str = "ollama"  # echo | ollama | openai_compat | groq | gemini
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:latest"
    # E5: mantener el modelo cargado en VRAM entre consultas (evita el
    # cold start de ~2-5 s tras la inactividad por defecto de Ollama).
    ollama_keep_alive: str = "30m"
    openai_base_url: str = ""
    openai_model: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    gemini_model: str = "gemini-2.0-flash-exp"
    # Cadena de fallback: proveedores a intentar en orden si el principal falla.
    fallback_providers: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    port: int
    brain: BrainConfig
    # E5 Etapa 2: mensajes recientes enviados como contexto al LLM.
    # Solo afecta al prompt; el historial persistido no se toca.
    # Rollback: JARVIS_HISTORY_LIMIT=20.
    history_limit: int = 15


def load_settings() -> Settings:
    data_dir = Path(_env("JARVIS_DATA_DIR", str(PROJECT_ROOT / "data")))
    data_dir.mkdir(parents=True, exist_ok=True)

    fallbacks = tuple(
        p.strip()
        for p in _env("JARVIS_BRAIN_FALLBACKS", "").split(",")
        if p.strip()
    )

    return Settings(
        data_dir=data_dir,
        port=_env_int("JARVIS_PORT", 47821),
        history_limit=_env_int("JARVIS_HISTORY_LIMIT", 15),
        brain=BrainConfig(
            provider=_env("JARVIS_BRAIN_PROVIDER", "ollama"),
            ollama_url=_env("JARVIS_OLLAMA_URL", "http://localhost:11434"),
            ollama_model=_env("JARVIS_OLLAMA_MODEL", "llama3.2:latest"),
            ollama_keep_alive=_env("JARVIS_OLLAMA_KEEP_ALIVE", "30m"),
            openai_base_url=_env("JARVIS_OPENAI_BASE_URL", ""),
            openai_model=_env("JARVIS_OPENAI_MODEL", ""),
            groq_model=_env("JARVIS_GROQ_MODEL", "llama-3.3-70b-versatile"),
            gemini_model=_env("JARVIS_GEMINI_MODEL", "gemini-2.0-flash-exp"),
            fallback_providers=fallbacks,
        ),
    )
