"""Pair this Windows installation to Azure. No credential printed or exported."""
from __future__ import annotations

import getpass
import json
import os
import re
import tempfile
from pathlib import Path

import httpx
from backend.brain.cloud_credential import ORIGIN, dpapi, path


def main():
    if os.name != "nt":
        raise SystemExit("Ejecuta este comando en PowerShell de Windows.")
    code = getpass.getpass("Código de vinculación de Azure (oculto): ").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", code):
        raise SystemExit("Código inválido.")
    try:
        with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
            response = client.post(ORIGIN + "/device/pair", json={"code":code,"name":"JARVIS Windows"})
            response.raise_for_status()
            result = response.json()
            token, uid = result["device_token"], result["user_id"]
            if not re.fullmatch(r"d_[A-Za-z0-9_-]{43}",token) or not re.fullmatch(r"g_[a-f0-9]{64}",uid):
                raise ValueError()
            proof = client.get(ORIGIN+"/device/me",headers={"Authorization":"Bearer "+token})
            proof.raise_for_status()
            if proof.json().get("user_id") != uid:
                raise ValueError()
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise SystemExit("No se pudo verificar el vínculo Azure. Genera un código nuevo.") from None
    target = path()
    target.parent.mkdir(parents=True,exist_ok=True)
    protected = dpapi(json.dumps({"origin":ORIGIN,"token":token,"user_id":uid}).encode())
    if target.exists():
        backup = target.with_name(target.name+".previous")
        if not backup.exists():
            backup.write_bytes(target.read_bytes())
    fd, name = tempfile.mkstemp(dir=target.parent)
    try:
        with os.fdopen(fd,"wb") as file:
            file.write(protected)
        os.replace(name,target)
    finally:
        Path(name).unlink(missing_ok=True)
    print("Vinculación Azure verificada y guardada mediante DPAPI.")


if __name__ == "__main__":
    main()
