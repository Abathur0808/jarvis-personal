/* Núcleo holográfico J.A.R.V.I.S — Canvas 2D.
 * Estados visuales inequívocos: idle | listening | verifying | thinking |
 * executing | speaking | interrupted | error | reconnecting | completed
 * Cada estado tiene identidad visual propia: movimiento, energía, anillos, intensidad.
 */
(function () {
  const canvas = document.getElementById("sphere");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const DPR = Math.min(window.devicePixelRatio || 1, 2);

  let W = 0, H = 0, CX = 0, CY = 0, R = 0;
  function resize() {
    const rect = canvas.getBoundingClientRect();
    W = rect.width; H = rect.height;
    canvas.width = W * DPR; canvas.height = H * DPR;
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    CX = W / 2; CY = H / 2; R = Math.min(W, H) / 2 - 40;
  }
  window.addEventListener("resize", resize);
  resize();

  // ---- Partículas ----
  function makeParticles(n, rMin, rMax, speedMul) {
    const arr = [];
    for (let i = 0; i < n; i++) {
      arr.push({
        angle: Math.random() * Math.PI * 2,
        radius: rMin + Math.random() * (rMax - rMin),
        speed: (Math.random() - 0.5) * 0.016 * speedMul,
        size: 0.7 + Math.random() * 1.7,
        tilt: (Math.random() - 0.5) * 1.15,
        phase: Math.random() * Math.PI * 2,
        trail: Math.random() < 0.35,
      });
    }
    return arr;
  }
  const far = makeParticles(80, 0.60, 1.0, 0.65);
  const near = makeParticles(45, 0.40, 0.70, 1.35);

  // ---- Configuración de estados visuales ----
  const STATE_CONFIG = {
    idle: {
      colors: { core: [0, 229, 255], ring: [0, 229, 255], glow: 0.15 },
      speed: 0.65,
      breathe: 0.025,
      coreScale: 1.0,
      ringSpeed: 0.32,
      particleSpeed: 0.65,
      waveIntensity: 0,
      specialEffect: "breathe",
    },
    listening: {
      colors: { core: [61, 255, 176], ring: [61, 255, 176], glow: 0.20 },
      speed: 1.4,
      breathe: 0.03,
      coreScale: 1.1,
      ringSpeed: 0.45,
      particleSpeed: 1.2,
      waveIntensity: 0.8,
      specialEffect: "converge",
    },
    verifying: {
      colors: { core: [255, 209, 102], ring: [255, 209, 102], glow: 0.22 },
      speed: 1.8,
      breathe: 0.02,
      coreScale: 1.05,
      ringSpeed: 0.6,
      particleSpeed: 1.5,
      waveIntensity: 0.3,
      specialEffect: "scan",
    },
    thinking: {
      colors: { core: [122, 92, 255], ring: [140, 110, 255], glow: 0.25 },
      speed: 2.8,
      breathe: 0.015,
      coreScale: 1.15,
      ringSpeed: 0.8,
      particleSpeed: 2.0,
      waveIntensity: 0.4,
      specialEffect: "orbit",
    },
    executing: {
      colors: { core: [61, 255, 176], ring: [120, 255, 200], glow: 0.22 },
      speed: 2.3,
      breathe: 0.02,
      coreScale: 1.12,
      ringSpeed: 0.7,
      particleSpeed: 1.8,
      waveIntensity: 0.5,
      specialEffect: "progress",
    },
    speaking: {
      colors: { core: [0, 229, 255], ring: [120, 200, 255], glow: 0.28 },
      speed: 2.0,
      breathe: 0.02,
      coreScale: 1.2,
      ringSpeed: 0.6,
      particleSpeed: 1.6,
      waveIntensity: 1.0,
      specialEffect: "pulse",
    },
    interrupted: {
      colors: { core: [255, 209, 102], ring: [255, 209, 102], glow: 0.18 },
      speed: 3.0,
      breathe: 0.01,
      coreScale: 0.9,
      ringSpeed: 1.0,
      particleSpeed: 2.5,
      waveIntensity: 0.2,
      specialEffect: "flash",
    },
    error: {
      colors: { core: [255, 61, 110], ring: [255, 61, 110], glow: 0.20 },
      speed: 1.0,
      breathe: 0.01,
      coreScale: 0.85,
      ringSpeed: 0.3,
      particleSpeed: 0.5,
      waveIntensity: 0,
      specialEffect: "distort",
    },
    reconnecting: {
      colors: { core: [0, 229, 255], ring: [120, 200, 255], glow: 0.18 },
      speed: 1.5,
      breathe: 0.02,
      coreScale: 1.08,
      ringSpeed: 0.5,
      particleSpeed: 1.0,
      waveIntensity: 0.3,
      specialEffect: "search",
    },
    completed: {
      colors: { core: [61, 255, 176], ring: [61, 255, 176], glow: 0.25 },
      speed: 1.2,
      breathe: 0.03,
      coreScale: 1.3,
      ringSpeed: 0.4,
      particleSpeed: 0.8,
      waveIntensity: 0.6,
      specialEffect: "confirm",
    },
  };

  let cur = { core: [0, 229, 255], ring: [0, 229, 255], glow: 0.13 };
  function lerpColor(target) {
    const k = 0.055;
    for (const ch of ["core", "ring"]) {
      for (let i = 0; i < 3; i++) cur[ch][i] += (target[ch][i] - cur[ch][i]) * k;
    }
    cur.glow += (target.glow - cur.glow) * k;
  }
  const css = (c, a = 1) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;

  let state = "idle";
  let micLevel = 0;
  let wakeFlash = 0;
  let errorPulse = 0;
  let stateContext = {};

  // Suscribirse al gestor de estados
  if (window.HologramStateManager) {
    window.HologramStateManager.subscribe((stateInfo) => {
      state = stateInfo.state;
      stateContext = stateInfo.context;
    });
  }

  window.JarvisSphere = {
    setState(s) {
      if (window.HologramStateManager) {
        window.HologramStateManager.setState(s);
      } else {
        state = s;
      }
    },
    setMicLevel(v) { micLevel = Math.max(0, Math.min(1, v)); },
    flash() { wakeFlash = 1; },
    setContext(ctx) { stateContext = { ...stateContext, ...ctx }; },
  };

  function draw(now) {
    const t = now / 1000;
    wakeFlash = Math.max(0, wakeFlash - 0.014);
    errorPulse = state === "error" ? errorPulse + 0.05 : 0;

    const config = STATE_CONFIG[state] || STATE_CONFIG.idle;
    lerpColor(config.colors);

    const speed = config.speed;
    const breathe = 1 + Math.sin(t * 1.2) * config.breathe;
    const coreR = R * 0.30 * breathe * config.coreScale * (1 + wakeFlash * 0.25);
    const wave = state === "listening" ? micLevel * config.waveIntensity :
      state === "speaking" ? 0.55 + 0.35 * Math.sin(t * 7) : 
      state === "thinking" ? 0.3 + 0.2 * Math.sin(t * 3) :
      state === "executing" ? 0.4 + 0.3 * Math.sin(t * 5) :
      state === "verifying" ? 0.2 + 0.1 * Math.sin(t * 4) :
      state === "completed" ? 0.5 + 0.2 * Math.sin(t * 2) : 0;

    ctx.clearRect(0, 0, W, H);

    // ===== Ticks exteriores (HUD) =====
    const tickR = R * 1.02;
    for (let i = 0; i < 72; i++) {
      const a = (i / 72) * Math.PI * 2 + t * 0.05;
      const major = i % 6 === 0;
      const len = major ? 10 : 5;
      const alpha = major ? 0.35 : 0.15;
      ctx.strokeStyle = css(cur.ring, alpha);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(CX + Math.cos(a) * tickR, CY + Math.sin(a) * tickR);
      ctx.lineTo(CX + Math.cos(a) * (tickR + len), CY + Math.sin(a) * (tickR + len));
      ctx.stroke();
    }

    // ===== Halo =====
    const halo = ctx.createRadialGradient(CX, CY, coreR * 0.3, CX, CY, R * 1.25);
    halo.addColorStop(0, css(cur.ring, cur.glow));
    halo.addColorStop(0.6, css(cur.ring, cur.glow * 0.35));
    halo.addColorStop(1, "transparent");
    ctx.fillStyle = halo;
    ctx.beginPath(); ctx.arc(CX, CY, R * 1.25, 0, Math.PI * 2); ctx.fill();

    // ===== Efectos especiales por estado =====
    switch (config.specialEffect) {
      case "converge":
        // Ondas que convergen hacia el núcleo
        for (let i = 0; i < 3; i++) {
          const wr = coreR + 20 + i * 15 + Math.sin(t * 4 + i) * 10 * micLevel;
          ctx.strokeStyle = css(cur.core, 0.3 * micLevel * (1 - i / 3));
          ctx.lineWidth = 2;
          ctx.beginPath(); ctx.arc(CX, CY, wr, 0, Math.PI * 2); ctx.stroke();
        }
        break;
      
      case "scan":
        // Barrido luminoso de identificación
        const scanAngle = t * 2;
        ctx.strokeStyle = css(cur.core, 0.4);
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.arc(CX, CY, coreR * 1.5, scanAngle, scanAngle + Math.PI * 0.3);
        ctx.stroke();
        break;
      
      case "orbit":
        // Partículas orbitando rápidamente
        for (let i = 0; i < 8; i++) {
          const angle = t * 3 + (i * Math.PI * 2) / 8;
          const radius = coreR * (1.2 + 0.3 * Math.sin(t * 2 + i));
          const x = CX + Math.cos(angle) * radius;
          const y = CY + Math.sin(angle) * radius;
          ctx.fillStyle = css(cur.core, 0.6);
          ctx.beginPath(); ctx.arc(x, y, 3, 0, Math.PI * 2); ctx.fill();
        }
        break;
      
      case "progress":
        // Anillos de progreso
        const progress = stateContext.progress || 0;
        ctx.strokeStyle = css(cur.core, 0.5);
        ctx.lineWidth = 4;
        ctx.beginPath();
        ctx.arc(CX, CY, coreR * 1.3, -Math.PI / 2, -Math.PI / 2 + (progress / 100) * Math.PI * 2);
        ctx.stroke();
        break;
      
      case "pulse":
        // Pulsos expansivos
        for (let i = 0; i < 4; i++) {
          const pulsePhase = (t * 2 + i * 0.5) % 1;
          const pulseR = coreR + pulsePhase * 40;
          ctx.strokeStyle = css(cur.core, 0.3 * (1 - pulsePhase));
          ctx.lineWidth = 2;
          ctx.beginPath(); ctx.arc(CX, CY, pulseR, 0, Math.PI * 2); ctx.stroke();
        }
        break;
      
      case "flash":
        // Destello de interrupción
        if (wakeFlash > 0.5) {
          ctx.strokeStyle = "#ffffff";
          ctx.globalAlpha = wakeFlash * 0.8;
          ctx.lineWidth = 3;
          ctx.beginPath(); ctx.arc(CX, CY, coreR + (1 - wakeFlash) * 50, 0, Math.PI * 2); ctx.stroke();
          ctx.globalAlpha = 1;
        }
        break;
      
      case "distort":
        // Distorsión holográfica
        ctx.save();
        ctx.translate(CX, CY);
        ctx.scale(1 + Math.sin(t * 10) * 0.05, 1 - Math.sin(t * 10) * 0.05);
        ctx.translate(-CX, -CY);
        break;
      
      case "search":
        // Anillos de búsqueda
        for (let i = 0; i < 2; i++) {
          const searchAngle = t * 1.5 + i * Math.PI;
          ctx.strokeStyle = css(cur.core, 0.3);
          ctx.lineWidth = 2;
          ctx.setLineDash([5, 10]);
          ctx.beginPath();
          ctx.arc(CX, CY, coreR * (1.1 + i * 0.2), searchAngle, searchAngle + Math.PI * 0.5);
          ctx.stroke();
          ctx.setLineDash([]);
        }
        break;
      
      case "confirm":
        // Pulso de confirmación
        const confirmPulse = Math.sin(t * 4) * 0.5 + 0.5;
        ctx.strokeStyle = css(cur.core, 0.4 * confirmPulse);
        ctx.lineWidth = 3;
        ctx.beginPath(); ctx.arc(CX, CY, coreR * 1.4, 0, Math.PI * 2); ctx.stroke();
        break;
    }

    // ===== Anillos orbitales =====
    for (let ring = 0; ring < 3; ring++) {
      const tilt = 0.30 + ring * 0.32;
      const rx = R * (0.82 + ring * 0.10);
      const rotSpeed = speed * config.ringSpeed * (ring % 2 ? -1 : 1);
      const rot = t * rotSpeed + ring * 2.1;

      ctx.save();
      ctx.translate(CX, CY);
      ctx.rotate(rot * 0.10);
      ctx.scale(1, Math.cos(tilt));

      ctx.strokeStyle = css(cur.ring, 0.28 + ring * 0.12 + wave * 0.18);
      ctx.lineWidth = ring === 1 ? 1.3 : 1;
      ctx.setLineDash(ring === 1 ? [10, 16] : ring === 2 ? [2, 7] : []);
      ctx.beginPath(); ctx.arc(0, 0, rx, 0, Math.PI * 2); ctx.stroke();
      ctx.setLineDash([]);

      // Arco brillante
      const arcLen = Math.PI * (0.22 + 0.1 * Math.sin(t + ring));
      const arcStart = t * rotSpeed * 2 + ring;
      ctx.strokeStyle = css(cur.core, 0.5 + wave * 0.2);
      ctx.lineWidth = 2;
      ctx.lineCap = "round";
      ctx.beginPath(); ctx.arc(0, 0, rx, arcStart, arcStart + arcLen); ctx.stroke();
      ctx.lineCap = "butt";

      // Nodo
      const na = t * rotSpeed * 1.6;
      const nx = Math.cos(na) * rx, ny = Math.sin(na) * rx;
      const ng = ctx.createRadialGradient(nx, ny, 0, nx, ny, 7);
      ng.addColorStop(0, "#ffffff");
      ng.addColorStop(0.4, css(cur.core, 0.9));
      ng.addColorStop(1, "transparent");
      ctx.fillStyle = ng;
      ctx.beginPath(); ctx.arc(nx, ny, 7, 0, Math.PI * 2); ctx.fill();

      ctx.restore();
    }

    // ===== Ondas de audio =====
    if (wave > 0.03) {
      for (let i = 0; i < 5; i++) {
        const wr = coreR + 12 + i * 20 + Math.sin(t * 6 + i * 1.5) * 8 * wave;
        ctx.strokeStyle = css(cur.core, 0.25 * wave * (1 - i / 5));
        ctx.lineWidth = 2;
        ctx.beginPath(); ctx.arc(CX, CY, wr, 0, Math.PI * 2); ctx.stroke();
      }
    }

    // ===== Partículas =====
    function drawParticles(arr, alphaBase, sizeMul) {
      for (const p of arr) {
        p.angle += p.speed * speed * config.particleSpeed;
        const wob = Math.sin(t * 2 + p.phase) * 0.05;
        const rr = R * p.radius * (1 + wob) * (1 + wave * 0.06 * Math.sin(p.phase + t * 4));
        const x = CX + Math.cos(p.angle) * rr;
        const y = CY + Math.sin(p.angle) * rr * Math.cos(p.tilt) + Math.sin(p.angle * 2 + t) * 7;
        const depth = 0.35 + 0.65 * Math.abs(Math.sin(p.angle));
        ctx.fillStyle = css(cur.core, alphaBase * depth);
        ctx.beginPath(); ctx.arc(x, y, p.size * sizeMul * depth, 0, Math.PI * 2); ctx.fill();
        if (p.trail) {
          ctx.strokeStyle = css(cur.core, alphaBase * 0.22 * depth);
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(x, y);
          ctx.lineTo(x - Math.cos(p.angle) * 9, y - Math.sin(p.angle) * 9);
          ctx.stroke();
        }
      }
    }
    drawParticles(far, 0.32, 0.8);
    drawParticles(near, 0.55, 1.1);

    // ===== Núcleo =====
    ctx.strokeStyle = css(cur.core, 0.3 + wave * 0.3);
    ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.arc(CX, CY, coreR * 0.85, t * 0.8, t * 0.8 + Math.PI * 1.5); ctx.stroke();

    const coreGrad = ctx.createRadialGradient(CX, CY, 0, CX, CY, coreR * 1.8);
    coreGrad.addColorStop(0, "#ffffff");
    coreGrad.addColorStop(0.16, css(cur.core, 0.95));
    coreGrad.addColorStop(0.42, css(cur.core, 0.32));
    coreGrad.addColorStop(1, "transparent");
    ctx.fillStyle = coreGrad;
    ctx.beginPath(); ctx.arc(CX, CY, coreR * 1.8, 0, Math.PI * 2); ctx.fill();

    // Destello wake
    if (wakeFlash > 0) {
      ctx.strokeStyle = "#ffffff";
      ctx.globalAlpha = wakeFlash * 0.85;
      ctx.lineWidth = 2.5;
      ctx.beginPath(); ctx.arc(CX, CY, coreR + (1 - wakeFlash) * 70, 0, Math.PI * 2); ctx.stroke();
      ctx.globalAlpha = wakeFlash * 0.3;
      ctx.beginPath(); ctx.arc(CX, CY, coreR + (1 - wakeFlash) * 115, 0, Math.PI * 2); ctx.stroke();
      ctx.globalAlpha = 1;
    }

    // Error
    if (state === "error") {
      const a = 0.35 + 0.3 * Math.sin(errorPulse * 8);
      ctx.strokeStyle = css(cur.ring, a);
      ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(CX, CY, R * 0.97, 0, Math.PI * 2); ctx.stroke();
      ctx.fillStyle = css(cur.ring, a);
      ctx.font = `bold ${R * 0.16}px monospace`;
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText("!", CX, CY - coreR * 2.0);
    }

    // Restaurar contexto si se usó distorsión
    if (config.specialEffect === "distort") {
      ctx.restore();
    }

    requestAnimationFrame(draw);
  }
  requestAnimationFrame(draw);
})();
