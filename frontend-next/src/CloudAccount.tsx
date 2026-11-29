import {useCallback,useEffect,useRef,useState} from "react";
import {Cloud,Database,ExternalLink,RefreshCw,Shield,UserRound} from "lucide-react";
import "./cloudAccount.css";

type Snapshot={linked:boolean;state:"connected"|"private"|"disabled"|"unavailable";display_name?:string;email?:string;device_name?:string;messages?:{id:number;role:string;content:string;ts:number}[];memories?:Record<string,unknown>;items?:{id:number;key:string;value:unknown;status:string}[]};
const portal="https://jarvis-personal.go.altare.global/account/devices";
function printable(value:unknown){return typeof value==="string"?value:JSON.stringify(value)??""}
export default function CloudAccount({privateMode=false}:{privateMode?:boolean}){
 const [snapshot,setSnapshot]=useState<Snapshot|null>(null);
 const [loading,setLoading]=useState(false);
 const [tab,setTab]=useState<"history"|"memory">("history");
 const pending=useRef<AbortController|null>(null);
 const refresh=useCallback(async()=>{
   if(privateMode||pending.current)return;
   const controller=new AbortController();
   pending.current=controller;setLoading(true);
   const timeout=window.setTimeout(()=>controller.abort(),15000);
   try{
     const r=await fetch("/cloud/account",{headers:{"X-JARVIS-UI":"1"},cache:"no-store",signal:controller.signal});
     if(!r.ok)throw new Error();
     const data:Snapshot=await r.json();
     if(pending.current===controller)setSnapshot(data);
   }catch{
     if(pending.current===controller)setSnapshot({linked:true,state:"unavailable"});
   }finally{
     window.clearTimeout(timeout);
     if(pending.current===controller){pending.current=null;setLoading(false)}
   }
 },[privateMode]);
 useEffect(()=>{
   setSnapshot(null);setLoading(false);
   if(privateMode)return;
   void refresh();
   const timer=window.setInterval(()=>void refresh(),8000);
   return()=>{window.clearInterval(timer);const current=pending.current;pending.current=null;current?.abort()};
 },[refresh,privateMode]);
 const state=privateMode?"private":snapshot?.state;
 const connected=state==="connected";
 const status=state==="connected"?"CONECTADA":state==="private"?"MODO PRIVADO":state==="disabled"?"NO ACTIVADA":state==="unavailable"?"NO DISPONIBLE":"VERIFICANDO";
 return <div className="page-panel cloud-account">
  <div className="page-heading"><span className="eyebrow">IDENTIDAD / SINCRONIZACIÓN</span><h1>Cuenta JARVIS</h1><p>Cuenta vinculada, memoria privada e historial remoto. No se mezclan con los registros locales.</p></div>
  <section className="data-card cloud-identity">
   <div className="cloud-identity-row"><div className="cloud-avatar"><UserRound size={23}/></div><div><span className="eyebrow">IDENTIDAD GOOGLE</span><h3>{connected?snapshot?.display_name:"Cuenta personal"}</h3><p>{connected?snapshot?.email:"La identidad se verifica en el servidor."}</p></div><span className={"cloud-status "+(connected?"online":"")}><Cloud size={15}/>{status}</span></div>
   {connected&&<p><Shield size={14}/> Dispositivo: {snapshot?.device_name} · Acceso autenticado</p>}
   {state==="private"&&<p>La consulta de datos cloud se suspende en modo privado.</p>}
   {state==="disabled"&&<p>Activa el modo de cuenta vinculada en el backend de escritorio.</p>}
   {state==="unavailable"&&<p>No se pudo verificar la cuenta. Los datos remotos no se muestran; no se usa un perfil alternativo.</p>}
   <div className="cloud-controls"><button className="secondary-button" disabled={loading||privateMode} onClick={()=>void refresh()}><RefreshCw size={15}/>{loading?"Consultando…":"Actualizar cuenta"}</button><a className="secondary-button" href={portal} target="_blank" rel="noopener noreferrer"><ExternalLink size={15}/> Administrar dispositivos en Google / portal</a></div>
  </section>
  {connected&&<section className="cloud-data">
   <div className="cloud-tabs"><button aria-pressed={tab==="history"} onClick={()=>setTab("history")}>Historial remoto ({snapshot?.messages?.length??0})</button><button aria-pressed={tab==="memory"} onClick={()=>setTab("memory")}><Database size={15}/> Recuerdos</button></div>
   {tab==="history"?<div className="cloud-history" aria-label="Historial remoto">{snapshot?.messages?.length?snapshot.messages.map(m=><article key={m.id} className={"message "+(m.role==="user"?"user-message":"assistant-message")}><span>{m.role==="user"?"TÚ":m.role==="assistant"?"JARVIS":"SISTEMA"} · {new Date(m.ts*1000).toLocaleString("es-CL")}</span><p>{m.content}</p></article>):<p>No hay conversaciones remotas.</p>}</div>:<div className="memory-grid">{Object.entries(snapshot?.memories??{}).map(([key,value])=><article key={"kv-"+key} className="data-card"><span className="eyebrow">GUARDADO</span><h3>{key}</h3><p>{printable(value)}</p></article>)}{(snapshot?.items??[]).map(m=><article key={"item-"+m.id} className="data-card"><span className="eyebrow">{m.status}</span><h3>{m.key}</h3><p>{printable(m.value)}</p></article>)}{!Object.keys(snapshot?.memories??{}).length&&!snapshot?.items?.length&&<p>No hay recuerdos remotos.</p>}</div>}
   <p className="cloud-note">Vista de solo lectura · Últimos 100 mensajes · Actualización automática mientras esta sección está abierta.</p>
  </section>}
 </div>
}
