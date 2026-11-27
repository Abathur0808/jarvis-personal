"""Planificador: convierte un objetivo en pasos validados.

Estrategia:
1. Intenta generar un plan JSON con el LLM (Ollama) usando salida
   estructurada. El JSON se VALIDA siempre en backend: nombres de
   herramientas, parámetros y riesgo se verifican contra el registro.
2. Si el LLM falla o devuelve algo inválido, usa un planificador de
   reglas simple (palabras clave -> herramientas conocidas).
3. Si no hay herramientas aplicables, devuelve plan vacío -> el agente
   responde directamente con el cerebro (respuesta normal).
"""

from __future__ import annotations

import json
import re
from typing import Any

from backend.agent.models import Step, new_task_id
from backend.brain.tools import ToolRegistry

MAX_PLAN_STEPS = 5

_PLAN_PROMPT = """Eres el planificador de JARVIS. Convierte el objetivo del usuario en un plan de pasos.

Herramientas disponibles (JSON):
{tools}

Responde SOLO con un JSON válido (sin markdown, sin explicaciones):
{{"steps": [{{"description": "...", "tool": "nombre_herramienta", "params": {{}}}}]}}

Reglas:
- Máximo {max_steps} pasos.
- Solo usa herramientas de la lista. Si ninguna aplica, devuelve {{"steps": []}}.
- No inventes herramientas ni parámetros.
- Si el objetivo pide recordar o consultar memoria ("recuerda", "qué recuerdas", "memoria"),
  usa recall_memory con params.key = la clave exacta mencionada en el objetivo.
- Objetivo: {objective}"""

# Planificador de reglas de respaldo (palabras clave -> herramientas)
_RULES: list[tuple[re.Pattern, str, dict[str, Any]]] = [
    (re.compile(r"hora|qué hora|dime la hora", re.I), "get_time", {}),
    (re.compile(r"fecha|qué día|día es hoy", re.I), "get_date", {}),
    (re.compile(r"estado del sistema|estado completo|estado de mi sistema|cómo está|revisa el sistema|salud del sistema|comprueba el estado|estado de voz|estado de stt|whisper|estado de ollama|proveedor de ia", re.I), "system_status", {}),
    (re.compile(r"recuerda|recuerdas|recuerdo de|qué sabes de|recall_memory|consulta.*memoria|memoria.*clave", re.I), "recall_memory", {}),
    (re.compile(r"compromiso|promet|pendiente|tengo que|debo|tarea|qué me dijiste|que me dijiste", re.I), "commitments_list", {}),
]


def _tools_schema(registry: ToolRegistry) -> str:
    return json.dumps(registry.list_tools(), ensure_ascii=False)


def _validate_step(raw: dict[str, Any], registry: ToolRegistry, index: int) -> Step | None:
    """Valida un paso del LLM contra el registro. Devuelve None si es inválido."""
    tool_name = str(raw.get("tool", "")).strip()
    tool = registry.get(tool_name)
    if tool_name == "computer_desktop_demo":
        return None  # Only the explicit, deterministic route above.
    if tool is None:
        return None
    params = raw.get("params") or {}
    if not isinstance(params, dict):
        params = {}
    # Filtrar parámetros a los declarados por la herramienta
    allowed = set(tool.parameters.keys())
    params = {k: v for k, v in params.items() if k in allowed} if allowed else {}
    return Step(
        id=f"s{index + 1}",
        description=str(raw.get("description", tool_name))[:200],
        tool=tool_name,
        params=params,
        risk=tool.risk,
    )


def _parse_llm_plan(text: str, registry: ToolRegistry) -> list[Step]:
    """Extrae y valida el JSON del plan del LLM."""
    # El modelo puede envolver el JSON en markdown o texto extra
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list):
        return []
    steps: list[Step] = []
    for i, raw in enumerate(raw_steps[:MAX_PLAN_STEPS]):
        if not isinstance(raw, dict):
            continue
        step = _validate_step(raw, registry, len(steps))
        if step is not None:
            steps.append(step)
    return steps


