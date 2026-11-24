import { useCallback, useEffect, useMemo, useState } from "react";
import { Activity, AlertTriangle, ArrowRight, Check, ChevronLeft, CircleDot, Cpu, Fingerprint, Gauge, LoaderCircle, Mic, Radio, RefreshCw, ShieldCheck, Sparkles, Volume2, Waves, X } from "lucide-react";
import Orb from "./Orb";
import "./Onboarding.css";

type Status = {
  available?: boolean;
  status?: string;
  current_step?: string;
  completed_steps?: string[];
  failed_steps?: string[];
  skipped_steps?: string[];
  progress_percent?: number;
  user_name?: string | null;
  identity_capture?: {transcription?:string;candidate?:string|null;confirmed?:boolean;confirmed_name?:string} | null;
  capture_diagnostics?: {source?:string;phase?:string;device_index?:number|null;rms?:number;peak?:number;samples?:number;valid?:boolean;error?:string;detail?:string};
  training_progress?: {phase?:string;phrase_index?:number;phrase_total?:number;phrase?:string;valid_count?:number;detail?:string;voice_engine?:string;retry_samples_available?:boolean};
  resistance_results?: Record<string, {captured?:boolean;is_verified?:boolean;similarity?:number;threshold?:number;best_match_id?:string;reason?:string;rms?:number;peak?:number;signal?:{seconds?:number;active_seconds?:number;active_fraction?:number;envelope_contrast_db?:number};focused_similarity_diagnostic_only?:number|null}>;
  is_completed?: boolean;
  waiting_for_user?: boolean;
  is_running?: boolean;
  error?: string;
  current_step_progress?: number;
  instruction?: string;
  last_error?: string;
};
type Result = { success?: boolean; in_progress?: boolean; message?: string; error?: string; data?: unknown; profile_updated?: boolean; greeting_spoken?: boolean; greeting_error?: string | null };
type Props = { onClose: () => void; onComplete: () => void };
type Device = { index: number; name: string; stable_id: string; hostapi_name: string; default_samplerate: number };
type Devices = { inputs?: Device[]; outputs?: Device[]; default_input_id?: string | null };
type VoiceConfig = { input_device_id?: string | null; input_device_mode?: string | null };
const stages = [
  { id: "welcome", title: "Bienvenida", detail: "Conozca el asistente y el funcionamiento de la configuración inicial.", audio: true },
  { id: "microphone_setup", title: "Micrófono", detail: "Primero compruebe la entrada de audio seleccionada y hable para verificar la señal. No cambiaremos el micrófono automáticamente.", audio: true },
  { id: "identity", title: "Identidad", detail: "Registre cómo desea que JARVIS se dirija a usted. Si el STT falla, puede escribir su nombre.", audio: true },
  { id: "biometric_training", title: "Reconocimiento de voz", detail: "Entrenamiento voluntario para identificar al hablante.", audio: true },
  { id: "environmental_calibration", title: "Entorno", detail: "Medición del ruido ambiente con el micrófono.", audio: true },
  { id: "wake_word_setup", title: "Activación", detail: "Pruebas de la palabra de activación JARVIS.", audio: true },
  { id: "resistance_tests", title: "Resistencia", detail: "Pruebas de reconocimiento en distintas condiciones.", audio: true },
  { id: "diagnostics", title: "Diagnóstico", detail: "Revisión del resultado de las etapas anteriores.", audio: true },
  { id: "completion", title: "Finalización", detail: "Resumen de la configuración y transición al núcleo.", audio: true },
] as const;
type StageId = typeof stages[number]["id"];

async function request<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  if (!response.ok) {
    let reason = "Error HTTP " + response.status;
    try {
      const body = await response.json();
      reason = String(body?.detail ?? body?.error ?? reason);
    } catch { /* respuesta no JSON */ }
    throw new Error(reason);
  }
  return response.json() as Promise<T>;
}

