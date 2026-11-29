"""Temporary authenticated microphone diagnostic, not the mobile app."""
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

ROUTES = {("GET", "/account/voice/test"), ("GET", "/account/voice/test.js")}

PAGE = """<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>JARVIS | Diagnóstico de voz</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#050b15;color:#dbe9ff;font:16px system-ui;min-height:100vh;padding:24px}
main{max-width:560px;margin:32px auto}h1{font-size:28px;letter-spacing:2px}small{color:#80a9e7;letter-spacing:2px}
section{background:#0a1629;border:1px solid #274c7d;border-radius:12px;padding:18px;margin:16px 0}p{line-height:1.55}
button{display:block;width:100%;font:inherit;padding:14px;border:1px solid #347bd4;border-radius:8px;background:#10294a;color:#e5f1ff;margin:10px 0}
button:disabled{opacity:.45}output{white-space:pre-wrap;overflow-wrap:anywhere;display:block}a{color:#9ac8ff}label{display:block}input{max-width:100%;margin:12px 0}
</style></head><body><main>
<small>MARK IX / DIAGNÓSTICO</small><h1>JARVIS CLOUD</h1>
<p>Prueba de reconocimiento y conversación por turnos. No es la aplicación móvil final.</p>
<section><p>Graba hasta 15 segundos. Prueba: «Jarvis, ¿cuál es mi película favorita?».</p>
<p>Solo al pulsar un botón de envío se enviará el audio a Altare y Groq. «Solo transcribir» no guarda mensajes. «Conversar» utiliza el historial y la memoria de tu cuenta; la respuesta se envía a Fish Audio.</p>
<button id="record" type="button">Grabar voz</button>
<button id="stop" type="button" disabled>Detener grabación</button>
<label>Alternativa: seleccionar un archivo de audio (máximo 2 MB)
<input id="file" type="file" accept="audio/*,.m4a,.wav,.webm,.mp3"></label>
<button id="send" type="button" disabled>Solo transcribir</button>
<button id="converse" type="button" disabled>Conversar con JARVIS</button>
<button id="clear" type="button">Descartar audio</button>
<p id="status" role="status">Listo.</p></section>
<section><small>TRANSCRIPCIÓN</small><p><output id="result">Sin resultado.</output></p>
<output id="metrics"></output></section>
<section><small>RESPUESTA DE JARVIS</small><p><output id="reply">Sin respuesta.</output></p>
<button id="speak" type="button">Probar voz Fish Audio</button>
<audio id="player" controls playsinline hidden style="width:100%"></audio>
<p id="voiceStatus" role="status" aria-live="polite">Fish Audio listo para probar.</p>
<output id="voiceMetrics"></output>
<p><a href="/account/voice/fish-test">Prueba directa de Fish (sin JavaScript)</a></p></section>
<a href="/auth">Volver a la cuenta</a>
<script src="/account/voice/test.js" defer></script>
</main></body></html>"""

