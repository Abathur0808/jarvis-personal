import {readFileSync, writeFileSync} from 'node:fs'
import {resolve, dirname} from 'node:path'
import {createHash} from 'node:crypto'

// WKWebView file URLs cannot reliably import ES modules. Classic scripts
// must run AFTER the root exists (Vite's module script starts in <head>).
const directory = resolve('../Sources/JarvisMobile/Web')
const index = resolve(directory, 'index.html')
let html = readFileSync(index, 'utf8')
const script = html.match(/<script\b[^>]*\bsrc="([^"]+)"[^>]*><\/script>/)
if (!script) throw new Error('Missing generated Vite script')
const local = (url) => {
  if (!url.startsWith('./assets/')) throw new Error('Unexpected asset: '+url)
  return resolve(dirname(index), url)
}
const normalize = text => text.replace(/\r\n?/g, '\n')
const js = normalize(readFileSync(local(script[1]), 'utf8')).replace(/<\/script/gi, '<\\/script')
const boot = "window.addEventListener('error',function(){var e=document.getElementById('boot-status');if(e)e.textContent='JARVIS: error al iniciar React (JS).'});window.addEventListener('securitypolicyviolation',function(e){if(e.violatedDirective.indexOf('script-src')===0){var s=document.getElementById('boot-status');if(s)s.textContent='JARVIS: el sistema bloqueó el script (CSP).'}});"
const pin = text => "'sha256-"+createHash('sha256').update(text).digest('base64')+"'"
html = html.replace(script[0], '')
html = html.replace(/<link\b[^>]*\brel="stylesheet"[^>]*>/g, tag => {
  const href = tag.match(/\bhref="([^"]+)"/)
  if (!href) throw new Error('Missing CSS href')
  const css = readFileSync(local(href[1]), 'utf8')
  if (/<\/style/i.test(css)) throw new Error('Unexpected closing style tag')
  return '<style>'+css+'</style>'
})
const policy = 'script-src '+pin(boot)+' '+pin(js)
html = html.replace("script-src 'self'", policy)
if (!html.includes(policy)) throw new Error('Missing script policy')
if (!html.includes('id="root"') || !html.includes('</body>')) throw new Error('Missing React root or body')
html = html.replace('</body>', () => '<script>'+boot+'</script><script>'+js+'</script></body>')
if (html.indexOf('id="root"') > html.indexOf('<script>')) throw new Error('React boot script precedes root')
writeFileSync(index, html)
console.log('Local iOS UI packaged: root before scripts, CSP hashes verified at generation')
