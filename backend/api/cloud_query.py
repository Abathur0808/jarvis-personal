"""Cloud-only deterministic clock and read-only search routing."""
from __future__ import annotations

import os
import re
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

from backend.brain.web import wants_web, _PRIVATE, _ACTION

def normalize(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold())
                   if not unicodedata.combining(c)).strip(" ¿?¡!.,;")

_CLOCK = re.compile(r"(?:(?:jarvis|yarbis)[, ]+)?(?:(?:dime|diga|me puedes decir|puedes decirme) )?(?:que hora es|que hora tienes|cual es la hora|la hora exacta|la hora actual)(?: (?:ahora|en este momento|en chile|en calama|en santiago|por favor))*")
_GOOGLE = re.compile(r"\b(?:busca(?:r|me|lo|la)?|consulta(?:r|lo|la)?|averigua(?:r|lo|la)?|investiga(?:r|lo|la)?|ver(?:lo|la)?|mira(?:r|lo|la)?|revisa(?:r|lo|la)?|comprueba(?:r|lo|la)?)\b.{0,100}\b(?:google|internet|web)\b")
_REFERENCE = re.compile(r"(?:(?:y )?(?:puedes|podrias|puede|podria) )?(?:buscarlo|buscarla|buscalo|buscala|verlo|verla|consultarlo|consultarla|consultalo|consultala|revisarlo|revisarla|revisalo|revisala|comprobarlo|comprobarla|mirarlo|mirarla|miralo|mirala)(?: (?:en|por) (?:google|internet|la web|web))(?: por favor)?")
_NEGATED = re.compile(r"\b(?:no (?:busques|buscar|consultes|consultar|investigues|investigar|uses|usar|quiero que busques)|sin (?:buscar|consultar|usar|internet)|no (?:en|por) (?:google|internet))\b")

def route(text, previous=""):
    """Return (clock|web|chat|clarify, query). Never send memory wholesale."""
    n = normalize(text)
    if _CLOCK.fullmatch(n):
        return "clock", ""
    if _ACTION.search(text) or _NEGATED.search(n):
        return "chat", text
    if _REFERENCE.fullmatch(n):
        if _CLOCK.fullmatch(normalize(previous)):
            return "clock", ""
        if previous and len(previous) <= 700 and not _PRIVATE.search(previous) and not _ACTION.search(previous):
            return "web", previous
        return "clarify", ""
    if _GOOGLE.search(n) or wants_web(text):
        if _PRIVATE.search(text):
            return "clarify", ""
        return "web", text
    return "chat", text

def clock_reply(now=None):
    tz = ZoneInfo(os.getenv("JARVIS_CLOUD_TIMEZONE", "America/Santiago"))
    moment = datetime.now(tz) if now is None else now.astimezone(tz)
    return f"Señor, son las {moment.hour} horas con {moment.minute:02d} minutos, según el reloj del servidor en la zona {tz.key}."

def previous_question(memory, uid, thread_id):
    history = memory.get_history(uid, limit=4, thread_id=thread_id)
    return next((item["content"] for item in reversed(history)
                 if item.get("role") == "user"), "")
