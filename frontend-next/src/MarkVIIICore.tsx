import { useMemo, type ReactNode, type CSSProperties } from "react";
import { Activity, AudioLines, Cpu, Globe2, Mic, Pause, Play, Radio, ShieldCheck, Volume2, Waves } from "lucide-react";
import Orb from "./Orb";
import "./mark-viii.css";

type Props = {
  state: string;
  amplitude: number;
  micLevel: number;
  provider: string;
  ttsProvider: string;
  connected: boolean;
  voiceAvailable: boolean;
  listening: boolean;
  showChat: boolean;
  onToggleVoice: () => void;
  onPushToTalk: () => void;
  onToggleChat: () => void;
  onOpenOnboarding: () => void;
  children?: ReactNode;
};

const stateLabels: Record<string, string> = {
  standby: "EN ESPERA", idle: "EN ESPERA", disabled: "VOZ DESACTIVADA",
  listening: "ESCUCHANDO", processing: "TRANSCRIBIENDO", thinking: "PROCESANDO",
  searching: "INVESTIGANDO", executing: "EJECUTANDO", speaking: "HABLANDO",
  interrupted: "INTERRUMPIDO", error: "ANOMALÍA", reconnecting: "RECONECTANDO",
};
const clamp = (n: number) => Number.isFinite(n) ? Math.max(0, Math.min(1, n)) : 0;

