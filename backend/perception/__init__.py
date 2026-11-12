"""Percepción del escritorio para JARVIS.

Los adaptadores son opt-in: importar el paquete no inicia capturas.
"""
from backend.perception.screen import ActiveWindow, ScreenAdapter, ScreenCapture

__all__ = ["ActiveWindow", "ScreenAdapter", "ScreenCapture"]
