/* J.A.R.V.I.S — lógica principal. API FastAPI local + SSE /voice/stream. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const API = "";

  const state = { voice: null, health: null, users: [], memUser: "default" };

  // ---------- Utilidades ----------
  async function api(path, opts = {}) {
    const res = await fetch(API + path, {
      headers: { "Content-Type": "application/json" },
      ...opts,
    });
    if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
    return res.json();
  }
  const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body || {}) });
  const fmtTime = (ts) => ts ? new Date(ts * 1000).toLocaleTimeString() : "—";
  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  // Botón de copiar para recuadros de texto
  function attachCopy(el, getText) {
    el.querySelectorAll(".copy-btn").forEach((b) => b.remove());
    const btn = document.createElement("button");
    btn.className = "copy-btn";
    btn.textContent = "⧉";
    btn.title = "Copiar";
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      try {
        await navigator.clipboard.writeText(getText());
        btn.textContent = "✓";
        setTimeout(() => { btn.textContent = "⧉"; }, 1200);
      } catch { btn.textContent = "✗"; setTimeout(() => { btn.textContent = "⧉"; }, 1200); }
    });
    el.appendChild(btn);
    return btn;
  }

  // ---------- Reloj ----------
  setInterval(() => {
    const el = $("holo-clock");
    if (el) el.textContent = new Date().toLocaleTimeString();
  }, 1000);

  // ---------- Navegación ----------
  document.querySelectorAll(".holo-nav-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".holo-nav-item").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".holo-view").forEach((v) => v.classList.remove("active"));
      btn.classList.add("active");
      $("view-" + btn.dataset.view)?.classList.add("active");
      if (btn.dataset.view === "memory") loadMemories();
      if (btn.dataset.view === "devices") loadDevices();
      if (btn.dataset.view === "config") loadConfig();
      if (btn.dataset.view === "control") loadControls();
      if (btn.dataset.view === "brain") loadBrain();
      if (btn.dataset.view === "tools") loadTools();
      if (btn.dataset.view === "agent") loadAgentTasks();
      if (btn.dataset.view === "onboarding") checkOnboardingStatus();
    });
  });

  // ---------- Salud ----------
  async function pollHealth() {
    try {
      state.health = await api("/health");
      const providerBadge = document.querySelector(".holo-nav-status .holo-status-dot");
      if (providerBadge) providerBadge.style.background = "var(--state-completed)";
      $("ollama-state").textContent = state.health.provider === "ollama" ? "conectado" : state.health.provider;
    } catch {
      const providerBadge = document.querySelector(".holo-nav-status .holo-status-dot");
      if (providerBadge) providerBadge.style.background = "var(--state-error)";
      $("ollama-state").textContent = "sin conexión";
    }
  }
  setInterval(pollHealth, 5000);
  pollHealth();

  // ---------- SSE ----------
  function connectStream() {
    const es = new EventSource(API + "/voice/stream");
    es.onmessage = (ev) => { try { updateVoice(JSON.parse(ev.data)); } catch { /* ignore */ } };
    es.onerror = () => { 
      const statusDot = document.querySelector(".holo-nav-status .holo-status-dot");
      if (statusDot) statusDot.style.background = "var(--state-error)";
    };
    es.onopen = () => { 
      const statusDot = document.querySelector(".holo-nav-status .holo-status-dot");
      if (statusDot) statusDot.style.background = "var(--state-completed)";
    };
  }
  connectStream();

  const STATE_LABEL = {
    disabled: "DESACTIVADO", standby: "EN ESPERA", listening: "ESCUCHANDO",
    processing: "TRANSCRIBIENDO", thinking: "PENSANDO", searching: "BUSCANDO",
    executing: "EJECUTANDO", speaking: "HABLANDO", error: "ERROR",
    idle: "EN ESPERA", verifying: "VERIFICANDO VOZ", interrupted: "INTERRUMPIDO",
    reconnecting: "RECONECTANDO", completed: "COMPLETADO",
  };

  function setAct(id, on) {
    const el = $(id);
    if (el) el.classList.toggle("on", !!on);
  }

  let _prevVoiceState = null;
  function updateVoice(v) {
    state.voice = v;
    // Cuando un ciclo de voz termina (speaking/processing → listening),
    // refrescar el CHAT: la respuesta hablada se persiste en el historial
    // pero la UI no la mostraba ("JARVIS no responde en el chat").
    const sNow = v && v.state;
    const previousVoiceState = _prevVoiceState;
    if (previousVoiceState && ["speaking", "processing", "thinking"].includes(previousVoiceState)
        && sNow === "listening") {
      restoreChatHistory();
    }

    // Conservar el estado anterior antes de actualizarlo. El orden previo
    // anulaba la condición y el onboarding agotaba el timeout aunque hablaras.
    if (onboardingState.status === "in_progress" && onboardingState.isRunning
        && sNow === "listening" && previousVoiceState !== "listening") {
      notifyUserResponse();
    }
    _prevVoiceState = sNow;
    if (!v || v.available === false) {
      window.JarvisSphere.setState("disabled");
      $("core-state").textContent = "VOZ NO DISPONIBLE";
      updateStateContext("disabled", "Sistema de voz no disponible");
      return;
    }
    const s = v.state || "disabled";
    
    // Usar el modelo de estados centralizado si está disponible
    if (window.HologramStateManager) {
      window.HologramStateManager.setState(s, {
        micLevel: v.mic_level || 0,
        wakeWord: v.wake_word,
        sttModel: v.stt?.model,
        ttsVoice: v.tts?.voice,
      });
    } else {
      window.JarvisSphere.setState(s);
    }
    
    window.JarvisSphere.setMicLevel(v.mic_level || 0);

    $("core-state").textContent = STATE_LABEL[s] || s.toUpperCase();

    // Actualizar contexto de estado
    updateStateContext(s, getStateDescription(s, v));

    // Glow ambiental según estado
    const glow = $("holo-glow");
    const glowColors = {
      listening: "rgba(61,255,176,0.10)", thinking: "rgba(122,92,255,0.10)",
      speaking: "rgba(0,229,255,0.12)", error: "rgba(255,61,110,0.10)",
      verifying: "rgba(255,209,102,0.10)", executing: "rgba(61,255,176,0.10)",
      interrupted: "rgba(255,209,102,0.08)", reconnecting: "rgba(0,229,255,0.08)",
      completed: "rgba(61,255,176,0.12)",
    };
    if (glow) glow.style.background = `radial-gradient(circle at 50% 46%, ${glowColors[s] || "rgba(0,229,255,0.07)"}, transparent 42%)`;

    // Panel izquierdo
    $("mic-state").textContent = s === "disabled" ? "inactivo" : "activo";
    $("mic-meter").style.width = Math.round((v.mic_level || 0) * 100) + "%";
    const audBar = $("mic-level-bar");
    if (audBar) audBar.style.width = Math.round((v.mic_level || 0) * 100) + "%";
    $("stt-state").textContent = v.stt?.ready ? `listo (${v.stt.model})` : "cargando…";
    $("wake-state").textContent = v.wake_mode === "whisper" ? "whisper" : "manual";
    $("tts-engine").textContent = `${v.tts?.provider || "?"} · ${v.tts?.engine || "?"} · activo: ${v.tts?.active || "?"}`;
    $("audio-out").textContent = v.tts?.ready ? "listo" : "no listo";

    // Indicadores de actividad
    setAct("act-stt", s === "processing" || s === "listening" || s === "verifying");
    setAct("act-think", s === "thinking" || s === "searching" || s === "executing");
    setAct("act-mem", false);

    // Métricas
    const m = v.metrics || {};
    $("m-queries").textContent = m.queries_answered ?? 0;
    $("m-wake").textContent = m.wake_detections ?? 0;
    $("m-segments").textContent = m.segments_processed ?? 0;
    $("m-stt-ms").textContent = (m.stt_ms_total ?? 0).toFixed(0) + " ms";
    $("m-tts-ms").textContent = (m.tts_ms_total ?? 0).toFixed(0) + " ms";

    // Error
    const errBox = $("error-box");
    if (v.last_error) { errBox.textContent = "ERR: " + v.last_error; errBox.classList.remove("hidden"); }
    else errBox.classList.add("hidden");

    // Transcripciones
    const trs = v.transcripts || [];
    const lastWake = [...trs].reverse().find((t) => t.kind === "stt" && /jarvis|yarvis|yarbis|llarvis/i.test(t.text || ""));
    $("last-wake").textContent = lastWake ? lastWake.text : "—";
    const lastStt = [...trs].reverse().find((t) => t.kind === "stt");
    $("last-transcript").textContent = lastStt ? lastStt.text : "—";
    renderActivity(trs);

    // Botones
    $("btn-listen").textContent = s === "standby" || s === "listening" ? "■ DETENER" : "▶ ESCUCHA";
    $("btn-listen").classList.toggle("active", s === "standby" || s === "listening");
    $("btn-conv").classList.toggle("active", !!v.conversation_mode);
  }

  // Descripciones contextuales para cada estado
  function getStateDescription(state, voiceData) {
    const descriptions = {
      idle: "Yarbis está en espera",
      standby: "Yarbis está en espera",
      listening: "Escuchando tu voz",
      processing: "Transcribiendo tu voz",
      verifying: "Verificando identidad",
      thinking: "Procesando información",
      searching: "Buscando información",
      executing: "Ejecutando tarea",
      speaking: "Reproduciendo respuesta",
      interrupted: "Interrumpido por el usuario",
      error: "Error en el sistema",
      reconnecting: "Reconectando servicios",
      completed: "Tarea completada",
      disabled: "Sistema de voz desactivado",
    };
    return descriptions[state] || "Procesando...";
  }

  // Actualizar zona de contexto de estado
  function updateStateContext(state, description) {
    const contextEl = $("state-context");
    if (!contextEl) return;
    
    const stateInfo = window.HologramStateManager ? window.HologramStateManager.getState() : null;
    const label = stateInfo ? stateInfo.label : (STATE_LABEL[state] || state.toUpperCase());
    const desc = stateInfo ? stateInfo.description : description;
    
    contextEl.innerHTML = `
      <div class="holo-state-label">${label}</div>
      <div class="holo-state-description">${desc}</div>
      ${stateInfo && stateInfo.context.taskName ? `<div class="holo-state-task">Tarea: ${escapeHtml(stateInfo.context.taskName)}</div>` : ""}
      ${stateInfo && stateInfo.context.progress ? `<div class="holo-state-progress">Progreso: ${stateInfo.context.progress}%</div>` : ""}
    `;
  }

  function renderActivity(trs) {
    const log = $("act-log");
    if (!log) return;
    log.innerHTML = "";
    trs.slice(-30).reverse().forEach((t) => {
      const div = document.createElement("div");
      div.className = "holo-act-item " + (t.kind || "stt");
      const who = t.direction === "user" ? "TÚ" : t.direction === "assistant" ? "YARBIS" : "STT";
      div.innerHTML = `<span class="holo-act-time">${fmtTime(t.ts)}</span><b>${who}:</b> ${escapeHtml(t.text || "")}`;
      log.appendChild(div);
    });
  }

  // ---------- Controles de voz ----------
  $("btn-listen").addEventListener("click", async () => {
    const s = state.voice?.state;
    try { s === "standby" || s === "listening" ? await post("/voice/stop") : await post("/voice/start"); }
    catch (e) { alert("Error de voz: " + e.message); }
  });
  $("btn-ptt").addEventListener("click", async () => {
    try { await post("/voice/push-to-talk"); } catch (e) { alert("Error: " + e.message); }
  });
  $("btn-conv").addEventListener("click", async () => {
    const on = !state.voice?.conversation_mode;
    try { await post("/voice/config", { conversation_mode: on }); } catch (e) { alert("Error: " + e.message); }
  });
  $("btn-priv").addEventListener("click", async () => {
    const on = !state.voice?.private_mode;
    try {
      await post("/voice/config", { private_mode: on });
      $("btn-priv").classList.toggle("active", on);
    } catch (e) { alert("Error: " + e.message); }
  });

  // ---------- Chat ----------
  const CHAT_LOGS = ["chat-log-core"]; // chat-log ya no existe en el DOM
  function addMsg(role, text) {
    const nodes = [];
    CHAT_LOGS.forEach((id) => {
      const log = $(id);
      if (!log) return;
      const div = document.createElement("div");
      div.className = "holo-msg " + role;
      div.innerHTML = `<div class="holo-msg-who">${role === "user" ? "TÚ"  : "Yarbis"}</div><span class="holo-msg-text">${escapeHtml(text)}</span>`;
      attachCopy(div, () => div.querySelector(".holo-msg-text").textContent);
      log.appendChild(div);
      log.scrollTop = log.scrollHeight;
      nodes.push(div);
    });
    return nodes[0];
  }
  async function sendChat(text) {
    text = (text || "").trim();
    if (!text) return;
    addMsg("user", text);
    const thinking = addMsg("assistant thinking", "procesando…");
    try {
      const r = await post("/chat", { user_id: state.memUser || "default", message: text, mode: state.chatMode || "auto" });
      if (r.provider === "agent" && r.task_id) {
        // Tarjeta de ejecución integrada en el chat (con CANCELAR)
        const card = createTaskCard(r.task_id, r.reply, thinking);
        pendingChatTasks.set(r.task_id, card);
        // Por si los eventos SSE llegaron antes que la respuesta HTTP
        refreshTaskCard(r.task_id);
      } else {
        thinking.className = "holo-msg assistant";
        thinking.innerHTML = `<div class="holo-msg-who">YARBIS · ${r.provider}</div><span class="holo-msg-text">${escapeHtml(r.reply)}</span>`;
        attachCopy(thinking, () => thinking.querySelector(".holo-msg-text")?.textContent || "");
      }
      // Voz: solo respuestas nuevas del CHAT. En modo agente no se habla el
      // acuse; el resultado se habla una sola vez al finalizar la tarea.
      if (r.provider !== "agent" && state.voice && state.voice.state !== "disabled" && state.voice.tts_enabled !== false) {
        post("/voice/speak", { text: r.reply }).catch(() => {});
      }
    } catch (e) {
      thinking.className = "holo-msg assistant";
      thinking.innerHTML = `<div class="holo-msg-who">ERROR</div><span class="holo-msg-text">${escapeHtml(e.message)}</span>`;
      attachCopy(thinking, () => thinking.querySelector(".holo-msg-text")?.textContent || "");
    }
  }
  function bindChat(inputId, btnId) {
    const input = $(inputId), btn = $(btnId);
    if (!input || !btn) return;
    const autosize = () => {
      input.style.height = "auto";
      input.style.height = Math.min(input.scrollHeight, 120) + "px";
    };
    const send = () => {
      sendChat(input.value);
      input.value = "";
      autosize();
    };
    btn.addEventListener("click", send);
    input.addEventListener("input", autosize);
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
    });
  }
  bindChat("chat-input-core", "btn-send-core"); // panel del núcleo

  // ---------- Selector de modo CHAT / AGENTE (desplegable compacto) ----------
  state.chatMode = "auto"; // auto | chat | agent (sesión; no persiste al cerrar)
  const MODE_LABELS = { auto: "AUTO", chat: "CHAT", agent: "AGENTE" };
  const modeSel = $("mode-selector");
  const modeToggle = $("mode-toggle");
  const modeMenu = $("mode-menu");
  const modeLabel = $("mode-label");
  const modeDot = $("mode-dot");
  function applyMode(mode) {
    state.chatMode = mode;
    if (modeLabel) modeLabel.textContent = MODE_LABELS[mode] || "AUTO";
    if (modeDot) modeDot.className = "mode-dot dot-" + mode;
    modeMenu?.querySelectorAll(".mode-option").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
  }
  if (modeToggle && modeMenu) {
    modeToggle.addEventListener("click", (e) => {
      e.stopPropagation();
      modeMenu.classList.toggle("open");
    });
    modeMenu.addEventListener("click", (e) => {
      const opt = e.target.closest(".mode-option");
      if (!opt) return;
      applyMode(opt.dataset.mode);
      modeMenu.classList.remove("open");
    });
    document.addEventListener("click", () => modeMenu.classList.remove("open"));
  }

  // ---------- Memoria ----------
  async function loadUsers() {
    try {
      const r = await api("/users");
      state.users = r.users || [];
      const sel = $("mem-user");
      sel.innerHTML = "";
      state.users.forEach((u) => {
        const opt = document.createElement("option");
        opt.value = u.user_id || u.id;
        opt.textContent = (u.display_name || u.name || u.user_id) + (u.is_minor ? " (menor)" : "");
        sel.appendChild(opt);
      });
      if (!state.users.length) {
        const opt = document.createElement("option");
        opt.value = "default";
        opt.textContent = "Perfil principal";
        sel.appendChild(opt);
      }

      // La identidad activa de voz es la referencia inicial; no elegir
      // arbitrariamente el primer perfil de la lista (orden alfabético).
      let configuredUser = null;
      try {
        const voiceConfig = await api("/voice/config");
        configuredUser = voiceConfig.user_id || null;
      } catch { /* voz deshabilitada: se conserva selección local */ }
      const exists = state.users.some((u) => (u.user_id || u.id) === configuredUser);
      if (exists) sel.value = configuredUser;
      else if (state.users.length) sel.value = state.users[0].user_id || state.users[0].id;
      else sel.value = "default";
      state.memUser = sel.value;

      sel.addEventListener("change", async () => {
        const previous = state.memUser;
        state.memUser = sel.value;
        // Chat, memoria y voz deben operar sobre el mismo perfil activo.
        try {
          await post("/voice/config", { user_id: state.memUser });
        } catch {
          // Distinguir voz deshabilitada (no hay runtime que sincronizar)
          // de un error real al guardar la identidad activa.
          try {
            await api("/voice/config");
            state.memUser = previous;
            sel.value = previous;
            return;
          } catch { /* voz deshabilitada: mantener perfil de chat/memoria */ }
        }
        loadMemories();
        connectAgentStream();
        restoreTaskCards();
        restoreChatHistory();
      });
      restoreTaskCards(); // reconstruir tarjetas del perfil activo
    } catch { /* sin usuarios */ }
  }
  async function loadMemories() {
    const status = $("mem-status").value;
    const list = $("mem-list");
    list.innerHTML = '<div class="mem-item">Cargando…</div>';
    try {
      const q = status ? `?status=${status}` : "";
      const r = await api(`/memory/${state.memUser}/items${q}`);
      const items = r.items || [];
      if (!items.length) { list.innerHTML = '<div class="mem-item">Sin recuerdos.</div>'; return; }
      list.innerHTML = "";
      items.forEach((m) => {
        const div = document.createElement("div");
        div.className = "mem-item";
        const st = m.status || "?";
        div.innerHTML = `
          <span class="mem-key">${escapeHtml(m.key || "?")}</span>
          <span class="mem-val">${escapeHtml(m.value || "")}</span>
          <span class="mem-meta st-${st}">${st} · ${m.scope || ""}</span>
          ${st === "pending" ? `<span class="mem-pending-note">Este recuerdo todavía no está aprobado y Yarbis no lo utilizará en sus respuestas hasta que lo apruebes.</span>` : ""}
          <button class="copy-btn mem-copy" data-val="${escapeHtml(m.value || "")}" title="Copiar">⧉</button>
          <button data-act="approve" data-id="${m.id}">✓</button>
          <button data-act="reject" data-id="${m.id}">✗</button>
          <button data-act="delete" data-id="${m.id}">🗑</button>`;
        list.appendChild(div);
      });
      list.querySelectorAll(".mem-copy").forEach((b) => {
        b.addEventListener("click", async (e) => {
          e.stopPropagation();
          try { await navigator.clipboard.writeText(b.dataset.val); b.textContent = "✓"; setTimeout(() => { b.textContent = "⧉"; }, 1200); }
          catch { b.textContent = "✗"; }
        });
      });
      list.querySelectorAll("button[data-act]").forEach((b) => {
        b.addEventListener("click", async () => {
          const id = b.dataset.id, act = b.dataset.act;
          try {
            if (act === "approve") await post(`/memory/${state.memUser}/memories/${id}/approve`);
            else if (act === "reject") await post(`/memory/${state.memUser}/memories/${id}/reject`);
            else await api(`/memory/${state.memUser}/memories/${id}`, { method: "DELETE" });
            loadMemories();
          } catch (e) { alert("Error: " + e.message); }
        });
      });
    } catch (e) {
      list.innerHTML = `<div class="mem-item">Error: ${escapeHtml(e.message)}</div>`;
    }
  }
  $("btn-mem-refresh").addEventListener("click", loadMemories);
  $("mem-status").addEventListener("change", loadMemories);
  loadUsers();

  // ---------- Dispositivos ----------
  async function loadDevices() {
    const list = $("dev-list");
    try {
      // MARK 7.5: estado enriquecido (mic kind, salida Windows, calibración).
      const st = await api("/voice/devices/status");
      list.innerHTML = "";
      const kindLabel = { aver: "AVerMedia", intel: "Intel/Realtek", other: "otro", "": "" };
      (st.inputs || []).forEach((d) => {
        const div = document.createElement("div");
        div.className = "dev-item";
        const active = d.index === st.input_device ? '<span class="def">ACTIVO</span>' : "";
        const kind = d.kind ? ` [${kindLabel[d.kind] || d.kind}]` : "";
        const isDefault = d.stable_id === st.default_input_id ? '<span class="def">DEFAULT</span>' : "";
        div.innerHTML = `IN  ${escapeHtml(d.name)}${kind}${active}${isDefault}`;
        list.appendChild(div);
      });
      (st.outputs || []).forEach((d) => {
        const div = document.createElement("div");
        div.className = "dev-item";
        const active = d.index === st.output_device ? '<span class="def">ACTIVO</span>' : "";
        const isDefault = d.stable_id === st.default_output_id ? '<span class="def">DEFAULT WIN</span>' : "";
        div.innerHTML = `OUT ${escapeHtml(d.name)}${active}${isDefault}`;
        list.appendChild(div);
      });
      // Calibración de la combinación activa.
      const cal = st.calibration || {};
      const calLabel = { calibrated: "CALIBRADO", pending: "PENDIENTE", invalid: "INVÁLIDO", unknown: "—" }[cal.state] || cal.state || "—";
      const calDiv = document.createElement("div");
      calDiv.className = "dev-item";
      calDiv.innerHTML = `AEC3 ${calLabel} — retardo ${cal.aec3_delay_ms != null ? cal.aec3_delay_ms + " ms" : "—"}`;
      list.appendChild(calDiv);
    } catch (e) {
      // Fallback al endpoint básico.
      try {
        const d = await api("/voice/devices");
        list.innerHTML = "";
        (d.inputs || []).forEach((dev, i) => {
          const div = document.createElement("div");
          div.className = "dev-item";
          const name = typeof dev === "string" ? dev : (dev.name || dev.stable_id || "?");
          div.innerHTML = `IN  ${escapeHtml(name)}${i === d.default_input ? '<span class="def">DEFAULT</span>' : ""}`;
          list.appendChild(div);
        });
        (d.outputs || []).forEach((dev, i) => {
          const div = document.createElement("div");
          div.className = "dev-item";
          const name = typeof dev === "string" ? dev : (dev.name || dev.stable_id || "?");
          div.innerHTML = `OUT ${escapeHtml(name)}${i === d.default_output ? '<span class="def">DEFAULT</span>' : ""}`;
          list.appendChild(div);
        });
      } catch (e2) {
        list.innerHTML = `<div class="dev-item">Audio no disponible: ${escapeHtml(e2.message)}</div>`;
      }
    }
    const v = state.voice;
    $("tts-info").innerHTML = v ? `
      <div class="hud-row"><span>PROVEEDOR</span><b>${v.tts?.provider || "?"}</b></div>
      <div class="hud-row"><span>MOTOR</span><b>${v.tts?.engine || "?"}</b></div>
      <div class="hud-row"><span>ACTIVO</span><b>${v.tts?.active || "?"}</b></div>
      <div class="hud-row"><span>VOZ</span><b>${v.tts?.voice || "?"}</b></div>
      <div class="hud-row"><span>LISTO</span><b>${v.tts?.ready ? "sí" : "no"}</b></div>
      <div class="hud-row"><span>STT</span><b>${v.stt?.engine || "?"} (${v.stt?.model || "?"})</b></div>` : "<div class='hud-row'><span>Voz no inicializada</span></div>";
  }

  // ---------- Config ----------
  async function loadConfig() {
    try {
      const c = await api("/voice/config");
      const fields = [
        ["wake_mode", "Modo wake", ["whisper", "manual"]],
        ["wake_word", "Wake word", null],
        ["user_id", "Usuario activo", null],
        ["conversation_mode", "Conversación continua", ["true", "false"]],
        ["stt_model", "Modelo STT", ["tiny", "base", "small"]],
        ["input_gain", "Ganancia entrada", null],
        ["greeting_enabled", "Saludo al iniciar", ["true", "false"]],
        ["tts_enabled", "Respuesta por voz", ["true", "false"]],
        ["tts_rate", "Velocidad de voz", ["-10%", "+0%", "+10%", "+20%"]],
        ["private_mode", "Modo privado", ["true", "false"]],
        ["tts_provider", "Proveedor TTS", ["fish", "edge", "piper"]],
        ["tts_voice", "Voz TTS", null],
      ];
      const form = $("cfg-form");
      form.innerHTML = "";
      fields.forEach(([key, label, options]) => {
        const div = document.createElement("div");
        div.className = "cfg-field";
        let input;
        if (options) {
          input = `<select id="cfg-${key}">` + options.map((o) =>
            `<option value="${o}" ${String(c[key]) === o ? "selected" : ""}>${o}</option>`).join("") + `</select>`;
        } else {
          input = `<input id="cfg-${key}" type="text" value="${escapeHtml(String(c[key] ?? ""))}">`;
        }
        div.innerHTML = `<label>${label}</label>${input}`;
        form.appendChild(div);
      });
      $("btn-cfg-save").onclick = async () => {
        const body = {};
        fields.forEach(([key]) => {
          const el = $("cfg-" + key);
          if (!el) return;
          let val = el.value;
          if (["conversation_mode", "greeting_enabled", "tts_enabled", "private_mode"].includes(key)) val = val === "true";
          if (key === "input_gain") val = parseFloat(val) || 1;
          body[key] = val;
        });
        try {
          await post("/voice/config", body);
          if (body.user_id) {
            state.memUser = body.user_id;
            const profileSelect = $("mem-user");
            if (profileSelect) profileSelect.value = body.user_id;
            loadMemories();
            connectAgentStream();
            restoreTaskCards();
            restoreChatHistory();
          }
          $("cfg-msg").textContent = "GUARDADO — algunos cambios requieren reiniciar la escucha.";
        } catch (e) { $("cfg-msg").textContent = "Error: " + e.message; }
      };
      
      // Cargar estado del cerebro
      loadBrainConfig();
    } catch (e) { $("cfg-form").innerHTML = `<div class="hud-msg">${escapeHtml(e.message)}</div>`; }
  }
  
  // ---------- Configuración del cerebro ----------
  async function loadBrainConfig() {
    try {
      const status = await api("/brain/status");
      const models = await api("/brain/models");
      
      // Actualizar selector de proveedor
      const providerSelect = $("brain-provider");
      if (providerSelect) {
        providerSelect.value = status.provider || "ollama";
      }
      
      // Actualizar selector de modelo según proveedor
      const modelSelect = $("brain-model");
      if (modelSelect) {
        const provider = status.provider || "ollama";
        const availableModels = models.models[provider] || [];
        modelSelect.innerHTML = '<option value="">— Seleccionar modelo —</option>' +
          availableModels.map(m => `<option value="${m}" ${status.model === m ? "selected" : ""}>${m}</option>`).join("");
      }
      
      // Mostrar estado actual
      const statusEl = $("brain-status");
      if (statusEl) {
        statusEl.textContent = `Activo: ${status.provider} (${status.model || "sin modelo"}) | Proveedores: ${status.providers.join(", ")}`;
      }
      
      // Event listeners
      $("btn-brain-apply")?.addEventListener("click", async () => {
        const provider = $("brain-provider")?.value;
        const model = $("brain-model")?.value;
        const reason = $("brain-reason")?.value || "Cambio manual desde UI";
        
        try {
          const result = await post("/brain/config", { provider, model, reason });
          $("brain-status").textContent = `✓ Cambiado a ${result.provider} (${result.model})`;
          loadBrainConfig(); // Recargar estado
        } catch (e) {
          $("brain-status").textContent = `Error: ${e.message}`;
        }
      });
      
      $("btn-brain-refresh")?.addEventListener("click", async () => {
        try {
          const models = await api("/brain/models");
          const provider = $("brain-provider")?.value || "ollama";
          const modelSelect = $("brain-model");
          if (modelSelect) {
            const availableModels = models.models[provider] || [];
            modelSelect.innerHTML = '<option value="">— Seleccionar modelo —</option>' +
              availableModels.map(m => `<option value="${m}">${m}</option>`).join("");
          }
          $("brain-status").textContent = "Modelos actualizados";
        } catch (e) {
          $("brain-status").textContent = `Error: ${e.message}`;
        }
      });
      
      // Cambiar modelos al cambiar proveedor
      $("brain-provider")?.addEventListener("change", async () => {
        const provider = $("brain-provider").value;
        try {
          const models = await api("/brain/models");
          const modelSelect = $("brain-model");
          if (modelSelect) {
            const availableModels = models.models[provider] || [];
            modelSelect.innerHTML = '<option value="">— Seleccionar modelo —</option>' +
              availableModels.map(m => `<option value="${m}">${m}</option>`).join("");
          }
        } catch (e) {
          console.error("Error cargando modelos:", e);
        }
      });
    } catch (e) {
      console.error("Error cargando config del cerebro:", e);
      const statusEl = $("brain-status");
      if (statusEl) statusEl.textContent = `Error: ${e.message}`;
    }
  }

  // ---------- Control ----------
  async function setVoiceConfig(body) { await post("/voice/config", body); }

  function switchEl(id, checked, disabled = false) {
    return `<label class="switch ${disabled ? "disabled" : ""}">
      <input type="checkbox" id="${id}" ${checked ? "checked" : ""} ${disabled ? "disabled" : ""}>
      <span class="slider"></span></label>`;
  }

  async function loadControls() {
    const grid = $("ctl-grid");
    grid.innerHTML = "Cargando…";
    let cfg = {};
    try { cfg = await api("/voice/config"); } catch { /* voz no disponible */ }
    const v = state.voice;
    const listening = v && ["standby", "listening", "processing", "thinking", "speaking"].includes(v.state);

    const items = [
      { title: "Escucha continua", desc: "Detección de wake word", type: "listen" },
      { title: "Modo conversación", desc: "No repetir wake word", key: "conversation_mode" },
      { title: "Respuesta por voz (TTS)", desc: "Yarbis habla al responder", key: "tts_enabled" },
      { title: "Modo privado", desc: "Solo proveedores locales", key: "private_mode", warn: true },
      { title: "Saludo al iniciar", desc: "Mensaje de voz al abrir", key: "greeting_enabled" },
    ];

    grid.innerHTML = "";
    items.forEach((it) => {
      const card = document.createElement("div");
      card.className = "ctl-card" + (it.warn && cfg[it.key] ? " warn" : "");
      const checked = it.type === "listen" ? !!listening : !!cfg[it.key];
      const disabled = it.type === "listen" ? (!v || v.available === false) : false;
      card.innerHTML = `<div><div class="ctl-title">${it.title}</div>
        <div class="ctl-desc">${it.desc}</div></div>${switchEl("ctl-" + (it.key || "listen"), checked, disabled)}`;
      grid.appendChild(card);
      const input = card.querySelector("input");
      input.addEventListener("change", async (e) => {
        try {
          if (it.type === "listen") {
            e.target.checked ? await post("/voice/start") : await post("/voice/stop");
          } else {
            await setVoiceConfig({ [it.key]: e.target.checked });
            if (it.key === "private_mode") $("btn-priv").classList.toggle("active", e.target.checked);
          }
        } catch (err) { alert("Error: " + err.message); e.target.checked = !e.target.checked; }
      });
    });

    // Sensibilidad
    const sens = document.createElement("div");
    sens.className = "ctl-card";
    sens.innerHTML = `<div><div class="ctl-title">Sensibilidad del micrófono</div>
      <div class="ctl-desc">Ganancia digital</div></div>
      <input type="range" id="ctl-gain" min="1" max="20" step="0.5" value="${cfg.input_gain ?? 8}" style="width:120px">
      <span class="ctl-val" id="ctl-gain-val">${cfg.input_gain ?? 8}</span>`;
    grid.appendChild(sens);
    $("ctl-gain").addEventListener("change", async (e) => {
      const val = parseFloat(e.target.value);
      $("ctl-gain-val").textContent = val;
      try { await setVoiceConfig({ input_gain: val }); } catch (err) { alert("Error: " + err.message); }
    });

    // Sliders VAD: umbral de voz y silencio
    const vadSliders = [
      { key: "vad_start", label: "Umbral de voz (inicio)", min: 0.004, max: 0.05, step: 0.002, fmt: (v) => v.toFixed(3) },
      { key: "vad_end", label: "Umbral de voz (fin)", min: 0.002, max: 0.03, step: 0.001, fmt: (v) => v.toFixed(3) },
      { key: "vad_silence_ms", label: "Silencio para cortar (ms)", min: 400, max: 1500, step: 50, fmt: (v) => v + " ms" },
    ];
    vadSliders.forEach((s) => {
      const card = document.createElement("div");
      card.className = "ctl-card";
      card.innerHTML = `<div><div class="ctl-title" style="font-size:12px">${s.label}</div></div>
        <input type="range" id="ctl-${s.key}" min="${s.min}" max="${s.max}" step="${s.step}" value="${cfg[s.key] ?? s.min}" style="width:110px">
        <span class="ctl-val" id="ctl-${s.key}-val">${s.fmt(cfg[s.key] ?? s.min)}</span>`;
      grid.appendChild(card);
      $("ctl-" + s.key).addEventListener("change", async (e) => {
        const val = parseFloat(e.target.value);
        $("ctl-" + s.key + "-val").textContent = s.fmt(val);
        try { await setVoiceConfig({ [s.key]: val }); }
        catch (err) { alert("Error: " + err.message); }
      });
    });

    // Selects
    const selects = [
      { key: "wake_word", label: "Palabra de activación", options: ["jarvis", "yarvis", "llarvis"] },
      { key: "stt_model", label: "Modelo de voz (STT)", options: ["tiny", "base", "small"] },
      { key: "tts_rate", label: "Velocidad de voz", options: ["-10%", "+0%", "+10%", "+20%"] },
      { key: "tts_provider", label: "Motor de voz (TTS)", options: ["edge", "piper"] },
    ];
    selects.forEach((s) => {
      const card = document.createElement("div");
      card.className = "ctl-card";
      card.innerHTML = `<div class="ctl-title" style="font-size:12px">${s.label}</div>
        <select id="ctl-${s.key}" class="ctl-select">${s.options.map((o) =>
          `<option value="${o}" ${cfg[s.key] === o ? "selected" : ""}>${o}</option>`).join("")}</select>`;
      grid.appendChild(card);
      $("ctl-" + s.key).addEventListener("change", async (e) => {
        try { await setVoiceConfig({ [s.key]: e.target.value }); }
        catch (err) { alert("Error: " + err.message); }
      });
    });

    // ---------- AUDIO: entrada y salida ----------
    let devs = null;
    try { devs = await api("/voice/devices"); } catch { /* sin audio */ }
    if (devs) {
      const audioCard = (kind, title, desc, devices, cfgMode, cfgId, defaultId, testBtnId, testMsgId) => {
        const card = document.createElement("div");
        card.className = "ctl-card";
        card.style.flexDirection = "column";
        card.style.alignItems = "stretch";
        const current = cfgMode === "manual" && cfgId ? cfgId : (cfgMode === "system" ? "system" : "auto");
        const opts = [`<option value="auto" ${current === "auto" ? "selected" : ""}>Selección automática</option>`,
          `<option value="system" ${current === "system" ? "selected" : ""}>Predeterminado del sistema</option>`];
        devices.forEach((d) => {
          const label = `${d.name} — ${d.hostapi_name || "?"} (${d.max_input_channels || d.max_output_channels}ch, ${Math.round(d.default_samplerate)}Hz)`;
          opts.push(`<option value="${d.stable_id}" ${current === d.stable_id ? "selected" : ""}>${label}</option>`);
        });
        card.innerHTML = `<div class="ctl-title" style="font-size:12px">${title}</div>
          <div class="ctl-desc" style="margin-bottom:6px">${desc}</div>
          <select id="${testBtnId}-sel" class="ctl-select" style="width:100%">${opts.join("")}</select>
          <div id="${testBtnId}-info" class="ctl-desc" style="margin:4px 0"></div>
          <div style="display:flex;gap:8px;align-items:center">
            <button id="${testBtnId}-btn" class="ctl-badge" style="cursor:pointer">${kind === "in" ? "PROBAR MICRÓFONO" : "PROBAR AUDIO"}</button>
            <span id="${testMsgId}" class="ctl-desc"></span>
          </div>
          ${kind === "in" ? `<div style="margin-top:6px;height:8px;background:#222;border-radius:4px;overflow:hidden"><div id="mic-level-bar" style="height:100%;width:0%;background:#4caf50;transition:width .1s"></div></div>` : ""}`;
        grid.appendChild(card);
        $(testBtnId + "-sel").addEventListener("change", async (e) => {
          try {
            const r = await post("/voice/config", { [`${kind === "in" ? "input" : "output"}_device`]: e.target.value });
            if (r.warnings && r.warnings.length) alert(r.warnings.join("\n"));
          } catch (err) { alert("Error: " + err.message); }
        });
        $(testBtnId + "-btn").addEventListener("click", async () => {
          const msg = $(testMsgId);
          try {
            if (kind === "in") {
              msg.textContent = "Escuchando 1.5 s… habla ahora";
              const r = await post("/voice/test/mic?duration_s=1.5");
              msg.textContent = r.heard ? `Nivel OK (pico ${r.peak})` : `Sin señal (pico ${r.peak}) — revisa el micrófono`;
            } else {
              msg.textContent = "Reproduciendo…";
              const r = await post("/voice/test/speaker");
              msg.textContent = r.ok ? "Reproducción completada" : ("Error: " + (r.error || "desconocido"));
            }
          } catch (err) { msg.textContent = "Error: " + err.message; }
        });
        return card;
      };
      audioCard("in", "ENTRADA — Micrófono", "Dispositivo de escucha", devs.inputs || [], cfg.input_device_mode, cfg.input_device_id, devs.default_input_id, "aud-in", "aud-in-msg");
      audioCard("out", "SALIDA — Parlantes y auriculares", "Dispositivo de voz (sigue el predeterminado de Windows)", devs.outputs || [], cfg.output_device_mode, cfg.output_device_id, devs.default_output_id, "aud-out", "aud-out-msg");

      // ---------- MARK 7.5: preferencia de micrófono ----------
      const micPrefCard = document.createElement("div");
      micPrefCard.className = "ctl-card";
      micPrefCard.style.flexDirection = "column";
      micPrefCard.style.alignItems = "stretch";
      const micPref = cfg.mic_preference || "auto";
      micPrefCard.innerHTML = `<div class="ctl-title" style="font-size:12px">MICRÓFONO PREFERIDO</div>
        <div class="ctl-desc" style="margin-bottom:6px">Automático prefiere AVerMedia AM310, luego Intel/Realtek.</div>
        <select id="ctl-mic-pref" class="ctl-select" style="width:100%">
          <option value="auto" ${micPref === "auto" ? "selected" : ""}>Automático (AVerMedia → Intel)</option>
          <option value="aver" ${micPref === "aver" ? "selected" : ""}>AVerMedia AM310</option>
          <option value="intel" ${micPref === "intel" ? "selected" : ""}>Micrófono integrado (Intel/Realtek)</option>
        </select>
        <div id="mic-pref-info" class="ctl-desc" style="margin-top:4px"></div>`;
      grid.appendChild(micPrefCard);
      $("ctl-mic-pref").addEventListener("change", async (e) => {
        try {
          await setVoiceConfig({ mic_preference: e.target.value });
          $("mic-pref-info").textContent = "Aplicado: " + e.target.value;
        } catch (err) { alert("Error: " + err.message); }
      });

      // ---------- MARK 7.5: estado de calibración AEC3 ----------
      const calCard = document.createElement("div");
      calCard.className = "ctl-card";
      calCard.style.flexDirection = "column";
      calCard.style.alignItems = "stretch";
      calCard.innerHTML = `<div class="ctl-title" style="font-size:12px">CALIBRACIÓN AEC3</div>
        <div id="cal-status" class="ctl-desc">Cargando…</div>`;
      grid.appendChild(calCard);
      try {
        const cal = await api("/voice/calibration");
        const st = cal.state || "unknown";
        const label = { calibrated: "CALIBRADO", pending: "PENDIENTE", invalid: "INVÁLIDO", unknown: "DESCONOCIDO" }[st] || st;
        $("cal-status").innerHTML =
          `Estado: <b>${label}</b><br>` +
          `Retardo: ${cal.aec3_delay_ms != null ? cal.aec3_delay_ms + " ms" : "—"}<br>` +
          `Confianza: ${cal.confidence != null ? (cal.confidence * 100).toFixed(0) + "%" : "—"}<br>` +
          (st === "pending" ? `<span style="color:#e0a800">Esta combinación necesita calibración (scripts/calibrate_aec3.py).</span>` : "");
      } catch { $("cal-status").textContent = "No disponible"; }
    }

    // Perfil
    const prof = document.createElement("div");
    prof.className = "ctl-card";
    prof.innerHTML = `<div class="ctl-title" style="font-size:12px">Perfil activo</div>
      <select id="ctl-user" class="ctl-select">${state.users.map((u) =>
        `<option value="${u.user_id || u.id}" ${cfg.user_id === (u.user_id || u.id) ? "selected" : ""}>${u.name || u.user_id}</option>`).join("")}</select>`;
    grid.appendChild(prof);
    $("ctl-user").addEventListener("change", async (e) => {
      try { await setVoiceConfig({ user_id: e.target.value }); state.memUser = e.target.value; connectAgentStream(); restoreTaskCards(); restoreChatHistory(); }
      catch (err) { alert("Error: " + err.message); }
    });

    // Autostart informativo
    const auto = document.createElement("div");
    auto.className = "ctl-card";
    auto.innerHTML = `<div><div class="ctl-title">Inicio con Windows</div>
      <div class="ctl-desc">scripts/install_shortcuts.py --autostart</div></div>
      <span class="ctl-badge">ESCRITORIO</span>`;
    grid.appendChild(auto);

    // Pruebas
    $("btn-test-mic").onclick = async () => {
      $("test-msg").textContent = "Escuchando… habla ahora";
      try { await post("/voice/push-to-talk"); } catch (e) { $("test-msg").textContent = "Error: " + e.message; }
    };
    $("btn-test-voice").onclick = async () => {
      $("test-msg").textContent = "Sintetizando…";
      try { await post("/voice/speak", { text: "Prueba de voz de Yarbis. Sistemas operativos." }); $("test-msg").textContent = "Reproducido."; }
      catch (e) { $("test-msg").textContent = "Error: " + e.message; }
    };
  }

  // ---------- Inteligencia ----------
  async function loadBrain() {
    const box = $("brain-info");
    box.innerHTML = "Cargando…";
    try {
      const b = await api("/brain/status");
      box.innerHTML = `
        <div class="hud-row"><span>PROVEEDOR ACTIVO</span><b>${b.provider}</b></div>
        <div class="hud-row"><span>CADENA</span><b>${b.providers.join(" → ")}</b></div>
        <div class="hud-row"><span>MODELO</span><b>${b.model}</b></div>
        <div class="hud-row"><span>PROCESAMIENTO</span><b>${b.local ? "LOCAL (privado)" : "NUBE (externo)"}</b></div>
        <div class="hud-row"><span>MODULO PRIVADO</span><b>${b.private_mode ? "ACTIVO" : "inactivo"}</b></div>
        <div class="hud-row"><span>GEMINI SDK</span><b>${b.gemini?.sdk_installed ? "INSTALADO" : "NO DISPONIBLE"}</b></div>
        <div class="hud-row"><span>GEMINI API KEY</span><b>${b.gemini?.api_key_configured ? "CONFIGURADA" : "NO CONFIGURADA"}</b></div>
        <div class="hud-row"><span>GEMINI CONEXIÓN</span><b>${b.gemini?.connection_tested ? "PROBADA" : "PENDIENTE DE PRUEBA"}</b></div>
        ${b.gemini?.sdk_error ? `<div class="hud-row"><span>ERROR SDK</span><b>${escapeHtml(b.gemini.sdk_error)}</b></div>` : ""}
        <div class="hud-row"><span>INTENTOS OK/FALLIDOS</span><b>${b.attempts_ok} / ${b.attempts_failed}</b></div>
        <div class="hud-row"><span>ÚLTIMO ERROR</span><b>${b.last_error || "—"}</b></div>`;
      $("brain-note").textContent = (b.note || "") + (b.gemini?.ready_for_request ? " Gemini está preparado localmente; la conexión real se valida con scripts/check_gemini.py." : " Gemini necesita SDK y API key configurados.");
    } catch (e) {
      box.innerHTML = `<div class="hud-row"><span>Error</span><b>${escapeHtml(e.message)}</b></div>`;
    }
  }

  // ---------- Herramientas ----------
  async function loadTools() {
    const list = $("tools-list");
    list.innerHTML = "Cargando…";
    try {
      const r = await api("/tools");
      list.innerHTML = "";
      (r.tools || []).forEach((t) => {
        const div = document.createElement("div");
        div.className = "tool-item risk-" + t.risk;
        const params = Object.keys(t.parameters || {}).length
          ? `<span class="tool-params">${Object.entries(t.parameters).map(([k, v]) => `${k}: ${v}`).join(", ")}</span>` : "";
        div.innerHTML = `
          <div class="tool-head">
            <span class="tool-name">${escapeHtml(t.name)}</span>
            <span class="tool-risk risk-${t.risk}">${t.risk.toUpperCase()}</span>
            <button class="tool-run" data-name="${t.name}">EJECUTAR</button>
          </div>
          <div class="tool-desc">${escapeHtml(t.description)}</div>${params}
          <div class="tool-result hidden"></div>`;
        const resultBox = div.querySelector(".tool-result");
        attachCopy(resultBox, () => resultBox.textContent);
        list.appendChild(div);
        div.querySelector(".tool-run").addEventListener("click", async (e) => {
          const name = e.target.dataset.name;
          const out = div.querySelector(".tool-result");
          out.classList.remove("hidden");
          out.textContent = "Ejecutando…";
          try {
            const res = await post(`/tools/${name}/run`, { confirm: false, params: {} });
            if (res.requires_confirmation) {
              if (confirm("RIESGO ALTO: " + name + ". ¿Confirmar?")) {
                const res2 = await post(`/tools/${name}/run`, { confirm: true, params: {} });
                out.textContent = JSON.stringify(res2, null, 2);
              } else { out.textContent = "Cancelado."; }
            } else {
              out.textContent = JSON.stringify(res, null, 2);
            }
          } catch (err) { out.textContent = "Error: " + err.message; }
        });
      });
    } catch (e) {
      list.innerHTML = `<div class="tool-item">Error: ${escapeHtml(e.message)}</div>`;
    }
  }

  // ---------- Agente (Fase 7 + 7.1 + 7.2) ----------
  let agentSSE = null;
  let agentSSEUser = null;
  let agentReloadTimer = null;
  const pendingChatTasks = new Map(); // task_id -> elemento msg del chat
  const pendingAuths = new Map();     // auth_id -> {task_id, tool, description}

  function connectAgentStream() {
    const uid = state.memUser || "default";
    if (agentSSE && agentSSEUser === uid) return;
    if (agentSSE) { agentSSE.close(); agentSSE = null; } // cambio de perfil: reconectar
    agentSSEUser = uid;
    agentSSE = new EventSource(API + "/agent/stream?user_id=" + encodeURIComponent(uid));
    agentSSE.onopen = () => { loadAgentTasks(); loadPendingAuths(); };
    agentSSE.onmessage = (e) => {
      let ev;
      try { ev = JSON.parse(e.data); } catch { return; }
      console.debug("[JARVIS SSE]", ev.type, ev.task_id, ev.state || "");
      // Defensa en profundidad: el backend ya filtra, pero no confiamos ciegamente
      if (ev.user_id && ev.user_id !== uid) return;
      handleAgentEvent(ev);
      if (agentReloadTimer) return;
      agentReloadTimer = setTimeout(() => {
        agentReloadTimer = null;
        if ($("view-agent").classList.contains("active")) loadAgentTasks();
      }, 300);
    };
  }
  connectAgentStream();

  const notifiedTasks = new Set(); // evita notificaciones duplicadas

  // ---------- Tarjeta de tarea en el chat ----------
  const TASK_STATES = {
    task_created: "PENDING",
    planning: "RUNNING",
    plan_generated: "RUNNING",
    step_started: "RUNNING",
    step_completed: "RUNNING",
    context_loaded: "RUNNING",
    authorization_requested: "BLOCKED",
  };

  const taskPollers = new Map(); // task_id -> intervalId (sincronización alternativa al SSE)

  function stopTaskPoll(taskId) {
    const t = taskPollers.get(taskId);
    if (t) { clearInterval(t); taskPollers.delete(taskId); }
  }

  function startTaskPoll(taskId) {
    stopTaskPoll(taskId);
    let misses = 0;
    const timer = setInterval(async () => {
      try {
        const t = await api(`/agent/tasks/${taskId}`);
        misses = 0;
        if (!t || !t.state) return;
        if (["completed", "failed", "cancelled"].includes(t.state)) {
          stopTaskPoll(taskId);
          updateTaskCard(taskId, {
            type: t.state === "failed" ? "task_error" : (t.state === "cancelled" ? "task_cancelled" : "task_finished"),
            state: t.state, summary: t.summary || t.error || "",
          });
          // Notificación toast si el SSE no la envió
          if (!notifiedTasks.has(taskId)) {
            notifiedTasks.add(taskId);
            notifyTask({ type: t.state === "failed" ? "task_error" : (t.state === "cancelled" ? "task_cancelled" : "task_finished"), task_id: taskId, state: t.state, summary: t.summary || t.error || "" });
          }
        }
      } catch {
        misses += 1;
        if (misses > 20) stopTaskPoll(taskId); // ~50s sin respuesta: rendirse
      }
    }, 2500);
    taskPollers.set(taskId, timer);
  }

  function createTaskCard(taskId, introText, thinkingEl) {
    if (thinkingEl) thinkingEl.remove();
    startTaskPoll(taskId); // sincronización alternativa si el SSE falla
    const div = document.createElement("div");
    div.className = "msg assistant";
    div.dataset.taskId = taskId;
    div.innerHTML = `
      <div class="who">YARBIS · AGENTE · <span class="task-state st-running">RUNNING</span></div>
      <div class="task-card">
        <div class="task-id">TAREA ${escapeHtml(taskId)}</div>
        <div class="task-progress">${escapeHtml(introText || "Iniciando…")}</div>
        <div class="task-actions">
          <button class="task-copy" data-task="${escapeHtml(taskId)}" disabled title="Copiar resultado">⧉</button>
          <button class="task-save" data-task="${escapeHtml(taskId)}" disabled title="Guardar resultado en memoria">GUARDAR EN MEMORIA</button>
          <button class="task-cancel" data-task="${escapeHtml(taskId)}">CANCELAR TAREA</button>
        </div>
      </div>`;
    div.querySelector(".task-cancel").addEventListener("click", (e) => cancelTask(taskId, e.currentTarget));
    div.querySelector(".task-copy").addEventListener("click", (e) => copyTaskResult(taskId, e.currentTarget));
    div.querySelector(".task-save").addEventListener("click", (e) => saveTaskMemory(taskId, e.currentTarget));
    CHAT_LOGS.forEach((id) => {
      const log = $(id);
      if (log) { log.appendChild(div.cloneNode(true)); log.scrollTop = log.scrollHeight; }
    });
    // Re-bind en el clon visible (los clones no conservan listeners)
    const visible = document.querySelector(`.msg[data-task-id="${taskId}"]`);
    if (visible) {
      visible.querySelector(".task-cancel").addEventListener("click", (e) => cancelTask(taskId, e.currentTarget));
      visible.querySelector(".task-copy").addEventListener("click", (e) => copyTaskResult(taskId, e.currentTarget));
      visible.querySelector(".task-save").addEventListener("click", (e) => saveTaskMemory(taskId, e.currentTarget));
      return visible;
    }
    return div;
  }

  async function copyTaskResult(taskId, btn) {
    if (!btn || btn.disabled) return;
    const card = document.querySelector(`.msg[data-task-id="${taskId}"] .task-card`);
    const prog = card?.querySelector(".task-progress");
    const text = prog?.textContent || "";
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      btn.textContent = "✓";
      btn.title = "Copiado";
    } catch {
      btn.textContent = "✗";
      btn.title = "Error al copiar";
    }
    setTimeout(() => { btn.textContent = "⧉"; btn.title = "Copiar resultado"; }, 1500);
  }

  function enableTaskCopy(taskId, allowSave = true) {
    const card = document.querySelector(`.msg[data-task-id="${taskId}"]`);
    const btn = card?.querySelector(".task-copy");
    if (btn) btn.disabled = false;
    const save = card?.querySelector(".task-save");
    if (save) save.disabled = !allowSave;
  }

  async function saveTaskMemory(taskId, btn) {
    if (!btn || btn.disabled) return;
    const card = document.querySelector(`.msg[data-task-id="${taskId}"] .task-card`);
    const prog = card?.querySelector(".task-progress");
    const summary = prog?.textContent || "";
    const key = prompt("Clave del recuerdo (ej. resultado_revision_sistema):", "resultado_tarea_" + taskId);
    if (!key) return;
    const value = prompt("Valor a guardar:", summary.slice(0, 500));
    if (!value) return;
    btn.disabled = true;
    try {
      await post(`/agent/tasks/${taskId}/save_memory`, { user_id: state.memUser || "default", key, value, scope: "private" });
      btn.textContent = "✓ GUARDADO";
      btn.title = "Guardado en memoria";
    } catch (e) {
      btn.disabled = false;
      alert("Error: " + e.message);
    }
  }

  async function refreshTaskCard(taskId) {
    try {
      const t = await api(`/agent/tasks/${taskId}`);
      if (!t || !t.state) return;
      if (["completed", "failed", "cancelled"].includes(t.state)) {
        updateTaskCard(taskId, { type: t.state === "failed" ? "task_error" : (t.state === "cancelled" ? "task_cancelled" : "task_finished"), state: t.state, summary: t.summary || t.error || "" });
      } else {
        updateTaskCard(taskId, { type: "planning" });
      }
    } catch { /* silencioso: el SSE actualizará */ }
  }

  async function restoreTaskCards() {
    // Persistencia visual: reconstruir tarjetas de tareas recientes al recargar
    try {
      const r = await api(`/agent/tasks?limit=30`);
      const uid = state.memUser || "default";
      const mine = (r.tasks || []).filter((t) => t.user_id === uid && !pendingChatTasks.has(t.id));
      // Las 10 más recientes, en orden cronológico (más antigua primero)
      mine.slice(0, 10).reverse().forEach((t) => {
        const el = createTaskCard(t.id, t.objective || "", null);
        pendingChatTasks.set(t.id, el);
        refreshTaskCard(t.id);
      });
    } catch { /* silencioso */ }
  }

  async function cancelTask(taskId, btn) {
    if (!btn || btn.disabled) return;
    btn.disabled = true;
    btn.textContent = "Cancelando...";
    try {
      const r = await post(`/agent/tasks/${taskId}/cancel`, {});
      if (!r.ok) {
        // La tarea ya terminó: refrescar estado real sin error engañoso
        const t = await api(`/agent/tasks/${taskId}`);
        updateTaskCard(taskId, { type: "task_finished", state: t.state, summary: t.summary || t.error || "Tarea ya finalizada." });
      }
      // Si ok, el evento task_cancelled del SSE confirmará el estado
    } catch (e) {
      btn.disabled = false;
      btn.textContent = "CANCELAR TAREA";
      btn.title = "Error de red: " + e.message;
    }
  }

  function updateTaskCard(taskId, ev) {
    const card = pendingChatTasks.get(taskId);
    if (!card) return;
    const stateEl = card.querySelector(".task-state");
    const progEl = card.querySelector(".task-progress");
    const btn = card.querySelector(".task-cancel");
    if (!stateEl) return;

    if (ev.type === "task_finished") {
      const st = ev.state || "completed";
      stateEl.textContent = st.toUpperCase();
      stateEl.className = "task-state st-" + st;
      if (progEl) progEl.textContent = ev.summary || "Completada.";
      if (btn) btn.remove();
      enableTaskCopy(taskId);
      pendingChatTasks.delete(taskId);
      stopTaskPoll(taskId);
      return;
    }
    if (ev.type === "task_cancelled") {
      stateEl.textContent = "CANCELLED";
      stateEl.className = "task-state st-cancelled";
      if (progEl) progEl.textContent = "Tarea cancelada por el usuario.";
      if (btn) btn.remove();
      enableTaskCopy(taskId, false);
      pendingChatTasks.delete(taskId);
      stopTaskPoll(taskId);
      return;
    }
    if (ev.type === "task_error") {
      stateEl.textContent = "FAILED";
      stateEl.className = "task-state st-failed";
      if (progEl) progEl.textContent = ev.error || "Error en la tarea.";
      if (btn) btn.remove();
      enableTaskCopy(taskId);
      pendingChatTasks.delete(taskId);
      stopTaskPoll(taskId);
      return;
    }
    // Estados intermedios
    const st = TASK_STATES[ev.type] || "RUNNING";
    stateEl.textContent = st;
    stateEl.className = "task-state st-" + st.toLowerCase();
    if (progEl) {
      if (ev.type === "plan_generated" && Array.isArray(ev.steps)) {
        progEl.textContent = `${ev.steps.length} paso(s) planificado(s)`;
      } else if (ev.type === "step_completed") {
        progEl.textContent = `Paso completado: ${ev.description || ev.tool || ""}`.trim();
      } else if (ev.type === "authorization_requested") {
        progEl.textContent = `Requiere autorización: ${ev.tool || ""}`.trim();
      } else if (ev.type === "planning") {
        progEl.textContent = "Planificando…";
      }
    }
  }

  function notifyTask(ev) {
    const state = ev.type === "task_finished" ? (ev.state || "completed") : ev.type.replace("task_", "");
    const label = { completed: "COMPLETADA", failed: "FALLIDA", cancelled: "CANCELADA", blocked: "BLOQUEADA" }[state] || state.toUpperCase();
    const text = `${label}: ${ev.summary || ev.error || "Tarea finalizada."}`;
    // Notificación visual (toast) siempre; burbuja de chat si hay pendiente
    let toast = document.getElementById("agent-toast");
    if (!toast) {
      toast = document.createElement("div");
      toast.id = "agent-toast";
      toast.className = "agent-toast";
      document.body.appendChild(toast);
    }
    toast.textContent = "Yarbis · " + text;
    toast.style.display = "block";
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => { toast.style.display = "none"; }, 8000);
    return text;
  }

  function handleAgentEvent(ev) {
    // Actualizar tarjeta de tarea en el chat (si existe)
    if (ev.task_id && pendingChatTasks.has(ev.task_id)) {
      updateTaskCard(ev.task_id, ev);
    }
    
    // Actualizar estado del holograma según el evento del agente
    if (window.HologramStateManager) {
      const taskState = ev.type === "task_finished" ? (ev.state || "completed") : 
                       ev.type === "task_cancelled" ? "cancelled" :
                       ev.type === "task_error" ? "failed" :
                       ev.type === "planning" ? "planning" :
                       ev.type === "running" ? "running" :
                       ev.type === "verifying" ? "verifying" : null;
      
      if (taskState) {
        window.HologramStateManager.handleAgentTask(taskState, {
          id: ev.task_id,
          name: ev.objective || ev.description || "Tarea",
          progress: ev.progress || 0,
          error: ev.error,
        });
      }
    }
    
    if (ev.type === "task_finished" || ev.type === "task_cancelled" || ev.type === "task_error") {
      if (notifiedTasks.has(ev.task_id)) return; // sin duplicados (p. ej. reconexión)
      notifiedTasks.add(ev.task_id);
      const msgEl = pendingChatTasks.get(ev.task_id);
      const taskState = ev.type === "task_finished" ? (ev.state || "completed") : ev.type.replace("task_", "");
      const text = notifyTask(ev);
      // Hablar el resultado de la tarea una sola vez (solo si es nuevo)
      if (ev.type === "task_finished" && ev.summary && state.voice && state.voice.state !== "disabled" && state.voice.tts_enabled !== false) {
        post("/voice/speak", { text: ev.summary }).catch(() => {});
      }
      if (msgEl && !msgEl.querySelector(".task-card")) {
        // Solo actualizar burbujas simples (sin tarjeta)
        msgEl.className = "msg assistant";
        msgEl.innerHTML = `<div class="who">YARBIS · AGENTE · ${taskState.toUpperCase()}</div><span class="msg-text">${escapeHtml(text)}</span>`;
        attachCopy(msgEl, () => msgEl.querySelector(".msg-text")?.textContent || "");
      }
    }
    if (ev.type === "authorization_requested") {
      pendingAuths.set(ev.auth_id, { task_id: ev.task_id, tool: ev.tool });
      renderAuthPanel();
    }
    if (ev.type === "authorization_approved" || ev.type === "authorization_rejected" || ev.type === "authorization_consumed") {
      pendingAuths.delete(ev.auth_id);
      renderAuthPanel();
    }
  }

  // ---------- Panel de autorizaciones ----------
  async function loadPendingAuths() {
    try {
      const r = await api(`/agent/auth/pending?user_id=${encodeURIComponent(state.memUser || "default")}`);
      (r.pending || []).forEach((p) => pendingAuths.set(p.auth_id, p));
      renderAuthPanel();
    } catch { /* silencioso */ }
  }
  function renderAuthPanel() {
    let panel = document.getElementById("auth-panel");
    if (!panel) {
      panel = document.createElement("div");
      panel.id = "auth-panel";
      panel.className = "auth-panel";
      document.querySelector(".core-stage")?.prepend(panel);
    }
    const items = [...pendingAuths.values()];
    if (!items.length) { panel.innerHTML = ""; panel.style.display = "none"; return; }
    panel.style.display = "block";
    panel.innerHTML = items.map((p) => `
      <div class="auth-item">
        <div class="auth-title">⚠ AUTORIZACIÓN REQUERIDA</div>
        <div class="auth-desc">${escapeHtml(p.description || p.tool)} — expira en ${p.expires_in ?? "?"}s</div>
        <div class="auth-btns">
          <button class="hud-btn hud-btn-primary auth-approve" data-id="${p.auth_id}">APROBAR</button>
          <button class="hud-btn auth-reject" data-id="${p.auth_id}">RECHAZAR</button>
        </div>
      </div>`).join("");
    panel.querySelectorAll(".auth-approve").forEach((b) => b.addEventListener("click", async () => {
      try { await post(`/agent/auth/${b.dataset.id}/approve`, { user_id: state.memUser || "default" }); pendingAuths.delete(b.dataset.id); renderAuthPanel(); }
      catch (e) { alert("Error: " + e.message); }
    }));
    panel.querySelectorAll(".auth-reject").forEach((b) => b.addEventListener("click", async () => {
      try { await post(`/agent/auth/${b.dataset.id}/reject`, { user_id: state.memUser || "default" }); pendingAuths.delete(b.dataset.id); renderAuthPanel(); }
      catch (e) { alert("Error: " + e.message); }
    }));
  }

  async function loadAgentTasks() {
    try {
      const r = await api("/agent/tasks?limit=10");
      renderAgentTasks(r.tasks || []);
    } catch (e) {
      $("agent-tasks").innerHTML = `<div class="tool-item">Error: ${escapeHtml(e.message)}</div>`;
    }
  }
  function renderAgentTasks(tasks) {
    const box = $("agent-tasks");
    box.innerHTML = "";
    if (!tasks.length) { box.innerHTML = '<div class="tool-item">Sin tareas. Define un objetivo y pulsa EJECUTAR.</div>'; return; }
    tasks.forEach((t) => {
      const div = document.createElement("div");
      div.className = "tool-item agent-task state-" + t.state;
      const stepsHtml = (t.steps || []).map((s) => `
        <div class="agent-step st-${s.state}">
          <span class="agent-step-icon">${{ pending: "○", running: "◌", completed: "✓", failed: "✗", blocked: "⊘", cancelled: "■" }[s.state] || "·"}</span>
          <span class="agent-step-desc">${escapeHtml(s.description)}</span>
          <span class="agent-step-tool">${escapeHtml(s.tool)}</span>
          <span class="agent-step-risk risk-${s.risk}">${s.risk}</span>
          ${s.error ? `<span class="agent-step-err">${escapeHtml(s.error)}</span>` : ""}
        </div>`).join("");
      const running = ["planning", "running", "verifying"].includes(t.state);
      div.innerHTML = `
        <div class="tool-head">
          <span class="tool-name">TAREA ${t.id}</span>
          <span class="tool-risk risk-${t.state === "completed" ? "low" : t.state === "failed" ? "high" : "medium"}">${t.state.toUpperCase()}</span>
          ${running ? `<button class="tool-run agent-cancel" data-id="${t.id}">CANCELAR</button>` : ""}
        </div>
        <div class="tool-desc">${escapeHtml(t.objective)}</div>
        <div class="agent-steps">${stepsHtml}</div>
        ${t.summary ? `<div class="tool-result">${escapeHtml(t.summary)}</div>` : ""}
        ${t.error ? `<div class="tool-result" style="border-color:rgba(255,61,110,0.4)">ERROR: ${escapeHtml(t.error)}</div>` : ""}
        ${["completed", "failed"].includes(t.state) ? `<button class="tool-run agent-save-mem" data-id="${t.id}">GUARDAR RESULTADO EN MEMORIA</button>` : ""}`;
      box.appendChild(div);
      const cancelBtn = div.querySelector(".agent-cancel");
      if (cancelBtn) cancelBtn.addEventListener("click", async () => {
        try { await post(`/agent/tasks/${t.id}/cancel`); loadAgentTasks(); }
        catch (e) { alert("Error: " + e.message); }
      });
      const saveBtn = div.querySelector(".agent-save-mem");
      if (saveBtn) saveBtn.addEventListener("click", async () => {
        const key = prompt("Clave del recuerdo (ej. resultado_revision_sistema):", "resultado_tarea_" + t.id);
        if (!key) return;
        const value = prompt("Valor a guardar:", (t.summary || t.objective || "").slice(0, 500));
        if (!value) return;
        try {
          await post(`/agent/tasks/${t.id}/save_memory`, { user_id: state.memUser || "default", key, value, scope: "private" });
          saveBtn.textContent = "✓ GUARDADO EN MEMORIA";
          saveBtn.disabled = true;
        } catch (e) { alert("Error: " + e.message); }
      });
    });
  }
  $("btn-agent-run").addEventListener("click", async () => {
    const obj = $("agent-objective").value.trim();
    if (!obj) return;
    try {
      const r = await post("/agent/run", { user_id: state.memUser || "default", objective: obj });
      $("agent-objective").value = "";
      // Registrar la tarea con tarjeta en el chat (con CANCELAR)
      if (r.task_id && !pendingChatTasks.has(r.task_id)) {
        const el = createTaskCard(r.task_id, "", null);
        pendingChatTasks.set(r.task_id, el);
      }
      loadAgentTasks(); // el SSE se encarga del resto
    } catch (e) { alert("Error: " + e.message); }
  });
  $("agent-objective").addEventListener("keydown", (e) => { if (e.key === "Enter") $("btn-agent-run").click(); });

  // ---------- Historial del CHAT ----------
  async function restoreChatHistory() {
    // Restaurar mensajes persistidos SIN reproducirlos por voz ni reejecutar tareas.
    try {
      const uid = state.memUser || "default";
      const r = await api(`/chat/history?user_id=${encodeURIComponent(uid)}&limit=50`);
      const log = $("chat-log-core");
      if (!log) return;
      log.innerHTML = "";
      (r.messages || []).forEach((m) => {
        if (m.role === "user") addMsg("user", m.content);
        else if (m.role === "assistant") addMsg("assistant", m.content);
      });
    } catch { /* historial no disponible */ }
  }

  // ---------- Saludo ----------
  function greetingText() {
    const h = new Date().getHours();
    const saludo = h < 6 ? "Buenas noches" : h < 12 ? "Buenos días" : h < 20 ? "Buenas tardes" : "Buenas noches";
    return `${saludo}. Yarbis está en línea. Todos los sistemas principales están disponibles. ¿En qué puedo ayudarte?`;
  }
  async function maybeGreet() {
    if (sessionStorage.getItem("jarvis_greeted")) return;
    sessionStorage.setItem("jarvis_greeted", "1");
    try {
      const cfg = await api("/voice/config");
      if (cfg.greeting_enabled === false) return;
      const v = state.voice;
      if (!v || v.available === false || v.state === "disabled") return;
      await post("/voice/speak", { text: greetingText() });
    } catch { /* opcional */ }
  }

  // ---------- Onboarding ----------
  const onboardingState = {
    currentStep: 0,
    totalSteps: 9,
    isRunning: false,
    status: null,
    progress: 0,
    instruction: "",
    error: null,
    results: {},
    captureActive: false,
    captureProgress: 0,
    captureLevel: 0,
  };
  let onboardingStatusRequestInFlight = false;

  function showOnboardingView() {
    // MARK 8 usa .holo-nav-item y .holo-view. No mezclar selectores
    // de la interfaz HUD antigua: eso superponía NÚCLEO y ONBOARDING.
    document.querySelectorAll(".holo-nav-item").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".holo-view").forEach((v) => v.classList.remove("active"));
    document.querySelector('.holo-nav-item[data-view="onboarding"]')?.classList.add("active");
    $("view-onboarding")?.classList.add("active");
  }

  function hideOnboardingView() {
    document.querySelectorAll(".holo-nav-item").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".holo-view").forEach((v) => v.classList.remove("active"));
    document.querySelector('.holo-nav-item[data-view="core"]')?.classList.add("active");
    $("view-core")?.classList.add("active");
  }

  function updateOnboardingUI() {
    const welcome = $("onboarding-welcome");
    const progress = $("onboarding-progress");
    const steps = $("onboarding-steps");
    const content = $("onboarding-content");
    const complete = $("onboarding-complete");

    if (!welcome || !progress || !steps || !content || !complete) return;

    // Mostrar/ocultar secciones según el estado
    if (onboardingState.status === "not_started") {
      welcome.classList.remove("hidden");
      progress.classList.add("hidden");
      steps.classList.add("hidden");
      content.classList.add("hidden");
      complete.classList.add("hidden");
    } else if (["in_progress", "failed", "paused"].includes(onboardingState.status)) {
      welcome.classList.add("hidden");
      progress.classList.remove("hidden");
      steps.classList.remove("hidden");
      content.classList.remove("hidden");
      complete.classList.add("hidden");

      // Actualizar progreso
      const progressFill = $("progress-fill");
      const progressText = $("progress-text");
      if (progressFill) {
        progressFill.style.width = onboardingState.progress + "%";
        progressFill.style.transition = "width 0.5s ease";
      }
      if (progressText) {
        progressText.textContent = Math.round(onboardingState.progress) + "%";
      }

      // Actualizar pasos
      const stepNames = ["Bienvenida", "Identidad", "Micrófono", "Voz", "Calibración", "Wake Word", "Resistencia", "Diagnóstico", "Finalización"];
      document.querySelectorAll(".holo-step-dot").forEach((dot, i) => {
        dot.classList.remove("active", "completed", "failed");
        if (i < onboardingState.currentStep) {
          dot.classList.add("completed");
        } else if (i === onboardingState.currentStep) {
          dot.classList.add("active");
        }
        // Añadir tooltip con nombre del paso
        dot.title = stepNames[i] || `Paso ${i + 1}`;
      });
      
      // Actualizar nombre del paso actual
      const currentStepName = $("current-step-name");
      if (currentStepName) {
        currentStepName.textContent = stepNames[onboardingState.currentStep] || "Procesando...";
      }

      // Actualizar instrucción
      $("onboarding-instruction").textContent = onboardingState.instruction || "Procesando...";

      // Mostrar/ocultar indicadores
      const audioIndicator = $("onboarding-audio-indicator");
      const qualityIndicator = $("onboarding-quality");
      const resultsDiv = $("onboarding-results");
      const errorDiv = $("onboarding-error");

      const currentStepKey = [
        "welcome", "identity", "microphone_setup", "biometric_training",
        "environmental_calibration", "wake_word_setup", "resistance_tests",
        "diagnostics", "completion"
      ][onboardingState.currentStep];
      const audioSteps = ["welcome", "identity", "biometric_training", "microphone_setup", "environmental_calibration", "wake_word_setup", "resistance_tests"];
      const showAudio = onboardingState.isRunning && audioSteps.includes(currentStepKey);
      audioIndicator.classList.toggle("hidden", !showAudio);
      const audioLabel = audioIndicator.querySelector(".holo-audio-label");
      if (audioLabel) {
        const instruction = onboardingState.instruction || "";
        audioLabel.textContent = onboardingState.captureActive
          ? "MICRÓFONO CAPTURANDO..."
          : /^(Procesando|Reconociendo|Analizando)/i.test(instruction)
            ? "PROCESANDO AUDIO..."
            : "PREPARANDO CAPTURA...";
      }
      const captureProgress = $("onboarding-capture-progress");
      const captureLevel = $("onboarding-capture-level");
      if (captureProgress) {
        captureProgress.style.width = Math.round(onboardingState.captureProgress * 100) + "%";
      }
      if (captureLevel) {
        captureLevel.style.width = Math.round(onboardingState.captureLevel * 100) + "%";
      }

      if (onboardingState.results && Object.keys(onboardingState.results).length > 0) {
        qualityIndicator.classList.remove("hidden");
        resultsDiv.classList.remove("hidden");
        renderOnboardingResults();
      } else {
        qualityIndicator.classList.add("hidden");
        resultsDiv.classList.add("hidden");
      }

      if (onboardingState.error) {
        errorDiv.classList.remove("hidden");
        errorDiv.textContent = onboardingState.error;
      } else {
        errorDiv.classList.add("hidden");
      }

      // Mostrar/ocultar botones
      const nextBtn = $("btn-onboarding-next");
      const retryBtn = $("btn-onboarding-retry");
      const cancelBtn = $("btn-onboarding-cancel");

      if (onboardingState.isRunning) {
        nextBtn.classList.add("hidden");
        retryBtn.classList.add("hidden");
        cancelBtn.classList.remove("hidden");
      } else {
        const failedOrPaused = ["failed", "paused"].includes(onboardingState.status);
        nextBtn.classList.toggle("hidden", failedOrPaused);
        retryBtn.classList.toggle("hidden", !(onboardingState.error || failedOrPaused));
        cancelBtn.classList.remove("hidden");
      }
    } else if (onboardingState.status === "completed") {
      welcome.classList.add("hidden");
      progress.classList.add("hidden");
      steps.classList.add("hidden");
      content.classList.add("hidden");
      complete.classList.remove("hidden");

      // Mostrar score final
      const score = onboardingState.results?.overall_score || 0;
      $("completion-score").textContent = `Score general: ${(score * 100).toFixed(0)}%`;
    }
  }

  function renderOnboardingResults() {
    const resultsDiv = $("onboarding-results");
    if (!resultsDiv || !onboardingState.results) return;

    resultsDiv.innerHTML = "";
    const results = onboardingState.results;

    Object.entries(results).forEach(([key, value]) => {
      if (typeof value !== "object" || value === null) return;

      let status = value.status || (
        value.tests_passed === true ? "PASS" :
        value.tests_passed === false ? "FAIL" :
        value.success === true ? "PASS" :
        value.warning === true ? "WARNING" : "INFO"
      );
      let summary = value.message || "";

      if (key === "microphone_test") {
        status = value.rms > 0.01 ? "PASS" : value.rms > 0.005 ? "WARNING" : "FAIL";
        summary = `${value.device_name || "Micrófono"} · RMS ${Number(value.rms || 0).toFixed(3)} · ${Number(value.sample_rate || 0)} Hz`;
      } else if (key === "environmental_calibration") {
        const snr = Number(value.signal_to_noise_ratio || 0);
        status = snr > 5 ? "PASS" : snr > 2 ? "WARNING" : "FAIL";
        summary = `Ruido: ${value.ambient_noise?.level || "s/d"} · Voz: ${value.voice_capture?.quality || "s/d"} · SNR ${snr.toFixed(1)}`;
      } else if (key === "wake_word_setup") {
        status = value.tests_passed === true ? "PASS" : value.status === "UNAVAILABLE" ? "UNAVAILABLE" : "FAIL";
        summary = `${value.successful_detections || 0}/${value.total_attempts || 0} detecciones · ${Math.round(Number(value.detection_rate || 0) * 100)}% · falso positivo: ${value.false_positive ? "sí" : "no"}`;
      } else if (key === "resistance_tests") {
        const names = {
          user_only: "Tu voz",
          user_with_noise: "Tu voz + ruido",
          different_voice: "Voz externa",
          jarvis_speaking: "Eco de JARVIS"
        };
        summary = ["user_only", "user_with_noise", "different_voice", "jarvis_speaking"]
          .filter((name) => value[name] && typeof value[name] === "object")
          .map((name) => {
            const result = value[name];
            const captureLabel = result.captured === false ? "sin captura" :
              result.is_verified ? "reconocida" : "rechazada";
            return `${names[name] || name}: ${captureLabel} (${Number(result.confidence || 0).toFixed(2)})`;
          }).join(" · ");
        const expected = ["user_only", "user_with_noise", "different_voice", "jarvis_speaking"];
        const complete = expected.every((name) => Object.prototype.hasOwnProperty.call(value, name));
        const allCaptured = complete && expected.every(
          (name) => value[name].captured === true
        );
        const pass = allCaptured &&
          value.user_only.is_verified && value.user_with_noise.is_verified &&
          !value.different_voice.is_verified && !value.jarvis_speaking.is_verified;
        status = pass ? "PASS" : "FAIL";
      } else if (!summary) {
        summary = Object.entries(value)
          .filter(([, v]) => ["string", "number", "boolean"].includes(typeof v))
          .map(([name, v]) => `${name.replace(/_/g, " ")}: ${String(v)}`)
          .join(" · ");
      }

      const cssClass = status === "PASS" ? "success" : status === "WARNING" ? "warning" : "error";
      const icon = status === "PASS" ? "✓" : status === "WARNING" || status === "INFO" ? "⚠" : "✗";
      const item = document.createElement("div");
      item.className = "result-item";
      item.innerHTML = `
        <span class="result-label">${escapeHtml(key.replace(/_/g, " "))}</span>
        <span class="result-value ${cssClass}">${icon} ${escapeHtml(status)} — ${escapeHtml(summary)}</span>
      `;
      resultsDiv.appendChild(item);
    });
  }

  async function checkOnboardingStatus({ openIfPending = false } = {}) {
    if (onboardingStatusRequestInFlight) return;
    onboardingStatusRequestInFlight = true;
    try {
      const status = await api("/onboarding/status");
      onboardingState.status = status.status || "not_started";
      const stepNames = [
        "welcome", "identity", "microphone_setup", "biometric_training",
        "environmental_calibration", "wake_word_setup", "resistance_tests",
        "diagnostics", "completion"
      ];
      const stepIndex = stepNames.indexOf(status.current_step);
      if (stepIndex >= 0) onboardingState.currentStep = stepIndex;
      onboardingState.progress = status.progress_percent || 0;
      onboardingState.instruction = status.instruction || onboardingState.instruction;
      onboardingState.isRunning = status.is_running ?? status.status === "in_progress";
      onboardingState.captureActive = !!status.capture_active;
      onboardingState.captureProgress = Math.max(0, Math.min(1, Number(status.capture_progress || 0)));
      onboardingState.captureLevel = Math.max(0, Math.min(1, Number(status.capture_level || 0)));
      if (status.error) onboardingState.error = status.error;
      else if (status.is_running) onboardingState.error = null;
      else if (status.status === "completed") onboardingState.error = null;

      // Solo abrir automáticamente al iniciar. El polling no debe
      // secuestrar la navegación si el usuario cambia al CANAL o NÚCLEO.
      if (openIfPending && status.status !== "completed") showOnboardingView();
      updateOnboardingUI();
    } catch (e) {
      console.error("Error checking onboarding status:", e);
    } finally {
      onboardingStatusRequestInFlight = false;
    }
  }

  async function startOnboarding() {
    let statusPoller = null;
    try {
      onboardingState.isRunning = true;
      statusPoller = setInterval(() => { checkOnboardingStatus(); }, 700);
      onboardingState.status = "in_progress";
      updateOnboardingUI();

      const result = await post("/onboarding/start");
      const payload = result.data?.state || result.data || {};
      onboardingState.results = {
        ...(payload.test_results || {}),
        overall_score: payload.diagnostics?.overall_score ?? 0
      };
      if (result.success) {
        onboardingState.status = payload.status || "completed";
        onboardingState.progress = 100;
        onboardingState.currentStep = onboardingState.totalSteps - 1;
      } else {
        onboardingState.status = payload.status || "failed";
        const stepNames = [
          "welcome", "identity", "microphone_setup", "biometric_training",
          "environmental_calibration", "wake_word_setup", "resistance_tests",
          "diagnostics", "completion"
        ];
        const failedIndex = stepNames.indexOf(payload.current_step);
        if (failedIndex >= 0) onboardingState.currentStep = failedIndex;
        onboardingState.error = result.error || result.message || "El paso necesita revisión";
      }
      updateOnboardingUI();
    } catch (e) {
      onboardingState.status = "failed";
      onboardingState.error = e.message;
      updateOnboardingUI();
    } finally {
      if (statusPoller) clearInterval(statusPoller);
      onboardingState.isRunning = false;
      updateOnboardingUI();
    }
  }

  async function runOnboardingStep(stepName) {
    let statusPoller = null;
    try {
      onboardingState.isRunning = true;
      statusPoller = setInterval(() => { checkOnboardingStatus(); }, 400);
      updateOnboardingUI();

      const result = await post(`/onboarding/step/${stepName}`);
      const payload = result.data?.state || result.data || {};
      onboardingState.results = {
        ...(payload.test_results || onboardingState.results),
        overall_score: payload.diagnostics?.overall_score ?? onboardingState.results.overall_score ?? 0
      };
      const stepNames = [
        "welcome", "identity", "microphone_setup", "biometric_training",
        "environmental_calibration", "wake_word_setup", "resistance_tests",
        "diagnostics", "completion"
      ];
      const stepIndex = stepNames.indexOf(payload.current_step || stepName);
      if (stepIndex >= 0) onboardingState.currentStep = stepIndex;
      const existingResult = onboardingState.results[stepName] || {};
      onboardingState.status = payload.status || (result.success ? "in_progress" : "failed");
      if (result.success) {
        onboardingState.results[stepName] = { ...existingResult, success: true, message: result.message };
        onboardingState.error = null;
      } else {
        onboardingState.results[stepName] = {
          ...existingResult,
          success: false,
          message: result.error || result.message || "Error"
        };
        onboardingState.error = result.error || result.message || "El paso necesita revisión";
      }
    } catch (e) {
      onboardingState.status = "failed";
      onboardingState.error = e.message;
    } finally {
      if (statusPoller) clearInterval(statusPoller);
      onboardingState.isRunning = false;
      updateOnboardingUI();
    }
  }

  async function notifyUserResponse() {
    try {
      await post("/onboarding/user_response");
    } catch (e) {
      console.error("Error notifying user response:", e);
    }
  }

  async function resetOnboarding() {
    try {
      await post("/onboarding/reset");
      onboardingState.status = "not_started";
      onboardingState.currentStep = 0;
      onboardingState.progress = 0;
      onboardingState.results = {};
      onboardingState.error = null;
      updateOnboardingUI();
    } catch (e) {
      alert("Error al reiniciar onboarding: " + e.message);
    }
  }

  // Event listeners para onboarding
  $("btn-onboarding-start")?.addEventListener("click", startOnboarding);
  $("btn-onboarding-next")?.addEventListener("click", () => {
    // Avanzar al siguiente paso
    const nextStep = onboardingState.currentStep + 1;
    if (nextStep < onboardingState.totalSteps) {
      const stepNames = [
        "welcome", "identity", "microphone_setup", "biometric_training",
        "environmental_calibration", "wake_word_setup", "resistance_tests",
        "diagnostics", "completion"
      ];
      runOnboardingStep(stepNames[nextStep]);
    }
  });
  $("btn-onboarding-retry")?.addEventListener("click", () => {
    // Reintentar el paso actual
    const stepNames = [
      "welcome", "identity", "microphone_setup", "biometric_training",
      "environmental_calibration", "wake_word_setup", "resistance_tests",
      "diagnostics", "completion"
    ];
    runOnboardingStep(stepNames[onboardingState.currentStep]);
  });
  $("btn-onboarding-cancel")?.addEventListener("click", async () => {
    if (!confirm("¿Cancelar la configuración de voz? Se detendrá la captura activa.")) return;
    try {
      const result = await post("/onboarding/cancel");
      if (!result.ok) {
        onboardingState.error = result.message || "No había una operación activa que cancelar.";
        await checkOnboardingStatus();
        updateOnboardingUI();
        return;
      }
      onboardingState.isRunning = false;
      onboardingState.status = "paused";
      onboardingState.captureActive = false;
      onboardingState.error = null;
      updateOnboardingUI();
      hideOnboardingView();
    } catch (e) {
      console.error("No se pudo cancelar el onboarding en el backend:", e);
      onboardingState.error = "No se pudo confirmar la cancelación: " + e.message;
      updateOnboardingUI();
      // Mantener abierta la vista: no ocultar una operación que el backend
      // podría seguir ejecutando.
    }
  });
  $("btn-onboarding-finish")?.addEventListener("click", () => {
    hideOnboardingView();
    // Recargar estado de voz
    setTimeout(() => {
      api("/voice/status").then((v) => updateVoice(v)).catch(() => {});
    }, 1000);
  });

  // Verificar estado de onboarding al iniciar; el polling posterior no cambia de vista.
  checkOnboardingStatus({ openIfPending: true });

  // ---------- Arranque ----------
  loadMemories();
  loadDevices();
  restoreChatHistory();
  setTimeout(maybeGreet, 4000);
})();
