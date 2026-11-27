# MARK 8: Vercel computer use POC

Branch based on ui/plasma-core-v0. Windows x64 tested manually by user with agent-desktop 1.3.1 and agent-browser 0.45.0. This adapter code has not yet run on the target PC. Install via npm as before. No changes to voice, frontend, or brain providers.

Run python -m pytest tests/test_vercel_computer.py -q and python scripts/diagnose_computer_use.py. The latter uses a loopback HTTP fixture, a unique browser session, one ref click and URL verification. Closes only its own session. Desktop tests read status and list windows; no desktop click yet. It does not send raw desktop titles or page contents to the LLM.

Optional JARVIS_COMPUTER_USE=1 exposes computer_status to the existing ToolRegistry; this is a sanitized availability check, not proof of launch or control. It does not automatically route voice requests. Default off. No browser profile, remote access, vision model, shell tool, or privileged action.

Next gates: test controlled desktop action in a disposable app; measure resources; connect read-only observations with explicit user consent and privacy filtering; implement adaptive bounded plan/observe/act/verify and approval tied to concrete action, stale refs and cancellation. Never expose arbitrary CLI flags or executable paths to LLM. Browser data untrusted, no real profile until approval and isolation tested. Future cloud uses a locally authenticated executor, not a public CDP or MCP endpoint.

## Native desktop action gate

Run python scripts/diagnose_desktop_action.py. A temporary WinForms window opens (may take focus); a headless Agent Desktop ref click is issued exactly once, and verified by both the changed window title and a unique marker in a temporary directory. Only the child process is terminated on cleanup. No administrator elevation or execution-policy bypass; if Windows refuses the script, report the failure. No external apps, mouse movement, personal data, or model requests. Actual Windows test pending.

With JARVIS_COMPUTER_USE=1, an explicit agent objective "prueba de control de escritorio" routes deterministically to the medium-risk fixture tool, subject to existing profile permissions. No model-generated invocation or retries. Use the existing Agent UI/API. Voice routing is not changed yet: the voice path currently calls conversation/web directly. Do not use the lab while gaming if the temporary window opening could steal focus. No claim of arbitrary app control.

## Explicit voice lab route

After enabling JARVIS_COMPUTER_USE=1 and starting the desktop app, say `Ejecuta la prueba de control de escritorio`. Both blocking and streaming voice callbacks route only this explicit intent to the existing AgentManager on the API event loop. Requires active adult standard/admin profile and non-private mode. The verified result is spoken through the existing TTS. No arbitrary commands or model-generated action. Cooperative cancellation checks before launch and click and during waits; an already executing CLI call cannot be guaranteed to stop instantly. The fixture may take focus; do not run while gaming. Other chat and web requests unchanged. Windows live voice validation pending.
