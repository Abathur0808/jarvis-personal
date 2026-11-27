# Fish vocal quality observer (experimental)

Off by default. Set JARVIS_FISH_QUALITY_OBSERVE=1 before starting desktop.app.
Enables existing opt-in live trace for at most five turns per process, excludes private mode. After a completed non-truncated turn, a separate below-normal-priority Windows process uses Spanish Moonshine Tiny on CPU. At most one observer runs at once; busy turns skip; 120 s timeout. No provider calls, regeneration, blocking playback, changes to voice, or GPU use. Native ASR model may need a download if not cached.

Compare exact utterance text to ASR transcript with word edit distance after basic punctuation/accent normalization. WER >= .35 and >=8 edits for >=20 reference words flags review, not a confirmed hallucination. Spanish-only ASR cannot identify the language, and ASR errors, numbers, names and model bias affect results. Full-turn alignment only: Fish WS audio chunks are not labeled by text fragment. Cannot regenerate a precise fragment from this observation.

Read data/diagnostics/fish_live_*/quality.json. Includes WER, transcript, model load, inference time, real-time factor, total CPU/wall time, and equality of saved player input vs Fish output. No physical speaker capture. Unfinished sessions are inconclusive; no report for cancelled/truncated traces. Results stored locally, can contain assistant response text. Remove test folders when done. Unset env flag and restart to disable. For baseline calibration on existing fish_ab_* folder: python -m backend.voice.tts.quality_observer <folder>. No automatic action.

Before enforcement: collect human-labeled clean and faulty samples; compare false positives and recall; consider independent HTTP phrase verification or alignment only after measured quality and latency. Moonshine community license must be reviewed for deployment beyond personal use.
