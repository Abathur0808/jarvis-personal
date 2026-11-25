"""Respuesta inmediata a la palabra de activación (E5 Etapa 5E).

Frases breves de reconocimiento que se sintetizan UNA vez con el motor
TTS configurado (misma voz: Fish Audio por defecto) y se cachean en
disco + memoria. La reproducción es local (numpy -> sounddevice): no
llama al LLM ni a la red en el momento de la activación.

Persistencia: `data/wake_ack/` con un `.npy` por frase y `meta.json`
con la voz/proveedor usados. Si la configuración de voz cambia, la
caché se regenera (la clave incluye provider+voice+engine).
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

import numpy as np

from backend.voice.phrases import PHRASE_BANK

# Vistas del catálogo compartido. Los índices son solo para los consumidores
# que exponen telemetría y para importar audios de instalaciones anteriores.
ACK_PHRASES = tuple(PHRASE_BANK["wake"])
_PROGRESS_GROUPS = {
    "general": "progress", "technical": "technical", "complex": "complex",
    "task": "task", "casual": "casual", "humor": "humor",
    "dry_humor": "dry_humor", "dark_humor": "dark_humor",
}
PROGRESS_PHRASES = tuple(
    phrase for group in _PROGRESS_GROUPS.values() for phrase in PHRASE_BANK[group]
)
PROGRESS_CATEGORIES = {
    label: tuple(PROGRESS_PHRASES.index(phrase) for phrase in PHRASE_BANK[group])
    for label, group in _PROGRESS_GROUPS.items()
}

# Palabras clave para clasificar la consulta (heurística ligera, sin LLM).
_PROGRESS_TECHNICAL = (
    "error", "código", "codigo", "función", "funcion", "python", "javascript",
    "programa", "software", "servidor", "bug", "implementa", "compila",
    "algoritmo", "api", "base de datos", "sql", "terminal", "script",
    "debug", "excepción", "excepcion", "sintaxis", "variable", "clase",
)
_PROGRESS_COMPLEX = (
    "analiza", "analizar", "compara", "comparar", "evalúa", "evalua",
    "por qué", "por que", "explica detalladamente", "detalladamente",
    "diferencia entre", "ventajas", "desventajas", "pros y contras",
    "estrategia", "plan", "proyecto", "arquitectura", "diseña", "diseña",
)
_PROGRESS_TASK = (
    "recuérdame", "recuerdame", "recuérda", "apunta", "anota", "pon",
    "agenda", "programa una", "recuérdame que", "tarea", "pendiente",
    "avisame", "avísame", "llámame", "llamame", "busca", "revisa",
    "encuentra", "abre", "ejecuta", "corre",
)
_PROGRESS_CASUAL = (
    "hola", "buenas", "qué tal", "que tal", "cómo estás", "como estas",
    "gracias", "chao", "adiós", "adios", "jaja", "jajas", "xd",
)


def classify_progress_category(text: str) -> str:
    """Clasifica la consulta del usuario para elegir frases de progreso.

    Heurística por palabras clave (sin LLM, sin latencia). Prioridad:
    tarea > técnica > compleja > casual > general.
    """
    def normalize(value: str) -> str:
        return " ".join(re.findall(r"\w+", "".join(
            c for c in unicodedata.normalize("NFD", value.lower())
            if not unicodedata.combining(c)
        )))

    words = " " + normalize(text or "") + " "
    def mentions(options):
        return any(" " + normalize(k) + " " in words for k in options)

    if re.fullmatch(
        r" *(?:(?:jarvis|yarbis) )?(?:ahora )?(?:estas|esta|sigues|sigue|andas|anda) "
        r"(?:navegando|buscando)(?: (?:en|por) internet)?(?: ahora(?: mismo)?)? *",
        words,
    ):
        return "direct"

    # Una mención o negación del humor no constituye una solicitud.
    if re.search(r"(?<!no )\b(?:cuentame|cuenteme|dime|digame|hazme|hagame|quiero|usa|use) "
                 r"(?:(?:un|una|algo de|el) )?(?:chiste|broma|humor|sarcasmo)\b", words):
        if mentions(("humor negro", "chiste negro", "broma negra")):
            return "dark_humor"
        if mentions(("sarcasmo", "humor seco", "humor británico")):
            return "dry_humor"
        return "humor"
    for category, keywords in (
        ("task", _PROGRESS_TASK), ("technical", _PROGRESS_TECHNICAL),
        ("complex", _PROGRESS_COMPLEX), ("casual", _PROGRESS_CASUAL),
    ):
        if mentions(keywords):
            return category
    return "general"


def ack_cache_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "wake_ack"


def _meta_path(cache_dir: Path) -> Path:
    return cache_dir / "meta.json"


def load_ack_cache(cache_dir: Path) -> tuple[dict[int, tuple[np.ndarray, int]], dict[str, Any]]:
    """Carga la caché desde disco. Devuelve ({idx: (audio, sr)}, meta)."""
    out: dict[int, tuple[np.ndarray, int]] = {}
    meta: dict[str, Any] = {}
    try:
        meta = json.loads(_meta_path(cache_dir).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return out, meta
    entries = meta.get("entries") or {}
    for key, info in entries.items():
        try:
            idx = int(key)
            npy = cache_dir / info["file"]
            audio = np.load(npy)
            out[idx] = (audio.astype(np.float32), int(info["sample_rate"]))
        except Exception:  # noqa: BLE001 - entrada corrupta se ignora
            continue
    return out, meta


def save_ack_cache(
    cache_dir: Path,
    entries: dict[int, tuple[np.ndarray, int]],
    *,
    voice_key: str,
    phrases: tuple[str, ...] = ACK_PHRASES,
) -> None:
    """Persiste la caché completa (sobrescribe meta.json)."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    meta_entries: dict[str, Any] = {}
    for idx, (audio, sr) in entries.items():
        fname = f"ack_{idx}.npy"
        np.save(cache_dir / fname, audio)
        meta_entries[str(idx)] = {
            "file": fname,
            "sample_rate": int(sr),
            "phrase": phrases[idx] if idx < len(phrases) else "",
        }
    meta = {
        "voice_key": voice_key,
        "entries": meta_entries,
        "count": len(meta_entries),
    }
    _meta_path(cache_dir).write_text(
        json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def voice_key_for(provider: str, voice: str, engine_name: str) -> str:
    """Clave de la caché: cambia si cambia la voz configurada."""
    return f"{provider}|{voice}|{engine_name}"
