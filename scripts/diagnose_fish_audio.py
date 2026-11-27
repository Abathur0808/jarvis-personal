"""Manual Fish audio A/B: same text/voice, no JARVIS player or mic.

Run from any directory with the project's virtualenv Python.
Makes live Fish API requests (uses existing quota). No production changes.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import soundfile as sf
from dotenv import load_dotenv

from backend.voice.tts.fish import FishAudioTTS
from backend.voice.tts.fish_ws import FishAudioWebSocketTTS
from backend.voice.tts.fish_speech_text import fish_speech_text

FRAGMENTS = [
    "Señor, el funcionamiento de un asistente digital se basa en varios procesos.",
    "Primero recibe una consulta y reconoce las palabras pronunciadas por el usuario.",
    "Después interpreta el contexto y prepara una respuesta adecuada a la conversación.",
    "La memoria permite conservar información relevante para utilizarla posteriormente.",
    "Por ejemplo, puede recordar las preferencias que el usuario haya indicado.",
    "También es importante que las respuestas sean claras, precisas y fáciles de comprender.",
    "El sistema de voz transforma el texto en audio para mantener una conversación natural.",
    "Una respuesta extensa requiere conservar la coherencia desde el comienzo hasta el final.",
    "Si ocurre una dificultad durante este proceso, es necesario identificar su origen.",
    "En conclusión, el objetivo es proporcionar una experiencia estable y confiable.",
]


def save_audio(path: Path, chunks: list[np.ndarray], rate: int) -> None:
    if not chunks:
        raise RuntimeError("No se recibió audio")
    audio = np.concatenate(chunks)
    if not audio.size:
        raise RuntimeError("Audio vacío")
    sf.write(path, audio, rate, subtype="PCM_16")
    print(f"GUARDADO: {path} ({len(audio) / rate:.1f} s)", flush=True)


async def collect_ws(ws, fragments, path):
    async def texts():
        for i, fragment in enumerate(fragments, 1):
            print(f"WS texto {i}/{len(fragments)}", flush=True)
            yield fragment

    chunks = []
    async with asyncio.timeout(150):
        async for audio in ws.synthesize_stream(texts()):
            chunks.append(audio)
            print(f"WS audio {len(chunks)}: {audio.size} muestras", flush=True)
    save_audio(path, chunks, ws.sample_rate)
    print("WS sesión:", ws.last_session, flush=True)
    if not ws.last_session.get("clean_end") or ws.last_session.get("errors"):
        raise RuntimeError("WS terminó con errores o entrega no confirmada; WAV posiblemente parcial")


def main() -> int:
    load_dotenv(ROOT / ".env", override=True)
    folder = ROOT / "data" / "diagnostics" / time.strftime("fish_ab_%Y%m%d_%H%M%S")
    folder.mkdir(parents=True, exist_ok=False)
    print(f"CARPETA NUEVA: {folder}", flush=True)
    fish = FishAudioTTS()
    ws = FishAudioWebSocketTTS(reference_id=fish.reference_id, model=fish.model)
    if not fish.is_ready() or not ws.is_ready():
        print("ERROR: Fish no está configurado o faltan dependencias.", flush=True)
        return 1

    fragments = [fish_speech_text(f) for f in FRAGMENTS]
    (folder / "texto.txt").write_text("\n".join(fragments), encoding="utf-8")
    failed = False
    print("=== HTTP (una petición por fragmento) ===", flush=True)
    try:
        chunks = []
        for i, fragment in enumerate(fragments, 1):
            print(f"HTTP {i}/{len(fragments)}", flush=True)
            audio = fish.synthesize(fragment)
            if not audio.size:
                raise RuntimeError(f"Fragmento HTTP {i} vacío")
            chunks.append(audio)
        save_audio(folder / "fish_http.wav", chunks, fish.sample_rate)
    except Exception as exc:
        failed = True
        print(f"ERROR HTTP: {type(exc).__name__}: {exc}", flush=True)

    print("=== WebSocket (una sesión para todos los fragmentos) ===", flush=True)
    try:
        asyncio.run(collect_ws(ws, fragments, folder / "fish_ws.wav"))
    except Exception as exc:
        failed = True
        print(f"ERROR WS: {type(exc).__name__}: {exc}", flush=True)
    print(f"RESULTADO: {'INCOMPLETO' if failed else 'OK'}", flush=True)
    print(f"CARPETA: {folder}", flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