SCRIPT = r"""(() => {
"use strict";
const el = id => document.getElementById(id);
const record = el("record"), stop = el("stop"), send = el("send"), file = el("file");
const status = el("status"), result = el("result"), metrics = el("metrics");
let recorder = null, stream = null, timer = null, blob = null, chunks = [], busy = false, generation = 0;
let controller = null;
const converse = el("converse"), speak = el("speak"), player = el("player"), reply = el("reply"), voiceMetrics = el("voiceMetrics");
let audioUrl = null, lastReply = "", transcript = null;
const voiceStatus = el("voiceStatus");
function sayStatus(message){status.textContent=message;voiceStatus.textContent=message;}
const formats = ["audio/mp4","audio/webm","audio/wav","audio/mpeg","audio/ogg","audio/x-m4a","audio/m4a","audio/x-wav","video/mp4"];
const baseMime = mime => (mime || "").split(";")[0].toLowerCase();
function update(){
  record.disabled = busy || !!recorder;
  stop.disabled = !recorder || recorder.state !== "recording";
  file.disabled = busy || !!recorder;
  send.disabled = busy || !!recorder || !blob;
  converse.disabled = busy || !!recorder || (!blob && !transcript);
  speak.disabled = busy || !!recorder;
}
function release(){
  clearTimeout(timer);
  if(stream) stream.getTracks().forEach(t => t.stop());
  stream = null;
}
function clearPlayer(){
  const previous=audioUrl; audioUrl=null;
  try { player.pause(); player.removeAttribute("src"); player.load(); } catch {} player.hidden = true;
  if(previous) URL.revokeObjectURL(previous);
}
function reset(){
  generation++;
  if(controller) controller.abort();
  controller = null;
  const current = recorder;
  recorder = null;
  if(current && current.state !== "inactive") current.stop();
  release(); blob = null; chunks = []; busy = false; file.value = "";
  clearPlayer(); transcript = null; lastReply = ""; voiceStatus.textContent="Fish Audio listo para probar."; reply.textContent = "Sin respuesta."; voiceMetrics.textContent = "";
  speak.textContent = "Probar voz Fish Audio";
  result.textContent = "Sin resultado."; metrics.textContent = ""; status.textContent = "Audio descartado.";
  update();
}
function selectAudio(audio, mime){
  if(!formats.includes(mime) || !audio.size || audio.size > 2097152){
    blob = null; status.textContent = "Archivo vacío, formato incompatible o superior a 2 MB."; update(); return;
  }
  blob = new Blob([audio], {type:mime});
  status.textContent = "Audio listo (" + Math.round(blob.size/1024) + " KB). Elige transcribir o conversar.";
  update();
}
record.addEventListener("click", async () => {
  reset();
  const run = generation;
  busy = true; update(); status.textContent = "Solicitando permiso de micrófono...";
  try{
    if(!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) throw Error("unsupported");
    const captured = await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true}});
    if(run !== generation){captured.getTracks().forEach(t=>t.stop());return;}
    stream = captured;
    const mime = ["audio/mp4","audio/webm;codecs=opus","audio/webm"].find(t=>MediaRecorder.isTypeSupported(t));
    recorder = mime ? new MediaRecorder(stream,{mimeType:mime}) : new MediaRecorder(stream);
    const current = recorder;
    chunks = [];
    current.ondataavailable = e => {if(run===generation && e.data.size) chunks.push(e.data);};
    current.onstop = () => {
      if(run!==generation)return;
      const type = baseMime(current.mimeType || chunks[0]?.type);
      const audio = new Blob(chunks,{type}); chunks=[]; recorder=null; release();
      selectAudio(audio,type);
    };
    current.onerror = () => {if(run===generation){reset();status.textContent="Error al grabar. Prueba con un archivo de audio.";}};
    current.start();
    timer = setTimeout(()=>{if(current.state==="recording")current.stop();},15000);
    status.textContent="Escuchando... (máximo 15 segundos)";
  }catch(e){
    if(run===generation){recorder=null;release();status.textContent="No se pudo grabar. Revisa el permiso de micrófono o selecciona un archivo.";}
  }finally{if(run===generation){busy=false;update();}}
});
stop.addEventListener("click",()=>{if(recorder?.state==="recording")recorder.stop();update();});
file.addEventListener("change",()=>{
  const selected=file.files[0]; if(!selected)return;
  let mime=baseMime(selected.type);
  if(!formats.includes(mime)){
    const ext=selected.name.split(".").pop().toLowerCase();
    mime=({m4a:"audio/mp4",mp4:"video/mp4",wav:"audio/wav",webm:"audio/webm",mp3:"audio/mpeg",ogg:"audio/ogg"})[ext]||"";
  }
  clearPlayer();transcript=null;lastReply="";voiceStatus.textContent="Fish Audio listo para probar.";reply.textContent="Sin respuesta.";voiceMetrics.textContent="";speak.textContent="Probar voz Fish Audio";
  result.textContent="Sin resultado.";metrics.textContent="";selectAudio(selected,mime);
});
async function request(path, options, active, timeoutMs){
  const timeout = setTimeout(()=>active.abort(),timeoutMs);
  try {
    const response = await fetch(path,{method:"POST",credentials:"same-origin",cache:"no-store",
      referrerPolicy:"same-origin",...options,signal:active.signal});
    if(!response.ok){
      let detail="";
      try{const data=await response.json();if(typeof data.detail==="string")detail=data.detail;}catch{}
      throw Error("HTTP "+response.status+(detail?". "+detail:""));
    }
    if(path==="/account/voice/tts"){
      const type=baseMime(response.headers.get("Content-Type"));
      if(type!=="audio/wav")throw Error("Formato de respuesta de audio inesperado.");
      return {audio:await response.blob(),serverMs:response.headers.get("X-Jarvis-TTS-Ms")};
    }
    return await response.json();
  } finally {clearTimeout(timeout);}
}
async function playVoice(text, run, active, cycleStart){
  if(text.length>1200)throw Error("Respuesta demasiado larga para esta prueba de voz (máximo 1200 caracteres).");
  sayStatus("Generando voz con Fish Audio...");
  const start=performance.now();
  const data=await request("/account/voice/tts",{headers:{"Content-Type":"application/json"},body:JSON.stringify({text})},active,35000);
  if(run!==generation)return;
  if(!data.audio.size)throw Error("Fish Audio devolvió audio vacío.");
  clearPlayer();
  audioUrl=URL.createObjectURL(data.audio);player.src=audioUrl;player.hidden=false;
  voiceMetrics.textContent="Servidor TTS: "+(data.serverMs||"N/D")+" ms | Solicitud TTS: "+Math.round(performance.now()-start)+" ms"+
    (cycleStart===null?"":" | Ciclo hasta audio listo: "+Math.round(performance.now()-cycleStart)+" ms");
  sayStatus("Audio listo. Si no comienza, pulsa reproducir.");
  // Safari may require a fresh user gesture after asynchronous network calls.
  player.play().then(()=>{if(run===generation && audioUrl)sayStatus("Reproduciendo respuesta.");}).catch(()=>{if(run===generation && audioUrl && !player.error)sayStatus("Audio generado. Pulsa reproducir en el reproductor.");});
}
async function submitAudio(chat){
  if(busy||(!blob&&!(chat&&transcript)))return;
  const run=generation, audio=blob, start=performance.now();
  controller=new AbortController();const active=controller;
  busy=true;update();clearPlayer();lastReply="";reply.textContent="Sin respuesta.";voiceMetrics.textContent="";
  speak.textContent="Probar voz Fish Audio";voiceStatus.textContent="Fish Audio listo para probar.";
  try{
    const reused = !audio;
    if(audio){
      status.textContent="Transcribiendo con Groq...";
      const data=await request("/account/voice/stt",{headers:{"Content-Type":audio.type},body:audio},active,35000);
      if(run!==generation)return;
      result.textContent=data.text||"(sin voz reconocida)";
      metrics.textContent="Servidor STT: "+data.stt_ms+" ms | Ida y vuelta: "+Math.round(performance.now()-start)+" ms";
      transcript=typeof data.text==="string"&&data.text.trim()?{text:data.text,user_id:data.user_id}:null;
      blob=null;file.value="";
    }
    if(!chat||!transcript){status.textContent=transcript?"Transcripción completada. Puedes conversar sin volver a grabar.":"No se reconoció voz.";return;}
    const data=transcript;
    // Consume the transcript before chat; no automatic duplicate submission.
    transcript=null;
    status.textContent="Consultando al cerebro de JARVIS...";
    const chatStart=performance.now();
    const answer=await request("/account/chat",{headers:{"Content-Type":"application/json"},body:JSON.stringify({message:data.text})},active,60000);
    if(run!==generation)return;
    if(answer.user_id!==data.user_id||typeof answer.reply!=="string"||!answer.reply.trim())throw Error("Respuesta de conversación inválida.");
    lastReply=answer.reply;reply.textContent=lastReply;speak.textContent="Reproducir respuesta con Fish Audio";
    metrics.textContent+=" | Chat: "+Math.round(performance.now()-chatStart)+" ms";
    await playVoice(lastReply,run,active,reused?null:start);
  }catch(e){if(run===generation)sayStatus(active.signal.aborted?"Solicitud interrumpida o tiempo agotado.":e.message+" No se reintentó automáticamente.");}
  finally{if(run===generation){controller=null;busy=false;update();}}
}
send.addEventListener("click",()=>submitAudio(false));
converse.addEventListener("click",()=>submitAudio(true));
speak.addEventListener("click",async()=>{
  if(busy||recorder){sayStatus("Hay otra operación activa. Termina o descarta la grabación.");return;}
  sayStatus("Botón recibido. Preparando Fish Audio...");
  const run=generation;let active;
  try{controller=new AbortController();active=controller;
    busy=true;update();clearPlayer();voiceMetrics.textContent="";
    await playVoice(lastReply||"Buenas tardes, señor. Soy Yarbis. Los sistemas de voz remotos están operativos.",run,active,null);}
  catch(e){if(run===generation)sayStatus(active?.signal.aborted?"Solicitud interrumpida o tiempo agotado.":String(e.message||e));}
  finally{if(run===generation){controller=null;busy=false;update();}}
});
player.addEventListener("error",()=>{if(audioUrl && player.error)sayStatus("Safari no pudo decodificar o reproducir el audio (código "+player.error.code+").");});
player.addEventListener("ended",()=>{if(audioUrl)sayStatus("Reproducción completada.");});
el("clear").addEventListener("click",reset);
window.addEventListener("pagehide",reset);
update();
})();"""


def install(accounts):
    app = accounts.app

    @app.get("/account/voice/test")
    async def page(request: Request):
        try:
            accounts._user(request)
        except HTTPException as exc:
            if exc.status_code == 401:
                return RedirectResponse("/auth", 303)
            raise
        return HTMLResponse(PAGE)

    @app.get("/account/voice/test.js")
    async def script(request: Request):
        accounts._user(request)
        return Response(SCRIPT, media_type="application/javascript")
