/* J.A.R.V.I.S — Reactor Core v2
 * A mechanical holographic reactor containing a living blue plasma organism.
 * Visual states remain driven by HologramStateManager and the existing audio input meter.
 */
(function () {
  "use strict";
  const canvas = document.getElementById("sphere");
  if (!canvas) return;
  const ctx = canvas.getContext("2d", { alpha: true });
  if (!ctx) return;

  let W = 0, H = 0, CX = 0, CY = 0, R = 0, DPR = 1;
  let state = "idle";
  let micLevel = 0;
  let wakeFlash = 0;
  let errorPulse = 0;
  let stateContext = {};
  let frame = 0;
  const reducedMotion = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  function resize() {
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    W = rect.width;
    H = rect.height;
    DPR = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(W * DPR);
    canvas.height = Math.round(H * DPR);
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    CX = W * 0.5;
    CY = H * 0.5;
    R = Math.max(40, Math.min(W, H) * 0.5 - 8);
  }

  if (window.ResizeObserver) {
    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
  } else {
    window.addEventListener("resize", resize, { passive: true });
  }
  resize();

  const STATES = {
    idle:       { core:[30,116,255], edge:[65,166,255], glow:0.30, speed:0.62, breathe:0.018, activity:0.06 },
    standby:    { core:[30,116,255], edge:[65,166,255], glow:0.30, speed:0.62, breathe:0.018, activity:0.06 },
    listening:  { core:[43,151,255], edge:[104,205,255], glow:0.42, speed:1.15, breathe:0.025, activity:0.28 },
    verifying:  { core:[105,166,255],edge:[173,218,255], glow:0.36, speed:1.35, breathe:0.02, activity:0.18 },
    thinking:   { core:[69,102,255], edge:[132,157,255], glow:0.42, speed:1.75, breathe:0.022,activity:0.34 },
    executing:  { core:[24,137,255], edge:[95,192,255],  glow:0.40, speed:1.55, breathe:0.025,activity:0.30 },
    speaking:   { core:[55,159,255], edge:[170,224,255], glow:0.52, speed:1.35, breathe:0.035,activity:0.42 },
    interrupted:{ core:[255,174,105],edge:[255,215,160], glow:0.32, speed:2.0, breathe:0.01, activity:0.18 },
    error:      { core:[255,65,112], edge:[255,130,157], glow:0.34, speed:0.8,  breathe:0.01, activity:0.08 },
    reconnecting:{core:[42,125,255],edge:[112,187,255], glow:0.34, speed:1.45, breathe:0.02, activity:0.24 },
    completed:  { core:[61,190,220],edge:[130,244,238], glow:0.42, speed:0.9,  breathe:0.03, activity:0.25 },
    disabled:   { core:[67,91,126], edge:[95,124,160],  glow:0.12, speed:0.25, breathe:0.005,activity:0.0 }
  };

  let current = { core:[30,116,255], edge:[65,166,255], glow:0.30 };
  const rgba = (c, a) => "rgba(" + (c[0]|0) + "," + (c[1]|0) + "," + (c[2]|0) + "," + a + ")";

  function blend(target) {
    const k = reducedMotion ? 1 : 0.055;
    ["core","edge"].forEach(function (key) {
      for (let i = 0; i < 3; i++) current[key][i] += (target[key][i] - current[key][i]) * k;
    });
    current.glow += (target.glow - current.glow) * k;
  }

  function roundedPath(points) {
    ctx.beginPath();
    for (let i = 0; i < points.length; i++) {
      const p = points[i], n = points[(i + 1) % points.length];
      const mx = (p.x + n.x) * 0.5;
      const my = (p.y + n.y) * 0.5;
      if (i === 0) ctx.moveTo(mx, my);
      ctx.quadraticCurveTo(p.x, p.y, mx, my);
    }
    ctx.closePath();
  }

  function blobPoints(radius, t, motion, phase) {
    const points = [];
    const count = 116;
    for (let i = 0; i < count; i++) {
      const a = (i / count) * Math.PI * 2;
      const swell =
        Math.sin(a * 3 + t * 0.72 + phase) * 0.052 +
        Math.sin(a * 5 - t * 0.53 + 1.1 + phase) * 0.031 +
        Math.sin(a * 2 + t * 0.36) * 0.022 +
        Math.sin(a * 7 + t * 0.25 - phase) * 0.010;
      const living = Math.sin(a * 4 - t * 1.9 + phase) * motion * 0.032;
      const breathing = 1 + Math.sin(t * 0.92 + phase) * 0.012;
      const rr = radius * (1 + swell + living) * breathing;
      points.push({ x: CX + Math.cos(a) * rr, y: CY + Math.sin(a) * rr });
    }
    return points;
  }

  function traceRing(radius, start, end, color, width, dash, rotation, squash) {
    ctx.save();
    ctx.translate(CX, CY);
    ctx.rotate(rotation || 0);
    ctx.scale(1, squash == null ? 1 : squash);
    ctx.beginPath();
    ctx.arc(0, 0, radius, start, end);
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.lineCap = "round";
    if (dash) ctx.setLineDash(dash);
    ctx.stroke();
    ctx.restore();
  }

  function drawReactor(t, config, activity) {
    const ring = current.edge;
    const outer = R * 0.94;

    // Outer containment halo.
    const halo = ctx.createRadialGradient(CX, CY, R * 0.25, CX, CY, R * 1.03);
    halo.addColorStop(0, rgba(current.core, current.glow * 0.46));
    halo.addColorStop(0.62, rgba(current.edge, current.glow * 0.20));
    halo.addColorStop(1, "rgba(0,12,36,0)");
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(CX, CY, R * 1.03, 0, Math.PI * 2);
    ctx.fill();

    // Reactor housing: dark metal tracks and fine luminous rails.
    [0.96,0.91,0.78,0.70].forEach(function (factor, i) {
      ctx.beginPath();
      ctx.arc(CX, CY, R * factor, 0, Math.PI * 2);
      ctx.strokeStyle = i % 2 ? "rgba(89,161,255,.19)" : "rgba(90,174,255,.34)";
      ctx.lineWidth = i === 1 ? 2 : 1;
      ctx.stroke();
    });

    // Fine radial instrument marks.
    for (let i = 0; i < 120; i++) {
      const a = (i / 120) * Math.PI * 2 - Math.PI / 2;
      const major = i % 10 === 0;
      const medium = i % 5 === 0;
      const inner = R * (major ? 0.84 : medium ? 0.865 : 0.885);
      const outerMark = R * (major ? 0.945 : medium ? 0.92 : 0.905);
      ctx.beginPath();
      ctx.moveTo(CX + Math.cos(a) * inner, CY + Math.sin(a) * inner);
      ctx.lineTo(CX + Math.cos(a) * outerMark, CY + Math.sin(a) * outerMark);
      ctx.strokeStyle = rgba(ring, major ? 0.72 : medium ? 0.38 : 0.17);
      ctx.lineWidth = major ? 1.7 : 0.8;
      ctx.stroke();
    }

    // Segmented rotating containment rings.
    const rotation = reducedMotion ? 0 : t * 0.11 * config.speed;
    for (let i = 0; i < 3; i++) {
      const radius = R * (0.82 - i * 0.055);
      const offset = rotation * (i % 2 ? -1.25 : 1) + i * 1.7;
      const count = 4 + i;
      for (let k = 0; k < count; k++) {
        const start = offset + k * Math.PI * 2 / count + 0.10;
        const end = start + Math.PI * (0.22 + (i * 0.025));
        traceRing(radius, start, end, rgba(ring, 0.40 + activity * 0.22), i === 1 ? 2.1 : 1.35, null, 0, 0.88);
      }
    }

    // Reactor locking nodes / bolts.
    for (let i = 0; i < 8; i++) {
      const a = i * Math.PI / 4 + rotation * 0.25;
      const x = CX + Math.cos(a) * R * 0.91;
      const y = CY + Math.sin(a) * R * 0.91;
      const g = ctx.createRadialGradient(x - 2, y - 2, 0, x, y, 6);
      g.addColorStop(0, "rgba(224,244,255,.95)");
      g.addColorStop(0.28, rgba(ring, .75));
      g.addColorStop(1, "rgba(23,76,150,.04)");
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(x, y, 6, 0, Math.PI * 2);
      ctx.fill();
    }

    // Moving scan arc around the containment chamber.
    const scan = reducedMotion ? 0 : t * 0.38 * config.speed;
    traceRing(R * 0.745, scan, scan + 0.74, rgba(current.edge, 0.78), 2.4, null, 0, 0.94);
    traceRing(R * 0.745, scan + Math.PI, scan + Math.PI + 0.34, "rgba(210,239,255,.52)", 1.3, null, 0, 0.94);

    // Tiny status lights around the inner ring.
    for (let i = 0; i < 24; i++) {
      const a = (i / 24) * Math.PI * 2 - t * 0.06 * config.speed;
      const x = CX + Math.cos(a) * R * 0.745;
      const y = CY + Math.sin(a) * R * 0.745;
      const on = (i % 6 === Math.floor((t * 1.3) % 6));
      ctx.fillStyle = on ? rgba(current.edge, .95) : rgba(ring, .20);
      ctx.beginPath();
      ctx.arc(x, y, on ? 2.1 : 1, 0, Math.PI * 2);
      ctx.fill();
    }

    // Small angular brackets make the chamber read as a physical reactor.
    for (let i = 0; i < 4; i++) {
      const a = Math.PI / 4 + i * Math.PI / 2;
      const r1 = R * 0.65, r2 = R * 0.71;
      const x1 = CX + Math.cos(a) * r1, y1 = CY + Math.sin(a) * r1;
      const x2 = CX + Math.cos(a) * r2, y2 = CY + Math.sin(a) * r2;
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.strokeStyle = rgba(ring, 0.38);
      ctx.lineWidth = 2;
      ctx.stroke();
    }

    // No labels inside the canvas: preserve a clean, cinematic centerpiece.
    void outer;
  }

  function drawOrganism(t, config, activity) {
    const base = R * 0.535;
    const idleBreath = 1 + Math.sin(t * 1.05) * config.breathe;
    const micResponse = state === "listening" ? micLevel * 0.07 : 0;
    const speakingPulse = state === "speaking" ? (0.018 + 0.018 * Math.sin(t * 5.2)) : 0;
    const thinkingPulse = state === "thinking" ? (0.012 * Math.sin(t * 2.8)) : 0;
    const fluidR = base * idleBreath * (1 + micResponse + speakingPulse + thinkingPulse);
    const motion = reducedMotion ? 0.15 : 0.6 + config.speed * 0.28;
    const points = blobPoints(fluidR, t, motion, 0.4);

    // Soft luminous volume under the organic membrane.
    const outerGlow = ctx.createRadialGradient(CX, CY, fluidR * 0.24, CX, CY, fluidR * 1.48);
    outerGlow.addColorStop(0, rgba(current.core, 0.22 + activity * 0.10));
    outerGlow.addColorStop(0.7, rgba(current.core, 0.10));
    outerGlow.addColorStop(1, "rgba(0,25,80,0)");
    ctx.fillStyle = outerGlow;
    ctx.beginPath();
    ctx.arc(CX, CY, fluidR * 1.48, 0, Math.PI * 2);
    ctx.fill();

    ctx.save();
    roundedPath(points);
    ctx.shadowColor = rgba(current.core, 0.82);
    ctx.shadowBlur = 38 + activity * 22;
    const membrane = ctx.createRadialGradient(
      CX - fluidR * 0.31, CY - fluidR * 0.39, fluidR * 0.025,
      CX + fluidR * 0.04, CY + fluidR * 0.10, fluidR * 1.17
    );
    membrane.addColorStop(0, "rgba(220,246,255,.98)");
    membrane.addColorStop(0.09, "rgba(132,207,255,.99)");
    membrane.addColorStop(0.24, "rgba(50,151,255,.99)");
    membrane.addColorStop(0.52, "rgba(12,91,218,.98)");
    membrane.addColorStop(0.78, "rgba(4,42,124,.99)");
    membrane.addColorStop(1, "rgba(1,13,49,.98)");
    ctx.fillStyle = membrane;
    ctx.fill();
    ctx.shadowBlur = 0;
    ctx.clip();

    // Deep blue core shading gives the fluid mass volume.
    const depth = ctx.createRadialGradient(CX + fluidR * .28, CY + fluidR * .30, fluidR * .08, CX, CY, fluidR * 1.04);
    depth.addColorStop(0, "rgba(0,12,55,.06)");
    depth.addColorStop(.52, "rgba(0,20,77,.18)");
    depth.addColorStop(1, "rgba(0,4,30,.72)");
    ctx.fillStyle = depth;
    ctx.fillRect(CX - fluidR * 1.2, CY - fluidR * 1.2, fluidR * 2.4, fluidR * 2.4);

    // Internal living currents: luminous curved streams flowing through the plasma.
    for (let k = 0; k < 8; k++) {
      const phase = t * (0.34 + k * 0.045) * (reducedMotion ? 0.2 : config.speed) + k * 1.31;
      const orbit = fluidR * (0.18 + (k % 4) * 0.085);
      const yScale = 0.48 + (k % 3) * 0.10;
      ctx.beginPath();
      for (let j = 0; j <= 76; j++) {
        const a = j / 76 * Math.PI * 2;
        const rr = orbit + Math.sin(a * (2 + (k % 3)) + phase) * fluidR * .065;
        const x = CX + Math.cos(a + phase * .16) * rr;
        const y = CY + Math.sin(a + phase * .16) * rr * yScale;
        if (j === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.strokeStyle = k % 2 ? "rgba(160,222,255,.20)" : "rgba(48,157,255,.25)";
      ctx.lineWidth = 1.0 + activity * 1.2;
      ctx.stroke();
    }

    // Flowing energy ribbons crossing the interior.
    for (let k = 0; k < 4; k++) {
      const y = CY - fluidR * .48 + k * fluidR * .29;
      const drift = Math.sin(t * .48 + k * 1.7) * fluidR * .11;
      ctx.beginPath();
      ctx.moveTo(CX - fluidR * .9, y + drift);
      ctx.bezierCurveTo(
        CX - fluidR * .42, y - fluidR * .30,
        CX + fluidR * .30, y + fluidR * .28,
        CX + fluidR * .92, y - drift * .6
      );
      ctx.strokeStyle = "rgba(145,211,255," + (0.08 + activity * .055) + ")";
      ctx.lineWidth = fluidR * .018;
      ctx.stroke();
    }

    // Suspended luminous vacuoles / micro-bubbles.
    for (let k = 0; k < 9; k++) {
      const phase = t * (0.18 + k * .018) * (reducedMotion ? 0.2 : config.speed) + k * 2.399;
      const orbit = fluidR * (0.18 + (k % 4) * .105);
      const x = CX + Math.cos(phase) * orbit;
      const y = CY + Math.sin(phase * 1.22) * orbit * .58;
      const radius = fluidR * (0.026 + (k % 3) * .009);
      const bubble = ctx.createRadialGradient(x - radius * .34, y - radius * .42, radius * .02, x, y, radius);
      bubble.addColorStop(0, "rgba(238,250,255,.98)");
      bubble.addColorStop(.24, "rgba(143,216,255,.82)");
      bubble.addColorStop(.62, "rgba(50,142,255,.30)");
      bubble.addColorStop(1, "rgba(20,93,230,0)");
      ctx.fillStyle = bubble;
      ctx.beginPath();
      ctx.arc(x, y, radius, 0, Math.PI * 2);
      ctx.fill();
    }

    // Bright specular reflections: a wet, glassy membrane.
    const reflection = ctx.createRadialGradient(CX - fluidR * .34, CY - fluidR * .48, 0, CX - fluidR * .24, CY - fluidR * .36, fluidR * .62);
    reflection.addColorStop(0, "rgba(236,250,255,.42)");
    reflection.addColorStop(.22, "rgba(154,219,255,.16)");
    reflection.addColorStop(1, "rgba(90,173,255,0)");
    ctx.fillStyle = reflection;
    ctx.fillRect(CX - fluidR, CY - fluidR, fluidR * 2, fluidR * 2);
    ctx.restore();

    // Outer membrane edge and refracted light rim.
    ctx.save();
    roundedPath(points);
    ctx.strokeStyle = rgba(current.edge, .86);
    ctx.lineWidth = 2.1;
    ctx.shadowColor = rgba(current.edge, .76);
    ctx.shadowBlur = 18;
    ctx.stroke();
    ctx.shadowBlur = 0;
    const highlight = blobPoints(fluidR * 1.025, t * .9, motion * .65, 1.2);
    ctx.beginPath();
    for (let i = 0; i < highlight.length; i++) {
      const p = highlight[i];
      if (i === 0) ctx.moveTo(p.x, p.y);
      else ctx.lineTo(p.x, p.y);
    }
    ctx.strokeStyle = "rgba(207,241,255,.26)";
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.restore();

    // A few droplets orbit just outside the membrane, like fluid under tension.
    for (let k = 0; k < 5; k++) {
      const a = t * (.12 + k * .017) * (reducedMotion ? .15 : config.speed) + k * Math.PI * .4;
      const orbit = fluidR * (1.10 + .035 * Math.sin(t + k));
      const x = CX + Math.cos(a) * orbit;
      const y = CY + Math.sin(a) * orbit * .72;
      const r = fluidR * (.018 + (k % 2) * .008);
      const g = ctx.createRadialGradient(x - r * .3, y - r * .4, 0, x, y, r);
      g.addColorStop(0, "rgba(228,247,255,.95)");
      g.addColorStop(.38, rgba(current.edge, .75));
      g.addColorStop(1, rgba(current.core, 0));
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(x, y, r, 0, Math.PI * 2);
      ctx.fill();
    }

    // Speaking creates a slow field pulse; listening expands from measured mic level.
    const ripple = state === "listening" ? micLevel : state === "speaking" ? (0.5 + .5 * Math.sin(t * 5.2)) : 0;
    if (ripple > .04) {
      for (let i = 0; i < 3; i++) {
        const phase = (t * (state === "listening" ? .42 : .30) + i / 3) % 1;
        const radius = fluidR * (1.08 + phase * .27);
        ctx.beginPath();
        ctx.arc(CX, CY, radius, 0, Math.PI * 2);
        ctx.strokeStyle = rgba(current.edge, (1 - phase) * ripple * .34);
        ctx.lineWidth = 1.3 + ripple;
        ctx.stroke();
      }
    }
  }

  function draw(now) {
    const t = reducedMotion ? now / 1000 * .12 : now / 1000;
    const config = STATES[state] || STATES.idle;
    blend(config);
    wakeFlash = Math.max(0, wakeFlash - (reducedMotion ? .05 : .014));
    errorPulse = state === "error" ? errorPulse + .045 : 0;
    const activity = state === "listening" ? micLevel : config.activity;

    ctx.clearRect(0, 0, W, H);
    if (!W || !H) {
      if (!reducedMotion) frame = requestAnimationFrame(draw);
      return;
    }

    // Ambient reactor aura and faint deep-space particles.
    const ambient = ctx.createRadialGradient(CX, CY, R * .10, CX, CY, R * 1.1);
    ambient.addColorStop(0, rgba(current.core, .10 + current.glow * .12));
    ambient.addColorStop(.58, rgba(current.core, .035));
    ambient.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = ambient;
    ctx.beginPath(); ctx.arc(CX, CY, R * 1.1, 0, Math.PI * 2); ctx.fill();

    // Sparse particles around the housing.
    for (let i = 0; i < 42; i++) {
      const a = i * 2.399963 + t * (.018 + (i % 4) * .004);
      const radius = R * (.66 + (i % 9) * .038);
      const x = CX + Math.cos(a) * radius;
      const y = CY + Math.sin(a) * radius;
      const pulse = .35 + .65 * (Math.sin(t * .7 + i * 1.8) * .5 + .5);
      ctx.fillStyle = rgba(current.edge, .12 + pulse * .34);
      ctx.beginPath();
      ctx.arc(x, y, i % 7 === 0 ? 1.8 : .9, 0, Math.PI * 2);
      ctx.fill();
    }

    drawReactor(t, config, activity);
    drawOrganism(t, config, activity);

    // Wake activation flash.
    if (wakeFlash > 0) {
      ctx.beginPath();
      ctx.arc(CX, CY, R * (.58 + (1 - wakeFlash) * .28), 0, Math.PI * 2);
      ctx.strokeStyle = "rgba(225,246,255," + (wakeFlash * .7) + ")";
      ctx.lineWidth = 2 + wakeFlash * 2;
      ctx.shadowColor = "#62bfff";
      ctx.shadowBlur = 18;
      ctx.stroke();
      ctx.shadowBlur = 0;
    }

    // Error uses a visible warning arc without obscuring the organism.
    if (state === "error") {
      const alpha = .32 + .28 * Math.sin(errorPulse * 7);
      traceRing(R * .975, errorPulse * .04, errorPulse * .04 + Math.PI * 1.4, "rgba(255,95,131," + alpha + ")", 2.4, [5,8], 0, .92);
    }

    if (!reducedMotion) frame = requestAnimationFrame(draw);
  }

  if (window.HologramStateManager) {
    window.HologramStateManager.subscribe(function (info) {
      if (!info) return;
      state = info.state || "idle";
      stateContext = info.context || {};
      if (reducedMotion) draw(0);
    });
  }

  window.JarvisSphere = {
    setState: function (next) {
      if (window.HologramStateManager) window.HologramStateManager.setState(next);
      else {
        state = next;
        if (reducedMotion) draw(0);
      }
    },
    setMicLevel: function (value) {
      micLevel = Math.max(0, Math.min(1, Number(value) || 0));
      if (reducedMotion) draw(0);
    },
    flash: function () {
      wakeFlash = 1;
      if (reducedMotion) draw(0);
    },
    setContext: function (context) {
      stateContext = Object.assign({}, stateContext, context || {});
      if (reducedMotion) draw(0);
    }
  };

  if (reducedMotion) draw(0);
  else frame = requestAnimationFrame(draw);
})();
