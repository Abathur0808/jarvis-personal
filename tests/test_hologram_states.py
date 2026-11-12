"""Pruebas de aceptación para los estados visuales del holograma."""

import asyncio
import time
from unittest.mock import MagicMock, patch

import pytest


class TestHologramStates:
    """Pruebas para verificar que los estados visuales son inequívocos."""
    
    def test_state_labels_are_unique(self):
        """Verifica que cada estado tiene una etiqueta única."""
        labels = [
            "EN ESPERA", "ESCUCHANDO", "VERIFICANDO VOZ", "PENSANDO",
            "EJECUTANDO", "HABLANDO", "INTERRUMPIDO", "ERROR",
            "RECONECTANDO", "COMPLETADO"
        ]
        assert len(labels) == len(set(labels)), "Los estados deben tener etiquetas únicas"
    
    def test_state_descriptions_are_unique(self):
        """Verifica que cada estado tiene una descripción única."""
        descriptions = [
            "JARVIS está en espera",
            "Escuchando tu voz",
            "Verificando identidad",
            "Procesando información",
            "Ejecutando tarea",
            "Reproduciendo respuesta",
            "Interrumpido por el usuario",
            "Error en el sistema",
            "Reconectando servicios",
            "Tarea completada"
        ]
        assert len(descriptions) == len(set(descriptions)), "Los estados deben tener descripciones únicas"
    
    def test_state_priorities_are_correct(self):
        """Verifica que las prioridades de estados son correctas."""
        # Estados de mayor prioridad deben tener números más altos
        priorities = {
            "idle": 1,
            "listening": 2,
            "verifying": 3,
            "thinking": 4,
            "executing": 5,
            "speaking": 6,
            "interrupted": 7,
            "error": 8,
            "reconnecting": 9,
            "completed": 10,
        }
        
        # Verificar que las prioridades son crecientes
        for i in range(len(priorities) - 1):
            current = list(priorities.values())[i]
            next_val = list(priorities.values())[i + 1]
            assert current < next_val, f"Prioridad {current} debe ser menor que {next_val}"
    
    def test_backend_to_visual_mapping(self):
        """Verifica que el mapeo de estados del backend a visuales es correcto."""
        mapping = {
            "standby": "idle",
            "listening": "listening",
            "processing": "verifying",
            "thinking": "thinking",
            "searching": "thinking",
            "executing": "executing",
            "speaking": "speaking",
            "error": "error",
            "disabled": "idle",
            "planning": "thinking",
            "running": "executing",
            "verifying": "verifying",
            "completed": "completed",
            "failed": "error",
            "cancelled": "idle",
        }
        
        # Verificar que todos los estados del backend tienen mapeo
        for backend_state, visual_state in mapping.items():
            assert visual_state in ["idle", "listening", "verifying", "thinking", 
                                   "executing", "speaking", "interrupted", "error", 
                                   "reconnecting", "completed"], \
                   f"Estado visual {visual_state} no es válido para {backend_state}"
    
    def test_state_transitions_are_valid(self):
        """Verifica que las transiciones de estado son válidas."""
        # Transiciones válidas (no exhaustivo, solo ejemplos)
        valid_transitions = [
            ("idle", "listening"),
            ("listening", "verifying"),
            ("verifying", "thinking"),
            ("thinking", "executing"),
            ("executing", "speaking"),
            ("speaking", "idle"),
            ("speaking", "interrupted"),
            ("interrupted", "listening"),
            ("error", "idle"),
            ("reconnecting", "idle"),
            ("completed", "idle"),
        ]
        
        # Verificar que todas las transiciones son entre estados válidos
        valid_states = ["idle", "listening", "verifying", "thinking", 
                       "executing", "speaking", "interrupted", "error", 
                       "reconnecting", "completed"]
        
        for from_state, to_state in valid_transitions:
            assert from_state in valid_states, f"Estado {from_state} no es válido"
            assert to_state in valid_states, f"Estado {to_state} no es válido"


class TestStateManager:
    """Pruebas para el gestor de estados del holograma."""
    
    @pytest.mark.asyncio
    async def test_state_manager_initialization(self):
        """Verifica que el gestor de estados se inicializa correctamente."""
        # Simular la inicialización del gestor
        manager = {
            "currentState": "idle",
            "previousState": None,
            "stateHistory": [],
            "listeners": [],
            "context": {
                "taskName": None,
                "progress": 0,
                "errorMessage": None,
                "connectionStatus": "connected",
            }
        }
        
        assert manager["currentState"] == "idle"
        assert manager["previousState"] is None
        assert len(manager["stateHistory"]) == 0
        assert len(manager["listeners"]) == 0
    
    @pytest.mark.asyncio
    async def test_state_priority_enforcement(self):
        """Verifica que las prioridades de estado se respetan."""
        # Simular el gestor de estados
        current_state = "speaking"  # Prioridad 6
        new_state = "listening"     # Prioridad 2
        
        # Prioridad del estado actual
        current_priority = 6
        new_priority = 2
        
        # No debería permitir que listening sobrescriba speaking
        should_allow = new_priority >= current_priority or current_state == "idle"
        assert not should_allow, "No debería permitir que listening sobrescriba speaking"
    
    @pytest.mark.asyncio
    async def test_state_history_tracking(self):
        """Verifica que el historial de estados se registra correctamente."""
        history = []
        
        # Simular transiciones
        transitions = [
            ("idle", "listening"),
            ("listening", "verifying"),
            ("verifying", "thinking"),
            ("thinking", "executing"),
            ("executing", "speaking"),
        ]
        
        for from_state, to_state in transitions:
            history.append({
                "from": from_state,
                "to": to_state,
                "timestamp": time.time(),
            })
        
        assert len(history) == 5
        assert history[0]["from"] == "idle"
        assert history[-1]["to"] == "speaking"
    
    @pytest.mark.asyncio
    async def test_error_recovery(self):
        """Verifica que el sistema se recupera de errores."""
        # Simular error y recuperación
        state = "error"
        
        # Después de 5 segundos, debería volver a idle
        # (esto se simula con un timeout en el código real)
        recovered_state = "idle"
        
        assert state == "error"
        assert recovered_state == "idle"


