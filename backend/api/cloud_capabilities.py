"""Explicit cloud capabilities. Private Gmail metadata never enters the LLM."""
from __future__ import annotations

import asyncio
import logging
import math
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from fastapi import HTTPException
from backend.brain.web import search_web

LOG = logging.getLogger(__name__)
KINDS = {"mail", "mail_write", "mail_noop", "brief", "weather", "web_cap"}


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Invalid weather number")
    return round(value)


def weather_text(data):
    c, d = data["current"], data["daily"]
    return (f"En Calama, la temperatura estimada es de {number(c['temperature_2m'])} grados, "
            f"con viento de {number(c['wind_speed_10m'])} kilómetros por hora "
            f"y ráfagas de {number(c['wind_gusts_10m'])}. "
            f"Hoy se estima una máxima de {number(d['temperature_2m_max'][0])} grados, "
            f"una mínima de {number(d['temperature_2m_min'][0])} "
            f"y una probabilidad máxima de precipitación del {number(d['precipitation_probability_max'][0])} por ciento. "
            "Fuente: Open-Meteo.")


async def weather():
    try:
        async with httpx.AsyncClient(timeout=7, follow_redirects=False, trust_env=False) as client:
            response = await client.get("https://api.open-meteo.com/v1/forecast", params={
                "latitude": -22.46, "longitude": -68.93, "timezone": "America/Santiago",
                "forecast_days": 1,
                "current": "temperature_2m,wind_speed_10m,wind_gusts_10m",
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            })
            response.raise_for_status()
            return weather_text(response.json())
    except Exception as exc:
        LOG.warning("Weather request failed: %s", type(exc).__name__)
        return "No pude actualizar el tiempo de Calama en este momento."


async def headlines():
    try:
        result = await asyncio.wait_for(asyncio.to_thread(
            search_web, "noticias de Chile hoy", limit=2, news=True), timeout=9)
        if result.get("ok") and result.get("sources"):
            # Report headlines, not unverified model summaries.
            return "Titulares de Chile: " + ". ".join(
                str(s["title"])[:160] for s in result["sources"][:2]) + "."
    except Exception as exc:
        LOG.warning("Brief headlines failed: %s", type(exc).__name__)
    return "No pude verificar titulares de hoy."


def private_alerts(accounts, uid):
    result = accounts.initiative.snapshot(uid)
    return (f"Tiene {result['unread']} avisos pendientes "
            f"y {len(result['reminders'])} recordatorios programados.")


async def mail_reply(accounts, user):
    if not accounts.gmail.path(user["user_id"]).is_file():
        return "Señor, Gmail no está vinculado. Autorícelo desde el portal de JARVIS."
    try:
        result = await asyncio.wait_for(accounts.gmail.inbox(user), timeout=25)
    except HTTPException as exc:
        if exc.status_code == 409:
            return "Señor, la autorización de Gmail requiere volver a vincular la cuenta."
        return "Señor, Gmail está vinculado, pero Google no respondió correctamente a esta consulta."
    except Exception as exc:
        LOG.warning("Mail query failed: %s",type(exc).__name__)
        return "Señor, no pude consultar Gmail en este momento."
    rows = result["messages"]
    if not rows:
        return "Señor, no encontré mensajes en su bandeja de entrada."
    unread = sum(bool(r["unread"]) for r in rows)
    out = [f"Señor, consulté {len(rows)} mensajes recientes de su bandeja de entrada; {unread} están sin leer."]
    # The response may be sent to a remote TTS service. Do not include
    # subjects, senders, message content, or other raw Gmail data.
    out.append("Puede revisar remitentes y asuntos en el portal privado. No he modificado ningún mensaje.")
    return " ".join(out)


async def brief(accounts, user):
    moment = datetime.now(ZoneInfo("America/Santiago"))
    greeting = "Buenos días" if moment.hour < 12 else ("Buenas tardes" if moment.hour < 20 else "Buenas noches")
    forecast, news = await asyncio.gather(weather(), headlines())
    try:
        alerts = private_alerts(accounts, user["user_id"])
    except Exception:
        alerts = "No pude consultar los avisos pendientes."
    days = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
    months = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre")
    date = f"{days[moment.weekday()]} {moment.day} de {months[moment.month-1]}"
    return f"{greeting}, señor. Hoy es {date}. Son las {moment.hour} horas con {moment.minute:02d} minutos. {forecast} {alerts} {news} Estoy a su disposición."


async def answer(kind, accounts, user):
    if kind == "mail":
        return await mail_reply(accounts, user), "gmail"
    if kind == "mail_noop":
        return "Entendido, señor. No consultaré su correo en este turno.", "gmail"
    if kind == "mail_write":
        return "Señor, puedo consultar los encabezados de Gmail. El envío, la edición y el borrado aún no están habilitados por voz.", "gmail"
    if kind == "brief":
        return await brief(accounts, user), "brief"
    if kind == "weather":
        return await weather(), "weather"
    if kind == "web_cap":
        return "Sí, señor. Puedo consultar información pública en internet mediante el buscador de mi servidor. No controlo un navegador físico desde el iPhone. Indíqueme qué quiere buscar.", "local"
    raise ValueError("Unknown capability")
