"""Sanitized turn diagnostics. Never log exception messages, prompts or secrets."""
import asyncio
import sqlite3
import httpx
from fastapi import HTTPException
from backend.brain.providers.ollama import ProviderError

MESSAGES = {
    "quota": "El proveedor de IA alcanzó un límite de solicitudes o tokens.",
    "provider_auth": "El proveedor de IA rechazó la autorización del servidor.",
    "provider_http": "El proveedor de IA devolvió un error.",
    "timeout": "La operación cloud agotó el tiempo de espera.",
    "network": "El servidor perdió la conexión con un servicio externo.",
    "provider": "El proveedor de IA no completó la respuesta.",
    "storage": "No se pudo completar una operación de almacenamiento.",
    "session": "La autorización del dispositivo ya no es válida.",
    "internal": "El servidor no pudo completar el turno.",
}


def classify(exc):
    chain, seen = [], set()
    while exc is not None and id(exc) not in seen and len(chain) < 10:
        seen.add(id(exc))
        chain.append(exc)
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    for item in chain:
        if isinstance(item, httpx.HTTPStatusError):
            status = item.response.status_code
            return ("quota" if status == 429 else "provider_auth" if status in (401,403)
                    else "provider_http"), status
        if isinstance(item, HTTPException) and item.status_code in (401,403):
            return "session", item.status_code
    if any(isinstance(x,(asyncio.TimeoutError,httpx.TimeoutException)) for x in chain):
        return "timeout", None
    if any(isinstance(x,httpx.RequestError) for x in chain):
        return "network", None
    if any(isinstance(x,sqlite3.Error) for x in chain):
        return "storage", None
    if any(isinstance(x,ProviderError) for x in chain):
        return "provider", None
    return "internal", None
