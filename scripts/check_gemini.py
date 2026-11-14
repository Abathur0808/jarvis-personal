"""Comprueba la instalación local y realiza una llamada real a Gemini.

Ejecutar desde la raíz del repositorio, dentro del entorno virtual:
    python scripts/check_gemini.py

Nunca imprime ni transmite la API key salvo al SDK oficial de Google.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core.config import load_settings
from backend.brain.providers.gemini import GeminiProvider
from backend.brain.providers.ollama import ProviderError


async def main() -> int:
    settings = load_settings()
    provider = GeminiProvider(model=settings.brain.gemini_model)

    print(f"Modelo configurado: {provider.model}")
    print(f"SDK google-genai: {'instalado' if provider.sdk_installed else 'NO instalado'}")
    print(f"API key: {'configurada' if provider.api_key_configured else 'NO configurada'}")

    if not provider.sdk_installed:
        print('FALLO: instala el SDK ejecutando: python -m pip install -e ".[dev]"')
        return 2
    if not provider.api_key_configured:
        print("FALLO: configura GEMINI_API_KEY, JARVIS_GEMINI_API_KEY o GOOGLE_API_KEY en .env.")
        print("Obtén la clave desde Google AI Studio: https://aistudio.google.com/apikey")
        return 2

    try:
        reply = await provider.generate(
            [{"role": "user", "content": "Responde exactamente: GEMINI_OK"}],
            system="Esta es una prueba de conectividad. Responde exactamente GEMINI_OK.",
            max_tokens=24,
        )
        if "GEMINI_OK" not in reply:
            print(f"AVISO: Gemini respondió, pero el contenido fue inesperado: {reply}")
            return 1
        print("OK: Gemini respondió correctamente.")
        print(f"Respuesta: {reply}")
        print(f"Tokens: {provider.last_stats}")
        return 0
    except ProviderError as exc:
        print(f"FALLO: {exc}")
        print("Comprueba que la API key sea válida, que Gemini API esté habilitada "
              "y que el modelo esté disponible para tu cuenta.")
        return 1
    finally:
        await provider.aclose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
