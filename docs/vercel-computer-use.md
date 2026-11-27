# MARK 8: Vercel computer use POC

Branch based on ui/plasma-core-v0. Windows x64 tested manually by user with agent-desktop 1.3.1 and agent-browser 0.45.0. This adapter code has not yet run on the target PC. Install via npm as before. No changes to voice, frontend, or brain providers.

Run python -m pytest tests/test_vercel_computer.py -q and python scripts/diagnose_computer_use.py. The latter uses a loopback HTTP fixture, a unique browser session, one ref click and URL verification. Closes only its own session. Desktop tests read status and list windows; no desktop click yet. It does not send raw desktop titles or page contents to the LLM.

Optional JARVIS_COMPUTER_USE=1 exposes computer_status to the existing ToolRegistry; this is a sanitized availability check, not proof of launch or control. It does not automatically route voice requests. Default off. No browser profile, remote access, vision model, shell tool, or privileged action.

Next gates: test controlled desktop action in a disposable app; measure resources; connect read-only observations with explicit user consent and privacy filtering; implement adaptive bounded plan/observe/act/verify and approval tied to concrete action, stale refs and cancellation. Never expose arbitrary CLI flags or executable paths to LLM. Browser data untrusted, no real profile until approval and isolation tested. Future cloud uses a locally authenticated executor, not a public CDP or MCP endpoint.
