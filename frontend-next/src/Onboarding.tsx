import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, ArrowRight, Check, ChevronLeft, CircleDot, LoaderCircle, RefreshCw, ShieldCheck, Volume2, X } from "lucide-react";
import "./Onboarding.css";

type Status = {
  available?: boolean;
  status?: string;
  current_step?: string;
  completed_steps?: string[];
  failed_steps?: string[];
  progress_percent?: number;
  user_name?: string | null;
  is_completed?: boolean;
  waiting_for_user?: boolean;
  is_running?: boolean;
  error?: string;
};
type Result = { success?: boolean; message?: string; error?: string; data?: unknown };
type Props = { onClose: () => void; onComplete: () => void };
const stages = [
  { id: "welcome", title: "Bienvenida", detail: "Conozca el asistente y el funcionamiento de la configuración inicial.", audio: true },
  { id: "identity", title: "Identidad", detail: "Registre cómo desea que JARVIS se dirija a usted.", audio: true },
  { id: "biometric_training", title: "Reconocimiento de voz", detail: "Entrenamiento voluntario para identificar al hablante.", audio: true },
  { id: "microphone_setup", title: "Micrófono", detail: "Inspección y selección de dispositivos de entrada.", audio: true },
  { id: "environmental_calibration", title: "Entorno", detail: "Medición del ruido ambiente con el micrófono.", audio: true },
  { id: "wake_word_setup", title: "Activación", detail: "Pruebas de la palabra de activación JARVIS.", audio: true },
  { id: "resistance_tests", title: "Resistencia", detail: "Pruebas de reconocimiento en distintas condiciones.", audio: true },
  { id: "diagnostics", title: "Diagnóstico", detail: "Revisión del resultado de las etapas anteriores.", audio: true },
  { id: "completion", title: "Finalización", detail: "Resumen de la configuración y transición al núcleo.", audio: true },
] as const;
type StageId = typeof stages[number]["id"];

