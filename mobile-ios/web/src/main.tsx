import React, {useCallback,useEffect,useRef,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {Home,AudioLines,Database,Bot,Cpu,Cloud,Settings2,Shield,Send,RefreshCw,Mic,Volume2,X,ExternalLink} from 'lucide-react'
import MobileCore from './MobileCore'
import PlasmaCalibration from '../../../frontend-next/src/PlasmaCalibration'
import {loadPlasma,savePlasma,type PlasmaSettings} from '../../../frontend-next/src/plasmaSettings'
import '../../../frontend-next/src/styles.css'
import './mobile.css'

declare global { interface Window {webkit?: {messageHandlers?: {jarvis?: {postMessage:(message:string)=>void}}}} }
let nextId=0
type Reply={id:number;ok:boolean;value:any;error?:string}
function native(command:string,value=''):Promise<any>{
  const handler=window.webkit?.messageHandlers?.jarvis
  if(!handler)return Promise.reject(new Error('Puente nativo no disponible'))
  return new Promise((resolve,reject)=>{
    const id=++nextId
    const receive=(e:Event)=>{
      const r=(e as CustomEvent<Reply>).detail
      if(r.id!==id)return
      cleanup()
      r.ok?resolve(r.value):reject(new Error(r.error||'Operación fallida'))
    }
    const cleanup=()=>{clearTimeout(timer);window.removeEventListener('jarvis-reply',receive)}
    const timer=window.setTimeout(()=>{cleanup();reject(new Error('Tiempo agotado. Comprueba el historial antes de repetir.'))},command==='google'?600000:100000)
    window.addEventListener('jarvis-reply',receive)
    try{handler.postMessage(JSON.stringify({id,command,value}))}catch(e){cleanup();reject(e)}
  })
}
type Message={role:string;content:string;id?:number}
type Snapshot={user_id:string;display_name:string;email:string;device_name:string;messages:Message[];items:any[];memories:Record<string,unknown>}
type Page='core'|'chat'|'memory'|'agent'|'systems'|'account'|'settings'
const NAV=[{id:'core',label:'Núcleo',icon:Home},{id:'chat',label:'Canal',icon:AudioLines},{id:'memory',label:'Memoria',icon:Database},{id:'agent',label:'Agente',icon:Bot},{id:'systems',label:'Sistemas',icon:Cpu},{id:'account',label:'Cuenta',icon:Cloud},{id:'settings',label:'Ajustes',icon:Settings2}] as const
function App(){
  const [page,setPage]=useState<Page>('core'),[snapshot,setSnapshot]=useState<Snapshot|null>(null),[linked,setLinked]=useState(false),[online,setOnline]=useState(false),[busy,setBusy]=useState(false),[error,setErrorText]=useState(''),[notice,setNoticeText]=useState('')
  const [messages,setMessages]=useState<Message[]>([]),[input,setInput]=useState(''),[code,setCode]=useState(''),[state,setState]=useState('idle'),[level,setLevel]=useState(0),[captured,setCaptured]=useState(false),[visible,setVisible]=useState(!document.hidden),[voice,setVoice]=useState({stt:false,tts:false}),[provider,setProvider]=useState('—')
  const [noticeRevision,setNoticeRevision]=useState(0),[errorRevision,setErrorRevision]=useState(0)
  const [voiceMode,setVoiceMode]=useState<'off'|'armed'|'active'>('off')
  const [portalBusy,setPortalBusy]=useState(false),[googleBusy,setGoogleBusy]=useState(false),[checkingCloud,setCheckingCloud]=useState(false)
  const [plasma,setPlasma]=useState<PlasmaSettings>(()=>loadPlasma('mobile')),[saved,setSaved]=useState(true)
  const busyRef=useRef(false),chatEnd=useRef<HTMLDivElement>(null),lastReply=useRef(''),epoch=useRef(0)
  const setNotice=(value:string)=>{setNoticeText(value);setNoticeRevision(n=>n+1)}
  const setError=(value:string)=>{setErrorText(value);setErrorRevision(n=>n+1)}
  useEffect(()=>{if(!notice)return;const timer=window.setTimeout(()=>setNoticeText(''),6000);return()=>clearTimeout(timer)},[notice,noticeRevision])
  useEffect(()=>{if(!error)return;const timer=window.setTimeout(()=>setErrorText(''),7000);return()=>clearTimeout(timer)},[error,errorRevision])
  const clear=()=>{epoch.current++;setSnapshot(null);setMessages([]);setInput('');setCode('');lastReply.current='';setVoice({stt:false,tts:false});setLinked(false);setProvider('—')}
  const apply=(s:Snapshot)=>{setSnapshot(s);setLinked(true);setMessages(Array.isArray(s.messages)?s.messages:[])}
  const status=async()=>{try{const s=await native('voiceStatus');setVoice({stt:s.stt_configured===true,tts:s.tts_configured===true})}catch{setVoice({stt:false,tts:false})}}
  const refresh=async()=>{setCheckingCloud(true);try{const h=await native('health');setOnline(h.online===true);setLinked(h.linked===true);if(h.linked){apply(await native('snapshot'));await status()}else clear()}catch(e){setOnline(false);throw e}finally{setCheckingCloud(false)}}
  const run=async(fn:()=>Promise<void>)=>{
    if(busyRef.current)return
    busyRef.current=true;setBusy(true);setError('')
    try{await fn()}catch(e){const msg=e instanceof Error?e.message:String(e);if(msg.startsWith('HTTP 401'))clear();setError(msg);setState('idle')}
    finally{busyRef.current=false;setBusy(false)}
  }
  useEffect(()=>{let active=true;const initial=epoch.current;setCheckingCloud(true);void native('health').then(async h=>{if(!active||epoch.current!==initial||busyRef.current)return;setOnline(h.online===true);setLinked(h.linked===true);if(h.linked)await run(async()=>{apply(await native('snapshot'));await status()})}).catch(()=>{if(active&&epoch.current===initial)setOnline(false)}).finally(()=>{if(active){setCheckingCloud(false);void native('shortcutReady').catch(()=>{})}});return()=>{active=false}},[])
  useEffect(()=>{setSaved(savePlasma('mobile',plasma))},[plasma])
  useEffect(()=>{
    const receive=(e:Event)=>{const d=(e as CustomEvent).detail;if(typeof d?.state==='string'){setState(d.state);setLevel(Number(d.level)||0);if(d.state==='recorded')setCaptured(true);if(d.state==='error'){setCaptured(false);setError('No se pudo guardar la captura local.')}}}
    const change=()=>{setVisible(!document.hidden);if(document.hidden){setCode('');setCaptured(false)}}
    window.addEventListener('jarvis-audio',receive);document.addEventListener('visibilitychange',change)
    return()=>{window.removeEventListener('jarvis-audio',receive);document.removeEventListener('visibilitychange',change)}
  },[])
  useEffect(()=>{
    const mode=(e:Event)=>{const m=(e as CustomEvent).detail?.mode;if(m==='off'||m==='armed'||m==='active'){setVoiceMode(m);if(m!=='off'){setPage('core');setNotice('');setCaptured(false)}}}
    const message=(e:Event)=>{const d=(e as CustomEvent).detail;if(typeof d?.text!=='string'||!['user','assistant'].includes(d.role))return;setMessages(m=>[...m,{role:d.role,content:d.text}]);if(d.role==='assistant'){lastReply.current=d.text;setProvider(d.provider||'cloud')}}
    const failed=(e:Event)=>{const msg=String((e as CustomEvent).detail?.message||'Error de voz');if(msg.startsWith('HTTP 401'))clear();setError(msg)}
    window.addEventListener('jarvis-voice-mode',mode);window.addEventListener('jarvis-voice-message',message);window.addEventListener('jarvis-voice-error',failed)
    return()=>{window.removeEventListener('jarvis-voice-mode',mode);window.removeEventListener('jarvis-voice-message',message);window.removeEventListener('jarvis-voice-error',failed)}
  },[])
  const activateVoice=(mode:'wake'|'direct'|'live'|'liveWake')=>void run(async()=>{
    if(!linked||!online||!voice.stt||!voice.tts)throw new Error('Vincula la cuenta y verifica Groq y Fish Audio.')
    setNotice('');setCaptured(false)
    await native('voiceStart',mode)
  })
  const deactivateVoice=()=>void native('voiceStop').catch(e=>setError(e.message))
  useEffect(()=>{if(page==='chat')chatEnd.current?.scrollIntoView({block:'end'})},[messages,page])
  const pair=()=>void run(async()=>{epoch.current++;const s=await native('pair',code.trim());setCode('');apply(s);setOnline(true);await status();setNotice('Cuenta vinculada a este iPhone.')})
  const google=async()=>{
    if(googleBusy||linked)return
    setGoogleBusy(true);setError('')
    try{epoch.current++;const s=await native('google');apply(s);setOnline(true);setNotice('Cuenta vinculada con Google.');await status()}
    catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setGoogleBusy(false)}
  }
  const openPortal=async()=>{
    if(portalBusy)return
    setPortalBusy(true);setError('')
    try{await native('portal')}catch(e){setError(e instanceof Error?e.message:String(e));setNotice('Abre manualmente la dirección del portal indicada en Cuenta.')}finally{setPortalBusy(false)}
  }
  const sendText=async(text:string,speak:boolean)=>{
    if(!linked)throw new Error('Vincula tu cuenta en Cuenta.')
    if(!text.trim())throw new Error('No hay texto reconocido.')
    const current=epoch.current;setState('thinking');setMessages(m=>[...m,{role:'user',content:text}])
    const answer=await native('chat',text.trim())
    if(current!==epoch.current)return
    lastReply.current=answer.reply;setProvider(answer.provider||'cloud')
    setMessages(m=>[...m,{role:'assistant',content:answer.reply}]);setState('idle')
    if(speak&&voice.tts){await native('speak',answer.reply)}
    else if(speak){setNotice('Respuesta recibida. Fish Audio requiere habilitación cloud; no se sustituirá la voz.')}
  }
  const send=()=>void run(async()=>{const text=input.trim();if(!text)return;setInput('');await sendText(text,false)})
  const record=()=>void run(async()=>{
    if(state==='speaking'){const result=await native('stop');setCaptured(result.recorded===true);setState('idle');return}
    if(state==='listening'){
      const result=await native('finish');setCaptured(result.recorded===true);setState('recorded');setNotice('Captura guardada. Puedes transcribirla y revisarla en Canal.');
    }else{setCaptured(false);setNotice('Captura manual, máximo 15 segundos.');await native('record')}
  })
  const stop=()=>{void native('stop').then(r=>{setCaptured(r.recorded===true);setState(r.recorded?'recorded':'idle');if(r.recorded)setNotice('Captura guardada.')}).catch(e=>setError(e.message))}
  const transcribe=()=>void run(async()=>{const result=await native('transcribe',linked&&online&&voice.stt?'cloud':'local');if(result.text){setInput(result.text);setNotice('Transcripción guardada en Canal. Revisa el texto antes de enviarlo.')}})
  const conversation=()=>void run(async()=>{const text=input.trim();if(!text)return;setInput('');await sendText(text,true)})
  const chat=<aside className={'chat-panel '+(page==='chat'?'expanded':'')}><div className="chat-head"><div><span className="eyebrow">CANAL SEGURO</span><strong>Conversación</strong></div><span className="live-tag">{linked&&online?'CUENTA VINCULADA':'SIN CONEXIÓN'}</span></div><div className="chat-messages">{messages.map((m,i)=><div className={'message '+(m.role==='user'?'user-message':'assistant-message')} key={m.id??i}><span>{m.role==='user'?'TÚ':'JARVIS'}</span><p>{m.content}</p></div>)}<div ref={chatEnd}/></div><div className="chat-compose"><textarea value={input} onChange={e=>setInput(e.target.value)} placeholder="Mensaje para JARVIS" maxLength={8000}/><button disabled={busy||!linked||!input.trim()} onClick={send} aria-label="Enviar"><Send size={18}/></button></div><div className="mobile-chat-actions"><button disabled={busy||!linked||!input.trim()} onClick={conversation}>Enviar y escuchar</button><button disabled={busy||!voice.tts||!lastReply.current} onClick={()=>void run(async()=>{await native('speak',lastReply.current)})}>Reproducir respuesta</button></div></aside>
  const heading=(eyebrow:string,title:string,detail:string)=><div className="page-heading"><span className="eyebrow">{eyebrow}</span><h1>{title}</h1><p>{detail}</p></div>
  const memory=()=> <div className="memory-grid">{Object.entries(snapshot?.memories??{}).map(([key,val])=><article className="data-card" key={'kv'+key}><span className="eyebrow">GUARDADO</span><h3>{key}</h3><p>{typeof val==='string'?val:JSON.stringify(val)}</p></article>)}{(snapshot?.items??[]).map((m,i)=><article className="data-card" key={'item'+(m.id??i)}><span className="eyebrow">{m.status}</span><h3>{m.key}</h3><p>{typeof m.value==='string'?m.value:JSON.stringify(m.value)}</p></article>)}{!snapshot&&<p>Vincula tu cuenta para consultar tus recuerdos privados.</p>}</div>
  return <main className={'universe mobile-universe'+(page==='core'?' m8-mode':'')+(voiceMode!=='off'?' voice-session voice-'+voiceMode:'')}><div className="space-grain"/><header className="topbar"><div className="brand"><span className="brand-mark"><span/></span><div><strong>J.A.R.V.I.S</strong><small>PERSONAL INTELLIGENCE</small></div></div><div className="top-right">{online?'CLOUD':'OFFLINE'}</div></header>
  <aside className="rail">{NAV.map(({id,label,icon:Icon})=><button key={id} className={'rail-button '+(page===id?'selected':'')} onClick={()=>setPage(id)}><Icon size={19}/><span>{label}</span></button>)}</aside>
  <section className="workspace">{page==='core'&&<><MobileCore plasmaSettings={{...plasma,paused:plasma.paused||!visible||voiceMode==='armed'}} onOpenCalibration={()=>setPage('settings')} state={state==='recorded'||state==='idle'?'standby':state} amplitude={state==='speaking'?level:0} micLevel={state==='listening'?level:0} provider={provider} ttsProvider={voice.tts?'Fish':'Pendiente'} connected={online} voiceAvailable={!busy} listening={state==='listening'} onToggleVoice={record} onPushToTalk={record} onToggleChat={()=>setPage('chat')} onOpenOnboarding={()=>setPage('account')}/><div className="mobile-voice-launch"><button disabled={busy||!linked||!online||!voice.stt||!voice.tts} onClick={()=>activateVoice('liveWake')}>Activar Yarbis</button><button disabled={busy||!linked||!online||!voice.stt||!voice.tts} onClick={()=>activateVoice('live')}>Live</button><button disabled={busy||!linked||!online||!voice.stt||!voice.tts} onClick={()=>activateVoice('direct')}>Clásico</button></div><div className="mobile-native-status"><button disabled={busy||!captured} onClick={()=>void run(async()=>{await native('replay')})}>Reproducir captura</button><button disabled={busy||!captured} onClick={transcribe}>Transcribir</button><button onClick={stop}>Detener audio</button></div></>}
  {page==='chat'&&<div className="page-panel">{heading('COMUNICACIÓN','Canal de conversación','Historial remoto · respuestas del cerebro cloud.')}<div className="mobile-channel-tools"><button className="secondary-button" onClick={()=>setPage('core')}>Volver al núcleo</button><button className="secondary-button" disabled={busy||!captured} onClick={transcribe}>Transcribir captura</button></div>{chat}</div>}
  {page==='memory'&&<div className="page-panel">{heading('MEMORIA PERSISTENTE','Biblioteca de recuerdos','Recuerdos de tu cuenta cloud, de solo lectura.')}{memory()}</div>}
  {page==='agent'&&<div className="page-panel">{heading('AUTONOMÍA CONTROLADA','Centro de tareas','Las herramientas de control del PC no están expuestas a este cliente móvil.')}<div className="data-card"><h3>Investigación web</h3><p>Solicítala mediante el canal de conversación. La disponibilidad depende del servidor.</p><button className="secondary-button" onClick={()=>setPage('chat')}>Abrir canal</button></div></div>}
  {page==='systems'&&<div className="page-panel">{heading('TELEMETRÍA','Sistemas y dispositivos','Estado real de la sesión móvil.')}<div className="system-grid"><article className="data-card"><h3>Conexión</h3><p>{checkingCloud?'Comprobando cloud…':online?'Cloud disponible':'Sin verificar o no disponible'}</p><button className="secondary-button" disabled={busy} onClick={()=>void run(refresh)}><RefreshCw size={15}/> Verificar</button></article><article className="data-card"><h3>Inteligencia</h3><p>{provider==='—'?'Pendiente de primera respuesta':provider}</p></article><article className="data-card"><h3>Audio nativo</h3><p>AVFoundation · captura manual o conversación automática · {state}</p><p>STT: {voice.stt?'Groq remoto':'iOS local si está disponible'} · TTS: {voice.tts?'Fish Audio remoto':'Pendiente de endpoint autenticado'}</p></article></div></div>}
  {page==='account'&&<div className="page-panel">{heading('IDENTIDAD / SINCRONIZACIÓN','Cuenta JARVIS','Vinculación segura con Google mediante el portal existente.')}<div className="data-card"><h3>{snapshot?.display_name||'Cuenta personal'}</h3><p>{snapshot?.email||'Vincula tu cuenta para sincronizar memoria e historial.'}</p>{!linked&&<button className="secondary-button" disabled={googleBusy||busy} onClick={()=>void google()}>{googleBusy?'Conectando con Google…':'Continuar con Google'}</button>}<button className="secondary-button" disabled={portalBusy||googleBusy} onClick={()=>void openPortal()}><ExternalLink size={15}/> {portalBusy?'Abriendo portal…':'Abrir portal en navegador'}</button><p className="mobile-portal-url">https://jarvis-personal.chilecentral.cloudapp.azure.com/account/devices</p>{!linked&&<><p>Genera un código de un solo uso y pégalo aquí. No lo compartas.</p><input className="mobile-code" type="password" autoComplete="off" autoCapitalize="none" value={code} onChange={e=>setCode(e.target.value)} maxLength={43} placeholder="Código de vinculación"/><button className="secondary-button" disabled={busy||googleBusy||code.trim().length!==43} onClick={pair}>Vincular iPhone</button></>}{linked&&<><p>Dispositivo vinculado · credencial en Keychain.</p><button className="secondary-button" disabled={busy} onClick={()=>void run(refresh)}>Actualizar cuenta</button><button className="secondary-button" disabled={busy} onClick={()=>void run(async()=>{await native('unlink');clear();setNotice('Cuenta eliminada de este iPhone. Revoca el token desde el portal si es necesario.')})}>Desvincular localmente</button></>}</div>{snapshot&&<><h3>Recuerdos remotos</h3>{memory()}</>}</div>}
  {page==='settings'&&<div className="page-panel">{heading('CONFIGURACIÓN','Preferencias del sistema','Apariencia original del núcleo y permisos del iPhone.')}<PlasmaCalibration settings={plasma} onChange={setPlasma} saved={saved}/><article className="data-card"><h3>Modo de voz</h3><p>Activa Yarbis para despertar con la palabra local o Live para audio bidireccional experimental. Clásico conserva la conversación por turnos. Live usa cancelación de eco de iOS e interrupción por voz. El micrófono se detiene al salir de la aplicación. No se envía audio en espera. Fish conserva su voz original.</p></article></div>}
  </section>{voiceMode!=='off'&&<div className="mobile-voice-focus"><div role="status" className="voice-focus-label">{voiceMode==='armed'?'EN ESPERA · Di Yarbis':state==='speaking'?'HABLANDO':state==='processing'?'TRANSCRIBIENDO':state==='thinking'?'PROCESANDO':state==='interrupted'?'INTERRUMPIDO':'ESCUCHANDO'}</div><button onClick={deactivateVoice}>Detener modo voz</button></div>}{notice&&!error&&<div className="mobile-notice" role="status">{notice}<button aria-label="Cerrar" onClick={()=>setNotice('')}><X size={14}/></button></div>}{error&&<div className="toast error-toast mobile-error" role="alert"><span>{error}</span><button aria-label="Cerrar aviso de error" onClick={()=>setError('')}><X size={15}/></button></div>}</main>
}
createRoot(document.getElementById('root')!).render(<App/>)
