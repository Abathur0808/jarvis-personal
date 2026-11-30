"""Build a disposable Vercel preview from the committed headless JARVIS backend.

No .env, personal SQLite databases, Windows packages or working-tree files.
Run from the unified checkout. Prints the staging path on success.
"""
import io
import pathlib
import subprocess
import tempfile
import zipfile

ENTRY = '''"""Temporary deployment of the existing JARVIS cloud ASGI application."""
import os
from fastapi import FastAPI
from starlette.responses import JSONResponse

class PreviewGate:
    def __init__(self, app):
        self._core = None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and (scope["method"], scope["path"]) not in {
            ("GET", "/health"), ("POST", "/chat"), ("POST", "/chat/stream")
        }:
            return await JSONResponse({"detail": "Not available in disposable preview"}, status_code=404)(scope, receive, send)
        if self._core is None:
            os.environ["JARVIS_CLOUD_MODE"] = "1"
            os.environ["JARVIS_DATA_DIR"] = "/tmp/jarvis-vercel-preview"
            os.environ["JARVIS_REMOTE_CHAT"] = "0"
            os.environ["JARVIS_REMOTE_ACCOUNT"] = "0"
            os.environ["GOOGLE_CLIENT_ID"] = ""
            os.environ["GOOGLE_CLIENT_SECRET"] = ""
            os.environ["GOOGLE_REDIRECT_URI"] = ""
            os.environ["JARVIS_GOOGLE_ALLOWED_EMAILS"] = ""
            os.environ.setdefault("JARVIS_BRAIN_PROVIDER", "echo")
            os.environ["JARVIS_BRAIN_FALLBACKS"] = ""
            from backend.api.cloud_main import app as core
            self._core = core
        await self._core(scope, receive, send)

app = FastAPI(title="JARVIS Cloud Preview", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(PreviewGate)
'''

def main():
    root = pathlib.Path(__file__).resolve().parents[1]
    # Only committed sources. Never copy the local .env or data directory.
    archive = subprocess.check_output(
        ["git", "archive", "--format=zip", "HEAD", "backend", "requirements-cloud.txt"],
        cwd=root,
    )
    stage = pathlib.Path(tempfile.mkdtemp(prefix="jarvis-vercel-preview-"))
    with zipfile.ZipFile(io.BytesIO(archive)) as src:
        for name in src.namelist():
            p = pathlib.PurePosixPath(name)
            if name.endswith("/") or p.name.startswith(".env") or p.suffix.lower() in {".db", ".sqlite", ".sqlite3", ".pem", ".key", ".pfx", ".p12"}:
                continue
            # The backend tree contains Python and static source assets, not user data.
            if p.is_absolute() or ".." in p.parts:
                raise RuntimeError("Unsafe archive path")
            dest = stage.joinpath(*p.parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(src.read(name))
    requirements = stage / "requirements-cloud.txt"
    (stage / "requirements.txt").write_text(requirements.read_text(encoding="utf-8") + "\npython-dotenv>=1,<2\n", encoding="utf-8")
    requirements.unlink()
    (stage / "app.py").write_text(ENTRY, encoding="utf-8")
    (stage / ".python-version").write_text("3.12\n", encoding="utf-8")
    (stage / ".vercelignore").write_text(".env*\n*.db*\n*.sqlite*\n__pycache__/\n", encoding="utf-8")
    print(stage)

if __name__ == "__main__":
    main()
