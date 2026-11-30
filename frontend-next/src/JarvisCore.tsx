'use client'

import { useEffect, useRef, useState, type CSSProperties } from 'react'
import type { CoreQuality } from './plasmaSettings'
import './JarvisCore.css'

export type JarvisState = 'idle' | 'listening' | 'thinking' | 'speaking'

export interface JarvisCoreProps {
  state: JarvisState
  audioLevel: number
  hue?: number
  brightness?: number
  speed?: number
  halo?: number
  streamWidth?: number
  foldTwist?: number
  depthAbsorption?: number
  paused?: boolean
  quality?: CoreQuality
  mobileOptimized?: boolean
}

const vertexShader = `
attribute vec2 a_position;
varying vec2 v_uv;
void main() {
  v_uv = a_position * 0.5 + 0.5;
  gl_Position = vec4(a_position, 0.0, 1.0);
}`

const fragmentShader = `
precision highp float;
varying vec2 v_uv;
uniform vec2 u_resolution;
uniform float u_time;
uniform float u_hue;
uniform float u_brightness;
uniform float u_halo;
uniform float u_streamWidth;
uniform float u_foldTwist;
uniform float u_absorption;
uniform float u_audio;
uniform float u_mode;

float hash31(vec3 p) {
  p = fract(p * 0.1031);
  p += dot(p, p.yzx + 33.33);
  return fract((p.x + p.y) * p.z);
}

float noise3(vec3 p) {
  vec3 i = floor(p);
  vec3 f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  float a = hash31(i);
  float b = hash31(i + vec3(1.0, 0.0, 0.0));
  float c = hash31(i + vec3(0.0, 1.0, 0.0));
  float d = hash31(i + vec3(1.0, 1.0, 0.0));
  float e = hash31(i + vec3(0.0, 0.0, 1.0));
  float f1 = hash31(i + vec3(1.0, 0.0, 1.0));
  float g = hash31(i + vec3(0.0, 1.0, 1.0));
  float h = hash31(i + vec3(1.0, 1.0, 1.0));
  return mix(mix(mix(a, b, f.x), mix(c, d, f.x), f.y), mix(mix(e, f1, f.x), mix(g, h, f.x), f.y), f.z);
}

vec3 hueColor(float degrees, float saturation, float value) {
  vec3 p = abs(fract(degrees / 60.0 + vec3(0.0, 4.0, 2.0) / 3.0) * 6.0 - 3.0);
  return value * mix(vec3(1.0), clamp(p - 1.0, 0.0, 1.0), saturation);
}

void main() {
  vec2 screen = (v_uv * 2.0 - 1.0);
  screen.x *= u_resolution.x / u_resolution.y;
  vec3 rayOrigin = vec3(0.0, 0.0, 2.85);
  vec3 rayDirection = normalize(vec3(screen * 1.12, -2.55));
  float speaking = step(2.5, u_mode);
  float thinking = step(1.5, u_mode) * (1.0 - speaking);
  float listening = step(0.5, u_mode) * (1.0 - step(1.5, u_mode));
  float energy = pow(clamp(u_audio, 0.0, 1.0), 0.55);
  float breathe = 0.018 * sin(u_time * 1.8);
  float radius = 0.83 + breathe + listening * (0.035 + energy * 0.035) + thinking * 0.028 * sin(u_time * 5.0) + speaking * energy * (0.055 + 0.018 * sin(u_time * 15.0));
  float b = dot(rayOrigin, rayDirection);
  float c = dot(rayOrigin, rayOrigin) - radius * radius;
  float discriminant = b * b - c;
  if (discriminant < 0.0) {
    gl_FragColor = vec4(0.0);
    return;
  }

  float root = sqrt(discriminant);
  float nearHit = -b - root;
  float farHit = -b + root;
  float stepLength = (farHit - nearHit) / 32.0;
  float travel = max(nearHit, 0.0);
  vec3 accumulated = vec3(0.0);
  float transmittance = 1.0;
  float width = mix(0.032, 0.115, u_streamWidth);
  float twist = mix(0.25, 2.2, u_foldTwist);
  float voiceSqueeze = u_mode > 2.5 ? u_audio : 0.0;
  float thinkCurl = u_mode > 1.5 && u_mode < 2.5 ? 1.0 : 0.0;
  float listeningPulse = u_mode > 0.5 && u_mode < 1.5 ? 1.0 : 0.0;

  for (int step = 0; step < 32; step++) {
    float t = travel + (float(step) + 0.5) * stepLength;
    vec3 p = rayOrigin + rayDirection * t;
    float drift = u_time;
    p.xy *= 1.0 + speaking * energy * 0.10 * sin(u_time * 13.0 + p.z * 8.0);
    float warpA = noise3(p * 3.15 + vec3(drift * 0.42, 1.7, drift * 0.26));
    float warpB = noise3(p * 3.15 + vec3(8.2, drift * 0.34, 3.4));
    vec3 q = p + (vec3(warpA, warpB, (warpA - warpB) * 0.72) - 0.5) * (0.12 + twist * 0.13);
    float turbulence = warpA * 0.62 + warpB * 0.38;
    float ribbons = 0.0;
    float coreRidge = 0.0;

    for (int lane = 0; lane < 3; lane++) {
      float strand = float(lane);
      float phase = strand * 2.094 + q.z * twist * 1.45;
      phase += drift * (0.3 + strand * 0.16) * (1.0 + thinkCurl * 0.75);
      vec2 flow = mat2(cos(phase), -sin(phase), sin(phase), cos(phase)) * q.xy;
      float bend = sin(flow.x * (3.8 + twist * 0.8) + q.z * (3.2 + twist) + strand * 4.1 + drift * (0.85 + strand * 0.35)) * (0.13 + twist * 0.035);
      bend += sin(flow.x * 7.0 - q.z * 4.2 + strand * 1.7 + drift * 0.42) * 0.028;
      float laneOffset = (strand - 1.0) * 0.18 + sin(q.z * 2.7 + strand * 3.0 + drift * 0.35) * 0.055;
      float squeeze = 1.0 - voiceSqueeze * (0.36 + 0.18 * sin(drift * 2.0 + strand));
      float distanceToFold = abs(flow.y - bend - laneOffset) / squeeze;
      float body = exp(-pow(distanceToFold / width, 2.0));
      float edgeFilament = exp(-pow((distanceToFold - width * 1.52) / (width * 0.24), 2.0)) * 0.34;
      ribbons += body + edgeFilament;
      coreRidge = max(coreRidge, exp(-pow(distanceToFold / (width * 0.32), 2.0)));
    }

    float cavity = exp(-((q.x - 0.12) * (q.x - 0.12) / 0.045 + (q.y + 0.095) * (q.y + 0.095) / 0.075 + q.z * q.z / 0.32));
    float ripple = 0.72 + turbulence * 0.56;
    float livingPulse = 0.9 + 0.1 * sin(drift * 1.7 - q.z * 3.8 + q.x * 2.4 + turbulence * 2.0);
    float listeningWave = listeningPulse * (0.35 + 0.65 * u_audio) * exp(-abs(length(q) - (0.63 - mod(drift * 0.22, 0.54))) * 20.0);
    float density = max(ribbons * ripple - cavity * 0.92, 0.0) * livingPulse + listeningWave * 0.3;
    density *= (1.0 - smoothstep(0.35, radius + 0.05, length(p))) * (1.0 + 0.35 * speaking * energy + 0.18 * thinking);

    float frontness = clamp((p.z + radius) / (2.0 * radius), 0.0, 1.0);
    vec3 ink = hueColor(u_hue - 7.0, 0.98, 0.12 + frontness * 0.06);
    vec3 cobalt = hueColor(u_hue, 0.9, 0.38 + frontness * 0.23);
    vec3 electric = hueColor(u_hue + 5.0, 0.72, 0.94);
    float crest = smoothstep(0.22, 0.9, density * (0.75 + turbulence * 0.35));
    vec3 plasma = mix(ink, cobalt, smoothstep(0.015, 0.55, density));
    plasma = mix(plasma, electric, crest * 0.78);
    plasma = mix(plasma, mix(cobalt, electric, 0.82), coreRidge * (0.52 + frontness * 0.32));
    plasma *= (0.52 + frontness * 0.72) * (0.72 + u_brightness * 0.42);

    float absorption = mix(0.35, 2.4, u_absorption);
    float opacity = 1.0 - exp(-density * absorption * stepLength * 4.4);
    accumulated += transmittance * plasma * opacity;
    transmittance *= 1.0 - opacity;

    if (transmittance < 0.025) break;
  }

  vec3 backVolume = hueColor(u_hue - 8.0, 0.97, 0.22);
  vec3 color = accumulated + transmittance * backVolume;
  vec3 spherePoint = rayOrigin + rayDirection * (nearHit + root * 0.96);
  vec3 normal = normalize(spherePoint);
  float rim = pow(1.0 - abs(dot(normal, -rayDirection)), 4.0);
  float edgeFlow = 0.5 + 0.5 * sin(atan(normal.y, normal.x) * 4.0 + normal.z * twist * 6.0 + u_time * 0.6);
  float plasmaRim = rim * edgeFlow * (0.12 + smoothstep(0.04, 0.7, length(accumulated)) * 0.75);
  vec3 rimColor = hueColor(u_hue + 4.0, 0.45, 0.86) * plasmaRim * (0.22 + u_halo * 0.5 + u_brightness * 0.12);
  color += rimColor;

  vec3 highlightA = vec3(-0.31 + sin(u_time * 0.45) * 0.05, 0.28 + cos(u_time * 0.42) * 0.04, 0.78);
  vec3 highlightB = vec3(0.36 + cos(u_time * 0.36) * 0.05, -0.19 + sin(u_time * 0.55) * 0.04, 0.89);
  vec3 highlightC = vec3(-0.08 + sin(u_time * 0.61) * 0.04, -0.53 + cos(u_time * 0.48) * 0.04, 0.69);
  float glint = exp(-length(normal - highlightA) * 115.0) + exp(-length(normal - highlightB) * 130.0) * 0.7 + exp(-length(normal - highlightC) * 145.0) * 0.42;
  color += vec3(0.65, 0.86, 1.0) * glint * (0.52 + u_brightness * 0.004);

  float alpha = clamp(0.19 + (1.0 - transmittance) * 0.84 + plasmaRim * 0.42 + glint * 0.34, 0.0, 0.99);
  gl_FragColor = vec4(color, alpha);
}`