def _extract_memory_key(objective: str) -> str:
    """Extrae la clave del recuerdo mencionada en el objetivo."""
    # Las claves suelen contener guiones bajos: preferirlas
    tokens = re.findall(r"[A-Za-z0-9_\-]{3,}", objective)
    under = [t for t in tokens if "_" in t and "memory" not in t.lower() and "recall" not in t.lower()]
    if under:
        return under[-1].strip(".,;:!?")
    # Preferir texto tras "sobre"/"clave"/"llave"; si no, la última palabra
    m = re.search(r"(?:sobre|clave|llave)(?:\s+\w+){0,2}\s+([A-Za-z0-9_\-]{3,})", objective, re.I)
    if m:
        return m.group(1).strip(".,;:!?")
    m = re.search(r"([A-Za-z0-9_\-]{3,})\s*[?.!]*\s*$", objective)
    if m:
        return m.group(1)
    return ""


def _rule_plan(objective: str, registry: ToolRegistry) -> list[Step]:
    """Planificador de respaldo por palabras clave."""
    steps: list[Step] = []
    for pattern, tool_name, params in _RULES:
        if pattern.search(objective) and registry.get(tool_name):
            tool = registry.get(tool_name)
            step_params = dict(params)
            if tool_name == "recall_memory" and not step_params.get("key"):
                key = _extract_memory_key(objective)
                if key:
                    step_params["key"] = key
            steps.append(Step(
                id=f"s{len(steps) + 1}",
                description=f"Consultar {tool_name}",
                tool=tool_name,
                params=step_params,
                risk=tool.risk if tool else "low",
            ))
    return steps[:MAX_PLAN_STEPS]


async def plan_objective(
    objective: str,
    registry: ToolRegistry,
    generate_fn,
    *,
    max_llm_calls: int = 8,
    context: str = "",
) -> tuple[list[Step], int]:
    """Genera un plan validado. Devuelve (steps, llm_calls_usadas).

    generate_fn: callable async (messages, system=...) -> str  (BrainManager.generate)
    """
    # Explicit test intent only. Never let model-generated text invoke the fixture.
    demo = registry.get("computer_desktop_demo")
    if demo and re.fullmatch(r"\s*(?:realiza |ejecuta |haz |inicia )?(?:la )?prueba de control de escritorio(?: de jarvis)?[.!]?\s*", objective, re.I):
        return [Step(id="s1", description="Prueba control de escritorio",
                     tool=demo.name, params={}, risk=demo.risk)], 0
    # 1. Intentar plan con LLM
    context_block = f"\nContexto del usuario (memoria aprobada y conversación reciente):\n{context[:1500]}\n" if context else ""
    prompt = _PLAN_PROMPT.format(
        tools=_tools_schema(registry),
        max_steps=MAX_PLAN_STEPS,
        objective=objective[:500] + context_block,
    )
    try:
        text = await generate_fn(
            [{"role": "user", "content": prompt}],
            system="Eres un planificador. Responde solo JSON válido.",
            max_tokens=600,
        )
        steps = _parse_llm_plan(text, registry)
        if steps:
            # recall_memory sin clave: intentar extraerla del objetivo
            for s in steps:
                if s.tool == "recall_memory" and not s.params.get("key"):
                    key = _extract_memory_key(objective)
                    if key:
                        s.params["key"] = key
            # recall_memory solo es válido si el objetivo pide memoria; el
            # LLM a veces lo añade espuriamente y su fallo tumba la tarea.
            _MEM_RE = re.compile(r"recuerda|recuerdas|recuerdo|memoria|recall", re.I)
            steps = [
                s for s in steps
                if s.tool != "recall_memory"
                or (_MEM_RE.search(objective) and s.params.get("key"))
            ]
            if not steps:
                return _rule_plan(objective, registry), 1
            # El LLM a veces repite el mismo paso; ejecutar duplicados
            # desperdicia tiempo y llamadas a herramientas.
            seen: set[tuple[str, str]] = set()
            deduped: list[Step] = []
            for s in steps:
                key = (s.tool, json.dumps(s.params, sort_keys=True, default=str))
                if key in seen:
                    continue
                seen.add(key)
                deduped.append(s)
            steps = deduped
            # Si el objetivo coincide con una regla pero el LLM no usó esa
            # herramienta, el plan es incorrecto: usar el planificador de reglas.
            for pattern, tool_name, _params in _RULES:
                if pattern.search(objective) and not any(s.tool == tool_name for s in steps):
                    rule_steps = _rule_plan(objective, registry)
                    if rule_steps:
                        return rule_steps, 1
            return steps, 1
    except Exception:  # noqa: BLE001 - fallback a reglas
        pass

    # 2. Planificador de reglas
    steps = _rule_plan(objective, registry)
    return steps, 0
