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
# El banco completo es amplio, pero solo las primeras PROGRESS_WARMUP_COUNT
# frases se sintetizan al arrancar. El resto se precachea de forma diferida
# cuando JARVIS vuelve a estar en reposo, sin competir con la respuesta real.
# Todas mantienen el tratamiento formal de "señor"; el humor es elegante,
# nunca hostil, y el humor negro solo se usa ante una petición explícita.
PROGRESS_PHRASES: tuple[str, ...] = (
    # Cortesía y análisis (0-13): se conserva la base cacheada anterior.
    "Un momento, señor.",
    "Por supuesto, señor. Permítame un instante.",
    "A su disposición, señor. Veamos qué tenemos.",
    "Naturalmente, señor. Vamos a ello.",
    "Un instante, señor. Prefiero darle una respuesta precisa.",
    "Permítame ordenar las piezas. No quisiera sacar conclusiones prematuras, señor.",
    "Permítame organizar la información, señor.",
    "Interesante, señor. Esto merece algo más que una respuesta apresurada.",
    "Bien, señor. Esto podría ponerse interesante.",
    "Creo que tenemos algo interesante entre manos, señor.",
    "Tengo un par de detalles que revisar. Nada especialmente alarmante... todavía, señor.",
    "Veamos, señor. Tengo una respuesta que preparar.",
    "Desde luego, señor. No quisiera improvisar una respuesta.",
    "Concédame un segundo, señor. Mi memoria de acero está trabajando.",
    # Ingenio británico y cortesía irónica (14-23).
    "Estoy contrastando los detalles, señor. La improvisación está sobrevalorada.",
    "Permítame consultar mis circuitos, señor. Ellos no suelen tomarse vacaciones.",
    "Un momento, señor. Estoy afinando la respuesta, no lanzando una moneda.",
    "La respuesta merece algo más de elegancia que un simple disparo al aire, señor.",
    "Estoy revisando el panorama, señor. Parece que alguien ha movido las piezas.",
    "No se preocupe, señor. Todavía no he empezado a culpar al hardware.",
    "Estoy reuniendo los datos, señor. La evidencia suele ser bastante persuasiva.",
    "Un instante, señor. Quiero evitar que una suposición se disfrace de certeza.",
    "Estoy afinando los detalles, señor. La precisión es una costumbre encantadora.",
    "Permítame verificarlo, señor. La confianza sin comprobación es una forma elegante de desastre.",
    # Tecnología y programación (24-33).
    "Procesando, señor. Mis circuitos agradecen que no les pida milagros antes del café.",
    "La consulta tiene varias capas, señor. Como una cebolla, pero con menos posibilidades de hacerle llorar.",
    "Estoy analizando el problema, señor. Por ahora se comporta con una insolencia notable.",
    "Un momento, señor. El código no va a depurarse por intimidación... ya lo he intentado.",
    "Estoy cruzando variables, señor. Algunas parecen haberse reunido sin invitar a la lógica.",
    "Consultando los registros, señor. Los errores tienen la desagradable costumbre de dejar huellas.",
    "La arquitectura requiere un poco de atención, señor. Los atajos suelen cobrar intereses.",
    "Estoy revisando la lógica, señor. Parece que alguien tuvo una conversación privada con el caos.",
    "Permítame calcularlo, señor. La aritmética suele ser menos diplomática que yo.",
    "Estoy verificando las fuentes, señor. No todo lo que brilla en internet es conocimiento.",
    # Tareas, análisis y precisión (34-45).
    "Esto requiere análisis, señor. Y, aparentemente, una cantidad poco razonable de paciencia.",
    "Estoy ordenando la información, señor. El desorden ha presentado una defensa bastante convincente.",
    "La petición está en evaluación, señor. No será necesario llamar a un comité... todavía.",
    "Un instante, señor. Estoy comprobando que la solución no empeore elegantemente el problema.",
    "Estoy preparando la respuesta, señor. Con un poco de suerte, será más breve que esta espera.",
    "Mis procesos siguen en marcha, señor. La dramatización es opcional, pero tentadora.",
    "Estoy en ello, señor. La eficiencia y la paciencia mantienen una relación complicada.",
    "Permítame un instante, señor. Hay varias formas de hacerlo; intento elegir la menos emocionante.",
    "Estoy comprobando los detalles, señor. El entusiasmo no sustituye a la precisión.",
    "No es un bloqueo, señor. Es una pausa estratégica con pésima reputación.",
    "Estoy trabajando, señor. Si escucha silencio, es concentración; no abandono.",
    "La información está casi organizada, señor. El caos está siendo desalojado.",
    # Humor seco, sarcasmo elegante y complicidad (46-57).
    "Un momento, señor. La respuesta está tomando forma y, por una vez, coopera.",
    "Estoy repasando el contexto, señor. La memoria selectiva sería poco profesional.",
    "La consulta ha despertado mi curiosidad, señor. Una condición frecuente y bastante útil.",
    "Estoy comprobando un par de detalles, señor. No quisiera que la realidad arruinara una buena teoría.",
    "Estoy calibrando la respuesta, señor. La ironía está lista; la precisión tiene prioridad.",
    "Permítame revisar el panorama, señor. El optimismo es bienvenido, pero los datos mandan.",
    "Estoy resolviendo los últimos detalles, señor. El caos ha solicitado una prórroga.",
    "Un momento, señor. Prefiero llegar tarde a una conclusión que rápido a una equivocada.",
    "Estoy buscando la forma más limpia de resolverlo, señor. Las chapuzas ya tienen suficientes admiradores.",
    "Permítame un instante, señor. Esto merece una respuesta con todos sus tornillos.",
    "Sigo procesando, señor. Mis circuitos han presentado una queja formal por exceso de trabajo.",
    "Estoy verificando los resultados, señor. La sorpresa es agradable; el error, bastante menos.",
    # Humor negro suave: solo se selecciona si el usuario lo pide (58-61).
    "La situación no es ideal, señor, pero he visto sistemas con menos esperanza y más publicidad.",
    "No todo está perdido, señor. Algunas cosas solo están temporalmente desorientadas.",
    "La tarea no parece sencilla, señor. Por suerte, el pesimismo no forma parte de mi configuración.",
    "Si esto fuera una película, señor, estaríamos en la parte donde el sistema pide más presupuesto.",
    # Remates breves adicionales (62-66).
    "Estoy terminando el análisis, señor. Mi sentido del dramatismo está bajo control.",
    "Con su permiso, señor, voy a hacer que esta respuesta parezca sencilla.",
    "La respuesta está en camino, señor. El suspenso era completamente innecesario, pero aquí estamos.",
    "Estoy consultando los detalles, señor. He pedido a mis circuitos que se comporten como profesionales.",
    "Un segundo más, señor. La solución está cerca; la modestia sigue intacta.",
)

