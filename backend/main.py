"""Punto de entrada del backend JARVIS Personal.

Uso:
    python -m backend.main            # servidor uvicorn
    jarvis                            # equivalente (script instalado)
"""

from __future__ import annotations

import uvicorn

from backend.api.main import app
from backend.core.config import load_settings


def run() -> None:
    settings = load_settings()
    uvicorn.run(
        "backend.api.main:app",
        host="127.0.0.1",
        port=settings.port,
        reload=False,
    )


if __name__ == "__main__":
    run()
