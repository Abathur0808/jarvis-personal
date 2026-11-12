"""Contratos de integración de navegadores.

La importación no conecta ni inicia ningún navegador.
"""
from backend.browser.protocol import BrowserAdapter, BrowserCapabilities, BrowserTab

__all__ = ["BrowserAdapter", "BrowserCapabilities", "BrowserTab"]
