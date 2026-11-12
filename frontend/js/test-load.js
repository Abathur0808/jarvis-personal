/* Test simple para verificar que el holograma se carga */
console.log("JARVIS: Iniciando carga...");

// Verificar que los elementos existen
const canvas = document.getElementById("sphere");
const stateContext = document.getElementById("state-context");

if (!canvas) {
  console.error("JARVIS: No se encontró el canvas #sphere");
} else {
  console.log("JARVIS: Canvas encontrado");
}

if (!stateContext) {
  console.error("JARVIS: No se encontró #state-context");
} else {
  console.log("JARVIS: State context encontrado");
}

// Verificar que los scripts se cargaron
if (window.HologramStateManager) {
  console.log("JARVIS: HologramStateManager cargado");
} else {
  console.error("JARVIS: HologramStateManager NO cargado");
}

if (window.JarvisSphere) {
  console.log("JARVIS: JarvisSphere cargado");
} else {
  console.error("JARVIS: JarvisSphere NO cargado");
}

// Probar cambio de estado
setTimeout(() => {
  console.log("JARVIS: Probando cambio de estado...");
  if (window.HologramStateManager) {
    window.HologramStateManager.setState("listening", { micLevel: 0.5 });
    console.log("JARVIS: Estado cambiado a listening");
  }
}, 2000);
