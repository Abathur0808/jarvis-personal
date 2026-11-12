"""Instala accesos directos y autostart de JARVIS Desktop.

Uso:
    python scripts/install_shortcuts.py            # escritorio + inicio
    python scripts/install_shortcuts.py --autostart   # + inicio con Windows
    python scripts/install_shortcuts.py --no-autostart # quitar autostart

Crea accesos directos .lnk (reversibles, sin admin) en:
- Escritorio del usuario
- Menú Inicio del usuario
- Carpeta Inicio (solo con --autostart)
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
VENV_PYTHONW = PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe"
TARGET = str(VENV_PYTHONW if VENV_PYTHONW.exists() else PROJECT_ROOT / ".venv" / "Scripts" / "python.exe")
ARGS = "-m desktop.app"
WORKDIR = str(PROJECT_ROOT)
ICON = str(PROJECT_ROOT / "desktop" / "jarvis.ico")


def _lnk_path(kind: str) -> Path:
    if kind == "desktop":
        return Path.home() / "Desktop" / "JARVIS PERSONAL.lnk"
    if kind == "startmenu":
        return (
            Path.home()
            / "AppData/Roaming/Microsoft/Windows/Start Menu/Programs"
            / "JARVIS PERSONAL.lnk"
        )
    if kind == "startup":
        return (
            Path.home()
            / "AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup"
            / "JARVIS PERSONAL.lnk"
        )
    raise ValueError(kind)


def create_shortcut(kind: str, extra_args: str = "") -> bool:
    lnk = _lnk_path(kind)
    lnk.parent.mkdir(parents=True, exist_ok=True)
    args = f"{ARGS} {extra_args}".strip()
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{lnk}'); "
        f"$s.TargetPath = '{TARGET}'; "
        f"$s.Arguments = '{args}'; "
        f"$s.WorkingDirectory = '{WORKDIR}'; "
        + (f"$s.IconLocation = '{ICON}'; " if Path(ICON).exists() else "")
        + "$s.Save()"
    )
    r = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        capture_output=True, text=True,
    )
    ok = r.returncode == 0 and lnk.exists()
    print(f"  {'OK ' if ok else 'FAIL'} {kind}: {lnk}")
    if not ok:
        print(r.stderr.strip()[:300])
    return ok


def remove_shortcut(kind: str) -> bool:
    lnk = _lnk_path(kind)
    if lnk.exists():
        lnk.unlink()
        print(f"  eliminado {kind}: {lnk}")
        return True
    print(f"  no existía {kind}")
    return False


def main() -> None:
    autostart = "--autostart" in sys.argv
    no_autostart = "--no-autostart" in sys.argv

    print("Instalando accesos directos de JARVIS PERSONAL...")
    create_shortcut("desktop")
    create_shortcut("startmenu")

    if no_autostart:
        remove_shortcut("startup")
        print("\nAutostart DESACTIVADO.")
    elif autostart:
        create_shortcut("startup")
        print("\nAutostart ACTIVADO (inicia con Windows, ventana normal).")
    else:
        print("\nAutostart sin cambios. Usa --autostart / --no-autostart para cambiarlo.")

    print(f"\nTarget: {TARGET} {ARGS}")


if __name__ == "__main__":
    main()
