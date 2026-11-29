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
<p>Prueba de reconocimiento de voz. No es la aplicación móvil final.</p>
<section><p>Graba hasta 15 segundos. Prueba: «Jarvis, ¿cuál es mi película favorita?».</p>
<p>Solo al pulsar Transcribir se enviará el audio a Altare y Groq. Esta prueba no agrega mensajes al historial.</p>
<button id="record" type="button">Grabar voz</button>
<button id="stop" type="button" disabled>Detener grabación</button>
<label>Alternativa: seleccionar un archivo de audio (máximo 2 MB)
<input id="file" type="file" accept="audio/*,.m4a,.wav,.webm,.mp3"></label>
<button id="send" type="button" disabled>Transcribir</button>
<button id="clear" type="button">Descartar audio</button>
<p id="status" role="status">Listo.</p></section>
<section><small>TRANSCRIPCIÓN</small><p><output id="result">Sin resultado.</output></p>
<output id="metrics"></output></section>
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
const formats = ["audio/mp4","audio/webm","audio/wav","audio/mpeg","audio/ogg","audio/x-m4a","audio/m4a","audio/x-wav","video/mp4"];
const baseMime = mime => (mime || "").split(";")[0].toLowerCase();
function update(){
  record.disabled = busy || !!recorder;
  stop.disabled = !recorder || recorder.state !== "recording";
  file.disabled = busy || !!recorder;
  send.disabled = busy || !!recorder || !blob;
}
function release(){
  clearTimeout(timer);
  if(stream) stream.getTracks().forEach(t => t.stop());
  stream = null;
}
function reset(){
  generation++;
  if(controller) controller.abort();
  controller = null;
  const current = recorder;
  recorder = null;
  if(current && current.state !== "inactive") current.stop();
  release(); blob = null; chunks = []; busy = false; file.value = "";
  result.textContent = "Sin resultado."; metrics.textContent = ""; status.textContent = "Audio descartado.";
  update();
}
function selectAudio(audio, mime){
  if(!formats.includes(mime) || !audio.size || audio.size > 2097152){
    blob = null; status.textContent = "Archivo vacío, formato incompatible o superior a 2 MB."; update(); return;
  }
  blob = new Blob([audio], {type:mime});
  status.textContent = "Audio listo (" + Math.round(blob.size/1024) + " KB). Pulsa Transcribir.";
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
  result.textContent="Sin resultado.";metrics.textContent="";selectAudio(selected,mime);
});
send.addEventListener("click",async()=>{
  if(busy||!blob)return;
  const run=generation, audio=blob, start=performance.now();
  controller=new AbortController();const active=controller;
  const timeout=setTimeout(()=>active.abort(),35000);
  busy=true;update();status.textContent="Transcribiendo con Groq...";
  try{
    const response=await fetch("/account/voice/stt",{method:"POST",credentials:"same-origin",cache:"no-store",
      referrerPolicy:"same-origin",headers:{"Content-Type":audio.type},body:audio,signal:active.signal});
    const data=await response.json();
    if(run!==generation)return;
    if(!response.ok){status.textContent="Error HTTP "+response.status+". "+(typeof data.detail==="string"?data.detail:"");return;}
    result.textContent=data.text||"(sin voz reconocida)";
    metrics.textContent="Servidor STT: "+data.stt_ms+" ms | Ida y vuelta: "+Math.round(performance.now()-start)+" ms";
    status.textContent="Transcripción completada.";blob=null;file.value="";
  }catch(e){if(run===generation)status.textContent="No se completó la solicitud. Revisa la conexión y vuelve a intentar manualmente.";}
  finally{clearTimeout(timeout);if(run===generation){controller=null;busy=false;update();}}
});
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