export default function Onboarding({ onClose, onComplete }: Props) {
  const [status, setStatus] = useState<Status | null>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [trainingJob, setTrainingJob] = useState(false);
  const [selected, setSelected] = useState<StageId>("welcome");
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [acknowledging, setAcknowledging] = useState(false);
  const [audioDevices, setAudioDevices] = useState<Devices | null>(null);
  const [audioConfig, setAudioConfig] = useState<VoiceConfig | null>(null);
  const [micChoice, setMicChoice] = useState("");
  const [micLoading, setMicLoading] = useState(false);
  const [micTesting, setMicTesting] = useState(false);
  const [typedName, setTypedName] = useState("");
  const completed = useMemo(() => new Set(status?.completed_steps ?? []), [status?.completed_steps]);
  const failed = useMemo(() => new Set(status?.failed_steps ?? []), [status?.failed_steps]);
  const skipped = useMemo(() => new Set(status?.skipped_steps ?? []), [status?.skipped_steps]);
  const nextStage = stages.find(stage => !completed.has(stage.id));
  const allDone = stages.every(stage => completed.has(stage.id));
  const stageIcons = [Sparkles, Mic, Fingerprint, Waves, Radio, Activity, ShieldCheck, Gauge, Cpu] as const;
  const riskStages = new Set<StageId>(["biometric_training","microphone_setup","environmental_calibration","wake_word_setup","resistance_tests"]);

  const refresh = useCallback(async (chooseNext = false) => {
    const value = await request<Status>("/onboarding/status");
    setStatus(value);
    if (!value.available) {
      setError("El backend no pudo inicializar el onboarding. Revise el registro del servidor.");
      return value;
    }
    if (chooseNext) {
      const firstPending = stages.find(stage => !(value.completed_steps ?? []).includes(stage.id));
      setSelected(firstPending?.id ?? "completion");
    } else {
      const saved = stages.find(stage => stage.id === value.current_step);
      setSelected(saved?.id ?? "welcome");
    }
    return value;
  }, []);

  useEffect(() => {
    let alive = true;
    request<Status>("/onboarding/status")
      .then(value => {
        if (!alive) return;
        setStatus(value);
        if (!value.available) setError("El onboarding no está disponible en el backend.");
        const next = stages.find(stage => !(value.completed_steps ?? []).includes(stage.id));
        const saved = stages.find(stage => stage.id === value.current_step);
        setSelected(next?.id ?? saved?.id ?? "welcome");
      })
      .catch(e => { if (alive) setError(e instanceof Error ? e.message : "No se puede consultar el onboarding."); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    const candidate = status?.identity_capture?.candidate;
    if (candidate && !status?.identity_capture?.confirmed) {
      // Propuesta de Whisper, nunca identidad confirmada sin pulsar el botón.
      setTypedName(current => current || candidate);
    }
  }, [status?.identity_capture?.candidate, status?.identity_capture?.confirmed]);

  useEffect(() => {
    if (!running) return;
    let missed = 0;
    const timer = window.setInterval(() => {
      request<Status>("/onboarding/status").then(value => {
        missed = 0;
        setStatus(value);
      }).catch(() => {
        // Un POST largo ya no debe perder cinco grabaciones. Si también
        // falla el estado reiteradamente, informar caída del backend.
        if (trainingJob && ++missed >= 8) {
          setTrainingJob(false);
          setRunning(false);
          setError("Se perdió la comunicación con JARVIS durante el registro biométrico. Compruebe el backend; no reinicie ni repita las cinco frases antes de consultar el estado.");
        }
      });
    }, 600);
    return () => window.clearInterval(timer);
  }, [running, trainingJob]);

  useEffect(() => {
    if (!trainingJob || !status) return;
    if ((status.completed_steps || []).includes("biometric_training")) {
      setTrainingJob(false);
      setRunning(false);
      setInfo("Las cinco muestras fueron inscritas correctamente. Puede continuar.");
      void refresh(true);
    } else if (
      (status.failed_steps || []).includes("biometric_training")
      && status.is_running === false
    ) {
      setTrainingJob(false);
      setRunning(false);
      setError(status.last_error || "El registro de voz falló. Revise el error de SpeechBrain.");
    }
  }, [trainingJob, status, refresh]);

  useEffect(() => {
    if (selected !== "microphone_setup") return;
    let active = true;
    setMicLoading(true);
    Promise.all([
      request<Devices>("/voice/devices"),
      request<VoiceConfig>("/voice/config"),
    ]).then(([devices, config]) => {
      if (!active) return;
      setAudioDevices(devices);
      setAudioConfig(config);
      setMicChoice(config.input_device_mode === "auto" ? "auto" : config.input_device_mode === "system" ? "system" : (config.input_device_id || "auto"));
    }).catch(e => { if (active) setError(e instanceof Error ? e.message : "No se pudieron listar dispositivos."); })
      .finally(() => { if (active) setMicLoading(false); });
    return () => { active = false; };
  }, [selected]);

  const applyMicrophone = async () => {
    if (running || !micChoice || micLoading) return;
    if (!window.confirm("¿Utilizar este micrófono para JARVIS? Este cambio actualiza el dispositivo de entrada guardado, sin modificar la voz ni ejecutar calibraciones desde el onboarding.")) return;
    setMicLoading(true); setError(""); setInfo("");
    try {
      const result = await request<{ok:boolean;warnings?:string[]}>("/voice/config", "POST", {input_device:micChoice});
      if (!result.ok) throw new Error("El backend rechazó el micrófono.");
      const updated = await request<VoiceConfig>("/voice/config");
      setAudioConfig(updated);
      setInfo("Micrófono aplicado a JARVIS. " + (result.warnings?.join(" ") || "Puede ejecutar su prueba."));
    } catch (e) {
      setError(e instanceof Error ? e.message : "No se pudo cambiar el micrófono.");
    } finally { setMicLoading(false); }
  };

  const testSelectedMicrophone = async () => {
    if (running || micLoading || micTesting) return;
    setMicTesting(true); setError(""); setInfo("Hable con normalidad. La grabación de prueba se inicia ahora durante tres segundos.");
    try {
      const result = await request<{ok:boolean;rms:number;peak:number;heard:boolean;device_index:number|null}>("/voice/test/mic?duration_s=3", "POST");
      if (!result.ok) throw new Error("No se pudo comprobar el dispositivo.");
      if (!result.heard) {
        setError("El micrófono respondió, pero no se detectó voz suficiente. RMS "+result.rms+", pico "+result.peak+". Compruebe el dispositivo elegido.");
      } else {
        setInfo("Micrófono comprobado. RMS "+result.rms+", pico "+result.peak+". No se cambió ninguna configuración.");
      }
    } catch (e) { setError(e instanceof Error ? e.message : "Falló la prueba de micrófono."); }
    finally { setMicTesting(false); }
  };

  const saveTypedIdentity = async () => {
    const name = typedName.trim();
    if (name.length < 2 || name.length > 80 || running || blocked || status?.status === "failed") return;
    setRunning(true); setError(""); setInfo("");
    try {
      if (status?.status === "not_started" || status?.status === "paused") {
        await request("/onboarding/begin", "POST");
      }
      const result = await request<Result>("/onboarding/identity/text", "POST", {name});
      if (!result.success) throw new Error(result.error || "No se pudo guardar su nombre.");
      await refresh(true);
      if (result.greeting_spoken) {
        setInfo("Nombre confirmado: " + name + ". JARVIS ya lo ha pronunciado y lo utilizará en las conversaciones. No se ha registrado biometría.");
      } else {
        setError("Nombre " + name + " guardado correctamente, pero JARVIS no pudo pronunciarlo: " + (result.greeting_error || "el motor de salida no confirmó audio") + ". Puede continuar sin borrar su identidad y revisar la voz antes del entrenamiento.");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "No se pudo registrar su identidad.");
    } finally { setRunning(false); }
  };

  const confirmReady = async () => {
    if (acknowledging || !status?.waiting_for_user) return;
    setAcknowledging(true);
    setInfo("Preparando el micrófono. Espere a que aparezca GRABANDO antes de decir su nombre.");
    try {
      await request("/onboarding/user_response", "POST");
    } catch (e) {
      setError(e instanceof Error ? e.message : "No se pudo confirmar.");
    } finally {
      setAcknowledging(false);
    }
  };

  const recover = async () => {
    if (!status?.available || running || status.status !== "failed") return;
    setRunning(true);
    setError("");
    setInfo("");
    try {
      const result = await request<Result>("/onboarding/recover", "POST");
      if (!result.success) throw new Error(result.error || "No se pudo recuperar el progreso.");
      await refresh(true);
      setInfo("Progreso recuperado. Los pasos realizados y los ajustes de voz permanecen guardados.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "No se pudo reanudar la configuración.");
    } finally {
      setRunning(false);
    }
  };

  const executeStep = async () => {
    if (!status?.available || running || status.is_completed) return;
    let startedBackground = false;
    setRunning(true);
    setError("");
    setInfo("");
    try {
      if (status.status === "failed") throw new Error("La configuración está marcada como fallida. Revísela o reiníciela expresamente.");
      if (status.status === "not_started" || status.status === "paused") {
        const begun = await request<Result>("/onboarding/begin", "POST");
        if (!begun.success) throw new Error(begun.error || begun.message || "No fue posible iniciar.");
      }
      const result = await request<Result>(
        "/onboarding/step/" + selected
          + (selected === "biometric_training" ? "?background=true" : ""),
        "POST",
      );
      if (selected === "biometric_training" && result.in_progress) {
        startedBackground = true;
        setTrainingJob(true);
        setInfo("JARVIS está realizando el entrenamiento y registrará su voz al terminar las cinco frases. La ventana seguirá mostrando el progreso.");
        return;
      }
      const current = await refresh(result.success === true);
      if (selected === "identity" && result.error === "identity_confirmation_required") {
        const proposed = current.identity_capture?.candidate;
        if (proposed) setTypedName(value => value || proposed);
        setInfo("JARVIS reconoció un nombre, pero necesita su confirmación. Revise el nombre en pantalla, corríjalo si corresponde y pulse «Confirmar nombre».");
        return;
      }
      if (!result.success || (current.failed_steps ?? []).includes(selected)) {
        throw new Error(result.error || "Esta etapa no se completó. Revise las indicaciones e inténtelo nuevamente.");
      }
      setInfo("Etapa completada. Puede continuar con la siguiente.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "No se pudo completar la etapa.");
    } finally {
      if (!startedBackground) setRunning(false);
    }
  };

  const skipStep = async () => {
    if (!status?.available || running || status.is_completed || blocked || selected === "welcome" || selected === "completion") return;
    if (!window.confirm("¿Omitir esta etapa sin realizar sus pruebas? Se conservarán las configuraciones existentes y la etapa quedará registrada como OMITIDA, no verificada.")) return;
    setRunning(true);
    setError("");
    setInfo("");
    try {
      if (status.status === "not_started" || status.status === "paused") {
        const begun = await request<Result>("/onboarding/begin", "POST");
        if (!begun.success) throw new Error(begun.error || "No se pudo iniciar la configuración.");
      }
      const result = await request<Result>("/onboarding/skip/" + selected, "POST");
      if (!result.success) throw new Error(result.error || "No se pudo omitir esta etapa.");
      await refresh(true);
      setInfo("Etapa omitida sin cambiar su configuración actual.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "No se pudo omitir la etapa.");
    } finally {
      setRunning(false);
    }
  };

  const finish = async () => {
    if (running || !status?.available || !allDone) return;
    setRunning(true);
    setError("");
    try {
      const result = await request<Result>("/onboarding/finish", "POST");
      if (!result.success) throw new Error(result.error || result.message || "No se pudo finalizar.");
      const finalState = await refresh();
      if (!finalState.is_completed) throw new Error("El backend no confirmó la finalización.");
      onComplete();
    } catch (e) {
      setError(e instanceof Error ? e.message : "No se pudo finalizar.");
    } finally {
      setRunning(false);
    }
  };

  const reset = async () => {
    if (running || !window.confirm("¿Reiniciar el progreso del onboarding? Esto elimina el registro de sus etapas completadas, pero no la configuración general de voz.")) return;
    setRunning(true);
    setError("");
    try {
      await request("/onboarding/reset", "POST");
      await refresh(true);
      setInfo("Progreso reiniciado. Ninguna prueba se ejecutará automáticamente.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "No se pudo reiniciar el progreso.");
    } finally {
      setRunning(false);
    }
  };

  const active = stages.find(stage => stage.id === selected) ?? stages[0];
  const stageIndex = stages.findIndex(stage => stage.id === active.id) + 1;
  const blocked = Boolean(nextStage && nextStage.id !== selected && !completed.has(selected));
  const canExecute = status?.available && status?.status !== "failed" && !status?.is_completed && !blocked && !running && !micTesting && !loading;

  return <div className="onboard-shell" role="dialog" aria-modal="true" aria-labelledby="onboard-title">
    <div className="onboard-backdrop-grid" aria-hidden="true" />
    <div className="onboard-frame">
      <header className="onboard-header">
        <div className="onboard-mark"><span className="onboard-led" /><span>J.A.R.V.I.S</span><small>/ PERSONAL INITIALIZATION</small></div>
        <div className="onboard-header-actions"><span className="onboard-version"><span/> INTERFAZ REACT · NÚCLEO ACTIVO</span><button className="onboard-close" type="button" onClick={onClose} disabled={running} title="Volver al núcleo sin ejecutar pruebas" aria-label="Cerrar onboarding"><X size={18} /></button></div>
      </header>
      <div className="onboard-body">
        <aside className="onboard-steps" aria-label="Etapas de configuración">
          <div className="onboard-steps-caption">PROTOCOLO DE ARRANQUE <span>01 — 09</span></div>
          <div className="onboard-steps-intro">Una sola configuración. Su sistema conserva cada avance.</div>
          {stages.map((stage, index) => {
            const done = completed.has(stage.id);
            const isFailed = failed.has(stage.id);
            const locked = Boolean(nextStage && index > stages.findIndex(s => s.id === nextStage.id));
            return <button type="button" key={stage.id}
              className={"onboard-step" + (selected === stage.id ? " current" : "") + (done ? " done" : "") + (skipped.has(stage.id) ? " skipped" : "")}
              onClick={() => { setSelected(stage.id); setError(""); setInfo(""); }}
              disabled={running || (locked && !done)}
              aria-current={selected === stage.id ? "step" : undefined}>
              <span className="onboard-step-num">{skipped.has(stage.id) ? "—" : done ? <Check size={14}/> : isFailed ? "!" : String(index + 1).padStart(2,"0")}</span>
              <span className="onboard-step-label"><span>{stage.title}</span><small>{skipped.has(stage.id) ? "OMITIDO" : done ? "VERIFICADO" : selected===stage.id ? "MÓDULO ACTIVO" : isFailed ? "REVISIÓN REQUERIDA" : "EN ESPERA"}</small></span>
              {selected === stage.id && <CircleDot size={12} className="onboard-step-active"/>}
            </button>;
          })}
          <div className="onboard-progress-rail">
            <span>PROGRESO GUARDADO</span><strong>{Math.round(status?.progress_percent ?? 0)}%</strong>
            <div className="onboard-progress-track"><div style={{width: Math.min(100, Math.max(0, Number(status?.progress_percent ?? 0))) + "%"}}/></div>
          </div>
        </aside>
        <section className="onboard-main">
          <div className="onboard-breadcrumb"><span>JARVIS / SETUP</span><span>/</span> PROTOCOLO {String(stageIndex).padStart(2,"0")} <span className="onboard-breadcrumb-status">{running ? "· PROCESANDO" : "· SISTEMA PREPARADO"}</span></div>
          <div className="onboard-visual">
            <div className="onboard-hud-axis top"><span>INTELLIGENCE CORE</span><span>J.A.R.V.I.S / 0{stageIndex}</span></div>
            <div className={"onboard-reactor" + (running ? " running" : "")} aria-hidden="true">
              <div className="onboard-reactor-sweep"/>
              <div className="onboard-reactor-ring r1"/>
              <div className="onboard-reactor-ring r2"/>
              <div className="onboard-reactor-ring r3"/>
              <div className="onboard-reactor-canvas"><Orb state={running ? "thinking" : "standby"} amplitude={running ? 0.24 : 0.04} luminosity={1.72}/></div>
              <div className="onboard-reactor-node n1"/><div className="onboard-reactor-node n2"/>
            </div>
            <div className="onboard-hud-axis bottom"><span><i/> CORE SYNC {running ? "IN PROGRESS" : "READY"}</span><span>{Math.round(status?.progress_percent ?? 0)}% // CONFIGURATION</span></div>
          </div>
          <div className="onboard-content">
            <p className="onboard-kicker"><span className="onboard-kicker-icon">{(() => {const Icon = stageIcons[stageIndex - 1]; return <Icon size={13}/>})()}</span> CONFIGURACIÓN PERSONAL · ETAPA {String(stageIndex).padStart(2,"0")}</p>
            <h1 id="onboard-title">{status?.is_completed ? "Sistema configurado" : stageIndex === 1 ? "Bienvenido a JARVIS." : active.title}</h1>
            <p className="onboard-description">{status?.is_completed
              ? "La configuración inicial ya está completada. Puede entrar al núcleo o reiniciar voluntariamente el asistente de configuración."
              : active.detail}</p>
            {stageIndex === 1 && !status?.is_completed &&
              <p className="onboard-subtext">No necesita configurar todo de nuevo. JARVIS consultará sus preferencias guardadas y solo realizará acciones cuando usted lo autorice.</p>}
            <div className="onboard-status-strip" aria-label="Estado de la configuración">
              <span><ShieldCheck size={13}/> PERFIL LOCAL</span>
              <span><Activity size={13}/> {completed.size}/{stages.length} ETAPAS RESUELTAS</span>
              <span><Cpu size={13}/> {status?.user_name ? "IDENTIDAD: "+status.user_name : "IDENTIDAD PENDIENTE"}</span>
            </div>
            {selected === "microphone_setup" && !status?.is_completed && <div className="onboard-device-panel">
              <div className="onboard-device-heading"><Mic size={15}/><strong>DISPOSITIVOS DE ENTRADA DETECTADOS</strong><span>{micLoading ? "CONSULTANDO" : audioDevices?.inputs?.length ?? 0} MICRÓFONOS</span></div>
              <p>JARVIS usa automáticamente la entrada predeterminada del sistema, sin preferir fabricantes. Puede escoger otro micrófono cuando lo necesite. La prueba confirma que llega señal y no modifica la voz ni el historial.</p>
              <div className="onboard-device-controls">
                <select aria-label="Micrófono para JARVIS" value={micChoice} onChange={e => setMicChoice(e.target.value)} disabled={micLoading||running}>
                  <option value="" disabled>Seleccione un micrófono</option>
                  <option value="system">Predeterminado de Windows</option>
                  <option value="auto">Automático (predeterminado del sistema y recuperación)</option>
                  {(audioDevices?.inputs ?? []).map(d => <option key={d.stable_id} value={d.stable_id}>{d.name} · {d.hostapi_name} · {Math.round(d.default_samplerate)} Hz</option>)}
                </select>
                <button type="button" onClick={applyMicrophone} disabled={micLoading||micTesting||running||!micChoice||micChoice === (audioConfig?.input_device_mode === "auto" ? "auto" : audioConfig?.input_device_mode === "system" ? "system" : (audioConfig?.input_device_id || "auto"))}>Aplicar elección</button>
              </div>
              <div className="onboard-device-test">
                <button type="button" onClick={testSelectedMicrophone} disabled={micLoading||running||micTesting}>
                  {micTesting ? "Capturando señal…" : "Comprobar señal de la entrada activa (3 s)"}
                </button>
                <small>Prueba independiente: funciona aunque esta etapa figure completada anteriormente. Hable al pulsar. No guarda audio ni borra el progreso.</small>
              </div>
              <small>El cambio solo se guardará si pulsa «Aplicar elección». La prueba del paso se ejecuta por separado y no recalibra AEC.</small>
            </div>}
            {selected === "biometric_training" && status?.training_progress && status.training_progress.phrase_index !== undefined && status.training_progress.phrase_index > 0 && <div className="onboard-device-panel" role="status" aria-live="polite">
              <div className="onboard-device-heading"><Mic size={15}/><strong>ENTRENAMIENTO · FRASE {status.training_progress.phrase_index} DE {status.training_progress.phrase_total ?? 5}</strong></div>
              <p>{status.user_name ? status.user_name + ", " : ""}{status.training_progress.phase === "speaking"
                ? "escuche a JARVIS antes de hablar."
                : status.training_progress.phase === "recording"
                  ? "GRABANDO · Repita ahora la frase durante cinco segundos."
                  : status.training_progress.phase === "captured"
                    ? "Frase recibida. Preparando la siguiente."
                    : status.training_progress.phase === "enrolling"
                      ? "Registrando las muestras recibidas."
                      : status.training_progress.phase === "error"
                        ? "La etapa se detuvo para evitar grabar a ciegas."
                        : "Estado del entrenamiento."}</p>
              <p><strong>«{status.training_progress.phrase || "Esperando frase"}»</strong></p>
              <small>Muestras recibidas: {status.training_progress.valid_count ?? 0} / 5{status.training_progress.voice_engine ? " · Voz utilizada: " + status.training_progress.voice_engine : ""}</small>
              {status.training_progress.retry_samples_available && <p>Las cinco grabaciones están conservadas temporalmente en la memoria de JARVIS. Si falla la inscripción, pulse «Ejecutar esta etapa» para reintentar solamente el registro, sin volver a grabar.</p>}
              {status.training_progress.detail && <div className="onboard-alert error" role="alert"><AlertTriangle size={17}/>{status.training_progress.detail}</div>}
            </div>}
            {selected === "resistance_tests" && status?.resistance_results && Object.keys(status.resistance_results).length > 0 && <div className="onboard-device-panel" role="status">
              <div className="onboard-device-heading"><ShieldCheck size={15}/><strong>RESULTADO DE VERIFICACIÓN DE VOZ</strong></div>
              {Object.entries(status.resistance_results).map(([key, sample]) =>
                <p key={key}><strong>{key === "sample_1" ? "Muestra 1" : key === "sample_2" ? "Muestra 2" : key}</strong>{" · "}
                  {sample.captured === false ? "Sin audio válido: " + (sample.reason ?? "no detectado")
                    : sample.similarity != null && sample.threshold != null
                      ? "Similitud " + sample.similarity.toFixed(3) + " / umbral " + sample.threshold.toFixed(3)
                        + " · " + (sample.is_verified ? "Identidad confirmada" : "No confirmada")
                      : sample.is_verified ? "Identidad confirmada" : "No confirmada"}
                  {sample.signal && <small> · Variación de señal: {sample.signal.active_seconds?.toFixed(2) ?? "?"} s de {sample.signal.seconds?.toFixed(2) ?? "?"} s (estimación por energía; no identifica voz)</small>}
                  {sample.focused_similarity_diagnostic_only != null && <small> · Similitud de recorte experimental: {sample.focused_similarity_diagnostic_only.toFixed(3)} (solo diagnóstico; no autoriza identidad)</small>}
                </p>
              )}
              <small>Estas cifras no son grabaciones de voz. El perfil biométrico original permanece guardado y no se modifica en esta prueba.</small>
            </div>}
            {selected === "identity" && running && status?.capture_diagnostics?.phase === "recording" && <div className="onboard-alert onboard-recording" role="status" aria-live="assertive"><Mic size={18}/><strong>● GRABANDO · DIGA SU NOMBRE AHORA</strong></div>}
            {selected === "identity" && status?.capture_diagnostics?.error && <div className="onboard-alert error" role="status">
              <AlertTriangle size={17}/>
              <span>
                Diagnóstico de micrófono: {status.capture_diagnostics.source || "sin fuente"} ·
                dispositivo {status.capture_diagnostics.device_index ?? "Windows"} ·
                RMS {status.capture_diagnostics.rms ?? "sin audio"} ·
                pico {status.capture_diagnostics.peak ?? "sin audio"}.
                {status.capture_diagnostics.detail && " " + status.capture_diagnostics.detail}
              </span>
            </div>}
            {selected === "identity" && <div className="onboard-device-panel">
              <div className="onboard-device-heading"><ShieldCheck size={15}/><strong>CONFIRMACIÓN DE IDENTIDAD</strong></div>
              {status?.user_name && <p>Nombre guardado actualmente: <strong>{status.user_name}</strong>. Puede corregirlo aquí sin reiniciar el resto de la configuración.</p>}
              {status?.identity_capture && !status.identity_capture.confirmed && <p>
                Reconocimiento anterior: «{status.identity_capture.transcription||"Sin transcripción"}».
                {status.identity_capture.candidate ? " Propuesta: "+status.identity_capture.candidate+"." : " No fue reconocido un nombre fiable."}
                {" "}No se guardará hasta que usted lo confirme.
              </p>}
              <p>Escriba y confirme el nombre con el que JARVIS debe dirigirse a usted. No implica registro biométrico.</p>
              <div className="onboard-device-controls">
                <input type="text" maxLength={80} value={typedName} placeholder="Escriba aquí su nombre correcto" onChange={e=>setTypedName(e.target.value)} disabled={running}/>
                <button type="button" onClick={saveTypedIdentity} disabled={running||blocked||typedName.trim().length<2||status?.status==="failed"}>{completed.has("identity")?"Corregir nombre":"Confirmar nombre"}</button>
              </div>
            </div>}
            {!status?.is_completed && <div className="onboard-safety">
              <Volume2 size={17}/><span>{riskStages.has(selected)
                ? "Esta etapa usa dispositivos de audio y puede capturar su voz. Solo comenzará al pulsar «Ejecutar esta etapa»."
                : "El onboarding no modifica dispositivos al abrirse. Esta etapa puede reproducir la voz de JARVIS solamente al ejecutarla."}</span>
            </div>}
            {(running || (selected === "biometric_training" && failed.has("biometric_training"))) && status?.instruction && <div className="onboard-live" role="status" aria-live="polite">
              <span><Radio size={13}/> INSTRUCCIÓN EN CURSO</span>
              <p>{status.instruction}</p>
              {status.waiting_for_user && <button type="button" onClick={confirmReady} disabled={acknowledging}>Empezar grabación de nombre (7 s) <Mic size={14}/></button>}
            </div>}
            {status?.status === "failed" && <div className="onboard-alert onboard-recover-note" role="status">
              <ShieldCheck size={17}/><span>JARVIS conserva {completed.size} etapas de una configuración anterior que se interrumpió. Puede recuperarlas sin reiniciar el asistente ni volver a calibrar sus dispositivos.</span>
            </div>}
            {loading && <div className="onboard-alert"><LoaderCircle size={17} className="onboard-spin"/> Consultando estado guardado…</div>}
            {!!error && <div className="onboard-alert error" role="alert"><AlertTriangle size={17}/> <span>{error}</span></div>}
            {!error && status?.last_error && (running || failed.has(selected)) && <div className="onboard-alert error" role="alert"><AlertTriangle size={17}/> <span>{status.last_error}</span></div>}
            {!!info && !error && <div className="onboard-alert success"><ShieldCheck size={17}/><span>{info}</span></div>}
            {running && status?.waiting_for_user && !status.instruction && <div className="onboard-ready-panel">
              <p>JARVIS está esperando su confirmación para continuar con el registro de identidad.</p>
              <button type="button" onClick={confirmReady} disabled={acknowledging}>
                <Mic size={16}/> Empezar grabación de nombre (7 s)
              </button>
            </div>}
            {!loading && <div className="onboard-actions">
              {status?.is_completed
                ? <button type="button" className="onboard-primary" onClick={onClose}>Entrar al núcleo <ArrowRight size={16}/></button>
                : status?.status === "failed"
                  ? <button type="button" className="onboard-primary" onClick={recover} disabled={running}>{running ? <LoaderCircle size={16} className="onboard-spin"/> : <RefreshCw size={16}/>} Recuperar progreso guardado</button>
                : allDone
                  ? <button type="button" className="onboard-primary" onClick={finish} disabled={running}>{running ? <LoaderCircle size={16} className="onboard-spin"/> : <Check size={16}/>} Confirmar finalización</button>
                  : completed.has(selected)
                    ? <button type="button" className="onboard-primary" onClick={() => setSelected(nextStage?.id ?? "completion")} disabled={running}>Ir a la siguiente etapa <ArrowRight size={16}/></button>
                    : <button type="button" className="onboard-primary" onClick={executeStep} disabled={!canExecute}>
                      {running ? <LoaderCircle size={16} className="onboard-spin"/> : <ArrowRight size={16}/>}
                      {running ? "Ejecutando etapa…" : blocked ? "Complete las etapas anteriores" : "Ejecutar esta etapa"}
                    </button>}
              {!status?.is_completed && status?.status !== "failed" && !allDone && !completed.has(selected) && !blocked && selected !== "welcome" && selected !== "completion" &&
                <button type="button" className="onboard-omit" onClick={skipStep} disabled={running}>Omitir sin modificar ajustes</button>}
              <button type="button" className="onboard-secondary" onClick={onClose} disabled={running}>Entrar a JARVIS</button>
            </div>}
          </div>
          <div className="onboard-bottom-actions">
            <span><ShieldCheck size={14}/> CONFIGURACIÓN PERSISTENTE · SIN CAMBIOS AUTOMÁTICOS</span>
            <div>
              <button type="button" onClick={() => {setError("");setInfo("");setLoading(true);refresh().catch(e=>setError(String(e))).finally(()=>setLoading(false));}} disabled={running || loading}><RefreshCw size={13}/> Actualizar</button>
              <button type="button" onClick={reset} disabled={running || loading}><ChevronLeft size={13}/> Reiniciar configuración</button>
            </div>
          </div>
        </section>
      </div>
      <footer className="onboard-footer"><span>JARVIS PERSONAL · INITIALIZATION INTERFACE</span><span>POWERED BY REACT / WEBGL</span><span>LOCAL · PRIVADO</span></footer>
    </div>
  </div>;
}
