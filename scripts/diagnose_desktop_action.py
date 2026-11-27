"""Run the native desktop fixture without starting JARVIS."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.computer.desktop_demo import desktop_demo

if __name__ == "__main__":
    result = desktop_demo()
    print(json.dumps(result, indent=2, ensure_ascii=False), flush=True)
    raise SystemExit(0 if result.get("verified") else 1)
