# Wake recognition regression: Moonshine Tiny (2026-11-27)

User logs showed speech detected and ended, successful Moonshine streaming, then rejected wake text: "ya luis", "Ya lo veis. Ya", "ya veis que hora es", "ya vis que hora es". The later status was disabled and capture disconnected; this does not establish why capture stopped.

Fix: for a valid VAD segment in standby, accept a recognized wake from Moonshine as before; if the wake is missing, run the existing local unprompted Whisper decoder once on the same segment. Empty Moonshine results also fall back in conversation. Existing wake aliases, silence gate, anti-echo, hallucination filters, provider settings, onboarding and TTS unchanged. No new model or GPU request. Tradeoff: rejected standby speech may cost an extra Whisper CPU decode. Real latency and recognition must be measured on Windows; if both engines reject the name, the assistant still stays in standby. Disabled capture requires separately enabling listening. Regression tests use mocked transcripts, not actual recorded voice.

Check voice/status after enabling capture, speak the wake alone and then a complete query. Expected log: wake_stt_fallback (if needed), standby_stt_completed, wake_word_detected, and for full commands wake_query_accepted. If disabled recurs without user action, investigate capture lifecycle separately.