export default function MarkVIIICore({
  state, amplitude, micLevel, provider, ttsProvider, connected, voiceAvailable,
  listening, showChat, onToggleVoice, onPushToTalk, onToggleChat, onOpenOnboarding, children,
}: Props) {
  const speaking = state === "speaking";
  const hearing = state === "listening";
  const level = clamp(speaking ? amplitude : hearing ? micLevel : 0);
  const activity = clamp(level * 1.3);
  const bars = useMemo(() => Array.from({ length: 38 }, (_, i) => {
    // Posiciones deterministas: amplitud 0 produce una línea, no voz simulada.
    return 0.25 + Math.abs(Math.sin(i * 1.71) * Math.cos(i * 0.79)) * 0.75;
  }), []);
  const label = stateLabels[state] || state.toUpperCase();

  return <div className={"m8-screen m8-state-" + state + (showChat ? " m8-chat-open" : "")}
    style={{ "--m8-energy": activity, "--m8-voice": level } as CSSProperties}>
    <div className="m8-nebula" aria-hidden="true" />
    <div className="m8-top-caption">
      <div><span className="m8-line-glow" /><span className="m8-superlabel">J.A.R.V.I.S</span><small>PERSONAL INTELLIGENCE SYSTEM</small></div>
      <div className="m8-revision">NÚCLEO <i/> <strong>MARK VIII</strong><button className="m8-onboarding-shortcut" onClick={onOpenOnboarding}>CONFIGURACIÓN INICIAL</button></div>
    </div>

    <div className="m8-center">
      <div className="m8-reactor" aria-label={"Núcleo JARVIS: " + label} role="img">
        <div className="m8-orbit m8-orbit-a" aria-hidden="true" />
        <div className="m8-orbit m8-orbit-b" aria-hidden="true" />
        <div className="m8-orbit m8-orbit-c" aria-hidden="true" />
        <div className="m8-outer-dial" aria-hidden="true" />
        <div className="m8-outer-dial m8-outer-dial-b" aria-hidden="true" />
        <div className="m8-reactor-body" aria-hidden="true">
          <div className="m8-metal-band">
            <div className="m8-rim-studs">
              {Array.from({ length: 32 }, (_, i) => <span key={i} style={{ transform: "rotate(" + i * 11.25 + "deg) translateY(-46.5%)" }} />)}
            </div>
          </div>
          <div className="m8-ring m8-ring-one" />
          <div className="m8-ring m8-ring-two" />
          <div className="m8-ring m8-ring-three" />
          <div className="m8-core-glass">
            <div className="m8-orb-canvas"><Orb state={state} amplitude={level} luminosity={2.12} transparent /></div>
            <div className="m8-core-reflection" />
          </div>
          <div className="m8-pylon m8-pylon-top"><span /></div>
          <div className="m8-pylon m8-pylon-right"><span /></div>
          <div className="m8-pylon m8-pylon-bottom"><span /></div>
          <div className="m8-pylon m8-pylon-left"><span /></div>
        </div>
        <div className="m8-ripple m8-ripple-one" />
        <div className="m8-ripple m8-ripple-two" />
        <div className="m8-reaction-halo" />
      </div>
      <div className="m8-reactor-floor" aria-hidden="true"><span/><span/><span/></div>
    </div>

    <aside className="m8-left-hud" aria-label="Estados de JARVIS">
      <div className="m8-hud-title"><span>PROTOCOLO DE VOZ</span><i /></div>
      {[
        ["standby", "EN ESPERA"],
        ["listening", "ESCUCHANDO"],
        ["thinking", "PROCESANDO"],
        ["speaking", "HABLANDO"],
      ].map(([id, name]) => <div key={id} className={"m8-hud-state " + (id === state || (id === "thinking" && ["processing", "searching", "executing"].includes(state)) ? "m8-active" : "")}>
        <span className="m8-hud-beacon" />{name}
      </div>)}
      <div className="m8-left-trace">
        <div><Radio size={13}/> SESIÓN LOCAL</div>
        <strong>{label}</strong>
        <small>{connected ? "TELEMETRÍA EN LÍNEA" : "RECONECTANDO ESTADO"}</small>
      </div>
    </aside>

    <aside className="m8-right-hud" aria-label="Telemetría del núcleo">
      <div className="m8-hud-title"><span>SEÑAL / AUDIO</span><i /></div>
      <div className="m8-waveform" aria-label={"Nivel de audio " + Math.round(level * 100) + "%"}>
        {bars.map((shape, i) => <span key={i} style={{
          height: (3 + shape * level * 58) + "px",
          opacity: level > .01 ? .4 + shape * .6 : .15,
        }} />)}
      </div>
      <div className="m8-energy-meter">
        <div className="m8-energy-dial"><div><span>SEÑAL</span><strong>{Math.round(level * 100)}<small>%</small></strong></div></div>
      </div>
      <div className="m8-metric"><span><Cpu size={12}/> CEREBRO</span><strong>{provider || "—"}</strong></div>
      <div className="m8-metric"><span><Volume2 size={12}/> VOZ</span><strong>{ttsProvider || "—"}</strong></div>
      <div className="m8-metric"><span><Globe2 size={12}/> CONEXIÓN</span><strong>{connected ? "ONLINE" : "OFFLINE"}</strong></div>
      <div className="m8-metric"><span><Activity size={12}/> NÚCLEO</span><strong>WEBGL</strong></div>
      <div className="m8-right-bottom">
        <div className="m8-wirewave" aria-hidden="true"><span/><span/><span/><span/><span/><span/><span/><span/><span/><span/><span/></div>
        <small>SEÑAL PCM / TIEMPO REAL</small>
      </div>
    </aside>

    <div className="m8-bottom-controls">
      <div className="m8-readout">
        <span className="m8-readout-light" />
        <div><small>ESTADO OPERACIONAL</small><strong>{label}</strong></div>
        <i />
        <div><small>NIVEL DE AUDIO</small><strong>{speaking ? "SALIDA " : hearing ? "ENTRADA " : "INACTIVO "}{Math.round(level * 100)}%</strong></div>
      </div>
      <div className="m8-commands">
        <button className={"m8-control " + (listening ? "engaged" : "")} onClick={onToggleVoice}>
          {listening ? <Pause size={16}/> : <Play size={16}/>}
          {listening ? "DETENER ESCUCHA" : "ACTIVAR ESCUCHA"}
        </button>
        <button className="m8-control" onClick={onPushToTalk} disabled={!voiceAvailable}><Mic size={16}/> PUSH TO TALK</button>
        <button className={"m8-control " + (showChat ? "engaged" : "")} onClick={onToggleChat}><AudioLines size={16}/>{showChat ? "CERRAR CANAL" : "ABRIR CANAL"}</button>
      </div>
    </div>

    <div className="m8-bottom-label"><span><Waves size={13}/> NÚCLEO AUDIO-REACTIVO</span><span><ShieldCheck size={13}/> SISTEMA PRIVADO</span><span>MARK VIII / REACTOR LIVE</span></div>
    {showChat && <div className="m8-chat-drawer"><div className="m8-chat-drawer-head"><span>CANAL DE COMUNICACIÓN</span><button onClick={onToggleChat}>CERRAR ×</button></div>{children}</div>}
  </div>;
}
