/* Modelo centralizado de estados del holograma JARVIS.
 * Unifica estados de voz, agente y onboarding en estados visuales inequívocos.
 * Prioriza estados importantes para evitar que eventos secundarios sobrescriban.
 */
(function () {
  "use strict";

  // Estados visuales del holograma
  const VisualState = {
    IDLE: "idle",                    // En espera
    LISTENING: "listening",          // Escuchando al usuario
    VERIFYING: "verifying",          // Verificando la voz
    THINKING: "thinking",            // Pensando/procesando
    EXECUTING: "executing",          // Ejecutando una acción
    SPEAKING: "speaking",            // Hablando
    INTERRUPTED: "interrupted",      // Interrumpido
    ERROR: "error",                  // Error
    RECONNECTING: "reconnecting",    // Reconectando
    COMPLETED: "completed",          // Acción completada
  };

  // Prioridades de estados (mayor número = mayor prioridad)
  const STATE_PRIORITY = {
    [VisualState.IDLE]: 1,
    [VisualState.LISTENING]: 2,
    [VisualState.VERIFYING]: 3,
    [VisualState.THINKING]: 4,
    [VisualState.EXECUTING]: 5,
    [VisualState.SPEAKING]: 6,
    [VisualState.INTERRUPTED]: 7,
    [VisualState.ERROR]: 8,
    [VisualState.RECONNECTING]: 9,
    [VisualState.COMPLETED]: 10,
  };

  // Mapeo de estados del backend a estados visuales
  const BACKEND_TO_VISUAL = {
    // Estados de voz
    "standby": VisualState.IDLE,
    "listening": VisualState.LISTENING,
    "processing": VisualState.VERIFYING,
    "thinking": VisualState.THINKING,
    "searching": VisualState.THINKING,
    "executing": VisualState.EXECUTING,
    "speaking": VisualState.SPEAKING,
    "error": VisualState.ERROR,
    "disabled": VisualState.IDLE,
    
    // Estados de agente
    "planning": VisualState.THINKING,
    "running": VisualState.EXECUTING,
    "verifying": VisualState.VERIFYING,
    "completed": VisualState.COMPLETED,
    "failed": VisualState.ERROR,
    "cancelled": VisualState.IDLE,
    
    // Estados de onboarding
    "onboarding": VisualState.VERIFYING,
    "onboarding_complete": VisualState.COMPLETED,
  };

  // Etiquetas textuales para cada estado
  const STATE_LABELS = {
    [VisualState.IDLE]: "EN ESPERA",
    [VisualState.LISTENING]: "ESCUCHANDO",
    [VisualState.VERIFYING]: "VERIFICANDO VOZ",
    [VisualState.THINKING]: "PENSANDO",
    [VisualState.EXECUTING]: "EJECUTANDO",
    [VisualState.SPEAKING]: "HABLANDO",
    [VisualState.INTERRUPTED]: "INTERRUMPIDO",
    [VisualState.ERROR]: "ERROR",
    [VisualState.RECONNECTING]: "RECONECTANDO",
    [VisualState.COMPLETED]: "COMPLETADO",
  };

  // Descripciones contextuales para cada estado
  const STATE_DESCRIPTIONS = {
    [VisualState.IDLE]: "JARVIS está en espera",
    [VisualState.LISTENING]: "Escuchando tu voz",
    [VisualState.VERIFYING]: "Verificando identidad",
    [VisualState.THINKING]: "Procesando información",
    [VisualState.EXECUTING]: "Ejecutando tarea",
    [VisualState.SPEAKING]: "Reproduciendo respuesta",
    [VisualState.INTERRUPTED]: "Interrumpido por el usuario",
    [VisualState.ERROR]: "Error en el sistema",
    [VisualState.RECONNECTING]: "Reconectando servicios",
    [VisualState.COMPLETED]: "Tarea completada",
  };

  class HologramStateManager {
    constructor() {
      this.currentState = VisualState.IDLE;
      this.previousState = null;
      this.stateHistory = [];
      this.listeners = [];
      this.context = {
        taskName: null,
        progress: 0,
        errorMessage: null,
        connectionStatus: "connected",
      };
      this.transitionTimeout = null;
      this.maxHistoryLength = 50;
    }

    // Establecer estado con prioridad
    setState(newState, context = {}) {
      const visualState = BACKEND_TO_VISUAL[newState] || newState;
      
      // Verificar prioridad
      const currentPriority = STATE_PRIORITY[this.currentState] || 0;
      const newPriority = STATE_PRIORITY[visualState] || 0;
      
      // No permitir que estados de menor prioridad sobrescriban estados importantes
      if (newPriority < currentPriority && this.currentState !== VisualState.IDLE) {
        console.log(`[HologramState] Ignoring ${visualState} (priority ${newPriority}) - current: ${this.currentState} (priority ${currentPriority})`);
        return false;
      }
      
      // Actualizar contexto
      this.context = { ...this.context, ...context };
      
      // Registrar transición
      this.previousState = this.currentState;
      this.currentState = visualState;
      this.stateHistory.push({
        from: this.previousState,
        to: visualState,
        timestamp: Date.now(),
        context: this.context,
      });
      
      // Limitar historial
      if (this.stateHistory.length > this.maxHistoryLength) {
        this.stateHistory = this.stateHistory.slice(-this.maxHistoryLength);
      }
      
      // Notificar listeners
      this.notifyListeners();
      
      console.log(`[HologramState] ${this.previousState} → ${visualState}`, context);
      return true;
    }

    // Forzar estado (ignorar prioridades)
    forceState(newState, context = {}) {
      const visualState = BACKEND_TO_VISUAL[newState] || newState;
      this.previousState = this.currentState;
      this.currentState = visualState;
      this.context = { ...this.context, ...context };
      
      this.stateHistory.push({
        from: this.previousState,
        to: visualState,
        timestamp: Date.now(),
        context: this.context,
        forced: true,
      });
      
      this.notifyListeners();
      console.log(`[HologramState] FORCED ${this.previousState} → ${visualState}`, context);
    }

    // Obtener estado actual
    getState() {
      return {
        state: this.currentState,
        previousState: this.previousState,
        label: STATE_LABELS[this.currentState] || this.currentState.toUpperCase(),
        description: STATE_DESCRIPTIONS[this.currentState] || "",
        context: this.context,
        priority: STATE_PRIORITY[this.currentState] || 0,
      };
    }

    // Obtener historial de estados
    getHistory(limit = 10) {
      return this.stateHistory.slice(-limit);
    }

    // Suscribirse a cambios de estado
    subscribe(listener) {
      this.listeners.push(listener);
      return () => {
        this.listeners = this.listeners.filter(l => l !== listener);
      };
    }

    // Notificar listeners
    notifyListeners() {
      const stateInfo = this.getState();
      this.listeners.forEach(listener => {
        try {
          listener(stateInfo);
        } catch (e) {
          console.error("[HologramState] Listener error:", e);
        }
      });
    }

    // Actualizar contexto sin cambiar estado
    updateContext(context) {
      this.context = { ...this.context, ...context };
      this.notifyListeners();
    }

    // Resetear a estado inicial
    reset() {
      this.currentState = VisualState.IDLE;
      this.previousState = null;
      this.context = {
        taskName: null,
        progress: 0,
        errorMessage: null,
        connectionStatus: "connected",
      };
      this.notifyListeners();
    }

    // Manejar errores
    handleError(error, context = {}) {
      this.forceState(VisualState.ERROR, {
        ...context,
        errorMessage: error.message || String(error),
      });
      
      // Auto-recuperar después de 5 segundos si no hay error crítico
      if (!context.critical) {
        clearTimeout(this.transitionTimeout);
        this.transitionTimeout = setTimeout(() => {
          if (this.currentState === VisualState.ERROR) {
            this.setState(VisualState.IDLE, { recovered: true });
          }
        }, 5000);
      }
    }

    // Manejar reconexión
    handleReconnecting() {
      this.forceState(VisualState.RECONNECTING, {
        connectionStatus: "reconnecting",
      });
    }

    // Manejar reconexión exitosa
    handleReconnected() {
      this.setState(VisualState.IDLE, {
        connectionStatus: "connected",
        recovered: true,
      });
    }

    // Manejar interrupción
    handleInterruption() {
      this.forceState(VisualState.INTERRUPTED, {
        interrupted: true,
      });
      
      // Transición rápida a LISTENING después de 500ms
      setTimeout(() => {
        if (this.currentState === VisualState.INTERRUPTED) {
          this.setState(VisualState.LISTENING, { resumed: true });
        }
      }, 500);
    }

    // Manejar tarea de agente
    handleAgentTask(taskState, taskInfo = {}) {
      const context = {
        taskName: taskInfo.name || taskInfo.objective || "Tarea",
        progress: taskInfo.progress || 0,
        taskId: taskInfo.id,
      };
      
      switch (taskState) {
        case "planning":
          this.setState(VisualState.THINKING, context);
          break;
        case "running":
          this.setState(VisualState.EXECUTING, context);
          break;
        case "verifying":
          this.setState(VisualState.VERIFYING, context);
          break;
        case "completed":
          this.setState(VisualState.COMPLETED, context);
          // Volver a IDLE después de 2 segundos
          setTimeout(() => {
            if (this.currentState === VisualState.COMPLETED) {
              this.setState(VisualState.IDLE);
            }
          }, 2000);
          break;
        case "failed":
          this.handleError(new Error(taskInfo.error || "Tarea fallida"), context);
          break;
        case "cancelled":
          this.setState(VisualState.IDLE, { ...context, cancelled: true });
          break;
      }
    }
  }

  // Instancia global
  window.HologramStateManager = new HologramStateManager();

  // Exportar constantes para uso externo
  window.VisualState = VisualState;
  window.STATE_LABELS = STATE_LABELS;
  window.STATE_DESCRIPTIONS = STATE_DESCRIPTIONS;
})();
