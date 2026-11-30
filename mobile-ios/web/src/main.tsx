import React, {useEffect, useState} from 'react'
import {createRoot} from 'react-dom/client'
import {JarvisCore} from '../../../frontend-next/src/JarvisCore'
import {DEFAULT_PLASMA} from '../../../frontend-next/src/plasmaSettings'
import './mobile.css'

type CloudState = 'unknown' | 'checking' | 'online' | 'offline'
declare global {
  interface Window {
    webkit?: {messageHandlers?: {jarvis?: {postMessage: (message: string) => void}}}
  }
}
function App() {
  const [cloud, setCloud] = useState<CloudState>('unknown')
  const [visible, setVisible] = useState(!document.hidden)
  useEffect(() => {
    const receive = (event: Event) => {
      const value = (event as CustomEvent).detail
      if (value === 'online' || value === 'offline') setCloud(value)
    }
    const change = () => setVisible(!document.hidden)
    window.addEventListener('jarvis-cloud', receive)
    document.addEventListener('visibilitychange', change)
    return () => {
      window.removeEventListener('jarvis-cloud', receive)
      document.removeEventListener('visibilitychange', change)
    }
  }, [])
  useEffect(() => {
    if (cloud !== 'checking') return
    const timer = window.setTimeout(() => setCloud('offline'), 15000)
    return () => window.clearTimeout(timer)
  }, [cloud])
  const check = () => {
    if (!window.webkit?.messageHandlers?.jarvis) {setCloud('offline'); return}
    setCloud('checking')
    window.webkit.messageHandlers.jarvis.postMessage('health')
  }
  const labels = {unknown:'SIN COMPROBAR', checking:'COMPROBANDO', online:'CLOUD EN LÍNEA', offline:'CLOUD NO DISPONIBLE'}
  return <main>
    <header><div className="brand">J.A.R.V.I.S<span>PERSONAL INTELLIGENCE</span></div><span className="mark">MARK I</span></header>
    <section className="stage">
      <div className="eyebrow">NÚCLEO PLASMA / iOS</div>
      <JarvisCore {...DEFAULT_PLASMA} quality="eco" paused={!visible} state={cloud === 'checking' ? 'thinking' : 'idle'} audioLevel={0}/>
      <div className={'status '+cloud} role="status"><i/>{labels[cloud]}</div>
    </section>
    <section className="panel"><div className="eyebrow">SISTEMAS</div><div className="line"><span>Interfaz</span><b>React / WebGL</b></div><div className="line"><span>Transporte</span><b>Swift / HTTPS</b></div><div className="line"><span>Cuenta y voz</span><b>Pendientes de integrar</b></div>
      <button disabled={cloud === 'checking'} onClick={check}>{cloud === 'checking' ? 'Comprobando…' : 'Comprobar JARVIS Cloud'}</button>
    </section>
    <footer>BUILD 0.1 · FUNDACIÓN NATIVA</footer>
  </main>
}
createRoot(document.getElementById('root')!).render(<App/>)