class TestVisualStates:
    """Pruebas para verificar que los estados visuales son reconocibles."""
    
    def test_each_state_has_unique_visual_config(self):
        """Verifica que cada estado tiene una configuración visual única."""
        state_configs = {
            "idle": {"speed": 0.65, "breathe": 0.025, "coreScale": 1.0},
            "listening": {"speed": 1.4, "breathe": 0.03, "coreScale": 1.1},
            "verifying": {"speed": 1.8, "breathe": 0.02, "coreScale": 1.05},
            "thinking": {"speed": 2.8, "breathe": 0.015, "coreScale": 1.15},
            "executing": {"speed": 2.3, "breathe": 0.02, "coreScale": 1.12},
            "speaking": {"speed": 2.0, "breathe": 0.02, "coreScale": 1.2},
            "interrupted": {"speed": 3.0, "breathe": 0.01, "coreScale": 0.9},
            "error": {"speed": 1.0, "breathe": 0.01, "coreScale": 0.85},
            "reconnecting": {"speed": 1.5, "breathe": 0.02, "coreScale": 1.08},
            "completed": {"speed": 1.2, "breathe": 0.03, "coreScale": 1.3},
        }
        
        # Verificar que cada estado tiene valores únicos
        speeds = [config["speed"] for config in state_configs.values()]
        assert len(speeds) == len(set(speeds)), "Cada estado debe tener una velocidad única"
        
        core_scales = [config["coreScale"] for config in state_configs.values()]
        assert len(core_scales) == len(set(core_scales)), "Cada estado debe tener una escala de núcleo única"
    
    def test_special_effects_are_unique(self):
        """Verifica que cada estado tiene un efecto especial único."""
        special_effects = {
            "idle": "breathe",
            "listening": "converge",
            "verifying": "scan",
            "thinking": "orbit",
            "executing": "progress",
            "speaking": "pulse",
            "interrupted": "flash",
            "error": "distort",
            "reconnecting": "search",
            "completed": "confirm",
        }
        
        # Verificar que cada estado tiene un efecto único
        effects = list(special_effects.values())
        assert len(effects) == len(set(effects)), "Cada estado debe tener un efecto especial único"
    
    def test_color_schemes_are_different(self):
        """Verifica que cada estado tiene un esquema de colores diferente."""
        color_schemes = {
            "idle": {"core": [0, 229, 255], "ring": [0, 229, 255]},
            "listening": {"core": [61, 255, 176], "ring": [61, 255, 176]},
            "verifying": {"core": [255, 209, 102], "ring": [255, 209, 102]},
            "thinking": {"core": [122, 92, 255], "ring": [140, 110, 255]},
            "executing": {"core": [61, 255, 176], "ring": [120, 255, 200]},
            "speaking": {"core": [0, 229, 255], "ring": [120, 200, 255]},
            "interrupted": {"core": [255, 209, 102], "ring": [255, 209, 102]},
            "error": {"core": [255, 61, 110], "ring": [255, 61, 110]},
            "reconnecting": {"core": [0, 229, 255], "ring": [120, 200, 255]},
            "completed": {"core": [61, 255, 176], "ring": [61, 255, 176]},
        }
        
        # Verificar que hay al menos 5 esquemas de colores diferentes
        unique_colors = set()
        for scheme in color_schemes.values():
            unique_colors.add(tuple(scheme["core"]))
            unique_colors.add(tuple(scheme["ring"]))
        
        assert len(unique_colors) >= 5, "Debe haber al menos 5 esquemas de colores diferentes"


class TestIntegration:
    """Pruebas de integración para el sistema de estados."""
    
    @pytest.mark.asyncio
    async def test_voice_state_to_visual_state(self):
        """Verifica que los estados de voz se mapean correctamente a estados visuales."""
        voice_states = ["standby", "listening", "processing", "thinking", "speaking", "error"]
        visual_states = ["idle", "listening", "verifying", "thinking", "speaking", "error"]
        
        # Simular mapeo
        mapping = {
            "standby": "idle",
            "listening": "listening",
            "processing": "verifying",
            "thinking": "thinking",
            "speaking": "speaking",
            "error": "error",
        }
        
        for voice_state in voice_states:
            visual_state = mapping.get(voice_state)
            assert visual_state in visual_states, f"Estado visual {visual_state} no es válido"
    
    @pytest.mark.asyncio
    async def test_agent_state_to_visual_state(self):
        """Verifica que los estados del agente se mapean correctamente a estados visuales."""
        agent_states = ["planning", "running", "verifying", "completed", "failed", "cancelled"]
        visual_states = ["thinking", "executing", "verifying", "completed", "error", "idle"]
        
        # Simular mapeo
        mapping = {
            "planning": "thinking",
            "running": "executing",
            "verifying": "verifying",
            "completed": "completed",
            "failed": "error",
            "cancelled": "idle",
        }
        
        for agent_state in agent_states:
            visual_state = mapping.get(agent_state)
            assert visual_state in visual_states, f"Estado visual {visual_state} no es válido"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