function createShader(gl: WebGLRenderingContext, type: number, source: string) {
  const shader = gl.createShader(type)
  if (!shader) return null
  gl.shaderSource(shader, source)
  gl.compileShader(shader)
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    console.error('[JARVIS] No se pudo compilar el shader:', gl.getShaderInfoLog(shader))
    gl.deleteShader(shader)
    return null
  }
  return shader
}

export function JarvisCore({
  state,
  audioLevel,
  hue = 204,
  brightness = 78,
  speed = 45,
  halo = 38,
  streamWidth = 50,
  foldTwist = 55,
  depthAbsorption = 55,
  paused = false,
  quality = 'original',
  mobileOptimized = false,
}: JarvisCoreProps) {
  const [ready, setReady] = useState(false)
  const [contextVersion, setContextVersion] = useState(0)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const stateRef = useRef(state)
  const settingsRef = useRef({ audioLevel, hue, brightness, speed, halo, streamWidth, foldTwist, depthAbsorption, paused, quality })

  useEffect(() => { stateRef.current = state }, [state])
  useEffect(() => {
    settingsRef.current = { audioLevel, hue, brightness, speed, halo, streamWidth, foldTwist, depthAbsorption, paused, quality }
  }, [audioLevel, hue, brightness, speed, halo, streamWidth, foldTwist, depthAbsorption, paused, quality])

  useEffect(() => {
    const canvas = canvasRef.current
    const gl = canvas?.getContext('webgl', { alpha: true, antialias: !mobileOptimized, premultipliedAlpha: false })
    setReady(false)
    if (!canvas || !gl) return

    const vertex = createShader(gl, gl.VERTEX_SHADER, vertexShader)
    const fragment = createShader(gl, gl.FRAGMENT_SHADER, fragmentShader)
    if (!vertex || !fragment) {
      if (vertex) gl.deleteShader(vertex)
      if (fragment) gl.deleteShader(fragment)
      return
    }
    const program = gl.createProgram()
    if (!program) {
      gl.deleteShader(vertex)
      gl.deleteShader(fragment)
      return
    }
    gl.attachShader(program, vertex)
    gl.attachShader(program, fragment)
    gl.linkProgram(program)
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      console.error('[JARVIS] No se pudo enlazar el shader:', gl.getProgramInfoLog(program))
      gl.deleteProgram(program)
      gl.deleteShader(vertex)
      gl.deleteShader(fragment)
      return
    }
    gl.useProgram(program)

    const buffer = gl.createBuffer()
    if (!buffer) {
      gl.deleteProgram(program)
      gl.deleteShader(vertex)
      gl.deleteShader(fragment)
      return
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer)
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW)
    const position = gl.getAttribLocation(program, 'a_position')
    gl.enableVertexAttribArray(position)
    gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0)

    const uniform = (name: string) => gl.getUniformLocation(program, name)
    const uniforms = {
      resolution: uniform('u_resolution'), time: uniform('u_time'), hue: uniform('u_hue'),
      brightness: uniform('u_brightness'), halo: uniform('u_halo'), width: uniform('u_streamWidth'),
      twist: uniform('u_foldTwist'), absorption: uniform('u_absorption'), audio: uniform('u_audio'), mode: uniform('u_mode'),
    }
    let frame = 0
    let elapsed = 0
    let previous = performance.now()
    let lastRender = 0
    let smoothAudio = 0
    let width = 0
    let height = 0
    let pixelRatio = 1
    let disposed = false
    let lost = false
    let previousQuality: CoreQuality | undefined
    let adaptiveScale = 0.9
    let windowStart = 0
    let renderedFrames = 0
    let lastAdjust = 0
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
    const onLost = (event: Event) => {
      event.preventDefault()
      lost = true
      cancelAnimationFrame(frame)
      setReady(false)
    }
    const onRestored = () => setContextVersion(v => v + 1)
    canvas.addEventListener('webglcontextlost', onLost)
    canvas.addEventListener('webglcontextrestored', onRestored)

    const resize = () => {
      const bounds = canvas.getBoundingClientRect()
      const quality = settingsRef.current.quality
      pixelRatio = mobileOptimized ? Math.min(window.devicePixelRatio || 1, quality === 'eco' ? 0.65 : adaptiveScale) : quality === 'eco' ? Math.min(window.devicePixelRatio || 1, 0.7) : Math.min(window.devicePixelRatio || 1, 1.2)
      previousQuality = quality
      width = Math.max(1, Math.round(bounds.width * pixelRatio))
      height = Math.max(1, Math.round(bounds.height * pixelRatio))
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width
        canvas.height = height
        gl.viewport(0, 0, width, height)
      }
    }
    resize()
    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(resize) : null
    observer?.observe(canvas)
    window.addEventListener('resize', resize)

    const render = (now: number) => {
      if (disposed || lost) return
      const current = settingsRef.current
      const interval = 1000 / (mobileOptimized ? 30 : current.quality === 'eco' ? 20 : 30)
      if (document.hidden) { previous = now; lastRender = now; windowStart = 0; renderedFrames = 0; frame = requestAnimationFrame(render); return }
      if (now - lastRender < interval - (mobileOptimized ? 1.5 : 0)) {
        frame = requestAnimationFrame(render)
        return
      }
      lastRender = now
      if (mobileOptimized && current.quality === 'original' && !current.paused) {
        if (!windowStart) windowStart = now
        renderedFrames++
        if (now - windowStart >= 2000) {
          const fps = renderedFrames * 1000 / (now - windowStart)
          if (now - lastAdjust > 2200) {
            const nextScale = fps < 25 ? Math.max(0.6, adaptiveScale - 0.1) : fps > 29 ? Math.min(1.0, adaptiveScale + 0.05) : adaptiveScale
            if (nextScale !== adaptiveScale) { adaptiveScale = nextScale; resize(); lastAdjust = now }
          }
          windowStart = now; renderedFrames = 0
        }
      }
      const dt = Math.min((now - previous) / 1000, mobileOptimized ? 0.10 : 0.05)
      previous = now
      const visualState = stateRef.current
      const rate = visualState === 'thinking' ? 2.5 : visualState === 'listening' ? 1.35 : visualState === 'speaking' ? 1.6 : 0.65
      if (!current.paused && !reducedMotion.matches) elapsed += dt * (0.35 + current.speed * 0.018) * rate
      const targetAudio = Number.isFinite(current.audioLevel) ? Math.max(0, Math.min(1, current.audioLevel)) : 0
      smoothAudio += (targetAudio - smoothAudio) * (targetAudio > smoothAudio ? 0.72 : 0.22)
      const stateValue = stateRef.current === 'listening' ? 1 : stateRef.current === 'thinking' ? 2 : stateRef.current === 'speaking' ? 3 : 0

      if (previousQuality !== current.quality) resize()
      gl.clearColor(0, 0, 0, 0)
      gl.clear(gl.COLOR_BUFFER_BIT)
      gl.uniform2f(uniforms.resolution, width, height)
      gl.uniform1f(uniforms.time, elapsed)
      gl.uniform1f(uniforms.hue, current.hue)
      gl.uniform1f(uniforms.brightness, current.brightness / 100)
      gl.uniform1f(uniforms.halo, current.halo / 100)
      gl.uniform1f(uniforms.width, current.streamWidth / 100)
      gl.uniform1f(uniforms.twist, current.foldTwist / 100)
      gl.uniform1f(uniforms.absorption, current.depthAbsorption / 100)
      gl.uniform1f(uniforms.audio, smoothAudio)
      gl.uniform1f(uniforms.mode, stateValue)
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4)
      frame = requestAnimationFrame(render)
    }
    frame = requestAnimationFrame(render)
    setReady(true)

    return () => {
      disposed = true
      cancelAnimationFrame(frame)
      observer?.disconnect()
      window.removeEventListener('resize', resize)
      canvas.removeEventListener('webglcontextlost', onLost)
      canvas.removeEventListener('webglcontextrestored', onRestored)
      gl.deleteBuffer(buffer)
      gl.deleteProgram(program)
      gl.deleteShader(vertex)
      gl.deleteShader(fragment)
    }
  }, [contextVersion, mobileOptimized])

  return (
    <div className={'jarvis-core jarvis-core--' + state + (paused ? ' jarvis-core--paused' : '') + (ready ? '' : ' jarvis-core--fallback')} style={{'--core-audio': Math.max(0, Math.min(1, audioLevel || 0))} as CSSProperties} role="img" aria-label={`Núcleo de JARVIS: ${state}`}>
      <canvas ref={canvasRef} aria-hidden="true" />
      {!ready && <span className="jarvis-core__fallback" aria-hidden="true" />}
      <span className="jarvis-core__visually-hidden">Esfera volumétrica de plasma renderizada en WebGL</span>
    </div>
  )
}
