"""Registro de herramientas de JARVIS con niveles de riesgo.

Arquitectura modular para que el cerebro (LLM) pueda invocar acciones
controladas. Cada herramienta declara:
- name, description, risk ('low' | 'medium' | 'high')
- handler: función que ejecuta la acción y devuelve un resultado real.

Reglas:
- Riesgo ALTO requiere confirmación explícita (confirm=True en la llamada).
- Ninguna herramienta ejecuta comandos arbitrarios del modelo.
- Las herramientas de riesgo bajo/medio son de solo lectura o reversibles.

Pendiente (no implementado aún, declarado honestamente):
- Búsqueda web en tiempo real.
- Ejecución de comandos de Windows arbitrarios.
- Planificación multi-paso autónoma.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Tool:
    name: str
    description: str
    risk: str  # 'low' | 'medium' | 'high'
    handler: Callable[..., dict[str, Any]]
    parameters: dict[str, str] = field(default_factory=dict)


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self._register_builtin()
        # Experimental: expose only sanitized availability, not UI contents.
        import os
        if os.getenv("JARVIS_COMPUTER_USE") == "1":
            from backend.computer.adapters import computer_status
            self.register(Tool(
                name="computer_status",
                description="Comprueba si los motores locales Agent Desktop y Agent Browser responden. No controla aplicaciones ni lee contenido privado.",
                risk="low",
                parameters={},
                handler=computer_status,
            ))
            from backend.computer.desktop_demo import desktop_demo
            self.register(Tool(
                name="computer_desktop_demo",
                description="Prueba explícita de control de escritorio JARVIS: abre una ventana de laboratorio, pulsa su botón por accesibilidad y verifica el resultado. No toca otras aplicaciones.",
                risk="medium",
                parameters={},
                handler=desktop_demo,
            ))

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": t.name,
                "description": t.description,
                "risk": t.risk,
                "parameters": t.parameters,
            }
            for t in self._tools.values()
        ]

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def execute(self, name: str, *, confirm: bool = False, **kwargs) -> dict[str, Any]:
        """Ejecuta una herramienta. Devuelve resultado real o error."""
        tool = self._tools.get(name)
        if tool is None:
            return {"ok": False, "error": f"herramienta desconocida: {name}"}
        if tool.risk == "high" and not confirm:
            return {
                "ok": False,
                "error": "riesgo alto: requiere confirmación explícita",
                "requires_confirmation": True,
                "tool": name,
            }
        start = time.perf_counter()
        try:
            result = tool.handler(**kwargs)
            result.setdefault("ok", True)
            result["tool"] = name
            result["risk"] = tool.risk
            result["ms"] = round((time.perf_counter() - start) * 1000, 1)
            return result
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "error": str(exc),
                "tool": name,
                "risk": tool.risk,
            }

    # ------------------------------------------------------------------
    # Herramientas integradas (riesgo bajo: solo lectura)
    # ------------------------------------------------------------------

    def _register_builtin(self) -> None:
        self.register(Tool(
            name="get_time",
            description="Devuelve la hora local actual.",
            risk="low",
            parameters={},
            handler=lambda: {"time": time.strftime("%H:%M:%S")},
        ))
        self.register(Tool(
            name="get_date",
            description="Devuelve la fecha local actual.",
            risk="low",
            parameters={},
            handler=lambda: {"date": time.strftime("%A %d de %B de %Y")},
        ))
        self.register(Tool(
            name="system_status",
            description="Estado del sistema de voz y cerebro de JARVIS.",
            risk="low",
            parameters={},
            handler=self._system_status,
        ))
        self.register(Tool(
            name="recall_memory",
            description="Recupera un recuerdo kv del usuario activo.",
            risk="low",
            parameters={"key": "clave del recuerdo"},
            handler=self._recall_memory,
        ))
        self.register(Tool(
            name="commitments_list",
            description="Lista los compromisos registrados del usuario en base de datos (pendientes, completados o cancelados). Fuente de verdad: nunca inventes compromisos.",
            risk="low",
            parameters={"status": "pending | done | cancelled | all (opcional)"},
            handler=self._commitments_list,
        ))
        # Ejemplo de riesgo alto (NO implementado: solo registro honesto)
        self.register(Tool(
            name="delete_file",
            description="BORRAR un archivo del disco (peligroso). Pendiente de implementación segura.",
            risk="high",
            parameters={"path": "ruta del archivo"},
            handler=lambda **kw: {
                "ok": False,
                "error": "herramienta de riesgo alto no implementada aún",
            },
        ))

    # Handlers con acceso al estado (se inyectan desde la API)
    _voice_getter: Callable[[], dict[str, Any]] | None = None
    _memory_getter: Callable[[str], Any] | None = None
    _brain_getter: Callable[[], dict[str, Any]] | None = None
    _commitments_getter: Callable[..., Any] | None = None

    def bind(self, *, voice_status: Callable[[], dict[str, Any]],
             memory_recall: Callable[..., Any],
             brain_status: Callable[[], dict[str, Any]] | None = None,
             commitments_list: Callable[..., Any] | None = None) -> None:
        """Inyecta dependencias reales desde la aplicación."""
        self._voice_getter = voice_status
        self._memory_getter = memory_recall
        self._brain_getter = brain_status
        self._commitments_getter = commitments_list

    def _system_status(self) -> dict[str, Any]:
        """Estado estructurado de voz y cerebro (sin mezclarlos)."""
        out: dict[str, Any] = {"ok": True}
        if self._voice_getter is not None:
            v = self._voice_getter()
            stt = v.get("stt", {})
            tts = v.get("tts", {})
            out["voice"] = {
                "state": v.get("state"),
                "wake_mode": v.get("wake_mode"),
                "stt_engine": stt.get("engine"),
                "stt_model": stt.get("model"),
                "stt_ready": stt.get("ready"),
                "stt_loaded": stt.get("loaded"),
                "stt_model_downloaded": stt.get("model_downloaded"),
                "stt_engine_installed": stt.get("engine_installed"),
                "tts_engine": tts.get("engine"),
                "tts_ready": tts.get("ready"),
                "mic_level": v.get("mic_level"),
                "last_error": v.get("last_error"),
            }
        else:
            out["voice"] = {"error": "estado de voz no disponible"}
        if self._brain_getter is not None:
            out["brain"] = self._brain_getter()
        else:
            out["brain"] = {"error": "estado del cerebro no disponible"}
        return out

    def _recall_memory(self, key: str = "", user_id: str | None = None) -> dict[str, Any]:
        if self._memory_getter is None or not key:
            return {"ok": False, "error": "memoria no disponible o clave vacía"}
        try:
            value = self._memory_getter(key, user_id=user_id)
            if value is None:
                return {"ok": False, "key": key, "error": "recuerdo no encontrado o no aprobado"}
            return {"ok": True, "key": key, "value": value}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def _commitments_list(self, user_id: str | None = None,
                          status: str = "pending") -> dict[str, Any]:
        """Compromisos reales desde SQLite (E5 4C). Solo lectura."""
        if self._commitments_getter is None:
            return {"ok": False, "error": "sistema de compromisos no disponible"}
        try:
            status = (status or "pending").strip().lower()
            if status == "all":
                out: dict[str, Any] = {"ok": True, "commitments": {}}
                for st in ("pending", "done", "cancelled"):
                    out["commitments"][st] = self._commitments_getter(
                        user_id, status=st
                    )
                return out
            if status not in ("pending", "done", "cancelled"):
                status = "pending"
            rows = self._commitments_getter(user_id, status=status)
            return {"ok": True, "status": status, "commitments": rows}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
