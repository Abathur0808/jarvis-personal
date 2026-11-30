# JARVIS MOBILE MARK I — foundation

This independent iOS target uses the existing desktop JarvisCore and plasma settings, with a mobile layout and a native WKWebView wrapper. It makes a credential-free HTTPS health request to the fixed JARVIS Cloud origin through Swift. It does not use the desktop's local backend or its credentials. Voice, account pairing, chat, and memory are intentionally not yet implemented.

## Build the local UI (Windows PowerShell, Node 20.19+ or 22.12+)
From the repository root:
```powershell
cd mobile-ios/web
npm install --no-audit --no-fund
npm run build
```
The build generates Sources/JarvisMobile/Web inside mobile-ios. Do not commit generated resources or node_modules.

## Build and install (Ubuntu WSL)
Copy only Package.swift, xtool.yml and Sources from mobile-ios to a new Linux-side workspace. In that workspace run:
```bash
xtool dev build
```
After successful compilation, with the iPhone connected through the already validated Windows Apple Devices forwarding path:
```bash
xtool dev run
```
Set USBMUXD_SOCKET_ADDRESS to the actual current Windows host address and port 27015 if required. Use the existing Apple developer authentication. Free provisioning is subject to Apple expiration limits.

## Acceptance checks
- Native build succeeds; app opens offline and shows the original plasma core.
- No desktop server is needed to render the interface.
- The explicit health button reports online only if the expected cloud health response is received, and reports unavailable otherwise.
- No microphone or account access is requested by this milestone.

Next milestone: native local recording/playback and microphone meter, followed by scoped device pairing and cloud conversation.