async function request<T>(path: string, method = "GET"): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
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
  const [selected, setSelected] = useState<StageId>("welcome");
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [acknowledging, setAcknowledging] = useState(false);
  const completed = useMemo(() => new Set(status?.completed_steps ?? []), [status?.completed_steps]);
  const failed = useMemo(() => new Set(status?.failed_steps ?? []), [status?.failed_steps]);
  const nextStage = stages.find(stage => !completed.has(stage.id));
  const allDone = stages.every(stage => completed.has(stage.id));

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
    if (!running) return;
    const timer = window.setInterval(() => {
      request<Status>("/onboarding/status").then(value => setStatus(value)).catch(() => {});
    }, 900);
    return () => window.clearInterval(timer);
  }, [running]);

  const confirmReady = async () => {
    if (acknowledging || !status?.waiting_for_user) return;
    setAcknowledging(true);
    try {
      await request("/onboarding/user_response", "POST");
      setInfo("Confirmación enviada. Escuche la indicación de JARVIS y diga su nombre al comenzar la captura.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "No se pudo confirmar.");
    } finally {
      setAcknowledging(false);
    }
  };

  const executeStep = async () => {
    if (!status?.available || running || status.is_completed) return;
    setRunning(true);
    setError("");
    setInfo("");
    try {
      if (status.status === "failed") throw new Error("La configuración está marcada como fallida. Revísela o reiníciela expresamente.");
      if (status.status === "not_started" || status.status === "paused") {
        const begun = await request<Result>("/onboarding/begin", "POST");
        if (!begun.success) throw new Error(begun.error || begun.message || "No fue posible iniciar.");
      }
      const result = await request<Result>("/onboarding/step/" + selected, "POST");
      const current = await refresh(result.success === true);
      if (!result.success || (current.failed_steps ?? []).includes(selected)) {
        throw new Error(result.error || "Esta etapa no se completó. Revise las indicaciones e inténtelo nuevamente.");
      }
      setInfo("Etapa completada. Puede continuar con la siguiente.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "No se pudo completar la etapa.");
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
  const canExecute = status?.available && !status?.is_completed && !blocked && !running && !loading;

  return <div className="onboard-shell" role="dialog" aria-modal="true" aria-labelledby="onboard-title">
    <div className="onboard-backdrop-grid" aria-hidden="true" />
    <div className="onboard-frame">
      <header className="onboard-header">
        <div className="onboard-mark"><span className="onboard-led" /> J.A.R.V.I.S <small>/ INITIALIZATION PROTOCOL</small></div>
        <button className="onboard-close" type="button" onClick={onClose} disabled={running} title="Entrar a JARVIS sin ejecutar pruebas"><X size={18} /></button>
      </header>
      <div className="onboard-body">
        <aside className="onboard-steps" aria-label="Etapas de configuración">
          <div className="onboard-steps-caption">SECUENCIA / 09</div>
          {stages.map((stage, index) => {
            const done = completed.has(stage.id);
            const isFailed = failed.has(stage.id);
            const locked = Boolean(nextStage && index > stages.findIndex(s => s.id === nextStage.id));
            return <button type="button" key={stage.id}
              className={"onboard-step" + (selected === stage.id ? " current" : "") + (done ? " done" : "")}
              onClick={() => { setSelected(stage.id); setError(""); setInfo(""); }}
              disabled={running || (locked && !done)}
              aria-current={selected === stage.id ? "step" : undefined}>
              <span className="onboard-step-num">{done ? <Check size={14}/> : isFailed ? "!" : String(index + 1).padStart(2,"0")}</span>
              <span>{stage.title}</span>
              {selected === stage.id && <CircleDot size={12} className="onboard-step-active"/>}
            </button>;
          })}
          <div className="onboard-progress-rail">
            <span>PROGRESO GUARDADO</span><strong>{Math.round(status?.progress_percent ?? 0)}%</strong>
            <div className="onboard-progress-track"><div style={{width: Math.min(100, Math.max(0, Number(status?.progress_percent ?? 0))) + "%"}}/></div>
          </div>
        </aside>
        <section className="onboard-main">
          <div className="onboard-breadcrumb">PROTOCOLO DE INICIO <span>/</span> {String(stageIndex).padStart(2,"0")}</div>
          <div className="onboard-emblem" aria-hidden="true"><div className="onboard-emblem-inner"><span>J</span></div><i/><i/></div>
          <div className="onboard-content">
            <p className="onboard-kicker">CONFIGURACIÓN PERSONAL · ETAPA {String(stageIndex).padStart(2,"0")}</p>
            <h1 id="onboard-title">{status?.is_completed ? "Sistema configurado" : stageIndex === 1 ? "Bienvenido a JARVIS." : active.title}</h1>
            <p className="onboard-description">{status?.is_completed
              ? "La configuración inicial ya está completada. Puede entrar al núcleo o reiniciar voluntariamente el asistente de configuración."
              : active.detail}</p>
            {stageIndex === 1 && !status?.is_completed &&
              <p className="onboard-subtext">Esta bienvenida precede a la interfaz principal. Su progreso se conserva aunque cierre la ventana o reinicie JARVIS.</p>}
            {!status?.is_completed && <div className="onboard-safety">
              <Volume2 size={17}/><span>La ejecución de esta etapa puede reproducir la voz de JARVIS{stageIndex > 1 ? " y usar micrófono o dispositivos de audio" : ""}. Solo comienza cuando usted pulse el botón.</span>
            </div>}
            {loading && <div className="onboard-alert"><LoaderCircle size={17} className="onboard-spin"/> Consultando estado guardado…</div>}
            {!!error && <div className="onboard-alert error"><AlertTriangle size={17}/> <span>{error}</span></div>}
            {!!info && !error && <div className="onboard-alert success"><ShieldCheck size={17}/><span>{info}</span></div>}
            {running && status?.waiting_for_user && <div className="onboard-ready-panel">
              <p>JARVIS está esperando su confirmación para continuar con el registro de identidad.</p>
              <button type="button" onClick={confirmReady} disabled={acknowledging}>
                <Check size={16}/> Estoy listo para responder
              </button>
            </div>}
            {!loading && <div className="onboard-actions">
              {status?.is_completed
                ? <button type="button" className="onboard-primary" onClick={onClose}>Entrar al núcleo <ArrowRight size={16}/></button>
                : allDone
                  ? <button type="button" className="onboard-primary" onClick={finish} disabled={running}>{running ? <LoaderCircle size={16} className="onboard-spin"/> : <Check size={16}/>} Confirmar finalización</button>
                  : completed.has(selected)
                    ? <button type="button" className="onboard-primary" onClick={() => setSelected(nextStage?.id ?? "completion")} disabled={running}>Ir a la siguiente etapa <ArrowRight size={16}/></button>
                    : <button type="button" className="onboard-primary" onClick={executeStep} disabled={!canExecute}>
                      {running ? <LoaderCircle size={16} className="onboard-spin"/> : <ArrowRight size={16}/>}
                      {running ? "Ejecutando etapa…" : blocked ? "Complete las etapas anteriores" : "Ejecutar esta etapa"}
                    </button>}
              <button type="button" className="onboard-secondary" onClick={onClose} disabled={running}>Entrar a JARVIS</button>
            </div>}
          </div>
          <div className="onboard-bottom-actions">
            <span><ShieldCheck size={14}/> ESTADO PERSISTENTE / BACKEND LOCAL</span>
            <div>
              <button type="button" onClick={() => {setError("");setInfo("");setLoading(true);refresh().catch(e=>setError(String(e))).finally(()=>setLoading(false));}} disabled={running || loading}><RefreshCw size={13}/> Actualizar</button>
              <button type="button" onClick={reset} disabled={running || loading}><ChevronLeft size={13}/> Reiniciar configuración</button>
            </div>
          </div>
        </section>
      </div>
      <footer className="onboard-footer">JARVIS PERSONAL <span>CONFIGURATION INTERFACE // REACT</span> LOCAL / PRIVADO</footer>
    </div>
  </div>;
}
