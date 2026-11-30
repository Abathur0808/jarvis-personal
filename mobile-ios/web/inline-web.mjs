import {readFileSync, writeFileSync} from 'node:fs'
import {resolve, dirname} from 'node:path'
import {createHash} from 'node:crypto'

// WKWebView file URLs cannot reliably import ES modules. Bundle the trusted
// local UI as one HTML document with a hash-pinned classic script.
const directory = resolve('../Sources/JarvisMobile/Web')
const index = resolve(directory, 'index.html')
let html = readFileSync(index, 'utf8')
const script = html.match(/<script\b[^>]*\bsrc="([^"]+)"[^>]*><\/script>/)
if (!script) throw new Error('Missing generated Vite script')
const local = (url) => {
  if (!url.startsWith('./assets/')) throw new Error('Unexpected asset: '+url)
  return resolve(dirname(index), url)
}
const js = readFileSync(local(script[1]), 'utf8').replace(/<\/script/gi, '<\\/script')
const hash = createHash('sha256').update(js).digest('base64')
html = html.replace(script[0], () => '<script>'+js+'</script>')
html = html.replace(/<link\b[^>]*\brel="stylesheet"[^>]*>/g, tag => {
  const href = tag.match(/\bhref="([^"]+)"/)
  if (!href) throw new Error('Missing CSS href')
  const css = readFileSync(local(href[1]), 'utf8')
  if (/<\/style/i.test(css)) throw new Error('Unexpected closing style tag')
  return '<style>'+css+'</style>'
})
html = html.replace("script-src 'self'", "script-src 'sha256-"+hash+"'")
if (!html.includes("script-src 'sha256-"+hash+"'")) throw new Error('Missing script policy')
writeFileSync(index, html)
console.log('Local iOS UI packaged with hash-pinned script')
