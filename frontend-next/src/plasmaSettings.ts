// Visual preferences only. Versioned and scoped to the current UI profile.
export type CoreQuality = 'original' | 'eco'
export type PlasmaState = 'idle' | 'listening' | 'thinking' | 'speaking'
export const numericControls = [
  { key: 'hue', label: 'Tono de azul', min: 180, max: 225, unit: '°' },
  { key: 'brightness', label: 'Brillo', min: 25, max: 100, unit: '%' },
  { key: 'speed', label: 'Velocidad del plasma', min: 10, max: 100, unit: '%' },
  { key: 'halo', label: 'Intensidad del halo', min: 0, max: 100, unit: '%' },
  { key: 'streamWidth', label: 'Grosor de corrientes', min: 0, max: 100, unit: '%' },
  { key: 'foldTwist', label: 'Torsión de pliegues', min: 0, max: 100, unit: '%' },
  { key: 'depthAbsorption', label: 'Absorción en profundidad', min: 0, max: 100, unit: '%' },
] as const
export type NumericKey = typeof numericControls[number]['key']
export type PlasmaSettings = Record<NumericKey, number> & { quality: CoreQuality; paused: boolean }
export const DEFAULT_PLASMA: Readonly<PlasmaSettings> = Object.freeze({
  hue: 204, brightness: 78, speed: 45, halo: 38, streamWidth: 50, foldTwist: 55,
  depthAbsorption: 55, quality: 'original', paused: false,
})
export function normalizePlasma(input: unknown): PlasmaSettings {
  const value = input && typeof input === 'object' ? input as Record<string, unknown> : {}
  const result = { ...DEFAULT_PLASMA }
  for (const { key, min, max } of numericControls) {
    const n = value[key]
    if (typeof n === 'number' && Number.isFinite(n)) result[key] = Math.round(Math.max(min, Math.min(max, n)))
  }
  if (value.quality === 'eco' || value.quality === 'original') result.quality = value.quality
  if (typeof value.paused === 'boolean') result.paused = value.paused
  return result
}
export function decodePlasma(raw: string | null): PlasmaSettings {
  try {
    const document = raw ? JSON.parse(raw) : null
    return normalizePlasma(document?.version === 1 ? document.settings : null)
  } catch { return { ...DEFAULT_PLASMA } }
}
export function encodePlasma(settings: PlasmaSettings): string {
  return JSON.stringify({ version: 1, settings: normalizePlasma(settings) })
}
export const plasmaStorageKey = (userId: string) => 'jarvis.plasma.v1.' + encodeURIComponent(userId)
export function loadPlasma(userId: string): PlasmaSettings {
  try { return decodePlasma(localStorage.getItem(plasmaStorageKey(userId))) }
  catch { return { ...DEFAULT_PLASMA } }
}
export function savePlasma(userId: string, settings: PlasmaSettings): boolean {
  try { localStorage.setItem(plasmaStorageKey(userId), encodePlasma(settings)); return true }
  catch { return false }
}
export function plasmaSignal(state: string, mic: number, output: number): { state: PlasmaState; audioLevel: number } {
  const clamp = (n: number) => Number.isFinite(n) ? Math.max(0, Math.min(1, n)) : 0
  if (state === 'speaking') return { state: 'speaking', audioLevel: clamp(output) }
  if (state === 'listening') return { state: 'listening', audioLevel: clamp(mic) }
  if (['thinking', 'processing', 'searching', 'executing'].includes(state)) return { state: 'thinking', audioLevel: 0 }
  return { state: 'idle', audioLevel: 0 }
}