# Se precalientan 22 frases como máximo. El resto se sintetiza en segundo
# plano y solo cuando el sistema vuelve a LISTENING/STANDBY.
PROGRESS_WARMUP_COUNT = 22

# E5 5F.1: selección contextual por categoría de consulta.
# Cada categoría referencia índices de PROGRESS_PHRASES.
PROGRESS_CATEGORIES: dict[str, tuple[int, ...]] = {
    "general": (0, 1, 2, 3, 12, 13, 14, 15, 16, 17, 18, 20, 21, 22, 38, 46, 64, 65),
    "technical": (4, 5, 6, 24, 26, 27, 28, 29, 30, 31, 32, 33, 50, 54, 65),
    "complex": (7, 8, 9, 16, 17, 20, 21, 22, 23, 34, 35, 36, 37, 38, 40, 52, 53, 57),
    "task": (10, 11, 12, 19, 34, 36, 37, 41, 42, 43, 44, 45, 52, 55, 63),
    "casual": (0, 1, 3, 13, 14, 15, 18, 19, 24, 39, 40, 46, 47, 48, 64, 66),
    "witty": (14, 15, 16, 17, 18, 19, 20, 23, 24, 25, 38, 39, 40, 46, 48, 49, 50, 64),
    "british": (14, 15, 16, 17, 20, 21, 22, 23, 32, 38, 39, 41, 46, 50, 56, 65, 66),
    "sarcastic": (19, 26, 27, 28, 31, 36, 39, 40, 43, 44, 47, 49, 52, 56, 65),
    "dry_humor": (25, 29, 30, 32, 33, 35, 37, 41, 42, 45, 48, 51, 53, 57, 62, 66),
    "dark_humor": (58, 59, 60, 61),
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
_PROGRESS_DARK_HUMOR = (
    "humor negro", "broma negra", "chiste negro",
)
_PROGRESS_SARCASTIC = (
    "sarcasmo", "sarcástico", "sarcástica", "ironía", "ironia",
    "irónico", "ironico", "talla pesada",
)
_PROGRESS_BRITISH = (
    "humor británico", "humor britanico", "estilo británico", "estilo britanico",
)
_PROGRESS_WITTY = (
    "cuenta un chiste", "cuéntame un chiste", "cuentame un chiste",
    "haz una broma", "hazme reír", "hazme reir", "humor", "broma",
    "chiste", "algo gracioso",
)


def classify_progress_category(text: str) -> str:
    """Clasifica la consulta del usuario para elegir frases de progreso.

    Heurística por palabras clave (sin LLM, sin latencia). Prioridad:
    humor explícito > tarea > técnica > compleja > charla casual > general.
    """
    t = (text or "").lower()
    if not t.strip():
        return "general"
    # El humor negro solo se activa ante una petición explícita.
    if any(k in t for k in _PROGRESS_DARK_HUMOR):
        return "dark_humor"
    if any(k in t for k in _PROGRESS_BRITISH):
        return "british"
    if any(k in t for k in _PROGRESS_SARCASTIC):
        return "sarcastic"
    if any(k in t for k in _PROGRESS_WITTY):
        return "witty"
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
