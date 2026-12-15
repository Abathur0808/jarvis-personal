"""Icono de bandeja del sistema para JARVIS Desktop (pystray + PIL)."""

from __future__ import annotations

from typing import Callable
from pathlib import Path

from PIL import Image, ImageDraw


def make_icon(size: int = 64) -> Image.Image:
    """Load the branded core if installed; preserve the old icon as fallback."""
    path = Path(__file__).with_name("jarvis.ico")
    if path.is_file():
        try:
            with Image.open(path) as source:
                return source.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
        except (OSError, ValueError):
            pass
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = size / 2
    # halo
    for r, alpha in [(size * 0.48, 40), (size * 0.40, 70), (size * 0.32, 110)]:
        d.ellipse([c - r, c - r, c + r, c + r], fill=(53, 224, 255, alpha))
    # núcleo
    d.ellipse([c - size * 0.16, c - size * 0.16, c + size * 0.16, c + size * 0.16],
              fill=(220, 250, 255, 255))
    return img


def create_tray(
    on_open: Callable[[], None],
    on_quit: Callable[[], None],
    on_toggle_listen: Callable[[], None] | None = None,
    on_voice_setup: Callable[[], None] | None = None,
):
    """Crea y devuelve el icono de bandeja (pystray.Icon)."""
    import pystray

    menu_items = [
        pystray.MenuItem("Abrir JARVIS", lambda *_: on_open(), default=True),
    ]
    if on_toggle_listen is not None:
        menu_items.append(
            pystray.MenuItem("Alternar escucha", lambda *_: on_toggle_listen())
        )
    if on_voice_setup is not None:
        menu_items.append(pystray.MenuItem("Configurar mi voz", lambda *_: on_voice_setup()))
    menu_items.append(pystray.MenuItem("Salir", lambda *_: on_quit()))

    return pystray.Icon(
        "jarvis",
        make_icon(),
        "JARVIS PERSONAL",
        menu=pystray.Menu(*menu_items),
    )
