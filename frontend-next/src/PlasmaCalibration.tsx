import { useEffect, useRef, useState } from 'react'
import { Activity, AudioLines, Radio, Sparkles, Play, Pause, RotateCcw, Copy } from 'lucide-react'
import { JarvisCore } from './JarvisCore'
import { DEFAULT_PLASMA, numericControls, normalizePlasma, encodePlasma, type PlasmaSettings, type PlasmaState } from './plasmaSettings'
import './plasma-calibration.css'

const states = [
  { id: 'idle', label: 'Reposo', Icon: Activity },
  { id: 'listening', label: 'Escuchando', Icon: Radio },
  { id: 'thinking', label: 'Pensando', Icon: Sparkles },
  { id: 'speaking', label: 'Hablando', Icon: AudioLines },
] as const
const syllables = [0.82, 0.18, 0.62, 0.08, 0.95, 0.12, 0.52, 0.04, 0.76, 0.1, 0.38, 0.02]
type Props = { settings: PlasmaSettings; onChange: (next: PlasmaSettings) => void; saved: boolean }
export default function PlasmaCalibration({ settings, onChange, saved }: Props) {
  const [mode, setMode] = useState<PlasmaState>('idle')
  const [level, setLevel] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [copyStatus, setCopyStatus] = useState('')
  const timer = useRef<ReturnType<typeof setInterval> | null>(null)
  useEffect(() => () => { if (timer.current !== null) clearInterval(timer.current) }, [])
  const stop = () => {
    if (timer.current !== null) clearInterval(timer.current)
    timer.current = null
    setPlaying(false)
    setLevel(0)
    setMode('idle')
  }
  const simulate = () => {
    if (playing) { stop(); return }
    let i = 0
    setPlaying(true); setMode('speaking'); setLevel(syllables[0])
    timer.current = setInterval(() => {
      i++
      if (i >= syllables.length) stop()
      else setLevel(syllables[i])
    }, 230)
  }
  const update = (next: Partial<PlasmaSettings>) => onChange(normalizePlasma({ ...settings, ...next }))
  const copy = async () => {
    try { await navigator.clipboard.writeText(encodePlasma(settings)); setCopyStatus('Configuración copiada') }
    catch { setCopyStatus('No se pudo copiar; los cambios permanecen en este dispositivo.') }
  }
  return <section className="plasma-calibration" aria-label="Calibración del núcleo de plasma">
    <header className="plasma-heading"><div><span className="eyebrow">APARIENCIA / PANEL DE PRUEBA</span><h2>Calibración del núcleo</h2><p>Personaliza el plasma. Los cambios se aplican al núcleo principal y no alteran la voz.</p></div><span className="plasma-badge">NÚCLEO 01.04</span></header>
    <div className="plasma-grid">
      <div className="plasma-preview">
        <JarvisCore state={mode} audioLevel={level} {...settings}/>
        <p className="plasma-status"><span/>{states.find(item=>item.id===mode)?.label} · VISTA PREVIA</p>
        <div className="plasma-states" role="group" aria-label="Estado de la vista previa">
          {states.map(({id,label,Icon})=><button key={id} type="button" aria-pressed={mode===id} onClick={()=>{stop();setMode(id);setLevel(id==='listening'?0.38:0)}}><Icon size={16}/>{label}</button>)}
        </div>
        <button className="plasma-action" type="button" onClick={simulate}>{playing?<Pause size={16}/>:<Play size={16}/>} {playing?'Detener simulación':'Simular voz · 12 sílabas'}</button>
        <p className="plasma-note">La simulación es solamente visual. No abre el micrófono, no reproduce audio ni envía consultas.</p>
      </div>
      <div className="plasma-controls">
        <span className="eyebrow">PARÁMETROS VISUALES</span>
        {numericControls.map(({key,label,min,max,unit})=><label key={key} className="plasma-range">
          <span>{label}<output>{settings[key]}{unit}</output></span>
          <input type="range" min={min} max={max} value={settings[key]} onChange={e=>update({[key]:Number(e.target.value)})}/>
          <small><span>{min}{unit}</span><span>{max}{unit}</span></small>
        </label>)}
        <label className="plasma-quality">Calidad gráfica<select value={settings.quality} onChange={e=>update({quality:e.target.value==='eco'?'eco':'original'})}><option value="original">Original · hasta 30 FPS</option><option value="eco">Ahorro · hasta 20 FPS</option></select></label>
        <label className="plasma-check"><input type="checkbox" checked={settings.paused} onChange={e=>update({paused:e.target.checked})}/> Pausar movimiento del plasma</label>
        <p className="plasma-note">Modo ahorro reduce la resolución interna sin modificar la geometría del núcleo.</p>
      </div>
    </div>
    <footer className="plasma-footer">
      <span role="status">{saved?'GUARDADO EN ESTE DISPOSITIVO':'CAMBIOS LOCALES · ALMACENAMIENTO NO DISPONIBLE'}</span>
      <div><button className="plasma-action" type="button" onClick={()=>{onChange({...DEFAULT_PLASMA});setCopyStatus('Valores originales restaurados')}}><RotateCcw size={15}/> Restaurar originales</button><button className="plasma-action" type="button" onClick={copy}><Copy size={15}/> Copiar configuración</button></div>
    </footer>
    {copyStatus&&<p role="status" className="plasma-note">{copyStatus}</p>}
  </section>
}
