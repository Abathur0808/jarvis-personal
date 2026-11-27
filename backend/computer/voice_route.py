"""Explicit opt-in voice route for the harmless desktop lab only.

Dispatch to the API's event loop: voice streaming has its own worker loop.
No arbitrary tools, LLM planning, or implicit authorization.
"""
from __future__ import annotations

import asyncio
import re
import unicodedata

from backend.agent.models import TaskState

OBJECTIVE = "prueba de control de escritorio"


def desktop_demo_intent(text: str) -> bool:
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    # Only punctuation at the edges and a comma after the wake name.
    folded = " ".join(folded.strip(" \t\n¡!¿?.").split())
    return bool(re.fullmatch(
        r"(?:(?:jarvis|yarvis|yarbis),? )?(?:por favor,? )?"
        r"(?:(?:realiza|ejecuta|haz|inicia) )?(?:la )?"
        r"prueba de control de escritorio(?: de jarvis)?(?:,? por favor)?",
        folded,
    ))


async def run_demo(agent, user_id, *, allowed, cancelled, record_user, timeout=27):
    """Runs on the API loop. Return a factual spoken response."""
    if not allowed() or cancelled():
        return "Señor, no he iniciado la prueba. El control no está autorizado o la solicitud fue cancelada."
    record_user()
    task = agent.run(user_id, OBJECTIVE)
    deadline = asyncio.get_running_loop().time() + timeout
    try:
        while task.state not in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
            if cancelled() or not allowed() or asyncio.get_running_loop().time() >= deadline:
                agent.cancel(task.id)
                return "Señor, he solicitado detener la prueba. No puedo confirmar que se haya completado."
            await asyncio.sleep(0.1)
        if (task.state == TaskState.COMPLETED
                and any(s.tool == "computer_desktop_demo" and (s.result or {}).get("verified") is True
                        for s in task.steps)):
            return "Señor, he pulsado el botón de la ventana de prueba y he verificado el resultado."
        if task.state == TaskState.CANCELLED:
            return "Señor, la prueba fue cancelada."
        if any(s.state.value == "blocked" for s in task.steps):
            return "Señor, el perfil actual no tiene autorización para realizar la prueba."
        return "Señor, no pude verificar el clic de prueba. Puede consultar el detalle en el motor de agentes."
    except asyncio.CancelledError:
        agent.cancel(task.id)
        raise


async def dispatch_demo(api_loop, agent, user_id, **kwargs):
    """Bridge worker loop to API loop without sharing asyncio tasks across loops."""
    if asyncio.get_running_loop() is api_loop:
        return await run_demo(agent, user_id, **kwargs)
    future = asyncio.run_coroutine_threadsafe(run_demo(agent, user_id, **kwargs), api_loop)
    try:
        return await asyncio.wrap_future(future)
    except asyncio.CancelledError:
        future.cancel()
        raise
