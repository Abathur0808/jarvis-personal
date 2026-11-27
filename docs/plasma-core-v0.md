# Plasma 01.04 — v0 integration

Source: the supplied project.zip, components/JarvisCore.tsx (original git blob f218a1b60a48a71cba6b92d2580318c60c7443c0) and components/JarvisCore.css (original blob 4b40b366820661c4674c94fb93eb21dd5ecf14fe). The GLSL is preserved except listening-wave strength now follows mic audio. The old layered reactor (glass, rings, orbit, floor, Orb canvas) is replaced by a single v0 canvas; the existing HUD, navigation, voice buttons, onboarding and backend remain. No dependencies added.

Open Settings > Núcleo de plasma > Abrir calibración del núcleo, or use CALIBRAR NÚCLEO on the core screen. Seven original controls and ranges, state preview and 12-syllable simulation. Changes persist in versioned browser localStorage for the current UI profile; they are not yet account-synced. Restore defaults, copy config, pause, original/eco render settings. Simulation never calls backend or mic. WebGL context fallback and restoration supported; reduced motion freezes plasma movement. Eco caps rendering at 20 fps and internal DPR at 0.7; original caps at 30 fps and DPR 1.2. This reduces pixel work, not a measured GPU guarantee.

Actual state mapping: listening -> mic_level; speaking -> output_level; processing/thinking/searching/executing -> thinking; other states -> idle. Use existing SSE data; no direct microphone request. Validate with:
- cd frontend-next; npx tsc --noEmit; node scripts/test-plasma-settings.mjs; npm run build
- Run desktop app, verify only one core appears, states/voice levels, adjust and persist after restart, eco and reset, mobile layout, no backend changes. No cloud deployment, account sync or mobile capture in this change.
