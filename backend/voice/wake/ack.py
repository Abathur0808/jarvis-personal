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
from pathlib import Path
from typing import Any

import numpy as np

# Frases de reconocimiento: breves, elegantes, con toque británico.
# Se alternan en round-robin sin repetir la última.
ACK_PHRASES: tuple[str, ...] = (
    "Aquí estoy, señor.",
    "A sus órdenes, señor.",
    "Dígame, ¿qué necesita?",
    "Lo escucho, señor.",
    "Presente, señor.",
    "¿Sí, señor?",
    "Aquí estoy. Lo escucho.",
    "A su servicio.",
    "Le escucho.",
    "En qué puedo ayudarle, señor.",
)

# E5 5F/5F.1: intervenciones breves de progreso para turnos que tardan.
# Honestas: JARVIS SÍ está procesando; nunca fingen búsqueda, ejecución
# de herramientas ni conclusiones. Personalidad: elegancia, humor británico
# sutil, ironía medida. Español latino natural. Sin diálogos de películas.
PROGRESS_PHRASES: tuple[str, ...] = (
    # 0-3: generales / cortesía
    "Un momento, por favor.",
    "Por supuesto, señor. Permítame un instante.",
    "A su disposición. Veamos qué tenemos.",
    "Naturalmente, señor. Vamos a ello.",
    # 4-6: precisión / técnica
    "Un instante. Prefiero darle una respuesta precisa.",
    "Déjeme ordenar las piezas. No quisiera sacar conclusiones prematuras.",
    "Permítame organizar la información.",
    # 7-9: análisis / complejidad
    "Interesante... esto merece algo más que una respuesta apresurada.",
    "Bien, señor. Esto podría ponerse interesante.",
    "Creo que tenemos algo interesante entre manos.",
    # 10-11: preparación / tarea (sin afirmar ejecución)
    "Tengo un par de detalles que revisar. Nada especialmente alarmante... todavía.",
    "Veamos, señor. Tengo una respuesta que preparar.",
    # 12-13: humor sutil / informal
    "Desde luego. No quisiera improvisar una respuesta.",
    "Dame un segundo. Mi memoria de acero tarda un instante en responder.",
)

# E5 5F.1: selección contextual por categoría de consulta.
# Cada categoría referencia índices de PROGRESS_PHRASES.
PROGRESS_CATEGORIES: dict[str, tuple[int, ...]] = {
    "general": (0, 1, 2, 3, 12, 13),
    "technical": (4, 5, 6, 0, 2),
    "complex": (7, 8, 9, 5, 10),
    "task": (10, 11, 5, 6, 0),
    "casual": (0, 1, 3, 12, 13),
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
    t = (text or "").lower()
    if not t.strip():
        return "general"
    if any(k in t for k in _PROGRESS_TASK):
        return "task"
    if any(k in t for k in _PROGRESS_TECHNICAL):
        return "technical"
    if any(k in t for k in _PROGRESS_COMPLEX):
        return "complex"
    if any(k in t for k in _PROGRESS_CASUAL):
        return "casual"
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
