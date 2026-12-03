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
_FOLLOWUP = re.compile(r"(?:(?:jarvis|yarbis|yarvis)[, ]+)?(?:investiga mas|busca mas|averigua mas|comprueba eso|verifica eso|busca eso|revisa eso)(?: por favor)?")
_NEGATED = re.compile(r"\b(?:no (?:busques|buscar|consultes|consultar|investigues|investigar|uses|usar|quiero que busques)|sin (?:buscar|consultar|usar|internet)|no (?:en|por) (?:google|internet))\b")

_MAIL = re.compile(r"\b(?:gmail|(?:mi[s]?|el|los) correos?(?: electronicos?)?|bandeja de entrada)\b")
_MAIL_READ = re.compile(r"\b(?:revisa\w*|lee\w*|leer|consulta\w*|muestra\w*|dime|tengo|hay|llego|llegado|puedes|puede|podrias|ver|mirar|mira|acceder|resumen|que|cuales|cuantos|recibido)\b")
_MAIL_WRITE = re.compile(r"\b(?:envia\w*|enviar|responde\w*|responder|redacta\w*|borra\w*|elimina\w*|archiva\w*|marca\w*|escribe|reenviar|reenvia\w*)\b")
_WEB_CAP = re.compile(r"\b(?:puedes|puede|podrias|eres capaz de|tienes acceso a|sabes)\b.{0,50}\b(?:navegar|internet|buscar en la web|buscar en google)\b")
_BRIEF = re.compile(r"\b(?:resumen|informe|reporte|briefing|panorama)\b.{0,30}\b(?:del dia|diario|de hoy|matutino)\b")
_WEATHER = re.compile(r"\b(?:clima|pronostico|temperatura|tiempo|viento|precipitaciones|lluvia)\b")
_WEB_SEARCH = re.compile(r"\b(?:busca\w*|investiga\w*|averigua\w*|consulta\w*|navega\w*)\b")
_LOCAL_WEATHER = re.compile(r"\b(?:calama|aqui|ahora|hoy|manana)\b")

def route(text, previous=""):
    """Return (clock|web|chat|clarify, query). Never send memory wholesale."""
    from backend.memory.cognitive import command
    if command(text) is not None:
        return "cognitive", ""
    n = normalize(text)
    if _CLOCK.fullmatch(n):
        return "clock", ""
    if _MAIL.search(n):
        if re.search(r"\b(?:no|sin) (?:quiero que |necesito que )?(?:revis\w*|le\w*|consult\w*|mir\w*|busc\w*|acced\w*)\b",n):
            return "mail_noop", ""
        if _MAIL_WRITE.search(n):
            return "mail_write", ""
        if _MAIL_READ.search(n):
            return "mail", ""
        # Never pass a private mail query to public search.
        return "mail", ""
    if _ACTION.search(text) or _NEGATED.search(n):
        return "chat", text
    if _BRIEF.search(n):
        return "brief", ""
    if re.search(r"\b(?:mi memoria|mis recuerdos|mi historial|mis archivos|mis documentos|mis contactos|mi agenda|mis conversaciones)\b", n):
        return "chat", text
    if _REFERENCE.fullmatch(n) or _FOLLOWUP.fullmatch(n):
        if _CLOCK.fullmatch(normalize(previous)):
            return "clock", ""
        if previous and len(previous) <= 700 and not _PRIVATE.search(previous) and not _ACTION.search(previous) and not _MAIL.search(normalize(previous)) and command(previous) is None and not re.search(r"\b(?:mi[s]?|nuestro[s]?|nuestra[s]?)\s+(?:memoria|recuerdos?|historial|archivos?|documentos?|contactos?|agenda|conversaciones?|datos?|direccion|telefono)\b", normalize(previous)):
            return "web", previous
        return "clarify", ""
    if _WEB_CAP.search(n) and not re.search(r"\b(?:sobre|acerca de|que|cuanto|cuando|quien|cual)\b", n):
        return "web_cap", ""
    if _WEATHER.search(n) and re.search(r"\bcalama\b",n) and not re.search(r"\b(?:manana|semana|ayer|historico)\b",n):
        return "weather", ""
    if _GOOGLE.search(n) or wants_web(text) or _WEB_SEARCH.search(n) or (_WEATHER.search(n) and _LOCAL_WEATHER.search(n)) or "navegar por internet" in n:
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
